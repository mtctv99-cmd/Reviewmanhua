use futures_util::{stream, StreamExt};
use std::collections::{BTreeMap, HashMap};
use std::future::Future;

use anyhow::Result;
use log::{info, warn};
use reqwest::Client;

use crate::models::{AiProvider, NarrationEngineV2};

use super::analyst::SceneAnalyst;
use super::beats_context;
use super::beats_pipeline::{self, LlmClient, LlmFuture, LlmRole};
use super::beats_writer;
use super::context_pack::{
    compact_rolling_summary, extract_banned_opening, ContextPack, StoryPromptContext,
};
use super::gate::apply_gate;
use super::narrator::BatchNarrator;
use super::router::{resolve_tiers, TierTarget};
use super::types::{AnalystOutput, FrameEvidence, FrameRef, FrameResult, NarrationRunStopped};

const STOP_MARKER: &str = "[CẦN XÁC NHẬN]";
const ROLLING_SUMMARY_MAX_CHARS: usize = 5000;
const RECENT_NARRATIONS_KEEP: usize = 20;
const VISUAL_EVENT_SNIPPET_CHARS: usize = 50;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WriterMode {
    Legacy,
    Beats,
    Shadow,
}

impl WriterMode {
    pub fn parse(value: &str) -> Self {
        match value.trim().to_ascii_lowercase().as_str() {
            "beats" => Self::Beats,
            "shadow" => Self::Shadow,
            _ => Self::Legacy,
        }
    }
}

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
    /// Speaker Lock: xác thực người nói tất định giữa Vision và Writer.
    /// false = hành vi cũ (đối chứng A/B); true = bật tầng speaker_lock.
    speaker_lock: bool,
    /// Experimental benchmark mode: consume Analyst tts_script, skip Writer call.
    combined_call: bool,
    speaker_ledger: std::sync::Mutex<super::speaker_lock::CastLedger>,
    /// QC 10 frame/lần. Hiện luôn false: chưa có setter bật và production chưa nối cờ,
    /// nên toàn bộ nhánh QC trong flush_group là code chờ, không chạy.
    qc_enabled: bool,
    client: Client,
    api_key: String,
    base_url: String,
    model: String,
    cfg: NarrationEngineV2,
    providers: Vec<AiProvider>,
    health_tracker: super::router::TierHealthTracker,
    use_sessions: bool,
    vision_sessions: bool,
    source_narrations: Vec<(usize, String)>,
    source_images: Vec<String>,
    source_evidence: Vec<FrameResult>,
    source_identity: BTreeMap<usize,(String,String,usize)>,
    /// Thời lượng từng frame (giây) để suy ngân sách ký tự; rỗng = chưa có.
    frame_durations: HashMap<usize, f32>,
    /// Frame đầu của run — mốc cố định để lọc spoiler và hash khối tĩnh.
    run_start_frame: std::sync::OnceLock<usize>,
    event_hub: Option<crate::events::SharedEventHub>,
    story_store: Option<(std::sync::Arc<crate::story_db::StoryDb>, String, String)>,
    correlation_id: String,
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

        let vision_sessions = false;
        Self {
            speaker_lock: false,
            combined_call: false,
            speaker_ledger: std::sync::Mutex::new(super::speaker_lock::CastLedger::new()),
            qc_enabled: false,
            client,
            api_key,
            base_url,
            model,
            cfg,
            providers,
            health_tracker: super::router::TierHealthTracker::new(),
            use_sessions: true,
            vision_sessions,
            story_store: None,
            source_narrations: Vec::new(),
            source_images: Vec::new(),
            source_evidence: Vec::new(),
            source_identity: BTreeMap::new(),
            frame_durations: HashMap::new(),
            run_start_frame: std::sync::OnceLock::new(),
            event_hub: None,
            correlation_id: uuid::Uuid::new_v4().simple().to_string(),
        }
    }

    pub fn writer_mode(&self) -> WriterMode {
        WriterMode::parse(&self.cfg.writer_mode)
    }

    pub fn with_correlation_id(mut self, id: impl Into<String>) -> Self {
        self.correlation_id = id.into();
        self
    }

    pub fn with_story_store(mut self, db: Option<std::sync::Arc<crate::story_db::StoryDb>>, story_id: Option<&str>, project_id: &str) -> Self {
        if let (Some(db), Some(story_id)) = (db, story_id) {
            self.health_tracker = self.health_tracker.with_story_sessions(db.clone(), story_id.to_string(), self.providers.clone());
            self.story_store = Some((db, story_id.to_string(), project_id.to_string()));
            self.vision_sessions = true;
        }
        self
    }

    pub fn with_source_narrations(mut self, narrations: Vec<(usize, String)>) -> Self {
        self.source_narrations = narrations;
        self
    }

    pub fn with_source_images(mut self, images: Vec<String>) -> Self { self.source_images = images; self }
    pub fn with_source_evidence(mut self,evidence:Vec<FrameResult>)->Self {self.source_evidence=evidence;self}
    pub fn with_source_identity(mut self, identity:BTreeMap<usize,(String,String,usize)>)->Self {self.source_identity=identity;self}
    pub fn with_frame_durations(mut self, durations: HashMap<usize, f32>) -> Self {
        self.frame_durations = durations;
        self
    }
    pub fn with_event_hub(mut self, hub:crate::events::SharedEventHub)->Self {self.event_hub=Some(hub);self}

    /// Disable upstream conversation affinity for controlled benchmarks or stateless runs.
    pub fn without_sessions(mut self) -> Self {
        self.use_sessions = false;
        self
    }

    /// Bật Speaker Lock (cast ledger + xác thực người nói + repair tất định).
    pub fn with_speaker_lock(mut self) -> Self {
        self.speaker_lock = true;
        self
    }

    /// Use Analyst's combined Vision+narration output; benchmark-only switch.
    pub fn with_combined_call(mut self) -> Self {
        self.combined_call = true;
        self
    }

    pub fn with_vision_sessions(mut self) -> Self {
        self.vision_sessions = true;
        self
    }

    /// Tắt QC 10 frame/lần (dùng cho test mock hoặc khi cần chạy đối chứng).
    pub fn without_qc(mut self) -> Self {
        self.qc_enabled = false;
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
        on_batch_done: Option<&(dyn Fn(&[FrameResult], bool) -> Result<()> + Send + Sync)>,
        on_step: Option<&(dyn Fn(&str, usize, usize) + Send + Sync)>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        config_resolver: Option<&(dyn Fn() -> DynamicAiConfig + Send + Sync)>,
    ) -> Result<Vec<FrameResult>> {
        if frames.is_empty() {
            return Ok(vec![]);
        }
        if self.speaker_lock && !ctx.cast.is_empty() {
            let mut ledger = self.speaker_ledger.lock().unwrap_or_else(|e| e.into_inner());
            ledger.seed_cast(&ctx.cast);
            info!("v2.speaker_lock seeded bible_cast={} correlation_id={}", ctx.cast.len(), self.correlation_id);
        }
        info!(
            "v2.engine.run correlation_id={} frames={} batch={} providers={}",
            self.correlation_id,
            frames.len(),
            self.cfg.batch_size,
            self.providers.len()
        );

        // Two projects of the same story must not mutate the same upstream sessions concurrently.
        let _story_run_guard = if let Some((db, sid, _)) = &self.story_store {
            let lock = db.narration_lock(sid);
            let acquire = lock.lock_owned();
            tokio::pin!(acquire);
            loop {
                tokio::select! {
                    guard = &mut acquire => break Some(guard),
                    _ = tokio::time::sleep(std::time::Duration::from_millis(250)) => {
                        if is_cancelled(cancel_check) { return Ok(vec![]); }
                    }
                }
            }
        } else { None };
        let _process_guard = if let Some((db,sid,_)) = &self.story_store { db.try_process_lock(sid)? } else { None };
        let mut seed_recent_narrations = seed_recent_narrations;
        if let Some(first) = frames.first() {
            let _ = self.run_start_frame.set(first.index);
        }
        let mut saved_summary = String::new();
        let mut run_fingerprint = String::new();
        if let Some((db, sid, pid)) = &self.story_store {
            db.ensure_project_lineage(sid, pid)?;
            db.recover_story_batches(sid, pid, &self.source_narrations)?;
            let images = if self.source_images.is_empty() { frames.iter().map(|f| f.image_path.clone()).collect() } else { self.source_images.clone() };
            // Chỉ băm định danh NGUỒN bất biến (path + prompt). Không đọc file ảnh:
            let t_fp = std::time::Instant::now();
            run_fingerprint = source_fingerprint(images.iter().map(String::as_str));
            info!(
                "v2.engine.fingerprint correlation_id={} images={} elapsed_ms={}",
                self.correlation_id,
                images.len(),
                t_fp.elapsed().as_millis()
            );
            db.prepare_narration_run(sid,pid,frames[0].index,&run_fingerprint)?;
            db.prepare_story_memory(sid,pid,frames[0].index,&run_fingerprint)?;
            db.import_prior_evidence(sid,pid,frames[0].index,&run_fingerprint,&self.source_evidence,&self.source_narrations)?;
            let profile = db.get_story_profile(sid)?;
            let own = profile.project_contexts.iter().find(|p| p.project_id == *pid);
            // Project đã commit batch nào kết thúc trước frame bắt đầu chưa? Nếu có thì
            // ngữ cảnh của chính project là nguồn đúng, không được mượn chương trước.
            let no_own_batches = match own {
                Some(p) if p.last_frame < 0 => !db.has_committed_batch_before(sid, pid, frames[0].index)?,
                _ => false,
            };
            let saved = resume_source(&profile.project_contexts, pid, frames[0].index, no_own_batches);
            if let Some(saved) = saved {
                saved_summary = saved.summary.clone();
                if seed_recent_narrations.is_empty() { seed_recent_narrations = saved.recent_narrations.clone(); }
            }
        }
        // Vision reads immutable story context. Only the ordered writer updates rolling history.
        let mut vision_state = RollingState::from_seeds(seed_recent_narrations.clone());
        for evidence in self.source_evidence.iter().filter(|e| e.frame_index < frames[0].index) {
            vision_state.push_visual(evidence.frame_index, &evidence.visual_event);
        }
        vision_state.summary = saved_summary.clone();
        let shared_vision_state = std::sync::Arc::new(std::sync::Mutex::new(vision_state.clone()));
        let frame_images: HashMap<usize, String> = frames
            .iter()
            .map(|f| (f.index, f.image_path.clone()))
            .collect();
        let mut chunks:Vec<Vec<FrameRef>>=Vec::new();
        for frame in frames {
            let batch_limit = if self.writer_mode() == WriterMode::Beats {
                self.cfg.beats_batch_size.max(1).min(self.cfg.batch_size.max(1))
            } else {
                self.cfg.batch_size.max(1)
            };
            let new_chunk=chunks.last().is_none_or(|c|c.len()>=batch_limit || c.last().unwrap().index+1!=frame.index || self.source_identity.get(&c.last().unwrap().index).map(|i|&i.0)!=self.source_identity.get(&frame.index).map(|i|&i.0));
            if new_chunk {chunks.push(Vec::new());}chunks.last_mut().unwrap().push(frame.clone());
        }
        let (tx, mut rx) = tokio::sync::mpsc::channel(5);
        // ---- Xóa logo/text quảng cáo theo dấu Vision, chạy song song với narrator ----
        // Vision đánh dấu dòng "irrelevant" (watermark/credit/quảng cáo); RapidOCR snap tọa độ;
        // LaMa xóa. Nếu OCR không bắt được vùng → fallback 1 call AI hiếm (giới hạn 20/run).
        let (mark_tx, mut mark_rx) =
            tokio::sync::mpsc::channel::<Vec<(String, Vec<crate::watermark_service::MarkedAdLine>)>>(8);
        let clean_ai_cfg: Option<(String, String, String)> = {
            let cfg = self.current_config(config_resolver);
            resolve_tiers(
                &cfg.cfg.analyst.tiers,
                &cfg.providers,
                &cfg.base_url,
                &cfg.api_key,
                &cfg.model,
            )
            .into_iter()
            .next()
            .map(|t| (t.base_url, t.api_key, t.model))
        };
        let clean_client = self.client.clone();
        let clean_hub = self.event_hub.clone();
        let cleaner = tokio::spawn(async move {
            let service = crate::watermark_service::WatermarkService::new();
            let mut cleaned_total = 0usize;
            let mut fallbacks_used = 0usize;
            while let Some(batch_items) = mark_rx.recv().await {
                let mut items: Vec<(std::path::PathBuf, Vec<crate::watermark_service::MarkedAdLine>)> =
                    Vec::with_capacity(batch_items.len());
                for (path, marks) in batch_items {
                    items.push((std::path::PathBuf::from(path), marks));
                }
                let Ok(outcomes) = service.clean_marked_frames(items).await else {
                    continue;
                };
                for (path, outcome) in outcomes {
                    cleaned_total += outcome.cleaned_boxes;
                    if outcome.unresolved.is_empty() {
                        continue;
                    }
                    if fallbacks_used >= 20 {
                        continue;
                    }
                    let Some((base, key, model)) = &clean_ai_cfg else {
                        continue;
                    };
                    if let Some(regions) = locate_ad_regions_with_ai(
                        &clean_client, base, key, model, &path,
                    )
                    .await
                    {
                        fallbacks_used += 1;
                        cleaned_total += service.clean_regions(path, regions).await;
                    }
                }
                if let Some(hub) = &clean_hub {
                    hub.emit(
                        "narration:frames_cleaned",
                        serde_json::json!({
                            "cleaned_boxes": cleaned_total,
                            "ai_fallbacks": fallbacks_used,
                        }),
                    );
                }
            }
            (cleaned_total, fallbacks_used)
        });
        // Bound completed + in-flight lookahead, including an unusually slow first batch.
        let window = std::sync::Arc::new(tokio::sync::Semaphore::new(10));
        let producer = async {
            let mark_tx = mark_tx.clone();
            let mut analyses = stream::iter(chunks.clone().into_iter().enumerate())
                .map(|(index, batch)| {
                    let window = window.clone();
                    let shared_vision_state = shared_vision_state.clone();
                    let mark_tx = mark_tx.clone();
                    async move {
                        let permit = window.acquire_owned().await.unwrap();
                        let cfg = self.current_config(config_resolver);
                        let targets = resolve_tiers(
                            &cfg.cfg.analyst.tiers,
                            &cfg.providers,
                            &cfg.base_url,
                            &cfg.api_key,
                            &cfg.model,
                        );
                        let tracker = self.health_tracker.clone().with_current_providers(cfg.providers.clone()).with_role("vision");
                        let analyst =
                            SceneAnalyst::new(self.client.clone(), cfg.cfg.analyst_timeout_secs);
                        if let Some(cb) = on_step {
                            cb("single", batch[0].index, batch.last().unwrap().index);
                        }
                        let mut current_vision_state = shared_vision_state.lock().unwrap().clone();
                        current_vision_state.vision_history.retain(|line| line.split(':').next().and_then(|id| id.strip_prefix('F')).and_then(|id| id.parse::<usize>().ok()).is_some_and(|id| id < batch[0].index));
                        let source_recent: Vec<_> = self.source_narrations.iter().filter(|(i,_)| *i < batch[0].index).map(|(_,text)| text.clone()).collect();
                        if self.source_narrations.iter().any(|(i,_)| *i + 1 == batch[0].index) {
                            let summary = current_vision_state.summary.clone();
                            let history = current_vision_state.vision_history.clone();
                            let brief = current_vision_state.previous_scene_brief.clone();
                            let cast = current_vision_state.previous_scene_cast.clone();
                            let location = current_vision_state.last_location.clone();
                            let emotion = current_vision_state.last_emotion.clone();
                            current_vision_state = RollingState::from_seeds(source_recent);
                            current_vision_state.summary = summary;
                            current_vision_state.vision_history = history;
                            current_vision_state.previous_scene_brief = brief;
                            current_vision_state.previous_scene_cast = cast;
                            current_vision_state.last_location = location;
                            current_vision_state.last_emotion = emotion;
                        }
                        let current_pack = self.live_pack(story_id,chapter_index,ctx,&current_vision_state,batch[0].index,&vision_topic(&current_vision_state),&current_vision_state.pending_memory);
                        let combined_recent_context = self.combined_call.then(|| {
                            current_vision_state.narrations.iter().rev().take(10).rev()
                                .filter(|s| !s.trim().is_empty())
                                .map(|s| format!("\"{s}\""))
                                .collect::<Vec<_>>()
                                .join("\n")
                        });
                        let started = std::time::Instant::now();
                        // One ordered Vision conversation per story/provider/model.
                        let session = if self.use_sessions && self.vision_sessions {
                            story_session_id(story_id, "vision")
                        } else {
                            String::new()
                        };
                        let mut output = self
                            .call_with_retry("analyst", batch[0].index as i32, || {
                                async {
                                let pack=current_pack.as_ref().map_err(|e|anyhow::anyhow!(e.to_string()))?;
                                analyst.analyze_with_recent_context(
                                    &targets,
                                    Some(&tracker),
                                    &batch,
                                    pack,
                                    &session,
                                    on_fallback,
                                    Some(&self.correlation_id),
                                    combined_recent_context.as_deref(),
                                )
                                .await
                                }
                            })
                            .await;
                        // Batch nhiều ảnh bị provider cắt (504/timeout) trong khi từng ảnh
                        // vẫn đọc được: hạ xuống 1 ảnh/lần thay vì bỏ cả run. Frame nào
                        // vẫn lỗi thì giữ nguyên lỗi gốc (dừng run, không bịa dữ kiện).
                        if output.is_err() && batch.len() > 1 && !is_cancelled(cancel_check) {
                            warn!(
                                "v2.analyst.split_retry correlation_id={} frames={}-{} size={}",
                                self.correlation_id, batch[0].index, batch.last().unwrap().index, batch.len()
                            );
                            if let Ok(pack) = current_pack.as_ref() {
                                let mut merged = AnalystOutput::default();
                                let mut complete = true;
                                for frame in &batch {
                                    match analyst
                                        .analyze(
                                            &targets,
                                            None,
                                            std::slice::from_ref(frame),
                                            pack,
                                            &session,
                                            on_fallback,
                                            Some(&self.correlation_id),
                                        )
                                        .await
                                    {
                                        Ok(out) => {
                                            merged.frames.extend(out.frames);
                                            merged.memory_proposals.extend(out.memory_proposals);
                                            merged.scripts.extend(out.scripts);
                                            if !out.scene_brief.is_empty() {
                                                if !merged.scene_brief.is_empty() { merged.scene_brief.push(' '); }
                                                merged.scene_brief.push_str(&out.scene_brief);
                                            }
                                            merged.scene_cast.extend(out.scene_cast);
                                            // Giữ arc của lần đọc được đầu tiên; nếu thiếu,
                                            // Writer fallback mất guidance.
                                            if merged.arc.scene_goal.is_empty() { merged.arc.scene_goal = out.arc.scene_goal; }
                                            if merged.arc.narrative_hook.is_empty() { merged.arc.narrative_hook = out.arc.narrative_hook; }
                                            if merged.arc.climax_target.is_empty() { merged.arc.climax_target = out.arc.climax_target; }
                                            merged.arc.foreshadowing.extend(out.arc.foreshadowing);
                                            if merged.source_tier.is_empty() { merged.source_tier = out.source_tier; }
                                        }
                                        Err(_) => { complete = false; break; }
                                    }
                                }
                                if complete && merged.frames.len() == batch.len() {
                                    merged.frames.sort_by_key(|f| f.frame_index);
                                    merged.scene_cast.sort();
                                    merged.scene_cast.dedup();
                                    output = Ok(merged);
                                }
                            }
                        }
                        // Publish observations before starting the next Vision request.
                        // This transient history never commits proposals or narration to Story Art.
                        if let Ok(ref analysis) = output {
                            {
                                let mut history = shared_vision_state.lock().unwrap();
                                for frame in &analysis.frames {
                                    if !frame.extraction_failed {
                                        history.push_visual(frame.frame_index, &frame.visual_event);
                                    }
                                }
                                // Publish ngay khi Analyst trả, không chờ Writer/QC: batch kế
                                // phải thấy tóm tắt + bối cảnh của batch này.
                                // Batch trước = đúng batch này, kể cả rỗng (không giữ brief cũ).
                                history.previous_scene_brief = analysis.scene_brief.clone();
                                history.previous_scene_cast = analysis.scene_cast.clone();
                                // Batch kế phải thấy fact/state vừa đọc dù chưa tới mốc
                                // commit QC 10 frame; live_pack áp phần này lên snapshot.
                                history.pending_memory.push(PendingMemory {
                                    frames: analysis.frames.iter().filter(|f| !f.extraction_failed).cloned().collect(),
                                    proposals: analysis.memory_proposals.clone(),
                                });
                                if let Some(location) = analysis.frames.iter().rev().map(|f| f.location.trim()).find(|l| !l.is_empty()) {
                                    history.last_location = location.to_string();
                                }
                                if let Some(emotion) = analysis.frames.iter().rev().map(|f| f.emotion.trim()).find(|e| !e.is_empty()) {
                                    history.last_emotion = emotion.to_string();
                                }
                            }
                            // Vision đã đánh dấu watermark/credit/quảng cáo → chuyển cleaner.
                            let mut marked: Vec<(
                                String,
                                Vec<crate::watermark_service::MarkedAdLine>,
                            )> = Vec::new();
                            for frame in &analysis.frames {
                                let marks: Vec<crate::watermark_service::MarkedAdLine> = frame
                                    .ocr_typed
                                    .iter()
                                    .filter(|item| item.kind == "irrelevant")
                                    .filter(|item| item.text.trim().chars().count() >= 3)
                                    .map(|item| crate::watermark_service::MarkedAdLine {
                                        text: item.text.trim().to_string(),
                                        hint_box: item.bbox_2d,
                                    })
                                    .collect();
                                if marks.is_empty() {
                                    continue;
                                }
                                if let Some(frame_ref) =
                                    batch.iter().find(|f| f.index == frame.frame_index)
                                {
                                    marked.push((frame_ref.image_path.clone(), marks));
                                }
                            }
                            if !marked.is_empty() {
                                let _ = mark_tx.send(marked).await;
                            }
                        }
                        info!(
                            "v2.vision correlation_id={} batch={} frames={}-{} elapsed_ms={} ok={}",
                            self.correlation_id,
                            index,
                            batch[0].index,
                            batch.last().unwrap().index,
                            started.elapsed().as_millis(),
                            output.is_ok()
                        );
                        (index, output, permit)
                    }
                })
                .buffer_unordered(if self.use_sessions && self.vision_sessions { 1 } else { 5 });
            loop {
                tokio::select! {
                    _ = tx.closed() => break,
                    item = analyses.next() => match item {
                        Some(item) => if tx.send(item).await.is_err() { break; },
                        None => break,
                    }
                }
            }
        };
        let batches = &chunks;
        let consumer_vision_state = shared_vision_state.clone();
        let consumer = async move {
            let mut committed_state = RollingState::from_seeds(seed_recent_narrations);
            committed_state.summary = saved_summary;
            // Resume: nạp lại rolling/recent/cursor của beats từ batch committed gần nhất.
            if let Some((db, sid, pid)) = &self.story_store {
                if let Ok(Some(beats)) = db.latest_beats_state(sid, pid) {
                    let first = frames.first().map(|f| f.index).unwrap_or(0);
                    if beats.cursor.is_none_or(|cursor| cursor < first) {
                        committed_state.beats = beats;
                    }
                }
            }
            let mut working_state = committed_state.clone();
            let mut results = Vec::with_capacity(frames.len());
            let mut previous_events = Vec::new();
            let mut pending = BTreeMap::new();
            let base_writer_session = self
                .use_sessions
                .then(|| story_session_id(story_id, "writer"))
                .unwrap_or_default();
            let mut last_written_frame = frames[0].index.saturating_sub(1);
            let mut to_persist: Vec<FrameResult> = Vec::new();
            // Batch đã viết nhưng chưa commit (cửa sổ QC): Writer batch kế phải thấy
            // fact/entity của chúng, giống Vision.
            let mut writer_pending: Vec<PendingMemory> = Vec::new();
            let mut last_flushed_evidence: Option<FrameEvidence> = None;
            macro_rules! flush_pending {
                ($do_qc:expr, $buffer:expr) => {{
                    let cfg = self.current_config(config_resolver);
                    let tracker = self.health_tracker.clone()
                        .with_current_providers(cfg.providers.clone())
                        .with_role("writer");
                    let qc_tiers = if cfg.cfg.qc.tiers.is_empty() {
                        cfg.cfg.analyst.tiers.clone()
                    } else {
                        cfg.cfg.qc.tiers.clone()
                    };
                    let qc_targets = resolve_tiers(
                        &qc_tiers,
                        &cfg.providers,
                        &cfg.base_url,
                        &cfg.api_key,
                        &cfg.model,
                    );
                    let single_targets = resolve_tiers(
                        &cfg.cfg.analyst.tiers,
                        &cfg.providers,
                        &cfg.base_url,
                        &cfg.api_key,
                        &cfg.model,
                    );
                    let mut moved_state = std::mem::take(&mut committed_state);
                    let flushed = self.flush_group(
                        $buffer,
                        last_flushed_evidence.as_ref(),
                        &qc_targets,
                        &single_targets,
                        &frame_images,
                        &tracker,
                        story_id,
                        chapter_index,
                        ctx,
                        &mut moved_state,
                        &run_fingerprint,
                        $do_qc && self.qc_enabled,
                        cfg.cfg.max_script_chars,
                        cfg.cfg.analyst_timeout_secs,
                        cfg.cfg.analyst_timeout_secs,
                        &mut results,
                        on_batch_done,
                        on_step,
                        on_fallback,
                        &consumer_vision_state,
                    ).await;
                    committed_state = moved_state;
                    if flushed.is_ok() {
                        last_flushed_evidence = results.last().map(FrameEvidence::from);
                        // Phần đã commit không cần áp lại lên prompt Writer batch kế.
                        if let Some(last) = results.last().map(|r| r.frame_index) {
                            trim_pending_memory(&mut writer_pending, last);
                        }
                    }
                    flushed
                }};
            }
            for (index, batch) in batches.iter().map(Vec::as_slice).enumerate() {
                let writer_session = if base_writer_session.is_empty() {
                    String::new()
                } else {
                    format!("{}_wchunk_{}", base_writer_session, index / 8)
                };
                if index > 0 && batch[0].index > last_written_frame + 1 {
                    flush_pending!(true, &mut to_persist)?;
                    previous_events.clear();
                    let gap: Vec<_> = self.source_narrations.iter().filter(|(i,_)| *i > last_written_frame && *i < batch[0].index).map(|(_,text)| text.clone()).collect();
                    for text in &gap { committed_state.push_narration(text.clone()); }
                    committed_state.compact_summary(&gap);
                    working_state = committed_state.sync_working(&to_persist);
                    consumer_vision_state.lock().unwrap().update_written_context(&working_state);
                }
                if is_cancelled(cancel_check) {
                    let _ = flush_pending!(false, &mut to_persist);
                    return Ok(results);
                }
                while !pending.contains_key(&index) {
                    if is_cancelled(cancel_check) {
                        let _ = flush_pending!(false, &mut to_persist);
                        return Ok(results);
                    }
                    tokio::select! {
                        item = rx.recv() => {
                            let Some((i, output, permit)) = item else {
                                return Err(anyhow::anyhow!("Luồng Vision kết thúc trước batch {}", index));
                            };
                            pending.insert(i, (output, permit));
                        }
                        _ = tokio::time::sleep(std::time::Duration::from_millis(250)) => {}
                    }
                }
                let (output, _permit) = pending.remove(&index).unwrap();
                let mut cancelled_mid_batch = false;
                let outcome = {
                    let batch_result = async {
                        let analyst_out = output?;
                        let cfg = self.current_config(config_resolver);
                        // Tier dùng chung: beats/shadow dùng analyst.tiers cho mọi vai.
                        // Legacy giữ nguyên thứ tự writer → qc → analyst.
                        let mut writer_tiers = if self.writer_mode() != WriterMode::Legacy {
                            cfg.cfg.analyst.tiers.clone()
                        } else if cfg.cfg.writer.tiers.is_empty() {
                            cfg.cfg.qc.tiers.clone()
                        } else {
                            cfg.cfg.writer.tiers.clone()
                        };
                        for t in &cfg.cfg.analyst.tiers {
                            if !writer_tiers.iter().any(|existing| existing.provider_id == t.provider_id && existing.model == t.model) {
                                writer_tiers.push(t.clone());
                            }
                        }
                        let writer_targets = resolve_tiers(
                            &writer_tiers,
                            &cfg.providers,
                            &cfg.base_url,
                            &cfg.api_key,
                            &cfg.model,
                        );
                        let tracker = self.health_tracker.clone().with_current_providers(cfg.providers.clone()).with_role("writer");
                        let narrator =
                            BatchNarrator::new(self.client.clone(), cfg.cfg.analyst_timeout_secs);
                        let started = std::time::Instant::now();
                        let result = self
                            .process_batch(
                                &narrator,
                                &writer_targets,
                                &tracker,
                                cfg.cfg.max_script_chars,
                                batch,
                                analyst_out,
                                story_id,
                                &writer_session,
                                chapter_index,
                                ctx,
                                &previous_events,
                                &mut working_state,
                                &writer_pending,
                                on_step,
                                on_fallback,
                                &self.correlation_id,
                            )
                            .await;
                        info!(
                            "v2.writer correlation_id={} batch={} frames={}-{} elapsed_ms={} ok={}",
                            self.correlation_id,
                            index,
                            batch[0].index,
                            batch.last().unwrap().index,
                            started.elapsed().as_millis(),
                            result.is_ok()
                        );
                        result
                    };
                    tokio::pin!(batch_result);
                    loop {
                        tokio::select! {
                            outcome = &mut batch_result => break outcome,
                            _ = tokio::time::sleep(std::time::Duration::from_millis(250)) => {
                                if is_cancelled(cancel_check) {
                                    cancelled_mid_batch = true;
                                    break Ok(Vec::new());
                                }
                            }
                        }
                    }
                };
                if cancelled_mid_batch {
                    let _ = flush_pending!(false, &mut to_persist);
                    return Ok(results);
                }
                match outcome {
                    Ok(batch_results) => {
                        previous_events = batch_results
                            .iter()
                            .map(|r| format!("F{}: {}", r.frame_index, r.visual_event))
                            .collect();
                        last_written_frame = batch.last().unwrap().index;
                        // Vision phải thấy câu kể vừa viết ngay, không đợi cửa sổ QC 10 frame.
                        // previous_scene_*/last_* do producer publish từ output Analyst.
                        {
                            let mut vision = consumer_vision_state.lock().unwrap();
                            for r in &batch_results {
                                vision.push_narration(r.narration_text.clone());
                            }
                            // Summary cũng phải bám batch, không đợi cửa sổ QC.
                            vision.summary = working_state.summary.clone();
                        }
                        // Batch vừa viết chưa chắc đã commit (chờ cửa sổ QC): Writer
                        // batch kế vẫn phải thấy fact/entity của nó.
                        writer_pending.push(PendingMemory {
                            frames: batch_results
                                .iter()
                                .map(FrameEvidence::from)
                                .filter(|f| !f.extraction_failed)
                                .collect(),
                            proposals: batch_results
                                .iter()
                                .flat_map(|r| r.memory_proposals.clone())
                                .collect(),
                        });
                        to_persist.extend(batch_results);
                        while to_persist.len() >= super::qc::QC_EVERY_FRAMES {
                            let mut window: Vec<FrameResult> =
                                to_persist.drain(..super::qc::QC_EVERY_FRAMES).collect();
                            flush_pending!(true, &mut window)?;
                            working_state = committed_state.sync_working(&to_persist);
                            consumer_vision_state.lock().unwrap().update_written_context(&working_state);
                        }
                    }
                    Err(e) => {
                        // Giữ lại phần đã viết trước khi dừng; QC không chạy trên nhóm dở.
                        let _ = flush_pending!(false, &mut to_persist);
                        let mut stopped = match e.downcast::<NarrationRunStopped>() {
                            Ok(stopped) => stopped,
                            Err(other) => NarrationRunStopped { reason: other.to_string(), frame_index: batch[0].index as i32, partial_results: vec![] },
                        };
                        stopped.partial_results = results;
                        return Err(stopped.into());
                    }
                }
            }
            // Phần dư cuối run (<10 frame) cũng phải qua QC trước khi cho đi TTS.
            flush_pending!(true, &mut to_persist)?;
            working_state = committed_state.sync_working(&to_persist);
            consumer_vision_state.lock().unwrap().update_written_context(&working_state);
            Ok(results)
        };
        // Dropping the receiver on stop/cancel also cancels outstanding Vision futures.
        let (_, result) = tokio::join!(producer, consumer);
        // Chờ xóa logo/text xong trước khi báo hoàn tất Narration (frames đã sạch khi render).
        drop(mark_tx);
        match cleaner.await {
            Ok((cleaned, fallbacks)) if cleaned > 0 || fallbacks > 0 => {
                info!(
                    "v2.cleanup correlation_id={} cleaned_boxes={} ai_fallbacks={}",
                    self.correlation_id, cleaned, fallbacks
                );
            }
            Ok(_) => {}
            Err(error) => warn!(
                "v2.cleanup correlation_id={} cleaner task lỗi: {}",
                self.correlation_id, error
            ),
        }
        if result.is_ok() && !is_cancelled(cancel_check) {
            if let Some((db,sid,pid)) = &self.story_store { db.complete_narration_run(sid,pid)?; }
        }
        result
    }

    fn current_config(
        &self,
        resolver: Option<&(dyn Fn() -> DynamicAiConfig + Send + Sync)>,
    ) -> DynamicAiConfig {
        resolver.map(|f| f()).unwrap_or_else(|| DynamicAiConfig {
            api_key: self.api_key.clone(),
            base_url: self.base_url.clone(),
            model: self.model.clone(),
            cfg: self.cfg.clone(),
            providers: self.providers.clone(),
        })
    }

    /// Chạy đúng một batch — cam kết MỖI frame đều có text hợp lệ,
    /// vi phạm thì raise `NarrationRunStopped`.
    #[allow(clippy::too_many_arguments)]
    /// Chạy beats cho một batch; trả scripts + warnings + outcome để shadow dùng lại.
    #[allow(clippy::too_many_arguments)]
    async fn run_beats_batch(
        &self,
        pack: &ContextPack,
        facts: &[FrameEvidence],
        state: &mut RollingState,
        writer_targets: &[TierTarget],
        tracker: &super::router::TierHealthTracker,
        writer_session_id: &str,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: &str,
        max_script_chars: usize,
    ) -> Result<(HashMap<usize, String>, Vec<String>, beats_pipeline::BatchOutcome)> {
        let mut valid_names: Vec<String> = pack.scene_cast.clone();
        for ev in facts {
            for name in beats_context::focus_names(std::slice::from_ref(ev)) {
                if !valid_names.iter().any(|existing| existing == &name) {
                    valid_names.push(name);
                }
            }
        }
        let mut static_prompt = beats_writer::build_static_prompt(&beats_writer::StoryContext {
            summary: pack.summary_text.clone(),
            bible: pack.bible_digest.clone(),
            tone_style: format!("{}
{}
{}", pack.tone, pack.style_guide, pack.world_notes),
            lore: pack.lore_digest.clone(),
            story_art: String::new(),
            rolling: state.beats.rolling.clone(),
        });
        // Chống spoiler: bỏ dòng chứa tên chưa xuất hiện tính từ frame đầu run.
        let start_frame = self
            .run_start_frame
            .get()
            .copied()
            .unwrap_or_else(|| facts.first().map(|f| f.frame_index).unwrap_or(0));
        if let Some((db, sid, pid)) = &self.story_store {
            if let Ok(snapshot) = db.story_memory_snapshot(sid, Some(pid), Some(start_frame)) {
                let unseen = beats_context::unseen_names(&snapshot, start_frame);
                let (filtered, leaks) = beats_context::filter_spoilers(&static_prompt, &unseen);
                if leaks > 0 {
                    info!(
                        "v2.beats.spoiler_filter correlation_id={} leaks={} unseen_names={}",
                        self.correlation_id, leaks, unseen.len()
                    );
                }
                static_prompt = filtered;
            }
        }
        let static_hash = beats_writer::static_blocks_hash(&static_prompt);
        let review = !matches!(self.cfg.review_policy.trim(), "off");
        let recap_targets = resolve_tiers(
            &self.cfg.recap.tiers,
            &self.providers,
            &self.base_url,
            &self.api_key,
            &self.model,
        );
        let llm = RouterLlm {
            client: &self.client,
            writer: writer_targets,
            tracker,
            session: writer_session_id,
            recap: &recap_targets,
            on_fallback,
            correlation_id,
        };
        let chars_per_sec = self.cfg.chars_per_sec;
        let frame_budgets: Vec<Option<usize>> = facts
            .iter()
            .map(|ev| {
                let seconds = self.frame_durations.get(&ev.frame_index).copied()?;
                (chars_per_sec > 0.0)
                    .then(|| (f64::from(seconds) * f64::from(chars_per_sec)).floor() as usize)
            })
            .collect();
        let batch_ctx = beats_pipeline::BatchCtx {
            system: beats_writer::system_prompt(max_script_chars),
            static_prompt,
            story_art: &pack.live_memory,
            valid_names,
            max_chars: max_script_chars,
            budget_chars: None,
            frame_budgets,
            chars_per_sec,
            review,
        };
        let mut beats_state = std::mem::take(&mut state.beats);
        beats_state.static_blocks_hash = static_hash;
        let outcome = beats_pipeline::run_batch(&batch_ctx, &mut beats_state, facts, &llm).await?;
        state.beats = beats_state;
        let mut scripts: HashMap<usize, String> = HashMap::new();
        let mut warns: Vec<String> = Vec::new();
        for frame in &outcome.frames {
            if let Some(ev) = facts.iter().find(|e| e.frame_index == frame.frame_index) {
                beats_pipeline::validate_output(ev, &frame.text)?;
            }
            warns.extend(frame.warnings.iter().cloned());
            scripts.insert(frame.frame_index, frame.text.clone());
        }
        if outcome.fallback_frames > 0 {
            warns.push(format!("{} frame dùng baseline beats", outcome.fallback_frames));
        }
        Ok((scripts, warns, outcome))
    }

    async fn process_batch(
        &self,
        narrator: &BatchNarrator,
        writer_targets: &[TierTarget],
        tracker: &super::router::TierHealthTracker,
        max_script_chars: usize,
        batch: &[FrameRef],
        analyst_out: AnalystOutput,
        story_id: &str,
        writer_session_id: &str,
        chapter_index: usize,
        ctx: &StoryPromptContext,
        previous_events: &[String],
        state: &mut RollingState,
        pending_memory: &[PendingMemory],
        on_step: Option<&(dyn Fn(&str, usize, usize) + Send + Sync)>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: &str,
    ) -> Result<Vec<FrameResult>> {
        let topic=analyst_out.frames.iter().map(|f|format!("{} {}",f.visual_event,f.characters_visible.join(" "))).collect::<Vec<_>>().join(" ");
        let mut pack = self.live_pack(story_id,chapter_index,ctx,state,batch[0].index,&topic,pending_memory)?;
        pack.max_script_chars = max_script_chars;
        pack.scene_brief = super::context_pack::cap_text_marked(&analyst_out.scene_brief, 600);
        let aliases = pack.name_aliases.clone();
        pack.scene_cast = analyst_out
            .scene_cast
            .iter()
            .map(|name| super::types::collapse_repeated_name_words(&super::narrator::replace_aliases_everywhere(name, &aliases)))
            .collect();
        pack.scene_brief = super::narrator::replace_aliases_everywhere(&pack.scene_brief, &aliases);

        let first_fid = batch[0].index;
        let last_fid = batch.last().map(|f| f.index).unwrap_or(first_fid);

        let first_fid_i32 = first_fid as i32;
        let mut facts: Vec<FrameEvidence> = if analyst_out.frames.is_empty() {
            batch
                .iter()
                .map(|f| FrameEvidence::failed(f.index))
                .collect()
        } else {
            analyst_out.frames
        };
        // Vision đôi khi trả mô tả ngoại hình vào trường name. Hạ nó thành "chưa xác nhận"
        // trước khi Story Art/Writer thấy, để không thành cách gọi nhân vật.
        for ev in &mut facts {
            scrub_frame_identity(ev);
        }
        let mut memory_proposals=analyst_out.memory_proposals;
        if let Some((db,sid,pid))=&self.story_store {
            let mut preview=db.story_memory_snapshot(sid,Some(pid),Some(first_fid))?;
            // Batch trước trong cùng cửa sổ QC chưa commit vẫn phải thấy trong preview.
            for item in pending_memory {
                observe_pending(&mut preview, pid, item, first_fid);
            }
            preview.observe(pid,&facts,&memory_proposals);
            preview.resolve_frames(pid,&mut facts);
            pack.live_memory=preview.render(&topic);
        }
        for ev in &mut facts {
            normalize_frame_aliases(ev, &pack.name_aliases);
        }
        // Proposal phải được chuẩn hoá alias y như evidence trước khi commit; nếu không,
        // lúc đọc lại sources đã đổi tên và source_quote không khớp → fact biến mất.
        for proposal in &mut memory_proposals {
            normalize_proposal_aliases(proposal, &pack.name_aliases);
        }
        // ── SPEAKER LOCK: xác thực người nói trước khi Writer nhìn thấy dữ kiện ──
        if self.speaker_lock {
            let canonicalize = |raw: &str| super::narrator::normalize_names_outside_quotes(raw, &pack.name_aliases);
            let stats = {
                let mut ledger = self.speaker_ledger.lock().unwrap_or_else(|e| e.into_inner());
                ledger.resolve_batch(&mut facts, &canonicalize, true)
            };
            info!("v2.speaker_lock {} {}", correlation_id, stats.summary());
        }

        if let Some(frame) = batch.iter().find(|f| {
            !facts
                .iter()
                .any(|ev| ev.frame_index == f.index && !ev.extraction_failed)
        }) {
            return Err(NarrationRunStopped {
                reason: format!(
                    "{STOP_MARKER} Vision không đọc được khung {}. Dừng để kiểm tra ảnh/provider.",
                    frame.index
                ),
                frame_index: frame.index as i32,
                partial_results: vec![],
            }
            .into());
        }
        let arc_guidance = analyst_out.arc.to_guidance_lines();
        let tracker_ref = tracker;
        if let Some(cb) = on_step {
            cb("narrator", first_fid, last_fid);
        }

        // Benchmark A/B switch only: either consume combined Analyst scripts, or run normal Writer call.
        let mode = self.writer_mode();
        let beats_mode = mode == WriterMode::Beats;
        let (scripts, mut writer_tier): (HashMap<usize, String>, String) = if beats_mode {
            (HashMap::new(), String::new())
        } else if self.combined_call {
            let scripts = analyst_out.scripts.clone();
            anyhow::ensure!(!scripts.is_empty(), "Analyst combined-call không trả tts_script cho batch");
            (scripts.into_iter().collect(), analyst_out.source_tier.clone())
        } else {
            self.call_with_retry("narrator", first_fid_i32, || {
                narrator.write_batch(
                    writer_targets,
                    Some(tracker_ref),
                    &facts,
                    &pack,
                    &arc_guidance,
                    previous_events,
                    writer_session_id,
                    on_fallback,
                    Some(correlation_id),
                    None,
                )
            }).await?
        };
        anyhow::ensure!(!scripts.is_empty(), "Không sinh được lời kể hợp lệ cho batch");

        let (mut final_scripts, mut warnings) = if beats_mode {
            let (scripts, warns, _outcome) = self
                .run_beats_batch(
                    &pack,
                    &facts,
                    state,
                    writer_targets,
                    tracker,
                    writer_session_id,
                    on_fallback,
                    correlation_id,
                    max_script_chars,
                )
                .await?;
            writer_tier = state.beats.model_versions.writer.clone();
            (scripts, warns)
        } else {
            let scripts: HashMap<usize, String> = scripts.into_iter().map(|(i,text)| (i,super::narrator::replace_aliases_everywhere(&text, &pack.name_aliases))).collect();
            let prev_script = state.narrations.last().cloned().unwrap_or_default();
            let (mut final_scripts, mut warnings) =
                apply_gate(&scripts, &facts, &prev_script, max_script_chars);
            // Fallback deterministic (0 AI calls): chỉ dùng chứng cứ Analyst thực có.
            // Nếu cả fallback vẫn rỗng thì giữ nguyên NarrationRunStopped.
            for ev in &facts {
                if final_scripts.get(&ev.frame_index).is_some_and(|s| !s.trim().is_empty()) {
                    continue;
                }
                let fallback = super::narrator::fallback_scripts(std::slice::from_ref(ev));
                let (rescued, rescue_warnings) = apply_gate(&fallback, std::slice::from_ref(ev), "", max_script_chars);
                if let Some(script) = rescued.get(&ev.frame_index).filter(|s| !s.trim().is_empty()) {
                    final_scripts.insert(ev.frame_index, script.clone());
                    warnings.push(format!("frame {}: dùng fallback dựa trên evidence", ev.frame_index));
                    warnings.extend(rescue_warnings);
                }
            }
            if self.speaker_lock {
                let vocab = {
                    let ledger = self.speaker_ledger.lock().unwrap_or_else(|e| e.into_inner());
                    ledger.vocabulary()
                };
                for ev in &facts {
                    let Some(current) = final_scripts.get(&ev.frame_index).cloned() else { continue };
                    let problems = super::speaker_lock::verify_attribution(&current, ev, &vocab);
                    if problems.is_empty() { continue; }
                    let (fixed, count) = super::speaker_lock::repair_attribution(&current, ev, &vocab);
                    let leftover = super::speaker_lock::verify_attribution(&fixed, ev, &vocab);
                    // An toàn: sửa tên không được làm hỏng chuỗi OCR bắt buộc.
                    let preserves_ocr = super::gate::validate_ocr_sequence(&fixed, ev);
                    if count > 0 && preserves_ocr {
                        final_scripts.insert(ev.frame_index, fixed);
                        info!(
                            "v2.speaker_lock repair correlation_id={} frame={} fixed={} leftover={}",
                            correlation_id, ev.frame_index, count, leftover.len()
                        );
                    } else if count > 0 {
                        warn!(
                            "v2.speaker_lock violation correlation_id={} frame={} issues={:?}",
                            correlation_id, ev.frame_index, problems
                        );
                    }
                }
            }
            // Repair có thể chèn lại nhãn lấy từ vocabulary; lọc ngoại hình lần cuối
            // sau mọi bước sửa để prose không bao giờ gọi người bằng mô tả.
            for text in final_scripts.values_mut() {
                let (stripped, count) = super::gate::strip_appearance_labels(text);
                if count > 0 {
                    *text = stripped;
                }
                *text = super::gate::collapse_repeated_names_outside_quotes(text).0;
            }

            // Hộp dẫn truyện của tác giả là nội dung chính, kể cả khi frame có hình.
            // Model hay thay narration bằng "hình ảnh minh họa..." và bỏ dòng thứ hai;
            // khi coverage thấp, dựng lại bảo toàn đồng thời hộp dẫn và thoại/suy nghĩ.
            for ev in &facts {
                let Some(_) = super::narrator::author_narration_source(ev) else { continue };
                let script = final_scripts.get(&ev.frame_index).cloned().unwrap_or_default();
                if super::narrator::author_narration_covered(ev, &script) {
                    continue;
                }
                info!(
                    "v2.narration_ocr_fallback correlation_id={} frame={}",
                    correlation_id, ev.frame_index
                );
                warnings.push(format!("frame {}: bảo toàn lời dẫn hộp truyện và thoại từ evidence", ev.frame_index));
                let unified = super::narrator::build_evidence_fallback(ev, Some(&script));
                final_scripts.insert(ev.frame_index, unified);
            }

            // Panel chỉ có chữ: Writer bỏ sót nội dung thì dùng lời dẫn nguồn, không để
            // câu mô tả chung chung thay mất tên nơi chốn/nhân vật/con số.
            for ev in &facts {
                let Some(_) = super::narrator::text_only_narration_source(ev) else { continue };
                let script = final_scripts.get(&ev.frame_index).cloned().unwrap_or_default();
                if super::narrator::text_only_narration_covered(ev, &script) {
                    continue;
                }
                info!(
                    "v2.text_only_fallback correlation_id={} frame={}",
                    correlation_id, ev.frame_index
                );
                warnings.push(format!("frame {}: panel chỉ có chữ, dùng lời dẫn nguồn", ev.frame_index));
                let unified = super::narrator::build_evidence_fallback(ev, Some(&script));
                final_scripts.insert(ev.frame_index, unified);
            }

            // ── Kiểm định bảo toàn OCR và quote cuối cùng sau mọi bước thay thế fallback ──
            for (pos, ev) in facts.iter().enumerate() {
                let prev = pos.checked_sub(1).and_then(|i| facts.get(i));
                let script = final_scripts.get(&ev.frame_index).cloned().unwrap_or_default();
                let ocr_ok = super::gate::validate_ocr_sequence_with_prev(&script, ev, prev);
                let narration_ok = super::narrator::author_narration_covered(ev, &script);
                if !ocr_ok || !narration_ok {
                    let unified = super::narrator::build_evidence_fallback(ev, Some(&script));
                    warnings.push(format!("frame {}: khôi phục đầy đủ thoại và lời dẫn từ evidence sau kiểm định cuối", ev.frame_index));
                    final_scripts.insert(ev.frame_index, unified);
                }
            }

            for w in &warnings {
                info!("v2.gate {w}");
            }

            (final_scripts, warnings)
        };

        // Hậu xử lý cho TTS: chuyển số sang chữ tiếng Việt, chuẩn hoá dấu câu và ký hiệu.
        for (fid, text) in final_scripts.iter_mut() {
            if let Some(ev) = facts.iter().find(|e| e.frame_index == *fid) {
                let (deduped, _) = super::gate::dedupe_repeated_character_names_in_prose(text, ev);
                *text = deduped;
                *text = super::gate::sanitize_with_evidence(text, ev);
            }
            *text = super::gate::collapse_repeated_names_outside_quotes(text).0;
            *text = super::gate::prepare_for_tts(text);
            if let Some(ev) = facts.iter().find(|e| e.frame_index == *fid) {
                *text = super::gate::ensure_source_quotes(text, ev);
            }
        }

        // ── Chính sách KHÔNG FRAME RỖNG: kiểm định từng frame trước khi nhận ──
        let mut batch_results = Vec::with_capacity(batch.len());
        let mut summary_events = Vec::new();

        for f_ref in batch {
            let fid = f_ref.index;
            let ev = facts.iter().find(|e| e.frame_index == fid);
            let vision_failed = ev.is_some_and(|e| e.extraction_failed);
            let script = final_scripts.get(&fid).cloned().unwrap_or_default();

            if vision_failed || script.trim().is_empty() {
                return Err(NarrationRunStopped {
                    reason: format!(
                        "{STOP_MARKER} Frame {fid} không sinh được lời kể hợp lệ sau retry + \
                         fallback{}. Dừng run để kiểm tra provider rồi chạy lại từ khung trống.",
                        if vision_failed {
                            " (không đọc được ảnh)"
                        } else {
                            ""
                        }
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
            let mut result = build_frame_result(fid, &script, ev);
            let prefix = format!("frame {fid}:");
            result.warnings = warnings
                .iter()
                .filter(|w| w.starts_with(&prefix))
                .map(|w| w.trim_start_matches(&prefix).trim().to_string())
                .collect();
            result.memory_revision=pack.memory_revision;
            if let Some((chapter,scene,number))=self.source_identity.get(&fid){result.chapter_id=chapter.clone();result.scene_id=scene.clone();result.chapter_number=*number;}
            result.memory_proposals=memory_proposals.iter().filter(|p|p.source_frame==fid).cloned().collect();
            if let Some(target) = writer_targets.iter().find(|t| t.label == writer_tier) {
                result.writer_provider = if target.provider_id.is_empty() { target.label.clone() } else { target.provider_id.clone() };
                result.writer_model = target.model.clone();
            }
            batch_results.push(result);
        }
        state.compact_summary(&summary_events);

        // Shadow: chạy beats trên cùng evidence, lưu riêng để so sánh, không đổi đầu ra.
        if mode == WriterMode::Shadow {
            if let Some((db, sid, pid)) = &self.story_store {
                match self
                    .run_beats_batch(
                        &pack,
                        &facts,
                        state,
                        writer_targets,
                        tracker,
                        writer_session_id,
                        on_fallback,
                        correlation_id,
                        max_script_chars,
                    )
                    .await
                {
                    Ok((_, _, outcome)) => {
                        if let Ok(payload) = serde_json::to_string(&outcome.frames) {
                            if let Err(err) = db.stage_shadow_batch(sid, pid, &payload) {
                                warn!("v2.shadow persist error={err}");
                            }
                        }
                    }
                    Err(err) => warn!("v2.shadow run error={err:#}"),
                }
            }
        }

        Ok(batch_results)
    }

    /// QC theo cửa sổ 10 frame, rồi Writer sửa frame lỗi và gate lại. Chỉ khi QC
    /// đạt mới ghi kết quả/chuyển TTS; quá 2 vòng sửa vẫn lỗi thì dừng run.
    #[allow(clippy::too_many_arguments)]
    async fn flush_group(
        &self,
        pending: &mut Vec<FrameResult>,
        prev_evidence: Option<&FrameEvidence>,
        qc_targets: &[TierTarget],
        single_targets: &[TierTarget],
        frame_images: &HashMap<usize, String>,
        tracker: &super::router::TierHealthTracker,
        story_id: &str,
        chapter_index: usize,
        ctx: &StoryPromptContext,
        state: &mut RollingState,
        run_fingerprint: &str,
        do_qc: bool,
        max_script_chars: usize,
        qc_timeout_secs: u64,
        single_timeout_secs: u64,
        results: &mut Vec<FrameResult>,
        on_batch_done: Option<&(dyn Fn(&[FrameResult], bool) -> Result<()> + Send + Sync)>,
        on_step: Option<&(dyn Fn(&str, usize, usize) + Send + Sync)>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        vision_state: &std::sync::Arc<std::sync::Mutex<RollingState>>,
    ) -> Result<()> {
        if pending.is_empty() {
            return Ok(());
        }
        // Chỉ text đã qua QC (hoặc người dùng chủ động tắt QC) mới được sang TTS.
        let mut qc_ran = false;
        let mut qc_passed = false;
        let first = pending[0].frame_index;
        let last = pending.last().map(|r| r.frame_index).unwrap_or(first);

        if do_qc {
            qc_ran = true;
            let prev_script = state
                .narrations
                .len()
                .checked_sub(pending.len())
                .and_then(|index| index.checked_sub(1))
                .and_then(|index| state.narrations.get(index))
                .cloned()
                .unwrap_or_default();
            let reviewer = super::qc::QcReviewer::new(self.client.clone(), qc_timeout_secs);
            let topic = pending
                .iter()
                .map(|result| format!("{} {}", result.visual_event, result.characters_visible.join(" ")))
                .collect::<Vec<_>>()
                .join(" ");
            let mut qc_pack = match self.live_pack(story_id, chapter_index, ctx, state, last + 1, &topic, &[PendingMemory {
                frames: pending.iter().map(FrameEvidence::from).filter(|f| !f.extraction_failed).collect(),
                proposals: pending.iter().flat_map(|r| r.memory_proposals.clone()).collect(),
            }]) {
                Ok(pack) => pack,
                Err(error) => {
                    warn!("v2.qc.context_fallback error={error}");
                    self.build_pack(story_id, chapter_index, ctx, state)
                }
            };
            // QC phải so đúng ngưỡng đang áp cho gate/cấu hình động, không phải snapshot engine.
            qc_pack.max_script_chars = max_script_chars;
            if qc_pack.scene_brief.trim().is_empty() {
                let brief = pending
                    .iter()
                    .filter(|result| !result.visual_event.trim().is_empty())
                    .map(|result| format!("F{}: {}", result.frame_index, result.visual_event))
                    .collect::<Vec<_>>()
                    .join("\n");
                qc_pack.scene_brief = super::context_pack::cap_text_marked(&brief, 600);
            }
            // Vi phạm hợp đồng tất định: chỉ nhóm lỗi này mới được chặn run.
            let hard_violations = |pending: &[FrameResult], failing: &[(usize, Vec<String>)]| -> Vec<usize> {
                failing
                    .iter()
                    .filter_map(|(index, _)| {
                        let result = pending.iter().find(|r| r.frame_index == *index)?;
                        let script = result.narration_text.trim();
                        let evidence = FrameEvidence::from(result);
                        let ocr_ok = super::gate::validate_ocr_sequence(script, &evidence)
                            || (*index == first
                                && super::gate::validate_ocr_sequence_with_prev(
                                    script,
                                    &evidence,
                                    prev_evidence,
                                ));
                        let violates_contract = script.is_empty()
                            || !ocr_ok
                            || ["char_", "entity_", "unknown_speaker"]
                                .iter()
                                .any(|prefix| script.contains(prefix));
                        violates_contract.then_some(*index)
                    })
                    .collect()
            };
            let mut repair_round = 0usize;
            loop {
                if let Some(cb) = on_step {
                    cb(if repair_round == 0 { "qc" } else { "qc_fix" }, first, last);
                }
                match reviewer
                    .review(qc_targets, Some(tracker), pending, &qc_pack, &prev_script, None, on_fallback, Some(&self.correlation_id))
                    .await
                {
                    Ok(outcome) if outcome.passed => {
                        // QC đạt nhưng còn lưu ý tư vấn: không chặn, nhưng phải tới người dùng.
                        if !outcome.issues.is_empty() {
                            let note = outcome.issues.join("; ");
                            for result in pending.iter_mut() {
                                result.warnings.push(format!("QC lưu ý: {note}"));
                            }
                        }
                        info!("v2.qc passed correlation_id={} frames={first}..{last}", self.correlation_id);
                        qc_passed = true;
                        break;
                    }
                    Ok(outcome) => {
                        info!(
                            "v2.qc flagged correlation_id={} frames={first}..{last} round={} issues={:?} failing={}",
                            self.correlation_id, repair_round, outcome.issues, outcome.failing.len()
                        );
                        // Chỉ sửa khi QC khoanh được frame + lỗi cụ thể. QC fail chung
                        // chung (không frame, không problems) là tín hiệu không đủ để sửa.
                        let failing: Vec<(usize, Vec<String>)> = outcome
                            .failing
                            .iter()
                            .filter(|(index, _)| pending.iter().any(|r| r.frame_index == *index))
                            .cloned()
                            .collect();
                        if failing.is_empty() {
                            let reason = if outcome.issues.is_empty() {
                                "QC không đạt nhưng không nêu frame/lỗi".to_string()
                            } else {
                                outcome.issues.join("; ")
                            };
                            for result in pending.iter_mut() {
                                result.warnings.push(format!("QC lưu ý: {reason}"));
                            }
                            warn!("v2.qc unlocalized correlation_id={} frames={first}..{last}", self.correlation_id);
                            // QC đã chạy, không có vi phạm hợp đồng cứng đã biết: cho TTS
                            // kèm warning thay vì chặn cả run.
                            qc_passed = true;
                            break;
                        }
                        repair_round += 1;
                        for (index, problems) in &failing {
                            warn!(
                                "v2.qc.problem correlation_id={} frame={index} round={repair_round} problems={problems:?}",
                                self.correlation_id
                            );
                        }
                        if repair_round > super::qc::QC_MAX_REPAIR_ROUNDS {
                            // Chỉ chặn khi vi phạm hợp đồng tất định. Nhận xét văn phong
                            // của QC (đại từ, ngữ pháp, độ hay) không được giết cả run.
                            let hard = hard_violations(pending, &failing);
                            if hard.is_empty() {
                                for (index, problems) in &failing {
                                    if let Some(result) = pending.iter_mut().find(|r| r.frame_index == *index) {
                                        result.warnings.push(format!(
                                            "QC lưu ý (không chặn): {}",
                                            problems.join("; ")
                                        ));
                                    }
                                }
                                warn!(
                                    "v2.qc.advisory_only correlation_id={} frames={first}..{last}",
                                    self.correlation_id
                                );
                                qc_passed = true;
                                break;
                            }
                            let frames = hard.iter().map(|i| i.to_string()).collect::<Vec<_>>().join(", ");
                            return Err(NarrationRunStopped {
                                reason: format!(
                                    "QC vẫn vi phạm hợp đồng text bắt buộc sau {} vòng sửa ở frame {frames}. Dừng trước TTS để kiểm tra.",
                                    super::qc::QC_MAX_REPAIR_ROUNDS
                                ),
                                frame_index: first as i32,
                                partial_results: results.clone(),
                            }
                            .into());
                        }
                        // 1-CALL: frame fail được gọi lại bằng vision trên đúng 1 frame,
                        // dùng retry/tier fallback của analyst; nếu không được mới rơi về
                        // Writer repair cũ để không mất frame.
                        let mut repaired: HashMap<usize, String> = HashMap::new();
                        let mut refreshed: HashMap<usize, FrameEvidence> = HashMap::new();
                        // Proposal của call sinh lại: evidence đã đổi nên proposal cũ mất grounding.
                        let mut refreshed_proposals: HashMap<usize, Vec<crate::story_memory::MemoryProposal>> = HashMap::new();
                        // Writer repair hỏng/rỗng vẫn phải áp bản single-fix rồi gate lại
                        // trên evidence mới, chỉ thoát loop SAU bước đó.
                        let mut stop_after_apply = false;
                        let single_analyst =
                            SceneAnalyst::new(self.client.clone(), single_timeout_secs);
                        for (index, problems) in &failing {
                            let Some(path) = frame_images.get(index) else { continue };
                            let frame_ref = FrameRef { index: *index, image_path: path.clone() };
                            match self
                                .call_with_retry("single_fix", *index as i32, || {
                                    single_analyst.analyze(
                                        single_targets,
                                        Some(tracker),
                                        std::slice::from_ref(&frame_ref),
                                        &qc_pack,
                                        "",
                                        on_fallback,
                                        Some(&self.correlation_id),
                                    )
                                })
                                .await
                            {
                                Ok(out) => {
                                    let Some(mut evidence) = out
                                        .frames
                                        .iter()
                                        .find(|ev| ev.frame_index == *index && !ev.extraction_failed)
                                        .cloned()
                                    else {
                                        warn!(
                                            "v2.qc.single_fix_no_evidence correlation_id={} frame={index}",
                                            self.correlation_id
                                        );
                                        continue;
                                    };
                                    // Luật 2: evidence mới không được làm mất chữ OCR cũ.
                                    let old_evidence = pending
                                        .iter()
                                        .find(|result| result.frame_index == *index)
                                        .map(FrameEvidence::from);
                                    if let Some(old) = old_evidence.as_ref() {
                                        if !keeps_required_ocr(old, &evidence) {
                                            warn!(
                                                "v2.qc.single_fix_drops_ocr correlation_id={} frame={index}",
                                                self.correlation_id
                                            );
                                            continue;
                                        }
                                    }
                                    scrub_frame_identity(&mut evidence);
                                    normalize_frame_aliases(&mut evidence, &qc_pack.name_aliases);
                                    if self.speaker_lock {
                                        let canonicalize = |raw: &str| {
                                            super::narrator::normalize_names_outside_quotes(raw, &qc_pack.name_aliases)
                                        };
                                        let mut ledger = self
                                            .speaker_ledger
                                            .lock()
                                            .unwrap_or_else(|e| e.into_inner());
                                        // Snapshot/restore: chấm người nói cho 1 frame không được
                                        // đẩy slots[].dialogues hay last_speaker_frame của cả batch.
                                        let snapshot = ledger.clone();
                                        ledger.resolve_batch(
                                            std::slice::from_mut(&mut evidence),
                                            &canonicalize,
                                            true,
                                        );
                                        *ledger = snapshot;
                                    }
                                    let Some(script) = out.scripts.get(index).filter(|s| !s.trim().is_empty()) else {
                                        warn!(
                                            "v2.qc.single_fix_empty correlation_id={} frame={index} problems={problems:?}",
                                            self.correlation_id
                                        );
                                        continue;
                                    };
                                    let ocr_ok = super::gate::validate_ocr_sequence(script, &evidence)
                                        || (*index == first
                                            && super::gate::validate_ocr_sequence_with_prev(
                                                script,
                                                &evidence,
                                                prev_evidence,
                                            ));
                                    if !ocr_ok {
                                        warn!(
                                            "v2.qc.single_fix_ocr_mismatch correlation_id={} frame={index}",
                                            self.correlation_id
                                        );
                                        continue;
                                    }
                                    repaired.insert(*index, script.clone());
                                    refreshed.insert(*index, evidence);
                                    let mut proposals: Vec<crate::story_memory::MemoryProposal> = out
                                        .memory_proposals
                                        .iter()
                                        .filter(|p| p.source_frame == *index)
                                        .cloned()
                                        .collect();
                                    for proposal in &mut proposals {
                                        normalize_proposal_aliases(proposal, &qc_pack.name_aliases);
                                    }
                                    refreshed_proposals.insert(*index, proposals);
                                }
                                Err(err) => warn!(
                                    "v2.qc.single_fix_failed correlation_id={} frame={index} err={err}",
                                    self.correlation_id
                                ),
                            }
                        }
                        for result in pending.iter_mut() {
                            let Some(evidence) = refreshed.get(&result.frame_index) else { continue };
                            merge_single_fix_evidence(result, evidence);
                            // Proposal cũ trích evidence cũ: thay bằng proposal của call sinh lại.
                            if let Some(proposals) = refreshed_proposals.get(&result.frame_index) {
                                result.memory_proposals = proposals.clone();
                            }
                            result.warnings.push("QC sinh lại: evidence OCR/người nói đã cập nhật".into());
                        }
                        // Chỉ frame chưa có bản single-fix mới cần Writer repair;
                        // bản single-fix đã qua gate không được bị bản text-only ghi đè.
                        let left: Vec<(usize, Vec<String>)> = failing
                            .iter()
                            .filter(|(index, _)| !repaired.contains_key(index))
                            .cloned()
                            .collect();
                        if !left.is_empty() {
                            match reviewer
                                .repair(
                                    qc_targets,
                                    Some(tracker),
                                    pending,
                                    &left,
                                    &qc_pack,
                                    &prev_script,
                                    max_script_chars,
                                    on_fallback,
                                    Some(&self.correlation_id),
                                )
                                .await
                            {
                                Ok(fallback) => {
                                    for (index, script) in fallback {
                                        if left.iter().any(|(i, _)| *i == index) {
                                            repaired.insert(index, script);
                                        }
                                    }
                                }
                                Err(error) => {
                                    // Repair hỏng (JSON lỗi/provider fail) không được giết run
                                    // khi text hiện tại vẫn đạt hợp đồng tất định.
                                    let hard = hard_violations(pending, &left);
                                    if !hard.is_empty() {
                                        return Err(NarrationRunStopped {
                                            reason: format!("Không sửa được lỗi QC: {error}"),
                                            frame_index: first as i32,
                                            partial_results: results.clone(),
                                        }
                                        .into());
                                    }
                                    warn!("v2.qc.repair_unavailable correlation_id={} frames={first}..{last} err={error}", self.correlation_id);
                                    for result in pending.iter_mut() {
                                        result.warnings.push(format!(
                                            "QC lưu ý (không chặn): không sửa được qua Writer ({error}); text hiện tại vẫn đạt hợp đồng"
                                        ));
                                    }
                                    // Thoát loop sau bước gate bên dưới để bản single-fix
                                    // (nếu có) vẫn được áp trên evidence mới.
                                    qc_passed = true;
                                    stop_after_apply = true;
                                }
                            }
                        }
                        if repaired.is_empty() {
                            let hard = hard_violations(pending, &failing);
                            if hard.is_empty() {
                                warn!("v2.qc.no_repair correlation_id={} frames={first}..{last}", self.correlation_id);
                                for result in pending.iter_mut() {
                                    result.warnings.push("QC lưu ý (không chặn): Writer không trả bản sửa; text hiện tại vẫn đạt hợp đồng".into());
                                }
                                qc_passed = true;
                                stop_after_apply = true;
                            } else {
                                return Err(NarrationRunStopped {
                                    reason: "Writer sửa QC không trả frame nào; dừng trước TTS".into(),
                                    frame_index: first as i32,
                                    partial_results: results.clone(),
                                }
                                .into());
                            }
                        }
                        // Gate tất định lại toàn cửa sổ: bản sửa không được làm mất/đổi
                        // thoại bắt buộc hay phá thứ tự quote.
                        let mut scripts: HashMap<usize, String> = pending
                            .iter()
                            .map(|result| (result.frame_index, result.narration_text.clone()))
                            .collect();
                        scripts.extend(repaired);
                        let facts: Vec<FrameEvidence> = pending.iter().map(FrameEvidence::from).collect();
                        let (cleaned, gate_warnings) =
                            apply_gate(&scripts, &facts, &prev_script, max_script_chars);
                        for result in pending.iter_mut() {
                            let Some(text) = cleaned.get(&result.frame_index) else { continue };
                            if text.trim().is_empty() {
                                continue;
                            }
                            result.narration_text = text.clone();
                            let prefix = format!("frame {}:", result.frame_index);
                            result.warnings.extend(
                                gate_warnings
                                    .iter()
                                    .filter(|warning| warning.starts_with(&prefix))
                                    .map(|warning| {
                                        format!(
                                            "QC sửa: {}",
                                            warning.trim_start_matches(&prefix).trim()
                                        )
                                    }),
                            );
                        }
                        // Repair thất bại/rỗng: text (kèm bản single-fix) đã gate lại
                        // trên evidence hiện hành; không còn gì để sửa trong vòng này.
                        if stop_after_apply {
                            break;
                        }
                    }
                    Err(err) => {
                        // Provider QC lỗi: không thể xác minh, nhưng không phá run.
                        warn!("v2.qc unavailable correlation_id={} frames={first}..{last} err={err}", self.correlation_id);
                        for result in pending.iter_mut() {
                            result.warnings.push(format!("QC không chạy được: {err}"));
                        }
                        break;
                    }
                }
            }
        }
        // QC có thể thay script sau gate; kiểm lại OCR ngay trước khi commit.
        for r in pending.iter_mut() {
            r.narration_text = super::gate::ensure_source_quotes(&r.narration_text, &FrameEvidence::from(&*r));
        }
        // Cập nhật committed_state tuần tự bằng đúng các frame trong pending sau khi đã hoàn thiện
        for r in pending.iter() {
            state.push_narration(r.narration_text.clone());
            state.push_visual(r.frame_index, &r.visual_event);
        }
        let committed_events: Vec<String> = pending
            .iter()
            .map(|r| format_frame_event(r.frame_index, &r.narration_text, Some(&FrameEvidence::from(r))))
            .collect();
        state.compact_summary(&committed_events);

        let tts_ready = tts_ready_flag(self.qc_enabled, qc_ran, qc_passed);
        if !tts_ready {
            for result in pending.iter_mut() {
                result.warnings.push("Chưa QC xong: giữ lời dẫn nhưng không đưa sang TTS".into());
            }
        }

        let journal = if let Some((_, sid, pid)) = &self.story_store {
            Some(crate::story_memory::StoryBatchCommit {
                story_id: sid.clone(),
                project_id: pid.clone(),
                fingerprint: run_fingerprint.to_string(),
                proposals: pending.iter().flat_map(|r| r.memory_proposals.clone()).collect(),
                results: pending.clone(),
                summary: state.summary.clone(),
                recent: state.narrations.clone(),
            })
        } else {
            None
        };
        if let (Some((db, _, _)), Some(journal)) = (&self.story_store, &journal) {
            if let Err(error) = db.stage_story_batch(journal) {
                return Err(NarrationRunStopped {
                    reason: format!("Không chuẩn bị được journal Story Art: {error}"),
                    frame_index: first as i32,
                    partial_results: results.clone(),
                }
                .into());
            }
        }
        if let Some((db, sid, pid)) = &self.story_store {
            if let Err(error) = db.save_beats_state(sid, pid, &state.beats) {
                warn!("v2.beats.state persist error={error}");
            }
        }
        if let Some(cb) = on_batch_done {
            if let Err(error) = cb(pending, tts_ready) {
                return Err(NarrationRunStopped {
                    reason: format!("Không lưu được kết quả Narra: {error}"),
                    frame_index: first as i32,
                    partial_results: results.clone(),
                }
                .into());
            }
        }
        vision_state.lock().unwrap().update_written_context(state);
        if let (Some((db, _, _)), Some(journal)) = (&self.story_store, &journal) {
            if let Err(error) = db.commit_story_batch(journal) {
                results.extend(pending.drain(..));
                return Err(NarrationRunStopped {
                    reason: format!("Không lưu được ngữ cảnh Story Art: {error}"),
                    frame_index: last as i32,
                    partial_results: results.clone(),
                }
                .into());
            }
            if let Some(hub) = &self.event_hub {
                let snapshot = db.story_memory_snapshot(&journal.story_id, Some(&journal.project_id), None)?;
                hub.emit(
                    "story-memory.updated",
                    serde_json::json!({
                        "story_id": journal.story_id,
                        "project_id": journal.project_id,
                        "revision": snapshot.revision,
                        "last_frame": last
                    }),
                );
            }
            // Phần đã commit không cần áp lại lên snapshot batch kế.
            let mut vision = vision_state.lock().unwrap();
            trim_pending_memory(&mut vision.pending_memory, last);
        }
        results.extend(pending.drain(..));

        Ok(())
    }

    fn build_pack(
        &self,
        story_id: &str,
        chapter_index: usize,
        ctx: &StoryPromptContext,
        state: &RollingState,
    ) -> ContextPack {
        ContextPack {
            live_memory: String::new(),
            memory_revision: 0,
            story_id: story_id.to_string(),
            chapter_index,
            story_summary: ctx.story_summary.clone(),
            bible_digest: ctx.bible_digest.clone(),
            name_aliases: ctx.name_aliases.clone(),
            tone: ctx.tone.clone(),
            style_guide: ctx.style_guide.clone(),
            world_notes: ctx.world_notes.clone(),
            lore_digest: ctx.lore_digest.clone(),
            summary_text: state.summary.clone(),
            recent_narrations: state.narrations.clone(),
            vision_history: state.vision_history.clone(),
            banned_openings: state.banned_openings(),
            scene_brief: String::new(),
            scene_cast: Vec::new(),
            previous_scene_brief: state.previous_scene_brief.clone(),
            previous_scene_cast: state.previous_scene_cast.clone(),
            last_location: state.last_location.clone(),
            last_emotion: state.last_emotion.clone(),
            max_script_chars: self.cfg.max_script_chars,
            session_window_size: ctx.session_window_size,
            recent_context_override: None,
        }
    }

    fn live_pack(&self,story:&str,chapter:usize,ctx:&StoryPromptContext,state:&RollingState,before:usize,topic:&str,pending:&[PendingMemory])->Result<ContextPack> {
        let mut pack=self.build_pack(story,chapter,ctx,state);
        if let Some((_,_,number))=self.source_identity.get(&before){pack.chapter_index=*number;}
        if let Some((db,sid,pid))=&self.story_store {
            let profile=db.get_story_profile(sid)?;
            let chars=db.list_characters(sid)?;
            let memories=chars.iter().map(|c|crate::models::CharacterMemory{name:c.canonical_name.clone(),aliases:c.aliases.clone(),gender:c.gender.clone(),role:c.role.clone(),appearance:c.appearance.clone(),speech_style:c.speech_style.clone(),description:c.description.clone()}).collect::<Vec<_>>();
            // Caller có thể đã ghép Story Art cast vào bible (jobs.rs). Không ghi đè
            // làm mất phần đó; chỉ dùng bible DB khi caller không có.
            if !ctx.bible_digest.contains("STORY ART CAST") {
                pack.bible_digest=super::context_pack::format_character_bible(&memories);
            }
            for (alias, name) in chars.iter().flat_map(|c|c.aliases.iter().map(|a|(a.clone(),c.canonical_name.clone()))) {
                if !pack.name_aliases.iter().any(|(existing, _)| existing == &alias) {
                    pack.name_aliases.push((alias, name));
                }
            }
            pack.story_summary=profile.summary;pack.tone=profile.tone;
            pack.style_guide=format!("{}\n{}\nGhi chú chuẩn bị TTS: {}\nTránh các mẫu: {}",profile.style_guide,profile.narration_notes,profile.tts_notes,profile.forbidden_patterns.join("; "));
            pack.lore_digest=super::context_pack::cap_text_marked(&db.list_lore_docs(sid)?.iter().map(|d|format!("{}: {}",d.title,d.content)).collect::<Vec<_>>().join("\n"),2400);
            let mut snapshot=db.story_memory_snapshot(sid,Some(pid),Some(before))?;
            // Batch đã đọc nhưng chưa commit (cửa sổ QC 10 frame) vẫn phải hiện
            // trong prompt batch kế; chỉ áp frame < before để không lộ tương lai.
            for item in pending {
                observe_pending(&mut snapshot, pid, item, before);
            }
            for fact in snapshot.facts.iter().filter(|f|f.kind=="glossary" && f.status=="confirmed" && f.key.chars().count()>=3 && f.key!=f.value) {
                if super::speaker_lock::is_identity_label(&fact.key) || super::speaker_lock::is_identity_label(&fact.value) {
                    continue;
                }
                if !pack.name_aliases.iter().any(|(existing, _)| existing == &fact.key) {
                    pack.name_aliases.push((fact.key.clone(), fact.value.clone()));
                }
            }
            pack.memory_revision=snapshot.revision;pack.live_memory=snapshot.render(topic);
            log::info!("narra.memory.prompt story={} project={} before={} revision={} entities={} facts={}",sid,pid,before,snapshot.revision,snapshot.entities.len(),snapshot.facts.len());
        }
        Ok(pack)
    }

    /// Router handles tier retries; exhausted tiers become `NarrationRunStopped`.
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

/// Text chỉ được sang TTS khi QC đã chạy và pass, trừ khi người dùng tắt QC.
fn tts_ready_flag(qc_enabled: bool, qc_ran: bool, qc_passed: bool) -> bool {
    !qc_enabled || (qc_ran && qc_passed)
}

/// Fingerprint nguồn của một run: prompt + đường dẫn ảnh. Ảnh bị cleaner sửa tại
/// chỗ không được làm đổi fingerprint (chỉ nội dung nguồn/prompt mới là revision mới).
fn source_fingerprint<'a>(paths: impl Iterator<Item = &'a str>) -> String {
    use sha2::{Digest, Sha256};
    let mut hash = Sha256::new();
    // Chỉ nguồn ảnh/đường dẫn. Prompt và memory là revision của engine, không phải
    // nguồn mới; đổi prompt không được xoá summary/checkpoint đã commit.
    hash.update(b"narra-source-paths-v2");
    for path in paths {
        hash.update(path.as_bytes());
        // Không đọc file ảnh ở đây: run có thể 14k frame trên ổ chậm/cloud, đọc
        // header từng ảnh làm render đứng ở 0% trước batch đầu. Đổi nội dung ảnh
        // tại cùng path không làm đổi fingerprint — chấp nhận để giữ resume nhanh;
        // muốn phát hiện thay ảnh phải lưu content hash lúc import.
    }
    format!("{:x}", hash.finalize())
}

/// Chọn ngữ cảnh nối mạch khi resume: checkpoint của chính project trước frame bắt
/// đầu; chỉ mượn chương tiền nhiệm khi project chưa commit batch nào trước đó.
fn resume_source<'a>(
    contexts: &'a [crate::story_db::StoryProjectContext],
    project_id: &str,
    first_frame: usize,
    no_own_batches: bool,
) -> Option<&'a crate::story_db::StoryProjectContext> {
    let own = contexts.iter().find(|p| p.project_id == project_id)?;
    if own.last_frame >= 0 && own.last_frame < first_frame as i64 {
        return Some(own);
    }
    if !no_own_batches {
        return None;
    }
    let parent = own.predecessor_project_id.as_deref()?;
    contexts.iter().find(|p| p.project_id == parent)
}

/// Chủ đề cho xếp hạng Story Art trước khi đọc ảnh (chưa có evidence batch mới):
/// brief/cast batch trước + câu kể gần nhất + visual gần nhất.
fn vision_topic(state: &RollingState) -> String {
    let recent: Vec<String> = state.narrations.iter().rev().take(2).cloned().collect();
    let visual: Vec<String> = state.vision_history.iter().rev().take(3).cloned().collect();
    super::context_pack::cap_text(
        &[
            state.previous_scene_brief.clone(),
            state.previous_scene_cast.join(" "),
            state.last_location.clone(),
            state.last_emotion.clone(),
            recent.join(" "),
            visual.join(" "),
        ]
        .join(" "),
        1200,
    )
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
fn format_frame_event(frame_index: usize, script: &str, ev: Option<&FrameEvidence>) -> String {
    // Tóm tắt nén hành động: loại bỏ hoàn toàn các câu thoại trong ngoặc kép để tiết kiệm token
    static QUOTE_RE: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let re = QUOTE_RE.get_or_init(|| regex::Regex::new(r#""[^"]*"|“[^”]*”"#).unwrap());
    let action_only = re.replace_all(script, "").trim().to_string();

    let snippet: String = ev
        .map(|e| e.visual_event.as_str())
        .unwrap_or("")
        .chars()
        .take(VISUAL_EVENT_SNIPPET_CHARS)
        .collect();

    let text = if !action_only.is_empty() {
        action_only
    } else if !snippet.is_empty() {
        snippet.clone()
    } else {
        script.chars().take(60).collect()
    };

    if snippet.is_empty() {
        format!("F{frame_index}: {text}")
    } else {
        format!("F{frame_index} ({snippet}): {text}")
    }
}

/// Vision đôi khi trả mô tả ngoại hình vào trường name → hạ thành chưa xác nhận.
fn scrub_frame_identity(ev: &mut FrameEvidence) {
    ev.visual_event = super::types::collapse_repeated_name_words(&ev.visual_event);
    for c in &mut ev.characters {
        if super::speaker_lock::is_unknown(&c.name)
            || super::speaker_lock::looks_like_raw_id(&c.name)
            || super::speaker_lock::is_appearance_name(&c.name)
        {
            c.name.clear();
            c.confidence = 0.0;
        }
        c.name = super::types::collapse_repeated_name_words(&c.name);
    }
    for name in &mut ev.characters_visible {
        *name = super::types::collapse_repeated_name_words(name);
    }
}

/// Chuẩn hoá tên/alias + nhãn mơ hồ trên một frame evidence.
fn normalize_frame_aliases(ev: &mut FrameEvidence, aliases: &[(String, String)]) {
    let uncertain: Vec<_> = ev.characters.iter().filter(|c|c.confidence<0.85 && !c.name.is_empty() && !ev.characters.iter().any(|other|other.name==c.name && other.confidence>=0.85)).map(|c|(c.name.clone(),"người trong cảnh".to_string())).collect();
    ev.visual_event = super::narrator::normalize_names_outside_quotes(&ev.visual_event, &uncertain);
    ev.visual_event = super::narrator::normalize_names_outside_quotes(&ev.visual_event, aliases);
    for c in &mut ev.characters {
        c.name = super::narrator::normalize_names_outside_quotes(&c.name, aliases);
    }
    for name in &mut ev.characters_visible {
        *name = super::narrator::normalize_names_outside_quotes(name, aliases);
    }
    ev.location = super::narrator::replace_aliases_everywhere(&ev.location, aliases);
    for ocr in &mut ev.ocr_typed {
        ocr.speaker_id = super::narrator::normalize_names_outside_quotes(&ocr.speaker_id, aliases);
        ocr.speaker_id = super::types::collapse_repeated_name_words(&ocr.speaker_id);
        if super::speaker_lock::is_identity_label(&ocr.speaker_id)
            && !super::speaker_lock::is_generic_handle(&ocr.speaker_id)
        {
            ocr.speaker_id = "unknown_speaker".to_string();
        }
        if !aliases.is_empty() {
            let base_trans = if !ocr.translated_vi.trim().is_empty() {
                &ocr.translated_vi
            } else {
                &ocr.text
            };
            ocr.translated_vi = super::narrator::replace_aliases_everywhere(base_trans, aliases);
        }
    }
}

/// Áp evidence/proposal của batch chưa commit lên snapshot, chỉ phần trước `before`.
fn observe_pending(
    snapshot: &mut crate::story_memory::StoryMemorySnapshot,
    project: &str,
    item: &PendingMemory,
    before: usize,
) {
    let frames: Vec<FrameEvidence> = item
        .frames
        .iter()
        .filter(|f| f.frame_index < before && !f.extraction_failed)
        .cloned()
        .collect();
    if frames.is_empty() {
        return;
    }
    let proposals: Vec<_> = item
        .proposals
        .iter()
        .filter(|p| p.source_frame < before)
        .cloned()
        .collect();
    snapshot.observe(project, &frames, &proposals);
}

/// Chuẩn hoá proposal bằng đúng phép thay alias đã áp lên evidence của frame.
fn normalize_proposal_aliases(
    proposal: &mut crate::story_memory::MemoryProposal,
    aliases: &[(String, String)],
) {
    proposal.source_quote =
        super::narrator::normalize_names_outside_quotes(&proposal.source_quote, aliases);
    proposal.value = super::narrator::replace_aliases_everywhere(&proposal.value, aliases);
}

/// QC sinh lại 1 frame: giữ text/ID, thay toàn bộ evidence OCR/người nói.
fn merge_single_fix_evidence(result: &mut FrameResult, ev: &FrameEvidence) {
    result.location = ev.location.clone();
    result.scene_transition = ev.scene_transition.clone();
    result.scene_purpose = ev.frame_type.clone();
    result.visual_event = ev.visual_event.clone();
    result.emotion = ev.emotion.clone();
    result.importance_score = ev.importance;
    result.vision_confidence = ev.confidence;
    result.ocr_typed = ev.ocr_typed.clone();
    result.characters = ev.characters.clone();
    result.characters_visible = ev.characters_visible.clone();
    result.speaker_meta = ev.speaker_meta.clone();
}

/// Evidence mới phải phủ toàn bộ OCR bắt buộc cũ, đúng thứ tự và số lần.
fn keeps_required_ocr(old: &FrameEvidence, new: &FrameEvidence) -> bool {
    let old = old.must_include_lines().into_iter().map(|line| super::types::normalize_ellipsis(&line.text)).collect::<Vec<_>>();
    let new = new.must_include_lines().into_iter().map(|line| super::types::normalize_ellipsis(&line.text)).collect::<Vec<_>>();
    let mut remaining = new.iter();
    old.iter().all(|quote| remaining.any(|candidate| candidate == quote))
}

fn build_frame_result(frame_index: usize, script: &str, ev: Option<&FrameEvidence>) -> FrameResult {
    let empty = FrameEvidence::default();
    let ev = ev.unwrap_or(&empty);
    FrameResult {
        chapter_id: String::new(),scene_id:String::new(),chapter_number:0,
        memory_revision: 0,
        memory_proposals: Vec::new(),
        location: ev.location.clone(),
        scene_transition: ev.scene_transition.clone(),
        frame_index,
        narration_text: script.to_string(),
        writer_provider: String::new(),
        writer_model: String::new(),
        error: String::new(),
        warnings: Vec::new(),
        scene_purpose: ev.frame_type.clone(),
        visual_event: ev.visual_event.clone(),
        emotion: ev.emotion.clone(),
        importance_score: ev.importance,
        vision_confidence: ev.confidence,
        ocr_typed: ev.ocr_typed.clone(),
        characters_visible: ev.characters_visible.clone(),
        characters: ev.characters.clone(),
        speaker_meta: ev.speaker_meta.clone(),
    }
}

/// Trạng thái rolling xuyên batch: tóm tắt + câu kể gần nhất + history visual.
/// Adapter production: Writer dùng tier + session, Reviewer/Recap stateless.
struct RouterLlm<'a> {
    client: &'a Client,
    writer: &'a [TierTarget],
    tracker: &'a super::router::TierHealthTracker,
    session: &'a str,
    recap: &'a [TierTarget],
    on_fallback: Option<&'a (dyn Fn(&str, &str, &str) + Send + Sync)>,
    correlation_id: &'a str,
}

impl LlmClient for RouterLlm<'_> {
    fn complete<'a>(
        &'a self,
        role: LlmRole,
        messages: &'a [super::ai_call::ChatMessage],
        timeout_secs: u64,
        max_tokens: Option<u32>,
    ) -> LlmFuture<'a> {
        Box::pin(async move {
            // Tier dùng chung: Writer/Reviewer/Recap cùng danh sách cấu hình.
            let targets: &[TierTarget] = match role {
                LlmRole::Writer | LlmRole::Reviewer => self.writer,
                LlmRole::Recap => {
                    if self.recap.is_empty() {
                        self.writer
                    } else {
                        self.recap
                    }
                }
            };
            let session = matches!(role, LlmRole::Writer).then_some(self.session);
            anyhow::ensure!(!targets.is_empty(), "chưa cấu hình tier cho vai {role:?}");
            let seconds = if matches!(role, LlmRole::Recap) {
                // Batch sau chờ tối đa 3s; quá hạn giữ rolling cũ.
                timeout_secs.min(3)
            } else {
                timeout_secs
            };
            super::router::chat_complete_tiered_with_validator(
                self.client,
                targets,
                Some(self.tracker),
                std::time::Duration::from_secs(60),
                messages,
                session,
                seconds,
                max_tokens,
                |_| Ok(()),
                self.on_fallback,
                Some(self.correlation_id),
            )
            .await
        })
    }
}

#[derive(Default, Clone)]
struct RollingState {
    summary: String,
    narrations: Vec<String>,
    vision_history: Vec<String>,
    previous_scene_brief: String,
    previous_scene_cast: Vec<String>,
    last_location: String,
    last_emotion: String,
    /// Evidence/proposal của batch đã đọc nhưng chưa commit Story Art (QC 10 frame).
    /// Producer áp lên snapshot để batch kế không nhìn Story Art cũ.
    pending_memory: Vec<PendingMemory>,
    /// Trạng thái beats (rolling/recent/cursor) để journal/resume dùng lại.
    beats: beats_pipeline::BeatsState,
}

#[derive(Default, Clone)]
struct PendingMemory {
    frames: Vec<FrameEvidence>,
    proposals: Vec<crate::story_memory::MemoryProposal>,
}

/// Bỏ khỏi pending phần đã commit (frame <= `last`), giữ proposal của frame còn lại.
fn trim_pending_memory(pending: &mut Vec<PendingMemory>, last: usize) {
    for item in pending.iter_mut() {
        item.frames.retain(|f| f.frame_index > last);
        let kept: std::collections::HashSet<usize> =
            item.frames.iter().map(|f| f.frame_index).collect();
        item.proposals.retain(|p| kept.contains(&p.source_frame));
    }
    pending.retain(|item| !item.frames.is_empty());
}

impl RollingState {
    fn update_written_context(&mut self, written: &Self) {
        self.summary = written.summary.clone();
        self.narrations = written.narrations.clone();
        // Vision can be ahead of Writer: do not replace its observation history
        // nor the batch-scoped Vision context (previous_scene_*, last_*).
    }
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
            ..Default::default()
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

    /// Đồng bộ trạng thái working_state từ committed_state và các frame pending đang chờ commit
    fn sync_working(&self, pending_results: &[FrameResult]) -> Self {
        let mut working = self.clone();
        for r in pending_results {
            working.push_narration(r.narration_text.clone());
            working.push_visual(r.frame_index, &r.visual_event);
        }
        let pending_events: Vec<String> = pending_results
            .iter()
            .map(|r| format_frame_event(r.frame_index, &r.narration_text, Some(&FrameEvidence::from(r))))
            .collect();
        working.compact_summary(&pending_events);
        working
    }

    fn push_visual(&mut self, frame_index: usize, visual_event: &str) {
        if !visual_event.is_empty() {
            let prefix = format!("F{frame_index}: ");
            self.vision_history.retain(|line| !line.starts_with(&prefix));
            self.vision_history
                .push(format!("F{frame_index}: {visual_event}"));
            self.vision_history.sort_by_key(|line| line.split(':').next().and_then(|id| id.strip_prefix('F')).and_then(|id| id.parse::<usize>().ok()).unwrap_or(0));
            let excess = self.vision_history.len().saturating_sub(50);
            self.vision_history.drain(..excess);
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
    use crate::narration_v2::{gate, narrator};
    use crate::narration_v2::speaker_lock::CastLedger;
    use crate::narration_v2::types::{FrameCharacter, OcrItem, SpeakerNote};

    fn dialogue(text: &str, speaker: &str) -> OcrItem {
        OcrItem {
            text: text.into(),
            translated_vi: text.into(),
            kind: "dialogue".into(),
            speaker_id: speaker.into(),
            bbox_2d: None,
        }
    }

    #[test]
    fn single_fix_refreshes_evidence_and_speaker_meta() {
        let mut result = FrameResult {
            frame_index: 3,
            narration_text: "Sở Hưu quát lớn.".into(),
            ocr_typed: vec![dialogue("Mở cửa!", "Sở Hưu"), dialogue("Đi thôi!", "Sở Hưu")],
            speaker_meta: vec![SpeakerNote { index: 0, name: "Sở Hưu".into(), ..Default::default() }],
            visual_event: "Sở Hưu đứng trước cổng.".into(),
            ..Default::default()
        };
        let mut evidence = FrameEvidence {
            frame_index: 3,
            visual_event: "Sở Hưu đạp tung cổng.".into(),
            characters: vec![FrameCharacter { id: "char_1".into(), name: "Sở Hưu".into(), confidence: 0.9, appearance: String::new() }],
            ocr_typed: vec![dialogue("Mở cửa!", "Sở Hưu"), dialogue("Đi thôi!", "Sở Hưu"), dialogue("Cẩn thận!", "Sở Hưu")],
            speaker_meta: vec![SpeakerNote { index: 2, name: "Sở Hưu".into(), status: "confirmed".into(), ..Default::default() }],
            ..Default::default()
        };
        let old = FrameEvidence::from(&result);
        assert!(keeps_required_ocr(&old, &evidence));
        merge_single_fix_evidence(&mut result, &evidence);
        normalize_frame_aliases(&mut evidence, &[]);

        assert_eq!(result.narration_text, "Sở Hưu quát lớn.");
        assert_eq!(result.ocr_typed.len(), 3);
        assert_eq!(result.visual_event, "Sở Hưu đạp tung cổng.");
        assert_eq!(result.speaker_meta.len(), 1);
        assert_eq!(result.speaker_meta[0].index, 2);
        assert_eq!(result.characters.len(), 1);
    }

    #[test]
    fn single_fix_rejects_evidence_that_drops_ocr() {
        let old = FrameEvidence {
            frame_index: 3,
            ocr_typed: vec![dialogue("Mở cửa!", "Sở Hưu"), dialogue("Đi thôi!", "Sở Hưu")],
            ..Default::default()
        };
        let new = FrameEvidence {
            frame_index: 3,
            ocr_typed: vec![dialogue("Mở cửa!", "Sở Hưu")],
            ..Default::default()
        };
        assert!(!keeps_required_ocr(&old, &new));
    }

    #[test]
    fn single_frame_resolve_does_not_advance_ledger() {
        let mut ledger = CastLedger::default();
        let mut facts = vec![FrameEvidence {
            frame_index: 5,
            location: "Cổng tông môn".into(),
            characters: vec![FrameCharacter { id: "char_1".into(), name: "Sở Hưu".into(), confidence: 0.95, appearance: String::new() }],
            ocr_typed: vec![dialogue("Mở cửa!", "Sở Hưu")],
            ..Default::default()
        }];
        let canonicalize = |raw: &str| raw.to_string();
        let before = ledger.state_snapshot();
        let snapshot = ledger.clone();
        ledger.resolve_batch(&mut facts, &canonicalize, true);
        let after = ledger.state_snapshot();
        assert_eq!(after.0, vec![1]);
        assert_eq!(after.1, 5);
        ledger = snapshot;
        assert_eq!(ledger.state_snapshot(), before);
    }

    #[test]
    fn tts_only_after_qc_pass_unless_qc_disabled() {
        assert!(!tts_ready_flag(true, false, false), "cancel/error chưa QC không được sang TTS");
        assert!(!tts_ready_flag(true, true, false), "QC fail không được sang TTS");
        assert!(tts_ready_flag(true, true, true), "QC pass mới sang TTS");
        assert!(tts_ready_flag(false, false, false), "người dùng tắt QC thì giữ luồng cũ");
    }

    #[test]
    fn writer_updates_do_not_erase_vision_lookahead() {
        let mut vision = RollingState::default();
        vision.push_visual(12, "Khiên xuất hiện vết nứt");
        vision.push_visual(9, "Quái thú giữ khiên");
        vision.push_visual(9, "Quái thú vẫn giữ khiên");
        let written = RollingState::from_seeds(vec!["Con quái thú vẫn phòng thủ.".into()]);
        vision.update_written_context(&written);
        assert_eq!(vision.vision_history.len(), 2);
        assert!(vision.vision_history[0].starts_with("F9:"));
        assert!(vision.vision_history[1].starts_with("F12:"));
        assert_eq!(vision.narrations, written.narrations);
    }

    #[tokio::test]
    async fn vision_prefetch_is_bounded_continuous_and_writer_is_ordered() {
        use axum::{routing::post, Json, Router};
        use std::sync::{Arc, Mutex};
        #[derive(Default)]
        struct Observed {
            active: usize,
            peak: usize,
            finished: Vec<usize>,
            written: Vec<usize>,
            first_writer_ready: usize,
            fail_frame: Option<usize>,
            fail_writer: Option<usize>,
            writer_messages: Vec<String>,
            session_headers: Vec<(bool,String)>,
        }
        let observed = Arc::new(Mutex::new(Observed::default()));
        let state = observed.clone();
        let app = Router::new().route("/chat/completions", post(move |headers: axum::http::HeaderMap, Json(body): Json<serde_json::Value>| {
            let state = state.clone();
            async move {
                let messages = body["messages"].to_string();
                // Fallback Writer dùng cùng model Vision; phân biệt bằng prompt gộp.
                let vision = messages.contains("=== PHÂN TÍCH");
                if let Some(id)=headers.get("X-Session-ID") { state.lock().unwrap().session_headers.push((vision,id.to_str().unwrap().to_string())); }
                let marker = if vision { "Frame " } else { "--- FRAME " };
                let tail = messages.split(marker).last().unwrap();
                let fid: usize = tail.chars().take_while(|c| c.is_ascii_digit()).collect::<String>().parse().unwrap();
                let content = if vision {
                    { let mut s = state.lock().unwrap(); s.active += 1; s.peak = s.peak.max(s.active); }
                    tokio::time::sleep(std::time::Duration::from_millis(if fid == 0 { 180 } else { 20 })).await;
                    { let mut s = state.lock().unwrap(); s.active -= 1; s.finished.push(fid); }
                    let event = if state.lock().unwrap().fail_frame == Some(fid) { "" } else { "Hắn bước vào sân." };
                    serde_json::json!({"frames":[{"frame_index":fid,"visual_event":event,
                        "frame_type":"action","confidence":0.9,"ocr":[]}],"arc":{}})
                } else {
                    { let mut s = state.lock().unwrap(); if s.written.is_empty() { s.first_writer_ready = s.finished.len(); } s.written.push(fid); s.writer_messages.push(messages.clone()); }
                    tokio::time::sleep(std::time::Duration::from_millis(60)).await;
                    if state.lock().unwrap().fail_writer==Some(fid) { serde_json::json!({"scripts":[]}) } else { serde_json::json!({"scripts":[{"frame_index":fid,"tts_script":"Hắn bước vào sân."}]}) }
                };
                Json(serde_json::json!({"choices":[{"message":{"content":content.to_string()}}]}))
            }
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });
        let dir = std::env::temp_dir().join(format!("narra-prefetch-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let image = dir.join("frame.png");
        image::RgbImage::new(8, 8).save(&image).unwrap();
        let frames: Vec<_> = (0..12)
            .map(|index| FrameRef {
                index,
                image_path: image.to_string_lossy().into(),
            })
            .collect();
        let mut cfg = NarrationEngineV2::default();
    cfg.writer_mode = "legacy".to_string();
        cfg.batch_size = 1;
        cfg.analyst.tiers = vec![crate::models::NarrationTier {
            provider_id: "mock".into(),
            model: "test-vision".into(),
        }];
        let engine = TwoCallNarrationEngine::new(
            String::new(),
            base.clone(),
            "test-vision".into(),
            cfg,
            vec![AiProvider {
                id: "mock".into(),
                name: "Mock".into(),
                base_url: base,
                api_key: String::new(),
                enabled: true,
            }],
        )
        .without_qc();
        let result = tokio::time::timeout(
            std::time::Duration::from_secs(5),
            engine.run(
                &frames,
                "test",
                0,
                &StoryPromptContext::default(),
                vec![],
                None,
                None,
                None,
                None,
                None,
            ),
        )
        .await
        .unwrap()
        .unwrap();
        let s = observed.lock().unwrap();
        assert_eq!(s.peak, 5);
        assert!(s.first_writer_ready > 1 && s.first_writer_ready <= 10);
        assert_eq!(s.written, (0..12).collect::<Vec<_>>());
        assert_ne!(s.finished, (0..12).collect::<Vec<_>>());
        assert_eq!(
            result.iter().map(|r| r.frame_index).collect::<Vec<_>>(),
            s.written
        );
        drop(s);
        // Cancellation must drop lookahead even when results are already pending.
        let cancel = std::sync::atomic::AtomicBool::new(false);
        let check = || cancel.load(std::sync::atomic::Ordering::SeqCst);
        let done = |_: &[FrameResult], _: bool| { cancel.store(true, std::sync::atomic::Ordering::SeqCst); Ok(()) };
        let cancelled = tokio::time::timeout(
            std::time::Duration::from_secs(2),
            engine.run(
                &frames,
                "cancel",
                0,
                &StoryPromptContext::default(),
                vec![],
                Some(&check),
                Some(&done),
                None,
                None,
                None,
            ),
        )
        .await
        .unwrap()
        .unwrap();
        // QC gom cửa sổ 10 frame nên lần ghi đầu tiên chứa đủ 10 kết quả.
        assert_eq!(cancelled.len(), 10);
        // A failed middle frame preserves committed results and never reaches the writer.
        {
            let mut s = observed.lock().unwrap();
            s.fail_frame = Some(2);
            s.written.clear();
        }
        let failed = tokio::time::timeout(
            std::time::Duration::from_secs(20),
            engine.run(
                &frames,
                "failed",
                0,
                &StoryPromptContext::default(),
                vec![],
                None,
                None,
                None,
                None,
                None,
            ),
        )
        .await
        .unwrap()
        .unwrap_err();
        let stopped = failed.downcast::<NarrationRunStopped>().unwrap();
        assert_eq!(stopped.frame_index, 2);
        assert_eq!(stopped.partial_results.len(), 2);
        assert_eq!(observed.lock().unwrap().written, vec![0, 1]);
        // Exhausted Writer must stop with committed past; it cannot fabricate scripts from Vision.
        *observed.lock().unwrap() = Observed { fail_writer:Some(1), ..Default::default() };
        let mut strict=TwoCallNarrationEngine::new(engine.api_key.clone(),engine.base_url.clone(),engine.model.clone(),engine.cfg.clone(),engine.providers.clone()).without_qc();strict.cfg.analyst_timeout_secs=1;
        let stopped=strict.run(&frames[..3],"writer-fail",0,&StoryPromptContext::default(),vec![],None,None,None,None,None).await.unwrap_err().downcast::<NarrationRunStopped>().unwrap();
        assert_eq!(stopped.partial_results.len(),1);assert_eq!(stopped.frame_index,1);
        *observed.lock().unwrap()=Observed::default();
        let fail_commit=|_:&[FrameResult], _:bool| -> Result<()> { anyhow::bail!("disk full") };
        let stopped=engine.run(&frames[..2],"disk-fail",0,&StoryPromptContext::default(),vec![],None,Some(&fail_commit),None,None,None).await.unwrap_err().downcast::<NarrationRunStopped>().unwrap();assert!(stopped.partial_results.is_empty());assert!(stopped.reason.contains("disk full"));
        // Linked story: ordered shared sessions, source text between holes, and reuse in a new project.
        *observed.lock().unwrap() = Observed::default();
        let db=Arc::new(crate::story_db::StoryDb::new(std::path::Path::new(":memory:")).unwrap());
        let story=db.create_story("Linked").unwrap();
        let linked=TwoCallNarrationEngine::new(engine.api_key.clone(),engine.base_url.clone(),engine.model.clone(),engine.cfg.clone(),engine.providers.clone()).without_qc()
            .with_story_store(Some(db.clone()),Some(&story.id),"chapter-A")
            .with_source_narrations(vec![(1,"Nhân vật phụ vừa rời sân.".into())]);
        let holes=vec![frames[0].clone(),frames[2].clone()];
        let result=linked.run(&holes,&story.id,0,&StoryPromptContext::default(),vec![],None,None,None,None,None).await.unwrap();
        assert_eq!(result.len(),2);
        { let s=observed.lock().unwrap(); assert_eq!(s.peak,1); assert_eq!(s.finished,vec![0,2]); assert!(s.writer_messages[1].contains("Nhân vật phụ vừa rời sân.")); }
        let next=TwoCallNarrationEngine::new(engine.api_key.clone(),engine.base_url.clone(),engine.model.clone(),engine.cfg.clone(),engine.providers.clone()).without_qc()
            .with_story_store(Some(db.clone()),Some(&story.id),"chapter-B");
        db.set_project_predecessor(&story.id,"chapter-B",Some("chapter-A")).unwrap();
        next.run(&frames[..1],&story.id,0,&StoryPromptContext::default(),vec![],None,None,None,None,None).await.unwrap();
        let profile=db.get_story_profile(&story.id).unwrap();
        assert_eq!(profile.sessions.len(),2);
        assert_eq!(profile.project_contexts.iter().find(|p|p.project_id=="chapter-B").unwrap().predecessor_project_id.as_deref(),Some("chapter-A"));
        { let s=observed.lock().unwrap(); let visions:Vec<_>=s.session_headers.iter().filter(|(v,_)|*v).map(|(_,id)|id).collect(); let writers:Vec<_>=s.session_headers.iter().filter(|(v,_)|!*v).map(|(_,id)|id).collect(); assert_eq!(visions[0],visions[1]);assert_eq!(writers[0],writers[1]);assert_eq!(visions[0],*visions.last().unwrap());assert_eq!(writers[0],*writers.last().unwrap());assert_ne!(visions[0],writers[0]); }
        let guard=db.narration_lock(&story.id).lock_owned().await;
        let cancelled=||true;
        let stopped=tokio::time::timeout(std::time::Duration::from_secs(1),next.run(&frames[..1],&story.id,0,&StoryPromptContext::default(),vec![],Some(&cancelled),None,None,None,None)).await.unwrap().unwrap();
        assert!(stopped.is_empty());drop(guard);
        server.abort();
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn test_dynamic_ai_config_resolves_new_tiers() {
        let mut cfg = NarrationEngineV2::default();
    cfg.writer_mode = "legacy".to_string();
        cfg.analyst.tiers = vec![crate::models::NarrationTier {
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
            &dyn_cfg.cfg.analyst.tiers,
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
            &updated_cfg.cfg.analyst.tiers,
            &updated_cfg.providers,
            &updated_cfg.base_url,
            &updated_cfg.api_key,
            &updated_cfg.model,
        );

        assert_eq!(updated_targets.len(), 1);
        assert_eq!(updated_targets[0].base_url, "https://p2.api/v1");
        assert_eq!(updated_targets[0].api_key, "k2");
    }

    #[tokio::test]
    async fn analyst_failure_splits_batch_into_single_frame_calls() {
        use axum::{routing::post, Json, Router};
        let app = Router::new().route("/chat/completions", post(|Json(body): Json<serde_json::Value>| async move {
            let messages = body["messages"].to_string();
            if messages.contains("=== PHÂN TÍCH") {
                let frames = messages.matches("Ảnh ").count();
                if frames > 1 {
                    return (
                        axum::http::StatusCode::BAD_REQUEST,
                        Json(serde_json::json!({"error":{"message":"batch too large","code":"invalid_request"}})),
                    );
                }
                let fid: usize = messages
                    .split("Frame ")
                    .last()
                    .unwrap()
                    .chars()
                    .take_while(|c| c.is_ascii_digit())
                    .collect::<String>()
                    .parse()
                    .unwrap();
                return (
                    axum::http::StatusCode::OK,
                    Json(serde_json::json!({"choices":[{"message":{"content":serde_json::json!({
                        "frames":[{"frame_index":fid,"visual_event":"Hắn bước vào sân.","frame_type":"action","confidence":0.9,"ocr":[]}],
                        "arc":{}
                    }).to_string()}}]})),
                );
            }
            let ids: Vec<usize> = messages
                .split("--- FRAME ")
                .skip(1)
                .filter_map(|tail| tail.chars().take_while(|c| c.is_ascii_digit()).collect::<String>().parse().ok())
                .collect();
            let scripts: Vec<_> = ids
                .iter()
                .map(|id| serde_json::json!({"frame_index":id,"tts_script":"Hắn bước vào sân."}))
                .collect();
            (
                axum::http::StatusCode::OK,
                Json(serde_json::json!({"choices":[{"message":{"content":serde_json::json!({"scripts":scripts}).to_string()}}]})),
            )
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let dir = std::env::temp_dir().join(format!("narra-split-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let image = dir.join("frame.png");
        image::RgbImage::new(8, 8).save(&image).unwrap();
        let frames: Vec<_> = (0..4)
            .map(|index| FrameRef { index, image_path: image.to_string_lossy().into() })
            .collect();
        let mut cfg = NarrationEngineV2::default();
    cfg.writer_mode = "legacy".to_string();
        cfg.batch_size = 2;
        cfg.analyst.tiers = vec![crate::models::NarrationTier { provider_id: "mock".into(), model: "test-vision".into() }];
        cfg.analyst.tiers = vec![crate::models::NarrationTier { provider_id: "mock".into(), model: "test-writer".into() }];
        let engine = TwoCallNarrationEngine::new(
            String::new(),
            base.clone(),
            "test-vision".into(),
            cfg,
            vec![AiProvider { id: "mock".into(), name: "Mock".into(), base_url: base, api_key: String::new(), enabled: true }],
        )
        .without_qc();
        let result = tokio::time::timeout(
            std::time::Duration::from_secs(30),
            engine.run(&frames, "split", 0, &StoryPromptContext::default(), vec![], None, None, None, None, None),
        )
        .await
        .unwrap()
        .unwrap();
        assert_eq!(result.iter().map(|r| r.frame_index).collect::<Vec<_>>(), (0..4).collect::<Vec<_>>());
        server.abort();
    }

    #[test]
    fn fingerprint_is_path_only_and_does_not_read_images() {
        let dir = std::env::temp_dir().join(format!("narra-fp-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let image = dir.join("frame.png");
        image::RgbImage::new(8, 8).save(&image).unwrap();
        let path = image.to_string_lossy().to_string();
        let before = source_fingerprint(std::iter::once(path.as_str()));
        image::RgbImage::from_pixel(8, 8, image::Rgb([255, 0, 0])).save(&image).unwrap();
        image::RgbImage::new(16, 8).save(&image).unwrap();
        // Không đọc nội dung/kích thước: run 14k frame không được block ở 0%.
        assert_eq!(before, source_fingerprint(std::iter::once(path.as_str())));
        assert_ne!(before, source_fingerprint(std::iter::once("/khac/frame.png")));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn predecessor_summary_only_without_own_committed_batches() {
        let ctx = |id: &str, last: i64, pred: Option<&str>| crate::story_db::StoryProjectContext {
            project_id: id.into(), summary: format!("s-{id}"), recent_narrations: vec![],
            updated_at: 0, predecessor_project_id: pred.map(str::to_string), last_frame: last,
        };
        let contexts = vec![ctx("A", 10, None), ctx("B", -1, Some("A"))];
        assert_eq!(resume_source(&contexts, "B", 20, true).unwrap().project_id, "A");
        assert!(resume_source(&contexts, "B", 20, false).is_none());
        let contexts = vec![ctx("A", 10, None), ctx("B", 12, Some("A"))];
        assert_eq!(resume_source(&contexts, "B", 20, false).unwrap().project_id, "B");
        assert!(resume_source(&contexts, "B", 12, false).is_none());
    }

    #[test]
    fn memory_proposal_aliases_match_normalized_evidence() {
        let mut proposal = crate::story_memory::MemoryProposal {
            kind: "fact".into(),
            key: "hành động".into(),
            value: "Lão Ngụy bước vào sân".into(),
            source_frame: 3,
            source_quote: "Lão Ngụy bước vào sân".into(),
            confidence: 0.9,
        };
        normalize_proposal_aliases(&mut proposal, &[("Lão Ngụy".into(), "Ngụy Vô Tiện".into())]);
        assert_eq!(proposal.source_quote, "Ngụy Vô Tiện bước vào sân");
        assert_eq!(proposal.value, "Ngụy Vô Tiện bước vào sân");

        // Round-trip Story Art: proposal đã chuẩn hoá vẫn ground trên evidence đã đổi tên.
        let evidence = FrameEvidence {
            frame_index: 3,
            visual_event: "Ngụy Vô Tiện bước vào sân".into(),
            ..Default::default()
        };
        let mut snapshot = crate::story_memory::StoryMemorySnapshot::default();
        snapshot.observe("P", &[evidence], &[proposal]);
        assert!(
            snapshot.facts.iter().any(|f| f.value.contains("Ngụy Vô Tiện")),
            "{:?}",
            snapshot.facts
        );
    }

    #[test]
    fn test_author_narration_fallback_preserves_dialogue_and_thought() {
        let ev = FrameEvidence {
            frame_index: 0,
            visual_event: "Chiến binh đi trong đêm".into(),
            ocr_typed: vec![
                OcrItem {
                    text: "Người chiến binh vượt qua thung lũng hoang vắng.".into(),
                    translated_vi: "Người chiến binh vượt qua thung lũng hoang vắng.".into(),
                    kind: "narration".into(),
                    speaker_id: "".into(),
                    bbox_2d: None,
                },
                OcrItem {
                    text: "Hãy cứu tôi ngay!".into(),
                    translated_vi: "Hãy cứu tôi ngay!".into(),
                    kind: "dialogue".into(),
                    speaker_id: "Dân làng".into(),
                    bbox_2d: None,
                },
                OcrItem {
                    text: "Phải thật cẩn thận.".into(),
                    translated_vi: "Phải thật cẩn thận.".into(),
                    kind: "inner_thought".into(),
                    speaker_id: "Chiến binh".into(),
                    bbox_2d: None,
                },
            ],
            speaker_meta: vec![
                SpeakerNote { index: 1, name: "Dân làng".into(), status: "confirmed".into(), source: "vision".into(), ..Default::default() },
                SpeakerNote { index: 2, name: "Chiến binh".into(), status: "confirmed".into(), source: "vision".into(), ..Default::default() },
            ],
            ..Default::default()
        };

        // Kịch bản audit P1-1: script gộp ban đầu chỉ có thoại mà thiếu hộp dẫn
        let existing_script = "Dân làng kêu lên: \"Hãy cứu tôi ngay!\".";
        assert!(!narrator::author_narration_covered(&ev, existing_script));

        // Dựng lại bằng build_evidence_fallback: phải đồng thời chứa hộp dẫn VÀ câu thoại VÀ suy nghĩ
        let unified = narrator::build_evidence_fallback(&ev, Some(existing_script));
        assert!(unified.contains("Người chiến binh vượt qua thung lũng hoang vắng."));
        assert!(unified.contains("\"Hãy cứu tôi ngay!\""));
        assert!(unified.contains("\"Phải thật cẩn thận.\""));
        assert!(unified.contains("thầm nghĩ") || unified.contains("Chiến binh"));

        // Kiểm tra thứ tự chuỗi OCR bắt buộc không bị phá vỡ
        assert!(gate::validate_ocr_sequence(&unified, &ev));
    }

    #[test]
    fn test_duplicate_dialogue_different_speakers_preserved() {
        let ev = FrameEvidence {
            frame_index: 1,
            visual_event: "Hai người cùng hét lên".into(),
            ocr_typed: vec![
                OcrItem {
                    text: "Cẩn thận!".into(),
                    translated_vi: "Cẩn thận!".into(),
                    kind: "dialogue".into(),
                    speaker_id: "Lâm Mặc Ngữ".into(),
                    bbox_2d: None,
                },
                OcrItem {
                    text: "Cẩn thận!".into(),
                    translated_vi: "Cẩn thận!".into(),
                    kind: "dialogue".into(),
                    speaker_id: "Ninh Y Y".into(),
                    bbox_2d: None,
                },
            ],
            speaker_meta: vec![
                SpeakerNote { index: 0, name: "Lâm Mặc Ngữ".into(), status: "confirmed".into(), source: "vision".into(), ..Default::default() },
                SpeakerNote { index: 1, name: "Ninh Y Y".into(), status: "confirmed".into(), source: "vision".into(), ..Default::default() },
            ],
            ..Default::default()
        };

        let fallback = narrator::build_evidence_fallback(&ev, None);
        assert!(gate::validate_ocr_sequence(&fallback, &ev));
        assert_eq!(fallback.matches("\"Cẩn thận!\"").count(), 2);
    }

    #[test]
    fn test_sync_working_state_order_and_checkpoint_isolation() {
        let mut committed = RollingState::default();
        // Giả lập commit 10 frame (F0..F9)
        for i in 0..10 {
            committed.push_narration(format!("Câu kể frame {i}"));
            committed.push_visual(i, &format!("Sự kiện {i}"));
        }
        committed.compact_summary(&["Tóm tắt F0..F9".into()]);

        // Giả lập 2 frame dở (F10, F11) của batch 4 (batch size 3) chưa commit
        let pending = vec![
            FrameResult {
                frame_index: 10,
                narration_text: "Câu kể frame 10".into(),
                visual_event: "Sự kiện 10".into(),
                ..Default::default()
            },
            FrameResult {
                frame_index: 11,
                narration_text: "Câu kể frame 11".into(),
                visual_event: "Sự kiện 11".into(),
                ..Default::default()
            },
        ];

        // Working state bao gồm cả 12 frame tuần tự
        let working = committed.sync_working(&pending);
        assert_eq!(working.narrations.len(), 12);
        for i in 0..12 {
            assert_eq!(working.narrations[i], format!("Câu kể frame {i}"));
        }

        // Checkpoint của committed state (F9) tuyệt đối KHÔNG chứa F10, F11
        assert_eq!(committed.narrations.len(), 10);
        assert_eq!(committed.narrations.last().unwrap(), "Câu kể frame 9");
        assert!(!committed.summary.contains("10"));
        assert!(!committed.summary.contains("11"));
    }

    #[test]
    fn test_validate_script_contract_blocks_hallucinations() {
        let ev = FrameEvidence {
            frame_index: 0,
            visual_event: "Một cánh cửa mở ra trong lâu đài".into(),
            location: "Lâu đài".into(),
            emotion: "Bình thường".into(),
            ocr_typed: vec![],
            ..Default::default()
        };

        let mut bad_scripts = HashMap::new();
        // Bịa số 300 năm
        bad_scripts.insert(0, "Sau 300 năm, hắn trở thành hoàng đế.".into());
        let res = narrator::validate_script_contract(&[ev.clone()], &bad_scripts);
        assert!(res.is_err());
        assert!(res.unwrap_err().to_string().contains("300"));

        // Dùng cụm từ góc máy camera
        let mut camera_scripts = HashMap::new();
        camera_scripts.insert(0, "Cận cảnh cánh cửa đang mở ra từ từ.".into());
        let res_cam = narrator::validate_script_contract(&[ev.clone()], &camera_scripts);
        assert!(res_cam.is_err());
        assert!(res_cam.unwrap_err().to_string().contains("góc máy"));

        // Script hợp lệ, bám đúng evidence
        let mut good_scripts = HashMap::new();
        good_scripts.insert(0, "Cánh cửa trong lâu đài chậm rãi mở ra.".into());
        assert!(narrator::validate_script_contract(&[ev], &good_scripts).is_ok());
    }

}

/// Fallback hiếm: nhờ chính model vision của Analyst chỉ ra vùng chữ cần xóa
/// khi RapidOCR không bắt được quote nào. Trả về các box chuẩn hóa 0..1000.
async fn locate_ad_regions_with_ai(
    client: &Client,
    base_url: &str,
    api_key: &str,
    model: &str,
    path: &std::path::Path,
) -> Option<Vec<[u32; 4]>> {
    use super::ai_call::{chat_single, encode_image_base64, ChatMessage};
    let (mime, data) = encode_image_base64(&path.to_string_lossy())?;
    let messages = vec![
        ChatMessage::system(
            "Bạn là bộ lọc vùng chữ quảng cáo/logo nhóm dịch/watermark trong ảnh truyện. Chỉ trả JSON.",
        ),
        ChatMessage::user_multimodal(
            "Chỉ ra các vùng chữ quảng cáo, logo nhóm dịch, watermark, credit, link web cần xóa (không gồm thoại truyện). Trả JSON {\"regions\":[[ymin,xmin,ymax,xmax],...]} chuẩn hóa 0..1000. Không có thì {\"regions\":[]}.".to_string(),
            vec![(mime, data)],
        ),
    ];
    let raw = chat_single(
        client,
        base_url,
        api_key,
        model,
        &messages,
        None,
        std::time::Duration::from_secs(120),
        Some(600),
    )
    .await
    .ok()?;
    let value: serde_json::Value = serde_json::from_str(raw.trim()).ok().or_else(|| {
        let start = raw.find('{')?;
        let end = raw.rfind('}')?;
        serde_json::from_str(&raw[start..=end]).ok()
    })?;
    let arr = value.get("regions")?.as_array()?;
    let mut regions = Vec::new();
    for item in arr {
        let Some(values) = item.as_array() else { continue };
        if values.len() != 4 {
            continue;
        }
        let nums: Vec<u32> = values
            .iter()
            .filter_map(|n| n.as_f64())
            .map(|n| n.clamp(0.0, 1000.0) as u32)
            .collect();
        if nums.len() == 4 && nums[2] > nums[0] && nums[3] > nums[1] {
            regions.push([nums[0], nums[1], nums[2], nums[3]]);
        }
    }
    Some(regions)
}

