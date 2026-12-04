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
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::sync::{Mutex, Notify, Semaphore};
use tokio::task::JoinSet;
use uuid::Uuid;

const NARRA_PROMPT_VERSION: &str = "opencode-bubbles-v1";
const PIPELINE_WATCHDOG_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(900);

fn narration_ready(scene: &Scene) -> bool {
    !scene.narration_text.trim().is_empty() || scene.pipeline_state.as_ref().is_some_and(|pipeline| {
        !pipeline.needs_review && pipeline.narration.as_ref().is_some_and(|state| {
            state.prompt_version == NARRA_PROMPT_VERSION && state.text.is_empty()
        })
    })
}

fn sheet_bounds(scene: &Scene) -> Option<(usize, usize)> {
    let evidence = &scene.pipeline_state.as_ref()?.narration.as_ref()?.evidence;
    let values = evidence.get("opencode_sheet")?.as_array()?;
    let [start, end] = values.as_slice() else { return None };
    Some((usize::try_from(start.as_u64()?).ok()?, usize::try_from(end.as_u64()?).ok()?))
}

fn store_narra_frame(
    scene: &mut Scene,
    result: &crate::narration_v2::types::FrameResult,
    bounds: (usize, usize),
) -> Result<()> {
    let mut evidence = serde_json::to_value(result)?;
    evidence["opencode_sheet"] = serde_json::json!([bounds.0, bounds.1]);
    scene.narration_text = result.narration_text.clone();
    scene.audio_path = None;
    let pipeline = scene.pipeline_state.get_or_insert_with(Default::default);
    pipeline.needs_review = !result.warnings.is_empty();
    pipeline.narration = Some(crate::models::NarrationState {
        evidence,
        prompt_version: NARRA_PROMPT_VERSION.into(),
        text: result.narration_text.clone(),
        provider: result.writer_provider.clone(),
        model: result.writer_model.clone(),
        generated_at: std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs(),
    });
    Ok(())
}

