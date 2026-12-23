import type { RenderProfile } from "../../features/render/RenderProfileTypes";

export type RenderMode = "full" | "tts_only" | "render_only";

export function createRenderFullPayload(options: {
  mode?: RenderMode;
  forceText?: boolean;
  forceTts?: boolean;
  startFrameIndex?: number;
  profile?: RenderProfile;
}) {
  const mode = options.mode ?? "full";
  return {
    mode,
    force_text: mode === "full" ? options.forceText ?? false : false,
    force_tts: mode === "full" ? options.forceTts ?? false : false,
    start_frame_index: options.startFrameIndex ?? 0,
    ...(options.profile ? { profile: options.profile } : {}),
  };
}
