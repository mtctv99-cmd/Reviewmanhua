use std::io::Write;

pub mod ai_client;
pub mod app_paths;
mod crop_web;
pub mod events;
pub mod ffmpeg_locator;
pub mod frame_sync;
pub mod gpu_render;
pub mod http_server;
pub mod image_workflow;
pub mod jobs;
pub mod media_path;
pub mod models;
pub mod narration_v2;
pub mod process_util;
pub mod render_engine;
pub mod settings;
pub mod static_frame;
pub mod story_brain;
pub mod story_db;
pub mod story_memory;
pub mod system;
pub mod tts;
pub mod watermark_service;

use ai_client::{AiClientService, GeneratedScene, ScriptGenerationRequest};
use events::EventHub;
use image_workflow::ImageWorkflowService;
use jobs::{BatchRunOptions, JobManager};
use models::*;
use render_engine::RenderEngine;
use settings::{ProjectManager, SettingsManager};
use story_brain::StoryBrainService;
use story_db::*;
use system::SystemProbe;
use tts::TtsService;

use std::path::PathBuf;
use std::sync::Arc;
use tauri::{Emitter, Manager, State};

struct AppState {
    settings_manager: Arc<SettingsManager>,
    project_manager: Arc<ProjectManager>,
    job_manager: Arc<JobManager>,
    image_service: Arc<ImageWorkflowService>,
    ai_service: Arc<AiClientService>,
    story_brain: Arc<StoryBrainService>,
    story_db: Arc<StoryDb>,
    #[allow(dead_code)]
    event_hub: Arc<EventHub>,
    /// Token cho HTTP server nội bộ.
    http_api_token: Arc<String>,
    /// URL của HTTP listener đã bind cho đúng instance này.
    local_api_base_url: Arc<String>,
    crop_web: crop_web::CropWeb,
}

// ============================================================
// SYSTEM
// ============================================================

#[tauri::command]
async fn get_narra_runtime() -> Result<String, String> {
    narration_v2::opencode::runtime_version().await.map_err(|error| error.to_string())
}

#[tauri::command]
async fn get_system_capabilities(state: State<'_, AppState>) -> Result<SystemCapabilities, String> {
    let settings = state.settings_manager.get_settings();
    Ok(SystemProbe::probe_system(
        &settings.system.hardware.ffmpeg_bin,
    ))
}

// ============================================================
// SETTINGS
// ============================================================

#[tauri::command]
async fn get_settings(state: State<'_, AppState>) -> Result<GlobalSettings, String> {
    Ok(state.settings_manager.get_settings())
}