fn next_ready_sheet(scenes: &[Scene], start: usize, legacy_size: usize) -> usize {
    if let Some((first, end)) = sheet_bounds(&scenes[start])
        .filter(|(first, end)| *first == start && *end > start && *end <= scenes.len())
    {
        let count = scenes[first..end].iter().take_while(|scene| {
            sheet_bounds(scene) == Some((first, end)) && narration_ready(scene)
        }).count();
        // A user may have edited or cleared one frame in an old sheet. Preserve the ready
        // prefix and let the Narra producer commit a new sheet for the missing range.
        return first + count;
    }

    let end = (start + legacy_size).min(scenes.len());
    start + scenes[start..end].iter().enumerate().take_while(|(offset, scene)| {
        narration_ready(scene) && (*offset == 0 || sheet_bounds(scene).is_none())
    }).count()
}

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
    active_jobs: Arc<Mutex<Vec<Job>>>,
    /// Cờ huỷ theo job_id — để các task đang chạy biết và dừng giữa chừng (cancel thật, không chỉ đổi status).
    cancel_flags: Mutex<HashMap<String, Arc<AtomicBool>>>,
    /// Quản lý PID các tiến trình FFmpeg để huỷ lập tức
    process_registry: Arc<crate::process_util::ProcessRegistry>,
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
            active_jobs: Arc::new(Mutex::new(Vec::new())),
            cancel_flags: Mutex::new(HashMap::new()),
            process_registry: Arc::new(crate::process_util::ProcessRegistry::new()),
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
        project_id: Option<&str>,
        session_window_size: usize,
        start_frame: Option<usize>,
    ) -> Result<crate::narration_v2::context_pack::StoryPromptContext> {
        use crate::narration_v2::context_pack::{cap_text, format_character_bible};
        // Runtime Brain is global; never feed another project's notes into a story-linked run.
        let story_ctx = if story_db.is_some() && story_id_opt.is_some() {
            crate::models::StoryContext::default()
        } else {
            story_brain.get_context()
        };
        let mut summary = story_ctx.summary_so_far.clone();
        let mut bible = format_character_bible(&story_ctx.characters);
        let mut name_aliases: Vec<(String,String)> = story_ctx.characters.iter().flat_map(|c| c.aliases.iter().map(|a| (a.clone(),c.name.clone()))).collect();
        let mut world_notes = story_ctx.world_notes.clone();
        let mut cast: Vec<(String, Vec<String>)> = story_ctx
            .characters
            .iter()
            .map(|c| (c.name.clone(), c.aliases.clone()))
            .collect();
        let mut tone = String::new();
        let mut style_guide = String::new();
        let mut lore_digest = String::new();
        if let (Some(db), Some(sid)) = (story_db, story_id_opt) {
            { let profile = db.get_story_profile(sid)?;
                if summary.trim().is_empty() {
                    summary = profile.summary.clone();
                }
                tone = profile.tone.clone();
                if !profile.world_notes.trim().is_empty() {
                    world_notes = profile.world_notes.clone();
                }
                if !profile.tts_notes.trim().is_empty() {
                    style_guide.push_str(&format!("\nGhi chú chuẩn bị lời đọc TTS (không đổi nội dung thoại gốc): {}", profile.tts_notes));
                }
                if !style_guide.is_empty() { style_guide.push('\n'); }
                style_guide.push_str(&profile.style_guide);
                if !profile.narration_notes.trim().is_empty() {
                    if !style_guide.is_empty() { style_guide.push('\n'); }
                    style_guide.push_str(profile.narration_notes.trim());
                }
            }
            if story_ctx.characters.is_empty() {
                { let chars = db.list_characters(sid)?;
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
                        name_aliases = mems.iter().flat_map(|c| c.aliases.iter().map(|a| (a.clone(),c.name.clone()))).collect();
                        cast = mems.iter().map(|c| (c.name.clone(), c.aliases.clone())).collect();
                    }
                }
            }
            { let docs = db.list_lore_docs(sid)?;
                let joined = docs
                    .iter()
                    .filter(|d| !d.content.trim().is_empty())
                    .map(|d| format!("[{}] {}", d.title.trim(), d.content.trim()))
                    .collect::<Vec<_>>()
                    .join("\n\n");
                lore_digest = cap_text(&joined, 1200);
            }
            // Story Art đã xác nhận thêm nhân vật ngoài Character Bible (hiệu trưởng,
            // phụ huynh, anh/chị...). Không đưa vào Bible thì Analyst/Writer chỉ thấy
            // 3 nhân vật thiết kế và gọi người khác bằng mô tả ngoại hình.
            if let Some(pid) = project_id {
                // Chỉ nhân vật đã xác nhận TRƯỚC frame bắt đầu: entity của frame sau
                // không được vào bible/cast khi resume hoặc chạy lại từ đầu.
                if let Ok(snapshot) = db.story_memory_snapshot(sid, Some(pid), start_frame) {
                    let mut known: std::collections::HashSet<String> =
                        cast.iter().map(|(name, _)| name.trim().to_lowercase()).collect();
                    let mut extra = Vec::new();
                    for entity in snapshot.entities.iter().filter(|entity| {
                        entity.status == "confirmed" && entity.name.trim().chars().count() >= 2
                    }) {
                        let name = entity.name.trim().to_string();
                        let key = name.to_lowercase();
                        if !known.insert(key) {
                            continue;
                        }
                        let role = snapshot
                            .facts
                            .iter()
                            .find(|fact| {
                                fact.status == "confirmed"
                                    && fact.key.starts_with(&name)
                                    && (fact.key.contains("chức vụ")
                                        || fact.key.contains("chức_nghiệp")
                                        || fact.key.contains("danh hiệu"))
                            })
                            .map(|fact| fact.value.lines().next().unwrap_or("").trim().to_string())
                            .filter(|value| !value.is_empty());
                        let appearance = cap_text(&entity.appearance, 160);
                        extra.push(match role {
                            Some(role) => format!("- {name} | ngoại hình: {appearance} | vai trò: {role}"),
                            None => format!("- {name} | ngoại hình: {appearance}"),
                        });
                        cast.push((name, Vec::new()));
                    }
                    if !extra.is_empty() {
                        if !bible.trim().is_empty() {
                            bible.push_str("\n\n");
                        }
                        bible.push_str("=== STORY ART CAST (đã xác nhận; dùng đúng tên này khi nhận ra ngoại hình) ===\n");
                        bible.push_str(&extra.join("\n"));
                    }
                }
            }
            // Danh bạ tên toàn truyện: project mới mở giữa truyện (vd 570-572) có
            // start_frame = 0 nên snapshot theo frame không trả về entity nào; Vision
            // cần tên+ngoại hình của canon cũ để gán speaker. Chỉ dùng để GỌI TÊN,
            // không đưa fact/timeline tương lai vào ngữ cảnh.
            if let Ok(full) = db.story_memory_snapshot(sid, None, None) {
                let mut known: std::collections::HashSet<String> =
                    cast.iter().map(|(name, _)| name.trim().to_lowercase()).collect();
                let mut extra = Vec::new();
                for entity in full.entities.iter().filter(|entity| {
                    entity.status == "confirmed" && entity.name.trim().chars().count() >= 2
                }) {
                    let name = entity.name.trim().to_string();
                    if !known.insert(name.to_lowercase()) {
                        continue;
                    }
                    let appearance = cap_text(&entity.appearance, 80);
                    extra.push(format!("- {name} | ngoại hình: {appearance}"));
                    cast.push((name, Vec::new()));
                }
                if !extra.is_empty() {
                    if !bible.trim().is_empty() {
                        bible.push_str("

");
                    }
                    bible.push_str("=== DANH BẠ TÊN TOÀN TRUYỆN (Story Art; dùng để gọi tên khi nhận ra ngoại hình) ===
");
                    bible.push_str(&extra.join("
"));
                }
            }
        }
        Ok(crate::narration_v2::context_pack::StoryPromptContext {
            story_summary: summary,
            bible_digest: bible,
            name_aliases,
            tone,
            style_guide,
            world_notes,
            lore_digest,
            session_window_size,
            cast,
        })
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
        // Diệt ngay lập tức các tiến trình con FFmpeg đang chạy của job này
        self.process_registry.kill_job_processes(job_id);
        found
    }

    /// Hủy toàn bộ job và diệt tất cả tiến trình con đang chạy (gọi khi đóng ứng dụng)
    pub async fn cancel_all_jobs(&self) {
        {
            let mut jobs = self.active_jobs.lock().await;
            for job in jobs.iter_mut() {
                if job.status == "running" {
                    job.status = "cancelled".to_string();
                    job.message = "Đã hủy tác vụ khi đóng ứng dụng".to_string();
                }
            }
        }
        {
            let flags = self.cancel_flags.lock().await;
            for flag in flags.values() {
                flag.store(true, Ordering::SeqCst);
            }
        }
        self.process_registry.kill_all();
    }

    pub fn get_process_registry(&self) -> Arc<crate::process_util::ProcessRegistry> {
        self.process_registry.clone()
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
        self.process_registry.clear_job(job_id);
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
        self.process_registry.clear_job(job_id);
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
        self.process_registry.clear_job(job_id);
    }

    pub async fn run_batch_narration(
        &self,
        job_id_override: Option<String>,
        project: Project,
        opts: BatchRunOptions,
    ) -> Result<String> {
        let job_id = job_id_override.unwrap_or_else(|| format!("job_{}", Uuid::new_v4().simple()));

        let initial_job = Job::new(
            job_id.clone(),
            "pipeline.run-batch".to_string(),
            "Bắt đầu AI pipeline...".to_string(),
        );

        {
            self.register_job_if_absent(initial_job).await;
        }
        let cancel_flag = self.get_or_create_cancel_flag(&job_id).await;
        let _project_job_guard = match self.project_manager.try_job_lock(&project.project_id) {
            Ok(guard) => guard,
            Err(error) => { self.fail_job(&job_id,"pipeline.run-batch",&error.to_string()).await; return Err(error); }
        };

        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id,
                "type": "pipeline.run-batch",
                "status": "running",
                "progress": 0.0,
                "message": "Bắt đầu AI pipeline...",
                "progress_detail": {
                    "phase": "text",
                    "current": 0,
                    "total_frames": project.chapters.iter().map(|c| c.scenes.len()).sum::<usize>(),
                }
            }),
        );

        let settings = self.settings_manager.get_settings();

        let start_idx = opts.start_frame_index.unwrap_or(0);
        let jid = job_id.clone();
        let event_hub = self.event_hub.clone();

        let job_project = project.clone();
        let mut combined_chapter = crate::models::Chapter { id: "job".into(), chapter_number: 1, title: String::new(), scenes: project.chapters.iter().flat_map(|c| c.scenes.clone()).collect() };
        if !project.chapters.is_empty() {
            let chapter = &mut combined_chapter;
            let total_frames = chapter.scenes.len();
            let scenes_slice = if start_idx < total_frames {
                &chapter.scenes[start_idx..]
            } else {
                &chapter.scenes[..0]
            };



            // Chỉ sinh lời dẫn cho frame còn thiếu khi không `force` (fill-missing).
            // Hỗ trợ "Continue/Review" và Resume: frame đã có text được giữ nguyên,
            // tránh tốn token và không ghi đè dữ liệu đã chốt.
            // `continue_review` = "chạy tiếp phần thiếu" => fill_missing bỏ qua frame đã có text.
            // frame_refs giữ index gốc; engine phải tách batch tại mọi gap để không kể frame
            // rời rạc thành chuỗi liên tục.
            let fill_missing = !opts.force && opts.continue_review;
            let mut frame_refs: Vec<crate::narration_v2::types::FrameRef> =
                Vec::with_capacity(scenes_slice.len());
            for (idx, s) in scenes_slice.iter().enumerate() {
                if fill_missing && narration_ready(s) {
                    continue;
                }
                frame_refs.push(crate::narration_v2::types::FrameRef {
                    index: start_idx + idx,
                    image_path: s.image_path.clone(),
                });
            }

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


                let expected_project = job_project.clone();

                let on_batch_cb = {
                    let jid_clone = jid_clone.clone();
                    let event_hub_clone = event_hub_clone.clone();
                    let project_manager_clone = project_manager_clone.clone();


                    move |batch_results: &[crate::narration_v2::types::FrameResult], tts_ready: bool| {
                            let bounds = (batch_results[0].frame_index, batch_results[batch_results.len() - 1].frame_index + 1);

                        // 1. Cập nhật state trong ProjectManager realtime
                        project_manager_clone.commit_job_update(&expected_project, |cur_proj| {
                            let mut flat: Vec<_> = cur_proj.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
                            for res in batch_results {
                                let sc = flat.get_mut(res.frame_index).ok_or_else(|| anyhow::anyhow!("Frame index không hợp lệ"))?;
                                store_narra_frame(sc, res, bounds)?;
                            }
                            Ok(())
                        })?;

                        // 2. Bắn SSE event từng frame realtime cho UI
                        for res in batch_results {
                            let total_f = total_frames;
                            let cur_f = res.frame_index + 1;
                            let pct = if total_f > 0 { (cur_f as f32 / total_f as f32) * 100.0 } else { 0.0 };

                            event_hub_clone.emit(
                                "pipeline.frame.updated",
                                serde_json::json!({
                                    "job_id": jid_clone,
                                    "job_type": "pipeline.run-batch",
                                    "frame_result": {
                                        "frame_index": res.frame_index,
                                        "final_text": res.narration_text.clone(),
                                        "narration_text": res.narration_text.clone(),
                                        "text": res.narration_text.clone(),
                                        "status": "completed",
                                        "needs_review": !res.warnings.is_empty(),
                                        "warnings": res.warnings.clone(),
                                        "pipeline_state": {"narration": {"prompt_version": NARRA_PROMPT_VERSION, "text": res.narration_text.clone()}},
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
                                    "type": "pipeline.run-batch",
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
                        if !tts_ready {
                            anyhow::bail!("QC chưa hoàn tất cho nhóm frame; dừng trước TTS để tránh đọc text chưa duyệt");
                        }
                        Ok(())
                    }
                };

                let settings_manager_for_engine = self.settings_manager.clone();
                let config_resolver = move || settings_manager_for_engine.get_settings().ai;

                if let Err(err) = crate::narration_v2::opencode::run(
                    &self.project_manager, &job_project, &frame_refs, self.story_db.as_deref(),
                    Some(&cancel_fn), &on_batch_cb, None, &config_resolver,
                ).await
                {
                    if cancel_flag.load(Ordering::SeqCst)
                        || crate::narration_v2::opencode::is_cancelled(&err)
                    {
                        self.mark_job_cancelled(&job_id, "pipeline.run-batch").await;
                        return Ok(job_id);
                    }
                    let err_msg = format!("Lỗi Narra OpenCode: {}", err);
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


        }

        // Terminal: nếu bị huỷ giữa chừng (có thể đã lưu partial text) => báo cancelled, không phải completed.
        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, "pipeline.run-batch").await;
            return Ok(job_id);
        }

        {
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
    ) -> Result<String> {
        let mut settings = self.settings_manager.get_settings();
        settings.render_profile.tts = profile.tts.clone();

        let encoder = RenderEngine::detect_best_encoder(
            &settings.system.hardware.ffmpeg_bin,
            &settings.system.hardware.encoder,
        );

        let job_id = job_id_override.unwrap_or_else(|| format!("job_{}", Uuid::new_v4().simple()));

        {
            // Push nếu chưa tồn tại — render_full có thể đã đăng ký job này trước đó.
            self.register_job_if_absent(Job::new(
                job_id.clone(),
                "render.full".to_string(),
                "Chuẩn bị pipeline render video...".to_string(),
            ))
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
        let _project_job_guard = match self.project_manager.try_job_lock(&project.project_id) {
            Ok(guard) => guard,
            Err(error) => { self.fail_job(&job_id,"render.full",&error.to_string()).await; return Err(error); }
        };

        if !output_dir.exists() {
            std::fs::create_dir_all(&output_dir)?;
        }

        // CHẠY MỚI (force_tts): dọn artifacts cũ để không lẫn dữ liệu mới.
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

        // Fixed chunk boundaries let resume reuse the same completed frame groups.
        let legacy_chunk_size = crate::narration_v2::opencode::sheet_size(&settings.ai);
        let effective_fps = if profile.draft_mode {
            15
        } else if profile.output.fps > 0 {
            profile.output.fps
        } else {
            project.settings.fps.max(1)
        };
        let render_settings_hash = format!(
            "{}:{}",
            FrameSync::render_settings_hash(
                profile.audio.frame_silence_seconds,
                profile.animation.auto_zoom_enabled && !profile.draft_mode,
                effective_fps,
                profile.background.blur_luma,
                profile.background.blur_chroma,
                profile.animation.zoom_delta_max,
                profile.animation.zoom_speed,
                &profile.aspect.ratio,
                profile.draft_mode,
            ),
            // Toàn bộ hiệu ứng đã nằm trong chunk, nên đổi bất kỳ thiết lập render nào
            // cũng phải vô hiệu cache chunk cũ để không dùng nhầm video thiếu hiệu ứng.
            FrameSync::render_profile_hash(&profile),
        );
        let first_forced_frame = start_frame_index.unwrap_or(0);

        // Counters tiến trình gối đầu
        let text_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let tts_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let render_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        // Unlike Notify, this survives a heartbeat emitted before the renderer waits.
        let narra_activity_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));

        // Xác định số frame đã có text sẵn
        let initial_text_ready = raw_scenes.iter().filter(|s| narration_ready(s)).count();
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
            let active_jobs_sync = self.active_jobs.clone();
            move |phase: &str, msg: String| {
                let txt = text_ctr.load(Ordering::SeqCst);
                let tts = tts_ctr.load(Ordering::SeqCst);
                let rnd = rnd_ctr.load(Ordering::SeqCst);
                let overall_pct = ((txt as f32 / total_scenes as f32) * 15.0
                    + (tts as f32 / total_scenes as f32) * 35.0
                    + (rnd as f32 / total_scenes as f32) * 40.0)
                    .min(90.0);
                let current_completed = rnd;

                let detail_json = serde_json::json!({
                    "phase": phase,
                    "current": rnd.max(tts).max(txt),
                    "current_frame": rnd.max(tts).max(txt),
                    "total_frames": total_scenes,
                    "completed": current_completed,
                    "text_completed": txt,
                    "tts_completed": tts,
                    "render_completed": rnd,
                    "message": msg,
                });

                if let Ok(mut jobs) = active_jobs_sync.try_lock() {
                    if let Some(job) = jobs.iter_mut().find(|j| j.id == jid) {
                        job.progress = overall_pct;
                        job.message = msg.clone();
                        job.progress_detail = Some(detail_json.clone());
                    }
                }

                event_hub.emit(
                    "job.updated",
                    serde_json::json!({
                        "id": jid.clone(),
                        "type": "render.full",
                        "status": "running",
                        "progress": overall_pct / 100.0,
                        "message": msg,
                        "progress_detail": detail_json,
                    }),
                );
            }
        };

        let final_scenes_shared = Arc::new(std::sync::Mutex::new(raw_scenes.clone()));
        let final_scenes_for_narration = final_scenes_shared.clone();
        let final_scenes_for_tts = final_scenes_shared.clone();

        // Kênh streaming giữa Narration -> TTS
        // Dữ liệu: (frame_idx, Scene)
        let (narration_tx, mut narration_rx) = tokio::sync::mpsc::channel::<Vec<(usize, Scene)>>(total_scenes + 1);

        let dynamic_queue: Arc<Mutex<VecDeque<(usize, Vec<Scene>)>>> = Arc::new(Mutex::new(VecDeque::new()));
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
            let dynamic_notify_for_narration = dynamic_notify.clone();
            let jid = job_id.clone();
            let event_hub = self.event_hub.clone();
            let project_manager = self.project_manager.clone();
            let story_db = self.story_db.clone();
            let expected_project = project.clone();
            let opencode_project = expected_project.clone();
            let chapter_idx_clone = chapter_idx_for_stream;
            let settings = settings.clone();
            let settings_manager = self.settings_manager.clone();
            let text_ctr = text_done_counter.clone();
            let narra_activity = narra_activity_counter.clone();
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
                    if fill_missing && narration_ready(s) {
                        continue;
                    }
                    frame_refs.push(crate::narration_v2::types::FrameRef {
                        index: idx,
                        image_path: s.image_path.clone(),
                    });
                }


                let streamed_up_to = Arc::new(std::sync::Mutex::new(0usize));
                let mut scenes_init = scenes.clone();
                if force_text {
                    // Chạy mới từ Text: xoá text cũ và audio cũ của các frame từ start_idx
                    // để không đẩy nhầm text cũ vào TTS trước khi AI sinh xong.
                    for (idx, sc) in scenes_init.iter_mut().enumerate() {
                        if idx >= start_idx {
                            sc.narration_text.clear();
                            if let Some(state) = &mut sc.pipeline_state { state.narration = None; }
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
                let scenes_shared = Arc::new(std::sync::Mutex::new(scenes_init.clone()));

                // Đồng bộ ngay project_manager khi force_text/force_tts để UI và file .mk không còn dữ liệu cũ.
                if force_text || force_tts {
                    project_manager.commit_job_update(&expected_project, |cur_proj| {
                        for (idx, sc) in cur_proj.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).enumerate() {
                            if idx >= start_idx { if force_text { sc.narration_text.clear(); if let Some(state) = &mut sc.pipeline_state { state.narration = None; } } sc.audio_path = None; }
                        }
                        Ok(())
                    })?;
                }

                let flush_stream_scenes = move |streamed_up_to: &std::sync::Mutex<usize>,
                                           scenes_lock: &std::sync::Mutex<Vec<Scene>>,
                                           tx: &tokio::sync::mpsc::Sender<Vec<(usize, Scene)>>| {
                    if let (Ok(mut up_to), Ok(scenes)) = (streamed_up_to.lock(), scenes_lock.lock()) {
                        while *up_to < scenes.len() {
                            let start = *up_to;
                            let end = next_ready_sheet(&scenes, start, legacy_chunk_size);
                            if end == start { break; }
                            let sheet = (start..end).map(|index| (index, scenes[index].clone())).collect();
                            if tx.try_send(sheet).is_err() { break; }
                            *up_to = end;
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

                let cancel_fn = {
                    let f = cancel_flag.clone();
                    move || f.load(Ordering::SeqCst)
                };

                let dynamic_notify_for_batch = dynamic_notify_for_narration.clone();
                let on_batch_cb = {
                    let jid_clone = jid.clone();
                    let event_hub_clone = event_hub.clone();
                    let project_manager_clone = project_manager.clone();


                    let text_ctr = text_ctr.clone();
                    let emit_progress = emit_progress.clone();
                    let narration_tx = narration_tx.clone();
                    let scenes_shared_clone = scenes_shared.clone();
                    let final_scenes_shared_clone = final_scenes_for_narration.clone();
                    let streamed_up_to_clone = streamed_up_to.clone();

                    move |batch_results: &[crate::narration_v2::types::FrameResult], tts_ready: bool| {
                            let bounds = (batch_results[0].frame_index, batch_results[batch_results.len() - 1].frame_index + 1);

                        project_manager_clone.commit_job_update(&expected_project, |cur_proj| {
                            let mut flat: Vec<_> = cur_proj.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
                            for res in batch_results {
                                let sc = flat.get_mut(res.frame_index).ok_or_else(|| anyhow::anyhow!("Frame index không hợp lệ"))?;
                                store_narra_frame(sc, res, bounds)?;
                            }
                            Ok(())
                        })?;

                        for shared in [&scenes_shared_clone, &final_scenes_shared_clone] {
                            let mut scenes = shared.lock().map_err(|_| anyhow::anyhow!("Không thể cập nhật sheet Narra"))?;
                            for res in batch_results {
                                store_narra_frame(&mut scenes[res.frame_index], res, bounds)?;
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
                                        "needs_review": !res.warnings.is_empty(),
                                        "warnings": res.warnings.clone(),
                                        "pipeline_state": {"narration": {"prompt_version": NARRA_PROMPT_VERSION, "text": res.narration_text.clone()}},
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

                        if !tts_ready {
                            dynamic_notify_for_batch.notify_waiters();
                            anyhow::bail!("QC chưa hoàn tất cho nhóm frame; dừng trước TTS để tránh đọc text chưa duyệt");
                        }

                        // Flush tất cả frame liên tục từ streamed_up_to đã có text vào TTS
                        flush_stream_scenes(&streamed_up_to_clone, &scenes_shared_clone, &narration_tx);
                        dynamic_notify_for_batch.notify_waiters();

                        let cur_txt = text_ctr.load(Ordering::SeqCst);
                        emit_progress("text", format!("Đang tạo lời dẫn AI ({}/{})", cur_txt, total_scenes));
                        Ok(())
                    }
                };

                let emit_progress_step = emit_progress.clone();
                let dynamic_notify_for_step = dynamic_notify_for_narration.clone();
                let on_step_cb = move |f_start: usize, f_end: usize| {
                    narra_activity.fetch_add(1, Ordering::SeqCst);
                    dynamic_notify_for_step.notify_waiters();
                    emit_progress_step("text", format!(
                        "OpenCode đang xử lý khung {}–{} / {}", f_start + 1, f_end + 1, total_scenes
                    ));
                };

                let settings_manager_for_engine = settings_manager.clone();
                let config_resolver = move || settings_manager_for_engine.get_settings().ai;

                let run_res = crate::narration_v2::opencode::run(
                    &project_manager, &opencode_project, &frame_refs, story_db.as_deref(),
                    Some(&cancel_fn), &on_batch_cb, Some(&on_step_cb), &config_resolver,
                ).await;

                if let Err(e) = run_res {
                    return Err(anyhow::anyhow!("Lỗi Narra OpenCode: {}", e));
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
            let project_root_tts = project_root.clone();
            let project_manager_for_tts = self.project_manager.clone();
            let expected_project = project.clone();

            tokio::spawn(async move {
                let semaphore = Arc::new(Semaphore::new(3));
                let mut join_set: JoinSet<Result<Vec<(usize, Scene)>, anyhow::Error>> = JoinSet::new();
                let mut pending: BTreeMap<usize, Scene> = BTreeMap::new();
                let mut sheet_ranges = VecDeque::<(usize, usize)>::new();
                let mut narration_done = false;

                async fn flush_pending(
                    pending: &mut BTreeMap<usize, Scene>,
                    sheet_ranges: &mut VecDeque<(usize, usize)>,
                    queue: &Arc<Mutex<VecDeque<(usize, Vec<Scene>)>>>,
                    notify: &Arc<Notify>,
                ) {
                    let mut ready = Vec::new();
                    while let Some(&(start, end)) = sheet_ranges.front() {
                        if !(start..end).all(|index| pending.contains_key(&index)) { break; }
                        ready.push((start, (start..end).filter_map(|index| pending.remove(&index)).collect()));
                        sheet_ranges.pop_front();
                    }
                    if !ready.is_empty() {
                        queue.lock().await.extend(ready);
                        notify.notify_one();
                    }
                }

                loop {
                    tokio::select! {
                        biased;
                        res = join_set.join_next(), if !join_set.is_empty() => {
                            match res.unwrap() {
                                Ok(Ok(batch_scenes)) => {
                                    project_manager_for_tts.commit_job_update(&expected_project, |cur_proj| {
                                        let mut flat: Vec<_> = cur_proj.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
                                        for (idx, sc) in &batch_scenes {
                                            let target = flat.get_mut(*idx).ok_or_else(|| anyhow::anyhow!("Frame TTS không hợp lệ"))?;
                                            target.audio_path = sc.audio_path.clone(); target.duration_sec = sc.duration_sec;
                                        }
                                        Ok(())
                                    })?;
                                    for (idx, scene) in batch_scenes {
                                        if let Ok(mut scs) = final_scenes_for_tts.lock() {
                                            if let Some(s) = scs.get_mut(idx) {
                                                *s = scene.clone();
                                            }
                                        }
                                        pending.insert(idx, scene);
                                        let cur_tts = tts_ctr.fetch_add(1, Ordering::SeqCst) + 1;
                                        emit_progress("tts_segment", format!("Đang tạo giọng đọc TTS ({}/{})", cur_tts, total_scenes));
                                    }
                                    flush_pending(&mut pending, &mut sheet_ranges, &dynamic_queue, &dynamic_notify).await;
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
                        maybe_item = narration_rx.recv(), if !narration_done && join_set.len() < 3 => {
                            match maybe_item {
                                Some(batch) => {
                                    if cancel_flag.load(Ordering::SeqCst) {
                                        join_set.abort_all();
                                        return Ok::<(), anyhow::Error>(());
                                    }

                                    sheet_ranges.push_back((batch[0].0, batch[batch.len() - 1].0 + 1));

                                    let mut to_synthesize: Vec<(usize, Scene, PathBuf)> = Vec::new();

                                    for (item_idx, item_scene) in batch {
                                        let existing_audio = item_scene.audio_path.as_ref().map(|p| {
                                            let path = PathBuf::from(p);
                                            if path.is_relative() { project_root_tts.join(path) } else { path }
                                        });
                                        let cleaned_text = crate::tts::TtsService::preprocess_text_for_tts(&item_scene.narration_text);
                                        let expected_hash = crate::tts::TtsService::calculate_hash(&cleaned_text, &settings);
                                        let force_frame = (force_tts || force_text) && item_idx >= first_forced_frame;
                                        let existing_duration = if !force_frame && existing_audio.as_ref().is_some_and(|p|crate::tts::TtsService::is_cache_valid(p,&p.with_extension("meta"),&expected_hash)) {
                                            if let Some(path) = existing_audio.as_ref() {
                                                tts_service.get_audio_duration(&settings.system.hardware.ffprobe_bin, path).await.ok()
                                            } else { None }
                                        } else { None };
                                        let needs_tts = existing_duration.is_none();

                                        if !needs_tts {
                                            let mut sc = item_scene;
                                            sc.duration_sec = existing_duration.unwrap();
                                            if let Ok(mut scs) = final_scenes_for_tts.lock() {
                                                if let Some(s) = scs.get_mut(item_idx) {
                                                    *s = sc.clone();
                                                }
                                            }
                                            pending.insert(item_idx, sc);
                                            let cur_tts = tts_ctr.fetch_add(1, Ordering::SeqCst) + 1;
                                            emit_progress("tts_segment", format!("Đang tạo giọng đọc TTS ({}/{})", cur_tts, total_scenes));
                                        } else if item_scene.narration_text.trim().is_empty() {
                                            anyhow::ensure!(narration_ready(&item_scene), "Khung {} chưa được Narra duyệt", item_idx + 1);
                                            let mut scene = item_scene;
                                            scene.audio_path = None;
                                            scene.duration_sec = scene.duration_sec.max(1.0);
                                            if let Ok(mut scenes) = final_scenes_for_tts.lock() {
                                                scenes[item_idx] = scene.clone();
                                            }
                                            pending.insert(item_idx, scene);
                                            let done = tts_ctr.fetch_add(1, Ordering::SeqCst) + 1;
                                            emit_progress("tts_segment", format!("Đã xử lý âm thanh ({}/{})", done, total_scenes));
                                        } else {
                                            let audio_file = out_dir.join(format!("tts_idx_{:05}_{}.mp3", item_idx, item_scene.id));
                                            let cached_duration = if !force_frame && crate::tts::TtsService::is_cache_valid(&audio_file,&audio_file.with_extension("meta"),&expected_hash) {
                                                tts_service.get_audio_duration(&settings.system.hardware.ffprobe_bin, &audio_file).await.ok()
                                            } else { None };

                                            if let Some(duration) = cached_duration {
                                                let mut sc = item_scene;
                                                sc.audio_path = Some(audio_file.to_string_lossy().to_string());
                                                sc.duration_sec = duration;
                                                if let Ok(mut scs) = final_scenes_for_tts.lock() {
                                                    if let Some(s) = scs.get_mut(item_idx) {
                                                        *s = sc.clone();
                                                    }
                                                }
                                                pending.insert(item_idx, sc);
                                                let cur_tts = tts_ctr.fetch_add(1, Ordering::SeqCst) + 1;
                                                emit_progress("tts_segment", format!("Đang tạo giọng đọc TTS ({}/{})", cur_tts, total_scenes));
                                            } else {
                                                for path in [&audio_file, &audio_file.with_extension("meta")] {
                                                    if path.is_file() { std::fs::remove_file(path)?; }
                                                }
                                                to_synthesize.push((item_idx, item_scene, audio_file));
                                            }
                                        }
                                    }

                                    flush_pending(&mut pending, &mut sheet_ranges, &dynamic_queue, &dynamic_notify).await;

                                    if !to_synthesize.is_empty() {
                                        let permit = semaphore.clone().acquire_owned().await.unwrap();
                                        let tts_service_clone = tts_service.clone();
                                        let settings_clone = settings.clone();
                                        join_set.spawn(async move {
                                            let _permit = permit;
                                            let synth_pairs: Vec<(&str, &std::path::Path)> = to_synthesize
                                                .iter()
                                                .map(|(_, sc, p)| (sc.narration_text.as_str(), p.as_path()))
                                                .collect();

                                            if let Err(e) = tts_service_clone
                                                .synthesize_batch(&synth_pairs, &settings_clone)
                                                .await
                                            {
                                                // ponytail: batch lỗi thì fallback từng câu, câu lỗi thì dựng hình câm.
                                                log::warn!("Batch TTS thất bại ({}), fallback từng câu lẻ", e);
                                            }

                                            let mut out_scenes = Vec::with_capacity(to_synthesize.len());
                                            let ffprobe = &settings_clone.system.hardware.ffprobe_bin;

                                            for (idx, mut sc, audio_file) in to_synthesize {
                                                let mut duration = tts_service_clone.get_audio_duration(ffprobe, &audio_file).await;
                                                if duration.is_err() {
                                                    let _ = std::fs::remove_file(&audio_file);
                                                    tts_service_clone.synthesize(&sc.narration_text, &audio_file, &settings_clone, true).await
                                                        .map_err(|e| anyhow::anyhow!("TTS khung {} thất bại: {}", idx + 1, e))?;
                                                    duration = tts_service_clone.get_audio_duration(ffprobe, &audio_file).await;
                                                }
                                                sc.duration_sec = duration.map_err(|e| anyhow::anyhow!(
                                                    "TTS khung {} không có audio hợp lệ: {}. Dừng để tiếp tục lại, tránh video mất tiếng.", idx + 1, e))?;
                                                sc.audio_path = Some(audio_file.to_string_lossy().to_string());
                                                out_scenes.push((idx, sc));
                                            }

                                            Ok(out_scenes)
                                        });
                                    }
                                }
                                None => {
                                    narration_done = true;
                                }
                            }
                        }
                    }

                    if narration_done && join_set.is_empty() {
                        flush_pending(&mut pending, &mut sheet_ranges, &dynamic_queue, &dynamic_notify).await;
                        anyhow::ensure!(pending.is_empty() && sheet_ranges.is_empty(), "TTS chưa hoàn tất đủ khung trong sheet");
                        break;
                    }
                }

                tts_done_signal.store(true, Ordering::SeqCst);
                dynamic_notify.notify_waiters();
                Ok(())
            })
        };

        let ffmpeg_canonical = crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(&settings.system.hardware.ffmpeg_bin);

        // TASK 3: WORKER CHUNK RENDERER (Dynamic Single-pass Ken Burns qua FFmpeg)
        let render_chunks_task = {
            let cancel_flag = cancel_flag.clone();
            let render_engine = self.render_engine.clone();
            let proj_settings = project.settings.clone();
            let ffmpeg = ffmpeg_canonical.clone();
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
            let p_reg = self.process_registry.clone();
            let jid_chunks = job_id.clone();
            let text_ctr_chunks = text_done_counter.clone();
            let tts_ctr_chunks = tts_done_counter.clone();
            let narra_activity_chunks = narra_activity_counter.clone();

            tokio::spawn(async move {
                let mut rendered_chunks: Vec<(usize, PathBuf)> = Vec::new();
                // Tự tính mức song song theo số logical CPU và encoder thực tế.
                // Raw RGB + bicubic vẫn ăn CPU, nên không đẩy vô hạn FFmpeg vào GPU:
                // HW encoder: tối đa 3 job; CPU encoder: tối đa 4 job.
                let num_cpus = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
                let is_hw = enc.contains("nvenc") || enc.contains("qsv") || enc.contains("amf");
                let max_parallel = if is_hw { 3 } else { 4 };
                let cpu_budget = if is_hw {
                    // Chừa một nửa CPU cho decode/bicubic/rawvideo; dùng thêm slot
                    // khi máy có đủ CPU để tránh GPU bị đói dữ liệu.
                    (num_cpus / 2).max(2)
                } else {
                    (num_cpus / 2).max(1)
                };
                let parallel = if total_scenes >= 20 {
                    cpu_budget.clamp(2, max_parallel)
                } else {
                    1
                };
                log::info!(
                    "render worker tự điều chỉnh: cpu_logical={}, encoder={}, hw={}, parallel={}",
                    num_cpus, enc, is_hw, parallel
                );
                let semaphore = Arc::new(Semaphore::new(parallel));
                let mut join_set: JoinSet<Result<(usize, PathBuf, usize, String, PathBuf), anyhow::Error>> = JoinSet::new();
                let mut last_progress_at = std::time::Instant::now();
                let mut upstream_progress = (
                    text_ctr_chunks.load(Ordering::SeqCst),
                    tts_ctr_chunks.load(Ordering::SeqCst),
                    narra_activity_chunks.load(Ordering::SeqCst),
                );

                loop {
                    if cancel_flag.load(Ordering::SeqCst) {
                        join_set.abort_all();
                        return Ok::<Vec<(usize, PathBuf)>, anyhow::Error>(rendered_chunks);
                    }

                    // Thử rút batch mới nếu còn permit
                    let ready_sheet = if join_set.len() < parallel {
                        dynamic_queue.lock().await.pop_front()
                    } else {
                        None
                    };

                    if let Some((chunk_idx, scenes_with_audio)) = ready_sheet {
                        let chunk_mp4 = out_dir.join(format!("chunk_{:05}.mp4", chunk_idx));
                        let manifest_path = out_dir.join(format!("chunk_{:05}.manifest", chunk_idx));

                        let frame_hashes: Vec<String> = scenes_with_audio
                            .iter()
                            .map(|sc| {
                                let visual_hash = FrameSync::frame_sync_hash(
                                    &sc.narration_text,
                                    std::path::Path::new(&sc.image_path),
                                    sc.zoom_center[0],
                                    sc.zoom_center[1],
                                    sc.base_zoom,
                                    sc.duration_sec,
                                    &render_settings_hash,
                                );
                                let audio_hash = sc.audio_path.as_deref().map(std::path::Path::new)
                                    .map(FrameSync::media_hash).unwrap_or_default();
                                format!("{visual_hash}:{audio_hash}")
                            })
                            .collect();
                        let c_hash = FrameSync::chunk_sync_hash(&frame_hashes, &render_settings_hash);
                        let chunk_len = scenes_with_audio.len();

                        if (!(force_tts || force_text) || chunk_idx + chunk_len <= first_forced_frame) && FrameSync::is_chunk_valid(&chunk_mp4, &c_hash, &manifest_path) {
                            last_progress_at = std::time::Instant::now();
                            log::info!("Chunk {} ({} frames) cached, bỏ qua render lại.", chunk_idx, chunk_len);
                            let cur_rnd = rnd_ctr.fetch_add(chunk_len, Ordering::SeqCst) + chunk_len;
                            rendered_chunks.push((chunk_idx, chunk_mp4));
                            emit_progress(
                                "render_segments",
                                format!("Đang dựng video phân đoạn (sheet từ khung {} — {}/{} frames)", chunk_idx + 1, cur_rnd, total_scenes),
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
                        if manifest_path.is_file() { std::fs::remove_file(&manifest_path)?; }
                        let chunk_mp4_render = chunk_mp4.with_extension("partial.mp4");
                        let chunk_mp4_partial = chunk_mp4_render.clone();
                        let manifest_clone = manifest_path.clone();
                        let c_hash_clone = c_hash.clone();
                        let root_cloned = root.clone();
                        let scs = scenes_with_audio.clone();

                        let chunk_mp4_for_ret = chunk_mp4.clone();
                        let c_flag = cancel_flag.clone();
                        let p_reg_task = p_reg.clone();
                        let j_id = jid_chunks.clone();
                        let chunk_pid = std::sync::Arc::new(std::sync::atomic::AtomicU32::new(0));
                        let chunk_pid_setter = chunk_pid.clone();
                        let p_reg_cb = p_reg_task.clone();
                        let j_id_cb = j_id.clone();
                        let on_pid: Option<Arc<dyn Fn(u32) + Send + Sync>> = Some(Arc::new(move |pid| {
                            chunk_pid_setter.store(pid, Ordering::SeqCst);
                            p_reg_cb.register(&j_id_cb, pid);
                        }));

                        join_set.spawn(async move {
                            let _permit = permit;
                            let block_res = tokio::task::spawn_blocking(move || {
                                let render_res = engine.render_chunk_single_pass(
                                    &scs,
                                    &p_settings,
                                    &f_bin,
                                    &encoder_cloned,
                                    &prof_cloned,
                                    &extra_cloned,
                                    &chunk_mp4_render,
                                    &root_cloned,
                                    Some(c_flag.clone()),
                                    on_pid.clone(),
                                );
                                if let Err(e) = render_res {
                                    if encoder_cloned != "libx264" {
                                        eprintln!(">>> [CẢNH BÁO CHUNK {} LỖI VỚI {}]: {:?}", chunk_idx, encoder_cloned, e);
                                        log::warn!("Chunk {} render bằng {} lỗi ({:?}), tự động fallback CPU libx264...", chunk_idx, encoder_cloned, e);
                                        let _ = std::fs::remove_file(&chunk_mp4_render);
                                        engine.render_chunk_single_pass(
                                            &scs,
                                            &p_settings,
                                            &f_bin,
                                            "libx264",
                                            &prof_cloned,
                                            &[],
                                            &chunk_mp4_render,
                                            &root_cloned,
                                            Some(c_flag.clone()),
                                            on_pid.clone(),
                                        )?;
                                    } else {
                                        return Err(e);
                                    }
                                }
                                Ok(())
                            })
                            .await;
                            let spawned_pid = chunk_pid.load(Ordering::SeqCst);
                            if spawned_pid > 0 {
                                p_reg_task.unregister(&j_id, spawned_pid);
                            }
                            block_res
                                .map_err(|e| anyhow::anyhow!("Task panic chunk {}: {:?}", chunk_idx, e))??;
                            if chunk_mp4_for_ret.is_file() {
                                std::fs::remove_file(&chunk_mp4_for_ret)?;
                            }
                            std::fs::rename(&chunk_mp4_partial, &chunk_mp4_for_ret)?;
                            std::fs::write(&manifest_clone, &c_hash_clone)?;
                            Ok((chunk_idx, chunk_mp4_for_ret, chunk_len, c_hash_clone, manifest_clone))
                        });
                        continue;
                    }

                    // Không có batch mới
                    if join_set.is_empty() {
                        // Waiting for a full chunk is healthy while Narra/TTS still advances.
                        let current_upstream = (
                            text_ctr_chunks.load(Ordering::SeqCst),
                            tts_ctr_chunks.load(Ordering::SeqCst),
                            narra_activity_chunks.load(Ordering::SeqCst),
                        );
                        if current_upstream != upstream_progress {
                            upstream_progress = current_upstream;
                            last_progress_at = std::time::Instant::now();
                        }
                        if tts_done_signal.load(Ordering::SeqCst) {
                            let is_empty = { dynamic_queue.lock().await.is_empty() };
                            if is_empty {
                                break;
                            }
                        }
                        // OpenCode emits activity every 30s only while its bounded request
                        // is active. Keep the 15-minute idle limit for a stalled pipeline.
                        tokio::select! {
                            _ = dynamic_notify.notified() => {
                                last_progress_at = std::time::Instant::now();
                            },
                            _ = tokio::time::sleep(tokio::time::Duration::from_millis(1500)) => {
                                if last_progress_at.elapsed() >= PIPELINE_WATCHDOG_TIMEOUT {
                                    let q_len = { dynamic_queue.lock().await.len() };
                                    let text_ready = text_ctr_chunks.load(Ordering::SeqCst);
                                    let audio_ready = tts_ctr_chunks.load(Ordering::SeqCst);
                                    return Err(anyhow::anyhow!(
                                        "Pipeline không tiến triển trong 15 phút: text {}/{}, TTS {}/{}, hàng đợi Render {} scene. {}",
                                        text_ready, total_scenes, audio_ready, total_scenes, q_len,
                                        if text_ready < total_scenes && audio_ready >= text_ready {
                                            "Narra chưa cung cấp text tiếp theo; kiểm tra kết nối/provider AI trên máy này."
                                        } else if audio_ready < text_ready {
                                            "TTS chưa cung cấp audio tiếp theo; kiểm tra dịch vụ giọng đọc."
                                        } else {
                                            "Render chưa nhận đủ scene; kiểm tra pipeline và FFmpeg."
                                        }
                                    ));
                                }
                            },
                        }
                        continue;
                    }

                    // Chờ 1 chunk hoàn tất
                    tokio::select! {
                        res = join_set.join_next() => {
                            match res {
                                Some(Ok(Ok((chunk_idx, chunk_mp4, chunk_len, _, _)))) => {
                                    last_progress_at = std::time::Instant::now();
                                    let cur_rnd = rnd_ctr.fetch_add(chunk_len, Ordering::SeqCst) + chunk_len;
                                    rendered_chunks.push((chunk_idx, chunk_mp4));
                                    emit_progress(
                                        "render_segments",
                                        format!("Đang dựng video phân đoạn (sheet từ khung {} — {}/{} frames)", chunk_idx + 1, cur_rnd, total_scenes),
                                    );
                                }
                                Some(Ok(Err(e))) => return Err(e),
                                Some(Err(e)) => return Err(anyhow::anyhow!("Join chunk task lỗi: {:?}", e)),
                                None => {}
                            }
                        }
                        _ = tokio::time::sleep(tokio::time::Duration::from_secs(30)) => {
                            // Upstream heartbeats must not hide a stuck FFmpeg chunk.
                            if last_progress_at.elapsed() >= PIPELINE_WATCHDOG_TIMEOUT {
                                return Err(anyhow::anyhow!(
                                    "Render kẹt: 15 phút không có chunk hoàn tất. Kiểm tra FFmpeg hoặc tài nguyên máy."
                                ));
                            }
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
                                format!("Đang dựng video phân đoạn (sheet từ khung {} — {}/{} frames)", chunk_idx + 1, cur_rnd, total_scenes),
                            );
                        }
                        Ok(Err(e)) => return Err(e),
                        Err(e) => return Err(anyhow::anyhow!("Join chunk task lỗi: {:?}", e)),
                    }
                }

                Ok(rendered_chunks)
            })
        };

        // Giám sát 3 task đồng thời — task nào lỗi hoặc panic thì fail-fast ngay,
        // huỷ 2 task còn lại và báo UI, thay vì chờ tuần tự rồi mới biết (treo UI ở 63%).
        // ponytail: 3 task đều là JoinHandle<Result<..>>, không thêm dependency mới.
        let mut narration_task = narration_task;
        let mut tts_task = tts_task;
        let mut render_chunks_task = render_chunks_task;
        let mut narration_done = false;
        let mut narration_err: Option<anyhow::Error> = None;
        let mut tts_done = false;
        let mut chunks_indexed: Option<Vec<(usize, PathBuf)>> = None;
        loop {
            if narration_done && tts_done && chunks_indexed.is_some() {
                break;
            }
            tokio::select! {
                res = &mut narration_task, if !narration_done => {
                    match res.map_err(|e| anyhow::anyhow!("Task narration panic: {:?}", e))? {
                        Ok(()) => narration_done = true,
                        Err(e) => {
                            log::warn!("AI Narration gặp lỗi, chờ TTS và Render hoàn tất các frame/chunk hiện có: {}", e);
                            narration_done = true;
                            narration_err = Some(e);
                        }
                    }
                }
                res = &mut tts_task, if !tts_done => {
                    match res.map_err(|e| anyhow::anyhow!("Task TTS panic: {:?}", e))? {
                        Ok(()) => tts_done = true,
                        Err(e) => {
                            log::error!("{}", e);
                            cancel_flag.store(true, Ordering::SeqCst);
                            narration_task.abort();
                            render_chunks_task.abort();
                            dynamic_notify.notify_waiters();
                            self.fail_job(&job_id, "render.full", &e.to_string()).await;
                            return Err(e);
                        }
                    }
                }
                res = &mut render_chunks_task, if chunks_indexed.is_none() => {
                    match res.map_err(|e| anyhow::anyhow!("Task chunk render panic: {:?}", e))? {
                        Ok(c) => chunks_indexed = Some(c),
                        Err(e) => {
                            log::error!("{}", e);
                            cancel_flag.store(true, Ordering::SeqCst);
                            narration_task.abort();
                            tts_task.abort();
                            self.fail_job(&job_id, "render.full", &e.to_string()).await;
                            return Err(e);
                        }
                    }
                }
            }
        }
        let chunks_indexed = chunks_indexed.unwrap_or_default();

        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, "render.full").await;
            return Ok(job_id);
        }

        if let Some(e) = narration_err {
            log::error!("AI Narration thất bại: {}", e);
            self.fail_job(&job_id, "render.full", &e.to_string()).await;
            return Err(e);
        }

        // Sắp xếp đúng thứ tự chunk index
        anyhow::ensure!(
            render_done_counter.load(Ordering::SeqCst) == total_scenes,
            "Render chưa hoàn tất đủ {total_scenes} khung"
        );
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

        let ffmpeg_bin_cloned = ffmpeg_canonical.clone();
        let final_concat = final_mp4.clone();
        let engine_arc = self.render_engine.clone();
        let concat_cancel_flag = cancel_flag.clone();
        let concat_res = tokio::task::spawn_blocking(move || {
            engine_arc
                .concat_segments(&segments, &ffmpeg_bin_cloned, &final_concat, Some(concat_cancel_flag), None)
                .map_err(|e| format!("Lỗi ghép nối video (concat): {}", e))
        })
        .await
        .map_err(|e| anyhow::anyhow!("Task panic concat: {:?}", e))?;
        if let Err(err_msg) = concat_res {
            log::error!("{}", err_msg);
            self.fail_job(&job_id, "render.full", &err_msg).await;
            return Err(anyhow::anyhow!(err_msg));
        }

        // 4. HOÀN TẤT: concat stream-copy thẳng ra final, không encode lại, không BGM.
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
                "progress": 0.98,
                "message": "Đang hoàn tất video...",
                "progress_detail": {
                    "phase": "finalize",
                    "current": total_scenes,
                    "current_frame": total_scenes,
                    "total_frames": total_scenes,
                    "completed": total_scenes,
                }
            }),
        );

        // Dọn dẹp file trung gian sau khi thành công (blocking I/O -> spawn_blocking)
        {
            let output_dir_clone = output_dir.clone();
            let final_mp4_check = final_mp4.clone();
            let _ = tokio::task::spawn_blocking(move || {
                // CHỈ xóa concat_raw.mp4 KHI final_mp4 ĐÃ TỒN TẠI VÀ CÓ DUNG LƯỢNG HỢP LỆ (> 10KB)!
                let final_ok = if let Ok(meta) = std::fs::metadata(&final_mp4_check) {
                    meta.len() > 10240
                } else {
                    false
                };

                if let Ok(entries) = std::fs::read_dir(&output_dir_clone) {
                    for entry in entries.flatten() {
                        let name = entry.file_name().to_string_lossy().to_string();
                        let is_seg = (name.starts_with("seg_") && (name.ends_with(".mp4") || name.ends_with(".manifest")))
                            || (name.starts_with("chunk_") && name.ends_with(".partial.mp4"));
                        if final_ok && is_seg {
                            let _ = std::fs::remove_file(entry.path());
                        }
                    }
                }
                if final_ok {
                    let _ = std::fs::remove_file(output_dir_clone.join("concat_raw.mp4"));
                }
                let _ = std::fs::remove_file(output_dir_clone.join("with_bgm.mp4"));
                let _ = std::fs::remove_file(output_dir_clone.join("concat_list.txt"));
                let _ = std::fs::remove_file(final_mp4_check.with_extension("post_tmp.mp4"));
            })
            .await;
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
                job.result = Some(serde_json::json!({
                    "output_path": final_mp4.to_string_lossy(),
                    "absolute_path": final_mp4.to_string_lossy(),
                }));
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
        let ffmpeg_bin = crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(&settings.system.hardware.ffmpeg_bin);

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
            engine_arc.concat_segments(&paths, &ffmpeg_bin_cloned, &out_path, None, None)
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

#[cfg(test)]
mod narra_sheet_tests {
    use super::*;
    use crate::narration_v2::types::FrameResult;

    #[test]
    fn resume_respects_persisted_boundaries_and_keeps_approved_silent_frames() {
        let mut scenes = vec![Scene::default(); 14];
        for index in 0..14 {
            let bounds = if index < 12 { (0, 12) } else { (12, 14) };
            store_narra_frame(&mut scenes[index], &FrameResult {
                frame_index: index,
                narration_text: if index == 5 { String::new() } else { "Đã kể.".into() },
                ..Default::default()
            }, bounds).unwrap();
        }
        let saved = serde_json::to_vec(&scenes).unwrap();
        let mut scenes: Vec<Scene> = serde_json::from_slice(&saved).unwrap();
        assert!(narration_ready(&scenes[5]));
        assert_eq!(next_ready_sheet(&scenes, 0, 6), 12);
        assert_eq!(next_ready_sheet(&scenes, 12, 6), 14);
        scenes[5] = Scene::default();
        assert!(!narration_ready(&scenes[5]));
        assert_eq!(next_ready_sheet(&scenes, 0, 6), 5);
        assert_eq!(next_ready_sheet(&scenes, 5, 6), 5);
    }
}
