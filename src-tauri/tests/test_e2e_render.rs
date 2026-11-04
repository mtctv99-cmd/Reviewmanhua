use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use mk_studio_lib::models::{RenderProfile, RenderSettings, Scene};
use mk_studio_lib::render_engine::RenderEngine;
use std::path::PathBuf;

fn get_ffmpeg_bin() -> Option<String> {
    let manifest_dir = std::env::var("CARGO_MANIFEST_DIR").unwrap_or_else(|_| ".".to_string());
    let candidate = PathBuf::from(manifest_dir).join("bin").join("ffmpeg.exe");
    if candidate.exists() {
        return Some(candidate.to_string_lossy().to_string());
    }
    None
}

#[test]
fn test_render_engine_init() {
    let _engine = RenderEngine::new();
    let settings = RenderSettings::default();
    let profile = RenderProfile::default();
    let scene = Scene::default();

    assert_eq!(settings.fps, 30);
    assert_eq!(profile.output.resolution, "1080p");
    assert_eq!(scene.duration_sec, 3.0);
}

#[test]
fn test_e2e_full_render_and_concat_pipeline() {
    let ffmpeg_bin = match get_ffmpeg_bin() {
        Some(b) => b,
        None => {
            println!("ffmpeg binary not found in bin/, skipping test_e2e_full_render_and_concat_pipeline");
            return;
        }
    };

    let base_dir = std::env::var("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    let root_dir = base_dir.parent().unwrap_or(&base_dir);

    let test_dir = root_dir.join("test_output/e2e_render_pipeline");
    std::fs::create_dir_all(&test_dir).unwrap();

    let engine = RenderEngine::new();
    let render_settings = RenderSettings::default();
    let mut profile = RenderProfile::default();
    profile.output.resolution = "720p".to_string();

    // 1. Tạo 3 frame ảnh giả lập với màu sắc khác nhau
    let mut scenes = Vec::new();
    for i in 0..3 {
        let img_path = test_dir.join(format!("frame_{:02}.jpg", i));
        let img = image::RgbImage::from_fn(1280, 720, |x, y| {
            let r = ((x / 5 + i * 50) % 256) as u8;
            let g = ((y / 5 + i * 80) % 256) as u8;
            let b = 150u8;
            image::Rgb([r, g, b])
        });
        img.save(&img_path).unwrap();

        // 2. Tạo file âm thanh giả lập 2s cho mỗi scene
        let audio_path = test_dir.join(format!("audio_{:02}.aac", i));
        let _ = mk_studio_lib::process_util::std_cmd(&ffmpeg_bin)
            .args([
                "-y",
                "-f",
                "lavfi",
                "-i",
                &format!(
                    "sine=frequency={}:duration=2:sample_rate=48000",
                    300 + i * 150
                ),
                "-c:a",
                "aac",
                audio_path.to_str().unwrap(),
            ])
            .status();

        scenes.push(Scene {
            id: format!("scene_{}", i),
            image_path: img_path.to_string_lossy().to_string(),
            duration_sec: 2.0,
            narration_text: format!("Lời dẫn tự động cho frame {}", i + 1),
            audio_path: Some(audio_path.to_string_lossy().to_string()),
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        });
    }

    // 3. Render 2 chunk độc lập
    let chunk1_path = test_dir.join("chunk_00000.mp4");
    let chunk2_path = test_dir.join("chunk_00001.mp4");
    if chunk1_path.exists() {
        let _ = std::fs::remove_file(&chunk1_path);
    }
    if chunk2_path.exists() {
        let _ = std::fs::remove_file(&chunk2_path);
    }

    let chunk1_scenes = &scenes[0..2];
    let chunk2_scenes = &scenes[2..3];

    let r1 = engine.render_chunk_single_pass(
        chunk1_scenes,
        &render_settings,
        &ffmpeg_bin,
        "libx264",
        &profile,
        &[],
        &chunk1_path,
        &test_dir,
        None,
        None,
    );
    assert!(r1.is_ok(), "Chunk 1 render phải thành công: {:?}", r1);
    assert!(chunk1_path.exists(), "Chunk 1 MP4 phải tồn tại");

    let r2 = engine.render_chunk_single_pass(
        chunk2_scenes,
        &render_settings,
        &ffmpeg_bin,
        "libx264",
        &profile,
        &[],
        &chunk2_path,
        &test_dir,
        None,
        None,
    );
    assert!(r2.is_ok(), "Chunk 2 render phải thành công: {:?}", r2);
    assert!(chunk2_path.exists(), "Chunk 2 MP4 phải tồn tại");

    // 4. Ghép nối 2 chunk thành video hoàn chỉnh
    let final_mp4 = test_dir.join("e2e_final_output.mp4");
    if final_mp4.exists() {
        let _ = std::fs::remove_file(&final_mp4);
    }

    let concat_res = engine.concat_segments(&[chunk1_path, chunk2_path], &ffmpeg_bin, &final_mp4, None, None);
    assert!(
        concat_res.is_ok(),
        "Concat video phải thành công: {:?}",
        concat_res
    );
    assert!(final_mp4.exists(), "Final MP4 phải tồn tại");

    let file_sz = std::fs::metadata(&final_mp4).unwrap().len();
    assert!(
        file_sz > 50_000,
        "Final MP4 kích thước phải > 50KB, thực tế: {} bytes",
        file_sz
    );

    // 5. Kiểm tra metadata bằng probe
    let meta = FfmpegLocator::probe_media_meta(&ffmpeg_bin, &final_mp4);
    assert!(meta.video.is_some(), "Final video phải có video stream");
    assert!(meta.audio.is_some(), "Final video phải có audio stream");
    let v_meta = meta.video.as_ref().unwrap();
    assert_eq!(
        v_meta.width, 1280,
        "Độ phân giải chiều rộng phải là 1280, thực tế: {}",
        v_meta.width
    );
    assert_eq!(
        v_meta.height, 720,
        "Độ phân giải chiều cao phải là 720, thực tế: {}",
        v_meta.height
    );
    println!(
        ">>> Test e2e render pipeline hoàn tất thành công! Final MP4: {} bytes, {}x{}",
        file_sz, v_meta.width, v_meta.height
    );
}
