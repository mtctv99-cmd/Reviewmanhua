use crate::process_util;
use std::collections::HashMap;
use std::path::Path;
use std::process::Stdio;
use std::sync::{Mutex, OnceLock};

static ENCODER_CACHE: OnceLock<Mutex<HashMap<String, String>>> = OnceLock::new();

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

    /// Suy ra ffprobe bin từ ffmpeg bin (cùng thư mục), fallback về PATH
    fn ffprobe_for(ffmpeg_bin: &str) -> String {
        if ffmpeg_bin.contains("ffprobe") {
            return ffmpeg_bin.to_string();
        }
        // Thử thay thế ffmpeg -> ffprobe trong cùng path
        let candidate = ffmpeg_bin
            .replace("ffmpeg.exe", "ffprobe.exe")
            .replace("ffmpeg", "ffprobe");
        if candidate != ffmpeg_bin && Path::new(&candidate).exists() {
            return candidate;
        }
        // Thử cùng thư mục
        if let Some(parent) = Path::new(ffmpeg_bin).parent() {
            for name in ["ffprobe.exe", "ffprobe"] {
                let p = parent.join(name);
                if p.exists() {
                    return p.to_string_lossy().to_string();
                }
            }
        }
        Self::locate_ffprobe()
    }

    pub fn detect_best_encoder(ffmpeg_bin: &str, preferred: &str) -> String {
        // Cache theo (ffmpeg_bin, preferred) — tránh spawn ffmpeg 3-4 lần mỗi render
        let cache_key = format!("{}|{}", ffmpeg_bin, preferred);
        if let Some(cached) = Self::get_cached_encoder(&cache_key) {
            return cached;
        }
        let result = Self::detect_best_encoder_uncached(ffmpeg_bin, preferred);
        Self::set_cached_encoder(cache_key, result.clone());
        result
    }

    fn detect_best_encoder_uncached(ffmpeg_bin: &str, preferred: &str) -> String {
        if preferred != "auto" && Self::encoder_available(ffmpeg_bin, preferred) {
            return preferred.to_string();
        }

        // Ưu tiên NVENC (GPU rời) -> QSV (Intel Quick Sync iGPU/Arc) -> libx264 (CPU) -> AMF (AMD)
        let fallback_order = ["h264_nvenc", "h264_qsv", "libx264", "h264_amf"];
        for enc in &fallback_order {
            if Self::encoder_available(ffmpeg_bin, enc) {
                return enc.to_string();
            }
        }
        "libx264".to_string()
    }

    fn get_cached_encoder(key: &str) -> Option<String> {
        let map = ENCODER_CACHE.get()?.lock().ok()?;
        map.get(key).cloned()
    }

    fn set_cached_encoder(key: String, val: String) {
        let map = ENCODER_CACHE.get_or_init(|| Mutex::new(HashMap::new()));
        if let Ok(mut m) = map.lock() {
            m.insert(key, val);
        }
    }

    fn encoder_available(ffmpeg_bin: &str, encoder: &str) -> bool {
        if encoder == "libx264" {
            return true;
        }

        // Không chỉ check text "-encoders" vì driver GPU có thể thiếu hoặc version mismatch.
        // Phải test thực thi mã hóa 1 frame thực tế để đảm bảo encoder khởi tạo thành công trên phần cứng.
        if let Ok(status) = process_util::std_cmd(ffmpeg_bin)
            .args([
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=s=64x64:d=0.04",
                "-c:v",
                encoder,
                "-f",
                "null",
                "-",
            ])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
        {
            status.success()
        } else {
            false
        }
    }

    pub fn probe_audio_duration(ffprobe_bin: &str, path: &Path) -> f32 {
        let output = process_util::std_cmd(ffprobe_bin)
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

    /// Kiểm tra xem danh sách video có thể ghép nhanh (-c copy) an toàn hay không.
    /// Dùng ffprobe JSON (chính xác) + fallback parse stderr cũ.
    /// So sánh: codec, width, height, pix_fmt, fps (tolerance), và audio params.
    pub fn can_stream_copy_concat(ffmpeg_bin: &str, segments: &[std::path::PathBuf]) -> bool {
        if segments.len() <= 1 {
            return true;
        }

        let ffprobe_bin = Self::ffprobe_for(ffmpeg_bin);
        let first_v = Self::probe_video_stream_meta(&ffprobe_bin, &segments[0]);
        if first_v.is_none() {
            // Fallback: thử probe bằng ffmpeg_bin trực tiếp (ffprobe có thể thiếu)
            let first_v2 = Self::probe_video_stream_meta(ffmpeg_bin, &segments[0]);
            if first_v2.is_none() {
                log::warn!("can_stream_copy: không probe được file đầu {:?}", segments[0]);
                return false;
            }
            return Self::can_copy_with_meta(ffmpeg_bin, &first_v2.unwrap(), &segments[1..]);
        }
        let first_v = first_v.unwrap();
        // Kiểm tra nhanh: nếu probe video fail ở bất kỳ file nào -> không copy
        for seg in &segments[1..] {
            let meta = Self::probe_video_stream_meta(&ffprobe_bin, seg)
                .or_else(|| Self::probe_video_stream_meta(ffmpeg_bin, seg));
            match meta {
                Some(m) => {
                    if !Self::video_meta_equal(&first_v, &m) {
                        log::info!(
                            "can_stream_copy: mismatch video {:?} vs {:?} -> fallback re-encode",
                            first_v, m
                        );
                        return false;
                    }
                }
                None => {
                    log::warn!("can_stream_copy: không probe được {:?}", seg);
                    return false;
                }
            }
        }
        // Kiểm tra audio tương thích (sample_rate, channels, codec)
        let first_a = Self::probe_audio_stream_meta(&ffprobe_bin, &segments[0])
            .or_else(|| Self::probe_audio_stream_meta(ffmpeg_bin, &segments[0]));
        if let Some(fa) = first_a {
            for seg in &segments[1..] {
                let ma = Self::probe_audio_stream_meta(&ffprobe_bin, seg)
                    .or_else(|| Self::probe_audio_stream_meta(ffmpeg_bin, seg));
                match ma {
                    Some(m) => {
                        if fa != m {
                            log::info!(
                                "can_stream_copy: mismatch audio {:?} vs {:?} -> fallback re-encode",
                                fa, m
                            );
                            return false;
                        }
                    }
                    None => {
                        // File không có audio stream -> vẫn có thể copy nếu tất cả đều không có audio
                        // Nhưng nếu first có audio mà file sau không có -> mismatch
                        log::info!("can_stream_copy: file {:?} không có audio stream", seg);
                        return false;
                    }
                }
            }
        }
        true
    }

    fn can_copy_with_meta(
        ffmpeg_bin: &str,
        first: &(String, u32, u32, String, String),
        rest: &[std::path::PathBuf],
    ) -> bool {
        let ffprobe_bin = Self::ffprobe_for(ffmpeg_bin);
        for seg in rest {
            let meta = Self::probe_video_stream_meta(&ffprobe_bin, seg)
                .or_else(|| Self::probe_video_stream_meta(ffmpeg_bin, seg));
            match meta {
                Some(m) => {
                    if !Self::video_meta_equal(first, &m) {
                        return false;
                    }
                }
                None => return false,
            }
        }
        true
    }

    fn video_meta_equal(a: &(String, u32, u32, String, String), b: &(String, u32, u32, String, String)) -> bool {
        if a.0 != b.0 || a.1 != b.1 || a.2 != b.2 || a.3 != b.3 {
            return false;
        }
        // fps dạng "25/1" hoặc "30000/1001" — so sánh float với tolerance 0.5%
        let fa = Self::parse_fps(&a.4);
        let fb = Self::parse_fps(&b.4);
        if fa.is_none() || fb.is_none() {
            return a.4 == b.4;
        }
        let (fa, fb) = (fa.unwrap(), fb.unwrap());
        if fa == 0.0 && fb == 0.0 {
            return true;
        }
        let max = fa.max(fb);
        ((fa - fb).abs() / max) < 0.005
    }

    fn parse_fps(s: &str) -> Option<f64> {
        let t = s.trim();
        if t.is_empty() || t == "0/0" {
            return None;
        }
        if t.contains('/') {
            let parts: Vec<&str> = t.split('/').collect();
            if parts.len() == 2 {
                let num: f64 = parts[0].parse().ok()?;
                let den: f64 = parts[1].parse().ok()?;
                if den == 0.0 {
                    return None;
                }
                return Some(num / den);
            }
        }
        t.parse::<f64>().ok()
    }

    /// Probe video stream bằng ffprobe JSON (ưu tiên), fallback về ffmpeg -i parse cũ
    fn probe_video_stream_meta(ffprobe_bin: &str, path: &Path) -> Option<(String, u32, u32, String, String)> {
        // Thử ffprobe JSON trước — chính xác, không phụ thuộc locale/format stderr
        if let Some(meta) = Self::probe_video_json(ffprobe_bin, path) {
            return Some(meta);
        }
        // Fallback: parse ffmpeg -i stderr (giữ logic cũ cho môi trường thiếu ffprobe)
        Self::probe_video_legacy(ffprobe_bin, path)
    }

    fn probe_video_json(ffprobe_bin: &str, path: &Path) -> Option<(String, u32, u32, String, String)> {
        let output = process_util::std_cmd(ffprobe_bin)
            .args([
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=codec_name,width,height,pix_fmt,avg_frame_rate,r_frame_rate",
                "-of", "json",
                path.to_str().unwrap_or_default(),
            ])
            .output()
            .ok()?;
        if !output.status.success() {
            return None;
        }
        let text = String::from_utf8_lossy(&output.stdout);
        let v: serde_json::Value = serde_json::from_str(&text).ok()?;
        let stream = v.get("streams")?.as_array()?.first()?;
        let codec = stream.get("codec_name")?.as_str()?.to_string();
        let w = stream.get("width")?.as_u64()? as u32;
        let h = stream.get("height")?.as_u64()? as u32;
        if w == 0 || h == 0 {
            return None;
        }
        let pix_fmt = stream.get("pix_fmt")?.as_str().unwrap_or("yuv420p").to_string();
        // avg_frame_rate ưu tiên, fallback r_frame_rate
        let fps = stream
            .get("avg_frame_rate")
            .and_then(|x| x.as_str())
            .filter(|s| *s != "0/0" && !s.is_empty())
            .or_else(|| stream.get("r_frame_rate").and_then(|x| x.as_str()))
            .unwrap_or("0/0")
            .to_string();
        Some((codec, w, h, pix_fmt, fps))
    }

    /// Giữ logic parse cũ làm fallback
    fn probe_video_legacy(ffprobe_bin: &str, path: &Path) -> Option<(String, u32, u32, String, String)> {
        let output = process_util::std_cmd(ffprobe_bin)
            .args(["-hide_banner", "-i", path.to_str().unwrap_or_default()])
            .output()
            .ok()?;

        let stderr = String::from_utf8_lossy(&output.stderr);
        for line in stderr.lines() {
            if line.contains("Stream #") && line.contains("Video:") {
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
                            // Legacy chỉ có "30" -> chuẩn hóa thành "30/1" để so sánh với JSON
                            if !fps.contains('/') {
                                fps = format!("{}/1", fps);
                            }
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

    /// Probe audio stream: (codec_name, sample_rate, channels)
    fn probe_audio_stream_meta(ffprobe_bin: &str, path: &Path) -> Option<(String, u32, u32)> {
        let output = process_util::std_cmd(ffprobe_bin)
            .args([
                "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=codec_name,sample_rate,channels",
                "-of", "json",
                path.to_str().unwrap_or_default(),
            ])
            .output()
            .ok()?;
        if !output.status.success() {
            return None;
        }
        let text = String::from_utf8_lossy(&output.stdout);
        let v: serde_json::Value = serde_json::from_str(&text).ok()?;
        let stream = v.get("streams")?.as_array()?.first()?;
        let codec = stream.get("codec_name")?.as_str()?.to_string();
        let sr_str = stream.get("sample_rate")?.as_str()?;
        let sr: u32 = sr_str.parse().ok()?;
        let ch = stream.get("channels")?.as_u64()? as u32;
        Some((codec, sr, ch))
    }

    pub fn probe_image_dimensions(ffmpeg_bin: &str, path: &Path) -> Option<(u32, u32)> {
        // Ưu tiên ffprobe JSON (chính xác)
        let ffprobe_bin = Self::ffprobe_for(ffmpeg_bin);
        if let Some(dims) = Self::probe_dims_json(&ffprobe_bin, path) {
            return Some(dims);
        }
        // Fallback legacy
        Self::probe_dims_legacy(ffmpeg_bin, path)
    }

    fn probe_dims_json(ffprobe_bin: &str, path: &Path) -> Option<(u32, u32)> {
        let output = process_util::std_cmd(ffprobe_bin)
            .args([
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "json",
                path.to_str().unwrap_or_default(),
            ])
            .output()
            .ok()?;
        if !output.status.success() {
            return None;
        }
        let text = String::from_utf8_lossy(&output.stdout);
        let v: serde_json::Value = serde_json::from_str(&text).ok()?;
        let stream = v.get("streams")?.as_array()?.first()?;
        let w = stream.get("width")?.as_u64()? as u32;
        let h = stream.get("height")?.as_u64()? as u32;
        if w > 0 && h > 0 { Some((w, h)) } else { None }
    }

    fn probe_dims_legacy(ffmpeg_bin: &str, path: &Path) -> Option<(u32, u32)> {
        let output = process_util::std_cmd(ffmpeg_bin)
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
        let output = process_util::std_cmd(name).arg("-version").output().ok()?;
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
                candidate_dirs.push(exe_dir.join("resources").join("bin"));
                candidate_dirs.push(exe_dir.join("resources"));
                candidate_dirs.push(exe_dir.to_path_buf());
                if let Some(parent) = exe_dir.parent() {
                    candidate_dirs.push(parent.join("bin"));
                    candidate_dirs.push(parent.join("resources").join("bin"));
                    candidate_dirs.push(parent.join("resources"));
                    candidate_dirs.push(parent.join("src-tauri").join("bin"));
                    candidate_dirs.push(parent.to_path_buf());
                    if let Some(p2) = parent.parent() {
                        candidate_dirs.push(p2.join("bin"));
                        candidate_dirs.push(p2.join("resources").join("bin"));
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

    #[test]
    fn test_parse_fps() {
        assert_eq!(FfmpegLocator::parse_fps("25/1"), Some(25.0));
        assert_eq!(FfmpegLocator::parse_fps("30000/1001").unwrap().round(), 30.0);
        assert_eq!(FfmpegLocator::parse_fps("30/1"), Some(30.0));
        assert!(FfmpegLocator::parse_fps("0/0").is_none());
    }

    #[test]
    fn test_video_meta_equal() {
        let a = ("h264".to_string(), 1280, 720, "yuv420p".to_string(), "25/1".to_string());
        let b = ("h264".to_string(), 1280, 720, "yuv420p".to_string(), "25/1".to_string());
        assert!(FfmpegLocator::video_meta_equal(&a, &b));
        // 30 vs 29.97 tolerance 0.5% -> false (1% diff)
        let c = ("h264".to_string(), 1280, 720, "yuv420p".to_string(), "30000/1001".to_string());
        let d = ("h264".to_string(), 1280, 720, "yuv420p".to_string(), "30/1".to_string());
        assert!(!FfmpegLocator::video_meta_equal(&c, &d));
    }
}
