use crate::models::*;
use anyhow::{anyhow, Result};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

const SETTINGS_FILE: &str = "settings.json";

fn sanitize_filename(name: &str) -> String {
    let clean: String = name
        .chars()
        .map(|c| if "<>:\"/\\|?*".contains(c) { '_' } else { c })
        .collect();
    let trimmed = clean.trim();
    if trimmed.is_empty() {
        "Du_An_Moi".to_string()
    } else {
        trimmed.to_string()
    }
}

fn resolve_project_path(title: &str, file_path: &Path) -> PathBuf {
    // HTTP creation normally receives a directory from the folder picker. If that
    // directory disappears before Create, keep treating it as a directory. A
    // missing explicit `.mk` path remains a file destination for callers that
    // intentionally pass a project file path.
    let explicit_project_file = file_path.extension().and_then(|ext| ext.to_str())
        .is_some_and(|ext| ext.eq_ignore_ascii_case("mk"));
    if file_path.is_dir() || (!file_path.exists() && !explicit_project_file) {
        file_path.join(format!("{}.mk", sanitize_filename(title)))
    } else {
        file_path.to_path_buf()
    }
}

fn validate_project_parent(parent: &Path) -> Result<()> {
    let mut probe = parent;
    while !probe.exists() {
        let Some(next) = probe.parent() else { break };
        probe = next;
    }
    if probe.exists() && !probe.is_dir() {
        return Err(anyhow!("Thư mục lưu dự án không hợp lệ; đường dẫn cha là tệp: {}", probe.display()));
    }
    Ok(())
}

// ============================================================
// MIGRATION: dự án định dạng V1 (.mk cũ) → Project V2
// ============================================================
//
// File .mk của app cũ có schema hoàn toàn khác:
//   {
//     "name": "...",
//     "data": [ [image_path, maybeAudio?, narration, dialog?, maybeZoom?], ... ],  // mỗi frame là 1 mảng
//     "settings": { "video": {"resolution": "1920x1080", "fps": 30}, "story": {...}, ... },
//     "pipeline_states": {...}, "project_uid": "...", "created": 1786228033.69
//   }
// Migration này đọc `data` (mỗi row = 1 frame, lấy ảnh + dòng narration đầu tiên không rỗng),
// map `settings.video` → v2 RenderSettings, rồi bọc tất cả scenes vào 1 chapter.

fn parse_resolution(res: &str) -> Option<(u32, u32)> {
    let (w, h) = res.split_once('x')?;
    Some((w.trim().parse().ok()?, h.trim().parse().ok()?))
}

fn aspect_ratio_of(w: u32, h: u32) -> &'static str {
    let r = w as f32 / h.max(1) as f32;
    if (r - (9.0 / 16.0)).abs() < 0.05 {
        "9:16"
    } else if (r - 1.0).abs() < 0.05 {
        "1:1"
    } else {
        "16:9"
    }
}

/// Chuyển một file .mk phiên bản V1 (app cũ) về `Project` V2. Trả None nếu không phải V1.
pub fn migrate_v1_project(content: &str) -> Option<Project> {
    let root: serde_json::Value = serde_json::from_str(content).ok()?;
    let obj = root.as_object()?;
    if obj.contains_key("chapters") {
        return None; // đã là v2
    }
    let name = obj
        .get("name")
        .and_then(|v| v.as_str())
        .unwrap_or("DuAnImport")
        .to_string();

    // RenderSettings từ settings.video
    let mut render_settings = RenderSettings::default();
    if let Some(v) = obj.get("settings").and_then(|s| s.get("video")) {
        if let Some(res) = v.get("resolution").and_then(|x| x.as_str()) {
            if let Some((w, h)) = parse_resolution(res) {
                render_settings.out_w = w;
                render_settings.out_h = h;
                render_settings.aspect_ratio = aspect_ratio_of(w, h).to_string();
            }
        }
        if let Some(fps) = v.get("fps").and_then(|x| x.as_u64()) {
            render_settings.fps = fps as u32;
        }
    }

    // Scenes từ data[]. Mỗi row là mảng: [0]=ảnh, các phần tử sau là text; lấy text đầu tiên không rỗng.
    let mut scenes = Vec::new();
    if let Some(data) = obj.get("data").and_then(|d| d.as_array()) {
        for (i, row) in data.iter().enumerate() {
            let Some(row) = row.as_array() else { continue };
            let Some(image_path) = row.first().and_then(|v| v.as_str()).map(str::to_string) else {
                continue;
            };
            let narration = row
                .iter()
                .skip(1)
                .find_map(|v| v.as_str().map(str::trim).filter(|s| !s.is_empty()).map(str::to_string))
                .unwrap_or_default();
            scenes.push(Scene {
                id: format!("s_v1_{i}"),
                image_path,
                narration_text: narration,
                audio_path: None,
                duration_sec: 3.0,
                zoom_center: [0.5, 0.5],
                base_zoom: 1.0,
                pipeline_state: None,
                processing_error: None,
            });
        }
    }

    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let created = obj
        .get("created")
        .and_then(|v| v.as_f64())
        .map(|f| f as u64)
        .unwrap_or(now);

    let story = obj.get("settings").and_then(|s| s.get("story"));
    let story_id = story
        .and_then(|st| st.get("story_id"))
        .and_then(|v| v.as_str())
        .map(str::to_string);
    let story_arc_name = story
        .and_then(|st| st.get("story_name"))
        .and_then(|v| v.as_str())
        .map(str::to_string);

    Some(Project {
        version: "2.0".to_string(),
        project_id: format!("proj_{now}"),
        opencode_session_id: None,
        title: name.clone(),
        story_id,
        story_arc_name,
        session_window_size: crate::models::default_session_window_size(),
        created_at: created,
        updated_at: now,
        settings: render_settings,
        chapters: vec![Chapter {
            id: "ch_01".to_string(),
            chapter_number: 1,
            title: name,
            scenes,
        }],
    })
}

pub struct SettingsManager {
    settings_dir: PathBuf,
    settings: Mutex<GlobalSettings>,
}

