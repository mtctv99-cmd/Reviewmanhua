use crate::events::EventHub;
use crate::image_workflow::{CroppedFrame, DownloadCropFile};
use crate::narration_v2::router::TierTarget;
use anyhow::{anyhow, Result};
use base64::Engine;
use futures_util::stream::StreamExt;
use image::{DynamicImage, GenericImage, GenericImageView, Rgba};
use serde::{Deserialize, Serialize};
use std::cmp::Ordering;
use std::collections::BinaryHeap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering as AtomicOrdering};
use std::sync::Arc;
use std::time::Duration;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WatermarkBox {
    pub image_index: usize, // 1-based index
    #[serde(default)]
    pub file_name: String,
    pub label: Option<String>,
    pub box_2d: [u32; 4], // [ymin, xmin, ymax, xmax] 0..1000
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WatermarkScanResult {
    #[serde(default)]
    pub watermarks: Vec<WatermarkBox>,
}

pub struct WatermarkService {
    client: reqwest::Client,
    targets: Vec<TierTarget>,
}

impl WatermarkService {
    pub fn new_with_targets(targets: Vec<TierTarget>) -> Self {
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(120))
            .pool_max_idle_per_host(16)
            .tcp_nodelay(true)
            .build()
            .unwrap_or_default();

        Self { client, targets }
    }

    pub fn new(api_url: String, api_key: String, model: String) -> Self {
        let label = format!("watermark/{}", if model.is_empty() { "gemini-2.0-flash" } else { &model });
        let target = TierTarget { provider_id: String::new(),
            label,
            base_url: api_url,
            api_key,
            model,
        };
        Self::new_with_targets(vec![target])
    }

    /// Quét và xóa watermark trực tiếp trên danh sách file ảnh gốc của dải truyện (chạy ngầm trong lúc preview)
    pub async fn process_and_clean_files(
        &self,
        files: &[DownloadCropFile],
        event_hub: Option<&EventHub>,
    ) -> Result<()> {
        if files.is_empty() || self.targets.is_empty() {
            return Ok(());
        }

        let total = files.len();
        let all_pairs: Vec<(usize, PathBuf)> = files
            .iter()
            .enumerate()
            .map(|(i, f)| (i + 1, PathBuf::from(&f.path)))
            .collect();
        let chunks: Vec<Vec<(usize, PathBuf)>> = all_pairs.chunks(4).map(|c| c.to_vec()).collect();

        let completed_counter = Arc::new(AtomicUsize::new(0));

        let stream = futures_util::stream::iter(chunks.into_iter().map(|chunk: Vec<(usize, PathBuf)>| {
            let completed_counter = Arc::clone(&completed_counter);
            async move {
                let batch_res = self.detect_watermarks_batch(&chunk).await;

                match batch_res {
                    Ok(watermarks) => {
                        for (batch_idx, (_global_idx, path)) in chunk.iter().enumerate() {
                            let current_batch_1based = batch_idx + 1;
                            let boxes: Vec<[u32; 4]> = watermarks
                                .iter()
                                .filter(|w| w.image_index == current_batch_1based)
                                .map(|w| w.box_2d)
                                .collect();

                            if !boxes.is_empty() {
                                let _ = Self::remove_watermarks_from_file(path, &boxes);
                            }
                        }
                    }
                    Err(e) => {
                        log::warn!("[Watermark] Lỗi quét batch watermark file gốc: {}", e);
                    }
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

        stream.buffer_unordered(2).collect::<Vec<()>>().await;

        Ok(())
    }

    /// Quét và xóa watermark cho toàn bộ danh sách frame đã cắt (xử lý song song concurrency=2)
    pub async fn process_and_clean_frames(
        &self,
        frames: &[CroppedFrame],
        event_hub: Option<&EventHub>,
    ) -> Result<()> {
        if frames.is_empty() || self.targets.is_empty() {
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
                let batch_res = self.detect_watermarks_batch(&chunk).await;

                match batch_res {
                    Ok(watermarks) => {
                        // Ánh xạ watermark theo index trong batch (1..=chunk.len())
                        for (batch_idx, (_global_idx, path)) in chunk.iter().enumerate() {
                            let current_batch_1based = batch_idx + 1;
                            let boxes: Vec<[u32; 4]> = watermarks
                                .iter()
                                .filter(|w| w.image_index == current_batch_1based)
                                .map(|w| w.box_2d)
                                .collect();

                            if !boxes.is_empty() {
                                let _ = Self::remove_watermarks_from_file(path, &boxes);
                            }
                        }
                    }
                    Err(e) => {
                        log::warn!("[Watermark] Lỗi quét batch watermark: {}", e);
                    }
                }

                let done = completed_counter.fetch_add(chunk.len(), AtomicOrdering::SeqCst) + chunk.len();
                if let Some(hub) = event_hub {
                    hub.emit(
                        "crop:watermark_progress",
                        serde_json::json!({
                            "completed": done.min(total),
                            "total": total,
                            "percent": ((done.min(total) as f32 / total as f32) * 100.0).round() as u32
                        }),
                    );
                }
            }
        }));

        stream.buffer_unordered(2).collect::<Vec<()>>().await;

        Ok(())
    }

    /// Quét và xóa watermark cho 1 batch duy nhất (tối đa 4 ảnh) vừa cắt xong, cập nhật tiến độ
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

        let first_idx = batch.first().map(|(i, _)| *i).unwrap_or(0);
        let last_idx = batch.last().map(|(i, _)| *i).unwrap_or(0);
        use std::io::Write;
        println!("[MK STUDIO WATERMARK] 🤖 Đang dùng AI Vision quét xóa logo batch {} ảnh (frame {}..{})", batch.len(), first_idx, last_idx);
        let _ = std::io::stdout().flush();

        let batch_res = self.detect_watermarks_batch(batch).await;

        match batch_res {
            Ok(watermarks) => {
                let mut found_count = 0;
                for (batch_idx, (_global_idx, path)) in batch.iter().enumerate() {
                    let current_batch_1based = batch_idx + 1;
                    let boxes: Vec<[u32; 4]> = watermarks
                        .iter()
                        .filter(|w| w.image_index == current_batch_1based)
                        .map(|w| w.box_2d)
                        .collect();

                    if !boxes.is_empty() {
                        found_count += boxes.len();
                        let _ = Self::remove_watermarks_from_file(path, &boxes);
                    }
                }
                println!("[MK STUDIO WATERMARK] ✨ Đã xóa thành công {} vị trí logo trong batch", found_count);
                let _ = std::io::stdout().flush();
            }
            Err(e) => {
                println!("[MK STUDIO WATERMARK] ⚠️ Lỗi quét batch watermark: {}", e);
                let _ = std::io::stdout().flush();
            }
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

        tokio::time::sleep(Duration::from_millis(600)).await;
        Ok(())
    }

    /// Quét phát hiện watermark trên 1 batch ảnh (tối đa 4 ảnh/batch) với cơ chế Multi-tier Fallback
    pub async fn detect_watermarks_batch(
        &self,
        images: &[(usize, PathBuf)], // (index, path)
    ) -> Result<Vec<WatermarkBox>> {
        if images.is_empty() {
            return Ok(Vec::new());
        }

        let n_imgs = images.len();
        let mut content = Vec::new();
        let prompt_text = format!(
            "Analyze these comic/manhwa pages (Images 1 to {n_imgs} in order).\nStrictly detect ONLY:\n1. Scanlation team logos, badges, or mascot icons.\n2. Website URLs, domain names (e.g., .com, .net, .org, .to), or discord/social links.\n3. Translator/Editor credit stamps.\n\nCRITICAL RULES:\n- DO NOT touch speech bubbles, character dialogs, narration boxes, or story text.\n- DO NOT touch comic sound effects (SFX, onomatopoeia, fight sounds).\n- DO NOT touch background artwork or character drawings.\n- Focus heavily on borders, top/bottom margins, and corners where logos typically sit.\n- Coordinates must cover the ENTIRE logo/badge including any outer drop-shadow or border.\n\nFor each detected item, return:\n- image_index: 1-based index (1 to {n_imgs} matching the provided image order)\n- file_name: name of the image\n- label: description of watermark/logo\n- box_2d: [ymin, xmin, ymax, xmax] normalized coordinates in range 0..1000 (0 is top/left, 1000 is bottom/right).\n\nIf no watermarks exist, return empty array [].\nReturn ONLY valid JSON format:\n{{\n  \"watermarks\": [\n    {{\"image_index\": 1, \"file_name\": \"...\", \"label\": \"...\", \"box_2d\": [ymin, xmin, ymax, xmax]}}\n  ]\n}}"
        );
        content.push(serde_json::json!({
            "type": "text",
            "text": prompt_text
        }));

        for (_idx, path) in images {
            let p_clone = path.clone();
            let b64_res = tokio::task::spawn_blocking(move || -> Result<String> {
                let img = image::open(&p_clone)?;
                let (w, h) = (img.width(), img.height());
                let resized = if h > 1280 || w > 1280 {
                    img.resize(1280, 1280, image::imageops::FilterType::Triangle)
                } else {
                    img
                };
                let mut buf = std::io::Cursor::new(Vec::new());
                resized.write_to(&mut buf, image::ImageFormat::Jpeg)?;
                Ok(base64::engine::general_purpose::STANDARD.encode(buf.into_inner()))
            })
            .await;

            if let Ok(Ok(b64)) = b64_res {
                content.push(serde_json::json!({
                    "type": "image_url",
                    "image_url": {
                        "url": format!("data:image/jpeg;base64,{}", b64)
                    }
                }));
            }
        }

        let mut last_err = anyhow!("Không có target AI Vision xóa watermark hợp lệ");

        for (target_idx, target) in self.targets.iter().enumerate() {
            if target.base_url.trim().is_empty() {
                continue;
            }

            let endpoint = if target.base_url.ends_with("/chat/completions") {
                target.base_url.clone()
            } else {
                format!("{}/chat/completions", target.base_url.trim_end_matches('/'))
            };

            let model_name = if target.model.trim().is_empty() {
                "gemini-2.0-flash".to_string()
            } else {
                target.model.clone()
            };

            let mut attempts = 0;
            while attempts < 3 {
                attempts += 1;
                let mut req = self
                    .client
                    .post(&endpoint)
                    .header("Content-Type", "application/json")
                    .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36");

                if !target.api_key.trim().is_empty() {
                    req = req.header("Authorization", format!("Bearer {}", target.api_key.trim()));
                }

                let res_result = req
                    .json(&serde_json::json!({
                        "model": model_name,
                        "stream": false,
                        "messages": [
                            {
                                "role": "user",
                                "content": &content
                            }
                        ]
                    }))
                    .send()
                    .await;

                match res_result {
                    Ok(res) => {
                        let status = res.status();
                        if status.is_success() {
                            if let Ok(res_json) = res.json::<serde_json::Value>().await {
                                let raw_text = res_json["choices"][0]["message"]["content"]
                                    .as_str()
                                    .unwrap_or("")
                                    .trim();

                                let clean_json = if let Some(start) = raw_text.find("```json") {
                                    let rest = &raw_text[start + 7..];
                                    if let Some(end) = rest.find("```") {
                                        &rest[..end]
                                    } else {
                                        rest
                                    }
                                } else if let Some(start) = raw_text.find("```") {
                                    let rest = &raw_text[start + 3..];
                                    if let Some(end) = rest.find("```") {
                                        &rest[..end]
                                    } else {
                                        rest
                                    }
                                } else {
                                    raw_text
                                };

                                if let Ok(parsed) = serde_json::from_str::<WatermarkScanResult>(clean_json.trim()) {
                                    return Ok(parsed.watermarks);
                                }
                            }
                            last_err = anyhow!("Không parse được JSON kết quả watermark từ AI response");
                            break;
                        } else {
                            let err_text = res.text().await.unwrap_or_default();
                            log::warn!(
                                "[Watermark] Tier {} ({}) model '{}' thất bại HTTP {}: {}",
                                target_idx + 1,
                                target.label,
                                model_name,
                                status,
                                err_text
                            );
                            last_err = anyhow!(
                                "Tier {} ({}) model '{}' thất bại [HTTP {}]: {}",
                                target_idx + 1,
                                target.label,
                                model_name,
                                status,
                                err_text
                            );
                        }
                    }
                    Err(e) => {
                        log::warn!(
                            "[Watermark] Tier {} ({}) kết nối thất bại (lần thử {}/3): {}",
                            target_idx + 1,
                            target.label,
                            attempts,
                            e
                        );
                        last_err = anyhow!("Tier {} ({}) kết nối thất bại: {}", target_idx + 1, target.label, e);
                    }
                }

                if attempts < 3 {
                    tokio::time::sleep(Duration::from_millis(1000)).await;
                }
            }
        }

        Err(last_err)
    }

    /// Xóa watermark trên 1 file ảnh theo danh sách bounding box (dùng thuật toán Telea)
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

            // Đổi từ 0..1000 sang pixel thực
            let x0 = ((xmin as f32 / 1000.0) * width as f32).floor() as u32;
            let y0 = ((ymin as f32 / 1000.0) * height as f32).floor() as u32;
            let x1 = ((xmax as f32 / 1000.0) * width as f32).ceil().min(width as f32) as u32;
            let y1 = ((ymax as f32 / 1000.0) * height as f32).ceil().min(height as f32) as u32;

            if x1 <= x0 || y1 <= y0 {
                continue;
            }

            // Mở rộng thêm 8px xung quanh (padding) để không bao giờ bị sót rìa bóng mờ/viền logo
            let pad = 8u32;
            let rect_x0 = x0.saturating_sub(pad);
            let rect_y0 = y0.saturating_sub(pad);
            let rect_x1 = (x1 + pad).min(width);
            let rect_y1 = (y1 + pad).min(height);

            Self::delogo_region(&mut img, rect_x0, rect_y0, rect_x1, rect_y1);
        }

        img.save(image_path)?;
        Ok(())
    }

    /// Delogo vùng box: Tự động phát hiện nền đơn sắc quanh viền và nội suy màu mượt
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
        if w == 0 || h == 0 {
            return;
        }

        // Lấy mẫu các pixel quanh viền ngoài của bounding box để tính màu nền
        let mut border_pixels: Vec<[u8; 3]> = Vec::new();
        // Cạnh trên & cạnh dưới
        for x in x0..x1 {
            if y0 > 0 {
                let p = img.get_pixel(x, y0 - 1);
                border_pixels.push([p[0], p[1], p[2]]);
            }
            if y1 < img_h {
                let p = img.get_pixel(x, y1);
                border_pixels.push([p[0], p[1], p[2]]);
            }
        }
        // Cạnh trái & cạnh phải
        for y in y0..y1 {
            if x0 > 0 {
                let p = img.get_pixel(x0 - 1, y);
                border_pixels.push([p[0], p[1], p[2]]);
            }
            if x1 < img_w {
                let p = img.get_pixel(x1, y);
                border_pixels.push([p[0], p[1], p[2]]);
            }
        }

        if border_pixels.is_empty() {
            Self::inpaint_telea(img, x0, y0, x1, y1, 5);
            return;
        }

        // Kiểm tra xem viền có phải là nền đồng nhất (trắng/đen/đơn sắc) không
        let mut sum_r = 0u64;
        let mut sum_g = 0u64;
        let mut sum_b = 0u64;
        for p in &border_pixels {
            sum_r += p[0] as u64;
            sum_g += p[1] as u64;
            sum_b += p[2] as u64;
        }
        let total = border_pixels.len() as u64;
        let mean_r = (sum_r / total) as f32;
        let mean_g = (sum_g / total) as f32;
        let mean_b = (sum_b / total) as f32;

        let mut var = 0.0f32;
        for p in &border_pixels {
            let dr = p[0] as f32 - mean_r;
            let dg = p[1] as f32 - mean_g;
            let db = p[2] as f32 - mean_b;
            var += dr * dr + dg * dg + db * db;
        }
        var /= total as f32;

        // Nếu độ biến thiên màu viền thấp (nền đơn sắc, lề truyện tranh, bóng thoại, mép trắng/đen)
        if var < 150.0 {
            let fill_color = Rgba([mean_r.round() as u8, mean_g.round() as u8, mean_b.round() as u8, 255]);
            for y in y0..y1 {
                for x in x0..x1 {
                    img.put_pixel(x, y, fill_color);
                }
            }
        } else {
            // Nền tranh phức tạp: dùng thuật toán Telea FMM inpainting
            Self::inpaint_telea(img, x0, y0, x1, y1, 5);
        }
    }

    /// Thuật toán Telea Inpainting (Alexandru Telea, 2004 - Fast Marching Method)
    /// Lan truyền cấu trúc và màu sắc từ biên ngoài vào trong dọc theo gradient vector.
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
                other.d.partial_cmp(&self.d)
            }
        }
        impl Ord for HeapItem {
            fn cmp(&self, other: &Self) -> Ordering {
                self.partial_cmp(other).unwrap_or(Ordering::Equal)
            }
        }

        let mut heap = BinaryHeap::new();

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

            let mut grad_x = 0.0f32;
            let mut grad_y = 0.0f32;

            if rx > 0 && rx + 1 < roi_w {
                grad_x = (dist[ry][rx + 1] - dist[ry][rx - 1]) * 0.5;
            }
            if ry > 0 && ry + 1 < roi_h {
                grad_y = (dist[ry + 1][rx] - dist[ry - 1][rx]) * 0.5;
            }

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

                        let dir_dot = (rx_diff * grad_x + ry_diff * grad_y).abs() / dist_val;
                        let weight = (dir_dot + 0.1) / (dist_sq * (1.0 + (dist_val - n_d).abs()));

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
                        dist[ury][urx] = current_d + 1.0;
                        heap.push(HeapItem {
                            d: current_d + 1.0,
                            x: urx,
                            y: ury,
                        });
                    }
                }
            }
        }
    }
}
