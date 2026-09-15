import { invoke } from "@tauri-apps/api/core";

// ============================================================
// TYPE DEFINITIONS (matching Rust models)
// ============================================================

export interface RenderSettings {
  out_w: number;
  out_h: number;
  fps: number;
  aspect_ratio: string;
  zoom_delta_max: number;
  zoom_speed: number;
  auto_zoom_enabled: boolean;
  default_silence_sec: number;
  master_volume: number;
  draft_mode: boolean;
}

export interface Scene {
  id: string;
  image_path: string;
  narration_text: string;
  audio_path?: string;
  duration_sec: number;
  zoom_center: [number, number];
  base_zoom: number;
  pipeline_state?: PipelineState;
}

export interface PipelineState {
  tts?: TtsState;
  sync?: SyncState;
  narration?: NarrationState;
}

export interface TtsState {
  audio_path: string;
  duration_sec: number;
  hash: string;
}

export interface SyncState {
  render_hash: string;
  segment_path?: string;
}

export interface NarrationState {
  text: string;
  provider: string;
  model: string;
  generated_at: number;
}

export interface Chapter {
  id: string;
  chapter_number: number;
  title: string;
  scenes: Scene[];
}

export interface Project {
  version: string;
  project_id: string;
  title: string;
  story_id?: string | null;
  story_arc_name?: string | null;
  created_at: number;
  updated_at: number;
  settings: RenderSettings;
  chapters: Chapter[];
}

export interface GlobalSettings {
  recent_files: string[];
  ai: AiSettings;
  system: SystemSettings;
  render_profile: RenderProfile;
  vbee_tts: VbeeTtsSettings;
}

export interface AiSettings {
  provider: string;
  engine_mode: string;
  provider_name: string;
  base_url: string;
  api_key: string;
  transport_override: string;
  preset: string;
  auto_fallback: boolean;
  fallback_model: string;
  reviewer_max_chars: number;
  memory_rag: MemoryRagSettings;
  narration_pipeline: NarrationPipelineSettings;
  narration_engine_v3: NarrationEngineV3;
  prompt_versions: PromptVersions;
  models: AiModels;
}

export interface MemoryRagSettings {
  enabled: boolean;
  mode: string;
  top_k: number;
  prefer_recent_frames: boolean;
}

export interface NarrationPipelineSettings {
  executor: string;
  frame_concurrency: number;
  browser_visible: boolean;
  stage_pools: StagePools;
}

export interface StagePools {
  vision: StagePool;
  summary: StagePool;
  context: StagePool;
  writer: StagePool;
  final_check: StagePool;
  repair: StagePool;
}

export interface StagePool {
  model: string;
  provider: string;
  pool_key: string;
  profile: string;
}

export interface NarrationEngineV3 {
  executor: string;
  critic_threshold: number;
  critic_rounds: number;
  vision_images_per_call: number;
  rag: RagV3Settings;
  call_profiles: CallProfiles;
}

export interface RagV3Settings {
  enabled: boolean;
  top_k: number;
  deep_top_k: number;
  per_scene: boolean;
}

export interface CallProfiles {
  scene_plan: CallProfile;
  vision: CallProfile;
  summary: CallProfile;
  writer: CallProfile;
  critic: CallProfile;
  repair: CallProfile;
  logic: CallProfile;
}

export interface CallProfile {
  backend: string;
  model: string;
  temperature: number;
  max_tokens: number;
  fallback: string[];
}

export interface PromptVersions {
  analysis: string;
  narrator: string;
  output: string;
}

export interface AiModels {
  main_model: string;
  fallback_model?: string;
  crop_model?: string;
  embedding: string;
}

export interface SystemSettings {
  hardware: HardwareSettings;
}

export interface HardwareSettings {
  ffmpeg_bin: string;
  ffprobe_bin: string;
  encoder: string;
  extra_args: string[];
}

