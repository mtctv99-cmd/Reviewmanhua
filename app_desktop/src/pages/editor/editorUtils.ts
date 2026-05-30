import type { JobEvent } from "../../hooks/useEventStream";
import type {
  AISettings,
  Frame,
  JobFramePatch,
  MemoryRagSettings,
  NarrationCallProfile,
  NarrationCallSite,
  NarrationEngineV3Settings,
  PipelineState,
  RibbonTab,
  ToolItem,
} from "./editorTypes";

export const STATUS_IDLE = "Sẵn sàng";

export const RIBBON_TAB_LABELS: Record<RibbonTab, string> = {
  home: "Trang chủ",
  import: "Nhập liệu",
  tool: "Công cụ",
  settings: "Cài đặt",
};

export const TOOL_TITLE_FALLBACK: Record<string, string> = {
  "ai-settings": "Cài đặt AI",
  "download-images": "Tải ảnh chương",
  "crop-images": "Cắt ảnh ghép",
  tts: "TTS (giọng đọc)",
};

export function toolTitle(tool: ToolItem): string {
  return tool.title || TOOL_TITLE_FALLBACK[tool.id] || tool.id;
}

export function resolveToolTitle(toolId: string, toolsList: ToolItem[]): string {
  return toolsList.find((t) => t.id === toolId)?.title || TOOL_TITLE_FALLBACK[toolId] || toolId;
}

/**
 * Default ``narration_engine_v3.call_profiles`` mirroring the backend's
 * ``_DEFAULT_PROFILES`` in ``app_backend/narration/ai/settings_resolver.py``.
 *
 * ``model: ""`` = "Dùng Model chính" — the runtime main_model fills in via
 * the adapter's default_model fallback. Vision sticks on Copilot by
 * default; the others go through the OpenAI-compatible provider.
 */
export const DEFAULT_CALL_PROFILES: Record<NarrationCallSite, NarrationCallProfile> = {
  scene_plan: { backend: "provider", model: "", temperature: 0.2, max_tokens: 1200, fallback: ["copilot"] },
  vision: { backend: "copilot", model: "copilot", temperature: 0.3, max_tokens: 1500, fallback: ["provider"] },
  writer: { backend: "provider", model: "", temperature: 0.55, max_tokens: 600, fallback: ["copilot"] },
  critic: { backend: "provider", model: "", temperature: 0.0, max_tokens: 400, fallback: [] },
  repair: { backend: "provider", model: "", temperature: 0.5, max_tokens: 400, fallback: ["copilot"] },
};

export const EMPTY_NARRATION_ENGINE_V3: NarrationEngineV3Settings = {
  executor: "",
  critic_threshold: 7.0,
  critic_rounds: 3,
  vision_images_per_call: 5,
  rag: { enabled: true, top_k: 6, deep_top_k: 10, per_scene: true },
  call_profiles: { ...DEFAULT_CALL_PROFILES },
};

export const EMPTY_AI_SETTINGS: AISettings = {
  provider: "openai_compatible",
  engine_mode: "copilot",
  provider_name: "Tương thích OpenAI",
  base_url: "https://api.openai.com/v1",
  api_key: "",
  transport_override: "auto",
  auto_fallback: true,
  fallback_model: "",
  reviewer_max_chars: 180,
  memory_rag: {
    top_k: 5,
  },
  models: {
    main_model: "gpt-5.4",
    crop_model: "gpt-5-mini",
  },
  narration_engine_v3: {
    ...EMPTY_NARRATION_ENGINE_V3,
    call_profiles: { ...DEFAULT_CALL_PROFILES },
  },
};

export const TRANSPORT_OVERRIDE_OPTIONS = [
  { value: "auto", label: "Auto - tự nhận diện" },
  { value: "openai_compatible", label: "OpenAI-compatible" },
  { value: "gemini_native", label: "Google Gemini native" },
  { value: "ollama", label: "Ollama" },
] as const;

export function getTransportOverrideLabel(value: string | undefined | null): string {
  const normalized = (value ?? "").trim() || "auto";
  return TRANSPORT_OVERRIDE_OPTIONS.find((item) => item.value === normalized)?.label || normalized;
}

