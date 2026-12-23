import type { JobEvent } from "../../hooks/useEventStream";
import type { ApiResponse } from "../../api/types";

export type { ApiResponse };


export type FrameSyncState = {
  text_hash?: string;
  audio_hash?: string;
  audio_path?: string;
  audio_stale?: boolean;
  audio_missing?: boolean;
  image_hash?: string;
  image_stale?: boolean;
  video_stale?: boolean;
  segment_path?: string;
  segment_valid?: boolean;
  render_hash?: string;
  has_text?: boolean;
  has_audio?: boolean;
  has_media?: boolean;
  ready_to_render?: boolean;
};

export type PipelineState = {
  status?: string;
  stage?: string;
  pipeline_version?: string;
  error?: string;
  caption?: string;
  retrieved_context_count?: number;
  needs_review?: boolean;
  warnings?: string[];
  render_zoom?: { center_x: number; center_y: number } | null;
  tts?: {
    audio_path?: string;
    engine?: string;
    voice?: string;
    source_hash?: string;
    settings_hash?: string;
  };
  sync?: FrameSyncState;
  composition_mode?: string | null;
  writer_confidence?: string | null;
  narration_text?: string | null;
  narration?: { prompt_version: string; text: string } | null;
  // Phase 1 scene-beat: when this frame is part of a scene chunk, the
  // pipeline persists the chunk's purpose / emotion / primary flag so
  // the editor can render a "merged into beat" indicator.
  scene_chunk?: {
    purpose?: string;
    emotion?: string;
    primary_beat?: boolean;
    primary_frame_index?: number;
    chunk_size?: number;
  } | null;
  // Phase 5 prosody hint produced by Pool_X.
  prosody?: {
    rate?: string;
    pitch?: string;
    pre_silence_ms?: number;
    post_silence_ms?: number;
    emphasis?: string[];
  } | null;
};

export type Frame = {
  id: number;
  index: number;
  scene_id?: string;
  image: string | null;
  video_reup: string | null;
  text: string;
  text_export: string;
  pipeline_state: PipelineState;
  sync_status?: FrameSyncState;
};

export type ProjectSummary = {
  project_id?: string;
  name: string;
  path: string | null;
  has_project: boolean;
  frame_count: number;
  dirty: boolean;
  can_undo?: boolean;
  can_redo?: boolean;
  story_id?: string | null;
  story_arc_name?: string | null;
  tts?: {
    combined?: {
      audio_path?: string;
      char_count?: number;
      truncated?: boolean;
      engine?: string;
      voice?: string;
    };
  };
};

export type ToolItem = {
  id: string;
  title: string;
  kind: string;
};

/**
 * Khớp MemoryRagSettings trong src-tauri/src/models.rs (serde-defaulted).
 * Phải giữ đủ field để normalize/save không reset cấu hình người dùng.
 */
export type MemoryRagSettings = {
  enabled: boolean;
  mode: string;
  top_k: number;
  prefer_recent_frames: boolean;
};

/**
 * Khớp AiModels trong src-tauri/src/models.rs. fallback_model + embedding
 * từng bị normalize bỏ mất -> mỗi lần Save bị serde(default) ghi đè.
 */
export type AIModelRoles = {
  main_model: string;
  fallback_model: string;
  embedding: string;
};

export type NarrationCallProfile = {
  backend: string;
  model: string;
  temperature: number;
  max_tokens: number;
  fallback: string[];
};

export type NarrationCallSite = "vision" | "logic" | "writer" | "critic" | "repair";

export type NarrationEngineV3Settings = {
  executor: string;
  critic_threshold: number;
  critic_rounds: number;
  vision_images_per_call: number;
  rag: Record<string, unknown>;
  call_profiles: Record<string, NarrationCallProfile>;
};

export type AISettings = {
  provider: string;
  engine_mode: string;
  provider_name: string;
  base_url: string;
  api_key: string;
  transport_override: string;
  auto_fallback: boolean;
  fallback_model: string;
  reviewer_max_chars: number;
  providers: AiProvider[];
  memory_rag: MemoryRagSettings;
  models: AIModelRoles;
  narration_engine_v2: NarrationEngineV2Settings;
  narration_engine_v3: NarrationEngineV3Settings;
  transport_profile?: string;
  transport_profile_label?: string;
  transport_profile_note?: string;
};

/** Một nhà cung cấp OpenAI-compatible trong registry đa provider. */
export type AiProvider = {
  id: string;
  name: string;
  base_url: string;
  api_key: string;
  enabled: boolean;
};

/** Một tầng fallback của Narration V2 (tier 0 = primary). */
export type NarrationTierV2 = {
  /** Trỏ vào AiProvider.id; rỗng = dùng provider chính (top-level). */
  provider_id: string;
  model: string;
};

export type RenderOptionsV2 = {
  clean_prose: boolean;
  drop_generic_lead: boolean;
  label_quote: boolean;
  fill_missing_ocr: boolean;
  smooth_subject: boolean;
  drop_redundant_label: boolean;
  relabel_on_speaker_change: boolean;
  strip_color_appearance: boolean;
  budget: boolean;
  empty_frame: boolean;
};

export type NarrationEngineV2Settings = {
  batch_size: number;
  analyst_timeout_secs: number;
  max_script_chars: number;
  analyst: { tiers: NarrationTierV2[] };
  writer: { tiers: NarrationTierV2[] };
  qc: { tiers: NarrationTierV2[] };
  recap: { tiers: NarrationTierV2[] };
  review_policy: "always" | "conditional" | "off";
  beats_batch_size: number;
  vision_sheet: boolean;
  opencode_sheet_size?: number;
  opencode_model_source: "external" | "app" | "codex";
  chars_per_sec: number;
  render_options: RenderOptionsV2;
};

export type AIModelCatalog = {
  models: string[];
  count: number;
  transport_profile?: string;
  transport_profile_label?: string;
  transport_profile_note?: string;
};

export type AISettingsTestItem = {
  ok: boolean;
  model?: string;
  message: string;
};

export type AISettingsTestResult = {
  connection: {
    ok: boolean;
    message: string;
  };
  roles: {
    main_model: AISettingsTestItem;
  };
  all_ok: boolean;
  transport_profile?: string;
  transport_profile_label?: string;
  transport_profile_note?: string;
};

export type FrameContextMenuState = {
  x: number;
  y: number;
  frameIndex: number;
  canProcess: boolean;
  canDelete: boolean;
};


export type EditorWorkspaceProps = {
  onBack?: () => void;
  onOpenDownload: () => void;
  onOpenCrop: () => void;
  onOpenMergeVideos: () => void;
  refreshToken?: number;
};


export type JobFramePatch = {
  rowIndex: number;
  patch: Partial<Frame>;
};

export type TrackedJobEvent = JobEvent | null;
