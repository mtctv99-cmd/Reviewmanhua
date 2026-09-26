import { fetchJson } from "../../api/client";
import { RenderProfile, createDefaultRenderProfile } from "./RenderProfileTypes";

export type TtsVoice = { id: string; name: string; locale?: string };
export type TtsEngineDescriptor = { id: string; name: string };

export type TtsOptions = {
  engines: TtsEngineDescriptor[];
  voices_by_engine: Record<string, TtsVoice[]>;
};

export type RenderProfilePayload = {
  profile: RenderProfile;
  options: TtsOptions;
};

const DEFAULT_TTS_OPTIONS: TtsOptions = {
  engines: [
    { id: "vbee", name: "Vbee TTS (Cloud)" },
    { id: "edge", name: "Edge TTS (Miễn phí)" },
    { id: "mock", name: "Mock Test" },
  ],
  voices_by_engine: {
    vbee: [
      { id: "piper:ngochuyennew", name: "Ngọc Huyền (Piper Hub)", locale: "vi-VN" },
      { id: "ngochuyennew", name: "Ngọc Huyền (Hub)", locale: "vi-VN" },
      { id: "tiktok:vi_male", name: "TikTok Nam (Hub)", locale: "vi-VN" },
      { id: "tiktok:BV074_streaming", name: "TikTok - Nữ VN", locale: "vi-VN" },
      { id: "tiktok:BV075_streaming", name: "TikTok - Nam VN", locale: "vi-VN" },
      { id: "ngoc_huyen", name: "Ngọc Huyền (Legacy)", locale: "vi-VN" },
      { id: "thai", name: "Thái (Legacy)", locale: "vi-VN" },
    ],
    edge: [
      { id: "vi-VN-HoaiMyNeural", name: "Hoài My (Nữ)", locale: "vi-VN" },
      { id: "vi-VN-NamMinhNeural", name: "Nam Minh (Nam)", locale: "vi-VN" },
    ],
  },
};

function mergeProfile(partial: Partial<RenderProfile> | null | undefined): RenderProfile {
  const defaults = createDefaultRenderProfile();
  if (!partial || typeof partial !== "object" || Array.isArray(partial)) {
    return defaults;
  }

  return {
    ...defaults,
    ...partial,
    tts: { ...defaults.tts, ...(partial.tts ?? {}) },
    audio: { ...defaults.audio, ...(partial.audio ?? {}) },
    animation: { ...defaults.animation, ...(partial.animation ?? {}) },
    background: { ...defaults.background, ...(partial.background ?? {}) },
    transition: { ...defaults.transition, ...(partial.transition ?? {}) },
    logo: { ...defaults.logo, ...(partial.logo ?? {}) },
    output: { ...defaults.output, ...(partial.output ?? {}) },
    subtitle: { ...defaults.subtitle, ...(partial.subtitle ?? {}) },
    aspect: { ...defaults.aspect, ...(partial.aspect ?? {}) },
    intro_outro: { ...defaults.intro_outro, ...(partial.intro_outro ?? {}) },
    bgm: { ...defaults.bgm, ...(partial.bgm ?? {}) },
    playback: { ...defaults.playback, ...(partial.playback ?? {}) },
    anti_copyright: {
      ...defaults.anti_copyright,
      ...(partial.anti_copyright ?? {}),
    },
  };
}

let cachedPayload: RenderProfilePayload | null = null;
let fetchPromise: Promise<RenderProfilePayload> | null = null;

export async function getRenderProfile(forceRefresh = false): Promise<RenderProfilePayload> {
  if (cachedPayload && !forceRefresh) {
    return cachedPayload;
  }
  if (!fetchPromise || forceRefresh) {
    fetchPromise = (async () => {
      try {
        const resp = await fetchJson<{ ok: boolean; data: RenderProfile }>("/render/profile");
        const profile = resp.data || (resp as any);
        cachedPayload = {
          profile: mergeProfile(profile as any),
          options: DEFAULT_TTS_OPTIONS,
        };
        fetchPromise = null;
        return cachedPayload;
      } catch (err) {
        fetchPromise = null;
        return {
          profile: createDefaultRenderProfile(),
          options: DEFAULT_TTS_OPTIONS,
        };
      }
    })();
  }
  return fetchPromise;
}

export async function saveRenderProfile(profile: RenderProfile): Promise<RenderProfile> {
  const resp = await fetchJson<{ ok: boolean; data: RenderProfile }>("/render/profile", {
    method: "POST",
    body: JSON.stringify(profile),
  });
  const saved = resp?.data;
  if (!saved || typeof saved !== "object" || Array.isArray(saved)) {
    throw new Error("Backend không trả lại cấu hình render vừa lưu.");
  }
  cachedPayload = {
    profile: mergeProfile(saved),
    options: DEFAULT_TTS_OPTIONS,
  };
  return cachedPayload.profile;
}
