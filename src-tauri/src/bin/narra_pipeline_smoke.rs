use anyhow::Result;
use mk_studio_lib::{
    events::EventHub,
    jobs::{BatchRunOptions, JobManager},
    models::{Chapter, GlobalSettings, Project},
    render_engine::RenderEngine,
    settings::{ProjectManager, SettingsManager},
    story_brain::StoryBrainService,
    story_db::StoryDb,
    tts::TtsService,
};
use std::{path::PathBuf, sync::Arc, time::Instant};
#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<_> = std::env::args().collect();
    anyhow::ensure!(
        args.len() == 3,
        "Dùng: narra_pipeline_smoke <project.mk> <thư mục có story_snapshot.db>"
    );
    let root = PathBuf::from(&args[2]);
    let mut project: Project = serde_json::from_slice(&std::fs::read(&args[1])?)?;
    let raw: Vec<_> = project
        .chapters
        .iter()
        .flat_map(|c| c.scenes.iter())
        .skip(66)
        .take(6)
        .cloned()
        .collect();
    anyhow::ensure!(raw.len() == 6, "Cần sáu frame nguồn");
    project.project_id = format!("smoke-{}", uuid::Uuid::new_v4());
    project.title = "Narra pipeline smoke".into();
    project.chapters = raw
        .chunks(3)
        .enumerate()
        .map(|(i, chunk)| Chapter {
            id: format!("ch-{i}"),
            chapter_number: i as u32 + 1,
            title: format!("Chapter {i}"),
            scenes: chunk
                .iter()
                .cloned()
                .map(|mut s| {
                    s.narration_text.clear();
                    s.audio_path = None;
                    s.pipeline_state = None;
                    s
                })
                .collect(),
        })
        .collect();
    let config_dir = root.join("isolated_config");
    std::fs::create_dir_all(&config_dir)?;
    let mut config: GlobalSettings = serde_json::from_slice(&std::fs::read(
        PathBuf::from(std::env::var("APPDATA")?).join("mk-studio-v2/settings.json"),
    )?)?;
    config.system.hardware.encoder = "libx264".into();
    config.system.hardware.ffmpeg_bin =
        mk_studio_lib::ffmpeg_locator::FfmpegLocator::locate_ffmpeg();
    config.system.hardware.ffprobe_bin =
        mk_studio_lib::ffmpeg_locator::FfmpegLocator::locate_ffprobe();
    std::fs::write(
        config_dir.join("settings.json"),
        serde_json::to_vec(&config)?,
    )?;
    let settings = Arc::new(SettingsManager::new(&config_dir)?);
    let manager = Arc::new(ProjectManager::new(settings.clone()));
    let project_path = root.join("smoke.mk");
    std::fs::write(&project_path, serde_json::to_vec_pretty(&project)?)?;
    let project = manager.load_project(&project_path)?;
    let db = Arc::new(StoryDb::new(&root.join("story_snapshot.db"))?);
    let jobs = JobManager::new(
        Arc::new(RenderEngine::new()),
        Arc::new(TtsService::new()),
        Arc::new(StoryBrainService::new()),
        settings.clone(),
        manager.clone(),
        Arc::new(EventHub::new(1024)),
    )
    .with_story_db(db);
    let start = Instant::now();
    jobs.run_batch_narration(
        None,
        project,
        BatchRunOptions {
            force: false,
            dry_run: false,
            continue_review: true,
            start_frame_index: Some(0),
        },
    )
    .await?;
    let saved: Project = serde_json::from_slice(&std::fs::read(&project_path)?)?;
    anyhow::ensure!(
        saved
            .chapters
            .iter()
            .all(|c| c.scenes.iter().all(|s| !s.narration_text.is_empty()
                && s.pipeline_state
                    .as_ref()
                    .and_then(|p| p.narration.as_ref())
                    .is_some())),
        "Thiếu text hoặc provenance ở một chương"
    );
    println!(
        "SMOKE Narra saved all 6 frames across 2 chapters {:.1}s",
        start.elapsed().as_secs_f64()
    );
    let profile = settings.get_render_profile();
    let video = root.join("smoke.mp4");
    let cache = root.join("render_cache");
    jobs.run_full_pipeline(
        None,
        saved,
        cache.clone(),
        video.clone(),
        profile.clone(),
        false,
    )
    .await?;
    let after: Project = serde_json::from_slice(&std::fs::read(&project_path)?)?;
    anyhow::ensure!(
        after
            .chapters
            .iter()
            .all(|c| c.scenes.iter().all(|s| s.audio_path.is_some())),
        "Thiếu audio trong project đã lưu"
    );
    let first_elapsed = start.elapsed().as_secs_f64();
    let resume_start = Instant::now();
    jobs.run_full_pipeline(None, after, cache, video.clone(), profile, false)
        .await?;
    let report = serde_json::json!({"frames":6,"chapters":2,"first_run_secs":first_elapsed,"resume_secs":resume_start.elapsed().as_secs_f64(),"video_bytes":std::fs::metadata(&video)?.len(),"video":video.to_string_lossy()});
    std::fs::write(
        root.join("pipeline_smoke.json"),
        serde_json::to_vec_pretty(&report)?,
    )?;
    println!("SMOKE COMPLETE {report}");
    Ok(())
}
