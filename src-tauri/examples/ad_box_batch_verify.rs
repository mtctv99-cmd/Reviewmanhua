use anyhow::{Context, Result};
use mk_studio_lib::image_workflow::DownloadCropFile;
use mk_studio_lib::watermark_service::WatermarkService;
use serde_json::json;
use std::{env, fs, path::PathBuf};

const SAMPLE_NAMES: [&str; 10] = [
    "11732.jpg",
    "11735.jpg",
    "11748.jpg",
    "11726.jpg",
    "11815.jpg",
    "11967.jpg",
    "12065.jpg",
    "2760.jpg",
    "5474.jpg",
    "0009.jpg",
];

#[tokio::main]
async fn main() -> Result<()> {
    let mut args = env::args().skip(1);
    let input_dir = PathBuf::from(args.next().context("usage: cargo run --example ad_box_batch_verify -- <sample-dir> [output.json] [label]")?);
    let output_path = args.next().map(PathBuf::from);
    let label = args.next().unwrap_or_else(|| "working-tree".to_owned());

    let files: Vec<DownloadCropFile> = SAMPLE_NAMES
        .iter()
        .enumerate()
        .map(|(index, name)| {
            let path = input_dir.join(name);
            let (width, height) = image::image_dimensions(&path)
                .with_context(|| format!("read dimensions for {}", path.display()))?;
            Ok(DownloadCropFile {
                index,
                name: (*name).to_owned(),
                path: path.to_string_lossy().into_owned(),
                asset_url: String::new(),
                width,
                height,
            })
        })
        .collect::<Result<_>>()?;

    // `None` intentionally prevents provider calls: this validates the offline path.
    let detected = WatermarkService::new()
        .detect_ad_boxes(&files, None, None)
        .await
        .context("production offline ad-box scan failed")?;

    let rows: Vec<_> = detected
        .iter()
        .map(|(path, boxes)| {
            json!({
                "file": path.file_name().unwrap_or_default().to_string_lossy(),
                "boxes": boxes.iter().map(|item| json!({
                    "box_2d": item.box_2d,
                    "masks": item.masks,
                    "polygon": item.polygon,
                })).collect::<Vec<_>>(),
            })
        })
        .collect();
    let result = json!({
        "label": label,
        "mode": "offline_no_ai",
        "sample_dir": input_dir,
        "images": rows,
    });
    let pretty = serde_json::to_string_pretty(&result)?;
    if let Some(path) = output_path {
        fs::write(&path, &pretty).with_context(|| format!("write {}", path.display()))?;
        println!("saved {}", path.display());
    }
    println!("{pretty}");
    Ok(())
}