export function describeDetectedTransport(
  profile?: string,
  label?: string,
  note?: string,
): string | null {
  const parts: string[] = [];
  if ((label ?? "").trim()) {
    parts.push((label ?? "").trim());
  } else if ((profile ?? "").trim()) {
    parts.push(getTransportOverrideLabel(profile));
  }
  if ((profile ?? "").trim()) {
    parts.push(`(${(profile ?? "").trim()})`);
  }
  if ((note ?? "").trim()) {
    parts.push((note ?? "").trim());
  }
  return parts.length > 0 ? parts.join(" - ") : null;
}

export function clampReviewerMaxChars(n: number): number {
  if (!Number.isFinite(n)) return EMPTY_AI_SETTINGS.reviewer_max_chars;
  return Math.min(600, Math.max(20, Math.round(n)));
}

export const REVIEWER_CHAR_PRESETS = [120, 180, 240, 300, 400] as const;

export function normalizeMemoryRagSettings(value?: Partial<MemoryRagSettings> | null): MemoryRagSettings {
  const topK = typeof value?.top_k === "number" && Number.isFinite(value.top_k)
    ? Math.min(12, Math.max(1, Math.round(value?.top_k ?? 5)))
    : EMPTY_AI_SETTINGS.memory_rag.top_k;
  return {
    top_k: topK,
  };
}

export function normalizeAISettings(value?: Partial<AISettings> | null): AISettings {
  const models: Record<string, unknown> = (value?.models ?? {}) as Record<string, unknown>;

  const hasKey = (key: string) => Object.prototype.hasOwnProperty.call(models, key);
  const resolveModel = (keys: string[], fallback: string) => {
    const sawAny = keys.some(hasKey);
    for (const key of keys) {
      const raw = models[key];
      const normalized = typeof raw === "string" ? raw.trim() : "";
      if (normalized) return normalized;
    }
    return sawAny ? "" : fallback;
  };

  const mainModel = resolveModel(
    [
      "main_model",
      "narration_writer",
      "narrator",
      "chapter_writer",
      "final_text",
      "vision",
      "vision_facts",
      "vision_analyzer",
    ],
    EMPTY_AI_SETTINGS.models.main_model,
  );
  const cropModel = resolveModel(["crop_model", "crop_vision", "crop_agent"], EMPTY_AI_SETTINGS.models.crop_model);

  return {
    provider: value?.provider?.trim() || EMPTY_AI_SETTINGS.provider,
    engine_mode:
      ((value?.engine_mode ?? "").trim().toLowerCase() === "provider"
        ? "provider"
        : "copilot"),
    provider_name: value?.provider_name?.trim() || EMPTY_AI_SETTINGS.provider_name,
    base_url: value?.base_url?.trim() || EMPTY_AI_SETTINGS.base_url,
    api_key: value?.api_key ?? "",
    transport_override: value?.transport_override?.trim() || EMPTY_AI_SETTINGS.transport_override,
    auto_fallback: value?.auto_fallback ?? EMPTY_AI_SETTINGS.auto_fallback,
    fallback_model: value?.fallback_model?.trim() || EMPTY_AI_SETTINGS.fallback_model,
    reviewer_max_chars: clampReviewerMaxChars(
      value?.reviewer_max_chars ?? EMPTY_AI_SETTINGS.reviewer_max_chars,
    ),
    memory_rag: normalizeMemoryRagSettings(value?.memory_rag),
    models: {
      main_model: mainModel,
      crop_model: cropModel,
    },
    narration_engine_v3: normalizeNarrationEngineV3(value?.narration_engine_v3),
    transport_profile: value?.transport_profile?.trim(),
    transport_profile_label: value?.transport_profile_label?.trim(),
    transport_profile_note: value?.transport_profile_note?.trim(),
  };
}

/**
 * Normalize a single call profile, filling in defaults from the matching
 * site in DEFAULT_CALL_PROFILES so every required field is present even
 * when settings.json predates this block.
 */
function normalizeCallProfile(
  site: NarrationCallSite,
  raw: Partial<NarrationCallProfile> | undefined,
): NarrationCallProfile {
  const base = DEFAULT_CALL_PROFILES[site];
  const fallback = Array.isArray(raw?.fallback)
    ? raw!.fallback.map((item) => String(item).trim()).filter((item) => item.length > 0)
    : [...base.fallback];
  const backend = (raw?.backend ?? "").trim() || base.backend;
  const model = typeof raw?.model === "string" ? raw.model.trim() : "";
  const temperature =
    typeof raw?.temperature === "number" && Number.isFinite(raw.temperature)
      ? raw.temperature
      : base.temperature;
  const maxTokens =
    typeof raw?.max_tokens === "number" && Number.isFinite(raw.max_tokens)
      ? Math.max(1, Math.round(raw.max_tokens))
      : base.max_tokens;
  return {
    backend,
    model,
    temperature,
    max_tokens: maxTokens,
    fallback,
  };
}

