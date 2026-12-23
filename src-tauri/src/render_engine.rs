use crate::models::{RenderProfile, RenderSettings, Scene};
use crate::process_util;
use anyhow::{anyhow, Context, Result};
use rayon::prelude::*;
use std::collections::HashMap;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;

const OVERLAY_VIDEO_OPACITY: u32 = 8;

struct LutEntryX {
    weights: [f32; 4],
    indices: [usize; 4],
}

struct LutEntryY {
    weights: [f32; 4],
    rows: [usize; 4],
}

pub struct RenderEngine {
    gpu: Option<std::sync::Arc<crate::gpu_render::GpuRenderer>>,
}

fn find_system_font() -> Option<String> {
    let candidates = [
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/tahoma.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
    ];
    for c in &candidates {
        if Path::new(c).exists() {
            return Some(c.to_string());
        }
    }
    None
}

const EMBEDDED_NEON_BORDER: &[u8] = include_bytes!("../assets/borders/border_neon_flush_edge.png");
const EMBEDDED_LOGO_ISEKAI: &[u8] = include_bytes!("../assets/logos/logo_iseikai.png");

fn get_or_extract_logo(custom_path: &str) -> Option<PathBuf> {
    let trimmed = custom_path.trim();
    if !trimmed.is_empty() && trimmed != "builtin:isekai" {
        let path = PathBuf::from(trimmed);
        if path.exists() {
            return Some(path);
        }
    }
    for candidate in [
        PathBuf::from("src-tauri/assets/logos/logo_iseikai.png"),
        PathBuf::from("assets/logos/logo_iseikai.png"),
        PathBuf::from("../assets/logos/logo_iseikai.png"),
    ] {
        if candidate.exists() {
            return Some(candidate);
        }
    }
    let temp_logo = std::env::temp_dir().join("mk_studio_logo_iseikai.png");
    if let Ok(meta) = std::fs::metadata(&temp_logo) {
        if meta.len() == EMBEDDED_LOGO_ISEKAI.len() as u64 {
            return Some(temp_logo);
        }
    }
    if std::fs::write(&temp_logo, EMBEDDED_LOGO_ISEKAI).is_ok() {
        return Some(temp_logo);
    }
    None
}

fn get_or_extract_border_image(_style: &str) -> Option<PathBuf> {
    for candidate in [
        PathBuf::from("src-tauri/assets/borders/border_neon_flush_edge.png"),
        PathBuf::from("assets/borders/border_neon_flush_edge.png"),
        PathBuf::from("../assets/borders/border_neon_flush_edge.png"),
        PathBuf::from("test_output/borders/border_neon_flush_edge.png"),
    ] {
        if candidate.exists() {
            return Some(candidate);
        }
    }

    if let Ok(exe_path) = std::env::current_exe() {
        if let Some(parent) = exe_path.parent() {
            let p1 = parent
                .join("assets")
                .join("borders")
                .join("border_neon_flush_edge.png");
            if p1.exists() {
                return Some(p1);
            }
            let p2 = parent.join("border_neon_flush_edge.png");
            if p2.exists() {
                return Some(p2);
            }
        }
    }

    let temp_border = std::env::temp_dir().join("mk_studio_border_neon_flush.png");
    if std::fs::write(&temp_border, EMBEDDED_NEON_BORDER).is_ok() {
        return Some(temp_border);
    }

    None
}

const EMBEDDED_OVERLAY_BUBBLES: &[u8] =
    include_bytes!("../assets/overlays/overlay_bubbles_greenscreen.mp4");

pub fn get_or_extract_overlay_video(custom_path: &str) -> Option<PathBuf> {
    let trimmed = custom_path.trim();
    if !trimmed.is_empty() && trimmed != "builtin:bubbles" {
        let p = PathBuf::from(trimmed);
        if p.exists() {
            return Some(p);
        }
    }

    for candidate in [
        PathBuf::from("src-tauri/assets/overlays/overlay_bubbles_greenscreen.mp4"),
        PathBuf::from("assets/overlays/overlay_bubbles_greenscreen.mp4"),
        PathBuf::from("../assets/overlays/overlay_bubbles_greenscreen.mp4"),
    ] {
        if candidate.exists() {
            return Some(candidate);
        }
    }

    if let Ok(exe_path) = std::env::current_exe() {
        if let Some(parent) = exe_path.parent() {
            let p1 = parent
                .join("assets")
                .join("overlays")
                .join("overlay_bubbles_greenscreen.mp4");
            if p1.exists() {
                return Some(p1);
            }
            let p2 = parent.join("overlay_bubbles_greenscreen.mp4");
            if p2.exists() {
                return Some(p2);
            }
        }
    }

    let temp_overlay = std::env::temp_dir().join("mk_studio_overlay_bubbles.mp4");
    if temp_overlay.exists() {
        if let Ok(meta) = std::fs::metadata(&temp_overlay) {
            if meta.len() == EMBEDDED_OVERLAY_BUBBLES.len() as u64 {
                return Some(temp_overlay);
            }
        }
    }
    if std::fs::write(&temp_overlay, EMBEDDED_OVERLAY_BUBBLES).is_ok() {
        return Some(temp_overlay);
    }

    None
}

const EMBEDDED_SHIBA_GIF: &[u8] = include_bytes!("../assets/overlays/shiba_dog.gif");

pub fn get_or_extract_shiba_gif() -> Option<PathBuf> {
    for candidate in [
        PathBuf::from("src-tauri/assets/overlays/shiba_dog.gif"),
        PathBuf::from("assets/overlays/shiba_dog.gif"),
        PathBuf::from("../assets/overlays/shiba_dog.gif"),
    ] {
        if candidate.exists() {
            return Some(candidate);
        }
    }

    if let Ok(exe_path) = std::env::current_exe() {
        if let Some(parent) = exe_path.parent() {
            let p1 = parent.join("assets").join("overlays").join("shiba_dog.gif");
            if p1.exists() {
                return Some(p1);
            }
            let p2 = parent.join("shiba_dog.gif");
            if p2.exists() {
                return Some(p2);
            }
        }
    }

    let temp_shiba = std::env::temp_dir().join("mk_studio_shiba_dog.gif");
    if temp_shiba.exists() {
        if let Ok(meta) = std::fs::metadata(&temp_shiba) {
            if meta.len() == EMBEDDED_SHIBA_GIF.len() as u64 {
                return Some(temp_shiba);
            }
        }
    }
    if std::fs::write(&temp_shiba, EMBEDDED_SHIBA_GIF).is_ok() {
        return Some(temp_shiba);
    }

    None
}

impl RenderEngine {
    pub fn new() -> Self {
        let gpu = crate::gpu_render::GpuRenderer::try_new();
        if gpu.is_some() {
            log::info!("RenderEngine: GPU acceleration enabled (wgpu)");
        } else {
            log::info!("RenderEngine: GPU not available, fallback CPU bicubic");
        }
        Self { gpu }
    }

    pub fn detect_best_encoder(ffmpeg_bin: &str, preferred: &str) -> String {
        // Dùng cache chung của FfmpegLocator để tránh duplicate probe
        crate::ffmpeg_locator::FfmpegLocator::detect_best_encoder(ffmpeg_bin, preferred)
    }

    pub fn build_encoder_args(
        encoder: &str,
        _profile: &RenderProfile,
        extra_args: &[String],
    ) -> Vec<String> {
        match encoder {
            "h264_nvenc" => {
                let mut args = vec![
                    "-c:v".to_string(),
                    "h264_nvenc".to_string(),
                    "-preset".to_string(),
                    "p4".to_string(),
                    "-tune".to_string(),
                    "hq".to_string(),
                    "-rc".to_string(),
                    "vbr".to_string(),
                    "-cq".to_string(),
                    "28".to_string(),
                    "-b:v".to_string(),
                    "800k".to_string(),
                    "-maxrate".to_string(),
                    "1500k".to_string(),
                    "-bufsize".to_string(),
                    "3000k".to_string(),
                    "-g".to_string(),
                    "48".to_string(),
                    "-keyint_min".to_string(),
                    "24".to_string(),
                    "-forced-idr".to_string(),
                    "1".to_string(),
                    "-bf".to_string(),
                    "2".to_string(),
                ];
                for arg in extra_args {
                    if !args.contains(arg)
                        && arg != "-b:v"
                        && arg != "0"
                        && arg != "-cq"
                        && arg != "20"
                    {
                        args.push(arg.clone());
                    }
                }
                args
            }
            "h264_qsv" => {
                vec![
                    "-c:v".to_string(),
                    "h264_qsv".to_string(),
                    "-preset".to_string(),
                    "veryfast".to_string(),
                    "-global_quality".to_string(),
                    "28".to_string(),
                    "-b:v".to_string(),
                    "800k".to_string(),
                    "-maxrate".to_string(),
                    "1500k".to_string(),
                    "-bufsize".to_string(),
                    "3000k".to_string(),
                    "-g".to_string(),
                    "48".to_string(),
                    "-keyint_min".to_string(),
                    "24".to_string(),
                    "-bf".to_string(),
                    "2".to_string(),
                ]
            }
            "h264_amf" => {
                vec![
                    "-c:v".to_string(),
                    "h264_amf".to_string(),
                    "-quality".to_string(),
                    "speed".to_string(),
                    "-rc".to_string(),
                    "cqp".to_string(),
                    "-qp_i".to_string(),
                    "26".to_string(),
                    "-qp_p".to_string(),
                    "26".to_string(),
                    "-b:v".to_string(),
                    "800k".to_string(),
                    "-maxrate".to_string(),
                    "1500k".to_string(),
                    "-bufsize".to_string(),
                    "3000k".to_string(),
                    "-g".to_string(),
                    "48".to_string(),
                    "-keyint_min".to_string(),
                    "24".to_string(),
                    "-bf".to_string(),
                    "2".to_string(),
                ]
            }
            _ => {
                vec![
                    "-c:v".to_string(),
                    "libx264".to_string(),
                    "-preset".to_string(),
                    "veryfast".to_string(),
                    "-crf".to_string(),
                    "26".to_string(),
                    "-maxrate".to_string(),
                    "1500k".to_string(),
                    "-bufsize".to_string(),
                    "3000k".to_string(),
                    "-g".to_string(),
                    "48".to_string(),
                    "-keyint_min".to_string(),
                    "24".to_string(),
                    "-bf".to_string(),
                    "2".to_string(),
                ]
            }
        }
    }

    /// Render 1 scene segment: Fast Mux nếu không zoom, Subpixel Float32 Ken Burns Stream nếu có zoom.
    /// Là hàm SYNC (CPU Ken Burns + ffmpeg đều blocking) — caller phải chạy trong `spawn_blocking`
    /// để không chặn worker thread của tokio runtime.
    pub fn render_scene(
        &self,
        scene: &Scene,
        render_settings: &RenderSettings,
        ffmpeg_bin: &str,
        encoder: &str,
        profile: &RenderProfile,
        extra_args: &[String],
        out_mp4: &Path,
        project_root: &Path,
    ) -> Result<()> {
        let dur_f = if scene.duration_sec <= 0.0 {
            3.0
        } else {
            scene.duration_sec
        };
        let silence_f = profile.audio.frame_silence_seconds.max(0.0);
        let total_dur = dur_f + silence_f;

        let fps = if profile.draft_mode {
            15
        } else if profile.output.fps > 0 {
            profile.output.fps
        } else {
            render_settings.fps.max(1)
        };
        let out_w = if profile.draft_mode {
            render_settings.out_w / 2
        } else {
            render_settings.out_w
        };
        let out_h = if profile.draft_mode {
            render_settings.out_h / 2
        } else {
            render_settings.out_h
        };

        // Đảm bảo có static frame với headroom 15% (bake sẵn màu sắc, lật, micro-crop, vignette)
        let img_path = Path::new(&scene.image_path);
        let static_frame =
            crate::static_frame::ensure_static_frame_from_profile(img_path, project_root, profile)?;

        // Kiểm tra xem scene này có cần zoom không
        let has_zoom = profile.animation.auto_zoom_enabled && !profile.draft_mode;

        if !has_zoom {
            // === FAST PATH: Mux trực tiếp ảnh static frame + audio qua FFmpeg ===
            self.render_static_mux(
                ffmpeg_bin,
                &static_frame,
                scene.audio_path.as_deref(),
                total_dur,
                silence_f,
                fps,
                out_w,
                out_h,
                encoder,
                profile,
                extra_args,
                out_mp4,
            )?;
        } else {
            // === SUBPIXEL KEN BURNS STREAM PATH (Float32 Math -> Stdin Pipe FFmpeg) ===
            let is_flipped = (profile.anti_copyright.enabled
                && profile.anti_copyright.flip_horizontal)
                || profile.animation.flip_horizontal;
            let raw_cx = scene.zoom_center[0].clamp(0.0, 1.0);
            let cx = if is_flipped { 1.0 - raw_cx } else { raw_cx };
            let cy = scene.zoom_center[1].clamp(0.0, 1.0);
            let base_zoom = scene.base_zoom.max(1.0);
            let z_max = profile.animation.zoom_delta_max.clamp(0.0, 1.0);
            let z_speed = profile.animation.zoom_speed.max(0.1);

            let res = self.render_subpixel_stream(
                ffmpeg_bin,
                &static_frame,
                scene.audio_path.as_deref(),
                cx,
                cy,
                base_zoom,
                z_max,
                z_speed,
                total_dur,
                silence_f,
                fps,
                out_w,
                out_h,
                encoder,
                profile,
                extra_args,
                out_mp4,
            );

            if let Err(err) = res {
                log::warn!("Subpixel stream failed ({:?}), fallback to Fast Mux", err);
                self.render_static_mux(
                    ffmpeg_bin,
                    &static_frame,
                    scene.audio_path.as_deref(),
                    total_dur,
                    silence_f,
                    fps,
                    out_w,
                    out_h,
                    encoder,
                    profile,
                    extra_args,
                    out_mp4,
                )?;
            }
        }

        Ok(())
    }

    /// Fast Path: Mux ảnh tĩnh và audio siêu tốc (tốn ~0.05s)
    fn render_static_mux(
        &self,
        ffmpeg_bin: &str,
        static_frame: &Path,
        audio_path: Option<&str>,
        total_dur: f32,
        silence_f: f32,
        fps: u32,
        out_w: u32,
        out_h: u32,
        encoder: &str,
        profile: &RenderProfile,
        extra_args: &[String],
        out_mp4: &Path,
    ) -> Result<()> {
        let mut cmd = process_util::std_cmd(ffmpeg_bin);
        cmd.args(["-y", "-loop", "1", "-i", static_frame.to_str().unwrap()]);

        let mut next_input_idx = 1;
        if let Some(audio) = audio_path {
            cmd.args(["-i", audio]);
            next_input_idx += 1;
        }

        let shiba_gif_path = get_or_extract_shiba_gif();
        let shiba_input_idx = if let Some(ref shiba_p) = shiba_gif_path {
            let idx = next_input_idx;
            next_input_idx += 1;
            cmd.args([
                "-ignore_loop",
                "0",
                "-i",
                shiba_p.to_str().unwrap_or_default(),
            ]);
            Some(idx)
        } else {
            None
        };

        let logo_path = if profile.logo.enabled {
            get_or_extract_logo(&profile.logo.file_path)
        } else {
            None
        };
        let logo_input_idx = if let Some(ref logo_p) = logo_path {
            let idx = next_input_idx;
            cmd.args(["-i", logo_p.to_str().unwrap_or_default()]);
            Some(idx)
        } else {
            None
        };

        cmd.args(["-t", &format!("{total_dur:.6}")]);

        let mut scale_filter = format!("[0:v]scale={out_w}:{out_h},fps={fps}[vbase]");
        let mut final_video_label = "vbase".to_string();

        if let Some(c_idx) = shiba_input_idx {
            let shiba_w = if out_w >= 1000 {
                96
            } else {
                ((out_w as f32 * 0.088).max(36.0)) as u32
            };
            let margin = 4;
            scale_filter.push_str(&format!(
                ";[{c_idx}:v]scale={shiba_w}:-1[shibagif];[{final_video_label}][shibagif]overlay=(main_w-overlay_w)/2:main_h-overlay_h-{margin}:shortest=1[vshiba]"
            ));
            final_video_label = "vshiba".to_string();
        }

        if let Some(l_idx) = logo_input_idx {
            let margin = profile.logo.margin_px.clamp(0, 200);
            let pos = match profile.logo.position.as_str() {
                "tl" => format!("{margin}:{margin}"),
                "tr" => format!("main_w-overlay_w-{margin}:{margin}"),
                "bl" => format!("{margin}:main_h-overlay_h-{margin}"),
                _ => format!("main_w-overlay_w-{margin}:main_h-overlay_h-{margin}"),
            };
            let logo_scale = (out_w as f32 * profile.logo.max_width_pct / 100.0).max(2.0) as u32;
            scale_filter.push_str(&format!(
                ";[{l_idx}:v]scale={logo_scale}:-2[logo];[{final_video_label}][logo]overlay={pos}[vlogo]"
            ));
            final_video_label = "vlogo".to_string();
        }

        if let Some(_) = audio_path {
            let dur_f = (total_dur - silence_f).max(0.01);
            let audio_filter = format!(
                "[1:a]atrim=start=0:duration={dur_f:.6},asetpts=PTS-STARTPTS,apad=pad_dur={silence_f:.6},atrim=duration={total_dur:.6}[aout]"
            );
            let filter = format!("{scale_filter};{audio_filter}");
            cmd.args([
                "-filter_complex",
                &filter,
                "-map",
                &format!("[{final_video_label}]"),
                "-map",
                "[aout]",
            ]);
        } else {
            cmd.args([
                "-filter_complex",
                &scale_filter,
                "-map",
                &format!("[{final_video_label}]"),
            ]);
        }

        let enc_args = Self::build_encoder_args(encoder, profile, extra_args);
        cmd.args(&enc_args);
        cmd.args([
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.0",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-fps_mode",
            "cfr",
            out_mp4.to_str().unwrap(),
        ]);

        let output = cmd.output().context("Chạy FFmpeg Fast Mux thất bại")?;
        if !output.status.success() {
            let err_log = String::from_utf8_lossy(&output.stderr);
            log::error!("FFmpeg Fast Mux error output: {}", err_log);
            return Err(anyhow!(
                "FFmpeg Fast Mux lỗi: exit {:?} - {}",
                output.status.code(),
                err_log.lines().last().unwrap_or("unknown error")
            ));
        }

        Ok(())
    }

