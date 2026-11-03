use mk_studio_lib::image_workflow::{DownloadCropFile, ImageWorkflowService};
use serde_json::{json, Value};
use std::{env, fs};

fn main() {
    let args: Vec<String> = env::args().collect();
    let session: Value = serde_json::from_slice(&fs::read(&args[1]).unwrap()).unwrap();
    let all: Vec<DownloadCropFile> =
        serde_json::from_value(session["downloaded_files"].clone()).unwrap();
    let start: usize = args[2].parse().unwrap();
    let count: usize = args[3].parse().unwrap();
    let files = all[start..start + count].to_vec();
    let height: u32 = files.iter().map(|f| f.height).sum();
    let row_means: Vec<Vec<f32>> = files
        .iter()
        .map(|f| {
            ImageWorkflowService::compute_row_means_gray(std::path::Path::new(&f.path))
                .unwrap_or_default()
        })
        .collect();
    let rows: Vec<f32> = row_means.into_iter().flatten().collect();
    let (raw_cuts, raw_ranges) = ImageWorkflowService::find_whitespace_cut_ys(&rows, rows.len());
    let cuts: Vec<f64> = raw_cuts.into_iter().map(|n| n as f64).collect();
    let mut top = 0u32;
    let pages: Vec<Value> = files.iter().map(|f| {
        let page = json!({"index":f.index,"name":f.name,"path":f.path,"width":f.width,"height":f.height,"top":top,"bottom":top+f.height});
        top += f.height;
        page
    }).collect();
    let out = json!({"sample_start_index":start,"sample_count":count,"stitched_width":files.iter().map(|f|f.width).max().unwrap_or(0),"stitched_height":height,"pages":pages,"cuts":cuts,"excluded_ranges":raw_ranges.iter().map(|(s,e)|json!({"start":s,"end":e})).collect::<Vec<Value>>()});
    fs::write(&args[4], serde_json::to_vec_pretty(&out).unwrap()).unwrap();
    println!(
        "pages={} stitched_height={} cuts={} excluded={} output={}",
        files.len(),
        height,
        out["cuts"].as_array().unwrap().len(),
        out["excluded_ranges"].as_array().unwrap().len(),
        args[4]
    );
}
