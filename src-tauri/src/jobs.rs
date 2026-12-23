use crate::events::EventHub;
use crate::frame_sync::FrameSync;
use crate::models::{Job, Project, RenderProfile, Scene};
use crate::render_engine::{ConcatCancelled, RenderEngine};
use crate::settings::{ProjectManager, SettingsManager};
use crate::story_db::StoryDb;
use crate::tts::TtsService;
use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use sha2::Digest;
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::sync::{Mutex, Notify, Semaphore};
use tokio::task::JoinSet;
use uuid::Uuid;

const NARRA_PROMPT_VERSION: &str = "opencode-bubbles-v1";
const PIPELINE_WATCHDOG_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(900);

fn narration_preview<'a>(
    events: &'a EventHub,
    job_id: &'a str,
    project: &'a Project,
) -> impl for<'event> Fn(crate::narration_v2::opencode::Preview<'event>) + Send + Sync + 'a {
    use crate::narration_v2::opencode::Preview;
    let ids: Vec<_> = project.chapters.iter()
        .flat_map(|chapter| chapter.scenes.iter().map(|scene| scene.id.as_str()))
        .collect();
    move |preview| match preview {
        Preview::Frame { index, text } => {
            if let Some(frame_id) = ids.get(index) {
                events.emit("narration.preview", serde_json::json!({
                    "job_id": job_id, "frame_id": frame_id, "text": text
                }));
            }
        }
        Preview::Reset(frames) => {
            let frame_ids: Vec<_> = frames.iter().filter_map(|frame| ids.get(frame.index)).collect();
            events.emit("narration.preview", serde_json::json!({
                "job_id": job_id, "frame_ids": frame_ids
            }));
        }
    }
}

fn render_publication_in_progress(job: &Job) -> bool {
    matches!(job.job_type.as_str(), "render.full" | "render.render-only")
        && job.progress_detail.as_ref().and_then(|detail| detail["phase"].as_str()) == Some("render_concat")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum RenderPipelineMode { Full, RenderOnly }

fn unix_now() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs()
}

async fn wait_until_cancelled(flag: Arc<AtomicBool>) {
    while !flag.load(Ordering::SeqCst) {
        tokio::time::sleep(std::time::Duration::from_millis(150)).await;
    }
}

fn project_image_base(manager: &ProjectManager) -> Option<PathBuf> {
    manager.get_current_path().and_then(|path| path.parent().map(PathBuf::from))
}

fn resolve_project_image(base: Option<&std::path::Path>, image_path: &str) -> PathBuf {
    let path = PathBuf::from(image_path);
    if path.is_absolute() { path } else { base.map(|root| root.join(&path)).unwrap_or(path) }
}

async fn resolve_render_only_audio(
    scene: &Scene,
    index: usize,
    project_base: Option<&std::path::Path>,
    output_dir: &std::path::Path,
    settings: &crate::models::GlobalSettings,
    tts: &TtsService,
) -> Option<(PathBuf, f32)> {
    let saved_audio = scene.audio_path.as_deref();
    let tts_audio = scene.pipeline_state.as_ref()
        .and_then(|state| state.tts.as_ref())
        .map(|state| state.audio_path.as_str());
    let safe_id: String = scene.id.chars()
        .map(|ch| if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' { ch } else { '_' })
        .collect();
    let cached_audio = output_dir.join(format!("tts_idx_{index:05}_{safe_id}.mp3"));
    let candidates = [saved_audio, tts_audio].into_iter().flatten()
        .filter(|path| !path.trim().is_empty())
        .map(|path| resolve_project_image(project_base, path))
        .chain(std::iter::once(cached_audio));
    let text = TtsService::preprocess_text_for_tts(&scene.narration_text);
    let hash = TtsService::calculate_hash(&text, settings);
    for path in candidates {
        if TtsService::is_cache_valid(&path, &path.with_extension("meta"), &hash) {
            if let Ok(duration) = tts.get_audio_duration(&settings.system.hardware.ffprobe_bin, &path).await {
                return Some((path, duration));
            }
        }
    }
    None
}

fn frame_indices_in_error(message: &str) -> Vec<usize> {
    let lower = message.to_lowercase();
    let Some(offset) = lower.find("khung ").map(|index| index + "khung ".len()) else { return Vec::new() };
    let first_digits: String = lower[offset..].chars().take_while(char::is_ascii_digit).collect();
    let Ok(first) = first_digits.parse::<usize>() else { return Vec::new() };
    let after_first = offset + first_digits.len();
    let rest = lower[after_first..].trim_start();
    if let Some(rest) = rest.strip_prefix('-') {
        let last_digits: String = rest.trim_start().chars().take_while(char::is_ascii_digit).collect();
        if let Ok(last) = last_digits.parse::<usize>() {
            if last >= first && last - first <= 24 { return (first..=last).map(|n| n - 1).collect(); }
        }
    }
    if first > 0 { vec![first - 1] } else { Vec::new() }
}

fn same_frame(scene: &Scene, expected: &Scene) -> bool {
    scene.id == expected.id && scene.image_path == expected.image_path
        && scene.narration_text == expected.narration_text && scene.audio_path == expected.audio_path
        && scene.duration_sec == expected.duration_sec
        && serde_json::to_value((&scene.pipeline_state, &scene.processing_error)).ok()
            == serde_json::to_value((&expected.pipeline_state, &expected.processing_error)).ok()
}

fn record_failure(scene: &mut Scene, expected: &Scene, stage: &str, message: &str) -> Option<String> {
    if !same_frame(scene, expected) {
        return None;
    }
    scene.processing_error = Some(crate::models::FrameProcessingError {
        stage: stage.to_string(), error: message.to_string(), failed_at: unix_now(),
    });
    Some(scene.id.clone())
}

fn persist_frame_failure(manager: &ProjectManager, project: &Project, index: usize, stage: &str, message: &str) -> Result<Option<String>> {
    let Some(expected) = project.chapters.iter().flat_map(|chapter| chapter.scenes.iter()).nth(index) else {
        return Ok(None);
    };
    let mut recorded = None;
    manager.commit_job_update(project, |current| {
        if let Some(scene) = current.chapters.iter_mut().flat_map(|chapter| chapter.scenes.iter_mut()).nth(index) {
            recorded = record_failure(scene, expected, stage, message);
        }
        Ok(())
    })?;
    Ok(recorded)
}

struct TtsArtifactPromotion {
    audio: PathBuf,
    meta: PathBuf,
    backup_audio: PathBuf,
    backup_meta: PathBuf,
    had_audio: bool,
    had_meta: bool,
    committed: bool,
}

impl TtsArtifactPromotion {
    fn commit(mut self) {
        self.committed = true;
        if self.had_audio { let _ = std::fs::remove_file(&self.backup_audio); }
        if self.had_meta { let _ = std::fs::remove_file(&self.backup_meta); }
    }
}

impl Drop for TtsArtifactPromotion {
    fn drop(&mut self) {
        if self.committed { return; }
        let _ = std::fs::remove_file(&self.audio);
        let _ = std::fs::remove_file(&self.meta);
        if self.had_audio { let _ = std::fs::rename(&self.backup_audio, &self.audio); }
        if self.had_meta { let _ = std::fs::rename(&self.backup_meta, &self.meta); }
    }
}

fn replace_tts_artifacts(temp_audio: &std::path::Path, temp_meta: &std::path::Path, audio: &std::path::Path, meta: &std::path::Path) -> Result<TtsArtifactPromotion> {
    anyhow::ensure!(temp_audio.is_file() && temp_meta.is_file(), "TTS tạm chưa sẵn sàng");
    let nonce = Uuid::new_v4().simple().to_string();
    let backup_audio = audio.with_file_name(format!(".tts-{nonce}.previous.mp3"));
    let backup_meta = meta.with_file_name(format!(".tts-{nonce}.previous.meta"));
    let had_audio = audio.exists();
    let had_meta = meta.exists();
    if had_audio { std::fs::rename(audio, &backup_audio)?; }
    if had_meta {
        if let Err(error) = std::fs::rename(meta, &backup_meta) {
            if had_audio { let _ = std::fs::rename(&backup_audio, audio); }
            return Err(error.into());
        }
    }
    let promoted = (|| -> Result<()> {
        std::fs::rename(temp_audio, audio)?;
        std::fs::rename(temp_meta, meta)?;
        Ok(())
    })();
    if let Err(error) = promoted {
        let _ = std::fs::remove_file(audio);
        let _ = std::fs::remove_file(meta);
        if had_audio { let _ = std::fs::rename(&backup_audio, audio); }
        if had_meta { let _ = std::fs::rename(&backup_meta, meta); }
        return Err(error);
    }
    Ok(TtsArtifactPromotion { audio: audio.to_path_buf(), meta: meta.to_path_buf(), backup_audio, backup_meta, had_audio, had_meta, committed: false })
}

pub(crate) fn narration_ready(scene: &Scene) -> bool {
    !scene.narration_text.trim().is_empty() || scene.pipeline_state.as_ref().is_some_and(|pipeline| {
        !pipeline.needs_review && pipeline.narration.as_ref().is_some_and(|state| {
            state.prompt_version == NARRA_PROMPT_VERSION && state.text.is_empty()
        })
    })
}

fn narration_image_hash(evidence: &serde_json::Value) -> Option<&str> {
    evidence.get("image_sha256")
        .and_then(serde_json::Value::as_str)
        .filter(|hash| !hash.trim().is_empty())
        .or_else(|| evidence.get("legacy_image_baseline")?.get("sha256")?.as_str()
            .filter(|hash| !hash.trim().is_empty()))
}

struct LegacyImageBaseline {
    expected: Scene,
    sha256: String,
}

fn preview_legacy_narration_baseline(
    scene: &Scene,
    base: Option<&std::path::Path>,
) -> Result<Option<LegacyImageBaseline>> {
    let Some(narration) = scene.pipeline_state.as_ref().and_then(|state| state.narration.as_ref()) else {
        return Ok(None);
    };
    if narration.text != scene.narration_text || narration_image_hash(&narration.evidence).is_some() {
        return Ok(None);
    }
    if !narration.evidence.is_object() && !narration.evidence.is_null() {
        return Ok(None);
    }
    let path = resolve_project_image(base, &scene.image_path);
    let bytes = std::fs::read(&path).map_err(|error| {
        anyhow::anyhow!("Không thể đọc ảnh để ghi mốc legacy cho scene {} tại {}: {}", scene.id, path.display(), error)
    })?;
    Ok(Some(LegacyImageBaseline {
        expected: scene.clone(),
        sha256: format!("{:x}", sha2::Sha256::digest(bytes)),
    }))
}

fn commit_legacy_narration_baseline(scene: &mut Scene, baseline: &LegacyImageBaseline) -> Result<()> {
    if !same_frame(scene, &baseline.expected) {
        anyhow::bail!("Scene {} đã thay đổi sau khi quan sát mốc ảnh legacy", baseline.expected.id);
    }
    let narration = scene.pipeline_state.as_mut().and_then(|state| state.narration.as_mut())
        .ok_or_else(|| anyhow::anyhow!("Scene {} không còn lời kể để ghi mốc ảnh legacy", baseline.expected.id))?;
    narration.evidence["legacy_image_baseline"] = serde_json::json!({
        "sha256": baseline.sha256,
        "policy": "first_observed_image_historical_provenance_unknown"
    });
    Ok(())
}

#[cfg(test)]
fn baseline_legacy_narration(scene: &mut Scene, base: Option<&std::path::Path>) -> Result<bool> {
    let Some(baseline) = preview_legacy_narration_baseline(scene, base)? else { return Ok(false) };
    commit_legacy_narration_baseline(scene, &baseline)?;
    Ok(true)
}

fn migrate_legacy_narration_baselines(
    manager: &ProjectManager,
    project: &mut Project,
    image_base: Option<&std::path::Path>,
) -> Result<()> {
    let mut baselines = Vec::new();
    for (chapter_index, chapter) in project.chapters.iter().enumerate() {
        for (scene_index, scene) in chapter.scenes.iter().enumerate() {
            if let Some(baseline) = preview_legacy_narration_baseline(scene, image_base)? {
                baselines.push((chapter_index, scene_index, baseline));
            }
        }
    }
    if !baselines.is_empty() {
        let expected_project = project.clone();
        manager.commit_job_update(&expected_project, |current| {
            for (chapter_index, scene_index, baseline) in &baselines {
                let scene = current.chapters.get_mut(*chapter_index)
                    .and_then(|chapter| chapter.scenes.get_mut(*scene_index))
                    .ok_or_else(|| anyhow::anyhow!("Scene {} không còn tại vị trí preview", baseline.expected.id))?;
                commit_legacy_narration_baseline(scene, baseline)?;
            }
            *project = current.clone();
            Ok(())
        })?;
        log::warn!("Đã ghi mốc ảnh hiện tại cho dự án legacy, chưa xác minh ảnh lúc tạo lời kể.");
    }
    Ok(())
}

fn ensure_narration_matches_image(scene: &Scene, base: Option<&std::path::Path>) -> Result<()> {
    anyhow::ensure!(
        narration_matches_image(scene, base),
        "Ảnh nguồn đã thay đổi sau khi xác nhận lời dẫn của khung {}",
        scene.id,
    );
    Ok(())
}

/// Compare generated narration with the current source image when provenance exists.
fn narration_matches_image(scene: &Scene, base: Option<&std::path::Path>) -> bool {
    let Some(narration) = scene.pipeline_state.as_ref().and_then(|state| state.narration.as_ref()) else {
        return true;
    };
    // Text differing from the generated snapshot is a manual edit; never replace it on resume.
    if narration.text != scene.narration_text { return true; }
    let Some(saved_hash) = narration_image_hash(&narration.evidence) else {
        return true;
    };
    std::fs::read(resolve_project_image(base, &scene.image_path)).ok().map(|bytes| {
        format!("{:x}", sha2::Sha256::digest(bytes)).eq_ignore_ascii_case(saved_hash)
    }).unwrap_or(false)
}

fn narration_image_provenance_known(scene: &Scene) -> bool {
    let Some(narration) = scene.pipeline_state.as_ref().and_then(|state| state.narration.as_ref()) else { return true };
    if narration.text != scene.narration_text { return true; } // manual edit
    narration.evidence.get("image_sha256").and_then(serde_json::Value::as_str).is_some_and(|hash| !hash.trim().is_empty())
}

fn ensure_pending_prefix_images_current<'a>(
    scenes: impl Iterator<Item = &'a Scene>,
    base: Option<&std::path::Path>,
    pending_start: Option<usize>,
) -> Result<()> {
    for (index, scene) in scenes.take(pending_start.unwrap_or(0)).enumerate() {
        anyhow::ensure!(
            narration_matches_image(scene, base),
            "Ảnh nguồn của khung F{} đã thay đổi hoặc không đọc được. Hãy chọn Chạy mới từ lời kể.",
            index + 1
        );
    }
    Ok(())
}

