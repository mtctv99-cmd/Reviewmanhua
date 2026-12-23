use crate::events::EventHub;
use crate::image_workflow::{CroppedFrame, DownloadCropFile};
use anyhow::{anyhow, Result};
use futures_util::stream::StreamExt;
use image::{DynamicImage, GenericImage, GenericImageView, Rgba};
use serde::{Deserialize, Serialize};
use std::cmp::Ordering;
use std::collections::BinaryHeap;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering as AtomicOrdering};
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

/// Một vùng credit phát hiện: box preview + mask bám viền từng chữ để inpaint.
#[derive(Clone, Debug)]
pub struct AdBoxes {
    pub box_2d: [u32; 4],
    /// Box từng đoạn chữ (0..1000); rỗng = dùng nguyên box_2d.
    pub masks: Vec<[u32; 4]>,
    /// Đường viền bám chữ (0..10000) để preview vẽ khung như vẽ tay.
    pub polygon: Vec<[u32; 2]>,
}

/// AI xác nhận từng vùng trước khi xoá: chỉ xoá vùng model nói là credit/QC.
/// Không cấu hình hoặc gọi lỗi → giữ hành vi heuristic cũ.
#[derive(Clone)]
pub struct AiVerifyConfig {
    pub targets: Vec<crate::narration_v2::router::TierTarget>,
    pub timeout_secs: u64,
}

#[derive(Deserialize)]
struct OcrImageResult {
    path: String,
    #[serde(default)]
    words: Vec<OcrWord>,
    #[serde(default)]
    error: Option<String>,
}

/// Rect chuẩn hóa (‰) của banner lặp lại ở cùng vị trí trên nhiều trang.
#[derive(Clone, Copy, Debug)]
struct ChromeRect {
    x0: f32,
    y0: f32,
    x1: f32,
    y1: f32,
}

/// Một dòng chữ vision đánh dấu cần xóa.
#[derive(Debug, Clone)]
pub struct MarkedAdLine {
    pub text: String,
    /// Gợi ý vùng từ vision (0..1000, [ymin,xmin,ymax,xmax]); chỉ dùng khi OCR không khớp.
    pub hint_box: Option<[u32; 4]>,
}

/// Kết quả xóa của một frame.
#[derive(Debug, Clone, Default)]
pub struct FrameCleanOutcome {
    pub cleaned_boxes: usize,
    /// Quote không tìm được vị trí bằng OCR → caller có thể gọi AI fallback lấy vùng.
    pub unresolved: Vec<MarkedAdLine>,
}

#[derive(Debug, Clone)]
struct OcrLineInfo {
    text: String,
    fp: String,
    rect_px: [u32; 4],
    rect_norm: [u32; 4],
    center_norm: (f32, f32),
}

/// Box pixel kèm giới hạn dọc; giữ khoảng cách với thoại qua bước gộp và padding.
struct BoundedAdBox {
    rect_px: [u32; 4], // [y0,x0,y1,x1]
    y_limits: [u32; 2],
}

#[derive(Clone)]
struct FooterLogoSeed {
    /// Pixel coordinates in an 800 px page-width coordinate system: [x0,y0,x1,y1].
    rect_w800: [u32; 4],
    chroma: Vec<bool>,
}

#[derive(Deserialize, Clone)]
struct OcrWord {
    polygon: Vec<[f64; 2]>,
    text: String,
    confidence: f64,
}

/// Dịch vụ làm sạch watermark/logo 100% OFFLINE bằng Computer Vision & Heuristic
/// Không gửi ảnh lên Cloud AI, không tốn token, không lo gián đoạn mạng.
pub struct WatermarkService {}

impl WatermarkService {
    pub fn new() -> Self {
        Self {}
    }

    /// Trả Ok(số vùng chữ/logo đã inpaint); Ok(0) khi OCR chạy bình thường nhưng không
    /// phát hiện chữ/logo quảng cáo nào. Err khi OCR hoặc inpaint worker thiếu/lỗi —
    /// caller KHÔNG được coi trường hợp này là "đã làm sạch thành công".
    fn clean_file_batch(paths: &[PathBuf]) -> Result<usize, String> {
        let ocr_results = Self::ocr_words_for_files(paths)
            .map_err(|e| format!("Không chạy được OCR offline: {e}"))?;
        let mut results: Vec<(PathBuf, Vec<[u32; 4]>)> = Vec::with_capacity(ocr_results.len());
        for image_result in ocr_results {
            let path = PathBuf::from(image_result.path);
            let image = crate::image_workflow::open_image_robust(&path)
                .map_err(|e| format!("Không mở được ảnh OCR {:?}: {e}", path))?;
            let lines = Self::group_ocr_lines(image_result.words);
            let boxes = Self::select_ad_boxes(&image, lines, &[], &[]);
            results.push((path, boxes));
        }
        let total_boxes: usize = results.iter().map(|(_, boxes)| boxes.len()).sum();
        if total_boxes == 0 {
            return Ok(0);
        }
        Self::inpaint_ad_text_with_worker(&results)
            .map_err(|e| format!("Inpaint vùng chữ/logo thất bại: {e}"))?;
        Ok(total_boxes)
    }

