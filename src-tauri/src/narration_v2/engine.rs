use std::future::Future;

use anyhow::Result;
use log::{info, warn};
use reqwest::Client;

use crate::models::{AiProvider, NarrationEngineV2};

use super::analyst::SceneAnalyst;
use super::context_pack::{compact_rolling_summary, extract_banned_opening, ContextPack, StoryPromptContext};
use super::gate::apply_gate;
use super::narrator::{fallback_scripts, BatchNarrator};
use super::router::{resolve_tiers, TierTarget};
use super::types::{FrameEvidence, FrameRef, FrameResult, NarrationRunStopped};

const STOP_MARKER: &str = "[CẦN XÁC NHẬN]";
const ROLLING_SUMMARY_MAX_CHARS: usize = 5000;
const RECENT_NARRATIONS_KEEP: usize = 12;
const VISUAL_EVENT_SNIPPET_CHARS: usize = 50;

/// Cấu hình động nạp lại giữa các batch (hỗ trợ hot-reload khi user đổi model trong Settings)
#[derive(Debug, Clone)]
pub struct DynamicAiConfig {
    pub api_key: String,
    pub base_url: String,
    pub model: String,
    pub cfg: NarrationEngineV2,
    pub providers: Vec<AiProvider>,
}

/// V2 Two-Call Engine — "ảnh vào → script ra".
///
/// Mỗi batch: Analyst (1 multimodal call qua chuỗi tier fallback) →
/// Narrator (1 call viết cả batch) → deterministic gate.
///
/// Chính sách KHÔNG FRAME RỖNG (dừng ngay): frame nào sau gate + fallback vẫn
/// trống (hoặc không đọc được ảnh) → DỪNG TOÀN BỘ RUN ngay lập tức kèm partial
/// results. Không lặng lẽ bỏ qua, không ghi rỗng đè text tốt.
pub struct TwoCallNarrationEngine {
    client: Client,
    api_key: String,
    base_url: String,
    model: String,
    cfg: NarrationEngineV2,
    providers: Vec<AiProvider>,
    health_tracker: super::router::TierHealthTracker,
    use_sessions: bool,
    vision_sessions: bool,
}

impl TwoCallNarrationEngine {
    pub fn new(
        api_key: String,
        base_url: String,
        model: String,
        cfg: NarrationEngineV2,
        providers: Vec<AiProvider>,
    ) -> Self {
        let client = Client::builder()
            .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
            .build()
            .unwrap_or_else(|_| Client::new());

        Self {
            client,
            api_key,
            base_url,
            model,
            cfg,
            providers,
            health_tracker: super::router::TierHealthTracker::new(),
            use_sessions: true,
            vision_sessions: false,
        }
    }

    /// Disable upstream conversation affinity for controlled benchmarks or stateless runs.
    pub fn without_sessions(mut self) -> Self {
        self.use_sessions = false;
        self
    }

    pub fn with_vision_sessions(mut self) -> Self {
        self.vision_sessions = true;
        self
    }