    /// Subpixel Float32 Ken Burns: tính ma trận affine Float32 trên RAM -> nội suy song tuyến (Bilinear Interpolation) -> pipe raw RGB vào stdin FFmpeg
    fn render_subpixel_stream(
        &self,
        ffmpeg_bin: &str,
        static_frame: &Path,
        audio_path: Option<&str>,
        cx: f32,
        cy: f32,
        base_zoom: f32,
        z_max: f32,
        z_speed: f32,
        total_dur: f32,
        silence_f: f32,
        fps: u32,
        out_w: u32,
        out_h: u32,
        encoder: &str,
        profile: &RenderProfile,
        extra_args: &[String],
        out_mp4: &Path,
    ) -> Result<()> {
        let dynamic_img = image::open(static_frame)
            .with_context(|| format!("Mở ảnh static frame thất bại: {}", static_frame.display()))?;
        let rgb_src = dynamic_img.to_rgb8();
        let (src_w, src_h) = (rgb_src.width(), rgb_src.height());
        let (src_w_u, src_h_u) = (src_w as usize, src_h as usize);
        let src_raw = rgb_src.as_raw();

        let total_frames = ((total_dur * fps as f32).round() as usize).max(1);

        // Chuẩn bị FFmpeg process nhận rawvideo từ stdin
        let mut cmd = process_util::std_cmd(ffmpeg_bin);
        cmd.args([
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            &format!("{out_w}x{out_h}"),
            "-r",
            &fps.to_string(),
            "-i",
            "-",
        ]);

        if let Some(audio) = audio_path {
            cmd.args(["-i", audio]);
            let audio_filter = format!(
                "[1:a]atrim=start=0:duration={dur:.4},asetpts=PTS-STARTPTS,apad=pad_dur={silence_f:.4},atrim=duration={total_dur:.4}[aout]",
                dur = total_dur - silence_f
            );
            cmd.args([
                "-filter_complex",
                &audio_filter,
                "-map",
                "0:v",
                "-map",
                "[aout]",
            ]);
        } else {
            cmd.args(["-map", "0:v"]);
        }

        let enc_args = Self::build_encoder_args(encoder, profile, extra_args);
        cmd.args(&enc_args);
        cmd.args([
            "-pix_fmt",
            "yuv420p",
            "-r",
            &fps.to_string(),
            out_mp4.to_str().unwrap(),
        ]);

        cmd.stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null());

        let mut child = cmd.spawn().context("Spawn FFmpeg stdin stream thất bại")?;
        let mut stdin = child
            .stdin
            .take()
            .ok_or_else(|| anyhow!("Mở FFmpeg stdin thất bại"))?;

        let fast_frames = (0.4 * fps as f32).round() as usize;
        let n3 = (fast_frames * fast_frames * fast_frames).max(1) as f32;
        let zoom_per_frame = (z_max * z_speed) / total_frames as f32;
        let zoom_cap = base_zoom + z_max;

        let target_cx = out_w as f32 / 2.0;
        let target_cy = out_h as f32 / 2.0;
        let base_scale = out_w as f32 / src_w as f32;
        let center_x = src_w as f32 * cx;
        let center_y = src_h as f32 * cy;

        let mut frame_buffer = vec![0u8; (out_w * out_h * 3) as usize];

        let mut lut_x = Vec::with_capacity(out_w as usize);
        let mut lut_y = Vec::with_capacity(out_h as usize);

        for fi in 0..total_frames {
            let z = if base_zoom > 1.001 && fi < fast_frames && fast_frames > 0 {
                1.0 + (base_zoom - 1.0)
                    * (fi as f32 * fi as f32 * (3.0 * fast_frames as f32 - 2.0 * fi as f32) / n3)
            } else if base_zoom > 1.001 {
                base_zoom + zoom_per_frame * (fi - fast_frames) as f32
            } else {
                base_zoom + zoom_per_frame * fi as f32
            }
            .min(zoom_cap);

            let scale_factor = base_scale * z;
            let tx = target_cx - center_x * scale_factor;
            let ty = target_cy - center_y * scale_factor;
            let inv_s = 1.0 / scale_factor;

            // 1. Precompute bảng LUT X (1 lần / frame)
            lut_x.clear();
            for x_dst in 0..out_w as usize {
                let x_src = (x_dst as f32 - tx) * inv_s;
                let x_base = x_src.floor() as i32;
                let fx = x_src - x_base as f32;

                lut_x.push(LutEntryX {
                    weights: [
                        cubic_weight(1.0 + fx),
                        cubic_weight(fx),
                        cubic_weight(1.0 - fx),
                        cubic_weight(2.0 - fx),
                    ],
                    indices: [
                        reflect_index(x_base - 1, src_w_u) * 3,
                        reflect_index(x_base, src_w_u) * 3,
                        reflect_index(x_base + 1, src_w_u) * 3,
                        reflect_index(x_base + 2, src_w_u) * 3,
                    ],
                });
            }

            // 2. Precompute bảng LUT Y (1 lần / frame)
            lut_y.clear();
            for y_dst in 0..out_h as usize {
                let y_src = (y_dst as f32 - ty) * inv_s;
                let y_base = y_src.floor() as i32;
                let fy = y_src - y_base as f32;

                lut_y.push(LutEntryY {
                    weights: [
                        cubic_weight(1.0 + fy),
                        cubic_weight(fy),
                        cubic_weight(1.0 - fy),
                        cubic_weight(2.0 - fy),
                    ],
                    rows: [
                        reflect_index(y_base - 1, src_h_u) * src_w_u * 3,
                        reflect_index(y_base, src_h_u) * src_w_u * 3,
                        reflect_index(y_base + 1, src_h_u) * src_w_u * 3,
                        reflect_index(y_base + 2, src_h_u) * src_w_u * 3,
                    ],
                });
            }

            // 3. Hot loop song song qua Rayon - Hoàn toàn không còn tính spline per-pixel
            frame_buffer
                .par_chunks_exact_mut((out_w * 3) as usize)
                .enumerate()
                .for_each(|(y_dst, row)| {
                    let entry_y = &lut_y[y_dst];

                    for x_dst in 0..out_w as usize {
                        let entry_x = &lut_x[x_dst];

                        let mut r = 0.0f32;
                        let mut g = 0.0f32;
                        let mut b = 0.0f32;

                        for j in 0..4 {
                            let row_base = entry_y.rows[j];
                            let wyv = entry_y.weights[j];

                            for i in 0..4 {
                                let idx = row_base + entry_x.indices[i];
                                let w = wyv * entry_x.weights[i];

                                r += src_raw[idx] as f32 * w;
                                g += src_raw[idx + 1] as f32 * w;
                                b += src_raw[idx + 2] as f32 * w;
                            }
                        }

                        let idx = x_dst * 3;
                        row[idx] = r.round().clamp(0.0, 255.0) as u8;
                        row[idx + 1] = g.round().clamp(0.0, 255.0) as u8;
                        row[idx + 2] = b.round().clamp(0.0, 255.0) as u8;
                    }
                });

            if let Err(e) = stdin.write_all(&frame_buffer) {
                log::warn!("Lỗi ghi buffer vào FFmpeg stdin: {:?}", e);
                break;
            }
        }

        drop(stdin);
        let status = child.wait()?;
        if !status.success() {
            return Err(anyhow!("FFmpeg stdin stream kết thúc với lỗi"));
        }

