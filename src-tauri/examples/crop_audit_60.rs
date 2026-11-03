use mk_studio_lib::image_workflow::{DownloadCropFile, ImageWorkflowService};
use rayon::prelude::*;
use serde_json::{json, Value};
use std::{env, fs, path::Path};

fn main() {
    let args: Vec<String> = env::args().collect();
    let dir = Path::new(&args[1]);
    let mut paths: Vec<_> = fs::read_dir(dir)
        .expect("read input dir")
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x.eq_ignore_ascii_case("jpg")))
        .collect();
    paths.sort();
    if args.len() > 5 {
        let start: u32 = args[4].parse().expect("start filename number");
        let end: u32 = args[5].parse().expect("end filename number");
        paths.retain(|path| {
            path.file_stem()
                .and_then(|stem| stem.to_str())
                .and_then(|stem| stem.parse::<u32>().ok())
                .is_some_and(|number| (start..=end).contains(&number))
        });
    }
    let files: Vec<DownloadCropFile> = paths
        .iter()
        .enumerate()
        .map(|(index, path)| {
            let (width, height) =
                mk_studio_lib::image_workflow::probe_image_dimensions_robust(path)
                    .expect("probe image");
            DownloadCropFile {
                index,
                name: path.file_name().unwrap().to_string_lossy().into_owned(),
                path: path.to_string_lossy().into_owned(),
                asset_url: String::new(),
                width,
                height,
            }
        })
        .collect();
    let height: u32 = files.iter().map(|f| f.height).sum();
    let row_means: Vec<Vec<f32>> = files
        .par_iter()
        .map(|f| {
            ImageWorkflowService::compute_row_means_gray(Path::new(&f.path)).unwrap_or_default()
        })
        .collect();
    let rows: Vec<f32> = row_means.into_iter().flatten().collect();
    let (cuts, _, _, excluded_ranges) =
        ImageWorkflowService::compute_heuristic_cuts(&files, height);
    if args.len() > 3 {
        let bytes: Vec<u8> = rows.iter().flat_map(|v| v.to_le_bytes()).collect();
        fs::write(&args[3], bytes).expect("write row profile");
    }
    let mut top = 0u32;
    let pages: Vec<Value> = files.iter().map(|f| {
        let page = json!({"index":f.index,"name":f.name,"path":f.path,"width":f.width,"height":f.height,"top":top,"bottom":top+f.height});
        top += f.height;
        page
    }).collect();
    let out = json!({
        "sample_start_index": 0, "sample_count": files.len(),
        "stitched_width": files.iter().map(|f|f.width).max().unwrap_or(0), "stitched_height": height,
        "pages": pages, "cuts": cuts, "excluded_ranges": excluded_ranges
    });
    fs::write(&args[2], serde_json::to_vec_pretty(&out).unwrap()).expect("write output");
    println!("sample={} pages={} stitched={}x{} cuts={} excluded_ranges={} excluded_sections={:?} output={}",
        0, files.len(), out["stitched_width"], height, out["cuts"].as_array().unwrap().len(), out["excluded_ranges"].as_array().unwrap().len(), Vec::<usize>::new(), args[2]);
}
