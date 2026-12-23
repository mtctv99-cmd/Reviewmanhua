use anyhow::{ensure, Context, Result};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    path::{Path, PathBuf},
};

pub const SKILL: &str = include_str!("comic_narration_skill.md");

#[derive(Deserialize, Serialize)]
struct FrameEntry {
    id: String,
    number: usize,
    image: String,
    available: bool,
}

#[derive(Deserialize, Serialize)]
struct FrameMap {
    frames: Vec<FrameEntry>,
}

#[derive(Serialize)]
struct GridCell<'a> {
    cell: usize,
    #[serde(flatten)]
    frame: &'a FrameEntry,
}

#[derive(Serialize)]
struct Batch<'a> {
    grid: &'a str,
    frames: Vec<GridCell<'a>>,
}

/// Copies a complete chapter in project order to a private narration run directory.
/// Frame numbers are one-based project ordinals, regardless of the source basename.
pub fn prepare(root: &Path, frames: &[(usize, PathBuf)]) -> Result<()> {
    ensure!(!frames.is_empty(), "Chương chưa có frame");
    ensure!(
        frames[0].0 > 0 && frames.windows(2).all(|pair| pair[0].0 < pair[1].0),
        "Mã frame phải tăng dần và bắt đầu từ 1 trở lên"
    );
    fs::create_dir_all(root)?;
    fs::create_dir(root.join("frames"))?;
    let mut entries = Vec::with_capacity(frames.len());
    for (number, source) in frames {
        let id = format!("F{number}");
        let extension = source
            .extension()
            .and_then(|value| value.to_str())
            .filter(|value| valid_extension(value))
            .filter(|value| image::ImageFormat::from_extension(value).is_some());
        let extension = match extension {
            Some(extension) => extension,
            None => {
                entries.push(FrameEntry {
                    image: format!("frames/{id}.unavailable"),
                    id,
                    number: *number,
                    available: false,
                });
                continue;
            }
        };
        let image = format!("frames/{id}.{}", extension.to_ascii_lowercase());
        let available = match fs::copy(source, root.join(&image)) {
            Ok(_) => true,
            Err(error)
                if matches!(
                    error.kind(),
                    std::io::ErrorKind::NotFound | std::io::ErrorKind::PermissionDenied
                ) =>
            {
                false
            }
            Err(error) => {
                return Err(error).with_context(|| format!("Không thể chuẩn bị ảnh {id}"))
            }
        };
        entries.push(FrameEntry {
            id,
            number: *number,
            image,
            available,
        });
    }
    fs::write(root.join("SKILL.md"), SKILL)?;
    fs::write(
        root.join("frames.json"),
        serde_json::to_vec_pretty(&FrameMap { frames: entries })?,
    )?;
    Ok(())
}

/// Prepares the single JPEG and cell map for the current contiguous request.
/// Keep each grid filename distinct so a later request cannot replace an older attachment.
pub fn prepare_batch(root: &Path, numbers: &[usize]) -> Result<PathBuf> {
    ensure!(
        (1..=12).contains(&numbers.len()),
        "Lưới cần từ 1 đến 12 frame"
    );
    ensure!(
        numbers[0] > 0
            && numbers
                .windows(2)
                .all(|pair| pair[0].checked_add(1) == Some(pair[1])),
        "Các frame trong một lưới phải liên tiếp"
    );
    let map: FrameMap = serde_json::from_slice(&fs::read(root.join("frames.json"))?)?;
    let mut cells = Vec::with_capacity(numbers.len());
    let mut images = Vec::with_capacity(numbers.len());
    for (slot, number) in numbers.iter().enumerate() {
        let index = map
            .frames
            .binary_search_by_key(number, |entry| entry.number)
            .map_err(|_| anyhow::anyhow!("F{number} không có trong frames.json"))?;
        let frame = &map.frames[index];
        let id = format!("F{number}");
        ensure!(
            frame.available,
            "Ảnh {id} đang thiếu hoặc dùng định dạng không hỗ trợ"
        );
        let stem = format!("frames/{id}.");
        ensure!(
            frame.id == id && frame.image.strip_prefix(&stem).is_some_and(valid_extension),
            "Đường dẫn ảnh không hợp lệ cho {id}"
        );
        images.push(root.join(&frame.image));
        cells.push(GridCell {
            cell: slot + 1,
            frame,
        });
    }
    let filename = format!("grid_F{}_F{}.jpg", numbers[0], numbers[numbers.len() - 1]);
    let grid = root.join(&filename);
    super::vision_sheet::build_indexed_sheet_to(&images, &grid)?;
    fs::write(
        root.join("batch.json"),
        serde_json::to_vec_pretty(&Batch {
            grid: &filename,
            frames: cells,
        })?,
    )?;
    Ok(grid)
}

