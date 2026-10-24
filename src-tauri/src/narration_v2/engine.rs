use futures_util::{stream, StreamExt};
use std::collections::{BTreeMap, HashMap};
use std::future::Future;

use anyhow::Result;
use log::{info, warn};
use reqwest::Client;

use crate::models::{AiProvider, NarrationEngineV2};

use super::analyst::SceneAnalyst;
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
    speaker_ledger: std::sync::Mutex<super::speaker_lock::CastLedger>,
    /// QC 10 frame/lần bật mặc định ở production; test/local mock tắt được.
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
            speaker_ledger: std::sync::Mutex::new(super::speaker_lock::CastLedger::new()),
            qc_enabled: true,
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
            event_hub: None,
            correlation_id: uuid::Uuid::new_v4().simple().to_string(),
        }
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
        on_batch_done: Option<&(dyn Fn(&[FrameResult]) -> Result<()> + Send + Sync)>,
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
        let mut saved_summary = String::new();
        let mut run_fingerprint = String::new();
        if let Some((db, sid, pid)) = &self.story_store {
            db.ensure_project_lineage(sid, pid)?;
            db.recover_story_batches(sid, pid, &self.source_narrations)?;
            use sha2::{Digest, Sha256};
            let mut hash = Sha256::new();
            // Learned memory and style edits are revisions, not source changes.
            hash.update(b"narra-story-memory-v1");
            hash.update(super::analyst::ANALYST_SYSTEM_PROMPT.as_bytes());
            hash.update(super::analyst::ANALYST_POLICY.as_bytes());
            hash.update(super::narrator::NARRATOR_SYSTEM_PROMPT.as_bytes());
            hash.update(super::narrator::NARRATOR_POLICY.as_bytes());
            let images = if self.source_images.is_empty() { frames.iter().map(|f| f.image_path.clone()).collect() } else { self.source_images.clone() };
            for path in images {
                hash.update(path.as_bytes());
                if let Ok(metadata) = std::fs::metadata(&path) {
                    hash.update(metadata.len().to_le_bytes());
                    if let Ok(time) = metadata.modified().and_then(|t|t.duration_since(std::time::UNIX_EPOCH).map_err(std::io::Error::other)) { hash.update(time.as_nanos().to_le_bytes()); }
                }
            }
            run_fingerprint=format!("{:x}",hash.finalize());
            db.prepare_narration_run(sid,pid,frames[0].index,&run_fingerprint)?;
            db.prepare_story_memory(sid,pid,frames[0].index,&run_fingerprint)?;
            db.import_prior_evidence(sid,pid,frames[0].index,&run_fingerprint,&self.source_evidence,&self.source_narrations)?;
            let profile = db.get_story_profile(sid)?;
            let own = profile.project_contexts.iter().find(|p| p.project_id == *pid);
            let saved = own.filter(|p| p.last_frame >= 0 && p.last_frame < frames[0].index as i64)
                .or_else(|| own.and_then(|p| p.predecessor_project_id.as_ref()).and_then(|parent| profile.project_contexts.iter().find(|p| &p.project_id == parent)));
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
        let vision_pack = self.build_pack(
            story_id,
            chapter_index,
            ctx,
            &vision_state,
        );
        let shared_vision_state = std::sync::Arc::new(std::sync::Mutex::new(vision_state.clone()));
        let mut chunks:Vec<Vec<FrameRef>>=Vec::new();
        for frame in frames {
            let new_chunk=chunks.last().is_none_or(|c|c.len()>=self.cfg.batch_size.max(1) || c.last().unwrap().index+1!=frame.index || self.source_identity.get(&c.last().unwrap().index).map(|i|&i.0)!=self.source_identity.get(&frame.index).map(|i|&i.0));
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
                    let pack = &vision_pack;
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
                            cb("analyst", batch[0].index, batch.last().unwrap().index);
                        }
                        let mut current_vision_state = shared_vision_state.lock().unwrap().clone();
                        current_vision_state.vision_history.retain(|line| line.split(':').next().and_then(|id| id.strip_prefix('F')).and_then(|id| id.parse::<usize>().ok()).is_some_and(|id| id < batch[0].index));
                        let source_recent: Vec<_> = self.source_narrations.iter().filter(|(i,_)| *i < batch[0].index).map(|(_,text)| text.clone()).collect();
                        if self.source_narrations.iter().any(|(i,_)| *i + 1 == batch[0].index) {
                            let summary = current_vision_state.summary.clone();
                            let history = current_vision_state.vision_history.clone();
                            current_vision_state = RollingState::from_seeds(source_recent);
                            current_vision_state.summary = summary;
                            current_vision_state.vision_history = history;
                        }
                        let current_pack = self.live_pack(story_id,chapter_index,ctx,&current_vision_state,batch[0].index,"");
                        let _initial_pack = pack;
                        let started = std::time::Instant::now();
                        // One ordered Vision conversation per story/provider/model.
                        let session = if self.use_sessions && self.vision_sessions {
                            story_session_id(story_id, "vision")
                        } else {
                            String::new()
                        };
                        let output = self
                            .call_with_retry("analyst", batch[0].index as i32, || {
                                async {
                                let pack=current_pack.as_ref().map_err(|e|anyhow::anyhow!(e.to_string()))?;
                                analyst.analyze(
                                    &targets,
                                    Some(&tracker),
                                    &batch,
                                    pack,
                                    &session,
                                    on_fallback,
                                    Some(&self.correlation_id),
                                )
                                .await
                                }
                            })
                            .await;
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
            let mut state = RollingState::from_seeds(seed_recent_narrations);
            state.summary = saved_summary;
            let mut results = Vec::with_capacity(frames.len());
            let mut previous_events = Vec::new();
            let mut pending = BTreeMap::new();
            let base_writer_session = self
                .use_sessions
                .then(|| story_session_id(story_id, "writer"))
                .unwrap_or_default();
            let mut last_written_frame = frames[0].index.saturating_sub(1);
            let mut to_persist: Vec<FrameResult> = Vec::new();
            let mut last_flushed_evidence: Option<FrameEvidence> = None;
            macro_rules! flush_pending {
                ($do_qc:expr, $buffer:expr) => {{
                    let cfg = self.current_config(config_resolver);
                    let tracker = self.health_tracker.clone()
                        .with_current_providers(cfg.providers.clone())
                        .with_role("writer");
                    let qc_tiers = if cfg.cfg.qc.tiers.is_empty() {
                        cfg.cfg.narrator.tiers.clone()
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
                    let mut moved_state = std::mem::take(&mut state);
                    let flushed = self.flush_group(
                        $buffer,
                        last_flushed_evidence.as_ref(),
                        &qc_targets,
                        &tracker,
                        story_id,
                        chapter_index,
                        ctx,
                        &mut moved_state,
                        &run_fingerprint,
                        $do_qc && self.qc_enabled,
                        cfg.cfg.max_script_chars,
                        &mut results,
                        on_batch_done,
                        on_step,
                        on_fallback,
                        &consumer_vision_state,
                    ).await;
                    state = moved_state;
                    if flushed.is_ok() {
                        last_flushed_evidence = results.last().map(FrameEvidence::from);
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
                    for text in &gap { state.push_narration(text.clone()); }
                    state.compact_summary(&gap);
                    consumer_vision_state.lock().unwrap().update_written_context(&state);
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
                        let targets = resolve_tiers(
                            &cfg.cfg.narrator.tiers,
                            &cfg.providers,
                            &cfg.base_url,
                            &cfg.api_key,
                            &cfg.model,
                        );
                        let tracker = self.health_tracker.clone().with_current_providers(cfg.providers.clone()).with_role("writer");
                        let narrator =
                            BatchNarrator::new(self.client.clone(), cfg.cfg.narrator_timeout_secs);
                        let started = std::time::Instant::now();
                        let result = self
                            .process_batch(
                                &narrator,
                                &targets,
                                &tracker,
                                cfg.cfg.max_script_chars,
                                batch,
                                analyst_out,
                                story_id,
                                &writer_session,
                                chapter_index,
                                ctx,
                                &previous_events,
                                &mut state,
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
                        to_persist.extend(batch_results);
                        while to_persist.len() >= super::qc::QC_EVERY_FRAMES {
                            let mut window: Vec<FrameResult> =
                                to_persist.drain(..super::qc::QC_EVERY_FRAMES).collect();
                            flush_pending!(true, &mut window)?;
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
    async fn process_batch(
        &self,
        narrator: &BatchNarrator,
        narrator_targets: &[TierTarget],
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
        on_step: Option<&(dyn Fn(&str, usize, usize) + Send + Sync)>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: &str,
    ) -> Result<Vec<FrameResult>> {
        let topic=analyst_out.frames.iter().map(|f|format!("{} {}",f.visual_event,f.characters_visible.join(" "))).collect::<Vec<_>>().join(" ");
        let mut pack = self.live_pack(story_id,chapter_index,ctx,state,batch[0].index,&topic)?;
        pack.max_script_chars = max_script_chars;
        pack.scene_brief = super::context_pack::cap_text(&analyst_out.scene_brief, 600);
        let aliases = pack.name_aliases.clone();
        pack.scene_cast = analyst_out
            .scene_cast
            .iter()
            .map(|name| super::narrator::replace_aliases_everywhere(name, &aliases))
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
        let memory_proposals=analyst_out.memory_proposals;
        if let Some((db,sid,pid))=&self.story_store {
            let mut preview=db.story_memory_snapshot(sid,Some(pid),Some(first_fid))?;
            preview.observe(pid,&facts,&memory_proposals);
            preview.resolve_frames(pid,&mut facts);
            pack.live_memory=preview.render(&topic);
        }
        for ev in &mut facts {
            let uncertain: Vec<_> = ev.characters.iter().filter(|c|c.confidence<0.85 && !c.name.is_empty() && !ev.characters.iter().any(|other|other.name==c.name && other.confidence>=0.85)).map(|c|(c.name.clone(),if c.appearance.is_empty(){"người trong cảnh".to_string()}else{c.appearance.clone()})).collect();
            ev.visual_event=super::narrator::normalize_names_outside_quotes(&ev.visual_event,&uncertain);
            ev.visual_event = super::narrator::normalize_names_outside_quotes(&ev.visual_event, &pack.name_aliases);
            for c in &mut ev.characters {
                c.name = super::narrator::normalize_names_outside_quotes(&c.name, &pack.name_aliases);
            }
            for name in &mut ev.characters_visible {
                *name = super::narrator::normalize_names_outside_quotes(name, &pack.name_aliases);
            }
            ev.location = super::narrator::replace_aliases_everywhere(&ev.location, &pack.name_aliases);
            for ocr in &mut ev.ocr_typed {
                ocr.speaker_id = super::narrator::normalize_names_outside_quotes(&ocr.speaker_id, &pack.name_aliases);
                if !pack.name_aliases.is_empty() {
                    let base_trans = if !ocr.translated_vi.trim().is_empty() {
                        &ocr.translated_vi
                    } else {
                        &ocr.text
                    };
                    ocr.translated_vi = super::narrator::replace_aliases_everywhere(base_trans, &pack.name_aliases);
                }
            }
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

        if let Some(cb) = on_step {
            cb("narrator", first_fid, last_fid);
        }

        // ── CALL 2: Narrator ──
        let tracker_ref = tracker;
        let (scripts, writer_tier) = self
            .call_with_retry("narrator", first_fid_i32, || {
                narrator.write_batch(narrator_targets, Some(tracker_ref), &facts, &pack,
                    &arc_guidance, previous_events, writer_session_id, on_fallback, Some(correlation_id))
            }).await?;
        anyhow::ensure!(!scripts.is_empty(), "Writer không trả lời dẫn; dừng để giữ chất lượng");

        let scripts = scripts.into_iter().map(|(i,text)| (i,super::narrator::replace_aliases_everywhere(&text, &pack.name_aliases))).collect();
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

        // Panel chỉ có chữ: Writer bỏ sót nội dung thì dùng lời dẫn nguồn, không để
        // câu mô tả chung chung thay mất tên nơi chốn/nhân vật/con số.
        for ev in &facts {
            let Some(source) = super::narrator::text_only_narration_source(ev) else { continue };
            let script = final_scripts.get(&ev.frame_index).cloned().unwrap_or_default();
            if super::narrator::text_only_narration_covered(ev, &script) {
                continue;
            }
            info!(
                "v2.text_only_fallback correlation_id={} frame={}",
                correlation_id, ev.frame_index
            );
            warnings.push(format!("frame {}: panel chỉ có chữ, dùng lời dẫn nguồn", ev.frame_index));
            final_scripts.insert(ev.frame_index, source);
        }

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
            if let Some(target) = narrator_targets.iter().find(|t| t.label == writer_tier) {
                result.writer_provider = if target.provider_id.is_empty() { target.label.clone() } else { target.provider_id.clone() };
                result.writer_model = target.model.clone();
            }
            batch_results.push(result);
        }
        state.compact_summary(&summary_events);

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
        tracker: &super::router::TierHealthTracker,
        story_id: &str,
        chapter_index: usize,
        ctx: &StoryPromptContext,
        state: &mut RollingState,
        run_fingerprint: &str,
        do_qc: bool,
        max_script_chars: usize,
        results: &mut Vec<FrameResult>,
        on_batch_done: Option<&(dyn Fn(&[FrameResult]) -> Result<()> + Send + Sync)>,
        on_step: Option<&(dyn Fn(&str, usize, usize) + Send + Sync)>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        vision_state: &std::sync::Arc<std::sync::Mutex<RollingState>>,
    ) -> Result<()> {
        if pending.is_empty() {
            return Ok(());
        }
        let first = pending[0].frame_index;
        let last = pending.last().map(|r| r.frame_index).unwrap_or(first);

        if do_qc {
            let prev_script = state
                .narrations
                .len()
                .checked_sub(pending.len())
                .and_then(|index| index.checked_sub(1))
                .and_then(|index| state.narrations.get(index))
                .cloned()
                .unwrap_or_default();
            let reviewer = super::qc::QcReviewer::new(self.client.clone(), self.cfg.narrator_timeout_secs);
            let topic = pending
                .iter()
                .map(|result| format!("{} {}", result.visual_event, result.characters_visible.join(" ")))
                .collect::<Vec<_>>()
                .join(" ");
            let mut qc_pack = match self.live_pack(story_id, chapter_index, ctx, state, first, &topic) {
                Ok(pack) => pack,
                Err(error) => {
                    warn!("v2.qc.context_fallback error={error}");
                    self.build_pack(story_id, chapter_index, ctx, state)
                }
            };
            if qc_pack.scene_brief.trim().is_empty() {
                let brief = pending
                    .iter()
                    .filter(|result| !result.visual_event.trim().is_empty())
                    .map(|result| format!("F{}: {}", result.frame_index, result.visual_event))
                    .collect::<Vec<_>>()
                    .join("\n");
                qc_pack.scene_brief = super::context_pack::cap_text(&brief, 600);
            }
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
                        info!("v2.qc passed correlation_id={} frames={first}..{last}", self.correlation_id);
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
                            let hard: Vec<usize> = failing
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
                                .collect();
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
                        let repaired = match reviewer
                            .repair(
                                qc_targets,
                                Some(tracker),
                                pending,
                                &failing,
                                &qc_pack,
                                &prev_script,
                                max_script_chars,
                                on_fallback,
                                Some(&self.correlation_id),
                            )
                            .await
                        {
                            Ok(scripts) => scripts,
                            Err(error) => {
                                return Err(NarrationRunStopped {
                                    reason: format!("Không sửa được lỗi QC: {error}"),
                                    frame_index: first as i32,
                                    partial_results: results.clone(),
                                }
                                .into());
                            }
                        };
                        if repaired.is_empty() {
                            return Err(NarrationRunStopped {
                                reason: "Writer sửa QC không trả frame nào; dừng trước TTS".into(),
                                frame_index: first as i32,
                                partial_results: results.clone(),
                            }
                            .into());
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
        // Ghi nhóm sau QC (text cuối do Writer/gate tạo, QC đã xác nhận hoặc không chạy).
        let tail: Vec<String> = pending.iter().map(|r| r.narration_text.clone()).collect();
        state.replace_tail(&tail);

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
        if let Some(cb) = on_batch_done {
            if let Err(error) = cb(pending) {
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
            max_script_chars: self.cfg.max_script_chars,
            session_window_size: ctx.session_window_size,
        }
    }

    fn live_pack(&self,story:&str,chapter:usize,ctx:&StoryPromptContext,state:&RollingState,before:usize,topic:&str)->Result<ContextPack> {
        let mut pack=self.build_pack(story,chapter,ctx,state);
        if let Some((_,_,number))=self.source_identity.get(&before){pack.chapter_index=*number;}
        if let Some((db,sid,pid))=&self.story_store {
            let profile=db.get_story_profile(sid)?;
            let chars=db.list_characters(sid)?;
            let memories=chars.iter().map(|c|crate::models::CharacterMemory{name:c.canonical_name.clone(),aliases:c.aliases.clone(),gender:c.gender.clone(),role:c.role.clone(),appearance:c.appearance.clone(),speech_style:c.speech_style.clone(),description:c.description.clone()}).collect::<Vec<_>>();
            pack.bible_digest=super::context_pack::format_character_bible(&memories);
            pack.name_aliases=chars.iter().flat_map(|c|c.aliases.iter().map(|a|(a.clone(),c.canonical_name.clone()))).collect();
            pack.story_summary=profile.summary;pack.tone=profile.tone;
            pack.style_guide=format!("{}\n{}\nGhi chú chuẩn bị TTS: {}\nTránh các mẫu: {}",profile.style_guide,profile.narration_notes,profile.tts_notes,profile.forbidden_patterns.join("; "));
            pack.lore_digest=super::context_pack::cap_text(&db.list_lore_docs(sid)?.iter().map(|d|format!("{}: {}",d.title,d.content)).collect::<Vec<_>>().join("\n"),2400);
            let snapshot=db.story_memory_snapshot(sid,Some(pid),Some(before))?;
            pack.name_aliases.extend(snapshot.facts.iter().filter(|f|f.kind=="glossary" && f.status=="confirmed" && f.key.chars().count()>=3 && f.key!=f.value).map(|f|(f.key.clone(),f.value.clone())));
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
#[derive(Default, Clone)]
struct RollingState {
    summary: String,
    narrations: Vec<String>,
    vision_history: Vec<String>,
}

impl RollingState {
    fn update_written_context(&mut self, written: &Self) {
        self.summary = written.summary.clone();
        self.narrations = written.narrations.clone();
        // Vision can be ahead of Writer: do not replace its observation history.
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

    /// QC sửa text của cửa sổ vừa xong → thay đúng đuôi lịch sử để batch sau thấy bản đã sửa.
    fn replace_tail(&mut self, texts: &[String]) {
        if texts.is_empty() {
            return;
        }
        if self.narrations.len() >= texts.len() {
            let start = self.narrations.len() - texts.len();
            self.narrations[start..].clone_from_slice(texts);
        } else {
            self.narrations = texts.to_vec();
        }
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
                let vision = body["model"] == "test-vision";
                let messages = body["messages"].to_string();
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
        cfg.batch_size = 1;
        cfg.analyst.tiers = vec![crate::models::NarrationTier {
            provider_id: "mock".into(),
            model: "test-vision".into(),
        }];
        cfg.narrator.tiers = vec![crate::models::NarrationTier {
            provider_id: "mock".into(),
            model: "test-writer".into(),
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
        let done = |_: &[FrameResult]| { cancel.store(true, std::sync::atomic::Ordering::SeqCst); Ok(()) };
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
        let mut strict=TwoCallNarrationEngine::new(engine.api_key.clone(),engine.base_url.clone(),engine.model.clone(),engine.cfg.clone(),engine.providers.clone()).without_qc();strict.cfg.narrator_timeout_secs=1;
        let stopped=strict.run(&frames[..3],"writer-fail",0,&StoryPromptContext::default(),vec![],None,None,None,None,None).await.unwrap_err().downcast::<NarrationRunStopped>().unwrap();
        assert_eq!(stopped.partial_results.len(),1);assert_eq!(stopped.frame_index,1);
        *observed.lock().unwrap()=Observed::default();
        let fail_commit=|_:&[FrameResult]| -> Result<()> { anyhow::bail!("disk full") };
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

