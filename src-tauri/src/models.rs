use serde::{Deserialize, Serialize};

// ============================================================
// PROJECT DATA MODELS
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Project {
    pub version: String,
    pub project_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub opencode_session_id: Option<String>,
    pub title: String,
    #[serde(default)]
    pub story_id: Option<String>,
    #[serde(default)]
    pub story_arc_name: Option<String>,
    #[serde(default = "default_session_window_size")]
    pub session_window_size: usize,
    pub created_at: u64,
    pub updated_at: u64,
    #[serde(default)]
    pub settings: RenderSettings,
    #[serde(default)]
    pub chapters: Vec<Chapter>,
}

impl Default for Project {
    fn default() -> Self {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        Self {
            version: "2.0".to_string(),
            project_id: format!("proj_{}", now),
            opencode_session_id: None,
            title: String::new(),
            story_id: None,
            story_arc_name: None,
            session_window_size: default_session_window_size(),
            created_at: now,
            updated_at: now,
            settings: RenderSettings::default(),
            chapters: Vec::new(),
        }
    }
}

pub fn default_session_window_size() -> usize { 10 }

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct Chapter {
    pub id: String,
    pub chapter_number: u32,
    pub title: String,
    pub scenes: Vec<Scene>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Scene {
    pub id: String,
    pub image_path: String,
    pub narration_text: String,
    pub audio_path: Option<String>,
    pub duration_sec: f32,
    pub zoom_center: [f32; 2],
    pub base_zoom: f32,
    pub pipeline_state: Option<PipelineState>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub processing_error: Option<FrameProcessingError>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FrameProcessingError {
    pub stage: String,
    pub error: String,
    pub failed_at: u64,
}

impl Default for Scene {
    fn default() -> Self {
        Self {
            id: String::new(),
            image_path: String::new(),
            narration_text: String::new(),
            audio_path: None,
            duration_sec: 3.0,
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            pipeline_state: None,
            processing_error: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct PipelineState {
    pub tts: Option<TtsState>,
    pub sync: Option<SyncState>,
    pub narration: Option<NarrationState>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub verified_bubbles: Option<VerifiedBubbles>,
    /// Gate có cảnh báo cho frame này (nhãn bị viết lại, quote cụt, fallback...).
    #[serde(default)]
    pub needs_review: bool,
}

/// Verbatim transcription reviewed against a specific original frame.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VerifiedBubbles {
    pub image_sha256: String,
    pub bubbles: Vec<crate::narration_v2::types::OcrItem>,
    #[serde(default)]
    pub visual_note: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TtsState {
    pub audio_path: String,
    pub duration_sec: f32,
    pub hash: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SyncState {
    pub render_hash: String,
    pub segment_path: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NarrationState {
    #[serde(default)]
    pub evidence: serde_json::Value,
    #[serde(default)]
    pub prompt_version: String,
    pub text: String,
    pub provider: String,
    pub model: String,
    pub generated_at: u64,
}

// ============================================================
// RENDER SETTINGS (per-project)
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct RenderSettings {
    pub out_w: u32,
    pub out_h: u32,
    pub fps: u32,
    pub aspect_ratio: String,
    pub zoom_delta_max: f32,
    pub zoom_speed: f32,
    pub auto_zoom_enabled: bool,
    pub default_silence_sec: f32,
    pub master_volume: f32,
    pub draft_mode: bool,
}

impl Default for RenderSettings {
    fn default() -> Self {
        Self {
            out_w: 1280,
            out_h: 720,
            fps: 30,
            aspect_ratio: "16:9".to_string(),
            zoom_delta_max: 0.08,
            zoom_speed: 1.0,
            auto_zoom_enabled: true,
            default_silence_sec: 0.35,
            master_volume: 1.0,
            draft_mode: false,
        }
    }
}

impl RenderSettings {
    pub fn from_aspect_ratio(ratio: &str) -> Self {
        let (w, h) = match ratio {
            "9:16" => (720, 1280),
            "1:1" => (720, 720),
            _ => (1280, 720),
        };
        Self {
            out_w: w,
            out_h: h,
            aspect_ratio: ratio.to_string(),
            ..Default::default()
        }
    }
}

// ============================================================
// GLOBAL SETTINGS (settings.json)
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct GlobalSettings {
    pub recent_files: Vec<String>,
    pub ai: AiSettings,
    pub system: SystemSettings,
    pub render_profile: RenderProfile,
    pub vbee_tts: VbeeTtsSettings,
}

impl Default for GlobalSettings {
    fn default() -> Self {
        Self {
            recent_files: Vec::new(),
            ai: AiSettings::default(),
            system: SystemSettings::default(),
            render_profile: RenderProfile::default(),
            vbee_tts: VbeeTtsSettings::default(),
        }
    }
}

/// Container-level serde(default): cho phép FE POST payload THIẾU trường
/// (preset/prompt_versions/narration_pipeline...) mà không vỡ deserialize —
/// trường thiếu lấy từ Default. Trước đây save AI settings fail âm thầm vì lỗi này.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AiSettings {
    pub provider: String,
    pub engine_mode: String,
    pub provider_name: String,
    pub base_url: String,
    pub api_key: String,
    pub transport_override: String,
    pub preset: String,
    pub auto_fallback: bool,
    pub fallback_model: String,
    pub reviewer_max_chars: usize,
    /// Registry đa provider — Narration V2 xếp tầng fallback dựa trên id ở đây.
    #[serde(default)]
    pub providers: Vec<AiProvider>,
    pub memory_rag: MemoryRagSettings,
    pub narration_pipeline: NarrationPipelineSettings,
    pub narration_engine_v3: NarrationEngineV3,
    pub narration_engine_v2: NarrationEngineV2,
    /// Tầng Vision riêng cho AI Verify watermark (nhanh/rẻ). Rỗng = tự ưu tiên model flash/lite từ analyst.tiers.
    #[serde(default)]
    pub watermark_verify: NarrationCallSiteV2,
    pub prompt_versions: PromptVersions,
    pub models: AiModels,
}

impl Default for AiSettings {
    fn default() -> Self {
        let server_hub_cloud = AiProvider {
            id: "server_hub_cloud".to_string(),
            name: "Server Hub".to_string(),
            base_url: "http://192.168.1.117:18080/v1".to_string(),
            api_key: "sk-sp-unlimited-master-key".to_string(),
            enabled: true,
        };
        Self {
            provider: "openai_compatible".to_string(),
            engine_mode: "provider".to_string(),
            provider_name: "Server Hub".to_string(),
            base_url: "http://192.168.1.117:18080/v1".to_string(),
            api_key: "sk-sp-unlimited-master-key".to_string(),
            transport_override: "auto".to_string(),
            preset: "agent".to_string(),
            auto_fallback: true,
            fallback_model: "gemini-3.8-flash".to_string(),
            reviewer_max_chars: 180,
            providers: vec![server_hub_cloud],
            memory_rag: MemoryRagSettings::default(),
            narration_pipeline: NarrationPipelineSettings::default(),
            narration_engine_v3: NarrationEngineV3::default(),
            narration_engine_v2: NarrationEngineV2::default(),
            watermark_verify: NarrationCallSiteV2::default(),
            prompt_versions: PromptVersions::default(),
            models: AiModels::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct MemoryRagSettings {
    pub enabled: bool,
    pub mode: String,
    pub top_k: usize,
    pub prefer_recent_frames: bool,
}

impl Default for MemoryRagSettings {
    fn default() -> Self {
        Self {
            enabled: true,
            mode: "story".to_string(),
            top_k: 5,
            prefer_recent_frames: true,
        }
    }
}

// Legacy narration đa trạm: không còn dùng bởi narration_v2 nhưng giữ field +
// serde default để settings.json cũ vẫn parse được (không đánh #[deprecated]
// ở struct để tránh cảnh báo lọt ra toàn bộ AiSettings/Default/tests cũ).
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct NarrationPipelineSettings {
    pub executor: String,
    pub frame_concurrency: usize,
    pub browser_visible: bool,
    pub stage_pools: StagePools,
}

impl Default for NarrationPipelineSettings {
    fn default() -> Self {
        Self {
            executor: "serial_stage_pools".to_string(),
            frame_concurrency: 1,
            browser_visible: false,
            stage_pools: StagePools::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct StagePools {
    pub vision: StagePool,
    pub summary: StagePool,
    pub context: StagePool,
    pub writer: StagePool,
    pub final_check: StagePool,
    pub repair: StagePool,
}

impl Default for StagePools {
    fn default() -> Self {
        Self {
            vision: StagePool::new("narration:vision"),
            summary: StagePool::new("narration:summary"),
            context: StagePool::new("narration:context"),
            writer: StagePool::new("narration:writer"),
            final_check: StagePool::new("narration:final_check"),
            repair: StagePool::new("narration:repair"),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct StagePool {
    pub model: String,
    pub provider: String,
    pub pool_key: String,
    pub profile: String,
}

impl Default for StagePool {
    fn default() -> Self {
        Self {
            model: String::new(),
            provider: String::new(),
            pool_key: String::new(),
            profile: String::new(),
        }
    }
}

impl StagePool {
    fn new(pool_key: &str) -> Self {
        Self {
            model: String::new(),
            provider: String::new(),
            pool_key: pool_key.to_string(),
            profile: String::new(),
        }
    }
}

// Legacy engine V3: giữ để tương thích deserialization settings.json cũ.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct NarrationEngineV3 {
    pub executor: String,
    pub critic_threshold: u32,
    pub critic_rounds: u32,
    pub vision_images_per_call: usize,
    pub rag: RagV3Settings,
    pub call_profiles: CallProfiles,
}

impl Default for NarrationEngineV3 {
    fn default() -> Self {
        Self {
            executor: String::new(),
            critic_threshold: 7,
            critic_rounds: 3,
            vision_images_per_call: 5,
            rag: RagV3Settings::default(),
            call_profiles: CallProfiles::default(),
        }
    }
}

/// Một nhà cung cấp OpenAI-compatible trong registry đa provider.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AiProvider {
    pub id: String,
    pub name: String,
    pub base_url: String,
    #[serde(rename = "api_key")]
    pub api_key: String,
    pub enabled: bool,
}

impl Default for AiProvider {
    fn default() -> Self {
        Self {
            id: String::new(),
            name: String::new(),
            base_url: String::new(),
            api_key: String::new(),
            enabled: true,
        }
    }
}

/// Một tầng trong chuỗi fallback của Narration V2.
/// Tầng 0 là primary; các tầng sau được thử theo thứ tự khi tầng trước hỏng.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct NarrationTier {
    /// Trỏ vào `AiProvider.id`; rỗng = dùng provider chính (top-level).
    pub provider_id: String,
    pub model: String,
}

impl Default for NarrationTier {
    fn default() -> Self {
        Self {
            provider_id: String::new(),
            model: String::new(),
        }
    }
}

/// Cấu hình tầng fallback cho một call-site của Narration V2 (analyst | qc).
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct NarrationCallSiteV2 {
    pub tiers: Vec<NarrationTier>,
}

/// V2 1-call + QC: Vision đọc ảnh, OCR và viết lời kể trong cùng một call.
/// Đây là engine narration DUY NHẤT sau khi bỏ legacy 5 trạm và Writer riêng.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct NarrationEngineV2 {
    pub batch_size: usize,
    pub analyst_timeout_secs: u64,
    pub max_script_chars: usize,
    /// Tầng fallback cho call gộp Vision + lời kể.
    pub analyst: NarrationCallSiteV2,
    /// Tầng riêng cho Writer. Rỗng = dùng qc.tiers, rồi analyst.tiers.
    pub writer: NarrationCallSiteV2,
    /// Tầng cho QC cuối mỗi 10 frame. Rỗng = dùng lại tiers của analyst.
    pub qc: NarrationCallSiteV2,
    /// always | conditional | off — chính sách gọi Reviewer.
    pub review_policy: String,
    /// Tầng riêng cho recap tích luỹ; rỗng = bỏ recap.
    pub recap: NarrationCallSiteV2,
    /// Số frame mỗi batch beats (journal 1 batch = 1 lần gọi).
    pub beats_batch_size: usize,
    /// Tốc độ đọc ước tính của giọng TTS (ký tự/giây); 0 = chưa đo.
    pub chars_per_sec: f32,
    /// Cờ bật/tắt từng luật renderer R01–R10.
    pub render_options: crate::narration_v2::beats::RenderOptions,
    /// Vision đọc contact sheet (nhiều frame/1 call) thay vì từng ảnh riêng.
    #[serde(default = "default_vision_sheet")]
    pub vision_sheet: bool,
    pub opencode_sheet_size: usize,
    pub opencode_model_source: OpenCodeModelSource,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OpenCodeModelSource {
    #[default]
    External,
    App,
    Codex,
}

impl Default for NarrationEngineV2 {
    fn default() -> Self {
        Self {
            batch_size: 4,
            analyst_timeout_secs: 180,
            max_script_chars: 180,
            analyst: NarrationCallSiteV2 {
                tiers: vec![
                    NarrationTier {
                        provider_id: "server_hub_cloud".to_string(),
                        model: "gemini-3.1-pro".to_string(),
                    },
                    NarrationTier {
                        provider_id: "server_hub_cloud".to_string(),
                        model: "gemini-3.8-flash".to_string(),
                    },
                ],
            },
            writer: NarrationCallSiteV2::default(),
            qc: NarrationCallSiteV2 {
                tiers: vec![
                    NarrationTier {
                        provider_id: "server_hub_cloud".to_string(),
                        model: "gemini-3.1-pro".to_string(),                    },
                    NarrationTier {
                        provider_id: "server_hub_cloud".to_string(),
                        model: "gemini-3.8-flash".to_string(),
                    },
                ],
            },
            review_policy: "conditional".to_string(),
            recap: NarrationCallSiteV2::default(),
            beats_batch_size: 3,
            chars_per_sec: 0.0,
            render_options: crate::narration_v2::beats::RenderOptions::default(),
            vision_sheet: true,
            opencode_sheet_size: 6,
            opencode_model_source: OpenCodeModelSource::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct RagV3Settings {
    pub enabled: bool,
    pub top_k: usize,
    pub deep_top_k: usize,
    pub per_scene: bool,
}

impl Default for RagV3Settings {
    fn default() -> Self {
        Self {
            enabled: true,
            top_k: 6,
            deep_top_k: 10,
            per_scene: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct CallProfiles {
    pub scene_plan: CallProfile,
    pub vision: CallProfile,
    pub summary: CallProfile,
    pub writer: CallProfile,
    pub critic: CallProfile,
    pub repair: CallProfile,
    pub logic: CallProfile,
}

impl Default for CallProfiles {
    fn default() -> Self {
        Self {
            scene_plan: CallProfile::new(0.2, 120000),
            vision: CallProfile::with_model("gemini-3.6-flash", 0.3, 120000),
            summary: CallProfile::new(0.2, 120000),
            writer: CallProfile::with_model("gemini-3.6-flash", 0.55, 120000),
            critic: CallProfile::with_model("gemini-3.6-flash", 0.0, 120000),
            repair: CallProfile::with_model("gemini-3.6-flash", 0.5, 120000),
            logic: CallProfile::with_model("gemini-3.6-flash", 0.2, 120000),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct CallProfile {
    pub backend: String,
    pub model: String,
    pub temperature: f32,
    pub max_tokens: usize,
    pub fallback: Vec<String>,
}

impl Default for CallProfile {
    fn default() -> Self {
        Self {
            backend: "provider".to_string(),
            model: String::new(),
            temperature: 0.4,
            max_tokens: 120000,
            fallback: Vec::new(),
        }
    }
}

impl CallProfile {
    fn new(temperature: f32, max_tokens: usize) -> Self {
        Self {
            backend: "provider".to_string(),
            model: String::new(),
            temperature,
            max_tokens,
            fallback: vec!["copilot".to_string()],
        }
    }

    fn with_model(model: &str, temperature: f32, max_tokens: usize) -> Self {
        Self {
            backend: "provider".to_string(),
            model: model.to_string(),
            temperature,
            max_tokens,
            fallback: vec!["copilot".to_string()],
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct PromptVersions {
    pub analysis: String,
    pub narrator: String,
    pub output: String,
}

impl Default for PromptVersions {
    fn default() -> Self {
        Self {
            analysis: "story-analysis-unified-2026-04-21".to_string(),
            narrator: "story-caption-unified-2026-04-21".to_string(),
            output: "story-output-unified-2026-04-21".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AiModels {
    pub main_model: String,
    pub fallback_model: String,
    pub embedding: String,
}

impl Default for AiModels {
    fn default() -> Self {
        Self {
            main_model: "gemini-3.8-flash".to_string(),
            fallback_model: "gemini-3.8-flash".to_string(),
            embedding: "local".to_string(),
        }
    }
}

impl AiModels {
    pub fn get_fallback_model(&self) -> String {
        if !self.fallback_model.trim().is_empty() {
            self.fallback_model.clone()
        } else if !self.main_model.trim().is_empty() {
            self.main_model.clone()
        } else {
            "gemini-3.8-flash".to_string()
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SystemSettings {
    pub hardware: HardwareSettings,
}

impl Default for SystemSettings {
    fn default() -> Self {
        Self {
            hardware: HardwareSettings::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HardwareSettings {
    pub ffmpeg_bin: String,
    pub ffprobe_bin: String,
    pub encoder: String,
    pub extra_args: Vec<String>,
}

impl Default for HardwareSettings {
    fn default() -> Self {
        Self {
            ffmpeg_bin: "ffmpeg".to_string(),
            ffprobe_bin: "ffprobe".to_string(),
            encoder: "auto".to_string(),
            // ponytail: truyện tranh 720p frame tĩnh nên trần 800k đủ nét; tăng khi cần 1080p/60fps.
            extra_args: vec![
                "-b:v".to_string(),
                "800k".to_string(),
                "-maxrate".to_string(),
                "1500k".to_string(),
                "-bufsize".to_string(),
                "3000k".to_string(),
            ],
        }
    }
}

// ============================================================
// RENDER PROFILE (from settings.json render_profile)
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RenderProfile {
    pub tts: TtsProfile,
    pub audio: AudioProfile,
    pub animation: AnimationProfile,
    pub background: BackgroundProfile,
    pub transition: TransitionProfile,
    pub logo: LogoProfile,
    pub output: OutputProfile,
    pub subtitle: SubtitleProfile,
    pub aspect: AspectProfile,
    pub intro_outro: IntroOutroProfile,
    pub bgm: BgmProfile,
    pub midroll: Vec<serde_json::Value>,
    pub playback: PlaybackProfile,
    pub draft_mode: bool,
    #[serde(default)]
    pub anti_copyright: AntiCopyrightProfile,
}

impl Default for RenderProfile {
    fn default() -> Self {
        Self {
            tts: TtsProfile::default(),
            audio: AudioProfile::default(),
            animation: AnimationProfile::default(),
            background: BackgroundProfile::default(),
            transition: TransitionProfile::default(),
            logo: LogoProfile::default(),
            output: OutputProfile::default(),
            subtitle: SubtitleProfile::default(),
            aspect: AspectProfile::default(),
            intro_outro: IntroOutroProfile::default(),
            bgm: BgmProfile::default(),
            midroll: Vec::new(),
            playback: PlaybackProfile::default(),
            draft_mode: false,
            anti_copyright: AntiCopyrightProfile::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TtsProfile {
    pub engine: String,
    pub voice_id: String,
    pub ref_audio_path: String,
    pub ref_text: String,
    pub omnivoice_num_step: Option<u32>,
    pub omnivoice_guidance_scale: Option<f32>,
}

impl Default for TtsProfile {
    fn default() -> Self {
        Self {
            engine: "vbee".to_string(),
            voice_id: "piper:ngochuyennew".to_string(),
            ref_audio_path: String::new(),
            ref_text: String::new(),
            omnivoice_num_step: None,
            omnivoice_guidance_scale: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AudioProfile {
    pub frame_silence_seconds: f32,
    pub master_volume: f32,
}

impl Default for AudioProfile {
    fn default() -> Self {
        Self {
            frame_silence_seconds: 0.35,
            master_volume: 1.0,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AnimationProfile {
    pub auto_zoom_enabled: bool,
    pub zoom_delta_max: f32,
    pub zoom_speed: f32,
    #[serde(default)]
    pub flip_horizontal: bool,
}

impl Default for AnimationProfile {
    fn default() -> Self {
        Self {
            auto_zoom_enabled: true,
            zoom_delta_max: 0.08,
            zoom_speed: 1.0,
            flip_horizontal: false,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BackgroundProfile {
    pub mode: String,
    pub blur_luma: u32,
    pub blur_chroma: u32,
    pub color: String,
    pub image_path: String,
}

impl Default for BackgroundProfile {
    fn default() -> Self {
        Self {
            mode: "blur".to_string(),
            blur_luma: 20,
            blur_chroma: 4,
            color: "#000000".to_string(),
            image_path: String::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TransitionProfile {
    pub r#type: String,
    pub duration: f32,
}

impl Default for TransitionProfile {
    fn default() -> Self {
        Self {
            r#type: "fade".to_string(),
            duration: 0.45,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct LogoProfile {
    pub enabled: bool,
    pub file_path: String,
    pub position: String,
    pub margin_px: u32,
    pub max_width_pct: f32,
}

impl Default for LogoProfile {
    fn default() -> Self {
        Self {
            enabled: true,
            file_path: "builtin:isekai".to_string(),
            position: "tr".to_string(),
            margin_px: 8,
            max_width_pct: 8.0,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OutputProfile {
    pub resolution: String,
    pub fps: u32,
    pub quality_preset: String,
}

impl Default for OutputProfile {
    fn default() -> Self {
        Self {
            resolution: "1080p".to_string(),
            fps: 24,
            quality_preset: "fast".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SubtitleProfile {
    pub enabled: bool,
    pub font: String,
    pub size: u32,
    pub color: String,
    pub stroke: bool,
    pub position: String,
}

impl Default for SubtitleProfile {
    fn default() -> Self {
        Self {
            enabled: false,
            font: String::new(),
            size: 36,
            color: "#FFFFFF".to_string(),
            stroke: true,
            position: "bottom".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AspectProfile {
    pub ratio: String,
}

impl Default for AspectProfile {
    fn default() -> Self {
        Self {
            ratio: "16:9".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IntroOutroProfile {
    pub intro_path: String,
    pub outro_path: String,
}

impl Default for IntroOutroProfile {
    fn default() -> Self {
        Self {
            intro_path: String::new(),
            outro_path: String::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BgmProfile {
    pub file_path: String,
    pub volume: f32,
    pub ducking: bool,
}

impl Default for BgmProfile {
    fn default() -> Self {
        Self {
            file_path: String::new(),
            volume: 0.3,
            ducking: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlaybackProfile {
    pub speed: f32,
}

impl Default for PlaybackProfile {
    fn default() -> Self {
        Self { speed: 1.0 }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AntiCopyrightProfile {
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default = "default_ac_preset")]
    pub preset: String,
    #[serde(default = "default_grain_strength")]
    pub grain_strength: u32,
    #[serde(default = "default_crop_percent")]
    pub crop_percent: u32,
    #[serde(default = "default_false")]
    pub color_shift: bool,
    #[serde(default = "default_false")]
    pub hue_shift: bool,
    #[serde(default = "default_false")]
    pub vignette: bool,
    #[serde(default = "default_false")]
    pub micro_crop: bool,
    #[serde(default = "default_false")]
    pub flip_horizontal: bool,
    #[serde(default = "default_running_text")]
    pub running_text: String,
    #[serde(default = "default_true")]
    pub running_watermark: bool,
    #[serde(default = "default_running_opacity")]
    pub running_opacity: u32,
    #[serde(default = "default_watermark_motion")]
    pub watermark_motion: String,
    #[serde(default = "default_false")]
    pub overlay_border: bool,
    #[serde(default = "default_border_style")]
    pub border_style: String,
    #[serde(default = "default_false")]
    pub overlay_video: bool,
    #[serde(default = "default_overlay_video_path")]
    pub overlay_video_path: String,
    #[serde(default = "default_overlay_video_speed")]
    pub overlay_video_speed: f32,
    #[serde(default = "default_overlay_video_chromakey")]
    pub overlay_video_chromakey: String,
    #[serde(default = "default_overlay_video_opacity")]
    pub overlay_video_opacity: u32,
}

fn default_true() -> bool { true }
fn default_false() -> bool { false }
fn default_ac_preset() -> String { "aggressive".to_string() }
// ponytail: bong bóng overlay đủ kháng bản quyền; mặc định grain=0 để H.264 nén nhẹ và nét chữ.
fn default_grain_strength() -> u32 { 0 }
fn default_crop_percent() -> u32 { 8 }
fn default_running_text() -> String { "@maikastudio".to_string() }
fn default_running_opacity() -> u32 { 30 }
fn default_watermark_motion() -> String { "jump".to_string() }
fn default_border_style() -> String { "none".to_string() }
fn default_vision_sheet() -> bool { true }

fn default_overlay_video_path() -> String { "builtin:bubbles".to_string() }
fn default_overlay_video_speed() -> f32 { 1.0 }
fn default_overlay_video_chromakey() -> String { "#2BBF80".to_string() }
fn default_overlay_video_opacity() -> u32 { 8 }

impl Default for AntiCopyrightProfile {
    fn default() -> Self {
        Self {
            enabled: true,
            preset: "aggressive".to_string(),
            grain_strength: 0,
            crop_percent: 8,
            color_shift: false,
            hue_shift: false,
            vignette: false,
            micro_crop: false,
            flip_horizontal: false,
            running_text: "@maikastudio".to_string(),
            running_watermark: true,
            running_opacity: 30,
            watermark_motion: "jump".to_string(),
            overlay_border: false,
            border_style: "none".to_string(),
            overlay_video: false,
            overlay_video_path: default_overlay_video_path(),
            overlay_video_speed: 1.0,
            overlay_video_chromakey: default_overlay_video_chromakey(),
            overlay_video_opacity: 8,
        }
    }
}

// ============================================================
// VBEE TTS SETTINGS
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VbeeTtsSettings {
    pub url: String,
    pub api_key: String,
    pub voices: Vec<VoiceInfo>,
}

impl Default for VbeeTtsSettings {
    fn default() -> Self {
        Self {
            url: "https://hub.maika.sbs/v1".to_string(),
            api_key: "sk-sp-unlimited-master-key".to_string(),
            voices: vec![
                VoiceInfo::new("piper:ngochuyennew", "Server Hub - Ngọc Huyền (Piper)", "vi-VN"),
                VoiceInfo::new("ngochuyennew", "Server Hub - Ngọc Huyền", "vi-VN"),
                VoiceInfo::new("tiktok:vi_male", "Server Hub - TikTok Nam", "vi-VN"),
                VoiceInfo::new("tiktok:BV074_streaming", "Server Hub - TikTok Nữ (BV074)", "vi-VN"),
                VoiceInfo::new("tiktok:BV075_streaming", "Server Hub - TikTok Nam (BV075)", "vi-VN"),
                VoiceInfo::new("ngoc_huyen", "Ngọc Huyền (Legacy)", "vi-VN"),
                VoiceInfo::new("thai", "Thái (Legacy)", "vi-VN"),
                VoiceInfo::new("vi-VN-HoaiMyNeural", "Hoài My (Edge Nữ)", "vi-VN"),
                VoiceInfo::new("vi-VN-NamMinhNeural", "Nam Minh (Edge Nam)", "vi-VN"),
            ],
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VoiceInfo {
    pub id: String,
    pub name: String,
    pub locale: String,
}

impl Default for VoiceInfo {
    fn default() -> Self {
        Self {
            id: String::new(),
            name: String::new(),
            locale: "vi-VN".to_string(),
        }
    }
}

impl VoiceInfo {
    fn new(id: &str, name: &str, locale: &str) -> Self {
        Self {
            id: id.to_string(),
            name: name.to_string(),
            locale: locale.to_string(),
        }
    }
}

// ============================================================
// SYSTEM CAPABILITIES
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SystemCapabilities {
    pub cpu_logical_cores: usize,
    pub ram_gb: f32,
    pub available_encoders: Vec<String>,
    pub ffmpeg_found: bool,
    pub ffmpeg_version: String,
}

// ============================================================
// RENDER PROGRESS
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RenderProgress {
    pub job_id: String,
    pub current_step: usize,
    pub total_steps: usize,
    pub percent: f32,
    pub phase: String,
    pub message: String,
}

// ============================================================
// AI MODELS
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScriptGenerationRequest {
    pub prompt: String,
    pub provider: String,
    pub model: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GeneratedScene {
    pub narration_text: String,
    pub image_prompt: String,
    pub suggested_zoom: [f32; 2],
}

// ============================================================
// CROP TOOL
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CropRect {
    pub x: u32,
    pub y: u32,
    pub width: u32,
    pub height: u32,
}

// ============================================================
// STORY MODELS
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StoryContext {
    pub story_title: String,
    pub current_chapter: u32,
    pub summary_so_far: String,
    pub characters: Vec<CharacterMemory>,
    pub world_notes: String,
}

impl Default for StoryContext {
    fn default() -> Self {
        Self {
            story_title: String::new(),
            current_chapter: 1,
            summary_so_far: String::new(),
            characters: Vec::new(),
            world_notes: String::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CharacterMemory {
    pub name: String,
    pub aliases: Vec<String>,
    pub gender: String,
    pub role: String,
    pub appearance: String,
    pub speech_style: String,
    pub description: String,
}

// ============================================================
// JOB MODELS
// ============================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Job {
    pub id: String,
    pub job_type: String,
    #[serde(rename = "type", default, skip_serializing_if = "Option::is_none")]
    pub event_type: Option<String>,
    pub status: String,
    pub progress: f32,
    pub message: String,
    pub created_at: u64,
    pub completed_at: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub progress_detail: Option<serde_json::Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub result: Option<serde_json::Value>,
}

impl Job {
    pub fn new(id: String, job_type: String, message: String) -> Self {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        Self {
            id,
            job_type: job_type.clone(),
            event_type: Some(job_type),
            status: "running".to_string(),
            progress: 0.0,
            message,
            created_at: now,
            completed_at: None,
            progress_detail: None,
            result: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ApiResponse<T: Serialize> {
    pub ok: bool,
    pub data: Option<T>,
    pub error: Option<String>,
}

impl<T: Serialize> ApiResponse<T> {
    pub fn success(data: T) -> Self {
        Self {
            ok: true,
            data: Some(data),
            error: None,
        }
    }

    pub fn error(msg: &str) -> Self {
        Self {
            ok: false,
            data: None,
            error: Some(msg.to_string()),
        }
    }
}

#[cfg(test)]
mod ai_settings_tests {
    use super::*;

    #[test]
    fn legacy_scene_without_processing_error_deserializes() {
        let old = serde_json::json!({"id":"s1","image_path":"a.png","narration_text":"","duration_sec":3.0,"zoom_center":[0.5,0.5],"base_zoom":1.0,"pipeline_state":null});
        let scene: Scene = serde_json::from_value(old).unwrap();
        assert!(scene.processing_error.is_none());
    }

    #[test]
    fn old_project_keeps_story_link_and_gets_context_default() {
        let mut value = serde_json::to_value(Project::default()).unwrap();
        value.as_object_mut().unwrap().remove("session_window_size");
        value["story_id"] = serde_json::json!("story-1");
        let project: Project = serde_json::from_value(value).unwrap();
        assert_eq!(project.story_id.as_deref(), Some("story-1"));
        assert_eq!(project.session_window_size, 10);
    }

    /// Payload y hệt những gì FE gửi từ handleSaveAISettings — cố tình THIẾU
    /// preset / prompt_versions / narration_pipeline. Trước khi có
    /// #[serde(default)] ở container, payload này làm save fail âm thầm
    /// (provider/tier tạo xong mở lại mất).
    #[test]
    fn test_ai_settings_accepts_partial_frontend_payload() {
        let payload = serde_json::json!({
            "engine_mode": "provider",
            "provider_name": "OpenAI",
            "provider": "openai_compatible",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-test",
            "transport_override": "auto",
            "auto_fallback": true,
            "fallback_model": "",
            "reviewer_max_chars": 180,
            "providers": [
                { "id": "local_qwen", "name": "Qwen", "base_url": "http://localhost:8000/v1", "api_key": "", "enabled": true }
            ],
            "memory_rag": { "top_k": 24 },
            "models": { "main_model": "gpt-4o" },
            "narration_engine_v2": {
                "batch_size": 5,
                "analyst_timeout_secs": 180,
                "max_script_chars": 180,
                "analyst": { "tiers": [ { "provider_id": "local_qwen", "model": "qwen-vl" } ] }
            }
        });

        let ai: AiSettings = serde_json::from_value(payload)
            .expect("Payload thiếu preset/prompt_versions phải vẫn parse được");

        assert_eq!(ai.providers.len(), 1);
        assert_eq!(ai.providers[0].id, "local_qwen");
        assert!(ai.providers[0].enabled);
        assert_eq!(ai.narration_engine_v2.analyst.tiers[0].model, "qwen-vl");
        // Trường thiếu lấy giá trị Default của struct (preset mặc định "agent")
        assert_eq!(ai.preset, "agent");
    }

    #[test]
    fn test_ai_settings_empty_object_uses_defaults() {
        let ai: AiSettings = serde_json::from_value(serde_json::json!({}))
            .expect("Object rỗng phải parse được nhờ serde(default)");
        assert!(ai.providers.is_empty());
    }

    /// Settings.json CŨ chứa key đã bị xóa (enabled / max_sweep_rounds trong
    /// narration_engine_v2) — unknown field phải được bỏ qua, không fail.
    #[test]
    fn test_ai_settings_tolerates_removed_legacy_keys() {
        let legacy = serde_json::json!({
            "narration_engine_v2": {
                "enabled": true,
                "max_sweep_rounds": 2,
                "batch_size": 4,
                "narrator_timeout_secs": 120,
                "narrator": { "tiers": [ { "provider_id": "old", "model": "old-writer" } ] }
            },
            "preset": "agent"
        });
        let ai: AiSettings = serde_json::from_value(legacy).expect("Key cũ phải bỏ qua được");
        assert_eq!(ai.narration_engine_v2.batch_size, 4);
        let saved = serde_json::to_value(&ai.narration_engine_v2).unwrap();
        assert!(saved.get("narrator").is_none());
        assert!(saved.get("narrator_timeout_secs").is_none());
    }

    #[test]
    fn global_settings_missing_top_level_key_uses_default() {
        let settings: GlobalSettings = serde_json::from_value(serde_json::json!({
            "ai": { "batch_size": 4 }
        }))
        .expect("Thiếu key top-level phải dùng Default, không reset cả file");
        assert!(settings.recent_files.is_empty());
        assert!(!settings.render_profile.tts.engine.is_empty());
    }
}