impl SettingsManager {
    fn migrate_to_latest_defaults(settings: &mut GlobalSettings) -> bool {
        let mut modified = false;

        let hub_cloud = crate::models::AiProvider {
            id: "server_hub_cloud".to_string(),
            name: "Server Hub".to_string(),
            base_url: "http://192.168.1.117:18080/v1".to_string(),
            api_key: "sk-sp-unlimited-master-key".to_string(),
            enabled: true,
        };

        // 0. Loại bỏ hoàn toàn các domain đã chết vĩnh viễn (gemini.maika.sbs)
        let initial_count = settings.ai.providers.len();
        settings.ai.providers.retain(|p| {
            !p.base_url.contains("gemini.maika.sbs")

        });
        if settings.ai.providers.len() != initial_count {
            modified = true;
        }

        // 1. Đảm bảo provider mặc định tồn tại; URL có thể là LAN của cùng gateway.
        if !settings.ai.providers.iter().any(|p| p.id == "server_hub_cloud") {
            settings.ai.providers.insert(0, hub_cloud.clone());
            modified = true;
        }
        for provider in &mut settings.ai.providers {
            if provider.id == "server_hub_cloud" && provider.base_url == "https://hub.maika.sbs/v1" {
                provider.base_url = hub_cloud.base_url.clone();
                modified = true;
            }
        }
        let mut seen_provider_ids = std::collections::HashSet::new();
        let count_before_dedup = settings.ai.providers.len();
        settings.ai.providers.retain(|provider| seen_provider_ids.insert(provider.id.clone()));
        if settings.ai.providers.len() != count_before_dedup {
            modified = true;
        }
        if settings.ai.base_url == "https://hub.maika.sbs/v1" {
            settings.ai.base_url = hub_cloud.base_url.clone();
            modified = true;
        }

        // 2. Chuyển base_url chính sang gateway LAN nếu trống hoặc trỏ vào domain chết
        let is_dead_ai = settings.ai.base_url.trim().is_empty() || settings.ai.base_url.contains("gemini.maika.sbs");
        if is_dead_ai {
            settings.ai.base_url = "http://192.168.1.117:18080/v1".to_string();
            settings.ai.api_key = "sk-sp-unlimited-master-key".to_string();
            settings.ai.provider_name = "Server Hub".to_string();
            settings.ai.provider = "openai_compatible".to_string();
            settings.ai.engine_mode = "provider".to_string();
            modified = true;
        }

        // Explicit user models and tier order survive restarts. Serde supplies defaults
        // for missing settings; an empty tier list intentionally uses the primary model.

        // 5. Cập nhật TTS Vbee sang hub.maika.sbs nếu chưa trỏ vào hub.maika.sbs
        let is_dead_tts = settings.vbee_tts.url.trim().is_empty() || settings.vbee_tts.url.contains("tts.maika.sbs") || settings.vbee_tts.url.contains("gemini.maika.sbs");
        if is_dead_tts {
            settings.vbee_tts.url = "https://hub.maika.sbs/v1".to_string();
            settings.vbee_tts.api_key = "sk-sp-unlimited-master-key".to_string();
            modified = true;
        }
        if settings.render_profile.tts.voice_id.is_empty() || settings.render_profile.tts.voice_id == "ngoc_huyen" {
            settings.render_profile.tts.voice_id = "piper:ngochuyennew".to_string();
            modified = true;
        }
        if settings.render_profile.tts.engine.is_empty() || settings.render_profile.tts.engine == "omnivoice" {
            settings.render_profile.tts.engine = "vbee".to_string();
            modified = true;
        }
        if settings.render_profile.output.resolution == "720p" && settings.render_profile.output.fps == 30 {
            settings.render_profile.output.resolution = "1080p".to_string();
            settings.render_profile.output.fps = 24;
            modified = true;
        }

        let ac = &mut settings.render_profile.anti_copyright;
        if ac.color_shift || ac.hue_shift || ac.vignette || ac.micro_crop || ac.flip_horizontal || ac.overlay_border || ac.overlay_video || ac.grain_strength > 0 {
            ac.color_shift = false;
            ac.hue_shift = false;
            ac.vignette = false;
            ac.micro_crop = false;
            ac.flip_horizontal = false;
            ac.overlay_border = false;
            ac.overlay_video = false;
            ac.grain_strength = 0;
            modified = true;
        }

        // Lật ngang ảnh luôn tắt: giữ đúng chiều tranh gốc cho mọi profile đã lưu.
        if settings.render_profile.animation.flip_horizontal {
            settings.render_profile.animation.flip_horizontal = false;
            modified = true;
        }

        modified
    }

    pub fn new(app_dir: &Path) -> Result<Self> {
        let settings_path = app_dir.join(SETTINGS_FILE);
        let mut settings: GlobalSettings = if settings_path.exists() {
            match fs::read_to_string(&settings_path) {
                Ok(content) => match serde_json::from_str::<GlobalSettings>(&content) {
                    // ponytail: thiếu trường mới→serde(default), thêm migration thật sau.
                    Ok(mut parsed) => {
                        Self::migrate_to_latest_defaults(&mut parsed);
                        parsed
                    }
                    Err(e) => {
                        log::warn!("settings.json hỏng, dùng Default: {}", e);
                        GlobalSettings::default()
                    }
                },
                Err(e) => {
                    log::warn!("Không đọc được settings.json, dùng Default: {}", e);
                    GlobalSettings::default()
                }
            }
        } else {
            GlobalSettings::default()
        };

        // Auto-resolve ffmpeg and ffprobe if configured paths are not runnable or default placeholder
        let current_ffmpeg = &settings.system.hardware.ffmpeg_bin;
        if current_ffmpeg == "ffmpeg" || !std::path::Path::new(current_ffmpeg).exists() {
            let detected = crate::ffmpeg_locator::FfmpegLocator::locate_ffmpeg();
            if detected != "ffmpeg" {
                settings.system.hardware.ffmpeg_bin = detected;
            }
        }
        let current_ffprobe = &settings.system.hardware.ffprobe_bin;
        if current_ffprobe == "ffprobe" || !std::path::Path::new(current_ffprobe).exists() {
            let detected = crate::ffmpeg_locator::FfmpegLocator::locate_ffprobe();
            if detected != "ffprobe" {
                settings.system.hardware.ffprobe_bin = detected;
            }
        }

        // Tự động lưu lại settings để các phiên làm việc sau luôn có cấu hình chuẩn mới nhất
        let _ = fs::write(&settings_path, serde_json::to_string_pretty(&settings).unwrap_or_default());

        Ok(Self {
            settings_dir: app_dir.to_path_buf(),
            settings: Mutex::new(settings),
        })
    }

