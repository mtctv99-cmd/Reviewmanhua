use std::path::Path;
use std::process::Command;

pub struct FfmpegLocator;

impl FfmpegLocator {
    pub fn locate_ffmpeg() -> String {
        Self::try_path("ffmpeg")
            .or_else(|| Self::try_path("ffmpeg.exe"))
            .or_else(|| Self::try_in_dir("ffmpeg"))
            .or_else(|| Self::try_in_dir("ffmpeg.exe"))
            .unwrap_or_else(|| "ffmpeg".to_string())
    }

    pub fn ensure_ffmpeg_bin(bin: &str) -> String {
        if bin == "ffmpeg" || bin.trim().is_empty() || !Path::new(bin).exists() {
            let found = Self::locate_ffmpeg();
            if found != "ffmpeg" && Path::new(&found).exists() {
                return found;
            }
        }
        bin.to_string()
    }

    pub fn locate_ffprobe() -> String {
        Self::try_path("ffprobe")
            .or_else(|| Self::try_path("ffprobe.exe"))
            .or_else(|| Self::try_in_dir("ffprobe"))
            .or_else(|| Self::try_in_dir("ffprobe.exe"))
            .unwrap_or_else(|| "ffprobe".to_string())
    }

    pub fn detect_best_encoder(ffmpeg_bin: &str, preferred: &str) -> String {
        if preferred != "auto" && Self::encoder_available(ffmpeg_bin, preferred) {
            return preferred.to_string();
        }

        let fallback_order = ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"];
        for enc in &fallback_order {
            if Self::encoder_available(ffmpeg_bin, enc) {
                return enc.to_string();
            }
        }
        "libx264".to_string()
    }

    fn encoder_available(ffmpeg_bin: &str, encoder: &str) -> bool {
        if let Ok(out) = Command::new(ffmpeg_bin)
            .args(["-hide_banner", "-encoders"])
            .output()
        {
            let text = String::from_utf8_lossy(&out.stdout);
            text.contains(encoder)
        } else {
            false
        }
    }

    pub fn probe_audio_duration(ffprobe_bin: &str, path: &Path) -> f32 {
        let output = Command::new(ffprobe_bin)
            .args([
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path.to_str().unwrap_or_default(),
            ])
            .output();

        match output {
            Ok(out) if out.status.success() => {
                let text = String::from_utf8_lossy(&out.stdout);
                text.trim().parse::<f32>().unwrap_or(3.0)
            }
            _ => 3.0,
        }
    }

    pub fn probe_video_duration(ffprobe_bin: &str, path: &Path) -> f32 {
        Self::probe_audio_duration(ffprobe_bin, path)
    }

    /// Kiểm tra xem danh sách video có thể ghép nhanh (-c copy) an toàn hay không:
    /// Các video phải cùng codec, width, height, pix_fmt và framerate.
    pub fn can_stream_copy_concat(ffmpeg_bin: &str, segments: &[std::path::PathBuf]) -> bool {
        if segments.len() <= 1 {
            return true;
        }

        let first_meta = Self::probe_video_stream_meta(ffmpeg_bin, &segments[0]);
        if first_meta.is_none() {
            return false;
        }
        let first_meta = first_meta.unwrap();

        for seg in &segments[1..] {
            let meta = match Self::probe_video_stream_meta(ffmpeg_bin, seg) {
                Some(m) => m,
                None => return false,
            };
            if meta != first_meta {
                return false;
            }
        }

        true
    }

