use mk_studio_lib::events::EventHub;
use mk_studio_lib::jobs::JobManager;
use mk_studio_lib::models::{Chapter, Project, RenderProfile, Scene};
use mk_studio_lib::render_engine::RenderEngine;
use mk_studio_lib::settings::{ProjectManager, SettingsManager};
use mk_studio_lib::story_brain::StoryBrainService;
use mk_studio_lib::story_db::StoryDb;
use mk_studio_lib::tts::TtsService;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Instant;

fn get_comic_frames(root: &Path) -> Vec<PathBuf> {
    let candidates = [
        "f827_top.jpg",
        "f827_bot.jpg",
        "f832_top.jpg",
        "f832_bot.jpg",
        "f833_top.jpg",
        "f833_bot.jpg",
        "f834_top.jpg",
        "f834_bot.jpg",
        "f835_top.jpg",
        "f835_bot.jpg",
    ];
    let mut frames = Vec::new();
    for c in candidates {
        let p = root.join(c);
        if p.exists() {
            frames.push(p);
        }
    }
    frames
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    println!("============================================================");
    println!(">>> BẮT ĐẦU TEST 100 FRAME FULL LUỒNG (BATCH TTS + RENDER)");
    println!("============================================================");

    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest.parent().unwrap().to_path_buf();
    let comic_files = get_comic_frames(&root);
    if comic_files.is_empty() {
        eprintln!("Lỗi: Không tìm thấy comic frames f827..f835");
        return Ok(());
    }

    println!(
        ">>> Nạp {} ảnh truyện gốc, nhân bản lên 100 frames...",
        comic_files.len()
    );

    let test_dir = root.join("test_output/test_100_frames");
    let _ = std::fs::remove_dir_all(&test_dir);
    std::fs::create_dir_all(&test_dir)?;

    let appdata = std::env::var("APPDATA").unwrap_or_default();
    let settings_dir = PathBuf::from(format!("{}/mk-studio-v2", appdata));
    std::fs::create_dir_all(&settings_dir)?;

    let settings_mgr = Arc::new(SettingsManager::new(&settings_dir)?);
    let project_mgr = Arc::new(ProjectManager::new(settings_mgr.clone()));
    let settings = settings_mgr.get_settings();

    // Chuẩn bị 100 scenes có lời dẫn để test full luồng TTS Batch (100 câu / 1 mẻ)
    let sample_texts = [
        "Trong màn đêm tĩnh mịch, một bóng đen lướt qua mái ngói.",
        "Hắn nheo mắt nhìn về phía xa, nơi ánh đuốc lập lòe sáng.",
        "Thanh kiếm trong tay phát ra từng tiếng kêu khe khẽ.",
        "Không thể để bọn chúng phát hiện ra hành tung lúc này.",
        "Tiếng bước chân dồn dập vang lên từ phía cuối hành lang.",
        "Ngươi tưởng có thể trốn thoát được hay sao, mau đứng lại!",
        "Một nụ cười khẩy thoáng hiện trên khuôn mặt lạnh lùng.",
        "Hắn vung tay, một luồng kình phong mạnh mẽ quét ngang qua.",
        "Tất cả ngã rạp xuống đất trong sự kinh hoàng tột độ.",
        "Câu chuyện này mới chỉ là sự khởi đầu của một huyền thoại.",
    ];

    let mut scenes = Vec::with_capacity(100);
    for i in 0..100 {
        let img = &comic_files[i % comic_files.len()];
        let txt = sample_texts[i % sample_texts.len()];
        scenes.push(Scene {
            id: format!("scene_{:04}", i + 1),
            image_path: img.to_string_lossy().to_string(),
            narration_text: format!("Khung {}: {}", i + 1, txt),
            duration_sec: 0.0,
            audio_path: None,
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        });
    }

    println!(">>> Đã khởi tạo 100 scenes. Kiểm tra batch TTS 100 câu...");
    let tts_service = Arc::new(TtsService::new());

    // 1. Test độc lập Batch TTS API với 100 câu
    let tts_start = Instant::now();
    println!(
        ">>> Đang gửi Batch TTS API 100 câu tới {}...",
        settings.vbee_tts.url
    );
    let mut tts_pairs: Vec<(String, PathBuf)> = Vec::with_capacity(100);
    let tts_dir = test_dir.join("tts");
    std::fs::create_dir_all(&tts_dir)?;

    for (i, sc) in scenes.iter().enumerate() {
        let p = tts_dir.join(format!("voice_{:04}.wav", i + 1));
        tts_pairs.push((sc.narration_text.clone(), p));
    }

    let slice_refs: Vec<(&str, &Path)> = tts_pairs
        .iter()
        .map(|(t, p)| (t.as_str(), p.as_path()))
        .collect();
    let batch_res = tts_service.synthesize_batch(&slice_refs, &settings).await;
    match batch_res {
        Ok(_) => {
            println!(
                ">>> [BATCH TTS THÀNH CÔNG] Hoàn thành 100 câu trong {:.2?}!",
                tts_start.elapsed()
            );
            let created_count = tts_pairs.iter().filter(|(_, p)| p.exists()).count();
            println!(">>> Số file audio tạo thành công: {} / 100", created_count);
        }
        Err(e) => {
            println!(">>> [BATCH TTS LỖI/FALLBACK]: {:?}", e);
        }
    }

    // Gán audio vào scenes để chạy render pipeline
    let ffprobe_bin = &settings.system.hardware.ffprobe_bin;
    for (i, sc) in scenes.iter_mut().enumerate() {
        let p = &tts_pairs[i].1;
        if p.exists() {
            sc.audio_path = Some(p.to_string_lossy().to_string());
            if let Ok(dur) = tts_service.get_audio_duration(ffprobe_bin, p).await {
                sc.duration_sec = dur;
            } else {
                sc.duration_sec = 0.5;
            }
        } else {
            sc.duration_sec = 0.2;
        }
    }

    // 2. Chạy Full Streaming Pipeline với 100 frames
    println!("\n>>> BẮT ĐẦU CHẠY PIPELINE RENDER CHO 100 FRAMES...");
    let project = Project {
        version: "2.0.0".to_string(),
        project_id: "test_100_frames_proj".to_string(),
        title: "Test 100 Frames Batch Pipeline".to_string(),
        chapters: vec![Chapter {
            chapter_number: 1,
            id: "ch_01".to_string(),
            title: "Chapter 1".to_string(),
            scenes,
        }],
        ..Default::default()
    };

    let event_hub = Arc::new(EventHub::new(1024));
    let render_engine = Arc::new(RenderEngine::new());
    let story_brain = Arc::new(StoryBrainService::new());
    let story_db = Arc::new(StoryDb::new(&settings_dir.join("story_context.db"))?);

    let job_mgr = Arc::new(
        JobManager::new(
            render_engine.clone(),
            tts_service.clone(),
            story_brain.clone(),
            settings_mgr.clone(),
            project_mgr.clone(),
            event_hub.clone(),
        )
        .with_story_db(story_db),
    );

    let mut rx = event_hub.subscribe();
    tokio::spawn(async move {
        let mut last_pct = -1.0;
        while let Ok(evt) = rx.recv().await {
            if evt.event == "job.updated" {
                let msg = evt
                    .data
                    .get("message")
                    .and_then(|v| v.as_str())
                    .unwrap_or("");
                let pct = evt
                    .data
                    .get("progress")
                    .and_then(|v| v.as_f64())
                    .unwrap_or(0.0)
                    * 100.0;
                if (pct - last_pct).abs() >= 5.0 || pct >= 99.9 || pct == 0.0 {
                    last_pct = pct;
                    println!("[TIẾN ĐỘ] {:>5.1}% | {}", pct, msg);
                }
            }
        }
    });

    let render_out_dir = test_dir.join("render");
    let final_mp4 = test_dir.join("output_100_frames.mp4");
    std::fs::create_dir_all(&render_out_dir)?;

    let mut profile = RenderProfile::default();
    profile.output.resolution = "720p".to_string();
    profile.output.fps = 25;
    profile.animation.auto_zoom_enabled = true;

    let start_render = Instant::now();
    let job_res = job_mgr
        .run_full_pipeline(
            Some("job_test_100_frames".to_string()),
            project,
            render_out_dir,
            final_mp4.clone(),
            profile,
            false,
        )
        .await;

    match job_res {
        Ok(job_id) => {
            println!("============================================================");
            println!(
                ">>> HOÀN THÀNH 100 FRAMES TRONG: {:.2?}",
                start_render.elapsed()
            );
            println!(">>> Job ID: {}", job_id);
            println!(">>> Video đầu ra: {:?}", final_mp4);
            if final_mp4.exists() {
                println!(
                    ">>> Dung lượng video: {:.2} MB",
                    (std::fs::metadata(&final_mp4)?.len() as f64) / 1024.0 / 1024.0
                );
            }
            println!("============================================================");
        }
        Err(e) => {
            eprintln!("Lỗi render pipeline: {:?}", e);
        }
    }

    Ok(())
}