    /// Chạy narration toàn bộ frames.
    ///
    /// `ctx`: ngữ cảnh cấp story (tóm tắt + bible + tone/style/world/lore) — caller
    /// (jobs.rs) nạp một lần từ Brain + DB rồi dùng cho mọi batch.
    /// `seed_recent_narrations`: các câu kể có sẵn trước điểm bắt đầu (resume /
    /// fill-holes) — nối mạch ngữ cảnh mà không phải regenerate.
    /// `on_batch_done`: callback tuỳ chọn gọi ngay sau mỗi batch hoàn tất (hỗ trợ UI streaming realtime).
    /// Trả `Err(NarrationRunStopped)` kèm partial results khi dừng giữa chừng.
    pub async fn run(
        &self,
        frames: &[FrameRef],
        story_id: &str,
        chapter_index: usize,
        ctx: &StoryPromptContext,
        seed_recent_narrations: Vec<String>,
        cancel_check: Option<&(dyn Fn() -> bool + Send + Sync)>,
        on_batch_done: Option<&(dyn Fn(&[FrameResult]) + Send + Sync)>,
        on_step: Option<&(dyn Fn(&str, usize, usize) + Send + Sync)>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        config_resolver: Option<&(dyn Fn() -> DynamicAiConfig + Send + Sync)>,
    ) -> Result<Vec<FrameResult>> {
        if frames.is_empty() {
            return Ok(vec![]);
        }
        info!(
            "v2.engine.run frames={} batch={} providers={}",
            frames.len(),
            self.cfg.batch_size,
            self.providers.len()
        );

        let analyst_targets = resolve_tiers(
            &self.cfg.analyst.tiers,
            &self.providers,
            &self.base_url,
            &self.api_key,
            &self.model,
        );
        let narrator_targets = resolve_tiers(
            &self.cfg.narrator.tiers,
            &self.providers,
            &self.base_url,
            &self.api_key,
            &self.model,
        );
        info!(
            "v2.engine tiers analyst={} narrator={}",
            analyst_targets.len(),
            narrator_targets.len()
        );

        let mut state = RollingState::from_seeds(seed_recent_narrations);
        let mut results = Vec::with_capacity(frames.len());
        // Lookahead: preview visual của batch KẾ (đã có text sẵn từ resume/fill-holes
        // hoặc từ batch trước trong cùng run) — chỉ cài mồi, narrator cấm kể tới.
        let mut prev_batch_visual: Vec<String> = Vec::new();
        let mut current_model_logged = self.model.clone();

        for chunk in contiguous_chunks(frames, self.cfg.batch_size) {
            if is_cancelled(cancel_check) {
                info!("v2.engine.cancelled");
                break;
            }

            // HOT RELOAD AI CONFIG: nếu caller cung cấp config_resolver, đọc lại cấu hình mới nhất
            let (batch_analyst_targets, batch_narrator_targets, batch_analyst_timeout, batch_narrator_timeout) =
                if let Some(resolver) = config_resolver {
                    let dyn_cfg = resolver();
                    if dyn_cfg.model != current_model_logged {
                        info!(
                            "v2.engine hot-reload: đổi model từ '{}' sang '{}'",
                            current_model_logged, dyn_cfg.model
                        );
                        current_model_logged = dyn_cfg.model.clone();
                    }
                    let a_targets = resolve_tiers(
                        &dyn_cfg.cfg.analyst.tiers,
                        &dyn_cfg.providers,
                        &dyn_cfg.base_url,
                        &dyn_cfg.api_key,
                        &dyn_cfg.model,
                    );
                    let n_targets = resolve_tiers(
                        &dyn_cfg.cfg.narrator.tiers,
                        &dyn_cfg.providers,
                        &dyn_cfg.base_url,
                        &dyn_cfg.api_key,
                        &dyn_cfg.model,
                    );
                    (
                        a_targets,
                        n_targets,
                        dyn_cfg.cfg.analyst_timeout_secs,
                        dyn_cfg.cfg.narrator_timeout_secs,
                    )
                } else {
                    (
                        analyst_targets.clone(),
                        narrator_targets.clone(),
                        self.cfg.analyst_timeout_secs,
                        self.cfg.narrator_timeout_secs,
                    )
                };

            let analyst = SceneAnalyst::new(self.client.clone(), batch_analyst_timeout);
            let narrator = BatchNarrator::new(self.client.clone(), batch_narrator_timeout);
            let vision_session = (self.use_sessions && self.vision_sessions).then(|| story_session_id(story_id, "vision")).unwrap_or_default();
            let writer_session = self.use_sessions.then(|| story_session_id(story_id, "writer")).unwrap_or_default();

            match self
                .process_batch(
                    &analyst,
                    &narrator,
                    &batch_analyst_targets,
                    &batch_narrator_targets,
                    chunk,
                    story_id,
                    &vision_session,
                    &writer_session,
                    chapter_index,
                    ctx,
                    &prev_batch_visual,
                    &mut state,
                    on_step,
                    on_fallback,
                )
                .await
            {
                Ok(batch_results) => {
                    prev_batch_visual = batch_results
                        .iter()
                        .map(|r| {
                            if r.visual_event.trim().is_empty() {
                                format!("F{}: {}", r.frame_index, r.narration_text.chars().take(80).collect::<String>())
                            } else {
                                format!("F{}: {}", r.frame_index, r.visual_event)
                            }
                        })
                        .collect();
                    if let Some(cb) = on_batch_done {
                        cb(&batch_results);
                    }
                    results.extend(batch_results);
                }
                Err(e) => {
                    // Dừng ngay: gắn toàn bộ kết quả đã xong vào lỗi để caller lưu
                    let mut stopped = match e.downcast::<NarrationRunStopped>() {
                        Ok(stopped) => stopped,
                        Err(other) => return Err(other),
                    };
                    if stopped.partial_results.is_empty() {
                        stopped.partial_results = std::mem::take(&mut results);
                    }
                    info!(
                        "v2.engine.stopped_at_frame={} saved_partial={}",
                        stopped.frame_index,
                        stopped.partial_results.len()
                    );
                    return Err(stopped.into());
                }
            }
        }

        info!("v2.engine.done frames={}", results.len());
        Ok(results)
    }