fn narration_is_current(scene: &Scene) -> bool {
    narration_ready(scene)
}

fn sheet_bounds(scene: &Scene) -> Option<(usize, usize)> {
    let evidence = &scene.pipeline_state.as_ref()?.narration.as_ref()?.evidence;
    let values = evidence.get("opencode_sheet")?.as_array()?;
    let [start, end] = values.as_slice() else { return None };
    Some((usize::try_from(start.as_u64()?).ok()?, usize::try_from(end.as_u64()?).ok()?))
}

type NarrationImageInputs = BTreeMap<usize, (PathBuf, String)>;

fn capture_narration_images(
    frames: &[crate::narration_v2::types::FrameRef],
) -> Result<NarrationImageInputs> {
    frames.iter().map(|frame| {
        let path = PathBuf::from(&frame.image_path);
        let hash = read_narration_image_hash(&path, frame.index)?;
        Ok((frame.index, (path, hash)))
    }).collect()
}

fn read_narration_image_hash(path: &std::path::Path, index: usize) -> Result<String> {
    let bytes = std::fs::read(path).map_err(|error| anyhow::anyhow!(
        "Không thể đọc ảnh khung {} tại {}: {}", index + 1, path.display(), error
    ))?;
    Ok(format!("{:x}", sha2::Sha256::digest(bytes)))
}

fn verify_narration_image(inputs: &NarrationImageInputs, index: usize) -> Result<&str> {
    let (path, expected_hash) = inputs.get(&index)
        .ok_or_else(|| anyhow::anyhow!("Thiếu ảnh nguồn khung {}", index + 1))?;
    anyhow::ensure!(
        read_narration_image_hash(path, index)? == *expected_hash,
        "Ảnh nguồn khung {} đã thay đổi trong lúc tạo lời dẫn",
        index + 1,
    );
    Ok(expected_hash)
}