    fn ocr_worker_path() -> Option<PathBuf> {
        let name = if cfg!(windows) { "mk-ocr-worker.exe" } else { "mk-ocr-worker" };
        let relative = PathBuf::from("bin/mk-ocr-worker").join(name);
        let mut candidates = Vec::new();
        if let Ok(exe) = std::env::current_exe() {
            if let Some(parent) = exe.parent() {
                candidates.push(parent.join("resources").join(&relative));
                candidates.push(parent.join(&relative));
                if let Some(contents) = parent.parent() {
                    candidates.push(contents.join("Resources").join(&relative));
                }
            }
        }
        candidates.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(&relative));
        candidates.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join(&relative));
        candidates.into_iter().find(|p| p.is_file())
    }

    fn detect_ad_text_with_ocr(paths: &[PathBuf]) -> Result<Vec<(PathBuf, Vec<[u32; 4]>)>> {
        let ocr_results = Self::ocr_words_for_files(paths)?;
        let mut results = Vec::with_capacity(ocr_results.len());
        for image_result in ocr_results {
            let path = PathBuf::from(image_result.path);
            let image = crate::image_workflow::open_image_robust(&path)
                .map_err(|e| anyhow::anyhow!("Không mở được ảnh OCR {:?}: {e}", path))?;
            let lines = Self::group_ocr_lines(image_result.words);
            let boxes = Self::select_ad_boxes(&image, lines, &[], &[]);
            results.push((path, boxes));
        }
        if results.len() != paths.len() {
            anyhow::bail!("OCR trả {} kết quả cho {} ảnh", results.len(), paths.len());
        }
        Ok(results)
    }

    /// Gọi OCR worker, chỉ lấy raw words (không mở ảnh trong caller).
    fn ocr_words_for_files(paths: &[PathBuf]) -> Result<Vec<OcrImageResult>> {
        let worker =
            Self::ocr_worker_path().ok_or_else(|| anyhow::anyhow!("OCR sidecar not found"))?;
        let input_paths: Vec<String> = paths
            .iter()
            .map(|p| p.to_string_lossy().into_owned())
            .collect();
        let payload = serde_json::json!({ "images": input_paths });
        let mut child = crate::process_util::std_cmd_background(worker)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;
        child
            .stdin
            .take()
            .ok_or_else(|| anyhow::anyhow!("OCR stdin unavailable"))?
            .write_all(serde_json::to_string(&payload)?.as_bytes())?;
        let output = child.wait_with_output()?;
        if !output.status.success() {
            anyhow::bail!(
                "OCR worker exited with {}: {}",
                output.status,
                String::from_utf8_lossy(&output.stderr)
            );
        }
        let recognized: Vec<OcrImageResult> = serde_json::from_slice(&output.stdout)?;
        for image_result in &recognized {
            // Một ảnh lỗi decode (file hỏng, định dạng lạ) không được phép làm hỏng
            // cả lô quét 15-20k ảnh — coi như ảnh đó không có chữ và đi tiếp.
            if let Some(error) = &image_result.error {
                log::warn!(
                    "OCR lỗi trên ảnh {:?}: {error} (bỏ qua ảnh này)",
                    image_result.path
                );
            }
        }
        if recognized.len() != paths.len() {
            anyhow::bail!(
                "OCR worker trả {} kết quả cho {} ảnh",
                recognized.len(),
                paths.len()
            );
        }
        Ok(recognized)
    }

    fn inpaint_ad_text_with_worker(results: &[(PathBuf, Vec<[u32; 4]>)]) -> Result<()> {
        let images: Vec<serde_json::Value> = results
            .iter()
            .filter(|(_, boxes)| !boxes.is_empty())
            .map(|(path, boxes)| {
                serde_json::json!({
                    "path": path.to_string_lossy(),
                    "boxes": boxes,
                })
            })
            .collect();
        if images.is_empty() {
            return Ok(());
        }
        let worker =
            Self::ocr_worker_path().ok_or_else(|| anyhow::anyhow!("OCR sidecar not found"))?;
        let payload = serde_json::json!({ "operation": "inpaint", "images": images });
        let mut child = crate::process_util::std_cmd_background(worker)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;
        child
            .stdin
            .take()
            .ok_or_else(|| anyhow::anyhow!("inpaint stdin unavailable"))?
            .write_all(serde_json::to_string(&payload)?.as_bytes())?;
        let output = child.wait_with_output()?;
        if !output.status.success() {
            anyhow::bail!(
                "inpaint worker exited with {}: {}",
                output.status,
                String::from_utf8_lossy(&output.stderr)
            );
        }
        let results: Vec<serde_json::Value> = serde_json::from_slice(&output.stdout)?;
        let mut failed = Vec::new();
        if results.len() != images.len() {
            anyhow::bail!(
                "Inpaint worker trả {} kết quả cho {} ảnh",
                results.len(),
                images.len()
            );
        }
        for result in results {
            if result.get("ok").and_then(|v| v.as_bool()) != Some(true) {
                let error = result
                    .get("error")
                    .and_then(|value| value.as_str())
                    .unwrap_or("unknown inpaint error");
                log::warn!(
                    "OCR inpaint skipped for {:?}: {}",
                    result.get("path"),
                    error
                );
                failed.push(format!("{:?}: {error}", result.get("path")));
            }
        }
        if !failed.is_empty() {
            anyhow::bail!(
                "Inpaint thất bại trên {} ảnh: {}",
                failed.len(),
                failed.join("; ")
            );
        }
        Ok(())
    }

    /// Gom words OCR thành dòng (theo tọa độ), dùng chung cho chọn box và xác định chrome text.
    fn group_ocr_lines(mut words: Vec<OcrWord>) -> Vec<Vec<OcrWord>> {
        words.retain(|w| w.confidence >= 0.55 && w.polygon.len() >= 4 && !w.text.trim().is_empty());
        words.sort_by(|a, b| {
            let ay = a.polygon.iter().map(|p| p[1]).sum::<f64>() / a.polygon.len() as f64;
            let by = b.polygon.iter().map(|p| p[1]).sum::<f64>() / b.polygon.len() as f64;
            ay.partial_cmp(&by).unwrap_or(Ordering::Equal)
        });

        let mut lines: Vec<Vec<OcrWord>> = Vec::new();
        for word in words {
            let cy = word.polygon.iter().map(|p| p[1]).sum::<f64>() / word.polygon.len() as f64;
            let wh = word
                .polygon
                .iter()
                .map(|p| p[1])
                .fold(f64::NEG_INFINITY, f64::max)
                - word
                    .polygon
                    .iter()
                    .map(|p| p[1])
                    .fold(f64::INFINITY, f64::min);
            if let Some(line) = lines.last_mut() {
                let ly = line
                    .iter()
                    .flat_map(|w| w.polygon.iter().map(|p| p[1]))
                    .sum::<f64>()
                    / line.iter().map(|w| w.polygon.len()).sum::<usize>() as f64;
                let line_x1 = line
                    .iter()
                    .flat_map(|w| w.polygon.iter().map(|p| p[0]))
                    .fold(f64::NEG_INFINITY, f64::max);
                let line_x0 = line
                    .iter()
                    .flat_map(|w| w.polygon.iter().map(|p| p[0]))
                    .fold(f64::INFINITY, f64::min);
                let word_x0 = word
                    .polygon
                    .iter()
                    .map(|p| p[0])
                    .fold(f64::INFINITY, f64::min);
                let word_x1 = word
                    .polygon
                    .iter()
                    .map(|p| p[0])
                    .fold(f64::NEG_INFINITY, f64::max);
                let horizontal_gap = if word_x0 > line_x1 {
                    word_x0 - line_x1
                } else if line_x0 > word_x1 {
                    line_x0 - word_x1
                } else {
                    0.0
                };
                // Khoảng cách ngang > 2.5 lần chiều cao chữ thường là 2 vùng khác
                // nhau (ví dụ bóng thoại "CẨM MỒM" cạnh banner credit), không nên
                // gom chung một dòng rồi kéo box quảng cáo nuốt cả lời thoại.
                if (cy - ly).abs() <= (wh * 0.65).max(10.0)
                    && horizontal_gap <= (wh * 2.5).max(40.0)
                {
                    line.push(word);
                    continue;
                }
            }
            lines.push(vec![word]);
        }
        lines
    }

    /// Ưu tiên gọi Vision khi OCR không đủ tin cậy hoặc có bố cục chữ dọc.
    fn ocr_needs_vision_fallback(words: &[OcrWord], image_width: u32, image_height: u32) -> bool {
        let usable: Vec<&OcrWord> = words
            .iter()
            .filter(|word| word.polygon.len() >= 4 && !word.text.trim().is_empty())
            .collect();
        if usable.is_empty() {
            return true;
        }

        let average_confidence =
            usable.iter().map(|word| word.confidence).sum::<f64>() / usable.len() as f64;
        if usable.len() >= 2 && average_confidence < 0.62 {
            return true;
        }

        let mut narrow_vertical = 0usize;
        let mut centers = Vec::with_capacity(usable.len());
        for word in &usable {
            let x0 = word
                .polygon
                .iter()
                .map(|p| p[0])
                .fold(f64::INFINITY, f64::min);
            let x1 = word
                .polygon
                .iter()
                .map(|p| p[0])
                .fold(f64::NEG_INFINITY, f64::max);
            let y0 = word
                .polygon
                .iter()
                .map(|p| p[1])
                .fold(f64::INFINITY, f64::min);
            let y1 = word
                .polygon
                .iter()
                .map(|p| p[1])
                .fold(f64::NEG_INFINITY, f64::max);
            let width = (x1 - x0).max(1.0);
            let height = (y1 - y0).max(1.0);
            if height >= width * 1.35 {
                narrow_vertical += 1;
            }
            centers.push(((x0 + x1) * 0.5, (y0 + y1) * 0.5));
        }
        if narrow_vertical >= 2 {
            return true;
        }

        // Một số OCR trả từng ký tự/dòng rời cho chữ xếp từ trên xuống. Chỉ coi là
        // cột dọc nếu các box thẳng hàng và trải dài đáng kể theo chiều cao trang;
        // tránh kích hoạt AI trên các dòng thoại thông thường trong một bóng nhỏ.
        let x_tolerance = (image_width as f64 * 0.025).max(8.0);
        centers.iter().any(|(x, _)| {
            let mut aligned = 0usize;
            let mut y_min = f64::INFINITY;
            let mut y_max = f64::NEG_INFINITY;
            for (other_x, y) in &centers {
                if (other_x - x).abs() <= x_tolerance {
                    aligned += 1;
                    y_min = y_min.min(*y);
                    y_max = y_max.max(*y);
                }
            }
            aligned >= 4 && y_max - y_min >= image_height as f64 * 0.15
        })
    }

    /// Văn bản chuẩn hóa (thường + bỏ dấu + chỉ chữ/số) để so sánh OCR sai khác dấu cách.
    fn line_fingerprint(text: &str) -> String {
        let lower = text.to_lowercase();
        let folded = Self::fold_vietnamese(&lower);
        folded.chars().filter(|c| c.is_alphanumeric()).collect()
    }

    fn char_bigrams(s: &str) -> std::collections::HashSet<String> {
        let chars: Vec<char> = s.chars().collect();
        (0..chars.len().saturating_sub(1))
            .map(|i| format!("{}{}", chars[i], chars[i + 1]))
            .collect()
    }

    /// Hai fingerprint xem như cùng cụm khi containment bigram >= 0.4 để ăn theo lỗi OCR nặng
    /// (kiểu "TUYEN EUDE THUC HIEN EDI NHON OCH NONGITENGO" vs bản đọc đúng hơn).
    fn fingerprint_matches_cluster(fp: &str, rep_set: &std::collections::HashSet<String>) -> bool {
        let set = Self::char_bigrams(fp);
        let min_len = set.len().min(rep_set.len());
        if min_len == 0 {
            return false;
        }
        let inter = set.intersection(rep_set).count();
        (inter as f32) / (min_len as f32) >= 0.4
    }

    /// Xây tập "chrome text": dòng chữ dài lặp lại gần như nguyên văn (sai khác chút due OCR)
    /// trên nhiều trang — đặc trưng của banner quảng cáo chèn sẵn. Trả về 1 đại diện mỗi cụm.
    /// Ngưỡng: cụm xuất hiện trên >= max(3, total/50) trang và chuỗi >= 10 ký tự.
    /// Xây tập "chrome text": dòng chữ dài lặp lại gần như nguyên văn (sai khác chút do OCR)
    /// Ở CÙNG VÙNG Y trên nhiều trang — đặc trưng banner site chèn sẵn. Trả về 1 đại diện mỗi cụm.
    /// Ngưỡng: cụm xuất hiện trên >= max(3, total/50) trang, chuỗi >= 10 ký tự, y_norm lệch <= 120‰.
    fn build_chrome_texts(
        per_file_line_texts: &[Vec<(String, f32)>],
    ) -> Vec<(String, std::collections::HashSet<String>)> {
        use std::collections::HashSet;
        let total = per_file_line_texts.len();
        if total == 0 {
            return Vec::new();
        }
        let min_files = ((total / 50).max(3)).min(total);
        // Mỗi cụm: fp đại diện + bigram set + số trang + trung bình y_norm (cập nhật dần)
        let mut reps: Vec<String> = Vec::new();
        let mut rep_sets: Vec<HashSet<String>> = Vec::new();
        let mut counts: Vec<usize> = Vec::new();
        let mut y_means: Vec<f32> = Vec::new();
        for lines in per_file_line_texts {
            let mut seen_this_file: HashSet<usize> = HashSet::new();
            for (text, y_norm) in lines {
                let fp = Self::line_fingerprint(text);
                if fp.chars().count() < 10 {
                    continue;
                }
                let mut matched: Option<usize> = None;
                for (idx, rset) in rep_sets.iter().enumerate() {
                    let y_ok = (y_norm - y_means[idx]).abs() <= 120.0;
                    if y_ok && Self::fingerprint_matches_cluster(&fp, rset) {
                        matched = Some(idx);
                        break;
                    }
                }
                match matched {
                    Some(idx) => {
                        if seen_this_file.insert(idx) {
                            counts[idx] += 1;
                            y_means[idx] += (y_norm - y_means[idx]) / counts[idx] as f32;
                        }
                    }
                    None => {
                        rep_sets.push(Self::char_bigrams(&fp));
                        reps.push(fp);
                        counts.push(1);
                        y_means.push(*y_norm);
                        seen_this_file.insert(rep_sets.len() - 1);
                    }
                }
            }
        }
        // Đại diện cụm = fp đầu tiên; trả kèm bigram set để select so fuzzy với OCR lỗi.
        let mut result = Vec::new();
        for (idx, count) in counts.iter().enumerate() {
            if *count >= min_files {
                if let (Some(fp), Some(set)) = (reps.get(idx), rep_sets.get(idx)) {
                    result.push((fp.clone(), set.clone()));
                }
            }
        }
        result
    }

    /// Cụm rect chuẩn hóa (‰) của banner lặp lại ở cùng vị trí trên nhiều trang.
    /// Gom rect theo vị trí: banner template chiếm cùng Rect chuẩn hóa trên >= min_files
    /// trang riêng biệt VÀ chữ bên trong tự-tương-đồng (banner giống nhau qua các trang,
    /// lời thoại thì không). Bất chấp OCR lỗi nhờ bigram containment.
    fn build_chrome_rects(
        per_file_rects: &[Vec<(ChromeRect, String)>],
    ) -> Vec<(ChromeRect, std::collections::HashSet<String>, String)> {
        // TẮT (fail-closed): folder lẫn trang thường + trang-strip dài khiến rect chuẩn hóa
        // trùng khắp nơi → xóa nhầm thoại ở giữa trang. Chỉ bật lại khi có phân biệt
        // page-height thật sự (đọc height gốc) hoặc template pixel hash.
        let _ = per_file_rects;
        let total: usize = 0;
        if total == 0 {
            return Vec::new();
        }
        let min_files = ((total / 30).max(5)).min(total);
        struct Cluster {
            rect: ChromeRect,
            count: usize,
            rep_set: std::collections::HashSet<String>,
            rep_fp: String,
        }
        let mut clusters: Vec<Cluster> = Vec::new();
        for rects in per_file_rects {
            let mut seen_this_file = std::collections::HashSet::new();
            for (r, text) in rects {
                let fp = Self::line_fingerprint(text);
                if fp.chars().count() < 10 {
                    continue;
                }
                let set = Self::char_bigrams(&fp);
                let mut matched: Option<usize> = None;
                for (idx, c) in clusters.iter().enumerate() {
                    let dx = (c.rect.x0 - r.x0).abs().max((c.rect.x1 - r.x1).abs());
                    let dy = (c.rect.y0 - r.y0).abs().max((c.rect.y1 - r.y1).abs());
                    if dx <= 90.0 && dy <= 90.0 {
                        matched = Some(idx);
                        break;
                    }
                }
                match matched {
                    Some(idx) => {
                        if seen_this_file.insert(idx) {
                            let c = &mut clusters[idx];
                            let n = (c.count + 1) as f32;
                            c.rect.x0 = (c.rect.x0 * c.count as f32 + r.x0) / n;
                            c.rect.y0 = (c.rect.y0 * c.count as f32 + r.y0) / n;
                            c.rect.x1 = (c.rect.x1 * c.count as f32 + r.x1) / n;
                            c.rect.y1 = (c.rect.y1 * c.count as f32 + r.y1) / n;
                            c.count += 1;
                        }
                    }
                    None => clusters.push(Cluster {
                        rect: *r,
                        count: 1,
                        rep_set: set.clone(),
                        rep_fp: fp.clone(),
                    }),
                }
            }
        }
        clusters
            .into_iter()
            .filter(|c| c.count >= min_files && (c.rect.x1 - c.rect.x0) >= 300.0)
            .map(|c| (c.rect, c.rep_set, c.rep_fp))
            .collect()
    }

    /// Bounding box pixel của một dòng OCR.
    fn line_bounds(line: &[OcrWord]) -> Option<(u32, u32, u32, u32)> {
        let x0 = line
            .iter()
            .flat_map(|w| w.polygon.iter().map(|p| p[0]))
            .fold(f64::INFINITY, f64::min)
            .max(0.0) as u32;
        let y0 = line
            .iter()
            .flat_map(|w| w.polygon.iter().map(|p| p[1]))
            .fold(f64::INFINITY, f64::min)
            .max(0.0) as u32;
        let x1 = line
            .iter()
            .flat_map(|w| w.polygon.iter().map(|p| p[0]))
            .fold(f64::NEG_INFINITY, f64::max)
            .ceil() as u32;
        let y1 = line
            .iter()
            .flat_map(|w| w.polygon.iter().map(|p| p[1]))
            .fold(f64::NEG_INFINITY, f64::max)
            .ceil() as u32;
        if x1 <= x0 || y1 <= y0 {
            None
        } else {
            Some((x0, y0, x1, y1))
        }
    }

    /// Trang chụp màn hình fanpage Facebook: chỉ nhận câu chữ UI đặc trưng của
    /// Facebook. Không dùng từ chung ("theo dõi", "trang này") vì text hệ thống
    /// trong truyện cũng có thể chứa và sẽ bị xoá oan cả trang.
    fn is_facebook_ad_page(lines: &[Vec<OcrWord>]) -> bool {
        const MARKERS: [&str; 3] = ["searchthispage", "timkiemtrentrang", "sendmessage"];
        let mut hits = 0;
        for line in lines {
            let raw = line
                .iter()
                .map(|w| w.text.as_str())
                .collect::<Vec<_>>()
                .join(" ");
            let folded: String = Self::fold_vietnamese(&raw.to_lowercase())
                .chars()
                .filter(|c| c.is_alphanumeric())
                .collect();
            if MARKERS.iter().any(|m| folded.contains(m)) {
                hits += 1;
            }
        }
        hits >= 1
    }

    /// Nới box ngang theo đúng dải chữ (viền trắng/chữ đỏ) trong khoảng y của box.
    /// Dùng cho banner credit: OCR sót nửa dòng thì vẫn xoá trọn câu, còn hai bên
    /// không có chữ thì dừng lại, không đụng tranh.
    fn expand_to_text_run(image: &DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) -> (u32, u32) {
        let Some(rgb) = image.as_rgb8() else {
            return (x0, x1);
        };
        let (w, h) = rgb.dimensions();
        let buf = rgb.as_raw();
        let stride = w as usize;
        let (y0, y1) = (y0.min(h), y1.min(h));
        let band = y1.saturating_sub(y0).max(1);
        let need = (band / 4).max(4);
        let mut cols = vec![0u32; w as usize];
        for y in y0..y1 {
            for x in 0..w {
                let i = (y as usize * stride + x as usize) * 3;
                let (r, g, b) = (buf[i], buf[i + 1], buf[i + 2]);
                // Ruột chữ sáng hoặc đỏ; viền tối quanh chữ không cần tính.
                let white = r > 200 && g > 200 && b > 200;
                let red = r >= 180 && g <= 100 && b <= 100;
                if white || red {
                    cols[x as usize] += 1;
                }
            }
        }
        let is_text = |x: u32| cols[x as usize] >= need;
        let center = (x0 + x1) / 2;
        let mut l = center;
        while l > 0 && !is_text(l) {
            l -= 1;
        }
        if !is_text(l) {
            return (x0, x1);
        }
        let mut r = center;
        while r + 1 < w && !is_text(r) {
            r += 1;
        }
        let gap = 18u32;
        let mut nl = l;
        let mut miss = 0;
        while nl > 0 {
            if is_text(nl - 1) {
                nl -= 1;
                miss = 0;
            } else {
                miss += 1;
                if miss > gap {
                    break;
                }
                nl -= 1;
            }
        }
        let mut nr = r + 1;
        let mut miss = 0;
        while nr < w {
            if is_text(nr) {
                miss = 0;
                nr += 1;
            } else {
                miss += 1;
                if miss > gap {
                    break;
                }
                nr += 1;
            }
        }
        (x0.min(nl), x1.max(nr))
    }

    fn select_ad_boxes(
        image: &DynamicImage,
        lines: Vec<Vec<OcrWord>>,
        _chrome_texts: &[(String, std::collections::HashSet<String>)],
        chrome_rects: &[(ChromeRect, std::collections::HashSet<String>, String)],
    ) -> Vec<[u32; 4]> {
        let (width, height) = image.dimensions();
        // Trang quảng cáo Facebook nguyên trang: OCR đọc được cả nút giao diện
        // ("Follow" / "Search this Page"). Khi đó xoá mọi dòng OCR bắt được
        // (slogan, tên trang, URL, chữ trong logo) — tranh nền giữ nguyên.
        if Self::is_facebook_ad_page(&lines) {
            return lines
                .iter()
                .filter_map(|line| {
                    let (x0, y0, x1, y1) = Self::line_bounds(line)?;
                    let pad = 4u32;
                    let x0 = x0.saturating_sub(pad);
                    let y0 = y0.saturating_sub(pad);
                    let x1 = (x1 + pad).min(width);
                    let y1 = (y1 + pad).min(height);
                    Some([
                        (y0 as f64 * 1000.0 / height as f64).floor() as u32,
                        (x0 as f64 * 1000.0 / width as f64).floor() as u32,
                        (y1 as f64 * 1000.0 / height as f64).ceil().min(1000.0) as u32,
                        (x1 as f64 * 1000.0 / width as f64).ceil().min(1000.0) as u32,
                    ])
                })
                .collect();
        }
        struct LineCandidate {
            raw_x0: u32,
            raw_y0: u32,
            raw_x1: u32,
            raw_y1: u32,
            is_strong: bool,
            is_ad: bool,
            /// Banner credit đọc nát: xoá cả cụm chữ quanh dòng này, không chỉ dòng OCR.
            is_fuzzy_credit: bool,
            /// Banner tran: dai nen hai ben hop chu la mau phang khong ket cau.
            bare_banner: bool,
            /// Dòng quảng cáo rộng giữa trang (banner nhóm dịch dán đè lên tranh):
            /// OCR thường chỉ đọc được dòng to nhất, các dòng brand/anti-reup nhỏ
            /// bên dưới có thể mất. Vẫn phải xoá cả dải banner quanh dòng này.
            wide_mid_ad: bool,
            /// Text hệ thống/nhiệm vụ hoặc "nhóm dịch chuyển" của truyện: không xoá.
            is_protected_story_text: bool,
        }

        let mut candidates = Vec::new();
        for line in lines {
            let text = line
                .iter()
                .map(|w| w.text.as_str())
                .collect::<Vec<_>>()
                .join(" ");
            let raw_x0 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[0]))
                .fold(f64::INFINITY, f64::min)
                .floor()
                .max(0.0) as u32;
            let raw_y0 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[1]))
                .fold(f64::INFINITY, f64::min)
                .floor()
                .max(0.0) as u32;
            let raw_x1 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[0]))
                .fold(f64::NEG_INFINITY, f64::max)
                .ceil()
                .min(width as f64) as u32;
            let raw_y1 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[1]))
                .fold(f64::NEG_INFINITY, f64::max)
                .ceil()
                .min(height as f64) as u32;

            if raw_x1 <= raw_x0 || raw_y1 <= raw_y0 {
                continue;
            }

            // Chrome = banner template: vi tri lap lai gan nhu nguyen ven tren nhieu trang.
            let fp = Self::line_fingerprint(&text);
            let rect = ChromeRect {
                x0: raw_x0 as f32 * 1000.0 / width as f32,
                y0: raw_y0 as f32 * 1000.0 / height as f32,
                x1: raw_x1 as f32 * 1000.0 / width as f32,
                y1: raw_y1 as f32 * 1000.0 / height as f32,
            };
            let is_chrome = Self::rect_matches_chrome(rect, &fp, chrome_rects);
            // OCR nát banner credit: cần thêm tín hiệu đỏ của chữ/icon YouTube để tránh
            // coi thoại thường là quảng cáo (Levenshtein mờ vẫn có thể khớp 1 cụm).
            let is_fuzzy_credit = (raw_x1 - raw_x0) >= 250
                && (raw_y1 - raw_y0) <= 90
                && Self::fuzzy_credit_keyword_hits(&text) >= 1
                && Self::red_pixel_ratio(image, raw_x0, raw_y0, raw_x1, raw_y1) >= 0.05;
            let is_protected_story_text = Self::is_protected_story_text(&text);
            let is_strong = !is_protected_story_text
                && (is_chrome
                    || is_fuzzy_credit
                    || Self::is_strong_ad_or_anti_reup(&text)
                    || Self::is_explicit_url_or_brand(&text));
            let is_ad =
                !is_protected_story_text && (is_strong || Self::is_clear_ad_or_credit_text(&text));
            let bare_banner = Self::side_band_featureless(image, raw_x0, raw_y0, raw_x1, raw_y1);
            // Banner nhóm dịch dán giữa trang truyện (không phải mép trên/dưới) thường
            // chỉ đọc được dòng tiêu đề to nhất; các dòng URL/anti-reup nhỏ bên dưới
            // có thể mất khỏi OCR. Nhận diện dòng quảng cáo RỘNG giữa trang để không
            // bị guard "chỉ xử lý ở mép" loại bỏ oan.
            let line_h = raw_y1.saturating_sub(raw_y0);
            // OCR dòng đầu banner thường đọc nát ("Ủng hộ nhóm dịch tại" -> "ONG
            // HMHÔMDICH TAIE"), không khớp cụm từ chính xác. Chấp nhận thêm fuzzy
            // keyword khi có đủ mực đỏ (chữ quảng cáo đỏ) để vẫn bắt được banner.
            let fuzzy_credit = Self::fuzzy_credit_keyword_hits(&text) >= 1
                && Self::red_pixel_ratio(image, raw_x0, raw_y0, raw_x1, raw_y1) >= 0.03;
            let wide_mid_ad = !is_protected_story_text
                && (is_ad || fuzzy_credit)
                && !is_strong
                && (raw_x1 - raw_x0) >= (width * 35 / 100)
                && line_h <= 90
                && raw_y0 > (height * 12 / 100)
                && raw_y1 < (height * 88 / 100);
            if std::env::var("MK_WATERMARK_DEBUG").is_ok() {
                eprintln!(
                    "[wm-debug] line ({raw_x0},{raw_y0})-({raw_x1},{raw_y1}) bare={bare_banner} strong={is_strong} ad={is_ad} wide_mid={wide_mid_ad} system={is_protected_story_text} chrome={is_chrome} text={text:?}"
                );
            }
            candidates.push(LineCandidate {
                raw_x0,
                raw_y0,
                raw_x1,
                raw_y1,
                is_strong,
                is_ad,
                is_fuzzy_credit,
                bare_banner,
                wide_mid_ad,
                is_protected_story_text,
            });
        }

        // Lan truyen ad block: dong strong (URL/brand/tu khoa manh/chrome) hoac dong
        // quang cao tren banner tran lam moi; BFS nhan MOI dong ke sat (ke ca dong OCR
        // loi khong khop tu khoa) de banner nhieu dong duoc xoa tron.
        let adjacent = |a: &LineCandidate, b: &LineCandidate| -> bool {
            let y_gap = if b.raw_y0 >= a.raw_y1 {
                b.raw_y0 - a.raw_y1
            } else if a.raw_y0 >= b.raw_y1 {
                a.raw_y0 - b.raw_y1
            } else {
                0
            };
            let x_overlap = a
                .raw_x1
                .min(b.raw_x1)
                .saturating_sub(a.raw_x0.max(b.raw_x0));
            y_gap <= 55 && x_overlap >= 30
        };
        let n = candidates.len();
        let mut in_ad_block = vec![false; n];
        for i in 0..n {
            if !candidates[i].is_protected_story_text
                && (candidates[i].is_strong
                    || (candidates[i].is_ad && candidates[i].bare_banner)
                    || candidates[i].wide_mid_ad)
            {
                in_ad_block[i] = true;
            }
        }
        let mut queue: Vec<usize> = (0..n).filter(|&i| in_ad_block[i]).collect();
        while let Some(i) = queue.pop() {
            for j in 0..n {
                if !in_ad_block[j]
                    && !candidates[j].is_protected_story_text
                    && adjacent(&candidates[i], &candidates[j])
                {
                    // Chặn BFS hút nhầm lời thoại nằm trong bóng thoại ngay sát dưới/trên banner
                    let is_neighbor_speech_bubble = !candidates[j].is_ad
                        && !candidates[j].is_strong
                        && !candidates[j].bare_banner
                        && Self::looks_like_speech_bubble(
                            image,
                            candidates[j].raw_x0,
                            candidates[j].raw_y0,
                            candidates[j].raw_x1,
                            candidates[j].raw_y1,
                        )
                        && !Self::has_red_ad_text(
                            image,
                            candidates[j].raw_x0,
                            candidates[j].raw_y0,
                            candidates[j].raw_x1,
                            candidates[j].raw_y1,
                        );
                    if is_neighbor_speech_bubble {
                        continue;
                    }
                    in_ad_block[j] = true;
                    queue.push(j);
                }
            }
        }

        // Kich thuoc block (connected component); block >= 2 dong = banner that
        // (mien bubble-guard), dong don le giu guard bao ve thoai.
        let mut block_size = vec![1usize; n];
        let mut comp = vec![usize::MAX; n];
        for s in 0..n {
            if !in_ad_block[s] || comp[s] != usize::MAX {
                continue;
            }
            let mut stack = vec![s];
            comp[s] = s;
            let mut count = 0usize;
            while let Some(u) = stack.pop() {
                count += 1;
                for v in 0..n {
                    if in_ad_block[v]
                        && comp[v] == usize::MAX
                        && u != v
                        && adjacent(&candidates[u], &candidates[v])
                    {
                        comp[v] = s;
                        stack.push(v);
                    }
                }
            }
            for i in 0..n {
                if comp[i] == s {
                    block_size[i] = count;
                }
            }
        }

        let mut result = Vec::new();
        for (i, c) in candidates.into_iter().enumerate() {
            if !c.is_ad && !in_ad_block[i] {
                continue;
            }

            let is_edge = c.raw_y0 < (height * 12 / 100) || c.raw_y1 > (height * 88 / 100);
            if !is_edge && !c.is_strong && !in_ad_block[i] {
                continue;
            }

            if Self::looks_like_speech_bubble(image, c.raw_x0, c.raw_y0, c.raw_x1, c.raw_y1) {
                let is_red_ad_text =
                    Self::has_red_ad_text(image, c.raw_x0, c.raw_y0, c.raw_x1, c.raw_y1);
                let multi_line_banner = block_size[i] >= 2;
                if !is_red_ad_text && !c.bare_banner && !multi_line_banner && !c.is_fuzzy_credit {
                    continue;
                }
            }

            // Bám sát chữ: lề ngang ~1/6 chiều cao dòng, lề dọc ~1/8 (đủ phủ viền
            // outline/khử răng cưa nhưng không lấn sang tranh).
            let line_h = c.raw_y1.saturating_sub(c.raw_y0).max(1);
            let pad_x = (line_h / 8).clamp(3, 6);
            let pad_y_box = (line_h / 12).clamp(1, 4);
            let mut x0 = c.raw_x0.saturating_sub(pad_x);
            let mut x1 = (c.raw_x1 + pad_x).min(width);
            let mut y0 = c.raw_y0.saturating_sub(pad_y_box);
            let mut y1 = (c.raw_y1 + pad_y_box).min(height);
            let mut y_limits = [0, height];

            if c.is_fuzzy_credit && block_size[i] < 2 {
                // Chỉ nới khi OCR bắt được ĐÚNG 1 dòng của banner nhiều dòng.
                // OCR theo lát giờ đọc đủ cả cụm nên các dòng còn lại tự có box riêng.
                let text_h = (c.raw_y1 - c.raw_y0).max(1);
                y0 = c.raw_y0.saturating_sub(text_h);
                y1 = (c.raw_y1 + text_h).min(height);
                x0 = c.raw_x0.saturating_sub(text_h + text_h / 2);
                x1 = (c.raw_x1 + text_h + text_h / 2).min(width);
            }

            if is_edge {
                let icon_pad = c.raw_y1.saturating_sub(c.raw_y0).saturating_mul(4) / 5;
                x0 = x0.saturating_sub(icon_pad);
                x1 = (x1 + icon_pad / 5).min(width);
            }

            if c.wide_mid_ad && block_size[i] < 2 {
                // OCR chỉ đọc được dòng tiêu đề: nới tới dòng thoại đầu tiên rồi
                // lùi qua lề trắng của bóng. Không chờ đi sâu vào nhiều dòng mực.
                // Worker OpenCV nới mask thêm 8 px (LaMa 3 px), nên giữ khoảng
                // cách này cả sau khi gộp box, làm tròn và tạo mask từng chữ.
                const WORKER_MASK_PAD: u32 = 8;
                let grow_x = (line_h / 2).max(6);
                x0 = x0.saturating_sub(grow_x);
                x1 = (x1 + grow_x).min(width);
                let extra_down = (line_h * 12 / 5).min(height / 8).max(line_h);
                let extra_up = (line_h * 6 / 5).min(height / 12);
                let mut limit = (y1 + extra_down).min(height);
                let mut white_start = c.raw_y1;
                for y in c.raw_y1..limit {
                    let (mostly_white, has_dark_ink) = Self::row_bubble_features(image, x0, x1, y);
                    if !mostly_white {
                        white_start = y + 1;
                    } else if has_dark_ink {
                        y_limits[1] = white_start.saturating_sub(WORKER_MASK_PAD);
                        limit = limit.min(y_limits[1]);
                        break;
                    }
                }
                y1 = limit;
                let mut top_limit = y0.saturating_sub(extra_up);
                let mut white_end = c.raw_y0;
                for y in (top_limit..c.raw_y0).rev() {
                    let (mostly_white, has_dark_ink) = Self::row_bubble_features(image, x0, x1, y);
                    if !mostly_white {
                        white_end = y;
                    } else if has_dark_ink {
                        y_limits[0] = (white_end + WORKER_MASK_PAD).min(height);
                        top_limit = top_limit.max(y_limits[0]);
                        break;
                    }
                }
                y0 = top_limit;
            }

            // OCR hay chỉ đọc nửa dòng banner (nửa trái nhiều chữ hoa bị bỏ). Dò viền
            // chữ trắng/đỏ trong đúng dải y của dòng để phủ hết câu, không lan ra tranh.
            // Chỉ nới khi OCR chỉ đọc được một phần dòng (box hẹp hơn 45% trang);
            // dòng đã đọc gần đủ thì giữ nguyên, tránh lan sang áo/nền sáng.
            if (c.is_ad || c.is_strong) && (c.raw_x1 - c.raw_x0) < width * 30 / 100 {
                let (rx0, rx1) = Self::expand_to_text_run(image, x0, y0, x1, y1);
                x0 = rx0;
                x1 = rx1;
            }

            if y1 > y0 {
                result.push(BoundedAdBox {
                    rect_px: [y0, x0, y1, x1],
                    y_limits,
                });
            }
        }
        // Banner credit có icon YouTube đỏ nhưng OCR không đọc được chữ: dò icon,
        // rồi xoá cả dải 3 dòng quanh nó (chỉ nhận vùng có chữ trắng dày).
        result.extend(Self::find_credit_badge_regions(image).into_iter().map(|b| {
            let (x0, y0, x1, y1) = Self::denorm_region(b, width, height);
            BoundedAdBox {
                rect_px: [y0, x0, y1, x1],
                y_limits: [0, height],
            }
        }));
        // Gộp các dòng của cùng một banner thành MỘT box: khung preview gọn,
        // mask phủ luôn khe giữa các dòng.
        let merged = Self::merge_ad_boxes(result, width, height);
        if std::env::var("MK_WATERMARK_DEBUG").is_ok() {
            eprintln!("[wm-merged] {merged:?} size={}x{}", width, height);
        }
        merged
    }

    /// Tách nền trắng và mực đen để lùi tới mép bóng thoại khi gặp dòng chữ đầu.
    /// Nền trắng trơn của banner vẫn được nới nếu chưa có mực thoại.
    fn row_bubble_features(image: &DynamicImage, x0: u32, x1: u32, y: u32) -> (bool, bool) {
        if x1 <= x0 {
            return (false, false);
        }
        let step = ((x1 - x0) / 60).max(1);
        let mut white = 0u32;
        let mut dark = 0u32;
        let mut total = 0u32;
        let mut x = x0;
        while x < x1 {
            let p = image.get_pixel(x, y);
            let mx = p[0].max(p[1]).max(p[2]);
            let mn = p[0].min(p[1]).min(p[2]);
            if mx >= 225 && mx - mn <= 28 {
                white += 1;
            }
            if mx <= 90 {
                dark += 1;
            }
            total += 1;
            x += step;
        }
        (
            total > 0 && white * 4 >= total * 3,
            total > 0 && dark * 100 >= total,
        )
    }

    /// Gộp box các dòng kề nhau (cùng banner) thành một box bao trùm.
    /// Đầu vào là pixel [y0,x0,y1,x1]; đầu ra chuẩn hoá 0..1000 (làm tròn 1 lần).
    fn merge_ad_boxes(mut boxes: Vec<BoundedAdBox>, w: u32, h: u32) -> Vec<[u32; 4]> {
        boxes.sort_by_key(|b| b.rect_px[0]);
        let mut merged: Vec<BoundedAdBox> = Vec::new();
        for mut cur in boxes {
            loop {
                let mut hit: Option<usize> = None;
                let [cy0, cx0, cy1, cx1] = cur.rect_px;
                for (i, r) in merged.iter().enumerate() {
                    let [ry0, rx0, ry1, rx1] = r.rect_px;
                    // Không cho box khác kéo cụm qua giới hạn bảo vệ thoại.
                    let min_y = cur.y_limits[0].max(r.y_limits[0]);
                    let max_y = cur.y_limits[1].min(r.y_limits[1]);
                    if cy0.min(ry0) < min_y || cy1.max(ry1) > max_y {
                        continue;
                    }
                    let y_gap = cy0.saturating_sub(ry1).max(ry0.saturating_sub(cy1));
                    let x_ov = cx1.min(rx1).saturating_sub(cx0.max(rx0));
                    let min_w = (cx1 - cx0).min(rx1 - rx0).max(1);
                    // Dòng cùng banner: khe dọc <= 14 px và chồng ngang >= 30%.
                    if y_gap <= 14 && x_ov * 100 >= min_w * 30 {
                        hit = Some(i);
                        break;
                    }
                }
                match hit {
                    Some(i) => {
                        let r = merged.remove(i);
                        cur.rect_px = [
                            cur.rect_px[0].min(r.rect_px[0]),
                            cur.rect_px[1].min(r.rect_px[1]),
                            cur.rect_px[2].max(r.rect_px[2]),
                            cur.rect_px[3].max(r.rect_px[3]),
                        ];
                        cur.y_limits = [
                            cur.y_limits[0].max(r.y_limits[0]),
                            cur.y_limits[1].min(r.y_limits[1]),
                        ];
                    }
                    None => break,
                }
            }
            merged.push(cur);
        }
        merged
            .into_iter()
            .filter_map(|b| {
                let [y0, x0, y1, x1] = b.rect_px;
                let x0 = x0.saturating_sub(3);
                let y0 = y0.saturating_sub(2).max(b.y_limits[0]);
                let x1 = (x1 + 3).min(w);
                let y1 = (y1 + 2).min(h).min(b.y_limits[1]);
                // Padding làm tròn ra ngoài, nhưng giới hạn thoại làm tròn vào
                // trong để cả worker dùng ceil ở mép dưới cũng không vượt cap.
                let norm = [
                    ((y0 as u64 * 1000 / h as u64) as u32)
                        .max((b.y_limits[0] as u64 * 1000).div_ceil(h as u64) as u32),
                    (x0 as u64 * 1000 / w as u64) as u32,
                    ((y1 as u64 * 1000).div_ceil(h as u64) as u32)
                        .min((b.y_limits[1] as u64 * 1000 / h as u64) as u32),
                    (x1 as u64 * 1000).div_ceil(w as u64).min(1000) as u32,
                ];
                (norm[2] > norm[0] && norm[3] > norm[1]).then_some(norm)
            })
            .collect()
    }

    fn find_credit_badge_regions(image: &DynamicImage) -> Vec<[u32; 4]> {
        let Some(rgb) = image.as_rgb8() else {
            return Vec::new();
        };
        let (w, h) = rgb.dimensions();
        if w < 200 || h < 200 {
            return Vec::new();
        }
        let buf = rgb.as_raw();
        let stride = w as usize;
        let idx = |x: u32, y: u32| (y as usize * stride + x as usize) * 3;
        let is_red = |x: u32, y: u32| {
            let i = idx(x, y);
            buf[i] >= 170 && buf[i + 1] <= 95 && buf[i + 2] <= 95
        };

        // 2D prefix của mask đỏ để kiểm tra mật độ hình chữ nhật trong O(1).
        let w1 = stride + 1;
        let mut pref = vec![0u32; w1 * (h as usize + 1)];
        for y in 1..=h as usize {
            let mut row_sum = 0u32;
            for x in 1..=stride {
                if is_red(x as u32 - 1, y as u32 - 1) {
                    row_sum += 1;
                }
                pref[y * w1 + x] = pref[(y - 1) * w1 + x] + row_sum;
            }
        }
        let area = |x0: u32, y0: u32, x1: u32, y1: u32| -> u32 {
            let (x0, y0, x1, y1) = (x0 as usize, y0 as usize, x1 as usize, y1 as usize);
            pref[y1 * w1 + x1] + pref[y0 * w1 + x0] - pref[y0 * w1 + x1] - pref[y1 * w1 + x0]
        };
        let white_ratio = |x0: u32, y0: u32, x1: u32, y1: u32| -> f32 {
            let mut whites = 0usize;
            let mut total = 0usize;
            for yy in y0..y1 {
                for xx in x0..x1 {
                    let i = idx(xx, yy);
                    if buf[i] > 200 && buf[i + 1] > 200 && buf[i + 2] > 200 {
                        whites += 1;
                    }
                    total += 1;
                }
            }
            if total == 0 {
                0.0
            } else {
                whites as f32 / total as f32
            }
        };

        let mut regions: Vec<[u32; 4]> = Vec::new();
        for y in 2..h.saturating_sub(2) {
            let mut x = 0u32;
            while x < w {
                if !is_red(x, y) {
                    x += 1;
                    continue;
                }
                let start = x;
                while x < w && is_red(x, y) {
                    x += 1;
                }
                let run_w = x - start;
                if !(35..=85).contains(&run_w) || start <= 20 || x >= w - 20 {
                    continue;
                }
                let mut badge_h = 0u32;
                for hh in 22..=45u32 {
                    if y + hh > h {
                        break;
                    }
                    let cov = area(start, y, x, y + hh) as f32 / (run_w * hh) as f32;
                    if cov < 0.8 {
                        continue;
                    }
                    let wr = white_ratio(start, y, x, y + hh);
                    if (0.04..=0.5).contains(&wr) {
                        badge_h = hh;
                    }
                }
                if badge_h == 0 {
                    continue;
                }
                // Chỉ nhận huy hiệu thật: có mũi tên play trắng nằm giữa nền đỏ.
                if !Self::badge_has_play_triangle(buf, stride, start, y, run_w, badge_h) {
                    continue;
                }
                // Icon phải tách khỏi dải đỏ phía trên/dưới (tránh mảng đỏ trong tranh).
                let above = if y >= 3 {
                    area(start, y - 3, x, y) as f32 / (run_w * 3) as f32
                } else {
                    1.0
                };
                let below = if y + badge_h + 3 <= h {
                    area(start, y + badge_h, x, y + badge_h + 3) as f32 / (run_w * 3) as f32
                } else {
                    1.0
                };
                if above > 0.5 || below > 0.5 {
                    continue;
                }

                // Xoá sát huy hiệu: đủ phủ icon + chữ ngay cạnh, không lan cả dải
                // (OCR theo lát đã cung cấp box riêng cho từng dòng banner).
                let pad_y = (badge_h as f32 * 0.9) as u32;
                let ry0 = y.saturating_sub(pad_y);
                let ry1 = (y + badge_h + pad_y).min(h);
                let (rx0, rx1) = Self::expand_to_text_run(
                    image,
                    start.saturating_sub(run_w * 5 / 2),
                    ry0,
                    (x + run_w * 3 / 2).min(w),
                    ry1,
                );
                // Nền trắng tuyền vẫn hợp lệ (banner nằm trên khoảng trống trắng);
                // chống mảng đỏ trong tranh đã do kiểm tra mũi tên play đảm nhiệm.
                if white_ratio(rx0, ry0, rx1, ry1) < 0.02 {
                    continue;
                }
                let overlaps = regions.iter().any(|r| {
                    let (ox0, oy0, ox1, oy1) = Self::denorm_region(*r, w, h);
                    !(rx1 <= ox0 || rx0 >= ox1 || ry1 <= oy0 || ry0 >= oy1)
                });
                if overlaps {
                    continue;
                }
                regions.push([
                    (ry0 as f64 * 1000.0 / h as f64).floor() as u32,
                    (rx0 as f64 * 1000.0 / w as f64).floor() as u32,
                    (ry1 as f64 * 1000.0 / h as f64).ceil().min(1000.0) as u32,
                    (rx1 as f64 * 1000.0 / w as f64).ceil().min(1000.0) as u32,
                ]);
                if std::env::var("MK_WATERMARK_DEBUG").is_ok() {
                    eprintln!(
                        "[wm-badge] badge=({},{} {}x{}) region=({},{})-({},{})",
                        start, y, run_w, badge_h, rx0, ry0, rx1, ry1
                    );
                }
            }
        }
        regions
    }

    /// Đổi rect 0..1000 về pixel để so chồng lấn.
    fn denorm_region(r: [u32; 4], w: u32, h: u32) -> (u32, u32, u32, u32) {
        (
            (r[1] as u64 * w as u64 / 1000) as u32,
            (r[0] as u64 * h as u64 / 1000) as u32,
            (r[3] as u64 * w as u64 / 1000) as u32,
            (r[2] as u64 * h as u64 / 1000) as u32,
        )
    }

    /// Mũi tên play trắng của huy hiệu YouTube: một đốm trắng nhỏ, gần giữa,
    /// không dính viền và không chạy hết bề ngang (mảng đỏ trong tranh thì có).
    fn badge_has_play_triangle(
        buf: &[u8],
        stride: usize,
        x0: u32,
        y0: u32,
        w: u32,
        h: u32,
    ) -> bool {
        if w == 0 || h == 0 {
            return false;
        }
        let idx = |x: u32, y: u32| (y as usize * stride + x as usize) * 3;
        let mut seen = vec![false; (w * h) as usize];
        let mut stack: Vec<(u32, u32)> = Vec::new();
        for cy in 0..h {
            for cx in 0..w {
                let pos = (cy * w + cx) as usize;
                if seen[pos] {
                    continue;
                }
                let (px, py) = (x0 + cx, y0 + cy);
                let i = idx(px, py);
                let white = buf[i] > 200 && buf[i + 1] > 200 && buf[i + 2] > 200;
                if !white {
                    seen[pos] = true;
                    continue;
                }
                let (mut min_x, mut max_x, mut min_y, mut max_y) = (cx, cx, cy, cy);
                let mut area = 0u32;
                let mut sum_x = 0f32;
                let mut sum_y = 0f32;
                seen[pos] = true;
                stack.push((cx, cy));
                while let Some((sx, sy)) = stack.pop() {
                    area += 1;
                    sum_x += sx as f32;
                    sum_y += sy as f32;
                    min_x = min_x.min(sx);
                    max_x = max_x.max(sx);
                    min_y = min_y.min(sy);
                    max_y = max_y.max(sy);
                    for (nx, ny) in [
                        (sx.wrapping_sub(1), sy),
                        (sx + 1, sy),
                        (sx, sy.wrapping_sub(1)),
                        (sx, sy + 1),
                    ] {
                        if nx >= w || ny >= h {
                            continue;
                        }
                        let np = (ny * w + nx) as usize;
                        if seen[np] {
                            continue;
                        }
                        seen[np] = true;
                        let i = idx(x0 + nx, y0 + ny);
                        if buf[i] > 200 && buf[i + 1] > 200 && buf[i + 2] > 200 {
                            stack.push((nx, ny));
                        }
                    }
                }
                let frac_area = area as f32 / (w * h) as f32;
                let cw = (max_x - min_x + 1) as f32 / w as f32;
                let ch = (max_y - min_y + 1) as f32 / h as f32;
                let gx = sum_x / area as f32 / w as f32;
                let gy = sum_y / area as f32 / h as f32;
                if (0.015..=0.12).contains(&frac_area)
                    && (0.15..=0.6).contains(&cw)
                    && (0.15..=0.75).contains(&ch)
                    && (0.25..=0.75).contains(&gx)
                    && (0.2..=0.8).contains(&gy)
                {
                    return true;
                }
            }
        }
        false
    }

    fn ad_text_line_boxes(image: &DynamicImage, words: Vec<OcrWord>) -> Vec<[u32; 4]> {
        let lines = Self::group_ocr_lines(words);
        Self::select_ad_boxes(image, lines, &[], &[])
    }

    /// Đường viền polygon theo từng dòng chữ OCR trong box (0..10000).
    /// Dùng box từ OCR nên không dính mảng trắng của tranh nền.
    fn text_contour(
        image: &DynamicImage,
        words: &[OcrWord],
        box_2d: [u32; 4],
        w: u32,
        h: u32,
    ) -> Vec<[u32; 2]> {
        let (bx0, by0, bx1, by1) = Self::denorm_region(box_2d, w, h);
        // (xmin, ymin, xmax, ymax) của từng dòng
        let mut lines: Vec<(u32, u32, u32, u32)> = Vec::new();
        for word in words {
            let Some((wx0, wy0, wx1, wy1)) = Self::line_bounds(std::slice::from_ref(word)) else {
                continue;
            };
            let cx = (wx0 + wx1) / 2;
            let cy = (wy0 + wy1) / 2;
            if cx < bx0 || cx > bx1 || cy < by0 || cy > by1 {
                continue;
            }
            let mut merged = false;
            for line in lines.iter_mut() {
                let ov = line.3.min(wy1).saturating_sub(line.1.max(wy0));
                let min_h = (line.3 - line.1).min(wy1 - wy0).max(1);
                if ov * 2 >= min_h {
                    line.0 = line.0.min(wx0);
                    line.1 = line.1.min(wy0);
                    line.2 = line.2.max(wx1);
                    line.3 = line.3.max(wy1);
                    merged = true;
                    break;
                }
            }
            if !merged {
                lines.push((wx0, wy0, wx1, wy1));
            }
        }
        if lines.len() < 1 {
            return Vec::new();
        }
        lines.sort_by_key(|l| l.1);
        // Nới từng dòng theo dải chữ thật (OCR có thể chỉ đọc nửa dòng).
        for line in lines.iter_mut() {
            let (rx0, rx1) = Self::expand_to_text_run(
                image,
                line.0.saturating_sub(3),
                line.1.saturating_sub(2),
                (line.2 + 3).min(w),
                (line.3 + 2).min(h),
            );
            line.0 = rx0;
            line.2 = rx1;
        }
        let to_norm = |x: u32, y: u32| -> [u32; 2] {
            [
                ((x as f64 * 10000.0 / w as f64) as u32).min(10000),
                ((y as f64 * 10000.0 / h as f64) as u32).min(10000),
            ]
        };
        let pad = 3u32;
        let mut pts: Vec<[u32; 2]> = Vec::new();
        // Cạnh trái: đi từ trên xuống, mỗi dòng 2 điểm để tạo bậc thang.
        for (x0, y0, _, y1) in &lines {
            pts.push(to_norm(x0.saturating_sub(pad), y0.saturating_sub(pad)));
            pts.push(to_norm(x0.saturating_sub(pad), (y1 + pad).min(h)));
        }
        // Cạnh phải: đi từ dưới lên.
        for (_, y0, x1, y1) in lines.iter().rev() {
            pts.push(to_norm((x1 + pad).min(w), (y1 + pad).min(h)));
            pts.push(to_norm((x1 + pad).min(w), y0.saturating_sub(pad)));
        }
        pts
    }

    /// Mask bám viền chữ: trong mỗi box credit, dò pixel chữ (trắng/đỏ) rồi cắt
    /// thành các đoạn cột liền nhau. Không phụ thuộc OCR đọc đủ từ hay không.
    fn text_masks_for_boxes(image: &DynamicImage, boxes: &[[u32; 4]]) -> Vec<Vec<[u32; 4]>> {
        let Some(rgb) = image.as_rgb8() else {
            return boxes.iter().map(|b| vec![*b]).collect();
        };
        let (w, h) = rgb.dimensions();
        let buf = rgb.as_raw();
        let stride = w as usize;
        let mut out: Vec<Vec<[u32; 4]>> = Vec::with_capacity(boxes.len());
        for b in boxes {
            let (x0, y0, x1, y1) = Self::denorm_region(*b, w, h);
            let (x0, y0) = (x0.min(w.saturating_sub(1)), y0.min(h.saturating_sub(1)));
            let (x1, y1) = (x1.max(x0 + 1).min(w), y1.max(y0 + 1).min(h));
            let bw = (x1 - x0) as usize;
            let band = (y1 - y0).max(1);
            let need = (band / 10).max(2);
            let mut cols = vec![0u32; bw];
            let mut min_y = vec![u32::MAX; bw];
            let mut max_y = vec![0u32; bw];
            for y in y0..y1 {
                for x in x0..x1 {
                    let i = (y as usize * stride + x as usize) * 3;
                    let (r, g, b) = (buf[i], buf[i + 1], buf[i + 2]);
                    let white = r > 200 && g > 200 && b > 200;
                    let red = r >= 170 && g <= 110 && b <= 110;
                    let orange = r >= 190 && (90..=200).contains(&g) && b <= 120;
                    let blue = b >= 160 && r <= 130 && g <= 160;
                    let yellow = r >= 190 && g >= 170 && b <= 130;
                    if white || red || orange || blue || yellow {
                        let c = (x - x0) as usize;
                        cols[c] += 1;
                        min_y[c] = min_y[c].min(y);
                        max_y[c] = max_y[c].max(y);
                    }
                }
            }
            let mut segs: Vec<(u32, u32, u32, u32)> = Vec::new();
            let mut cur: Option<(u32, u32, u32, u32)> = None; // x_start, x_end, ymin, ymax
            let mut gap = 0u32;
            for (idx, &count) in cols.iter().enumerate() {
                let x = x0 + idx as u32;
                if count >= need {
                    gap = 0;
                    let (ymin, ymax) = (min_y[idx], max_y[idx]);
                    cur = Some(match cur {
                        Some((sx, ex, sy, ey)) => (sx, x, sy.min(ymin), ey.max(ymax)),
                        None => (x, x, ymin, ymax),
                    });
                } else if let Some((sx, ex, sy, ey)) = cur {
                    gap += 1;
                    // Khe giữa các chữ trong cùng từ/dòng: nối nếu <= 10 px.
                    if gap > 10 {
                        segs.push((sx, ex, sy, ey));
                        cur = None;
                        gap = 0;
                    }
                }
            }
            if let Some(seg) = cur {
                segs.push(seg);
            }
            let mut masks: Vec<[u32; 4]> = Vec::new();
            for (sx, ex, sy, ey) in segs {
                if ex < sx || ey < sy {
                    continue;
                }
                let px = |v: u32| (v as f64 * 1000.0 / w as f64) as u32;
                let py = |v: u32| (v as f64 * 1000.0 / h as f64) as u32;
                // Mask con không được vượt box cha đã giới hạn để bảo vệ thoại.
                masks.push([
                    py(sy.saturating_sub(3)).max(b[0]),
                    px(sx.saturating_sub(3)).max(b[1]),
                    py((ey + 3).min(h)).min(b[2]),
                    px((ex + 3).min(w)).min(b[3]),
                ]);
            }
            if masks.is_empty() {
                masks.push(*b);
            }
            out.push(masks);
        }
        out
    }

    /// Rect nằm trong cụm chrome (vị trí lặp lại trên nhiều trang riêng biệt).
    /// Ổn định vị trí >= min_files trang là banner template; thoại không bao giờ
    /// đứng đúng một chỗ như vậy, và bubble-guard vẫn bảo vệ thoại trong bóng.
    fn rect_matches_chrome(
        rect: ChromeRect,
        fp: &str,
        chrome_rects: &[(ChromeRect, std::collections::HashSet<String>, String)],
    ) -> bool {
        if fp.chars().count() < 8 {
            return false;
        }
        chrome_rects.iter().any(|(c, _, _)| {
            (c.x0 - rect.x0).abs() <= 90.0
                && (c.x1 - rect.x1).abs() <= 90.0
                && (c.y0 - rect.y0).abs() <= 90.0
                && (c.y1 - rect.y1).abs() <= 90.0
                && ((c.x1 - c.x0) - (rect.x1 - rect.x0)).abs() <= 180.0
        })
    }

    pub fn is_strong_ad_or_anti_reup(text: &str) -> bool {
        let lower = text.to_lowercase();
        let folded_words: Vec<String> = lower
            .split(|c: char| !c.is_alphanumeric())
            .filter(|w| !w.is_empty())
            .map(|w| Self::fold_vietnamese(w))
            .collect();
        let phrase = folded_words.join(" ");

        let strong_phrases = [
            "reup",
            "an cap",
            "an trom",
            "doc quyen",
            "dang tai doc",
            "dang tai tai",
            "trang web khac",
            "web khac",
            "moi trang web",
            "cam reup",
            "nghiem cam reup",
            "khong reup",
            "chinh chu tai",
            "doc tai web",
            "doc truyen tai",
            "ung ho truyen",
            "ung ho nhom",
            "thuc hien boi",
            "truyenqq",
            "nettruyen",
        ];

        if strong_phrases.iter().any(|p| phrase.contains(p)) {
            return true;
        }

        false
    }

    /// Đếm số cụm khóa quảng cáo khớp mờ trong text OCR nát. Dùng cửa sổ trượt +
    /// Levenshtein để không coi mọi câu tiếng Việt là quảng cáo như bigram containment.
    fn fuzzy_credit_keyword_hits(text: &str) -> usize {
        const KEYS: [&str; 7] = [
            "truyenduoc",
            "thuchienboi",
            "nhomdich",
            "mongtiengioi",
            "chuongmoinhat",
            "truyenqqq",
            "website",
        ];
        let compact: String = Self::fold_vietnamese(&text.to_lowercase())
            .chars()
            .filter(|c| c.is_ascii_alphanumeric())
            .collect();
        if compact.chars().count() < 10 {
            return 0;
        }
        KEYS.iter()
            .filter(|key| Self::best_window_match(&compact, key) >= 0.55)
            .count()
    }

    fn best_window_match(text: &str, key: &str) -> f32 {
        let t: Vec<char> = text.chars().collect();
        let k: Vec<char> = key.chars().collect();
        let n = k.len();
        if t.len() < 3 || n < 3 {
            return 0.0;
        }
        let mut best = 0.0f32;
        let min_w = n.saturating_sub(4).max(3);
        let max_w = (n + 4).min(t.len());
        for w in min_w..=max_w {
            for start in 0..=t.len().saturating_sub(w) {
                let dist = Self::levenshtein(&t[start..start + w], &k);
                let score = 1.0 - dist as f32 / w.max(n) as f32;
                if score > best {
                    best = score;
                }
            }
        }
        best
    }

    fn levenshtein(a: &[char], b: &[char]) -> usize {
        let (a, b) = if a.len() < b.len() { (b, a) } else { (a, b) };
        let mut prev: Vec<usize> = (0..=b.len()).collect();
        let mut cur = vec![0usize; b.len() + 1];
        for (i, ca) in a.iter().enumerate() {
            cur[0] = i + 1;
            for (j, cb) in b.iter().enumerate() {
                let cost = usize::from(ca != cb);
                cur[j + 1] = (cur[j] + 1).min(prev[j + 1] + 1).min(prev[j] + cost);
            }
            std::mem::swap(&mut prev, &mut cur);
        }
        prev[b.len()]
    }

    pub fn is_explicit_url_or_brand(text: &str) -> bool {
        let lower = text.to_lowercase();
        let url_markers = [
            "http", "www.", ".com", ".net", ".org", ".vn", ".site", ".xyz", ".tv",
        ];
        if url_markers.iter().any(|m| lower.contains(m)) {
            return true;
        }
        let compact: String = lower.chars().filter(|c| c.is_alphanumeric()).collect();
        let known_brands = [
            "resetscan",
            "utoon",
            "nettruyen",
            "truyenqq",
            "dichtruyen",
            "mi2manga",
            "manhuavn",
            "truyentranh",
            "baotangtruyen",
            "cmanga",
            "hamtruyen",
            "topmanhua",
            "vcomi",
            "fecomic",
        ];
        if known_brands.iter().any(|brand| compact.contains(brand)) {
            return true;
        }

        // Bắt các tên miền OCR bị dính chữ (ví dụ TRUYENENIESIICOM hoặc truyen...com)
        if (compact.contains("truyen")
            || compact.contains("manga")
            || compact.contains("comic")
            || compact.contains("scan"))
            && (compact.ends_with("com")
                || compact.ends_with("net")
                || compact.ends_with("org")
                || compact.ends_with("site")
                || compact.ends_with("xyz")
                || compact.contains("qq"))
        {
            return true;
        }

        Self::looks_like_fuzzy_domain(&lower, &compact)
    }

    /// Text thông báo hệ thống / nhiệm vụ của truyện — không phải credit nhóm dịch.
    /// Dùng để chặn xoá oan (thoại thường nằm trong bóng, loại text này thì không).
    fn is_story_system_text(text: &str) -> bool {
        let folded = Self::fold_vietnamese(&text.to_lowercase());
        const KEYS: [&str; 7] = [
            "he thong",
            "nhiem vu",
            "chuc mung",
            "phan thuong",
            "kinh nghiem",
            "cap do",
            "moc su kien",
        ];
        KEYS.iter().any(|k| folded.contains(k))
    }

    fn is_protected_story_text(text: &str) -> bool {
        let phrase = Self::fold_vietnamese(&text.to_lowercase())
            .split(|c: char| !c.is_alphanumeric())
            .filter(|word| !word.is_empty())
            .collect::<Vec<_>>()
            .join(" ");
        Self::is_story_system_text(text) || phrase.contains("nhom dich chuyen")
    }

    pub fn is_clear_ad_or_credit_text(text: &str) -> bool {
        if Self::is_protected_story_text(text) {
            return false;
        }
        if Self::is_explicit_url_or_brand(text) || Self::is_strong_ad_or_anti_reup(text) {
            return true;
        }

        let lower = text.to_lowercase();
        let folded_words: Vec<String> = lower
            .split(|c: char| !c.is_alphanumeric())
            .filter(|w| !w.is_empty())
            .map(|w| Self::fold_vietnamese(w))
            .collect();

        let phrase = folded_words.join(" ");

        // Ranh giới cụm từ quảng cáo / nhóm dịch tiếng Việt chuẩn xác
        let ad_phrases = [
            "nhom dich",
            "tuyen thanh vien",
            "tham gia nhom",
            "ung ho truyen",
            "dich boi",
            "team dich",
            "trans by",
            "translated by",
            "scan by",
            "edit by",
            "fanpage",
            "scanlation",
            "donate",
            "recruitment",
            "dang tai",
            "cap nhat tai",
            "theo doi tai",
            "chap moi nhat",
            "chuong moi nhat",
            "don xem chap",
            "don xem chuong",
            "truyen moi",
            "trans team",
            "tai kenh",
        ];

        if ad_phrases.iter().any(|p| phrase.contains(p)) {
            return true;
        }

        // Tên nền tảng độc lập
        let standalone_platforms = ["discord", "telegram"];
        if folded_words
            .iter()
            .any(|w| standalone_platforms.contains(&w.as_str()))
        {
            return true;
        }

        false
    }

    fn fold_vietnamese(text: &str) -> String {
        text.chars()
            .map(|c| match c {
                'à' | 'á' | 'ạ' | 'ả' | 'ã' | 'â' | 'ầ' | 'ấ' | 'ậ' | 'ẩ' | 'ẫ' | 'ă' | 'ằ'
                | 'ắ' | 'ặ' | 'ẳ' | 'ẵ' | 'ä' | 'å' | 'ā' | 'ą' | 'ǎ' => 'a',
                'è' | 'é' | 'ẹ' | 'ẻ' | 'ẽ' | 'ê' | 'ề' | 'ế' | 'ệ' | 'ể' | 'ễ' | 'ë' | 'ē'
                | 'ę' | 'ě' => 'e',
                'ì' | 'í' | 'ị' | 'ỉ' | 'ĩ' | 'ï' | 'ī' | 'ǐ' => 'i',
                'ò' | 'ó' | 'ọ' | 'ỏ' | 'õ' | 'ô' | 'ồ' | 'ố' | 'ộ' | 'ổ' | 'ỗ' | 'ơ' | 'ờ'
                | 'ớ' | 'ợ' | 'ở' | 'ỡ' | 'ö' | 'ō' | 'ő' | 'ǒ' => 'o',
                'ù' | 'ú' | 'ụ' | 'ủ' | 'ũ' | 'ư' | 'ừ' | 'ứ' | 'ự' | 'ử' | 'ữ' | 'ü' | 'ū'
                | 'ű' | 'ǔ' => 'u',
                'ỳ' | 'ý' | 'ỵ' | 'ỷ' | 'ỹ' | 'ÿ' => 'y',
                'đ' | 'ð' => 'd',
                'ç' | 'ć' => 'c',
                other => other,
            })
            .collect()
    }

    fn looks_like_fuzzy_domain(lower: &str, compact: &str) -> bool {
        if compact.len() < 7 || compact.len() > 48 {
            return false;
        }
        let suffixes = ["com", "net", "org", "vn", "co", "me", "site", "xyz", "tv"];
        let brands = [
            "utoon",
            "resetscan",
            "nettruyen",
            "truyenqq",
            "dichtruyen",
            "mi2manga",
            "manhuavn",
            "truyentranh",
            "baotangtruyen",
        ];
        suffixes.iter().any(|suffix| {
            // Với đuôi 2 ký tự (vn, co, me, tv), bắt buộc có dấu chấm hoặc dấu gạch trong chuỗi gốc
            if suffix.len() <= 2
                && !lower.contains(&format!(".{suffix}"))
                && !lower.contains(&format!("/{suffix}"))
            {
                return false;
            }
            let Some((stem, _)) = compact.rsplit_once(suffix) else {
                return false;
            };
            brands
                .iter()
                .any(|brand| stem.contains(brand) || Self::edit_distance_at_most_one(stem, brand))
        })
    }

    fn edit_distance_at_most_one(a: &str, b: &str) -> bool {
        if a.len().abs_diff(b.len()) > 1 {
            return false;
        }
        let (mut i, mut j, mut edits) = (0usize, 0usize, 0u8);
        let (aa, bb) = (a.as_bytes(), b.as_bytes());
        while i < aa.len() && j < bb.len() {
            if aa[i] == bb[j] {
                i += 1;
                j += 1;
                continue;
            }
            edits += 1;
            if edits > 1 {
                return false;
            }
            if aa.len() > bb.len() {
                i += 1;
            } else if bb.len() > aa.len() {
                j += 1;
            } else {
                i += 1;
                j += 1;
            }
        }
        edits + u8::from(i < aa.len() || j < bb.len()) <= 1
    }

    /// true khi hai dải nền dọc hai bên hộp chữ gần như phẳng (trắng/đen/glow mờ,
    /// hầu như không có hàng nào chứa cạnh sáng-tối mạnh): banner chữ trần trên trang.
    /// Bóng thoại luôn có viền cong/họa tiết cắt qua dải biên → trả false (được bảo vệ).
    /// Dùng để miễn bubble-guard cho banner trên nền trắng mà vẫn bảo vệ thoại trong bóng có viền.
    fn side_band_featureless(image: &DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) -> bool {
        let (w, h) = image.dimensions();
        if x1 <= x0 || y1 <= y0 || w == 0 || h == 0 {
            return true;
        }
        let text_h = y1.saturating_sub(y0).max(1);
        let pad_x = (text_h * 2).max(18);
        let pad_y = (text_h / 2).max(8);
        let rx0 = x0.saturating_sub(pad_x);
        let ry0 = y0.saturating_sub(pad_y).max(1);
        let rx1 = (x1 + pad_x).min(w.saturating_sub(1));
        let ry1 = (y1 + pad_y).min(h.saturating_sub(1));
        if rx1 <= rx0 || ry1 <= ry0 {
            return true;
        }
        let inset = (text_h / 4).max(4);
        let ix0 = x0.saturating_sub(inset).min(rx1);
        let ix1 = (x1 + inset).min(rx1).max(ix0);

        let luminance = |p: &Rgba<u8>| -> u32 {
            (77 * p[0] as u32 + 150 * p[1] as u32 + 29 * p[2] as u32) >> 8
        };

        let total_rows = (ry1 - ry0) as usize;
        let mut rows_with_edge = 0usize;
        for y in ry0..ry1 {
            let mut row_has_edge = false;
            for (band_x0, band_x1) in [(rx0, ix0), (ix1, rx1)] {
                if band_x1 <= band_x0 {
                    continue;
                }
                for x in band_x0..band_x1 {
                    let lum = luminance(&image.get_pixel(x, y));
                    let right = luminance(&image.get_pixel((x + 1).min(w - 1), y));
                    if lum.abs_diff(right) >= 35 {
                        row_has_edge = true;
                        break;
                    }
                }
                if row_has_edge {
                    break;
                }
            }
            if row_has_edge {
                rows_with_edge += 1;
            }
        }
        // Viền bóng thoại luôn cắt qua dải biên ở phần lớn số hàng (chord của vòng tròn/ellipse);
        // nhiễu JPEG quanh chữ chỉ đánh dấu vài hàng lẻ tẻ. Ngưỡng 30% an toàn cho cả hai.
        rows_with_edge * 100 < total_rows * 30
    }

    fn has_red_ad_text(image: &DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) -> bool {
        Self::red_pixel_ratio(image, x0, y0, x1, y1) >= 0.08
    }

    fn red_pixel_ratio(image: &DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) -> f32 {
        if x1 <= x0 || y1 <= y0 {
            return 0.0;
        }
        let mut red = 0usize;
        let mut total = 0usize;
        for y in y0..y1 {
            for x in x0..x1 {
                let p = image.get_pixel(x, y);
                let r = p[0] as i16;
                let g = p[1] as i16;
                let b = p[2] as i16;
                if r >= 145 && r - g >= 65 && r - b >= 65 {
                    red += 1;
                }
                total += 1;
            }
        }
        if total == 0 {
            0.0
        } else {
            red as f32 / total as f32
        }
    }

    fn looks_like_speech_bubble(image: &DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) -> bool {
        let (w, h) = image.dimensions();
        let text_h = y1.saturating_sub(y0).max(1);
        let pad_x = (text_h * 2).max(18);
        let pad_y = (text_h / 2).max(8);
        let rx0 = x0.saturating_sub(pad_x);
        let ry0 = y0.saturating_sub(pad_y);
        let rx1 = x1.saturating_add(pad_x).min(w);
        let ry1 = y1.saturating_add(pad_y).min(h);
        let mut neutral = 0usize;
        let mut bright = 0usize;
        let mut dark = 0usize;
        let mut total = 0usize;
        let mut lum_sum = 0u64;
        let mut color_hist = [0u32; 4096];

        for y in ry0..ry1 {
            for x in rx0..rx1 {
                let p = image.get_pixel(x, y);
                let lo = p[0].min(p[1]).min(p[2]);
                let hi = p[0].max(p[1]).max(p[2]);
                let lum = (77 * p[0] as u32 + 150 * p[1] as u32 + 29 * p[2] as u32) >> 8;
                lum_sum += lum as u64;
                if hi.saturating_sub(lo) < 28 {
                    neutral += 1;
                    if lum > 205 {
                        bright += 1;
                    }
                    if lum < 48 {
                        dark += 1;
                    }
                }
                let bin = (((p[0] as usize >> 4) << 8)
                    | ((p[1] as usize >> 4) << 4)
                    | (p[2] as usize >> 4))
                    & 0xFFF;
                color_hist[bin] += 1;
                total += 1;
            }
        }
        if total == 0 {
            return false;
        }

        // 1. Bóng thoại trung tính kinh điển (trắng sáng hoặc đen suy nghĩ)
        let is_neutral_bubble =
            neutral * 100 / total > 68 && (bright * 100 / total > 48 || dark * 100 / total > 48);
        if is_neutral_bubble {
            return true;
        }

        // 2. Bóng thoại có màu (hệ thống cyan nhạt, giấy da vàng nhạt, phép thuật tím nhạt):
        // Màu nền chiếm tỷ lệ áp đảo (> 52% toàn bộ vùng bao quanh chữ) VÀ có độ sáng rõ rệt (lum trung bình > 155)
        let lum_avg = (lum_sum / total as u64) as u32;
        let max_bin_count = color_hist.iter().copied().max().unwrap_or(0);
        if (max_bin_count as usize * 100 / total) >= 52 && lum_avg > 155 {
            return true;
        }

        false
    }

    // ============================================================
    // XÓA THEO DẤU TỪ VISION (Narration V2 Analyst)
    // Vision quyết định NGỮ NGHĨA (dòng nào là quảng cáo/watermark),
    // RapidOCR quyết định TỌA ĐỘ chính xác, LaMa xóa.
    // ============================================================

    fn collect_line_infos(image: &DynamicImage, words: Vec<OcrWord>) -> Vec<OcrLineInfo> {
        let (width, height) = image.dimensions();
        let (width_f, height_f) = (width.max(1) as f32, height.max(1) as f32);
        let mut infos = Vec::new();
        for line in Self::group_ocr_lines(words) {
            let text = line
                .iter()
                .map(|w| w.text.as_str())
                .collect::<Vec<_>>()
                .join(" ");
            if text.trim().is_empty() {
                continue;
            }
            let x0 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[0]))
                .fold(f64::INFINITY, f64::min)
                .floor()
                .max(0.0) as u32;
            let y0 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[1]))
                .fold(f64::INFINITY, f64::min)
                .floor()
                .max(0.0) as u32;
            let x1 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[0]))
                .fold(f64::NEG_INFINITY, f64::max)
                .ceil()
                .min(width as f64) as u32;
            let y1 = line
                .iter()
                .flat_map(|w| w.polygon.iter().map(|p| p[1]))
                .fold(f64::NEG_INFINITY, f64::max)
                .ceil()
                .min(height as f64) as u32;
            if x1 <= x0 || y1 <= y0 {
                continue;
            }
            infos.push(OcrLineInfo {
                fp: Self::line_fingerprint(&text),
                text,
                rect_px: [x0, y0, x1, y1],
                rect_norm: [
                    (y0 as f32 * 1000.0 / height_f) as u32,
                    (x0 as f32 * 1000.0 / width_f) as u32,
                    (y1 as f32 * 1000.0 / height_f).ceil() as u32,
                    (x1 as f32 * 1000.0 / width_f).ceil() as u32,
                ],
                center_norm: (
                    (x0 as f32 + x1 as f32) * 0.5 * 1000.0 / width_f,
                    (y0 as f32 + y1 as f32) * 0.5 * 1000.0 / height_f,
                ),
            });
        }
        infos
    }

    fn fingerprint_score(line_fp: &str, quote_fp: &str) -> f32 {
        if quote_fp.chars().count() >= 6
            && (line_fp.contains(quote_fp) || quote_fp.contains(line_fp))
        {
            return 1.0;
        }
        let a = Self::char_bigrams(line_fp);
        let b = Self::char_bigrams(quote_fp);
        let min_len = a.len().min(b.len());
        if min_len == 0 {
            return 0.0;
        }
        a.intersection(&b).count() as f32 / min_len as f32
    }

    /// Khớp 1 quote vision với các dòng OCR: ưu tiên dòng nằm trong hint_box.
    fn match_mark_to_lines(mark: &MarkedAdLine, lines: &[OcrLineInfo]) -> Vec<usize> {
        let quote_fp = Self::line_fingerprint(&mark.text);
        if quote_fp.chars().count() < 3 {
            return Vec::new();
        }
        let mut matched: Vec<(usize, f32)> = lines
            .iter()
            .enumerate()
            .map(|(i, line)| (i, Self::fingerprint_score(&line.fp, &quote_fp)))
            .filter(|(_, score)| *score >= 0.55)
            .collect();
        matched.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(Ordering::Equal));
        if let Some(hint) = mark.hint_box {
            let inside: Vec<usize> = matched
                .iter()
                .filter(|(i, _)| {
                    let (cx, cy) = lines[*i].center_norm;
                    cx >= hint[1] as f32 - 30.0
                        && cx <= hint[3] as f32 + 30.0
                        && cy >= hint[0] as f32 - 30.0
                        && cy <= hint[2] as f32 + 30.0
                })
                .map(|(i, _)| *i)
                .collect();
            if !inside.is_empty() {
                return inside;
            }
        }
        matched.into_iter().map(|(i, _)| i).collect()
    }

    fn norm_box_to_pixels(b: [u32; 4], width: u32, height: u32) -> [u32; 4] {
        [
            ((b[1] as f32 / 1000.0) * width as f32).floor() as u32,
            ((b[0] as f32 / 1000.0) * height as f32).floor() as u32,
            (((b[3] as f32 / 1000.0) * width as f32).ceil() as u32).min(width),
            (((b[2] as f32 / 1000.0) * height as f32).ceil() as u32).min(height),
        ]
    }

    /// Vùng có "mực chữ" đủ dày không (dùng để chặn AI vẽ bừa vùng trống).
    fn region_has_text_ink(image: &DynamicImage, box_px: [u32; 4], pad: u32) -> bool {
        let (width, height) = image.dimensions();
        let x0 = box_px[0].saturating_sub(pad);
        let y0 = box_px[1].saturating_sub(pad);
        let x1 = (box_px[2] + pad).min(width);
        let y1 = (box_px[3] + pad).min(height);
        if x1 <= x0 || y1 <= y0 {
            return false;
        }
        let mut ink = 0usize;
        let mut total = 0usize;
        for y in y0..y1 {
            for x in x0..x1 {
                let p = image.get_pixel(x, y);
                let lo = p[0].min(p[1]).min(p[2]);
                let hi = p[0].max(p[1]).max(p[2]);
                let lum = (77 * p[0] as u32 + 150 * p[1] as u32 + 29 * p[2] as u32) >> 8;
                if lum < 90 || hi.saturating_sub(lo) >= 58 {
                    ink += 1;
                }
                total += 1;
            }
        }
        total > 0 && ink * 100 / total >= 3
    }

    /// Xóa các vùng chữ được vision đánh dấu trên MỘT frame.
    /// OCR snap lại quote → box chính xác; guard bóng thoại; hint_box chỉ dùng khi OCR bó tay.
    fn clean_marked_frame_sync(
        path: &Path,
        marks: &[MarkedAdLine],
    ) -> Result<FrameCleanOutcome, String> {
        if marks.is_empty() {
            return Ok(FrameCleanOutcome::default());
        }
        let image = crate::image_workflow::open_image_robust(path)
            .map_err(|e| format!("Không mở được frame {:?}: {e}", path))?;
        let (width, height) = image.dimensions();
        let mut ocr = Self::ocr_words_for_files(&[path.to_path_buf()])
            .map_err(|e| format!("Không chạy được OCR offline: {e}"))?;
        let words = ocr.pop().map(|r| r.words).unwrap_or_default();
        let lines = Self::collect_line_infos(&image, words);

        let mut boxes: Vec<[u32; 4]> = Vec::new();
        let mut unresolved: Vec<MarkedAdLine> = Vec::new();
        for mark in marks {
            let matched = Self::match_mark_to_lines(mark, &lines);
            if !matched.is_empty() {
                for idx in matched {
                    let line = &lines[idx];
                    if std::env::var("MK_WATERMARK_DEBUG").is_ok() {
                        eprintln!(
                            "[wm-mark] quote={:?} -> line={:?} rect={:?}",
                            mark.text, line.text, line.rect_px
                        );
                    }
                    let is_bubble = Self::looks_like_speech_bubble(
                        &image,
                        line.rect_px[0],
                        line.rect_px[1],
                        line.rect_px[2],
                        line.rect_px[3],
                    );
                    let keep = is_bubble
                        && !Self::has_red_ad_text(
                            &image,
                            line.rect_px[0],
                            line.rect_px[1],
                            line.rect_px[2],
                            line.rect_px[3],
                        );
                    if keep {
                        continue;
                    }
                    boxes.push(line.rect_norm);
                }
                continue;
            }
            if let Some(hint) = mark.hint_box {
                let hint_px = Self::norm_box_to_pixels(hint, width, height);
                let is_bubble = Self::looks_like_speech_bubble(
                    &image, hint_px[0], hint_px[1], hint_px[2], hint_px[3],
                );
                if !is_bubble && Self::region_has_text_ink(&image, hint_px, 4) {
                    boxes.push(hint);
                    continue;
                }
            }
            unresolved.push(mark.clone());
        }

        boxes.sort();
        boxes.dedup();
        if !boxes.is_empty() {
            Self::inpaint_ad_text_with_worker(&[(path.to_path_buf(), boxes.clone())])
                .map_err(|e| format!("Inpaint thất bại: {e}"))?;
        }
        Ok(FrameCleanOutcome {
            cleaned_boxes: boxes.len(),
            unresolved,
        })
    }

    /// Xóa các vùng (0..1000) do AI fallback trả về: snap vào dòng OCR giao vùng,
    /// không có dòng nào thì dùng chính vùng nếu có mực chữ.
    fn clean_regions_sync(path: &Path, regions: &[[u32; 4]]) -> Result<usize, String> {
        if regions.is_empty() {
            return Ok(0);
        }
        let image = crate::image_workflow::open_image_robust(path)
            .map_err(|e| format!("Không mở được frame {:?}: {e}", path))?;
        let (width, height) = image.dimensions();
        let mut ocr = Self::ocr_words_for_files(&[path.to_path_buf()])
            .map_err(|e| format!("Không chạy được OCR offline: {e}"))?;
        let words = ocr.pop().map(|r| r.words).unwrap_or_default();
        let lines = Self::collect_line_infos(&image, words);

        let mut boxes: Vec<[u32; 4]> = Vec::new();
        for region in regions {
            let region_px = Self::norm_box_to_pixels(*region, width, height);
            let mut snapped = false;
            for line in &lines {
                let ix0 = line.rect_px[0].max(region_px[0]);
                let iy0 = line.rect_px[1].max(region_px[1]);
                let ix1 = line.rect_px[2].min(region_px[2]);
                let iy1 = line.rect_px[3].min(region_px[3]);
                if ix1 <= ix0 || iy1 <= iy0 {
                    continue;
                }
                let line_area = (line.rect_px[2] - line.rect_px[0]).max(1)
                    * (line.rect_px[3] - line.rect_px[1]).max(1);
                let inter_area = (ix1 - ix0) * (iy1 - iy0);
                if inter_area * 100 / line_area < 30 {
                    continue;
                }
                if Self::looks_like_speech_bubble(
                    &image,
                    line.rect_px[0],
                    line.rect_px[1],
                    line.rect_px[2],
                    line.rect_px[3],
                ) && !Self::has_red_ad_text(
                    &image,
                    line.rect_px[0],
                    line.rect_px[1],
                    line.rect_px[2],
                    line.rect_px[3],
                ) {
                    continue;
                }
                boxes.push(line.rect_norm);
                snapped = true;
            }
            if !snapped
                && Self::region_has_text_ink(&image, region_px, 4)
                && !Self::looks_like_speech_bubble(
                    &image,
                    region_px[0],
                    region_px[1],
                    region_px[2],
                    region_px[3],
                )
            {
                boxes.push(*region);
            }
        }
        boxes.sort();
        boxes.dedup();
        if boxes.is_empty() {
            return Ok(0);
        }
        Self::inpaint_ad_text_with_worker(&[(path.to_path_buf(), boxes.clone())])
            .map_err(|e| format!("Inpaint thất bại: {e}"))?;
        Ok(boxes.len())
    }

    /// Xóa theo dấu vision cho nhiều frame (tuần tự từng frame, chạy trên blocking pool).
    pub async fn clean_marked_frames(
        &self,
        items: Vec<(PathBuf, Vec<MarkedAdLine>)>,
    ) -> Result<Vec<(PathBuf, FrameCleanOutcome)>> {
        let mut outcomes = Vec::with_capacity(items.len());
        for (path, marks) in items {
            let path_for_task = path.clone();
            let outcome = tokio::task::spawn_blocking(move || {
                let marks_for_err = marks.clone();
                match Self::clean_marked_frame_sync(&path_for_task, &marks) {
                    Ok(outcome) => outcome,
                    Err(error) => {
                        log::warn!(
                            "[Watermark] Không xóa được frame {:?}: {}",
                            path_for_task,
                            error
                        );
                        FrameCleanOutcome {
                            cleaned_boxes: 0,
                            unresolved: marks_for_err,
                        }
                    }
                }
            })
            .await
            .unwrap_or_default();
            outcomes.push((path, outcome));
        }
        Ok(outcomes)
    }

    /// Xóa vùng do AI fallback trả về (kết quả = số box đã xóa, lỗi coi như 0).
    pub async fn clean_regions(&self, path: PathBuf, regions: Vec<[u32; 4]>) -> usize {
        tokio::task::spawn_blocking(move || match Self::clean_regions_sync(&path, &regions) {
            Ok(count) => count,
            Err(error) => {
                log::warn!("[Watermark] AI-region inpaint lỗi {:?}: {}", path, error);
                0
            }
        })
        .await
        .unwrap_or(0)
    }

    /// AI xác nhận box heuristic: mỗi lần gửi tối đa 8 ô cắt (text + cảnh quanh nó) ghép lưới.
    /// Chạy song song tối đa 6 ảnh cùng lúc và dừng sớm nếu có `cancel_flag`.
    /// Chỉ giữ box model kết luận "credit"; "story"/"unknown" bị bỏ.
    /// Lỗi AI (mạng, JSON) → giữ nguyên box của lần chọn heuristic.
    async fn ai_filter_boxes(
        cfg: &AiVerifyConfig,
        per_file: Vec<(PathBuf, Vec<AdBoxes>)>,
        cancel_flag: Option<Arc<AtomicBool>>,
    ) -> Vec<(PathBuf, Vec<AdBoxes>)> {
        const BATCH: usize = 8;
        const AI_CONCURRENCY: usize = 6;
        let total = per_file.len();
        let mut slots: Vec<Option<(PathBuf, Vec<AdBoxes>)>> = vec![None; total];
        let client = Arc::new(reqwest::Client::new());
        let sem = Arc::new(tokio::sync::Semaphore::new(AI_CONCURRENCY));
        let mut join_set = tokio::task::JoinSet::new();

        for (idx, (path, boxes)) in per_file.into_iter().enumerate() {
            if cancel_flag
                .as_ref()
                .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                || boxes.is_empty()
            {
                slots[idx] = Some((path, boxes));
                continue;
            }
            let client = Arc::clone(&client);
            let sem = Arc::clone(&sem);
            let cfg = cfg.clone();
            let task_cancel = cancel_flag.clone();
            join_set.spawn(async move {
                let Ok(_permit) = sem.acquire_owned().await else {
                    return (idx, (path, boxes));
                };
                if task_cancel
                    .as_ref()
                    .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                {
                    return (idx, (path, boxes));
                }
                let open_path = path.clone();
                let image_res = tokio::task::spawn_blocking(move || {
                    crate::image_workflow::open_image_robust(&open_path)
                })
                .await;
                let image = match image_res {
                    Ok(Ok(img)) => img,
                    _ => return (idx, (path, boxes)),
                };
                let mut kept = Vec::new();
                let mut cancelled = false;
                for chunk in boxes.chunks(BATCH) {
                    if task_cancel
                        .as_ref()
                        .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                    {
                        cancelled = true;
                        break;
                    }
                    let preview: Vec<[u32; 4]> = chunk.iter().map(|b| b.box_2d).collect();
                    match Self::ai_judge_boxes(&client, &cfg, &image, &preview).await {
                        Ok(flags) if flags.len() == chunk.len() => {
                            for (item, is_credit) in chunk.iter().zip(flags) {
                                if is_credit {
                                    kept.push(item.clone());
                                }
                            }
                        }
                        _ => kept.extend_from_slice(chunk),
                    }
                }
                if cancelled {
                    return (idx, (path, boxes));
                }
                (idx, (path, kept))
            });
        }

        while let Some(res) = join_set.join_next().await {
            if let Ok((idx, item)) = res {
                slots[idx] = Some(item);
            }
        }
        slots.into_iter().flatten().collect()
    }

    /// Ghép các ô crop thành lưới 2 cột (hàng trên xuống, trái sang phải) để gửi 1 ảnh.
    fn compose_judge_grid(strips: &[DynamicImage], cell_w: u32, gap: u32) -> image::RgbImage {
        let cols = if strips.len() <= 1 { 1 } else { 2 };
        let rows = strips.len().div_ceil(cols);
        let cell_h = strips.iter().map(|s| s.height()).max().unwrap_or(1).max(1);
        let canvas_w = cols as u32 * cell_w + gap * (cols as u32 - 1);
        let canvas_h = rows as u32 * cell_h + gap * (rows as u32 - 1);
        let mut canvas = image::RgbImage::from_pixel(
            canvas_w.max(1),
            canvas_h.max(1),
            image::Rgb([225, 225, 225]),
        );
        for (index, strip) in strips.iter().enumerate() {
            let row = index / cols;
            let col = index % cols;
            let cell_x = col as u32 * (cell_w + gap);
            let cell_y = row as u32 * (cell_h + gap);
            let cell = image::RgbImage::from_pixel(cell_w, cell_h, image::Rgb([255, 255, 255]));
            image::imageops::overlay(&mut canvas, &cell, cell_x as i64, cell_y as i64);
            let x = cell_x + (cell_w - strip.width()) / 2;
            let y = cell_y + (cell_h - strip.height()) / 2;
            image::imageops::overlay(&mut canvas, &strip.to_rgb8(), x as i64, y as i64);
        }
        canvas
    }

    async fn ai_judge_boxes(
        client: &reqwest::Client,
        cfg: &AiVerifyConfig,
        image: &DynamicImage,
        boxes: &[[u32; 4]],
    ) -> Result<Vec<bool>> {
        use base64::Engine;
        use image::codecs::jpeg::JpegEncoder;
        use image::imageops::FilterType;

        let (w, h) = image.dimensions();
        let cell_w = 520u32;
        let pad = 6u32;
        let mut strips: Vec<DynamicImage> = Vec::with_capacity(boxes.len());
        for b in boxes {
            let x0 = ((b[1] as u64 * w as u64) / 1000) as u32;
            let y0 = ((b[0] as u64 * h as u64) / 1000) as u32;
            let x1 = (((b[3] as u64 * w as u64) / 1000) as u32).min(w);
            let y1 = (((b[2] as u64 * h as u64) / 1000) as u32).min(h);
            let (cx0, cy0) = (x0.saturating_sub(pad), y0.saturating_sub(pad));
            let (cx1, cy1) = ((x1 + pad).min(w), (y1 + pad).min(h));
            if cx1 <= cx0 || cy1 <= cy0 {
                return Err(anyhow!("box rỗng"));
            }
            let crop = image.crop_imm(cx0, cy0, cx1 - cx0, cy1 - cy0);
            let scale = (cell_w as f32 / crop.width().max(1) as f32)
                .min(320.0 / crop.height().max(1) as f32)
                .min(2.0);
            let nw = ((crop.width() as f32 * scale).round() as u32).max(1);
            let nh = ((crop.height() as f32 * scale).round() as u32).max(1);
            strips.push(crop.resize_exact(nw, nh, FilterType::Triangle));
        }
        if strips.is_empty() {
            return Ok(Vec::new());
        }
        // Ghép lưới 2 cột để mỗi ô giữ độ phân giải tốt hơn so với xếp dọc 1 cột dài.
        let cols = if strips.len() <= 1 { 1 } else { 2 };
        let canvas = Self::compose_judge_grid(&strips, cell_w, 12);
        let mut buf = Vec::new();
        JpegEncoder::new_with_quality(&mut buf, 88)
            .encode_image(&DynamicImage::ImageRgb8(canvas))?;
        let b64 = base64::engine::general_purpose::STANDARD.encode(&buf);
        let prompt = format!(
            "Ảnh là lưới {cols} cột gồm {count} ô cắt từ trang truyện tranh, ngăn cách bởi viền xám. \
             Mỗi ô là một vùng chữ (kèm cảnh quanh nó). Đọc các ô theo thứ tự hàng trên xuống, \
             trong mỗi hàng từ trái sang phải; hàng cuối có thể thiếu ô. \
             Phân loại từng ô theo thứ tự đó: \"credit\" nếu là credit/quảng cáo của nhóm dịch, website, kênh YouTube, \
             mời theo dõi, cảnh báo reup/ăn cắp, hoặc logo thương hiệu; \"story\" nếu là lời thoại nhân vật, lời kể, \
             text hệ thống/nhiệm vụ/thông báo bên trong cốt truyện. \
             Chỉ trả JSON đúng định dạng: {{\"verdicts\":[...]}} với đúng {count} phần tử, mỗi phần tử là \"credit\" hoặc \"story\", không giải thích.",
            cols = cols,
            count = strips.len(),
        );
        let messages = vec![crate::narration_v2::ai_call::ChatMessage::user_multimodal(
            prompt,
            vec![("image/jpeg".to_string(), b64)],
        )];
        let (raw, _tier) = crate::narration_v2::router::chat_complete_tiered(
            client,
            &cfg.targets,
            &messages,
            cfg.timeout_secs,
            Some(600),
        )
        .await?;
        let data = crate::narration_v2::json_parse::parse_json_object(&raw).ok_or_else(|| {
            anyhow!(
                "AI trả JSON không hợp lệ: {}",
                raw.chars().take(160).collect::<String>()
            )
        })?;
        let arr = data
            .get("verdicts")
            .and_then(|v| v.as_array())
            .ok_or_else(|| anyhow!("AI thiếu mảng 'verdicts'"))?;
        Ok(arr
            .iter()
            .map(|v| {
                v.as_str()
                    .unwrap_or("unknown")
                    .to_lowercase()
                    .starts_with("credit")
            })
            .collect())
    }

    fn parse_ai_detection_regions(raw: &str, tile_count: usize) -> Result<Vec<(usize, [u32; 4])>> {
        let data = crate::narration_v2::json_parse::parse_json_object(raw)
            .ok_or_else(|| anyhow!("AI trả JSON không hợp lệ khi quét toàn ảnh"))?;
        let regions = data
            .get("regions")
            .and_then(|value| value.as_array())
            .ok_or_else(|| anyhow!("AI thiếu mảng 'regions'"))?;
        anyhow::ensure!(regions.len() <= tile_count * 8, "AI trả quá nhiều vùng");
        let mut parsed = Vec::with_capacity(regions.len());
        for region in regions {
            let tile = region
                .get("tile")
                .and_then(|value| value.as_u64())
                .and_then(|value| usize::try_from(value).ok())
                .ok_or_else(|| anyhow!("AI trả tile không hợp lệ"))?;
            anyhow::ensure!(tile < tile_count, "AI trả tile ngoài phạm vi");
            let values = region
                .get("box_2d")
                .and_then(|value| value.as_array())
                .ok_or_else(|| anyhow!("AI thiếu box_2d"))?;
            anyhow::ensure!(values.len() == 4, "AI trả box_2d sai số tọa độ");
            let coords = values
                .iter()
                .map(|value| {
                    value
                        .as_u64()
                        .and_then(|number| u32::try_from(number).ok())
                        .ok_or_else(|| anyhow!("AI trả tọa độ không phải số nguyên"))
                })
                .collect::<Result<Vec<_>>>()?;
            let [y0, x0, y1, x1] = [coords[0], coords[1], coords[2], coords[3]];
            anyhow::ensure!(
                x1 <= 1000 && y1 <= 1000 && x1 > x0 && y1 > y0,
                "AI trả box nằm ngoài ảnh hoặc rỗng"
            );
            let area = (x1 - x0) as u64 * (y1 - y0) as u64;
            anyhow::ensure!(
                area > 0 && area < 990_000,
                "AI trả box rỗng hoặc phủ gần hết tile"
            );
            parsed.push((tile, [y0, x0, y1, x1]));
        }
        Ok(parsed)
    }

    /// Vision quét ảnh theo các tile có chồng lấn để giữ rõ chữ trên trang dài.
    /// Kết quả chỉ được đưa vào danh sách chờ duyệt; không tự động xóa.
    async fn ai_detect_page_boxes(
        client: &reqwest::Client,
        cfg: &AiVerifyConfig,
        image: &DynamicImage,
        ocr_words: &[OcrWord],
    ) -> Result<Vec<AdBoxes>> {
        use base64::Engine;
        use image::codecs::jpeg::JpegEncoder;

        const TILE_SIZE: u32 = 1536;
        const TILE_STEP: u32 = 1344;
        const TILES_PER_REQUEST: usize = 4;
        let (width, height) = image.dimensions();
        let starts = |size: u32| {
            let mut values = vec![0];
            if size > TILE_SIZE {
                let mut start = 0;
                while start + TILE_SIZE < size {
                    let next = (start + TILE_STEP).min(size - TILE_SIZE);
                    if values.last() == Some(&next) {
                        break;
                    }
                    values.push(next);
                    start = next;
                }
            }
            values
        };
        let mut tiles = Vec::new();
        for y in starts(height) {
            for x in starts(width) {
                let tile_width = TILE_SIZE.min(width - x);
                let tile_height = TILE_SIZE.min(height - y);
                tiles.push((x, y, image.crop_imm(x, y, tile_width, tile_height)));
            }
        }

        let mut found = Vec::new();
        for batch_start in (0..tiles.len()).step_by(TILES_PER_REQUEST) {
            let batch_end = (batch_start + TILES_PER_REQUEST).min(tiles.len());
            let batch = &tiles[batch_start..batch_end];
            let mut images = Vec::with_capacity(batch.len());
            for (_, _, tile) in batch {
                let mut buf = Vec::new();
                JpegEncoder::new_with_quality(&mut buf, 88).encode_image(tile)?;
                images.push((
                    "image/jpeg".to_string(),
                    base64::engine::general_purpose::STANDARD.encode(&buf),
                ));
            }
            let tile_dimensions = batch
                .iter()
                .enumerate()
                .map(|(index, (_, _, tile))| {
                    format!("tile {index}: {}x{} px", tile.width(), tile.height())
                })
                .collect::<Vec<_>>()
                .join("; ");
            let prompt = format!(
                "Đây là {} ảnh cắt liên tiếp từ một trang truyện tranh, theo đúng thứ tự tile 0..{}. Kích thước thật: {}. Tìm CHỈ logo hoặc chữ ghi công/quảng cáo bên ngoài truyện: tên nhóm dịch, website, lời mời theo dõi/ủng hộ, kênh YouTube, cảnh báo reup, logo thương hiệu. Chú ý cả chữ viết dọc, xếp thành cột, chữ bị cách dòng hoặc OCR đọc sai. Bỏ qua tuyệt đối lời thoại trong bóng, lời dẫn, chữ hiệu ứng âm thanh và chữ giao diện thuộc nội dung truyện. Nếu nhiều dòng credit liền nhau thì gộp thành một box ôm trọn khối. Tọa độ 0..1000 phải tính theo từng tile: ymin = pixel_y_trên / chiều_cao_tile * 1000; ymax = pixel_y_dưới / chiều_cao_tile * 1000; xmin/xmax tương tự theo chiều_rộng_tile. Nếu không chắc là credit/logo ngoài truyện thì bỏ qua. Trả JSON đúng dạng {{\"regions\":[{{\"tile\":0,\"box_2d\":[ymin,xmin,ymax,xmax]}}]}}; tile là chỉ số ảnh cắt, tọa độ nguyên 0..1000 theo tile đó, thứ tự [trên,trái,dưới,phải], tối đa 8 vùng mỗi tile. Không giải thích.",
                batch.len(),
                batch.len().saturating_sub(1),
                tile_dimensions
            );
            let messages = vec![crate::narration_v2::ai_call::ChatMessage::user_multimodal(
                prompt, images,
            )];
            let tile_count = batch.len();
            let validator = |raw: &str| -> Result<()> {
                Self::parse_ai_detection_regions(raw, tile_count).map(|_| ())
            };
            let (raw, _tier) = crate::narration_v2::router::chat_complete_tiered_with_validator(
                client,
                &cfg.targets,
                None,
                std::time::Duration::from_secs(60),
                &messages,
                None,
                cfg.timeout_secs,
                Some(900),
                validator,
                None,
                None,
            )
            .await?;
            for (tile_index, local_box) in Self::parse_ai_detection_regions(&raw, tile_count)? {
                let (tile_x, tile_y, tile) = &batch[tile_index];
                let tile_width = tile.width();
                let tile_height = tile.height();
                let px = |value: u32, origin: u32, span: u32| {
                    origin + ((span as u64 * value as u64) / 1000) as u32
                };
                let [y0, x0, y1, x1] = local_box;
                let (gx0, gy0, gx1, gy1) = (
                    px(x0, *tile_x, tile_width),
                    px(y0, *tile_y, tile_height),
                    px(x1, *tile_x, tile_width),
                    px(y1, *tile_y, tile_height),
                );
                let norm_start =
                    |value: u32, span: u32| ((value as u64 * 1000) / span as u64) as u32;
                let norm_end = |value: u32, span: u32| {
                    ((value as u64 * 1000 + span as u64 - 1) / span as u64).min(1000) as u32
                };
                let box_2d = [
                    norm_start(gy0, height),
                    norm_start(gx0, width),
                    norm_end(gy1, height),
                    norm_end(gx1, width),
                ];
                found.push(AdBoxes {
                    box_2d,
                    // Dùng box AI làm mask trực tiếp; tránh dò màu bỏ sót chữ đen/xám.
                    masks: vec![box_2d],
                    polygon: Self::text_contour(image, ocr_words, box_2d, width, height),
                });
            }
        }
        Ok(found)
    }
    /// Dùng IoU để box AI lớn hơn vẫn bổ sung được vùng OCR chưa phủ.
    fn ai_box_is_duplicate(old: [u32; 4], new: [u32; 4]) -> bool {
        let intersection = old[3].min(new[3]).saturating_sub(old[1].max(new[1])) as u64
            * old[2].min(new[2]).saturating_sub(old[0].max(new[0])) as u64;
        let area =
            |b: [u32; 4]| b[3].saturating_sub(b[1]) as u64 * b[2].saturating_sub(b[0]) as u64;
        let union = area(old) + area(new) - intersection;
        union > 0 && intersection * 100 >= union * 65
    }

    /// Kiểm tra nhanh ảnh có hoàn toàn đơn sắc (trắng/đen trơn) để bỏ qua AI fallback vô ích.
    fn is_flat_monochrome_image(image: &DynamicImage) -> bool {
        let (w, h) = image.dimensions();
        if w == 0 || h == 0 {
            return true;
        }
        let rgb = image.to_rgb8();
        let step_x = (w / 12).max(1);
        let step_y = (h / 16).max(1);
        let mut min_l = 255u8;
        let mut max_l = 0u8;
        let mut y = 0;
        while y < h {
            let mut x = 0;
            while x < w {
                let p = rgb.get_pixel(x, y);
                let luma = ((p[0] as u16 * 30 + p[1] as u16 * 59 + p[2] as u16 * 11) / 100) as u8;
                min_l = min_l.min(luma);
                max_l = max_l.max(luma);
                if max_l.saturating_sub(min_l) >= 24 {
                    return false;
                }
                x += step_x;
            }
            y += step_y;
        }
        true
    }

    async fn ai_enhance_boxes(
        cfg: &AiVerifyConfig,
        per_file: Vec<(PathBuf, Vec<AdBoxes>)>,
        ocr_words_by_path: &std::collections::HashMap<String, Vec<OcrWord>>,
        cancel_flag: Option<Arc<AtomicBool>>,
    ) -> Vec<(PathBuf, Vec<AdBoxes>)> {
        const AI_CONCURRENCY: usize = 6;
        let mut out = Self::ai_filter_boxes(cfg, per_file, cancel_flag.clone()).await;
        if cancel_flag
            .as_ref()
            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
        {
            return out;
        }

        let client = Arc::new(reqwest::Client::new());
        let sem = Arc::new(tokio::sync::Semaphore::new(AI_CONCURRENCY));
        let mut join_set = tokio::task::JoinSet::new();

        for (idx, (path, boxes)) in out.iter().enumerate() {
            if cancel_flag
                .as_ref()
                .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
            {
                break;
            }
            let Some(words) = ocr_words_by_path
                .get(&path.to_string_lossy().into_owned())
                .cloned()
            else {
                continue;
            };
            let path_clone = path.clone();
            let existing_boxes = boxes.clone();
            let client = Arc::clone(&client);
            let sem = Arc::clone(&sem);
            let cfg = cfg.clone();
            let task_cancel = cancel_flag.clone();

            join_set.spawn(async move {
                let Ok(_permit) = sem.acquire_owned().await else {
                    return (idx, Vec::new());
                };
                if task_cancel
                    .as_ref()
                    .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                {
                    return (idx, Vec::new());
                }
                let open_path = path_clone.clone();
                let prep = tokio::task::spawn_blocking(move || {
                    let image = crate::image_workflow::open_image_robust(&open_path).ok()?;
                    if !Self::ocr_needs_vision_fallback(&words, image.width(), image.height()) {
                        return None;
                    }
                    if words.is_empty() && Self::is_flat_monochrome_image(&image) {
                        return None;
                    }
                    Some((image, words))
                })
                .await
                .ok()
                .flatten();

                let Some((image, words)) = prep else {
                    return (idx, Vec::new());
                };
                if task_cancel
                    .as_ref()
                    .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                {
                    return (idx, Vec::new());
                }
                match Self::ai_detect_page_boxes(&client, &cfg, &image, &words).await {
                    Ok(detected) => {
                        if task_cancel
                            .as_ref()
                            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                        {
                            return (idx, Vec::new());
                        }
                        let extra: Vec<AdBoxes> = detected
                            .into_iter()
                            .filter(|item| {
                                !existing_boxes
                                    .iter()
                                    .any(|old| Self::ai_box_is_duplicate(old.box_2d, item.box_2d))
                            })
                            .collect();
                        (idx, extra)
                    }
                    Err(error) => {
                        log::warn!(
                            "[Watermark] AI fallback không quét được ảnh {:?}: {}",
                            path_clone,
                            error
                        );
                        (idx, Vec::new())
                    }
                }
            });
        }

        while let Some(res) = join_set.join_next().await {
            if let Ok((idx, extra)) = res {
                for item in extra {
                    let duplicate = out[idx]
                        .1
                        .iter()
                        .any(|old| Self::ai_box_is_duplicate(old.box_2d, item.box_2d));
                    if !duplicate {
                        out[idx].1.push(item);
                    }
                }
            }
        }
        out
    }

    /// Pha OCR + chọn box + AI xác nhận, KHÔNG sửa ảnh.
    pub async fn detect_ad_boxes(
        &self,
        files: &[DownloadCropFile],
        event_hub: Option<&EventHub>,
        ai: Option<&AiVerifyConfig>,
    ) -> Result<Vec<(PathBuf, Vec<AdBoxes>)>> {
        self.compute_ad_boxes(files, event_hub, ai, None).await
    }

    /// Giống `detect_ad_boxes` nhưng hỗ trợ cờ hủy `cancel_flag` để dừng sớm giữa chừng.
    pub async fn detect_ad_boxes_with_cancel(
        &self,
        files: &[DownloadCropFile],
        event_hub: Option<&EventHub>,
        ai: Option<&AiVerifyConfig>,
        cancel_flag: Option<Arc<AtomicBool>>,
    ) -> Result<Vec<(PathBuf, Vec<AdBoxes>)>> {
        self.compute_ad_boxes(files, event_hub, ai, cancel_flag).await
    }

    /// Inpaint các box đã chọn lên file gốc — gọi lúc lưu/xuất.
    pub async fn apply_ad_boxes(
        results: &[(PathBuf, Vec<[u32; 4]>)],
        event_hub: Option<&EventHub>,
    ) -> Result<usize> {
        Self::apply_ad_boxes_with_worker(results, event_hub, Self::inpaint_ad_text_with_worker)
            .await
    }

    async fn apply_ad_boxes_with_worker<F>(
        results: &[(PathBuf, Vec<[u32; 4]>)],
        event_hub: Option<&EventHub>,
        worker: F,
    ) -> Result<usize>
    where
        F: Fn(&[(PathBuf, Vec<[u32; 4]>)]) -> Result<()> + Send + Sync + 'static,
    {
        let worker = Arc::new(worker);
        let mut total = 0usize;
        let total_files = results.len();
        let mut done_files = 0usize;
        let chunk_size = (total_files / 4).clamp(4, 16);
        let chunks: Vec<&[(PathBuf, Vec<[u32; 4]>)]> = results.chunks(chunk_size).collect();
        // 2 worker song song: thư mục 15-20k ảnh quét một mình mất nhiều giờ.
        // Mỗi worker vẫn xử lý ảnh tuần tự nên không tăng RAM quá mức.
        for group in chunks.chunks(2) {
            let handles: Vec<_> = group
                .iter()
                .map(|chunk| {
                    let owned: Vec<(PathBuf, Vec<[u32; 4]>)> = chunk.to_vec();
                    let len = owned.len();
                    let worker = Arc::clone(&worker);
                    tokio::task::spawn_blocking(move || -> Result<(usize, usize)> {
                        let count: usize = owned.iter().map(|(_, b)| b.len()).sum();
                        if count > 0 {
                            worker(&owned)?;
                        }
                        Ok((count, len))
                    })
                })
                .collect();
            let mut first_error = None;
            for handle in handles {
                let outcome = handle
                    .await
                    .map_err(|e| anyhow!("Task inpaint kết thúc bất thường: {e}"))
                    .and_then(|result| result);
                let (count, len) = match outcome {
                    Ok(value) => value,
                    Err(error) => {
                        // spawn_blocking không bị huỷ khi thả JoinHandle. Chờ hết
                        // worker đang ghi ảnh rồi mới báo lỗi và dừng lô kế tiếp.
                        if first_error.is_none() {
                            first_error = Some(error);
                        } else {
                            log::warn!("[Watermark] Worker inpaint khác cũng lỗi: {error}");
                        }
                        continue;
                    }
                };
                total += count;
                done_files += len;
                if let Some(hub) = event_hub {
                    let percent = if total_files == 0 {
                        100
                    } else {
                        ((done_files as f32 / total_files as f32) * 100.0).round() as u32
                    };
                    hub.emit(
                        "crop:watermark_progress",
                        serde_json::json!({
                            "completed": done_files,
                            "total": total_files,
                            "percent": percent,
                            "is_source_cleaning": true
                        }),
                    );
                }
            }
            if let Some(error) = first_error {
                return Err(error);
            }
        }
        Ok(total)
    }

    /// Quét và xoá ngay (luồng cũ) = detect + apply.
    pub async fn process_and_clean_files(
        &self,
        files: &[DownloadCropFile],
        event_hub: Option<&EventHub>,
        ai: Option<&AiVerifyConfig>,
    ) -> Result<usize> {
        let results = self.compute_ad_boxes(files, event_hub, ai, None).await?;
        // Inpaint bằng mask từng từ để không xoá tranh giữa các chữ.
        let flat: Vec<(PathBuf, Vec<[u32; 4]>)> = results
            .iter()
            .map(|(path, items)| {
                let mut boxes: Vec<[u32; 4]> = Vec::new();
                for item in items {
                    if item.masks.is_empty() {
                        boxes.push(item.box_2d);
                    } else {
                        boxes.extend(item.masks.iter().copied());
                    }
                }
                (path.clone(), boxes)
            })
            .collect();
        Self::apply_ad_boxes(&flat, event_hub).await
    }

    async fn compute_ad_boxes(
        &self,
        files: &[DownloadCropFile],
        event_hub: Option<&EventHub>,
        ai: Option<&AiVerifyConfig>,
        cancel_flag: Option<Arc<AtomicBool>>,
    ) -> Result<Vec<(PathBuf, Vec<AdBoxes>)>> {
        if cancel_flag
            .as_ref()
            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
        {
            anyhow::bail!("Đã hủy bởi người dùng");
        }
        if files.is_empty() {
            return Ok(Vec::new());
        }

        let total = files.len();
        let all_paths: Vec<PathBuf> = files.iter().map(|f| PathBuf::from(&f.path)).collect();
        // Gộp 32 ảnh/lần gọi worker: giảm ~4 lần số lần khởi động Python sidecar
        // (mỗi lần mất vài giây) trên thư mục hàng chục nghìn ảnh.
        let ocr_chunk_size = (total / 4).clamp(16, 64);
        let chunks: Vec<Vec<PathBuf>> = all_paths
            .chunks(ocr_chunk_size)
            .map(|c| c.to_vec())
            .collect();

        let emit_progress = |hub: Option<&EventHub>, done: usize, phase_ocr: bool| {
            if let Some(hub) = hub {
                let half = total / 2;
                // OCR pass chiếm 0..50%, chọn box + inpaint chiếm 50..100%
                let completed = if phase_ocr {
                    done.min(half)
                } else {
                    half + (done.min(total - half))
                };
                hub.emit(
                    "crop:watermark_progress",
                    serde_json::json!({
                        "completed": completed,
                        "total": total,
                        "percent": ((completed as f32 / total as f32) * 100.0).round() as u32,
                        "is_source_cleaning": true
                    }),
                );
            }
        };

        // ---- PHA 1: OCR toàn bộ ảnh (chỉ đọc words), chặn rồi mới phân cụm ----
        let ocr_counter = Arc::new(AtomicUsize::new(0));
        let mut ocr_failures: Vec<String> = Vec::new();
        let mut all_ocr: Vec<OcrImageResult> = Vec::with_capacity(total);
        // Chạy tuần tự 1 chunk mỗi lần với worker ưu tiên thấp để không nghẽn CPU
        for group in chunks.chunks(2) {
            if cancel_flag
                .as_ref()
                .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
            {
                anyhow::bail!("Đã hủy bởi người dùng");
            }
            let handles: Vec<_> = group
                .iter()
                .map(|chunk| {
                    let chunk = chunk.clone();
                    let counter = Arc::clone(&ocr_counter);
                    tokio::task::spawn_blocking(move || {
                        let res = Self::ocr_words_for_files(&chunk);
                        let done =
                            counter.fetch_add(chunk.len(), AtomicOrdering::SeqCst) + chunk.len();
                        (res, done)
                    })
                })
                .collect();
            for handle in handles {
                let (res, done) = handle
                    .await
                    .map_err(|e| anyhow!("Task OCR kết thúc bất thường: {e}"))?;
                match res {
                    Ok(mut results) => all_ocr.append(&mut results),
                    Err(e) => ocr_failures.push(e.to_string()),
                }
                emit_progress(event_hub, done, true);
            }
        }
        if cancel_flag
            .as_ref()
            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
        {
            anyhow::bail!("Đã hủy bởi người dùng");
        }
        if !ocr_failures.is_empty() {
            return Err(anyhow!(
                "Quét OCR chưa hoàn tất: {} ảnh lỗi, ví dụ: {}. Không ghi cache; thử lại.",
                ocr_failures.len(),
                ocr_failures.first().map(|s| s.as_str()).unwrap_or("")
            ));
        }

        // Chrome text/rect detection đang tạm tắt (build_chrome_rects trả rỗng để tránh xóa nhầm trang-strip),
        // nên bỏ qua bước đọc dimensions + tính bigram lặp lại ở đây để tiết kiệm I/O và CPU.
        let chrome_texts: Arc<Vec<(String, std::collections::HashSet<String>)>> =
            Arc::new(Vec::new());
        let chrome_rects: Arc<Vec<(ChromeRect, std::collections::HashSet<String>, String)>> =
            Arc::new(Vec::new());
        let footer_logo_seeds = Arc::new(Self::build_footer_logo_seeds(&all_ocr));

        // ---- PHA 2: chọn box theo keyword + chrome (+ AI xác nhận) ----
        let all_ocr = Arc::new(all_ocr);
        let collected: Arc<std::sync::Mutex<Vec<(PathBuf, Vec<AdBoxes>)>>> =
            Arc::new(std::sync::Mutex::new(Vec::with_capacity(total)));
        let clean_counter = Arc::new(AtomicUsize::new(0));
        let mut failures: Vec<String> = Vec::new();
        // Chạy tuần tự 1 chunk mỗi lần với worker ưu tiên thấp để không nghẽn CPU
        for group in chunks.chunks(2) {
            if cancel_flag
                .as_ref()
                .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
            {
                anyhow::bail!("Đã hủy bởi người dùng");
            }
            let handles: Vec<_> = group
                .iter()
                .map(|chunk| {
                    let chunk = chunk.clone();
                    let chunk_len = chunk.len();
                    let chrome = Arc::clone(&chrome_texts);
                    let chrome_rects = Arc::clone(&chrome_rects);
                    let footer_logo_seeds = Arc::clone(&footer_logo_seeds);
                    let counter = Arc::clone(&clean_counter);
                    let all_ocr = Arc::clone(&all_ocr);
                    let collected = Arc::clone(&collected);
                    let ai_cfg = ai.cloned();
                    let chunk_cancel = cancel_flag.clone();
                    tokio::spawn(async move {
                        if chunk_cancel
                            .as_ref()
                            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                        {
                            anyhow::bail!("Đã hủy bởi người dùng");
                        }
                        let chunk_paths: std::collections::HashSet<String> = chunk
                            .iter()
                            .map(|path| path.to_string_lossy().into_owned())
                            .collect();
                        let ocr_words_by_path: std::collections::HashMap<String, Vec<OcrWord>> =
                            all_ocr
                                .iter()
                                .filter(|result| chunk_paths.contains(&result.path))
                                .map(|result| (result.path.clone(), result.words.clone()))
                                .collect();
                        let block_cancel = chunk_cancel.clone();
                        let computed = tokio::task::spawn_blocking(move || {
                            let chunk_set: std::collections::HashSet<String> = chunk
                                .iter()
                                .map(|p| p.to_string_lossy().into_owned())
                                .collect();
                            let mut results: Vec<(PathBuf, Vec<AdBoxes>)> =
                                Vec::with_capacity(chunk.len());
                            for image_result in
                                all_ocr.iter().filter(|r| chunk_set.contains(&r.path))
                            {
                                if block_cancel
                                    .as_ref()
                                    .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                                {
                                    return Err(anyhow!("Đã hủy bởi người dùng"));
                                }
                                let path = PathBuf::from(&image_result.path);
                                let image = crate::image_workflow::open_image_robust(&path).map_err(|e| {
                                    anyhow!("Không mở được ảnh OCR {:?}: {e}", path)
                                })?;
                                let lines = Self::group_ocr_lines(image_result.words.clone());
                                let mut boxes = Self::select_ad_boxes(
                                    &image,
                                    lines.clone(),
                                    &chrome,
                                    &chrome_rects,
                                );
                                let logo = Self::match_footer_logo_seed(&image, &footer_logo_seeds);
                                if let Some(logo_box) = logo {
                                    Self::shrink_redundant_footer_box(
                                        &mut boxes,
                                        logo_box,
                                        &lines,
                                        image.width(),
                                        image.height(),
                                    );
                                    if !boxes.iter().any(|existing| {
                                        Self::boxes_are_near_duplicates(*existing, logo_box)
                                    }) {
                                        boxes.push(logo_box);
                                    }
                                }
                                let mut masks = Self::text_masks_for_boxes(&image, &boxes);
                                if let Some(logo_box) = logo {
                                    if let Some(index) = boxes.iter().position(|b| *b == logo_box) {
                                        masks[index] =
                                            vec![Self::footer_logo_mask(&image, logo_box)];
                                    }
                                }
                                let ad_boxes: Vec<AdBoxes> = boxes
                                    .into_iter()
                                    .zip(masks)
                                    .map(|(box_2d, masks)| AdBoxes {
                                        box_2d,
                                        masks,
                                        polygon: Self::text_contour(
                                            &image,
                                            &image_result.words,
                                            box_2d,
                                            image.width(),
                                            image.height(),
                                        ),
                                    })
                                    .collect();
                                results.push((path, ad_boxes));
                            }
                            if results.len() != chunk.len() {
                                return Err(anyhow!("OCR results thiếu cho lô ảnh"));
                            }
                            Ok::<Vec<(PathBuf, Vec<AdBoxes>)>, anyhow::Error>(results)
                        })
                        .await
                        .map_err(|e| anyhow!("Task chọn box kết thúc bất thường: {e}"))??;
                        if chunk_cancel
                            .as_ref()
                            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                        {
                            anyhow::bail!("Đã hủy bởi người dùng");
                        }
                        let results = match ai_cfg.as_ref() {
                            Some(cfg) => {
                                Self::ai_enhance_boxes(
                                    cfg,
                                    computed,
                                    &ocr_words_by_path,
                                    chunk_cancel.clone(),
                                )
                                .await
                            }
                            None => computed,
                        };
                        if chunk_cancel
                            .as_ref()
                            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
                        {
                            anyhow::bail!("Đã hủy bởi người dùng");
                        }
                        collected.lock().unwrap().extend(results);
                        counter.fetch_add(chunk_len, AtomicOrdering::SeqCst);
                        Ok::<(), anyhow::Error>(())
                    })
                })
                .collect();
            for handle in handles {
                let outcome = handle
                    .await
                    .map_err(|e| anyhow!("Task xóa watermark kết thúc bất thường: {e}"))?;
                if let Err(e) = outcome {
                    failures.push(e.to_string());
                }
                emit_progress(event_hub, clean_counter.load(AtomicOrdering::SeqCst), false);
            }
        }
        if cancel_flag
            .as_ref()
            .is_some_and(|f| f.load(AtomicOrdering::Relaxed))
        {
            anyhow::bail!("Đã hủy bởi người dùng");
        }
        if !failures.is_empty() {
            return Err(anyhow!(
                "Quét watermark chưa hoàn tất: {}/{} lô thất bại ({})",
                failures.len(),
                total.div_ceil(4),
                failures
                    .first()
                    .map(|s| s.as_str())
                    .unwrap_or("không rõ lỗi")
            ));
        }
        let mut results = Arc::try_unwrap(collected)
            .map_err(|_| anyhow!("Không gom được danh sách box"))?
            .into_inner()
            .map_err(|_| anyhow!("Danh sách box bị lỗi đồng bộ"))?;
        let order: std::collections::HashMap<String, usize> = all_paths
            .iter()
            .enumerate()
            .map(|(i, p)| (p.to_string_lossy().into_owned(), i))
            .collect();
        results.sort_by_key(|(p, _)| {
            order
                .get(&p.to_string_lossy().into_owned())
                .copied()
                .unwrap_or(usize::MAX)
        });
        Ok(results)
    }

    fn build_footer_logo_seeds(results: &[OcrImageResult]) -> Vec<FooterLogoSeed> {
        let mut seeds: Vec<FooterLogoSeed> = Vec::new();
        for result in results {
            if seeds.len() >= 7 {
                break;
            }
            let path = PathBuf::from(&result.path);
            let Ok((w, h)) = image::image_dimensions(&path) else {
                continue;
            };
            if w < 300 || h < 300 {
                continue;
            }
            let mut candidate_rects = Vec::new();
            for line in Self::group_ocr_lines(result.words.clone()) {
                if seeds.len() >= 7 {
                    break;
                }
                let text = line
                    .iter()
                    .map(|word| word.text.as_str())
                    .collect::<Vec<_>>()
                    .join(" ");
                if !Self::is_explicit_url_or_brand(&text) && !Self::is_strong_ad_or_anti_reup(&text)
                {
                    continue;
                }
                let Some((lx0, ly0, lx1, ly1)) = Self::line_bounds(&line) else {
                    continue;
                };
                let (pad_x, pad_y) = ((w / 800 * 7).max(5), (w / 800 * 3).max(2));
                let x0 = lx0.saturating_sub(pad_x);
                let y0 = ly0.saturating_sub(pad_y);
                let x1 = (lx1 + pad_x).min(w);
                let y1 = (ly1 + pad_y).min(h);
                let rw = x1.saturating_sub(x0);
                let rh = y1.saturating_sub(y0);
                if x0 < w * 52 / 100
                    || y0 < h * 86 / 100
                    || x1 < w * 78 / 100
                    || rw < w * 10 / 100
                    || rw > w * 42 / 100
                    || rh < w / 100
                    || rh > w * 10 / 100
                {
                    continue;
                }
                candidate_rects.push([
                    x0 * 800 / w,
                    (h - y1) * 800 / w,
                    x1 * 800 / w,
                    (h - y0) * 800 / w,
                ]);
            }
            if candidate_rects.is_empty() {
                continue;
            }
            let Ok(image) = crate::image_workflow::open_image_robust(&path) else {
                continue;
            };
            for rect in candidate_rects {
                if seeds.len() >= 8 {
                    break;
                }
                let Some((chroma, white_ratio)) = Self::footer_logo_descriptor(&image, rect) else {
                    continue;
                };
                let active = chroma.iter().filter(|v| **v).count();
                if !(45..=850).contains(&active) || white_ratio < 0.65 {
                    continue;
                }
                let duplicate = seeds.iter().any(|seed| {
                    let intersection = seed
                        .chroma
                        .iter()
                        .zip(&chroma)
                        .filter(|(a, b)| **a && **b)
                        .count();
                    let union = seed
                        .chroma
                        .iter()
                        .zip(&chroma)
                        .filter(|(a, b)| **a || **b)
                        .count();
                    union > 0
                        && intersection as f32 / union as f32 > 0.90
                        && seed
                            .rect_w800
                            .iter()
                            .zip(rect)
                            .all(|(a, b)| a.abs_diff(b) <= 6)
                });
                if !duplicate {
                    seeds.push(FooterLogoSeed {
                        rect_w800: rect,
                        chroma,
                    });
                }
            }
        }
        if let Some(seed) = Self::builtin_nettruyen_seed() {
            seeds.push(seed);
        }
        seeds
    }

    fn builtin_nettruyen_seed() -> Option<FooterLogoSeed> {
        const ROWS: [u128; 12] = [
            0xf70073fc0000000007f7fdcf,
            0xff00fbfce02000000ff7fdcf,
            0xff1cf871f37773e7cfe7bdcf,
            0xff3e7861f77777efeff73dcf,
            0xff3e7071f77777eeeff7bdcf,
            0xff7e7061c77777eeeff73dcf,
            0xff3e7861c7f777eeefe7ffef,
            0xff3e7861c3f7f7eeeff7fdfe,
            0xe71e3861c3f3f3e6e7f7f8fe,
            0xc30018200063f00003f3f87c,
            0x000000000003f00000000000,
            0x000000000007e00000000000,
        ];
        let mut chroma = Vec::with_capacity(96 * 12);
        for row in ROWS {
            for col in 0..96 {
                chroma.push((row & (1u128 << (95 - col))) != 0);
            }
        }
        Some(FooterLogoSeed {
            rect_w800: [556, 7, 790, 33],
            chroma,
        })
    }

    fn footer_logo_descriptor(image: &DynamicImage, rect: [u32; 4]) -> Option<(Vec<bool>, f32)> {
        let (w, h) = image.dimensions();
        let x0 = rect[0] * w / 800;
        let x1 = (rect[2] * w / 800).min(w);
        let y0 = h.saturating_sub(rect[3] * w / 800);
        let y1 = h.saturating_sub(rect[1] * w / 800).min(h);
        if x1 <= x0 || y1 <= y0 {
            return None;
        }
        let crop = image.crop_imm(x0, y0, x1 - x0, y1 - y0);
        let mut white = 0u64;
        let mut total = 0u64;
        for y in y0..y1 {
            for x in x0..x1 {
                let p = image.get_pixel(x, y);
                let hi = p[0].max(p[1]).max(p[2]);
                let lo = p[0].min(p[1]).min(p[2]);
                if hi > 215 && hi - lo < 24 {
                    white += 1;
                }
                total += 1;
            }
        }
        let ratio = if total == 0 {
            0.0
        } else {
            white as f32 / total as f32
        };
        let resized = crop
            .resize_exact(96, 12, image::imageops::FilterType::Triangle)
            .to_rgb8();
        let chroma = resized
            .as_raw()
            .chunks_exact(3)
            .map(|rgb| {
                let hi = rgb[0].max(rgb[1]).max(rgb[2]);
                let lo = rgb[0].min(rgb[1]).min(rgb[2]);
                hi > 125 && hi - lo > 14
            })
            .collect();
        Some((chroma, ratio))
    }

    fn match_footer_logo_seed(image: &DynamicImage, seeds: &[FooterLogoSeed]) -> Option<[u32; 4]> {
        let (w, h) = image.dimensions();
        for seed in seeds {
            let Some((observed, white_ratio)) = Self::footer_logo_descriptor(image, seed.rect_w800)
            else {
                continue;
            };
            if white_ratio < 0.65 {
                continue;
            }
            let intersection = observed
                .iter()
                .zip(&seed.chroma)
                .filter(|(a, b)| **a && **b)
                .count();
            let union = observed
                .iter()
                .zip(&seed.chroma)
                .filter(|(a, b)| **a || **b)
                .count();
            if intersection < 100 || union == 0 || intersection as f32 / (union as f32) < 0.50 {
                continue;
            }
            let x0 = seed.rect_w800[0] * w / 800;
            let x1 = (seed.rect_w800[2] * w / 800).min(w);
            let y0 = h.saturating_sub(seed.rect_w800[3] * w / 800);
            let y1 = h.saturating_sub(seed.rect_w800[1] * w / 800).min(h);
            let mut bx0 = x1;
            let mut by0 = y1;
            let mut bx1 = x0;
            let mut by1 = y0;
            for y in y0..y1 {
                for x in x0..x1 {
                    let p = image.get_pixel(x, y);
                    let hi = p[0].max(p[1]).max(p[2]);
                    let lo = p[0].min(p[1]).min(p[2]);
                    if hi > 125 && hi - lo > 14 {
                        bx0 = bx0.min(x);
                        by0 = by0.min(y);
                        bx1 = bx1.max(x + 1);
                        by1 = by1.max(y + 1);
                    }
                }
            }
            if bx1 <= bx0 || by1 <= by0 {
                continue;
            }
            let pad = (w / 800).max(2);
            return Some([
                ((by0.saturating_sub(pad)) as f64 * 1000.0 / h as f64).floor() as u32,
                ((bx0.saturating_sub(pad)) as f64 * 1000.0 / w as f64).floor() as u32,
                (((by1 + pad).min(h)) as f64 * 1000.0 / h as f64)
                    .ceil()
                    .min(1000.0) as u32,
                (((bx1 + pad).min(w)) as f64 * 1000.0 / w as f64)
                    .ceil()
                    .min(1000.0) as u32,
            ]);
        }
        None
    }

    fn boxes_are_near_duplicates(a: [u32; 4], b: [u32; 4]) -> bool {
        let ix = a[3].min(b[3]).saturating_sub(a[1].max(b[1])) as u64;
        let iy = a[2].min(b[2]).saturating_sub(a[0].max(b[0])) as u64;
        let inter = ix * iy;
        let aa = a[3].saturating_sub(a[1]) as u64 * a[2].saturating_sub(a[0]) as u64;
        let ba = b[3].saturating_sub(b[1]) as u64 * b[2].saturating_sub(b[0]) as u64;
        let smaller = aa.min(ba).max(1);
        inter * 100 / smaller >= 80
    }

    fn footer_logo_mask(image: &DynamicImage, logo: [u32; 4]) -> [u32; 4] {
        let (w, h) = image.dimensions();
        let (x0, y0, x1, y1) = Self::denorm_region(logo, w, h);
        let pad = (w * 12 / 800).max(7);
        let x0 = x0.saturating_sub(pad);
        let y0 = y0.saturating_sub(pad);
        let x1 = (x1 + pad).min(w);
        let y1 = (y1 + pad).min(h);
        [
            (y0 as f64 * 1000.0 / h as f64).floor() as u32,
            (x0 as f64 * 1000.0 / w as f64).floor() as u32,
            (y1 as f64 * 1000.0 / h as f64).ceil().min(1000.0) as u32,
            (x1 as f64 * 1000.0 / w as f64).ceil().min(1000.0) as u32,
        ]
    }

    fn shrink_redundant_footer_box(
        boxes: &mut [[u32; 4]],
        logo: [u32; 4],
        lines: &[Vec<OcrWord>],
        w: u32,
        h: u32,
    ) {
        for b in boxes.iter_mut() {
            if b[0] < 900 || b[3] < 850 || b[2] < logo[0] || b[1] > logo[3] || b[3] < logo[1] {
                continue;
            }
            let area = b[2].saturating_sub(b[0]) as u64 * b[3].saturating_sub(b[1]) as u64;
            let logo_area =
                logo[2].saturating_sub(logo[0]) as u64 * logo[3].saturating_sub(logo[1]) as u64;
            if area < logo_area.saturating_mul(3) / 2 {
                continue;
            }
            let other_ad_evidence: Vec<bool> = lines
                .iter()
                .filter_map(|line| {
                    let Some((x0, y0, x1, y1)) = Self::line_bounds(line) else {
                        return None;
                    };
                    let cx = (x0 as f64 + x1 as f64) * 500.0 / w.max(1) as f64;
                    let cy = (y0 as f64 + y1 as f64) * 500.0 / h.max(1) as f64;
                    let inside = cx >= b[1] as f64
                        && cx <= b[3] as f64
                        && cy >= b[0] as f64
                        && cy <= b[2] as f64;
                    if !inside {
                        return None;
                    }
                    let raw_text = line
                        .iter()
                        .map(|w| w.text.as_str())
                        .collect::<Vec<_>>()
                        .join(" ");
                    let near_seed = cx >= logo[1] as f64 - 55.0
                        && cx <= logo[3] as f64 + 55.0
                        && cy >= logo[0] as f64 - 30.0
                        && cy <= logo[2] as f64 + 30.0;
                    let is_seed_text = Self::line_fingerprint(&raw_text).contains("nettruyen");
                    let is_other_ad = !is_seed_text
                        && !near_seed
                        && (Self::is_explicit_url_or_brand(&raw_text)
                            || Self::is_strong_ad_or_anti_reup(&raw_text));
                    Some(is_other_ad)
                })
                .collect();
            let has_other_ad_evidence = other_ad_evidence.iter().any(|is_ad| *is_ad);
            // The matched, OCR-derived seed is itself logo evidence. Shrink the
            // surrounding OCR box only when no separate footer line supports it.
            if !has_other_ad_evidence {
                *b = logo;
            }
        }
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
                let paths: Vec<PathBuf> = chunk.iter().map(|(_, p)| p.clone()).collect();
                let outcome = tokio::task::spawn_blocking(move || Self::clean_file_batch(&paths))
                    .await
                    .map_err(|error| format!("Task làm sạch watermark kết thúc bất thường: {error}"))
                    .and_then(|result| result);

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
                outcome
            }
        }));

        let failures: Vec<String> = stream
            .buffer_unordered(3)
            .collect::<Vec<Result<usize, String>>>()
            .await
            .into_iter()
            .filter_map(|result| result.err())
            .collect();
        if !failures.is_empty() {
            anyhow::bail!(
                "Làm sạch watermark thất bại trên {} lô: {}",
                failures.len(),
                failures.join("; ")
            );
        }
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

        let paths: Vec<PathBuf> = batch.iter().map(|(_, p)| p.clone()).collect();
        let outcome = tokio::task::spawn_blocking(move || Self::clean_file_batch(&paths))
            .await
            .map_err(|error| format!("Task làm sạch watermark kết thúc bất thường: {error}"))
            .and_then(|result| result);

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

        outcome.map_err(|error| anyhow!("Làm sạch watermark thất bại: {error}"))?;
        Ok(())
    }

    /// Thuật toán Computer Vision offline phát hiện vùng logo / watermark:
    /// - Quét mép viền trên (top margin: y = 0..6%) và mép viền dưới (bottom margin: y = 94%..100%).
    /// - Quét 4 góc (corners: 60x200px) nơi các nhóm dịch hay đóng dấu tem logo web (e.g. TruyenQQ, NetTruyen, Baobao).
    /// - Nhận diện dải viền credit dán đè ở đáy trang hoặc đầu trang.
    pub fn detect_watermarks_offline(image_path: &Path) -> Vec<[u32; 4]> {
        let _ = image_path;
        // Automatic cleanup is OCR-classifier driven. The former geometric
        // middle-banner/corner sweeps could erase dialogue and story artwork.
        Vec::new()
    }

    pub fn remove_watermarks_from_file(
        image_path: &Path,
        boxes: &[[u32; 4]], // danh sách [ymin, xmin, ymax, xmax] 0..1000
    ) -> Result<()> {
        if boxes.is_empty() {
            return Ok(());
        }

        let mut img = crate::image_workflow::open_image_robust(image_path)?;
        let (width, height) = img.dimensions();

        for b in boxes {
            let ymin = b[0];
            let xmin = b[1];
            let ymax = b[2];
            let xmax = b[3];

            let x0 = ((xmin as f32 / 1000.0) * width as f32).floor() as u32;
            let y0 = ((ymin as f32 / 1000.0) * height as f32).floor() as u32;
            let x1 = ((xmax as f32 / 1000.0) * width as f32)
                .ceil()
                .min(width as f32) as u32;
            let y1 = ((ymax as f32 / 1000.0) * height as f32)
                .ceil()
                .min(height as f32) as u32;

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

    #[cfg(test)]
    fn inpaint_ocr_text(img: &mut DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) {
        let (width, height) = img.dimensions();
        let pad = 3u32;
        let x0 = x0.saturating_sub(pad);
        let y0 = y0.saturating_sub(pad);
        let x1 = x1.saturating_add(pad).min(width);
        let y1 = y1.saturating_add(pad).min(height);
        let mut hist = [0usize; 4096];
        for y in y0..y1 {
            for x in x0..x1 {
                let p = img.get_pixel(x, y);
                let bin = ((p[0] as usize / 16) << 8)
                    | ((p[1] as usize / 16) << 4)
                    | (p[2] as usize / 16);
                hist[bin] += 1;
            }
        }
        let bg_bin = hist
            .iter()
            .enumerate()
            .max_by_key(|(_, n)| *n)
            .map(|(i, _)| i)
            .unwrap_or(0);
        let bg = [
            ((bg_bin >> 8) & 15) as i32 * 16 + 8,
            ((bg_bin >> 4) & 15) as i32 * 16 + 8,
            (bg_bin & 15) as i32 * 16 + 8,
        ];
        let bg_lum = (77 * bg[0] + 150 * bg[1] + 29 * bg[2]) >> 8;
        let original = img.clone();
        let mut working = img.clone();
        let mut changed = false;
        for y in y0..y1 {
            for x in x0..x1 {
                let p = working.get_pixel(x, y);
                let lum = ((77 * p[0] as u32 + 150 * p[1] as u32 + 29 * p[2] as u32) >> 8) as i32;
                let color_delta = (0..3)
                    .map(|c| (p[c] as i32 - bg[c]).abs())
                    .max()
                    .unwrap_or(0);
                if (lum - bg_lum).abs() >= 28 || color_delta >= 36 {
                    working.put_pixel(x, y, Rgba([255, 0, 255, p[3]]));
                    changed = true;
                }
            }
        }
        if changed && Self::inpaint_telea_with_source(&mut working, &original, x0, y0, x1, y1, 9) {
            *img = working;
        }
    }

    /// Delogo vùng box: Áp dụng trực tiếp thuật toán Telea Inpainting (CV Telea FMM)
    /// Xóa chữ/logo và nội suy làm mượt màu nền tự nhiên, không cắt bớt ảnh
    pub fn delogo_region(img: &mut DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32) {
        let (img_w, img_h) = img.dimensions();
        let w = x1.saturating_sub(x0);
        let h = y1.saturating_sub(y0);
        if w == 0 || h == 0 || x0 >= img_w || y0 >= img_h {
            return;
        }

        Self::inpaint_telea(img, x0, y0, x1.min(img_w), y1.min(img_h), 5);
    }

    /// Thuật toán Telea Inpainting (Alexandru Telea, 2004 - Fast Marching Method)
    pub fn inpaint_telea(img: &mut DynamicImage, x0: u32, y0: u32, x1: u32, y1: u32, radius: i32) {
        let source = img.clone();
        let _ = Self::inpaint_telea_with_source(img, &source, x0, y0, x1, y1, radius);
    }

    fn inpaint_telea_with_source(
        img: &mut DynamicImage,
        source: &DynamicImage,
        x0: u32,
        y0: u32,
        x1: u32,
        y1: u32,
        radius: i32,
    ) -> bool {
        let (img_w, img_h) = img.dimensions();
        let roi_w = (x1.saturating_sub(x0)) as usize;
        let roi_h = (y1.saturating_sub(y0)) as usize;

        if roi_w == 0 || roi_h == 0 {
            return false;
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

                // OCR marked these foreground pixels in the working image.
                // Preserve its mask instead of re-guessing the glyph strokes.
                if r > 245 && g < 10 && b > 245 {
                    core_text[ry][rx] = true;
                    is_text[ry][rx] = true;
                    text_count += 1;
                    continue;
                }

                // Seed only from saturated pixels. White dialogue balloons and
                // white lettering are not a safe signal for a removal mask.
                let max_channel = r.max(g).max(b);
                let min_channel = r.min(g).min(b);
                let is_chromatic = max_channel >= 105 && max_channel - min_channel >= 58;
                let gx = x0 + rx as u32;
                let gy = y0 + ry as u32;
                let has_sharp_edge =
                    [(1i32, 0i32), (-1, 0), (0, 1), (0, -1)]
                        .iter()
                        .any(|&(dx, dy)| {
                            let nx = gx as i32 + dx;
                            let ny = gy as i32 + dy;
                            if nx < 0 || ny < 0 || nx >= img_w as i32 || ny >= img_h as i32 {
                                return false;
                            }
                            let neighbor = img.get_pixel(nx as u32, ny as u32);
                            (0..3)
                                .map(|c| (px[c] as i32 - neighbor[c] as i32).abs())
                                .sum::<i32>()
                                >= 100
                        });

                if is_chromatic && has_sharp_edge {
                    core_text[ry][rx] = true;
                    is_text[ry][rx] = true;
                    text_count += 1;
                }
            }
        }

        // Bổ sung viền đen (black stroke < 55) bao quanh các chữ
        let total_pixels = roi_w * roi_h;
        let use_text_mask = text_count > 12 && text_count < (total_pixels * 45 / 100);

        // Fail closed when the candidate does not contain a sparse text-like
        // mask. Never replace the full rectangle as a fallback.
        if !use_text_mask {
            return false;
        }

        if use_text_mask {
            for ry in 0..roi_h {
                for rx in 0..roi_w {
                    let px = img.get_pixel(x0 + rx as u32, y0 + ry as u32);
                    let max_channel = px[0].max(px[1]).max(px[2]);
                    let min_channel = px[0].min(px[1]).min(px[2]);
                    if max_channel >= 105 && max_channel - min_channel >= 58 {
                        let near_seed = (-2..=2).any(|dy| {
                            (-2..=2).any(|dx| {
                                let ny = ry as i32 + dy;
                                let nx = rx as i32 + dx;
                                ny >= 0
                                    && ny < roi_h as i32
                                    && nx >= 0
                                    && nx < roi_w as i32
                                    && core_text[ny as usize][nx as usize]
                            })
                        });
                        if near_seed {
                            is_text[ry][rx] = true;
                        }
                    }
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
                            if near_core {
                                break;
                            }
                        }
                        if near_core {
                            is_text[ry][rx] = true;
                        }
                    }
                }
            }
        }

        // Interpolation samples must always come from the original image.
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
                            heap.push(HeapItem {
                                d: 0.0,
                                x: rx,
                                y: ry,
                            });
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
                        heap.push(HeapItem {
                            d: 0.0,
                            x: rx,
                            y: ry,
                        });
                    }
                }
            }
        }

        let neighbors: [(i32, i32); 4] = [(-1, 0), (1, 0), (0, -1), (0, 1)];

        while let Some(HeapItem {
            d: current_d,
            x: rx,
            y: ry,
        }) = heap.pop()
        {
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

                    let (is_known, n_gx, n_gy, n_d) =
                        if n_rx >= 0 && n_rx < roi_w as i32 && n_ry >= 0 && n_ry < roi_h as i32 {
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
                        let px = source.get_pixel(n_gx, n_gy);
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
                        let diff_d = if n_d.is_finite() {
                            (dist_val - n_d).abs()
                        } else {
                            0.0
                        };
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
                let orig_a = source.get_pixel(gx, gy)[3];
                if gx < img_w && gy < img_h && is_text[ry][rx] {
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
        true
    }
}

#[cfg(test)]
mod safety_tests {
    use super::WatermarkService;
    use image::{DynamicImage, GenericImage, GenericImageView, Rgba};
    use std::path::PathBuf;

    #[test]
    fn geometric_banner_sweep_is_disabled_for_automatic_cleanup() {
        assert!(
            WatermarkService::detect_watermarks_offline(std::path::Path::new("missing-image.webp"))
                .is_empty()
        );
    }

    #[test]
    fn inpaint_keeps_speech_bubble_and_unmasked_artwork_unchanged() {
        let mut image = DynamicImage::new_rgb8(120, 60);
        for y in 0..60 {
            for x in 0..120 {
                image.put_pixel(x, y, Rgba([70, 90, 130, 255]));
            }
        }

        // A small saturated logo mark in the candidate area.
        for y in 20..32 {
            for x in 12..24 {
                image.put_pixel(x, y, Rgba([230, 35, 45, 255]));
            }
        }
        // A separate white dialogue balloon and its black lettering.
        for y in 12..48 {
            for x in 60..108 {
                image.put_pixel(x, y, Rgba([248, 248, 248, 255]));
            }
        }
        for y in 26..30 {
            for x in 70..98 {
                image.put_pixel(x, y, Rgba([20, 20, 20, 255]));
            }
        }

        let before = image.clone();
        WatermarkService::inpaint_telea(&mut image, 4, 6, 116, 54, 5);

        for y in 14..46 {
            for x in 62..106 {
                assert_eq!(
                    image.get_pixel(x, y),
                    before.get_pixel(x, y),
                    "dialogue changed at ({x}, {y})"
                );
            }
        }
        assert_eq!(image.get_pixel(4, 6), before.get_pixel(4, 6));
        let changed_logo_pixels = (20..32)
            .flat_map(|y| (12..24).map(move |x| (x, y)))
            .filter(|&(x, y)| image.get_pixel(x, y) != before.get_pixel(x, y))
            .count();
        assert!(changed_logo_pixels > 0, "logo mask should be inpainted");
    }

    #[test]
    fn inpaint_does_not_fill_box_when_no_chromatic_logo_mask_exists() {
        let mut image = DynamicImage::new_rgb8(80, 40);
        for y in 0..40 {
            for x in 0..80 {
                image.put_pixel(x, y, Rgba([245, 245, 245, 255]));
            }
        }
        let before = image.clone();

        WatermarkService::inpaint_telea(&mut image, 5, 5, 75, 35, 5);

        for y in 0..40 {
            for x in 0..80 {
                assert_eq!(image.get_pixel(x, y), before.get_pixel(x, y));
            }
        }
    }

    #[test]
    fn stacked_banner_on_white_page_is_removed_end_to_end() {
        // Mô phỏng trang 0001.jpg (900x926): banner đen nền trắng 4 dòng + dòng URL,
        // tất cả phải được chọn dù bubble-guard ăn điểm trắng.
        let mut image = DynamicImage::new_rgb8(900, 926);
        for y in 0..926 {
            for x in 0..900 {
                image.put_pixel(x, y, Rgba([255, 255, 255, 255]));
            }
        }
        let words = vec![
            ocr_word("MỜI NGƯỜI THEO DÕI FANPAGE CỦA", 29.0, 70.0, 875.0, 134.0),
            ocr_word(
                "NHÓM ĐỂ NHẬN THÔNG BÁO VỀ CHAPTER,",
                29.0,
                136.0,
                875.0,
                211.0,
            ),
            ocr_word(
                "LỊCH RA MẮT, THÔNG TIN VỀ BỘ TRUYỆN",
                45.0,
                200.0,
                861.0,
                280.0,
            ),
            ocr_word("MÌNH ĐANG THEO DÕI NHÉ!", 177.0, 281.0, 729.0, 341.0),
            ocr_word(
                "https://www.facebook.com/mongtiengioi.transteam",
                26.0,
                405.0,
                882.0,
                463.0,
            ),
        ];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert!(
            (1..=2).contains(&boxes.len()),
            "4 dòng banner gộp 1 box, dòng URL cách xa tách riêng: {boxes:?}"
        );
        let covers = |target: u32| {
            boxes.iter().any(|b| {
                let y0 = b[0] * 926 / 1000;
                let y1 = b[2] * 926 / 1000;
                y0 <= target && y1 >= target
            })
        };
        assert!(
            covers(70) && covers(341),
            "box phải phủ cụm 4 dòng: {boxes:?}"
        );
        assert!(
            covers(405) && covers(463),
            "box phải phủ dòng URL: {boxes:?}"
        );
    }

    #[test]
    fn story_system_text_is_not_cleaned_nor_dragged_into_banner_block() {
        // Text nhiệm vụ/hệ thống không nằm trong bóng thoại; banner credit ngay trên
        // nó từng kéo theo và xoá oan.
        let mut image = DynamicImage::new_rgb8(900, 2465);
        for y in 0..2465 {
            for x in 0..900 {
                image.put_pixel(x, y, Rgba([250, 250, 250, 255]));
            }
        }
        let words = vec![
            ocr_word("TRUYENQQKO.COM", 240.0, 700.0, 660.0, 760.0),
            ocr_word("HỆ THỐNG THÔNG BÁO", 300.0, 800.0, 620.0, 860.0),
            ocr_word("NHIỆM VỤ: CỨU LẤY THÔN DÂN", 240.0, 860.0, 660.0, 920.0),
        ];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert_eq!(
            boxes.len(),
            1,
            "chỉ xoá banner, giữ text hệ thống: {boxes:?}"
        );
        assert!(
            boxes[0][0] < 1000 * 790 / 2465,
            "box phải nằm ở dòng banner: {boxes:?}"
        );
    }

    #[test]
    fn facebook_ad_page_removes_all_ocr_lines() {
        // 489/0001.jpg: trang fanpage quảng cáo — logo script + "Follow" +
        // "Search this Page". Mọi dòng OCR phải bị xoá, không cần classifier.
        let mut image = DynamicImage::new_rgb8(900, 957);
        for y in 0..957 {
            for x in 0..900 {
                image.put_pixel(x, y, Rgba([240, 240, 240, 255]));
            }
        }
        let lines = vec![
            vec![ocr_word("Gia", 202.0, 112.0, 331.0, 207.0)],
            vec![ocr_word("Follow", 795.0, 353.0, 869.0, 377.0)],
            vec![ocr_word("Search this Page", 727.0, 393.0, 869.0, 423.0)],
        ];
        assert!(WatermarkService::is_facebook_ad_page(&lines));
        let boxes = WatermarkService::select_ad_boxes(&image, lines, &[], &[]);
        assert_eq!(boxes.len(), 3, "phải xoá cả 3 dòng OCR: {boxes:?}");
    }

    #[test]
    fn story_page_with_generic_follow_words_is_not_ad_page() {
        // Text hệ thống/nhiệm vụ có thể chứa "theo dõi", "trang này" — không được
        // coi là trang quảng cáo Facebook rồi xoá sạch cả trang.
        let lines = vec![
            vec![ocr_word(
                "HỆ THỐNG: THEO DÕI TRANG NÀY",
                100.0,
                100.0,
                600.0,
                140.0,
            )],
            vec![ocr_word("NHIỆM VỤ MỚI ĐÃ MỞ", 120.0, 150.0, 580.0, 190.0)],
        ];
        assert!(!WatermarkService::is_facebook_ad_page(&lines));
    }

    #[test]
    fn mid_page_red_banner_without_strong_keyword_is_removed() {
        // Mô phỏng 0005.jpg: "ĐÓN XEM CHAP MỚI NHẤT TẠI: KÊNH ▶ MỘNG TIÊN GIỚI"
        // chữ đỏ viền đậm, nằm giữa trang, nền trắng.
        let mut image = DynamicImage::new_rgb8(900, 2465);
        for y in 0..2465 {
            for x in 0..900 {
                image.put_pixel(x, y, Rgba([255, 255, 255, 255]));
            }
        }
        let words = vec![
            ocr_word("ĐÓN XEM CHAP MỚI NHẤT TẠI:", 114.0, 426.0, 821.0, 518.0),
            ocr_word("KÊNH MÔNG TIÊN GIÓI", 138.0, 508.0, 801.0, 599.0),
        ];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert_eq!(
            boxes.len(),
            1,
            "2 dòng banner đỏ gộp thành 1 box: {boxes:?}"
        );
    }

    #[test]
    fn dialogue_below_banner_is_not_dragged_into_ad_block() {
        // Bong bóng thoại ngay dưới banner (0005.jpg, "CÓ THỂ A NGỪU CẠ...")
        // không được dính vào block banner vì khe dọc từ 599 -> 729 là 130px > 55px.
        let mut image = DynamicImage::new_rgb8(900, 2465);
        for y in 0..2465 {
            for x in 0..900 {
                image.put_pixel(x, y, Rgba([255, 255, 255, 255]));
            }
        }
        let words = vec![
            ocr_word("ĐÓN XEM CHAP MỚI NHẤT TẠI:", 114.0, 426.0, 821.0, 518.0),
            ocr_word("KÊNH MÔNG TIÊN GIÓI", 138.0, 508.0, 801.0, 599.0),
            ocr_word("CÓ THÊ A NGUU CA", 155.0, 729.0, 493.0, 801.0),
        ];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert_eq!(
            boxes.len(),
            1,
            "2 dòng banner gộp 1 box, thoại dưới không bị kéo vào: {boxes:?}"
        );
        // Đảm bảo dòng thoại (y≈729/2465 ≈ 296/1000) không nằm trong box nào
        for b in &boxes {
            let y_min = b[0] * 2465 / 1000;
            let y_max = b[2] * 2465 / 1000;
            assert!(
                y_max < 700,
                "box {b:?} phủ xuống vùng thoại (y {y_min}..{y_max})"
            );
        }
    }

    fn ocr_word(text: &str, x0: f64, y0: f64, x1: f64, y1: f64) -> super::OcrWord {
        super::OcrWord {
            polygon: vec![[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            text: text.into(),
            confidence: 0.97,
        }
    }

    #[test]
    fn textured_background_banner_with_non_keyword_middle_line_is_removed() {
        // Mô phỏng 1636/1637.jpg: 3 dòng banner trên nền gạch nhám (side-band có edges →
        // không bare), dòng giữa "ĐÓN XEM CHƯƠNG..." không khớp từ khóa nhưng vẫn phải
        // được kéo vào block bởi 2 dòng strong quanh nó.
        let mut image = DynamicImage::new_rgb8(900, 2465);
        for y in 0..2465 {
            for x in 0..900 {
                let v = if (x / 7 + y / 13) % 2 == 0 {
                    150u8
                } else {
                    205u8
                };
                image.put_pixel(x, y, Rgba([v, v, v + 10, 255]));
            }
        }
        let words = vec![
            ocr_word(
                "TRUYEN DUOC THUC HIEN BOI NHOM DICH: MÔNG TIÊN GIÓI",
                120.0,
                1701.0,
                800.0,
                1745.0,
            ),
            ocr_word(
                "ĐÓN XEM CHƯƠNG MỚI NHẤT TẠI KÊNH: YOUTUBE MÔNG TIÊN GIÓI",
                110.0,
                1746.0,
                810.0,
                1790.0,
            ),
            ocr_word("HOẶC WEBSITE TRUYENMOTTO.COM", 180.0, 1791.0, 740.0, 1835.0),
        ];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert_eq!(
            boxes.len(),
            1,
            "3 dòng banner nền nhám gộp thành 1 box: {boxes:?}"
        );
        let y_min = boxes[0][0] * 2465 / 1000;
        let y_max = boxes[0][2] * 2465 / 1000;
        assert!(
            y_min <= 1701 && y_max >= 1835,
            "box phải phủ cả 3 dòng: {boxes:?}"
        );
    }

    fn line_info(text: &str, rect_px: [u32; 4], rect_norm: [u32; 4]) -> super::OcrLineInfo {
        super::OcrLineInfo {
            text: text.to_string(),
            fp: WatermarkService::line_fingerprint(text),
            rect_px,
            rect_norm,
            center_norm: (
                (rect_px[0] as f32 + rect_px[2] as f32) / 2.0,
                (rect_px[1] as f32 + rect_px[3] as f32) / 2.0,
            ),
        }
    }

    #[test]
    fn marked_frame_cleanup_smoke_on_real_image_when_configured() {
        let Ok(sample) = std::env::var("MK_MARKED_SMOKE_IMAGE") else {
            return;
        };
        let quote = std::env::var("MK_MARKED_SMOKE_QUOTE").unwrap_or_default();
        let hint = std::env::var("MK_MARKED_SMOKE_HINT").ok().and_then(|raw| {
            let nums: Vec<u32> = raw
                .split(',')
                .filter_map(|n| n.trim().parse::<u32>().ok())
                .collect();
            (nums.len() == 4).then_some([nums[0], nums[1], nums[2], nums[3]])
        });
        let temp = std::env::temp_dir().join(format!("mk-marked-smoke-{}.jpg", std::process::id()));
        std::fs::copy(&sample, &temp).expect("copy sample");
        let original_dims = image::image_dimensions(&temp).unwrap();
        let outcome = WatermarkService::clean_marked_frame_sync(
            &temp,
            &[super::MarkedAdLine {
                text: quote,
                hint_box: hint,
            }],
        )
        .expect("cleaner ok");
        let cleaned_dims = image::image_dimensions(&temp).unwrap();
        assert_eq!(
            cleaned_dims, original_dims,
            "inpaint phải giữ nguyên kích thước"
        );
        eprintln!(
            "[marked-smoke] cleaned_boxes={} unresolved={:?}",
            outcome.cleaned_boxes, outcome.unresolved
        );
        assert!(outcome.cleaned_boxes >= 1, "phải xóa được ít nhất 1 box");
        let _ = std::fs::remove_file(temp);
    }

    #[test]
    fn mark_matching_uses_quote_and_prefers_hint_region() {
        let lines = vec![
            line_info(
                "TRUYEN DUOC THUC HIEN BOI NHOM DICH",
                [80, 500, 820, 530],
                [500, 80, 530, 820],
            ),
            line_info(
                "DUNG DI MOT MINH",
                [200, 700, 500, 730],
                [700, 200, 730, 500],
            ),
        ];
        let mark = super::MarkedAdLine {
            text: "Truyện được thực hiện bởi nhóm dịch".to_string(),
            hint_box: Some([490, 60, 540, 840]),
        };
        let matched = WatermarkService::match_mark_to_lines(&mark, &lines);
        assert_eq!(
            matched,
            vec![0],
            "quote phải khớp dòng banner, không dính thoại"
        );

        let no_hint = super::MarkedAdLine {
            text: "Dừng đi một mình".to_string(),
            hint_box: None,
        };
        assert_eq!(
            WatermarkService::match_mark_to_lines(&no_hint, &lines),
            vec![1]
        );
    }

    #[test]
    fn mark_matching_returns_empty_for_unreadable_quote() {
        let lines = vec![line_info(
            "DUNG DI MOT MINH",
            [0, 0, 800, 40],
            [0, 0, 40, 800],
        )];
        let mark = super::MarkedAdLine {
            text: "TUYEN EUDE THUC HIEN EDI NHON OCH NONGITENGO".to_string(),
            hint_box: None,
        };
        assert!(WatermarkService::match_mark_to_lines(&mark, &lines).is_empty());
    }

    #[test]
    fn red_ad_banner_on_white_panel_is_not_rejected_as_speech_bubble() {
        let mut image = DynamicImage::new_rgb8(756, 1700);
        for y in 0..1700 {
            for x in 0..756 {
                image.put_pixel(x, y, Rgba([255, 255, 255, 255]));
            }
        }
        // Simulate the OCR box for red banner line "GIÓI DÊ UNG HÔ NHÓM".
        for y in 1336..1389 {
            for x in 75..428 {
                image.put_pixel(x, y, Rgba([255, 255, 255, 255]));
            }
        }
        for y in 1345..1380 {
            for x in 100..405 {
                image.put_pixel(x, y, Rgba([220, 20, 20, 255]));
            }
        }

        assert!(WatermarkService::looks_like_speech_bubble(
            &image, 75, 1336, 428, 1389
        ));
        assert!(WatermarkService::has_red_ad_text(
            &image, 75, 1336, 428, 1389
        ));
    }

    #[test]
    fn debug_real_page_classification() {
        let Ok(sample) = std::env::var("MK_OCR_DEBUG_IMAGE") else {
            return;
        };
        // Nếu có MK_OCR_DEBUG_DIR: OCR thử ~36 trang lân cận để dựng chrome như production,
        // vì banner OCR-lỗi chỉ nhận diện được nhờ tín hiệu lặp lại giữa các trang.
        let mut chrome_texts: Vec<(String, std::collections::HashSet<String>)> = Vec::new();
        let mut chrome_rects_dbg: Vec<(
            super::ChromeRect,
            std::collections::HashSet<String>,
            String,
        )> = Vec::new();
        let mut per_file_rect_rows: Vec<Vec<((f32, f32, f32, f32), String)>> = Vec::new();
        if let Ok(dir) = std::env::var("MK_OCR_DEBUG_DIR") {
            let mut siblings: Vec<PathBuf> = std::fs::read_dir(&dir)
                .unwrap()
                .filter_map(|e| e.ok().map(|e| e.path()))
                .filter(|p| {
                    matches!(
                        p.extension().and_then(|s| s.to_str()).map(|s| s.to_lowercase()),
                        Some(ref ext) if matches!(ext.as_str(), "jpg" | "jpeg" | "png" | "webp")
                    )
                })
                .collect();
            siblings.sort();
            let samples: usize = std::env::var("MK_OCR_DEBUG_SAMPLES")
                .ok()
                .and_then(|v| v.parse().ok())
                .unwrap_or(36);
            if siblings.len() > samples {
                // Lấy mẫu đều khắp folder (stride) để bắt banner ở mọi template
                let total = siblings.len();
                let step = total as f32 / samples as f32;
                siblings = (0..samples)
                    .map(|i| siblings[((i as f32 * step) as usize).min(total - 1)].clone())
                    .collect();
            }
            let mut per_file_texts: Vec<Vec<(String, f32)>> = Vec::new();
            let mut per_file_rect_rows: Vec<Vec<((f32, f32, f32, f32), String)>> = Vec::new();
            for p in &siblings {
                let Ok((width, height)) =
                    image::image_dimensions(p).map(|d| (d.0 as f32, d.1 as f32))
                else {
                    continue;
                };
                let Ok(mut res) = WatermarkService::ocr_words_for_files(std::slice::from_ref(p))
                else {
                    continue;
                };
                let Some(r) = res.pop() else { continue };
                let mut file_texts: Vec<(String, f32)> = Vec::new();
                let mut file_rects: Vec<((f32, f32, f32, f32), String)> = Vec::new();
                for line in WatermarkService::group_ocr_lines(r.words) {
                    let text = line
                        .iter()
                        .map(|w| w.text.as_str())
                        .collect::<Vec<_>>()
                        .join(" ");
                    let x0 = line
                        .iter()
                        .flat_map(|w| w.polygon.iter().map(|pt| pt[0]))
                        .fold(f64::INFINITY, f64::min) as f32;
                    let y0 = line
                        .iter()
                        .flat_map(|w| w.polygon.iter().map(|pt| pt[1]))
                        .fold(f64::INFINITY, f64::min) as f32;
                    let x1 = line
                        .iter()
                        .flat_map(|w| w.polygon.iter().map(|pt| pt[0]))
                        .fold(f64::NEG_INFINITY, f64::max) as f32;
                    let y1 = line
                        .iter()
                        .flat_map(|w| w.polygon.iter().map(|pt| pt[1]))
                        .fold(f64::NEG_INFINITY, f64::max) as f32;
                    let cy = (y0 + y1) * 0.5;
                    file_texts.push((text.clone(), (cy / height) * 1000.0));
                    file_rects.push((
                        (
                            x0 / width * 1000.0,
                            y0 / height * 1000.0,
                            x1 / width * 1000.0,
                            y1 / height * 1000.0,
                        ),
                        text,
                    ));
                }
                per_file_texts.push(file_texts);
                per_file_rect_rows.push(file_rects);
            }
            chrome_texts = WatermarkService::build_chrome_texts(&per_file_texts);
            let per_file_rects: Vec<Vec<(super::ChromeRect, String)>> = per_file_rect_rows
                .iter()
                .map(|rows| {
                    rows.iter()
                        .map(|(r, text)| {
                            (
                                super::ChromeRect {
                                    x0: r.0,
                                    y0: r.1,
                                    x1: r.2,
                                    y1: r.3,
                                },
                                text.clone(),
                            )
                        })
                        .collect()
                })
                .collect();
            chrome_rects_dbg = WatermarkService::build_chrome_rects(&per_file_rects);
            eprintln!(
                "[wm-debug] chrome reps = {:?} | chrome rects = {:?}",
                chrome_texts.iter().map(|(fp, _)| fp).collect::<Vec<_>>(),
                chrome_rects_dbg
            );
        }
        let result = {
            // Gọi lại OCR + select với chrome (text + rect) như production
            let ocr = WatermarkService::ocr_words_for_files(&[PathBuf::from(sample)])
                .expect("ocr worker ok");
            let mut boxes_out: Vec<(PathBuf, Vec<[u32; 4]>)> = Vec::new();
            for image_result in ocr {
                let path = PathBuf::from(&image_result.path);
                let image = image::open(&path).unwrap();
                let lines = WatermarkService::group_ocr_lines(image_result.words);
                let boxes = WatermarkService::select_ad_boxes(
                    &image,
                    lines,
                    &chrome_texts,
                    &chrome_rects_dbg,
                );
                boxes_out.push((path, boxes));
            }
            boxes_out
        };
        for (path, boxes) in &result {
            eprintln!("=== {path:?} -> {boxes:?}");
        }
    }

    #[test]
    fn chrome_text_repetition_detects_garbled_site_banners() {
        // 3 trang OCR đọc nát banner y như 1636 thật nhưng fingerprint Compact vẫn khớp
        let garbled_variants = [
            "TUYEN EUDE THUC HIEN EDI NHON OCH NONGITENGO",
            "TRUYÊN ĐƯỢC THỰC HIỆN BỞI NHÓM DỊCH MÔNG TIÊN GIỚI",
            "TUYEN DUOC THUC HIEN EDI NHON OCH NONG TENGOI",
        ];
        let per_file: Vec<Vec<(String, f32)>> = (0..3)
            .map(|i| {
                vec![
                    (garbled_variants[i].to_string(), 530.0),
                    // Lời thoại chỉ lặp trên 2 trang (dưới ngưỡng min_files) → không chrome
                    (
                        if i < 2 {
                            "NẾU NHƯ NGƯỜI CÒN TIẾP TỤC HÀNH VI NÀY...".to_string()
                        } else {
                            "LỜI THOÁI KHÁC HOÀN TOÀN".to_string()
                        },
                        200.0,
                    ),
                    ("ĐỢ!!".to_string(), 300.0),
                ]
            })
            .collect();
        let chrome = WatermarkService::build_chrome_texts(&per_file);
        assert_eq!(
            chrome.len(),
            1,
            "chỉ banner lặp 3 trang được tính chrome: {chrome:?}"
        );
        assert!(
            chrome.iter().any(|(fp, _)| fp.contains("thuchien")),
            "fingerprint banner phải nằm trong chrome: {chrome:?}"
        );
    }

    #[test]
    fn ad_text_filter_matches_garbled_credit_banner() {
        // OCR thật trên folder 400-450: banner "TRUYỆN ĐƯỢC THỰC HIỆN BỞI NHÓM DỊCH
        // MÔNG TIÊN GIỚI / ĐÓN XEM CHƯƠNG MỚI NHẤT TẠI KÊNH..." đọc thành chuỗi nát.
        assert!(
            WatermarkService::fuzzy_credit_keyword_hits(
                "TRIYEN QUC THUC HEN BUI HOM DIEHINONGTIENGII"
            ) >= 1
        );
        assert!(WatermarkService::fuzzy_credit_keyword_hits("COM EN CHLOME NONHAT TAIGONHO") >= 1);
        assert!(
            WatermarkService::fuzzy_credit_keyword_hits("TRUYEN BUÇC HUC HEN B N-N OICHNO TE, Q")
                >= 1
        );
        assert!(WatermarkService::fuzzy_credit_keyword_hits("HOle MEESTTE S UANEICCETBIM") >= 1);
        assert_eq!(
            WatermarkService::fuzzy_credit_keyword_hits(
                "TA BIET ROI, KHONG BIET VI LY DO GI, MAY TEN NAY DANG DONG KICH"
            ),
            0
        );
        assert_eq!(
            WatermarkService::fuzzy_credit_keyword_hits(
                "NHANH CHONG THANH HOANG NHUNG CHIEN LUC KHONG U"
            ),
            0
        );
    }

    #[test]
    fn ad_text_filter_matches_domains_and_translator_invites() {
        assert!(WatermarkService::is_clear_ad_or_credit_text("UTOON.NET"));
        assert!(WatermarkService::is_clear_ad_or_credit_text("RESET-SCAN"));
        assert!(WatermarkService::is_clear_ad_or_credit_text("UTOON.NEN"));
        assert!(WatermarkService::is_clear_ad_or_credit_text(
            "Discord tham gia nhóm dịch"
        ));
        assert!(WatermarkService::is_clear_ad_or_credit_text(
            "Dịch bởi Nhóm ABC"
        ));
        assert!(WatermarkService::is_clear_ad_or_credit_text(
            "GIÓI DÊ UNG HÔ NHÓM"
        ));
        assert!(WatermarkService::is_clear_ad_or_credit_text(
            "TRUYÊN DUOC DÄNG TAI DÔC"
        ));
        assert!(WatermarkService::is_clear_ad_or_credit_text(
            "QUYÊN TAI TRUYENENIESIICOM"
        ));
        assert!(WatermarkService::is_clear_ad_or_credit_text(
            "moi trang web khác dêu"
        ));
        assert!(WatermarkService::is_clear_ad_or_credit_text(
            "la reup và ân cáp!"
        ));
        assert!(!WatermarkService::is_clear_ad_or_credit_text(
            "Đừng đi một mình"
        ));
        // Kiểm tra không xóa nhầm thoại có chứa từ dịch chuyển hoặc biến dịch
        assert!(!WatermarkService::is_clear_ad_or_credit_text(
            "Nhóm dịch chuyển tức thời đã sẵn sàng"
        ));
        assert!(!WatermarkService::is_clear_ad_or_credit_text(
            "Cậu có thể biến dịch cơ thể này sao"
        ));
        assert!(!WatermarkService::is_clear_ad_or_credit_text(
            "Hahaha wwwww thật buồn cười"
        ));
    }

    #[test]
    fn bundled_ocr_detects_red_translation_ad_sample_when_configured() {
        let Ok(sample) = std::env::var("MK_OCR_AD_SMOKE_IMAGE") else {
            return;
        };
        let result = WatermarkService::detect_ad_text_with_ocr(&[PathBuf::from(sample)])
            .expect("bundled OCR worker should return valid UTF-8 JSON");
        let boxes = result
            .first()
            .map(|(_, boxes)| boxes)
            .cloned()
            .unwrap_or_default();
        assert!(
            boxes.iter().any(|b| b[0] > 100 && b[0] < 900),
            "expected mid-page translation ad to be selected: {boxes:?}"
        );
    }

    #[test]
    fn bundled_ocr_smoke_test_on_user_supplied_comic_sample() {
        let Ok(sample) = std::env::var("MK_OCR_SMOKE_IMAGE") else {
            return;
        };
        let result = WatermarkService::detect_ad_text_with_ocr(&[PathBuf::from(sample)])
            .expect("bundled OCR worker should return valid UTF-8 JSON");
        let labels = result
            .first()
            .map(|(_, boxes)| boxes.clone())
            .unwrap_or_default();
        println!("OCR cleanup candidates: {labels:?}");
        assert!(
            labels.len() >= 2,
            "expected both visible website logos to be selected"
        );
        let source = PathBuf::from(std::env::var("MK_OCR_SMOKE_IMAGE").unwrap());
        let temp = std::env::temp_dir().join(format!("mk-ocr-smoke-{}.webp", std::process::id()));
        std::fs::copy(&source, &temp).expect("copy source sample for non-destructive cleanup test");
        let original_dimensions = image::image_dimensions(&temp).unwrap();
        let original = image::open(&temp).unwrap();
        let _ = WatermarkService::clean_file_batch(std::slice::from_ref(&temp));
        let cleaned = image::open(&temp).unwrap();
        assert_eq!(cleaned.dimensions(), original_dimensions);
        assert_ne!(
            cleaned.get_pixel(40, 435),
            original.get_pixel(40, 435),
            "left logo stroke should change"
        );
        assert_eq!(
            cleaned.get_pixel(345, 650),
            original.get_pixel(345, 650),
            "unrelated artwork should stay unchanged"
        );
        let magenta_pixels = cleaned
            .pixels()
            .filter(|(_, _, p)| p[0] > 245 && p[1] < 10 && p[2] > 245)
            .count();
        assert_eq!(
            magenta_pixels, 0,
            "temporary OCR mask color must never remain in output"
        );
        if let Ok(output) = std::env::var("MK_OCR_SMOKE_OUTPUT") {
            std::fs::copy(&temp, output).expect("save cleaned preview copy");
        }
        let _ = std::fs::remove_file(temp);
    }

    #[test]
    fn a_clear_domain_in_a_dark_comic_panel_is_selected_and_only_its_roi_changes() {
        let mut image = DynamicImage::new_rgb8(240, 120);
        for y in 0..120 {
            for x in 0..240 {
                image.put_pixel(x, y, Rgba([30, 45, 70, 255]));
            }
        }
        let words = vec![super::OcrWord {
            polygon: vec![[20.0, 45.0], [132.0, 45.0], [132.0, 70.0], [20.0, 70.0]],
            text: "UTOON.NEN".into(),
            confidence: 0.9,
        }];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert_eq!(boxes.len(), 1);
        assert!(boxes[0][0] > 0 && boxes[0][2] < 1000);
        assert!(
            boxes[0][3] - boxes[0][1] < 800,
            "OCR boxes should stay local"
        );
    }

    #[test]
    fn weak_or_vertical_ocr_requests_vision_fallback() {
        use super::OcrWord;
        let word = |x0: f64, y0: f64, x1: f64, y1: f64, confidence: f64| OcrWord {
            polygon: vec![[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            text: "text".into(),
            confidence,
        };
        assert!(WatermarkService::ocr_needs_vision_fallback(&[], 800, 1200));
        assert!(WatermarkService::ocr_needs_vision_fallback(
            &[
                word(20.0, 20.0, 40.0, 40.0, 0.58),
                word(50.0, 60.0, 70.0, 80.0, 0.60)
            ],
            800,
            1200,
        ));
        assert!(WatermarkService::ocr_needs_vision_fallback(
            &[
                word(100.0, 50.0, 110.0, 90.0, 0.95),
                word(100.0, 100.0, 110.0, 140.0, 0.95)
            ],
            800,
            1200,
        ));
        assert!(!WatermarkService::ocr_needs_vision_fallback(
            &[
                word(100.0, 100.0, 180.0, 120.0, 0.95),
                word(190.0, 100.0, 260.0, 120.0, 0.94)
            ],
            800,
            1200,
        ));
    }

    #[test]
    fn ai_detection_regions_are_validated_and_keep_tile_ids() {
        let parsed = WatermarkService::parse_ai_detection_regions(
            r#"{"regions":[{"tile":1,"box_2d":[100,200,180,500]}]}"#,
            2,
        )
        .unwrap();
        assert_eq!(parsed, vec![(1, [100, 200, 180, 500])]);
        assert!(WatermarkService::parse_ai_detection_regions(
            r#"{"regions":[{"tile":2,"box_2d":[100,200,180,500]}]}"#,
            2,
        )
        .is_err());
    }

    #[test]
    fn recognized_ad_words_inside_white_speech_bubble_are_kept() {
        let mut image = DynamicImage::new_rgb8(240, 120);
        for y in 0..120 {
            for x in 0..240 {
                image.put_pixel(x, y, Rgba([80, 110, 150, 255]));
            }
        }
        for y in 25..90 {
            for x in 30..210 {
                image.put_pixel(x, y, Rgba([250, 250, 250, 255]));
            }
        }
        let words = vec![super::OcrWord {
            polygon: vec![[55.0, 50.0], [175.0, 50.0], [175.0, 66.0], [55.0, 66.0]],
            text: "UTOON.NET".into(),
            confidence: 0.99,
        }];
        assert!(WatermarkService::ad_text_line_boxes(&image, words).is_empty());
    }

    #[test]
    fn recognized_ad_words_inside_colored_speech_bubble_are_kept() {
        let mut image = DynamicImage::new_rgb8(240, 120);
        for y in 0..120 {
            for x in 0..240 {
                image.put_pixel(x, y, Rgba([40, 50, 60, 255]));
            }
        }
        // Bóng thoại hệ thống màu cyan nhạt (180, 230, 255)
        for y in 25..90 {
            for x in 30..210 {
                image.put_pixel(x, y, Rgba([180, 230, 255, 255]));
            }
        }
        let words = vec![super::OcrWord {
            polygon: vec![[55.0, 50.0], [175.0, 50.0], [175.0, 66.0], [55.0, 66.0]],
            text: "UTOON.NET".into(),
            confidence: 0.99,
        }];
        assert!(WatermarkService::ad_text_line_boxes(&image, words).is_empty());
    }

    #[test]
    fn ocr_inpainting_removes_black_and_white_logo_strokes_only() {
        let mut image = DynamicImage::new_rgb8(100, 40);
        for y in 0..40 {
            for x in 0..100 {
                image.put_pixel(x, y, Rgba([35, 55, 85, 255]));
            }
        }
        for y in 14..27 {
            for x in 32..37 {
                image.put_pixel(x, y, Rgba([248, 248, 248, 255]));
            }
        }
        let outside_before = image.get_pixel(10, 10);
        let logo_before = image.get_pixel(34, 20);
        WatermarkService::inpaint_ocr_text(&mut image, 27, 10, 43, 30);
        assert_ne!(image.get_pixel(34, 20), logo_before);
        assert_eq!(image.get_pixel(10, 10), outside_before);
        assert_eq!(image.dimensions(), (100, 40));
    }

    /// Làm sạch 1 ảnh (copy sang temp) khi được chỉ định, để kiểm tra bằng mắt trước khi chạy hàng loạt.
    #[tokio::test(flavor = "multi_thread")]
    async fn ai_verify_failure_keeps_heuristic_boxes() {
        // AI không gọi được (provider chết) → giữ nguyên box heuristic, không chặn xoá.
        let mut image = DynamicImage::new_rgb8(200, 100);
        for y in 0..100 {
            for x in 0..200 {
                image.put_pixel(x, y, Rgba([250, 250, 250, 255]));
            }
        }
        let temp = std::env::temp_dir().join(format!("mk-ai-verify-{}.jpg", std::process::id()));
        image.save(&temp).expect("lưu ảnh test");
        let cfg = super::AiVerifyConfig {
            targets: vec![crate::narration_v2::router::TierTarget {
                provider_id: "dead".into(),
                label: "dead".into(),
                base_url: "http://127.0.0.1:9/v1".into(),
                api_key: "k".into(),
                model: "m".into(),
            }],
            timeout_secs: 2,
        };
        let boxes = vec![super::AdBoxes {
            box_2d: [0u32, 0u32, 100u32, 100u32],
            masks: Vec::new(),
            polygon: Vec::new(),
        }];
        let out = WatermarkService::ai_filter_boxes(
            &cfg,
            vec![(temp.clone(), boxes.clone())],
            None,
        )
        .await;
        assert_eq!(
            out[0].1.iter().map(|b| b.box_2d).collect::<Vec<_>>(),
            vec![[0u32, 0u32, 100u32, 100u32]],
            "AI lỗi thì phải giữ box heuristic"
        );
        let _ = std::fs::remove_file(temp);
    }

    #[test]
    fn judge_grid_lays_out_two_columns_row_major() {
        use image::Rgb;
        let strip = |color: [u8; 3]| {
            DynamicImage::ImageRgb8(image::RgbImage::from_pixel(40, 20, Rgb(color)))
        };
        let strips = vec![
            strip([255, 0, 0]),
            strip([0, 255, 0]),
            strip([0, 0, 255]),
        ];
        let grid = WatermarkService::compose_judge_grid(&strips, 52, 12);
        assert_eq!(grid.dimensions(), (116, 52));
        assert_eq!(*grid.get_pixel(10, 10), Rgb([255, 0, 0]));
        assert_eq!(*grid.get_pixel(52 + 12 + 10, 10), Rgb([0, 255, 0]));
        assert_eq!(*grid.get_pixel(10, 20 + 12 + 10), Rgb([0, 0, 255]));
    }

    #[tokio::test]
    async fn ai_cancel_flag_stops_filter_and_enhance_without_network() {
        let cfg = super::AiVerifyConfig {
            targets: Vec::new(),
            timeout_secs: 1,
        };
        let boxes = vec![super::AdBoxes {
            box_2d: [1, 2, 3, 4],
            masks: Vec::new(),
            polygon: Vec::new(),
        }];
        let cancel = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(true));
        let out = WatermarkService::ai_filter_boxes(
            &cfg,
            vec![(PathBuf::from("missing.jpg"), boxes)],
            Some(std::sync::Arc::clone(&cancel)),
        )
        .await;
        assert_eq!(out[0].1.len(), 1, "hủy thì giữ nguyên box heuristic");
        let words: std::collections::HashMap<String, Vec<super::OcrWord>> =
            std::collections::HashMap::new();
        let out = WatermarkService::ai_enhance_boxes(&cfg, out, &words, Some(cancel)).await;
        assert_eq!(out[0].1.len(), 1);
        assert_eq!(out[0].1[0].box_2d, [1, 2, 3, 4]);
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn ai_detect_translation_banner_when_configured() {
        let Ok(path) = std::env::var("MK_AI_DETECT_IN") else {
            return;
        };
        let app_dir = std::path::PathBuf::from(std::env::var("APPDATA").unwrap_or_default())
            .join("mk-studio-v2");
        let settings: crate::models::GlobalSettings = serde_json::from_slice(
            &std::fs::read(app_dir.join("settings.json")).expect("đọc settings.json"),
        )
        .expect("parse settings.json");
        let ai = &settings.ai;
        let targets = crate::narration_v2::router::resolve_tiers(
            &ai.narration_engine_v2.analyst.tiers,
            &ai.providers,
            &ai.base_url,
            &ai.api_key,
            &ai.models.main_model,
        )
        .into_iter()
        .filter(|target| target.provider_id == "9router_mujvhun2")
        .filter(|target| !crate::narration_v2::analyst::is_known_non_vision_target(target))
        .collect::<Vec<_>>();
        assert!(!targets.is_empty(), "không có tier vision");
        let image = image::open(&path).expect("mở ảnh test");
        let cfg = super::AiVerifyConfig {
            targets,
            timeout_secs: ai.narration_engine_v2.analyst_timeout_secs.max(60),
        };
        let path_buf = std::path::PathBuf::from(&path);
        let ocr_words_by_path =
            std::collections::HashMap::from([(path.clone(), Vec::<super::OcrWord>::new())]);
        let out = WatermarkService::ai_enhance_boxes(
            &cfg,
            vec![(path_buf, Vec::new())],
            &ocr_words_by_path,
            None,
        )
        .await;
        let found = &out[0].1;
        eprintln!(
            "[ai-page-detect-test] dimensions={:?} regions={:?}",
            image.dimensions(),
            found.iter().map(|item| item.box_2d).collect::<Vec<_>>()
        );
        assert!(
            !found.is_empty(),
            "AI không trả vùng credit cho ảnh kiểm thử"
        );
        assert!(
            found
                .iter()
                .any(|item| item.box_2d[0] < 720 && item.box_2d[2] > 260),
            "AI box không phủ khối banner ở giữa ảnh: {:?}",
            found.iter().map(|item| item.box_2d).collect::<Vec<_>>()
        );
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn ai_verify_sample_when_configured() {
        let Ok(path) = std::env::var("MK_AI_VERIFY_IN") else {
            return;
        };
        let app_dir = std::path::PathBuf::from(std::env::var("APPDATA").unwrap_or_default())
            .join("mk-studio-v2");
        let manager = crate::settings::SettingsManager::new(&app_dir).expect("đọc settings");
        let settings = manager.get_settings();
        let ai = &settings.ai;
        let targets = crate::narration_v2::router::resolve_tiers(
            &ai.narration_engine_v2.analyst.tiers,
            &ai.providers,
            &ai.base_url,
            &ai.api_key,
            &ai.models.main_model,
        )
        .into_iter()
        .filter(|t| !crate::narration_v2::analyst::is_known_non_vision_target(t))
        .collect::<Vec<_>>();
        assert!(!targets.is_empty(), "không có tier vision");
        let cfg = super::AiVerifyConfig {
            targets,
            timeout_secs: ai.narration_engine_v2.analyst_timeout_secs.max(60),
        };
        let boxes = std::env::var("MK_AI_VERIFY_BOX")
            .ok()
            .and_then(|raw| {
                let parts: Vec<u32> = raw
                    .split(',')
                    .filter_map(|v| v.trim().parse().ok())
                    .collect();
                (parts.len() == 4).then(|| vec![[parts[0], parts[1], parts[2], parts[3]]])
            })
            .unwrap_or_else(|| vec![[0, 0, 100, 100]]);
        let items: Vec<super::AdBoxes> = boxes
            .iter()
            .map(|b| super::AdBoxes {
                box_2d: *b,
                masks: Vec::new(),
                polygon: Vec::new(),
            })
            .collect();
        let out = WatermarkService::ai_filter_boxes(
            &cfg,
            vec![(std::path::PathBuf::from(path), items)],
            None,
        )
        .await;
        eprintln!(
            "[ai-verify-test] in={boxes:?} kept={:?}",
            out[0].1.iter().map(|b| b.box_2d).collect::<Vec<_>>()
        );
    }

    /// Detect không được sửa ảnh; chỉ trả box để preview.
    #[tokio::test(flavor = "multi_thread")]
    async fn detect_boxes_does_not_modify_files_when_configured() {
        let Ok(dir) = std::env::var("MK_DETECT_DIR") else {
            return;
        };
        let mut files = Vec::new();
        for entry in std::fs::read_dir(&dir).expect("MK_DETECT_DIR").flatten() {
            let p = entry.path();
            let ext = p
                .extension()
                .and_then(|e| e.to_str())
                .unwrap_or("")
                .to_lowercase();
            if !matches!(ext.as_str(), "jpg" | "jpeg" | "png" | "webp") {
                continue;
            }
            let (width, height) =
                crate::image_workflow::probe_image_dimensions_robust(&p).unwrap_or((0, 0));
            files.push(crate::image_workflow::DownloadCropFile {
                index: files.len() + 1,
                name: p
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .to_string(),
                path: p.to_string_lossy().to_string(),
                asset_url: String::new(),
                width,
                height,
            });
        }
        let before: Vec<u64> = files
            .iter()
            .map(|f| {
                std::fs::metadata(&f.path)
                    .unwrap()
                    .modified()
                    .unwrap()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_secs()
            })
            .collect();
        let boxes = WatermarkService::new()
            .detect_ad_boxes(&files, None, None)
            .await
            .expect("detect thất bại");
        let total: usize = boxes.iter().map(|(_, b)| b.len()).sum();
        eprintln!("[detect-test] files={} boxes={}", boxes.len(), total);
        let after: Vec<u64> = files
            .iter()
            .map(|f| {
                std::fs::metadata(&f.path)
                    .unwrap()
                    .modified()
                    .unwrap()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_secs()
            })
            .collect();
        assert_eq!(before, after, "detect không được ghi file");
        assert!(total > 0, "phải phát hiện ít nhất một vùng");
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn clean_single_image_when_configured() {
        let (Ok(src), Ok(out)) = (
            std::env::var("MK_CLEAN_ONE_IN"),
            std::env::var("MK_CLEAN_ONE_OUT"),
        ) else {
            return;
        };
        let src = PathBuf::from(src);
        let temp = std::env::temp_dir().join(format!("mk-clean-one-{}.jpg", std::process::id()));
        std::fs::copy(&src, &temp).expect("copy ảnh nguồn");
        let (width, height) = crate::image_workflow::probe_image_dimensions_robust(&temp).unwrap();
        let file = crate::image_workflow::DownloadCropFile {
            index: 1,
            name: "frame_0001.jpg".into(),
            path: temp.to_string_lossy().to_string(),
            asset_url: String::new(),
            width,
            height,
        };
        WatermarkService::new()
            .process_and_clean_files(&[file], None, None)
            .await
            .expect("clean 1 ảnh thất bại");
        std::fs::copy(&temp, &out).expect("copy ảnh kết quả");
        let _ = std::fs::remove_file(temp);
    }

    /// Chạy cleanup thật trên cả thư mục khi được chỉ định (dùng để xử lý hàng loạt có backup).
    #[tokio::test(flavor = "multi_thread")]
    async fn clean_folder_when_configured() {
        let Ok(dir) = std::env::var("MK_CLEAN_DIR") else {
            return;
        };
        let mut files = Vec::new();
        for entry in std::fs::read_dir(&dir)
            .expect("MK_CLEAN_DIR phải đọc được")
            .flatten()
        {
            let p = entry.path();
            let ext = p
                .extension()
                .and_then(|e| e.to_str())
                .unwrap_or("")
                .to_lowercase();
            if !matches!(ext.as_str(), "jpg" | "jpeg" | "png" | "webp") {
                continue;
            }
            let (width, height) =
                crate::image_workflow::probe_image_dimensions_robust(&p).unwrap_or((0, 0));
            let name = p
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_string();
            let index = name
                .split('.')
                .next()
                .and_then(|s| s.parse::<usize>().ok())
                .unwrap_or(files.len() + 1);
            files.push(crate::image_workflow::DownloadCropFile {
                index,
                name,
                path: p.to_string_lossy().to_string(),
                asset_url: String::new(),
                width,
                height,
            });
        }
        files.sort_by_key(|f| f.index);
        let service = WatermarkService::new();
        let cleaned = service
            .process_and_clean_files(&files, None, None)
            .await
            .expect("clean folder thất bại");
        eprintln!(
            "[clean-folder] files={} cleaned_boxes={}",
            files.len(),
            cleaned
        );
    }

    /// Nền tranh nhám (không phải banner trần, không phải bóng thoại trắng).
    #[test]
    fn learned_footer_seed_matches_same_mark_and_rejects_other_footer_art() {
        use super::FooterLogoSeed;
        let rect = [500, 10, 740, 60];
        let mut seed_image = DynamicImage::new_rgb8(800, 807);
        for y in 0..807 {
            for x in 0..800 {
                seed_image.put_pixel(x, y, Rgba([250, 250, 250, 255]));
            }
        }
        // Simulated OCR-confirmed pastel footer logo: separated colored glyph strokes.
        for glyph in 0..16u32 {
            let gx = 515 + glyph * 12;
            let color = Rgba([145 + (glyph % 3) as u8 * 20, 190, 230, 255]);
            for y in (752 + (glyph % 4) * 2)..(788 - (glyph % 3) * 2) {
                for dx in [0, 1, 4, 5] {
                    seed_image.put_pixel(gx + dx, y, color);
                }
            }
            for x in gx..gx + 6 {
                seed_image.put_pixel(x, 752 + (glyph % 4) * 2, color);
            }
        }
        let (chroma, white_ratio) =
            WatermarkService::footer_logo_descriptor(&seed_image, rect).unwrap();
        assert!(white_ratio > 0.65);
        let seed = FooterLogoSeed {
            rect_w800: rect,
            chroma,
        };
        assert!(
            WatermarkService::match_footer_logo_seed(&seed_image, std::slice::from_ref(&seed))
                .is_some()
        );

        let mut unrelated = DynamicImage::new_rgb8(800, 807);
        for y in 0..807 {
            for x in 0..800 {
                unrelated.put_pixel(x, y, Rgba([250, 250, 250, 255]));
            }
        }
        for y in 752..788 {
            for x in 560..690 {
                unrelated.put_pixel(x, y, Rgba([175, 80, 210, 255]));
            }
        }
        assert!(
            WatermarkService::match_footer_logo_seed(&unrelated, std::slice::from_ref(&seed))
                .is_none()
        );
    }

    fn textured_page(width: u32, height: u32) -> DynamicImage {
        let mut image = DynamicImage::new_rgb8(width, height);
        for y in 0..height {
            for x in 0..width {
                let v = if (x / 7 + y / 13) % 2 == 0 {
                    110u8
                } else {
                    190u8
                };
                image.put_pixel(x, y, Rgba([v, v / 2 + 40, v + 15, 255]));
            }
        }
        image
    }

    #[test]
    fn wide_mid_page_credit_line_alone_is_still_removed() {
        // Banner "BỨC CHÁP MỚI SỚM NHẤT ... NHÓM DỊCH" dán giữa trang tranh:
        // OCR chỉ đọc được dòng tiêu đề, mất dòng brand/anti-reup bên dưới.
        let image = textured_page(900, 2456);
        let words = vec![ocr_word(
            "BỨC CHÁP MỚI SỚM NHẤT TẠI WEB CỦA NHÓM DỊCH",
            180.0,
            1000.0,
            810.0,
            1044.0,
        )];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert!(!boxes.is_empty(), "banner giữa trang phải được phát hiện");
        let b = boxes[0];
        let y_min = b[0] * 2456 / 1000;
        let y_max = b[2] * 2456 / 1000;
        assert!(y_min < 1000, "box phải phủ mép trên dòng: {b:?}");
        assert!(
            y_max > 1110,
            "box phải nới xuống đủ phủ 2 dòng brand/anti-reup bên dưới: {b:?}"
        );
    }

    #[test]
    fn fuzzy_wide_banner_never_seeds_protected_story_text() {
        for stripe_width in [25, 40] {
            let mut image = textured_page(900, 2456);
            for y in 1000..1044 {
                for x in 180..180 + stripe_width {
                    image.put_pixel(x, y, Rgba([220, 20, 20, 255]));
                }
            }
            // 25 px reproduces the weak (~3.97%) red path; 40 px also exercises
            // the stronger 5% fuzzy-credit path and adjacency propagation.
            for text in [
                "NHIỆM VỤ: TIÊU DIỆT NHÓM ĐỊCH",
                "HỆ THỐNG: NHÓM DỊCH CHUYỂN",
                "NHÓM DỊCH CHUYỂN TỚI THÀNH PHỐ",
            ] {
                assert!(!WatermarkService::is_clear_ad_or_credit_text(text));
                let word = ocr_word(text, 180.0, 1000.0, 810.0, 1044.0);
                let boxes = WatermarkService::ad_text_line_boxes(&image, vec![word.clone()]);
                assert!(boxes.is_empty(), "protected text {text:?}: {boxes:?}");
                let boxes = WatermarkService::ad_text_line_boxes(
                    &image,
                    vec![ocr_word("UTOON.NET", 180.0, 950.0, 810.0, 980.0), word],
                );
                assert_eq!(boxes.len(), 1, "only the actual credit is selected");
                assert!(boxes[0][2] * 2456 / 1000 < 1000, "{boxes:?}");
            }
        }
    }

    fn assert_dialogue_masks_are_bounded(above: bool, glyph_y: u32) {
        let mut image = textured_page(900, 2456);
        let (bubble_y0, bubble_y1) = if above { (870, 990) } else { (1050, 1170) };
        for y in bubble_y0..bubble_y1 {
            for x in 175..850 {
                image.put_pixel(x, y, Rgba([255, 255, 255, 255]));
            }
        }
        for y in glyph_y..glyph_y + 15 {
            for x in 300..320 {
                image.put_pixel(x, y, Rgba([0, 0, 0, 255]));
            }
        }
        let boxes = WatermarkService::ad_text_line_boxes(
            &image,
            vec![ocr_word("NHÓM DỊCH", 180.0, 1000.0, 810.0, 1044.0)],
        );
        assert_eq!(boxes.len(), 1, "actual credit stays selected: {boxes:?}");
        let masks = WatermarkService::text_masks_for_boxes(&image, &boxes);
        assert!(!masks[0].is_empty());
        // Check both the broad box and the masks sent to the actual worker.
        // OpenCV expands by 8 px; LaMa expands by 3 px. Ceil the lower bound
        // exactly as the worker does, rather than relying on floor-only geometry.
        for b in boxes.iter().chain(masks.iter().flatten()) {
            let top = (b[0] as u64 * 2456 / 1000) as u32;
            let bottom = (b[2] as u64 * 2456).div_ceil(1000) as u32;
            if above {
                assert!(top.saturating_sub(8) >= bubble_y1, "{b:?}");
            } else {
                assert!(bottom + 8 <= bubble_y0, "{b:?}");
            }
            let overwritten_glyph_pixels = (glyph_y..glyph_y + 15)
                .filter(|&y| y >= top.saturating_sub(8) && y < bottom + 8)
                .count()
                * 20;
            assert_eq!(overwritten_glyph_pixels, 0, "dialogue mask {b:?}");
        }
        for (parent, children) in boxes.iter().zip(&masks) {
            for child in children {
                assert!(child[0] >= parent[0] && child[1] >= parent[1]);
                assert!(child[2] <= parent[2] && child[3] <= parent[3]);
            }
        }
    }

    #[test]
    fn wide_credit_masks_stop_before_dialogue_below_even_after_worker_padding() {
        assert_dialogue_masks_are_bounded(false, 1070);
        // No blank margin before the first ink row: stop before that row too.
        assert_dialogue_masks_are_bounded(false, 1050);
    }

    #[test]
    fn wide_credit_masks_stop_before_dialogue_above_even_after_worker_padding() {
        assert_dialogue_masks_are_bounded(true, 970);
    }

    #[test]
    fn merge_and_padding_preserve_dialogue_caps() {
        use super::BoundedAdBox;
        let boxes = WatermarkService::merge_ad_boxes(
            vec![
                BoundedAdBox {
                    rect_px: [1000, 180, 1042, 810],
                    y_limits: [0, 1042],
                },
                BoundedAdBox {
                    rect_px: [980, 180, 995, 810],
                    y_limits: [0, 2456],
                },
                BoundedAdBox {
                    rect_px: [1048, 180, 1060, 810],
                    y_limits: [0, 2456],
                },
            ],
            900,
            2456,
        );
        assert_eq!(boxes.len(), 2, "must not merge across a cap: {boxes:?}");
        assert!((boxes[0][2] as u64 * 2456).div_ceil(1000) <= 1042);
    }

    #[test]
    fn text_mask_padding_stays_inside_parent_box() {
        let image = DynamicImage::ImageRgb8(image::RgbImage::from_pixel(
            900,
            2456,
            image::Rgb([255, 255, 255]),
        ));
        let parent = [383, 166, 424, 934];
        let masks = WatermarkService::text_masks_for_boxes(&image, &[parent]);
        assert!(!masks[0].is_empty());
        for child in &masks[0] {
            assert!(child[0] >= parent[0] && child[1] >= parent[1], "{child:?}");
            assert!(child[2] <= parent[2] && child[3] <= parent[3], "{child:?}");
        }
    }

    #[test]
    fn vertical_fallback_uses_only_the_aligned_cluster_span() {
        let mut words: Vec<_> = [100.0, 125.0, 150.0, 175.0]
            .into_iter()
            .map(|y| ocr_word("Dòng thoại", 120.0, y - 10.0, 280.0, y + 10.0))
            .collect();
        assert!(!WatermarkService::ocr_needs_vision_fallback(
            &words, 800, 1200
        ));
        words.push(ocr_word("Khác", 650.0, 1000.0, 750.0, 1020.0));
        assert!(!WatermarkService::ocr_needs_vision_fallback(
            &words, 800, 1200
        ));
        // A word in the SAME column now extends that cluster's span.
        words.push(ocr_word("Chữ dọc", 125.0, 340.0, 275.0, 360.0));
        assert!(WatermarkService::ocr_needs_vision_fallback(
            &words, 800, 1200
        ));
    }

    #[test]
    fn ai_box_dedup_keeps_a_banner_containing_a_small_ocr_region() {
        let small = [300, 200, 320, 400];
        let banner = [300, 200, 500, 800];
        assert!(!WatermarkService::ai_box_is_duplicate(small, banner));
        assert!(!WatermarkService::ai_box_is_duplicate(banner, small));
        assert!(WatermarkService::ai_box_is_duplicate(banner, banner));
        assert!(WatermarkService::ai_box_is_duplicate(
            banner,
            [302, 202, 502, 802]
        ));
        assert!(!WatermarkService::ai_box_is_duplicate(
            banner,
            [600, 200, 700, 800]
        ));
        assert!(!WatermarkService::ai_box_is_duplicate([0; 4], [0; 4]));
    }

    async fn assert_inpaint_failure_drains_workers(panic_first: bool) {
        use std::sync::{atomic::AtomicBool, mpsc, Arc, Mutex};
        use std::time::Duration;
        let results: Vec<_> = (0..12)
            .map(|index| {
                (
                    PathBuf::from(format!("synthetic-{index}")),
                    vec![[0, 0, 10, 10]],
                )
            })
            .collect();
        let started = Arc::new(tokio::sync::Notify::new());
        let failed = Arc::new(tokio::sync::Notify::new());
        let finished = Arc::new(AtomicBool::new(false));
        let calls = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let (release_tx, release_rx) = mpsc::channel();
        let release_rx = Mutex::new(release_rx);
        let worker_started = Arc::clone(&started);
        let worker_failed = Arc::clone(&failed);
        let worker_finished = Arc::clone(&finished);
        let worker_calls = Arc::clone(&calls);
        let mut task = tokio::spawn(async move {
            WatermarkService::apply_ad_boxes_with_worker(&results, None, move |chunk| {
                worker_calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if chunk[0].0 == PathBuf::from("synthetic-0") {
                    worker_failed.notify_one();
                    if panic_first {
                        panic!("synthetic worker panic");
                    }
                    return Err(anyhow::anyhow!("first synthetic worker error"));
                }
                worker_started.notify_one();
                release_rx
                    .lock()
                    .unwrap()
                    .recv_timeout(Duration::from_secs(5))
                    .unwrap();
                worker_finished.store(true, std::sync::atomic::Ordering::SeqCst);
                Err(anyhow::anyhow!("second synthetic worker error"))
            })
            .await
        });
        tokio::time::timeout(Duration::from_secs(5), started.notified())
            .await
            .unwrap();
        tokio::time::timeout(Duration::from_secs(5), failed.notified())
            .await
            .unwrap();
        let early = tokio::time::timeout(Duration::from_millis(75), &mut task).await;
        let returned_early = early.is_ok();
        release_tx.send(()).unwrap();
        let outcome = match early {
            Ok(joined) => joined,
            Err(_) => task.await,
        };
        assert!(!returned_early, "returned while a worker could still write");
        let error = outcome.unwrap().unwrap_err().to_string();
        assert!(finished.load(std::sync::atomic::Ordering::SeqCst));
        assert_eq!(
            calls.load(std::sync::atomic::Ordering::SeqCst),
            2,
            "must not launch the next group"
        );
        assert!(
            error.contains(if panic_first {
                "synthetic worker panic"
            } else {
                "first synthetic worker error"
            }),
            "must preserve first error: {error}"
        );
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn inpaint_worker_error_waits_for_all_in_flight_workers() {
        assert_inpaint_failure_drains_workers(false).await;
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn inpaint_worker_panic_waits_for_all_in_flight_workers() {
        assert_inpaint_failure_drains_workers(true).await;
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn inpaint_worker_success_counts_all_groups() {
        let results: Vec<_> = (0..12)
            .map(|index| {
                (
                    PathBuf::from(format!("synthetic-{index}")),
                    vec![[0, 0, 10, 10]],
                )
            })
            .collect();
        assert_eq!(
            WatermarkService::apply_ad_boxes_with_worker(&results, None, |_| Ok(()))
                .await
                .unwrap(),
            12
        );
        assert_eq!(
            WatermarkService::apply_ad_boxes_with_worker(&[], None, |_| panic!("no work"))
                .await
                .unwrap(),
            0
        );
    }

    #[test]
    fn narrow_mid_page_credit_line_is_not_removed() {
        // Cùng từ khóa nhưng bề ngang hẹp (<35% trang) → giữ guard chống xoá oan chữ trong tranh.
        let image = textured_page(900, 2456);
        let words = vec![ocr_word("NHÓM DỊCH", 300.0, 1000.0, 560.0, 1044.0)];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert!(
            boxes.is_empty(),
            "dòng hẹp giữa trang không được xoá: {boxes:?}"
        );
    }

    #[test]
    fn bfs_does_not_absorb_adjacent_speech_bubble() {
        // Nền xám tranh + bóng thoại trắng viền đen nằm cách banner quảng cáo < 55px
        let mut rgb = image::RgbImage::from_pixel(900, 1000, image::Rgb([110, 110, 110]));
        // Vẽ bóng thoại trắng ở y=210..330, x=240..660 có viền đen
        for y in 210..330 {
            for x in 240..660 {
                let is_border = y <= 212 || y >= 327 || x <= 242 || x >= 657;
                rgb.put_pixel(
                    x,
                    y,
                    if is_border {
                        image::Rgb([20, 20, 20])
                    } else {
                        image::Rgb([255, 255, 255])
                    },
                );
            }
        }
        let image = DynamicImage::ImageRgb8(rgb);
        let words = vec![
            ocr_word("Theo dõi tại nettruyen.com", 250.0, 140.0, 650.0, 180.0),
            ocr_word("Anh ta mạnh quá", 300.0, 250.0, 600.0, 290.0),
        ];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert_eq!(boxes.len(), 1, "chỉ được xoá dòng banner, không nuốt bóng thoại: {boxes:?}");
        // ymax (0..1000) phải dừng trước vùng bóng thoại (y=250 -> ymax <= 210)
        assert!(boxes[0][2] < 230, "box banner không được lan vào bóng thoại: {:?}", boxes[0]);
    }

    #[tokio::test]
    async fn detect_ad_boxes_with_cancel_stops_immediately() {
        let svc = WatermarkService::new();
        let flag = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(true));
        let files = vec![super::DownloadCropFile {
            index: 0,
            name: "01.jpg".into(),
            path: "nonexistent.jpg".into(),
            asset_url: String::new(),
            width: 800,
            height: 1200,
        }];
        let err = svc
            .detect_ad_boxes_with_cancel(
                &files,
                None,
                None,
                Some(std::sync::Arc::clone(&flag)),
            )
            .await
            .unwrap_err();
        assert!(err.to_string().contains("Đã hủy"));
    }
}
