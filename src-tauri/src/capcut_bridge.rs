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
}

fn default_duration() -> f32 {
    3.0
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

    let draft_id = Uuid::new_v4().to_string().to_uppercase();
    let timeline_id = Uuid::new_v4().to_string().to_uppercase();

    let now_sec = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64;
    let now_us = now_sec * 1_000_000;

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

    for sc in &req.scenes {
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

        materials_canvases.push(json!({
            "album_image": "",
            "blur": 0.0,
            "color": "",
            "id": v_canvas_id,
            "image": "",
            "image_id": "",
            "image_name": "",
            "source_platform": 0,
            "team_id": "",
            "type": "canvas_color"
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
                "flip": {"horizontal": false, "vertical": false},
                "rotation": 0.0,
                "scale": {"x": 1.0, "y": 1.0},
                "transform": {"x": 0.0, "y": 0.0}
            },
            "uniform_scale": {"on": true, "value": 1.0},
            "extra_material_refs": [v_speed_id, v_canvas_id],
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

        // Subtitle text
        let clean_text = sc.narration_text.trim();
        if !clean_text.is_empty() {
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
        "tracks": [
            {
                "id": Uuid::new_v4().to_string().to_uppercase(),
                "type": "video",
                "attribute": 0,
                "flag": 0,
                "segments": video_segments
            },
            {
                "id": Uuid::new_v4().to_string().to_uppercase(),
                "type": "audio",
                "attribute": 0,
                "flag": 0,
                "segments": audio_segments
            },
            {
                "id": Uuid::new_v4().to_string().to_uppercase(),
                "type": "text",
                "attribute": 0,
                "flag": 0,
                "segments": text_segments
            }
        ],
        "platform": {
            "os": "windows",
            "os_version": "10.0.26200",
            "app_id": 359289,
            "app_version": "9.4.0",
            "app_source": "cc"
        }
    });

    // 1. draft_content.json
    let content_json_str = serde_json::to_string_pretty(&draft_content)
        .map_err(|e| format!("Lỗi serialize draft_content: {}", e))?;
    fs::write(draft_dir.join("draft_content.json"), &content_json_str)
        .map_err(|e| format!("Lỗi ghi draft_content.json: {}", e))?;

    // 2. Timelines/<timeline_id>/draft_content.json
    let sub_t_dir = timelines_dir.join(&timeline_id);
    fs::create_dir_all(&sub_t_dir)
        .map_err(|e| format!("Lỗi tạo thư mục timeline con: {}", e))?;
    fs::write(sub_t_dir.join("draft_content.json"), &content_json_str)
        .map_err(|e| format!("Lỗi ghi timeline draft_content.json: {}", e))?;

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
        "draft_json_file": draft_dir.join("draft_content.json").to_string_lossy().replace('\\', "/"),
        "tm_duration": total_duration_us,
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_draft_removed": 0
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

    let new_entry = json!({
        "cloud_draft_cover": false,
        "cloud_draft_sync": false,
        "draft_cloud_last_action_download": false,
        "draft_cover": draft_dir.join("draft_cover.jpg").to_string_lossy().replace('/', "\\"),
        "draft_fold_path": draft_dir.to_string_lossy().replace('/', "\\"),
        "draft_id": draft_id,
        "draft_is_ai_shorts": false,
        "draft_is_cloud_temp_draft": false,
        "draft_is_infinite_canvas_draft": false,
        "draft_is_invisible": false,
        "draft_is_pippit_draft": false,
        "draft_is_web_article_video": false,
        "draft_json_file": draft_dir.join("draft_content.json").to_string_lossy().replace('/', "\\"),
        "draft_name": clean_name,
        "draft_new_version": "",
        "draft_root_path": draft_root.to_string_lossy().to_string(),
        "draft_timeline_materials_size": 0,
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
        "tm_draft_create": now_us,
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
