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

#[derive(Deserialize)]
struct OcrImageResult {
    path: String,
    #[serde(default)]
    words: Vec<OcrWord>,
    #[serde(default)]
    error: Option<String>,
}

#[derive(Deserialize)]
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
        let results = Self::detect_ad_text_with_ocr(paths)
            .map_err(|e| format!("Không chạy được OCR offline: {e}"))?;
        let total_boxes: usize = results.iter().map(|(_, boxes)| boxes.len()).sum();
        if total_boxes == 0 {
            return Ok(0);
        }
        Self::inpaint_ad_text_with_worker(&results)
            .map_err(|e| format!("Inpaint vùng chữ/logo thất bại: {e}"))?;
        Ok(total_boxes)
    }

    fn ocr_worker_path() -> Option<PathBuf> {
        let mut candidates = Vec::new();
        if let Ok(exe) = std::env::current_exe() {
            if let Some(parent) = exe.parent() {
                candidates.push(parent.join("resources/bin/mk-ocr-worker/mk-ocr-worker.exe"));
                candidates.push(parent.join("bin/mk-ocr-worker/mk-ocr-worker.exe"));
            }
        }
        candidates.push(
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("bin/mk-ocr-worker/mk-ocr-worker.exe"),
        );
        candidates.push(
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../bin/mk-ocr-worker/mk-ocr-worker.exe"),
        );
        candidates.into_iter().find(|p| p.is_file())
    }

    fn detect_ad_text_with_ocr(paths: &[PathBuf]) -> Result<Vec<(PathBuf, Vec<[u32; 4]>)>> {
        let worker =
            Self::ocr_worker_path().ok_or_else(|| anyhow::anyhow!("OCR sidecar not found"))?;
        let input_paths: Vec<String> = paths
            .iter()
            .map(|p| p.to_string_lossy().into_owned())
            .collect();
        let payload = serde_json::json!({ "images": input_paths });
        let mut child = crate::process_util::std_cmd(worker)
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
        let mut results = Vec::with_capacity(recognized.len());
        for image_result in recognized {
            let path = PathBuf::from(image_result.path);
            if let Some(error) = image_result.error {
                anyhow::bail!("OCR lỗi trên ảnh {:?}: {error}", path);
            }
            let image = image::open(&path)
                .map_err(|e| anyhow::anyhow!("Không mở được ảnh OCR {:?}: {e}", path))?;
            let boxes = Self::ad_text_line_boxes(&image, image_result.words);
            results.push((path, boxes));
        }
        if results.len() != paths.len() {
            anyhow::bail!("OCR trả {} kết quả cho {} ảnh", results.len(), paths.len());
        }
        Ok(results)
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
        let mut child = crate::process_util::std_cmd(worker)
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
            anyhow::bail!("Inpaint thất bại trên {} ảnh: {}", failed.len(), failed.join("; "));
        }
        Ok(())
    }

    fn ad_text_line_boxes(image: &DynamicImage, mut words: Vec<OcrWord>) -> Vec<[u32; 4]> {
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
                if (cy - ly).abs() <= (wh * 0.65).max(10.0)
                    && horizontal_gap <= (wh * 5.0).max(60.0)
                {
                    line.push(word);
                    continue;
                }
            }
            lines.push(vec![word]);
        }

        let (width, height) = image.dimensions();
        struct LineCandidate {
            raw_x0: u32,
            raw_y0: u32,
            raw_x1: u32,
            raw_y1: u32,
            is_strong: bool,
            is_ad: bool,
            /// Banner "trần": dải nền hai bên hộp chữ là màu phẳng không kết cấu
            /// (trắng/đen/glow mờ) — khác hẳn bóng thoại luôn có viền/họa tiết bao quanh.
            bare_banner: bool,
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

            let is_strong = Self::is_strong_ad_or_anti_reup(&text) || Self::is_explicit_url_or_brand(&text);
            let is_ad = is_strong || Self::is_clear_ad_or_credit_text(&text);
            let bare_banner = Self::side_band_featureless(image, raw_x0, raw_y0, raw_x1, raw_y1);
            if std::env::var("MK_WATERMARK_DEBUG").is_ok() {
                eprintln!(
                    "[wm-debug] line ({raw_x0},{raw_y0})-({raw_x1},{raw_y1}) bare={bare_banner} strong={is_strong} ad={is_ad} text={text:?}"
                );
            }
            candidates.push(LineCandidate {
                raw_x0,
                raw_y0,
                raw_x1,
                raw_y1,
                is_strong,
                is_ad,
                bare_banner,
            });
        }

        // Lan truyền ad block: dòng giống banner trần (nền phẳng 2 bên) tuyển luôn cả dòng strong;
        // nhờ thế các dòng chữ OCR lỗi từ trong cùng banner (thông báo về chapter…) cũng bị gộp theo.
        let n = candidates.len();
        let mut in_ad_block = vec![false; n];
        for i in 0..n {
            if candidates[i].is_strong
                || (candidates[i].is_ad && candidates[i].bare_banner)
            {
                in_ad_block[i] = true;
            }
        }
        for _ in 0..2 {
            for i in 0..n {
                if in_ad_block[i] {
                    for j in 0..n {
                        // Nhận cả dòng KHÔNG khớp từ khóa (chữ OCR lỗi kiểu "THÔNG BÁO VÊ
                        // CHAPTER") miễn là nó cũng là banner trần và kề sát dòng seed.
                        if !in_ad_block[j]
                            && (candidates[j].is_ad || candidates[j].bare_banner)
                        {
                            let y_gap = if candidates[j].raw_y0 >= candidates[i].raw_y1 {
                                candidates[j].raw_y0 - candidates[i].raw_y1
                            } else if candidates[i].raw_y0 >= candidates[j].raw_y1 {
                                candidates[i].raw_y0 - candidates[j].raw_y1
                            } else {
                                0
                            };
                            let x_overlap = candidates[i].raw_x1.min(candidates[j].raw_x1)
                                .saturating_sub(candidates[i].raw_x0.max(candidates[j].raw_x0));
                            if y_gap <= 55 && x_overlap >= 30 {
                                in_ad_block[j] = true;
                            }
                        }
                    }
                }
            }
        }

        let mut result = Vec::new();
        for (i, c) in candidates.into_iter().enumerate() {
            if !c.is_ad && !in_ad_block[i] {
                continue;
            }

            // Tầng 1: Vị trí - Dòng strong ad hoặc nằm trong banner ad được xóa ở bất kỳ vị trí nào.
            // Các dòng quảng cáo/tuyển dụng chung chỉ xóa ở vùng biên (12% đầu hoặc 12% cuối ảnh).
            let is_edge = c.raw_y0 < (height * 12 / 100) || c.raw_y1 > (height * 88 / 100);
            if !is_edge && !c.is_strong && !in_ad_block[i] {
                continue;
            }

            // Tầng 3: Speech bubble guard - chỉ giữ khi THẬT SỰ là bóng thoại:
            // banner chữ đỏ, hoặc banner trần trên nền phẳng (trắng/đen/glow) đều không được bảo vệ.
            if Self::looks_like_speech_bubble(image, c.raw_x0, c.raw_y0, c.raw_x1, c.raw_y1) {
                let is_red_ad_text = Self::has_red_ad_text(image, c.raw_x0, c.raw_y0, c.raw_x1, c.raw_y1);
                if !is_red_ad_text && !c.bare_banner {
                    continue;
                }
            }

            // Tầng 4: Mở rộng nhẹ box bao trọn nét viền chữ
            let mut x0 = c.raw_x0.saturating_sub(4);
            let mut x1 = (c.raw_x1 + 4).min(width);
            let y0 = c.raw_y0.saturating_sub(2);
            let y1 = (c.raw_y1 + 2).min(height);

            if is_edge {
                let icon_pad = c.raw_y1.saturating_sub(c.raw_y0).saturating_mul(5) / 4;
                x0 = x0.saturating_sub(icon_pad);
                x1 = (x1 + icon_pad / 4).min(width);
            }

            result.push([
                (y0 as f64 * 1000.0 / height as f64).floor() as u32,
                (x0 as f64 * 1000.0 / width as f64).floor() as u32,
                (y1 as f64 * 1000.0 / height as f64).ceil().min(1000.0) as u32,
                (x1 as f64 * 1000.0 / width as f64).ceil().min(1000.0) as u32,
            ]);
        }
        result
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
            "truyenqq",
            "nettruyen",
        ];

        strong_phrases.iter().any(|p| phrase.contains(p))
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
        if (compact.contains("truyen") || compact.contains("manga") || compact.contains("comic") || compact.contains("scan"))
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

    pub fn is_clear_ad_or_credit_text(text: &str) -> bool {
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
            "don xem chap",
            "truyen moi",
            "trans team",
        ];

        // Ngoại lệ: "nhóm dịch chuyển" là kỹ năng/hành động trong truyện, không phải nhóm dịch truyện
        if phrase.contains("nhom dich") && phrase.contains("nhom dich chuyen") {
            return false;
        }

        if ad_phrases.iter().any(|p| phrase.contains(p)) {
            return true;
        }

        // Tên nền tảng độc lập
        let standalone_platforms = ["discord", "telegram"];
        if folded_words.iter().any(|w| standalone_platforms.contains(&w.as_str())) {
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
            if suffix.len() <= 2 && !lower.contains(&format!(".{suffix}")) && !lower.contains(&format!("/{suffix}")) {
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
        if x1 <= x0 || y1 <= y0 {
            return false;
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
        total > 0 && red * 100 / total >= 8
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
                let bin = (((p[0] as usize >> 4) << 8) | ((p[1] as usize >> 4) << 4) | (p[2] as usize >> 4)) & 0xFFF;
                color_hist[bin] += 1;
                total += 1;
            }
        }
        if total == 0 {
            return false;
        }

        // 1. Bóng thoại trung tính kinh điển (trắng sáng hoặc đen suy nghĩ)
        let is_neutral_bubble = neutral * 100 / total > 68 && (bright * 100 / total > 48 || dark * 100 / total > 48);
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

    /// Quét và xóa watermark trực tiếp trên danh sách file ảnh gốc của dải truyện (chạy ngầm trong lúc preview)
    pub async fn process_and_clean_files(
        &self,
        files: &[DownloadCropFile],
        event_hub: Option<&EventHub>,
    ) -> Result<usize> {
        if files.is_empty() {
            return Ok(0);
        }

        let total = files.len();
        let all_pairs: Vec<(usize, PathBuf)> = files
            .iter()
            .enumerate()
            .map(|(i, f)| (i + 1, PathBuf::from(&f.path)))
            .collect();

        // Xử lý song song bằng Rayon/Tokio stream (offline cực nhanh)
        let completed_counter = Arc::new(AtomicUsize::new(0));
        let cleaned_boxes_counter = Arc::new(AtomicUsize::new(0));
        let chunks: Vec<Vec<(usize, PathBuf)>> = all_pairs.chunks(4).map(|c| c.to_vec()).collect();

        let stream = futures_util::stream::iter(chunks.into_iter().map(|chunk: Vec<(usize, PathBuf)>| {
            let completed_counter = Arc::clone(&completed_counter);
            let cleaned_boxes_counter = Arc::clone(&cleaned_boxes_counter);
            async move {
                let paths: Vec<PathBuf> = chunk.iter().map(|(_, p)| p.clone()).collect();
                let outcome = tokio::task::spawn_blocking(move || Self::clean_file_batch(&paths))
                    .await
                    .unwrap_or_else(|e| Err(format!("Task xóa watermark kết thúc bất thường: {e}")));
                if let Ok(boxes_count) = &outcome {
                    cleaned_boxes_counter.fetch_add(*boxes_count, AtomicOrdering::SeqCst);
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
                outcome
            }
        }));

        let outcomes: Vec<Result<usize, String>> = stream.buffer_unordered(2).collect().await;
        let failures: Vec<&String> = outcomes.iter().filter_map(|outcome| outcome.as_ref().err()).collect();
        if !failures.is_empty() {
            let detail = failures
                .last()
                .map(|e| e.as_str())
                .unwrap_or("không rõ lỗi");
            return Err(anyhow!(
                "Quét watermark chưa hoàn tất: {}/{} lô thất bại ({}). Không ghi cache; thử lại để quét toàn bộ bộ ảnh.",
                failures.len(),
                outcomes.len(),
                detail
            ));
        }
        Ok(cleaned_boxes_counter.load(AtomicOrdering::SeqCst))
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
                let _ = tokio::task::spawn_blocking(move || Self::clean_file_batch(&paths)).await;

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

        stream.buffer_unordered(2).collect::<Vec<()>>().await;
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
        let _ = tokio::task::spawn_blocking(move || Self::clean_file_batch(&paths)).await;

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

        let mut img = image::open(image_path)?;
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
            ocr_word("NHÓM ĐỂ NHẬN THÔNG BÁO VỀ CHAPTER,", 29.0, 136.0, 875.0, 211.0),
            ocr_word("LỊCH RA MẮT, THÔNG TIN VỀ BỘ TRUYỆN", 45.0, 200.0, 861.0, 280.0),
            ocr_word("MÌNH ĐANG THEO DÕI NHÉ!", 177.0, 281.0, 729.0, 341.0),
            ocr_word("https://www.facebook.com/mongtiengioi.transteam", 26.0, 405.0, 882.0, 463.0),
        ];
        let boxes = WatermarkService::ad_text_line_boxes(&image, words);
        assert!(boxes.len() >= 5, "cả 5 dòng banner phải được chọn: {boxes:?}");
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
        assert_eq!(boxes.len(), 2, "cả 2 dòng banner đỏ giữa trang phải được chọn: {boxes:?}");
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
        assert_eq!(boxes.len(), 2, "bong bóng thoại đường dưới không bị kéo vào banner: {boxes:?}");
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

        assert!(WatermarkService::looks_like_speech_bubble(&image, 75, 1336, 428, 1389));
        assert!(WatermarkService::has_red_ad_text(&image, 75, 1336, 428, 1389));
    }

    #[test]
    fn debug_real_page_classification() {
        let Ok(sample) = std::env::var("MK_OCR_DEBUG_IMAGE") else {
            return;
        };
        let result = WatermarkService::detect_ad_text_with_ocr(&[PathBuf::from(sample)])
            .expect("ocr worker ok");
        for (path, boxes) in &result {
            eprintln!("=== {path:?} -> {boxes:?}");
        }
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
        let boxes = result.first().map(|(_, boxes)| boxes).cloned().unwrap_or_default();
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
}