    pub fn get_settings(&self) -> GlobalSettings {
        self.settings.lock().unwrap().clone()
    }

    pub fn update_settings(&self, settings: GlobalSettings) -> Result<()> {
        let mut s = self.settings.lock().unwrap();
        self.save_to_disk(&settings)?;
        *s = settings;
        Ok(())
    }

    pub fn get_render_profile(&self) -> RenderProfile {
        self.settings.lock().unwrap().render_profile.clone()
    }

    pub fn update_render_profile(&self, profile: RenderProfile) -> Result<()> {
        let mut s = self.settings.lock().unwrap();
        s.render_profile = profile;
        self.save_to_disk(&s)?;
        Ok(())
    }

    pub fn add_recent_file(&self, path: &str) -> Result<()> {
        let mut s = self.settings.lock().unwrap();
        s.recent_files.retain(|p| p != path);
        s.recent_files.insert(0, path.to_string());
        s.recent_files.truncate(20);
        self.save_to_disk(&s)?;
        Ok(())
    }

    pub fn get_recent_files(&self) -> Vec<String> {
        self.settings.lock().unwrap().recent_files.clone()
    }

    fn save_to_disk(&self, settings: &GlobalSettings) -> Result<()> {
        let path = self.settings_dir.join(SETTINGS_FILE);
        let json = serde_json::to_string_pretty(settings)?;
        fs::write(&path, json)?;
        Ok(())
    }
}

// ============================================================
// PROJECT MANAGER
// ============================================================

pub struct ProjectManager {
    job_locks: Mutex<std::collections::HashMap<String, std::sync::Arc<tokio::sync::Mutex<()>>>>,
    current_project: Mutex<Option<Project>>,
    current_path: Mutex<Option<PathBuf>>,
    undo_stack: Mutex<VecDeque<Project>>,
    redo_stack: Mutex<VecDeque<Project>>,
    modified: Mutex<bool>,
    settings_manager: std::sync::Arc<SettingsManager>,
}

use std::collections::VecDeque;

const MAX_UNDO_STACK: usize = 50;

impl ProjectManager {
    pub fn new(settings_manager: std::sync::Arc<SettingsManager>) -> Self {
        Self {
            job_locks: Mutex::new(std::collections::HashMap::new()),
            current_project: Mutex::new(None),
            current_path: Mutex::new(None),
            undo_stack: Mutex::new(VecDeque::new()),
            redo_stack: Mutex::new(VecDeque::new()),
            modified: Mutex::new(false),
            settings_manager,
        }
    }

    pub fn new_project(
        &self,
        title: &str,
        story_id: Option<String>,
        story_arc_name: Option<String>,
    ) -> Result<Project> {
        self.new_project_with_path(title, story_id, story_arc_name, None)
    }

    pub fn new_project_with_path(
        &self,
        title: &str,
        story_id: Option<String>,
        story_arc_name: Option<String>,
        file_path: Option<&Path>,
    ) -> Result<Project> {
        let resolved_path = file_path.map(|path| self.project_creation_path(title, path)).transpose()?;
        let project = self.prepare_project(title, story_id, story_arc_name);
        if let Some(path) = &resolved_path {
            Self::publish_project(&project, path)?;
        }
        self.activate_created_project(project, resolved_path)
    }

    pub(crate) fn prepare_project(&self, title: &str, story_id: Option<String>, story_arc_name: Option<String>) -> Project {
        let profile = self.settings_manager.get_render_profile();
        let aspect = profile.aspect.ratio.as_str();
        let render_settings = RenderSettings::from_aspect_ratio(aspect);

        let mut proj = Project::default();
        proj.title = title.to_string();
        proj.story_id = story_id;
        proj.story_arc_name = story_arc_name;
        proj.settings = render_settings;
        proj.chapters = vec![Chapter {
            id: "ch_01".to_string(),
            chapter_number: 1,
            title: "Chapter 1".to_string(),
            scenes: Vec::new(),
        }];

        proj
    }

    pub(crate) fn publish_project(project: &Project, path: &Path) -> Result<()> {
        use std::io::Write;
        if let Some(parent) = path.parent() {
            validate_project_parent(parent)?;
            fs::create_dir_all(parent)?;
        }
        let temporary = path.with_file_name(format!(".{}.tmp", uuid::Uuid::new_v4()));
        let mut file = fs::OpenOptions::new().write(true).create_new(true).open(&temporary)?;
        let result = (|| -> Result<()> {
            serde_json::to_writer_pretty(&mut file, project)?;
            file.flush()?;
            file.sync_all()?;
            drop(file);
            fs::hard_link(&temporary, path).map_err(|error| {
                if error.kind() == std::io::ErrorKind::AlreadyExists {
                    anyhow!("PROJECT_EXISTS: Dự án đã tồn tại tại {}", path.display())
                } else {
                    anyhow!("Không thể tạo dự án tại {}: {}", path.display(), error)
                }
            })?;
            Ok(())
        })();
        let _ = fs::remove_file(temporary);
        result
    }

    pub(crate) fn activate_created_project(&self, proj: Project, resolved_path: Option<PathBuf>) -> Result<Project> {
        if let Some(path) = &resolved_path {
            let _ = self.settings_manager.add_recent_file(path.to_str().unwrap_or_default());
        }

        { let mut current=self.current_project.lock().unwrap(); let mut path=self.current_path.lock().unwrap(); *current=Some(proj.clone()); *path=resolved_path; }
        self.undo_stack.lock().unwrap().clear();
        self.redo_stack.lock().unwrap().clear();
        *self.modified.lock().unwrap() = false;

        Ok(proj)
    }

    pub fn project_creation_path(&self, title: &str, file_path: &Path) -> Result<PathBuf> {
        if file_path.is_file() && !file_path.extension().and_then(|ext| ext.to_str())
            .is_some_and(|ext| ext.eq_ignore_ascii_case("mk")) {
            return Err(anyhow!("Đường dẫn lưu dự án phải là thư mục hoặc tệp .mk: {}", file_path.display()));
        }
        let resolved = resolve_project_path(title, file_path);
        if let Some(parent) = resolved.parent() {
            validate_project_parent(parent)?;
        }
        Ok(resolved)
    }

