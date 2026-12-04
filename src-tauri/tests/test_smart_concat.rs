use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use mk_studio_lib::process_util;
use mk_studio_lib::render_engine::RenderEngine;
use std::path::{Path, PathBuf};

fn get_ffmpeg_bin() -> Option<String> {
    let base_dir = std::env::var("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    let root_dir = base_dir.parent().unwrap_or(&base_dir);
    let bin_ffmpeg = root_dir.join("bin/ffmpeg.exe");
    if bin_ffmpeg.exists() {
        return Some(bin_ffmpeg.to_string_lossy().to_string());
    }
    let loc = FfmpegLocator::locate_ffmpeg();
    if loc != "ffmpeg" && Path::new(&loc).exists() {
        return Some(loc);
    }
    None
}

fn assert_concat_output(ffmpeg: &str, path: &Path, width: u32, height: u32, frames: u64) {
    let ffprobe = Path::new(ffmpeg).with_file_name("ffprobe.exe");
    let probe = process_util::std_cmd(ffprobe.to_str().unwrap())
        .args([
            "-v",
            "error",
            "-count_frames",
            "-show_streams",
            "-show_packets",
            "-of",
            "json",
            path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(probe.status.success());
    let data: serde_json::Value = serde_json::from_slice(&probe.stdout).unwrap();
    let streams = data["streams"].as_array().unwrap();
    let video = streams.iter().find(|s| s["codec_type"] == "video").unwrap();
    let audio = streams
        .iter()
        .find(|s| s["codec_type"] == "audio")
        .expect("Mất audio sau concat");
    assert_eq!(video["width"], width);
    assert_eq!(video["height"], height);
    assert_eq!(video["r_frame_rate"], "25/1");
    assert_eq!(video["avg_frame_rate"], "25/1");
    assert_eq!(
        video["nb_read_frames"]
            .as_str()
            .unwrap()
            .parse::<u64>()
            .unwrap(),
        frames
    );
    assert_eq!(audio["sample_rate"], "48000");
    assert_eq!(audio["channels"], 2);
    let index = video["index"].as_u64().unwrap();
    let mut pts: Vec<f64> = data["packets"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|p| p["stream_index"].as_u64() == Some(index))
        .map(|p| p["pts_time"].as_str().unwrap().parse().unwrap())
        .collect();
    pts.sort_by(|a, b| a.partial_cmp(b).unwrap());
    for pair in pts.windows(2) {
        assert!(
            (pair[1] - pair[0] - 0.04).abs() < 0.001,
            "Timestamp lệch tại biên chunk: {:?}",
            pair
        );
    }
    let audio_index = audio["index"].as_u64().unwrap();
    let dts: Vec<f64> = data["packets"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|p| p["stream_index"].as_u64() == Some(audio_index))
        .map(|p| p["dts_time"].as_str().unwrap().parse().unwrap())
        .collect();
    assert!(
        dts.windows(2).all(|p| p[1] > p[0]),
        "Audio DTS không tăng đều"
    );
    assert!(
        dts.windows(2)
            .all(|p| (p[1] - p[0] - 1024.0 / 48000.0).abs() < 0.001),
        "AAC packet chồng timestamp tại điểm nối"
    );
    let video_end = pts.last().unwrap() + 0.04;
    let audio_end = dts.last().unwrap() + 1024.0 / 48000.0;
    assert!(
        (audio_end - video_end).abs() < 0.05,
        "Audio/video lệch thời lượng"
    );
    let decoded = process_util::std_cmd(ffmpeg)
        .args([
            "-v",
            "error",
            "-xerror",
            "-i",
            path.to_str().unwrap(),
            "-f",
            "null",
            "-",
        ])
        .output()
        .unwrap();
    assert!(
        decoded.status.success(),
        "Decode lỗi: {}",
        String::from_utf8_lossy(&decoded.stderr)
    );
}

#[test]
fn test_smart_concat_scenarios() {
    let _ = env_logger::builder()
        .is_test(true)
        .filter_level(log::LevelFilter::Debug)
        .try_init();

    let ffmpeg_bin = match get_ffmpeg_bin() {
        Some(b) => b,
        None => {
            println!("FFmpeg not found, skipping test");
            return;
        }
    };

    let base_dir = std::env::var("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    let root_dir = base_dir.parent().unwrap_or(&base_dir);
    let test_dir = root_dir.join("test_output/smart_concat_test");
    let _ = std::fs::remove_dir_all(&test_dir);
    std::fs::create_dir_all(&test_dir).unwrap();

    let engine = RenderEngine::new();

    // 1. Tạo 3 chunks chuẩn 1280x720 25fps AAC 48k stereo (1 giây mỗi clip)
    let mut chunk_paths = Vec::new();
    for i in 0..3 {
        let chunk_p = test_dir.join(format!("chunk_{}.mp4", i));
        let status = process_util::std_cmd(&ffmpeg_bin)
            .args([
                "-y",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=1280x720:rate=25",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1:sample_rate=48000",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-bf",
                "0",
                "-g",
                "48",
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                chunk_p.to_str().unwrap(),
            ])
            .status()
            .unwrap();
        assert!(status.success(), "Failed to create chunk {}", i);
        chunk_paths.push(chunk_p);
    }

    // SCENARIO 1: Ghép các chunk cùng định dạng -> Pass 1 (-c copy trực tiếp)
    let out_pass1 = test_dir.join("out_pass1_direct_copy.mp4");
    let t0 = std::time::Instant::now();
    let res1 = engine.concat_segments(&chunk_paths, &ffmpeg_bin, &out_pass1, None, None);
    let dur1 = t0.elapsed();
    assert!(res1.is_ok(), "Pass 1 direct copy failed: {:?}", res1.err());
    assert!(out_pass1.exists(), "out_pass1 does not exist");
    assert_concat_output(&ffmpeg_bin, &out_pass1, 1280, 720, 75);
    println!(
        "SUCCESS Scenario 1: Direct -c copy concat completed in {:.3}s",
        dur1.as_secs_f32()
    );

    // 2. Tạo 1 clip intro lệch kích thước: 640x360 25fps KHÔNG audio (1 giây)
    let intro_odd = test_dir.join("intro_odd.mp4");
    let st = process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=640x360:rate=25",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            intro_odd.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(st.success(), "Failed to create intro_odd");

    // 3. Tạo 1 clip outro đúng kích thước 1280x720 nhưng KHÔNG audio (1 giây)
    let outro_no_audio = test_dir.join("outro_no_audio.mp4");
    let st2 = process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=1280x720:rate=25",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            outro_no_audio.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(st2.success(), "Failed to create outro_no_audio");

    // SCENARIO 2: Danh sách gồm [intro_odd, chunk_0, chunk_1, chunk_2, outro_no_audio]
    // 3 chunks chuẩn + 1 intro lệch kích thước + 1 outro thiếu audio
    // Engine tự phát hiện 1280x720 là dominant -> Chuẩn hóa intro_odd và outro_no_audio -> Ghép -c copy toàn bộ!
    let mixed_list = vec![
        intro_odd.clone(),
        chunk_paths[0].clone(),
        chunk_paths[1].clone(),
        chunk_paths[2].clone(),
        outro_no_audio.clone(),
    ];
    let out_pass2 = test_dir.join("out_pass2_smart_normalize.mp4");
    let t0 = std::time::Instant::now();
    let res2 = engine.concat_segments(&mixed_list, &ffmpeg_bin, &out_pass2, None, None);
    let dur2 = t0.elapsed();
    assert!(
        res2.is_ok(),
        "Pass 2 smart normalize concat failed: {:?}",
        res2.err()
    );
    assert!(out_pass2.exists(), "out_pass2 does not exist");
    let dur_sec = FfmpegLocator::probe_video_duration(&ffmpeg_bin, &out_pass2);
    println!(
        "SUCCESS Scenario 2: Smart normalize + stream copy concat completed in {:.3}s (video duration: {:.1}s)",
        dur2.as_secs_f32(), dur_sec
    );
    // Tổng 5 clips mỗi clip 1s => video ~5s
    assert!(
        dur_sec >= 4.5 && dur_sec <= 5.5,
        "Expected ~5s, got {:.2}s",
        dur_sec
    );
    assert_concat_output(&ffmpeg_bin, &out_pass2, 1280, 720, 125);

    // SCENARIO 3: Hai nhóm bằng nhau: chọn kích thước lớn hơn làm chuẩn.
    // 2 clips format A (640x360), 2 clips format B (1280x720)
    let intro_odd_2 = test_dir.join("intro_odd_2.mp4");
    std::fs::copy(&intro_odd, &intro_odd_2).unwrap();
    let contiguous_list = vec![
        intro_odd.clone(),
        intro_odd_2.clone(),
        chunk_paths[0].clone(),
        chunk_paths[1].clone(),
    ];
    let out_pass3 = test_dir.join("out_pass3_contiguous_runs.mp4");
    let t0 = std::time::Instant::now();
    let res3 = engine.concat_segments(&contiguous_list, &ffmpeg_bin, &out_pass3, None, None);
    let dur3 = t0.elapsed();
    assert!(
        res3.is_ok(),
        "Pass 3 contiguous runs concat failed: {:?}",
        res3.err()
    );
    assert!(out_pass3.exists(), "out_pass3 does not exist");
    let dur_sec3 = FfmpegLocator::probe_video_duration(&ffmpeg_bin, &out_pass3);
    println!(
        "SUCCESS Scenario 3: Contiguous runs concat completed in {:.3}s (video duration: {:.1}s)",
        dur3.as_secs_f32(),
        dur_sec3
    );
    assert!(
        dur_sec3 >= 3.5 && dur_sec3 <= 4.5,
        "Expected ~4s, got {:.2}s",
        dur_sec3
    );
    assert_concat_output(&ffmpeg_bin, &out_pass3, 1280, 720, 100);

    // SCENARIO 4: Chỉ hai clip lệch chuẩn vẫn normalize chọn lọc.
    // Clip 1: 640x360 (không audio), Clip 2: 1280x720 (có audio)
    // Chuẩn hóa intro về 720p và bù audio, giữ nguyên video của chunk chuẩn.
    let non_dominant_list = vec![intro_odd.clone(), chunk_paths[0].clone()];
    let out_pass4 = test_dir.join("out_pass4_fallback_reencode.mp4");
    let t0 = std::time::Instant::now();
    let res4 = engine.concat_segments(&non_dominant_list, &ffmpeg_bin, &out_pass4, None, None);
    let dur4 = t0.elapsed();
    assert!(
        res4.is_ok(),
        "Pass 4 fallback reencode failed: {:?}",
        res4.err()
    );
    assert!(out_pass4.exists(), "out_pass4 does not exist");
    let dur_sec4 = FfmpegLocator::probe_video_duration(&ffmpeg_bin, &out_pass4);
    println!(
        "SUCCESS Scenario 4: Fallback Re-encode concat completed in {:.3}s (video duration: {:.1}s)",
        dur4.as_secs_f32(), dur_sec4
    );
    assert!(
        dur_sec4 >= 1.5 && dur_sec4 <= 2.5,
        "Expected ~2s, got {:.2}s",
        dur_sec4
    );
    assert_concat_output(&ffmpeg_bin, &out_pass4, 1280, 720, 50);

    // Cùng hình/FPS nhưng khác time base: không được copy trực tiếp.
    let clock_path = test_dir.join("different_clock.mp4");
    let remux = process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y",
            "-nostdin",
            "-v",
            "error",
            "-i",
            chunk_paths[0].to_str().unwrap(),
            "-c",
            "copy",
            "-video_track_timescale",
            "90000",
            clock_path.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(remux.success());
    let clock_out = test_dir.join("normalized_clock.mp4");
    engine
        .concat_segments(
            &[chunk_paths[0].clone(), clock_path],
            &ffmpeg_bin,
            &clock_out,
            None,
            None,
        )
        .unwrap();
    assert_concat_output(&ffmpeg_bin, &clock_out, 1280, 720, 50);

    let fps_path = test_dir.join("different_fps.mp4");
    let fps_status = process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y",
            "-nostdin",
            "-v",
            "error",
            "-i",
            chunk_paths[0].to_str().unwrap(),
            "-vf",
            "fps=30",
            "-c:v",
            "libx264",
            "-c:a",
            "copy",
            fps_path.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(fps_status.success());
    let fps_out = test_dir.join("normalized_fps.mp4");
    engine
        .concat_segments(
            &[chunk_paths[0].clone(), chunk_paths[1].clone(), fps_path],
            &ffmpeg_bin,
            &fps_out,
            None,
            None,
        )
        .unwrap();
    assert_concat_output(&ffmpeg_bin, &fps_out, 1280, 720, 75);

    let mono_intro = test_dir.join("mono_intro.mp4");
    let mono_status = process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y",
            "-nostdin",
            "-v",
            "error",
            "-i",
            chunk_paths[0].to_str().unwrap(),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "1",
            mono_intro.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(mono_status.success());
    let mono_out = test_dir.join("normalized_mono_intro.mp4");
    engine
        .concat_segments(
            &[mono_intro, chunk_paths[0].clone(), chunk_paths[1].clone()],
            &ffmpeg_bin,
            &mono_out,
            None,
            None,
        )
        .unwrap();
    assert_concat_output(&ffmpeg_bin, &mono_out, 1280, 720, 75);

    // Chunk thật của app: AAC priming không được kéo dài frame đầu mỗi chunk.
    let image_path = test_dir.join("static.png");
    image::RgbImage::from_pixel(1280, 720, image::Rgb([80, 120, 160]))
        .save(&image_path)
        .unwrap();
    let scene = mk_studio_lib::models::Scene {
        image_path: image_path.to_string_lossy().into_owned(),
        duration_sec: 0.2,
        ..Default::default()
    };
    let mut profile = mk_studio_lib::models::RenderProfile::default();
    profile.output.fps = 25;
    profile.animation.auto_zoom_enabled = false;
    profile.audio.frame_silence_seconds = 0.0;
    let chunk = test_dir.join("native_chunk.mp4");
    engine
        .render_chunk_single_pass(
            &[scene.clone()],
            &Default::default(),
            &ffmpeg_bin,
            "libx264",
            &profile,
            &[],
            &chunk,
            &test_dir,
            None,
            None,
        )
        .unwrap();
    let joined = test_dir.join("native_chunks_joined.mp4");
    engine
        .concat_segments(&vec![chunk; 20], &ffmpeg_bin, &joined, None, None)
        .unwrap();
    assert_concat_output(&ffmpeg_bin, &joined, 1280, 720, 100);
    let encoder = FfmpegLocator::detect_best_encoder(&ffmpeg_bin, "auto");
    if encoder != "libx264" {
        let hw_chunk = test_dir.join("native_hw_chunk.mp4");
        engine
            .render_chunk_single_pass(
                &[scene],
                &Default::default(),
                &ffmpeg_bin,
                &encoder,
                &profile,
                &[],
                &hw_chunk,
                &test_dir,
                None,
                None,
            )
            .unwrap();
        let hw_joined = test_dir.join("native_hw_chunks_joined.mp4");
        engine
            .concat_segments(&vec![hw_chunk; 20], &ffmpeg_bin, &hw_joined, None, None)
            .unwrap();
        assert_concat_output(&ffmpeg_bin, &hw_joined, 1280, 720, 100);
    }
}
