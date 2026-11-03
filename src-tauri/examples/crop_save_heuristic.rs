use mk_studio_lib::image_workflow::{DownloadCropFile, ImageWorkflowService};
use serde_json::Value;
use std::{env, fs, path::Path};

fn main() {
    let args: Vec<String> = env::args().collect();
    let report: Value = serde_json::from_slice(&fs::read(&args[1]).expect("read report")).unwrap();
    let files: Vec<DownloadCropFile> = report["pages"]
        .as_array()
        .unwrap()
        .iter()
        .map(|page| DownloadCropFile {
            index: page["index"].as_u64().unwrap() as usize,
            name: page["name"].as_str().unwrap().to_string(),
            path: page["path"].as_str().unwrap().to_string(),
            asset_url: String::new(),
            width: page["width"].as_u64().unwrap() as u32,
            height: page["height"].as_u64().unwrap() as u32,
        })
        .collect();
    let cuts: Vec<f64> = report["cuts"]
        .as_array()
        .unwrap()
        .iter()
        .map(|cut| cut.as_f64().unwrap())
        .collect();
    let output = Path::new(&args[2]);
    let frames =
        ImageWorkflowService::execute_crop_slices("ffmpeg", &files, &cuts, &[], output).unwrap();
    println!("saved={} output={}", frames.len(), output.display());
}
