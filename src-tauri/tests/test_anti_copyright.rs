use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use mk_studio_lib::models::{RenderProfile, RenderSettings, Scene};
use mk_studio_lib::render_engine::RenderEngine;
use std::path::PathBuf;

fn get_ffmpeg_bin() -> Option<String> {
    let ffmpeg_bin = FfmpegLocator::locate_ffmpeg();
    let check = mk_studio_lib::process_util::std_cmd(&ffmpeg_bin)
        .arg("-version")
        .output();
    match check {
        Ok(output) if output.status.success() => Some(ffmpeg_bin),
        _ => {
            println!("ffmpeg not executable, skipping");
            None
        }
    }
}

#[test]
fn test_render_anti_copyright_post_processing() {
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

    let input = root_dir.join("test_output/test_original_3frames.mp4");
    if !input.exists() {
        println!("Input test video not found at {:?}, skipping", input);
        return;
    }

    let output = root_dir.join("test_output/test_rust_engine_anticopyright.mp4");
    if output.exists() {
        let _ = std::fs::remove_file(&output);
    }

    let mut profile = RenderProfile::default();
    profile.anti_copyright.enabled = true;
    profile.anti_copyright.preset = "aggressive".to_string();
    profile.anti_copyright.grain_strength = 18;
    profile.anti_copyright.crop_percent = 8;
    profile.anti_copyright.color_shift = true;
    profile.anti_copyright.hue_shift = true;
    profile.anti_copyright.vignette = true;
    profile.anti_copyright.micro_crop = true;
    profile.anti_copyright.flip_horizontal = false;

    let engine = RenderEngine::new();
    let res = engine.apply_post_with_bgm(&ffmpeg_bin, &input, &output, &profile, 1280, 720);

    assert!(res.is_ok(), "apply_post_with_bgm failed: {:?}", res.err());
    assert!(output.exists(), "Output video not found at {:?}", output);
    let meta = std::fs::metadata(&output).expect("Failed to get output metadata");
    assert!(
        meta.len() > 1000,
        "Output video is too small: {} bytes",
        meta.len()
    );
    println!(
        "SUCCESS: Anti-copyright render test passed! Output size: {} bytes",
        meta.len()
    );
}

#[test]
fn test_render_native_engine_subpixel_zoom_blur_and_anticopyright() {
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

    let img_names = ["f827_top.jpg", "f832_top.jpg", "f833_top.jpg"];
    let mut scenes = Vec::new();

    for (idx, name) in img_names.iter().enumerate() {
        let img_path = root_dir.join(name);
        if !img_path.exists() {
            println!("Image not found: {:?}, skipping test", img_path);
            return;
        }
        let mut sc = Scene::default();
        sc.id = format!("scene_{}", idx);
        sc.image_path = img_path.to_string_lossy().to_string();
        sc.duration_sec = 2.0;
        sc.zoom_center = [0.5, 0.5];
        sc.base_zoom = 1.0;
        scenes.push(sc);
    }

    let mut profile = RenderProfile::default();
    profile.animation.auto_zoom_enabled = true;
    profile.animation.zoom_delta_max = 0.12;
    profile.animation.zoom_speed = 1.0;
    profile.output.resolution = "720p".to_string();
    profile.output.fps = 25;
    profile.aspect.ratio = "16:9".to_string();

    // Cấu hình chống bản quyền kèm chạy chữ @maikastudio
    profile.anti_copyright.enabled = true;
    profile.anti_copyright.preset = "medium".to_string();
    profile.anti_copyright.grain_strength = 12;
    profile.anti_copyright.crop_percent = 6;
    profile.anti_copyright.color_shift = true;
    profile.anti_copyright.hue_shift = true;
    profile.anti_copyright.vignette = true;
    profile.anti_copyright.micro_crop = true;
    profile.anti_copyright.running_watermark = true;
    profile.anti_copyright.running_text = "@maikastudio".to_string();
    profile.anti_copyright.running_opacity = 30;
    profile.anti_copyright.watermark_motion = "jump".to_string();
    profile.anti_copyright.overlay_border = true;
    profile.anti_copyright.border_style = "neon_flush".to_string();

    let mut render_settings = RenderSettings::default();
    render_settings.out_w = 1280;
    render_settings.out_h = 720;
    render_settings.fps = 25;

    let engine = RenderEngine::new();
    let encoder = FfmpegLocator::detect_best_encoder(&ffmpeg_bin, "auto");
    println!("Using encoder: {}", encoder);

    let seg_dir = root_dir.join("test_output/native_segments");
    std::fs::create_dir_all(&seg_dir).unwrap();

    let mut segment_paths = Vec::new();
    for (i, sc) in scenes.iter().enumerate() {
        let seg_mp4 = seg_dir.join(format!("native_seg_{}.mp4", i));
        let res = engine.render_scene(
            sc,
            &render_settings,
            &ffmpeg_bin,
            &encoder,
            &profile,
            &[],
            &seg_mp4,
            root_dir,
        );
        assert!(
            res.is_ok(),
            "render_scene failed for scene {}: {:?}",
            i,
            res.err()
        );
        assert!(seg_mp4.exists(), "Segment {} does not exist", i);
        segment_paths.push(seg_mp4);
    }

    // Ghép các segment lại bằng engine.concat_segments
    let raw_concat_mp4 = root_dir.join("test_output/native_concat_raw.mp4");
    let concat_res = engine.concat_segments(&segment_paths, &ffmpeg_bin, &raw_concat_mp4, None, None);
    assert!(
        concat_res.is_ok(),
        "concat_segments failed: {:?}",
        concat_res.err()
    );

    // Áp dụng hậu kỳ lách bản quyền
    let final_mp4 = root_dir.join("test_output/test_native_engine_full.mp4");
    let post_res = engine.apply_post_with_bgm(
        &ffmpeg_bin,
        &raw_concat_mp4,
        &final_mp4,
        &profile,
        1280,
        720,
    );
    assert!(
        post_res.is_ok(),
        "apply_post_with_bgm failed: {:?}",
        post_res.err()
    );
    assert!(final_mp4.exists(), "Final mp4 not found!");
    let final_meta = std::fs::metadata(&final_mp4).unwrap();
    println!(
        "SUCCESS: Native MK Studio Render Engine test completed! Final video: {:?} ({} bytes)",
        final_mp4,
        final_meta.len()
    );
}

