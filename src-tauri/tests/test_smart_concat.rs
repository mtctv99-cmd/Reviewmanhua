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

#[test]
fn test_smart_concat_scenarios() {
    let _ = env_logger::builder().is_test(true).filter_level(log::LevelFilter::Debug).try_init();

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
                "-y", "-nostdin",
                "-f", "lavfi", "-i", "testsrc=duration=1:size=1280x720:rate=25",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=1:sample_rate=48000",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "48000", "-ac", "2",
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
    let res1 = engine.concat_segments(&chunk_paths, &ffmpeg_bin, &out_pass1);
    let dur1 = t0.elapsed();
    assert!(res1.is_ok(), "Pass 1 direct copy failed: {:?}", res1.err());
    assert!(out_pass1.exists(), "out_pass1 does not exist");
    println!("SUCCESS Scenario 1: Direct -c copy concat completed in {:.3}s", dur1.as_secs_f32());

    // 2. Tạo 1 clip intro lệch kích thước: 640x360 25fps KHÔNG audio (1 giây)
    let intro_odd = test_dir.join("intro_odd.mp4");
    let st = process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y", "-nostdin",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=640x360:rate=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an",
            intro_odd.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(st.success(), "Failed to create intro_odd");

    // 3. Tạo 1 clip outro đúng kích thước 1280x720 nhưng KHÔNG audio (1 giây)
    let outro_no_audio = test_dir.join("outro_no_audio.mp4");
    let st2 = process_util::std_cmd(&ffmpeg_bin)
        .args([
            "-y", "-nostdin",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=1280x720:rate=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an",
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
    let res2 = engine.concat_segments(&mixed_list, &ffmpeg_bin, &out_pass2);
    let dur2 = t0.elapsed();
    assert!(res2.is_ok(), "Pass 2 smart normalize concat failed: {:?}", res2.err());
    assert!(out_pass2.exists(), "out_pass2 does not exist");
    let dur_sec = FfmpegLocator::probe_video_duration(&ffmpeg_bin, &out_pass2);
    println!(
        "SUCCESS Scenario 2: Smart normalize + stream copy concat completed in {:.3}s (video duration: {:.1}s)",
        dur2.as_secs_f32(), dur_sec
    );
    // Tổng 5 clips mỗi clip 1s => video ~5s
    assert!(dur_sec >= 4.5 && dur_sec <= 5.5, "Expected ~5s, got {:.2}s", dur_sec);

    // SCENARIO 3: Quét chuỗi liền mạch (Pass 3 compact contiguous runs)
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
    let res3 = engine.concat_segments(&contiguous_list, &ffmpeg_bin, &out_pass3);
    let dur3 = t0.elapsed();
    assert!(res3.is_ok(), "Pass 3 contiguous runs concat failed: {:?}", res3.err());
    assert!(out_pass3.exists(), "out_pass3 does not exist");
    let dur_sec3 = FfmpegLocator::probe_video_duration(&ffmpeg_bin, &out_pass3);
    println!(
        "SUCCESS Scenario 3: Contiguous runs concat completed in {:.3}s (video duration: {:.1}s)",
        dur3.as_secs_f32(), dur_sec3
    );
    assert!(dur_sec3 >= 3.5 && dur_sec3 <= 4.5, "Expected ~4s, got {:.2}s", dur_sec3);

    // SCENARIO 4: Hai clip khác hẳn nhau và không có dominant format (>50%)
    // Clip 1: 640x360 (không audio), Clip 2: 1280x720 (có audio)
    // Pass 1 không khớp, Pass 2 không đạt dominant >50%, Pass 3 giữ nguyên 2 segments -> Fallback Pass 4 (Re-encode Demuxer)
    let non_dominant_list = vec![
        intro_odd.clone(),
        chunk_paths[0].clone(),
    ];
    let out_pass4 = test_dir.join("out_pass4_fallback_reencode.mp4");
    let t0 = std::time::Instant::now();
    let res4 = engine.concat_segments(&non_dominant_list, &ffmpeg_bin, &out_pass4);
    let dur4 = t0.elapsed();
    assert!(res4.is_ok(), "Pass 4 fallback reencode failed: {:?}", res4.err());
    assert!(out_pass4.exists(), "out_pass4 does not exist");
    let dur_sec4 = FfmpegLocator::probe_video_duration(&ffmpeg_bin, &out_pass4);
    println!(
        "SUCCESS Scenario 4: Fallback Re-encode concat completed in {:.3}s (video duration: {:.1}s)",
        dur4.as_secs_f32(), dur_sec4
    );
    assert!(dur_sec4 >= 1.5 && dur_sec4 <= 2.5, "Expected ~2s, got {:.2}s", dur_sec4);
}

