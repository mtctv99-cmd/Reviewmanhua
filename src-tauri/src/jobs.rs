use crate::events::EventHub;
use crate::frame_sync::FrameSync;
use crate::models::{Job, Project, RenderProfile, Scene};
use crate::render_engine::RenderEngine;
use crate::settings::{ProjectManager, SettingsManager};
use crate::story_brain::StoryBrainService;
use crate::story_db::StoryDb;
use crate::tts::TtsService;
use anyhow::Result;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::sync::{Mutex, Notify, Semaphore};
use tokio::task::JoinSet;
use uuid::Uuid;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BatchRunOptions {
    pub force: bool,
    pub dry_run: bool,
    pub continue_review: bool,
    pub start_frame_index: Option<usize>,
}

pub struct JobManager {
    render_engine: Arc<RenderEngine>,
    tts_service: Arc<TtsService>,
    story_brain: Arc<StoryBrainService>,
    story_db: Option<Arc<StoryDb>>,
    settings_manager: Arc<SettingsManager>,
    project_manager: Arc<ProjectManager>,
    event_hub: Arc<EventHub>,
    active_jobs: Mutex<Vec<Job>>,
    /// Cờ huỷ theo job_id — để các task đang chạy biết và dừng giữa chừng (cancel thật, không chỉ đổi status).
    cancel_flags: Mutex<HashMap<String, Arc<AtomicBool>>>,
}

impl JobManager {
    pub fn new(
        render_engine: Arc<RenderEngine>,
        tts_service: Arc<TtsService>,
        story_brain: Arc<StoryBrainService>,
        settings_manager: Arc<SettingsManager>,
        project_manager: Arc<ProjectManager>,
        event_hub: Arc<EventHub>,
    ) -> Self {
        Self {
            render_engine,
            tts_service,
            story_brain,
            story_db: None,
            settings_manager,
            project_manager,
            event_hub,
            active_jobs: Mutex::new(Vec::new()),
            cancel_flags: Mutex::new(HashMap::new()),
        }
    }

    /// Gắn StoryDb (tone/style/lore) cho narration — gọi ngay sau `new`.
    /// Tách setter thay vì đổi signature để không vỡ caller cũ (bin/run_full_render).
    pub fn with_story_db(mut self, db: Arc<StoryDb>) -> Self {
        self.story_db = Some(db);
        self
    }

    /// Dựng StoryPromptContext một lần từ Brain (runtime) + DB (tone/style/lore/characters).
    /// Brain thắng khi có dữ liệu; DB làm fallback khi Brain trống.
    /// Static để gọi được cả trong tokio::spawn (streaming) nơi không mượn được `self`.
    fn build_prompt_ctx(
        story_brain: &StoryBrainService,
        story_db: Option<&Arc<StoryDb>>,
        story_id_opt: Option<&str>,
    ) -> crate::narration_v2::context_pack::StoryPromptContext {
        use crate::narration_v2::context_pack::{cap_text, format_character_bible};
        let story_ctx = story_brain.get_context();
        let mut summary = story_ctx.summary_so_far.clone();
        let mut bible = format_character_bible(&story_ctx.characters);
        let world_notes = story_ctx.world_notes.clone();
        let mut tone = String::new();
        let mut style_guide = String::new();
        let mut lore_digest = String::new();
        if let (Some(db), Some(sid)) = (story_db, story_id_opt) {
            if let Ok(profile) = db.get_story_profile(sid) {
                if summary.trim().is_empty() {
                    summary = profile.summary.clone();
                }
                tone = profile.tone.clone();
                style_guide = profile.style_guide.clone();
            }
            if story_ctx.characters.is_empty() {
                if let Ok(chars) = db.list_characters(sid) {
                    if !chars.is_empty() {
                        let mems: Vec<crate::models::CharacterMemory> = chars
                            .into_iter()
                            .map(|c| crate::models::CharacterMemory {
                                name: c.canonical_name,
                                aliases: c.aliases,
                                gender: c.gender,
                                role: c.role,
                                appearance: c.appearance,
                                speech_style: c.speech_style,
                                description: c.description,
                            })
                            .collect();
                        bible = format_character_bible(&mems);
                    }
                }
            }
            if let Ok(docs) = db.list_lore_docs(sid) {
                let joined = docs
                    .iter()
                    .filter(|d| !d.content.trim().is_empty())
                    .map(|d| format!("[{}] {}", d.title.trim(), d.content.trim()))
                    .collect::<Vec<_>>()
                    .join("\n\n");
                lore_digest = cap_text(&joined, 1200);
            }
        }
        crate::narration_v2::context_pack::StoryPromptContext {
            story_summary: summary,
            bible_digest: bible,
            tone,
            style_guide,
            world_notes,
            lore_digest,
        }
    }

    pub fn get_project_manager(&self) -> Arc<ProjectManager> {
        self.project_manager.clone()
    }

    pub async fn get_job(&self, job_id: &str) -> Option<Job> {
        let jobs = self.active_jobs.lock().await;
        jobs.iter().find(|j| j.id == job_id).cloned()
    }

