use crate::process_util;
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use uuid::Uuid;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CapCutSceneInput {
    pub image_path: String,
    #[serde(default)]
    pub audio_path: Option<String>,
    #[serde(default)]
    pub narration_text: String,
    #[serde(default = "default_duration")]
    pub duration_sec: f32,
    #[serde(default)]
    pub zoom_center: Option<[f32; 2]>,
    #[serde(default)]
    pub base_zoom: Option<f32>,
}

fn default_duration() -> f32 {
    3.0
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CapCutLogoConfig {
    pub enabled: bool,
    pub file_path: String,
    #[serde(default = "default_logo_position")]
    pub position: String,
    #[serde(default = "default_logo_width_pct")]
    pub max_width_pct: f32,
}

fn default_logo_position() -> String {
    "tr".to_string()
}

fn default_logo_width_pct() -> f32 {
    10.0
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CapCutExportRequest {
    pub project_name: String,
    pub scenes: Vec<CapCutSceneInput>,
    #[serde(default = "default_width")]
    pub width: u32,
    #[serde(default = "default_height")]
    pub height: u32,
    #[serde(default = "default_fps")]
    pub fps: f32,
    #[serde(default)]
    pub include_subtitles: bool,
    #[serde(default = "default_true")]
    pub enable_zoom: bool,
    #[serde(default = "default_true")]
    pub enable_blur: bool,
    #[serde(default = "default_zoom_delta")]
    pub zoom_delta_max: f32,
    #[serde(default = "default_zoom_speed")]
    pub zoom_speed: f32,
    #[serde(default)]
    pub flip_horizontal: bool,
    #[serde(default)]
    pub logo: Option<CapCutLogoConfig>,
}

fn default_true() -> bool {
    true
}

fn default_zoom_delta() -> f32 {
    0.15
}

fn default_zoom_speed() -> f32 {
    1.0
}

fn default_width() -> u32 {
    1920
}

fn default_height() -> u32 {
    1080
}

fn default_fps() -> f32 {
    30.0
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CapCutExportResult {
    pub draft_id: String,
    pub draft_name: String,
    pub draft_folder: String,
    pub total_scenes: usize,
    pub total_duration_sec: f32,
    pub capcut_installed: bool,
    pub capcut_exe_path: Option<String>,
}

/// Tìm thư mục lưu draft của CapCut trên Windows
pub fn find_capcut_draft_root() -> Result<PathBuf, String> {
    #[cfg(target_os = "windows")]
    {
        if let Ok(local_appdata) = std::env::var("LOCALAPPDATA") {
            let draft_dir = PathBuf::from(local_appdata)
                .join("CapCut")
                .join("User Data")
                .join("Projects")
                .join("com.lveditor.draft");
            if draft_dir.exists() {
                return Ok(draft_dir);
            }
        }
    }

    if let Some(data_local) = dirs::data_local_dir() {
        let draft_dir = data_local
            .join("CapCut")
            .join("User Data")
            .join("Projects")
            .join("com.lveditor.draft");
        if draft_dir.exists() {
            return Ok(draft_dir);
        }
    }

    Err("Không tìm thấy thư mục lưu trữ dự án CapCut (Projects/com.lveditor.draft)".to_string())
}

/// Tìm file thực thi CapCut.exe
pub fn find_capcut_exe() -> Option<PathBuf> {
    let mut candidate_paths: Vec<PathBuf> = Vec::new();

    #[cfg(target_os = "windows")]
    {
        if let Ok(local_appdata) = std::env::var("LOCALAPPDATA") {
            let apps_dir = PathBuf::from(&local_appdata).join("CapCut").join("Apps");
            candidate_paths.push(apps_dir.join("CapCut.exe"));

            // Quét các thư mục con phiên bản (ví dụ Apps/9.4.0.4015/CapCut.exe)
            if let Ok(entries) = fs::read_dir(&apps_dir) {
                for entry in entries.flatten() {
                    let sub = entry.path();
                    if sub.is_dir() {
                        let sub_exe = sub.join("CapCut.exe");
                        if sub_exe.exists() {
                            candidate_paths.push(sub_exe);
                        }
                    }
                }
            }
        }

        if let Ok(prog_files) = std::env::var("ProgramFiles") {
            candidate_paths.push(PathBuf::from(prog_files).join("CapCut").join("CapCut.exe"));
        }
        if let Ok(prog_files_x86) = std::env::var("ProgramFiles(x86)") {
            candidate_paths.push(PathBuf::from(prog_files_x86).join("CapCut").join("CapCut.exe"));
        }
    }

    for p in candidate_paths {
        if p.is_file() {
            return Some(p);
        }
    }

    None
}

/// Khởi chạy ứng dụng CapCut
pub fn launch_capcut() -> Result<(), String> {
    let exe = find_capcut_exe().ok_or_else(|| "Không tìm thấy CapCut.exe trên hệ thống".to_string())?;

    #[cfg(target_os = "windows")]
    {
        // Kiểm tra xem CapCut có đang chạy sẵn không
        let check = process_util::std_cmd("tasklist")
            .args(["/FI", "IMAGENAME eq CapCut.exe"])
            .output();

        if let Ok(output) = check {
            let stdout = String::from_utf8_lossy(&output.stdout);
            if stdout.contains("CapCut.exe") {
                log::info!("CapCut đang mở sẵn từ trước, khởi động lại để CapCut nạp danh sách dự án mới...");
                let _ = process_util::std_cmd("taskkill")
                    .args(["/F", "/IM", "CapCut.exe"])
                    .output();
                std::thread::sleep(std::time::Duration::from_millis(800));
            }
        }
    }

    log::info!("launch_capcut: khởi động {:?}", exe);
    std::process::Command::new(&exe)
        .spawn()
        .map_err(|e| format!("Không thể khởi chạy CapCut: {}", e))?;

    Ok(())
}

/// Làm sạch tên thư mục dự án
fn sanitize_project_name(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .map(|c| match c {
            '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|' => '_',
            _ => c,
        })
        .collect();

    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        format!("MK_Studio_{}", SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs())
    } else {
        trimmed.to_string()
    }
}

/// Xuất toàn bộ scenes thành một dự án CapCut hoàn chỉnh
pub fn export_draft(req: &CapCutExportRequest) -> Result<CapCutExportResult, String> {
    if req.scenes.is_empty() {
        return Err("Dự án không có phân cảnh nào để xuất CapCut".to_string());
    }

    let draft_root = find_capcut_draft_root()?;
    let clean_name = sanitize_project_name(&req.project_name);
    let draft_dir = draft_root.join(&clean_name);
    let timelines_dir = draft_dir.join("Timelines");

    fs::create_dir_all(&timelines_dir)
        .map_err(|e| format!("Không thể tạo thư mục draft CapCut {:?}: {}", draft_dir, e))?;

    // Nếu project đã tồn tại từ trước (kịch bản chạy tiếp / thêm frame),
    // giữ nguyên draft_id và timeline_id để CapCut cập nhật mượt mà, không sinh timeline rác.
    let (draft_id, timeline_id, original_create_us) = {
        let meta_p = draft_dir.join("draft_meta_info.json");
        let proj_p = timelines_dir.join("project.json");

        let existing_draft_meta = if meta_p.exists() {
            fs::read_to_string(&meta_p)
                .ok()
                .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
        } else {
            None
        };

        let existing_draft_id = existing_draft_meta
            .as_ref()
            .and_then(|v| v.get("draft_id").and_then(|id| id.as_str().map(|s| s.to_string())));

        let existing_create_us = existing_draft_meta
            .as_ref()
            .and_then(|v| v.get("tm_draft_create").and_then(|t| t.as_i64()));

        let existing_timeline_id = if proj_p.exists() {
            fs::read_to_string(&proj_p)
                .ok()
                .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
                .and_then(|v| v.get("main_timeline_id").and_then(|id| id.as_str().map(|s| s.to_string())))
        } else {
            None
        };

        (
            existing_draft_id.unwrap_or_else(|| Uuid::new_v4().to_string().to_uppercase()),
            existing_timeline_id.unwrap_or_else(|| Uuid::new_v4().to_string().to_uppercase()),
            existing_create_us,
        )
    };

    let now_sec = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64;
    let now_us = now_sec * 1_000_000;
    let create_time_us = original_create_us.unwrap_or(now_us);

    // Sao chép ảnh bìa draft_cover.jpg từ ảnh đầu tiên tồn tại
    for sc in &req.scenes {
        let img_p = Path::new(&sc.image_path);
        if img_p.is_file() {
            let _ = fs::copy(img_p, draft_dir.join("draft_cover.jpg"));
            break;
        }
    }

    let mut materials_videos = Vec::new();
    let mut materials_audios = Vec::new();
    let mut materials_texts = Vec::new();
    let mut materials_speeds = Vec::new();
    let mut materials_canvases = Vec::new();

    let mut video_segments = Vec::new();
    let mut audio_segments = Vec::new();
    let mut text_segments = Vec::new();

    let mut current_offset_us: i64 = 0;

    for (idx, sc) in req.scenes.iter().enumerate() {
        let dur_sec = if sc.duration_sec > 0.05 { sc.duration_sec } else { 3.0 };
        let dur_us = (dur_sec * 1_000_000.0).round() as i64;

        let v_mat_id = Uuid::new_v4().to_string().to_uppercase();
        let v_speed_id = Uuid::new_v4().to_string().to_uppercase();
        let v_canvas_id = Uuid::new_v4().to_string().to_uppercase();

        materials_speeds.push(json!({
            "curve_speed": null,
            "id": v_speed_id,
            "mode": 0,
            "speed": 1.0,
            "type": "speed"
        }));

        let canvas_type = if req.enable_blur { "canvas_blur" } else { "canvas_color" };
        let blur_val = if req.enable_blur { 14.0 } else { 0.0 };

        materials_canvases.push(json!({
            "album_image": "",
            "blur": blur_val,
            "color": "",
            "id": v_canvas_id,
            "image": "",
            "image_id": "",
            "image_name": "",
            "source_platform": 0,
            "team_id": "",
            "type": canvas_type
        }));

        let norm_img_path = sc.image_path.replace('\\', "/");
        let file_name = Path::new(&sc.image_path)
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("frame.jpg");

        materials_videos.push(json!({
            "id": v_mat_id,
            "type": "photo",
            "path": norm_img_path,
            "duration": 10_800_000_000i64,
            "width": req.width,
            "height": req.height,
            "material_name": file_name,
            "crop": {
                "lower_left_x": 0.0, "lower_left_y": 1.0,
                "lower_right_x": 1.0, "lower_right_y": 1.0,
                "upper_left_x": 0.0, "upper_left_y": 0.0,
                "upper_right_x": 1.0, "upper_right_y": 0.0
            },
            "crop_ratio": "free",
            "crop_scale": 1.0,
            "extra_type_option": 0,
            "source": 0,
            "source_platform": 0,
            "check_flag": 62978047
        }));

        let mut common_keyframes = Vec::new();
        if req.enable_zoom {
            let base_z = sc.base_zoom.unwrap_or(1.0).max(1.0);
            let z_delta = if req.zoom_delta_max > 0.001 { req.zoom_delta_max } else { 0.15 };
            let z_spd = if req.zoom_speed > 0.001 { req.zoom_speed } else { 1.0 };
            let delta = (z_delta * z_spd).clamp(0.02, 0.5);

            let (s_start, s_end) = if idx % 2 == 0 {
                (base_z, base_z + delta)
            } else {
                (base_z + delta, base_z)
            };

            for prop_type in ["KFTypeScaleX", "KFTypeScaleY"] {
                let kf_id = Uuid::new_v4().to_string().to_uppercase();
                common_keyframes.push(json!({
                    "id": kf_id,
                    "keyframe_list": [
                        {
                            "curveType": "Line",
                            "graph_id": "",
                            "id": Uuid::new_v4().to_string().to_uppercase(),
                            "left_control": {"x": 0.0, "y": 0.0},
                            "right_control": {"x": 0.0, "y": 0.0},
                            "time_offset": 0,
                            "values": [s_start]
                        },
                        {
                            "curveType": "Line",
                            "graph_id": "",
                            "id": Uuid::new_v4().to_string().to_uppercase(),
                            "left_control": {"x": 0.0, "y": 0.0},
                            "right_control": {"x": 0.0, "y": 0.0},
                            "time_offset": dur_us,
                            "values": [s_end]
                        }
                    ],
                    "property_type": prop_type
                }));
            }
        }

        let v_seg_id = Uuid::new_v4().to_string().to_uppercase();
        video_segments.push(json!({
            "id": v_seg_id,
            "material_id": v_mat_id,
            "source_timerange": {"start": 0, "duration": dur_us},
            "target_timerange": {"start": current_offset_us, "duration": dur_us},
            "render_timerange": {"start": 0, "duration": 0},
            "speed": 1.0,
            "volume": 1.0,
            "clip": {
                "alpha": 1.0,
                "flip": {"horizontal": req.flip_horizontal, "vertical": false},
                "rotation": 0.0,
                "scale": {"x": 1.0, "y": 1.0},
                "transform": {"x": 0.0, "y": 0.0}
            },
            "uniform_scale": {"on": true, "value": 1.0},
            "extra_material_refs": [v_speed_id, v_canvas_id],
            "common_keyframes": common_keyframes,
            "visible": true
        }));

        // Audio TTS
        if let Some(ref audio_p) = sc.audio_path {
            if !audio_p.trim().is_empty() && Path::new(audio_p).is_file() {
                let a_mat_id = Uuid::new_v4().to_string().to_uppercase();
                let a_speed_id = Uuid::new_v4().to_string().to_uppercase();
                let norm_aud_path = audio_p.replace('\\', "/");
                let aud_name = Path::new(audio_p)
                    .file_name()
                    .and_then(|n| n.to_str())
                    .unwrap_or("tts.mp3");

                materials_speeds.push(json!({
                    "curve_speed": null,
                    "id": a_speed_id,
                    "mode": 0,
                    "speed": 1.0,
                    "type": "speed"
                }));

                materials_audios.push(json!({
                    "app_id": 0,
                    "category_id": "",
                    "category_name": "",
                    "check_flag": 1,
                    "duration": dur_us,
                    "effect_id": "",
                    "formula_id": "",
                    "id": a_mat_id,
                    "intensifies_path": "",
                    "local_material_id": "",
                    "music_id": "",
                    "name": aud_name,
                    "path": norm_aud_path,
                    "query": "",
                    "request_id": "",
                    "resource_id": "",
                    "source_platform": 0,
                    "team_id": "",
                    "text_id": "",
                    "type": "extract_music"
                }));

                let a_seg_id = Uuid::new_v4().to_string().to_uppercase();
                audio_segments.push(json!({
                    "id": a_seg_id,
                    "material_id": a_mat_id,
                    "source_timerange": {"start": 0, "duration": dur_us},
                    "target_timerange": {"start": current_offset_us, "duration": dur_us},
                    "speed": 1.0,
                    "volume": 1.0,
                    "extra_material_refs": [a_speed_id],
                    "visible": true
                }));
            }
        }

        // Subtitle text (bỏ qua khi include_subtitles = false)
        let clean_text = sc.narration_text.trim();
        if req.include_subtitles && !clean_text.is_empty() {
            let t_mat_id = Uuid::new_v4().to_string().to_uppercase();
            let char_count = clean_text.chars().count();

            let content_payload = json!({
                "text": clean_text,
                "styles": [{
                    "fill": {"content": {"render_type": "solid", "solid": {"color": [1.0, 1.0, 1.0]}}},
                    "strokes": [{
                        "content": {"render_type": "solid", "solid": {"color": [0.0, 0.0, 0.0]}},
                        "width": 0.25,
                        "mode": 0
                    }],
                    "size": 8.0,
                    "range": [0, char_count]
                }]
            });

            materials_texts.push(json!({
                "id": t_mat_id,
                "type": "text",
                "content": content_payload.to_string(),
                "text_color": "#FFFFFF",
                "border_color": "#000000",
                "border_width": 0.25,
                "alignment": 1,
                "line_feed": 1
            }));

            let t_seg_id = Uuid::new_v4().to_string().to_uppercase();
            text_segments.push(json!({
                "id": t_seg_id,
                "material_id": t_mat_id,
                "target_timerange": {"start": current_offset_us, "duration": dur_us},
                "clip": {
                    "alpha": 1.0,
                    "flip": {"horizontal": false, "vertical": false},
                    "rotation": 0.0,
                    "scale": {"x": 1.0, "y": 1.0},
                    "transform": {"x": 0.0, "y": -0.78}
                },
                "uniform_scale": {"on": true, "value": 1.0},
                "extra_material_refs": [],
                "visible": true
            }));
        }

        current_offset_us += dur_us;
    }

    let total_duration_us = current_offset_us;
    let ratio_str = if req.width == 1080 && req.height == 1920 {
        "9:16"
    } else {
        "16:9"
    };

    let mut tracks_list = vec![
        json!({
            "id": Uuid::new_v4().to_string().to_uppercase(),
            "type": "video",
            "attribute": 0,
            "flag": 0,
            "segments": video_segments
        }),
        json!({
            "id": Uuid::new_v4().to_string().to_uppercase(),
            "type": "audio",
            "attribute": 0,
            "flag": 0,
            "segments": audio_segments
        })
    ];

    // Logo Overlay Track (đặt trên video)
    if let Some(ref logo) = req.logo {
        if logo.enabled && Path::new(&logo.file_path).is_file() {
            let logo_mat_id = Uuid::new_v4().to_string().to_uppercase();
            let logo_speed_id = Uuid::new_v4().to_string().to_uppercase();
            let logo_canvas_id = Uuid::new_v4().to_string().to_uppercase();
            let norm_logo_path = logo.file_path.replace('\\', "/");
            let logo_name = Path::new(&logo.file_path)
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("logo.png");

            materials_speeds.push(json!({
                "curve_speed": null,
                "id": logo_speed_id,
                "mode": 0,
                "speed": 1.0,
                "type": "speed"
            }));

            materials_canvases.push(json!({
                "album_image": "",
                "blur": 0.0,
                "color": "",
                "id": logo_canvas_id,
                "image": "",
                "image_id": "",
                "image_name": "",
                "source_platform": 0,
                "team_id": "",
                "type": "canvas_color"
            }));

            materials_videos.push(json!({
                "id": logo_mat_id,
                "type": "photo",
                "path": norm_logo_path,
                "duration": 10_800_000_000i64,
                "width": 800,
                "height": 800,
                "material_name": logo_name,
                "crop": {
                    "lower_left_x": 0.0, "lower_left_y": 1.0,
                    "lower_right_x": 1.0, "lower_right_y": 1.0,
                    "upper_left_x": 0.0, "upper_left_y": 0.0,
                    "upper_right_x": 1.0, "upper_right_y": 0.0
                },
                "crop_ratio": "free",
                "crop_scale": 1.0,
                "extra_type_option": 0,
                "source": 0,
                "source_platform": 0,
                "check_flag": 62978047
            }));

            // Giảm 25% kích thước logo (x 0.75) và làm mờ nhẹ (alpha 0.75)
            let scale_val = (logo.max_width_pct / 100.0 * (req.width as f32 / req.height as f32) * 0.75).clamp(0.04, 0.35);
            let (pos_x, pos_y) = match logo.position.as_str() {
                "tl" => (-0.86, 0.82),
                "bl" => (-0.86, -0.82),
                "br" => (0.86, -0.82),
                _ => (0.86, 0.82), // "tr" default
            };

            let logo_seg_id = Uuid::new_v4().to_string().to_uppercase();
            let logo_segment = json!({
                "id": logo_seg_id,
                "material_id": logo_mat_id,
                "source_timerange": {"start": 0, "duration": total_duration_us},
                "target_timerange": {"start": 0, "duration": total_duration_us},
                "render_timerange": {"start": 0, "duration": 0},
                "speed": 1.0,
                "volume": 1.0,
                "clip": {
                    "alpha": 0.75,
                    "flip": {"horizontal": false, "vertical": false},
                    "rotation": 0.0,
                    "scale": {"x": scale_val, "y": scale_val},
                    "transform": {"x": pos_x, "y": pos_y}
                },
                "uniform_scale": {"on": true, "value": scale_val},
                "extra_material_refs": [logo_speed_id, logo_canvas_id],
                "visible": true
            });

            tracks_list.push(json!({
                "id": Uuid::new_v4().to_string().to_uppercase(),
                "type": "video",
                "attribute": 0,
                "flag": 0,
                "segments": [logo_segment]
            }));
        }
    }

    if req.include_subtitles && !text_segments.is_empty() {
        tracks_list.push(json!({
            "id": Uuid::new_v4().to_string().to_uppercase(),
            "type": "text",
            "attribute": 0,
            "flag": 0,
            "segments": text_segments
        }));
    }

    let draft_content = json!({
        "id": timeline_id,
        "version": 360000,
        "new_version": "183.0.0",
        "name": clean_name,
        "duration": total_duration_us,
        "create_time": now_sec,
        "update_time": now_sec,
        "fps": req.fps,
        "color_space": 0,
        "canvas_config": {
            "ratio": ratio_str,
            "width": req.width,
            "height": req.height,
            "background": null
        },
        "materials": {
            "videos": materials_videos,
            "audios": materials_audios,
            "texts": materials_texts,
            "speeds": materials_speeds,
            "canvases": materials_canvases,
            "material_animations": [],
            "placeholder_infos": [],
            "sound_channel_mappings": [],
            "material_colors": [],
            "vocal_separations": []
        },
        "tracks": tracks_list,
        "platform": {
            "os": "windows",
            "os_version": "10.0.26200",
            "app_id": 359289,
            "app_version": "9.3.0",
            "app_source": "cc",
            "device_id": "d07494a5a4d26c12262699e71485f902",
            "hard_disk_id": "",
            "mac_address": "80c5ec2e803195d474c3ee3076812e3a"
        },
        "last_modified_platform": {
            "os": "windows",
            "os_version": "10.0.26200",
            "app_id": 359289,
            "app_version": "9.3.0",
            "app_source": "cc",
            "device_id": "d07494a5a4d26c12262699e71485f902",
            "hard_disk_id": "",
            "mac_address": "80c5ec2e803195d474c3ee3076812e3a"
        },
        "mutable_config": null,
        "keyframes": [],
        "relationships": []
    });

    // 1. draft_content.json
    let content_json_str = serde_json::to_string_pretty(&draft_content)
        .map_err(|e| format!("Lỗi serialize draft_content: {}", e))?;
    fs::write(draft_dir.join("draft_content.json"), &content_json_str)
        .map_err(|e| format!("Lỗi ghi draft_content.json: {}", e))?;

    // Dọn các folder timeline cũ nếu có (chỉ giữ timeline_id hiện tại)
    if let Ok(entries) = fs::read_dir(&timelines_dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() && p.file_name().and_then(|n| n.to_str()) != Some(&timeline_id) {
                let _ = fs::remove_dir_all(&p);
            }
        }
    }

    // 2. Timelines/<timeline_id>/draft_content.json
    let sub_t_dir = timelines_dir.join(&timeline_id);
    fs::create_dir_all(&sub_t_dir)
        .map_err(|e| format!("Lỗi tạo thư mục timeline con: {}", e))?;
    fs::write(sub_t_dir.join("draft_content.json"), &content_json_str)
        .map_err(|e| format!("Lỗi ghi timeline draft_content.json: {}", e))?;

    // 2.1 timeline_layout.json
    let layout_json = json!({
        "dockItems": [{
            "dockIndex": 0,
            "ratio": 1,
            "timelineIds": [timeline_id.clone()],
            "timelineNames": ["Timeline 01"]
        }],
        "layoutOrientation": 1
    });
    let _ = fs::write(draft_dir.join("timeline_layout.json"), serde_json::to_string_pretty(&layout_json).unwrap_or_default());

    // 2.2 draft_agency_config.json
    let agency_json = json!({
        "is_auto_agency_enabled": false,
        "is_auto_agency_popup": false,
        "is_single_agency_mode": false,
        "marterials": null,
        "use_converter": false,
        "video_resolution": 720
    });
    let _ = fs::write(draft_dir.join("draft_agency_config.json"), serde_json::to_string_pretty(&agency_json).unwrap_or_default());

    // 3. Timelines/project.json
    let project_json = json!({
        "config": {"color_space": -1, "render_index_track_mode_on": false, "use_float_render": false},
        "create_time": now_us,
        "id": Uuid::new_v4().to_string().to_uppercase(),
        "main_timeline_id": timeline_id,
        "timelines": [{"create_time": now_us, "id": timeline_id, "is_marked_delete": false, "name": "Timeline 01", "update_time": now_us}],
        "update_time": now_us,
        "version": 0
    });
    fs::write(timelines_dir.join("project.json"), serde_json::to_string_pretty(&project_json).unwrap_or_default())
        .map_err(|e| format!("Lỗi ghi Timelines/project.json: {}", e))?;

    // 4. draft_settings
    let settings_ini = format!(
        "[General]\ndraft_create_time={}\ndraft_last_edit_time={}\nreal_edit_seconds=0\nreal_edit_keys=0\ncloud_last_modify_platform=windows\n",
        now_sec, now_sec
    );
    fs::write(draft_dir.join("draft_settings"), settings_ini)
        .map_err(|e| format!("Lỗi ghi draft_settings: {}", e))?;

    // 5. draft_meta_info.json
    let draft_meta = json!({
        "draft_id": draft_id,
        "draft_name": clean_name,
        "draft_fold_path": draft_dir.to_string_lossy().replace('\\', "/"),
        "draft_cover": "draft_cover.jpg",
        "draft_root_path": draft_root.to_string_lossy().replace('\\', "/"),
        "tm_duration": total_duration_us,
        "tm_draft_create": create_time_us,
        "tm_draft_modified": now_us,
        "tm_draft_removed": 0,
        "draft_timeline_materials_size_": 18321859
    });
    fs::write(draft_dir.join("draft_meta_info.json"), serde_json::to_string_pretty(&draft_meta).unwrap_or_default())
        .map_err(|e| format!("Lỗi ghi draft_meta_info.json: {}", e))?;

    // 6. Cập nhật root_meta_info.json
    let root_meta_path = draft_root.join("root_meta_info.json");
    let mut root_data: serde_json::Value = if root_meta_path.exists() {
        fs::read_to_string(&root_meta_path)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_else(|| json!({"all_draft_store": []}))
    } else {
        json!({"all_draft_store": []})
    };

    let mut all_stores = root_data
        .get("all_draft_store")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();

    // Loại bỏ draft cũ cùng tên
    all_stores.retain(|item| {
        item.get("draft_name")
            .and_then(|n| n.as_str())
            .map(|n| n != clean_name)
            .unwrap_or(true)
    });

    let norm_draft_dir = draft_dir.to_string_lossy().replace('\\', "/");
    let norm_draft_root = draft_root.to_string_lossy().replace('\\', "/");

    let new_entry = json!({
        "cloud_draft_cover": false,
        "cloud_draft_sync": false,
        "draft_cloud_last_action_download": false,
        "draft_cover": format!("{}/draft_cover.jpg", norm_draft_dir),
        "draft_fold_path": norm_draft_dir,
        "draft_id": draft_id,
        "draft_is_ai_shorts": false,
        "draft_is_cloud_temp_draft": false,
        "draft_is_infinite_canvas_draft": false,
        "draft_is_invisible": false,
        "draft_is_pippit_draft": false,
        "draft_is_web_article_video": false,
        "draft_json_file": format!("{}/draft_content.json", norm_draft_dir),
        "draft_name": clean_name,
        "draft_new_version": "",
        "draft_root_path": norm_draft_root,
        "draft_timeline_materials_size": 18321859,
        "draft_type": "",
        "draft_web_article_video_enter_from": "",
        "pippit_avatar_url": "",
        "pippit_extra_info": "",
        "pippit_id": "",
        "pippit_user_name": "",
        "streaming_edit_draft_ready": true,
        "tm_draft_cloud_completed": "",
        "tm_draft_cloud_entry_id": -1,
        "tm_draft_cloud_modified": 0,
        "tm_draft_cloud_parent_entry_id": -1,
        "tm_draft_cloud_space_id": -1,
        "tm_draft_cloud_user_id": -1,
        "tm_draft_create": create_time_us,
        "tm_draft_modified": now_us,
        "tm_draft_removed": 0,
        "tm_duration": total_duration_us
    });

    all_stores.insert(0, new_entry);
    root_data["all_draft_store"] = serde_json::Value::Array(all_stores);

    let _ = fs::write(&root_meta_path, serde_json::to_string_pretty(&root_data).unwrap_or_default());

    let capcut_exe = find_capcut_exe();
    let capcut_installed = capcut_exe.is_some();
    let capcut_exe_path = capcut_exe.map(|p| p.to_string_lossy().to_string());

    Ok(CapCutExportResult {
        draft_id,
        draft_name: clean_name,
        draft_folder: draft_dir.to_string_lossy().to_string(),
        total_scenes: req.scenes.len(),
        total_duration_sec: total_duration_us as f32 / 1_000_000.0,
        capcut_installed,
        capcut_exe_path,
    })
}
