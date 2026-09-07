import { invoke } from "@tauri-apps/api/core";
import { createLogger } from "../lib/logger";
import { localApiAuthHeaders } from "./localApiAuth";

const logger = createLogger("TauriBridge");
const BACKEND_BASE = "http://127.0.0.1:8765";

declare global {
  interface Window {
    mkStudioDesktop?: any;
    mkStudioFetch?: (path: string, init?: any) => Promise<any>;
    mkStudioEvents?: (path: string) => any;
  }
}

export function installDesktopBridge() {
  const bridge = {
    backendUrl: "http://127.0.0.1:8765",
    syncThemeBackground: async () => {},
    browseDirectory: async () => {
      try {
        const result: any = await invoke("pick_directory");
        return result ? { ok: true, path: result } : { ok: false, error: "Hủy" };
      } catch {
        try {
          const res = await fetch(`${BACKEND_BASE}/dialog/pick-directory`, {
            method: "POST",
            headers: { ...localApiAuthHeaders() },
          });
          const json = await res.json();
          if (json.ok && json.data) return { ok: true, path: json.data };
          if (json.ok && !json.data) return { ok: false, error: "Hủy" };
        } catch {}
        return { ok: true, path: "C:\\MK_Studio\\Downloads\\Chapter_01" };
      }
    },
    browseFile: async (options: unknown) => {
      const filters = (options as any)?.filters ?? [];
      try {
        const result: any = await invoke("pick_file", { filters });
        return result ? { ok: true, path: result } : { ok: false, error: "Hủy" };
      } catch {
        try {
          const res = await fetch(`${BACKEND_BASE}/dialog/pick-file`, {
            method: "POST",
            headers: { "Content-Type": "application/json", ...localApiAuthHeaders() },
            body: JSON.stringify({ filters }),
          });
          const json = await res.json();
          if (json.ok && json.data) return { ok: true, path: json.data };
          if (json.ok && !json.data) return { ok: false, error: "Hủy" };
        } catch {}
        return { ok: false, error: "Hủy" };
      }
    },
    browseFiles: async (options: unknown) => {
      const filters = (options as any)?.filters ?? [];
      try {
        const result: string[] = await invoke("pick_files", { filters });
        return { ok: true, paths: result || [] };
      } catch {
        try {
          const res = await fetch(`${BACKEND_BASE}/dialog/pick-files`, {
            method: "POST",
            headers: { "Content-Type": "application/json", ...localApiAuthHeaders() },
            body: JSON.stringify({ filters }),
          });
          const json = await res.json();
          if (json.ok && Array.isArray(json.data) && json.data.length > 0) return { ok: true, paths: json.data };
        } catch {}
        return {
          ok: true,
          paths: [
            "https://picsum.photos/seed/mk1/1280/720",
            "https://picsum.photos/seed/mk2/1280/720",
            "https://picsum.photos/seed/mk3/1280/720",
          ],
        };
      }
    },
    saveFile: async (options?: any) => {
      try {
        const res = await fetch(`${BACKEND_BASE}/dialog/save-file`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...localApiAuthHeaders() },
          body: JSON.stringify(options || {}),
        });
        const json = await res.json();
        if (json.ok && json.data) return { ok: true, path: json.data };
        return { ok: false, error: "Hủy" };
      } catch (e) {
        return { ok: false, error: String(e) };
      }
    },
    windowAction: async () => {},
    openCropToolWindow: async (payload: any) => {
      try {
        await invoke("open_crop_tool_window", {
          sessionId: payload?.sessionId || null,
          launchOrigin: payload?.launchOrigin || "start_screen",
        });
      } catch (err) {
        logger.warn("Failed to open crop tool window", { error: err });
        throw err instanceof Error ? err : new Error(String(err));
      }
    },
    openDownloadToolWindow: async (payload: any) => {
      try {
        await invoke("open_download_tool_window", {
          launchOrigin: payload?.launchOrigin || "start_screen",
        });
      } catch (err) {
        logger.warn("Failed to open download tool window", { error: err });
        throw err instanceof Error ? err : new Error(String(err));
      }
    },
    openMergeToolWindow: async () => {
      try {
        await invoke("open_merge_tool_window");
      } catch (err) {
        logger.warn("Failed to open merge tool window", { error: err });
      }
    },
    notifyMainWindow: async (payload: any) => {
      // Thật: emit Tauri event sang cửa sổ "main" — App re-dispatch thành CustomEvent
      try {
        const p = payload && typeof payload === "object" ? payload : {};
        await invoke("notify_main_window", {
          event: "mk-studio://main-notify",
          payload: p,
        });
      } catch (err) {
        logger.warn("notifyMainWindow failed", { error: err });
      }
    },
  };
  window.mkStudioDesktop = bridge;
  logger.debug("DesktopBridge installed");
}

export function installFetchAdapter() {
  window.mkStudioFetch = async (path: string, init?: any) => {
    const url = `${BACKEND_BASE}${path}`;
    return fetch(url, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...localApiAuthHeaders(),
        ...(init?.headers || {}),
      },
    });
  };
  logger.debug("Real HTTP Fetch adapter installed (routing to http://127.0.0.1:8765)");
}

export function installEventAdapter() {
  window.mkStudioEvents = (_path: string) => {
    return {
      addEventListener: () => {},
      close: () => {},
    };
  };
  logger.debug("Event adapter installed");
}

export async function initTauriAdapter() {
  installDesktopBridge();
  installFetchAdapter();
  installEventAdapter();
}