    pub async fn cancel_job(&self, job_id: &str) -> bool {
        let found = {
            let mut jobs = self.active_jobs.lock().await;
            let mut found = false;
            if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                job.status = "cancelled".to_string();
                job.message = "Đã hủy tác vụ".to_string();
                found = true;
            }
            found
        };
        // Đặt cờ để các task thực sự dừng giữa chừng (narration batch / TTS / segment).
        if let Some(flag) = self.cancel_flags.lock().await.get(job_id) {
            flag.store(true, Ordering::SeqCst);
        }
        found
    }

    /// Lấy (hoặc tạo) cờ huỷ cho một job. Kết quả là Arc để clone vào từng task.
    pub(crate) async fn get_or_create_cancel_flag(&self, job_id: &str) -> Arc<AtomicBool> {
        let mut map = self.cancel_flags.lock().await;
        if let Some(flag) = map.get(job_id) {
            return flag.clone();
        }
        let flag = Arc::new(AtomicBool::new(false));
        map.insert(job_id.to_string(), flag.clone());
        flag
    }

    async fn clear_cancel_flag(&self, job_id: &str) {
        let mut map = self.cancel_flags.lock().await;
        map.remove(job_id);
    }

    /// Push job vào active list nếu chưa tồn tại (tránh duplicate khi render_full
    /// đăng ký trước, rồi run_full_pipeline cũng cố thêm).
    pub(crate) async fn register_job_if_absent(&self, job: Job) {
        let mut jobs = self.active_jobs.lock().await;
        if !jobs.iter().any(|j| j.id == job.id) {
            jobs.push(job);
        }
    }

    /// Đánh dấu job là completed (status + terminal event)
    pub async fn mark_job_completed(&self, job_id: &str, job_type: &str, message: &str) {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        {
            let mut jobs = self.active_jobs.lock().await;
            if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                job.status = "completed".to_string();
                job.progress = 100.0;
                job.message = message.to_string();
                job.completed_at = Some(now);
            }
        }
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id,
                "type": job_type,
                "status": "completed",
                "progress": 1.0,
                "message": message,
            }),
        );
        self.clear_cancel_flag(job_id).await;
    }

    /// Đánh dấu job là cancelled (status + terminal event) khi đang chạy bị huỷ.
    pub(crate) async fn mark_job_cancelled(&self, job_id: &str, job_type: &str) {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        {
            let mut jobs = self.active_jobs.lock().await;
            if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                job.status = "cancelled".to_string();
                job.message = "Đã hủy tác vụ".to_string();
                job.completed_at = Some(now);
            }
        }
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id,
                "type": job_type,
                "status": "cancelled",
                "message": "Đã hủy tác vụ",
            }),
        );
        self.clear_cancel_flag(job_id).await;
    }

    pub async fn fail_job(&self, job_id: &str, job_type: &str, error_msg: &str) {
        {
            let mut jobs = self.active_jobs.lock().await;
            if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                job.status = "failed".to_string();
                job.message = error_msg.to_string();
                job.completed_at = Some(
                    std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .unwrap()
                        .as_secs(),
                );
            }
        }
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id,
                "type": job_type,
                "status": "failed",
                "error": error_msg,
                "message": error_msg,
            }),
        );
        self.clear_cancel_flag(job_id).await;
    }

    pub async fn run_batch_narration(
        &self,
        job_id_override: Option<String>,
        mut project: Project,
        opts: BatchRunOptions,
    ) -> Result<String> {
        let is_subjob = job_id_override.is_some();
        let job_id = job_id_override.unwrap_or_else(|| format!("job_{}", Uuid::new_v4().simple()));
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();

        let initial_job = Job {
            id: job_id.clone(),
            job_type: "pipeline.run-batch".to_string(),
            status: "running".to_string(),
            progress: 0.0,
            message: "Bắt đầu AI pipeline...".to_string(),
            created_at: now,
            completed_at: None,
        };

        {
            self.register_job_if_absent(initial_job).await;
        }
        let cancel_flag = self.get_or_create_cancel_flag(&job_id).await;

        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id,
                "type": if is_subjob { "render.full" } else { "pipeline.run-batch" },
                "status": "running",
                "progress": 0.0,
                "message": "Bắt đầu AI pipeline...",
                "progress_detail": {
                    "phase": "text",
                    "current": 0,
                    "total_frames": project.chapters.first().map(|c| c.scenes.len()).unwrap_or(0),
                }
            }),
        );

        let settings = self.settings_manager.get_settings();
        let api_key = settings.ai.api_key.clone();
        let base_url = settings.ai.base_url.clone();
        let model = settings.ai.models.main_model.clone();
        let providers = settings.ai.providers.clone();
        let v2_config = settings.ai.narration_engine_v2.clone();

        let start_idx = opts.start_frame_index.unwrap_or(0);
        let jid = job_id.clone();
        let event_hub = self.event_hub.clone();

        let story_id_for_ctx = project
            .story_id
            .clone()
            .unwrap_or_else(|| project.project_id.clone());
        let prompt_ctx = Self::build_prompt_ctx(
            &self.story_brain,
            self.story_db.as_ref(),
            Some(&story_id_for_ctx),
        );

        if let Some(chapter) = project.chapters.first_mut() {
            let total_frames = chapter.scenes.len();
            let scenes_slice = if start_idx < total_frames {
                &mut chapter.scenes[start_idx..]
            } else {
                &mut chapter.scenes[..0]
            };

            let v2_engine = crate::narration_v2::engine::TwoCallNarrationEngine::new(
                api_key,
                base_url,
                model.clone(),
                v2_config.clone(),
                providers,
            );

            // Chỉ sinh lời dẫn cho frame còn thiếu khi không `force` (fill-missing).
            // Hỗ trợ "Continue/Review" và Resume: frame đã có text được giữ nguyên,
            // tránh tốn token và không ghi đè dữ liệu đã chốt.
            // `continue_review` về mặt ngữ nghĩa = "chạy tiếp phần thiếu" => fill_missing.
            let fill_missing = !opts.force && opts.continue_review;
            let mut frame_refs: Vec<crate::narration_v2::types::FrameRef> =
                Vec::with_capacity(scenes_slice.len());
            for (idx, s) in scenes_slice.iter().enumerate() {
                if fill_missing && !s.narration_text.trim().is_empty() {
                    continue;
                }
                frame_refs.push(crate::narration_v2::types::FrameRef {
                    index: start_idx + idx,
                    image_path: s.image_path.clone(),
                });
            }

            // Lấy các câu kể đã có đứng TRƯỚC frame đầu tiên cần sinh để nối mạch ngữ cảnh
            let first_target_idx = frame_refs.first().map(|f| f.index).unwrap_or(start_idx);
            let seed_recent: Vec<String> = chapter
                .scenes
                .iter()
                .take(first_target_idx)
                .filter(|s| !s.narration_text.trim().is_empty())
                .map(|s| s.narration_text.clone())
                .collect();

            let story_id_str = project.story_id.as_deref().unwrap_or(&project.project_id);
            let chapter_idx = chapter.chapter_number as usize;

            if frame_refs.is_empty() {
                // fill-missing nhưng không còn frame nào cần sinh => no-op AI call
            } else {
                // Huỷ giữa chừng: engine sẽ dừng ở ranh giới batch (bản thân engine.hỗ trợ cancel_check)
                let cancel_fn = {
                    let f = cancel_flag.clone();
                    move || f.load(Ordering::SeqCst)
                };
                let jid_clone = jid.clone();
                let event_hub_clone = event_hub.clone();
                let project_manager_clone = self.project_manager.clone();
                let model_clone = model.clone();

                let on_batch_cb = {
                    let jid_clone = jid_clone.clone();
                    let event_hub_clone = event_hub_clone.clone();
                    let project_manager_clone = project_manager_clone.clone();
                    let model_clone = model_clone.clone();
                    move |batch_results: &[crate::narration_v2::types::FrameResult]| {
                        // 1. Cập nhật state trong ProjectManager realtime
                        if let Some(mut cur_proj) = project_manager_clone.get_current_project() {
                            if let Some(ch) = cur_proj.chapters.first_mut() {
                                for res in batch_results {
                                    if res.frame_index < ch.scenes.len() {
                                        let sc = &mut ch.scenes[res.frame_index];
                                        sc.narration_text = res.narration_text.clone();
                                        if let Some(ref mut pst) = sc.pipeline_state {
                                            pst.narration = Some(crate::models::NarrationState {
                                                text: res.narration_text.clone(),
                                                provider: "v2".to_string(),
                                                model: model_clone.clone(),
                                                generated_at: std::time::SystemTime::now()
                                                    .duration_since(std::time::UNIX_EPOCH)
                                                    .unwrap()
                                                    .as_secs(),
                                            });
                                        }
                                    }
                                }
                            }
                            project_manager_clone.update_current_project(cur_proj);
                            let _ = project_manager_clone.save_project(None);
                        }

                        // 2. Bắn SSE event từng frame realtime cho UI
                        for res in batch_results {
                            let total_f = total_frames;
                            let cur_f = res.frame_index + 1;
                            let pct = if total_f > 0 { (cur_f as f32 / total_f as f32) * 100.0 } else { 0.0 };

                            event_hub_clone.emit(
                                "pipeline.frame.updated",
                                serde_json::json!({
                                    "job_id": jid_clone,
                                    "job_type": if is_subjob { "render.full" } else { "pipeline.run-batch" },
                                    "frame_result": {
                                        "frame_index": res.frame_index,
                                        "final_text": res.narration_text.clone(),
                                        "narration_text": res.narration_text.clone(),
                                        "text": res.narration_text.clone(),
                                        "status": "completed",
                                    },
                                    "progress_detail": {
                                        "phase": "text",
                                        "frame_index": res.frame_index,
                                        "current": cur_f,
                                        "current_frame": cur_f,
                                        "total_frames": total_f,
                                        "completed": cur_f,
                                        "message": format!("Đã tạo lời dẫn khung {}/{}", cur_f, total_f),
                                    }
                                }),
                            );

                            event_hub_clone.emit(
                                "job.updated",
                                serde_json::json!({
                                    "id": jid_clone,
                                    "type": if is_subjob { "render.full" } else { "pipeline.run-batch" },
                                    "status": "running",
                                    "progress": pct / 100.0,
                                    "message": format!("Đã tạo lời dẫn khung {}/{}", cur_f, total_f),
                                    "progress_detail": {
                                        "phase": "text",
                                        "frame_index": res.frame_index,
                                        "current": cur_f,
                                        "current_frame": cur_f,
                                        "total_frames": total_f,
                                        "completed": cur_f,
                                    }
                                }),
                            );
                        }
                    }
                };

                if let Err(err) = v2_engine
                    .run(
                        &frame_refs,
                        story_id_str,
                        chapter_idx,
                        &prompt_ctx,
                        seed_recent,
                        Some(&cancel_fn),
                        Some(&on_batch_cb),
                        None,
                        None,
                    )
                    .await
                {
                    let err_msg = format!("Lỗi AI Narration: {}", err);
                    log::error!("{}", err_msg);

                    {
                        let mut jobs = self.active_jobs.lock().await;
                        if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                            job.status = "failed".to_string();
                            job.message = err_msg.clone();
                            job.completed_at = Some(
                                std::time::SystemTime::now()
                                    .duration_since(std::time::UNIX_EPOCH)
                                    .unwrap()
                                    .as_secs(),
                            );
                        }
                    }

                    self.event_hub.emit(
                        "job.updated",
                        serde_json::json!({
                            "id": job_id,
                            "type": "pipeline.run-batch",
                            "status": "failed",
                            "error": err_msg,
                            "message": err_msg,
                        }),
                    );

                    return Err(anyhow::anyhow!(err_msg));
                }
            };

            // Đảm bảo sync lại project state và lưu file sau toàn bộ quá trình
            if self.project_manager.get_current_project().is_some() {
                if let Err(e) = self.project_manager.save_project(None) {
                    log::warn!("Không thể tự động lưu dự án sau khi hoàn tất AI batch: {}", e);
                }
            }
        }

        // Terminal: nếu bị huỷ giữa chừng (có thể đã lưu partial text) => báo cancelled, không phải completed.
        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, if is_subjob { "render.full" } else { "pipeline.run-batch" }).await;
            return Ok(job_id);
        }

        if !is_subjob {
            {
                let mut jobs = self.active_jobs.lock().await;
                if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                    job.status = "completed".to_string();
                    job.progress = 100.0;
                    job.message = "Hoàn tất AI pipeline".to_string();
                    job.completed_at = Some(
                        std::time::SystemTime::now()
                            .duration_since(std::time::UNIX_EPOCH)
                            .unwrap()
                            .as_secs(),
                    );
                }
            }

            self.event_hub.emit(
                "job.updated",
                serde_json::json!({
                    "id": &job_id,
                    "type": "pipeline.run-batch",
                    "status": "completed",
                    "progress": 1.0,
                    "message": "Hoàn tất AI pipeline",
                }),
            );
            self.clear_cancel_flag(&job_id).await;
        }

        Ok(job_id)
    }

    /// Full Render Pipeline: Pipelined Concurrency (TTS song song + Segment builder song song + Caching)
    ///
    /// `profile`: hiệu lực dùng cho lần render này (đã resolve ở endpoint — ưu tiên profile truyền lên,
    /// fallback về `render_profile` trong settings.json).
    /// `force_tts`: ép tạo lại giọng đọc cho mọi frame (bỏ qua TTS cache) và ép rebuild segment vì
    /// frame_hash không bao gồm audio — nếu không, segment cũ (chứa audio cũ) sẽ bị dùng lại.
    pub async fn run_full_pipeline(
        &self,
        job_id_override: Option<String>,
        project: Project,
        output_dir: PathBuf,
        final_mp4: PathBuf,
        profile: RenderProfile,
        force_tts: bool,
    ) -> Result<String> {
        self.run_streaming_full_pipeline(
            job_id_override,
            project,
            output_dir,
            final_mp4,
            profile,
            false,
            force_tts,
            None,
            false,
        )
        .await
    }

    /// Streaming Full Render Pipeline: Pipelined Concurrency (Gối đầu Narration -> TTS -> Render Chunk song song)
    pub async fn run_streaming_full_pipeline(
        &self,
        job_id_override: Option<String>,
        project: Project,
        output_dir: PathBuf,
        final_mp4: PathBuf,
        profile: RenderProfile,
        force_text: bool,
        force_tts: bool,
        start_frame_index: Option<usize>,
        export_capcut: bool,
    ) -> Result<String> {
        let settings = self.settings_manager.get_settings();

        let encoder = RenderEngine::detect_best_encoder(
            &settings.system.hardware.ffmpeg_bin,
            &settings.system.hardware.encoder,
        );

        let job_id = job_id_override.unwrap_or_else(|| format!("job_{}", Uuid::new_v4().simple()));
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();

        {
            // Push nếu chưa tồn tại — render_full có thể đã đăng ký job này trước đó.
            self.register_job_if_absent(Job {
                id: job_id.clone(),
                job_type: "render.full".to_string(),
                status: "running".to_string(),
                progress: 0.0,
                message: "Chuẩn bị pipeline render video...".to_string(),
                created_at: now,
                completed_at: None,
            })
            .await;
        }

        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id.clone(),
                "type": "render.full",
                "status": "running",
                "progress": 0.0,
                "message": "Bắt đầu pipeline render video...",
            }),
        );
        let cancel_flag = self.get_or_create_cancel_flag(&job_id).await;

        if !output_dir.exists() {
            std::fs::create_dir_all(&output_dir)?;
        }

        // CHẠY MỚI (force_tts): dọn artifacts cũ để không lẫn dữ liệu mới.
        if force_tts {
            if let Ok(entries) = std::fs::read_dir(&output_dir) {
                for entry in entries.flatten() {
                    let name = entry.file_name().to_string_lossy().to_string();
                    let is_audio = name.starts_with("tts_") && (name.ends_with(".mp3") || name.ends_with(".meta"));
                    let is_seg = (name.starts_with("seg_") || name.starts_with("chunk_"))
                        && (name.ends_with(".mp4") || name.ends_with(".manifest"));
                    if is_audio || is_seg {
                        let _ = std::fs::remove_file(entry.path());
                    }
                }
            }
            let _ = std::fs::remove_file(output_dir.join("concat_raw.mp4"));
            let _ = std::fs::remove_file(output_dir.join("with_bgm.mp4"));
            log::info!("render.full: đã dọn audio + chunk cũ (chạy mới).");
        }

        let project_root = final_mp4
            .parent()
            .unwrap_or(&output_dir)
            .to_path_buf();

        // Thu thập tất cả scenes
        let mut raw_scenes = Vec::new();
        for ch in &project.chapters {
            for sc in &ch.scenes {
                raw_scenes.push(sc.clone());
            }
        }
        let total_scenes = raw_scenes.len();
        if total_scenes == 0 {
            let msg = "Dự án không có cảnh nào để render".to_string();
            self.fail_job(&job_id, "render.full", &msg).await;
            return Err(anyhow::anyhow!(msg));
        }

        const CHUNK_SIZE: usize = 10;
        let effective_fps = if profile.draft_mode {
            15
        } else if profile.output.fps > 0 {
            profile.output.fps
        } else {
            project.settings.fps.max(1)
        };
        let render_settings_hash = FrameSync::render_settings_hash(
            profile.audio.frame_silence_seconds,
            profile.animation.auto_zoom_enabled && !profile.draft_mode,
            effective_fps,
            profile.background.blur_luma,
            profile.background.blur_chroma,
            profile.animation.zoom_delta_max,
            profile.animation.zoom_speed,
            &profile.aspect.ratio,
            profile.draft_mode,
        );
        let bypass_cache = force_tts || force_text;

        // Counters tiến trình gối đầu
        let text_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let tts_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let render_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));

        // Xác định số frame đã có text sẵn
        let initial_text_ready = raw_scenes.iter().filter(|s| !s.narration_text.trim().is_empty()).count();
        if !force_text {
            text_done_counter.store(initial_text_ready, Ordering::SeqCst);
        }

        // Helper emit progress đa pha
        let emit_pipeline_progress = {
            let event_hub = self.event_hub.clone();
            let jid = job_id.clone();
            let text_ctr = text_done_counter.clone();
            let tts_ctr = tts_done_counter.clone();
            let rnd_ctr = render_done_counter.clone();
            move |phase: &str, msg: String| {
                let txt = text_ctr.load(Ordering::SeqCst);
                let tts = tts_ctr.load(Ordering::SeqCst);
                let rnd = rnd_ctr.load(Ordering::SeqCst);
                let overall_pct = if export_capcut {
                    ((txt as f32 / total_scenes as f32) * 40.0
                        + (tts as f32 / total_scenes as f32) * 55.0)
                        .min(95.0)
                } else {
                    ((txt as f32 / total_scenes as f32) * 15.0
                        + (tts as f32 / total_scenes as f32) * 35.0
                        + (rnd as f32 / total_scenes as f32) * 40.0)
                        .min(90.0)
                };
                let current_completed = if export_capcut { tts.max(txt) } else { rnd };

                event_hub.emit(
                    "job.updated",
                    serde_json::json!({
                        "id": jid.clone(),
                        "type": "render.full",
                        "status": "running",
                        "progress": overall_pct / 100.0,
                        "message": msg,
                        "progress_detail": {
                            "phase": phase,
                            "current": rnd.max(tts).max(txt),
                            "current_frame": rnd.max(tts).max(txt),
                            "total_frames": total_scenes,
                            "completed": current_completed,
                            "text_completed": txt,
                            "tts_completed": tts,
                            "render_completed": rnd,
                            "message": msg,
                        }
                    }),
                );
            }
        };

        let final_scenes_shared = Arc::new(std::sync::Mutex::new(raw_scenes.clone()));
        let final_scenes_for_narration = final_scenes_shared.clone();
        let final_scenes_for_tts = final_scenes_shared.clone();

        // Kênh streaming giữa Narration -> TTS
        // Dữ liệu: (frame_idx, Scene)
        let (narration_tx, mut narration_rx) = tokio::sync::mpsc::channel::<(usize, Scene)>(total_scenes + 10);

        // Hàng đợi Dynamic Chunking:
        // Chunk 1 đẩy ngay khi đủ 20 frames đầu tiên.
        // Từ Chunk 2 trở đi, TTS dồn vào buffer, Renderer rảnh lúc nào hốt sạch bấy nhiêu để render tiếp.
        let dynamic_queue: Arc<Mutex<VecDeque<Scene>>> = Arc::new(Mutex::new(VecDeque::new()));
        let dynamic_notify = Arc::new(Notify::new());
        let tts_done_signal = Arc::new(AtomicBool::new(false));

        // TASK 1: PRODUCER NARRATION
        let story_id_for_stream = project
            .story_id
            .clone()
            .unwrap_or_else(|| project.project_id.clone());
        let chapter_idx_for_stream = project
            .chapters
            .first()
            .map(|c| c.chapter_number as usize)
            .unwrap_or(0);
        let narration_task = {
            let cancel_flag = cancel_flag.clone();
            let jid = job_id.clone();
            let event_hub = self.event_hub.clone();
            let project_manager = self.project_manager.clone();
            let story_brain = self.story_brain.clone();
            let story_db = self.story_db.clone();
            let story_id_clone = story_id_for_stream.clone();
            let chapter_idx_clone = chapter_idx_for_stream;
            let settings = settings.clone();
            let text_ctr = text_done_counter.clone();
            let emit_progress = emit_pipeline_progress.clone();
            let scenes = raw_scenes.clone();
            let start_idx = start_frame_index.unwrap_or(0);
            let final_scenes_for_narration = final_scenes_for_narration.clone();

            tokio::spawn(async move {
                let fill_missing = !force_text;
                let mut frame_refs: Vec<crate::narration_v2::types::FrameRef> = Vec::new();
                for (idx, s) in scenes.iter().enumerate() {
                    if idx < start_idx {
                        continue;
                    }
                    if fill_missing && !s.narration_text.trim().is_empty() {
                        continue;
                    }
                    frame_refs.push(crate::narration_v2::types::FrameRef {
                        index: idx,
                        image_path: s.image_path.clone(),
                    });
                }

                let first_gen_idx = frame_refs.first().map(|f| f.index).unwrap_or(start_idx);

                let streamed_up_to = Arc::new(std::sync::Mutex::new(0usize));
                let mut scenes_init = scenes.clone();
                if force_text {
                    // Chạy mới từ Text: xoá text cũ và audio cũ của các frame từ start_idx
                    // để không đẩy nhầm text cũ vào TTS trước khi AI sinh xong.
                    for (idx, sc) in scenes_init.iter_mut().enumerate() {
                        if idx >= start_idx {
                            sc.narration_text.clear();
                            sc.audio_path = None;
                        }
                    }
                } else if force_tts {
                    // Chạy mới từ TTS: giữ text nhưng xoá audio_path để bắt buộc tạo lại toàn bộ âm thanh
                    for (idx, sc) in scenes_init.iter_mut().enumerate() {
                        if idx >= start_idx {
                            sc.audio_path = None;
                        }
                    }
                }
                let scenes_shared = Arc::new(std::sync::Mutex::new(scenes_init));

                // Đồng bộ ngay project_manager khi force_text/force_tts để UI và file .mk không còn dữ liệu cũ.
                if (force_text || force_tts) && start_idx < usize::MAX {
                    if let Some(mut cur_proj) = project_manager.get_current_project() {
                        if let Some(ch) = cur_proj.chapters.first_mut() {
                            let mut touched = false;
                            for (idx, sc) in ch.scenes.iter_mut().enumerate() {
                                if idx < start_idx {
                                    continue;
                                }
                                if force_text {
                                    if !sc.narration_text.is_empty() {
                                        sc.narration_text.clear();
                                        touched = true;
                                    }
                                    if sc.audio_path.is_some() {
                                        sc.audio_path = None;
                                        touched = true;
                                    }
                                } else if force_tts && sc.audio_path.is_some() {
                                    sc.audio_path = None;
                                    touched = true;
                                }
                            }
                            if touched {
                                project_manager.update_current_project(cur_proj);
                                let _ = project_manager.save_project(None);
                            }
                        }
                    }
                }

                let flush_stream_scenes = |streamed_up_to: &std::sync::Mutex<usize>,
                                           scenes_lock: &std::sync::Mutex<Vec<Scene>>,
                                           tx: &tokio::sync::mpsc::Sender<(usize, Scene)>| {
                    if let (Ok(mut up_to), Ok(scs)) = (streamed_up_to.lock(), scenes_lock.lock()) {
                        while *up_to < scs.len() {
                            if scs[*up_to].narration_text.trim().is_empty() {
                                break;
                            }
                            let sc = scs[*up_to].clone();
                            if tx.try_send((*up_to, sc)).is_err() {
                                break;
                            }
                            *up_to += 1;
                        }
                    }
                };

                if frame_refs.is_empty() {
                    // Toàn bộ frames đã có text đầy đủ -> feed trực tiếp toàn bộ scenes vào TTS ngay!
                    flush_stream_scenes(&streamed_up_to, &scenes_shared, &narration_tx);
                    return Ok::<(), anyhow::Error>(());
                }

                // Cần sinh AI narration cho các frame thiếu
                // Những frame đứng trước frame_refs[0] đã có sẵn text -> feed ngay vào TTS
                flush_stream_scenes(&streamed_up_to, &scenes_shared, &narration_tx);

                let api_key = settings.ai.api_key.clone();
                let base_url = settings.ai.base_url.clone();
                let model = settings.ai.models.main_model.clone();
                let providers = settings.ai.providers.clone();
                let v2_config = settings.ai.narration_engine_v2.clone();
                let prompt_ctx = Self::build_prompt_ctx(
                    &story_brain,
                    story_db.as_ref(),
                    Some(&story_id_clone),
                );

                let seed_recent: Vec<String> = scenes
                    .iter()
                    .take(first_gen_idx)
                    .filter(|s| !s.narration_text.trim().is_empty())
                    .map(|s| s.narration_text.clone())
                    .collect();

                let v2_engine = crate::narration_v2::engine::TwoCallNarrationEngine::new(
                    api_key,
                    base_url,
                    model.clone(),
                    v2_config,
                    providers,
                );

                let cancel_fn = {
                    let f = cancel_flag.clone();
                    move || f.load(Ordering::SeqCst)
                };

                let on_batch_cb = {
                    let jid_clone = jid.clone();
                    let event_hub_clone = event_hub.clone();
                    let project_manager_clone = project_manager.clone();
                    let model_clone = model.clone();
                    let text_ctr = text_ctr.clone();
                    let emit_progress = emit_progress.clone();
                    let narration_tx = narration_tx.clone();
                    let scenes_shared_clone = scenes_shared.clone();
                    let final_scenes_shared_clone = final_scenes_for_narration.clone();
                    let streamed_up_to_clone = streamed_up_to.clone();

                    move |batch_results: &[crate::narration_v2::types::FrameResult]| {
                        if let Some(mut cur_proj) = project_manager_clone.get_current_project() {
                            if let Some(ch) = cur_proj.chapters.first_mut() {
                                for res in batch_results {
                                    if res.frame_index < ch.scenes.len() {
                                        let sc = &mut ch.scenes[res.frame_index];
                                        sc.narration_text = res.narration_text.clone();
                                        if let Some(ref mut pst) = sc.pipeline_state {
                                            pst.narration = Some(crate::models::NarrationState {
                                                text: res.narration_text.clone(),
                                                provider: "v2".to_string(),
                                                model: model_clone.clone(),
                                                generated_at: std::time::SystemTime::now()
                                                    .duration_since(std::time::UNIX_EPOCH)
                                                    .unwrap()
                                                    .as_secs(),
                                            });
                                        }
                                    }
                                }
                            }
                            project_manager_clone.update_current_project(cur_proj);
                            let _ = project_manager_clone.save_project(None);
                        }

                        // Cập nhật text vào scenes_shared
                        if let Ok(mut scs) = scenes_shared_clone.lock() {
                            for res in batch_results {
                                if let Some(sc) = scs.get_mut(res.frame_index) {
                                    sc.narration_text = res.narration_text.clone();
                                }
                            }
                        }
                        if let Ok(mut scs) = final_scenes_shared_clone.lock() {
                            for res in batch_results {
                                if let Some(sc) = scs.get_mut(res.frame_index) {
                                    sc.narration_text = res.narration_text.clone();
                                }
                            }
                        }

                        // Emit SSE events cho từng frame
                        for res in batch_results {
                            let cur_f = res.frame_index + 1;
                            text_ctr.fetch_add(1, Ordering::SeqCst);

                            event_hub_clone.emit(
                                "pipeline.frame.updated",
                                serde_json::json!({
                                    "job_id": jid_clone,
                                    "job_type": "render.full",
                                    "frame_result": {
                                        "frame_index": res.frame_index,
                                        "final_text": res.narration_text.clone(),
                                        "narration_text": res.narration_text.clone(),
                                        "text": res.narration_text.clone(),
                                        "status": "completed",
                                    },
                                    "progress_detail": {
                                        "phase": "text",
                                        "frame_index": res.frame_index,
                                        "current": cur_f,
                                        "current_frame": cur_f,
                                        "total_frames": total_scenes,
                                        "completed": cur_f,
                                        "message": format!("Đã tạo lời dẫn khung {}/{}", cur_f, total_scenes),
                                    }
                                }),
                            );
                        }

                        // Flush tất cả frame liên tục từ streamed_up_to đã có text vào TTS
                        flush_stream_scenes(&streamed_up_to_clone, &scenes_shared_clone, &narration_tx);

                        let cur_txt = text_ctr.load(Ordering::SeqCst);
                        emit_progress("text", format!("Đang tạo lời dẫn AI ({}/{})", cur_txt, total_scenes));
                    }
                };

                let emit_progress_step = emit_progress.clone();
                let on_step_cb = move |stage: &str, f_start: usize, f_end: usize| {
                    let s_txt = if stage == "analyst" {
                        format!("Đang phân tích hình ảnh AI khung {}-{} / {}", f_start + 1, f_end + 1, total_scenes)
                    } else {
                        format!("Đang viết lời dẫn AI khung {}-{} / {}", f_start + 1, f_end + 1, total_scenes)
                    };
                    emit_progress_step("text", s_txt);
                };

                let emit_progress_fallback = emit_progress.clone();
                let on_fallback_cb = move |from_tier: &str, to_tier: &str, reason: &str| {
                    log::warn!("AI Fallback: Tầng '{}' gặp sự cố ({}), tự động chuyển sang Tầng '{}' (tạm ngưng thử lại trong 60s)", from_tier, reason, to_tier);
                    emit_progress_fallback("text", format!("Tầng {} lỗi, chuyển sang dự phòng {}", from_tier, to_tier));
                };

                let run_res = v2_engine
                    .run(
                        &frame_refs,
                        &story_id_clone,
                        chapter_idx_clone,
                        &prompt_ctx,
                        seed_recent,
                        Some(&cancel_fn),
                        Some(&on_batch_cb),
                        Some(&on_step_cb),
                        Some(&on_fallback_cb),
                    )
                    .await;

                if let Err(e) = run_res {
                    return Err(anyhow::anyhow!("Lỗi AI Narration: {}", e));
                }

                // Flush nốt các frame còn lại sau khi AI hoàn tất
                flush_stream_scenes(&streamed_up_to, &scenes_shared, &narration_tx);

                Ok(())
            })
        };

        // TASK 2: WORKER TTS + CHUNK BUFFER (song song 6 workers, tự hồi phục, giữ thứ tự)
        let tts_task = {
            let cancel_flag = cancel_flag.clone();
            let tts_service = self.tts_service.clone();
            let settings = settings.clone();
            let out_dir = output_dir.clone();
            let tts_ctr = tts_done_counter.clone();
            let emit_progress = emit_pipeline_progress.clone();
            let total_scenes = total_scenes;
            let dynamic_queue = dynamic_queue.clone();
            let dynamic_notify = dynamic_notify.clone();
            let tts_done_signal = tts_done_signal.clone();
            let final_scenes_for_tts = final_scenes_for_tts.clone();

            tokio::spawn(async move {
                let semaphore = Arc::new(Semaphore::new(3));
                let mut join_set: JoinSet<Result<(usize, Scene), anyhow::Error>> = JoinSet::new();
                let mut pending: BTreeMap<usize, Scene> = BTreeMap::new();
                let mut first_chunk_scenes: Vec<Scene> = Vec::with_capacity(CHUNK_SIZE);
                let mut first_chunk_sent = false;
                let mut narration_done = false;
                let mut next_expected_idx = 0usize;

                // Helper đẩy contiguous pending ra queue theo đúng thứ tự tăng dần từ next_expected_idx
                async fn flush_pending(
                    pending: &mut BTreeMap<usize, Scene>,
                    next_expected: &mut usize,
                    first_chunk_scenes: &mut Vec<Scene>,
                    first_chunk_sent: &mut bool,
                    dynamic_queue: &Arc<Mutex<VecDeque<Scene>>>,
                    dynamic_notify: &Arc<Notify>,
                ) {
                    while let Some(scene) = pending.remove(next_expected) {
                        *next_expected += 1;
                        if !*first_chunk_sent {
                            first_chunk_scenes.push(scene);
                            if first_chunk_scenes.len() >= CHUNK_SIZE {
                                let mut q = dynamic_queue.lock().await;
                                for s in std::mem::take(first_chunk_scenes) {
                                    q.push_back(s);
                                }
                                *first_chunk_sent = true;
                                dynamic_notify.notify_one();
                            }
                        } else {
                            let mut q = dynamic_queue.lock().await;
                            q.push_back(scene);
                            dynamic_notify.notify_one();
                        }
                    }
                }

                loop {
                    tokio::select! {
                        biased;
                        res = join_set.join_next(), if !join_set.is_empty() => {
                            match res.unwrap() {
                                Ok(Ok((idx, scene))) => {
                                    if let Ok(mut scs) = final_scenes_for_tts.lock() {
                                        if let Some(s) = scs.get_mut(idx) {
                                            *s = scene.clone();
                                        }
                                    }
                                    pending.insert(idx, scene);
                                    let cur_tts = tts_ctr.fetch_add(1, Ordering::SeqCst) + 1;
                                    emit_progress("tts_segment", format!("Đang tạo giọng đọc TTS ({}/{})", cur_tts, total_scenes));
                                    flush_pending(&mut pending, &mut next_expected_idx, &mut first_chunk_scenes, &mut first_chunk_sent, &dynamic_queue, &dynamic_notify).await;
                                }
                                Ok(Err(e)) => {
                                    log::error!("TTS frame task thất bại: {:?}", e);
                                    cancel_flag.store(true, Ordering::SeqCst);
                                    join_set.abort_all();
                                    dynamic_notify.notify_waiters();
                                    return Err(e);
                                }
                                Err(e) => {
                                    log::error!("TTS join lỗi: {:?}", e);
                                    cancel_flag.store(true, Ordering::SeqCst);
                                    join_set.abort_all();
                                    dynamic_notify.notify_waiters();
                                    return Err(anyhow::anyhow!("TTS task join lỗi: {:?}", e));
                                }
                            }
                        }
                        maybe_item = narration_rx.recv(), if !narration_done => {
                            match maybe_item {
                                Some((idx, scene)) => {
                                    if cancel_flag.load(Ordering::SeqCst) {
                                        join_set.abort_all();
                                        return Ok::<(), anyhow::Error>(());
                                    }
                                    let needs_tts = force_tts
                                        || scene.audio_path.is_none()
                                        || scene.audio_path.as_ref().map(|p| p.is_empty()).unwrap_or(true);
                                    if !needs_tts {
                                        // Không cần TTS -> đưa thẳng vào pending để flush theo thứ tự
                                        if let Ok(mut scs) = final_scenes_for_tts.lock() {
                                            if let Some(s) = scs.get_mut(idx) {
                                                *s = scene.clone();
                                            }
                                        }
                                        pending.insert(idx, scene);
                                        let cur_tts = tts_ctr.fetch_add(1, Ordering::SeqCst) + 1;
                                        emit_progress("tts_segment", format!("Đang tạo giọng đọc TTS ({}/{})", cur_tts, total_scenes));
                                        flush_pending(&mut pending, &mut next_expected_idx, &mut first_chunk_scenes, &mut first_chunk_sent, &dynamic_queue, &dynamic_notify).await;
                                    } else {
                                        if scene.narration_text.trim().is_empty() {
                                            log::warn!("Khung {} chưa có lời dẫn, bỏ qua TTS.", scene.id);
                                            pending.insert(idx, scene.clone());
                                            let cur_tts = tts_ctr.fetch_add(1, Ordering::SeqCst) + 1;
                                            emit_progress("tts_segment", format!("Đang tạo giọng đọc TTS ({}/{})", cur_tts, total_scenes));
                                            flush_pending(&mut pending, &mut next_expected_idx, &mut first_chunk_scenes, &mut first_chunk_sent, &dynamic_queue, &dynamic_notify).await;
                                            continue;
                                        }
                                        let permit = semaphore.clone().acquire_owned().await.unwrap();
                                        let tts_service_clone = tts_service.clone();
                                        let settings_clone = settings.clone();
                                        let out_dir_clone = out_dir.clone();
                                        join_set.spawn(async move {
                                            let _permit = permit;
                                            let audio_file = out_dir_clone.join(format!("tts_idx_{:05}_{}.mp3", idx, scene.id));
                                            tts_service_clone
                                                .synthesize(&scene.narration_text, &audio_file, &settings_clone, force_tts)
                                                .await
                                                .map_err(|e| anyhow::anyhow!("TTS khung {} (scene {}) thất bại sau 3 lần thử: {}", idx + 1, scene.id, e))?;

                                            if !audio_file.exists() {
                                                return Err(anyhow::anyhow!("TTS khung {} (scene {}) không tạo được file âm thanh: {}", idx + 1, scene.id, audio_file.display()));
                                            }

                                            let mut sc = scene;
                                            sc.audio_path = Some(audio_file.to_str().unwrap().to_string());
                                            let ffprobe = &settings_clone.system.hardware.ffprobe_bin;
                                            let dur = tts_service_clone.get_audio_duration(ffprobe, &audio_file).await
                                                .map_err(|e| anyhow::anyhow!("Đọc thời lượng TTS khung {} thất bại: {}", idx + 1, e))?;
                                            sc.duration_sec = dur;
                                            Ok((idx, sc))
                                        });
                                    }
                                }
                                None => {
                                    narration_done = true;
                                }
                            }
                        }
                    }

                    // Khi narration xong và không còn TTS đang chạy, flush nốt pending dù chưa đủ CHUNK_SIZE
                    if narration_done && join_set.is_empty() {
                        flush_pending(&mut pending, &mut next_expected_idx, &mut first_chunk_scenes, &mut first_chunk_sent, &dynamic_queue, &dynamic_notify).await;

                        // Fallback: nếu có gap do chỉ mục không liên tục, flush theo key tăng dần
                        if !pending.is_empty() {
                            let keys: Vec<usize> = pending.keys().cloned().collect();
                            for k in keys {
                                if let Some(scene) = pending.remove(&k) {
                                    if !first_chunk_sent {
                                        first_chunk_scenes.push(scene);
                                    } else {
                                        let mut q = dynamic_queue.lock().await;
                                        q.push_back(scene);
                                        dynamic_notify.notify_one();
                                    }
                                }
                            }
                        }
                        if !first_chunk_sent && !first_chunk_scenes.is_empty() {
                            let mut q = dynamic_queue.lock().await;
                            for s in std::mem::take(&mut first_chunk_scenes) {
                                q.push_back(s);
                            }
                            dynamic_notify.notify_one();
                        }
                        break;
                    }
                }

                tts_done_signal.store(true, Ordering::SeqCst);
                dynamic_notify.notify_waiters();
                Ok(())
            })
        };

        if export_capcut {
            // Chờ Narration và TTS hoàn thành
            match narration_task.await {
                Ok(Ok(())) => {},
                Ok(Err(e)) => {
                    let msg = format!("Lỗi AI Narration: {}", e);
                    log::error!("{}", msg);
                    self.fail_job(&job_id, "render.full", &msg).await;
                    return Err(anyhow::anyhow!(msg));
                }
                Err(e) => {
                    let msg = format!("Narration task panic: {:?}", e);
                    log::error!("{}", msg);
                    self.fail_job(&job_id, "render.full", &msg).await;
                    return Err(anyhow::anyhow!(msg));
                }
            }

            match tts_task.await {
                Ok(Ok(())) => {},
                Ok(Err(e)) => {
                    let msg = format!("Lỗi TTS: {}", e);
                    log::error!("{}", msg);
                    self.fail_job(&job_id, "render.full", &msg).await;
                    return Err(anyhow::anyhow!(msg));
                }
                Err(e) => {
                    let msg = format!("TTS task panic: {:?}", e);
                    log::error!("{}", msg);
                    self.fail_job(&job_id, "render.full", &msg).await;
                    return Err(anyhow::anyhow!(msg));
                }
            }

            if cancel_flag.load(Ordering::SeqCst) {
                self.mark_job_cancelled(&job_id, "render.full").await;
                return Ok(job_id);
            }

            let valid_scenes: Vec<Scene> = {
                let scs = final_scenes_shared.lock().unwrap();
                scs.clone()
            };

            // Tuyệt đối không fallback im lặng: xác minh mọi frame có lời dẫn đều phải có file audio hợp lệ
            for (i, sc) in valid_scenes.iter().enumerate() {
                if !sc.narration_text.trim().is_empty() {
                    let has_valid_audio = sc
                        .audio_path
                        .as_deref()
                        .map(|p| !p.trim().is_empty() && Path::new(p).is_file())
                        .unwrap_or(false);
                    if !has_valid_audio {
                        let msg = format!(
                            "Khung {} (scene {}) có lời dẫn nhưng thiếu file âm thanh TTS hợp lệ khi xuất CapCut",
                            i + 1,
                            sc.id
                        );
                        log::error!("{}", msg);
                        self.fail_job(&job_id, "render.full", &msg).await;
                        return Err(anyhow::anyhow!(msg));
                    }
                }
            }

            let audio_count = valid_scenes.iter().filter(|s| s.audio_path.is_some()).count();
            log::info!("Đóng gói dự án CapCut: {}/{} scenes có audio", audio_count, valid_scenes.len());

            // Lưu trạng thái text và audio_path mới vào project_manager
            if let Some(mut cur_proj) = self.project_manager.get_current_project() {
                if let Some(ch) = cur_proj.chapters.first_mut() {
                    ch.scenes = valid_scenes.clone();
                }
                self.project_manager.update_current_project(cur_proj);
                let _ = self.project_manager.save_project(None);
            }

            let (w, h) = if profile.aspect.ratio == "9:16" {
                (1080u32, 1920u32)
            } else {
                (1920u32, 1080u32)
            };

            let capcut_scenes: Vec<crate::capcut_bridge::CapCutSceneInput> = valid_scenes
                .into_iter()
                .map(|sc| crate::capcut_bridge::CapCutSceneInput {
                    image_path: sc.image_path,
                    audio_path: sc.audio_path,
                    narration_text: sc.narration_text,
                    duration_sec: sc.duration_sec,
                    zoom_center: Some(sc.zoom_center),
                    base_zoom: Some(sc.base_zoom),
                })
                .collect();

            let capcut_req = crate::capcut_bridge::CapCutExportRequest {
                project_name: project.title.clone(),
                scenes: capcut_scenes,
                width: w,
                height: h,
                fps: if profile.output.fps > 0 { profile.output.fps as f32 } else { 30.0 },
                include_subtitles: false,
                enable_zoom: profile.animation.auto_zoom_enabled,
                enable_blur: profile.background.mode == "blur" || profile.background.mode.is_empty(),
                zoom_delta_max: profile.animation.zoom_delta_max,
                zoom_speed: profile.animation.zoom_speed,
                flip_horizontal: profile.animation.flip_horizontal,
                logo: Some(crate::capcut_bridge::CapCutLogoConfig {
                    enabled: profile.logo.enabled,
                    file_path: profile.logo.file_path.clone(),
                    position: profile.logo.position.clone(),
                    max_width_pct: profile.logo.max_width_pct,
                }),
            };

            match crate::capcut_bridge::export_draft(&capcut_req) {
                Ok(capcut_res) => {
                    {
                        let mut jobs = self.active_jobs.lock().await;
                        if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                            job.status = "completed".to_string();
                            job.progress = 100.0;
                            job.completed_at = Some(
                                std::time::SystemTime::now()
                                    .duration_since(std::time::UNIX_EPOCH)
                                    .unwrap()
                                    .as_secs(),
                            );
                        }
                    }

                    self.event_hub.emit(
                        "job.updated",
                        serde_json::json!({
                            "id": job_id.clone(),
                            "type": "render.full",
                            "status": "completed",
                            "progress": 1.0,
                            "message": "Đã xuất xong dự án CapCut!",
                            "progress_detail": {
                                "phase": "completed",
                                "current": total_scenes,
                                "current_frame": total_scenes,
                                "total_frames": total_scenes,
                                "completed": total_scenes,
                                "capcut_exported": true,
                                "capcut_result": capcut_res,
                            }
                        }),
                    );

                    log::info!("Xuất dự án CapCut thành công: {:?}", capcut_res.draft_folder);
                    return Ok(job_id);
                }
                Err(e) => {
                    let msg = format!("Xuất dự án CapCut thất bại: {}", e);
                    log::error!("{}", msg);
                    self.fail_job(&job_id, "render.full", &msg).await;
                    return Err(anyhow::anyhow!(msg));
                }
            }
        }

        // TASK 3: WORKER CHUNK RENDERER (Dynamic Single-pass Ken Burns qua FFmpeg)
        let render_chunks_task = {
            let cancel_flag = cancel_flag.clone();
            let render_engine = self.render_engine.clone();
            let proj_settings = project.settings.clone();
            let ffmpeg = crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(&settings.system.hardware.ffmpeg_bin);
            let enc = encoder.clone();
            let prof = profile.clone();
            let extra = settings.system.hardware.extra_args.clone();
            let out_dir = output_dir.clone();
            let root = project_root.clone();
            let rnd_ctr = render_done_counter.clone();
            let emit_progress = emit_pipeline_progress.clone();
            let render_settings_hash = render_settings_hash.clone();
            let total_scenes = total_scenes;
            let dynamic_queue = dynamic_queue.clone();
            let dynamic_notify = dynamic_notify.clone();
            let tts_done_signal = tts_done_signal.clone();

            tokio::spawn(async move {
                let mut rendered_chunks: Vec<(usize, PathBuf)> = Vec::new();
                let mut current_chunk_idx = 0usize;
                const MAX_CHUNK_FRAMES: usize = 30;
                // Tự động tận dụng đa nhân CPU (giới hạn GPU encoder tối đa 3 để tránh tràn buffer driver QSV/NVENC)
                let num_cpus = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
                let is_hw = enc.contains("nvenc") || enc.contains("qsv") || enc.contains("amf");
                let max_parallel = if is_hw { 3 } else { 4 };
                let parallel = if total_scenes > 30 { (num_cpus / 4).clamp(2, max_parallel) } else { 1 };
                let semaphore = Arc::new(Semaphore::new(parallel));
                let mut join_set: JoinSet<Result<(usize, PathBuf, usize, String, PathBuf), anyhow::Error>> = JoinSet::new();

                loop {
                    if cancel_flag.load(Ordering::SeqCst) {
                        join_set.abort_all();
                        return Ok::<Vec<(usize, PathBuf)>, anyhow::Error>(rendered_chunks);
                    }

                    // Thử rút batch mới nếu còn permit
                    let scenes_with_audio: Vec<Scene> = {
                        let mut q = dynamic_queue.lock().await;
                        if join_set.len() >= parallel {
                            Vec::new()
                        } else {
                            let count = q.len().min(MAX_CHUNK_FRAMES);
                            q.drain(..count).collect()
                        }
                    };

                    if !scenes_with_audio.is_empty() {
                        let chunk_idx = current_chunk_idx;
                        current_chunk_idx += 1;

                        let chunk_mp4 = out_dir.join(format!("chunk_{:05}.mp4", chunk_idx));
                        let manifest_path = out_dir.join(format!("chunk_{:05}.manifest", chunk_idx));

                        let frame_hashes: Vec<String> = scenes_with_audio
                            .iter()
                            .map(|sc| {
                                FrameSync::frame_sync_hash(
                                    &sc.narration_text,
                                    std::path::Path::new(&sc.image_path),
                                    sc.zoom_center[0],
                                    sc.zoom_center[1],
                                    sc.base_zoom,
                                    sc.duration_sec,
                                    &render_settings_hash,
                                )
                            })
                            .collect();
                        let c_hash = FrameSync::chunk_sync_hash(&frame_hashes, &render_settings_hash);
                        let chunk_len = scenes_with_audio.len();

                        if !bypass_cache && FrameSync::is_chunk_valid(&chunk_mp4, &c_hash, &manifest_path) {
                            log::info!("Chunk {} ({} frames) cached, bỏ qua render lại.", chunk_idx, chunk_len);
                            let cur_rnd = rnd_ctr.fetch_add(chunk_len, Ordering::SeqCst) + chunk_len;
                            rendered_chunks.push((chunk_idx, chunk_mp4));
                            emit_progress(
                                "render_segments",
                                format!("Đang dựng video phân đoạn (chunk {} — {}/{} frames)", chunk_idx + 1, cur_rnd, total_scenes),
                            );
                            continue;
                        }

                        let permit = semaphore.clone().acquire_owned().await.unwrap();
                        let engine = render_engine.clone();
                        let p_settings = proj_settings.clone();
                        let f_bin = ffmpeg.clone();
                        let encoder_cloned = enc.clone();
                        let prof_cloned = prof.clone();
                        let extra_cloned = extra.clone();
                        let chunk_mp4_render = chunk_mp4.clone();
                        let manifest_clone = manifest_path.clone();
                        let c_hash_clone = c_hash.clone();
                        let root_cloned = root.clone();
                        let scs = scenes_with_audio.clone();

                        let chunk_mp4_for_ret = chunk_mp4.clone();
                        join_set.spawn(async move {
                            let _permit = permit;
                            tokio::task::spawn_blocking(move || {
                                let render_res = engine.render_chunk_single_pass(
                                    &scs,
                                    &p_settings,
                                    &f_bin,
                                    &encoder_cloned,
                                    &prof_cloned,
                                    &extra_cloned,
                                    &chunk_mp4_render,
                                    &root_cloned,
                                );
                                if let Err(e) = render_res {
                                    if encoder_cloned != "libx264" {
                                        log::warn!("Chunk {} render bằng {} lỗi ({:?}), tự động fallback CPU libx264...", chunk_idx, encoder_cloned, e);
                                        engine.render_chunk_single_pass(
                                            &scs,
                                            &p_settings,
                                            &f_bin,
                                            "libx264",
                                            &prof_cloned,
                                            &[],
                                            &chunk_mp4_render,
                                            &root_cloned,
                                        )?;
                                    } else {
                                        return Err(e);
                                    }
                                }
                                Ok(())
                            })
                            .await
                            .map_err(|e| anyhow::anyhow!("Task panic chunk {}: {:?}", chunk_idx, e))??;
                            FrameSync::save_chunk_manifest(&manifest_clone, &c_hash_clone);
                            Ok((chunk_idx, chunk_mp4_for_ret, chunk_len, c_hash_clone, manifest_clone))
                        });
                        continue;
                    }

                    // Không có batch mới
                    if join_set.is_empty() {
                        if tts_done_signal.load(Ordering::SeqCst) {
                            let is_empty = { dynamic_queue.lock().await.is_empty() };
                            if is_empty {
                                break;
                            }
                        }
                        dynamic_notify.notified().await;
                        continue;
                    }

                    // Chờ 1 chunk hoàn tất
                    if let Some(res) = join_set.join_next().await {
                        match res {
                            Ok(Ok((chunk_idx, chunk_mp4, chunk_len, _, _))) => {
                                let cur_rnd = rnd_ctr.fetch_add(chunk_len, Ordering::SeqCst) + chunk_len;
                                rendered_chunks.push((chunk_idx, chunk_mp4));
                                emit_progress(
                                    "render_segments",
                                    format!("Đang dựng video phân đoạn (chunk {} — {}/{} frames)", chunk_idx + 1, cur_rnd, total_scenes),
                                );
                            }
                            Ok(Err(e)) => return Err(e),
                            Err(e) => return Err(anyhow::anyhow!("Join chunk task lỗi: {:?}", e)),
                        }
                    }
                }

                // Đợi nốt các chunk còn lại
                while let Some(res) = join_set.join_next().await {
                    match res {
                        Ok(Ok((chunk_idx, chunk_mp4, chunk_len, _, _))) => {
                            let cur_rnd = rnd_ctr.fetch_add(chunk_len, Ordering::SeqCst) + chunk_len;
                            rendered_chunks.push((chunk_idx, chunk_mp4));
                            emit_progress(
                                "render_segments",
                                format!("Đang dựng video phân đoạn (chunk {} — {}/{} frames)", chunk_idx + 1, cur_rnd, total_scenes),
                            );
                        }
                        Ok(Err(e)) => return Err(e),
                        Err(e) => return Err(anyhow::anyhow!("Join chunk task lỗi: {:?}", e)),
                    }
                }

                Ok(rendered_chunks)
            })
        };

        // Chờ Narration hoàn tất
        if let Err(e) = narration_task.await.map_err(|e| anyhow::anyhow!("Task narration panic: {:?}", e))? {
            log::error!("{}", e);
            self.fail_job(&job_id, "render.full", &e.to_string()).await;
            return Err(e);
        }

        // Chờ TTS hoàn tất
        if let Err(e) = tts_task.await.map_err(|e| anyhow::anyhow!("Task TTS panic: {:?}", e))? {
            log::error!("{}", e);
            self.fail_job(&job_id, "render.full", &e.to_string()).await;
            return Err(e);
        }

        // Chờ Render chunks hoàn tất
        let chunks_indexed = match render_chunks_task.await.map_err(|e| anyhow::anyhow!("Task chunk render panic: {:?}", e))? {
            Ok(c) => c,
            Err(e) => {
                log::error!("{}", e);
                self.fail_job(&job_id, "render.full", &e.to_string()).await;
                return Err(e);
            }
        };

        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, "render.full").await;
            return Ok(job_id);
        }

        // Sắp xếp đúng thứ tự chunk index
        let mut chunks_sorted = chunks_indexed;
        chunks_sorted.sort_by_key(|k| k.0);
        let mut segments: Vec<PathBuf> = Vec::with_capacity(chunks_sorted.len() + 2);

        // Chèn Intro nếu có và hợp lệ
        if !profile.intro_outro.intro_path.trim().is_empty() {
            let intro_p = PathBuf::from(&profile.intro_outro.intro_path);
            if intro_p.exists() {
                segments.push(intro_p);
            }
        }

        segments.extend(chunks_sorted.into_iter().map(|s| s.1));

        // Chèn Outro nếu có và hợp lệ
        if !profile.intro_outro.outro_path.trim().is_empty() {
            let outro_p = PathBuf::from(&profile.intro_outro.outro_path);
            if outro_p.exists() {
                segments.push(outro_p);
            }
        }

        // 3. CONCAT VIDEO & HẬU KỲ
        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, "render.full").await;
            return Ok(job_id);
        }
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id.clone(),
                "type": "render.full",
                "status": "running",
                "progress": 0.92,
                "message": "Đang ghép nối các đoạn video...",
                "progress_detail": {
                    "phase": "render_concat",
                    "current": total_scenes,
                    "current_frame": total_scenes,
                    "total_frames": total_scenes,
                    "completed": total_scenes,
                }
            }),
        );

        let temp_concat_mp4 = output_dir.join("concat_raw.mp4");
        let ffmpeg_bin_cloned = settings.system.hardware.ffmpeg_bin.clone();
        let temp_concat_mp4_render = temp_concat_mp4.clone();
        let engine_arc = self.render_engine.clone();
        let concat_res = tokio::task::spawn_blocking(move || {
            engine_arc
                .concat_segments(&segments, &ffmpeg_bin_cloned, &temp_concat_mp4_render)
                .map_err(|e| format!("Lỗi ghép nối video (concat): {}", e))
        })
        .await
        .map_err(|e| anyhow::anyhow!("Task panic concat: {:?}", e))?;
        if let Err(err_msg) = concat_res {
            log::error!("{}", err_msg);
            self.fail_job(&job_id, "render.full", &err_msg).await;
            return Err(anyhow::anyhow!(err_msg));
        }

        // 4+5. HẬU KỲ GỘP: BGM + Logo/Speed/Volume/Subtitle — 1 pass duy nhất (tránh double re-encode)
        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, "render.full").await;
            return Ok(job_id);
        }
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id.clone(),
                "type": "render.full",
                "status": "running",
                "progress": 0.96,
                "message": "Đang xử lý hậu kỳ (Logo/BGM/âm lượng)...",
                "progress_detail": {
                    "phase": "post_processing",
                    "current": total_scenes,
                    "current_frame": total_scenes,
                    "total_frames": total_scenes,
                    "completed": total_scenes,
                }
            }),
        );
        {
            let ffmpeg_bin_cloned = settings.system.hardware.ffmpeg_bin.clone();
            let concat_input = temp_concat_mp4.clone();
            let final_mp4_cloned = final_mp4.clone();
            let profile_cloned = profile.clone();
            let out_w = project.settings.out_w;
            let out_h = project.settings.out_h;
            let engine_arc = self.render_engine.clone();
            let post_res = tokio::task::spawn_blocking(move || {
                engine_arc
                    .apply_post_with_bgm(
                        &ffmpeg_bin_cloned,
                        &concat_input,
                        &final_mp4_cloned,
                        &profile_cloned,
                        out_w,
                        out_h,
                    )
                    .map_err(|e| format!("Lỗi hậu kỳ gộp (post+bgm): {}", e))
            })
            .await
            .map_err(|e| anyhow::anyhow!("Task panic post: {:?}", e))?;
            if let Err(err_msg) = post_res {
                log::error!("{}", err_msg);
                self.fail_job(&job_id, "render.full", &err_msg).await;
                return Err(anyhow::anyhow!(err_msg));
            }
        }

        // Dọn dẹp file trung gian sau khi thành công (blocking I/O -> spawn_blocking)
        {
            let output_dir_clone = output_dir.clone();
            let _ = tokio::task::spawn_blocking(move || {
                if let Ok(entries) = std::fs::read_dir(&output_dir_clone) {
                    for entry in entries.flatten() {
                        let name = entry.file_name().to_string_lossy().to_string();
                        let is_audio = name.starts_with("tts_") && (name.ends_with(".mp3") || name.ends_with(".meta"));
                        let is_seg = name.starts_with("seg_") && (name.ends_with(".mp4") || name.ends_with(".manifest"));
                        // Giữ chunk_*.mp4 để cache, chỉ xóa seg_/tts_
                        if is_audio || is_seg {
                            let _ = std::fs::remove_file(entry.path());
                        }
                    }
                }
                let _ = std::fs::remove_file(output_dir_clone.join("concat_raw.mp4"));
                let _ = std::fs::remove_file(output_dir_clone.join("with_bgm.mp4"));
                let _ = std::fs::remove_file(output_dir_clone.join("concat_list.txt"));
            })
            .await;
            log::info!("render.full: đã dọn dẹp audio TTS và video segment tạm sau khi hoàn tất render.");
        }

        // Terminal
        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, "render.full").await;
            return Ok(job_id);
        }

        {
            let mut jobs = self.active_jobs.lock().await;
            if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                job.status = "completed".to_string();
                job.progress = 100.0;
                job.completed_at = Some(
                    std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .unwrap()
                        .as_secs(),
                );
            }
        }

        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id.clone(),
                "type": "render.full",
                "status": "completed",
                "progress": 1.0,
                "message": "Render hoàn tất!",
                "result": {
                    "output_path": final_mp4.to_string_lossy(),
                    "absolute_path": final_mp4.to_string_lossy(),
                }
            }),
        );
        self.clear_cancel_flag(&job_id).await;

        Ok(job_id)
    }

    pub async fn merge_videos(
        &self,
        input_files: Vec<String>,
        output_file: String,
        job_id: Option<String>,
    ) -> Result<String> {
        let jid = job_id.unwrap_or_else(|| format!("job_{}", Uuid::new_v4().simple()));
        let settings = self.settings_manager.get_settings();
        let ffmpeg_bin = &settings.system.hardware.ffmpeg_bin;

        let paths: Vec<PathBuf> = input_files.into_iter().map(PathBuf::from).collect();
        let out_path = PathBuf::from(output_file);

        // Cập nhật tiến trình: Đang xử lý ghép video (50%)
        {
            let mut jobs = self.active_jobs.lock().await;
            if let Some(job) = jobs.iter_mut().find(|j| j.id == jid) {
                job.progress = 50.0;
                job.message = "Đang tiến hành ghép các file video...".to_string();
            }
        }
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": jid,
                "type": "tools.merge_videos",
                "status": "running",
                "progress": 0.5,
                "message": "Đang tiến hành ghép các file video...",
            }),
        );

        // concat là blocking ffmpeg => chạy trên blocking pool, tránh chặn tokio worker.
        let ffmpeg_bin_cloned = ffmpeg_bin.clone();
        let engine_arc = self.render_engine.clone();
        let merge_res = tokio::task::spawn_blocking(move || {
            engine_arc.concat_segments(&paths, &ffmpeg_bin_cloned, &out_path)
        })
        .await
        .map_err(|e| anyhow::anyhow!("Task panic khi merge video: {:?}", e))?;
        merge_res?;

        Ok(jid)
    }

    pub fn get_render_engine(&self) -> Arc<RenderEngine> {
        self.render_engine.clone()
    }

    pub fn get_tts_service(&self) -> Arc<TtsService> {
        self.tts_service.clone()
    }
}