fn store_narra_frame(
    scene: &mut Scene,
    result: &crate::narration_v2::types::FrameResult,
    bounds: (usize, usize),
    image_hash: Option<&str>,
) -> Result<()> {
    let mut evidence = serde_json::to_value(result)?;
    evidence["opencode_sheet"] = serde_json::json!([bounds.0, bounds.1]);
    if let Some(hash) = image_hash {
        evidence["image_sha256"] = serde_json::json!(hash);
    }
    scene.narration_text = result.narration_text.clone();
    scene.audio_path = None;
    scene.processing_error = None;
    let pipeline = scene.pipeline_state.get_or_insert_with(Default::default);
    pipeline.tts = None;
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

fn next_ready_sheet(scenes: &[Scene], start: usize, sheet_size: usize) -> usize {
    if let Some((first, end)) = sheet_bounds(&scenes[start])
        .filter(|(first, end)| *first == start && *end > start && *end <= scenes.len())
    {
        let count = scenes[first..end].iter().take_while(|scene| {
            sheet_bounds(scene) == Some((first, end)) && narration_is_current(scene)
        }).count();
        // A user may have edited or cleared one frame in an old sheet. Preserve the ready
        // prefix and let the Narra producer commit a new sheet for the missing range.
        return first + count;
    }

    let end = (start + sheet_size).min(scenes.len());
    start + scenes[start..end].iter().enumerate().take_while(|(offset, scene)| {
        narration_is_current(scene) && (*offset == 0 || sheet_bounds(scene).is_none())
    }).count()
}

fn narration_frames(
    scenes: &[Scene],
    image_base: Option<&std::path::Path>,
    start: usize,
    fill_missing: bool,
) -> Vec<crate::narration_v2::types::FrameRef> {
    scenes.iter().enumerate().skip(start).filter_map(|(index, scene)| {
        if fill_missing && narration_is_current(scene) {
            return None;
        }
        Some(crate::narration_v2::types::FrameRef {
            index,
            image_path: resolve_project_image(image_base, &scene.image_path).to_string_lossy().into_owned(),
        })
    }).collect()
}

fn withhold_pending_narration(scenes: &mut [Scene], start: usize) {
    for scene in scenes.iter_mut().skip(start) {
        scene.narration_text.clear();
        if let Some(state) = &mut scene.pipeline_state {
            state.narration = None;
            state.tts = None;
        }
        scene.audio_path = None;
    }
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
        settings_manager: Arc<SettingsManager>,
        project_manager: Arc<ProjectManager>,
        event_hub: Arc<EventHub>,
    ) -> Self {
        Self {
            render_engine,
            tts_service,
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

    pub fn get_project_manager(&self) -> Arc<ProjectManager> {
        self.project_manager.clone()
    }

    pub async fn get_job(&self, job_id: &str) -> Option<Job> {
        let jobs = self.active_jobs.lock().await;
        jobs.iter().find(|j| j.id == job_id).cloned()
    }

    async fn begin_render_publication(
        &self,
        job_id: &str,
        cancel: &AtomicBool,
        detail: &serde_json::Value,
    ) -> bool {
        let mut jobs = self.active_jobs.lock().await;
        if let Some(job) = jobs.iter_mut().find(|job| job.id == job_id && job.status == "running") {
            if !cancel.load(Ordering::SeqCst) {
                // Serialize the transition with cancel_job's decision to report terminal status.
                job.progress_detail = Some(detail.clone());
                return true;
            }
        }
        false
    }

    pub async fn cancel_job(&self, job_id: &str) -> bool {
        let (found, should_cancel) = {
            let mut jobs = self.active_jobs.lock().await;
            if let Some(job) = jobs.iter_mut().find(|j| j.id == job_id) {
                let running = job.status == "running";
                if running && !render_publication_in_progress(job) {
                    job.status = "cancelled".to_string();
                    job.message = "Đã hủy tác vụ".to_string();
                }
                (true, running)
            } else {
                (false, false)
            }
        };
        if !should_cancel {
            return found;
        }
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
                if job.status == "running" && !render_publication_in_progress(job) {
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
        mut project: Project,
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
        use crate::narration_v2::opencode::{pending_resume_index, RunMode};

        let requested_start = opts.start_frame_index.unwrap_or(0);
        let fills_missing = !opts.force && opts.continue_review;
        let pending_start = if fills_missing {
            match pending_resume_index(&project, self.story_db.as_deref()) {
                Ok(index) => index,
                Err(error) => {
                    self.fail_job(&job_id, "pipeline.run-batch", &error.to_string()).await;
                    return Err(error);
                }
            }
        } else {
            None
        };
        if pending_start.is_none() && (fills_missing || requested_start != 0) {
            if let Err(error) = self.ensure_narration_context_current(&project) {
                self.fail_job(&job_id, "pipeline.run-batch", &error.to_string()).await;
                return Err(error);
            }
        }

        let image_base = project_image_base(&self.project_manager);
        if let Err(error) = ensure_pending_prefix_images_current(
            project.chapters.iter().flat_map(|chapter| chapter.scenes.iter()),
            image_base.as_deref(),
            pending_start,
        ) {
            self.fail_job(&job_id, "pipeline.run-batch", &error.to_string()).await;
            return Err(error);
        }
        if let Err(error) = migrate_legacy_narration_baselines(
            &self.project_manager,
            &mut project,
            image_base.as_deref(),
        ) {
            self.fail_job(&job_id, "pipeline.run-batch", &error.to_string()).await;
            return Err(error);
        }
        for scene in project.chapters.iter_mut().flat_map(|chapter| chapter.scenes.iter_mut()) {
            if !narration_matches_image(scene, image_base.as_deref()) {
                scene.narration_text.clear();
                scene.audio_path = None;
                scene.processing_error = None;
                if let Some(state) = &mut scene.pipeline_state {
                    state.narration = None;
                    state.tts = None;
                    state.verified_bubbles = None;
                    state.needs_review = false;
                }
            }
        }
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

        let start_idx = pending_start.unwrap_or(requested_start);
        let run_mode = if !fills_missing && requested_start == 0 {
            RunMode::StartFromChapterHead
        } else {
            RunMode::Resume
        };
        let jid = job_id.clone();
        let event_hub = self.event_hub.clone();

        let job_project = project.clone();
        let mut combined_chapter = crate::models::Chapter { id: "job".into(), chapter_number: 1, title: String::new(), scenes: project.chapters.iter().flat_map(|c| c.scenes.clone()).collect() };
        if !project.chapters.is_empty() {
            let chapter = &mut combined_chapter;
            let total_frames = chapter.scenes.len();
            let frame_refs = narration_frames(
                &chapter.scenes, image_base.as_deref(), start_idx,
                fills_missing && pending_start.is_none(),
            );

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
                let narration_images = match capture_narration_images(&frame_refs) {
                    Ok(images) => images,
                    Err(error) => {
                        self.fail_job(&job_id, "pipeline.run-batch", &error.to_string()).await;
                        return Err(error);
                    }
                };

                let on_batch_cb = {
                    let jid_clone = jid_clone.clone();
                    let event_hub_clone = event_hub_clone.clone();
                    let project_manager_clone = project_manager_clone.clone();
                    let cancel_commit = cancel_flag.clone();


                    move |batch_results: &[crate::narration_v2::types::FrameResult], tts_ready: bool| {
                            anyhow::ensure!(tts_ready && !batch_results.is_empty(), "QC chưa hoàn tất");
                            let bounds = (batch_results[0].frame_index, batch_results[batch_results.len() - 1].frame_index + 1);

                        // 1. Cập nhật state trong ProjectManager realtime
                        project_manager_clone.commit_job_update(&expected_project, |cur_proj| {
                            anyhow::ensure!(!cancel_commit.load(Ordering::SeqCst), "Đã hủy");
                            let mut flat: Vec<_> = cur_proj.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
                            for res in batch_results {
                                let sc = flat.get_mut(res.frame_index).ok_or_else(|| anyhow::anyhow!("Frame index không hợp lệ"))?;
                                let hash = verify_narration_image(&narration_images, res.frame_index)?;
                                store_narra_frame(sc, res, bounds, Some(hash))?;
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
                let preview_job_id = job_id.clone();
                let preview = narration_preview(&self.event_hub, &preview_job_id, &job_project);

                if let Err(err) = crate::narration_v2::opencode::run(
                    &self.project_manager, &job_project, &frame_refs, run_mode, self.story_db.as_deref(),
                    Some(&cancel_fn), &on_batch_cb, None, Some(&preview), &config_resolver,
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
                    let failed_indices = err.downcast_ref::<crate::narration_v2::types::NarrationRunStopped>()
                        .and_then(|stopped| usize::try_from(stopped.frame_index).ok().map(|index| vec![index]))
                        .unwrap_or_else(|| frame_indices_in_error(&err_msg));
                    for index in failed_indices {
                        if let Some(scene_id) = persist_frame_failure(&self.project_manager, &job_project, index, "narration", &err_msg)? {
                            self.event_hub.emit("pipeline.frame.updated", serde_json::json!({"job_id":job_id,"job_type":"pipeline.run-batch",
                                "frame_result":{"frame_index":index,"scene_id":scene_id,"status":"failed","error":err_msg,
                                    "processing_error":{"stage":"narration","error":err_msg}}}));
                        }
                    }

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
        self.run_streaming_pipeline_mode(job_id_override, project, output_dir, final_mp4, profile,
            force_text, force_tts, start_frame_index, RenderPipelineMode::Full).await
    }

    async fn run_streaming_pipeline_mode(
        &self,
        job_id_override: Option<String>,
        mut project: Project,
        output_dir: PathBuf,
        final_mp4: PathBuf,
        profile: RenderProfile,
        force_text: bool,
        force_tts: bool,
        start_frame_index: Option<usize>,
        mode: RenderPipelineMode,
    ) -> Result<String> {
        let job_type = match mode { RenderPipelineMode::Full => "render.full", RenderPipelineMode::RenderOnly => "render.render-only" };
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
                job_type.to_string(),
                "Chuẩn bị pipeline render video...".to_string(),
            ))
            .await;
        }

        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id.clone(),
                "type": job_type,
                "status": "running",
                "progress": 0.0,
                "message": "Bắt đầu pipeline render video...",
            }),
        );
        let cancel_flag = self.get_or_create_cancel_flag(&job_id).await;
        let _project_job_guard = match self.project_manager.try_job_lock(&project.project_id) {
            Ok(guard) => guard,
            Err(error) => { self.fail_job(&job_id,job_type,&error.to_string()).await; return Err(error); }
        };
        use crate::narration_v2::opencode::{pending_resume_index, RunMode};

        let requested_start = start_frame_index.unwrap_or(0);
        let pending_start = if mode == RenderPipelineMode::Full && !force_text {
            match pending_resume_index(&project, self.story_db.as_deref()) {
                Ok(index) => index,
                Err(error) => {
                    self.fail_job(&job_id, job_type, &error.to_string()).await;
                    return Err(error);
                }
            }
        } else {
            None
        };
        let effective_start = pending_start.unwrap_or(requested_start);
        let rewrite_tail = force_text || pending_start.is_some();
        let run_mode = if force_text && requested_start == 0 {
            RunMode::StartFromChapterHead
        } else {
            RunMode::Resume
        };
        if mode == RenderPipelineMode::Full && pending_start.is_none() && (!force_text || requested_start != 0) {
            if let Err(error) = self.ensure_narration_context_current(&project) {
                self.fail_job(&job_id, job_type, &error.to_string()).await;
                return Err(error);
            }
        }

        if mode == RenderPipelineMode::RenderOnly {
            if let Err(error) = self.preflight_render_only(&project, &output_dir, &settings).await {
                self.fail_job(&job_id, job_type, &error.to_string()).await;
                return Err(error);
            }
        }

        if !output_dir.exists() {
            std::fs::create_dir_all(&output_dir)?;
        }

        // CHẠY MỚI (force_tts): dọn artifacts cũ để không lẫn dữ liệu mới.
        let project_root = final_mp4
            .parent()
            .unwrap_or(&output_dir)
            .to_path_buf();
        let image_base = project_image_base(&self.project_manager);
        if let Err(error) = ensure_pending_prefix_images_current(
            project.chapters.iter().flat_map(|chapter| chapter.scenes.iter()),
            image_base.as_deref(),
            pending_start,
        ) {
            self.fail_job(&job_id, job_type, &error.to_string()).await;
            return Err(error);
        }
        if mode == RenderPipelineMode::Full {
            if let Err(error) = migrate_legacy_narration_baselines(
                &self.project_manager,
                &mut project,
                image_base.as_deref(),
            ) {
                self.fail_job(&job_id, job_type, &error.to_string()).await;
                return Err(error);
            }
        }


        // Thu thập tất cả scenes
        let mut raw_scenes = Vec::new();
        for ch in &project.chapters {
            for sc in &ch.scenes {
                let mut scene = sc.clone();
                if mode == RenderPipelineMode::Full && !narration_matches_image(&scene, image_base.as_deref()) {
                    scene.narration_text.clear();
                    scene.audio_path = None;
                    scene.processing_error = None;
                    if let Some(state) = &mut scene.pipeline_state {
                        state.narration = None;
                        state.tts = None;
                        state.verified_bubbles = None;
                        state.needs_review = false;
                    }
                }
                raw_scenes.push(scene);
            }
        }
        let total_scenes = raw_scenes.len();
        if total_scenes == 0 {
            let msg = "Dự án không có cảnh nào để render".to_string();
            self.fail_job(&job_id, job_type, &msg).await;
            return Err(anyhow::anyhow!(msg));
        }

        // Fixed chunk boundaries let resume reuse the same completed frame groups.
        let narration_sheet_size = crate::narration_v2::opencode::sheet_size(&settings.ai);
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
        let first_forced_frame = effective_start;

        // Counters tiến trình gối đầu
        let text_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let tts_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let render_done_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        // Unlike Notify, this survives a heartbeat emitted before the renderer waits.
        let narra_activity_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));

        // Xác định số frame đã có text sẵn
        let initial_text_ready = raw_scenes.iter().enumerate().filter(|(index, scene)| {
            (!rewrite_tail || *index < effective_start) && narration_is_current(scene)
        }).count();
        text_done_counter.store(initial_text_ready, Ordering::SeqCst);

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
                        "type": job_type,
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
        let narration_task = {
            let image_base = image_base.clone();
            let cancel_flag = cancel_flag.clone();
            let dynamic_notify_for_narration = dynamic_notify.clone();
            let jid = job_id.clone();
            let event_hub = self.event_hub.clone();
            let project_manager = self.project_manager.clone();
            let story_db = self.story_db.clone();
            let expected_project = project.clone();
            let opencode_project = expected_project.clone();
            let settings_manager = self.settings_manager.clone();
            let text_ctr = text_done_counter.clone();
            let narra_activity = narra_activity_counter.clone();
            let emit_progress = emit_pipeline_progress.clone();
            let scenes = raw_scenes.clone();
            let start_idx = effective_start;
            let final_scenes_for_narration = final_scenes_for_narration.clone();

            tokio::spawn(async move {
                let frame_refs = narration_frames(
                    &scenes, image_base.as_deref(), start_idx, !rewrite_tail,
                );
                if mode == RenderPipelineMode::RenderOnly && scenes.iter().any(|scene| !narration_matches_image(scene, image_base.as_deref())) {
                    return Err(anyhow::anyhow!("Chỉ dựng video bị dừng: ảnh nguồn đã đổi sau bước kiểm tra lời dẫn"));
                }
                if mode == RenderPipelineMode::RenderOnly && !frame_refs.is_empty() {
                    return Err(anyhow::anyhow!("Chỉ dựng video bị dừng: lời dẫn đã thay đổi sau bước kiểm tra"));
                }


                let streamed_up_to = Arc::new(std::sync::Mutex::new(0usize));
                let mut scenes_init = scenes.clone();
                if rewrite_tail {
                    // Keep the saved project intact while withholding stale text from TTS.
                    withhold_pending_narration(&mut scenes_init, start_idx);
                } else if force_tts {
                    // Chạy mới từ TTS: giữ text nhưng xoá audio_path để bắt buộc tạo lại toàn bộ âm thanh
                    for (idx, sc) in scenes_init.iter_mut().enumerate() {
                        if idx >= start_idx {
                            sc.audio_path = None;
                        }
                    }
                }
                let scenes_shared = Arc::new(std::sync::Mutex::new(scenes_init.clone()));

                let flush_stream_scenes = move |streamed_up_to: &std::sync::Mutex<usize>,
                                           scenes_lock: &std::sync::Mutex<Vec<Scene>>,
                                           tx: &tokio::sync::mpsc::Sender<Vec<(usize, Scene)>>| {
                    if let (Ok(mut up_to), Ok(scenes)) = (streamed_up_to.lock(), scenes_lock.lock()) {
                        while *up_to < scenes.len() {
                            let start = *up_to;
                            let end = next_ready_sheet(&scenes, start, narration_sheet_size);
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

                // Chờ OpenCode rà xong cả lượt trước khi gửi bất kỳ frame nào sang TTS.
                let cancel_fn = {
                    let f = cancel_flag.clone();
                    move || f.load(Ordering::SeqCst)
                };

                let narration_images = capture_narration_images(&frame_refs)?;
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
                    let cancel_commit = cancel_flag.clone();

                    move |batch_results: &[crate::narration_v2::types::FrameResult], tts_ready: bool| {
                            anyhow::ensure!(tts_ready && !batch_results.is_empty(), "QC chưa hoàn tất");
                            let bounds = (batch_results[0].frame_index, batch_results[batch_results.len() - 1].frame_index + 1);

                        project_manager_clone.commit_job_update(&expected_project, |cur_proj| {
                            anyhow::ensure!(!cancel_commit.load(Ordering::SeqCst), "Đã hủy");
                            let mut flat: Vec<_> = cur_proj.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
                            for res in batch_results {
                                let sc = flat.get_mut(res.frame_index).ok_or_else(|| anyhow::anyhow!("Frame index không hợp lệ"))?;
                                let hash = verify_narration_image(&narration_images, res.frame_index)?;
                                store_narra_frame(sc, res, bounds, Some(hash))?;
                            }
                            Ok(())
                        })?;

                        for shared in [&scenes_shared_clone, &final_scenes_shared_clone] {
                            let mut scenes = shared.lock().map_err(|_| anyhow::anyhow!("Không thể cập nhật sheet Narra"))?;
                            for res in batch_results {
                                let (_, hash) = &narration_images[&res.frame_index];
                                store_narra_frame(&mut scenes[res.frame_index], res, bounds, Some(hash))?;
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
                                    "job_type": job_type,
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

                        // OpenCode chỉ trả batch sau lượt rà cuối; giờ có thể chuyển lời chốt sang TTS.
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
                let preview = narration_preview(&event_hub, &jid, &opencode_project);

                let run_res = crate::narration_v2::opencode::run(
                    &project_manager, &opencode_project, &frame_refs, run_mode, story_db.as_deref(),
                    Some(&cancel_fn), &on_batch_cb, Some(&on_step_cb), Some(&preview), &config_resolver,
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
            let image_base = image_base.clone();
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
                                        anyhow::ensure!(!cancel_flag.load(Ordering::SeqCst), "Đã hủy");
                                        let mut flat: Vec<_> = cur_proj.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
                                        for (idx, sc) in &batch_scenes {
                                            let target = flat.get_mut(*idx).ok_or_else(|| anyhow::anyhow!("Frame TTS không hợp lệ"))?;
                                    anyhow::ensure!(target.id == sc.id && target.narration_text == sc.narration_text && target.image_path == sc.image_path, "Frame đã thay đổi khi tạo TTS");
                                            ensure_narration_matches_image(sc, image_base.as_deref())?;
                                            ensure_narration_matches_image(target, image_base.as_deref())?;
                                            target.audio_path = sc.audio_path.clone(); target.duration_sec = sc.duration_sec;
                                            target.processing_error = None;
                                            if let Some(path) = &sc.audio_path {
                                                let state = target.pipeline_state.get_or_insert_with(Default::default);
                                                state.tts = Some(crate::models::TtsState {
                                                    audio_path: path.clone(),
                                                    duration_sec: sc.duration_sec,
                                                    hash: crate::tts::TtsService::calculate_hash(&crate::tts::TtsService::preprocess_text_for_tts(&sc.narration_text), &settings),
                                                });
                                            }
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
                                        ensure_narration_matches_image(&item_scene, image_base.as_deref())?;
                                        let cleaned_text = crate::tts::TtsService::preprocess_text_for_tts(&item_scene.narration_text);
                                        let expected_hash = crate::tts::TtsService::calculate_hash(&cleaned_text, &settings);
                                        let force_frame = (force_tts || rewrite_tail) && item_idx >= first_forced_frame;
                                        let existing_audio = if mode == RenderPipelineMode::RenderOnly {
                                            if item_scene.narration_text.trim().is_empty() {
                                                None
                                            } else {
                                                resolve_render_only_audio(
                                                    &item_scene, item_idx, image_base.as_deref(),
                                                    &out_dir, &settings, &tts_service,
                                                ).await
                                            }
                                        } else if !force_frame {
                                            let saved = item_scene.audio_path.as_deref()
                                                .or_else(|| item_scene.pipeline_state.as_ref().and_then(|state| state.tts.as_ref()).map(|tts| tts.audio_path.as_str()));
                                            if let Some(path) = saved.map(|path| resolve_project_image(Some(&project_root_tts), path))
                                                .filter(|path| TtsService::is_cache_valid(path, &path.with_extension("meta"), &expected_hash))
                                            {
                                                tts_service.get_audio_duration(&settings.system.hardware.ffprobe_bin, &path)
                                                    .await.ok().map(|duration| (path, duration))
                                            } else {
                                                None
                                            }
                                        } else {
                                            None
                                        };

                                        if let Some((path, duration)) = existing_audio {
                                            let mut sc = item_scene;
                                            sc.audio_path = Some(path.to_string_lossy().into_owned());
                                            sc.duration_sec = duration;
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
                                            anyhow::ensure!(mode != RenderPipelineMode::RenderOnly,
                                                "Chỉ dựng video bị dừng: thiếu audio TTS cho khung {} ({})", item_idx + 1, item_scene.id);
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
                                                let audio_file = out_dir.join(format!("tts_{}.mp3", uuid::Uuid::new_v4()));
                                                to_synthesize.push((item_idx, item_scene, audio_file));
                                            }
                                        }
                                    }

                                    flush_pending(&mut pending, &mut sheet_ranges, &dynamic_queue, &dynamic_notify).await;

                                    if !to_synthesize.is_empty() {
                                        let permit = semaphore.clone().acquire_owned().await.unwrap();
                                        let tts_service_clone = tts_service.clone();
                                        let settings_clone = settings.clone();
                                        let image_base = image_base.clone();
                                        join_set.spawn(async move {
                                            let _permit = permit;
                                            for (_, scene, _) in &to_synthesize {
                                                ensure_narration_matches_image(scene, image_base.as_deref())?;
                                            }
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
                                                    ensure_narration_matches_image(&sc, image_base.as_deref())?;
                                                    tts_service_clone.synthesize(&sc.narration_text, &audio_file, &settings_clone, true).await
                                                        .map_err(|e| anyhow::anyhow!("TTS khung {} thất bại: {}", idx + 1, e))?;
                                                    duration = tts_service_clone.get_audio_duration(ffprobe, &audio_file).await;
                                                }
                                                sc.duration_sec = duration.map_err(|e| anyhow::anyhow!(
                                                    "TTS khung {} không có audio hợp lệ: {}. Dừng để tiếp tục lại, tránh video mất tiếng.", idx + 1, e))?;
                                                anyhow::ensure!(sc.duration_sec.is_finite() && sc.duration_sec > 0.0, "TTS không hợp lệ");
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
            let image_base = image_base.clone();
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
                let mut join_set: JoinSet<Result<(usize, PathBuf, usize), anyhow::Error>> = JoinSet::new();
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

                    if let Some((chunk_idx, mut scenes_with_audio)) = ready_sheet {
                        for scene in &mut scenes_with_audio {
                            scene.image_path = resolve_project_image(image_base.as_deref(), &scene.image_path)
                                .to_string_lossy()
                                .into_owned();
                            ensure_narration_matches_image(scene, image_base.as_deref())?;
                        }
                        let chunk_mp4 = out_dir.join(format!("chunk_{:05}.mp4", chunk_idx));
                        let manifest_path = out_dir.join(format!("chunk_{:05}.manifest", chunk_idx));

                        let cache_hash = FrameSync::render_chunk_hash(&scenes_with_audio, &render_settings_hash).ok();
                        let chunk_len = scenes_with_audio.len();

                        if (!(force_tts || rewrite_tail) || chunk_idx + chunk_len <= first_forced_frame) && cache_hash.as_deref().is_some_and(|hash| FrameSync::is_chunk_valid(&chunk_mp4, hash, &manifest_path)) {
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
                        let render_settings_hash = render_settings_hash.clone();
                        let root_cloned = root.clone();
                        let scs = scenes_with_audio;
                        let image_base = image_base.clone();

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
                                for scene in &scs {
                                    ensure_narration_matches_image(scene, image_base.as_deref())?;
                                }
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
                                for scene in &scs {
                                    ensure_narration_matches_image(scene, image_base.as_deref())?;
                                }
                                // Publish a reusable cache entry only if the resolved inputs
                                // still match the fingerprint taken before rendering.
                                Ok(cache_hash.filter(|expected| {
                                    FrameSync::render_chunk_hash(&scs, &render_settings_hash)
                                        .is_ok_and(|actual| actual == *expected)
                                }))
                            })
                            .await;
                            let spawned_pid = chunk_pid.load(Ordering::SeqCst);
                            if spawned_pid > 0 {
                                p_reg_task.unregister(&j_id, spawned_pid);
                            }
                            let verified_hash = block_res
                                .map_err(|e| anyhow::anyhow!("Task panic chunk {}: {:?}", chunk_idx, e))??;
                            if chunk_mp4_for_ret.is_file() {
                                std::fs::remove_file(&chunk_mp4_for_ret)?;
                            }
                            std::fs::rename(&chunk_mp4_partial, &chunk_mp4_for_ret)?;
                            if let Some(hash) = verified_hash {
                                if let Err(error) = FrameSync::save_chunk_manifest(&chunk_mp4_for_ret, &manifest_clone, &hash) {
                                    log::warn!("Không lưu được thông tin cache cho đoạn {}: {}", chunk_idx, error);
                                }
                            }
                            Ok((chunk_idx, chunk_mp4_for_ret, chunk_len))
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
                                Some(Ok(Ok((chunk_idx, chunk_mp4, chunk_len)))) => {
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
                        Ok(Ok((chunk_idx, chunk_mp4, chunk_len))) => {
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
                            let message = e.to_string();
                            for index in frame_indices_in_error(&message) {
                                if let Some(scene_id) = persist_frame_failure(&self.project_manager, &project, index, "tts", &message)? {
                                    self.event_hub.emit("pipeline.frame.updated", serde_json::json!({"job_id":job_id,"job_type":job_type,
                                        "frame_result":{"frame_index":index,"scene_id":scene_id,"status":"failed","error":message,
                                            "processing_error":{"stage":"tts","error":message}}}));
                                }
                            }
                            cancel_flag.store(true, Ordering::SeqCst);
                            narration_task.abort();
                            render_chunks_task.abort();
                            dynamic_notify.notify_waiters();
                            self.fail_job(&job_id, job_type, &e.to_string()).await;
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
                            self.fail_job(&job_id, job_type, &e.to_string()).await;
                            return Err(e);
                        }
                    }
                }
            }
        }
        let chunks_indexed = chunks_indexed.unwrap_or_default();

        if cancel_flag.load(Ordering::SeqCst) {
            self.mark_job_cancelled(&job_id, job_type).await;
            return Ok(job_id);
        }

        if let Some(e) = narration_err {
            log::error!("AI Narration thất bại: {}", e);
            let message = e.to_string();
            let failed_indices = e.downcast_ref::<crate::narration_v2::types::NarrationRunStopped>()
                .and_then(|stopped| usize::try_from(stopped.frame_index).ok().map(|index| vec![index]))
                .unwrap_or_else(|| frame_indices_in_error(&message));
            for index in failed_indices {
                if let Some(scene_id) = persist_frame_failure(&self.project_manager, &project, index, "narration", &message)? {
                    self.event_hub.emit("pipeline.frame.updated", serde_json::json!({"job_id":job_id,"job_type":job_type,
                        "frame_result":{"frame_index":index,"scene_id":scene_id,"status":"failed","error":message,
                            "processing_error":{"stage":"narration","error":message}}}));
                }
            }
            self.fail_job(&job_id, job_type, &e.to_string()).await;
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
        let concat_detail = serde_json::json!({
            "phase": "render_concat",
            "current": total_scenes,
            "current_frame": total_scenes,
            "total_frames": total_scenes,
            "completed": total_scenes,
        });
        if !self.begin_render_publication(&job_id, &cancel_flag, &concat_detail).await {
            self.mark_job_cancelled(&job_id, job_type).await;
            return Ok(job_id);
        }
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id.clone(),
                "type": job_type,
                "status": "running",
                "progress": 0.92,
                "message": "Đang ghép nối các đoạn video...",
                "progress_detail": concat_detail,
            }),
        );

        let ffmpeg_bin_cloned = ffmpeg_canonical.clone();
        let final_concat = final_mp4.clone();
        let engine_arc = self.render_engine.clone();
        let concat_cancel_flag = cancel_flag.clone();
        let concat_res = tokio::task::spawn_blocking(move || {
            engine_arc.concat_segments(&segments, &ffmpeg_bin_cloned, &final_concat, Some(concat_cancel_flag), None)
        })
        .await
        .context("Task concat không hoàn thành")
        .and_then(|result| result);
        if let Err(error) = concat_res {
            if error.is::<ConcatCancelled>() {
                self.mark_job_cancelled(&job_id, job_type).await;
                return Ok(job_id);
            }
            let message = format!("Lỗi ghép nối video (concat): {error:#}");
            log::error!("{message}");
            self.fail_job(&job_id, job_type, &message).await;
            return Err(error);
        }

        // 4. HOÀN TẤT: concat stream-copy thẳng ra final, không encode lại, không BGM.
        self.event_hub.emit(
            "job.updated",
            serde_json::json!({
                "id": job_id.clone(),
                "type": job_type,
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

        self.mark_render_completed(&job_id, job_type, &final_mp4).await;
        Ok(job_id)
    }

    async fn mark_render_completed(&self, job_id: &str, job_type: &str, final_mp4: &std::path::Path) {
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
                "id": job_id,
                "type": job_type,
                "status": "completed",
                "progress": 1.0,
                "message": "Render hoàn tất!",
                "result": {
                    "output_path": final_mp4.to_string_lossy(),
                    "absolute_path": final_mp4.to_string_lossy(),
                }
            }),
        );
        self.clear_cancel_flag(job_id).await;
    }

    pub async fn run_render_only(
        &self,
        job_id: Option<String>,
        project: Project,
        output_dir: PathBuf,
        final_mp4: PathBuf,
        profile: RenderProfile,
    ) -> Result<String> {
        self.run_streaming_pipeline_mode(job_id, project, output_dir, final_mp4, profile,
            false, false, None, RenderPipelineMode::RenderOnly).await
    }

    async fn preflight_render_only(&self, project: &Project, output_dir: &std::path::Path, settings: &crate::models::GlobalSettings) -> Result<()> {
        let image_base = project_image_base(&self.project_manager);
        let mut missing = Vec::new();
        for (index, scene) in project.chapters.iter().flat_map(|chapter| chapter.scenes.iter()).enumerate() {
            if !narration_ready(scene) || !narration_matches_image(scene, image_base.as_deref()) || !narration_image_provenance_known(scene) {
                missing.push(format!("{} (lời dẫn/ảnh chưa xác minh)", scene.id));
                continue;
            }
            if scene.narration_text.trim().is_empty() { continue; } // verified intentional silence
            if resolve_render_only_audio(scene, index, image_base.as_deref(), output_dir, settings, &self.tts_service).await.is_none() {
                missing.push(format!("{} (âm thanh TTS)", scene.id));
            }
        }
        anyhow::ensure!(missing.is_empty(), "Chỉ dựng video bị dừng vì thiếu dữ liệu: {}", missing.join(", "));
        Ok(())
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

    /// Regenerate narration audio for exactly one scene and persist it to the project.
    pub async fn regenerate_frame_tts(
        &self,
        project: Project,
        scene_id: String,
        profile: RenderProfile,
    ) -> Result<crate::models::TtsState> {
        let _guard = self.project_manager.try_job_lock(&project.project_id)?;
        self.regenerate_frame_tts_inner(project, scene_id, profile, true, None).await
    }

    async fn regenerate_frame_tts_inner(
        &self,
        project: Project,
        scene_id: String,
        profile: RenderProfile,
        force: bool,
        cancel_flag: Option<Arc<AtomicBool>>,
    ) -> Result<crate::models::TtsState> {
        let (frame_index, mut scene) = project.chapters.iter()
            .flat_map(|chapter| chapter.scenes.iter())
            .enumerate()
            .find(|(_, scene)| scene.id == scene_id)
            .map(|(index, scene)| (index, scene.clone()))
            .ok_or_else(|| anyhow::anyhow!("Không tìm thấy khung cần tạo lại TTS"))?;
        let expected_scene = scene.clone();
        let result: Result<crate::models::TtsState> = async {
            anyhow::ensure!(!scene.narration_text.trim().is_empty(), "Khung chưa có lời dẫn để tạo TTS");

            let mut settings = self.settings_manager.get_settings();
            settings.render_profile.tts = profile.tts.clone();
            let cleaned = TtsService::preprocess_text_for_tts(&scene.narration_text);
            let hash = TtsService::calculate_hash(&cleaned, &settings);
            let path = self.project_manager.get_current_path()
                .and_then(|path| path.parent().map(|parent| parent.to_path_buf()))
                .unwrap_or_else(|| std::env::temp_dir().join("mk_render"));
            let safe_title = project.title.replace(['\\', '/', ':', '*', '?', '"', '<', '>', '|'], "_");
            let out_dir = path.join("render").join(if safe_title.trim().is_empty() { "render" } else { &safe_title });
            let safe_scene_id: String = scene.id.chars().map(|ch| if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' { ch } else { '_' }).collect();
            let audio = out_dir.join(format!("tts_idx_{:05}_{}.mp3", frame_index, safe_scene_id));
            let meta = audio.with_extension("meta");
            let temp_audio = audio.with_file_name(format!(".tts-{}.tmp.mp3", Uuid::new_v4().simple()));
            let temp_meta = temp_audio.with_extension("meta");
            let cleanup_temp = || { let _ = std::fs::remove_file(&temp_audio); let _ = std::fs::remove_file(&temp_meta); };

            let mut cached = None;
            if !force {
                let mut candidates = vec![audio.clone()];
                if let Some(path) = scene.audio_path.as_deref() { candidates.insert(0, PathBuf::from(path)); }
                if let Some(path) = scene.pipeline_state.as_ref().and_then(|state| state.tts.as_ref()).map(|state| state.audio_path.as_str()) {
                    candidates.insert(0, PathBuf::from(path));
                }
                for candidate in candidates {
                    if TtsService::is_cache_valid(&candidate, &candidate.with_extension("meta"), &hash) {
                        if let Ok(duration) = self.tts_service.get_audio_duration(&settings.system.hardware.ffprobe_bin, &candidate).await {
                            cached = Some((candidate, duration));
                            break;
                        }
                    }
                }
            }
            let mut promotion = None;
            let (audio, duration) = if let Some((path, duration)) = cached {
                (path, duration)
            } else {
            let synth_result = if let Some(flag) = cancel_flag.clone() {
                tokio::select! {
                    result = self.tts_service.synthesize(&scene.narration_text, &temp_audio, &settings, true) => result,
                    _ = wait_until_cancelled(flag) => Err(anyhow::anyhow!("Đã hủy tạo TTS")),
                }
            } else {
                self.tts_service.synthesize(&scene.narration_text, &temp_audio, &settings, true).await
            };
            if cancel_flag.as_ref().is_some_and(|flag| flag.load(Ordering::SeqCst)) {
                cleanup_temp();
                return Err(anyhow::anyhow!("Đã hủy tạo TTS"));
            }
            if let Err(error) = synth_result {
                cleanup_temp();
                return Err(error.context(format!("TTS khung {} thất bại", frame_index + 1)));
            }
            let duration = match self.tts_service.get_audio_duration(&settings.system.hardware.ffprobe_bin, &temp_audio).await {
                Ok(duration) if duration.is_finite() && duration > 0.0 => duration,
                Ok(_) => { cleanup_temp(); anyhow::bail!("Thời lượng TTS không hợp lệ"); }
                Err(error) => {
                    cleanup_temp();
                    let message = format!("Audio TTS khung {} không hợp lệ: {}", frame_index + 1, error);
                    return Err(anyhow::anyhow!(message));
                }
            };
            if cancel_flag.as_ref().is_some_and(|flag| flag.load(Ordering::SeqCst)) { cleanup_temp(); anyhow::bail!("Đã hủy"); }
            promotion = match replace_tts_artifacts(&temp_audio, &temp_meta, &audio, &meta) {
                Ok(promotion) => Some(promotion),
                Err(error) => { cleanup_temp(); return Err(error.context("Không thể thay audio TTS cũ")); }
            };
            (audio.clone(), duration)
            };
            scene.audio_path = Some(audio.to_string_lossy().to_string());
            scene.duration_sec = duration;
            let tts_state = crate::models::TtsState { audio_path: audio.to_string_lossy().to_string(), duration_sec: duration, hash };
            let id = scene.id.clone();
            let update_result = self.project_manager.commit_job_update(&project, |current| {
                let target = current.chapters.iter_mut().flat_map(|chapter| chapter.scenes.iter_mut())
                    .find(|candidate| candidate.id == id)
                    .ok_or_else(|| anyhow::anyhow!("Khung đã thay đổi trong lúc tạo TTS"))?;
                store_tts(target, &expected_scene, tts_state.clone(), cancel_flag.as_deref())
            });
            if let Err(error) = update_result {
                drop(promotion);
                return Err(error);
            }
            if let Some(promotion) = promotion { promotion.commit(); }
            self.event_hub.emit("pipeline.frame.updated", serde_json::json!({
                "job_type":"tts.regenerate-frame",
                "frame_result":{"frame_index":frame_index,"scene_id":scene_id,"audio_path":tts_state.audio_path,
                    "duration_sec":duration,"tts":tts_state,"status":"completed"}
            }));
            Ok(tts_state)
        }.await;
        if let Err(error) = &result {
            if !cancel_flag.as_ref().is_some_and(|flag| flag.load(Ordering::SeqCst)) {
                let message = format!("{error:#}");
                if let Some(id) = persist_frame_failure(&self.project_manager, &project, frame_index, "tts", &message)? {
                    self.event_hub.emit("pipeline.frame.updated", serde_json::json!({"job_type":"tts.regenerate-frame",
                        "frame_result":{"frame_index":frame_index,"scene_id":id,"status":"failed","error":message,
                            "processing_error":{"stage":"tts","error":message}}}));
                }
            }
        }
        result
    }

    pub async fn run_tts_only(
        &self,
        job_id_override: Option<String>,
        project: Project,
        _output_dir: PathBuf,
        profile: RenderProfile,
    ) -> Result<String> {
        let job_id = job_id_override.unwrap_or_else(|| format!("job_{}", Uuid::new_v4().simple()));
        self.register_job_if_absent(Job::new(job_id.clone(), "render.tts-only".into(), "Đang kiểm tra lời dẫn và tạo TTS...".into())).await;
        let _guard = match self.project_manager.try_job_lock(&project.project_id) {
            Ok(guard) => guard,
            Err(error) => { self.fail_job(&job_id, "render.tts-only", &error.to_string()).await; return Err(error); }
        };
        let cancel = self.get_or_create_cancel_flag(&job_id).await;
        let image_base = project_image_base(&self.project_manager);
        let missing: Vec<_> = project.chapters.iter().flat_map(|chapter| chapter.scenes.iter())
            .filter(|scene| !narration_ready(scene) || !narration_matches_image(scene, image_base.as_deref()))
            .map(|scene| scene.id.clone()).collect();
        if !missing.is_empty() {
            let error = anyhow::anyhow!("Chỉ tạo giọng bị dừng vì thiếu lời dẫn hiện hành ở khung: {}", missing.join(", "));
            self.fail_job(&job_id, "render.tts-only", &error.to_string()).await;
            return Err(error);
        }
        let targets: Vec<_> = project.chapters.iter().flat_map(|chapter| chapter.scenes.iter())
            .filter(|scene| !scene.narration_text.trim().is_empty())
            .map(|scene| scene.id.clone()).collect();
        let total = targets.len();
        for (idx, scene_id) in targets.into_iter().enumerate() {
            if cancel.load(Ordering::SeqCst) {
                self.mark_job_cancelled(&job_id, "render.tts-only").await;
                return Ok(job_id);
            }
            {
                let mut jobs = self.active_jobs.lock().await;
                if let Some(job) = jobs.iter_mut().find(|job| job.id == job_id) {
                    job.progress = if total == 0 { 1.0 } else { idx as f32 / total as f32 * 100.0 };
                    job.message = format!("Đang xử lý TTS {}/{}", idx + 1, total);
                }
            }
            self.event_hub.emit("job.updated", serde_json::json!({
                "id":job_id,"type":"render.tts-only","status":"running",
                "progress":if total == 0 { 0.0 } else { idx as f32 / total as f32 },
                "message":format!("Đang xử lý TTS {}/{}", idx + 1, total),
                "progress_detail":{"phase":"tts","frame_index":idx,"current":idx + 1,"total_frames":total}
            }));
            if let Err(error) = self.regenerate_frame_tts_inner(project.clone(), scene_id, profile.clone(), false, Some(cancel.clone())).await {
                if cancel.load(Ordering::SeqCst) {
                    self.mark_job_cancelled(&job_id, "render.tts-only").await;
                    return Ok(job_id);
                }
                self.fail_job(&job_id, "render.tts-only", &error.to_string()).await;
                return Err(error);
            }
        }
        self.mark_job_completed(&job_id, "render.tts-only", "Đã tạo xong TTS, chưa render video").await;
        if let Some(job) = self.active_jobs.lock().await.iter_mut().find(|job| job.id == job_id) {
            job.result = Some(serde_json::json!({"mode":"tts_only","audio_frames":total,"rendered":false}));
        }
        Ok(job_id)
    }

    fn ensure_narration_context_current(&self, project: &Project) -> Result<()> {
        use crate::narration_v2::opencode::{requires_context_rewrite, CONTEXT_REWRITE_REQUIRED};
        anyhow::ensure!(!requires_context_rewrite(project, self.story_db.as_deref())?, "{CONTEXT_REWRITE_REQUIRED}");
        Ok(())
    }

    pub async fn retry_failed_frames(
        self: &Arc<Self>,
        project: Project,
        scene_ids: Vec<String>,
        stage: String,
        profile: Option<RenderProfile>,
    ) -> Result<String> {
        anyhow::ensure!(matches!(stage.as_str(), "narration" | "tts"), "Bước thử lại không hợp lệ");
        if stage == "narration" {
            self.ensure_narration_context_current(&project)?;
        }
        let scene_ids = retry_scene_ids(
            project.chapters.iter().flat_map(|chapter| chapter.scenes.iter()),
            scene_ids,
            &stage,
        );
        anyhow::ensure!(!scene_ids.is_empty(), "Chưa chọn khung cần thử lại");
        let mut targets = Vec::new();
        for scene_id in scene_ids {
            let (index, scene) = project.chapters.iter().flat_map(|chapter| chapter.scenes.iter())
                .enumerate().find(|(_, scene)| scene.id == scene_id)
                .ok_or_else(|| anyhow::anyhow!("Không tìm thấy khung {}", scene_id))?;
            if targets.iter().any(|(existing, _, _)| *existing == index) { continue; }
            targets.push((index, scene_id, scene.clone()));
        }

        let project_id = project.project_id.clone();
        let manager = self.clone();
        self.schedule_frame_retry(&project_id, move |job_id, cancel_flag| async move {
            manager.run_frame_retry(project, targets, stage, profile, &job_id, cancel_flag).await
        }).await
    }

    async fn schedule_frame_retry<Run, Task>(self: &Arc<Self>, project_id: &str, run: Run) -> Result<String>
    where
        Run: FnOnce(String, Arc<AtomicBool>) -> Task + Send + 'static,
        Task: std::future::Future<Output = Result<String>> + Send + 'static,
    {
        const JOB_TYPE: &str = "pipeline.retry-failed";
        let guard = self.project_manager.try_job_lock(project_id)?;
        let job_id = format!("job_{}", Uuid::new_v4().simple());
        let cancel_flag = self.get_or_create_cancel_flag(&job_id).await;
        self.register_job_if_absent(Job::new(job_id.clone(), JOB_TYPE.into(), "Đang thử lại các khung đã chọn...".into())).await;
        let manager = self.clone();
        let task_id = job_id.clone();
        tokio::spawn(async move {
            let _guard = guard;
            let result = if cancel_flag.load(Ordering::SeqCst) {
                Err(anyhow::anyhow!("Đã hủy"))
            } else {
                run(task_id.clone(), cancel_flag.clone()).await
            };
            if cancel_flag.load(Ordering::SeqCst) || result.as_ref().is_err_and(crate::narration_v2::opencode::is_cancelled) {
                manager.mark_job_cancelled(&task_id, JOB_TYPE).await;
            } else {
                match result {
                    Ok(message) => manager.mark_job_completed(&task_id, JOB_TYPE, &message).await,
                    Err(error) => manager.fail_job(&task_id, JOB_TYPE, &error.to_string()).await,
                }
            }
        });
        Ok(job_id)
    }

    async fn run_frame_retry(
        &self,
        project: Project,
        targets: Vec<(usize, String, Scene)>,
        stage: String,
        profile: Option<RenderProfile>,
        job_id: &str,
        cancel_flag: Arc<AtomicBool>,
    ) -> Result<String> {
        anyhow::ensure!(
            self.project_manager.get_current_project().is_some_and(|current| current.project_id == project.project_id),
            "Dự án đã thay đổi"
        );
        if stage == "tts" {
            let profile = profile.unwrap_or_else(|| self.settings_manager.get_render_profile());
            let total = targets.len();
            let mut completed = 0;
            return retry_tts_targets(targets.into_iter().map(|(index, id, _)| (index, id)), || {
                anyhow::ensure!(!cancel_flag.load(Ordering::SeqCst), "Đã hủy");
                anyhow::ensure!(self.project_manager.get_current_project().is_some_and(|current| current.project_id == project.project_id), "Dự án đã thay đổi");
                Ok(())
            }, |index, id| {
                let project = project.clone();
                let profile = profile.clone();
                let flag = cancel_flag.clone();
                completed += 1;
                let attempted = completed;
                async move {
                    let result = self.regenerate_frame_tts_inner(project, id.clone(), profile, true, Some(flag.clone())).await;
                    if !flag.load(Ordering::SeqCst) {
                        let frame_result = match &result {
                            Ok(state) => serde_json::json!({
                                "frame_index": index, "scene_id": id, "status": "completed",
                                "audio_path": state.audio_path, "duration_sec": state.duration_sec, "tts": state,
                                "processing_error": null,
                            }),
                            Err(error) => serde_json::json!({
                                "frame_index": index, "scene_id": id, "status": "failed",
                                "error": error.to_string(),
                                "processing_error": { "stage": "tts", "error": error.to_string() },
                            }),
                        };
                        self.event_hub.emit("pipeline.frame.updated", serde_json::json!({
                            "job_id": job_id, "job_type": "pipeline.retry-failed",
                            "frame_result": frame_result,
                            "progress_detail": { "phase": "tts", "completed": attempted, "total_frames": total },
                        }));
                    }
                    result
                }
            }).await;
        }
        let image_base = project_image_base(&self.project_manager);
        let frames: Vec<_> = targets.iter().map(|(index, _, scene)| crate::narration_v2::types::FrameRef {
            index: *index, image_path: resolve_project_image(image_base.as_deref(), &scene.image_path).to_string_lossy().to_string()
        }).collect();
        let expected = project.clone();
        let manager = self.project_manager.clone();
        let events = self.event_hub.clone();
        let narration_images = capture_narration_images(&frames)?;
        let callback_job_id = job_id.to_owned();
        let cancel_commit = cancel_flag.clone();
        let completed = Arc::new(std::sync::Mutex::new(std::collections::HashSet::<usize>::new()));
        let selected: std::collections::HashSet<_> = frames.iter().map(|frame| frame.index).collect();
        let total = selected.len();
        let completed_callback = completed.clone();
        let on_batch = move |results: &[crate::narration_v2::types::FrameResult], tts_ready: bool| -> Result<()> {
                anyhow::ensure!(tts_ready && !results.is_empty(), "QC chưa hoàn tất");
                anyhow::ensure!(results.iter().all(|result| selected.contains(&result.frame_index)), "Kết quả ngoài danh sách đã chọn");
            let bounds = (results[0].frame_index, results.last().unwrap().frame_index + 1);
            manager.commit_job_update(&expected, |current| {
                anyhow::ensure!(!cancel_commit.load(Ordering::SeqCst), "Đã hủy");
                let requested: std::collections::HashSet<_> = results.iter().map(|result| result.frame_index).collect();
                for (index, scene) in current.chapters.iter_mut().flat_map(|chapter| chapter.scenes.iter_mut()).enumerate() {
                    if requested.contains(&index) {
                        let hash = verify_narration_image(&narration_images, index)?;
                        let result = results.iter().find(|result| result.frame_index == index).unwrap();
                        store_narra_frame(scene, result, bounds, Some(hash))?;
                    }
                }
                Ok(())
            })?;
            for result in results {
                let completed_count = {
                    let mut done = completed_callback.lock().map_err(|_| anyhow::anyhow!("Không đọc được tiến độ thử lại"))?;
                    done.insert(result.frame_index);
                    done.len()
                };
                events.emit("pipeline.frame.updated", serde_json::json!({"job_id":callback_job_id,"job_type":"pipeline.retry-failed",
                    "frame_result":{"frame_index":result.frame_index,"final_text":result.narration_text,"narration_text":result.narration_text,
                        "scene_id":result.scene_id,"status":"completed","needs_review":!result.warnings.is_empty(),"warnings":result.warnings},
                    "progress_detail":{"phase":"narration","completed":completed_count,"total_frames":total}}));
            }
            Ok(())
        };
        let cancel = { let flag = cancel_flag.clone(); move || flag.load(Ordering::SeqCst) };
        let settings = self.settings_manager.clone();
        let resolver = move || settings.get_settings().ai;
        let preview = narration_preview(&self.event_hub, job_id, &project);
        let result = crate::narration_v2::opencode::run(&self.project_manager, &project, &frames, crate::narration_v2::opencode::RunMode::TargetedRepair, self.story_db.as_deref(),
            Some(&cancel), &on_batch, None, Some(&preview), &resolver).await.and_then(|_| {
                anyhow::ensure!(completed.lock().map(|done| done.len()).unwrap_or_default() == targets.len(), "Thiếu kết quả lời dẫn");
                Ok(())
            });
        if let Err(error) = result {
            if cancel_flag.load(Ordering::SeqCst) || crate::narration_v2::opencode::is_cancelled(&error) {
                return Err(error);
            }
            let stopped_indices = error.downcast_ref::<crate::narration_v2::types::NarrationRunStopped>()
                .and_then(|stopped| usize::try_from(stopped.frame_index).ok().map(|index| vec![index]))
                .unwrap_or_else(|| frame_indices_in_error(&error.to_string()));
            let done = completed.lock().map(|set| set.clone()).unwrap_or_default();
            let failed: Vec<_> = targets.iter().filter(|(index, _, _)| !done.contains(index) && stopped_indices.contains(index)).collect();
            let failed = if failed.is_empty() { targets.iter().filter(|(index, _, _)| !done.contains(index)).collect() } else { failed };
            let message = error.to_string();
            for (index, scene_id, _) in failed {
                    if cancel_flag.load(Ordering::SeqCst) || !matches!(persist_frame_failure(&self.project_manager, &project, *index, "narration", &message), Ok(Some(_))) {
                        continue;
                    }
                self.event_hub.emit("pipeline.frame.updated", serde_json::json!({"job_id":job_id,"job_type":"pipeline.retry-failed",
                    "frame_result":{"frame_index":index,"scene_id":scene_id,"status":"failed","error":message,
                        "processing_error":{"stage":"narration","error":message}}}));
            }
            return Err(error);
        }
        Ok("Đã thử lại các khung được chọn".into())
    }

    pub fn get_render_engine(&self) -> Arc<RenderEngine> {
        self.render_engine.clone()
    }

    pub fn get_tts_service(&self) -> Arc<TtsService> {
        self.tts_service.clone()
    }
}

fn store_tts(target: &mut Scene, expected: &Scene, state: crate::models::TtsState, cancel: Option<&AtomicBool>) -> Result<()> {
    anyhow::ensure!(!cancel.is_some_and(|flag| flag.load(Ordering::SeqCst)), "Đã hủy");
    anyhow::ensure!(same_frame(target, expected), "Khung đã thay đổi");
    target.audio_path = Some(state.audio_path.clone());
    target.duration_sec = state.duration_sec;
    target.processing_error = None;
    target.pipeline_state.get_or_insert_with(Default::default).tts = Some(state);
    Ok(())
}

async fn retry_tts_targets<Output, Attempt: std::future::Future<Output = Result<Output>>>(
    targets: impl Iterator<Item = (usize, String)>,
    active: impl Fn() -> Result<()>,
    mut attempt: impl FnMut(usize, String) -> Attempt,
) -> Result<String> {
    let mut failures = Vec::new();
    let mut succeeded = 0;
    for (index, id) in targets {
        active()?;
        let outcome = attempt(index, id).await;
        active()?;
        match outcome {
            Ok(_) => succeeded += 1,
            Err(error) => failures.push(format!("Khung {}: {error:#}", index + 1)),
        }
    }
    let summary = format!("TTS: {succeeded} thành công, {} lỗi", failures.len());
    anyhow::ensure!(failures.is_empty(), "{summary}. {}", failures.join("; "));
    Ok(summary)
}

fn retry_scene_ids<'scene>(
    scenes: impl Iterator<Item = &'scene Scene>,
    requested: Vec<String>,
    stage: &str,
) -> Vec<String> {
    if !requested.is_empty() {
        return requested;
    }
    scenes
        .filter(|scene| scene.processing_error.as_ref().is_some_and(|failure| failure.stage == stage))
        .map(|scene| scene.id.clone())
        .collect()
}

#[cfg(test)]
mod narra_sheet_tests {
    use super::*;
    use crate::narration_v2::types::FrameResult;

    #[tokio::test]
    async fn render_cancel_during_publication_waits_for_the_actual_outcome() {
        let app_dir = std::env::temp_dir().join(format!("mk-publish-job-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&app_dir).unwrap();
        let settings = Arc::new(SettingsManager::new(&app_dir).unwrap());
        let projects = Arc::new(ProjectManager::new(settings.clone()));
        let events = Arc::new(EventHub::default());
        let manager = JobManager::new(
            Arc::new(RenderEngine::new()), Arc::new(TtsService::new()), settings, projects, events.clone(),
        );
        for job_type in ["render.full", "render.render-only"] {
            let id = job_type;
            let mut updates = events.subscribe();
            manager.register_job_if_absent(Job::new(id.into(), job_type.into(), String::new())).await;
            let cancel = manager.get_or_create_cancel_flag(id).await;
            let detail = serde_json::json!({"phase": "render_concat"});
            assert!(manager.begin_render_publication(id, &cancel, &detail).await);

            // A request arriving after replacement must not hide the successful output.
            assert!(manager.cancel_job(id).await);
            assert!(cancel.load(Ordering::SeqCst));
            assert_eq!(manager.get_job(id).await.unwrap().status, "running");
            manager.mark_render_completed(id, job_type, &app_dir.join("final.mp4")).await;
            assert_eq!(updates.recv().await.unwrap().data["status"], "completed");
            assert!(manager.cancel_job(id).await);
            assert_eq!(manager.get_job(id).await.unwrap().status, "completed");
        }
        let id = "early-cancel";
        manager.register_job_if_absent(Job::new(id.into(), "render.full".into(), String::new())).await;
        assert!(manager.cancel_job(id).await);
        assert!(!manager.begin_render_publication(id, &AtomicBool::new(false), &serde_json::json!({"phase": "render_concat"})).await);
        std::fs::remove_dir_all(app_dir).unwrap();
    }

    #[tokio::test]
    async fn frame_retry_registers_before_work_finishes_and_cancels_with_project_locked() {
        let app_dir = std::env::temp_dir().join(format!("mk-retry-job-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&app_dir).unwrap();
        let settings = Arc::new(SettingsManager::new(&app_dir).unwrap());
        let projects = Arc::new(ProjectManager::new(settings.clone()));
        let events = Arc::new(EventHub::default());
        let manager = Arc::new(JobManager::new(
            Arc::new(RenderEngine::new()), Arc::new(TtsService::new()),
            settings, projects.clone(), events.clone(),
        ));
        let mut updates = events.subscribe();
        let (work_started, started) = tokio::sync::oneshot::channel();
        let id = tokio::time::timeout(std::time::Duration::from_secs(2), manager.schedule_frame_retry(
            "retry-project",
            move |id, cancel| async move {
                work_started.send(id).unwrap();
                wait_until_cancelled(cancel).await;
                Err(anyhow::anyhow!("work stopped"))
            },
        )).await.expect("submit must return while work remains pending").unwrap();
        assert_eq!(started.await.unwrap(), id);
        assert_eq!(manager.get_job(&id).await.unwrap().status, "running");
        assert!(projects.try_job_lock("retry-project").is_err());

        assert!(manager.cancel_job(&id).await);
        let terminal = tokio::time::timeout(std::time::Duration::from_secs(2), updates.recv())
            .await.expect("the running retry must stop").unwrap();
        assert_eq!(terminal.event, "job.updated");
        assert_eq!(terminal.data["id"], id);
        assert_eq!(terminal.data["status"], "cancelled");
        assert!(manager.get_job(&id).await.unwrap().completed_at.is_some());
        tokio::time::timeout(std::time::Duration::from_secs(2), async {
            while projects.try_job_lock("retry-project").is_err() {
                tokio::task::yield_now().await;
            }
        }).await.expect("the stopped retry must release its project lock");
        std::fs::remove_dir_all(app_dir).unwrap();
    }

    #[tokio::test]
    async fn both_retry_stages_keep_the_job_id_when_execution_fails() {
        let app_dir = std::env::temp_dir().join(format!("mk-retry-stage-{}", Uuid::new_v4().simple()));
        let settings = Arc::new(SettingsManager::new(&app_dir).unwrap());
        let projects = Arc::new(ProjectManager::new(settings.clone()));
        let events = Arc::new(EventHub::default());
        let manager = Arc::new(JobManager::new(
            Arc::new(RenderEngine::new()), Arc::new(TtsService::new()),
            settings, projects.clone(), events.clone(),
        ));
        for stage in ["narration", "tts"] {
            let path = app_dir.join(format!("{stage}.mk"));
            let mut project = projects.new_project_with_path(stage, None, None, Some(&path)).unwrap();
            project.chapters.push(crate::models::Chapter {
                id: "chapter".into(),
                chapter_number: 1,
                title: "Retry fixture".into(),
                scenes: vec![Scene {
                    id: "frame".into(),
                    image_path: app_dir.join("missing.png").to_string_lossy().into_owned(),
                    ..Default::default()
                }],
            });
            projects.update_current_project(project.clone());
            let mut updates = events.subscribe();
            let id = manager.retry_failed_frames(project, vec!["frame".into()], stage.into(), None).await.unwrap();
            let terminal = tokio::time::timeout(std::time::Duration::from_secs(2), async {
                loop {
                    let event = updates.recv().await.unwrap();
                    if event.event == "job.updated" && event.data["id"] == id {
                        break event;
                    }
                }
            }).await.expect("retry must publish a tracked terminal event");
            assert_eq!(terminal.data["status"], "failed");
            assert_eq!(manager.get_job(&id).await.unwrap().status, "failed");
        }
        std::fs::remove_dir_all(app_dir).unwrap();
    }

    #[tokio::test]
    async fn retry_tts_continues_after_frame_error_and_counts_results() {
        let mut attempted = Vec::new();
        let result = retry_tts_targets(
            ["first", "second", "third"].into_iter().map(String::from).enumerate(),
            || Ok(()),
            |_, id| {
                attempted.push(id.clone());
                std::future::ready(if id == "first" { Err(anyhow::anyhow!("provider error")) } else { Ok(()) })
            },
        ).await.unwrap_err().to_string();
        assert_eq!(attempted, ["first", "second", "third"]);
        assert!(result.contains("2 thành công") && result.contains("1 lỗi") && result.contains("provider error"));
    }

    #[tokio::test]
    async fn retry_tts_stops_on_cancel_or_project_switch() {
        for reason in ["Đã hủy", "Dự án đã thay đổi"] {
            let stopped = AtomicBool::new(false);
            let mut attempted = Vec::new();
            let error = retry_tts_targets(
                ["first", "second"].into_iter().map(String::from).enumerate(),
                || { anyhow::ensure!(!stopped.load(Ordering::SeqCst), "{reason}"); Ok(()) },
                |_, id| {
                    attempted.push(id);
                    stopped.store(true, Ordering::SeqCst);
                    std::future::ready(Ok(()))
                },
            ).await.unwrap_err();
            assert_eq!(error.to_string(), reason);
            assert_eq!(attempted, ["first"]);
        }
    }

    #[test]
    fn rerun_preserves_previous_results_and_rejects_late_tts() {
        for stage in ["narration", "tts"] {
            for completed in [0, 1] {
                for cancelled in [false, true] {
                    let mut original = Scene::default();
                    original.id = "pending".into();
                    original.narration_text = "Lời cũ".into();
                    let audio = |name: &str| crate::models::TtsState {
                        audio_path: name.into(), duration_sec: 1.0, hash: name.into(),
                    };
                    let snapshot = original.clone();
                    store_tts(&mut original, &snapshot, audio("old.wav"), None).unwrap();
                    let mut scenes = vec![original.clone(); 3];
                    if completed == 1 {
                        scenes[0].id = "done".into();
                        let expected = scenes[0].clone();
                        store_tts(&mut scenes[0], &expected, audio("done.wav"), None).unwrap();
                    }
                    let stop = AtomicBool::new(cancelled);
                    if !cancelled {
                        assert!(record_failure(&mut scenes[completed], &original, stage, "failure").is_some());
                    }
                    assert!(store_tts(&mut scenes[completed], &original, audio("late.wav"), Some(&stop)).is_err());
                    let mut reopened: Scene = serde_json::from_value(serde_json::to_value(&scenes[completed]).unwrap()).unwrap();
                    if !cancelled {
                        assert_eq!(retry_scene_ids(std::iter::once(&reopened), vec![], stage), ["pending"]);
                        reopened.processing_error = None;
                    }
                    assert!(same_frame(&reopened, &original));
                    assert!(same_frame(&scenes[completed + 1], &original));
                    if completed == 1 {
                        assert_eq!(scenes[0].audio_path.as_deref(), Some("done.wav"));
                    }
                    reopened.narration_text = "Đã sửa".into();
                    assert!(record_failure(&mut reopened, &original, stage, "late").is_none());
                    assert!(reopened.processing_error.is_none());
                }
            }
        }
    }

    #[test]
    fn retry_selection_includes_healthy_frames_only_when_explicit() {
        let mut healthy = Scene::default();
        healthy.id = "healthy".into();
        let mut failed = Scene::default();
        failed.id = "failed".into();
        failed.processing_error = Some(crate::models::FrameProcessingError {
            stage: "tts".into(), error: "err".into(), failed_at: 0,
        });
        let scenes = [healthy, failed];
        for stage in ["tts", "narration"] {
            assert_eq!(retry_scene_ids(scenes.iter(), vec!["healthy".into()], stage), ["healthy"]);
        }
        assert_eq!(retry_scene_ids(scenes.iter(), vec![], "tts"), ["failed"]);
        assert!(retry_scene_ids(scenes.iter(), vec![], "narration").is_empty());
    }

    fn legacy_narration_scene(evidence: serde_json::Value) -> Scene {
        Scene {
            id: "legacy-scene".into(),
            image_path: "frame.png".into(),
            narration_text: "Legacy text".into(),
            audio_path: Some("legacy.mp3".into()),
            pipeline_state: Some(crate::models::PipelineState {
                narration: Some(crate::models::NarrationState {
                    evidence,
                    prompt_version: NARRA_PROMPT_VERSION.into(),
                    text: "Legacy text".into(),
                    provider: String::new(),
                    model: String::new(),
                    generated_at: 0,
                }),
                ..Default::default()
            }),
            ..Default::default()
        }
    }

    #[test]
    fn narration_input_digest_rejects_replaced_image_before_commit() {
        let root = std::env::temp_dir().join(format!("mk-narra-input-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("frame.png");
        std::fs::write(&path, b"AAAA").unwrap();
        let frames = [crate::narration_v2::types::FrameRef {
            index: 0,
            image_path: path.to_string_lossy().into_owned(),
        }];
        let inputs = capture_narration_images(&frames).unwrap();
        let input_hash = verify_narration_image(&inputs, 0).unwrap();
        std::fs::write(&path, b"BBBB").unwrap();
        assert!(verify_narration_image(&inputs, 0).is_err());

        let mut scene = legacy_narration_scene(serde_json::json!({}));
        let result = FrameResult { narration_text: "Text for A".into(), ..Default::default() };
        store_narra_frame(&mut scene, &result, (0, 1), Some(input_hash)).unwrap();
        let evidence = &scene.pipeline_state.as_ref().unwrap().narration.as_ref().unwrap().evidence;
        assert_eq!(narration_image_hash(evidence), Some(input_hash));
        assert!(!narration_matches_image(&scene, Some(&root)));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn legacy_image_baseline_survives_reopen_and_detects_same_path_changes() {
        let root = std::env::temp_dir().join(format!("mk-legacy-baseline-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("frame.png");
        std::fs::write(&path, b"AAAA").unwrap();
        let mut scene = legacy_narration_scene(serde_json::json!({"existing_evidence": true}));
        assert!(narration_matches_image(&scene, Some(&root)));
        assert!(baseline_legacy_narration(&mut scene, Some(&root)).unwrap());
        assert_eq!(scene.narration_text, "Legacy text");
        assert_eq!(scene.audio_path.as_deref(), Some("legacy.mp3"));
        let evidence = &scene.pipeline_state.as_ref().unwrap().narration.as_ref().unwrap().evidence;
        assert!(evidence.get("image_sha256").is_none());
        assert_eq!(evidence["existing_evidence"], true);
        assert_eq!(evidence["legacy_image_baseline"]["policy"], "first_observed_image_historical_provenance_unknown");
        assert!(!narration_image_provenance_known(&scene));
        let saved = root.join("scene.json");
        std::fs::write(&saved, serde_json::to_vec(&scene).unwrap()).unwrap();
        let mut reopened: Scene = serde_json::from_slice(&std::fs::read(&saved).unwrap()).unwrap();
        assert!(ensure_narration_matches_image(&reopened, Some(&root)).is_ok());
        std::fs::write(&path, b"BBBB").unwrap();
        assert!(ensure_narration_matches_image(&reopened, Some(&root)).is_err());
        assert!(!baseline_legacy_narration(&mut reopened, Some(&root)).unwrap());
        assert!(ensure_narration_matches_image(&reopened, Some(&root)).is_err());
        reopened.narration_text = "Manual edit".into();
        assert!(ensure_narration_matches_image(&reopened, Some(&root)).is_ok());
        assert!(!baseline_legacy_narration(&mut reopened, Some(&root)).unwrap());
        assert_eq!(reopened.narration_text, "Manual edit");
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn legacy_image_baseline_commits_preview_digest_after_same_path_replacement() {
        let root = std::env::temp_dir().join(format!("mk-legacy-race-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("frame.png");
        std::fs::write(&path, b"AAAA").unwrap();
        let mut scene = legacy_narration_scene(serde_json::json!({"existing_evidence": true}));
        let baseline = preview_legacy_narration_baseline(&scene, Some(&root)).unwrap().unwrap();
        std::fs::write(&path, b"BBBB").unwrap();
        commit_legacy_narration_baseline(&mut scene, &baseline).unwrap();
        let reopened: Scene = serde_json::from_slice(&serde_json::to_vec(&scene).unwrap()).unwrap();
        let evidence = &reopened.pipeline_state.as_ref().unwrap().narration.as_ref().unwrap().evidence;
        assert_eq!(evidence["legacy_image_baseline"]["sha256"], format!("{:x}", sha2::Sha256::digest(b"AAAA")));
        assert!(evidence.get("image_sha256").is_none());
        assert_eq!(evidence["existing_evidence"], true);
        assert!(!narration_image_provenance_known(&reopened));
        assert!(!narration_matches_image(&reopened, Some(&root)));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn legacy_image_baseline_commit_does_not_require_image_after_preview() {
        let root = std::env::temp_dir().join(format!("mk-legacy-delete-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("frame.png");
        std::fs::write(&path, b"AAAA").unwrap();
        let mut scene = legacy_narration_scene(serde_json::json!({}));
        let baseline = preview_legacy_narration_baseline(&scene, Some(&root)).unwrap().unwrap();
        std::fs::remove_file(path).unwrap();
        commit_legacy_narration_baseline(&mut scene, &baseline).unwrap();
        let evidence = &scene.pipeline_state.as_ref().unwrap().narration.as_ref().unwrap().evidence;
        assert_eq!(evidence["legacy_image_baseline"]["sha256"], baseline.sha256);
        assert!(!narration_matches_image(&scene, Some(&root)));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn legacy_image_baseline_commit_rejects_changed_scene_state() {
        let root = std::env::temp_dir().join(format!("mk-legacy-state-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        std::fs::write(root.join("frame.png"), b"AAAA").unwrap();
        let scene = legacy_narration_scene(serde_json::json!({}));
        let baseline = preview_legacy_narration_baseline(&scene, Some(&root)).unwrap().unwrap();
        let mut candidates = vec![scene; 5];
        candidates[0].id = "another-scene".into();
        candidates[1].image_path = "another.png".into();
        candidates[2].narration_text = "Manual edit".into();
        candidates[3].audio_path = None;
        candidates[4].pipeline_state.as_mut().unwrap().narration.as_mut().unwrap().evidence =
            serde_json::json!({"image_sha256": "new-history"});
        for mut candidate in candidates {
            let before = serde_json::to_value(&candidate).unwrap();
            assert!(commit_legacy_narration_baseline(&mut candidate, &baseline).is_err());
            assert_eq!(serde_json::to_value(&candidate).unwrap(), before);
        }
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn legacy_image_baseline_reports_read_failure_and_preserves_manual_text() {
        let root = std::env::temp_dir().join(format!("mk-legacy-missing-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let mut scene = legacy_narration_scene(serde_json::json!({}));
        let before = serde_json::to_value(&scene).unwrap();
        let error = baseline_legacy_narration(&mut scene, Some(&root)).unwrap_err();
        assert!(error.to_string().contains("legacy-scene"));
        assert!(error.to_string().contains("frame.png"));
        assert_eq!(serde_json::to_value(&scene).unwrap(), before);
        assert!(narration_matches_image(&scene, Some(&root)));
        assert_eq!(scene.narration_text, "Legacy text");
        assert_eq!(scene.audio_path.as_deref(), Some("legacy.mp3"));
        std::fs::write(root.join("frame.png"), b"AAAA").unwrap();
        scene.narration_text = "Manual edit".into();
        assert!(!baseline_legacy_narration(&mut scene, Some(&root)).unwrap());
        assert_eq!(scene.pipeline_state.as_ref().unwrap().narration.as_ref().unwrap().evidence, serde_json::json!({}));
        let mut null_evidence = legacy_narration_scene(serde_json::Value::Null);
        assert!(baseline_legacy_narration(&mut null_evidence, Some(&root)).unwrap());
        let mut scalar_evidence = legacy_narration_scene(serde_json::json!("legacy"));
        assert!(!baseline_legacy_narration(&mut scalar_evidence, Some(&root)).unwrap());
        assert_eq!(scalar_evidence.pipeline_state.as_ref().unwrap().narration.as_ref().unwrap().evidence, serde_json::json!("legacy"));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn relative_image_hash_invalidates_only_unchanged_generated_narration() {
        let root = std::env::temp_dir().join(format!("mk-image-hash-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(root.join("images")).unwrap();
        let path = root.join("images/frame.png");
        std::fs::write(&path, b"AAAA").unwrap();
        let digest = format!("{:x}", sha2::Sha256::digest(b"AAAA"));
        let mut scene = Scene { id:"scene-1".into(), image_path:"images/frame.png".into(), narration_text:"Generated text".into(), ..Default::default() };
        scene.pipeline_state = Some(crate::models::PipelineState { narration: Some(crate::models::NarrationState {
            evidence: serde_json::json!({"image_sha256":digest}), prompt_version:NARRA_PROMPT_VERSION.into(), text:"Generated text".into(),
            provider:String::new(), model:String::new(), generated_at:0,
        }), ..Default::default() });
        assert!(narration_matches_image(&scene, Some(&root)));
        std::fs::write(&path, b"BBBB").unwrap(); // same path and byte length, changed bytes
        assert!(!narration_matches_image(&scene, Some(&root)));
        scene.narration_text = "Manual edit".into();
        assert!(narration_matches_image(&scene, Some(&root)));
        scene.pipeline_state.as_mut().unwrap().narration.as_mut().unwrap().evidence = serde_json::json!({});
        assert!(narration_matches_image(&scene, Some(&root)));
        scene.narration_text = "Generated text".into();
        assert!(narration_matches_image(&scene, Some(&root)));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn pending_resume_rejects_changed_accepted_silent_frame_image() {
        let root = std::env::temp_dir().join(format!("mk-resume-prefix-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let image = root.join("silent.png");
        std::fs::write(&image, b"AAAA").unwrap();
        let digest = format!("{:x}", sha2::Sha256::digest(b"AAAA"));
        let mut scenes = vec![Scene::default(), Scene {
            image_path: "silent.png".into(),
            ..Default::default()
        }];
        store_narra_frame(&mut scenes[1], &FrameResult {
            frame_index: 1,
            ..Default::default()
        }, (0, 2), Some(&digest)).unwrap();

        ensure_pending_prefix_images_current(scenes.iter(), Some(&root), Some(2)).unwrap();
        std::fs::write(&image, b"BBBB").unwrap();
        ensure_pending_prefix_images_current(scenes.iter(), Some(&root), Some(1)).unwrap();
        let error = ensure_pending_prefix_images_current(scenes.iter(), Some(&root), Some(2)).unwrap_err();
        assert!(error.to_string().contains("F2"));
        assert!(error.to_string().contains("Chạy mới từ lời kể"));

        scenes[1].narration_text = "Lời kể sửa tay".into();
        ensure_pending_prefix_images_current(scenes.iter(), Some(&root), Some(2)).unwrap();
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_tts_promotion_preserves_previous_audio_and_cache_metadata() {
        let root = std::env::temp_dir().join(format!("mk-tts-promotion-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let audio = root.join("frame.mp3");
        let meta = root.join("frame.meta");
        let temp_audio = root.join(".frame-new.mp3");
        let temp_meta = root.join(".frame-new.meta");
        std::fs::write(&audio, b"previous valid audio").unwrap();
        std::fs::write(&meta, b"previous cache hash").unwrap();
        std::fs::write(&temp_audio, b"new audio").unwrap(); // missing staged metadata must fail before replacing either old file
        assert!(replace_tts_artifacts(&temp_audio, &temp_meta, &audio, &meta).is_err());
        assert_eq!(std::fs::read(&audio).unwrap(), b"previous valid audio");
        assert_eq!(std::fs::read(&meta).unwrap(), b"previous cache hash");
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn pending_rewrite_schedules_every_frame_after_the_accepted_prefix() {
        let mut saved = vec![Scene::default(); 14];
        for (index, scene) in saved.iter_mut().enumerate() {
            scene.image_path = format!("frame-{index}.png");
            store_narra_frame(scene, &FrameResult {
                frame_index: index,
                narration_text: format!("Saved frame {index}"),
                ..Default::default()
            }, if index < 12 { (0, 12) } else { (12, 14) }, None).unwrap();
            scene.audio_path = Some(format!("frame-{index}.mp3"));
        }
        assert!(narration_frames(&saved, None, 0, true).is_empty());
        assert_eq!(
            narration_frames(&saved, None, 12, false).iter().map(|frame| frame.index).collect::<Vec<_>>(),
            vec![12, 13]
        );
        assert_eq!(narration_frames(&saved, None, 0, false).len(), 14);

        let mut for_streaming = saved.clone();
        withhold_pending_narration(&mut for_streaming, 12);
        assert_eq!(next_ready_sheet(&for_streaming, 0, 12), 12);
        assert_eq!(next_ready_sheet(&for_streaming, 12, 12), 12);
        assert!(for_streaming[11].audio_path.is_some());
        assert!(for_streaming[12].audio_path.is_none());
        assert!(narration_is_current(&saved[12]));
        assert!(saved[12].audio_path.is_some());
    }

    #[test]
    fn resume_respects_persisted_boundaries_and_keeps_approved_silent_frames() {
        let mut scenes = vec![Scene::default(); 14];
        for index in 0..14 {
            let bounds = if index < 12 { (0, 12) } else { (12, 14) };
            store_narra_frame(&mut scenes[index], &FrameResult {
                frame_index: index,
                narration_text: if index == 5 { String::new() } else { "Đã kể.".into() },
                ..Default::default()
            }, bounds, None).unwrap();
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
