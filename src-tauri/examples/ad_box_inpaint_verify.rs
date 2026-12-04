use anyhow::{Context, Result};
use mk_studio_lib::watermark_service::WatermarkService;
use serde::Deserialize;
use std::{env, fs, path::PathBuf};

#[derive(Deserialize)]
struct Scan {
    images: Vec<ImageResult>,
}

#[derive(Deserialize)]
struct ImageResult {
    file: String,
    boxes: Vec<BoxResult>,
}

#[derive(Deserialize)]
struct BoxResult {
    masks: Vec<[u32; 4]>,
    box_2d: [u32; 4],
}

#[tokio::main]
async fn main() -> Result<()> {
    let mut args = env::args().skip(1);
    let sample_dir = PathBuf::from(args.next().context("usage: cargo run --example ad_box_inpaint_verify -- <sample-dir> <scan.json> <copy-dir>")?);
    let scan_path = PathBuf::from(args.next().context("missing scan JSON")?);
    let output_dir = PathBuf::from(args.next().context("missing output copy directory")?);
    fs::create_dir_all(&output_dir)?;
    let scan: Scan = serde_json::from_slice(&fs::read(&scan_path)?)?;
    let selected = ["11732.jpg", "11735.jpg", "11748.jpg"];
    let mut work = Vec::new();
    for name in selected {
        let result = scan.images.iter().find(|image| image.file == name)
            .with_context(|| format!("{name} not found in scan"))?;
        let src = sample_dir.join(name);
        let dst = output_dir.join(name);
        fs::copy(&src, &dst).with_context(|| format!("copy {}", src.display()))?;
        let mut masks: Vec<[u32; 4]> = result.boxes.iter()
            .flat_map(|item| if item.masks.is_empty() { vec![item.box_2d] } else { item.masks.clone() })
            .collect();
        masks.sort_unstable();
        masks.dedup();
        work.push((dst, masks));
    }
    let count = WatermarkService::apply_ad_boxes(&work, None).await
        .context("production sidecar inpaint failed")?;
    println!("inpainted {count} masks on copies in {}", output_dir.display());
    Ok(())
}
