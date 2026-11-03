use mk_studio_lib::image_workflow::{DownloadCropFile, ImageWorkflowService};
use serde_json::Value;
use std::{collections::HashSet, env, fs, path::Path};

fn main() -> anyhow::Result<()> {
    let args: Vec<String> = env::args().collect();
    let plan: Value = serde_json::from_slice(&fs::read(&args[1])?)?;
    let output = Path::new(&args[2]);
    fs::create_dir_all(output)?;
    let pages = plan["pages"].as_array().unwrap();
    let ranges = plan["ranges"].as_array().unwrap();
    for (batch, chunk) in ranges.chunks(40).enumerate() {
        let start = chunk.first().unwrap()["start"].as_u64().unwrap();
        let end = chunk.last().unwrap()["end"].as_u64().unwrap();
        let selected: Vec<_> = pages
            .iter()
            .filter(|p| {
                let top = p["top"].as_u64().unwrap();
                top < end && top + p["height"].as_u64().unwrap() > start
            })
            .collect();
        let offset = selected[0]["top"].as_u64().unwrap();
        let files: Vec<DownloadCropFile> = selected
            .iter()
            .map(|p| DownloadCropFile {
                index: p["index"].as_u64().unwrap() as usize,
                name: p["name"].as_str().unwrap().into(),
                path: p["path"].as_str().unwrap().into(),
                asset_url: String::new(),
                width: p["width"].as_u64().unwrap() as u32,
                height: p["height"].as_u64().unwrap() as u32,
            })
            .collect();
        let height: u64 = files.iter().map(|f| f.height as u64).sum();
        let wanted: HashSet<(u64, u64)> = chunk
            .iter()
            .map(|r| {
                (
                    r["start"].as_u64().unwrap() - offset,
                    r["end"].as_u64().unwrap() - offset,
                )
            })
            .collect();
        let mut bounds = vec![0, height];
        for &(a, b) in &wanted {
            bounds.extend([a, b]);
        }
        bounds.sort_unstable();
        bounds.dedup();
        let excluded: Vec<usize> = bounds
            .windows(2)
            .enumerate()
            .filter_map(|(i, p)| (!wanted.contains(&(p[0], p[1]))).then_some(i))
            .collect();
        let cuts: Vec<f64> = bounds[1..bounds.len() - 1]
            .iter()
            .map(|&y| y as f64)
            .collect();
        let stage = output.join(format!(".batch_{batch:04}"));
        let frames =
            ImageWorkflowService::execute_crop_slices("ffmpeg", &files, &cuts, &excluded, &stage)?;
        anyhow::ensure!(
            frames.len() == chunk.len(),
            "Batch {}: expected {}, got {}",
            batch,
            chunk.len(),
            frames.len()
        );
        for (frame, range) in frames.iter().zip(chunk) {
            let target = output.join(range["name"].as_str().unwrap());
            anyhow::ensure!(!target.exists(), "Output already exists: {:?}", target);
            fs::rename(&frame.path, target)?;
        }
        fs::remove_dir(&stage)?;
        println!(
            "RESTORE_BATCH {} saved={} total={}",
            batch + 1,
            (batch * 40 + chunk.len()),
            ranges.len()
        );
    }
    Ok(())
}
