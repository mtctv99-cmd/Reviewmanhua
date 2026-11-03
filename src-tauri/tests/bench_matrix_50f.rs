use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use mk_studio_lib::models::{RenderProfile, RenderSettings, Scene};
use mk_studio_lib::render_engine::RenderEngine;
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
    candidates
        .iter()
        .map(|c| root.join(c))
        .filter(|p| p.exists())
        .collect()
}

fn create_scenes(
    comic_files: &[PathBuf],
    audio_dir: &Path,
    ffmpeg_bin: &str,
    dur: f32,
) -> Vec<Scene> {
    let mut scenes = Vec::new();
    for (i, p) in comic_files.iter().enumerate() {
        let a_path = audio_dir.join(format!("audio_mat_{i}.m4a"));
        if !a_path.exists() {
            let _ = mk_studio_lib::process_util::std_cmd(ffmpeg_bin)
                .args([
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    &format!("sine=frequency={}:duration={:.2}", 300 + i * 50, dur),
                    "-c:a",
                    "aac",
                    a_path.to_str().unwrap(),
                ])
                .status();
        }
        scenes.push(Scene {
            id: format!("sc_{i}"),
            image_path: p.to_string_lossy().to_string(),
            duration_sec: dur,
            audio_path: Some(a_path.to_string_lossy().to_string()),
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        });
    }
    scenes
}

struct BenchCase {
    name: &'static str,
    desc: &'static str,
    profile: RenderProfile,
}