#[tauri::command]
async fn save_settings(state: State<'_, AppState>, settings: GlobalSettings) -> Result<(), String> {
    state
        .settings_manager
        .update_settings(settings)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_render_profile(state: State<'_, AppState>) -> Result<RenderProfile, String> {
    Ok(state.settings_manager.get_render_profile())
}

#[tauri::command]
async fn save_render_profile(
    state: State<'_, AppState>,
    profile: RenderProfile,
) -> Result<(), String> {
    state
        .settings_manager
        .update_render_profile(profile)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_recent_files(state: State<'_, AppState>) -> Result<Vec<String>, String> {
    Ok(state.settings_manager.get_recent_files())
}

// ============================================================
// PROJECT
// ============================================================

#[tauri::command]
async fn new_project(
    state: State<'_, AppState>,
    title: String,
    story_id: Option<String>,
    story_arc_name: Option<String>,
) -> Result<Project, String> {
    state
        .project_manager
        .new_project(&title, story_id, story_arc_name)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn set_project_story_arc(
    state: State<'_, AppState>,
    story_id: Option<String>,
    story_arc_name: Option<String>,
) -> Result<Project, String> {
    state
        .project_manager
        .set_project_story_arc(story_id, story_arc_name)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn load_project(state: State<'_, AppState>, path: String) -> Result<Project, String> {
    state
        .project_manager
        .load_project(&PathBuf::from(path))
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn save_project(
    state: State<'_, AppState>,
    path_override: Option<String>,
) -> Result<String, String> {
    let p = path_override.map(PathBuf::from);
    state
        .project_manager
        .save_project(p.as_deref())
        .map(|path| path.to_string_lossy().into_owned())
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn close_project(state: State<'_, AppState>) -> Result<(), String> {
    state.project_manager.close_project();
    Ok(())
}

#[tauri::command]
async fn undo_project(state: State<'_, AppState>) -> Result<Option<Project>, String> {
    Ok(state.project_manager.undo())
}

#[tauri::command]
async fn redo_project(state: State<'_, AppState>) -> Result<Option<Project>, String> {
    Ok(state.project_manager.redo())
}

#[tauri::command]
async fn add_scene(
    state: State<'_, AppState>,
    chapter_idx: usize,
    scene: Scene,
) -> Result<Project, String> {
    state
        .project_manager
        .add_scene(chapter_idx, scene)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn update_scene(
    state: State<'_, AppState>,
    chapter_idx: usize,
    scene_idx: usize,
    scene: Scene,
) -> Result<Project, String> {
    state
        .project_manager
        .update_scene(chapter_idx, scene_idx, scene)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn remove_scene(
    state: State<'_, AppState>,
    chapter_idx: usize,
    scene_idx: usize,
) -> Result<Project, String> {
    state
        .project_manager
        .remove_scene(chapter_idx, scene_idx)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn reorder_scenes(
    state: State<'_, AppState>,
    chapter_idx: usize,
    from_idx: usize,
    to_idx: usize,
    expected_project_id: Option<String>,
    expected_scene_id: Option<String>,
) -> Result<Project, String> {
    state
        .project_manager
        .reorder_scenes_checked(chapter_idx, from_idx, to_idx, expected_project_id.as_deref(), expected_scene_id.as_deref())
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_current_project(state: State<'_, AppState>) -> Result<Option<Project>, String> {
    Ok(state.project_manager.get_current_project())
}

#[tauri::command]
async fn import_images(state: State<'_, AppState>, chapter_idx: usize, paths: Vec<String>) -> Result<Project, String> {
    state.project_manager.edit_scenes(chapter_idx, None, |scenes| {
        scenes.extend(paths.into_iter().map(|path| Scene {
            id: format!("scene_{}", uuid::Uuid::new_v4()),
            image_path: path,
            duration_sec: 3.0,
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        }));
        Ok(())
    }).map_err(|error| error.to_string())
}

#[tauri::command]
async fn import_text(
    state: State<'_, AppState>,
    chapter_idx: usize,
    text: String,
) -> Result<Project, String> {
    let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
    let mut proj = state
        .project_manager
        .get_current_project()
        .ok_or("Chưa mở dự án")?;
    for line in lines {
        let scene = Scene {
            id: format!(
                "scene_{}",
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_millis()
            ),
            narration_text: line.to_string(),
            duration_sec: 3.0,
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        };
        proj = state
            .project_manager
            .add_scene(chapter_idx, scene)
            .map_err(|e| e.to_string())?;
    }
    Ok(proj)
}

#[tauri::command]
async fn clear_all_scenes(
    state: State<'_, AppState>,
    chapter_idx: usize,
) -> Result<Project, String> {
    state
        .project_manager
        .clear_all_scenes(chapter_idx)
        .map_err(|e| e.to_string())
}

// ============================================================
// STORY BRAIN / AI
// ============================================================

#[tauri::command]
async fn get_story_context(state: State<'_, AppState>) -> Result<StoryContext, String> {
    Ok(state.story_brain.get_context())
}

#[tauri::command]
async fn update_story_context(state: State<'_, AppState>, ctx: StoryContext) -> Result<(), String> {
    state.story_brain.update_context(ctx);
    Ok(())
}

#[tauri::command]
async fn generate_script(
    state: State<'_, AppState>,
    req: ScriptGenerationRequest,
) -> Result<Vec<GeneratedScene>, String> {
    let settings = state.settings_manager.get_settings();
    let base_url = &settings.ai.base_url;
    let api_key = match req.provider.to_lowercase().as_str() {
        "openai" | "openai_compatible" => &settings.ai.api_key,
        "gemini" => &settings.ai.api_key,
        _ => "",
    };
    state
        .ai_service
        .generate_script(api_key, base_url, &req)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn run_pipeline_batch(
    state: State<'_, AppState>,
    opts: BatchRunOptions,
) -> Result<String, String> {
    let proj = state
        .project_manager
        .get_current_project()
        .ok_or("Chưa mở dự án")?;
    let job_mgr = state.job_manager.clone();
    let job_id = format!("job_{}", uuid::Uuid::new_v4().simple());
    let jid = job_id.clone();

    tokio::spawn(async move {
        if let Err(e) = job_mgr
            .run_batch_narration(Some(jid.clone()), proj, opts)
            .await
        {
            job_mgr
                .fail_job(&jid, "pipeline.run-batch", &e.to_string())
                .await;
            log::error!("AI Batch Narration background job thất bại: {}", e);
        }
    });

    Ok(job_id)
}

#[tauri::command]
async fn get_job_status(state: State<'_, AppState>, job_id: String) -> Result<Option<Job>, String> {
    Ok(state.job_manager.get_job(&job_id).await)
}

#[tauri::command]
async fn cancel_job(state: State<'_, AppState>, job_id: String) -> Result<bool, String> {
    Ok(state.job_manager.cancel_job(&job_id).await)
}

// ============================================================
// IMAGE
// ============================================================

#[tauri::command]
async fn download_image(
    state: State<'_, AppState>,
    url: String,
    output_path: String,
) -> Result<(), String> {
    state
        .image_service
        .download_image(&url, &PathBuf::from(output_path))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn crop_image(
    state: State<'_, AppState>,
    input_path: String,
    x: u32,
    y: u32,
    width: u32,
    height: u32,
    output_path: String,
) -> Result<(), String> {
    let settings = state.settings_manager.get_settings();
    state
        .image_service
        .crop_image(
            &settings.system.hardware.ffmpeg_bin,
            &PathBuf::from(input_path),
            x,
            y,
            width,
            height,
            &PathBuf::from(output_path),
        )
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn ensure_static_draft_frame(
    image_path: String,
    project_root: String,
    aspect_ratio: Option<String>,
    draft_mode: Option<bool>,
    flip_horizontal: Option<bool>,
) -> Result<String, String> {
    let ratio = aspect_ratio.unwrap_or_else(|| "16:9".to_string());
    let draft = draft_mode.unwrap_or(false);
    let flip_h = flip_horizontal.unwrap_or(false);
    static_frame::ensure_static_frame(
        &PathBuf::from(image_path),
        &PathBuf::from(project_root),
        &ratio,
        draft,
        flip_h,
    )
    .map(|p| p.to_string_lossy().to_string())
    .map_err(|e| e.to_string())
}

// ============================================================
// TTS
// ============================================================

#[derive(serde::Deserialize)]
pub struct BatchTtsItem {
    pub text: String,
    pub output_path: String,
}

#[tauri::command]
async fn synthesize_tts_batch(
    state: State<'_, AppState>,
    items: Vec<BatchTtsItem>,
) -> Result<Vec<String>, String> {
    let settings = state.settings_manager.get_settings();
    let paths: Vec<PathBuf> = items
        .iter()
        .map(|it| PathBuf::from(&it.output_path))
        .collect();
    let slice_refs: Vec<(&str, &std::path::Path)> = items
        .iter()
        .zip(paths.iter())
        .map(|(it, p)| (it.text.as_str(), p.as_path()))
        .collect();
    state
        .job_manager
        .get_tts_service()
        .synthesize_batch(&slice_refs, &settings)
        .await
        .map(|_| items.into_iter().map(|it| it.output_path).collect())
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn synthesize_tts(
    state: State<'_, AppState>,
    text: String,
    output_path: String,
) -> Result<String, String> {
    let settings = state.settings_manager.get_settings();
    let out = PathBuf::from(&output_path);
    state
        .job_manager
        .get_tts_service()
        .synthesize(&text, &out, &settings, false)
        .await
        .map(|_| output_path)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_audio_duration(state: State<'_, AppState>, file_path: String) -> Result<f32, String> {
    let settings = state.settings_manager.get_settings();
    state
        .job_manager
        .get_tts_service()
        .get_audio_duration(
            &settings.system.hardware.ffprobe_bin,
            &PathBuf::from(file_path),
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_tts_voices(engine: String) -> Result<Vec<(String, String)>, String> {
    Ok(TtsService::get_voices(&engine))
}

#[tauri::command]
async fn preprocess_tts_text(text: String) -> Result<String, String> {
    Ok(TtsService::preprocess_text_for_tts(&text))
}

// ============================================================
// SYSTEM UTILS
// ============================================================

#[tauri::command]
async fn detect_ffmpeg_encoder(
    state: State<'_, AppState>,
    preferred: Option<String>,
) -> Result<String, String> {
    let settings = state.settings_manager.get_settings();
    let pref = preferred.unwrap_or_else(|| "auto".to_string());
    Ok(RenderEngine::detect_best_encoder(
        &settings.system.hardware.ffmpeg_bin,
        &pref,
    ))
}

#[tauri::command]
async fn probe_audio_duration(state: State<'_, AppState>, path: String) -> Result<f32, String> {
    let settings = state.settings_manager.get_settings();
    state
        .job_manager
        .get_tts_service()
        .get_audio_duration(&settings.system.hardware.ffprobe_bin, &PathBuf::from(path))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn probe_image_dimensions(
    state: State<'_, AppState>,
    path: String,
) -> Result<(u32, u32), String> {
    let settings = state.settings_manager.get_settings();
    image_workflow::ImageWorkflowService::get_image_dimensions(
        &settings.system.hardware.ffmpeg_bin,
        &PathBuf::from(path),
    )
    .map_err(|e| e.to_string())
}

// ============================================================
// FILE DIALOGS
// ============================================================

#[tauri::command]
async fn pick_directory() -> Result<Option<String>, String> {
    let folder = rfd::AsyncFileDialog::new().pick_folder().await;
    Ok(folder.map(|h| h.path().to_string_lossy().to_string()))
}

#[tauri::command]
async fn pick_file(filters: Option<Vec<String>>) -> Result<Option<String>, String> {
    let mut dialog = rfd::AsyncFileDialog::new();
    if let Some(f) = &filters {
        if !f.is_empty() {
            let extensions: Vec<&str> = f.iter().map(|s| s.as_str()).collect();
            dialog = dialog.add_filter("Tệp tin", &extensions);
        }
    }
    let file = dialog.pick_file().await;
    Ok(file.map(|h| h.path().to_string_lossy().to_string()))
}

#[tauri::command]
async fn pick_files(filters: Option<Vec<String>>) -> Result<Vec<String>, String> {
    let mut dialog = rfd::AsyncFileDialog::new();
    if let Some(f) = &filters {
        if !f.is_empty() {
            let extensions: Vec<&str> = f.iter().map(|s| s.as_str()).collect();
            dialog = dialog.add_filter("Tệp tin", &extensions);
        }
    }
    let files = dialog.pick_files().await;
    match files {
        Some(list) => Ok(list
            .into_iter()
            .map(|handle| handle.path().to_string_lossy().to_string())
            .collect()),
        None => Ok(vec![]),
    }
}

#[tauri::command]
async fn read_text_file(path: String) -> Result<String, String> {
    std::fs::read_to_string(&path).map_err(|e| e.to_string())
}

// ============================================================
// RENDER
// ============================================================

#[tauri::command]
async fn render_project(
    state: State<'_, AppState>,
    project: Project,
    output_dir: String,
    final_mp4: String,
) -> Result<String, String> {
    state
        .job_manager
        .run_full_pipeline(
            None,
            project,
            PathBuf::from(output_dir),
            PathBuf::from(final_mp4),
            state.settings_manager.get_render_profile(),
            false,
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn merge_videos(
    state: State<'_, AppState>,
    input_files: Vec<String>,
    output_file: String,
) -> Result<String, String> {
    state
        .job_manager
        .merge_videos(input_files, output_file, None)
        .await
        .map_err(|e| e.to_string())
}

// ============================================================
// STORY DB
// ============================================================

#[tauri::command]
async fn list_stories(state: State<'_, AppState>) -> Result<Vec<StorySummary>, String> {
    state.story_db.list_stories().map_err(|e| e.to_string())
}

#[tauri::command]
async fn create_story(state: State<'_, AppState>, name: String, request_id: Option<String>) -> Result<StorySummary, String> {
    state
        .story_db
        .create_story_once(&name, request_id.as_deref())
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn delete_story(state: State<'_, AppState>, story_id: String) -> Result<(), String> {
    state
        .story_db
        .delete_story(&story_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_story_profile(
    state: State<'_, AppState>,
    story_id: String,
) -> Result<StoryProfile, String> {
    state
        .story_db
        .get_story_profile(&story_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn patch_story_profile(
    state: State<'_, AppState>,
    story_id: String,
    body: serde_json::Value,
) -> Result<(), String> {
    state
        .story_db
        .patch_story_profile(&story_id, &body)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn update_story_profile(
    state: State<'_, AppState>,
    story_id: String,
    name: String,
    summary: String,
    tone: String,
    style_guide: String,
) -> Result<(), String> {
    state
        .story_db
        .update_story_profile(&story_id, &name, &summary, &tone, &style_guide)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn list_characters(
    state: State<'_, AppState>,
    story_id: String,
) -> Result<Vec<CharacterProfile>, String> {
    state
        .story_db
        .list_characters(&story_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn create_character(
    state: State<'_, AppState>,
    story_id: String,
    name: String,
    gender: String,
    role: String,
    appearance: String,
    speech_style: String,
    description: String,
) -> Result<CharacterProfile, String> {
    state
        .story_db
        .create_character(
            &story_id,
            &name,
            &gender,
            &role,
            &appearance,
            &speech_style,
            &description,
        )
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn update_character(
    state: State<'_, AppState>,
    char_id: String,
    name: String,
    gender: String,
    role: String,
    appearance: String,
    speech_style: String,
    description: String,
) -> Result<(), String> {
    state
        .story_db
        .update_character(
            &char_id,
            &name,
            &gender,
            &role,
            &appearance,
            &speech_style,
            &description,
        )
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn patch_story_character(
    state: State<'_, AppState>,
    story_id: String,
    char_id: String,
    body: serde_json::Value,
) -> Result<(), String> {
    state
        .story_db
        .patch_story_character(&story_id, &char_id, &body)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn delete_character(
    state: State<'_, AppState>,
    char_id: String,
    story_id: Option<String>,
) -> Result<(), String> {
    let id = http_server::resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        story_id.as_deref(),
        None,
    )
    .map_err(|e| e.to_string())?;
    state
        .story_db
        .delete_story_character(&id, &char_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn list_lore_docs(
    state: State<'_, AppState>,
    story_id: String,
) -> Result<Vec<LoreDoc>, String> {
    state
        .story_db
        .list_lore_docs(&story_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn create_lore_doc(
    state: State<'_, AppState>,
    story_id: String,
    doc_type: String,
    title: String,
    content: String,
    tags: Vec<String>,
    priority: i32,
) -> Result<LoreDoc, String> {
    state
        .story_db
        .create_lore_doc(&story_id, &doc_type, &title, &content, &tags, priority)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn delete_lore_doc(
    state: State<'_, AppState>,
    doc_id: String,
    story_id: Option<String>,
) -> Result<(), String> {
    let id = http_server::resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        story_id.as_deref(),
        None,
    )
    .map_err(|e| e.to_string())?;
    state
        .story_db
        .delete_story_lore_doc(&id, &doc_id)
        .map_err(|e| e.to_string())
}

// ============================================================
// MEMORY RAG
// ============================================================

#[tauri::command]
async fn get_story_memory_state(
    state: State<'_, AppState>,
    story_id: String,
    project_id: Option<String>,
    before_frame: Option<usize>,
) -> Result<crate::story_memory::StoryMemorySnapshot, String> {
    state
        .story_db
        .story_memory_snapshot(&story_id, project_id.as_deref(), before_frame)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn review_story_memory(
    state: State<'_, AppState>,
    story_id: String,
    body: serde_json::Value,
) -> Result<(), String> {
    state
        .story_db
        .review_story_memory(&story_id, &body)
        .map_err(|e| e.to_string())?;
    state.event_hub.emit(
        "story-memory.updated",
        serde_json::json!({"story_id": story_id}),
    );
    Ok(())
}

#[tauri::command]
async fn list_memories(
    state: State<'_, AppState>,
    story_id: Option<String>,
    project_id: Option<String>,
) -> Result<Vec<MemoryNote>, String> {
    let id = http_server::resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        story_id.as_deref(),
        project_id.as_deref(),
    )
    .map_err(|e| e.to_string())?;
    state
        .story_db
        .list_story_memories(&id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn add_memory(
    state: State<'_, AppState>,
    content: String,
    category: String,
    tags: Vec<String>,
    story_id: Option<String>,
    project_id: Option<String>,
) -> Result<MemoryNote, String> {
    let id = http_server::resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        story_id.as_deref(),
        project_id.as_deref(),
    )
    .map_err(|e| e.to_string())?;
    let note = state
        .story_db
        .add_story_memory(&id, &content, &category, &tags)
        .map_err(|e| e.to_string())?;
    state
        .event_hub
        .emit("story-memory.updated", serde_json::json!({"story_id": id}));
    Ok(note)
}

#[tauri::command]
async fn update_memory(
    state: State<'_, AppState>,
    mem_id: String,
    content: String,
    category: String,
    tags: Vec<String>,
    story_id: Option<String>,
    project_id: Option<String>,
) -> Result<(), String> {
    let id = http_server::resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        story_id.as_deref(),
        project_id.as_deref(),
    )
    .map_err(|e| e.to_string())?;
    state
        .story_db
        .update_story_memory(&id, &mem_id, &content, &category, &tags)
        .map_err(|e| e.to_string())?;
    state
        .event_hub
        .emit("story-memory.updated", serde_json::json!({"story_id": id}));
    Ok(())
}

#[tauri::command]
async fn delete_memory(
    state: State<'_, AppState>,
    mem_id: String,
    story_id: Option<String>,
    project_id: Option<String>,
) -> Result<(), String> {
    let id = http_server::resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        story_id.as_deref(),
        project_id.as_deref(),
    )
    .map_err(|e| e.to_string())?;
    state
        .story_db
        .delete_story_memory(&id, &mem_id)
        .map_err(|e| e.to_string())?;
    state
        .event_hub
        .emit("story-memory.updated", serde_json::json!({"story_id": id}));
    Ok(())
}

#[tauri::command]
async fn open_in_explorer(path: String) -> Result<(), String> {
    // Chan path traversal / UNC / device: chi mo path hop le ton tai
    let trimmed = path.trim();
    if trimmed.is_empty() || trimmed.len() > 1024 {
        return Err("Đường dẫn không hợp lệ".to_string());
    }
    if trimmed.starts_with("\\\\") || trimmed.contains("..") {
        return Err("Đường dẫn không được phép".to_string());
    }
    let p = std::path::Path::new(trimmed);
    if !p.exists() {
        return Err("Đường dẫn không tồn tại".to_string());
    }
    let p = std::path::Path::new(trimmed);
    #[cfg(target_os = "windows")]
    {
        if p.is_file() {
            std::process::Command::new("explorer")
                .args(["/select,", trimmed])
                .spawn()
                .map_err(|e| e.to_string())?;
        } else {
            std::process::Command::new("explorer")
                .arg(trimmed)
                .spawn()
                .map_err(|e| e.to_string())?;
        }
    }
    #[cfg(target_os = "macos")]
    {
        if p.is_file() {
            std::process::Command::new("open")
                .args(["-R", trimmed])
                .spawn()
                .map_err(|e| e.to_string())?;
        } else {
            std::process::Command::new("open")
                .arg(trimmed)
                .spawn()
                .map_err(|e| e.to_string())?;
        }
    }
    #[cfg(target_os = "linux")]
    {
        let target = if p.is_file() {
            p.parent()
                .map(|d| d.to_string_lossy().into_owned())
                .unwrap_or_else(|| trimmed.to_owned())
        } else {
            trimmed
        };
        std::process::Command::new("xdg-open")
            .arg(target)
            .spawn()
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[tauri::command]
async fn close_current_window(window: tauri::Window) -> Result<(), String> {
    window.close().map_err(|e| e.to_string())
}

#[tauri::command]
fn log_from_frontend(level: String, message: String) {
    use std::io::Write;
    println!("[FRONTEND] [{}] {}", level.to_uppercase(), message);
    let _ = std::io::stdout().flush();
}

#[derive(Debug, Clone, serde::Serialize)]
struct LocalApiConnection {
    base_url: String,
    token: String,
}

fn local_api_connection(base_url: &str, token: &str) -> LocalApiConnection {
    LocalApiConnection {
        base_url: base_url.to_string(),
        token: token.to_string(),
    }
}

/// Connection details for the HTTP server owned by this app instance.
#[tauri::command]
async fn get_local_api_connection(
    state: State<'_, AppState>,
) -> Result<LocalApiConnection, String> {
    Ok(local_api_connection(
        &state.local_api_base_url,
        &state.http_api_token,
    ))
}

/// Token API cho HTTP server nội bộ — giữ tương thích với client cũ.
#[tauri::command]
async fn get_local_api_token(state: State<'_, AppState>) -> Result<String, String> {
    Ok((*state.http_api_token).clone())
}

/// Gửi event sang cửa sổ chính (trước đây là no-op khiến finalize từ cửa sổ crop
/// không bao giờ refresh/open editor ở cửa sổ chính).
#[tauri::command]
async fn notify_main_window(
    app_handle: tauri::AppHandle,
    event: String,
    payload: serde_json::Value,
) -> Result<(), String> {
    // Whitelist event noi bo — chan frontend inject event tuy y sang main
    const ALLOWED: &[&str] = &["mk-studio://main-notify"];
    if !ALLOWED.contains(&event.as_str()) {
        return Err("Event không được phép".to_string());
    }
    app_handle
        .emit_to("main", &event, payload)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn open_download_tool_window(
    app_handle: tauri::AppHandle,
    launch_origin: Option<String>,
) -> Result<(), String> {
    let origin = launch_origin.unwrap_or_else(|| "start_screen".to_string());
    let url = format!("/?downloadTool=1&launchOrigin={}", origin);

    if let Some(win) = tauri::Manager::get_webview_window(&app_handle, "download_tool") {
        // Cửa sổ đã mở: reload với launchOrigin mới thay vì bỏ mặc (giống crop_tool)
        let js = format!(
            "window.location.href = '/?downloadTool=1&launchOrigin={}'",
            origin
        );
        if win.eval(&js).is_ok() {
            let _ = win.set_focus();
            return Ok(());
        }
        let _ = win.destroy();
    }

    tauri::WebviewWindowBuilder::new(
        &app_handle,
        "download_tool",
        tauri::WebviewUrl::App(url.into()),
    )
    .title("Tải truyện · MK Studio")
    .inner_size(960.0, 640.0)
    .min_inner_size(540.0, 400.0)
    .build()
    .map_err(|e| e.to_string())?;

    Ok(())
}

#[tauri::command]
async fn start_crop_web(
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
    session_id: String,
    input_revision: String,
) -> Result<String, String> {
    if window.label() != "crop_tool" {
        return Err("Chỉ mở được web từ cửa sổ Crop Tool.".into());
    }
    let static_source = crop_web::StaticSource::from_app(window.app_handle().clone());
    state
        .crop_web
        .start(
            state.image_service.clone(),
            &session_id,
            &input_revision,
            state.local_api_base_url.as_ref().clone(),
            state.http_api_token.as_ref().clone(),
            static_source,
        )
        .await
}

#[tauri::command]
async fn stop_crop_web(window: tauri::WebviewWindow, state: State<'_, AppState>) -> Result<(), String> {
    if window.label() != "crop_tool" {
        return Err("Chỉ tắt được web từ cửa sổ Crop Tool.".into());
    }
    state.crop_web.stop().await;
    Ok(())
}

#[tauri::command]
async fn open_crop_tool_window(
    app_handle: tauri::AppHandle,
    session_id: Option<String>,
    launch_origin: Option<String>,
) -> Result<(), String> {
    app_handle.state::<AppState>().crop_web.stop().await;
    let origin = launch_origin.unwrap_or_else(|| "start_screen".to_string());
    let sid = session_id.unwrap_or_default();
    let url = format!("/?cropTool=1&sessionId={}&launchOrigin={}", sid, origin);

    if let Some(win) = tauri::Manager::get_webview_window(&app_handle, "crop_tool") {
        // Cửa sổ đã mở: điều hướng sang session mới thay vì bỏ mặc (trước đây chỉ focus)
        let js = format!(
            "window.location.href = '/?cropTool=1&sessionId={}&launchOrigin={}'",
            sid, origin
        );
        if win.eval(&js).is_ok() {
            let _ = win.set_focus();
            return Ok(());
        }
        // Eval thất bại thì đóng và tạo lại bên dưới
        let _ = win.destroy();
    }

    tauri::WebviewWindowBuilder::new(&app_handle, "crop_tool", tauri::WebviewUrl::App(url.into()))
        .title("Cắt ảnh · MK Studio")
        .inner_size(1040.0, 780.0)
        .min_inner_size(540.0, 400.0)
        .build()
        .map_err(|e| e.to_string())?;

    Ok(())
}

#[tauri::command]
async fn open_merge_tool_window(app_handle: tauri::AppHandle) -> Result<(), String> {
    if let Some(win) = tauri::Manager::get_webview_window(&app_handle, "merge_tool") {
        let _ = win.set_focus();
        return Ok(());
    }

    tauri::WebviewWindowBuilder::new(
        &app_handle,
        "merge_tool",
        tauri::WebviewUrl::App("/?mergeTool=1".into()),
    )
    .title("Ghép video · MK Studio")
    .inner_size(780.0, 560.0)
    .min_inner_size(480.0, 360.0)
    .build()
    .map_err(|e| e.to_string())?;

    Ok(())
}

#[tauri::command]
async fn clear_memories(
    state: State<'_, AppState>,
    story_id: Option<String>,
    project_id: Option<String>,
) -> Result<usize, String> {
    let id = http_server::resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        story_id.as_deref(),
        project_id.as_deref(),
    )
    .map_err(|e| e.to_string())?;
    let count = state
        .story_db
        .clear_story_memories(&id)
        .map_err(|e| e.to_string())?;
    state
        .event_hub
        .emit("story-memory.updated", serde_json::json!({"story_id": id}));
    Ok(count)
}

// ============================================================
// APP ENTRY
// ============================================================

struct AppLogWriter {
    file: std::fs::File,
}

impl std::io::Write for AppLogWriter {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.file.write_all(bytes)?;
        let _ = std::io::stdout().write_all(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        let _ = std::io::stdout().flush();
        self.file.flush()
    }
}

fn initialize_app_logger(app_dir: &std::path::Path) -> std::io::Result<()> {
    use std::fs::OpenOptions;

    let log_dir = app_dir.join("logs");
    std::fs::create_dir_all(&log_dir)?;
    let log_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_dir.join("mk-studio-v2.log"))?;
    let mut builder = env_logger::Builder::new();
    builder
        .filter_level(log::LevelFilter::Info)
        .target(env_logger::Target::Pipe(Box::new(AppLogWriter {
            file: log_file,
        })))
        .format(|buf, record| {
            writeln!(
                buf,
                "{} [{}] {}",
                buf.timestamp_millis(),
                record.level(),
                record.args()
            )
        })
        .parse_default_env();
    builder.try_init().map_err(std::io::Error::other)
}

#[cfg(test)]
mod app_logger_tests {
    use super::AppLogWriter;
    use std::io::Write;

    #[test]
    fn app_log_writer_writes_complete_record_to_file() {
        let path = std::env::temp_dir().join(format!("mk-studio-log-{}.log", uuid::Uuid::new_v4()));
        {
            let file = std::fs::File::create(&path).unwrap();
            let mut writer = AppLogWriter { file };
            writer
                .write_all(b"2026-10-09T00:00:00.000Z [INFO] correlation_id=job_test\n")
                .unwrap();
            writer.flush().unwrap();
        }
        let contents = std::fs::read_to_string(&path).unwrap();
        let _ = std::fs::remove_file(path);
        assert!(contents.contains(".000Z [INFO] correlation_id=job_test"));
    }
}

#[cfg(test)]
mod local_api_connection_tests {
    use super::local_api_connection;

    #[test]
    fn connection_contract_serializes_only_this_instances_base_url_and_token() {
        let connection = local_api_connection("http://127.0.0.1:43127", "instance-token");
        let serialized = serde_json::to_value(connection).unwrap();

        assert_eq!(
            serialized,
            serde_json::json!({
                "base_url": "http://127.0.0.1:43127",
                "token": "instance-token"
            })
        );
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app_dir = match app_paths::app_data_dir() {
        Ok(dir) => dir,
        Err(e) => {
            eprintln!("Không xác định được thư mục dữ liệu an toàn: {e}; dừng khởi động");
            return;
        }
    };

    if let Err(e) = std::fs::create_dir_all(&app_dir) {
        eprintln!(
            "Không tạo được thư mục dữ liệu {:?}: {}; dừng khởi động",
            app_dir, e
        );
        return;
    }

    if let Err(e) = initialize_app_logger(&app_dir) {
        eprintln!("Không khởi tạo được file log; tiếp tục ghi stdout: {e}");
    }

    // Bind trước khi Tauri mở cửa sổ để IPC luôn trỏ tới listener của instance này.
    let (http_listener, http_addr) = match http_server::bind_local_api_listener(8765) {
        Ok(bound) => bound,
        Err(e) => {
            log::error!(
                "Không thể bind HTTP API loopback pid={} version={}: {}",
                std::process::id(),
                env!("CARGO_PKG_VERSION"),
                e
            );
            return;
        }
    };
    let api_base_url = format!("http://{}", http_addr);
    let app_pid = std::process::id();
    let app_version = env!("CARGO_PKG_VERSION").to_string();
    log::info!(
        "HTTP API bound base_url={} pid={} version={}",
        api_base_url,
        app_pid,
        app_version
    );

    let settings_manager = match SettingsManager::new(&app_dir) {
        Ok(manager) => Arc::new(manager),
        Err(e) => {
            log::error!(
                "Không khởi tạo được settings: {}; dừng khởi động an toàn",
                e
            );
            return;
        }
    };
    let project_manager = Arc::new(ProjectManager::new(settings_manager.clone()));
    let render_engine = Arc::new(RenderEngine::new());
    let tts_service = Arc::new(TtsService::new());
    let image_service = match ImageWorkflowService::new(&app_dir) {
        Ok(service) => Arc::new(service),
        Err(e) => {
            log::error!("Không khởi tạo được thư mục phiên công cụ: {}", e);
            return;
        }
    };
    let ai_service = Arc::new(AiClientService::new());
    let story_brain = Arc::new(StoryBrainService::new());
    let event_hub = Arc::new(EventHub::new(256));
    let db_path = app_dir.join("story_context.db");
    let story_db = Arc::new(StoryDb::new(&db_path).expect("Failed to open story DB"));
    let job_manager = Arc::new(
        JobManager::new(
            render_engine,
            tts_service,
            settings_manager.clone(),
            project_manager.clone(),
            event_hub.clone(),
        )
        .with_story_db(story_db.clone()),
    );

    let api_token = Arc::new(uuid::Uuid::new_v4().to_string());
    let scraper_tasks = Arc::new(tokio::sync::Mutex::new(std::collections::HashMap::new()));
    let http_state = Arc::new(http_server::HttpState {
        settings_manager: settings_manager.clone(),
        project_manager: project_manager.clone(),
        story_brain: story_brain.clone(),
        story_db: story_db.clone(),
        event_hub: event_hub.clone(),
        image_service: image_service.clone(),
        job_manager: job_manager.clone(),
        api_token: api_token.clone(),
        scraper_tasks,
    });

    let server_base_url = api_base_url.clone();
    let server_version = app_version.clone();
    std::thread::spawn(move || {
        let rt = match tokio::runtime::Runtime::new() {
            Ok(rt) => rt,
            Err(e) => {
                log::error!(
                    "HTTP API runtime startup failed base_url={} pid={} version={} error={}",
                    server_base_url,
                    app_pid,
                    server_version,
                    e
                );
                return;
            }
        };
        match rt.block_on(http_server::start_http_server(http_state, http_listener)) {
            Ok(()) => log::error!(
                "HTTP API server stopped unexpectedly base_url={} pid={} version={}",
                server_base_url,
                app_pid,
                server_version
            ),
            Err(e) => log::error!(
                "HTTP API serve failed base_url={} pid={} version={} error={}",
                server_base_url,
                app_pid,
                server_version,
                e
            ),
        }
    });

    let image_svc_clone = image_service.clone();
    let api_token_clone = (*api_token).clone();
    let api_base_url_clone = api_base_url.clone();


    tauri::Builder::default()
        .setup(move |app| {
            let resource_dir = app.path().resource_dir()?;
            narration_v2::opencode::set_bundled_runtime(resource_dir.clone());
            crop_web::set_bundled_cloudflared(resource_dir);
            let app_h = app.handle().clone();
            let svc = image_svc_clone.clone();
            let tok = api_token_clone.clone();
            let base_url = api_base_url_clone.clone();
            tauri::async_runtime::spawn(async move {
                svc.set_app_context(app_h, tok, base_url).await;
            });
            Ok(())
        })
        .plugin(tauri_plugin_opener::init())
        .on_window_event(|window, event| {
            if matches!(event, tauri::WindowEvent::Destroyed) && window.label() == "crop_tool" {
                let app = window.app_handle().clone();
                tauri::async_runtime::spawn(async move { app.state::<AppState>().crop_web.stop().await });
            }
            if let tauri::WindowEvent::CloseRequested { .. } = event {
                if window.label() == "main" {
                    let app_state = window.state::<AppState>();
                    let jm = app_state.job_manager.clone();
                    tauri::async_runtime::spawn(async move {
                        jm.cancel_all_jobs().await;
                    });
                }
            }
        })
        .manage(AppState {
            settings_manager,
            project_manager,
            job_manager,
            image_service,
            ai_service,
            story_brain,
            story_db,
            event_hub,
            http_api_token: api_token,
            local_api_base_url: Arc::new(api_base_url),
            crop_web: crop_web::CropWeb::default(),
        })
        .invoke_handler(tauri::generate_handler![
            get_system_capabilities,
            get_narra_runtime,
            get_settings,
            save_settings,
            get_render_profile,
            save_render_profile,
            get_recent_files,
            new_project,
            set_project_story_arc,
            load_project,
            save_project,
            close_project,
            undo_project,
            redo_project,
            add_scene,
            update_scene,
            remove_scene,
            reorder_scenes,
            get_current_project,
            import_images,
            import_text,
            clear_all_scenes,
            get_story_context,
            update_story_context,
            generate_script,
            run_pipeline_batch,
            get_job_status,
            cancel_job,
            download_image,
            crop_image,
            ensure_static_draft_frame,
            synthesize_tts,
            synthesize_tts_batch,
            get_audio_duration,
            get_tts_voices,
            preprocess_tts_text,
            detect_ffmpeg_encoder,
            probe_audio_duration,
            probe_image_dimensions,
            pick_directory,
            pick_file,
            pick_files,
            read_text_file,
            render_project,
            merge_videos,
            list_stories,
            create_story,
            delete_story,
            get_story_profile,
            update_story_profile,
            patch_story_profile,
            list_characters,
            create_character,
            update_character,
            patch_story_character,
            delete_character,
            list_lore_docs,
            create_lore_doc,
            delete_lore_doc,
            get_story_memory_state,
            review_story_memory,
            list_memories,
            add_memory,
            update_memory,
            delete_memory,
            clear_memories,
            open_in_explorer,
            close_current_window,
            get_local_api_connection,
            get_local_api_token,
            notify_main_window,
            log_from_frontend,
            open_download_tool_window,
            open_crop_tool_window,
            start_crop_web,
            stop_crop_web,
            open_merge_tool_window,
        ])
        .build(tauri::generate_context!())
        .expect("Lỗi khi khởi chạy ứng dụng MK Studio v2")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                tauri::async_runtime::block_on(app.state::<AppState>().crop_web.stop());
            }
        });
}