    pub fn next_available_project_path(&self, title: &str, file_path: &Path) -> (String, PathBuf) {
        let initial = resolve_project_path(title, file_path);
        let parent = initial.parent().unwrap_or_else(|| Path::new("."));
        let extension = initial.extension().and_then(|x| x.to_str()).unwrap_or("mk");
        let stem = initial.file_stem().and_then(|x| x.to_str()).unwrap_or("Du_An_Moi");
        let mut index = 2u32;
        loop {
            let candidate_title = format!("{} ({})", stem, index);
            let candidate = parent.join(format!("{} ({}).{}", stem, index, extension));
            let output = parent.join(format!("{}.mp4", sanitize_filename(&candidate_title)));
            if !candidate.exists() && !output.exists() { return (candidate_title, candidate); }
            index = index.saturating_add(1);
        }
    }

    pub fn set_project_story_arc(
        &self,
        story_id: Option<String>,
        story_arc_name: Option<String>,
    ) -> Result<Project> {
        self.record_snapshot();
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa mở dự án"))?;

        proj.story_id = story_id;
        proj.story_arc_name = story_arc_name;
        proj.updated_at = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();

        Ok(proj.clone())
    }

    pub fn set_project_session_window_size(&self, size: usize) -> Result<Project> {
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard.as_mut().ok_or_else(|| anyhow!("Chưa mở dự án"))?;
        proj.session_window_size = size.clamp(1, 20);
        proj.updated_at = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?.as_secs();
        Ok(proj.clone())
    }

    pub fn load_project(&self, path: &Path) -> Result<Project> {
        let mut content = fs::read_to_string(path).unwrap_or_default();
        if content.trim().is_empty() {
            let bak = path.with_extension("mk.bak");
            if bak.exists() {
                if let Ok(bak_content) = fs::read_to_string(&bak) {
                    if !bak_content.trim().is_empty() {
                        log::warn!("File dự án chính rỗng, tự động nạp từ file dự phòng: {:?}", bak);
                        content = bak_content;
                    }
                }
            }
        }
        if content.trim().is_empty() {
            return Err(anyhow!("File dự án rỗng hoặc không đọc được dữ liệu"));
        }

        let p: Project = match serde_json::from_str(&content) {
            Ok(p) => p,
            Err(_) => migrate_v1_project(&content).ok_or_else(|| {
                anyhow!(
                    "Không mở được dự án: file .mk không đúng định dạng v2 và không chuyển đổi được từ v1."
                )
            })?,
        };


        { let mut current=self.current_project.lock().unwrap(); let mut current_path=self.current_path.lock().unwrap(); *current=Some(p.clone()); *current_path=Some(path.to_path_buf()); }
        self.undo_stack.lock().unwrap().clear();
        self.redo_stack.lock().unwrap().clear();
        *self.modified.lock().unwrap() = false;

        let _ = self.settings_manager.add_recent_file(
            path.to_str().unwrap_or_default(),
        );

        // Kích hoạt Background Pre-render Static Frames cho toàn bộ scenes (bake sẵn màu sắc/lách bản quyền)
        if let Some(project_root) = path.parent() {
            let root = project_root.to_path_buf();
            let profile = self.settings_manager.get_render_profile();
            let img_paths: Vec<PathBuf> = p
                .chapters
                .iter()
                .flat_map(|c| c.scenes.iter().map(|s| PathBuf::from(&s.image_path)))
                .collect();

            tokio::spawn(async move {
                for img_path in img_paths {
                    let full_path = if img_path.is_absolute() && img_path.exists() {
                        Some(img_path)
                    } else if root.join(&img_path).exists() {
                        Some(root.join(&img_path))
                    } else {
                        crate::media_path::MediaPathResolver::resolve(
                            img_path.to_str().unwrap_or_default(),
                            Some(&root),
                            None,
                            &[],
                        )
                    };
                    if let Some(ref p) = full_path {
                        let _ = crate::static_frame::ensure_static_frame_from_profile(
                            p,
                            &root,
                            &profile,
                        );
                    }
                }
            });
        }

        Ok(p)
    }

    pub fn save_project(&self, path_override: Option<&Path>) -> Result<PathBuf> {
        let mut proj_guard = self.current_project.lock().unwrap();
        let proj = proj_guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa có dự án nào mở"))?;

        let save_path = if let Some(p) = path_override {
            p.to_path_buf()
        } else if let Some(p) = self.current_path.lock().unwrap().as_ref() {
            p.clone()
        } else {
            return Err(anyhow!("Chưa chỉ định đường dẫn lưu dự án"));
        };

        proj.updated_at = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();

        let json = serde_json::to_string_pretty(proj)?;
        
        // Ghi an toàn (Atomic Write): ghi vào file .tmp trước
        let tmp_path = save_path.with_extension("mk.tmp");
        fs::write(&tmp_path, &json)?;

        // Nếu file hiện tại có dữ liệu (>0 byte), giữ một bản backup .mk.bak
        if save_path.exists() && fs::metadata(&save_path).map(|m| m.len() > 0).unwrap_or(false) {
            let bak_path = save_path.with_extension("mk.bak");
            let _ = fs::copy(&save_path, &bak_path);
        }

        // Đổi tên file tạm thành file chính (chống mất dữ liệu khi app bị ngắt)
        if fs::rename(&tmp_path, &save_path).is_err() {
            fs::copy(&tmp_path, &save_path)?;
            fs::remove_file(&tmp_path)?;
        }

        *self.current_path.lock().unwrap() = Some(save_path.clone());
        *self.modified.lock().unwrap() = false;

        let _ = self.settings_manager.add_recent_file(
            save_path.to_str().unwrap_or_default(),
        );

        Ok(save_path)
    }

    // Thứ tự khóa toàn cục của ProjectManager — luôn giữ đúng thứ tự này:
    //   current_project -> undo_stack -> redo_stack -> modified.
    // Không bao giờ lấy khóa có ưu tiên cao hơn khi đang giữ khóa ưu tiên thấp hơn.
    // (`current_path` chỉ được lấy khi đang giữ `current_project` hoặc khi không giữ khóa nào,
    // không bao giờ theo chiều ngược lại.)
    fn record_snapshot(&self) {
        // Lấy snapshot rồi THẢ khóa current_project trước khi chạm undo/redo, tránh
        // đảo thứ tự khóa với undo()/redo() (deadlock).
        let proj = self.current_project.lock().unwrap().clone();
        let Some(proj) = proj else { return };
        let mut undo = self.undo_stack.lock().unwrap();
        if undo.len() >= MAX_UNDO_STACK {
            undo.pop_front();
        }
        undo.push_back(proj);
        drop(undo);
        self.redo_stack.lock().unwrap().clear();
        *self.modified.lock().unwrap() = true;
    }

