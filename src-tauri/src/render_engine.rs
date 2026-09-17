use crate::process_util;
use crate::models::{RenderProfile, RenderSettings, Scene};
use crate::static_frame::ensure_static_frame;
use anyhow::{anyhow, Context, Result};
use rayon::prelude::*;
use std::collections::HashMap;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;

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
                // Tránh duplicate preset khi extra_args đã chứa -preset/-cq/-rc (HardwareSettings mặc định cũng có p4/hq/vbr)
                let has_preset = extra_args.iter().any(|a| a == "-preset" || a == "-cq" || a == "-rc");
                let mut args = if has_preset {
                    vec!["-c:v".to_string(), "h264_nvenc".to_string()]
                } else {
                    vec![
                        "-c:v".to_string(),
                        "h264_nvenc".to_string(),
                        "-preset".to_string(),
                        "p4".to_string(),
                        "-tune".to_string(),
                        "hq".to_string(),
                        "-rc".to_string(),
                        "vbr".to_string(),
                        "-cq".to_string(),
                        "20".to_string(),
                        "-b:v".to_string(),
                        "0".to_string(),
                    ]
                };
                args.extend(extra_args.iter().cloned());
                args
            }
            "h264_qsv" => {
                vec![
                    "-c:v".to_string(),
                    "h264_qsv".to_string(),
                    "-global_quality".to_string(),
                    "23".to_string(),
                ]
            }
            "h264_amf" => {
                vec![
                    "-c:v".to_string(),
                    "h264_amf".to_string(),
                    "-quality".to_string(),
                    "balanced".to_string(),
                ]
            }
            _ => {
                vec![
                    "-c:v".to_string(),
                    "libx264".to_string(),
                    "-preset".to_string(),
                    "veryfast".to_string(),
                    "-crf".to_string(),
                    "20".to_string(),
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

        // Đảm bảo có static frame với headroom 15%
        let img_path = Path::new(&scene.image_path);
        let static_frame = ensure_static_frame(
            img_path,
            project_root,
            &profile.aspect.ratio,
            profile.draft_mode,
            profile.animation.flip_horizontal,
        )?;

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
            let raw_cx = scene.zoom_center[0].clamp(0.0, 1.0);
            let cx = if profile.animation.flip_horizontal { 1.0 - raw_cx } else { raw_cx };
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
                )
                ?;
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
        cmd.args([
            "-y",
            "-loop",
            "1",
            "-i",
            static_frame.to_str().unwrap(),
        ]);

        if let Some(audio) = audio_path {
            cmd.args(["-i", audio]);
        }

        cmd.args(["-t", &format!("{total_dur:.6}")]);

        let scale_filter = format!(
            "[0:v]scale={out_w}:{out_h},fps={fps}[vout]"
        );

        if let Some(_) = audio_path {
            let dur_f = (total_dur - silence_f).max(0.01);
            let audio_filter = format!(
                "[1:a]atrim=start=0:duration={dur_f:.6},asetpts=PTS-STARTPTS,apad=pad_dur={silence_f:.6},atrim=duration={total_dur:.6}[aout]"
            );
            let filter = format!("{scale_filter};{audio_filter}");
            cmd.args(["-filter_complex", &filter, "-map", "[vout]", "-map", "[aout]"]);
        } else {
            cmd.args(["-filter_complex", &scale_filter, "-map", "[vout]"]);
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
            "-movflags",
            "+faststart",
            out_mp4.to_str().unwrap(),
        ]);

        let output = cmd.output().context("Chạy FFmpeg Fast Mux thất bại")?;
        if !output.status.success() {
            let err_log = String::from_utf8_lossy(&output.stderr);
            log::error!("FFmpeg Fast Mux error output: {}", err_log);
            return Err(anyhow!("FFmpeg Fast Mux lỗi: exit {:?} - {}", output.status.code(), err_log.lines().last().unwrap_or("unknown error")));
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
            cmd.args(["-filter_complex", &audio_filter, "-map", "0:v", "-map", "[aout]"]);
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
            "-movflags",
            "+faststart",
            out_mp4.to_str().unwrap(),
        ]);

        cmd.stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null());

        let mut child = cmd.spawn().context("Spawn FFmpeg stdin stream thất bại")?;
        let mut stdin = child.stdin.take().ok_or_else(|| anyhow!("Mở FFmpeg stdin thất bại"))?;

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
        let silence_f = profile.audio.frame_silence_seconds.max(0.0);
        let has_zoom_global = profile.animation.auto_zoom_enabled && !profile.draft_mode;

        let ffmpeg_bin_resolved = crate::ffmpeg_locator::FfmpegLocator::ensure_ffmpeg_bin(ffmpeg_bin);

        // Chuẩn bị lệnh FFmpeg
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
            let dur_f = if sc.duration_sec <= 0.0 { 3.0 } else { sc.duration_sec };
            let total_dur = dur_f + silence_f;

            let has_text = !sc.narration_text.trim().is_empty();
            let valid_audio = sc.audio_path.as_deref().filter(|p| !p.trim().is_empty() && Path::new(p).exists());

            if has_text && valid_audio.is_none() {
                return Err(anyhow!(
                    "Khung {} (scene {}) có lời dẫn nhưng thiếu file âm thanh TTS hợp lệ: {:?}",
                    i + 1,
                    sc.id,
                    sc.audio_path
                ));
            }

            if let Some(audio_p) = valid_audio {
                audio_input_count += 1;
                cmd.args(["-i", audio_p]);
                let in_idx = audio_input_count; // Input 0 là video stdin, audio bắt đầu từ 1
                let dur_raw = (total_dur - silence_f).max(0.01);
                let label = format!("[a{}]", i);
                audio_filter_parts.push(format!(
                    "[{}:a]atrim=start=0:duration={dur_raw:.4},asetpts=PTS-STARTPTS,apad=pad_dur={silence_f:.4},atrim=duration={total_dur:.4}{label}",
                    in_idx
                ));
                concat_labels.push(label);
            } else {
                let label = format!("[a{}]", i);
                audio_filter_parts.push(format!(
                    "anullsrc=r=48000:cl=stereo,atrim=duration={total_dur:.4}{label}"
                ));
                concat_labels.push(label);
            }
        }

        let num_audio_segments = scenes.len();
        let (audio_filter, out_label) = if num_audio_segments == 1 {
            (audio_filter_parts.join(";"), concat_labels[0].clone())
        } else {
            (
                format!(
                    "{};{}concat=n={}:v=0:a=1[aout]",
                    audio_filter_parts.join(";"),
                    concat_labels.join(""),
                    num_audio_segments
                ),
                "[aout]".to_string(),
            )
        };

        cmd.args(["-filter_complex", &audio_filter, "-map", "0:v", "-map", &out_label]);

        let enc_args = Self::build_encoder_args(encoder, profile, extra_args);
        cmd.args(&enc_args);
        let out_pix_fmt = if encoder == "h264_qsv" { "nv12" } else { "yuv420p" };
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
            "-movflags",
            "+faststart",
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
        let mut stdin = child.stdin.take().ok_or_else(|| anyhow!("Mở FFmpeg stdin thất bại"))?;
        let stderr_handle = child.stderr.take().map(|mut err_pipe| {
            std::thread::spawn(move || {
                let mut s = String::new();
                use std::io::Read;
                let _ = err_pipe.read_to_string(&mut s);
                s
            })
        });

        // Double-buffering: tách luồng tính toán frame và luồng ghi FFmpeg stdin qua sync_channel (8 frames đệm)
        // để Rayon/GPU tính frame liên tục không bị block chờ I/O của FFmpeg.
        let (frame_tx, frame_rx) = std::sync::mpsc::sync_channel::<Vec<u8>>(8);
        let writer_handle = std::thread::spawn(move || {
            for frame in frame_rx {
                if let Err(e) = stdin.write_all(&frame) {
                    log::warn!("Lỗi ghi frame buffer chunk vào FFmpeg stdin: {:?}", e);
                    break;
                }
            }
            drop(stdin);
        });

        let mut frame_buffer = vec![0u8; (out_w * out_h * 3) as usize];
        let mut lut_x = Vec::with_capacity(out_w as usize);
        let mut lut_y = Vec::with_capacity(out_h as usize);
        // Cache decoded RGB per static_frame path trong chunk (tránh decode lại cùng ảnh)
        let mut decoded_cache: HashMap<PathBuf, (Vec<u8>, u32, u32)> = HashMap::new();

        for sc in scenes {
            let dur_f = if sc.duration_sec <= 0.0 { 3.0 } else { sc.duration_sec };
            let total_dur = dur_f + silence_f;
            let total_frames = ((total_dur * fps as f32).round() as usize).max(1);

            let img_path = Path::new(&sc.image_path);
            let static_frame = ensure_static_frame(
                img_path,
                project_root,
                &profile.aspect.ratio,
                profile.draft_mode,
                profile.animation.flip_horizontal,
            )?;

            // Dùng cache nếu đã decode static_frame này trong chunk
            let (src_raw_vec, src_w, src_h) = if let Some(cached) = decoded_cache.get(&static_frame) {
                (cached.0.clone(), cached.1, cached.2)
            } else {
                let dynamic_img = image::open(&static_frame)
                    .with_context(|| format!("Mở ảnh static frame thất bại: {}", static_frame.display()))?;
                let rgb_src = dynamic_img.to_rgb8();
                let (w, h) = (rgb_src.width(), rgb_src.height());
                let raw = rgb_src.into_raw();
                decoded_cache.insert(static_frame.clone(), (raw.clone(), w, h));
                (raw, w, h)
            };
            let (src_w_u, src_h_u) = (src_w as usize, src_h as usize);
            let src_raw = &src_raw_vec;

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

                for _ in 0..total_frames {
                    if frame_tx.send(frame_buffer.clone()).is_err() {
                        break;
                    }
                }
            } else {
                // Ken Burns — GPU nếu có, fallback CPU
                let raw_cx = sc.zoom_center[0].clamp(0.0, 1.0);
                let cx = if profile.animation.flip_horizontal { 1.0 - raw_cx } else { raw_cx };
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

                // Chuẩn bị GPU packed src một lần / scene nếu có GPU
                let gpu_opt = self.gpu.clone();
                let src_packed_opt: Option<Vec<u32>> = if gpu_opt.is_some() {
                    Some(crate::gpu_render::GpuRenderer::pack_rgb(&src_raw_vec))
                } else {
                    None
                };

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

                    let mut gpu_ok = false;
                    if let (Some(gpu), Some(packed)) = (gpu_opt.as_ref(), src_packed_opt.as_ref()) {
                        match gpu.render_frame(packed, src_w, src_h, out_w, out_h, tx, ty, inv_s) {
                            Ok(rgb) => {
                                frame_buffer.copy_from_slice(&rgb);
                                gpu_ok = true;
                            }
                            Err(e) => {
                                log::warn!("GPU render frame {} lỗi, fallback CPU: {:?}", fi, e);
                            }
                        }
                    }
                    if !gpu_ok {
                        // Fallback CPU bicubic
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
                    }

                    if frame_tx.send(frame_buffer.clone()).is_err() {
                        break;
                    }
                }
            }
        }

        drop(frame_tx);
        let _ = writer_handle.join();
        let status = child.wait()?;
        let stderr_msg = stderr_handle.and_then(|h| h.join().ok()).unwrap_or_default();
        if !status.success() {
            log::error!("FFmpeg chunk single-pass lỗi: {}", stderr_msg);
            return Err(anyhow!("FFmpeg chunk single-pass kết thúc với mã lỗi {}: {}", status, stderr_msg.trim()));
        }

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
        let mut filter_parts = Vec::new();

        // Logo overlay
        if profile.logo.enabled && !profile.logo.file_path.is_empty() {
            let pos = match profile.logo.position.as_str() {
                "tl" => "16:16",
                "tr" => "main_w-overlay_w-16:16",
                "bl" => "16:main_h-overlay_h-16",
                _ => "main_w-overlay_w-16:main_h-overlay_h-16",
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

        let mut cmd = process_util::std_cmd(ffmpeg_bin);
        cmd.args(["-y", "-i", input.to_str().unwrap()]);

        if profile.logo.enabled && !profile.logo.file_path.is_empty() {
            cmd.args(["-i", &profile.logo.file_path]);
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
        _out_h: u32,
    ) -> Result<()> {
        let has_logo = profile.logo.enabled && !profile.logo.file_path.is_empty() && Path::new(&profile.logo.file_path).exists();
        let has_bgm = !profile.bgm.file_path.is_empty() && Path::new(&profile.bgm.file_path).exists();
        let has_speed = (profile.playback.speed - 1.0).abs() > 0.01;
        let has_volume = (profile.audio.master_volume - 1.0).abs() > 0.005;
        let has_subtitle = profile.subtitle.enabled && !profile.subtitle.font.is_empty();
        let has_ac = profile.anti_copyright.enabled;

        // Không có gì để làm -> copy
        if !has_logo && !has_bgm && !has_speed && !has_volume && !has_subtitle && !has_ac {
            std::fs::copy(input, output)?;
            return Ok(());
        }

        // Chỉ BGM thuần túy (không logo/speed/volume/subtitle/anti_copyright) -> dùng copy video (nhanh nhất)
        if has_bgm && !has_logo && !has_speed && !has_volume && !has_subtitle && !has_ac {
            return self.add_bgm(ffmpeg_bin, input, Path::new(&profile.bgm.file_path), profile.bgm.volume, profile.bgm.ducking, output);
        }

        // Build filter_complex gộp
        let mut filter_parts: Vec<String> = Vec::new();
        let mut video_label = "0:v".to_string();
        let audio_label = "0:a".to_string();

        // Logo
        if has_logo {
            let pos = match profile.logo.position.as_str() {
                "tl" => "16:16",
                "tr" => "main_w-overlay_w-16:16",
                "bl" => "16:main_h-overlay_h-16",
                _ => "main_w-overlay_w-16:main_h-overlay_h-16",
            };
            let logo_scale = (out_w as f32 * profile.logo.max_width_pct / 100.0) as u32;
            filter_parts.push(format!("[1:v]scale={logo_scale}:-2[logo];[{video_label}][logo]overlay={pos}[vout]"));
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
            let status = process_util::std_cmd(ffmpeg_bin)
                .args([
                    "-y", "-i", input.to_str().unwrap(),
                    "-vf", &format!("subtitles='':force_style='{}'", style),
                    "-c:a", "copy",
                    "-movflags", "+faststart",
                    output.to_str().unwrap(),
                ])
                .status()?;
            if !status.success() { std::fs::copy(input, output)?; }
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
            if ac.micro_crop {
                vf_parts.push("crop=iw*0.96:ih*0.96:iw*0.02:ih*0.02,scale=iw/0.96:ih/0.96".to_string());
            }
            if ac.grain_strength > 0 {
                vf_parts.push(format!("noise=alls={}:allf=t+u", ac.grain_strength));
            }
            if ac.color_shift {
                vf_parts.push("eq=contrast=1.05:brightness=0.01:saturation=1.08".to_string());
            }
            if ac.vignette {
                vf_parts.push("vignette=PI/4".to_string());
            }
            if !vf_parts.is_empty() {
                let chain = vf_parts.join(",");
                let ac_label = "vac";
                filter_parts.push(format!("[{video_label}]{chain}[{ac_label}]"));
                video_label = ac_label.to_string();
            }
        }

        // Audio filters: speed + volume + bgm amix
        let mut audio_filters: Vec<String> = Vec::new();
        if has_speed { audio_filters.push(format!("atempo={}", profile.playback.speed)); }
        if has_volume { audio_filters.push(format!("volume={}", profile.audio.master_volume)); }

        if has_bgm {
            let actual_bgm_idx = if has_logo { 2 } else { 1 };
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
            let duck = if profile.bgm.ducking { ":dropout_transition=2" } else { "" };
            filter_parts.push(format!("[{base_audio}][bgm]amix=inputs=2:duration=first{duck}[aout]"));
            final_audio_label = "aout".to_string();
        } else if !audio_filters.is_empty() {
            let af = audio_filters.join(",");
            filter_parts.push(format!("[{}]{}[aout]", audio_label, af));
            final_audio_label = "aout".to_string();
        } else {
            final_audio_label = audio_label.clone();
        }

        let mut cmd = process_util::std_cmd(ffmpeg_bin);
        cmd.args(["-y", "-i", input.to_str().unwrap()]);
        if has_logo {
            cmd.args(["-i", &profile.logo.file_path]);
        }
        if has_bgm {
            cmd.args(["-i", &profile.bgm.file_path]);
        }

        if !filter_parts.is_empty() {
            let fc = filter_parts.join(";");
            let has_video_filter = has_logo || has_subtitle || has_ac;
            let vmap = if has_video_filter { format!("[{}]", video_label) } else { "0:v".to_string() };
            let amap = format!("[{}]", final_audio_label);
            if has_video_filter {
                cmd.args(["-filter_complex", &fc, "-map", &vmap, "-map", &amap]);
            } else {
                if has_bgm || !audio_filters.is_empty() {
                    cmd.args(["-filter_complex", &fc, "-map", "0:v", "-map", &amap]);
                } else {
                    cmd.args(["-map", "0:v", "-map", "0:a?"]);
                }
            }
        }

        // Dùng hardware encoder nếu có
        let encoder = crate::ffmpeg_locator::FfmpegLocator::detect_best_encoder(ffmpeg_bin, "auto");
        let enc_args = Self::build_encoder_args(&encoder, profile, &[]);
        cmd.args(&enc_args);
        cmd.args(["-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-ar","48000","-movflags","+faststart", output.to_str().unwrap()]);

        let status = cmd.status()?;
        if !status.success() {
            // Fallback: copy nếu re-encode fail
            let _ = std::fs::copy(input, output);
        }
        Ok(())
    }

    pub fn concat_segments(
        &self,
        segments: &[std::path::PathBuf],
        ffmpeg_bin: &str,
        final_mp4: &Path,
    ) -> Result<()> {
        if segments.is_empty() {
            return Err(anyhow!("Không có segment nào để ghép"));
        }

        if segments.len() == 1 {
            std::fs::copy(&segments[0], final_mp4)?;
            return Ok(());
        }

        let work_dir = final_mp4.parent().unwrap_or(Path::new("."));
        let list_file_name = format!("concat_list_{}.txt", uuid::Uuid::new_v4().simple());
        let list_file = work_dir.join(list_file_name);

        // Kiểm tra xem các stream có đồng nhất 100% về codec, kích thước, fps không
        let can_copy = crate::ffmpeg_locator::FfmpegLocator::can_stream_copy_concat(ffmpeg_bin, segments);

        let mut copy_success = false;

        if can_copy {
            let mut content = String::new();
            for p in segments {
                let p_str = p.to_string_lossy().replace('\\', "/").replace('\'', "'\\''");
                content.push_str(&format!("file '{}'\n", p_str));
            }
            std::fs::write(&list_file, content)?;

            // Ghép nhanh không re-encode (-c copy)
            let output = process_util::std_cmd(ffmpeg_bin)
                .args([
                    "-y",
                    "-nostdin",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    list_file.to_str().unwrap(),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    final_mp4.to_str().unwrap(),
                ])
                .stdin(Stdio::null())
                .output();

            copy_success = match output {
                Ok(ref out) => out.status.success(),
                Err(_) => false,
            };

            let _ = std::fs::remove_file(&list_file);
        }

        if !copy_success {
            if can_copy {
                log::warn!("Ghép copy thất bại dù probe báo đồng nhất — fallback re-encode");
            } else {
                log::info!("Ghép video bằng fallback Re-encode (streams không đồng nhất)");
            }

            // Fallback: Re-encode — lấy max dims + fps thực tế, dùng hardware encoder nếu có
            let mut max_w: u32 = 0;
            let mut max_h: u32 = 0;
            let mut detected_fps: Option<String> = None;
            for seg in segments {
                if let Some((w, h)) = crate::ffmpeg_locator::FfmpegLocator::probe_image_dimensions(ffmpeg_bin, seg) {
                    max_w = max_w.max(w);
                    max_h = max_h.max(h);
                }
            }
            let (target_w, target_h) = match (max_w, max_h) {
                (0, 0) => (1280, 720),
                (w, h) => (w, h),
            };
            // Probe fps từ file đầu (ffprobe JSON) để không ép cứng 30
            {
                let ffprobe_bin = crate::ffmpeg_locator::FfmpegLocator::locate_ffprobe();
                if let Ok(out) = process_util::std_cmd(&ffprobe_bin)
                    .args([
                        "-v", "error",
                        "-select_streams", "v:0",
                        "-show_entries", "stream=avg_frame_rate,r_frame_rate",
                        "-of", "json",
                        segments[0].to_str().unwrap_or_default(),
                    ])
                    .output()
                {
                    if out.status.success() {
                        if let Ok(v) = serde_json::from_slice::<serde_json::Value>(&out.stdout) {
                            if let Some(s) = v
                                .get("streams")
                                .and_then(|a| a.as_array())
                                .and_then(|a| a.first())
                            {
                                let fps_str = s
                                    .get("avg_frame_rate")
                                    .and_then(|x| x.as_str())
                                    .filter(|x| *x != "0/0" && !x.is_empty())
                                    .or_else(|| s.get("r_frame_rate").and_then(|x| x.as_str()))
                                    .unwrap_or("25/1");
                                // Chuẩn hóa 30000/1001 -> 30/1 cho filter fps (tránh 29.97 lẻ)
                                let fps_num: f64 = fps_str
                                    .split('/')
                                    .next()
                                    .and_then(|x| x.parse().ok())
                                    .unwrap_or(25.0);
                                let fps_den: f64 = fps_str
                                    .split('/')
                                    .nth(1)
                                    .and_then(|x| x.parse().ok())
                                    .unwrap_or(1.0);
                                let fps_f = if fps_den != 0.0 { fps_num / fps_den } else { 25.0 };
                                let fps_i = fps_f.round() as u32;
                                if fps_i >= 15 && fps_i <= 60 {
                                    detected_fps = Some(fps_i.to_string());
                                }
                            }
                        }
                    }
                }
            }
            let fps_val = detected_fps.unwrap_or_else(|| "25".to_string());
            log::info!("Fallback concat target: {target_w}x{target_h} @ {fps_val}fps");

            let mut cmd = process_util::std_cmd(ffmpeg_bin);
            cmd.arg("-y").arg("-nostdin");

            let mut filter_complex = String::new();
            let mut concat_inputs = String::new();

            for (i, p) in segments.iter().enumerate() {
                cmd.args(["-i", p.to_str().unwrap()]);
                filter_complex.push_str(&format!(
                    "[{i}:v]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps_val},setpts=PTS-STARTPTS,format=yuv420p[v{i}];"
                ));
                filter_complex.push_str(&format!(
                    "[{i}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{i}];"
                ));
                concat_inputs.push_str(&format!("[v{i}][a{i}]"));
            }

            filter_complex.push_str(&format!(
                "{}concat=n={}:v=1:a=1[vout][aout]",
                concat_inputs,
                segments.len()
            ));

            // Dùng hardware encoder nếu có (nvenc/qsv/amf) cho fallback nhanh hơn 3x
            let encoder = crate::ffmpeg_locator::FfmpegLocator::detect_best_encoder(ffmpeg_bin, "auto");
            let enc_args = Self::build_encoder_args(&encoder, &crate::models::RenderProfile::default(), &[]);
            cmd.args(["-filter_complex", &filter_complex, "-map", "[vout]", "-map", "[aout]"]);
            cmd.args(&enc_args);
            cmd.args([
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-fps_mode",
                "cfr",
                "-movflags",
                "+faststart",
                final_mp4.to_str().unwrap(),
            ]);

            let mut fallback_output = cmd.stdin(Stdio::null()).output().context("Thực thi FFmpeg fallback concat thất bại")?;
            if !fallback_output.status.success() && encoder != "libx264" {
                log::warn!("Hardware encoder {encoder} thất bại trong fallback concat, thử lại bằng libx264 (CPU)...");
                let mut cmd_cpu = process_util::std_cmd(ffmpeg_bin);
                cmd_cpu.arg("-y").arg("-nostdin");
                for p in segments {
                    cmd_cpu.args(["-i", p.to_str().unwrap()]);
                }
                let enc_cpu = Self::build_encoder_args("libx264", &crate::models::RenderProfile::default(), &[]);
                cmd_cpu.args(["-filter_complex", &filter_complex, "-map", "[vout]", "-map", "[aout]"]);
                cmd_cpu.args(&enc_cpu);
                cmd_cpu.args([
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-ar",
                    "48000",
                    "-fps_mode",
                    "cfr",
                    "-movflags",
                    "+faststart",
                    final_mp4.to_str().unwrap(),
                ]);
                fallback_output = cmd_cpu.stdin(Stdio::null()).output().context("Thực thi FFmpeg fallback concat (CPU) thất bại")?;
            }

            if !fallback_output.status.success() {
                let err_msg = String::from_utf8_lossy(&fallback_output.stderr);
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
        }

        Ok(())
    }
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
fn sample_bicubic_reflect(
    src: &[u8],
    w: usize,
    h: usize,
    x: f32,
    y: f32,
) -> [u8; 3] {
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
    fn test_sample_bicubic_reflect_exact_and_subpixel() {
        let src = vec![
            255, 0, 0,    0, 255, 0,
            0, 0, 255,    255, 255, 255,
        ];

        let p00 = sample_bicubic_reflect(&src, 2, 2, 0.0, 0.0);
        assert_eq!(p00[0], 255);

        let p_half = sample_bicubic_reflect(&src, 2, 2, 0.5, 0.5);
        assert!(p_half[0] > 100 && p_half[0] < 160);
    }
}



