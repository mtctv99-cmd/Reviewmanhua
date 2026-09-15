use mk_studio_lib::capcut_bridge::{export_draft, CapCutExportRequest, CapCutLogoConfig, CapCutSceneInput};
use std::path::Path;

#[test]
fn test_capcut_add_more_frames_scenario() {
    let proj_path = "G:/My Drive/1.Manhua/5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!/project/full Nghịch Đồ Này Mới Không Phải Là Thánh Tử! 1-200.mk";
    if !Path::new(proj_path).exists() {
        println!("Project not found, skipping");
        return;
    }

    let proj_str = std::fs::read_to_string(proj_path).unwrap();
    let proj: serde_json::Value = serde_json::from_str(&proj_str).unwrap();
    let raw_scenes = proj["chapters"][0]["scenes"].as_array().unwrap();

    let project_name = "Test_Resume_Scenario".to_string();

    // LẦN 1: Export 20 frames đầu tiên
    let initial_scenes: Vec<CapCutSceneInput> = raw_scenes
        .iter()
        .take(20)
        .map(|s| CapCutSceneInput {
            image_path: s["image_path"].as_str().unwrap().to_string(),
            audio_path: s["audio_path"].as_str().map(|s| s.to_string()),
            narration_text: s["narration_text"].as_str().unwrap_or("").to_string(),
            duration_sec: s["duration_sec"].as_f64().unwrap_or(3.0) as f32,
            zoom_center: s["zoom_center"].as_array().map(|a| [a[0].as_f64().unwrap_or(0.5) as f32, a[1].as_f64().unwrap_or(0.5) as f32]),
            base_zoom: s["base_zoom"].as_f64().map(|z| z as f32),
        })
        .collect();

    let req1 = CapCutExportRequest {
        project_name: project_name.clone(),
        scenes: initial_scenes,
        width: 1920,
        height: 1080,
        fps: 30.0,
        include_subtitles: false,
        enable_zoom: true,
        enable_blur: true,
        zoom_delta_max: 0.7,
        zoom_speed: 1.0,
        flip_horizontal: false,
        logo: Some(CapCutLogoConfig {
            enabled: true,
            file_path: "G:/My Drive/YTB/ISEKAI.png".to_string(),
            position: "tr".to_string(),
            max_width_pct: 10.0,
        }),
    };

    let res1 = export_draft(&req1).expect("Lần 1 export thất bại");
    println!("Lần 1: Exported {} frames, duration {}s", res1.total_scenes, res1.total_duration_sec);
    assert_eq!(res1.total_scenes, 20);

    // LẦN 2: Người dùng add thêm 15 frames nữa -> thành 35 frames
    let expanded_scenes: Vec<CapCutSceneInput> = raw_scenes
        .iter()
        .take(35)
        .map(|s| CapCutSceneInput {
            image_path: s["image_path"].as_str().unwrap().to_string(),
            audio_path: s["audio_path"].as_str().map(|s| s.to_string()),
            narration_text: s["narration_text"].as_str().unwrap_or("").to_string(),
            duration_sec: s["duration_sec"].as_f64().unwrap_or(3.0) as f32,
            zoom_center: s["zoom_center"].as_array().map(|a| [a[0].as_f64().unwrap_or(0.5) as f32, a[1].as_f64().unwrap_or(0.5) as f32]),
            base_zoom: s["base_zoom"].as_f64().map(|z| z as f32),
        })
        .collect();

    let req2 = CapCutExportRequest {
        project_name: project_name.clone(),
        scenes: expanded_scenes,
        width: 1920,
        height: 1080,
        fps: 30.0,
        include_subtitles: false,
        enable_zoom: true,
        enable_blur: true,
        zoom_delta_max: 0.7,
        zoom_speed: 1.0,
        flip_horizontal: false,
        logo: Some(CapCutLogoConfig {
            enabled: true,
            file_path: "G:/My Drive/YTB/ISEKAI.png".to_string(),
            position: "tr".to_string(),
            max_width_pct: 10.0,
        }),
    };

    let res2 = export_draft(&req2).expect("Lần 2 export thất bại");
    println!("Lần 2: Exported {} frames, duration {}s", res2.total_scenes, res2.total_duration_sec);
    assert_eq!(res2.total_scenes, 35);
    assert!(res2.total_duration_sec > res1.total_duration_sec);

    // Đọc draft_content.json trên đĩa để kiểm tra số segment video và logo
    let draft_content_p = Path::new(&res2.draft_folder).join("draft_content.json");
    let content_str = std::fs::read_to_string(&draft_content_p).unwrap();
    let content_json: serde_json::Value = serde_json::from_str(&content_str).unwrap();

    let tracks = content_json["tracks"].as_array().unwrap();
    let video_track = &tracks[0];
    let video_segments = video_track["segments"].as_array().unwrap();
    assert_eq!(video_segments.len(), 35, "Phải có đúng 35 frame video");

    // Logo track phải bao phủ toàn bộ thời lượng mới
    let logo_track = &tracks[2];
    let logo_seg = &logo_track["segments"][0];
    let logo_dur = logo_seg["target_timerange"]["duration"].as_i64().unwrap();
    let total_dur = content_json["duration"].as_i64().unwrap();
    assert_eq!(logo_dur, total_dur, "Logo phải bao phủ toàn bộ 35 frames");
}
