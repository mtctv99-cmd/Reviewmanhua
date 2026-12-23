//! E2E Narra OpenCode: sheet → OpenCode → text (→ TTS → video khi không --text-only).
//! Dùng: cargo run --bin narra_e2e_50 -- <path.mk> [limit] [--text-only] [--out-dir <path>]

use anyhow::{Context, Result};
use mk_studio_lib::events::EventHub;
use mk_studio_lib::jobs::JobManager;
use mk_studio_lib::models::RenderProfile;
use mk_studio_lib::narration_v2::opencode;
use mk_studio_lib::narration_v2::types::{FrameRef, FrameResult};
use mk_studio_lib::render_engine::RenderEngine;
use mk_studio_lib::settings::{ProjectManager, SettingsManager};
use mk_studio_lib::story_db::StoryDb;
use mk_studio_lib::tts::TtsService;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Instant;

#[tokio::main]
async fn main() -> Result<()> {
    env_logger::init();

    let mut args = std::env::args().skip(1);
    let mk_path = PathBuf::from(args.next().context("Dùng: narra_e2e_50 <path.mk> [limit] [--text-only] [--out-dir <path>]")?);
    let mut limit: usize = 50;
    let mut text_only = false;
    let mut output_dir = None;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--text-only" => text_only = true,
            "--out-dir" => {
                output_dir = Some(PathBuf::from(args.next().context("--out-dir cần đường dẫn")?));
            }
            other => {
                limit = other.parse().context("limit phải là số")?;
            }
        }
    }

    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .context("Không tìm thấy thư mục repo")?
        .to_path_buf();
    let out_dir = output_dir.unwrap_or_else(|| root.join(format!("test_output/narra_e2e_{}", limit)));
    std::fs::create_dir_all(&out_dir)?;
    let final_mp4 = out_dir.join(format!("narra_e2e_{}.mp4", limit));

    let app_dir = mk_studio_lib::app_paths::app_data_dir()?;
    let settings_mgr = Arc::new(SettingsManager::new(&app_dir)?);
    let project_mgr = Arc::new(ProjectManager::new(settings_mgr.clone()));

    // Chạy trên bản copy để commit_job_update của pipeline không ghi vào project gốc.
    let work_mk = out_dir.join("hy4_e2e.mk");
    std::fs::copy(&mk_path, &work_mk)?;
    let mut project = project_mgr.load_project(&work_mk)?;
    // E2E sạch: session mới, text/audio cũ bị xóa để pipeline phải sinh lại.
    project.opencode_session_id = None;
    let mut frame_refs = Vec::new();
    if let Some(chapter) = project.chapters.first_mut() {
        chapter.scenes.truncate(limit);
        for (index, scene) in chapter.scenes.iter().enumerate() {
            frame_refs.push(FrameRef {
                index,
                image_path: scene.image_path.clone(),
            });
        }
        for scene in chapter.scenes.iter_mut() {
            scene.narration_text.clear();
            scene.audio_path = None;
            if let Some(state) = &mut scene.pipeline_state {
                state.narration = None;
            }
        }
    }
    anyhow::ensure!(
        project.chapters.first().is_some_and(|c| !c.scenes.is_empty()),
        "Project không có scene để chạy"
    );
    let story_db = Arc::new(StoryDb::new(&app_dir.join("story_context.db"))?);
    let config_resolver = {
        let settings_mgr = settings_mgr.clone();
        move || settings_mgr.get_settings().ai
    };

    println!(
        "E2E {} frame từ {}{}",
        limit,
        mk_path.display(),
        if text_only { " [text-only]" } else { "" }
    );
    let started = Instant::now();

    if text_only {
        // Chỉ sinh text: không TTS, không render.
        let collected: Mutex<Vec<FrameResult>> = Mutex::new(Vec::new());
        let on_batch = |batch: &[FrameResult], _tts_ready: bool| -> Result<()> {
            collected.lock().unwrap().extend(batch.iter().cloned());
            Ok(())
        };
        opencode::run(
            &project_mgr,
            &project,
            &frame_refs,
            opencode::RunMode::Resume,
            Some(story_db.as_ref()),
            None,
            &on_batch,
            None,
            None,
            &config_resolver,
        )
        .await?;

        let mut results = collected.into_inner().unwrap();
        results.sort_by_key(|result| result.frame_index);
        let mut report = String::new();
        for result in &results {
            let text = result.narration_text.trim();
            let label = format!("F{}: {}", result.frame_index + 1, if text.is_empty() { "(im — SFX)" } else { text });
            println!("{label}");
            report.push_str(&label);
            report.push('\n');
        }
        let text_path = out_dir.join("narration_only.txt");
        std::fs::write(&text_path, &report)?;
        println!(
            "Text-only xong trong {:.1?} · {} / {} frame có lời · file: {}",
            started.elapsed(),
            results.iter().filter(|r| !r.narration_text.trim().is_empty()).count(),
            results.len(),
            text_path.display()
        );
        return Ok(());
    }

    let project_mgr_full = project_mgr.clone();
    project_mgr_full.update_current_project(project.clone());
    let render_engine = Arc::new(RenderEngine::new());
    let tts_service = Arc::new(TtsService::new());
    let event_hub = Arc::new(EventHub::new(1024));
    let jobs = Arc::new(
        JobManager::new(
            render_engine,
            tts_service,
            settings_mgr,
            project_mgr_full.clone(),
            event_hub.clone(),
        )
        .with_story_db(story_db),
    );

    let mut events = event_hub.subscribe();
    tokio::spawn(async move {
        while let Ok(event) = events.recv().await {
            if event.event != "job.updated" {
                continue;
            }
            let pct = event
                .data
                .get("progress")
                .and_then(|value| value.as_f64())
                .unwrap_or(0.0)
                * 100.0;
            let message = event
                .data
                .get("message")
                .and_then(|value| value.as_str())
                .unwrap_or("");
            println!("[{:5.1}%] {}", pct, message);
        }
    });

    let mut profile = RenderProfile::default();
    profile.output.resolution = "720p".to_string();
    profile.output.fps = 24;

    let result = jobs
        .run_streaming_full_pipeline(
            Some(format!("narra_e2e_{}", limit)),
            project,
            out_dir.clone(),
            final_mp4.clone(),
            profile,
            true,  // force_text: bắt buộc sinh lại narration bằng OpenCode
            false, // force_tts
            None,
        )
        .await;

    if let Some(updated) = project_mgr_full.get_current_project() {
        let report: String = updated.chapters.iter().flat_map(|chapter| &chapter.scenes)
            .enumerate().map(|(index, scene)| format!("F{}: {}\n", index + 1, scene.narration_text)).collect();
        std::fs::write(out_dir.join("narration_only.txt"), report)?;
    }
    let job_id = result?;
    println!("Job {} xong trong {:.1?}", job_id, started.elapsed());
    println!("Video: {}", final_mp4.display());
    anyhow::ensure!(final_mp4.is_file(), "Không tạo được file video đầu ra");
    Ok(())
}
