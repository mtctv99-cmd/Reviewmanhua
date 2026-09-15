use std::path::{Path, PathBuf};
use std::sync::Arc;

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let project_path_str = r#"G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\project\Nghịch Đồ Này Mới Không Phải Là Thánh Tử!1-50.mk"#;
    let project_path = Path::new(project_path_str);

    println!("============================================================");
    println!(">>> BẮT ĐẦU FULL RENDER DỰ ÁN MK STUDIO V2");
    println!(">>> Dự án: {}", project_path_str);
    println!("============================================================");

    if !project_path.exists() {
        println!("Lỗi: File project không tồn tại!");
        return Ok(());
    }

    let content = std::fs::read_to_string(project_path)?;
    let project: mk_studio_lib::models::Project = serde_json::from_str(&content)?;
    let total_scenes = project.chapters.get(0).map(|c| c.scenes.len()).unwrap_or(0);
    println!(">>> Đã nạp project: '{}' | Tổng số frames: {}", project.title, total_scenes);

    let appdata = std::env::var("APPDATA").unwrap_or_default();
    let settings_dir = PathBuf::from(format!("{}/mk-studio-v2", appdata));
    let settings_mgr = Arc::new(mk_studio_lib::settings::SettingsManager::new(&settings_dir)?);
    let project_mgr = Arc::new(mk_studio_lib::settings::ProjectManager::new(settings_mgr.clone()));
    let settings = settings_mgr.get_settings();
    println!(">>> FFmpeg bin: '{}'", settings.system.hardware.ffmpeg_bin);
    println!(">>> TTS engine: '{}', voice: '{}'", settings.render_profile.tts.engine, settings.render_profile.tts.voice_id);

    let output_dir = project_path.parent().unwrap().join("render");
    let safe_title = project.title.replace(['\\', '/', ':', '*', '?', '"', '<', '>', '|'], "_");
    let final_mp4 = output_dir.join(format!("{}.mp4", safe_title));
    std::fs::create_dir_all(&output_dir)?;

    let event_hub = Arc::new(mk_studio_lib::events::EventHub::new(1024));
    let tts_service = Arc::new(mk_studio_lib::tts::TtsService::new());
    let render_engine = Arc::new(mk_studio_lib::render_engine::RenderEngine::new());
    let story_brain = Arc::new(mk_studio_lib::story_brain::StoryBrainService::new());

    let story_db = Arc::new(
        mk_studio_lib::story_db::StoryDb::new(&settings_dir.join("story_context.db"))
            .expect("Failed to open story DB"),
    );

    let job_mgr = Arc::new(
        mk_studio_lib::jobs::JobManager::new(
            render_engine.clone(),
            tts_service.clone(),
            story_brain.clone(),
            settings_mgr.clone(),
            project_mgr.clone(),
            event_hub.clone(),
        )
        .with_story_db(story_db),
    );

    // Lắng nghe tiến độ realtime
    let mut rx = event_hub.subscribe();
    tokio::spawn(async move {
        let mut last_pct = -1.0;
        while let Ok(evt) = rx.recv().await {
            if evt.event == "job.updated" {
                let msg = evt.data.get("message").and_then(|v| v.as_str()).unwrap_or("");
                let pct = evt.data.get("progress").and_then(|v| v.as_f64()).unwrap_or(0.0) * 100.0;
                if (pct - last_pct).abs() >= 1.0 || pct >= 99.9 || pct == 0.0 {
                    last_pct = pct;
                    println!("[TIẾN ĐỘ RENDER] {:>5.1}% | {}", pct, msg);
                }
            }
        }
    });

    println!(">>> Thư mục output: {:?}", output_dir);
    println!(">>> Đường dẫn video đích: {:?}", final_mp4);
    println!(">>> Đang thực thi render...");

    let start_time = std::time::Instant::now();
    let job_id = job_mgr.run_full_pipeline(
        Some("job_full_render_001".to_string()),
        project,
        output_dir,
        final_mp4.clone(),
        settings.render_profile.clone(),
        false, // Resume mode: Tận dụng tối đa cache 2000+ files đã có
    ).await?;

    let duration = start_time.elapsed();
    println!("============================================================");
    println!(">>> HOÀN THÀNH XUẤT VIDEO!");
    println!(">>> Job ID: {}", job_id);
    println!(">>> Thời gian thực hiện: {:.2?}", duration);
    println!(">>> File video đầu ra: {:?}", final_mp4);
    println!(">>> Kích thước file: {} bytes", if final_mp4.exists() { std::fs::metadata(&final_mp4)?.len() } else { 0 });
    println!("============================================================");

    Ok(())
}
