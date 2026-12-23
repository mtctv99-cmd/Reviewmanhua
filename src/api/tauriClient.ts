import { invoke } from "@tauri-apps/api/core";

/** Direct Tauri calls used by UI code that does not use the HTTP-compatible API. */
export const tauriApi = {
  getNarraRuntime: () => invoke<string>("get_narra_runtime"),
  openInExplorer: (path: string) => invoke<void>("open_in_explorer", { path }),
  startCropWeb: (sessionId: string, inputRevision: string) =>
    invoke<string>("start_crop_web", { sessionId, inputRevision }),
  stopCropWeb: () => invoke<void>("stop_crop_web"),
};