#[test]
fn run_matrix_benchmark() {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest.parent().unwrap().to_path_buf();
    let ffmpeg_bin = root.join("bin/ffmpeg.exe").to_string_lossy().to_string();
    assert!(
        PathBuf::from(&ffmpeg_bin).exists(),
        "Missing bin/ffmpeg.exe"
    );

    let test_dir = root.join("test_output/bench_matrix_50f");
    std::fs::create_dir_all(&test_dir).unwrap();

    let comic_files = get_comic_frames(&root);
    assert_eq!(comic_files.len(), 10, "Cần 10 frame f827..f835");

    // 10 ảnh x 0.2s = 2.0s = đúng 50 frames @ 25fps
    let scenes = create_scenes(&comic_files, &test_dir, &ffmpeg_bin, 0.2);

    let mut rs = RenderSettings::default();
    rs.out_w = 1280;
    rs.out_h = 720;
    rs.fps = 25;

    let engine = Arc::new(RenderEngine::new());
    let best_enc = FfmpegLocator::detect_best_encoder(&ffmpeg_bin, "auto");

    // Định nghĩa các trường hợp đo
    let mut cases = Vec::new();

    // Case A: Baseline thuần (Ken Burns chỉ định hình ảnh, KHÔNG filter lách bản quyền, KHÔNG logo, KHÔNG bubbles)
    let mut prof_a = RenderProfile::default();
    prof_a.output.fps = 25;
    prof_a.audio.frame_silence_seconds = 0.0;
    prof_a.animation.auto_zoom_enabled = true;
    prof_a.anti_copyright.enabled = false;
    cases.push(BenchCase {
        name: "Test A",
        desc: "Baseline thuần (Ken Burns zoom duy nhất, no filter)",
        profile: prof_a.clone(),
    });

    // Case B: Chỉ bật Film Grain (Noise 18)
    let mut prof_b = prof_a.clone();
    prof_b.anti_copyright.enabled = true;
    prof_b.anti_copyright.grain_strength = 18;
    prof_b.anti_copyright.flip_horizontal = false;
    prof_b.anti_copyright.micro_crop = false;
    prof_b.anti_copyright.color_shift = false;
    prof_b.anti_copyright.hue_shift = false;
    prof_b.anti_copyright.vignette = false;
    prof_b.anti_copyright.running_watermark = false;
    prof_b.anti_copyright.overlay_border = false;
    prof_b.anti_copyright.overlay_video = false;
    cases.push(BenchCase {
        name: "Test B",
        desc: "Chỉ Noise Grain 18 (Ken Burns + noise=alls=18)",
        profile: prof_b,
    });

    // Case C: Chỉ bật Video Overlay Bong Bóng (Chromakey)
    let mut prof_c = prof_a.clone();
    prof_c.anti_copyright.enabled = true;
    prof_c.anti_copyright.grain_strength = 0;
    prof_c.anti_copyright.flip_horizontal = false;
    prof_c.anti_copyright.micro_crop = false;
    prof_c.anti_copyright.color_shift = false;
    prof_c.anti_copyright.hue_shift = false;
    prof_c.anti_copyright.vignette = false;
    prof_c.anti_copyright.running_watermark = false;
    prof_c.anti_copyright.overlay_border = false;
    prof_c.anti_copyright.overlay_video = true;
    prof_c.anti_copyright.overlay_video_path = "builtin:bubbles".to_string();
    prof_c.anti_copyright.overlay_video_speed = 1.2;
    prof_c.anti_copyright.overlay_video_chromakey = "#2BBF80".to_string();
    prof_c.anti_copyright.overlay_video_opacity = 100;
    cases.push(BenchCase {
        name: "Test C",
        desc: "Chỉ Video Bubbles Chromakey (Ken Burns + 2nd video input)",
        profile: prof_c,
    });

    // Case D: Full FX Studio (Noise + Bubbles + Logo + Viền + MicroCrop + Eq + Vignette + Watermark)
    let mut prof_d = prof_a.clone();
    prof_d.logo.enabled = true;
    prof_d.logo.file_path = "builtin:isekai".to_string();
    prof_d.logo.position = "br".to_string();
    prof_d.logo.max_width_pct = 12.0;

    prof_d.anti_copyright.enabled = true;
    prof_d.anti_copyright.preset = "aggressive".to_string();
    prof_d.anti_copyright.grain_strength = 18;
    prof_d.anti_copyright.crop_percent = 8;
    prof_d.anti_copyright.flip_horizontal = true;
    prof_d.anti_copyright.micro_crop = true;
    prof_d.anti_copyright.color_shift = true;
    prof_d.anti_copyright.hue_shift = true;
    prof_d.anti_copyright.vignette = true;
    prof_d.anti_copyright.running_watermark = true;
    prof_d.anti_copyright.running_text = "@MK_Studio_v2".to_string();
    prof_d.anti_copyright.overlay_border = true;
    prof_d.anti_copyright.border_style = "neon_flush".to_string();
    prof_d.anti_copyright.overlay_video = true;
    prof_d.anti_copyright.overlay_video_path = "builtin:bubbles".to_string();
    prof_d.anti_copyright.overlay_video_speed = 1.2;
    prof_d.anti_copyright.overlay_video_chromakey = "#2BBF80".to_string();
    prof_d.anti_copyright.overlay_video_opacity = 100;
    cases.push(BenchCase {
        name: "Test D",
        desc: "Full FX Studio (Đầy đủ tất cả hiệu ứng & lách bản quyền)",
        profile: prof_d,
    });

    println!("\n================================================================================");
    println!(" MA TRẬN ĐO ĐẠC NGUYÊN NHÂN NGHẼN RENDER (50 FRAMES - 10 ẢNH THẬT)");
    println!(" Phần cứng: Auto encoder = {}", best_enc);
    println!("================================================================================\n");

    // Pre-cache frame tĩnh cho các profiles (mô phỏng tiến trình ngầm chạy lúc mở project)
    println!("Đang chuẩn bị cache frame tĩnh...");
    for c in &cases {
        for sc in &scenes {
            let _ = mk_studio_lib::static_frame::ensure_static_frame_from_profile(
                Path::new(&sc.image_path),
                &root,
                &c.profile,
            );
        }
    }
    println!("Cache hoàn tất. Bắt đầu đo thời gian render thuần túy.\n");

    // 1. CHẠY TRÊN CPU (libx264)
    println!(">>> PHẦN 1: ĐO TRÊN CPU (libx264) <<<");
    let mut cpu_times = Vec::new();
    for c in &cases {
        let out_file = test_dir.join(format!("{}_cpu.mp4", c.name.replace(' ', "_")));
        let _ = std::fs::remove_file(&out_file);
        let t0 = Instant::now();
        let res = engine.render_chunk_single_pass(
            &scenes,
            &rs,
            &ffmpeg_bin,
            "libx264",
            &c.profile,
            &[],
            &out_file,
            &test_dir,
            None,
            None,
        );
        let el = t0.elapsed().as_secs_f64();
        assert!(res.is_ok(), "Failed {}: {:?}", c.name, res.err());
        let fps = 50.0 / el;
        cpu_times.push((c.name, c.desc, el, fps));
        println!("  - [{}] {}: {:.3}s (FPS: {:.2})", c.name, c.desc, el, fps);
    }

    // 2. CHẠY TRÊN VGA (h264_qsv)
    println!("\n>>> PHẦN 2: ĐO TRÊN VGA ({}) <<<", best_enc);
    let mut vga_times = Vec::new();
    for c in &cases {
        let out_file = test_dir.join(format!("{}_vga.mp4", c.name.replace(' ', "_")));
        let _ = std::fs::remove_file(&out_file);
        let t0 = Instant::now();
        let res = engine.render_chunk_single_pass(
            &scenes,
            &rs,
            &ffmpeg_bin,
            &best_enc,
            &c.profile,
            &[],
            &out_file,
            &test_dir,
            None,
            None,
        );
        let el = t0.elapsed().as_secs_f64();
        assert!(res.is_ok(), "Failed {}: {:?}", c.name, res.err());
        let fps = 50.0 / el;
        vga_times.push((c.name, c.desc, el, fps));
        println!("  - [{}] {}: {:.3}s (FPS: {:.2})", c.name, c.desc, el, fps);
    }

    // 3. ĐO CONCURRENCY (TEST F): 1 Chunk vs 2 Chunks song song
    println!("\n>>> PHẦN 3: ĐO CONCURRENCY TRANH CHẤP CPU (TEST F) <<<");
    // Chạy 2 chunk tuần tự (Concurrency = 1)
    let t_seq_0 = Instant::now();
    for i in 0..2 {
        let out_file = test_dir.join(format!("seq_chunk_{i}.mp4"));
        let _ = std::fs::remove_file(&out_file);
        let _ = engine.render_chunk_single_pass(
            &scenes,
            &rs,
            &ffmpeg_bin,
            "libx264",
            &cases[3].profile,
            &[],
            &out_file,
            &test_dir,
            None,
            None,
        );
    }
    let t_seq = t_seq_0.elapsed().as_secs_f64();
    let fps_seq = 100.0 / t_seq;
    println!(
        "  - 2 Chunks TUẦN TỰ (Concurrency = 1, Full FX): {:.3}s (Tổng FPS: {:.2})",
        t_seq, fps_seq
    );

    // Chạy 2 chunk SONG SONG (Concurrency = 2 qua thread::spawn)
    let t_par_0 = Instant::now();
    let eng1 = engine.clone();
    let sc1 = scenes.clone();
    let rs1 = rs.clone();
    let ff1 = ffmpeg_bin.clone();
    let prof1 = cases[3].profile.clone();
    let td1 = test_dir.clone();
    let out1 = test_dir.join("par_chunk_0.mp4");

    let eng2 = engine.clone();
    let sc2 = scenes.clone();
    let rs2 = rs.clone();
    let ff2 = ffmpeg_bin.clone();
    let prof2 = cases[3].profile.clone();
    let td2 = test_dir.clone();
    let out2 = test_dir.join("par_chunk_1.mp4");

    let h1 = std::thread::spawn(move || {
        eng1.render_chunk_single_pass(
            &sc1,
            &rs1,
            &ff1,
            "libx264",
            &prof1,
            &[],
            &out1,
            &td1,
            None,
            None,
        )
    });
    let h2 = std::thread::spawn(move || {
        eng2.render_chunk_single_pass(
            &sc2,
            &rs2,
            &ff2,
            "libx264",
            &prof2,
            &[],
            &out2,
            &td2,
            None,
            None,
        )
    });
    let _ = h1.join().unwrap();
    let _ = h2.join().unwrap();
    let t_par = t_par_0.elapsed().as_secs_f64();
    let fps_par = 100.0 / t_par;
    println!(
        "  - 2 Chunks SONG SONG (Concurrency = 2, Full FX): {:.3}s (Tổng FPS: {:.2})",
        t_par, fps_par
    );

    // Chạy 4 chunk SONG SONG (Concurrency = 4 mô phỏng jobs.rs hiện tại)
    let t_par4_0 = Instant::now();
    let mut handles = Vec::new();
    for i in 0..4 {
        let eng = engine.clone();
        let sc = scenes.clone();
        let rs_i = rs.clone();
        let ff = ffmpeg_bin.clone();
        let prof = cases[3].profile.clone();
        let td = test_dir.clone();
        let out = test_dir.join(format!("par4_chunk_{i}.mp4"));
        handles.push(std::thread::spawn(move || {
            eng.render_chunk_single_pass(
                &sc,
                &rs_i,
                &ff,
                "libx264",
                &prof,
                &[],
                &out,
                &td,
                None,
                None,
            )
        }));
    }
    for h in handles {
        let _ = h.join().unwrap();
    }
    let t_par4 = t_par4_0.elapsed().as_secs_f64();
    let fps_par4 = 200.0 / t_par4;
    println!(
        "  - 4 Chunks SONG SONG (Concurrency = 4, Full FX): {:.3}s (Tổng FPS: {:.2})",
        t_par4, fps_par4
    );

    println!("\n================================================================================");
    println!(" BẢNG TỔNG KẾT CHI TIẾT");
    println!("--------------------------------------------------------------------------------");
    println!(" Trường hợp                     | CPU Thời gian (FPS) | VGA Thời gian (FPS)");
    println!("--------------------------------+---------------------+---------------------");
    for i in 0..cases.len() {
        println!(
            " {:<30} | {:>6.3}s ({:>5.1} FPS) | {:>6.3}s ({:>5.1} FPS)",
            cases[i].name, cpu_times[i].2, cpu_times[i].3, vga_times[i].2, vga_times[i].3
        );
    }
    println!("--------------------------------------------------------------------------------");
    println!(" Phân tích Concurrency (Full FX):");
    println!("   * 1 Chunk  (Tuần tự):  Tổng FPS = {:.2}", fps_seq);
    println!("   * 2 Chunks (Song song): Tổng FPS = {:.2}", fps_par);
    println!("   * 4 Chunks (Song song): Tổng FPS = {:.2}", fps_par4);
    println!("================================================================================\n");
}
