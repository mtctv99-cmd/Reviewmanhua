use crate::events::EventHub;
use crate::image_workflow::{CroppedFrame, DownloadCropFile};
use anyhow::Result;
use futures_util::stream::StreamExt;
use image::{DynamicImage, GenericImage, GenericImageView, Rgba};
use serde::{Deserialize, Serialize};
use std::cmp::Ordering;
use std::collections::BinaryHeap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering as AtomicOrdering};
use std::sync::Arc;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WatermarkBox {
    pub image_index: usize, // 1-based index
    #[serde(default)]
    pub file_name: String,
    pub label: Option<String>,
    pub box_2d: [u32; 4], // [ymin, xmin, ymax, xmax] 0..1000
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct WatermarkScanResult {
    #[serde(default)]
    pub watermarks: Vec<WatermarkBox>,
}

/// Dịch vụ làm sạch watermark/logo 100% OFFLINE bằng Computer Vision & Heuristic
/// Không gửi ảnh lên Cloud AI, không tốn token, không lo gián đoạn mạng.
pub struct WatermarkService {}

impl WatermarkService {
    pub fn new() -> Self {
        Self {}
    }

    /// Quét và xóa watermark trực tiếp trên danh sách file ảnh gốc của dải truyện (chạy ngầm trong lúc preview)
    pub async fn process_and_clean_files(
        &self,
        files: &[DownloadCropFile],
        event_hub: Option<&EventHub>,
    ) -> Result<()> {
        if files.is_empty() {
            return Ok(());
        }

        let total = files.len();
        let all_pairs: Vec<(usize, PathBuf)> = files
            .iter()
            .enumerate()
            .map(|(i, f)| (i + 1, PathBuf::from(&f.path)))
            .collect();

        // Xử lý song song bằng Rayon/Tokio stream (offline cực nhanh)
        let completed_counter = Arc::new(AtomicUsize::new(0));
        let chunks: Vec<Vec<(usize, PathBuf)>> = all_pairs.chunks(4).map(|c| c.to_vec()).collect();

        let stream = futures_util::stream::iter(chunks.into_iter().map(|chunk: Vec<(usize, PathBuf)>| {
            let completed_counter = Arc::clone(&completed_counter);
            async move {
                for (_idx, path) in &chunk {
                    let p_clone = path.clone();
                    let _ = tokio::task::spawn_blocking(move || {
                        let boxes = Self::detect_watermarks_offline(&p_clone);
                        if !boxes.is_empty() {
                            let _ = Self::remove_watermarks_from_file(&p_clone, &boxes);
                        }
                    })
                    .await;
                }

                let done = completed_counter.fetch_add(chunk.len(), AtomicOrdering::SeqCst) + chunk.len();
                if let Some(hub) = event_hub {
                    hub.emit(
                        "crop:watermark_progress",
                        serde_json::json!({
                            "completed": done.min(total),
                            "total": total,
                            "percent": ((done.min(total) as f32 / total as f32) * 100.0).round() as u32,
                            "is_source_cleaning": true
                        }),
                    );
                }
            }
        }));

        stream.buffer_unordered(4).collect::<Vec<()>>().await;
        Ok(())
    }

    /// Quét và xóa watermark cho toàn bộ danh sách frame đã cắt
    pub async fn process_and_clean_frames(
        &self,
        frames: &[CroppedFrame],
        event_hub: Option<&EventHub>,
    ) -> Result<()> {
        if frames.is_empty() {
            return Ok(());
        }

        let total = frames.len();
        let chunks: Vec<Vec<(usize, PathBuf)>> = frames
            .iter()
            .enumerate()
            .map(|(i, f)| (i + 1, f.path.clone()))
            .collect::<Vec<_>>()
            .chunks(4)
            .map(|c| c.to_vec())
            .collect();

        let completed_counter = Arc::new(AtomicUsize::new(0));

        let stream = futures_util::stream::iter(chunks.into_iter().map(|chunk| {
            let completed_counter = Arc::clone(&completed_counter);
            async move {
                for (_idx, path) in &chunk {
                    let p_clone = path.clone();
                    let _ = tokio::task::spawn_blocking(move || {
                        let boxes = Self::detect_watermarks_offline(&p_clone);
                        if !boxes.is_empty() {
                            let _ = Self::remove_watermarks_from_file(&p_clone, &boxes);
                        }
                    })
                    .await;
                }

                let done = completed_counter.fetch_add(chunk.len(), AtomicOrdering::SeqCst) + chunk.len();
                if let Some(hub) = event_hub {
                    hub.emit(
                        "crop:watermark_progress",
                        serde_json::json!({
                            "completed": done.min(total),
                            "total": total,
                            "percent": ((done.min(total) as f32 / total as f32) * 100.0).round() as u32,
                            "is_source_cleaning": false
                        }),
                    );
                }
            }
        }));

        stream.buffer_unordered(4).collect::<Vec<()>>().await;
        Ok(())
    }

    /// Quét và xóa watermark cho 1 batch duy nhất vừa cắt xong
    pub async fn process_single_batch(
        &self,
        batch: &[(usize, PathBuf)],
        total: usize,
        completed_counter: &AtomicUsize,
        event_hub: Option<&EventHub>,
    ) -> Result<()> {
        if batch.is_empty() {
            return Ok(());
        }

        for (_global_idx, path) in batch {
            let p_clone = path.clone();
            let _ = tokio::task::spawn_blocking(move || {
                let mut passes = 0;
                while passes < 3 {
                    let boxes = Self::detect_watermarks_offline(&p_clone);
                    if boxes.is_empty() {
                        break;
                    }
                    if Self::remove_watermarks_from_file(&p_clone, &boxes).is_err() {
                        break;
                    }
                    passes += 1;
                }
            })
            .await;
        }

        let done = completed_counter.fetch_add(batch.len(), AtomicOrdering::SeqCst) + batch.len();
        if let Some(hub) = event_hub {
            hub.emit(
                "crop:watermark_progress",
                serde_json::json!({
                    "completed": done.min(total),
                    "total": total,
                    "percent": if total > 0 { ((done.min(total) as f32 / total as f32) * 100.0).round() as u32 } else { 100 }
                }),
            );
        }

        Ok(())
    }

    /// Thuật toán Computer Vision offline phát hiện vùng logo / watermark:
    /// - Quét mép viền trên (top margin: y = 0..6%) và mép viền dưới (bottom margin: y = 94%..100%).
    /// - Quét 4 góc (corners: 60x200px) nơi các nhóm dịch hay đóng dấu tem logo web (e.g. TruyenQQ, NetTruyen, Baobao).
    /// - Nhận diện dải viền credit dán đè ở đáy trang hoặc đầu trang.
    pub fn detect_watermarks_offline(image_path: &Path) -> Vec<[u32; 4]> {
        let img = match image::open(image_path) {
            Ok(im) => im,
            Err(_) => return Vec::new(),
        };

        let (width, height) = img.dimensions();
        if width < 100 || height < 100 {
            return Vec::new();
        }

        let mut boxes: Vec<[u32; 4]> = Vec::new();

        // 1. Quét góc dưới bên phải (bottom-right stamp logo: thường rộng 15-28% width, cao 30-70px)
        let corner_w = (width as f32 * 0.28).clamp(80.0, 300.0) as u32;
        let corner_h = (height as f32 * 0.06).clamp(30.0, 80.0) as u32;
        if width > corner_w && height > corner_h {
            let x0 = width.saturating_sub(corner_w);
            let y0 = height.saturating_sub(corner_h);
            if Self::is_corner_stamp_logo(&img, x0, y0, width, height) {
                let ymin_norm = ((y0 as f32 / height as f32) * 1000.0).round() as u32;
                let xmin_norm = ((x0 as f32 / width as f32) * 1000.0).round() as u32;
                boxes.push([ymin_norm, xmin_norm, 1000, 1000]);
            }
        }

        // 2. Quét khối chữ quảng cáo đa màu / viền nổi bật nằm giữa ảnh (hỗ trợ nhiều banner trên ảnh dài)
        let mid_boxes = Self::detect_mid_page_ad_banner(&img);
        boxes.extend(mid_boxes);

        if !boxes.is_empty() {
            log::info!(
                "watermark_detect: {} box(es) in {:?} ({}x{}): {:?}",
                boxes.len(),
                image_path.file_name().unwrap_or_default(),
                width, height,
                boxes
            );
        }

        boxes
    }

    /// Phát hiện các khối banner quảng cáo nhóm dịch nằm giữa trang.
    /// Kết hợp 2 tín hiệu:
    ///   A) Mật độ cạnh ngang (horizontal edge density) — bắt mọi loại chữ bất kể màu
    ///   B) Mật độ pixel quảng cáo đặc trưng (đỏ YouTube, cam TruyenQQ) — tín hiệu phụ boost
    /// Dải Y liên tục có edge density cao + đều đặn + chiều rộng trải >40% width = banner.
    fn detect_mid_page_ad_banner(img: &DynamicImage) -> Vec<[u32; 4]> {
        let (w, h) = img.dimensions();
        if w < 200 || h < 200 {
            return Vec::new();
        }

        let step_x = (w / 200).max(1) as usize;
        let samples_per_row = ((w as usize).saturating_sub(1)) / step_x;
        if samples_per_row < 10 {
            return Vec::new();
        }

        // Tính edge density + ad-color density cho mỗi hàng
        let mut row_edge = vec![0u32; h as usize];
        let mut row_ad_color = vec![0u32; h as usize];

        for y in 0..h {
            let mut edges = 0u32;
            let mut ad_px = 0u32;
            let mut prev_lum: Option<i32> = None;

            for x in (0..w).step_by(step_x) {
                let p = img.get_pixel(x, y);
                let (r, g, b) = (p[0] as i32, p[1] as i32, p[2] as i32);
                let lum = (r * 77 + g * 150 + b * 29) >> 8; // fast grayscale

                // Cạnh ngang: chênh lệch luminance giữa 2 sample liền kề
                if let Some(pl) = prev_lum {
                    if (lum - pl).abs() > 40 {
                        edges += 1;
                    }
                }
                prev_lum = Some(lum);

                // Màu quảng cáo đặc trưng (tín hiệu phụ)
                let is_ad_red = r > 150 && b < 100 && g < 100;
                let is_ad_orange = r > 190 && g > 85 && g < 165 && b < 60;
                if is_ad_red || is_ad_orange {
                    ad_px += 1;
                }
            }
            row_edge[y as usize] = edges;
            row_ad_color[y as usize] = ad_px;
        }

        // Ngưỡng: hàng "có nhiều cạnh" = edge > 8% số sample (text có rất nhiều chuyển đổi sáng/tối)
        let edge_thresh = (samples_per_row as f32 * 0.08).max(3.0) as u32;

        // Tìm dải Y liên tục có edge density cao
        // Cho phép gap lên đến 12px (khoảng cách giữa các dòng chữ quảng cáo)
        struct Candidate {
            y_start: usize,
            y_end: usize,
            total_edge: usize,
            total_ad_color: usize,
            high_edge_rows: usize,
            gap_budget: i32,
        }

        // Nhóm các hàng có chứa pixel màu quảng cáo đặc trưng (đỏ YouTube, cam TruyenQQ)
        // Khoảng cách tối đa giữa các dòng chữ quảng cáo là 20px
        let max_gap = 20;
        let mut candidates: Vec<Candidate> = Vec::new();
        let mut cur: Option<Candidate> = None;

        for y in 0..h as usize {
            // Hàng chữ quảng cáo phải có mật độ màu đậm đặc (>= 4 samples, tương đương >= 16px thật)
            // Tránh nhận nhầm tia lửa, bụi đỏ 1-2px của cảnh chiến đấu làm kéo dài khối hàng ngàn pixel
            let has_ad_color = row_ad_color[y] >= 4;

            match cur.as_mut() {
                Some(c) => {
                    if has_ad_color {
                        c.y_end = y + 1;
                        c.total_edge += row_edge[y] as usize;
                        c.total_ad_color += row_ad_color[y] as usize;
                        if row_edge[y] >= edge_thresh { c.high_edge_rows += 1; }
                        c.gap_budget = max_gap;
                    } else {
                        c.gap_budget -= 1;
                        if c.gap_budget < 0 {
                            candidates.push(cur.take().unwrap());
                        } else {
                            c.y_end = y + 1;
                            c.total_edge += row_edge[y] as usize;
                            if row_edge[y] >= edge_thresh { c.high_edge_rows += 1; }
                        }
                    }
                }
                None => {
                    if has_ad_color {
                        cur = Some(Candidate {
                            y_start: y,
                            y_end: y + 1,
                            total_edge: row_edge[y] as usize,
                            total_ad_color: row_ad_color[y] as usize,
                            high_edge_rows: if row_edge[y] >= edge_thresh { 1 } else { 0 },
                            gap_budget: max_gap,
                        });
                    }
                }
            }
        }
        if let Some(c) = cur.take() {
            candidates.push(c);
        }

        let mut results: Vec<[u32; 4]> = Vec::new();

        for c in &candidates {
            // Cắt tỉa các hàng biên đầu/cuối có cạnh thấp (tránh ăn lan vào áo/quần màu đỏ của nhân vật)
            let mut s = c.y_start;
            let mut e = c.y_end;
            while s < e && row_edge[s] < edge_thresh {
                s += 1;
            }
            while e > s && row_edge[e - 1] < edge_thresh {
                e -= 1;
            }
            let span = e.saturating_sub(s);
            // Dải chữ quảng cáo nhóm dịch thường từ 25px đến 360px
            if span < 25 || span > 360 {
                continue;
            }
            // Phải có ít nhất 6 hàng edge cao
            if c.high_edge_rows < 6 {
                continue;
            }

            let total_edge: usize = row_edge[s..e].iter().map(|&v| v as usize).sum();
            let total_ad_color: usize = row_ad_color[s..e].iter().map(|&v| v as usize).sum();
            let avg_edge = total_edge as f32 / span as f32;
            let ad_color_density = total_ad_color as f32 / span as f32;

            // Chữ quảng cáo viền đen/trắng tạo ra mật độ chuyển đổi cạnh rõ ràng (avg_edge >= 18)
            if avg_edge < 18.0 {
                continue;
            }

            // Mật độ màu quảng cáo đặc trưng (đỏ YouTube, cam TruyenQQ) phải tập trung đậm đặc
            if total_ad_color < 350 || ad_color_density < 4.0 {
                continue;
            }

            // Mở rộng biên Y để phủ hết dòng chữ phụ xung quanh
            let pad_y = 12usize;
            let safe_y0 = s.saturating_sub(pad_y);
            let safe_y1 = (e + pad_y).min(h as usize);

            // Xác nhận: quét biên X trong dải → text phải trải rộng >40% width
            let mut min_edge_x = w;
            let mut max_edge_x = 0u32;

            for y in safe_y0..safe_y1 {
                let mut prev_lum: Option<i32> = None;
                for x in 0..w {
                    let p = img.get_pixel(x, y as u32);
                    let lum = (p[0] as i32 * 77 + p[1] as i32 * 150 + p[2] as i32 * 29) >> 8;
                    if let Some(pl) = prev_lum {
                        if (lum - pl).abs() > 50 {
                            if x < min_edge_x { min_edge_x = x; }
                            if x > max_edge_x { max_edge_x = x; }
                        }
                    }
                    prev_lum = Some(lum);
                }
            }

            // Banner phải trải rộng ít nhất 40% width
            let width_spread = max_edge_x.saturating_sub(min_edge_x);
            if max_edge_x <= min_edge_x || width_spread < (w * 40 / 100) {
                continue;
            }

            let pad_x = 12u32;
            let safe_x0 = min_edge_x.saturating_sub(pad_x);
            let safe_x1 = (max_edge_x + pad_x).min(w);

            let ymin_norm = ((safe_y0 as f32 / h as f32) * 1000.0).round() as u32;
            let ymax_norm = ((safe_y1 as f32 / h as f32) * 1000.0).round() as u32;
            let xmin_norm = ((safe_x0 as f32 / w as f32) * 1000.0).round() as u32;
            let xmax_norm = ((safe_x1 as f32 / w as f32) * 1000.0).round() as u32;

            log::info!(
                "detect_mid_page_ad_banner: found ad banner y={}..{} (norm {}-{}), x={}..{} (norm {}-{}), span={}px, ad_colors={}, avg_edge={:.1}",
                safe_y0, safe_y1, ymin_norm, ymax_norm, safe_x0, safe_x1, xmin_norm, xmax_norm, span, c.total_ad_color, avg_edge
            );

            results.push([ymin_norm, xmin_norm, ymax_norm, xmax_norm]);
        }

        results
    }

    /// Kiểm tra xem góc ảnh có đóng dấu con dấu watermark hay không
    fn is_corner_stamp_logo(img: &DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) -> bool {
        let w = x1.saturating_sub(x0);
        let h = y1.saturating_sub(y0);
        if w < 30 || h < 20 {
            return false;
        }

        // Logo thường có mật độ cạnh sắc nét (high gradient/contrast) trên nền tương đối phẳng
        let mut edge_count = 0u32;
        let mut total_checked = 0u32;

        for y in y0..(y1.saturating_sub(1)) {
            for x in x0..(x1.saturating_sub(1)) {
                total_checked += 1;
                let p1 = img.get_pixel(x, y);
                let p2 = img.get_pixel(x + 1, y);
                let diff = (p1[0] as i32 - p2[0] as i32).abs()
                    + (p1[1] as i32 - p2[1] as i32).abs()
                    + (p1[2] as i32 - p2[2] as i32).abs();
                if diff > 100 {
                    edge_count += 1;
                }
            }
        }

        if total_checked == 0 {
            return false;
        }

        let edge_ratio = edge_count as f32 / total_checked as f32;
        // Mật độ viền chữ watermark trong góc thường từ 10% đến 40%
        edge_ratio >= 0.12 && edge_ratio <= 0.45
    }

    /// Xóa watermark trên 1 file ảnh theo danh sách bounding box bằng Delogo/Telea inpaint.
    /// Không thay đổi kích thước ảnh — chỉ xóa nội dung chữ/logo tại chỗ.
    pub fn remove_watermarks_from_file(
        image_path: &Path,
        boxes: &[[u32; 4]], // danh sách [ymin, xmin, ymax, xmax] 0..1000
    ) -> Result<()> {
        if boxes.is_empty() {
            return Ok(());
        }

        let mut img = image::open(image_path)?;
        let (width, height) = img.dimensions();

        for b in boxes {
            let ymin = b[0];
            let xmin = b[1];
            let ymax = b[2];
            let xmax = b[3];

            let x0 = ((xmin as f32 / 1000.0) * width as f32).floor() as u32;
            let y0 = ((ymin as f32 / 1000.0) * height as f32).floor() as u32;
            let x1 = ((xmax as f32 / 1000.0) * width as f32).ceil().min(width as f32) as u32;
            let y1 = ((ymax as f32 / 1000.0) * height as f32).ceil().min(height as f32) as u32;

            if x1 <= x0 || y1 <= y0 {
                continue;
            }

            let pad = 6u32;
            let rect_x0 = x0.saturating_sub(pad);
            let rect_y0 = y0.saturating_sub(pad);
            let rect_x1 = (x1 + pad).min(width);
            let rect_y1 = (y1 + pad).min(height);

            Self::delogo_region(&mut img, rect_x0, rect_y0, rect_x1, rect_y1);
        }

        img.save(image_path)?;
        Ok(())
    }

    /// Delogo vùng box: Áp dụng trực tiếp thuật toán Telea Inpainting (CV Telea FMM)
    /// Xóa chữ/logo và nội suy làm mượt màu nền tự nhiên, không cắt bớt ảnh
    pub fn delogo_region(
        img: &mut DynamicImage,
        x0: u32,
        y0: u32,
        x1: u32,
        y1: u32,
    ) {
        let (img_w, img_h) = img.dimensions();
        let w = x1.saturating_sub(x0);
        let h = y1.saturating_sub(y0);
        if w == 0 || h == 0 || x0 >= img_w || y0 >= img_h {
            return;
        }

        Self::inpaint_telea(img, x0, y0, x1.min(img_w), y1.min(img_h), 5);
    }

    /// Thuật toán Telea Inpainting (Alexandru Telea, 2004 - Fast Marching Method)
    pub fn inpaint_telea(
        img: &mut DynamicImage,
        x0: u32,
        y0: u32,
        x1: u32,
        y1: u32,
        radius: i32,
    ) {
        let (img_w, img_h) = img.dimensions();
        let roi_w = (x1.saturating_sub(x0)) as usize;
        let roi_h = (y1.saturating_sub(y0)) as usize;

        if roi_w == 0 || roi_h == 0 {
            return;
        }

        const KNOWN: u8 = 0;
        const BAND: u8 = 1;
        const INSIDE: u8 = 2;

        // 1. Nhận diện các pixel nét chữ/logo (Text stroke mask) trong ROI:
        // Chữ quảng cáo có màu đỏ, cam, trắng, hoặc viền đen bao quanh chữ.
        // Chỉ inpaint các pixel nét chữ, giữ nguyên 100% nền tranh, họa tiết áo nhân vật.
        let mut is_text = vec![vec![false; roi_w]; roi_h];
        let mut core_text = vec![vec![false; roi_w]; roi_h];
        let mut text_count = 0usize;

        for ry in 0..roi_h {
            for rx in 0..roi_w {
                let px = img.get_pixel(x0 + rx as u32, y0 + ry as u32);
                let (r, g, b) = (px[0] as i32, px[1] as i32, px[2] as i32);

                let is_white = r > 200 && g > 200 && b > 200;
                let is_red = r > 160 && g < 75 && b < 75;
                let is_orange = r > 180 && g > 75 && g < 175 && b < 65;
                let is_yellow = r > 190 && g > 180 && b < 80;

                if is_white || is_red || is_orange || is_yellow {
                    core_text[ry][rx] = true;
                    is_text[ry][rx] = true;
                    text_count += 1;
                }
            }
        }

        // Bổ sung viền đen (black stroke < 55) bao quanh các chữ
        let total_pixels = roi_w * roi_h;
        let use_text_mask = text_count > 50 && text_count < (total_pixels * 90 / 100);

        if use_text_mask {
            for ry in 0..roi_h {
                for rx in 0..roi_w {
                    let px = img.get_pixel(x0 + rx as u32, y0 + ry as u32);
                    let is_black = px[0] < 55 && px[1] < 55 && px[2] < 55;
                    if is_black {
                        let mut near_core = false;
                        for dy in -2..=2 {
                            for dx in -2..=2 {
                                let ny = ry as i32 + dy;
                                let nx = rx as i32 + dx;
                                if ny >= 0 && ny < roi_h as i32 && nx >= 0 && nx < roi_w as i32 {
                                    if core_text[ny as usize][nx as usize] {
                                        near_core = true;
                                        break;
                                    }
                                }
                            }
                            if near_core { break; }
                        }
                        if near_core {
                            is_text[ry][rx] = true;
                        }
                    }
                }
            }
        }

        let mut flags = vec![vec![INSIDE; roi_w]; roi_h];
        let mut dist = vec![vec![f32::INFINITY; roi_w]; roi_h];

        #[derive(Copy, Clone, PartialEq)]
        struct HeapItem {
            d: f32,
            x: usize,
            y: usize,
        }

        impl Eq for HeapItem {}
        impl PartialOrd for HeapItem {
            fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
                other.d.partial_cmp(&self.d).or(Some(Ordering::Equal))
            }
        }
        impl Ord for HeapItem {
            fn cmp(&self, other: &Self) -> Ordering {
                self.partial_cmp(other).unwrap_or(Ordering::Equal)
            }
        }

        let mut heap = BinaryHeap::new();

        if use_text_mask {
            // Chỉ inpaint các pixel nét chữ, các pixel nền xung quanh là KNOWN
            for ry in 0..roi_h {
                for rx in 0..roi_w {
                    if !is_text[ry][rx] {
                        flags[ry][rx] = KNOWN;
                        dist[ry][rx] = 0.0;
                    }
                }
            }

            for ry in 0..roi_h {
                for rx in 0..roi_w {
                    if flags[ry][rx] == KNOWN {
                        let mut touches_inside = false;
                        for &(dx, dy) in &[(-1i32, 0i32), (1, 0), (0, -1), (0, 1)] {
                            let ny = ry as i32 + dy;
                            let nx = rx as i32 + dx;
                            if ny >= 0 && ny < roi_h as i32 && nx >= 0 && nx < roi_w as i32 {
                                if flags[ny as usize][nx as usize] == INSIDE {
                                    touches_inside = true;
                                    break;
                                }
                            }
                        }
                        if touches_inside {
                            flags[ry][rx] = BAND;
                            heap.push(HeapItem { d: 0.0, x: rx, y: ry });
                        }
                    }
                }
            }
        } else {
            // Không nhận diện được mask chữ riêng -> lan truyền từ 4 viền chữ nhật
            for ry in 0..roi_h {
                for rx in 0..roi_w {
                    let is_edge = rx == 0 || ry == 0 || rx == roi_w - 1 || ry == roi_h - 1;
                    if is_edge {
                        flags[ry][rx] = BAND;
                        dist[ry][rx] = 0.0;
                        heap.push(HeapItem { d: 0.0, x: rx, y: ry });
                    }
                }
            }
        }

        let neighbors: [(i32, i32); 4] = [(-1, 0), (1, 0), (0, -1), (0, 1)];

        while let Some(HeapItem { d: current_d, x: rx, y: ry }) = heap.pop() {
            if flags[ry][rx] == KNOWN {
                continue;
            }
            flags[ry][rx] = KNOWN;

            let gx = x0 + rx as u32;
            let gy = y0 + ry as u32;

            let mut sum_r = 0.0f32;
            let mut sum_g = 0.0f32;
            let mut sum_b = 0.0f32;
            let mut sum_w = 0.0f32;

            // Tính gradient an toàn, phòng chống triệt để NaN do Infinity
            let grad_x = if rx > 0 && rx + 1 < roi_w {
                let d_next = dist[ry][rx + 1];
                let d_prev = dist[ry][rx - 1];
                if d_next.is_finite() && d_prev.is_finite() {
                    (d_next - d_prev) * 0.5
                } else if d_next.is_finite() {
                    d_next - current_d
                } else if d_prev.is_finite() {
                    current_d - d_prev
                } else {
                    0.0
                }
            } else {
                0.0
            };

            let grad_y = if ry > 0 && ry + 1 < roi_h {
                let d_next = dist[ry + 1][rx];
                let d_prev = dist[ry - 1][rx];
                if d_next.is_finite() && d_prev.is_finite() {
                    (d_next - d_prev) * 0.5
                } else if d_next.is_finite() {
                    d_next - current_d
                } else if d_prev.is_finite() {
                    current_d - d_prev
                } else {
                    0.0
                }
            } else {
                0.0
            };

            let grad_len = (grad_x * grad_x + grad_y * grad_y).sqrt();

            for dy in -radius..=radius {
                for dx in -radius..=radius {
                    if dx == 0 && dy == 0 {
                        continue;
                    }
                    let n_rx = rx as i32 + dx;
                    let n_ry = ry as i32 + dy;

                    let (is_known, n_gx, n_gy, n_d) = if n_rx >= 0
                        && n_rx < roi_w as i32
                        && n_ry >= 0
                        && n_ry < roi_h as i32
                    {
                        let urx = n_rx as usize;
                        let ury = n_ry as usize;
                        if flags[ury][urx] == KNOWN {
                            (true, x0 + urx as u32, y0 + ury as u32, dist[ury][urx])
                        } else {
                            (false, 0, 0, 0.0)
                        }
                    } else {
                        let n_gx = (gx as i32 + dx).clamp(0, img_w as i32 - 1) as u32;
                        let n_gy = (gy as i32 + dy).clamp(0, img_h as i32 - 1) as u32;
                        (true, n_gx, n_gy, 0.0)
                    };

                    if is_known && n_gx < img_w && n_gy < img_h {
                        let px = img.get_pixel(n_gx, n_gy);
                        let rx_diff = dx as f32;
                        let ry_diff = dy as f32;
                        let dist_sq = rx_diff * rx_diff + ry_diff * ry_diff;
                        let dist_val = dist_sq.sqrt();
                        if dist_val < 0.001 {
                            continue;
                        }

                        let dir_dot = if grad_len > 0.001 {
                            (rx_diff * grad_x + ry_diff * grad_y).abs() / (dist_val * grad_len)
                        } else {
                            0.0
                        };
                        let diff_d = if n_d.is_finite() { (dist_val - n_d).abs() } else { 0.0 };
                        let weight = (dir_dot + 0.1) / (dist_sq * (1.0 + diff_d));

                        sum_r += px[0] as f32 * weight;
                        sum_g += px[1] as f64 as f32 * weight;
                        sum_b += px[2] as f32 * weight;
                        sum_w += weight;
                    }
                }
            }

            if sum_w > 0.0 {
                let r = (sum_r / sum_w).clamp(0.0, 255.0) as u8;
                let g = (sum_g / sum_w).clamp(0.0, 255.0) as u8;
                let b = (sum_b / sum_w).clamp(0.0, 255.0) as u8;
                let orig_a = if gx < img_w && gy < img_h { img.get_pixel(gx, gy)[3] } else { 255 };
                if gx < img_w && gy < img_h {
                    img.put_pixel(gx, gy, Rgba([r, g, b, orig_a]));
                }
            }

            for &(nx, ny) in &neighbors {
                let n_rx = rx as i32 + nx;
                let n_ry = ry as i32 + ny;
                if n_rx >= 0 && n_rx < roi_w as i32 && n_ry >= 0 && n_ry < roi_h as i32 {
                    let urx = n_rx as usize;
                    let ury = n_ry as usize;
                    if flags[ury][urx] == INSIDE {
                        flags[ury][urx] = BAND;
                        let next_d = current_d + 1.0;
                        dist[ury][urx] = next_d;
                        heap.push(HeapItem {
                            d: next_d,
                            x: urx,
                            y: ury,
                        });
                    }
                }
            }
        }
    }
}