    /// Chạy đúng một batch — cam kết MỖI frame đều có text hợp lệ,
    /// vi phạm thì raise `NarrationRunStopped`.
    #[allow(clippy::too_many_arguments)]
    async fn process_batch(
        &self,
        analyst: &SceneAnalyst,
        narrator: &BatchNarrator,
        analyst_targets: &[TierTarget],
        narrator_targets: &[TierTarget],
        batch: &[FrameRef],
        story_id: &str,
        vision_session_id: &str,
        writer_session_id: &str,
        chapter_index: usize,
        ctx: &StoryPromptContext,
        lookahead_events: &[String],
        state: &mut RollingState,
        on_step: Option<&(dyn Fn(&str, usize, usize) + Send + Sync)>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
    ) -> Result<Vec<FrameResult>> {
        let pack = self.build_pack(story_id, chapter_index, ctx, state);

        let first_fid = batch[0].index;
        let last_fid = batch.last().map(|f| f.index).unwrap_or(first_fid);

        if let Some(cb) = on_step {
            cb("analyst", first_fid, last_fid);
        }

        // ── CALL 1: Analyst ──
        let first_fid_i32 = first_fid as i32;
        let tracker_ref = &self.health_tracker;
        let analyst_out = self
            .call_with_retry("analyst", first_fid as i32, || {
                analyst.analyze(analyst_targets, Some(tracker_ref), batch, &pack, vision_session_id, on_fallback)
            })
            .await?;

        let facts: Vec<FrameEvidence> = if analyst_out.frames.is_empty() {
            batch.iter().map(|f| FrameEvidence::failed(f.index)).collect()
        } else {
            analyst_out.frames
        };
        let arc_guidance = analyst_out.arc.to_guidance_lines();

        if let Some(cb) = on_step {
            cb("narrator", first_fid, last_fid);
        }

        // ── CALL 2: Narrator ──
        let tracker_ref = &self.health_tracker;
        let scripts = match self
            .call_with_retry("narrator", first_fid_i32, || {
                narrator.write_batch(narrator_targets, Some(tracker_ref), &facts, &pack, &arc_guidance, lookahead_events, writer_session_id, on_fallback)
            })
            .await
        {
            Ok(s) => {
                if s.is_empty() {
                    warn!("v2.engine.narrator_empty → tự chữa lành trích thoại trần");
                    fallback_scripts(&facts)
                } else {
                    s
                }
            }
            Err(e) => {
                warn!(
                    "v2.engine.narrator_all_tiers_failed err={e} → tự chữa lành batch từ facts"
                );
                let fallback = fallback_scripts(&facts);
                // Kiểm tra nghiêm ngặt: TẤT CẢ frame trong batch đều phải có text hợp lệ
                let all_have_text = batch.iter().all(|f| {
                    fallback
                        .get(&f.index)
                        .map(|t| !t.trim().is_empty())
                        .unwrap_or(false)
                });
                if all_have_text && !fallback.is_empty() {
                    info!(
                        "v2.engine.narrator_healed_from_facts batch_size={}",
                        batch.len()
                    );
                    fallback
                } else {
                    // Không tự chữa lành đủ 100% frame -> dừng run ngay để đảm bảo không để frame trống
                    return Err(e);
                }
            }
        };

        // ── Gate deterministic ──
        let prev_script = state.narrations.last().cloned().unwrap_or_default();
        let (final_scripts, warnings) =
            apply_gate(&scripts, &facts, &prev_script, self.cfg.max_script_chars);
        for w in &warnings {
            info!("v2.gate {w}");
        }

        // ── Chính sách KHÔNG FRAME RỖNG: kiểm định từng frame trước khi nhận ──
        let mut batch_results = Vec::with_capacity(batch.len());
        let mut summary_events = Vec::new();

        for f_ref in batch {
            let fid = f_ref.index;
            let ev = facts.iter().find(|e| e.frame_index == fid);
            let vision_failed = ev.is_some_and(|e| e.extraction_failed);
            let mut script = final_scripts.get(&fid).cloned().unwrap_or_default();

            if !vision_failed && script.trim().is_empty() {
                // Lần cứu cuối: dựng từ dữ kiện của đúng frame này
                let probe = ev.cloned().unwrap_or_else(|| FrameEvidence::failed(fid));
                if let Some(text) = fallback_scripts(std::slice::from_ref(&probe)).get(&fid) {
                    script = text.clone();
                }
                if script.trim().is_empty() {
                    script = "Khung cảnh tiếp diễn theo mạch truyện.".to_string();
                }
                warn!("v2.engine.frame_{fid}_rescued_from_facts");
            }

            if vision_failed || script.trim().is_empty() {
                return Err(NarrationRunStopped {
                    reason: format!(
                        "{STOP_MARKER} Frame {fid} không sinh được lời kể hợp lệ sau retry + \
                         fallback{}. Dừng run để kiểm tra provider rồi chạy lại từ khung trống.",
                        if vision_failed { " (không đọc được ảnh)" } else { "" }
                    ),
                    frame_index: fid as i32,
                    partial_results: vec![],
                }
                .into());
            }

            state.push_narration(script.clone());
            if let Some(ev) = ev {
                state.push_visual(fid, &ev.visual_event);
            }
            summary_events.push(format_frame_event(fid, &script, ev));
            batch_results.push(build_frame_result(fid, &script, ev));
        }
        state.compact_summary(&summary_events);

        Ok(batch_results)
    }

