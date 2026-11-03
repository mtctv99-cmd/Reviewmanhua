use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use mk_studio_lib::models::{RenderProfile, RenderSettings, Scene};
use mk_studio_lib::render_engine::RenderEngine;
use std::path::PathBuf;
use std::time::Instant;

fn get_comic_frames(root: &std::path::Path) -> Vec<PathBuf> {
    let mut frames = Vec::new();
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
    for c in candidates {
        let p = root.join(c);
        if p.exists() {
            frames.push(p);
        }
    }
    frames
}

fn create_test_profile() -> RenderProfile {
    let mut profile = RenderProfile::default();
    profile.output.resolution = "720p".to_string();
    profile.output.fps = 25;
    profile.audio.frame_silence_seconds = 0.0;

    // Hiệu ứng Ken Burns zoom
    profile.animation.auto_zoom_enabled = true;

    // Logo studio
    profile.logo.enabled = true;
    profile.logo.file_path = "builtin:isekai".to_string();
    profile.logo.position = "br".to_string();
    profile.logo.max_width_pct = 12.0;

    // Lách bản quyền studio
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
    profile.anti_copyright.running_text = "@MK_Studio_v2".to_string();
    profile.anti_copyright.overlay_border = true;
    profile.anti_copyright.border_style = "neon_flush".to_string();
    profile.anti_copyright.overlay_video = true;
    profile.anti_copyright.overlay_video_path = "builtin:bubbles".to_string();
    profile.anti_copyright.overlay_video_speed = 1.2;
    profile.anti_copyright.overlay_video_chromakey = "#2BBF80".to_string();
    profile.anti_copyright.overlay_video_opacity = 100;

    profile
}