    fn probe_video_stream_meta(ffmpeg_bin: &str, path: &Path) -> Option<(String, u32, u32, String, String)> {
        let output = Command::new(ffmpeg_bin)
            .args(["-hide_banner", "-i", path.to_str().unwrap_or_default()])
            .output()
            .ok()?;

        let stderr = String::from_utf8_lossy(&output.stderr);
        for line in stderr.lines() {
            if line.contains("Stream #") && line.contains("Video:") {
                // Ví dụ: Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 1280x720 [SAR 1:1 DAR 16:9], 134 kb/s, 30 fps, ...
                let mut codec = String::new();
                let mut pix_fmt = String::new();
                let mut fps = String::new();
                let mut w = 0u32;
                let mut h = 0u32;

                let parts: Vec<&str> = line.split(',').map(str::trim).collect();
                for (i, p) in parts.iter().enumerate() {
                    if i == 0 {
                        if let Some(c) = p.split("Video:").nth(1) {
                            codec = c.trim().split_whitespace().next().unwrap_or("").to_string();
                        }
                    } else if p.contains("fps") || p.contains("tbr") {
                        if let Some(f) = p.split_whitespace().next() {
                            fps = f.to_string();
                        }
                    } else if p.contains('x') {
                        if let Some(dim) = p.split_whitespace().find(|s| s.contains('x')) {
                            let dims: Vec<&str> = dim.split('x').collect();
                            if dims.len() == 2 {
                                if let (Ok(pw), Ok(ph)) = (dims[0].parse::<u32>(), dims[1].trim_end_matches(',').parse::<u32>()) {
                                    w = pw;
                                    h = ph;
                                }
                            }
                        }
                    } else if p.contains("yuv") || p.contains("rgb") || p.contains("bgr") {
                        pix_fmt = p.split('(').next().unwrap_or(p).trim().to_string();
                    }
                }

                if w > 0 && h > 0 {
                    return Some((codec, w, h, pix_fmt, fps));
                }
            }
        }

        None
    }

    pub fn probe_image_dimensions(ffmpeg_bin: &str, path: &Path) -> Option<(u32, u32)> {
        let output = Command::new(ffmpeg_bin)
            .args(["-i", path.to_str().unwrap_or_default()])
            .output()
            .ok()?;

        let stderr = String::from_utf8_lossy(&output.stderr);
        let mut width = 0u32;
        let mut height = 0u32;

        for line in stderr.lines() {
            if line.contains("Video:") || line.contains(", ") {
                if let Some(dim_part) = line.split_whitespace().find(|s| s.contains('x')) {
                    let dims: Vec<&str> = dim_part.split('x').collect();
                    if dims.len() == 2 {
                        if let Ok(w) = dims[0].parse::<u32>() {
                            width = w;
                        }
                        if let Ok(h) = dims[1].trim_end_matches(',').parse::<u32>() {
                            height = h;
                        }
                    }
                }
                break;
            }
        }

        if width > 0 && height > 0 {
            Some((width, height))
        } else {
            None
        }
    }

    fn try_path(name: &str) -> Option<String> {
        let output = Command::new(name).arg("-version").output().ok()?;
        if output.status.success() {
            Some(name.to_string())
        } else {
            None
        }
    }

    fn try_in_dir(name: &str) -> Option<String> {
        let mut candidate_dirs = Vec::new();
        if let Ok(current) = std::env::current_dir() {
            candidate_dirs.push(current.join("bin"));
            candidate_dirs.push(current.join("tools"));
            candidate_dirs.push(current.join("src-tauri").join("bin"));
            candidate_dirs.push(current.clone());
            if let Some(parent) = current.parent() {
                candidate_dirs.push(parent.join("bin"));
                candidate_dirs.push(parent.join("src-tauri").join("bin"));
                candidate_dirs.push(parent.to_path_buf());
            }
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(exe_dir) = exe.parent() {
                candidate_dirs.push(exe_dir.join("bin"));
                candidate_dirs.push(exe_dir.to_path_buf());
                if let Some(parent) = exe_dir.parent() {
                    candidate_dirs.push(parent.join("bin"));
                    candidate_dirs.push(parent.join("src-tauri").join("bin"));
                    candidate_dirs.push(parent.to_path_buf());
                    if let Some(p2) = parent.parent() {
                        candidate_dirs.push(p2.join("bin"));
                        candidate_dirs.push(p2.join("src-tauri").join("bin"));
                    }
                }
            }
        }

        for dir in candidate_dirs {
            let candidate = dir.join(name);
            if candidate.exists() {
                return Some(candidate.to_string_lossy().to_string());
            }
            #[cfg(windows)]
            {
                let candidate_exe = dir.join(format!("{}.exe", name));
                if candidate_exe.exists() {
                    return Some(candidate_exe.to_string_lossy().to_string());
                }
            }
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_locate_ffmpeg_paths() {
        let ffmpeg = FfmpegLocator::locate_ffmpeg();
        let ffprobe = FfmpegLocator::locate_ffprobe();
        println!("LOCATED FFMPEG: {}", ffmpeg);
        println!("LOCATED FFPROBE: {}", ffprobe);
        assert!(!ffmpeg.is_empty());
    }
}
