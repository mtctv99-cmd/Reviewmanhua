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
                && !p.id.starts_with("g_")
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

        // 3. Thay thế model cũ đã ngừng hoạt động sang gemini-3.8-flash
        let old_models = [
            "gemini-3.6-flash",
            "gpt-5.4",
            "gpt-5.6-quick",
            "",
        ];
        if old_models.contains(&settings.ai.models.main_model.as_str()) {
            settings.ai.models.main_model = "gemini-3.8-flash".to_string();
            modified = true;
        }
        if old_models.contains(&settings.ai.models.fallback_model.as_str()) {
            settings.ai.models.fallback_model = "gemini-3.8-flash".to_string();
            modified = true;
        }
        if old_models.contains(&settings.ai.models.crop_model.as_str()) {
            settings.ai.models.crop_model = "gemini-3.8-flash".to_string();
            modified = true;
        }

        // 4. Cập nhật tiers Narration V2 sang các model đang sống 100%
        let sanitize_callsite = |callsite: &mut crate::models::NarrationCallSiteV2| -> bool {
            let mut changed = false;
            if callsite.tiers.is_empty() {
                callsite.tiers = vec![
                    crate::models::NarrationTier {
                        provider_id: "server_hub_cloud".to_string(),
                        model: "gemini-3.8-flash".to_string(),
                    },
                    crate::models::NarrationTier {
                        provider_id: "server_hub_cloud".to_string(),
                        model: "gemini-3.1-pro".to_string(),
                    },
                ];
                return true;
            }
            for tier in &mut callsite.tiers {
                if tier.provider_id.starts_with("g_")
                    || tier.provider_id.is_empty()
                    || tier.provider_id == "server_hub"
                    || tier.provider_id == "server_hub_lan"
                {
                    tier.provider_id = "server_hub_cloud".to_string();
                    changed = true;
                }
                if old_models.contains(&tier.model.as_str()) {
                    tier.model = "gemini-3.8-flash".to_string();
                    changed = true;
                }
            }
            changed
        };

        if sanitize_callsite(&mut settings.ai.narration_engine_v2.analyst) {
            modified = true;
        }
        if sanitize_callsite(&mut settings.ai.narration_engine_v2.narrator) {
            modified = true;
        }
        if sanitize_callsite(&mut settings.ai.narration_engine_v2.crop_vision) {
            modified = true;
        }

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
        *s = settings;
        self.save_to_disk(&s)?;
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
    ) -> Project {
        self.new_project_with_path(title, story_id, story_arc_name, None)
    }

    pub fn new_project_with_path(
        &self,
        title: &str,
        story_id: Option<String>,
        story_arc_name: Option<String>,
        file_path: Option<&Path>,
    ) -> Project {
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

        let resolved_path = file_path.map(|p| {
            if p.is_dir() {
                let safe_name = sanitize_filename(title);
                p.join(format!("{}.mk", safe_name))
            } else {
                p.to_path_buf()
            }
        });

        if let Some(ref path) = resolved_path {
            if let Some(parent) = path.parent() {
                let _ = fs::create_dir_all(parent);
            }
            if let Ok(json) = serde_json::to_string_pretty(&proj) {
                if fs::write(path, json).is_ok() {
                    let _ = self.settings_manager.add_recent_file(
                        path.to_str().unwrap_or_default(),
                    );
                }
            }
        }

        *self.current_project.lock().unwrap() = Some(proj.clone());
        *self.current_path.lock().unwrap() = resolved_path;
        self.undo_stack.lock().unwrap().clear();
        self.redo_stack.lock().unwrap().clear();
        *self.modified.lock().unwrap() = false;

        proj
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

        *self.current_project.lock().unwrap() = Some(p.clone());
        *self.current_path.lock().unwrap() = Some(path.to_path_buf());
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
        if let Err(_) = fs::rename(&tmp_path, &save_path) {
            let _ = fs::copy(&tmp_path, &save_path);
            let _ = fs::remove_file(&tmp_path);
        }

        *self.current_path.lock().unwrap() = Some(save_path.clone());
        *self.modified.lock().unwrap() = false;

        let _ = self.settings_manager.add_recent_file(
            save_path.to_str().unwrap_or_default(),
        );

        Ok(save_path)
    }

    fn record_snapshot(&self) {
        if let Some(proj) = self.current_project.lock().unwrap().as_ref() {
            let mut undo = self.undo_stack.lock().unwrap();
            if undo.len() >= MAX_UNDO_STACK {
                undo.pop_front();
            }
            undo.push_back(proj.clone());
            self.redo_stack.lock().unwrap().clear();
            *self.modified.lock().unwrap() = true;
        }
    }

    pub fn undo(&self) -> Option<Project> {
        let mut undo = self.undo_stack.lock().unwrap();
        if let Some(prev) = undo.pop_back() {
            if let Some(curr) = self.current_project.lock().unwrap().clone() {
                self.redo_stack.lock().unwrap().push_back(curr);
            }
            *self.current_project.lock().unwrap() = Some(prev.clone());
            *self.modified.lock().unwrap() = true;
            Some(prev)
        } else {
            None
        }
    }

    pub fn redo(&self) -> Option<Project> {
        let mut redo = self.redo_stack.lock().unwrap();
        if let Some(next) = redo.pop_back() {
            if let Some(curr) = self.current_project.lock().unwrap().clone() {
                self.undo_stack.lock().unwrap().push_back(curr);
            }
            *self.current_project.lock().unwrap() = Some(next.clone());
            *self.modified.lock().unwrap() = true;
            Some(next)
        } else {
            None
        }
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

    pub fn reorder_scenes(
        &self,
        chapter_idx: usize,
        from_idx: usize,
        to_idx: usize,
    ) -> Result<Project> {
        self.record_snapshot();
        let mut guard = self.current_project.lock().unwrap();
        let proj = guard
            .as_mut()
            .ok_or_else(|| anyhow!("Chưa mở dự án"))?;

        if chapter_idx < proj.chapters.len() {
            let scenes = &mut proj.chapters[chapter_idx].scenes;
            if from_idx < scenes.len() && to_idx < scenes.len() {
                let scene = scenes.remove(from_idx);
                scenes.insert(to_idx, scene);
                Ok(proj.clone())
            } else {
                Err(anyhow!("Index không hợp lệ"))
            }
        } else {
            Err(anyhow!("Chapter index không hợp lệ"))
        }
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
        *self.current_project.lock().unwrap() = None;
        *self.current_path.lock().unwrap() = None;
        self.undo_stack.lock().unwrap().clear();
        self.redo_stack.lock().unwrap().clear();
        *self.modified.lock().unwrap() = false;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn context_window_update_preserves_story_link() {
        let settings = std::sync::Arc::new(SettingsManager {
            settings_dir: PathBuf::new(),
            settings: Mutex::new(GlobalSettings::default()),
        });
        let projects = ProjectManager::new(settings);
        projects.new_project("example", Some("story-1".into()), Some("arc-1".into()));
        let project = projects.set_project_session_window_size(7).unwrap();
        assert_eq!(project.story_id.as_deref(), Some("story-1"));
        assert_eq!(project.story_arc_name.as_deref(), Some("arc-1"));
        assert_eq!(project.session_window_size, 7);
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
}

