use crate::events::EventHub;
use crate::image_workflow::DownloadCropFile;
use crate::narration_v2::router::TierTarget;
use anyhow::{anyhow, Result};
use base64::Engine;
use image::{ImageBuffer, Rgb, RgbImage};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::time::Duration;

fn default_confidence() -> f64 {
    0.85
}

fn default_risk() -> String {
    "low".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AiCutItem {
    pub pct: f64,
    #[serde(default = "default_confidence")]
    pub confidence: f64,
    #[serde(default = "default_risk")]
    pub risk: String,
    #[serde(default)]
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AiExcludedRangeItem {
    pub start_pct: f64,
    pub end_pct: f64,
    #[serde(default = "default_confidence")]
    pub confidence: f64,
    #[serde(default)]
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AiVisionCropChunkResult {
    #[serde(default)]
    pub candidate_cuts: Vec<AiCutItem>,
    #[serde(default)]
    pub cuts: Vec<AiCutItem>,
    #[serde(default)]
    pub excluded_regions: Vec<AiExcludedRangeItem>,
    #[serde(default)]
    pub excluded_ranges: Vec<AiExcludedRangeItem>,
}

#[derive(Debug, Clone)]
pub struct ChunkInfo {
    pub start_y: f64,
    pub end_y: f64,
    pub height: u32,
    pub files: Vec<(PathBuf, u32, u32)>, // path, w, h
}

pub struct AiVisionCropService {
    client: reqwest::Client,
    targets: Vec<TierTarget>,
}

struct CandidateCut {
    y: f64,
    confidence: f64,
    reason: String,
}

impl AiVisionCropService {
    pub fn new_with_targets(targets: Vec<TierTarget>) -> Self {
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(90))
            .pool_max_idle_per_host(16)
            .tcp_nodelay(true)
            .build()
            .unwrap_or_default();

        Self { client, targets }
    }

    pub fn new(api_url: String, api_key: String, model: String) -> Self {
        let label = format!("primary/{}", if model.is_empty() { "gemini-2.0-flash" } else { &model });
        let target = TierTarget {
            label,
            base_url: api_url,
            api_key,
            model,
        };
        Self::new_with_targets(vec![target])
    }

    /// Phân tích toàn bộ dải ảnh truyện tranh theo từng Chunk (có overlap 400px giữa các chunk)
    /// bằng AI Vision kèm thước đo tỷ lệ % ở mép trái, sau đó Snap vị trí bằng Computer Vision & Deduplicate theo Tolerance.
    pub async fn analyze_comic_strips_ai_vision(
        &self,
        files: &[DownloadCropFile],
        stitched_height: u32,
        event_hub: Option<&EventHub>,
        session_id: &str,
    ) -> Result<(Vec<f64>, Vec<f64>, Vec<String>, Vec<Value>)> {
        if files.is_empty() {
            return Ok((Vec::new(), Vec::new(), Vec::new(), Vec::new()));
        }

        // 0. Chuẩn hóa kích thước ảnh thật từ header file disk (chống trôi lệch tọa độ Y do cache/session cũ)
        let mut normalized_files = files.to_vec();
        let mut real_stitched_height = 0u32;
        for f in &mut normalized_files {
            if let Some((w, h)) = crate::image_workflow::probe_image_dimensions(Path::new(&f.path)) {
                f.width = w;
                f.height = h;
            }
            real_stitched_height += f.height;
        }
        let stitched_height = if real_stitched_height > 0 { real_stitched_height } else { stitched_height };
        let files = &normalized_files;

        let target_chunk_max_h = 3200u32;
        let overlap_target_h = 400u32;

        let n = files.len();
        let mut file_tops: Vec<f64> = Vec::with_capacity(n);
        let mut accum_y = 0.0f64;
        for f in files {
            file_tops.push(accum_y);
            accum_y += f.height as f64;
        }

        // 1. Tạo các Chunk có Overlap ~400px giữa các đoạn giáp ranh
        let mut chunks: Vec<ChunkInfo> = Vec::new();
        let mut i = 0usize;

        while i < n {
            let start_file_idx = i;
            let start_y = file_tops[start_file_idx];
            let mut chunk_files = Vec::new();
            let mut chunk_h = 0u32;

            let mut j = start_file_idx;
            while j < n {
                let f = &files[j];
                let fh = f.height;
                let fw = f.width;
                let p = PathBuf::from(&f.path);

                if chunk_h > 0 && (chunk_h + fh > target_chunk_max_h) {
                    break;
                }

                chunk_files.push((p, fw, fh));
                chunk_h += fh;
                j += 1;
            }

            let next_i = if j < n {
                // Thùi lùi lại để tạo overlap ~400px cho chunk kế tiếp
                let mut overlap_accum = 0u32;
                let mut rollback_j = j;
                while rollback_j > start_file_idx + 1 {
                    rollback_j -= 1;
                    overlap_accum += files[rollback_j].height;
                    if overlap_accum >= overlap_target_h {
                        break;
                    }
                }
                rollback_j
            } else {
                n
            };

            chunks.push(ChunkInfo {
                start_y,
                end_y: start_y + chunk_h as f64,
                height: chunk_h,
                files: chunk_files,
            });

            if next_i <= i {
                i += 1;
            } else {
                i = next_i;
            }
        }

        let total_chunks = chunks.len();
        log::info!(
            "[AiVisionCrop] Bắt đầu phân tích {} chunks có overlap (concurrency=2, targets={}) cho session {}",
            total_chunks,
            self.targets.len(),
            session_id
        );

        let mut raw_candidates: Vec<CandidateCut> = Vec::new();
        let mut all_excluded_ranges: Vec<(usize, usize)> = Vec::new();

        // Xử lý song song 2 chunk mỗi đợt (concurrency = 2)
        let chunk_batches: Vec<Vec<(usize, ChunkInfo)>> = chunks
            .into_iter()
            .enumerate()
            .map(|(i, c)| (i + 1, c))
            .collect::<Vec<_>>()
            .chunks(2)
            .map(|b| b.to_vec())
            .collect();

        let mut completed_chunks = 0usize;

        for batch in chunk_batches {
            if let Some(hub) = event_hub {
                hub.emit(
                    "crop:suggest_progress",
                    serde_json::json!({
                        "session_id": session_id,
                        "current": completed_chunks + 1,
                        "total": total_chunks,
                        "message": format!("AI Vision đang phân tích song song phần {}-{} / {}...", completed_chunks + 1, (completed_chunks + batch.len()).min(total_chunks), total_chunks),
                    }),
                );
            }

            // Gọi đồng thời 2 chunk
            let futures = batch.iter().map(|(chunk_idx, chunk)| {
                let chunk_idx = *chunk_idx;
                async move {
                    let res = self.process_single_chunk(chunk).await;
                    (chunk_idx, chunk.start_y, chunk.height as f64, res)
                }
            });

            let batch_results = futures_util::future::join_all(futures).await;

            for (chunk_idx, chunk_start_y, chunk_h, chunk_res) in batch_results {
                match chunk_res {
                    Ok(ai_out) => {
                        let cuts_list = if !ai_out.candidate_cuts.is_empty() {
                            ai_out.candidate_cuts
                        } else {
                            ai_out.cuts
                        };

                        let excluded_list = if !ai_out.excluded_regions.is_empty() {
                            ai_out.excluded_regions
                        } else {
                            ai_out.excluded_ranges
                        };

                        // 1. Quy đổi cuts % thành tọa độ Y toàn cục kèm confidence
                        for cut in cuts_list {
                            if cut.pct > 0.5 && cut.pct < 99.5 {
                                let reason_lower = cut.reason.to_lowercase();
                                let risk_lower = cut.risk.to_lowercase();

                                // Lọc bỏ đường cắt nguy hiểm: cắt ngang đầu/thân nhân vật hoặc tách bóng thoại khỏi nhân vật
                                let is_forbidden = risk_lower == "high" 
                                    || (risk_lower == "medium" && (
                                        reason_lower.contains("balloon and character") 
                                        || reason_lower.contains("bubble and character")
                                        || reason_lower.contains("head across")
                                        || reason_lower.contains("character head")
                                        || reason_lower.contains("dialogue and character")
                                        || reason_lower.contains("across energy")
                                    ));
                                if is_forbidden {
                                    log::info!("[AiVisionCrop] Bỏ qua đường cắt vi phạm toàn vẹn nhân vật/thoại: pct={:.1}%, reason='{}'", cut.pct, cut.reason);
                                    continue;
                                }

                                let global_y = chunk_start_y + (chunk_h * cut.pct / 100.0);
                                if global_y > 10.0 && global_y < (stitched_height as f64 - 10.0) {
                                    let conf = if cut.confidence > 0.0 { cut.confidence } else { 0.85 };
                                    let reason_str = if cut.reason.is_empty() {
                                        format!("AI Vision phân khung (rủi ro: {})", cut.risk)
                                    } else {
                                        format!("{} (rủi ro: {})", cut.reason, cut.risk)
                                    };
                                    raw_candidates.push(CandidateCut {
                                        y: global_y.round(),
                                        confidence: conf,
                                        reason: reason_str,
                                    });
                                }
                            }
                        }

                        // 2. Quy đổi excluded_ranges % thành tọa độ Y toàn cục
                        for ex in excluded_list {
                            let y_start = (chunk_start_y + (chunk_h * ex.start_pct / 100.0)).max(0.0) as usize;
                            let y_end = (chunk_start_y + (chunk_h * ex.end_pct / 100.0)).min(stitched_height as f64) as usize;
                            if y_end > y_start + 10 {
                                all_excluded_ranges.push((y_start, y_end));
                            }
                        }
                    }
                    Err(e) => {
                        log::warn!(
                            "[AiVisionCrop] Chunk {}/{} thất bại: {}",
                            chunk_idx,
                            total_chunks,
                            e
                        );
                    }
                }
            }

            completed_chunks += batch.len();
        }

        if raw_candidates.is_empty() && all_excluded_ranges.is_empty() {
            return Err(anyhow!(
                "Phân tích AI Vision thất bại trên tất cả các chunk. Vui lòng kiểm tra lại API Key hoặc Provider trong Cài đặt AI."
            ));
        }

        // 2. Sắp xếp danh sách ứng viên theo Y
        raw_candidates.sort_by(|a, b| a.y.partial_cmp(&b.y).unwrap_or(std::cmp::Ordering::Equal));

        // 3. Tolerance Deduplication (< 25px) & CV Geometric Snapping
        let mut deduplicated_candidates: Vec<CandidateCut> = Vec::new();
        let tolerance = 25.0f64;
        let mut current_cluster: Vec<CandidateCut> = Vec::new();

        for cand in raw_candidates {
            if current_cluster.is_empty() {
                current_cluster.push(cand);
            } else {
                let last_y = current_cluster.last().unwrap().y;
                if (cand.y - last_y).abs() <= tolerance {
                    current_cluster.push(cand);
                } else {
                    current_cluster.sort_by(|a, b| b.confidence.partial_cmp(&a.confidence).unwrap_or(std::cmp::Ordering::Equal));
                    let best = &current_cluster[0];
                    let snapped_y = Self::snap_cut_to_geometric_gutter(best.y, files, stitched_height, 30);

                    deduplicated_candidates.push(CandidateCut {
                        y: snapped_y.round(),
                        confidence: best.confidence,
                        reason: best.reason.clone(),
                    });

                    current_cluster.clear();
                    current_cluster.push(cand);
                }
            }
        }

        if !current_cluster.is_empty() {
            current_cluster.sort_by(|a, b| b.confidence.partial_cmp(&a.confidence).unwrap_or(std::cmp::Ordering::Equal));
            let best = &current_cluster[0];
            let snapped_y = Self::snap_cut_to_geometric_gutter(best.y, files, stitched_height, 30);

            deduplicated_candidates.push(CandidateCut {
                y: snapped_y.round(),
                confidence: best.confidence,
                reason: best.reason.clone(),
            });
        }

        // 4. Content Density Profiling (Dead Space & Whisker Trimming)
        let (dead_spaces, is_dead_row) = Self::detect_dead_spaces_and_whiskers(files, stitched_height);
        log::info!(
            "[AiVisionCrop] Đã phát hiện {} khoảng trống chết / viền thừa >= 45px",
            dead_spaces.len()
        );

        // 5. Dual-Cut Boundary Resolution & Dead Space Exclusion
        let (resolved_candidates, dead_space_exclusions) = Self::apply_dual_cut_boundaries(
            deduplicated_candidates,
            &dead_spaces,
            stitched_height,
        );

        // Gộp tất cả excluded ranges từ AI và Dead Space Profile
        all_excluded_ranges.extend(dead_space_exclusions);

        let mut final_cuts: Vec<f64> = Vec::new();
        let mut final_confs: Vec<f64> = Vec::new();
        let mut final_reasons: Vec<String> = Vec::new();

        for cand in resolved_candidates {
            final_cuts.push(cand.y);
            final_confs.push(cand.confidence);
            final_reasons.push(cand.reason);
        }

        // Bổ sung các đoạn chết vào excluded_ranges với kiểm tra Content-Aware
        let min_excluded_section_px = 600usize;
        let mut points = vec![0usize];
        for &c in &final_cuts {
            points.push(c as usize);
        }
        points.push(stitched_height as usize);
        points.sort();
        points.dedup();

        let mut all_excl = all_excluded_ranges;
        for i in 0..points.len() - 1 {
            let s_y = points[i];
            let e_y = points[i + 1];
            let section_h = e_y.saturating_sub(s_y);
            if section_h == 0 {
                continue;
            }

            let total_rows = section_h;
            let active_rows = (s_y..e_y)
                .filter(|&y| y < is_dead_row.len() && !is_dead_row[y])
                .count();
            let content_ratio = active_rows as f64 / total_rows as f64;

            // 1. Khoảng quá ngắn (< 200px không đủ tỷ lệ làm video storyboard) hoặc khoảng trắng/đen chết (< 8% nội dung): BỎ!
            if section_h < 200 || content_ratio < 0.08 {
                if !all_excl.contains(&(s_y, e_y)) {
                    all_excl.push((s_y, e_y));
                }
            }
            // 2. Đoạn ngắn < 600px:
            // CHỈ BỎ nếu là khoảng đệm / viền rác / ít nội dung (content_ratio < 0.25).
            // NẾU CÓ TRANH THẬT, NHÂN VẬT, BÓNG THOẠI (content_ratio >= 0.25) -> TUYỆT ĐỐI GIỮ LẠI!
            else if section_h < min_excluded_section_px && content_ratio < 0.25 {
                if !all_excl.contains(&(s_y, e_y)) {
                    all_excl.push((s_y, e_y));
                }
            }
        }

        // 6. Gộp các vùng loại kề/gần nhau (khoảng cách <= 30px)
        let merged_excl = crate::image_workflow::ImageWorkflowService::merge_excluded_ranges(all_excl, 30);
        let kept_indices: Vec<usize> = final_cuts
            .iter()
            .enumerate()
            .filter(|(_, &cut)| {
                let cut_u = cut as usize;
                // Không lọc bỏ đường cắt nếu nó nằm sát mép (<= 5px) của vùng loại
                !merged_excl.iter().any(|&(s, e)| cut_u > (s + 5) && cut_u < e.saturating_sub(5))
            })
            .map(|(idx, _)| idx)
            .collect();

        let filtered_cuts: Vec<f64> = kept_indices.iter().map(|&idx| final_cuts[idx]).collect();
        let filtered_confs: Vec<f64> = kept_indices.iter().map(|&idx| final_confs[idx]).collect();
        let filtered_reasons: Vec<String> = kept_indices.iter().map(|&idx| final_reasons[idx].clone()).collect();

        let resp_excl: Vec<Value> = merged_excl
            .into_iter()
            .map(|(s, e)| serde_json::json!({ "start": s, "end": e }))
            .collect();

        Ok((filtered_cuts, filtered_confs, filtered_reasons, resp_excl))
    }

    /// Quét mật độ nội dung theo từng dòng (Content Density Profiling) để phát hiện khoảng trắng / đen chết và viền thừa (whiskers)
    pub fn detect_dead_spaces_and_whiskers(
        files: &[DownloadCropFile],
        stitched_height: u32,
    ) -> (Vec<(usize, usize)>, Vec<bool>) {
        if files.is_empty() || stitched_height == 0 {
            return (Vec::new(), Vec::new());
        }

        let mut is_dead_row = vec![false; stitched_height as usize];
        let mut current_y = 0usize;

        for f in files {
            let fh = f.height as usize;
            let path = PathBuf::from(&f.path);

            if let Ok(img) = image::open(&path) {
                let rgb = img.to_rgb8();
                let (w, h) = rgb.dimensions();
                let sample_step = (w / 120).max(4) as usize;

                for local_y in 0..h {
                    let global_y = current_y + local_y as usize;
                    if global_y >= stitched_height as usize {
                        break;
                    }

                    let mut white_count = 0usize;
                    let mut black_count = 0usize;
                    let mut total_samples = 0usize;

                    for x in (0..w).step_by(sample_step) {
                        let p = rgb.get_pixel(x, local_y);
                        let r = p[0];
                        let g = p[1];
                        let b = p[2];

                        if r > 235 && g > 235 && b > 235 {
                            white_count += 1;
                        } else if r < 25 && g < 25 && b < 25 {
                            black_count += 1;
                        }
                        total_samples += 1;
                    }

                    if total_samples > 0 {
                        let white_ratio = white_count as f64 / total_samples as f64;
                        let black_ratio = black_count as f64 / total_samples as f64;
                        // Hàng chỉ là khoảng trống chết nếu ĐỒNG NHẤT gần như toàn bộ là trắng (> 92%)
                        // HOẶC ĐỒNG NHẤT gần như toàn bộ là đen (> 92%).
                        // Tuyệt đối không cộng gộp trắng + đen (vì tranh vẽ bóng cây/nét đen trên nền trắng sẽ bị cắt xén!).
                        if white_ratio > 0.92 || black_ratio > 0.92 {
                            is_dead_row[global_y] = true;
                        }
                    }
                }
                current_y += h as usize;
            } else {
                current_y += fh;
            }
        }

        // Nhóm các hàng trống liên tiếp
        let mut raw_dead_zones: Vec<(usize, usize)> = Vec::new();
        let mut in_dead = false;
        let mut zone_start = 0usize;

        for (y, &dead) in is_dead_row.iter().enumerate() {
            if dead {
                if !in_dead {
                    in_dead = true;
                    zone_start = y;
                }
            } else if in_dead {
                in_dead = false;
                let zone_end = y.saturating_sub(1);
                if zone_end >= zone_start + 44 {
                    // Khoảng trống tối thiểu 45px
                    raw_dead_zones.push((zone_start, zone_end));
                }
            }
        }

        if in_dead {
            let zone_end = (stitched_height as usize).saturating_sub(1);
            if zone_end >= zone_start + 44 {
                raw_dead_zones.push((zone_start, zone_end));
            }
        }

        // Nối các khoảng trống chết gần nhau (khoảng cách <= 65px là nét vẽ thừa / whisker island / gạch ngang)
        let mut merged_dead_zones: Vec<(usize, usize)> = Vec::new();
        for dz in raw_dead_zones {
            if let Some(last) = merged_dead_zones.last_mut() {
                if dz.0 <= last.1 + 65 {
                    last.1 = dz.1.max(last.1);
                } else {
                    merged_dead_zones.push(dz);
                }
            } else {
                merged_dead_zones.push(dz);
            }
        }

        (merged_dead_zones, is_dead_row)
    }

    /// Giải quyết đường cắt kép (Dual-Cut Boundary Resolution) cho các đường cắt rơi vào khoảng trống chết
    fn apply_dual_cut_boundaries(
        candidates: Vec<CandidateCut>,
        dead_spaces: &[(usize, usize)],
        stitched_height: u32,
    ) -> (Vec<CandidateCut>, Vec<(usize, usize)>) {
        let mut resolved_cuts: Vec<CandidateCut> = Vec::new();
        let mut dead_exclusions: Vec<(usize, usize)> = Vec::new();
        let mut used_dead_zones: HashSet<usize> = HashSet::new();

        for cand in candidates {
            let mut matched_zone = None;
            for (idx, &(y0, y1)) in dead_spaces.iter().enumerate() {
                let y0_f = y0 as f64;
                let y1_f = y1 as f64;
                if cand.y >= (y0_f - 30.0) && cand.y <= (y1_f + 30.0) {
                    matched_zone = Some((idx, y0, y1));
                    break;
                }
            }

            if let Some((idx, y0, y1)) = matched_zone {
                used_dead_zones.insert(idx);
                // Tạo 2 đường cắt ôm sát mép trên và mép dưới tranh
                if y0 > 15 {
                    resolved_cuts.push(CandidateCut {
                        y: y0 as f64,
                        confidence: cand.confidence.max(0.95),
                        reason: "Cắt kết thúc khung trên (loại bỏ khoảng trắng chết)".to_string(),
                    });
                }
                if y1 < (stitched_height as usize).saturating_sub(15) {
                    resolved_cuts.push(CandidateCut {
                        y: y1 as f64,
                        confidence: cand.confidence.max(0.95),
                        reason: "Cắt bắt đầu khung dưới (loại bỏ khoảng trắng chết)".to_string(),
                    });
                }
                dead_exclusions.push((y0, y1));
            } else {
                resolved_cuts.push(cand);
            }
        }

        // Tự động xử lý các khoảng trống chết lớn (>= 80px) chưa có dao cắt
        for (idx, &(y0, y1)) in dead_spaces.iter().enumerate() {
            if !used_dead_zones.contains(&idx) && (y1.saturating_sub(y0) + 1) >= 80 {
                if y0 > 15 {
                    resolved_cuts.push(CandidateCut {
                        y: y0 as f64,
                        confidence: 0.92,
                        reason: "Cắt tự động mép trên khoảng trống chết".to_string(),
                    });
                }
                if y1 < (stitched_height as usize).saturating_sub(15) {
                    resolved_cuts.push(CandidateCut {
                        y: y1 as f64,
                        confidence: 0.92,
                        reason: "Cắt tự động mép dưới khoảng trống chết".to_string(),
                    });
                }
                dead_exclusions.push((y0, y1));
            }
        }

        // Sắp xếp và loại bỏ các đường cắt quá sát nhau (< 15px)
        resolved_cuts.sort_by(|a, b| a.y.partial_cmp(&b.y).unwrap_or(std::cmp::Ordering::Equal));
        let mut final_deduped: Vec<CandidateCut> = Vec::new();

        for c in resolved_cuts {
            if c.y <= 10.0 || c.y >= (stitched_height as f64 - 10.0) {
                continue;
            }
            if let Some(last) = final_deduped.last_mut() {
                if (c.y - last.y).abs() <= 15.0 {
                    if c.confidence > last.confidence {
                        *last = c;
                    }
                } else {
                    final_deduped.push(c);
                }
            } else {
                final_deduped.push(c);
            }
        }

        (final_deduped, dead_exclusions)
    }

    /// Quét ma trận pixel lân cận xung quanh tọa độ Y do AI gợi ý để hút (snap) vào khe lề trắng / đơn sắc chuẩn xác từng pixel
    fn snap_cut_to_geometric_gutter(candidate_y: f64, files: &[DownloadCropFile], stitched_height: u32, radius: i32) -> f64 {
        let cy = candidate_y.round() as i32;
        let r = radius.max(10);
        let min_y = (cy - r).max(10);
        let max_y = (cy + r).min(stitched_height as i32 - 10);

        if min_y >= max_y {
            return candidate_y;
        }

        let mut file_spans = Vec::new();
        let mut current_y = 0u32;
        for f in files {
            file_spans.push((current_y, current_y + f.height, PathBuf::from(&f.path)));
            current_y += f.height;
        }

        // Cache các ảnh nằm trong khoảng [min_y, max_y] — chỉ decode MỘT LẦN duy nhất
        let mut loaded_images: Vec<(u32, u32, RgbImage)> = Vec::new();
        for (s, e, path) in &file_spans {
            if (*e as i32) >= min_y && (*s as i32) <= max_y {
                if let Ok(img) = image::open(path) {
                    loaded_images.push((*s, *e, img.to_rgb8()));
                }
            }
        }

        if loaded_images.is_empty() {
            return candidate_y;
        }

        let mut best_y = candidate_y;
        let mut best_score = f64::MAX;

        for check_y in min_y..=max_y {
            let uy = check_y as u32;
            if let Some((start_y, _end_y, rgb)) = loaded_images.iter().find(|(s, e, _)| uy >= *s && uy < *e) {
                let local_y = uy - start_y;
                let (w, h) = rgb.dimensions();
                if local_y < h && w > 0 {
                    let mut sum_r = 0f64;
                    let mut sum_g = 0f64;
                    let mut sum_b = 0f64;
                    let step = (w / 100).max(1);
                    let mut count = 0f64;

                    for x in (0..w).step_by(step as usize) {
                        let px = rgb.get_pixel(x, local_y);
                        sum_r += px[0] as f64;
                        sum_g += px[1] as f64;
                        sum_b += px[2] as f64;
                        count += 1.0;
                    }

                    let avg_r = sum_r / count;
                    let avg_g = sum_g / count;
                    let avg_b = sum_b / count;

                    let mut var_sum = 0f64;
                    for x in (0..w).step_by(step as usize) {
                        let px = rgb.get_pixel(x, local_y);
                        let dr = px[0] as f64 - avg_r;
                        let dg = px[1] as f64 - avg_g;
                        let db = px[2] as f64 - avg_b;
                        var_sum += dr * dr + dg * dg + db * db;
                    }
                    let variance = var_sum / count;
                    let whiteness = (avg_r + avg_g + avg_b) / 3.0;
                    let dist_penalty = ((check_y as f64 - candidate_y).abs()) * 1.5;

                    let score = variance - (whiteness * 0.2) + dist_penalty;
                    if score < best_score {
                        best_score = score;
                        best_y = check_y as f64;
                    }
                }
            }
        }

        best_y
    }

    /// Ghép ảnh chunk + vẽ thước % + gửi request tới AI Vision với cơ chế multi-tier fallback
    async fn process_single_chunk(&self, chunk: &ChunkInfo) -> Result<AiVisionCropChunkResult> {
        let files = &chunk.files;
        if files.is_empty() {
            return Ok(AiVisionCropChunkResult {
                candidate_cuts: Vec::new(),
                cuts: Vec::new(),
                excluded_regions: Vec::new(),
                excluded_ranges: Vec::new(),
            });
        }

        let total_w = files.iter().map(|(_, w, _)| *w).max().unwrap_or(800);
        let total_h = chunk.height;
        let ruler_w = 60u32;
        let canvas_w = total_w + ruler_w;

        // Render in-memory buffer
        let mut canvas: RgbImage = ImageBuffer::from_pixel(canvas_w, total_h, Rgb([255, 255, 255]));

        let mut curr_y = 0u32;
        for (path, fw, fh) in files {
            if let Ok(img) = image::open(path) {
                let rgb = img.to_rgb8();
                let (actual_w, actual_h) = rgb.dimensions();
                let limit_w = (*fw).min(actual_w);
                let limit_h = (*fh).min(actual_h);
                for y in 0..limit_h {
                    for x in 0..limit_w {
                        let px = rgb.get_pixel(x, y);
                        let dest_x = ruler_w + x;
                        let dest_y = curr_y + y;
                        if dest_x < canvas_w && dest_y < total_h {
                            canvas.put_pixel(dest_x, dest_y, *px);
                        }
                    }
                }
            }
            curr_y += *fh;
        }

        // Vẽ thước đo màu tối ở 60px bên trái
        for y in 0..total_h {
            for x in 0..ruler_w {
                canvas.put_pixel(x, y, Rgb([35, 35, 35]));
            }
        }

        // Vẽ các vạch chia 5% và 10%
        for pct in (0..=100).step_by(5) {
            let y = ((total_h as f64) * (pct as f64) / 100.0).round() as u32;
            let is_major = pct % 10 == 0;
            let line_len = if is_major { 25u32 } else { 12u32 };
            let color = if is_major { Rgb([255, 215, 0]) } else { Rgb([180, 180, 180]) };

            for x in (ruler_w.saturating_sub(line_len))..ruler_w {
                if y < total_h {
                    canvas.put_pixel(x, y, color);
                    if is_major && y + 1 < total_h {
                        canvas.put_pixel(x, y + 1, color);
                    }
                }
            }
        }

        // Encode JPEG thành base64 trong RAM
        let mut jpeg_bytes = Vec::new();
        let mut cursor = std::io::Cursor::new(&mut jpeg_bytes);
        let dynamic_img = image::DynamicImage::ImageRgb8(canvas);
        dynamic_img.write_to(&mut cursor, image::ImageFormat::Jpeg)?;

        let b64 = base64::engine::general_purpose::STANDARD.encode(&jpeg_bytes);

        // System Prompt & User Prompt theo kiến trúc Layout Representation & Video Storyboard Splitting
        let system_prompt = "You are an expert comic/webtoon layout analyzer and video storyboard editor.\n\
Your task is to analyze long webtoon/manhua image chunks and segment them into optimal storyboard frames for video animation (Ken Burns pan/zoom, 16:9 MP4).\n\n\
FRAME SIZING CONSTRAINTS:\n\
- Target optimal frame height: 800px - 1800px (~25% to 55% of this ~3200px chunk).\n\
- Maximum continuous frame height: ~2400px.\n\
- Continuous tall action panels should be preserved or trimmed to focus on key action, NEVER sliced in two.\n\n\
STEP 1 - IDENTIFY ELEMENTS:\n\
1. Comic panels / active scene boundaries.\n\
2. Speech bubbles, dialogue balloons, narration caption boxes.\n\
3. Prominent sound effects (SFX).\n\
4. Non-comic content (translator recruitment ads, credit cards, website watermarks, sponsor banners).\n\
5. Excessive dead space (empty sky, solid black background, or blank gutters >= 10% chunk height).\n\n\
STEP 2 - WHAT TO EXCLUDE (TRIM / CẮT BỚT LẤY TRỌNG TÂM):\n\
Mark in `excluded_regions`:\n\
- All non-comic ad banners, credit cards, and translator logos.\n\
- Excessive vertical dead space: In webtoons, authors often draw 400px - 1000px of pure empty background or gradient between scenes for phone scrolling. In video, this is boring dead air. Mark the excess middle part in `excluded_regions` to trim it out, keeping only ~80px-120px margin around active art.\n\
- OVERLY TALL ACTION SCENES (TRIM TO FOCAL POINT): If a single continuous action panel (such as a vertical energy blast, falling strike, or magic beam) is drawn excessively tall (> 2000px) for phone scrolling, DO NOT split it in two across the beam! Instead, identify the key focal point (trọng tâm - e.g. the impact crater with the character, or the attacking figure) and trim the excess stretched beam/trail into `excluded_regions`, keeping the key focal action (800px - 1600px). If the entire splash art is dramatic and cannot be trimmed without losing continuity, DO NOT add a cut line; leave it intact as a single frame for vertical camera pan.\n\n\
STEP 3 - WHERE TO CUT (`candidate_cuts`):\n\
1. Primary cut lines: True panel borders, gutters, and natural scene transitions.\n\
2. Natural transitions between distinct scenes or dialogue beats:\n\
   - Dialogue pause: Between two speech bubbles/dialogue turns through neutral background.\n\
   - Neutral visual zone: Through open sky, ground, floor, wall, or speedlines where no character face/chest exists.\n\
   - Camera shift / beat change: Between action cause and character reaction.\n\
   - Full-body character: Cut below the waist or below the feet at the ground line, NEVER across face, head, or torso.\n\n\
ABSOLUTE RULES (WHAT NEVER TO CUT):\n\
- NEVER cut horizontally across an active continuous action illustration, energy beam, blast, laser, magical strike, explosion, or impact crater!\n\
- NEVER split a single continuous tall action panel in two! Slicing through an action blast creates broken, meaningless fragments.\n\
- NEVER cut horizontally through speech bubbles, text boxes, or dialogue.\n\
- NEVER cut horizontally through character faces, heads, or eyes.\n\
- NEVER cut through the focal chest/torso of an active character unless it is a natural panel frame border.\n\
- If a cut must be made near a character, choose the empty background space above their head or below their feet.\n\n\
COORDINATES:\n\
Use the visual ruler on the left:\n\
- 0% = top of this chunk.\n\
- 100% = bottom of this chunk.\n\n\
Return ONLY valid JSON matching this schema:\n\
{\n  \"panels\": [\n    { \"id\": \"panel_1\", \"top_pct\": float, \"bottom_pct\": float, \"confidence\": float }\n  ],\n  \"text_elements\": [\n    { \"id\": \"text_1\", \"top_pct\": float, \"bottom_pct\": float, \"type\": \"speech_bubble\", \"belongs_to_panel\": \"panel_1\", \"confidence\": float }\n  ],\n  \"excluded_regions\": [\n    { \"start_pct\": float, \"end_pct\": float, \"confidence\": float, \"reason\": string }\n  ],\n  \"candidate_cuts\": [\n    { \"pct\": float, \"confidence\": float, \"risk\": \"low|medium|high\", \"reason\": string }\n  ]\n}\n\n\
Do not transcribe dialogue text.\n\
Return ONLY valid JSON.";

        let user_prompt = format!(
            "Analyze this comic image chunk.\n\nCHUNK METADATA:\n- global_top_y: {}\n- chunk_height_px: {}\n- local_coordinate_system: 0% = top of this chunk, 100% = bottom of this chunk\n- this image overlaps neighboring chunks by ~400px\n\nReturn JSON only.",
            chunk.start_y, chunk.height
        );

        let mut last_err = anyhow!("Không có target AI Vision hợp lệ");

        for (target_idx, target) in self.targets.iter().enumerate() {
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

            let req_body = serde_json::json!({
                "model": model_name,
                "temperature": 0.05,
                "stream": false,
                "messages": [
                    {
                        "role": "system",
                        "content": system_prompt
                    },
                    {
                        "role": "user",
                        "content": [
                            { "type": "text", "text": &user_prompt },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": format!("data:image/jpeg;base64,{}", b64)
                                }
                            }
                        ]
                    }
                ]
            });

            let mut req_builder = self
                .client
                .post(&endpoint)
                .header("Content-Type", "application/json")
                .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
                .json(&req_body);

            // Chi gui Authorization khi co key — giu provider local chay no-key
            if !target.api_key.trim().is_empty() {
                req_builder = req_builder.header("Authorization", format!("Bearer {}", target.api_key.trim()));
            }

            match req_builder.send().await {
                Ok(resp) => {
                    let status = resp.status();
                    if status.is_success() {
                        if let Ok(res_json) = resp.json::<serde_json::Value>().await {
                            let raw_text = res_json["choices"][0]["message"]["content"]
                                .as_str()
                                .unwrap_or("")
                                .trim();
                            if let Ok(parsed) = Self::extract_json(raw_text) {
                                return Ok(parsed);
                            }
                        }
                    } else {
                        let err_body = resp.text().await.unwrap_or_default();
                        log::warn!(
                            "[AiVisionCrop] Tier {} ({}) cho model '{}' thất bại HTTP {}: {}",
                            target_idx + 1,
                            target.label,
                            model_name,
                            status,
                            err_body
                        );
                        last_err = anyhow!(
                            "Tier {} ({}) model '{}' thất bại [HTTP {}]: {}",
                            target_idx + 1,
                            target.label,
                            model_name,
                            status,
                            err_body
                        );
                    }
                }
                Err(e) => {
                    log::warn!(
                        "[AiVisionCrop] Tier {} ({}) kết nối thất bại: {}",
                        target_idx + 1,
                        target.label,
                        e
                    );
                    last_err = anyhow!(
                        "Tier {} ({}) kết nối thất bại tới {}: {}",
                        target_idx + 1,
                        target.label,
                        target.base_url,
                        e
                    );
                }
            }
        }

        Err(last_err)
    }

    fn extract_json(text: &str) -> Result<AiVisionCropChunkResult> {
        let clean_text = text
            .trim_start_matches("```json")
            .trim_start_matches("```")
            .trim_end_matches("```")
            .trim();

        if let Some(start) = clean_text.find('{') {
            if let Some(end) = clean_text.rfind('}') {
                let json_str = &clean_text[start..=end];
                if let Ok(res) = serde_json::from_str::<AiVisionCropChunkResult>(json_str) {
                    return Ok(res);
                }
            }
        }

        serde_json::from_str::<AiVisionCropChunkResult>(clean_text)
            .map_err(|e| anyhow!("Không parse được JSON từ AI Vision: {} (raw: {})", e, text))
    }
}