pub(super) fn prepare_review<'a>(
    root: &Path,
    sheets: impl ExactSizeIterator<Item = (&'a Path, &'a [super::types::FrameResult])>,
) -> Result<Vec<PathBuf>> {
    let budget = 2_400_000 / sheets.len().max(1);
    let mut attachments = vec![root.join("SKILL.md")];
    let map: FrameMap = serde_json::from_slice(&fs::read(root.join("frames.json"))?)?;
    let sheets = sheets.map(|(grid, results)| {
        let frames = results.iter().enumerate().map(|(slot, result)| {
            let number = result.frame_index + 1;
            let position = map.frames.binary_search_by_key(&number, |frame| frame.number)
                .ok().with_context(|| format!("F{number} không có trong frames.json"))?;
            let entry = &map.frames[position];
            Ok(serde_json::json!({"cell": slot + 1, "frame": entry.id, "image": entry.image, "text": result.narration_text}))
        }).collect::<Result<Vec<_>>>()?;
        // Keep the request under common provider upload limits; full images remain on disk.
        // ponytail: large runs review from text and open source images on demand.
        let preview = if budget >= 50_000 {
            let path = root.join(format!("review_{}", grid.file_name().context("Thiếu tên lưới")?.to_string_lossy()));
            let image = image::open(grid)?;
            let mut edge = image.width().max(image.height()).min(1800);
            let mut encoded = Vec::new();
            loop {
                let thumbnail = image.thumbnail(edge, edge);
                encoded.clear();
                image::codecs::jpeg::JpegEncoder::new_with_quality(&mut encoded, 74).encode_image(&thumbnail)?;
                if encoded.len() <= budget || edge <= 240 {
                    break;
                }
                edge = edge * 3 / 4;
            }
            fs::write(&path, encoded)?;
            attachments.push(path.clone());
            Some(path)
        } else {
            None
        };
        Ok(serde_json::json!({
            "grid": grid.file_name().and_then(|name| name.to_str()),
            "preview": preview.as_deref().and_then(Path::file_name).and_then(|name| name.to_str()),
            "frames": frames,
        }))
    }).collect::<Result<Vec<_>>>()?;
    fs::write(root.join("review.json"), serde_json::to_vec(&serde_json::json!({"sheets": sheets}))?)?;
    Ok(attachments)
}

fn valid_extension(value: &str) -> bool {
    !value.is_empty() && value.len() <= 8 && value.bytes().all(|byte| byte.is_ascii_alphanumeric())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn maps_original_bytes_and_indexes_twelve_cells_in_order() -> Result<()> {
        let dir = std::env::temp_dir().join(format!("mk-narra-workspace-{}", uuid::Uuid::new_v4()));
        fs::create_dir(&dir)?;
        let source = dir.join("ảnh 010.png");
        image::RgbImage::from_pixel(8, 8, image::Rgb([30, 60, 180])).save(&source)?;
        let root = dir.join("run");
        let numbers: Vec<_> = (10..=21).collect();
        let mut frames: Vec<_> = numbers
            .iter()
            .chain([30].iter())
            .map(|&number| (number, source.clone()))
            .collect();
        frames.push((31, dir.join("missing.png")));
        frames.push((32, PathBuf::new()));
        frames.push((33, dir.join("missing")));
        frames.push((34, dir.join("unsupported.abc")));
        prepare(&root, &frames)?;
        assert_eq!(fs::read(root.join("SKILL.md"))?, SKILL.as_bytes());
        assert_eq!(fs::read(root.join("frames/F30.png"))?, fs::read(&source)?);

        let grid = prepare_batch(&root, &numbers)?;
        let map: serde_json::Value = serde_json::from_slice(&fs::read(root.join("batch.json"))?)?;
        assert_eq!(map["grid"], "grid_F10_F21.jpg");
        for (slot, number) in numbers.iter().enumerate() {
            let frame = &map["frames"][slot];
            assert_eq!(frame["cell"], slot + 1);
            assert_eq!(frame["id"], format!("F{number}"));
        }
        assert_eq!(image::image_dimensions(grid)?, (1464, 2270));
        assert!(prepare_batch(&root, &[21, 30]).is_err());
        assert!(prepare_batch(&root, &[22]).is_err());
        assert!(prepare_batch(&root, &[31]).is_err());
        let chapter: FrameMap = serde_json::from_slice(&fs::read(root.join("frames.json"))?)?;
        for number in 31..=34 {
            let entry = chapter
                .frames
                .iter()
                .find(|entry| entry.number == number)
                .unwrap();
            assert_eq!(entry.id, format!("F{number}"));
            assert!(!entry.available);
            assert!(prepare_batch(&root, &[number]).is_err());
        }
        let last_grid = prepare_batch(&root, &[30])?;
        let first_grid = root.join("grid_F10_F21.jpg");
        assert!(first_grid.is_file());
        let first = [super::super::types::FrameResult { frame_index: 9, narration_text: "Mở cảnh.".into(), ..Default::default() }];
        let last = [super::super::types::FrameResult { frame_index: 29, narration_text: "Đổi cảnh.".into(), ..Default::default() }];
        let attachments = prepare_review(&root, [(first_grid.as_path(), first.as_slice()), (last_grid.as_path(), last.as_slice())].into_iter())?;
        let review: serde_json::Value = serde_json::from_slice(&fs::read(root.join("review.json"))?)?;
        assert_eq!(attachments.len(), 3);
        assert_eq!(review["sheets"][0]["preview"], "review_grid_F10_F21.jpg");
        assert!(attachments.iter().skip(1).all(|path| fs::metadata(path).unwrap().len() <= 1_200_000));
        assert_eq!(review["sheets"][0]["frames"][0]["frame"], "F10");
        assert_eq!(review["sheets"][1]["frames"][0], serde_json::json!({"cell": 1, "frame": "F30", "image": "frames/F30.png", "text": "Đổi cảnh."}));
        fs::remove_dir_all(dir)?;
        Ok(())
    }
}
