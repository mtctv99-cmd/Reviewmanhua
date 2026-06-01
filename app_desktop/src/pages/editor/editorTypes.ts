import type { JobEvent } from "../../hooks/useEventStream";

export type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};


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
  image: string | null;
  video_reup: string | null;
  text: string;
  text_export: string;
  pipeline_state: PipelineState;
  sync_status?: FrameSyncState;
};

export type ProjectSummary = {
  name: string;
  path: string | null;
  has_project: boolean;
  frame_count: number;
  dirty: boolean;
  can_undo?: boolean;
  can_redo?: boolean;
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

export type MemoryRagSettings = {
  top_k: number;
};

export type AIModelRoles = {
  main_model: string;
  crop_model: string;
};

/**
 * Per-site call profile stored in
 * ``ai/settings_json.narration_engine_v3.call_profiles[site]``.
 *
 * ``model`` empty = "Dùng Model chính" (the runtime ``main_model`` is
 * used as the fallback inside the backend adapter). The other fields
 * are read by the resolver but the modal currently only edits ``model``.
 */
export type NarrationCallProfile = {
  backend: string;
  model: string;
  temperature: number;
  max_tokens: number;
  fallback: string[];
};

export type NarrationCallSite =
  | "scene_plan"
  | "vision"
  | "writer"
  | "critic"
  | "repair";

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
  memory_rag: MemoryRagSettings;
  models: AIModelRoles;
  narration_engine_v3: NarrationEngineV3Settings;
  transport_profile?: string;
  transport_profile_label?: string;
  transport_profile_note?: string;
};

/**
 * One Copilot account row shown in the AI settings modal.
 *
 * The renderer keeps the password the user just typed in ``password`` so it
 * can be re-sent to the backend on save. Once persisted, the backend never
 * echoes the plaintext password back — only ``has_password`` — so a
 * round-trip leaves ``password`` empty until the user retypes it.
 */
export type CopilotAccount = {
  id: string;
  label: string;
  email: string;
  password: string;
  has_password: boolean;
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
    crop_model: AISettingsTestItem;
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
  hasCropSession: boolean;
  refreshToken?: number;
};

export type FramePatchPayload = Record<string, unknown>;

export type JobFramePatch = {
  rowIndex: number;
  patch: Partial<Frame>;
};

export type TrackedJobEvent = JobEvent | null;
