//! Ghép nhiều frame thành 1 ảnh lưới (contact sheet) cho Vision đọc 1 call.

use anyhow::Result;
use image::imageops::FilterType;
use std::path::{Path, PathBuf};

const MAX_SHEET_PIXELS: u64 = 16_000_000;
const MAX_SHEET_EDGE: u32 = 16_384;

/// Ghép các ảnh thành lưới `cols` cột, viền đen, nền trắng.
/// Trả về đường dẫn file JPG trong thư mục temp.
pub fn build_sheet(paths: &[PathBuf], cols: usize, cell_w: u32, tag: &str) -> Result<PathBuf> {
    let out = temporary_sheet_path(tag)?;
    build_grid(paths, cols, cell_w, &out, false)?;
    Ok(out)
}

pub fn build_indexed_sheet(paths: &[PathBuf], tag: &str) -> Result<PathBuf> {
    let out = temporary_sheet_path(tag)?;
    build_indexed_sheet_to(paths, &out)?;
    Ok(out)
}

pub fn build_indexed_sheet_to(paths: &[PathBuf], out: &Path) -> Result<()> {
    anyhow::ensure!(paths.len() <= 12, "Sheet tối đa 12 frame");
    build_grid(paths, 3, if paths.len() <= 6 { 640 } else { 480 }, out, true)
}

fn temporary_sheet_path(tag: &str) -> Result<PathBuf> {
    let dir = std::env::temp_dir().join("mk_vision_sheet");
    std::fs::create_dir_all(&dir)?;
    Ok(dir.join(format!("sheet_{tag}.jpg")))
}

fn build_grid(
    paths: &[PathBuf],
    cols: usize,
    cell_w: u32,
    out: &Path,
    indexed: bool,
) -> Result<()> {
    anyhow::ensure!(!paths.is_empty(), "sheet cần ít nhất 1 ảnh");
    anyhow::ensure!(cols > 0 && cell_w > 0, "Số cột và chiều rộng ô phải lớn hơn 0");
    let rows = if indexed {
        paths.len().div_ceil(cols).max(2)
    } else {
        paths.len().div_ceil(cols)
    };
    let border = 6u32;
    let header = if indexed { 80 } else { 0 };
    anyhow::ensure!(
        cols <= MAX_SHEET_EDGE as usize && rows <= MAX_SHEET_EDGE as usize && cell_w <= MAX_SHEET_EDGE,
        "Kích thước lưới vượt giới hạn sheet"
    );
    let sheet_w = cols as u32 * cell_w + (cols as u32 + 1) * border;
    anyhow::ensure!(sheet_w <= MAX_SHEET_EDGE, "Chiều rộng sheet vượt giới hạn");
    let max_sheet_h = (MAX_SHEET_PIXELS / u64::from(sheet_w)).min(u64::from(MAX_SHEET_EDGE)) as u32;
    let reserved_h = rows as u32 * header + (rows as u32 + 1) * border;
    anyhow::ensure!(max_sheet_h >= reserved_h + rows as u32, "Lưới có quá nhiều hàng");
    let max_cell_h = (max_sheet_h - reserved_h) / rows as u32;
    let mut cells = Vec::with_capacity(paths.len());
    for p in paths {
        let img = image::open(p)?;
        // Giữ tỉ lệ ảnh, giới hạn trước khi resize để strip dài không làm tràn RAM/JPEG.
        cells.push(img.resize(cell_w, max_cell_h, FilterType::Lanczos3).to_rgba8());
    }
    let cell_h = cells.iter().map(|c| c.height()).max().unwrap_or(1);
    let row_height = cell_h + header;
    let sheet_h = rows as u32 * row_height + (rows as u32 + 1) * border;
    let mut canvas = image::RgbaImage::from_pixel(
        sheet_w,
        sheet_h,
        image::Rgba(if indexed { [25, 30, 39, 255] } else { [255; 4] }),
    );
    for (k, cell) in cells.iter().enumerate() {
        let col = k % cols;
        let row = k / cols;
        let x = (border as usize + col * (cell_w as usize + border as usize)) as u32;
        let y = (border as usize + row * (row_height as usize + border as usize)) as u32;
        if indexed {
            image::imageops::replace(
                &mut canvas,
                &image::RgbaImage::from_pixel(
                    cell_w,
                    row_height,
                    image::Rgba([245, 247, 250, 255]),
                ),
                i64::from(x),
                i64::from(y),
            );
            draw_index(&mut canvas, x + 24, y + 12, k);
        }
        image::imageops::overlay(&mut canvas, cell, i64::from(x), i64::from(y + header));
    }
    // Nén vừa phải trong giới hạn canvas — chữ phải đủ nét để model tự đọc.
    // Payload quá giới hạn thì 413 reset đã xử lý ở opencode.rs.
    image::DynamicImage::ImageRgba8(canvas)
        .to_rgb8()
        .save_with_format(out, image::ImageFormat::Jpeg)?;
    Ok(())
}