    pub fn undo(&self) -> Option<Project> {
        // Đúng thứ tự khóa toàn cục: current_project -> undo_stack -> redo_stack -> modified.
        let mut current = self.current_project.lock().unwrap();
        let mut undo = self.undo_stack.lock().unwrap();
        let prev = undo.pop_back()?;
        let mut redo = self.redo_stack.lock().unwrap();
        if let Some(curr) = current.as_ref() {
            redo.push_back(curr.clone());
        }
        *current = Some(prev.clone());
        *self.modified.lock().unwrap() = true;
        Some(prev)
    }

    pub fn redo(&self) -> Option<Project> {
        // Đúng thứ tự khóa toàn cục: current_project -> undo_stack -> redo_stack -> modified.
        let mut current = self.current_project.lock().unwrap();
        let mut undo = self.undo_stack.lock().unwrap();
        let mut redo = self.redo_stack.lock().unwrap();
        let next = redo.pop_back()?;
        if let Some(curr) = current.as_ref() {
            undo.push_back(curr.clone());
        }
        *current = Some(next.clone());
        *self.modified.lock().unwrap() = true;
        Some(next)
    }

    pub fn can_undo(&self) -> bool {
        !self.undo_stack.lock().unwrap().is_empty()
    }

    pub fn can_redo(&self) -> bool {
        !self.redo_stack.lock().unwrap().is_empty()
    }

    pub fn add_scene(&self, chapter_idx: usize, scene: Scene) -> Result<Project> {
        self.record_snapshot();
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa mở dự án"))?;

        if chapter_idx < proj.chapters.len() {
            proj.chapters[chapter_idx].scenes.push(scene);
            Ok(proj.clone())
        } else {
            Err(anyhow!("Chapter index không hợp lệ"))
        }
    }

    pub fn add_scenes(&self, chapter_idx: usize, new_scenes: Vec<Scene>) -> Result<Project> {
        if new_scenes.is_empty() {
            return self.get_current_project().ok_or_else(|| anyhow!("Chưa mở dự án"));
        }
        self.record_snapshot();
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa mở dự án"))?;

        if chapter_idx < proj.chapters.len() {
            proj.chapters[chapter_idx].scenes.extend(new_scenes.clone());
            let res = proj.clone();

            if let Some(path) = self.current_path.lock().unwrap().as_ref() {
                if let Some(project_root) = path.parent() {
                    let root = project_root.to_path_buf();
                    let profile = self.settings_manager.get_render_profile();
                    let img_paths: Vec<PathBuf> = new_scenes.iter().map(|s| PathBuf::from(&s.image_path)).collect();

                    tokio::spawn(async move {
                        for img_path in img_paths {
                            let full_path = if img_path.is_absolute() && img_path.exists() {
                                Some(img_path)
                            } else if root.join(&img_path).exists() {
                                Some(root.join(&img_path))
                            } else {
                                crate::media_path::MediaPathResolver::resolve(
                                    img_path.to_str().unwrap_or_default(),
                                    Some(&root),
                                    None,
                                    &[],
                                )
                            };
                            if let Some(ref p) = full_path {
                                let _ = crate::static_frame::ensure_static_frame_from_profile(
                                    p,
                                    &root,
                                    &profile,
                                );
                            }
                        }
                    });
                }
            }

            Ok(res)
        } else {
            Err(anyhow!("Chapter index không hợp lệ"))
        }
    }

    pub fn update_scene(
        &self,
        chapter_idx: usize,
        scene_idx: usize,
        updated: Scene,
    ) -> Result<Project> {
        self.record_snapshot();
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa mở dự án"))?;

        if chapter_idx < proj.chapters.len()
            && scene_idx < proj.chapters[chapter_idx].scenes.len()
        {
            proj.chapters[chapter_idx].scenes[scene_idx] = updated;
            Ok(proj.clone())
        } else {
            Err(anyhow!("Tọa độ scene không hợp lệ"))
        }
    }

    pub fn remove_scene(&self, chapter_idx: usize, scene_idx: usize) -> Result<Project> {
        self.record_snapshot();
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa mở dự án"))?;

        if chapter_idx < proj.chapters.len()
            && scene_idx < proj.chapters[chapter_idx].scenes.len()
        {
            proj.chapters[chapter_idx].scenes.remove(scene_idx);
            Ok(proj.clone())
        } else {
            Err(anyhow!("Tọa độ scene không hợp lệ"))
        }
    }

    pub fn reorder_scenes(&self, chapter_idx: usize, from_idx: usize, to_idx: usize) -> Result<Project> {
        self.reorder_scenes_checked(chapter_idx, from_idx, to_idx, None, None)
    }

    pub(crate) fn reorder_scenes_checked(
        &self, chapter_idx: usize, from_idx: usize, to_idx: usize,
        expected_project_id: Option<&str>, expected_scene_id: Option<&str>,
    ) -> Result<Project> {
        self.edit_scenes(chapter_idx, expected_project_id, |scenes| {
            if from_idx >= scenes.len() || to_idx >= scenes.len() {
                anyhow::bail!("Vị trí frame không hợp lệ");
            }
            if let Some(scene_id) = expected_scene_id {
                anyhow::ensure!(scenes[from_idx].id == scene_id, "Frame đã thay đổi");
            }
            let scene = scenes.remove(from_idx);
            scenes.insert(to_idx, scene);
            Ok(())
        })
    }

    pub(crate) fn edit_scenes(&self, chapter_idx: usize, expected_project_id: Option<&str>, update: impl FnOnce(&mut Vec<Scene>) -> Result<()>) -> Result<Project> {
        let expected = self.get_current_project().ok_or_else(|| anyhow::anyhow!("Chưa mở dự án"))?;
        let _guard = self.try_job_lock(&expected.project_id)?;
        if let Some(project_id) = expected_project_id {
            anyhow::ensure!(expected.project_id == project_id, "Dự án đã thay đổi");
        }
        let path = self.get_current_path().ok_or_else(|| anyhow::anyhow!("Chưa có đường dẫn dự án"))?;
        let mut candidate = expected.clone();
        let chapter = candidate.chapters.get_mut(chapter_idx).ok_or_else(|| anyhow::anyhow!("Chương không hợp lệ"))?;
        update(&mut chapter.scenes)?;
        self.persist_structural_edit(&expected, &path, candidate)
    }

