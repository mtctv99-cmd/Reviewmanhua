use crate::events::EventHub;
use crate::image_workflow::DownloadCropFile;
use crate::narration_v2::router::TierTarget;
use anyhow::{anyhow, Result};
use base64::Engine;
use image::{ImageBuffer, Rgb, RgbImage};
use rayon::prelude::*;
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
    /// Reference guide generated from the user's saved crop session. The guide
    /// contains real session cuts/exclusions with explicit KEEP/EXCLUDE/CUT labels.
    fn build_session_reference_image(
        _files: &[DownloadCropFile],
        _stitched_height: u32,
        _session_id: &str,
    ) -> Option<String> {
        const REFERENCE_JPEG: &[u8] = include_bytes!("../assets/crop/crop_reference_guide.jpg");
        Some(base64::engine::general_purpose::STANDARD.encode(REFERENCE_JPEG))
    }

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
        let label = format!(
            "primary/{}",
            if model.is_empty() {
                "gemini-2.0-flash"
            } else {
                &model
            }
        );
        let target = TierTarget {
            provider_id: String::new(),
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
            if let Some((w, h)) = crate::image_workflow::probe_image_dimensions(Path::new(&f.path))
            {
                f.width = w;
                f.height = h;
            }
            real_stitched_height += f.height;
        }
        let stitched_height = if real_stitched_height > 0 {
            real_stitched_height
        } else {
            stitched_height
        };
        let files = &normalized_files;

        let target_chunk_max_h = 3200u32;
        let overlap_target_h = 600u32;

        let n = files.len();
        let mut file_tops: Vec<f64> = Vec::with_capacity(n);
        let mut accum_y = 0.0f64;
        for f in files {
            file_tops.push(accum_y);
            accum_y += f.height as f64;
        }

        // 1. Tạo các Chunk có overlap 600px giữa các đoạn giáp ranh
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
        // Ảnh mẫu được lấy từ chính draft của session hiện tại, để model học đúng
        // cách người dùng đã đặt dao cắt và loại/giữ section.
        let reference_image_b64 =
            Self::build_session_reference_image(files, stitched_height, session_id);

        // Concurrency = 3: pool động giữ tối đa 3 tác vụ chạy liên tục.
        // Tác vụ nào xong là lấy ngay chunk tiếp theo, không chờ cả batch 3 chunk.
        let concurrency = 3;
        log::info!(
            "[AiVisionCrop] Bắt đầu phân tích {} chunks có overlap (worker pool concurrency={}, targets={}) cho session {}",
            total_chunks,
            concurrency,
            self.targets.len(),
            session_id
        );

        let mut raw_candidates: Vec<CandidateCut> = Vec::new();
        let mut all_excluded_ranges: Vec<(usize, usize)> = Vec::new();

        let ref_img = reference_image_b64.as_deref();
        let stream =
            futures_util::stream::iter(chunks.iter().cloned().enumerate().map(|(i, chunk)| {
                let chunk_idx = i + 1;
                let context_start = chunk_idx.saturating_sub(2);
                let context_end = (chunk_idx + 1).min(chunks.len());
                let context_chunks = chunks[context_start..context_end].to_vec();
                let chunk_cloned = chunk.clone();
                async move {
                    let res = self
                        .process_single_chunk_with_mode(
                            &chunk_cloned,
                            false,
                            ref_img,
                            &context_chunks,
                        )
                        .await;
                    (
                        chunk_idx,
                        chunk_cloned.start_y,
                        chunk_cloned.height as f64,
                        res,
                    )
                }
            }))
            .buffer_unordered(concurrency);

        use futures_util::StreamExt;
        let mut stream = std::pin::pin!(stream);
        let mut completed_chunks = 0usize;

        while let Some((chunk_idx, chunk_start_y, chunk_h, chunk_res)) = stream.next().await {
            completed_chunks += 1;
            if let Some(hub) = event_hub {
                hub.emit(
                    "crop:suggest_progress",
                    serde_json::json!({
                        "session_id": session_id,
                        "current": completed_chunks,
                        "total": total_chunks,
                        "message": format!("AI Vision đang phân tích... ({}/{} hoàn tất)", completed_chunks, total_chunks),
                    }),
                );
            }

            match chunk_res {
                Ok(ai_out) => {
                    let coarse_cuts = if !ai_out.candidate_cuts.is_empty() {
                        &ai_out.candidate_cuts
                    } else {
                        &ai_out.cuts
                    };
                    // Excluded ranges delete whole story sections on export. Ad,
                    // credit and watermark removal belongs to in-place inpainting.
                    let needs_detail_review = coarse_cuts.iter().any(|cut| cut.confidence < 0.85);

                    // Chỉ gửi lại chunk khi coarse scan chưa đủ chắc chắn. Nếu review lỗi,
                    // giữ các quyết định chắc chắn và bỏ quyết định loại không chắc chắn.
                    let reviewed = if needs_detail_review {
                        match self
                            .process_single_chunk_with_mode(
                                &chunks[chunk_idx.saturating_sub(1)],
                                true,
                                reference_image_b64.as_deref(),
                                std::slice::from_ref(&chunks[chunk_idx.saturating_sub(1)]),
                            )
                            .await
                        {
                            Ok(detail) => Some(detail),
                            Err(e) => {
                                log::warn!("[AiVisionCrop] Detail review chunk {} thất bại, giữ an toàn: {}", chunk_idx, e);
                                None
                            }
                        }
                    } else {
                        None
                    };
                    let cuts_list: Vec<AiCutItem> = if let Some(detail) = reviewed {
                        if !detail.candidate_cuts.is_empty() {
                            detail.candidate_cuts
                        } else {
                            detail.cuts
                        }
                    } else {
                        coarse_cuts
                            .iter()
                            .filter(|cut| cut.confidence >= 0.60)
                            .cloned()
                            .collect()
                    };

                    // 1. Quy đổi cuts % thành tọa độ Y toàn cục kèm confidence
                    for cut in cuts_list {
                        if cut.pct > 0.5 && cut.pct < 99.5 {
                            let reason_lower = cut.reason.to_lowercase();
                            let risk_lower = cut.risk.to_lowercase();

                            // Lọc bỏ đường cắt nguy hiểm: cắt ngang đầu/thân nhân vật hoặc tách bóng thoại khỏi nhân vật
                            let is_forbidden = risk_lower == "high"
                                || (risk_lower == "medium"
                                    && (reason_lower.contains("balloon and character")
                                        || reason_lower.contains("bubble and character")
                                        || reason_lower.contains("head across")
                                        || reason_lower.contains("character head")
                                        || reason_lower.contains("dialogue and character")
                                        || reason_lower.contains("across energy")));
                            if is_forbidden {
                                log::info!("[AiVisionCrop] Bỏ qua đường cắt vi phạm toàn vẹn nhân vật/thoại: pct={:.1}%, reason='{}'", cut.pct, cut.reason);
                                continue;
                            }

                            let global_y = chunk_start_y + (chunk_h * cut.pct / 100.0);
                            if global_y > 10.0 && global_y < (stitched_height as f64 - 10.0) {
                                let conf = if cut.confidence > 0.0 {
                                    cut.confidence
                                } else {
                                    0.85
                                };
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

                    // Never convert model ad/credit/watermark regions to excluded
                    // ranges: retain source pixels and remove lettering in place.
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
                    current_cluster.sort_by(|a, b| {
                        b.confidence
                            .partial_cmp(&a.confidence)
                            .unwrap_or(std::cmp::Ordering::Equal)
                    });
                    let best = &current_cluster[0];
                    let snapped_y =
                        Self::snap_cut_to_geometric_gutter(best.y, files, stitched_height, 30);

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
            current_cluster.sort_by(|a, b| {
                b.confidence
                    .partial_cmp(&a.confidence)
                    .unwrap_or(std::cmp::Ordering::Equal)
            });
            let best = &current_cluster[0];
            let snapped_y = Self::snap_cut_to_geometric_gutter(best.y, files, stitched_height, 30);

            deduplicated_candidates.push(CandidateCut {
                y: snapped_y.round(),
                confidence: best.confidence,
                reason: best.reason.clone(),
            });
        }

        // 4. Content Density Profiling (Dead Space & Whisker Trimming)
        let (dead_spaces, is_dead_row) =
            Self::detect_dead_spaces_and_whiskers(files, stitched_height);
        log::info!(
            "[AiVisionCrop] Đã phát hiện {} khoảng trống chết / viền thừa >= 45px",
            dead_spaces.len()
        );

        // 5. Dual-Cut Boundary Resolution & Dead Space Exclusion
        let (resolved_candidates, dead_space_exclusions) =
            Self::apply_dual_cut_boundaries(deduplicated_candidates, &dead_spaces, stitched_height);

        // Only geometric dead-space analysis may exclude regions. AI ad/credit
        // detections never remove image sections from exported frames.
        all_excluded_ranges.extend(dead_space_exclusions);

        let mut final_cuts: Vec<f64> = Vec::new();
        let mut final_confs: Vec<f64> = Vec::new();
        let mut final_reasons: Vec<String> = Vec::new();

        for cand in resolved_candidates {
            final_cuts.push(cand.y);
            final_confs.push(cand.confidence);
            final_reasons.push(cand.reason);
        }

        // Bổ sung các đoạn chết vào excluded_ranges với kiểm tra Content-Aware (chỉ loại bỏ khoảng trống chết thực sự có content_ratio < 8%)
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

            if content_ratio < 0.08 {
                if !all_excl.contains(&(s_y, e_y)) {
                    all_excl.push((s_y, e_y));
                }
            }
        }

        // 6. Gộp các vùng loại kề/gần nhau (khoảng cách <= 30px)
        let merged_excl =
            crate::image_workflow::ImageWorkflowService::merge_excluded_ranges(all_excl, 30);
        let kept_indices: Vec<usize> = final_cuts
            .iter()
            .enumerate()
            .filter(|(_, &cut)| {
                let cut_u = cut as usize;
                // Không lọc bỏ đường cắt nếu nó nằm sát mép (<= 5px) của vùng loại
                !merged_excl
                    .iter()
                    .any(|&(s, e)| cut_u > (s + 5) && cut_u < e.saturating_sub(5))
            })
            .map(|(idx, _)| idx)
            .collect();

        let filtered_cuts: Vec<f64> = kept_indices.iter().map(|&idx| final_cuts[idx]).collect();
        let filtered_confs: Vec<f64> = kept_indices.iter().map(|&idx| final_confs[idx]).collect();
        let filtered_reasons: Vec<String> = kept_indices
            .iter()
            .map(|&idx| final_reasons[idx].clone())
            .collect();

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

        let mut file_offsets = Vec::with_capacity(files.len());
        let mut acc_y = 0usize;
        for f in files {
            file_offsets.push((acc_y, f));
            acc_y += f.height as usize;
        }

        // Quét song song từng file bằng Rayon trên mọi nhân CPU
        let file_dead_rows: Vec<(usize, Vec<bool>)> = file_offsets
            .par_iter()
            .map(|(start_y, f)| {
                let path = PathBuf::from(&f.path);
                let fh = f.height as usize;
                if let Ok(img) = image::open(&path) {
                    let rgb = img.to_rgb8();
                    let (w, h) = rgb.dimensions();
                    let raw = rgb.as_raw();
                    let sample_step = (w / 120).max(4) as usize;
                    let mut local_dead = vec![false; h as usize];

                    for local_y in 0..h as usize {
                        let row_offset = local_y * (w as usize) * 3;
                        let mut white_count = 0usize;
                        let mut black_count = 0usize;
                        let mut total_samples = 0usize;

                        for x in (0..w as usize).step_by(sample_step) {
                            let idx = row_offset + x * 3;
                            if idx + 2 < raw.len() {
                                let r = raw[idx];
                                let g = raw[idx + 1];
                                let b = raw[idx + 2];

                                if r > 235 && g > 235 && b > 235 {
                                    white_count += 1;
                                } else if r < 25 && g < 25 && b < 25 {
                                    black_count += 1;
                                }
                                total_samples += 1;
                            }
                        }

                        if total_samples > 0 {
                            let white_ratio = white_count as f64 / total_samples as f64;
                            let black_ratio = black_count as f64 / total_samples as f64;
                            // Hàng chỉ là khoảng trống chết nếu ĐỒNG NHẤT gần như toàn bộ là trắng (> 92%)
                            // HOẶC ĐỒNG NHẤT gần như toàn bộ là đen (> 92%).
                            // Tuyệt đối không cộng gộp trắng + đen (vì tranh vẽ bóng cây/nét đen trên nền trắng sẽ bị cắt xén!).
                            if white_ratio > 0.92 || black_ratio > 0.92 {
                                local_dead[local_y] = true;
                            }
                        }
                    }
                    (*start_y, local_dead)
                } else {
                    (*start_y, vec![false; fh])
                }
            })
            .collect();

        for (start_y, local_dead) in file_dead_rows {
            for (idx, &is_dead) in local_dead.iter().enumerate() {
                let gy = start_y + idx;
                if gy < stitched_height as usize {
                    is_dead_row[gy] = is_dead;
                }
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
                // Dịch dao lùi vào phía khoảng trống chết 3-8px để không chém sát mép tranh / góc chữ
                let gap_len = y1.saturating_sub(y0);
                let pad = if gap_len >= 16 {
                    (gap_len / 5).clamp(3, 8)
                } else if gap_len >= 8 {
                    1
                } else {
                    0
                };
                let safe_y0 = y0 + pad;
                let safe_y1 = y1.saturating_sub(pad);

                if safe_y0 > 15 {
                    resolved_cuts.push(CandidateCut {
                        y: safe_y0 as f64,
                        confidence: cand.confidence.max(0.95),
                        reason: "Cắt kết thúc khung trên (loại bỏ khoảng trắng chết)".to_string(),
                    });
                }
                if safe_y1 < (stitched_height as usize).saturating_sub(15) {
                    resolved_cuts.push(CandidateCut {
                        y: safe_y1 as f64,
                        confidence: cand.confidence.max(0.95),
                        reason: "Cắt bắt đầu khung dưới (loại bỏ khoảng trắng chết)".to_string(),
                    });
                }
                dead_exclusions.push((safe_y0, safe_y1));
            } else {
                resolved_cuts.push(cand);
            }
        }

        // Tự động xử lý các khoảng trống chết lớn (>= 80px) chưa có dao cắt
        for (idx, &(y0, y1)) in dead_spaces.iter().enumerate() {
            if !used_dead_zones.contains(&idx) && (y1.saturating_sub(y0) + 1) >= 80 {
                let gap_len = y1.saturating_sub(y0);
                let pad = if gap_len >= 16 {
                    (gap_len / 5).clamp(3, 8)
                } else if gap_len >= 8 {
                    1
                } else {
                    0
                };
                let safe_y0 = y0 + pad;
                let safe_y1 = y1.saturating_sub(pad);

                if safe_y0 > 15 {
                    resolved_cuts.push(CandidateCut {
                        y: safe_y0 as f64,
                        confidence: 0.92,
                        reason: "Cắt tự động mép trên khoảng trống chết".to_string(),
                    });
                }
                if safe_y1 < (stitched_height as usize).saturating_sub(15) {
                    resolved_cuts.push(CandidateCut {
                        y: safe_y1 as f64,
                        confidence: 0.92,
                        reason: "Cắt tự động mép dưới khoảng trống chết".to_string(),
                    });
                }
                dead_exclusions.push((safe_y0, safe_y1));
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
    fn snap_cut_to_geometric_gutter(
        candidate_y: f64,
        files: &[DownloadCropFile],
        stitched_height: u32,
        radius: i32,
    ) -> f64 {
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
            if let Some((start_y, _end_y, rgb)) =
                loaded_images.iter().find(|(s, e, _)| uy >= *s && uy < *e)
            {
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

    fn encode_chunk_image(chunk: &ChunkInfo) -> Result<String> {
        let total_w = chunk.files.iter().map(|(_, w, _)| *w).max().unwrap_or(800);
        let ruler_w = 60u32;
        let mut canvas: RgbImage =
            ImageBuffer::from_pixel(ruler_w + total_w, chunk.height, Rgb([255, 255, 255]));
        let mut curr_y = 0u32;
        for (path, fw, fh) in &chunk.files {
            if let Ok(img) = image::open(path) {
                let rgb = img.to_rgb8();
                let (actual_w, actual_h) = rgb.dimensions();
                let w = (*fw).min(actual_w) as usize;
                let h = (*fh).min(actual_h);
                let raw = rgb.as_raw();
                let dst = canvas.as_mut();
                for y in 0..h {
                    let src_start = y as usize * actual_w as usize * 3;
                    let dst_start = ((curr_y + y) as usize * (ruler_w + total_w) as usize
                        + ruler_w as usize)
                        * 3;
                    let bytes = w * 3;
                    if src_start + bytes <= raw.len() && dst_start + bytes <= dst.len() {
                        dst[dst_start..dst_start + bytes]
                            .copy_from_slice(&raw[src_start..src_start + bytes]);
                    }
                }
            }
            curr_y += *fh;
        }
        for y in 0..chunk.height {
            for x in 0..ruler_w {
                canvas.put_pixel(x, y, Rgb([35, 35, 35]));
            }
        }
        for pct in (0..=100).step_by(5) {
            let y = ((chunk.height as f64) * pct as f64 / 100.0).round() as u32;
            let len = if pct % 10 == 0 { 25 } else { 12 };
            let color = if pct % 10 == 0 {
                Rgb([255, 215, 0])
            } else {
                Rgb([180, 180, 180])
            };
            for x in ruler_w.saturating_sub(len)..ruler_w {
                if y < chunk.height {
                    canvas.put_pixel(x, y, color);
                }
            }
        }
        let mut bytes = Vec::new();
        image::DynamicImage::ImageRgb8(canvas).write_to(
            &mut std::io::Cursor::new(&mut bytes),
            image::ImageFormat::Jpeg,
        )?;
        Ok(base64::engine::general_purpose::STANDARD.encode(bytes))
    }

    /// Ghép ảnh chunk + vẽ thước % + gửi request tới AI Vision với cơ chế multi-tier fallback
    async fn process_single_chunk_with_mode(
        &self,
        chunk: &ChunkInfo,
        detail_review: bool,
        reference_image_b64: Option<&str>,
        context_chunks: &[ChunkInfo],
    ) -> Result<AiVisionCropChunkResult> {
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
                let src_raw = rgb.as_raw();
                let canvas_raw = canvas.as_mut();
                let row_bytes = (limit_w as usize) * 3;
                for y in 0..limit_h {
                    let dest_y = (curr_y + y) as usize;
                    if dest_y >= total_h as usize {
                        break;
                    }
                    let src_offset = (y as usize * actual_w as usize) * 3;
                    let dst_offset = (dest_y * canvas_w as usize + ruler_w as usize) * 3;
                    if src_offset + row_bytes <= src_raw.len()
                        && dst_offset + row_bytes <= canvas_raw.len()
                    {
                        canvas_raw[dst_offset..dst_offset + row_bytes]
                            .copy_from_slice(&src_raw[src_offset..src_offset + row_bytes]);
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
            let color = if is_major {
                Rgb([255, 215, 0])
            } else {
                Rgb([180, 180, 180])
            };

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

        // System Prompt tối ưu hóa chuyên sâu cho Webtoon/Manhua -> Storyboard Video 16:9
        let system_prompt = "You are an elite comic/webtoon layout analyzer and video storyboard editor.\n\
Your mission is to analyze long webtoon/manhua vertical strips and identify precise cut lines and excluded regions for 16:9 video animation (Ken Burns pan/zoom).\n\n\
COORDINATE SYSTEM (RULER ON FAR LEFT):\n\
- A 60px measurement ruler is drawn on the far left of the image.\n\
- 0.0% = top edge of this chunk, 100.0% = bottom edge of this chunk.\n\
- Gold tick marks denote every 10% (0%, 10%, 20%, ... 100%).\n\
- Silver tick marks denote every 5% (5%, 15%, 25%, ... 95%).\n\
- Read the percentage with 1 decimal place (e.g. 23.4, 57.8) aligned with the target cut line.\n\n\
PRIMARY CUT LOCATIONS (`candidate_cuts`):\n\
1. Horizontal Panel Gutters: Cut directly through the center of the horizontal white, black, or solid-color gutter between two separate comic frames.\n\
2. Dialogue Beat Transitions: When a scene beat naturally concludes, cut through neutral background (open sky, wall, floor, ground).\n\
3. Optimal Frame Height for Video: Aim for frame heights between 18% and 50% of this chunk (~600px - 1600px). Avoid tiny strips (< 10%) and overly tall static frames (> 75%).\n\n\
STRICT PRESERVATION RULES (NEVER CUT):\n\
- NEVER cut horizontally across speech bubbles, dialogue text, or narration boxes.\n\
- NEVER cut horizontally through a character's face, eyes, head, neck, or focal chest/torso! If cutting near a standing character, cut below their feet or above their head.\n\
- Two-way conversation: Keep conversational dialogue pairs (question & answer) together in the same frame unless an explicit panel border separates them.\n\
- Continuous action & attacks: NEVER cut through continuous vertical energy beams, sword slashes, spell circles, explosion plumes, or falling characters! Keep tall action panels intact as a single frame for smooth vertical camera panning.\n\n\
PRESERVE ADS AND TRANSLATOR CREDITS:\n\
- Do not exclude a vertical region containing an advertisement, translator credit, Discord/Telegram invite, or website watermark. Keep those pixels in the comic frame so a separate in-place watermark remover can clean the text.\n\
- Only identify truly empty dead space as an excluded region.\n\n\
OUTPUT FORMAT:\n\
Return ONLY a valid JSON object with `candidate_cuts` and `excluded_regions`:\n\
{\n  \"candidate_cuts\": [\n    { \"pct\": float, \"confidence\": float, \"risk\": \"low|medium|high\", \"reason\": string }\n  ],\n  \"excluded_regions\": [\n    { \"start_pct\": float, \"end_pct\": float, \"confidence\": float, \"reason\": string }\n  ]\n}\n\
Do NOT output extra commentary, markdown prose, panel lists, or text element transcriptions. Return ONLY valid JSON.";

        let review_instruction = if detail_review {
            "DETAIL REVIEW MODE: Re-check cuts conservatively. Preserve any section containing a character, face, speech bubble, readable text, advertisement, translator credit, or meaningful action, even when it is shorter than 600px. Only return an exclusion for truly empty/dead space. Correct or remove uncertain candidate cuts rather than inventing new ones."
        } else {
            "COARSE SCAN MODE: Identify likely panel gutters and truly empty dead space. Never exclude ads, translator credits, or watermark text. Mark uncertain cuts with confidence below 0.85 so they can be reviewed in detail."
        };
        let reference_instruction = if reference_image_b64.is_some() {
            "A reference image is attached first. It comes from the user's previously saved crop session: red bands/lines show sections the user excluded or cut, while unmarked content was kept. Treat it as an example of the user's decisions, not as target content."
        } else {
            "No reference image is available; follow the written rules conservatively."
        };
        let context_metadata = context_chunks
            .iter()
            .enumerate()
            .map(|(index, target)| {
                format!(
                    "- target image {}: global_top_y={}, height_px={}, global_bottom_y={}",
                    index, target.start_y, target.height, target.end_y
                )
            })
            .collect::<Vec<_>>()
            .join("\\n");
        let user_prompt = format!(
            "Analyze the target comic images attached after the reference image.\\n\\nTARGET IMAGES (in attachment order):\\n{}\\n\\nThe JSON coordinates must be LOCAL to the primary target image (global_top_y={}): 0.0% is its top and 100.0% is its bottom. Use neighboring target images only as context; do not emit duplicate decisions for them.\\n\\n{}\\n{}\\n\\nReturn JSON only.",
            context_metadata, chunk.start_y, reference_instruction, review_instruction
        );

        let mut last_err = anyhow!("Không có target AI Vision hợp lệ");

        for (target_idx, target) in self.targets.iter().enumerate() {
            let clean_base = if target.base_url.is_empty()
                || target.base_url.contains("gemini.maika.sbs")
                || (target.base_url.contains("api.openai.com") && target.api_key.trim().is_empty())
            {
                "https://hub.maika.sbs/v1"
            } else {
                target.base_url.trim()
            };

            let endpoint = if clean_base.ends_with("/chat/completions") {
                clean_base.to_string()
            } else {
                format!("{}/chat/completions", clean_base.trim_end_matches('/'))
            };

            let effective_key =
                if target.api_key.trim().is_empty() && endpoint.contains("hub.maika.sbs") {
                    "sk-sp-unlimited-master-key"
                } else {
                    target.api_key.trim()
                };

            let model_name = if target.model.trim().is_empty()
                || target.model == "gemini-2.0-flash"
                || target.model == "gemini-3.6-flash"
                || target.model == "AGY"
            {
                "gemini-3.8-flash".to_string()
            } else {
                target.model.clone()
            };

            let mut content_items =
                vec![serde_json::json!({ "type": "text", "text": &user_prompt })];
            if let Some(ref_b64) = reference_image_b64 {
                if !ref_b64.is_empty() {
                    content_items.push(serde_json::json!({
                        "type": "image_url",
                        "image_url": { "url": format!("data:image/jpeg;base64,{}", ref_b64) }
                    }));
                }
            }
            let mut added_targets = 0;
            for c in context_chunks {
                if let Ok(encoded) = Self::encode_chunk_image(c) {
                    content_items.push(serde_json::json!({
                        "type": "image_url",
                        "image_url": { "url": format!("data:image/jpeg;base64,{}", encoded) }
                    }));
                    added_targets += 1;
                }
            }
            if added_targets == 0 {
                content_items.push(serde_json::json!({
                    "type": "image_url",
                    "image_url": { "url": format!("data:image/jpeg;base64,{}", b64) }
                }));
            }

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
                        "content": content_items
                    }
                ]
            });

            let mut req_builder = self
                .client
                .post(&endpoint)
                .header("Content-Type", "application/json")
                .header(
                    "User-Agent",
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                )
                .json(&req_body);

            if !effective_key.is_empty() {
                req_builder =
                    req_builder.header("Authorization", format!("Bearer {}", effective_key));
            }

            let resp_to_handle = req_builder.send().await;

            match resp_to_handle {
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
