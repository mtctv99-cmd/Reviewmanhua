import type { JobEvent } from "../../hooks/useEventStream";
import type {
  AiProvider,
  AISettings,
  Frame,
  JobFramePatch,
  MemoryRagSettings,
  NarrationCallProfile,
  NarrationCallSite,
  NarrationEngineV2Settings,
  NarrationEngineV3Settings,
  NarrationTierV2,
  PipelineState,
  ToolItem,
} from "./editorTypes";

export const STATUS_IDLE = "Sẵn sàng";

export const TOOL_TITLE_FALLBACK: Record<string, string> = {
  "ai-settings": "Cài đặt AI",
  "download-images": "Tải ảnh chương",
  "crop-images": "Cắt ảnh ghép",
  tts: "TTS (giọng đọc)",
};

export function resolveToolTitle(toolId: string, toolsList: ToolItem[]): string {
  return toolsList.find((t) => t.id === toolId)?.title || TOOL_TITLE_FALLBACK[toolId] || toolId;
}

/**
 * Default ``narration_engine_v3.call_profiles`` mirroring the backend's
 * ``_DEFAULT_PROFILES`` in ``app_backend/narration/ai/settings_resolver.py``.
 *
 * V3 unified pipeline: vision, logic, writer, critic, repair.
 * ``model: ""`` = "Dùng Model chính" — the runtime main_model fills in via
 * the adapter's default_model fallback. Vision sticks on Copilot by
 * default; the others go through the OpenAI-compatible provider.
 */
export const DEFAULT_CALL_PROFILES: Record<NarrationCallSite, NarrationCallProfile> = {
  vision: { backend: "copilot", model: "copilot", temperature: 0.3, max_tokens: 120000, fallback: ["provider"] },
  logic: { backend: "provider", model: "", temperature: 0.2, max_tokens: 120000, fallback: ["copilot"] },
  writer: { backend: "provider", model: "", temperature: 0.55, max_tokens: 120000, fallback: ["copilot"] },
  critic: { backend: "provider", model: "", temperature: 0.0, max_tokens: 120000, fallback: [] },
  repair: { backend: "provider", model: "", temperature: 0.5, max_tokens: 120000, fallback: ["copilot"] },
};

export const EMPTY_NARRATION_ENGINE_V3: NarrationEngineV3Settings = {
  executor: "",
  critic_threshold: 7.0,
  critic_rounds: 3,
  vision_images_per_call: 5,
  rag: { enabled: true, top_k: 24, deep_top_k: 40, per_scene: true },
  call_profiles: { ...DEFAULT_CALL_PROFILES },
};

export const EMPTY_AI_SETTINGS: AISettings = {
  provider: "openai_compatible",
  engine_mode: "provider",
  provider_name: "Server Hub",
  base_url: "https://hub.maika.sbs/v1",
  api_key: "sk-sp-unlimited-master-key",
  transport_override: "auto",
  auto_fallback: true,
  fallback_model: "gemini-3.8-flash",
  reviewer_max_chars: 180,
  providers: [
    {
      id: "server_hub_cloud",
      name: "Server Hub",
      base_url: "https://hub.maika.sbs/v1",
      api_key: "sk-sp-unlimited-master-key",
      enabled: true,
    },
  ],
  memory_rag: {
    enabled: true,
    mode: "story",
    top_k: 24,
    prefer_recent_frames: true,
  },
  models: {
    main_model: "gemini-3.8-flash",
    fallback_model: "gemini-3.8-flash",
    embedding: "local",
  },
  narration_engine_v2: {
    batch_size: 4,
    analyst_timeout_secs: 180,
    max_script_chars: 180,
    analyst: {
      tiers: [
        { provider_id: "server_hub_cloud", model: "gemini-3.8-flash" },
        { provider_id: "server_hub_cloud", model: "gemini-3.1-pro" },
      ],
    },
    writer: { tiers: [] },
    review_policy: "conditional",
    beats_batch_size: 3,
    vision_sheet: true,
    opencode_sheet_size: 6,
    opencode_model_source: "external",
    chars_per_sec: 0,
    render_options: {
      clean_prose: true,
      drop_generic_lead: true,
      label_quote: true,
      fill_missing_ocr: true,
      smooth_subject: true,
      drop_redundant_label: true,
      relabel_on_speaker_change: true,
      strip_color_appearance: true,
      budget: true,
      empty_frame: true,
    },
    recap: { tiers: [] },
    qc: {
      tiers: [
        { provider_id: "server_hub_cloud", model: "gemini-3.1-pro" },
        { provider_id: "server_hub_cloud", model: "gemini-3.8-flash" },
      ],
    },
  },
  narration_engine_v3: {
    ...EMPTY_NARRATION_ENGINE_V3,
    call_profiles: { ...DEFAULT_CALL_PROFILES },
  },
};