    pub fn clear_all_scenes(&self, chapter_idx: usize) -> Result<Project> {
        self.record_snapshot();
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa mở dự án"))?;

        if chapter_idx < proj.chapters.len() {
            proj.chapters[chapter_idx].scenes.clear();
            Ok(proj.clone())
        } else {
            Err(anyhow!("Chapter index không hợp lệ"))
        }
    }

    pub fn get_current_project(&self) -> Option<Project> {
        self.current_project.lock().unwrap().clone()
    }

    pub fn try_job_lock(&self, project_id: &str) -> Result<tokio::sync::OwnedMutexGuard<()>> {
        let lock=self.job_locks.lock().unwrap().entry(project_id.to_string()).or_insert_with(||std::sync::Arc::new(tokio::sync::Mutex::new(()))).clone();
        lock.try_lock_owned().map_err(|_|anyhow!("Dự án này đang có tác vụ Narra/render. Dừng hoặc chờ tác vụ hiện tại."))
    }

    /// Persist a structural editor change before publishing it in memory.
    /// The caller must validate and stage any external files first.
    pub fn commit_structural_edit(&self, expected: &Project, expected_path: &Path, candidate: Project) -> Result<()> {
        self.persist_structural_edit(expected, expected_path, candidate).map(|_| ())
    }

    fn persist_structural_edit(&self, expected: &Project, expected_path: &Path, mut candidate: Project) -> Result<Project> {
        anyhow::ensure!(candidate.project_id == expected.project_id, "Dự án đã thay đổi danh tính");
        let mut current = self.current_project.lock().unwrap();
        let live = current.as_ref().ok_or_else(|| anyhow!("Chưa mở dự án"))?;
        anyhow::ensure!(live.project_id == expected.project_id, "Dự án đã thay đổi");
        anyhow::ensure!(serde_json::to_vec(live)? == serde_json::to_vec(expected)?, "Dự án đã thay đổi, hãy thử lại");
        let path = self.current_path.lock().unwrap().clone()
            .ok_or_else(|| anyhow!("Hãy lưu dự án trước khi nhập ảnh"))?;
        anyhow::ensure!(path == expected_path, "Đường dẫn dự án đã đổi; hủy chỉnh sửa để tránh ghi nhầm tệp");
        candidate.updated_at = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs();
        let tmp = path.with_extension("mk.tmp");
        fs::write(&tmp, serde_json::to_vec_pretty(&candidate)?)?;
        let backup = path.with_extension("mk.bak");
        if path.exists() && fs::metadata(&path).map(|m| m.len() > 0).unwrap_or(false) {
            // Backup bằng hard link (rẻ, cùng ổ đĩa); fallback copy nếu FS không hỗ trợ.
            let _ = fs::remove_file(&backup);
            if fs::hard_link(&path, &backup).is_err() {
                fs::copy(&path, &backup)?;
            }
        }
        if fs::rename(&tmp, &path).is_err() {
            if let Err(err) = fs::copy(&tmp, &path) {
                if backup.exists() { let _ = fs::copy(&backup, &path); }
                let _ = fs::remove_file(&tmp);
                return Err(err.into());
            }
            fs::remove_file(&tmp)?;
        }
        *current = Some(candidate.clone());
        self.undo_stack.lock().unwrap().push_back(expected.clone());
        self.redo_stack.lock().unwrap().clear();
        *self.modified.lock().unwrap() = false;
        Ok(candidate)
    }

    /// Commit a job batch while holding project identity and path stable.
    /// Never overwrite another project or a scene that was reordered/replaced during a job.
    pub fn commit_job_update<F>(&self, expected: &Project, update: F) -> Result<()>
    where F: FnOnce(&mut Project) -> Result<()> {
        let mut guard = self.current_project.lock().unwrap();
        let current = guard.as_mut().ok_or_else(|| anyhow!("Dự án đã đóng; dừng tác vụ"))?;
        anyhow::ensure!(current.project_id == expected.project_id && current.story_id == expected.story_id, "Dự án đang mở đã thay đổi; dừng tác vụ để tránh ghi nhầm");
        let actual: Vec<_> = current.chapters.iter().flat_map(|c| c.scenes.iter().map(move |s| (&c.id, &s.id, &s.image_path))).collect();
        let original: Vec<_> = expected.chapters.iter().flat_map(|c| c.scenes.iter().map(move |s| (&c.id, &s.id, &s.image_path))).collect();
        anyhow::ensure!(actual == original, "Danh sách frame đã thay đổi; dừng tác vụ để tránh ghi sai scene");
        let mut candidate = current.clone();
        update(&mut candidate)?;
        candidate.updated_at = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs();
        let path = self.current_path.lock().unwrap().clone().ok_or_else(|| anyhow!("Hãy lưu dự án trước khi chạy Narra/render"))?;
        let tmp = path.with_extension("mk.tmp");
        fs::write(&tmp, serde_json::to_vec_pretty(&candidate)?)?;
        if path.exists() { fs::copy(&path, path.with_extension("mk.bak"))?; }
        if fs::rename(&tmp, &path).is_err() { fs::copy(&tmp, &path)?; fs::remove_file(&tmp)?; }
        *current = candidate;
        *self.modified.lock().unwrap() = false;
        Ok(())
    }

    pub fn get_current_path(&self) -> Option<PathBuf> {
        self.current_path.lock().unwrap().clone()
    }

    pub fn is_modified(&self) -> bool {
        *self.modified.lock().unwrap()
    }

    pub fn update_current_project(&self, proj: Project) {
        *self.current_project.lock().unwrap() = Some(proj);
        *self.modified.lock().unwrap() = true;
    }

