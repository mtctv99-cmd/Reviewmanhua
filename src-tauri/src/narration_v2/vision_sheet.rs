//! Ghép nhiều frame thành 1 ảnh lưới (contact sheet) cho Vision đọc 1 call.

use anyhow::Result;
use image::imageops::FilterType;
use std::path::{Path, PathBuf};

/// Ghép các ảnh thành lưới `cols` cột, viền đen, nền trắng.
/// Trả về đường dẫn file JPG trong thư mục temp.
pub fn build_sheet(paths: &[PathBuf], cols: usize, cell_w: u32, tag: &str) -> Result<PathBuf> {
    anyhow::ensure!(!paths.is_empty(), "sheet cần ít nhất 1 ảnh");
    let dir = std::env::temp_dir().join("mk_vision_sheet");
    std::fs::create_dir_all(&dir)?;
    let out = dir.join(format!("sheet_{tag}.jpg"));
    if out.exists() {
        // Tránh dùng lại sheet cũ của run trước (tag trùng khi resume).
        let _ = std::fs::remove_file(&out);
    }
    let rows = paths.len().div_ceil(cols);
    let mut cells = Vec::with_capacity(paths.len());
    for p in paths {
        let img = image::open(p)?;
        let ratio = img.height() as f32 / img.width().max(1) as f32;
        let h = (cell_w as f32 * ratio).round() as u32;
        cells.push(image::imageops::resize(&img, cell_w, h, FilterType::Lanczos3));
    }
    let cell_h = cells.iter().map(|c| c.height()).max().unwrap_or(1);
    let border = 6u32;
    let sheet_w = cols as u32 * cell_w + (cols as u32 + 1) * border;
    let sheet_h = rows as u32 * cell_h + (rows as u32 + 1) * border;
    let mut canvas =
        image::RgbaImage::from_pixel(sheet_w, sheet_h, image::Rgba([255, 255, 255, 255]));
    for (k, cell) in cells.iter().enumerate() {
        let col = k % cols;
        let row = k / cols;
        let x = (border as usize + col * (cell_w as usize + border as usize)) as i64;
        let y = (border as usize + row * (cell_h as usize + border as usize)) as i64;
        image::imageops::overlay(&mut canvas, cell, x, y);
    }
    image::DynamicImage::ImageRgba8(canvas)
        .to_rgb8()
        .save_with_format(&out, image::ImageFormat::Jpeg)?;
    anyhow::ensure!(Path::new(&out).exists(), "không ghi được sheet");
    Ok(out)
}