export interface RenderProfile {
  tts: TtsProfile;
  audio: AudioProfile;
  animation: AnimationProfile;
  background: BackgroundProfile;
  transition: TransitionProfile;
  logo: LogoProfile;
  output: OutputProfile;
  subtitle: SubtitleProfile;
  aspect: AspectProfile;
  intro_outro: IntroOutroProfile;
  bgm: BgmProfile;
  midroll: any[];
  playback: PlaybackProfile;
  draft_mode: boolean;
}

export interface TtsProfile {
  engine: string;
  voice_id: string;
  ref_audio_path: string;
  ref_text: string;
  omnivoice_num_step?: number;
  omnivoice_guidance_scale?: number;
}

export interface AudioProfile {
  frame_silence_seconds: number;
  master_volume: number;
}

export interface AnimationProfile {
  auto_zoom_enabled: boolean;
  zoom_delta_max: number;
  zoom_speed: number;
}

export interface BackgroundProfile {
  mode: string;
  blur_luma: number;
  blur_chroma: number;
  color: string;
  image_path: string;
}

export interface TransitionProfile {
  type: string;
  duration: number;
}

export interface LogoProfile {
  enabled: boolean;
  file_path: string;
  position: string;
  margin_px: number;
  max_width_pct: number;
}

export interface OutputProfile {
  resolution: string;
  fps: number;
  quality_preset: string;
}

export interface SubtitleProfile {
  enabled: boolean;
  font: string;
  size: number;
  color: string;
  stroke: boolean;
  position: string;
}

export interface AspectProfile {
  ratio: string;
}

export interface IntroOutroProfile {
  intro_path: string;
  outro_path: string;
}

export interface BgmProfile {
  file_path: string;
  volume: number;
  ducking: boolean;
}

export interface PlaybackProfile {
  speed: number;
}

export interface VbeeTtsSettings {
  url: string;
  api_key: string;
  voices: VoiceInfo[];
}

export interface VoiceInfo {
  id: string;
  name: string;
  locale: string;
}

export interface SystemCapabilities {
  cpu_logical_cores: number;
  ram_gb: number;
  available_encoders: string[];
  ffmpeg_found: boolean;
  ffmpeg_version: string;
}

export interface RenderProgress {
  job_id: string;
  current_step: number;
  total_steps: number;
  percent: number;
  phase: string;
  message: string;
}

export interface ScriptGenerationRequest {
  prompt: string;
  provider: string;
  model: string;
}

export interface GeneratedScene {
  narration_text: string;
  image_prompt: string;
  suggested_zoom: [number, number];
}

export interface StoryContext {
  story_title: string;
  current_chapter: number;
  summary_so_far: string;
  characters: CharacterMemory[];
  world_notes: string;
}

export interface CharacterMemory {
  name: string;
  aliases: string[];
  gender: string;
  role: string;
  appearance: string;
  speech_style: string;
  description: string;
}

export interface CropRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface StorySummary {
  id: string;
  name: string;
  summary: string;
  created_at: number;
  updated_at: number;
}

export interface StoryProfile {
  id: string;
  name: string;
  summary: string;
  tone: string;
  style_guide: string;
  created_at: number;
  updated_at: number;
}

export interface CharacterProfile {
  id: string;
  story_id: string;
  canonical_name: string;
  aliases: string[];
  gender: string;
  role: string;
  appearance: string;
  speech_style: string;
  description: string;
}

export interface LoreDoc {
  id: string;
  story_id: string;
  doc_type: string;
  title: string;
  content: string;
  tags: string[];
  priority: number;
}

export interface MemoryNote {
  id: string;
  content: string;
  category: string;
  tags: string[];
  created_at: number;
  updated_at: number;
}

// ============================================================
// TAURI API CLIENT
// ============================================================