function clampReviewerMaxChars(n: number): number {
  if (!Number.isFinite(n)) return EMPTY_AI_SETTINGS.reviewer_max_chars;
  return Math.min(600, Math.max(20, Math.round(n)));
}


/**
 * Giữ đủ field của MemoryRagSettings (models.rs). Chỉ normalize/clamp field có
 * ràng buộc số; các field còn lại giữ nguyên giá trị đã lưu để Save không bị
 * serde(default) ghi đè.
 */
function normalizeMemoryRagSettings(value?: Partial<MemoryRagSettings> | null): MemoryRagSettings {
  const topK =
    typeof value?.top_k === "number" && Number.isFinite(value.top_k)
      ? Math.min(40, Math.max(1, Math.round(value.top_k)))
      : EMPTY_AI_SETTINGS.memory_rag.top_k;
  return {
    enabled:
      typeof value?.enabled === "boolean"
        ? value.enabled
        : EMPTY_AI_SETTINGS.memory_rag.enabled,
    mode:
      typeof value?.mode === "string" && value.mode.trim()
        ? value.mode.trim()
        : EMPTY_AI_SETTINGS.memory_rag.mode,
    top_k: topK,
    prefer_recent_frames:
      typeof value?.prefer_recent_frames === "boolean"
        ? value.prefer_recent_frames
        : EMPTY_AI_SETTINGS.memory_rag.prefer_recent_frames,
  };
}

export function normalizeAiProviders(raw: unknown): AiProvider[] {
  if (!Array.isArray(raw)) return [];
  const seenIds = new Set<string>();
  const out: AiProvider[] = [];
  raw.forEach((item, idx) => {
    if (typeof item !== "object" || item === null) return;
    const p = item as Partial<AiProvider>;
    const baseUrl = String(p.base_url ?? "").trim();
    if (!baseUrl) return;
    let id = String(p.id ?? "").trim();
    if (!id || seenIds.has(id)) {
      const slug = String(p.name ?? "").trim().toLowerCase().replace(/\s+/g, "_");
      id = slug && !seenIds.has(slug) ? slug : `provider_${idx + 1}`;
      while (seenIds.has(id)) id = `${id}_${idx}`;
    }
    seenIds.add(id);
    out.push({
      id,
      name: String(p.name ?? "").trim() || `Provider ${idx + 1}`,
      base_url: baseUrl,
      api_key: String(p.api_key ?? ""),
      enabled: p.enabled !== false,
    });
  });
  return out;
}

function normalizeTier(raw: unknown): NarrationTierV2 {
  const t = (typeof raw === "object" && raw !== null ? raw : {}) as Partial<NarrationTierV2>;
  return {
    provider_id: String(t.provider_id ?? "").trim(),
    model: String(t.model ?? "").trim(),
  };
}

