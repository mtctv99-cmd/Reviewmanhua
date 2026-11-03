use anyhow::{Context, Result};
use image::imageops::{overlay, FilterType};
use image::{GenericImageView, ImageBuffer, Rgb};
use std::path::{Path, PathBuf};

pub const DEFAULT_OUT_W: u32 = 1280;
pub const DEFAULT_OUT_H: u32 = 720;
pub const ZOOM_HEADROOM: f32 = 1.15;

/// Version tăng lên 7: bổ sung aspect_ratio và draft_mode vào hash, chống tràn số trừ khi scale blur
pub const STATIC_FRAME_VERSION: u32 = 7;

#[derive(Debug, Clone)]
pub struct StaticFrameOptions {
    pub aspect_ratio: String,
    pub draft_mode: bool,
    pub flip_h: bool,
    pub micro_crop: bool,
    pub crop_percent: u32,
    pub color_shift: bool,
    pub hue_shift: bool,
    pub vignette: bool,
    pub preset: String,
}

impl Default for StaticFrameOptions {
    fn default() -> Self {
        Self {
            aspect_ratio: "16:9".to_string(),
            draft_mode: false,
            flip_h: false,
            micro_crop: false,
            crop_percent: 8,
            color_shift: false,
            hue_shift: false,
            vignette: false,
            preset: "aggressive".to_string(),
        }
    }
}