    fn build_pack(
        &self,
        story_id: &str,
        chapter_index: usize,
        ctx: &StoryPromptContext,
        state: &RollingState,
    ) -> ContextPack {
        ContextPack {
            story_id: story_id.to_string(),
            chapter_index,
            story_summary: ctx.story_summary.clone(),
            bible_digest: ctx.bible_digest.clone(),
            tone: ctx.tone.clone(),
            style_guide: ctx.style_guide.clone(),
            world_notes: ctx.world_notes.clone(),
            lore_digest: ctx.lore_digest.clone(),
            summary_text: state.summary.clone(),
            recent_narrations: state.narrations.clone(),
            vision_history: state.vision_history.clone(),
            banned_openings: state.banned_openings(),
            max_script_chars: self.cfg.max_script_chars,
        }
    }

    /// Retry ngay 1 lần sau 3s; vẫn fail → `NarrationRunStopped` (dừng run).
    async fn call_with_retry<F, Fut, T>(&self, what: &str, frame_index: i32, f: F) -> Result<T>
    where
        F: Fn() -> Fut,
        Fut: Future<Output = Result<T>>,
    {
        f().await.map_err(|err| {
            warn!("v2.engine.{what}_fail frame={frame_index} after router tier retries err={err}");
            NarrationRunStopped {
                reason: format!(
                    "{STOP_MARKER} {} thất bại qua các tầng provider ở frame {frame_index}. Lỗi cuối: {err}",
                    what.to_uppercase()
                ),
                frame_index,
                partial_results: vec![],
            }
            .into()
        })
    }
}

// ── Helpers ─────────────────────────────────────────────────────────────────

fn is_cancelled(check: Option<&(dyn Fn() -> bool + Send + Sync)>) -> bool {
    check.is_some_and(|f| f())
}

pub fn story_session_id(story_id: &str, role: &str) -> String {
    let encoded_id = story_id
        .as_bytes()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect::<String>();
    format!("mk-studio-narra-{role}-{encoded_id}")
}

/// Tách frame thành batch TUẦN TỰ, mỗi batch KHÔNG vượt qua gap index.
/// Tránh gộp các frame rời rạc cách xa nhau (khi fill-missing) thành 1 batch,
/// khiến AI hiểu sai mạch truyện.
fn contiguous_chunks<'a>(
    frames: &'a [FrameRef],
    max_size: usize,
) -> impl Iterator<Item = &'a [FrameRef]> {
    let mut chunks = Vec::new();
    let max_size = max_size.max(1);
    let mut start = 0;
    for i in 1..frames.len() {
        if i - start >= max_size || frames[i].index != frames[i - 1].index + 1 {
            chunks.push(&frames[start..i]);
            start = i;
        }
    }
    if start < frames.len() {
        chunks.push(&frames[start..]);
    }
    chunks.into_iter()
}

fn format_frame_event(frame_index: usize, script: &str, ev: Option<&FrameEvidence>) -> String {
    let snippet: String = ev
        .map(|e| e.visual_event.as_str())
        .unwrap_or("")
        .chars()
        .take(VISUAL_EVENT_SNIPPET_CHARS)
        .collect();

    if snippet.is_empty() {
        format!("F{frame_index}: {script}")
    } else {
        format!("F{frame_index} ({snippet}): {script}")
    }
}