#[test]
fn test_forced_fallback_concat() {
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

    let seg_dir = root_dir.join("test_output/concat_test");
    std::fs::create_dir_all(&seg_dir).unwrap();

    let seg1 = seg_dir.join("seg_small.mp4");
    let seg2 = seg_dir.join("seg2.mp4");
    if !seg1.exists() || !seg2.exists() {
        println!("Test segments missing, skipping");
        return;
    }

    let engine = RenderEngine::new();
    let out_mp4 = seg_dir.join("test_forced_fallback_out.mp4");
    let res = engine.concat_segments(&[seg1, seg2], &ffmpeg_bin, &out_mp4, None, None);
    println!("Forced fallback concat result: {:?}", res);
    assert!(
        res.is_ok(),
        "concat_segments forced fallback failed: {:?}",
        res.err()
    );
}

#[test]
fn test_render_overlay_video_chromakey() {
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

    let test_dir = root_dir.join("test_output/overlay_test");
    std::fs::create_dir_all(&test_dir).unwrap();

    let input = test_dir.join("base_video_5s.mp4");
    let output = test_dir.join("output_overlay_chromakey.mp4");
    if output.exists() {
        let _ = std::fs::remove_file(&output);
    }

    // Tạo video nền 5 giây nếu chưa có
    if !input.exists() {
        let gen = mk_studio_lib::process_util::std_cmd(&ffmpeg_bin)
            .args([
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=1280x720:rate=30",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=48000:cl=stereo",
                "-t",
                "5",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                input.to_str().unwrap(),
            ])
            .status();
        assert!(
            gen.is_ok() && gen.unwrap().success(),
            "Failed to generate test base video"
        );
    }

    let mut profile = RenderProfile::default();
    profile.anti_copyright.enabled = true;
    profile.anti_copyright.overlay_video = true;
    // Kiểm tra tính năng nhúng sẵn mặc định (builtin:bubbles) trích xuất tự động
    profile.anti_copyright.overlay_video_path = "builtin:bubbles".to_string();
    profile.anti_copyright.overlay_video_speed = 1.2;
    profile.anti_copyright.overlay_video_chromakey = "#2BBF80".to_string();
    profile.anti_copyright.overlay_video_opacity = 100;

    let engine = RenderEngine::new();
    let res = engine.apply_post_with_bgm(&ffmpeg_bin, &input, &output, &profile, 1280, 720);

    assert!(
        res.is_ok(),
        "apply_post_with_bgm with overlay video failed: {:?}",
        res.err()
    );
    assert!(output.exists(), "Output video not found at {:?}", output);
    let meta = std::fs::metadata(&output).expect("Failed to get output metadata");
    assert!(
        meta.len() > 10000,
        "Output video is too small: {} bytes",
        meta.len()
    );
    println!(
        "SUCCESS: Embedded overlay video chromakey test passed! Output: {:?} ({} bytes)",
        output,
        meta.len()
    );
}
