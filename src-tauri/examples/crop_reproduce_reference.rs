use mk_studio_lib::image_workflow::{DownloadCropFile, ImageWorkflowService};
use serde_json::Value;
use std::{collections::HashSet, env, fs, path::Path};

fn main() {
    let args: Vec<String> = env::args().collect();
    let input = Path::new(&args[1]);
    let reference: Value = serde_json::from_slice(&fs::read(&args[2]).expect("read reference"))
        .expect("parse reference");
    let mut paths: Vec<_> = fs::read_dir(input)
        .expect("read input dir")
        .flatten()
        .map(|entry| entry.path())
        .filter(|path| {
            path.extension()
                .is_some_and(|ext| ext.eq_ignore_ascii_case("jpg"))
        })
        .collect();
    paths.sort();
    let files: Vec<DownloadCropFile> = paths
        .iter()
        .enumerate()
        .map(|(index, path)| {
            let (width, height) =
                mk_studio_lib::image_workflow::probe_image_dimensions_robust(path).unwrap();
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
    let total_height: u32 = files.iter().map(|file| file.height).sum();
    let frames = reference["matched"].as_array().unwrap();
    let wanted: HashSet<(u32, u32)> = frames
        .iter()
        .map(|frame| {
            (
                frame["start"].as_u64().unwrap() as u32,
                frame["end"].as_u64().unwrap() as u32,
            )
        })
        .collect();
    let mut boundaries = vec![0.0, total_height as f64];
    for frame in frames {
        boundaries.push(frame["start"].as_f64().unwrap());
        boundaries.push(frame["end"].as_f64().unwrap());
    }
    boundaries.sort_by(|a, b| a.partial_cmp(b).unwrap());
    boundaries.dedup();
    let cuts = boundaries[1..boundaries.len() - 1].to_vec();
    let excluded: Vec<usize> = boundaries
        .windows(2)
        .enumerate()
        .filter_map(|(index, pair)| {
            let range = (pair[0] as u32, pair[1] as u32);
            (!wanted.contains(&range)).then_some(index)
        })
        .collect();
    let output = Path::new(&args[3]);
    let frames =
        ImageWorkflowService::execute_crop_slices("ffmpeg", &files, &cuts, &excluded, output)
            .expect("execute crop/save");
    println!(
        "reference={} generated={} cuts={} excluded_sections={} output={}",
        wanted.len(),
        frames.len(),
        cuts.len(),
        excluded.len(),
        output.display()
    );
}
