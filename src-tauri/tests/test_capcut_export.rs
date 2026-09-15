use mk_studio_lib::capcut_bridge::{export_draft, CapCutExportRequest, CapCutSceneInput};
use std::path::Path;

#[test]
fn test_capcut_export_with_studio_settings() {
    let proj_path = "G:/My Drive/1.Manhua/5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!/project/full Nghịch Đồ Này Mới Không Phải Là Thánh Tử! 1-200.mk";
    if !Path::new(proj_path).exists() {
        println!("Project not found, skipping");
        return;
    }

    let proj_str = std::fs::read_to_string(proj_path).unwrap();
    let proj: serde_json::Value = serde_json::from_str(&proj_str).unwrap();
    let raw_scenes = proj["chapters"][0]["scenes"].as_array().unwrap();

    let scenes: Vec<CapCutSceneInput> = raw_scenes
        .iter()
        .take(30)
        .map(|s| CapCutSceneInput {
            image_path: s["image_path"].as_str().unwrap().to_string(),
            audio_path: s["audio_path"].as_str().map(|s| s.to_string()),
            narration_text: s["narration_text"].as_str().unwrap_or("").to_string(),
            duration_sec: s["duration_sec"].as_f64().unwrap_or(3.0) as f32,
            zoom_center: s["zoom_center"].as_array().map(|a| [a[0].as_f64().unwrap_or(0.5) as f32, a[1].as_f64().unwrap_or(0.5) as f32]),
            base_zoom: s["base_zoom"].as_f64().map(|z| z as f32),
        })
        .collect();

    // Lấy đúng RenderProfile settings: zoom_delta_max=0.7, zoom_speed=1.0, blur=true, no sub
    let req = CapCutExportRequest {
        project_name: "Test_CapCut_30_Frames".to_string(),
        scenes,
        width: 1920,
        height: 1080,
        fps: 30.0,
        include_subtitles: false,
        enable_zoom: true,
        enable_blur: true,
        zoom_delta_max: 0.7,
        zoom_speed: 1.0,
        flip_horizontal: false,
        logo: Some(mk_studio_lib::capcut_bridge::CapCutLogoConfig {
            enabled: true,
            file_path: "G:/My Drive/YTB/ISEKAI.png".to_string(),
            position: "tr".to_string(),
            max_width_pct: 10.0,
        }),
    };

    let res = export_draft(&req).expect("Xuất CapCut draft thất bại");
    println!("Draft ID: {}", res.draft_id);
    println!("Total scenes: {}", res.total_scenes);
    println!("Total duration: {}s", res.total_duration_sec);
}
