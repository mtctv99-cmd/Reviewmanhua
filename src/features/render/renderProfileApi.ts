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
      { id: "ngoc_huyen", name: "Ngọc Huyền", locale: "vi-VN" },
      { id: "thai", name: "Thái (Nam)", locale: "vi-VN" },
      { id: "BV074_streaming", name: "TikTok - Nữ VN", locale: "vi-VN" },
      { id: "BV075_streaming", name: "TikTok - Nam VN", locale: "vi-VN" },
    ],
    edge: [
      { id: "vi-VN-HoaiMyNeural", name: "Hoài My (Nữ)", locale: "vi-VN" },
      { id: "vi-VN-NamMinhNeural", name: "Nam Minh (Nam)", locale: "vi-VN" },
    ],
  },
};

function mergeProfile(partial: Partial<RenderProfile> | null | undefined): RenderProfile {
  return { ...createDefaultRenderProfile(), ...(partial ?? {}) } as RenderProfile;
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
  try {
    const resp = await fetchJson<{ ok: boolean; data: RenderProfile }>("/render/profile", {
      method: "POST",
      body: JSON.stringify(profile),
    });
    const saved = resp.data || (resp as any) || profile;
    cachedPayload = {
      profile: mergeProfile(saved),
      options: DEFAULT_TTS_OPTIONS,
    };
    return cachedPayload.profile;
  } catch (e) {
    cachedPayload = {
      profile: mergeProfile(profile),
      options: DEFAULT_TTS_OPTIONS,
    };
    return cachedPayload.profile;
  }
}
