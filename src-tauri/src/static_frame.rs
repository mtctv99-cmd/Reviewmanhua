use anyhow::{Context, Result};
use image::imageops::{overlay, FilterType};
use image::{GenericImageView, ImageBuffer, Rgb};
use std::path::{Path, PathBuf};

pub const DEFAULT_OUT_W: u32 = 1280;
pub const DEFAULT_OUT_H: u32 = 720;
pub const ZOOM_HEADROOM: f32 = 1.15;

/// Version tang len 4: bo crop 1600px, giu nguyen 100% trang truyen goc cho frame tinh
pub const STATIC_FRAME_VERSION: u32 = 4;

/// Tinh toan kich thuoc output theo ty le va headroom
pub fn calculate_dimensions(aspect_ratio: &str, draft_mode: bool, headroom: f32) -> (u32, u32) {
    let (mut base_w, mut base_h) = match aspect_ratio {
        "9:16" => (720, 1280),
        "1:1" => (720, 720),
        _ => (DEFAULT_OUT_W, DEFAULT_OUT_H),
    };

    if draft_mode {
        base_w /= 2;
        base_h /= 2;
    }

    let hr = headroom.max(1.0);
    let rw = ((base_w as f32 * hr).round() as u32 / 2) * 2;
    let rh = ((base_h as f32 * hr).round() as u32 / 2) * 2;
    (rw, rh)
}

/// Tinh duong dan cache frame tinh trong draft_frames/
pub fn get_static_frame_path(image_path: &Path, project_root: &Path, headroom: f32) -> PathBuf {
    let resolved_str = image_path.to_string_lossy();
    let mtime = match std::fs::metadata(image_path) {
        Ok(meta) => meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|d| d.as_secs())
            .unwrap_or(0),
        Err(_) => 0,
    };

    let hash_input = format!("{}|{}|{:.2}|v{}", resolved_str, mtime, headroom, STATIC_FRAME_VERSION);
    let hash = format!("{:x}", md5_digest(hash_input.as_bytes()));
    let hash_id = &hash[..10.min(hash.len())];

    let stem = image_path
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("frame");

    project_root
        .join("draft_frames")
        .join(format!("static_{}_{}.jpg", stem, hash_id))
}

fn md5_digest(data: &[u8]) -> u128 {
    let mut h: u128 = 0xcbf29ce484222325;
    for &b in data {
        h ^= b as u128;
        h = h.wrapping_mul(0x100000001b3);
    }
    h
}

/// Tao static frame chuan: BLUR BACKGROUND + CONTAIN FOREGROUND
/// - Nen: anh goc zoom to phu kin target + Gaussian blur.
/// - Truoc: anh goc scale vua khit khung target (contain) dat ngay giua, khong bi crop mat goc.
pub fn render_static_frame(
    src_path: &Path,
    dst_path: &Path,
    target_w: u32,
    target_h: u32,
    blur_radius: u32,
) -> Result<()> {
    if let Some(parent) = dst_path.parent() {
        std::fs::create_dir_all(parent)?;
    }

    if !src_path.exists() {
        let blank: ImageBuffer<Rgb<u8>, Vec<u8>> =
            ImageBuffer::from_pixel(target_w, target_h, Rgb([30, 30, 30]));
        blank.save(dst_path)?;
        return Ok(());
    }

    let img = image::open(src_path)
        .with_context(|| format!("Khong mo duoc anh: {}", src_path.display()))?;

    let (cur_w, cur_h) = img.dimensions();

    // 1. NEN (BACKGROUND): COVER + FAST BLUR
    let scale_bg = (target_w as f32 / cur_w as f32).max(target_h as f32 / cur_h as f32);
    let _bg_w = ((cur_w as f32 * scale_bg).round() as u32).max(1);
    let _bg_h = ((cur_h as f32 * scale_bg).round() as u32).max(1);
    
    // Scale nho de blur nhanh roi scale len
    let small_w = (target_w / 8).max(1);
    let small_h = (target_h / 8).max(1);
    let small_bg_w = ((cur_w as f32 * (small_w as f32 / cur_w as f32).max(small_h as f32 / cur_h as f32)).round() as u32).max(1);
    let small_bg_h = ((cur_h as f32 * (small_w as f32 / cur_w as f32).max(small_h as f32 / cur_h as f32)).round() as u32).max(1);
    
    let small_scaled = img.resize_exact(small_bg_w, small_bg_h, FilterType::Triangle);
    let crop_x = (small_bg_w - small_w) / 2;
    let crop_y = (small_bg_h - small_h) / 2;
    let cropped_small = small_scaled.crop_imm(crop_x, crop_y, small_w, small_h);
    
    let sigma = (blur_radius.max(5) as f32) / 4.0;
    let blurred_small = cropped_small.blur(sigma);
    let mut bg_canvas = blurred_small.resize_exact(target_w, target_h, FilterType::Triangle);

    // 2. ANH TRUOC (FOREGROUND): CONTAIN dat chinh giua
    let scale_fg = (target_w as f32 / cur_w as f32).min(target_h as f32 / cur_h as f32);
    let fg_w = ((cur_w as f32 * scale_fg).round() as u32).max(1);
    let fg_h = ((cur_h as f32 * scale_fg).round() as u32).max(1);
    let fg_img = img.resize_exact(fg_w, fg_h, FilterType::Lanczos3);

    let offset_x = ((target_w - fg_w) / 2) as i64;
    let offset_y = ((target_h - fg_h) / 2) as i64;

    overlay(&mut bg_canvas, &fg_img, offset_x, offset_y);

    let rgb_img = bg_canvas.to_rgb8();
    let file = std::fs::File::create(dst_path)?;
    let mut writer = std::io::BufWriter::new(file);
    let mut encoder = image::codecs::jpeg::JpegEncoder::new_with_quality(&mut writer, 95);
    encoder.encode(
        rgb_img.as_raw(),
        rgb_img.width(),
        rgb_img.height(),
        image::ExtendedColorType::Rgb8,
    )?;

    Ok(())
}

/// Dam bao static frame ton tai, neu chua co thi render on-demand
pub fn ensure_static_frame(
    src_path: &Path,
    project_root: &Path,
    aspect_ratio: &str,
    draft_mode: bool,
) -> Result<PathBuf> {
    let (target_w, target_h) = calculate_dimensions(aspect_ratio, draft_mode, ZOOM_HEADROOM);
    let dst_path = get_static_frame_path(src_path, project_root, ZOOM_HEADROOM);

    if dst_path.exists() {
        if let (Ok(meta_src), Ok(meta_dst)) = (src_path.metadata(), dst_path.metadata()) {
            if let (Ok(mtime_src), Ok(mtime_dst)) = (meta_src.modified(), meta_dst.modified()) {
                if mtime_dst >= mtime_src {
                    return Ok(dst_path);
                }
            }
        }
    }

    render_static_frame(src_path, &dst_path, target_w, target_h, 20)?;
    Ok(dst_path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_calculate_dimensions() {
        let (w, h) = calculate_dimensions("16:9", false, 1.15);
        assert_eq!(w, 1472);
        assert_eq!(h, 828);

        let (w_draft, h_draft) = calculate_dimensions("16:9", true, 1.15);
        assert_eq!(w_draft, 736);
        assert_eq!(h_draft, 414);
    }

    #[test]
    fn test_get_static_frame_path() {
        let p = Path::new("C:/test/sample.jpg");
        let root = Path::new("C:/test/proj");
        let path = get_static_frame_path(p, root, 1.15);
        assert!(path.to_string_lossy().contains("draft_frames"));
        assert!(path.to_string_lossy().contains("static_sample_"));
    }
}