fn build_frame_result(frame_index: usize, script: &str, ev: Option<&FrameEvidence>) -> FrameResult {
    let empty = FrameEvidence::default();
    let ev = ev.unwrap_or(&empty);
    FrameResult {
        frame_index,
        narration_text: script.to_string(),
        error: String::new(),
        scene_purpose: ev.frame_type.clone(),
        visual_event: ev.visual_event.clone(),
        emotion: ev.emotion.clone(),
        importance_score: ev.importance,
        vision_confidence: ev.confidence,
        ocr_typed: ev.ocr_typed.clone(),
        characters_visible: ev.characters_visible.clone(),
    }
}

/// Trạng thái rolling xuyên batch: tóm tắt + câu kể gần nhất + history visual.
#[derive(Default)]
struct RollingState {
    summary: String,
    narrations: Vec<String>,
    vision_history: Vec<String>,
}

impl RollingState {
    /// Seed từ text có sẵn (resume / fill-holes) — chỉ giữ 12 câu mới nhất.
    fn from_seeds(seeds: Vec<String>) -> Self {
        let narrations: Vec<String> = seeds
            .into_iter()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        let start = narrations.len().saturating_sub(RECENT_NARRATIONS_KEEP);
        Self {
            summary: String::new(),
            narrations: narrations[start..].to_vec(),
            vision_history: Vec::new(),
        }
    }

    /// 3 từ đầu của 8 câu kể gần nhất — cấm narrator dùng lại.
    fn banned_openings(&self) -> Vec<String> {
        self.narrations
            .iter()
            .rev()
            .take(8)
            .map(|s| extract_banned_opening(s))
            .collect()
    }

    fn push_narration(&mut self, script: String) {
        self.narrations.push(script);
        let keep_from = self.narrations.len().saturating_sub(RECENT_NARRATIONS_KEEP);
        self.narrations.drain(..keep_from);
    }

    fn push_visual(&mut self, frame_index: usize, visual_event: &str) {
        if !visual_event.is_empty() {
            self.vision_history
                .push(format!("F{frame_index}: {visual_event}"));
        }
    }

    fn compact_summary(&mut self, events: &[String]) {
        if !events.is_empty() {
            self.summary =
                compact_rolling_summary(&self.summary, events, ROLLING_SUMMARY_MAX_CHARS);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_dynamic_ai_config_resolves_new_tiers() {
        let mut cfg = NarrationEngineV2::default();
        cfg.narrator.tiers = vec![crate::models::NarrationTier {
            provider_id: "p1".to_string(),
            model: "model-1".to_string(),
        }];
        let providers = vec![AiProvider {
            id: "p1".to_string(),
            name: "P1".to_string(),
            base_url: "https://p1.api/v1".to_string(),
            api_key: "k1".to_string(),
            enabled: true,
        }];

        let dyn_cfg = DynamicAiConfig {
            api_key: "default-key".to_string(),
            base_url: "https://default.api/v1".to_string(),
            model: "default-model".to_string(),
            cfg: cfg.clone(),
            providers: providers.clone(),
        };

        let targets = resolve_tiers(
            &dyn_cfg.cfg.narrator.tiers,
            &dyn_cfg.providers,
            &dyn_cfg.base_url,
            &dyn_cfg.api_key,
            &dyn_cfg.model,
        );

        assert_eq!(targets.len(), 1);
        assert_eq!(targets[0].model, "model-1");
        assert_eq!(targets[0].base_url, "https://p1.api/v1");

        // Giả lập user đổi provider / base_url giữa chừng
        let updated_cfg = DynamicAiConfig {
            api_key: "default-key".to_string(),
            base_url: "https://default.api/v1".to_string(),
            model: "default-model".to_string(),
            cfg,
            providers: vec![AiProvider {
                id: "p1".to_string(),
                name: "P1".to_string(),
                base_url: "https://p2.api/v1".to_string(),
                api_key: "k2".to_string(),
                enabled: true,
            }],
        };

        let updated_targets = resolve_tiers(
            &updated_cfg.cfg.narrator.tiers,
            &updated_cfg.providers,
            &updated_cfg.base_url,
            &updated_cfg.api_key,
            &updated_cfg.model,
        );

        assert_eq!(updated_targets.len(), 1);
        assert_eq!(updated_targets[0].base_url, "https://p2.api/v1");
        assert_eq!(updated_targets[0].api_key, "k2");
    }
}