impl StaticFrameOptions {
    pub fn from_profile(profile: &crate::models::RenderProfile) -> Self {
        let ac = &profile.anti_copyright;
        let ac_on = ac.enabled;
        Self {
            aspect_ratio: profile.aspect.ratio.clone(),
            draft_mode: profile.draft_mode,
            flip_h: (ac_on && ac.flip_horizontal) || profile.animation.flip_horizontal,
            micro_crop: ac_on && ac.micro_crop,
            crop_percent: ac.crop_percent,
            color_shift: ac_on && ac.color_shift,
            hue_shift: ac_on && ac.hue_shift,
            vignette: ac_on && ac.vignette,
            preset: ac.preset.clone(),
        }
    }
}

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
pub fn get_static_frame_path(
    image_path: &Path,
    project_root: &Path,
    headroom: f32,
    opts: &StaticFrameOptions,
) -> PathBuf {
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

    let hash_input = format!(
        "{}|{}|{:.2}|ar_{}|dm_{}|flip_{}|mc_{}_{}|cs_{}|hs_{}|vg_{}|ps_{}|v{}",
        resolved_str,
        mtime,
        headroom,
        opts.aspect_ratio,
        opts.draft_mode,
        opts.flip_h,
        opts.micro_crop,
        opts.crop_percent,
        opts.color_shift,
        opts.hue_shift,
        opts.vignette,
        opts.preset,
        STATIC_FRAME_VERSION
    );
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

/// Tao static frame chuan: BLUR BACKGROUND + CONTAIN FOREGROUND + BAKED ANTI-COPYRIGHT
/// - Nen: anh goc zoom to phu kin target + Gaussian blur.
/// - Truoc: anh goc micro-crop & scale vua khit khung target (contain) dat ngay giua.
/// - Baked: Contrast + Saturation + Hue Shift + Vignette + Unsharp Mask (0ms lúc render).
pub fn render_static_frame(
    src_path: &Path,
    dst_path: &Path,
    target_w: u32,
    target_h: u32,
    blur_radius: u32,
    opts: &StaticFrameOptions,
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

    let raw_img = image::open(src_path)
        .with_context(|| format!("Khong mo duoc anh: {}", src_path.display()))?;
    let img = if opts.flip_h {
        raw_img.fliph()
    } else {
        raw_img
    };

    let (cur_w, cur_h) = img.dimensions();

    // 0. MICRO-CROP (xén nhẹ viền nếu bật)
    let img = if opts.micro_crop && opts.crop_percent > 0 {
        let crop_pct = (opts.crop_percent.clamp(1, 20) as f32 / 100.0) / 2.0;
        let cut_x = ((cur_w as f32 * crop_pct).round() as u32).min(cur_w / 4);
        let cut_y = ((cur_h as f32 * crop_pct).round() as u32).min(cur_h / 4);
        let crop_w = (cur_w.saturating_sub(cut_x * 2)).max(1);
        let crop_h = (cur_h.saturating_sub(cut_y * 2)).max(1);
        img.crop_imm(cut_x, cut_y, crop_w, crop_h)
    } else {
        img
    };
    let (cur_w, cur_h) = img.dimensions();

    // 1. NEN (BACKGROUND): COVER + FAST BLUR
    let scale_bg = (target_w as f32 / cur_w as f32).max(target_h as f32 / cur_h as f32);
    let _bg_w = ((cur_w as f32 * scale_bg).round() as u32).max(1);
    let _bg_h = ((cur_h as f32 * scale_bg).round() as u32).max(1);

    // Scale nho de blur nhanh roi scale len
    let small_w = (target_w / 8).max(1);
    let small_h = (target_h / 8).max(1);
    let small_bg_w = ((cur_w as f32
        * (small_w as f32 / cur_w as f32).max(small_h as f32 / cur_h as f32))
    .round() as u32)
        .max(1);
    let small_bg_h = ((cur_h as f32
        * (small_w as f32 / cur_w as f32).max(small_h as f32 / cur_h as f32))
    .round() as u32)
        .max(1);

    let small_scaled = img.resize_exact(small_bg_w, small_bg_h, FilterType::Triangle);
    let crop_x = small_bg_w.saturating_sub(small_w) / 2;
    let crop_y = small_bg_h.saturating_sub(small_h) / 2;
    let safe_crop_w = small_w.min(small_bg_w.saturating_sub(crop_x)).max(1);
    let safe_crop_h = small_h.min(small_bg_h.saturating_sub(crop_y)).max(1);
    let cropped_small = small_scaled.crop_imm(crop_x, crop_y, safe_crop_w, safe_crop_h);

    let sigma = (blur_radius.max(5) as f32) / 4.0;
    let blurred_small = cropped_small.blur(sigma);
    let mut bg_canvas = blurred_small.resize_exact(target_w, target_h, FilterType::Triangle);

    // 2. ANH TRUOC (FOREGROUND): CONTAIN dat chinh giua
    let scale_fg = (target_w as f32 / cur_w as f32).min(target_h as f32 / cur_h as f32);
    let fg_w = ((cur_w as f32 * scale_fg).round() as u32).max(1);
    let fg_h = ((cur_h as f32 * scale_fg).round() as u32).max(1);
    let fg_img = img.resize_exact(fg_w, fg_h, FilterType::Lanczos3);

    let offset_x = (target_w.saturating_sub(fg_w) / 2) as i64;
    let offset_y = (target_h.saturating_sub(fg_h) / 2) as i64;

    overlay(&mut bg_canvas, &fg_img, offset_x, offset_y);

    let mut rgb_img = bg_canvas.to_rgb8();

    // 3. ENHANCE MÀU SẮC, CONTRAST, SATURATION, HUE SHIFT VÀ UNSHARP MASK
    enhance_color_and_details(&mut rgb_img, opts.color_shift, opts.hue_shift, &opts.preset);

    // 4. VIGNETTE TỐI 4 GÓC (nếu bật)
    if opts.vignette {
        apply_vignette(&mut rgb_img, &opts.preset);
    }

    let tmp_path = dst_path.with_extension(format!("tmp.{}", uuid::Uuid::new_v4().simple()));
    {
        let file = std::fs::File::create(&tmp_path)?;
        let mut writer = std::io::BufWriter::new(file);
        let mut encoder = image::codecs::jpeg::JpegEncoder::new_with_quality(&mut writer, 95);
        encoder.encode(
            rgb_img.as_raw(),
            rgb_img.width(),
            rgb_img.height(),
            image::ExtendedColorType::Rgb8,
        )?;
        use std::io::Write;
        writer.flush()?;
    }
    if let Err(_) = std::fs::rename(&tmp_path, dst_path) {
        let _ = std::fs::copy(&tmp_path, dst_path);
        let _ = std::fs::remove_file(&tmp_path);
    }

    Ok(())
}

/// Tối 4 góc (Vignette) mượt mà bằng Rayon song song
pub fn apply_vignette(img: &mut ImageBuffer<Rgb<u8>, Vec<u8>>, preset: &str) {
    use rayon::prelude::*;
    let target_w = img.width();
    let target_h = img.height();
    let cx = target_w as f32 / 2.0;
    let cy = target_h as f32 / 2.0;
    let max_r_sq = cx * cx + cy * cy;
    let falloff_strength = if preset == "aggressive" {
        0.38f32
    } else {
        0.28f32
    };

    img.par_chunks_exact_mut((target_w * 3) as usize)
        .enumerate()
        .for_each(|(y, row)| {
            let dy = y as f32 - cy;
            let dy_sq = dy * dy;
            for (x, pix) in row.chunks_exact_mut(3).enumerate() {
                let dx = x as f32 - cx;
                let dist_norm = (dx * dx + dy_sq) / max_r_sq;
                let factor = (1.0 - falloff_strength * dist_norm).clamp(0.0, 1.0);
                pix[0] = (pix[0] as f32 * factor) as u8;
                pix[1] = (pix[1] as f32 * factor) as u8;
                pix[2] = (pix[2] as f32 * factor) as u8;
            }
        });
}

/// Tang cuong do ruc ro, tuong phan, xoay nhe goc mau (Hue Shift) va lam net nhe (Unsharpen)
pub fn enhance_color_and_details(
    img: &mut ImageBuffer<Rgb<u8>, Vec<u8>>,
    color_shift: bool,
    hue_shift: bool,
    preset: &str,
) {
    use rayon::prelude::*;

    let (sat_mult, cont_mult, bright_add) = if color_shift {
        if preset == "aggressive" {
            (1.22f32, 1.12f32, 5.0f32)
        } else if preset == "medium" {
            (1.14f32, 1.08f32, 2.5f32)
        } else {
            (1.08f32, 1.05f32, 2.5f32)
        }
    } else {
        (1.14f32, 1.05f32, 0.0f32)
    };

    let hue_deg: f32 = if hue_shift {
        if preset == "aggressive" {
            5.0
        } else {
            3.0
        }
    } else {
        0.0
    };
    let theta = hue_deg.to_radians();
    let cos_a = theta.cos();
    let sin_a = theta.sin();

    let m00 = 0.213 + cos_a * 0.787 - sin_a * 0.213;
    let m01 = 0.715 - cos_a * 0.715 - sin_a * 0.715;
    let m02 = 0.072 - cos_a * 0.072 + sin_a * 0.928;

    let m10 = 0.213 - cos_a * 0.213 + sin_a * 0.143;
    let m11 = 0.715 + cos_a * 0.285 + sin_a * 0.140;
    let m12 = 0.072 - cos_a * 0.072 - sin_a * 0.283;

    let m20 = 0.213 - cos_a * 0.213 - sin_a * 0.787;
    let m21 = 0.715 - cos_a * 0.715 + sin_a * 0.715;
    let m22 = 0.072 + cos_a * 0.928 + sin_a * 0.072;

    img.par_chunks_exact_mut(3).for_each(|pixel| {
        let mut r = pixel[0] as f32;
        let mut g = pixel[1] as f32;
        let mut b = pixel[2] as f32;

        if hue_shift {
            let hr = r * m00 + g * m01 + b * m02;
            let hg = r * m10 + g * m11 + b * m12;
            let hb = r * m20 + g * m21 + b * m22;
            r = hr;
            g = hg;
            b = hb;
        }

        let gray = 0.2126 * r + 0.7152 * g + 0.0722 * b;
        r = gray + (r - gray) * sat_mult;
        g = gray + (g - gray) * sat_mult;
        b = gray + (b - gray) * sat_mult;

        r = (r - 128.0) * cont_mult + 128.0 + bright_add;
        g = (g - 128.0) * cont_mult + 128.0 + bright_add;
        b = (b - 128.0) * cont_mult + 128.0 + bright_add;

        pixel[0] = r.clamp(0.0, 255.0) as u8;
        pixel[1] = g.clamp(0.0, 255.0) as u8;
        pixel[2] = b.clamp(0.0, 255.0) as u8;
    });

    let sharpened = image::imageops::unsharpen(img, 1.0, 2);
    *img = sharpened;
}

/// Dam bao static frame ton tai theo options chi tiet, neu chua co thi render on-demand
pub fn ensure_static_frame_with_options(
    src_path: &Path,
    project_root: &Path,
    opts: &StaticFrameOptions,
) -> Result<PathBuf> {
    let actual_src = if src_path.is_relative() {
        project_root.join(src_path)
    } else {
        src_path.to_path_buf()
    };
    let (target_w, target_h) =
        calculate_dimensions(&opts.aspect_ratio, opts.draft_mode, ZOOM_HEADROOM);
    let dst_path = get_static_frame_path(&actual_src, project_root, ZOOM_HEADROOM, opts);

    if dst_path.exists() {
        if let (Ok(meta_src), Ok(meta_dst)) = (actual_src.metadata(), dst_path.metadata()) {
            if meta_dst.len() > 100 {
                if let (Ok(mtime_src), Ok(mtime_dst)) = (meta_src.modified(), meta_dst.modified()) {
                    if mtime_dst >= mtime_src {
                        return Ok(dst_path);
                    }
                }
            }
        }
    }

    render_static_frame(&actual_src, &dst_path, target_w, target_h, 20, opts)?;
    Ok(dst_path)
}

/// Helper tien loi tao frame tinh truc tiep tu RenderProfile
pub fn ensure_static_frame_from_profile(
    src_path: &Path,
    project_root: &Path,
    profile: &crate::models::RenderProfile,
) -> Result<PathBuf> {
    let opts = StaticFrameOptions::from_profile(profile);
    ensure_static_frame_with_options(src_path, project_root, &opts)
}

/// Giữ hàm cũ tương thích ngược
pub fn ensure_static_frame(
    src_path: &Path,
    project_root: &Path,
    aspect_ratio: &str,
    draft_mode: bool,
    flip_h: bool,
) -> Result<PathBuf> {
    let opts = StaticFrameOptions {
        aspect_ratio: aspect_ratio.to_string(),
        draft_mode,
        flip_h,
        ..Default::default()
    };
    ensure_static_frame_with_options(src_path, project_root, &opts)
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
        let opt_normal = StaticFrameOptions {
            flip_h: false,
            ..Default::default()
        };
        let opt_flipped = StaticFrameOptions {
            flip_h: true,
            ..Default::default()
        };
        let opt_9_16 = StaticFrameOptions {
            aspect_ratio: "9:16".to_string(),
            ..Default::default()
        };
        let opt_draft = StaticFrameOptions {
            draft_mode: true,
            ..Default::default()
        };
        let path_normal = get_static_frame_path(p, root, 1.15, &opt_normal);
        let path_flipped = get_static_frame_path(p, root, 1.15, &opt_flipped);
        let path_9_16 = get_static_frame_path(p, root, 1.15, &opt_9_16);
        let path_draft = get_static_frame_path(p, root, 1.15, &opt_draft);
        assert!(path_normal.to_string_lossy().contains("draft_frames"));
        assert!(path_normal.to_string_lossy().contains("static_sample_"));
        assert_ne!(
            path_normal, path_flipped,
            "Flip true va false phai cho ra 2 path cache khac nhau"
        );
        assert_ne!(
            path_normal, path_9_16,
            "16:9 va 9:16 phai cho ra 2 path cache khac nhau"
        );
        assert_ne!(
            path_normal, path_draft,
            "draft_mode phai cho ra 2 path cache khac nhau"
        );
    }

    #[test]
    fn test_enhance_color_and_details() {
        let mut img: ImageBuffer<Rgb<u8>, Vec<u8>> =
            ImageBuffer::from_pixel(64, 64, Rgb([180, 50, 50]));
        enhance_color_and_details(&mut img, true, true, "aggressive");
        let p = img.get_pixel(32, 32);
        // Mau do duoc tang saturation + contrast se ruc ro hon (> 180)
        assert!(p[0] >= 180, "Red channel phai tang ruc ro");
    }
}