export const tauriApi = {
  // System
  getSystemCapabilities: () => invoke<SystemCapabilities>("get_system_capabilities"),

  // Settings
  getSettings: () => invoke<GlobalSettings>("get_settings"),
  saveSettings: (settings: GlobalSettings) => invoke<void>("save_settings", { settings }),
  getRenderProfile: () => invoke<RenderProfile>("get_render_profile"),
  saveRenderProfile: (profile: RenderProfile) => invoke<void>("save_render_profile", { profile }),
  getRecentFiles: () => invoke<string[]>("get_recent_files"),

  // Project
  newProject: (title: string, storyId?: string | null, storyArcName?: string | null) =>
    invoke<Project>("new_project", { title, storyId: storyId ?? null, storyArcName: storyArcName ?? null }),
  setProjectStoryArc: (storyId?: string | null, storyArcName?: string | null) =>
    invoke<Project>("set_project_story_arc", { storyId: storyId ?? null, storyArcName: storyArcName ?? null }),
  loadProject: (path: string) => invoke<Project>("load_project", { path }),
  saveProject: (pathOverride?: string) => invoke<string>("save_project", { pathOverride }),
  closeProject: () => invoke<void>("close_project"),
  undoProject: () => invoke<Project | null>("undo_project"),
  redoProject: () => invoke<Project | null>("redo_project"),
  getCurrentProject: () => invoke<Project | null>("get_current_project"),

  // Scene
  addScene: (chapterIdx: number, scene: Scene) =>
    invoke<Project>("add_scene", { chapterIdx, scene }),
  updateScene: (chapterIdx: number, sceneIdx: number, scene: Scene) =>
    invoke<Project>("update_scene", { chapterIdx, sceneIdx, scene }),
  removeScene: (chapterIdx: number, sceneIdx: number) =>
    invoke<Project>("remove_scene", { chapterIdx, sceneIdx }),
  reorderScenes: (chapterIdx: number, fromIdx: number, toIdx: number) =>
    invoke<Project>("reorder_scenes", { chapterIdx, fromIdx, toIdx }),

  // AI
  getStoryContext: () => invoke<StoryContext>("get_story_context"),
  updateStoryContext: (ctx: StoryContext) => invoke<void>("update_story_context", { ctx }),
  generateScript: (req: ScriptGenerationRequest) =>
    invoke<GeneratedScene[]>("generate_script", { req }),

  // Image
  downloadImage: (url: string, outputPath: string) =>
    invoke<void>("download_image", { url, outputPath }),
  cropImage: (inputPath: string, x: number, y: number, width: number, height: number, outputPath: string) =>
    invoke<void>("crop_image", { inputPath, x, y, width, height, outputPath }),
  getImageDimensions: (inputPath: string) =>
    invoke<[number, number]>("get_image_dimensions", { inputPath }),

  // TTS
  synthesizeTts: (text: string, outputPath: string) =>
    invoke<void>("synthesize_tts", { text, outputPath }),
  getAudioDuration: (audioPath: string) =>
    invoke<number>("get_audio_duration", { audioPath }),

  // Render
  renderProject: (project: Project, outputDir: string, finalMp4: string) =>
    invoke<void>("render_project", { project, outputDir, finalMp4 }),

  // Import
  importImages: (chapterIdx: number, paths: string[]) =>
    invoke<Project>("import_images", { chapterIdx, paths }),
  importText: (chapterIdx: number, texts: string[]) =>
    invoke<Project>("import_text", { chapterIdx, texts }),
  clearAllScenes: (chapterIdx: number) =>
    invoke<Project>("clear_all_scenes", { chapterIdx }),

  // Story DB
  listStories: () => invoke<StorySummary[]>("list_stories"),
  createStory: (name: string) => invoke<StorySummary>("create_story", { name }),
  deleteStory: (storyId: string) => invoke<void>("delete_story", { storyId }),
  getStoryProfile: (storyId: string) => invoke<StoryProfile>("get_story_profile", { storyId }),
  updateStoryProfile: (storyId: string, name: string, summary: string, tone: string, styleGuide: string) =>
    invoke<void>("update_story_profile", { storyId, name, summary, tone, styleGuide }),

  // Characters
  listCharacters: (storyId: string) => invoke<CharacterProfile[]>("list_characters", { storyId }),
  createCharacter: (storyId: string, name: string, gender: string, role: string, appearance: string, speechStyle: string, description: string) =>
    invoke<CharacterProfile>("create_character", { storyId, name, gender, role, appearance, speechStyle, description }),
  updateCharacter: (charId: string, name: string, gender: string, role: string, appearance: string, speechStyle: string, description: string) =>
    invoke<void>("update_character", { charId, name, gender, role, appearance, speechStyle, description }),
  deleteCharacter: (charId: string) => invoke<void>("delete_character", { charId }),

  // Lore Docs
  listLoreDocs: (storyId: string) => invoke<LoreDoc[]>("list_lore_docs", { storyId }),
  createLoreDoc: (storyId: string, docType: string, title: string, content: string, tags: string[], priority: number) =>
    invoke<LoreDoc>("create_lore_doc", { storyId, docType, title, content, tags, priority }),
  deleteLoreDoc: (docId: string) => invoke<void>("delete_lore_doc", { docId }),

  // Memory RAG
  listMemories: () => invoke<MemoryNote[]>("list_memories"),
  addMemory: (content: string, category: string, tags: string[]) =>
    invoke<MemoryNote>("add_memory", { content, category, tags }),
  updateMemory: (memId: string, content: string, category: string, tags: string[]) =>
    invoke<void>("update_memory", { memId, content, category, tags }),
  deleteMemory: (memId: string) => invoke<void>("delete_memory", { memId }),
  clearMemories: () => invoke<void>("clear_memories"),

  // TTS Helpers
  getTtsVoices: (engine: string) => invoke<[string, string][]>("get_tts_voices", { engine }),
  preprocessTtsText: (text: string) => invoke<string>("preprocess_tts_text", { text }),

  // FFmpeg Helpers
  detectFfmpegEncoder: (ffmpegBin: string, preferred: string) =>
    invoke<string>("detect_ffmpeg_encoder", { ffmpegBin, preferred }),
  probeAudioDuration: (ffprobeBin: string, audioPath: string) =>
    invoke<number>("probe_audio_duration", { ffprobeBin, audioPath }),
  probeImageDimensions: (ffmpegBin: string, imagePath: string) =>
    invoke<[number, number] | null>("probe_image_dimensions", { ffmpegBin, imagePath }),
  ensureStaticDraftFrame: (
    imagePath: string,
    projectRoot: string,
    aspectRatio?: string,
    draftMode?: boolean,
    flipHorizontal?: boolean,
  ) =>
    invoke<string>("ensure_static_draft_frame", {
      imagePath,
      projectRoot,
      aspectRatio,
      draftMode,
      flipHorizontal,
    }),

  // System
  openInExplorer: (path: string) => invoke<void>("open_in_explorer", { path }),

  // CapCut Bridge
  exportCapCutDraft: (request: CapCutExportRequest) =>
    invoke<CapCutExportResult>("export_capcut_draft", { request }),
  openCapCutApp: () => invoke<void>("open_capcut_app"),
  checkCapCutInstalled: () => invoke<boolean>("check_capcut_installed"),
};

export interface CapCutSceneInput {
  image_path: string;
  audio_path?: string;
  narration_text?: string;
  duration_sec?: number;
}

export interface CapCutExportRequest {
  project_name: string;
  scenes: CapCutSceneInput[];
  width?: number;
  height?: number;
  fps?: number;
  flip_horizontal?: boolean;
}

export interface CapCutExportResult {
  draft_id: string;
  draft_name: string;
  draft_folder: string;
  total_scenes: number;
  total_duration_sec: number;
  capcut_installed: boolean;
  capcut_exe_path?: string;
}