#[test]
fn bench_50_frames_compare() {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest.parent().unwrap().to_path_buf();
    let ffmpeg_bin = root.join("bin/ffmpeg.exe").to_string_lossy().to_string();
    let ffprobe_bin = root.join("bin/ffprobe.exe").to_string_lossy().to_string();

    assert!(
        PathBuf::from(&ffmpeg_bin).exists(),
        "Missing bin/ffmpeg.exe"
    );

    let test_dir = root.join("test_output/bench_50f");
    std::fs::create_dir_all(&test_dir).unwrap();

    let comic_files = get_comic_frames(&root);
    assert!(
        !comic_files.is_empty(),
        "Không tìm thấy comic frames f827..f835"
    );

    println!("Đã nạp {} frame ảnh truyện thực tế:", comic_files.len());
    for f in &comic_files {
        println!(" - {}", f.file_name().unwrap().to_string_lossy());
    }

    // 10 scenes, mỗi scene 0.2s @ 25fps = 5 frame x 10 = đúng 50 frame
    let scene_dur = 0.2;
    let mut audios = Vec::new();
    for i in 0..comic_files.len() {
        let a_path = test_dir.join(format!("audio_{i}.m4a"));
        if !a_path.exists() {
            let st = mk_studio_lib::process_util::std_cmd(&ffmpeg_bin)
                .args([
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    &format!("sine=frequency={}:duration={:.2}", 300 + i * 50, scene_dur),
                    "-c:a",
                    "aac",
                    a_path.to_str().unwrap(),
                ])
                .status()
                .unwrap();
            assert!(st.success());
        }
        audios.push(a_path);
    }

    let scenes: Vec<Scene> = comic_files
        .iter()
        .enumerate()
        .map(|(i, path)| Scene {
            id: format!("scene_{i}"),
            image_path: path.to_string_lossy().to_string(),
            duration_sec: scene_dur,
            narration_text: format!("Lời thoại khung {}", i + 1),
            audio_path: Some(audios[i].to_string_lossy().to_string()),
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        })
        .collect();

    let mut rs = RenderSettings::default();
    rs.out_w = 1280;
    rs.out_h = 720;
    rs.fps = 25;

    let profile = create_test_profile();
    let engine = RenderEngine::new();

    // Probe phần cứng
    let gpu_opt = mk_studio_lib::gpu_render::GpuRenderer::try_new();
    let has_wgpu = gpu_opt.is_some();
    let detected_enc = FfmpegLocator::detect_best_encoder(&ffmpeg_bin, "auto");

    println!("\n========================================================");
    println!(" BẮT ĐẦU BENCHMARK 50 FRAME (10 ẢNH TRUYỆN THỰC TẾ x 5F)");
    println!(" Hiệu ứng: Ken Burns + Lách bản quyền + Logo + Border + Overlay");
    println!(
        " GPU wgpu compute: {}",
        if has_wgpu {
            "CÓ (Khả dụng)"
        } else {
            "KHÔNG (Fallback CPU)"
        }
    );
    println!(" Encoder Auto detect: {}", detected_enc);
    println!("========================================================\n");

    // 1. NHÁNH CPU (KHÔNG VGA)
    println!("--- [1] Chạy nhánh KHÔNG VGA (CPU: libx264) ---");
    let out_cpu = test_dir.join("render_50f_cpu.mp4");
    let _ = std::fs::remove_file(&out_cpu);

    let t0 = Instant::now();
    let res_cpu = engine.render_chunk_single_pass(
        &scenes,
        &rs,
        &ffmpeg_bin,
        "libx264",
        &profile,
        &[],
        &out_cpu,
        &test_dir,
        None,
        None,
    );
    let dur_cpu = t0.elapsed().as_secs_f64();
    assert!(res_cpu.is_ok(), "CPU render failed: {:?}", res_cpu.err());
    assert!(out_cpu.exists(), "CPU output missing");

    let nb_cpu = probe_frames(&ffprobe_bin, &out_cpu);
    let fps_cpu = (nb_cpu as f64) / dur_cpu;
    let size_cpu = std::fs::metadata(&out_cpu).unwrap().len();

    println!("  > Số frame thực tế: {}", nb_cpu);
    println!("  > Thời gian render: {:.3} s", dur_cpu);
    println!("  > Tốc độ trung bình: {:.2} FPS", fps_cpu);
    println!("  > Dung lượng file: {} KB", size_cpu / 1024);

    // 2. NHÁNH CÓ VGA
    println!(
        "\n--- [2] Chạy nhánh CÓ VGA (Phần cứng: {}) ---",
        detected_enc
    );
    let out_vga = test_dir.join("render_50f_vga.mp4");
    let _ = std::fs::remove_file(&out_vga);

    let t1 = Instant::now();
    let res_vga = engine.render_chunk_single_pass(
        &scenes,
        &rs,
        &ffmpeg_bin,
        &detected_enc,
        &profile,
        &[],
        &out_vga,
        &test_dir,
        None,
        None,
    );
    let dur_vga = t1.elapsed().as_secs_f64();
    assert!(res_vga.is_ok(), "VGA render failed: {:?}", res_vga.err());
    assert!(out_vga.exists(), "VGA output missing");

    let nb_vga = probe_frames(&ffprobe_bin, &out_vga);
    let fps_vga = (nb_vga as f64) / dur_vga;
    let size_vga = std::fs::metadata(&out_vga).unwrap().len();

    println!("  > Số frame thực tế: {}", nb_vga);
    println!("  > Thời gian render: {:.3} s", dur_vga);
    println!("  > Tốc độ trung bình: {:.2} FPS", fps_vga);
    println!("  > Dung lượng file: {} KB", size_vga / 1024);

    println!("\n========================================================");
    println!(" TỔNG HỢP SO SÁNH 50 FRAME THỰC TẾ");
    println!("--------------------------------------------------------");
    println!(
        " CPU (libx264):    {:>6.2} FPS | {:>6.3} s | {:>5} KB",
        fps_cpu,
        dur_cpu,
        size_cpu / 1024
    );
    println!(
        " VGA ({}): {:>6.2} FPS | {:>6.3} s | {:>5} KB",
        detected_enc,
        fps_vga,
        dur_vga,
        size_vga / 1024
    );
    if fps_vga > fps_cpu {
        println!(
            " => VGA nhanh hơn {:.1}% so với CPU",
            ((fps_vga - fps_cpu) / fps_cpu) * 100.0
        );
    } else {
        println!(
            " => CPU nhanh hơn {:.1}% so với VGA (do overhead map GPU pipe trên chuỗi ngắn)",
            ((fps_cpu - fps_vga) / fps_vga) * 100.0
        );
    }
    println!("========================================================\n");
}

fn probe_frames(ffprobe: &str, file: &std::path::Path) -> u64 {
    let out = mk_studio_lib::process_util::std_cmd(ffprobe)
        .args([
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames",
            "-of",
            "default=noprint_wrappers=1",
            file.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&out.stdout);
    for line in text.lines() {
        if let Some(v) = line.strip_prefix("nb_read_frames=") {
            return v.trim().parse().unwrap_or(0);
        }
    }
    0
}
