use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use mk_studio_lib::models::{RenderProfile, RenderSettings, Scene};
use mk_studio_lib::render_engine::RenderEngine;
use std::path::PathBuf;

#[test]
fn bench_vga_qsv_fullfx_chunk() {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let ffmpeg_bin = manifest
        .join("../bin/ffmpeg.exe")
        .to_string_lossy()
        .to_string();
    assert!(
        PathBuf::from(&ffmpeg_bin).exists(),
        "missing bin/ffmpeg.exe"
    );

    // 1. Probe GPU & Hardware Encoders
    let gpu_opt = mk_studio_lib::gpu_render::GpuRenderer::try_new();
    let has_wgpu = gpu_opt.is_some();
    let best_enc = FfmpegLocator::detect_best_encoder(&ffmpeg_bin, "auto");
    println!(
        "HW_PROBE has_wgpu={} detected_best_encoder={}",
        has_wgpu, best_enc
    );

    let root = manifest.parent().unwrap().to_path_buf();
    let dir = root.join("test_output/bench_vga_fullfx");
    std::fs::create_dir_all(&dir).unwrap();
    let out = dir.join("chunk_bench_vga.mp4");
    let _ = std::fs::remove_file(&out);

    let img = dir.join("src.jpg");
    if !img.exists() {
        let im = image::RgbImage::from_fn(1280, 720, |x, y| {
            image::Rgb([(x % 256) as u8, (y % 256) as u8, ((x + y) % 256) as u8])
        });
        im.save(&img).unwrap();
    }

    let mut audios = vec![];
    for i in 0..2 {
        let a = dir.join(format!("tts{i}.m4a"));
        if !a.exists() {
            let st = mk_studio_lib::process_util::std_cmd(&ffmpeg_bin)
                .args([
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    &format!("sine=frequency={}:duration=2", 440 + i * 110),
                    "-c:a",
                    "aac",
                    a.to_str().unwrap(),
                ])
                .status()
                .unwrap();
            assert!(st.success());
        }
        audios.push(a);
    }

    let scenes: Vec<Scene> = (0..2)
        .map(|i| Scene {
            id: format!("sc_{i}"),
            image_path: img.to_string_lossy().to_string(),
            duration_sec: 2.0,
            narration_text: format!("narration {i}"),
            audio_path: Some(audios[i].to_string_lossy().to_string()),
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        })
        .collect();

    let mut rs = RenderSettings::default();
    rs.out_w = 1280;
    rs.out_h = 720;
    rs.fps = 15;

    let mut profile = RenderProfile::default();
    profile.animation.auto_zoom_enabled = true; // Ken Burns (GPU compute shader wgpu khi has_wgpu=true)
    profile.output.fps = 15;
    profile.logo.enabled = true;
    profile.logo.file_path = "builtin:isekai".to_string();
    profile.logo.position = "br".to_string();
    profile.logo.max_width_pct = 12.0;

    profile.anti_copyright.enabled = true;
    profile.anti_copyright.preset = "aggressive".to_string();
    profile.anti_copyright.grain_strength = 18;
    profile.anti_copyright.micro_crop = true;
    profile.anti_copyright.crop_percent = 8;
    profile.anti_copyright.flip_horizontal = true;
    profile.anti_copyright.color_shift = true;
    profile.anti_copyright.hue_shift = true;
    profile.anti_copyright.vignette = true;
    profile.anti_copyright.running_watermark = true;
    profile.anti_copyright.running_text = "@bench_vga".to_string();
    profile.anti_copyright.overlay_border = true;
    profile.anti_copyright.border_style = "neon_flush".to_string();
    profile.anti_copyright.overlay_video = true;
    profile.anti_copyright.overlay_video_path = "builtin:bubbles".to_string();
    profile.anti_copyright.overlay_video_speed = 1.2;
    profile.anti_copyright.overlay_video_chromakey = "#2BBF80".to_string();
    profile.anti_copyright.overlay_video_opacity = 100;

    let engine = RenderEngine::new();

    let t_render_0 = std::time::Instant::now();
    let res = engine.render_chunk_single_pass(
        &scenes,
        &rs,
        &ffmpeg_bin,
        &best_enc,
        &profile,
        &[],
        &out,
        &dir,
        None,
        None,
    );
    let t_render_sec = t_render_0.elapsed().as_secs_f64();
    assert!(res.is_ok(), "render failed: {:?}", res.err());
    assert!(out.exists());
    let bytes = std::fs::metadata(&out).unwrap().len();

    let ffprobe = manifest
        .join("../bin/ffprobe.exe")
        .to_string_lossy()
        .to_string();
    let po = mk_studio_lib::process_util::std_cmd(&ffprobe)
        .args([
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames,width,height,codec_name,avg_frame_rate",
            "-of",
            "default=noprint_wrappers=1",
            out.to_str().unwrap(),
        ])
        .output()
        .unwrap();

    let probe = String::from_utf8_lossy(&po.stdout).to_string();
    let mut nb = 0u64;
    for ln in probe.lines() {
        if let Some(v) = ln.strip_prefix("nb_read_frames=") {
            nb = v.trim().parse().unwrap_or(0);
        }
    }
    let fps_real = nb as f64 / t_render_sec;

    println!("=== VGA BENCHMARK RESULT ===");
    println!("hasVga: {}", has_wgpu);
    println!("encoder: {}", best_enc);
    println!("frames: {}", nb);
    println!("totalSec: {:.3}", t_render_sec);
    println!("fps: {:.2}", fps_real);
    println!("output_bytes: {}", bytes);
    println!("probe_output:\n{}", probe.trim());
    println!("=== END VGA BENCHMARK RESULT ===");

    std::process::exit(0);
}