fn draw_index(canvas: &mut image::RgbaImage, x: u32, y: u32, slot: usize) {
    const DIGITS: [[u8; 7]; 10] = [
        [14, 17, 19, 21, 25, 17, 14],
        [4, 12, 4, 4, 4, 4, 14],
        [14, 17, 1, 2, 4, 8, 31],
        [30, 1, 1, 14, 1, 1, 30],
        [2, 6, 10, 18, 31, 2, 2],
        [31, 16, 16, 30, 1, 1, 30],
        [14, 16, 16, 30, 17, 17, 14],
        [31, 1, 2, 4, 8, 8, 8],
        [14, 17, 17, 14, 17, 17, 14],
        [14, 17, 17, 15, 1, 1, 14],
    ];
    const SCALE: u32 = 8;
    for (offset, digit) in (slot + 1).to_string().bytes().enumerate() {
        let x = x + offset as u32 * 6 * SCALE;
        for (row, bits) in DIGITS[usize::from(digit - b'0')].iter().enumerate() {
            for col in 0..5 {
                if bits & (1 << (4 - col)) == 0 {
                    continue;
                }
                for dy in 0..SCALE {
                    for dx in 0..SCALE {
                        canvas.put_pixel(
                            x + col * SCALE + dx,
                            y + row as u32 * SCALE + dy,
                            image::Rgba([15, 23, 42, 255]),
                        );
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn indexed_sheet_bounds_tall_strips_before_resizing() {
        let tag = uuid::Uuid::new_v4().to_string();
        let source = std::env::temp_dir().join(format!("mk_sheet_test_{tag}.png"));
        image::RgbImage::from_pixel(100, 6000, image::Rgb([220, 220, 220])).save(&source).unwrap();
        let sheet = build_indexed_sheet(&[source.clone()], &tag).unwrap();
        let (w, h) = image::image_dimensions(&sheet).unwrap();
        assert!(w <= MAX_SHEET_EDGE && h <= MAX_SHEET_EDGE);
        assert!(u64::from(w) * u64::from(h) <= MAX_SHEET_PIXELS);
        std::fs::remove_file(source).unwrap();
        std::fs::remove_file(sheet).unwrap();
    }

    #[test]
    fn invalid_grid_dimensions_fail_before_opening_images() {
        let missing = PathBuf::from("missing-sheet-test-image.png");
        assert!(build_sheet(&[missing.clone()], 0, 640, "zero-cols").is_err());
        assert!(build_sheet(&[missing.clone()], 3, 0, "zero-width").is_err());
        assert!(build_sheet(&[missing], usize::MAX, u32::MAX, "overflow").is_err());
    }

    #[test]
    fn indexed_sheet_places_frames_in_cell_order_with_printed_labels() {
        let dir = std::env::temp_dir().join(format!("mk_sheet_order_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir(&dir).unwrap();
        let colors = [
            image::Rgb([220, 40, 40]),
            image::Rgb([40, 180, 60]),
            image::Rgb([40, 80, 220]),
            image::Rgb([230, 200, 30]),
        ];
        let paths: Vec<PathBuf> = colors.iter().enumerate().map(|(i, color)| {
            let path = dir.join(format!("f{i}.png"));
            image::RgbImage::from_pixel(20, 20, *color).save(&path).unwrap();
            path
        }).collect();
        let out = dir.join("sheet.jpg");
        build_indexed_sheet_to(&paths, &out).unwrap();
        let sheet = image::open(&out).unwrap().to_rgb8();
        const CELL_W: u32 = 640;
        const HEADER: u32 = 80;
        const BORDER: u32 = 6;
        let (w, h) = sheet.dimensions();
        // 4 frame: 3 cột, 2 hàng (rows = max(ceil(4/3), 2)).
        assert_eq!(w, 3 * CELL_W + 4 * BORDER);
        assert_eq!(h, 2 * (CELL_W + HEADER) + 3 * BORDER);
        for (slot, color) in colors.iter().enumerate() {
            let col = (slot % 3) as u32;
            let row = (slot / 3) as u32;
            let x = BORDER + col * (CELL_W + BORDER) + CELL_W / 2;
            let y = BORDER + row * (CELL_W + HEADER + BORDER) + HEADER + CELL_W / 2;
            let pixel = sheet.get_pixel(x, y);
            for channel in 0..3 {
                assert!(
                    (pixel[channel] as i32 - color[channel] as i32).abs() <= 40,
                    "ô {slot} sai ảnh tại ({x},{y}): {pixel:?} != {color:?}"
                );
            }
        }
        // Header ô 1 phải có nét số in (màu tối trên nền sáng).
        let dark_pixels = (BORDER + 10..BORDER + HEADER - 4)
            .flat_map(|y| (BORDER + 20..BORDER + 120).map(move |x| (x, y)))
            .filter(|&(x, y)| {
                let p = sheet.get_pixel(x, y);
                u16::from(p[0]) + u16::from(p[1]) + u16::from(p[2]) < 300
            })
            .count();
        assert!(dark_pixels > 100, "không thấy số ô in trên lưới");
        let _ = std::fs::remove_dir_all(dir);
    }
}