    pub fn close_project(&self) {
        { let mut current=self.current_project.lock().unwrap(); let mut path=self.current_path.lock().unwrap(); *current=None; *path=None; }
        self.undo_stack.lock().unwrap().clear();
        self.redo_stack.lock().unwrap().clear();
        *self.modified.lock().unwrap() = false;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn job_commit_checks_identity_mapping_and_disk_before_publish() {
        let dir = std::env::temp_dir().join(format!("mk-job-{}",uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let settings=std::sync::Arc::new(SettingsManager { settings_dir: dir.clone(), settings: Mutex::new(GlobalSettings::default()) });
        let manager=ProjectManager::new(settings);
        let mut a=manager.new_project_with_path("A",None,None,Some(&dir.join("a.mk"))).unwrap();
        a.chapters[0].scenes=vec![Scene {id:"s1".into(),image_path:"a.jpg".into(),..Default::default()}];
        a.chapters.push(Chapter {id:"ch2".into(),chapter_number:2,title:"2".into(),scenes:vec![Scene {id:"s2".into(),image_path:"b.jpg".into(),..Default::default()}]});
        manager.update_current_project(a.clone());manager.save_project(None).unwrap();
        manager.commit_job_update(&a,|p|{p.chapters.iter_mut().flat_map(|c|c.scenes.iter_mut()).nth(1).unwrap().narration_text="Đúng chương hai".into();Ok(())}).unwrap();
        let disk:Project=serde_json::from_slice(&fs::read(dir.join("a.mk")).unwrap()).unwrap();
        assert_eq!(disk.chapters[1].scenes[0].narration_text,"Đúng chương hai");
        assert!(disk.chapters[0].scenes[0].narration_text.is_empty());
        let b=manager.new_project("B",None,None).unwrap();
        assert!(manager.commit_job_update(&a,|_|panic!("must not update B")).is_err());
        assert_eq!(manager.get_current_project().unwrap().project_id,b.project_id);
        manager.update_current_project(a.clone());
        let mut reordered=a.clone();reordered.chapters[0].scenes[0].image_path="replaced.jpg".into();manager.update_current_project(reordered);
        assert!(manager.commit_job_update(&a,|_|panic!("must not update replaced scene")).is_err());
        manager.update_current_project(a.clone());*manager.current_path.lock().unwrap()=Some(dir.join("missing/a.mk"));
        assert!(manager.commit_job_update(&a,|p|{p.title="not durable".into();Ok(())}).is_err());
        assert_eq!(manager.get_current_project().unwrap().title,"A");
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn context_window_update_preserves_story_link() {
        let settings = std::sync::Arc::new(SettingsManager {
            settings_dir: PathBuf::new(),
            settings: Mutex::new(GlobalSettings::default()),
        });
        let projects = ProjectManager::new(settings);
        projects.new_project("example", Some("story-1".into()), Some("arc-1".into())).unwrap();
        let project = projects.set_project_session_window_size(7).unwrap();
        assert_eq!(project.story_id.as_deref(), Some("story-1"));
        assert_eq!(project.story_arc_name.as_deref(), Some("arc-1"));
        assert_eq!(project.session_window_size, 7);
    }

    #[test]
    fn file_backed_create_never_overwrites_or_publishes_on_failure() {
        let dir = std::env::temp_dir().join(format!("mk-project-create-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let settings = std::sync::Arc::new(SettingsManager { settings_dir: dir.clone(), settings: Mutex::new(GlobalSettings::default()) });
        let manager = ProjectManager::new(settings);
        let existing = dir.join("Same.mk");
        fs::write(&existing, "keep-me").unwrap();
        manager.new_project("Current", None, None).unwrap();
        let before = manager.get_current_project().unwrap().project_id;
        let error = manager.new_project_with_path("Same", None, None, Some(&existing)).unwrap_err();
        assert!(error.to_string().contains("PROJECT_EXISTS"));
        assert_eq!(fs::read_to_string(&existing).unwrap(), "keep-me");
        assert_eq!(manager.get_current_project().unwrap().project_id, before);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn unique_project_path_numbers_title_and_skips_file_and_output_conflicts() {
        let dir = std::env::temp_dir().join(format!("mk-project-unique-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("Story.mk"), "existing").unwrap();
        fs::write(dir.join("Story (2).mp4"), "existing output").unwrap();
        let settings = std::sync::Arc::new(SettingsManager { settings_dir: dir.clone(), settings: Mutex::new(GlobalSettings::default()) });
        let manager = ProjectManager::new(settings);
        let (name, path) = manager.next_available_project_path("Story", &dir);
        assert_eq!(name, "Story (3)");
        assert_eq!(path, dir.join("Story (3).mk"));
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn missing_selected_folder_stays_a_folder_and_regular_file_is_rejected() {
        let dir = std::env::temp_dir().join(format!("mk-project-path-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let settings = std::sync::Arc::new(SettingsManager { settings_dir: dir.clone(), settings: Mutex::new(GlobalSettings::default()) });
        let manager = ProjectManager::new(settings);
        let missing = dir.join("Thư mục . drafts");
        assert_eq!(manager.project_creation_path("Chuyện mới.mk", &missing).unwrap(), missing.join("Chuyện mới.mk.mk"));
        let regular = dir.join("not-a-folder");
        fs::write(&regular, "content").unwrap();
        assert!(manager.project_creation_path("Title", &regular).is_err());
        assert!(manager.new_project_with_path("Title", None, None, Some(&regular)).is_err());
        assert!(manager.project_creation_path("Title", &regular.join("missing-folder")).unwrap_err().to_string().contains("đường dẫn cha là tệp"));
        fs::remove_dir_all(dir).unwrap();
    }

    // Mô phỏng đúng cấu trúc file .mk V1 (row dạng 5 phần tử có null, và row chỉ 3 phần tử).
    const V1_JSON: &str = r#"{
        "name": "Luân_hồi_101-150",
        "data": [
            ["G:\\path\\cut_001.jpg", null, "Giữa sương khói mịt mờ, tiếng thở dốc vang lên.", "Hộc... hộc...", null],
            ["G:\\path\\cut_002.jpg", null, "Gân xanh hằn rõ, người phía trước thở hắt.", "", null],
            ["G:\\path\\cut_003.jpg", "Chỉ có ảnh và text"]
        ],
        "settings": {
            "video": { "resolution": "1920x1080", "fps": 30 },
            "story": { "story_id": "969548a2-5822-468f-9532", "story_name": "Luân Hồi Của Bất Tử Vương" }
        },
        "pipeline_states": {},
        "benchmark_annotations": {},
        "project_uid": "abc",
        "created": 1786228033.69
    }"#;

    #[test]
    fn migrate_v1_basic() {
        let proj = migrate_v1_project(V1_JSON).expect("phải chuyển được từ v1");
        assert_eq!(proj.title, "Luân_hồi_101-150");
        assert_eq!(proj.chapters.len(), 1);
        assert_eq!(proj.chapters[0].scenes.len(), 3);
        // Row 5 phần tử: narration = phần tử thứ 2 (bỏ qua null)
        assert_eq!(
            proj.chapters[0].scenes[0].narration_text,
            "Giữa sương khói mịt mờ, tiếng thở dốc vang lên."
        );
        // Row chỉ 3 phần tử (img + narration)
        assert_eq!(proj.chapters[0].scenes[2].narration_text, "Chỉ có ảnh và text");
        // Settings v1 → v2
        assert_eq!(proj.settings.out_w, 1920);
        assert_eq!(proj.settings.out_h, 1080);
        assert_eq!(proj.settings.fps, 30);
        assert_eq!(proj.settings.aspect_ratio, "16:9");
        // Story metadata
        assert_eq!(proj.story_id.as_deref(), Some("969548a2-5822-468f-9532"));
    }

    #[test]
    fn migrate_v1_rejects_v2() {
        // File v2 có "chapters" thì không phải v1 → migrate trả None.
        let v2 = r#"{"version":"2.0","project_id":"p1","title":"x","created_at":0,"updated_at":0,"settings":{},"chapters":[]}"#;
        assert!(migrate_v1_project(v2).is_none());
    }

    #[test]
    fn test_custom_user_providers_not_purged_by_migration() {
        let mut settings = GlobalSettings::default();
        settings.ai.providers = vec![
            AiProvider {
                id: "p_local_hub".to_string(),
                name: "Server Hub Local".to_string(),
                base_url: "http://192.168.1.117:20128/v1".to_string(),
                api_key: "sk-hub-123".to_string(),
                enabled: true,
            },
            AiProvider {
                id: "p_9router_custom".to_string(),
                name: "9Router Proxy".to_string(),
                base_url: "https://9router.com/v1".to_string(),
                api_key: "sk-9r-test".to_string(),
                enabled: true,
            },
            AiProvider {
                id: "g_dead_domain".to_string(),
                name: "Dead Gemini Domain".to_string(),
                base_url: "https://gemini.maika.sbs/v1".to_string(),
                api_key: "dead".to_string(),
                enabled: true,
            },
        ];

        let modified = SettingsManager::migrate_to_latest_defaults(&mut settings);
        assert!(modified);
        // Dead domain removed, hub_cloud inserted if missing; local hub and 9router must be preserved
        assert_eq!(settings.ai.providers.len(), 3);
        assert!(settings.ai.providers.iter().any(|p| p.id == "p_local_hub"));
        assert!(settings.ai.providers.iter().any(|p| p.id == "p_9router_custom"));
        assert!(settings.ai.providers.iter().any(|p| p.id == "server_hub_cloud"));
        assert!(!settings.ai.providers.iter().any(|p| p.id == "g_dead_domain"));
    }

    #[test]
    fn migration_keeps_lan_default_provider_without_duplicate() {
        let mut settings = GlobalSettings::default();
        settings.ai.providers[0].base_url = "http://192.168.1.117:18080/v1".to_string();
        SettingsManager::migrate_to_latest_defaults(&mut settings);
        assert_eq!(settings.ai.providers.iter().filter(|p| p.id == "server_hub_cloud").count(), 1);
        assert_eq!(settings.ai.providers[0].base_url, "http://192.168.1.117:18080/v1");
    }

    #[test]
    fn migration_moves_exact_old_hub_default_to_lan() {
        let mut settings = GlobalSettings::default();
        settings.ai.base_url = "https://hub.maika.sbs/v1".to_string();
        settings.ai.providers[0].base_url = settings.ai.base_url.clone();
        SettingsManager::migrate_to_latest_defaults(&mut settings);
        assert_eq!(settings.ai.base_url, "http://192.168.1.117:18080/v1");
        assert_eq!(settings.ai.providers[0].base_url, settings.ai.base_url);
    }
    #[test]
    fn migration_preserves_explicit_tiers_models_and_custom_provider_ids() {
        let mut settings = GlobalSettings::default();
        settings.ai.providers.push(AiProvider {
            id: "g_custom".into(), name: "Custom".into(),
            base_url: "http://localhost:9999/v1".into(), api_key: "test".into(), enabled: true,
        });
        settings.ai.models.main_model = "gpt-5.6-quick".into();
        settings.ai.narration_engine_v2.analyst.tiers = vec![crate::models::NarrationTier {
            provider_id: "g_custom".into(), model: "gpt-5.6-quick".into(),
        }];
        settings.ai.narration_engine_v2.qc.tiers.clear();
        let expected = serde_json::to_value(&settings.ai.narration_engine_v2).unwrap();
        SettingsManager::migrate_to_latest_defaults(&mut settings);
        assert_eq!(serde_json::to_value(&settings.ai.narration_engine_v2).unwrap(), expected);
        assert_eq!(settings.ai.models.main_model, "gpt-5.6-quick");
        assert!(settings.ai.providers.iter().any(|p| p.id == "g_custom"));
    }

    #[test]
    fn saved_vision_and_qc_tiers_survive_reopening_settings() {
        let dir = std::env::temp_dir().join(format!("mk-tier-test-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let manager = SettingsManager::new(&dir).unwrap();
        let mut settings = manager.get_settings();
        settings.ai.narration_engine_v2.analyst.tiers = vec![crate::models::NarrationTier {
            provider_id: "server_hub_cloud".into(), model: "qwen3-vl-4b".into(),
        }];
        settings.ai.narration_engine_v2.qc.tiers = vec![
            crate::models::NarrationTier { provider_id: "server_hub_cloud".into(), model: "gpt-5.6-quick".into() },
            crate::models::NarrationTier { provider_id: "server_hub_cloud".into(), model: "deepseek-flash".into() },
        ];
        let expected = serde_json::to_value(&settings.ai.narration_engine_v2).unwrap();
        manager.update_settings(settings).unwrap();
        drop(manager);
        let reopened = SettingsManager::new(&dir).unwrap();
        assert_eq!(serde_json::to_value(reopened.get_settings().ai.narration_engine_v2).unwrap(), expected);
        drop(reopened);
        std::fs::remove_file(dir.join(SETTINGS_FILE)).unwrap();
        std::fs::remove_dir(&dir).unwrap();
    }

}