export function normalizeNarrationEngineV3(
  value?: Partial<NarrationEngineV3Settings> | null,
): NarrationEngineV3Settings {
  const rawProfiles = (value?.call_profiles ?? {}) as Record<
    string,
    Partial<NarrationCallProfile> | undefined
  >;
  const sites: NarrationCallSite[] = ["scene_plan", "vision", "writer", "critic", "repair"];
  const callProfiles: Record<string, NarrationCallProfile> = {};
  for (const site of sites) {
    callProfiles[site] = normalizeCallProfile(site, rawProfiles[site]);
  }
  // Preserve any extra profile keys backend/UI may add later (forward-compat)
  for (const key of Object.keys(rawProfiles)) {
    if (!(key in callProfiles)) {
      callProfiles[key] = normalizeCallProfile(
        // unknown sites get the writer defaults as a neutral baseline
        "writer",
        rawProfiles[key],
      );
    }
  }

  const ragRaw = value?.rag;
  const rag = ragRaw && typeof ragRaw === "object" && !Array.isArray(ragRaw)
    ? (ragRaw as Record<string, unknown>)
    : EMPTY_NARRATION_ENGINE_V3.rag;

  const criticThreshold =
    typeof value?.critic_threshold === "number" && Number.isFinite(value.critic_threshold)
      ? value.critic_threshold
      : EMPTY_NARRATION_ENGINE_V3.critic_threshold;
  const criticRounds =
    typeof value?.critic_rounds === "number" && Number.isFinite(value.critic_rounds)
      ? Math.max(1, Math.round(value.critic_rounds))
      : EMPTY_NARRATION_ENGINE_V3.critic_rounds;
  const visionImages =
    typeof value?.vision_images_per_call === "number" && Number.isFinite(value.vision_images_per_call)
      ? Math.max(1, Math.round(value.vision_images_per_call))
      : EMPTY_NARRATION_ENGINE_V3.vision_images_per_call;

  return {
    executor: typeof value?.executor === "string" ? value.executor : "",
    critic_threshold: criticThreshold,
    critic_rounds: criticRounds,
    vision_images_per_call: visionImages,
    rag,
    call_profiles: callProfiles,
  };
}

export function buildAISettingsTestSignature(value: AISettings): string {
  const normalized = normalizeAISettings(value);
  return JSON.stringify({
    provider_name: normalized.provider_name,
    base_url: normalized.base_url,
    api_key: normalized.api_key.trim(),
    transport_override: normalized.transport_override,
    auto_fallback: normalized.auto_fallback,
    fallback_model: normalized.fallback_model,
    reviewer_max_chars: clampReviewerMaxChars(normalized.reviewer_max_chars),
    memory_rag: normalized.memory_rag,
    models: normalized.models,
  });
}

export function getAISettingsSaveBlockReason(settings: AISettings): string | null {
  const normalized = normalizeAISettings(settings);
  if (!normalized.base_url.trim()) {
    return "Nhập Base URL trước khi lưu cấu hình AI.";
  }
  if (!normalized.models.main_model.trim()) {
    return "Chọn model chính trước khi lưu cấu hình AI.";
  }
  return null;
}