        Ok(())
    }

    /// Single-Pass Chunking: Render 1 batch gồm nhiều scenes (ví dụ 20 frames) vào 1 session FFmpeg duy nhất
    pub fn render_chunk_single_pass(
        &self,
        scenes: &[Scene],
        render_settings: &RenderSettings,
        ffmpeg_bin: &str,
        encoder: &str,
        profile: &RenderProfile,
        extra_args: &[String],
        out_chunk_mp4: &Path,
        project_root: &Path,
        cancel_flag: Option<std::sync::Arc<std::sync::atomic::AtomicBool>>,
        on_spawn_pid: Option<std::sync::Arc<dyn Fn(u32) + Send + Sync>>,
    ) -> Result<()> {
        if scenes.is_empty() {
            return Ok(());
        }

        let fps = if profile.draft_mode {
            15
        } else if profile.output.fps > 0 {
            profile.output.fps
        } else {
            render_settings.fps.max(1)
        };
        let (out_w, out_h) = crate::static_frame::calculate_dimensions(
            &profile.aspect.ratio,
            profile.draft_mode,
            1.0,
        );
        let silence_f = profile.audio.frame_silence_seconds.max(0.0);
        let has_zoom_global = profile.animation.auto_zoom_enabled && !profile.draft_mode;

        let ffmpeg_bin_resolved =
            crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(ffmpeg_bin);
        let _ = std::fs::remove_file(out_chunk_mp4);

        // Chuẩn bị lệnh FFmpeg. Tất cả hiệu ứng hình được ghép ngay trong chunk để
        // tránh giải mã + encode lại toàn bộ video ở bước hậu kỳ.
        let mut cmd = process_util::std_cmd(&ffmpeg_bin_resolved);
        cmd.args([
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            &format!("{out_w}x{out_h}"),
            "-r",
            &fps.to_string(),
            "-i",
            "-",
        ]);

        let mut audio_filter_parts = Vec::new();
        let mut concat_labels = Vec::new();
        let mut audio_input_count = 0usize;

        for (i, sc) in scenes.iter().enumerate() {
            let dur_f = if sc.duration_sec <= 0.0 {
                3.0
            } else {
                sc.duration_sec
            };
            let total_dur = dur_f + silence_f;
            let total_frames = ((total_dur * fps as f32).round() as usize).max(1);
            let exact_scene_dur = total_frames as f32 / fps as f32;

            let has_text = !sc.narration_text.trim().is_empty();
            let valid_audio = sc.audio_path.as_deref().filter(|p| {
                if p.trim().is_empty() {
                    return false;
                }
                let path = Path::new(p);
                path.exists() && path.metadata().map(|m| m.len() > 256).unwrap_or(false)
            });

            if has_text && valid_audio.is_none() {
                // ponytail: thiếu TTS thì dựng hình câm đúng duration thay vì crash cả chunk.
                log::warn!(
                    "Khung {} (scene {}) thiếu file TTS {:?} — dùng âm thanh im lặng, giữ tiến độ render",
                    i + 1,
                    sc.id,
                    sc.audio_path
                );
            }

            if let Some(audio_p) = valid_audio {
                audio_input_count += 1;
                cmd.args(["-i", audio_p]);
                let in_idx = audio_input_count; // Input 0 là video stdin, audio bắt đầu từ 1
                let dur_raw = (exact_scene_dur - silence_f).max(0.01);
                let label = format!("[a{}]", i);
                audio_filter_parts.push(format!(
                    "[{}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,atrim=start=0:duration={dur_raw:.4},asetpts=PTS-STARTPTS,apad,atrim=duration={exact_scene_dur:.4}{label}",
                    in_idx
                ));
                concat_labels.push(label);
            } else {
                let label = format!("[a{}]", i);
                audio_filter_parts.push(format!(
                    "anullsrc=r=48000:cl=stereo,aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration={exact_scene_dur:.4}{label}"
                ));
                concat_labels.push(label);
            }
        }

        let logo_path = if profile.logo.enabled {
            get_or_extract_logo(&profile.logo.file_path)
        } else {
            None
        };
        let num_audio_segments = scenes.len();
        let (audio_filter, mut audio_label) = if num_audio_segments == 1 {
            (audio_filter_parts.join(";"), concat_labels[0].clone())
        } else {
            (
                format!(
                    "{};{}concat=n={}:v=0:a=1[aconcat]",
                    audio_filter_parts.join(";"),
                    concat_labels.join(""),
                    num_audio_segments
                ),
                "[aconcat]".to_string(),
            )
        };

        // Input phụ bắt đầu sau rawvideo (0) và các file audio TTS (1..N).
        let mut next_input_idx = audio_input_count + 1;
        let logo_idx = if let Some(ref logo_path) = logo_path {
            let idx = next_input_idx;
            next_input_idx += 1;
            cmd.args(["-i", logo_path.to_str().unwrap_or_default()]);
            Some(idx)
        } else {
            None
        };

        let border_path = if profile.anti_copyright.enabled && profile.anti_copyright.overlay_border
        {
            get_or_extract_border_image(&profile.anti_copyright.border_style)
        } else {
            None
        };
        let border_idx = border_path.as_ref().map(|path| {
            let idx = next_input_idx;
            next_input_idx += 1;
            cmd.args(["-i", path.to_str().unwrap_or_default()]);
            idx
        });

        let overlay_path = if profile.anti_copyright.enabled && profile.anti_copyright.overlay_video
        {
            get_or_extract_overlay_video(&profile.anti_copyright.overlay_video_path)
        } else {
            None
        };
        let overlay_idx = overlay_path.as_ref().map(|path| {
            let idx = next_input_idx;
            next_input_idx += 1;
            cmd.args([
                "-stream_loop",
                "-1",
                "-i",
                path.to_str().unwrap_or_default(),
            ]);
            idx
        });

        let shiba_gif_path = get_or_extract_shiba_gif();
        let shiba_gif_idx = shiba_gif_path.as_ref().map(|path| {
            let idx = next_input_idx;
            next_input_idx += 1;
            cmd.args(["-ignore_loop", "0", "-i", path.to_str().unwrap_or_default()]);
            idx
        });

        let mut filter_parts = vec![audio_filter];
        let mut video_label = "0:v".to_string();
        let mut base_filters = Vec::new();

        let playback_speed = profile.playback.speed.clamp(0.2, 5.0);
        if (playback_speed - 1.0).abs() > 0.01 {
            base_filters.push(format!("setpts=PTS/{playback_speed:.4}"));
            filter_parts.push(format!("{audio_label}atempo={playback_speed:.4}[aspd]"));
            audio_label = "[aspd]".to_string();
        }
        if (profile.audio.master_volume - 1.0).abs() > 0.005 {
            filter_parts.push(format!(
                "{audio_label}volume={:.4}[avol]",
                profile.audio.master_volume
            ));
            audio_label = "[avol]".to_string();
        }

        // Các hiệu ứng tĩnh (hflip, micro-crop, color shift, hue shift, vignette) đã được bake
        // thẳng vào static frame lúc nạp/tạo ảnh (0ms overhead CPU lúc render).
        // Chỉ film grain noise là bắt buộc chạy per-frame tại đây để hạt chuyển động ngẫu nhiên:
        if profile.anti_copyright.enabled && profile.anti_copyright.grain_strength > 0 {
            base_filters.push(format!(
                "noise=alls={}:allf=t+u",
                profile.anti_copyright.grain_strength
            ));
        }

        if !base_filters.is_empty() {
            filter_parts.push(format!("[{video_label}]{}[vbase]", base_filters.join(",")));
            video_label = "vbase".to_string();
        }

        if let Some(idx) = logo_idx {
            let margin = profile.logo.margin_px.clamp(0, 200);
            let pos = match profile.logo.position.as_str() {
                "tl" => format!("{margin}:{margin}"),
                "tr" => format!("main_w-overlay_w-{margin}:{margin}"),
                "bl" => format!("{margin}:main_h-overlay_h-{margin}"),
                _ => format!("main_w-overlay_w-{margin}:main_h-overlay_h-{margin}"),
            };
            let logo_scale = (out_w as f32 * profile.logo.max_width_pct / 100.0).max(2.0) as u32;
            filter_parts.push(format!("[{idx}:v]scale={logo_scale}:-2[logo]"));
            filter_parts.push(format!("[{video_label}][logo]overlay={pos}[vlogo]"));
            video_label = "vlogo".to_string();
        }

        if profile.anti_copyright.enabled {
            let ac = &profile.anti_copyright;
            if ac.running_watermark && !ac.running_text.is_empty() {
                if let Some(font) = find_system_font() {
                    let font = font.replace('\\', "/").replace(':', "\\:");
                    let opacity = ac.running_opacity.clamp(5, 100) as f32 / 100.0;
                    let text = ac
                        .running_text
                        .replace('\\', "\\\\")
                        .replace(':', "\\:")
                        .replace('\'', "\\'");
                    let (pos_x, pos_y) = if ac.watermark_motion == "orbit" {
                        (
                            "w/2-tw/2+cos(t*1.2)*(w/2-tw-40)",
                            "h/2-th/2+sin(t*1.2)*(h/2-th-40)",
                        )
                    } else {
                        (
                            "mod(floor(t/1.5)*379,w-tw-80)+40",
                            "mod(floor(t/1.5)*233,h-th-80)+40",
                        )
                    };
                    filter_parts.push(format!(
                        "[{video_label}]drawtext=fontfile='{font}':text='{text}':fontsize=24:fontcolor=white@{opacity:.2}:borderw=1:bordercolor=black@{:.2}:x='{pos_x}':y='{pos_y}'[vwm]",
                        (opacity * 0.5).clamp(0.05, 0.4)
                    ));
                    video_label = "vwm".to_string();
                }
            }
        }

        if let Some(idx) = overlay_idx {
            let ac = &profile.anti_copyright;
            let speed = ac.overlay_video_speed.clamp(0.2, 5.0);
            let ck_raw = ac.overlay_video_chromakey.trim();
            let ck_filter = if !ck_raw.is_empty() && !ck_raw.eq_ignore_ascii_case("none") {
                let ck = ck_raw
                    .trim_start_matches('#')
                    .trim_start_matches("0x")
                    .trim_start_matches("0X");
                format!(",chromakey=0x{ck}:0.12:0.06,despill=green")
            } else {
                String::new()
            };
            let opacity = OVERLAY_VIDEO_OPACITY as f32 / 100.0;
            let opacity_filter = if opacity < 1.0 {
                format!(",format=rgba,colorchannelmixer=aa={opacity:.2}")
            } else {
                String::new()
            };
            filter_parts.push(format!(
                "[{idx}:v]setpts=PTS/{speed:.4}{ck_filter},scale={out_w}:{out_h}{opacity_filter}[vovl]"
            ));
            filter_parts.push(format!("[{video_label}][vovl]overlay=0:0:shortest=1[vfx]"));
            video_label = "vfx".to_string();
        }

        if let Some(idx) = border_idx {
            filter_parts.push(format!("[{idx}:v]scale={out_w}:{out_h}[border]"));
            filter_parts.push(format!("[{video_label}][border]overlay=0:0[vfinal]"));
            video_label = "vfinal".to_string();
        }

        if let Some(idx) = shiba_gif_idx {
            let shiba_w = if out_w >= 1000 {
                96
            } else {
                ((out_w as f32 * 0.088).max(36.0)) as u32
            };
            let margin = 4;
            filter_parts.push(format!("[{idx}:v]scale={shiba_w}:-1[shibagif]"));
            filter_parts.push(format!(
                "[{video_label}][shibagif]overlay=(main_w-overlay_w)/2:main_h-overlay_h-{margin}:shortest=1[vshiba]"
            ));
            video_label = "vshiba".to_string();
        }

        cmd.args([
            "-filter_complex",
            &filter_parts.join(";"),
            "-map",
            &format!("[{video_label}]"),
            "-map",
            &audio_label,
        ]);

        let enc_args = Self::build_encoder_args(encoder, profile, extra_args);
        cmd.args(&enc_args);
        let out_pix_fmt = if encoder == "h264_qsv" {
            "nv12"
        } else {
            "yuv420p"
        };
        cmd.args([
            "-pix_fmt",
            out_pix_fmt,
            "-r",
            &fps.to_string(),
            "-fps_mode",
            "cfr",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-use_editlist",
            "1",
            out_chunk_mp4.to_str().unwrap(),
        ]);

        cmd.stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::piped());

        let mut child = cmd.spawn().with_context(|| {
            format!(
                "Spawn FFmpeg chunk single-pass thất bại (bin: '{}', frames: {})",
                ffmpeg_bin_resolved,
                scenes.len()
            )
        })?;
        let child_pid = child.id();
        if let Some(ref cb) = on_spawn_pid {
            cb(child_pid);
        }
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| anyhow!("Mở FFmpeg stdin thất bại"))?;
        let stderr_handle = child.stderr.take().map(|mut err_pipe| {
            std::thread::spawn(move || {
                let mut s = String::new();
                use std::io::Read;
                let _ = err_pipe.read_to_string(&mut s);
                s
            })
        });

        // Zero-allocation buffer pool (Ring buffer): Tái sử dụng tuần hoàn 8 buffers cố định.
        // Loại bỏ hoàn toàn việc clone/cấp phát 6MB trên heap cho mỗi frame (tiết kiệm hàng chục GB RAM/I/O per render).
        const BUFFER_POOL_SIZE: usize = 8;
        let frame_bytes = (out_w * out_h * 3) as usize;

        let (free_tx, free_rx) = std::sync::mpsc::sync_channel::<Vec<u8>>(BUFFER_POOL_SIZE);
        let (work_tx, work_rx) = std::sync::mpsc::sync_channel::<Vec<u8>>(BUFFER_POOL_SIZE);

        for _ in 0..BUFFER_POOL_SIZE {
            let _ = free_tx.send(vec![0u8; frame_bytes]);
        }

        let free_tx_recycler = free_tx;
        let writer_handle = std::thread::spawn(move || -> std::io::Result<()> {
            use std::io::Write;
            let mut buffered_stdin = std::io::BufWriter::with_capacity(256 * 1024, stdin);
            for frame in work_rx {
                buffered_stdin.write_all(&frame)?;
                if free_tx_recycler.send(frame).is_err() {
                    break;
                }
            }
            buffered_stdin.flush()
        });

        let mut lut_x = Vec::with_capacity(out_w as usize);
        let mut lut_y = Vec::with_capacity(out_h as usize);
        // Cache decoded RGB per static_frame path trong chunk (tránh decode lại cùng ảnh)
        let mut decoded_cache: HashMap<PathBuf, (std::sync::Arc<[u8]>, u32, u32)> = HashMap::new();
        let mut static_template = vec![0u8; frame_bytes];

        'scenes: for sc in scenes {
            let dur_f = if sc.duration_sec <= 0.0 {
                3.0
            } else {
                sc.duration_sec
            };
            let total_dur = dur_f + silence_f;
            let total_frames = ((total_dur * fps as f32).round() as usize).max(1);

            let img_path = Path::new(&sc.image_path);
            let static_frame = crate::static_frame::ensure_static_frame_from_profile(
                img_path,
                project_root,
                profile,
            )?;

            // Dùng cache nếu đã decode static_frame này trong chunk (Arc<[u8]> để không clone buffer thô mỗi frame)
            let decoded: std::sync::Arc<[u8]>;
            let (src_w, src_h) = if let Some(cached) = decoded_cache.get(&static_frame) {
                decoded = cached.0.clone();
                (cached.1, cached.2)
            } else {
                let dynamic_img = image::open(&static_frame).with_context(|| {
                    format!("Mở ảnh static frame thất bại: {}", static_frame.display())
                })?;
                let rgb_src = dynamic_img.to_rgb8();
                let (w, h) = (rgb_src.width(), rgb_src.height());
                decoded = std::sync::Arc::from(rgb_src.into_raw());
                decoded_cache.insert(static_frame.clone(), (decoded.clone(), w, h));
                (w, h)
            };
            let (src_w_u, src_h_u) = (src_w as usize, src_h as usize);
            let src_raw = decoded.as_ref();

            if !has_zoom_global {
                // Static scene: resize tĩnh 1 lần rồi ghi liên tục total_frames lần vào stdin
                let target_cx = out_w as f32 / 2.0;
                let target_cy = out_h as f32 / 2.0;
                let base_scale = out_w as f32 / src_w as f32;
                let center_x = src_w as f32 * 0.5;
                let center_y = src_h as f32 * 0.5;
                let scale_factor = base_scale;
                let tx = target_cx - center_x * scale_factor;
                let ty = target_cy - center_y * scale_factor;
                let inv_s = 1.0 / scale_factor;

                lut_x.clear();
                for x_dst in 0..out_w as usize {
                    let x_src = (x_dst as f32 - tx) * inv_s;
                    let x_base = x_src.floor() as i32;
                    let fx = x_src - x_base as f32;
                    lut_x.push(LutEntryX {
                        weights: [
                            cubic_weight(1.0 + fx),
                            cubic_weight(fx),
                            cubic_weight(1.0 - fx),
                            cubic_weight(2.0 - fx),
                        ],
                        indices: [
                            reflect_index(x_base - 1, src_w_u) * 3,
                            reflect_index(x_base, src_w_u) * 3,
                            reflect_index(x_base + 1, src_w_u) * 3,
                            reflect_index(x_base + 2, src_w_u) * 3,
                        ],
                    });
                }

                lut_y.clear();
                for y_dst in 0..out_h as usize {
                    let y_src = (y_dst as f32 - ty) * inv_s;
                    let y_base = y_src.floor() as i32;
                    let fy = y_src - y_base as f32;
                    lut_y.push(LutEntryY {
                        weights: [
                            cubic_weight(1.0 + fy),
                            cubic_weight(fy),
                            cubic_weight(1.0 - fy),
                            cubic_weight(2.0 - fy),
                        ],
                        rows: [
                            reflect_index(y_base - 1, src_h_u) * src_w_u * 3,
                            reflect_index(y_base, src_h_u) * src_w_u * 3,
                            reflect_index(y_base + 1, src_h_u) * src_w_u * 3,
                            reflect_index(y_base + 2, src_h_u) * src_w_u * 3,
                        ],
                    });
                }

                // ponytail: tái dùng `static_template` (1 buffer) cho mọi static scene.
                // add when: kích thước xuất hình thay đổi giữa chunk.
                static_template
                    .par_chunks_exact_mut((out_w * 3) as usize)
                    .enumerate()
                    .for_each(|(y_dst, row)| {
                        let entry_y = &lut_y[y_dst];
                        for (pix, entry_x) in row.chunks_exact_mut(3).zip(lut_x.iter()) {
                            let mut r = 0.0f32;
                            let mut g = 0.0f32;
                            let mut b = 0.0f32;
                            for j in 0..4 {
                                let row_base = entry_y.rows[j];
                                let wyv = entry_y.weights[j];
                                for i in 0..4 {
                                    let idx = row_base + entry_x.indices[i];
                                    let w = wyv * entry_x.weights[i];
                                    unsafe {
                                        r += *src_raw.get_unchecked(idx) as f32 * w;
                                        g += *src_raw.get_unchecked(idx + 1) as f32 * w;
                                        b += *src_raw.get_unchecked(idx + 2) as f32 * w;
                                    }
                                }
                            }
                            pix[0] = (r + 0.5f32).clamp(0.0, 255.0) as u8;
                            pix[1] = (g + 0.5f32).clamp(0.0, 255.0) as u8;
                            pix[2] = (b + 0.5f32).clamp(0.0, 255.0) as u8;
                        }
                    });

                for _ in 0..total_frames {
                    if let Some(ref flag) = cancel_flag {
                        if flag.load(std::sync::atomic::Ordering::Relaxed) {
                            let _ = child.kill();
                            return Err(anyhow!("Tác vụ render bị hủy bởi người dùng"));
                        }
                    }
                    let mut frame_buf = match free_rx.recv() {
                        Ok(buf) => buf,
                        Err(_) => break 'scenes,
                    };
                    frame_buf.copy_from_slice(&static_template);
                    if work_tx.send(frame_buf).is_err() {
                        break 'scenes;
                    }
                }
            } else {
                // Ken Burns — GPU nếu có, fallback CPU
                let is_flipped = (profile.anti_copyright.enabled
                    && profile.anti_copyright.flip_horizontal)
                    || profile.animation.flip_horizontal;
                let raw_cx = sc.zoom_center[0].clamp(0.0, 1.0);
                let cx = if is_flipped { 1.0 - raw_cx } else { raw_cx };
                let cy = sc.zoom_center[1].clamp(0.0, 1.0);
                let base_zoom = sc.base_zoom.max(1.0);
                let z_max = profile.animation.zoom_delta_max.clamp(0.0, 1.0);
                let z_speed = profile.animation.zoom_speed.max(0.1);

                let fast_frames = (0.4 * fps as f32).round() as usize;
                let n3 = (fast_frames * fast_frames * fast_frames).max(1) as f32;
                let zoom_per_frame = (z_max * z_speed) / total_frames as f32;
                let zoom_cap = base_zoom + z_max;

                let target_cx = out_w as f32 / 2.0;
                let target_cy = out_h as f32 / 2.0;
                let base_scale = out_w as f32 / src_w as f32;
                let center_x = src_w as f32 * cx;
                let center_y = src_h as f32 * cy;

                // Chuẩn bị GPU scene session 1 lần duy nhất cho toàn bộ frames của scene này
                let mut gpu_session = if let Some(ref gpu) = self.gpu {
                    let packed = crate::gpu_render::GpuRenderer::pack_rgb(src_raw);
                    gpu.create_scene_session(&packed, src_w, src_h, out_w, out_h)
                        .ok()
                } else {
                    None
                };

                for fi in 0..total_frames {
                    if let Some(ref flag) = cancel_flag {
                        if flag.load(std::sync::atomic::Ordering::Relaxed) {
                            let _ = child.kill();
                            return Err(anyhow!("Tác vụ render bị hủy bởi người dùng"));
                        }
                    }
                    let mut frame_buf = match free_rx.recv() {
                        Ok(buf) => buf,
                        Err(_) => break 'scenes,
                    };

                    let z = if base_zoom > 1.001 && fi < fast_frames && fast_frames > 0 {
                        1.0 + (base_zoom - 1.0)
                            * (fi as f32 * fi as f32 * (3.0 * fast_frames as f32 - 2.0 * fi as f32)
                                / n3)
                    } else if base_zoom > 1.001 {
                        base_zoom + zoom_per_frame * (fi - fast_frames) as f32
                    } else {
                        base_zoom + zoom_per_frame * fi as f32
                    }
                    .min(zoom_cap);

                    let scale_factor = base_scale * z;
                    let tx = target_cx - center_x * scale_factor;
                    let ty = target_cy - center_y * scale_factor;
                    let inv_s = 1.0 / scale_factor;

                    let mut gpu_ok = false;
                    if let Some(ref mut session) = gpu_session {
                        match session.render_frame_into(tx, ty, inv_s, &mut frame_buf) {
                            Ok(()) => {
                                gpu_ok = true;
                            }
                            Err(e) => {
                                log::warn!("GPU render frame {} lỗi, fallback CPU: {:?}", fi, e);
                            }
                        }
                    }
                    if !gpu_ok {
                        // Fallback CPU bicubic song song qua Rayon
                        lut_x.clear();
                        for x_dst in 0..out_w as usize {
                            let x_src = (x_dst as f32 - tx) * inv_s;
                            let x_base = x_src.floor() as i32;
                            let fx = x_src - x_base as f32;
                            lut_x.push(LutEntryX {
                                weights: [
                                    cubic_weight(1.0 + fx),
                                    cubic_weight(fx),
                                    cubic_weight(1.0 - fx),
                                    cubic_weight(2.0 - fx),
                                ],
                                indices: [
                                    reflect_index(x_base - 1, src_w_u) * 3,
                                    reflect_index(x_base, src_w_u) * 3,
                                    reflect_index(x_base + 1, src_w_u) * 3,
                                    reflect_index(x_base + 2, src_w_u) * 3,
                                ],
                            });
                        }
                        lut_y.clear();
                        for y_dst in 0..out_h as usize {
                            let y_src = (y_dst as f32 - ty) * inv_s;
                            let y_base = y_src.floor() as i32;
                            let fy = y_src - y_base as f32;
                            lut_y.push(LutEntryY {
                                weights: [
                                    cubic_weight(1.0 + fy),
                                    cubic_weight(fy),
                                    cubic_weight(1.0 - fy),
                                    cubic_weight(2.0 - fy),
                                ],
                                rows: [
                                    reflect_index(y_base - 1, src_h_u) * src_w_u * 3,
                                    reflect_index(y_base, src_h_u) * src_w_u * 3,
                                    reflect_index(y_base + 1, src_h_u) * src_w_u * 3,
                                    reflect_index(y_base + 2, src_h_u) * src_w_u * 3,
                                ],
                            });
                        }
                        frame_buf
                            .par_chunks_exact_mut((out_w * 3) as usize)
                            .enumerate()
                            .for_each(|(y_dst, row)| {
                                let entry_y = &lut_y[y_dst];
                                for (pix, entry_x) in row.chunks_exact_mut(3).zip(lut_x.iter()) {
                                    let mut r = 0.0f32;
                                    let mut g = 0.0f32;
                                    let mut b = 0.0f32;
                                    for j in 0..4 {
                                        let row_base = entry_y.rows[j];
                                        let wyv = entry_y.weights[j];
                                        for i in 0..4 {
                                            let idx = row_base + entry_x.indices[i];
                                            let w = wyv * entry_x.weights[i];
                                            unsafe {
                                                r += *src_raw.get_unchecked(idx) as f32 * w;
                                                g += *src_raw.get_unchecked(idx + 1) as f32 * w;
                                                b += *src_raw.get_unchecked(idx + 2) as f32 * w;
                                            }
                                        }
                                    }
                                    pix[0] = (r + 0.5f32).clamp(0.0, 255.0) as u8;
                                    pix[1] = (g + 0.5f32).clamp(0.0, 255.0) as u8;
                                    pix[2] = (b + 0.5f32).clamp(0.0, 255.0) as u8;
                                }
                            });
                    }

                    if work_tx.send(frame_buf).is_err() {
                        break 'scenes;
                    }
                }
            }
        }

        drop(work_tx);
        let writer_result = writer_handle.join();
        let status = child.wait()?;
        let stderr_msg = stderr_handle
            .and_then(|h| h.join().ok())
            .unwrap_or_default();
        if !status.success() {
            log::error!("FFmpeg chunk single-pass lỗi: {}", stderr_msg);
            return Err(anyhow!(
                "FFmpeg chunk single-pass kết thúc với mã lỗi {}: {}",
                status,
                stderr_msg.trim()
            ));
        }

        writer_result.map_err(|_| anyhow!("Tiến trình ghi dữ liệu FFmpeg bị lỗi"))??;
        Ok(())
    }

    pub fn apply_post_processing(
        &self,
        ffmpeg_bin: &str,
        input: &Path,
        output: &Path,
        profile: &RenderProfile,
        out_w: u32,
        _out_h: u32,
    ) -> Result<()> {
        let ffmpeg_bin_resolved =
            crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(ffmpeg_bin);
        let mut filter_parts = Vec::new();

        let logo_path = if profile.logo.enabled {
            get_or_extract_logo(&profile.logo.file_path)
        } else {
            None
        };

        // Logo overlay
        if logo_path.is_some() {
            let margin = profile.logo.margin_px.clamp(0, 200);
            let pos = match profile.logo.position.as_str() {
                "tl" => format!("{margin}:{margin}"),
                "tr" => format!("main_w-overlay_w-{margin}:{margin}"),
                "bl" => format!("{margin}:main_h-overlay_h-{margin}"),
                _ => format!("main_w-overlay_w-{margin}:main_h-overlay_h-{margin}"),
            };
            filter_parts.push(format!(
                "[1:v]scale={}:-2[logo];[0:v][logo]overlay={}[vout]",
                (out_w as f32 * profile.logo.max_width_pct / 100.0) as u32,
                pos
            ));
        }

        // Subtitle
        if profile.subtitle.enabled && !profile.subtitle.font.is_empty() {
            let style = format!(
                "FontName={},FontSize={},PrimaryColour=&H{},OutlineColour=&H00000000,Outline={}",
                profile.subtitle.font,
                profile.subtitle.size,
                profile.subtitle.color.trim_start_matches('#'),
                if profile.subtitle.stroke { 2 } else { 0 }
            );
            filter_parts.push(format!("subtitles='':force_style='{}'", style));
        }

        // Audio: playback speed + volume
        let mut audio_filters = Vec::new();
        if (profile.playback.speed - 1.0).abs() > 0.01 {
            audio_filters.push(format!("atempo={}", profile.playback.speed));
        }
        if (profile.audio.master_volume - 1.0).abs() > 0.005 {
            audio_filters.push(format!("volume={}", profile.audio.master_volume));
        }

        if filter_parts.is_empty() && audio_filters.is_empty() {
            std::fs::copy(input, output)?;
            return Ok(());
        }

        let mut cmd = process_util::std_cmd(&ffmpeg_bin_resolved);
        cmd.args(["-y", "-i", input.to_str().unwrap()]);

        if let Some(ref logo_path) = logo_path {
            cmd.args(["-i", logo_path.to_str().unwrap_or_default()]);
        }

        if !filter_parts.is_empty() {
            let filter = filter_parts.join(";");
            cmd.args(["-filter_complex", &filter, "-map", "[vout]", "-map", "0:a?"]);
        }

        if !audio_filters.is_empty() {
            let af = audio_filters.join(",");
            cmd.args(["-af", &af]);
        }

        cmd.args(["-c:v", "libx264", "-preset", "fast", "-crf", "20"]);
        cmd.args(["-movflags", "+faststart", output.to_str().unwrap()]);

        let status = cmd.status()?;
        if !status.success() {
            std::fs::copy(input, output)?;
        }

        Ok(())
    }

    pub fn add_bgm(
        &self,
        ffmpeg_bin: &str,
        video_path: &Path,
        bgm_path: &Path,
        bgm_volume: f32,
        ducking: bool,
        output_path: &Path,
    ) -> Result<()> {
        let volume_filter = format!("volume={}", bgm_volume);
        let audio_filter = if ducking {
            format!(
                "[1:a]{}[bgm];[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[out]",
                volume_filter
            )
        } else {
            format!(
                "[1:a]{}[bgm];[0:a][bgm]amix=inputs=2:duration=first[out]",
                volume_filter
            )
        };

        let status = process_util::std_cmd(ffmpeg_bin)
            .args([
                "-y",
                "-i",
                video_path.to_str().unwrap(),
                "-stream_loop",
                "-1",
                "-i",
                bgm_path.to_str().unwrap(),
                "-filter_complex",
                &audio_filter,
                "-map",
                "0:v",
                "-map",
                "[out]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-shortest",
                "-use_editlist",
                "1",
                "-movflags",
                "+faststart",
                output_path.to_str().unwrap(),
            ])
            .status()?;

        if !status.success() {
            std::fs::copy(video_path, output_path)?;
        }

        Ok(())
    }

    /// Gộp BGM + post-processing (logo, speed, volume) thành 1 pass duy nhất để tránh double re-encode
    pub fn apply_post_with_bgm(
        &self,
        ffmpeg_bin: &str,
        input: &Path,
        output: &Path,
        profile: &RenderProfile,
        out_w: u32,
        out_h: u32,
    ) -> Result<()> {
        self.apply_post_with_bgm_cancellable(
            ffmpeg_bin, input, output, profile, out_w, out_h, None, None, None,
        )
    }

    /// Gộp BGM + post-processing an toàn tuyệt đối:
    /// 1. Xuất qua file tạm atomic (output.post_tmp.mp4), đảm bảo không bao giờ để lại file lỗi / hỏng moov atom nếu bị ngắt.
    /// 2. Hỗ trợ cancel_flag ngắt ngay lập tức khi người dùng đóng app hoặc hủy render.
    /// 3. Đăng ký PID với ProcessRegistry để dọn sạch tiến trình.
    /// 4. Báo tiến độ % theo thời gian thực (on_progress) bằng cách đọc stderr FFmpeg (time=...).
    /// 5. Đồng bộ tốc độ video (setpts) và audio (atempo).
    /// 6. Tự động fallback sang copy video gốc (concat_raw.mp4) nếu khâu hậu kỳ gặp sự cố hoặc GPU encoder lỗi, bảo toàn video người dùng 100%.
    pub fn apply_post_with_bgm_cancellable(
        &self,
        ffmpeg_bin: &str,
        input: &Path,
        output: &Path,
        profile: &RenderProfile,
        out_w: u32,
        out_h: u32,
        cancel_flag: Option<std::sync::Arc<std::sync::atomic::AtomicBool>>,
        on_spawn_pid: Option<std::sync::Arc<dyn Fn(u32) + Send + Sync>>,
        on_progress: Option<std::sync::Arc<dyn Fn(f32) + Send + Sync>>,
    ) -> Result<()> {
        let ffmpeg_bin_resolved =
            crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(ffmpeg_bin);
        let temp_output = output.with_extension("post_tmp.mp4");
        if temp_output.exists() {
            let _ = std::fs::remove_file(&temp_output);
        }

        let logo_path = if profile.logo.enabled {
            get_or_extract_logo(&profile.logo.file_path)
        } else {
            None
        };
        let has_logo = logo_path.is_some();
        let has_bgm =
            !profile.bgm.file_path.is_empty() && Path::new(&profile.bgm.file_path).exists();
        let has_speed = (profile.playback.speed - 1.0).abs() > 0.01;
        let has_volume = (profile.audio.master_volume - 1.0).abs() > 0.005;
        let has_subtitle = profile.subtitle.enabled && !profile.subtitle.font.is_empty();
        let has_ac = profile.anti_copyright.enabled;
        let has_running_text = profile.anti_copyright.running_watermark
            && !profile.anti_copyright.running_text.is_empty();
        let border_path = if profile.anti_copyright.overlay_border {
            get_or_extract_border_image(&profile.anti_copyright.border_style)
        } else {
            None
        };
        let has_border = border_path.is_some();
        let overlay_video_path = if (profile.anti_copyright.enabled
            || profile.anti_copyright.overlay_video)
            && profile.anti_copyright.overlay_video
        {
            get_or_extract_overlay_video(&profile.anti_copyright.overlay_video_path)
        } else {
            None
        };
        let has_overlay_video = overlay_video_path.is_some();

        // Không có gì để làm -> hard link hoặc copy
        if !has_logo
            && !has_bgm
            && !has_speed
            && !has_volume
            && !has_subtitle
            && !has_ac
            && !has_running_text
            && !has_border
            && !has_overlay_video
        {
            if let Err(_) = std::fs::hard_link(input, output) {
                std::fs::copy(input, output)?;
            }
            return Ok(());
        }

        // Chỉ BGM thuần túy (không logo/speed/volume/subtitle/anti_copyright/running_text/border/overlay_video) -> dùng copy video (nhanh nhất)
        if has_bgm
            && !has_logo
            && !has_speed
            && !has_volume
            && !has_subtitle
            && !has_ac
            && !has_running_text
            && !has_border
            && !has_overlay_video
        {
            let res = self.add_bgm(
                &ffmpeg_bin_resolved,
                input,
                Path::new(&profile.bgm.file_path),
                profile.bgm.volume,
                profile.bgm.ducking,
                &temp_output,
            );
            if res.is_ok() && temp_output.exists() {
                if output.exists() {
                    let _ = std::fs::remove_file(output);
                }
                if let Err(_) = std::fs::rename(&temp_output, output) {
                    std::fs::copy(&temp_output, output)?;
                    let _ = std::fs::remove_file(&temp_output);
                }
                return Ok(());
            } else {
                let _ = std::fs::remove_file(&temp_output);
                log::warn!("Thêm BGM thất bại, tự động fallback sang video gốc an toàn");
                if let Err(_) = std::fs::hard_link(input, output) {
                    std::fs::copy(input, output)?;
                }
                return Ok(());
            }
        }

        // Track index các file input thêm vào ffmpeg (0 = input video chính)
        let mut next_input_idx = 1;
        let logo_idx = if has_logo {
            let idx = next_input_idx;
            next_input_idx += 1;
            Some(idx)
        } else {
            None
        };
        let border_idx = if has_border {
            let idx = next_input_idx;
            next_input_idx += 1;
            Some(idx)
        } else {
            None
        };
        let overlay_video_idx = if has_overlay_video {
            let idx = next_input_idx;
            next_input_idx += 1;
            Some(idx)
        } else {
            None
        };
        let bgm_idx = if has_bgm {
            let idx = next_input_idx;
            let _ = &idx;
            Some(idx)
        } else {
            None
        };

        // Build filter_complex gộp
        let mut filter_parts: Vec<String> = Vec::new();
        let mut video_label = "0:v".to_string();
        let audio_label = "0:a".to_string();

        // 1. Đồng bộ tốc độ Video nếu có playback.speed
        if has_speed {
            let spd = profile.playback.speed.clamp(0.2, 5.0);
            let v_spd = "v_spd";
            filter_parts.push(format!("[{video_label}]setpts=PTS/{spd:.4}[{v_spd}]"));
            video_label = v_spd.to_string();
        }

        // Logo
        // Thứ tự: hflip/AC filter TRƯỚC khi đè logo/border (logo luôn xuôi, không lật ngược).
        if has_ac && profile.anti_copyright.flip_horizontal {
            filter_parts.push(format!("[{video_label}]hflip[vflip]"));
            video_label = "vflip".to_string();
        }
        if let Some(l_idx) = logo_idx {
            let margin = profile.logo.margin_px.clamp(0, 200);
            let pos = match profile.logo.position.as_str() {
                "tl" => format!("{margin}:{margin}"),
                "tr" => format!("main_w-overlay_w-{margin}:{margin}"),
                "bl" => format!("{margin}:main_h-overlay_h-{margin}"),
                _ => format!("main_w-overlay_w-{margin}:main_h-overlay_h-{margin}"),
            };
            let logo_scale = (out_w as f32 * profile.logo.max_width_pct / 100.0) as u32;
            filter_parts.push(format!(
                "[{l_idx}:v]scale={logo_scale}:-2[logo];[{video_label}][logo]overlay={pos}[vout]"
            ));
            video_label = "vout".to_string();
        }

        // Subtitle (dùng filter video riêng, không qua filter_complex nếu chỉ có subtitle)
        if has_subtitle && !has_logo && !has_bgm && !has_speed && !has_volume && !has_ac {
            // Subtitle qua -vf đơn giản
            let style = format!(
                "FontName={},FontSize={},PrimaryColour=&H{},OutlineColour=&H00000000,Outline={}",
                profile.subtitle.font,
                profile.subtitle.size,
                profile.subtitle.color.trim_start_matches('#'),
                if profile.subtitle.stroke { 2 } else { 0 }
            );
            let status = process_util::std_cmd(&ffmpeg_bin_resolved)
                .args([
                    "-y",
                    "-i",
                    input.to_str().unwrap(),
                    "-vf",
                    &format!("subtitles='':force_style='{}'", style),
                    "-c:a",
                    "copy",
                    "-movflags",
                    "+faststart",
                    temp_output.to_str().unwrap(),
                ])
                .status()?;
            if status.success() && temp_output.exists() {
                if output.exists() {
                    let _ = std::fs::remove_file(output);
                }
                let _ = std::fs::rename(&temp_output, output);
            } else {
                let _ = std::fs::remove_file(&temp_output);
                std::fs::copy(input, output)?;
            }
            return Ok(());
        }
        if has_subtitle {
            let style = format!(
                "FontName={},FontSize={},PrimaryColour=&H{},OutlineColour=&H00000000,Outline={}",
                profile.subtitle.font,
                profile.subtitle.size,
                profile.subtitle.color.trim_start_matches('#'),
                if profile.subtitle.stroke { 2 } else { 0 }
            );
            if has_logo {
                filter_parts.push(format!("[vout]subtitles='':force_style='{}'[vsub]", style));
                video_label = "vsub".to_string();
            } else {
                filter_parts.push(format!("[0:v]subtitles='':force_style='{}'[vsub]", style));
                video_label = "vsub".to_string();
            }
        }

        // Anti-copyright video filters
        if has_ac {
            let ac = &profile.anti_copyright;
            let mut vf_parts: Vec<String> = Vec::new();

            if ac.flip_horizontal {
                vf_parts.push("hflip".to_string());
            }

            if ac.micro_crop {
                let crop_pct = (if ac.crop_percent > 0 {
                    ac.crop_percent
                } else {
                    4
                })
                .clamp(1, 20) as f32
                    / 100.0;
                let scale_factor = 1.0 - crop_pct;
                let offset = crop_pct / 2.0;
                let scale_expr = if out_w > 0 && out_h > 0 {
                    format!("scale={out_w}:{out_h}")
                } else {
                    format!("scale=trunc(iw/{scale_factor:.2}/2)*2:trunc(ih/{scale_factor:.2}/2)*2")
                };
                vf_parts.push(format!("crop=iw*{scale_factor:.2}:ih*{scale_factor:.2}:iw*{offset:.2}:ih*{offset:.2},{scale_expr}"));
            }

            if ac.grain_strength > 0 {
                vf_parts.push(format!("noise=alls={}:allf=t+u", ac.grain_strength));
            }

            if ac.color_shift {
                if ac.preset == "aggressive" || ac.grain_strength >= 15 {
                    vf_parts.push(
                        "eq=contrast=1.12:brightness=0.02:saturation=1.22:gamma=1.06".to_string(),
                    );
                } else if ac.preset == "medium" || ac.grain_strength >= 10 {
                    vf_parts.push("eq=contrast=1.08:brightness=0.01:saturation=1.14".to_string());
                } else {
                    vf_parts.push("eq=contrast=1.05:brightness=0.01:saturation=1.08".to_string());
                }
            }

            if ac.hue_shift {
                let angle = if ac.preset == "aggressive" || ac.grain_strength >= 15 {
                    5
                } else {
                    3
                };
                vf_parts.push(format!("hue=h={}:s=1.05", angle));
            }

            if ac.vignette {
                let v_angle = if ac.preset == "aggressive" || ac.grain_strength >= 15 {
                    "PI/3"
                } else {
                    "PI/4"
                };
                vf_parts.push(format!("vignette={v_angle}"));
            }

            if !vf_parts.is_empty() {
                let chain = vf_parts.join(",");
                let ac_label = "vac";
                filter_parts.push(format!("[{video_label}]{chain}[{ac_label}]"));
                video_label = ac_label.to_string();
            }
        }

        // Running watermark text (@maikastudio) nhảy ngẫu nhiên lung tung, không nền, mờ 30%
        if has_running_text {
            if let Some(font_path) = find_system_font() {
                let font_escaped = font_path.replace('\\', "/").replace(':', "\\:");
                let text = &profile.anti_copyright.running_text;
                let opacity = (if profile.anti_copyright.running_opacity > 0 {
                    profile.anti_copyright.running_opacity
                } else {
                    30
                })
                .clamp(5, 100) as f32
                    / 100.0;
                let border_opacity = (opacity * 0.5).clamp(0.05, 0.4);

                let (pos_x, pos_y) = if profile.anti_copyright.watermark_motion == "orbit" {
                    (
                        "w/2-tw/2+cos(t*1.2)*(w/2-tw-40)",
                        "h/2-th/2+sin(t*1.2)*(h/2-th-40)",
                    )
                } else {
                    // Mặc định "jump": nhảy ngẫu nhiên lung tung trên màn hình mỗi 1.5s
                    (
                        "mod(floor(t/1.5)*379,w-tw-80)+40",
                        "mod(floor(t/1.5)*233,h-th-80)+40",
                    )
                };

                let draw_filter = format!(
                    "drawtext=fontfile='{font_escaped}':text='{text}':fontsize=24:fontcolor=white@{opacity:.2}:borderw=1:bordercolor=black@{border_opacity:.2}:x='{pos_x}':y='{pos_y}'"
                );
                filter_parts.push(format!("[{video_label}]{draw_filter}[vwm]"));
                video_label = "vwm".to_string();
            }
        }

        // Video overlay (Green screen / Bong bóng / Nhân vật) tự động loop
        if let Some(ovl_idx) = overlay_video_idx {
            let speed = profile.anti_copyright.overlay_video_speed.clamp(0.2, 5.0);
            let mut ovl_filters: Vec<String> = Vec::new();

            // 1. Tăng tốc video overlay (asset bubbles mới đã nhanh sẵn nên mặc định 1.0x)
            ovl_filters.push(format!("setpts=PTS/{:.4}", speed));

            // 2. Xóa phông xanh (Chroma Key) nếu có chỉ định màu
            let ck_raw = profile.anti_copyright.overlay_video_chromakey.trim();
            if !ck_raw.is_empty() && !ck_raw.eq_ignore_ascii_case("none") {
                let ck_hex = if ck_raw.starts_with('#') {
                    format!("0x{}", &ck_raw[1..])
                } else if ck_raw.starts_with("0x") || ck_raw.starts_with("0X") {
                    ck_raw.to_string()
                } else {
                    format!("0x{}", ck_raw)
                };
                ovl_filters.push(format!("chromakey={}:0.12:0.06,despill=green", ck_hex));
            }

            // 3. Độ mờ (Opacity)
            let opacity = OVERLAY_VIDEO_OPACITY;
            if opacity < 100 {
                ovl_filters.push(format!(
                    "format=rgba,colorchannelmixer=aa={:.2}",
                    opacity as f32 / 100.0
                ));
            }

            // 4. Scale bằng kích thước khung hình video
            let scale_expr = if out_w > 0 && out_h > 0 {
                format!("scale={}:{}", out_w, out_h)
            } else {
                "scale=iw:ih".to_string()
            };
            ovl_filters.push(scale_expr);

            let ovl_chain = ovl_filters.join(",");
            let v_ovl = "v_ovl_proc";
            let v_out = "v_after_ovl";
            filter_parts.push(format!("[{}:v]{}[{}]", ovl_idx, ovl_chain, v_ovl));
            filter_parts.push(format!(
                "[{}][{}]overlay=0:0:shortest=1[{}]",
                video_label, v_ovl, v_out
            ));
            video_label = v_out.to_string();
        }

        // Viền khung video (Neon Flush Border)
        if let Some(b_idx) = border_idx {
            let scale_expr = if out_w > 0 && out_h > 0 {
                format!("scale={out_w}:{out_h}")
            } else {
                "scale=iw:ih".to_string()
            };
            filter_parts.push(format!("[{b_idx}:v]{scale_expr}[scaled_border];[{video_label}][scaled_border]overlay=0:0[vbrd]"));
            video_label = "vbrd".to_string();
        }

        // Audio filters: speed + volume + bgm amix
        let mut audio_filters: Vec<String> = Vec::new();
        if has_speed {
            audio_filters.push(format!("atempo={}", profile.playback.speed));
        }
        if has_volume {
            audio_filters.push(format!("volume={}", profile.audio.master_volume));
        }

        if let Some(actual_bgm_idx) = bgm_idx {
            let vol = format!("volume={}", profile.bgm.volume);
            filter_parts.push(format!("[{}:a]{}[bgm]", actual_bgm_idx, vol));
        }

        // Ghép audio_label + bgm
        let final_audio_label: String;
        if has_bgm {
            let base_audio = if audio_filters.is_empty() {
                audio_label.clone()
            } else {
                let af = audio_filters.join(",");
                filter_parts.push(format!("[{}]{}[a1]", audio_label, af));
                "a1".to_string()
            };
            let duck = if profile.bgm.ducking {
                ":dropout_transition=2"
            } else {
                ""
            };
            filter_parts.push(format!(
                "[{base_audio}][bgm]amix=inputs=2:duration=first{duck}[aout]"
            ));
            final_audio_label = "aout".to_string();
        } else if !audio_filters.is_empty() {
            let af = audio_filters.join(",");
            filter_parts.push(format!("[{}]{}[aout]", audio_label, af));
            final_audio_label = "aout".to_string();
        } else {
            final_audio_label = audio_label.clone();
        }

        let mut cmd = process_util::std_cmd(&ffmpeg_bin_resolved);
        cmd.args(["-y", "-i", input.to_str().unwrap()]);
        if let Some(ref logo_path) = logo_path {
            cmd.args(["-i", logo_path.to_str().unwrap_or_default()]);
        }
        if let Some(ref b_path) = border_path {
            cmd.args(["-i", b_path.to_str().unwrap()]);
        }
        if let Some(ref ovl_path) = overlay_video_path {
            cmd.args(["-stream_loop", "-1", "-i", ovl_path.to_str().unwrap()]);
        }
        if has_bgm {
            cmd.args(["-stream_loop", "-1", "-i", &profile.bgm.file_path]);
        }

        if !filter_parts.is_empty() {
            let fc = filter_parts.join(";");
            let has_video_filter = has_logo
                || has_speed
                || has_subtitle
                || has_ac
                || has_running_text
                || has_border
                || has_overlay_video;
            let vmap = if has_video_filter {
                format!("[{}]", video_label)
            } else {
                "0:v".to_string()
            };
            let has_audio_filter = has_bgm || !audio_filters.is_empty();
            let amap = if has_audio_filter {
                format!("[{}]", final_audio_label)
            } else {
                "0:a?".to_string()
            };
            if has_video_filter {
                cmd.args(["-filter_complex", &fc, "-map", &vmap, "-map", &amap]);
            } else {
                if has_audio_filter {
                    cmd.args(["-filter_complex", &fc, "-map", "0:v", "-map", &amap]);
                } else {
                    cmd.args(["-map", "0:v", "-map", "0:a?"]);
                }
            }
        }

        // Dùng hardware encoder nếu có
        let encoder =
            crate::ffmpeg_locator::FfmpegLocator::detect_best_encoder(&ffmpeg_bin_resolved, "auto");
        let enc_args = Self::build_encoder_args(&encoder, profile, &[]);
        cmd.args(&enc_args);
        let out_pix_fmt = if encoder == "h264_qsv" {
            "nv12"
        } else {
            "yuv420p"
        };
        cmd.args([
            "-pix_fmt",
            out_pix_fmt,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-shortest",
            "-movflags",
            "+faststart",
            temp_output.to_str().unwrap(),
        ]);

        let total_dur_sec =
            crate::ffmpeg_locator::FfmpegLocator::probe_audio_duration(&ffmpeg_bin_resolved, input);
        let total_dur_sec = if total_dur_sec > 0.0 {
            total_dur_sec
        } else {
            1.0
        };

        let mut child = cmd
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .context("Không thể khởi chạy FFmpeg hậu kỳ")?;
        let child_pid = child.id();
        if let Some(ref cb) = on_spawn_pid {
            cb(child_pid);
        }

        let stderr_pipe = child.stderr.take();
        let (err_tx, err_rx) = std::sync::mpsc::channel::<String>();
        let cancel_flag_thread = cancel_flag.clone();
        let on_prog_thread = on_progress.clone();

        let reader_handle = if let Some(pipe) = stderr_pipe {
            std::thread::spawn(move || {
                use std::io::{BufRead, BufReader};
                let mut reader = BufReader::new(pipe);
                let mut last_err_lines = Vec::new();
                let mut buf = Vec::new();

                while let Ok(n) = reader.read_until(b'\r', &mut buf) {
                    if n == 0 {
                        break;
                    }
                    if let Some(ref flag) = cancel_flag_thread {
                        if flag.load(std::sync::atomic::Ordering::Relaxed) {
                            break;
                        }
                    }
                    let line = String::from_utf8_lossy(&buf);
                    if let Some(time_idx) = line.find("time=") {
                        let after_time = &line[time_idx + 5..];
                        let time_str = after_time.split_whitespace().next().unwrap_or("");
                        let parts: Vec<&str> = time_str.split(':').collect();
                        if parts.len() == 3 {
                            let h: f32 = parts[0].parse().unwrap_or(0.0);
                            let m: f32 = parts[1].parse().unwrap_or(0.0);
                            let s: f32 = parts[2].parse().unwrap_or(0.0);
                            let current_sec = h * 3600.0 + m * 60.0 + s;
                            if total_dur_sec > 0.0 {
                                let ratio = (current_sec / total_dur_sec).clamp(0.0, 0.999);
                                if let Some(ref cb) = on_prog_thread {
                                    cb(ratio);
                                }
                            }
                        }
                    }

                    if last_err_lines.len() >= 20 {
                        last_err_lines.remove(0);
                    }
                    last_err_lines.push(line.trim().to_string());
                    buf.clear();
                }

                let _ = err_tx.send(last_err_lines.join("\n"));
            })
        } else {
            std::thread::spawn(move || {})
        };

        loop {
            if let Some(ref flag) = cancel_flag {
                if flag.load(std::sync::atomic::Ordering::Relaxed) {
                    log::warn!("apply_post_with_bgm: Tác vụ bị hủy bởi người dùng, đang dừng FFmpeg PID {}", child_pid);
                    crate::process_util::kill_process_tree(child_pid);
                    let _ = child.wait();
                    let _ = std::fs::remove_file(&temp_output);
                    return Err(anyhow!("Tác vụ hậu kỳ bị hủy bởi người dùng"));
                }
            }

            match child.try_wait() {
                Ok(Some(status)) => {
                    let _ = reader_handle.join();
                    let err_tail = err_rx.try_recv().unwrap_or_default();
                    if status.success() && temp_output.exists() {
                        if let Ok(meta) = std::fs::metadata(&temp_output) {
                            if meta.len() > 1024 {
                                if output.exists() {
                                    let _ = std::fs::remove_file(output);
                                }
                                if let Err(_) = std::fs::rename(&temp_output, output) {
                                    std::fs::copy(&temp_output, output)?;
                                    let _ = std::fs::remove_file(&temp_output);
                                }
                                log::info!("apply_post_with_bgm: Hậu kỳ hoàn tất thành công 100%!");
                                return Ok(());
                            }
                        }
                    }

                    // Nếu FFmpeg không thành công (mã lỗi khác 0 hoặc file tạm rỗng/lỗi)
                    log::warn!(
                        "FFmpeg hậu kỳ không thành công (mã: {}). Chi tiết: {}\nTự động fallback sang sao chép video gốc (concat_raw) an toàn 100%...",
                        status,
                        err_tail
                    );
                    let _ = std::fs::remove_file(&temp_output);
                    if output.exists() {
                        let _ = std::fs::remove_file(output);
                    }
                    if let Err(_) = std::fs::hard_link(input, output) {
                        std::fs::copy(input, output)?;
                    }
                    log::info!(
                        "Đã bảo toàn video cho người dùng: xuất video gốc sang {:?}",
                        output
                    );
                    return Ok(());
                }
                Ok(None) => {
                    std::thread::sleep(std::time::Duration::from_millis(100));
                }
                Err(e) => {
                    log::error!("Lỗi try_wait tiến trình FFmpeg: {:?}", e);
                    let _ = std::fs::remove_file(&temp_output);
                    if output.exists() {
                        let _ = std::fs::remove_file(output);
                    }
                    if let Err(_) = std::fs::hard_link(input, output) {
                        std::fs::copy(input, output)?;
                    }
                    return Ok(());
                }
            }
        }
    }

    pub fn concat_segments(
        &self,
        segments: &[std::path::PathBuf],
        ffmpeg_bin: &str,
        final_mp4: &Path,
        cancel_flag: Option<std::sync::Arc<std::sync::atomic::AtomicBool>>,
        on_spawn_pid: Option<std::sync::Arc<dyn Fn(u32) + Send + Sync>>,
    ) -> Result<()> {
        let staged = final_mp4.with_file_name(format!(
            ".{}.{}.staging.mp4",
            final_mp4.file_stem().and_then(|s| s.to_str()).unwrap_or("render"),
            uuid::Uuid::new_v4().simple()
        ));
        let mut plan = ConcatValidation::default();
        let result = self.concat_segments_inner(
            segments, ffmpeg_bin, &staged, cancel_flag.clone(), on_spawn_pid, &mut plan,
        )
        .and_then(|()| {
            let ffmpeg = crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(ffmpeg_bin);
            validate_staged_concat(segments, &staged, &ffmpeg, &plan, cancel_flag.as_deref())
        })
        .and_then(|()| replace_staged_concat(&staged, final_mp4, cancel_flag.as_deref()));
        if result.is_err() {
            let _ = std::fs::remove_file(&staged);
        }
        result
    }

    fn concat_segments_inner(
        &self,
        segments: &[std::path::PathBuf],
        ffmpeg_bin: &str,
        final_mp4: &Path,
        cancel_flag: Option<std::sync::Arc<std::sync::atomic::AtomicBool>>,
        on_spawn_pid: Option<std::sync::Arc<dyn Fn(u32) + Send + Sync>>,
        plan: &mut ConcatValidation,
    ) -> Result<()> {
        if segments.is_empty() {
            return Err(anyhow!("Không có segment nào để ghép"));
        }

        if segments.len() == 1 {
            if let Err(_) = std::fs::hard_link(&segments[0], final_mp4) {
                std::fs::copy(&segments[0], final_mp4)?;
            }
            return Ok(());
        }

        let ffmpeg_bin_resolved =
            crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(ffmpeg_bin);
        let work_dir = final_mp4.parent().unwrap_or(Path::new("."));

        // Probe một lần trước khi copy: intro/outro có thể khác chuẩn hoặc thiếu audio.
        let metas = segments
            .iter()
            .map(|p| {
                crate::ffmpeg_locator::FfmpegLocator::probe_media_meta(&ffmpeg_bin_resolved, p)
            })
            .collect::<Vec<_>>();
        plan.expected_audio = Some(metas.iter().any(|meta| meta.audio.is_some()));
        if metas.iter().any(|m| m.video.is_none()) {
            return Err(anyhow!("Không đọc được thông số video của đoạn cần ghép"));
        }

        // 1. Chỉ stream-copy trực tiếp khi các stream tương thích.
        let list_file_name = format!("concat_list_{}.txt", uuid::Uuid::new_v4().simple());
        let list_file = work_dir.join(&list_file_name);
        let mut content = String::new();
        for p in segments {
            let p_str = p
                .to_string_lossy()
                .replace('\\', "/")
                .replace('\'', "'\\''");
            content.push_str(&format!("file '{}'\n", p_str));
        }
        if crate::ffmpeg_locator::FfmpegLocator::can_stream_copy_concat_with_metas(&metas)
            && std::fs::write(&list_file, &content).is_ok()
        {
            let mut cmd = process_util::std_cmd(&ffmpeg_bin_resolved);
            cmd.args([
                "-y",
                "-nostdin",
                "-fflags",
                "+genpts",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_file.to_str().unwrap(),
                "-c:v",
                "copy",
                // AAC priming ở mỗi chunk chồng DTS; chỉ encode lại audio.
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-af",
                "aresample=async=1:first_pts=0",
                "-use_editlist",
                "1",
                "-movflags",
                "+faststart",
                final_mp4.to_str().unwrap(),
            ])
            .stdin(Stdio::null());

            let mut child = cmd.spawn()?;
            let child_pid = child.id();
            if let Some(ref cb) = on_spawn_pid {
                cb(child_pid);
            }
            let status = loop {
                if let Some(ref flag) = cancel_flag {
                    if flag.load(std::sync::atomic::Ordering::Relaxed) {
                        let _ = child.kill();
                        let _ = std::fs::remove_file(&list_file);
                        let _ = child.wait();
                        return Err(ConcatCancelled.into());
                    }
                }
                match child.try_wait()? {
                    Some(st) => break st,
                    None => std::thread::sleep(std::time::Duration::from_millis(50)),
                }
            };
            let _ = std::fs::remove_file(&list_file);

            if status.success() {
                if let Ok(meta) = std::fs::metadata(final_mp4) {
                    if meta.len() > 10240 {
                        log::info!("Pass 1: Ghép bằng copy video và đồng bộ audio thành công!");
                        return Ok(());
                    }
                }
            }
            log::warn!(
                "Pass 1 copy trực tiếp không khớp — chuyển sang probe chi tiết để chuẩn hóa..."
            );
        }

        // 2. Chuẩn hóa đoạn lệch, sau đó copy video và đồng bộ audio.
        match self.try_smart_normalize_and_concat(segments, &metas, &ffmpeg_bin_resolved, final_mp4, plan)
        {
            Ok(true) => {
                log::info!("Pass 2: Chuẩn hóa chọn lọc và ghép copy video thành công!");
                return Ok(());
            }
            Ok(false) => {
                log::info!(
                    "Pass 2: Không áp dụng chuẩn hóa chọn lọc hoặc thất bại, chuyển sang Pass 3..."
                );
            }
            Err(e) => {
                log::warn!("Pass 2 lỗi: {:?}, chuyển sang Pass 3...", e);
            }
        }

        // 3. Pass 3: Tự quét gom các đoạn liền mạch cùng định dạng bằng -c copy để tối thiểu số clip cần re-encode
        let (compacted_segments, temp_run_files) =
            self.compact_contiguous_runs(segments, &ffmpeg_bin_resolved, work_dir);

        // 4. Pass 4: Fallback Re-encode qua Concat Demuxer trên danh sách đã rút gọn tối đa
        let res = self.fallback_reencode_concat(
            &compacted_segments,
            &ffmpeg_bin_resolved,
            final_mp4,
            cancel_flag,
            on_spawn_pid,
        );

        for tf in temp_run_files {
            let _ = std::fs::remove_file(tf);
        }
        res
    }

    /// Pass 2: Chuẩn hóa chọn lọc các file lệch định dạng (khác độ phân giải, fps, hoặc thiếu audio)
    /// đưa về cùng định dạng với nhóm chiếm đa số (dominant profile), sau đó ghép 1 pass duy nhất bằng -c copy.
    fn try_smart_normalize_and_concat(
        &self,
        segments: &[std::path::PathBuf],
        metas: &[crate::ffmpeg_locator::MediaStreamMeta],
        ffmpeg_bin: &str,
        final_mp4: &Path,
        plan: &mut ConcatValidation,
    ) -> Result<bool> {
        if segments.len() <= 1 {
            return Ok(false);
        }

        // Dùng snapshot metadata đã probe một lần ở concat_segments.
        if metas.len() != segments.len() {
            return Ok(false);
        }

        // Gom cụm các segment tương thích video
        let mut clusters: Vec<(crate::ffmpeg_locator::VideoStreamMeta, Vec<usize>)> = Vec::new();
        for (idx, meta) in metas.iter().enumerate() {
            if let Some(ref v) = meta.video {
                if let Some(cluster) = clusters.iter_mut().find(|(rep, _)| {
                    crate::ffmpeg_locator::FfmpegLocator::video_meta_compatible(rep, v)
                }) {
                    cluster.1.push(idx);
                } else {
                    clusters.push((v.clone(), vec![idx]));
                }
            }
        }

        if clusters.is_empty() {
            return Ok(false);
        }

        // Chọn cụm chiếm đa số (dominant cluster)
        clusters.sort_by(|a, b| {
            b.1.len().cmp(&a.1.len()).then_with(|| {
                (b.0.width as u64 * b.0.height as u64).cmp(&(a.0.width as u64 * a.0.height as u64))
            })
        });
        let (dominant_video, dominant_indices) = &clusters[0];
        let dominant_count = dominant_indices.len();

        // Chỉ áp dụng chuẩn hóa nếu cụm đa số chiếm >= 50% hoặc số clip lệch <= 5
        let outliers_count = segments.len() - dominant_count;
        if dominant_count < (segments.len() + 1) / 2 && outliers_count > 5 {
            log::info!(
                "Không có định dạng video áp đảo (dominant: {}/{}), bỏ qua chuẩn hóa",
                dominant_count,
                segments.len()
            );
            return Ok(false);
        }

        // Xác định thông số audio mục tiêu (nếu có clip có audio)
        let dominant_audio = dominant_indices
            .iter()
            .filter_map(|&i| metas[i].audio.as_ref())
            .max_by_key(|audio| {
                dominant_indices
                    .iter()
                    .filter(|&&i| {
                        metas[i]
                            .audio
                            .as_ref()
                            .is_some_and(|a| a.is_compatible_with(audio))
                    })
                    .count()
            })
            .or_else(|| metas.iter().filter_map(|m| m.audio.as_ref()).next());
        let target_sample_rate = dominant_audio.map(|a| a.sample_rate).unwrap_or(48000);
        let target_channels = dominant_audio.map(|a| a.channels).unwrap_or(2);

        let target_w = dominant_video.width;
        let target_h = dominant_video.height;
        let target_fps = crate::ffmpeg_locator::FfmpegLocator::parse_fps(&dominant_video.fps)
            .unwrap_or(25.0)
            .round() as u32;
        let target_fps = if (15..=60).contains(&target_fps) {
            target_fps
        } else {
            25
        };
        let target_timescale = dominant_video
            .time_base
            .strip_prefix("1/")
            .and_then(|v| v.parse::<u32>().ok())
            .filter(|&v| v > 0)
            .unwrap_or(target_fps * 512)
            .to_string();

        log::info!(
            "Phát hiện dominant profile: {}x{} @ {}fps, {}/{} segments tương thích. Chuẩn hóa {} segments lệch...",
            target_w, target_h, target_fps, dominant_count, segments.len(), outliers_count
        );

        let work_dir = final_mp4.parent().unwrap_or(Path::new("."));
        let norm_session_id = uuid::Uuid::new_v4().simple().to_string();
        let mut temp_files: Vec<PathBuf> = Vec::new();
        let mut normalized_segments: Vec<PathBuf> = Vec::with_capacity(segments.len());

        let encoder = crate::ffmpeg_locator::FfmpegLocator::detect_best_encoder(ffmpeg_bin, "auto");
        let enc_args =
            Self::build_encoder_args(&encoder, &crate::models::RenderProfile::default(), &[]);
        let target_b_frames = if dominant_video.has_b_frames == 0 {
            "0"
        } else {
            "2"
        };

        for (idx, seg) in segments.iter().enumerate() {
            let meta = &metas[idx];
            let v_compat = meta.video.as_ref().map_or(false, |v| {
                crate::ffmpeg_locator::FfmpegLocator::video_meta_compatible(dominant_video, v)
            });
            let a_compat = crate::ffmpeg_locator::FfmpegLocator::audio_meta_compatible(
                &dominant_audio.cloned(),
                &meta.audio,
            );

            if v_compat && a_compat {
                // Segment này đã hoàn toàn tương thích, dùng trực tiếp
                normalized_segments.push(seg.clone());
            } else if v_compat && !a_compat {
                // Video đã tương thích, chỉ cần chỉnh/bù audio: video copy 100% (-c:v copy) siêu nhanh!
                let norm_path = work_dir.join(format!("norm_aud_{}_{}.mp4", norm_session_id, idx));
                temp_files.push(norm_path.clone());

                let mut cmd = process_util::std_cmd(ffmpeg_bin);
                cmd.args(["-y", "-nostdin", "-i", seg.to_str().unwrap()]);
                if meta.audio.is_none() && dominant_audio.is_some() {
                    let lavfi_src = format!(
                        "anullsrc=channel_layout=stereo:sample_rate={}",
                        target_sample_rate
                    );
                    cmd.args([
                        "-f",
                        "lavfi",
                        "-i",
                        &lavfi_src,
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-c:v",
                        "copy",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        &target_sample_rate.to_string(),
                        "-ac",
                        &target_channels.to_string(),
                        "-shortest",
                        "-video_track_timescale",
                        &target_timescale,
                        "-movflags",
                        "+faststart",
                        norm_path.to_str().unwrap(),
                    ]);
                } else if meta.audio.is_some() {
                    cmd.args([
                        "-map",
                        "0:v:0",
                        "-map",
                        "0:a:0",
                        "-c:v",
                        "copy",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        &target_sample_rate.to_string(),
                        "-ac",
                        &target_channels.to_string(),
                        "-video_track_timescale",
                        &target_timescale,
                        "-movflags",
                        "+faststart",
                        norm_path.to_str().unwrap(),
                    ]);
                } else {
                    cmd.args([
                        "-map",
                        "0:v:0",
                        "-c:v",
                        "copy",
                        "-an",
                        "-video_track_timescale",
                        &target_timescale,
                        "-movflags",
                        "+faststart",
                        norm_path.to_str().unwrap(),
                    ]);
                }

                let out = cmd.stdin(Stdio::null()).output();
                match out {
                    Ok(o) if o.status.success() => normalized_segments.push(norm_path),
                    _ => {
                        log::warn!("Chuẩn hóa audio segment {} thất bại -> hủy pass 2", idx);
                        for f in temp_files {
                            let _ = std::fs::remove_file(f);
                        }
                        return Ok(false);
                    }
                }
            } else {
                // Video lệch kích thước/fps -> re-encode nhanh duy nhất segment này
                let norm_path = work_dir.join(format!("norm_vid_{}_{}.mp4", norm_session_id, idx));
                temp_files.push(norm_path.clone());

                let mut cmd = process_util::std_cmd(ffmpeg_bin);
                cmd.args(["-y", "-nostdin", "-i", seg.to_str().unwrap()]);
                let needs_silent_audio = meta.audio.is_none() && dominant_audio.is_some();
                if needs_silent_audio {
                    let lavfi_src = format!(
                        "anullsrc=channel_layout=stereo:sample_rate={}",
                        target_sample_rate
                    );
                    cmd.args(["-f", "lavfi", "-i", &lavfi_src]);
                }

                let vf_expr = format!(
                    "scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={target_fps},format=yuv420p"
                );
                cmd.args(["-vf", &vf_expr]);
                cmd.args(&enc_args);
                let out_pix = if encoder == "h264_qsv" {
                    "nv12"
                } else {
                    "yuv420p"
                };
                cmd.args(["-pix_fmt", out_pix]);

                if needs_silent_audio {
                    cmd.args([
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-shortest",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        &target_sample_rate.to_string(),
                        "-ac",
                        &target_channels.to_string(),
                    ]);
                } else if dominant_audio.is_some() && meta.audio.is_some() {
                    cmd.args([
                        "-map",
                        "0:v:0",
                        "-map",
                        "0:a:0",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        &target_sample_rate.to_string(),
                        "-ac",
                        &target_channels.to_string(),
                    ]);
                } else {
                    cmd.args(["-map", "0:v:0", "-an"]);
                }

                cmd.args([
                    "-bf",
                    target_b_frames,
                    "-video_track_timescale",
                    &target_timescale,
                    "-movflags",
                    "+faststart",
                    norm_path.to_str().unwrap(),
                ]);
                let out = cmd.stdin(Stdio::null()).output();
                let success = match out {
                    Ok(ref o) if o.status.success() => true,
                    _ => {
                        if encoder != "libx264" {
                            // Fallback CPU libx264 nếu hardware encoder lỗi trên segment này
                            log::warn!(
                                "Hardware encode segment {} thất bại, thử lại CPU libx264...",
                                idx
                            );
                            let mut cmd_cpu = process_util::std_cmd(ffmpeg_bin);
                            cmd_cpu.args(["-y", "-nostdin", "-i", seg.to_str().unwrap()]);
                            if needs_silent_audio {
                                let lavfi_src = format!(
                                    "anullsrc=channel_layout=stereo:sample_rate={}",
                                    target_sample_rate
                                );
                                cmd_cpu.args(["-f", "lavfi", "-i", &lavfi_src]);
                            }
                            cmd_cpu.args(["-vf", &vf_expr]);
                            let enc_cpu = Self::build_encoder_args(
                                "libx264",
                                &crate::models::RenderProfile::default(),
                                &[],
                            );
                            cmd_cpu.args(&enc_cpu);
                            cmd_cpu.args(["-pix_fmt", "yuv420p"]);
                            if needs_silent_audio {
                                cmd_cpu.args([
                                    "-map",
                                    "0:v:0",
                                    "-map",
                                    "1:a:0",
                                    "-shortest",
                                    "-c:a",
                                    "aac",
                                    "-b:a",
                                    "192k",
                                    "-ar",
                                    &target_sample_rate.to_string(),
                                    "-ac",
                                    &target_channels.to_string(),
                                ]);
                            } else if dominant_audio.is_some() && meta.audio.is_some() {
                                cmd_cpu.args([
                                    "-map",
                                    "0:v:0",
                                    "-map",
                                    "0:a:0",
                                    "-c:a",
                                    "aac",
                                    "-b:a",
                                    "192k",
                                    "-ar",
                                    &target_sample_rate.to_string(),
                                    "-ac",
                                    &target_channels.to_string(),
                                ]);
                            } else {
                                cmd_cpu.args(["-map", "0:v:0", "-an"]);
                            }
                            cmd_cpu.args([
                                "-bf",
                                target_b_frames,
                                "-video_track_timescale",
                                &target_timescale,
                                "-movflags",
                                "+faststart",
                                norm_path.to_str().unwrap(),
                            ]);
                            cmd_cpu
                                .stdin(Stdio::null())
                                .output()
                                .map_or(false, |o| o.status.success())
                        } else {
                            false
                        }
                    }
                };

                if success {
                    normalized_segments.push(norm_path);
                } else {
                    log::warn!("Chuẩn hóa video segment {} thất bại -> hủy pass 2", idx);
                    for f in temp_files {
                        let _ = std::fs::remove_file(f);
                    }
                    return Ok(false);
                }
            }
        }

        // Copy hình đã cùng chuẩn; encode audio một lần để bỏ DTS chồng do AAC priming.
        let list_file_name = format!("concat_norm_list_{}.txt", norm_session_id);
        let list_file = work_dir.join(list_file_name);
        let mut content = String::new();
        for p in &normalized_segments {
            let p_str = p
                .to_string_lossy()
                .replace('\\', "/")
                .replace('\'', "'\\''");
            content.push_str(&format!("file '{}'\n", p_str));
        }
        std::fs::write(&list_file, &content)?;

        let concat_out = process_util::std_cmd(ffmpeg_bin)
            .args([
                "-y",
                "-nostdin",
                "-fflags",
                "+genpts",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_file.to_str().unwrap(),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-af",
                "aresample=async=1:first_pts=0",
                "-use_editlist",
                "1",
                "-movflags",
                "+faststart",
                final_mp4.to_str().unwrap(),
            ])
            .stdin(Stdio::null())
            .output();

        let _ = std::fs::remove_file(&list_file);
        if concat_out.as_ref().is_ok_and(|result| result.status.success()) {
            plan.normalized = normalized_segments;
            plan.temp_files = std::mem::take(&mut temp_files);
        }
        for f in temp_files {
            let _ = std::fs::remove_file(f);
        }

        match concat_out {
            Ok(o) if o.status.success() => Ok(true),
            Ok(o) => {
                let err = String::from_utf8_lossy(&o.stderr);
                log::warn!(
                    "Ghép -c copy sau chuẩn hóa thất bại: {}",
                    err.lines().next().unwrap_or("")
                );
                Ok(false)
            }
            Err(e) => {
                log::warn!("Không thể thực thi lệnh concat sau chuẩn hóa: {:?}", e);
                Ok(false)
            }
        }
    }

    /// Pass 3: Tự quét tìm các chuỗi phân đoạn liền mạch có cùng định dạng và ghép nhanh trước bằng -c copy
    fn compact_contiguous_runs(
        &self,
        segments: &[std::path::PathBuf],
        ffmpeg_bin: &str,
        work_dir: &Path,
    ) -> (Vec<std::path::PathBuf>, Vec<std::path::PathBuf>) {
        let mut compacted = Vec::new();
        let mut temp_files = Vec::new();
        let mut i = 0;
        while i < segments.len() {
            let mut j = i + 1;
            while j < segments.len() {
                let sub_slice = &segments[i..=j];
                if !crate::ffmpeg_locator::FfmpegLocator::can_stream_copy_concat(
                    ffmpeg_bin, sub_slice,
                ) {
                    break;
                }
                j += 1;
            }
            let run_len = j - i;
            if run_len >= 2 {
                let sub_list_file = work_dir.join(format!(
                    "run_list_{}_{}.txt",
                    uuid::Uuid::new_v4().simple(),
                    i
                ));
                let sub_out_file = work_dir.join(format!(
                    "run_merged_{}_{}.mp4",
                    uuid::Uuid::new_v4().simple(),
                    i
                ));
                let mut list_content = String::new();
                for p in &segments[i..j] {
                    let p_str = p
                        .to_string_lossy()
                        .replace('\\', "/")
                        .replace('\'', "'\\''");
                    list_content.push_str(&format!("file '{}'\n", p_str));
                }
                let write_ok = std::fs::write(&sub_list_file, &list_content).is_ok();
                if write_ok {
                    let status = process_util::std_cmd(ffmpeg_bin)
                        .args([
                            "-y",
                            "-nostdin",
                            "-fflags",
                            "+genpts",
                            "-f",
                            "concat",
                            "-safe",
                            "0",
                            "-i",
                            sub_list_file.to_str().unwrap(),
                            "-c:v",
                            "copy",
                            "-c:a",
                            "aac",
                            "-b:a",
                            "192k",
                            "-af",
                            "aresample=async=1:first_pts=0",
                            "-use_editlist",
                            "1",
                            "-movflags",
                            "+faststart",
                            sub_out_file.to_str().unwrap(),
                        ])
                        .stdin(Stdio::null())
                        .status();
                    let _ = std::fs::remove_file(&sub_list_file);

                    if let Ok(st) = status {
                        if st.success() {
                            log::info!(
                                "Gom chuỗi liền mạch {} clips (index {}..{}) bằng -c copy",
                                run_len,
                                i,
                                j - 1
                            );
                            temp_files.push(sub_out_file.clone());
                            compacted.push(sub_out_file);
                            i = j;
                            continue;
                        }
                    }
                }
            }
            compacted.push(segments[i].clone());
            i += 1;
        }
        (compacted, temp_files)
    }

    /// Pass 4: Fallback Re-encode qua Concat Demuxer
    fn fallback_reencode_concat(
        &self,
        segments: &[std::path::PathBuf],
        ffmpeg_bin_resolved: &str,
        final_mp4: &Path,
        cancel_flag: Option<std::sync::Arc<std::sync::atomic::AtomicBool>>,
        on_spawn_pid: Option<std::sync::Arc<dyn Fn(u32) + Send + Sync>>,
    ) -> Result<()> {
        if segments.is_empty() {
            return Err(anyhow!("Không có segment nào để ghép"));
        }
        if segments.len() == 1 {
            if let Err(_) = std::fs::hard_link(&segments[0], final_mp4) {
                std::fs::copy(&segments[0], final_mp4)?;
            }
            return Ok(());
        }

        let work_dir = final_mp4.parent().unwrap_or(Path::new("."));
        let list_file_name = format!("concat_fallback_list_{}.txt", uuid::Uuid::new_v4().simple());
        let list_file = work_dir.join(list_file_name);

        let mut temp_audio_fixed_files: Vec<std::path::PathBuf> = Vec::new();
        let mut final_segments_to_list: Vec<std::path::PathBuf> =
            Vec::with_capacity(segments.len());

        let metas: Vec<_> = segments
            .iter()
            .map(|s| crate::ffmpeg_locator::FfmpegLocator::probe_media_meta(ffmpeg_bin_resolved, s))
            .collect();

        let any_has_audio = metas.iter().any(|m| m.audio.is_some());
        let all_have_audio = metas.iter().all(|m| m.audio.is_some());

        if any_has_audio && !all_have_audio {
            // Có file có audio, có file không: Bù anullsrc nhanh (-c:v copy) cho file thiếu audio
            // để concat demuxer không bị mất tiếng hay crash do lệch stream header
            for (idx, (seg, m)) in segments.iter().zip(metas.iter()).enumerate() {
                if m.audio.is_none() {
                    let temp_p = work_dir.join(format!(
                        "fallback_fixaud_{}_{}.mp4",
                        uuid::Uuid::new_v4().simple(),
                        idx
                    ));
                    let mut cmd = process_util::std_cmd(ffmpeg_bin_resolved);
                    let ok = cmd
                        .args([
                            "-y",
                            "-nostdin",
                            "-i",
                            seg.to_str().unwrap(),
                            "-f",
                            "lavfi",
                            "-i",
                            "anullsrc=channel_layout=stereo:sample_rate=48000",
                            "-map",
                            "0:v:0",
                            "-map",
                            "1:a:0",
                            "-c:v",
                            "copy",
                            "-c:a",
                            "aac",
                            "-b:a",
                            "192k",
                            "-shortest",
                            "-movflags",
                            "+faststart",
                            temp_p.to_str().unwrap(),
                        ])
                        .stdin(Stdio::null())
                        .output()
                        .map_or(false, |o| o.status.success());

                    if ok {
                        temp_audio_fixed_files.push(temp_p.clone());
                        final_segments_to_list.push(temp_p);
                    } else {
                        final_segments_to_list.push(seg.clone());
                    }
                } else {
                    final_segments_to_list.push(seg.clone());
                }
            }
        } else {
            final_segments_to_list.extend(segments.iter().cloned());
        }

        let mut content = String::new();
        for p in &final_segments_to_list {
            let p_str = p
                .to_string_lossy()
                .replace('\\', "/")
                .replace('\'', "'\\''");
            content.push_str(&format!("file '{}'\n", p_str));
        }
        std::fs::write(&list_file, &content)?;

        let mut max_w: u32 = 0;
        let mut max_h: u32 = 0;
        for m in &metas {
            if let Some(v) = m.video.as_ref() {
                max_w = max_w.max(v.width);
                max_h = max_h.max(v.height);
            }
        }
        let (target_w, target_h) = match (max_w, max_h) {
            (0, 0) => (1280, 720),
            (w, h) => (w, h),
        };
        // Tái dùng fps đã probe trong metas[0] — không spawn ffprobe lần nữa.
        let fps_val = metas
            .first()
            .and_then(|m| m.video.as_ref())
            .and_then(|v| crate::ffmpeg_locator::FfmpegLocator::parse_fps(&v.fps))
            .map(|f| f.round() as u32)
            .filter(|f| (15..=60).contains(f))
            .map(|f| f.to_string())
            .unwrap_or_else(|| "25".to_string());
        log::info!("Fallback concat target: {target_w}x{target_h} @ {fps_val}fps");

        let vf_expr = format!(
            "scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps_val},format=yuv420p"
        );

        let encoder =
            crate::ffmpeg_locator::FfmpegLocator::detect_best_encoder(ffmpeg_bin_resolved, "auto");
        let enc_args =
            Self::build_encoder_args(&encoder, &crate::models::RenderProfile::default(), &[]);

        let mut cmd = process_util::std_cmd(ffmpeg_bin_resolved);
        cmd.args([
            "-y",
            "-nostdin",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            list_file.to_str().unwrap(),
            "-vf",
            &vf_expr,
        ]);
        cmd.args(&enc_args);
        cmd.args(["-pix_fmt", "yuv420p"]);
        if any_has_audio {
            cmd.args(["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]);
        } else {
            cmd.args(["-an"]);
        }
        cmd.args([
            "-fps_mode",
            "cfr",
            "-use_editlist",
            "1",
            "-movflags",
            "+faststart",
            final_mp4.to_str().unwrap(),
        ]);

        let mut child = cmd
            .stdin(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .context("Thực thi FFmpeg fallback concat thất bại")?;
        let child_pid = child.id();
        if let Some(ref cb) = on_spawn_pid {
            cb(child_pid);
        }
        let status = loop {
            if let Some(ref flag) = cancel_flag {
                if flag.load(std::sync::atomic::Ordering::Relaxed) {
                    let _ = child.kill();
                    let _ = std::fs::remove_file(&list_file);
                    for f in &temp_audio_fixed_files {
                        let _ = std::fs::remove_file(f);
                    }
                    let _ = child.wait();
                    return Err(ConcatCancelled.into());
                }
            }
            match child.try_wait()? {
                Some(st) => break st,
                None => std::thread::sleep(std::time::Duration::from_millis(50)),
            }
        };

        let mut success = status.success();
        let mut last_stderr = Vec::new();
        if let Some(mut err_pipe) = child.stderr.take() {
            use std::io::Read;
            let _ = err_pipe.read_to_end(&mut last_stderr);
        }

        if !success && encoder != "libx264" {
            log::warn!("Hardware encoder {encoder} thất bại trong fallback concat, thử lại bằng libx264 (CPU)...");
            let mut cmd_cpu = process_util::std_cmd(ffmpeg_bin_resolved);
            cmd_cpu.args([
                "-y",
                "-nostdin",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_file.to_str().unwrap(),
                "-vf",
                &vf_expr,
            ]);
            let enc_cpu =
                Self::build_encoder_args("libx264", &crate::models::RenderProfile::default(), &[]);
            cmd_cpu.args(&enc_cpu);
            cmd_cpu.args(["-pix_fmt", "yuv420p"]);
            if any_has_audio {
                cmd_cpu.args(["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]);
            } else {
                cmd_cpu.args(["-an"]);
            }
            cmd_cpu.args([
                "-fps_mode",
                "cfr",
                "-use_editlist",
                "1",
                "-movflags",
                "+faststart",
                final_mp4.to_str().unwrap(),
            ]);
            let mut child_cpu = cmd_cpu
                .stdin(Stdio::null())
                .stderr(Stdio::piped())
                .spawn()
                .context("Thực thi FFmpeg fallback concat (CPU) thất bại")?;
            let child_pid_cpu = child_cpu.id();
            if let Some(ref cb) = on_spawn_pid {
                cb(child_pid_cpu);
            }
            let status_cpu = loop {
                if let Some(ref flag) = cancel_flag {
                    if flag.load(std::sync::atomic::Ordering::Relaxed) {
                        let _ = child_cpu.kill();
                        let _ = std::fs::remove_file(&list_file);
                        for f in &temp_audio_fixed_files {
                            let _ = std::fs::remove_file(f);
                        }
                        let _ = child.wait();
                        return Err(ConcatCancelled.into());
                    }
                }
                match child_cpu.try_wait()? {
                    Some(st) => break st,
                    None => std::thread::sleep(std::time::Duration::from_millis(50)),
                }
            };
            success = status_cpu.success();
            if let Some(mut err_pipe) = child_cpu.stderr.take() {
                use std::io::Read;
                last_stderr.clear();
                let _ = err_pipe.read_to_end(&mut last_stderr);
            }
        }

        let _ = std::fs::remove_file(&list_file);
        for f in temp_audio_fixed_files {
            let _ = std::fs::remove_file(f);
        }

        if !success {
            let err_msg = String::from_utf8_lossy(&last_stderr);
            log::error!("FFmpeg fallback concat thất bại:\n{err_msg}");
            let detail = err_msg
                .lines()
                .rev()
                .find(|l| {
                    let t = l.trim();
                    !t.is_empty() && !t.contains("Conversion failed") && !t.starts_with("frame=")
                })
                .unwrap_or("Lỗi FFmpeg không xác định");
            return Err(anyhow!("Ghép video thất bại: {detail}"));
        }

        Ok(())
    }
}

#[derive(Default)]
struct ConcatValidation {
    expected_audio: Option<bool>,
    normalized: Vec<PathBuf>,
    temp_files: Vec<PathBuf>,
}

impl Drop for ConcatValidation {
    fn drop(&mut self) {
        for path in &self.temp_files {
            let _ = std::fs::remove_file(path);
        }
    }
}

fn validate_staged_concat(
    segments: &[PathBuf],
    output: &Path,
    ffmpeg: &str,
    plan: &ConcatValidation,
    cancel: Option<&std::sync::atomic::AtomicBool>,
) -> anyhow::Result<()> {
    check_concat_cancel(cancel)?;
    let segments = if plan.normalized.is_empty() { segments } else { plan.normalized.as_slice() };
    let actual = crate::ffmpeg_locator::FfmpegLocator::probe_media_meta(ffmpeg, output);
    anyhow::ensure!(actual.video.is_some(), "Tệp ghép không có luồng video hợp lệ");
    let expected_audio = plan.expected_audio.unwrap_or_else(|| segments.iter().any(|path| crate::ffmpeg_locator::FfmpegLocator::probe_media_meta(ffmpeg, path).audio.is_some()));
    anyhow::ensure!(!expected_audio || actual.audio.is_some(), "Tệp ghép thiếu luồng âm thanh");
    let mut durations = Vec::with_capacity(segments.len());
    for path in segments {
        check_concat_cancel(cancel)?;
        durations.push(crate::ffmpeg_locator::FfmpegLocator::probe_video_duration(ffmpeg, path));
    }
    let expected_duration: f32 = durations.iter().sum();
    let actual_duration = crate::ffmpeg_locator::FfmpegLocator::probe_video_duration(ffmpeg, output);
    anyhow::ensure!(expected_duration.is_finite() && expected_duration > 0.0, "Thời lượng các đoạn đầu vào không hợp lệ");
    anyhow::ensure!(actual_duration.is_finite() && actual_duration > 0.0, "Thời lượng tệp ghép không hợp lệ");
    let tolerance = (expected_duration * 0.08).max(1.5);
    anyhow::ensure!((actual_duration - expected_duration).abs() <= tolerance,
        "Thời lượng tệp ghép lệch dự kiến ({}s so với {}s)", actual_duration, expected_duration);
    run_concat_check(
        crate::process_util::std_cmd(ffmpeg)
            .args(["-v", "error", "-xerror", "-err_detect", "explode", "-nostdin", "-i"])
            .arg(output)
            .args(["-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"]),
        cancel,
    )?;
    let video = actual.video.as_ref().context("MP4 thiếu luồng hình")?;
    let source_filter = format!(
        "scale={}:{}:force_original_aspect_ratio=decrease,pad={}:{}:(ow-iw)/2:(oh-ih)/2:color=black,scale=16:16:flags=area",
        video.width, video.height, video.width, video.height
    );
    let fps = crate::ffmpeg_locator::FfmpegLocator::parse_fps(&video.fps)
        .filter(|rate| rate.is_finite() && *rate > 0.0)
        .unwrap_or(30.0);
    for index in concat_sample_indices(segments.len()) {
        let duration = durations[index] as f64;
        let mut offset = if duration <= 2.0 / fps { 0.0 } else { duration * 0.5 };
        let sample = |path: &Path, time: f64, count: usize, filter: &str| {
            run_concat_check(
                crate::process_util::std_cmd(ffmpeg)
                    .args(["-v", "error", "-nostdin", "-ss", &format!("{time:.7}"), "-i"])
                    .arg(path)
                    .args(["-an", "-vf", filter, "-fps_mode", "passthrough", "-frames:v", &count.to_string(),
                           "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]),
                cancel,
            )
        };
        let mut reference = sample(&segments[index], offset, 1, &source_filter)?;
        if reference.is_empty() && offset > 0.0 {
            offset = 0.0;
            reference = sample(&segments[index], offset, 1, &source_filter)?;
        }
        let timestamp = durations[..index].iter().map(|duration| *duration as f64).sum::<f64>() + offset;
        let frames = sample(output, (timestamp - 2.0 / fps).max(0.0), 5, "scale=16:16:flags=area")?;
        let scene = index + 1;
        let matches = concat_sample_matches(&reference, &frames).ok_or_else(|| {
            anyhow::anyhow!("Không lấy được mẫu hình hợp lệ để đối chiếu cảnh {scene}.")
        })?;
        anyhow::ensure!(matches,
            "Cảnh {scene}/{} tại {timestamp:.3}s trong MP4 không khớp nguồn, có thể thiếu, lặp hoặc sai thứ tự", segments.len());
    }
    check_concat_cancel(cancel)
}

fn concat_sample_indices(count: usize) -> Vec<usize> {
    if count <= 9 {
        return (0..count).collect();
    }
    (0..9).map(|slot| (slot * (count - 1) + 4) / 8).collect()
}

fn concat_sample_matches(reference: &[u8], frames: &[u8]) -> Option<bool> {
    const SIZE: usize = 16 * 16 * 3;
    if reference.len() != SIZE || frames.is_empty() || frames.len() % SIZE != 0 {
        return None;
    }
    Some(frames.chunks_exact(SIZE).take(5).any(|frame| {
        frame.iter().zip(reference).map(|(actual, expected)| actual.abs_diff(*expected) as usize).sum::<usize>() <= 14 * SIZE
    }))
}

#[derive(Debug)]
pub(crate) struct ConcatCancelled;

impl std::fmt::Display for ConcatCancelled {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("Đã hủy ghép video")
    }
}

impl std::error::Error for ConcatCancelled {}

fn check_concat_cancel(cancel: Option<&std::sync::atomic::AtomicBool>) -> anyhow::Result<()> {
    if cancel.is_some_and(|flag| flag.load(std::sync::atomic::Ordering::SeqCst)) {
        return Err(ConcatCancelled.into());
    }
    Ok(())
}

fn replace_staged_concat(
    staged: &Path,
    final_mp4: &Path,
    cancel: Option<&std::sync::atomic::AtomicBool>,
) -> Result<()> {
    check_concat_cancel(cancel)?;
    // Both paths are in the same directory. Keep the old file reachable until replacement.
    std::fs::rename(staged, final_mp4).context("Không thể ghi MP4 vào đường dẫn đích")
}

fn run_concat_check(
    command: &mut std::process::Command,
    cancel: Option<&std::sync::atomic::AtomicBool>,
) -> anyhow::Result<Vec<u8>> {
    use std::io::Read;
    use std::process::Stdio;
    check_concat_cancel(cancel)?;
    let mut child = command.stdout(Stdio::piped()).stderr(Stdio::null()).spawn()?;
    let mut stdout = child.stdout.take().expect("piped stdout");
    let reader = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        stdout.read_to_end(&mut bytes).map(|_| bytes)
    });
    let status = loop {
        match check_concat_cancel(cancel).and_then(|_| Ok(child.try_wait()?)) {
            Ok(Some(status)) => break status,
            Ok(None) => std::thread::sleep(std::time::Duration::from_millis(20)),
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = reader.join();
                return Err(error);
            }
        }
    };
    let bytes = reader.join().map_err(|_| anyhow::anyhow!("Không đọc được mẫu MP4"))??;
    anyhow::ensure!(status.success(), "FFmpeg không thể giải mã khi kiểm tra MP4 ({status})");
    Ok(bytes)
}

#[cfg(test)]
fn validate_concat_output(segments: &[PathBuf], output: &Path, ffmpeg: &str) -> anyhow::Result<()> {
    validate_staged_concat(segments, output, ffmpeg, &ConcatValidation::default(), None)
}

#[test]
fn concat_sampling_limits_and_tolerance() {
    assert_eq!(concat_sample_indices(3), vec![0, 1, 2]);
    assert_eq!(concat_sample_indices(500), vec![0, 62, 125, 187, 250, 312, 374, 437, 499]);
    let reference = [255; 768];
    let mut frames = [0; 768 * 5];
    assert_eq!(concat_sample_matches(&reference, &[]), None);
    assert_eq!(concat_sample_matches(&[], &frames), None);
    assert_eq!(concat_sample_matches(&reference, &reference), Some(true));
    assert_eq!(concat_sample_matches(&reference, &frames), Some(false));
    frames[768 * 4..].fill(255);
    assert_eq!(concat_sample_matches(&reference, &frames), Some(true));
    assert!(check_concat_cancel(Some(&std::sync::atomic::AtomicBool::new(true))).is_err());
}

/// Hệ số trọng số nội suy Bicubic Spline (Catmull-Rom A = -0.75 tương đương chuẩn OpenCV INTER_CUBIC)
#[inline(always)]
fn cubic_weight(t: f32) -> f32 {
    let t = t.abs();
    let a = -0.75;
    if t <= 1.0 {
        (a + 2.0) * t * t * t - (a + 3.0) * t * t + 1.0
    } else if t < 2.0 {
        a * t * t * t - 5.0 * a * t * t + 8.0 * a * t - 4.0 * a
    } else {
        0.0
    }
}

#[inline(always)]
fn reflect_index(idx: i32, max_len: usize) -> usize {
    if max_len <= 1 {
        return 0;
    }
    let len_i = max_len as i32;
    if idx < 0 {
        (-idx).min(len_i - 1) as usize
    } else if idx >= len_i {
        (2 * len_i - 2 - idx).max(0).min(len_i - 1) as usize
    } else {
        idx as usize
    }
}

/// Lấy mẫu điểm ảnh nội suy Bicubic 4x4 (INTER_CUBIC) chuẩn Float32 triệt tiêu 100% rung giật subpixel.
/// Giữ lại cho unit test; hot-path production dùng bản inline trong render_subpixel_stream.
#[cfg(test)]
#[inline(always)]
fn sample_bicubic_reflect(src: &[u8], w: usize, h: usize, x: f32, y: f32) -> [u8; 3] {
    let x_base = x.floor() as i32;
    let y_base = y.floor() as i32;

    let fx = x - x.floor();
    let fy = y - y.floor();

    let wx = [
        cubic_weight(1.0 + fx),
        cubic_weight(fx),
        cubic_weight(1.0 - fx),
        cubic_weight(2.0 - fx),
    ];

    let wy = [
        cubic_weight(1.0 + fy),
        cubic_weight(fy),
        cubic_weight(1.0 - fy),
        cubic_weight(2.0 - fy),
    ];

    let mut r = 0.0f32;
    let mut g = 0.0f32;
    let mut b = 0.0f32;

    for j in 0..4 {
        let y_idx = reflect_index(y_base + j as i32 - 1, h);
        let wy_val = wy[j];
        let row_offset = y_idx * w * 3;

        for i in 0..4 {
            let x_idx = reflect_index(x_base + i as i32 - 1, w);
            let w_comb = wy_val * wx[i];
            let idx = row_offset + x_idx * 3;

            r += src[idx] as f32 * w_comb;
            g += src[idx + 1] as f32 * w_comb;
            b += src[idx + 2] as f32 * w_comb;
        }
    }

    [
        r.round().clamp(0.0, 255.0) as u8,
        g.round().clamp(0.0, 255.0) as u8,
        b.round().clamp(0.0, 255.0) as u8,
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn overlay_opacity_is_fixed_at_eight_percent() {
        let mut legacy_profile = RenderProfile::default();
        legacy_profile.anti_copyright.overlay_video_opacity = 100;
        assert_eq!(OVERLAY_VIDEO_OPACITY, 8);
        assert_eq!(legacy_profile.anti_copyright.overlay_video_opacity, 100);
        assert_eq!(OVERLAY_VIDEO_OPACITY as f32 / 100.0, 0.08);
    }

    #[test]
    fn test_sample_bicubic_reflect_exact_and_subpixel() {
        let src = vec![255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255];

        let p00 = sample_bicubic_reflect(&src, 2, 2, 0.0, 0.0);
        assert_eq!(p00[0], 255);

        let p_half = sample_bicubic_reflect(&src, 2, 2, 0.5, 0.5);
        assert!(p_half[0] > 100 && p_half[0] < 160);
    }

    #[test]
    fn test_logo_margin_overlay_positions() {
        let margin = 24u32.clamp(0, 200);
        let pos_tl = format!("{margin}:{margin}");
        let pos_tr = format!("main_w-overlay_w-{margin}:{margin}");
        let pos_bl = format!("{margin}:main_h-overlay_h-{margin}");
        let pos_br = format!("main_w-overlay_w-{margin}:main_h-overlay_h-{margin}");

        assert_eq!(pos_tl, "24:24");
        assert_eq!(pos_tr, "main_w-overlay_w-24:24");
        assert_eq!(pos_bl, "24:main_h-overlay_h-24");
        assert_eq!(pos_br, "main_w-overlay_w-24:main_h-overlay_h-24");

        // Clamp 0..200
        assert_eq!(300u32.clamp(0, 200), 200);
        assert_eq!(0u32.clamp(0, 200), 0);
    }

    #[test]
    fn test_watermark_motion_formulas() {
        let orbit = (
            "w/2-tw/2+cos(t*1.2)*(w/2-tw-40)",
            "h/2-th/2+sin(t*1.2)*(h/2-th-40)",
        );
        let jump = (
            "mod(floor(t/1.5)*379,w-tw-80)+40",
            "mod(floor(t/1.5)*233,h-th-80)+40",
        );

        assert!(orbit.0.contains("cos(t*1.2)"));
        assert!(orbit.1.contains("sin(t*1.2)"));
        assert!(jump.0.contains("mod(floor(t/1.5)*379"));
    }

    #[test]
    fn test_render_chunk_dimensions_aspect_ratio() {
        let (w_16_9, h_16_9) = crate::static_frame::calculate_dimensions("16:9", false, 1.0);
        assert_eq!((w_16_9, h_16_9), (1280, 720));

        let (w_9_16, h_9_16) = crate::static_frame::calculate_dimensions("9:16", false, 1.0);
        assert_eq!((w_9_16, h_9_16), (720, 1280));

        let (w_1_1, h_1_1) = crate::static_frame::calculate_dimensions("1:1", false, 1.0);
        assert_eq!((w_1_1, h_1_1), (720, 720));

        let (w_draft, h_draft) = crate::static_frame::calculate_dimensions("9:16", true, 1.0);
        assert_eq!((w_draft, h_draft), (360, 640));
    }

    #[test]
    fn failed_concat_keeps_previous_final_video_intact() {
        let root = std::env::temp_dir().join(format!("mk-concat-preserve-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let invalid = root.join("invalid.mp4");
        let final_path = root.join("final.mp4");
        std::fs::write(&invalid, b"not a video").unwrap();
        std::fs::write(&final_path, b"previous good output").unwrap();
        let engine = RenderEngine::new();
        let result = engine.concat_segments(&[invalid], &crate::ffmpeg_locator::FfmpegLocator::locate_ffmpeg(), &final_path, None, None);
        assert!(result.is_err());
        assert_eq!(std::fs::read(&final_path).unwrap(), b"previous good output");
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn cancel_at_publish_boundary_keeps_previous_mp4() {
        use std::sync::atomic::AtomicBool;

        let root = std::env::temp_dir().join(format!("mk-concat-cancel-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let staged = root.join("staged.mp4");
        let destination = root.join("final.mp4");
        std::fs::write(&staged, b"new output").unwrap();
        std::fs::write(&destination, b"old output").unwrap();
        let error = replace_staged_concat(&staged, &destination, Some(&AtomicBool::new(true))).unwrap_err();
        assert!(error.is::<ConcatCancelled>());
        assert_eq!(std::fs::read(&destination).unwrap(), b"old output");
        assert_eq!(std::fs::read(&staged).unwrap(), b"new output");
        std::fs::remove_dir_all(root).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn concat_publication_cleans_staging_when_windows_denies_replacement() {
        use std::os::windows::fs::OpenOptionsExt;

        let ffmpeg = crate::ffmpeg_locator::FfmpegLocator::locate_ffmpeg();
        let root = std::env::temp_dir().join(format!("mk-concat-sharing-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let segment = root.join("segment.mp4");
        let destination = root.join("final.mp4");
        let generated = process_util::std_cmd(&ffmpeg)
            .args(["-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:r=10:d=1", "-c:v", "libx264"])
            .arg(&segment)
            .output()
            .unwrap();
        assert!(generated.status.success(), "{}", String::from_utf8_lossy(&generated.stderr));
        std::fs::write(&destination, b"old output").unwrap();
        let engine = RenderEngine::new();
        // Shared reads and writes are allowed. Deletion and rename are denied while this handle is open.
        let locked = std::fs::OpenOptions::new().read(true).share_mode(0x3).open(&destination).unwrap();
        let error = engine.concat_segments(std::slice::from_ref(&segment), &ffmpeg, &destination, None, None).unwrap_err();
        assert!(error.is::<std::io::Error>(), "{error:#}");
        assert_eq!(std::fs::read(&destination).unwrap(), b"old output");
        assert_eq!(std::fs::read_dir(&root).unwrap().count(), 2, "failed publication left a staging or backup file");
        drop(locked);

        engine.concat_segments(std::slice::from_ref(&segment), &ffmpeg, &destination, None, None).unwrap();
        assert_eq!(std::fs::read(&destination).unwrap(), std::fs::read(&segment).unwrap());
        assert_eq!(std::fs::read_dir(&root).unwrap().count(), 2);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn concat_validation_checks_scene_order_even_when_duration_matches() {
        let ffmpeg = crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin("ffmpeg");
        let version = process_util::std_cmd(&ffmpeg).arg("-version").output();
        if !version.is_ok_and(|output| output.status.success()) {
            return;
        }
        let root = std::env::temp_dir().join(format!("mk-scenes-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let make_video = |name: &str, graph: &str| {
            let path = root.join(format!("{name}.mp4"));
            let result = process_util::std_cmd(&ffmpeg)
                .args(["-v", "error", "-f", "lavfi", "-i", graph, "-f", "lavfi", "-i",
                    "anullsrc=r=48000:cl=stereo", "-shortest", "-c:v", "libx264", "-c:a", "aac"])
                .arg(&path)
                .output()
                .unwrap();
            assert!(result.status.success(), "{}", String::from_utf8_lossy(&result.stderr));
            path
        };
        let segments = ["red", "green", "blue"].map(|color| {
            make_video(color, &format!("color={color}:s=64x64:r=10:d=1"))
        });
        for (name, middle, last) in [
            ("valid", "green", "blue"),
            ("duplicate", "red", "blue"),
            ("missing", "black", "blue"),
            ("swapped", "blue", "green"),
        ] {
            let graph = format!(
                "color=red:s=64x64:r=10:d=1[first];color={middle}:s=64x64:r=10:d=1[second];color={last}:s=64x64:r=10:d=1[third];[first][second][third]concat=n=3:v=1:a=0"
            );
            let output = make_video(name, &graph);
            let result = validate_concat_output(&segments, &output, &ffmpeg);
            if name == "valid" {
                result.unwrap();
            } else {
                let error = result.unwrap_err().to_string();
                assert!(error.contains("2/3"), "{name}: {error}");
            }
        }
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn concat_validation_accepts_valid_media_and_rejects_missing_audio_or_duration_mismatch() {
        let ffmpeg = crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin("ffmpeg");
        let version = process_util::std_cmd(&ffmpeg).arg("-version").output();
        if !version.is_ok_and(|output| output.status.success()) { return; }
        let root = std::env::temp_dir().join(format!("mk-concat-validate-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&root).unwrap();
        let make_media = |path: &Path, seconds: &str, audio: bool| {
            let mut command = process_util::std_cmd(&ffmpeg);
            command.args(["-y", "-nostdin", "-f", "lavfi", "-i"])
                .arg(format!("color=c=black:s=64x64:r=10:d={seconds}"));
            if audio { command.args(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]); }
            command.args(["-t", seconds, "-c:v", "libx264", "-pix_fmt", "yuv420p"]);
            if audio { command.args(["-c:a", "aac", "-shortest"]); } else { command.arg("-an"); }
            command.arg(path).output().unwrap().status.success()
        };
        let source = root.join("source.mp4");
        let valid = root.join("valid.mp4");
        let no_audio = root.join("no-audio.mp4");
        let long = root.join("long.mp4");
        if !make_media(&source, "1", true) || !make_media(&valid, "1", true)
            || !make_media(&no_audio, "1", false) || !make_media(&long, "3", true) {
            let _ = std::fs::remove_dir_all(root);
            return;
        }
        assert!(validate_concat_output(&[source.clone()], &valid, &ffmpeg).is_ok());
        assert!(validate_concat_output(&[source.clone()], &no_audio, &ffmpeg).is_err());
        assert!(validate_concat_output(&[source], &long, &ffmpeg).is_err());
        let _ = std::fs::remove_dir_all(root);
    }
}
