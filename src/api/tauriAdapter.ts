import { invoke, isTauri } from "@tauri-apps/api/core";
import { createLogger } from "../lib/logger";
import { getLocalApiBaseUrl, localApiAuthHeaders } from "./localApiAuth";

const logger = createLogger("TauriBridge");

declare global {
  interface Window {
    mkStudioDesktop?: any;
    mkStudioFetch?: (path: string, init?: any) => Promise<any>;
    mkStudioEvents?: (path: string) => any;
  }
}

function mockJsonResponse(data: any): Response {
  return new Response(JSON.stringify({ ok: true, data }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function mockErrorResponse(error: string, status = 400): Response {
  return new Response(JSON.stringify({ ok: false, error }), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * Điều hướng trực tiếp các route dữ liệu CRUD sang Tauri IPC (`invoke`).
 * Giúp giảm tải cho Axum HTTP Server nội bộ, không phụ thuộc socket TCP,
 * tăng tốc độ phản hồi và an toàn hơn.
 * Các route asset stream và scraper callback vẫn được giữ trên HTTP.
 */
async function dispatchIpcRoute(path: string, init?: any): Promise<Response | null> {
  const method = (init?.method || "GET").toUpperCase();
  const cleanPath = path.split("?")[0];
  const query = new URLSearchParams(path.split("?")[1] || "");
  let body: any = undefined;
  if (init?.body) {
    try {
      body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    } catch {
      body = init.body;
    }
  }

  try {
    // 1. Settings & System
    if (cleanPath === "/system/capabilities" && method === "GET") {
      const data = await invoke("get_system_capabilities");
      return mockJsonResponse(data);
    }
    if (cleanPath === "/settings/ai") {
      if (method === "GET") {
        const s: any = await invoke("get_settings");
        return mockJsonResponse(s.ai);
      }
      if (method === "POST") {
        const s: any = await invoke("get_settings");
        s.ai = { ...s.ai, ...body };
        await invoke("save_settings", { settings: s });
        return mockJsonResponse(s.ai);
      }
    }
    if ((cleanPath === "/render/profile" || cleanPath === "/settings/render-tool-defaults") && method === "GET") {
      const data = await invoke("get_render_profile");
      return mockJsonResponse(data);
    }
    if (cleanPath === "/render/profile" && method === "POST") {
      await invoke("save_render_profile", { profile: body });
      // Trả về profile đã lưu (không trả `true`): renderProfileApi.saveRenderProfile
      // dùng `resp.data` để hydrate store. Trả `true` khiến store bị hydrate bằng
      // defaults -> UI "báo lưu thành công nhưng cài đặt nhảy về cũ".
      const saved = await invoke("get_render_profile");
      return mockJsonResponse(saved);
    }

    // 3. File Dialogs
    if (cleanPath === "/dialog/pick-directory" && method === "POST") {
      const data = await invoke("pick_directory");
      return mockJsonResponse(data);
    }
    if (cleanPath === "/dialog/pick-file" && method === "POST") {
      const filters = (body?.filters || []).flatMap((filter: any) =>
        Array.isArray(filter) ? filter : (filter?.extensions || [])
      );
      const data = await invoke("pick_file", { filters });
      return mockJsonResponse(data);
    }
    if (cleanPath === "/dialog/pick-files" && method === "POST") {
      const filters = (body?.filters || []).flatMap((filter: any) =>
        Array.isArray(filter) ? filter : (filter?.extensions || [])
      );
      const data = await invoke("pick_files", { filters });
      return mockJsonResponse(data);
    }

    // 5. Jobs & Tools
    if (cleanPath.startsWith("/pipeline/cancel-job/") && method === "POST") {
      const jobId = cleanPath.replace("/pipeline/cancel-job/", "");
      const data = await invoke("cancel_job", { jobId });
      return mockJsonResponse(data);
    }
    if (cleanPath.startsWith("/jobs/") && method === "GET") {
      const jobId = cleanPath.replace("/jobs/", "");
      const data = await invoke("get_job_status", { jobId });
      return mockJsonResponse(data);
    }
    // /tools/merge-videos/run KHÔNG map qua IPC: HTTP handler đã hiện thực đúng
    // contract { payload: { input_files, output_file } } -> job { id } mà
    // MergeVideosModal cần. Trả null để fetchJson fallback sang HTTP server.

    // 6. Story & Character Memory
    if (cleanPath === "/story/stories" && method === "GET") {
      const data = await invoke("list_stories");
      return mockJsonResponse(data);
    }
    if (cleanPath === "/story/stories" && method === "POST") {
      const data = await invoke("create_story", { name: body?.name || body?.title || "" });
      return mockJsonResponse(data);
    }
    const profileRoute = cleanPath.match(/^\/story\/stories\/([^/]+)\/profile$/);
    if (profileRoute) {
      const storyId = decodeURIComponent(profileRoute[1]);
      if (method === "GET") return mockJsonResponse(await invoke("get_story_profile", {storyId}));
      if (method === "PATCH") { await invoke("patch_story_profile", {storyId, body}); return mockJsonResponse(true); }
    }
    const memoryStateRoute = cleanPath.match(/^\/story\/stories\/([^/]+)\/memory-state$/);
    if (memoryStateRoute && method === "GET") {
      const beforeFrame = query.has("before_frame") ? Number(query.get("before_frame")) : null;
      if (beforeFrame !== null && (!/^\d+$/.test(query.get("before_frame") || "") || !Number.isSafeInteger(beforeFrame))) {
        return mockErrorResponse("before_frame phải là số nguyên không âm");
      }
      return mockJsonResponse(await invoke("get_story_memory_state", {
        storyId: decodeURIComponent(memoryStateRoute[1]), projectId: query.get("project_id"),
        beforeFrame,
      }));
    }
    if (memoryStateRoute && method === "PATCH") {
      await invoke("review_story_memory", { storyId: decodeURIComponent(memoryStateRoute[1]), body });
      return mockJsonResponse(true);
    }
    const characterRoute = cleanPath.match(/^\/story\/stories\/([^/]+)\/characters(?:\/([^/]+))?$/);
    if (characterRoute) {
      const storyId = decodeURIComponent(characterRoute[1]);
      const charId = characterRoute[2] ? decodeURIComponent(characterRoute[2]) : undefined;
      if (!charId && method === "GET") return mockJsonResponse(await invoke("list_characters", { storyId }));
      if (!charId && method === "POST") return mockJsonResponse(await invoke("create_character", {
        storyId, name: body?.canonical_name || "", gender: body?.gender || "unknown", role: body?.role || "secondary",
        appearance: body?.appearance || "", speechStyle: body?.speech_style || "", description: body?.description || "",
      }));
      if (charId && method === "DELETE") { await invoke("delete_character", { storyId, charId }); return mockJsonResponse(true); }
      if (charId && method === "PATCH") { await invoke("patch_story_character", { storyId, charId, body }); return mockJsonResponse(true); }
    }
    const loreRoute = cleanPath.match(/^\/story\/stories\/([^/]+)\/lore-docs(?:\/([^/]+))?$/);
    if (loreRoute) {
      const storyId = decodeURIComponent(loreRoute[1]);
      const docId = loreRoute[2] ? decodeURIComponent(loreRoute[2]) : undefined;
      if (!docId && method === "GET") return mockJsonResponse(await invoke("list_lore_docs", { storyId }));
      if (!docId && method === "POST") return mockJsonResponse(await invoke("create_lore_doc", {
        storyId, docType: body?.doc_type || "fact", title: body?.title || "", content: body?.content || "",
        tags: body?.tags || [], priority: body?.priority || 0,
      }));
      if (docId && method === "DELETE") { await invoke("delete_lore_doc", { storyId, docId }); return mockJsonResponse(true); }
    }
    const storyRoute = cleanPath.match(/^\/story\/stories\/([^/]+)$/);
    if (storyRoute && method === "DELETE") {
      await invoke("delete_story", { storyId: decodeURIComponent(storyRoute[1]) });
      return mockJsonResponse(true);
    }
    const scope = { storyId: body?.story_id ?? query.get("story_id"), projectId: body?.project_id ?? query.get("project_id") };
    if (cleanPath === "/memory/list" && method === "GET") {
      return mockJsonResponse(await invoke("list_memories", scope));
    }
    if (cleanPath === "/memory/add" && method === "POST") {
      return mockJsonResponse(await invoke("add_memory", { ...scope, content: body?.content || "", category: body?.category || "general", tags: body?.tags || [] }));
    }
    if (cleanPath === "/memory/update" && (method === "POST" || method === "PATCH")) {
      await invoke("update_memory", { ...scope, memId: body?.id, content: body?.content || "", category: body?.category || "general", tags: body?.tags || [] });
      return mockJsonResponse(true);
    }
    if (cleanPath === "/memory/delete" && (method === "POST" || method === "DELETE")) {
      await invoke("delete_memory", { ...scope, memId: body?.id });
      return mockJsonResponse(true);
    }
    if (cleanPath === "/memory/clear" && method === "POST") {
      return mockJsonResponse(await invoke("clear_memories", scope));
    }

    // Route không nằm trong danh mục IPC (ví dụ /assets, /workflows/download-crop, /events/stream)
    return null;
  } catch (err) {
    logger.warn(`Lỗi khi thực thi IPC route [${method} ${cleanPath}]:`, { error: String(err) });
    return mockErrorResponse(err instanceof Error ? err.message : String(err));
  }
}

export function installDesktopBridge() {
  const bridge = {
    get backendUrl() { return getLocalApiBaseUrl(); },
    syncThemeBackground: async () => {},
    browseDirectory: async () => {
      try {
        const result: any = await invoke("pick_directory");
        return result ? { ok: true, path: result } : { ok: false, error: "Hủy" };
      } catch (err) {
        logger.warn("browseDirectory invoke failed", { error: err });
        return { ok: false, error: "Không mở được hộp thoại chọn thư mục" };
      }
    },
    browseFile: async (options: unknown) => {
      const filters = ((options as any)?.filters ?? []).flatMap((filter: any) =>
        Array.isArray(filter) ? filter : (filter?.extensions || [])
      );
      try {
        const result: any = await invoke("pick_file", { filters });
        return result ? { ok: true, path: result } : { ok: false, error: "Hủy" };
      } catch {
        return { ok: false, error: "Hủy" };
      }
    },
    browseFiles: async (options: unknown) => {
      const filters = ((options as any)?.filters ?? []).flatMap((filter: any) =>
        Array.isArray(filter) ? filter : (filter?.extensions || [])
      );
      try {
        const result: string[] = await invoke("pick_files", { filters });
        return { ok: true, paths: result || [] };
      } catch {
        return { ok: true, paths: [] };
      }
    },
    saveFile: async (options?: any) => {
      try {
        const res = await fetch(`${getLocalApiBaseUrl()}/dialog/save-file`, {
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

export function installFetchAdapter(useIpc = true) {
  window.mkStudioFetch = async (path: string, init?: any) => {
    // 1. Thử điều hướng qua IPC khi chạy trong Tauri.
    const ipcResponse = useIpc ? await dispatchIpcRoute(path, init) : null;
    if (ipcResponse) {
      return ipcResponse;
    }

    // 2. Fallback sang HTTP Server nội bộ (chuyên trách stream media, scraper callback)
    const url = `${getLocalApiBaseUrl()}${path}`;
    return fetch(url, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...localApiAuthHeaders(),
        ...(init?.headers || {}),
      },
    });
  };
  logger.debug("Unified IPC & HTTP Fetch adapter installed");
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

export function initTauriAdapter() {
  const desktop = isTauri();
  if (desktop) installDesktopBridge();
  installFetchAdapter(desktop);
  installEventAdapter();
}