export function findContinueReviewStartIndex(frames: Frame[]): number | null {
  for (let i = 0; i < frames.length; i += 1) {
    const frame = frames[i];
    const hasImage = Boolean((frame.image ?? "").trim());
    if (!hasImage) {
      continue;
    }
    const text = (frame.text ?? "").trim();
    if (text) {
      continue;
    }
    return i;
  }
  return null;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function toFrameIndex(value: unknown): number | null {
  if (typeof value === "number" && Number.isInteger(value) && value >= 0) {
    return value;
  }
  if (typeof value === "string" && value.trim()) {
    const parsed = Number.parseInt(value, 10);
    if (Number.isInteger(parsed) && parsed >= 0) {
      return parsed;
    }
  }
  return null;
}

export function buildFramePatch(payload: Record<string, unknown>): Partial<Frame> | null {
  const patch: Partial<Frame> = {};
  let changed = false;
  const pipelineStatePatch: Partial<PipelineState> = {};
  const payloadPipelineState = isRecord(payload.pipeline_state) ? payload.pipeline_state : null;
  const resolvedText = [
    payload.final_text,
    payload.narration_text,
    payload.caption,
    payload.text,
    payloadPipelineState?.final_text,
    payloadPipelineState?.narration_text,
    payloadPipelineState?.caption,
  ].find((value): value is string => typeof value === "string" && value.trim().length > 0) ?? null;

  if (resolvedText !== null) {
    patch.text = resolvedText;
    pipelineStatePatch.caption = resolvedText;
    pipelineStatePatch.narration_text = resolvedText;
    changed = true;
  }

  if (typeof payload.status === "string") {
    pipelineStatePatch.status = payload.status;
    changed = true;
  }
  if (typeof payload.error === "string") {
    pipelineStatePatch.error = payload.error;
    changed = true;
  }
  if (typeof payload.needs_review === "boolean") {
    pipelineStatePatch.needs_review = payload.needs_review;
    changed = true;
  }
  if (payloadPipelineState) {
    Object.assign(pipelineStatePatch, payloadPipelineState);
    changed = true;
  }

  if (Object.keys(pipelineStatePatch).length > 0) {
    patch.pipeline_state = pipelineStatePatch as PipelineState;
  }

  return changed ? patch : null;
}

export function extractJobFramePatches(result: unknown): JobFramePatch[] {
  if (!isRecord(result)) {
    return [];
  }

  const candidates: unknown[] = [];
  if (Array.isArray(result.results)) {
    candidates.push(...result.results);
  }
  if (isRecord(result.frame_result)) {
    candidates.push(result.frame_result);
  }
  candidates.push(result);

  const patches: JobFramePatch[] = [];
  for (const candidate of candidates) {
    if (!isRecord(candidate)) {
      continue;
    }
    const rowIndex = toFrameIndex(candidate.row_index ?? candidate.frame_index ?? candidate.index);
    if (rowIndex === null) {
      continue;
    }
    const patch = buildFramePatch(candidate);
    if (patch) {
      patches.push({ rowIndex, patch });
    }
  }

  return patches;
}

export function getBatchPolishStatus(result: unknown): string {
  if (!isRecord(result) || !isRecord(result.polish)) {
    return "";
  }
  return typeof result.polish.status === "string" ? result.polish.status : "";
}

export function isTerminalJobEvent(
  event: JobEvent | null | undefined,
): event is JobEvent {
  return (
    event?.status === "completed" ||
    event?.status === "failed" ||
    event?.status === "cancelled"
  );
}

export function selectTrackedJobEvent(
  jobId: string,
  streamEvents: JobEvent[],
  polledEvent: JobEvent | null,
): JobEvent | null {
  const streamEvent = streamEvents.find((event) => event.id === jobId) ?? null;
  const pollEvent = polledEvent?.id === jobId ? polledEvent : null;
  const terminalEvents = [pollEvent, streamEvent].filter(isTerminalJobEvent);
  if (terminalEvents.length > 0) {
    return terminalEvents.find((event) => event.result !== undefined) ?? terminalEvents[0];
  }
  return streamEvent ?? pollEvent;
}

export function getBatchSummaryMessage(event: JobEvent): string | null {
  if (!isRecord(event.result) || !isRecord(event.result.summary)) {
    return null;
  }
  const summary = event.result.summary;
  const total = typeof summary.total === "number" ? summary.total : 0;
  const completed = typeof summary.completed === "number" ? summary.completed : 0;
  const failed = typeof summary.failed === "number" ? summary.failed : 0;
  const skipped = typeof summary.skipped === "number" ? summary.skipped : 0;
  const cancelled = typeof summary.cancelled === "number" ? summary.cancelled : 0;
  if (event.status === "cancelled") {
    return `Đã dừng batch: ${completed}/${total} xong, ${failed} lỗi, ${skipped} bỏ qua.`;
  }
  return `Hoàn tất batch: ${completed}/${total} khung thành công, ${failed} lỗi, ${skipped} bỏ qua${cancelled > 0 ? `, ${cancelled} đã dừng` : ""}.`;
}
