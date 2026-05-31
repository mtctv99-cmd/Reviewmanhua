import { fetchJson } from "../../api/client";
import { RenderProfile, createDefaultRenderProfile } from "./RenderProfileTypes";

type ApiResponse<T> = { ok: boolean; data: T; error: string | null };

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

export async function getRenderProfile(): Promise<RenderProfilePayload> {
  const res = await fetchJson<ApiResponse<RenderProfilePayload>>("/render/profile", {
    method: "GET",
  });
  const data = res.data ?? ({} as RenderProfilePayload);
  return {
    profile: mergeProfile(data.profile as Partial<RenderProfile>),
    options: data.options ?? { engines: [], voices_by_engine: {} },
  };
}

export async function saveRenderProfile(profile: RenderProfile): Promise<RenderProfile> {
  const res = await fetchJson<ApiResponse<RenderProfile>>("/render/profile", {
    method: "POST",
    body: JSON.stringify(profile),
  });
  return mergeProfile(res.data as Partial<RenderProfile>);
}