export function normalizeNarrationEngineV2(value?: Partial<NarrationEngineV2Settings> | null): NarrationEngineV2Settings {
  const base = EMPTY_AI_SETTINGS.narration_engine_v2;
  const clampNum = (raw: unknown, min: number, max: number, fallback: number) => {
    const num = typeof raw === "number" ? raw : Number(raw);
    return Number.isFinite(num) ? Math.min(max, Math.max(min, Math.round(num))) : fallback;
  };
  const narraTiers = (value?.analyst?.tiers ?? base.analyst.tiers).map(normalizeTier);
  const renderOptions = value?.render_options;
  const boolOption = (key: keyof typeof base.render_options) =>
    typeof renderOptions?.[key] === "boolean"
      ? (renderOptions[key] as boolean)
      : base.render_options[key];
  const reviewPolicy =
    value?.review_policy === "always" || value?.review_policy === "off"
      ? value.review_policy
      : "conditional";
  return {
    batch_size: clampNum(value?.batch_size, 1, 8, base.batch_size),
    analyst_timeout_secs: clampNum(value?.analyst_timeout_secs, 30, 600, base.analyst_timeout_secs),
    max_script_chars: clampNum(value?.max_script_chars, 80, 400, base.max_script_chars),
    analyst: { tiers: narraTiers },
    writer: { tiers: (value?.writer?.tiers ?? []).map(normalizeTier) },
    qc: { tiers: (value?.qc?.tiers ?? []).map(normalizeTier) },
    recap: { tiers: (value?.recap?.tiers ?? []).map(normalizeTier) },
    review_policy: reviewPolicy,
    beats_batch_size: clampNum(value?.beats_batch_size, 1, 8, base.beats_batch_size),
    vision_sheet: value?.vision_sheet === false ? false : true,
    opencode_sheet_size: value?.opencode_sheet_size ?? 6,
    opencode_model_source: value?.opencode_model_source === "app" || value?.opencode_model_source === "codex"
      ? value.opencode_model_source : "external",
    chars_per_sec: Math.max(0, Number(value?.chars_per_sec) || 0),
    render_options: {
      clean_prose: boolOption("clean_prose"),
      drop_generic_lead: boolOption("drop_generic_lead"),
      label_quote: boolOption("label_quote"),
      fill_missing_ocr: boolOption("fill_missing_ocr"),
      smooth_subject: boolOption("smooth_subject"),
      drop_redundant_label: boolOption("drop_redundant_label"),
      relabel_on_speaker_change: boolOption("relabel_on_speaker_change"),
      strip_color_appearance: boolOption("strip_color_appearance"),
      budget: boolOption("budget"),
      empty_frame: boolOption("empty_frame"),
    },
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

  // Giữ nguyên fallback_model/embedding đã lưu (AiModels trong models.rs).
  // Trước đây bị bỏ khỏi state -> POST thiếu -> backend serde(default) reset.
  const storedModelString = (key: string): string | null =>
    typeof models[key] === "string" ? (models[key] as string).trim() : null;
  const fallbackModel =
    storedModelString("fallback_model") ?? EMPTY_AI_SETTINGS.models.fallback_model;
  const embedding = storedModelString("embedding") ?? EMPTY_AI_SETTINGS.models.embedding;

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
    providers: normalizeAiProviders(value?.providers),
    memory_rag: normalizeMemoryRagSettings(value?.memory_rag),
    models: {
      main_model: mainModel,
      fallback_model: fallbackModel,
      embedding,
    },
    narration_engine_v2: normalizeNarrationEngineV2(value?.narration_engine_v2),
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
  const sites: NarrationCallSite[] = ["vision", "logic", "writer", "critic", "repair"];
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



export function isFrameNarrationReady(frame: Frame): boolean {
  const pipeline = frame.pipeline_state;
  const narration = pipeline?.narration;
  return Boolean((frame.text ?? "").trim()) || (
    !pipeline?.needs_review &&
    narration?.prompt_version === "opencode-bubbles-v1" &&
    narration.text === ""
  );
}

export function findContinueReviewStartIndex(frames: Frame[]): number | null {
  for (let i = 0; i < frames.length; i += 1) {
    const frame = frames[i];
    const hasImage = Boolean((frame.image ?? "").trim());
    if (!hasImage) {
      continue;
    }
    if (isFrameNarrationReady(frame)) {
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
  ].find((value): value is string => typeof value === "string" && value.trim().length > 0)
    ?? (payload.status === "completed" && payload.final_text === "" ? "" : null);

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
  if (Array.isArray(payload.warnings)) {
    const warnings = payload.warnings.filter((item): item is string => typeof item === "string");
    pipelineStatePatch.warnings = warnings;
    if (warnings.length > 0) {
      pipelineStatePatch.needs_review = true;
    }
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

export function formatEta(ms: number, mode: "short" | "verbose" = "short"): string {
  if (!Number.isFinite(ms) || ms < 1000) return "";
  const totalSec = Math.round(ms / 1000);
  if (totalSec < 60) {
    return mode === "verbose" ? `~${totalSec}s còn lại` : `~${totalSec}s`;
  }
  const totalMin = Math.floor(totalSec / 60);
  const sec = totalSec % 60;
  if (totalMin < 60) {
    if (mode === "verbose") {
      return `~${totalMin} phút${sec > 0 ? ` ${sec}s` : ""} còn lại`;
    }
    return `~${totalMin}m${sec > 0 ? `${sec}s` : ""}`;
  }
  const hours = Math.floor(totalMin / 60);
  const remMin = totalMin % 60;
  if (mode === "verbose") {
    return `~${hours} giờ${remMin > 0 ? ` ${remMin} phút` : ""} còn lại`;
  }
  return `~${hours}h${remMin > 0 ? `${remMin}m` : ""}`;
}

export function cleanRenderMessage(msg: string): string {
  return msg.replace(/\s*\(\s*(?:chunk\s+\d+\s*[-—]\s*)?\d+[\s/]+\d+.*?\)/gi, "").trim();
}
