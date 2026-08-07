import { fetchJson } from "../../api/client";
import type { ApiResponse } from "../../api/types";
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

function mergeProfile(partial: Partial<RenderProfile> | null | undefined): RenderProfile {
  return { ...createDefaultRenderProfile(), ...(partial ?? {}) } as RenderProfile;
}

let cachedPayload: RenderProfilePayload | null = null;
let fetchPromise: Promise<RenderProfilePayload> | null = null;

export async function getRenderProfile(forceRefresh = false): Promise<RenderProfilePayload> {
  if (cachedPayload && !forceRefresh) {
    void fetchJson<ApiResponse<RenderProfilePayload>>("/render/profile", { method: "GET" })
      .then((res) => {
        if (res.data) {
          cachedPayload = {
            profile: mergeProfile(res.data.profile as Partial<RenderProfile>),
            options: res.data.options ?? { engines: [], voices_by_engine: {} },
          };
        }
      })
      .catch(() => {});
    return cachedPayload;
  }
  if (!fetchPromise || forceRefresh) {
    fetchPromise = fetchJson<ApiResponse<RenderProfilePayload>>("/render/profile", { method: "GET" })
      .then((res) => {
        const data = res.data ?? ({} as RenderProfilePayload);
        cachedPayload = {
          profile: mergeProfile(data.profile as Partial<RenderProfile>),
          options: data.options ?? { engines: [], voices_by_engine: {} },
        };
        fetchPromise = null;
        return cachedPayload;
      })
      .catch((err) => {
        fetchPromise = null;
        throw err;
      });
  }
  return fetchPromise;
}

export async function saveRenderProfile(profile: RenderProfile): Promise<RenderProfile> {
  const res = await fetchJson<ApiResponse<RenderProfile>>("/render/profile", {
    method: "POST",
    body: JSON.stringify(profile),
  });
  return mergeProfile(res.data as Partial<RenderProfile>);
}
