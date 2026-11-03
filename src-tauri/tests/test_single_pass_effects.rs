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
fn test_render_chunk_single_pass_all_effects() {
    let ffmpeg_bin = match get_ffmpeg_bin() {
        Some(b) => b,
        None => {
            println!("ffmpeg not executable, skipping");
            return;
        }
    };

    let base_dir = std::env::var("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    let root_dir = base_dir.parent().unwrap_or(&base_dir);

    let test_dir = root_dir.join("test_output/single_pass_test");
    std::fs::create_dir_all(&test_dir).unwrap();

    let out_chunk = test_dir.join("chunk_00000.mp4");
    if out_chunk.exists() {
        let _ = std::fs::remove_file(&out_chunk);
    }

    // Tạo ảnh giả lập
    let img_path = test_dir.join("test_frame.jpg");
    if !img_path.exists() {
        let img = image::RgbImage::from_fn(640, 360, |x, y| {
            image::Rgb([(x % 256) as u8, (y % 256) as u8, 128])
        });
        img.save(&img_path).unwrap();
    }

    // Tạo audio giả lập
    let audio_path = test_dir.join("test_audio.aac");
    if !audio_path.exists() {
        let _ = mk_studio_lib::process_util::std_cmd(&ffmpeg_bin)
            .args([
                "-y",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=48000:cl=stereo",
                "-t",
                "2",
                "-c:a",
                "aac",
                audio_path.to_str().unwrap(),
            ])
            .status();
    }

    let scenes = vec![Scene {
        id: "sc_1".to_string(),
        image_path: img_path.to_string_lossy().to_string(),
        duration_sec: 2.0,
        narration_text: "Hello test scene".to_string(),
        audio_path: Some(audio_path.to_string_lossy().to_string()),
        zoom_center: [0.5, 0.5],
        base_zoom: 1.0,
        ..Default::default()
    }];

    let render_settings = RenderSettings::default();
    let mut profile = RenderProfile::default();
    profile.logo.enabled = true;
    profile.logo.file_path = "G:/My Drive/YTB/ISEKAI.png".to_string();
    profile.logo.position = "tr".to_string();
    profile.logo.max_width_pct = 12.0;

    profile.anti_copyright.enabled = true;
    profile.anti_copyright.preset = "aggressive".to_string();
    profile.anti_copyright.grain_strength = 18;
    profile.anti_copyright.crop_percent = 8;
    profile.anti_copyright.flip_horizontal = true;
    profile.anti_copyright.micro_crop = true;
    profile.anti_copyright.color_shift = true;
    profile.anti_copyright.hue_shift = true;
    profile.anti_copyright.vignette = true;
    profile.anti_copyright.running_watermark = true;
    profile.anti_copyright.running_text = "@maikastudio".to_string();
    profile.anti_copyright.overlay_border = true;
    profile.anti_copyright.border_style = "neon_flush".to_string();
    profile.anti_copyright.overlay_video = true;
    profile.anti_copyright.overlay_video_path = "builtin:bubbles".to_string();
    profile.anti_copyright.overlay_video_speed = 1.2;
    profile.anti_copyright.overlay_video_chromakey = "#2BBF80".to_string();
    profile.anti_copyright.overlay_video_opacity = 100;

    let engine = RenderEngine::new();
    let res = engine.render_chunk_single_pass(
        &scenes,
        &render_settings,
        &ffmpeg_bin,
        "h264_qsv",
        &profile,
        &[],
        &out_chunk,
        &test_dir,
        None,
        None,
    );

    println!("render_chunk_single_pass result: {:?}", res);
    assert!(
        res.is_ok(),
        "render_chunk_single_pass failed: {:?}",
        res.err()
    );
    assert!(out_chunk.exists(), "Chunk mp4 does not exist");
    let meta = std::fs::metadata(&out_chunk).unwrap();
    println!("SUCCESS: chunk created with size {} bytes", meta.len());
    assert!(meta.len() > 10000, "Chunk mp4 too small");
}

#[test]
fn test_render_5s_preview_cat_bubbles_8pct() {
    let ffmpeg_bin = match get_ffmpeg_bin() {
        Some(b) => b,
        None => {
            println!("ffmpeg not executable, skipping");
            return;
        }
    };

    let base_dir = std::env::var("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    let root_dir = base_dir.parent().unwrap_or(&base_dir);

    let test_dir = root_dir.join("test_output");
    std::fs::create_dir_all(&test_dir).unwrap();

    let out_video = test_dir.join("preview_5s_cat_bubbles.mp4");
    if out_video.exists() {
        let _ = std::fs::remove_file(&out_video);
    }

    // Ảnh nguồn thực tế đã dọn sạch
    let img_path = test_dir.join("pure_clean_frame.jpg");
    if !img_path.exists() {
        let img = image::RgbImage::from_fn(1280, 720, |x, y| {
            image::Rgb([(x % 256) as u8, (y % 256) as u8, 128])
        });
        img.save(&img_path).unwrap();
    }

    // Audio giả lập 5s
    let audio_path = test_dir.join("test_audio_5s.aac");
    let _ = mk_studio_lib::process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            "5",
            "-c:a",
            "aac",
            audio_path.to_str().unwrap(),
        ])
        .status();

    let scenes = vec![Scene {
        id: "sc_preview".to_string(),
        image_path: img_path.to_string_lossy().to_string(),
        duration_sec: 5.0,
        narration_text: "Preview 5s bong bóng 8%".to_string(),
        audio_path: Some(audio_path.to_string_lossy().to_string()),
        zoom_center: [0.5, 0.5],
        base_zoom: 1.0,
        ..Default::default()
    }];

    let mut render_settings = RenderSettings::default();
    render_settings.out_w = 1280;
    render_settings.out_h = 720;
    render_settings.fps = 30;

    let mut profile = RenderProfile::default();
    profile.logo.enabled = true;
    profile.logo.file_path = "G:/My Drive/YTB/ISEKAI.png".to_string();
    profile.logo.position = "tr".to_string();
    profile.logo.max_width_pct = 8.0;
    profile.logo.margin_px = 8;

    profile.anti_copyright.enabled = true;
    profile.anti_copyright.preset = "aggressive".to_string();
    profile.anti_copyright.grain_strength = 0;
    profile.anti_copyright.crop_percent = 8;
    profile.anti_copyright.flip_horizontal = true;
    profile.anti_copyright.micro_crop = true;
    profile.anti_copyright.color_shift = true;
    profile.anti_copyright.hue_shift = true;
    profile.anti_copyright.vignette = true;
    profile.anti_copyright.running_watermark = true;
    profile.anti_copyright.running_text = "@maikastudio".to_string();
    profile.anti_copyright.overlay_border = false;
    profile.anti_copyright.border_style = "none".to_string();
    profile.anti_copyright.overlay_video = true;
    profile.anti_copyright.overlay_video_path = "builtin:bubbles".to_string();
    profile.anti_copyright.overlay_video_speed = 1.0;
    profile.anti_copyright.overlay_video_chromakey = "#2BBF80".to_string();
    // Simulate old saved profile from another machine; renderer must still force 8%.
    profile.anti_copyright.overlay_video_opacity = 100;

    let engine = RenderEngine::new();
    let res = engine.render_chunk_single_pass(
        &scenes,
        &render_settings,
        &ffmpeg_bin,
        "libx264",
        &profile,
        &[],
        &out_video,
        &test_dir,
        None,
        None,
    );

    println!("render_5s_preview result: {:?}", res);
    assert!(res.is_ok(), "render_5s_preview failed: {:?}", res.err());
    assert!(out_video.exists(), "Preview video does not exist");
    let meta = std::fs::metadata(&out_video).unwrap();
    println!("SUCCESS: 5s preview video created: {} bytes", meta.len());
    assert!(meta.len() > 10000, "Video too small");
}
