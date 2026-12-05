import { cleanup, renderHook } from "@testing-library/react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(), isTauri: vi.fn() }));

const CONNECTION = { base_url: "http://127.0.0.1:43871", token: "session-token" };
const SCREENSHOT_REQUESTS = [
  { path: "/workflows/download-crop/sessions", method: "GET" },
  { path: "/workflows/download-crop/session", method: "POST" },
  { path: "/workflows/download-crop/series", method: "GET" },
  { path: "/projects/recent", method: "GET" },
];

function jsonResponse(data: unknown): Response {
  return new Response(JSON.stringify({ ok: true, data }), {
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  vi.resetModules();
  vi.mocked(invoke).mockReset().mockResolvedValue(CONNECTION);
  vi.mocked(isTauri).mockReturnValue(true);
  vi.stubGlobal("fetch", vi.fn(async () => jsonResponse([])));
  delete window.mkStudioDesktop;
  delete window.mkStudioFetch;
  delete window.mkStudioEvents;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  delete window.mkStudioDesktop;
  delete window.mkStudioFetch;
  delete window.mkStudioEvents;
});

describe("kết nối HTTP nội bộ theo phiên Tauri", () => {
  it.each([true, false])("các luồng ảnh chụp dùng đúng cổng được IPC cấp (adapter=%s)", async (adapter) => {
    const { initTauriAdapter } = await import("../tauriAdapter");
    const { fetchJson, getBackendUrl, getDesktopBridge } = await import("../client");
    const { ensureLocalApiToken } = await import("../localApiAuth");
    // Nạp các helper trước discovery để bắt lỗi chụp base URL ở cấp module.
    const { workflowAssetUrl, workflowAssetPreviewUrl } = await import("../../features/downloadCrop/workflowAsset");
    const { ttsAssetUrl } = await import("../../features/tts/ttsAssetUrl");
    initTauriAdapter();
    if (!adapter) delete window.mkStudioFetch;

    const first = ensureLocalApiToken();
    expect(ensureLocalApiToken()).toBe(first);
    await expect(first).resolves.toBe(CONNECTION.token);
    expect(invoke).toHaveBeenCalledExactlyOnceWith("get_local_api_connection");
    expect(getBackendUrl()).toBe(CONNECTION.base_url);
    expect(getDesktopBridge()?.backendUrl).toBe(CONNECTION.base_url);
    expect(fetch).not.toHaveBeenCalled();

    for (const request of SCREENSHOT_REQUESTS) {
      await fetchJson(request.path, request.method === "POST"
        ? { method: "POST", body: JSON.stringify({ launch_origin: "start_screen" }) }
        : undefined);
    }
    const calls = vi.mocked(fetch).mock.calls;
    expect(calls.map(([url, init]) => ({ url, method: init?.method ?? "GET" }))).toEqual(
      SCREENSHOT_REQUESTS.map(({ path, method }) => ({ url: `${CONNECTION.base_url}${path}`, method })),
    );
    for (const [, init] of calls) {
      expect(init?.headers).toEqual(expect.objectContaining({ "X-MK-Token": CONNECTION.token }));
    }
    expect(workflowAssetUrl("/assets/page.png")).toBe(`${CONNECTION.base_url}/assets/page.png?token=session-token`);
    expect(workflowAssetPreviewUrl("/assets/page.png")).toBe(`${CONNECTION.base_url}/assets/preview/page.png?width=400&token=session-token`);
    expect(ttsAssetUrl("audio/line.wav")).toBe(`${CONNECTION.base_url}/assets/audio%2Fline.wav?token=session-token`);
    expect(invoke).toHaveBeenCalledTimes(1);
  });

  it("không gọi HTTP hay đoán cổng khi discovery Tauri thất bại; cho phép thử lại", async () => {
    vi.mocked(invoke).mockRejectedValueOnce(new Error("listener unavailable"));
    const { initTauriAdapter } = await import("../tauriAdapter");
    const { fetchJson, getBackendUrl } = await import("../client");
    const { ensureLocalApiToken, getLocalApiToken } = await import("../localApiAuth");
    initTauriAdapter();

    await expect(fetchJson("/workflows/download-crop/sessions")).rejects.toThrow("Không kết nối được dịch vụ nội bộ");
    expect(getLocalApiToken()).toBeNull();
    expect(() => getBackendUrl()).toThrow("Không kết nối được dịch vụ nội bộ");
    await expect(window.mkStudioFetch!("/projects/recent")).rejects.toThrow("Không kết nối được dịch vụ nội bộ");
    expect(fetch).not.toHaveBeenCalled();

    await expect(ensureLocalApiToken()).resolves.toBe(CONNECTION.token);
    expect(getBackendUrl()).toBe(CONNECTION.base_url);
    expect(invoke).toHaveBeenNthCalledWith(2, "get_local_api_connection");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("SSE và hộp thoại lưu file cùng dùng địa chỉ và token được discovery", async () => {
    const { initTauriAdapter } = await import("../tauriAdapter");
    const { getDesktopBridge } = await import("../client");
    const { ensureLocalApiToken } = await import("../localApiAuth");
    const { useEventStream } = await import("../../hooks/useEventStream");
    initTauriAdapter();
    await ensureLocalApiToken();

    const source = { addEventListener: vi.fn(), close: vi.fn() };
    const eventSource = vi.fn(function () { return source; });
    vi.stubGlobal("EventSource", eventSource);
    const hook = renderHook(useEventStream);
    expect(eventSource).toHaveBeenCalledWith(`${CONNECTION.base_url}/events/stream?token=session-token`);
    hook.unmount();
    expect(source.close).toHaveBeenCalledOnce();

    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse("C:/out.mp4"));
    await expect(getDesktopBridge()?.saveFile?.({})).resolves.toEqual({ ok: true, path: "C:/out.mp4" });
    expect(fetch).toHaveBeenCalledExactlyOnceWith(`${CONNECTION.base_url}/dialog/save-file`, expect.objectContaining({
      method: "POST",
      headers: expect.objectContaining({ "X-MK-Token": CONNECTION.token }),
    }));
  });

  it("hiện lỗi khi IPC không phản hồi thay vì treo bootstrap hoặc fallback HTTP", async () => {
    vi.useFakeTimers();
    vi.mocked(invoke).mockReturnValueOnce(new Promise(() => {}));
    const { ensureLocalApiToken } = await import("../localApiAuth");
    const rejection = expect(ensureLocalApiToken()).rejects.toThrow("Không kết nối được dịch vụ nội bộ");
    await vi.advanceTimersByTimeAsync(15000);
    await rejection;
    expect(fetch).not.toHaveBeenCalled();
    await expect(ensureLocalApiToken()).resolves.toBe(CONNECTION.token);
  });

  it("không dùng connection IPC ngoài loopback", async () => {
    vi.mocked(invoke).mockResolvedValueOnce({ ...CONNECTION, base_url: "https://example.com" });
    const { ensureLocalApiToken } = await import("../localApiAuth");
    await expect(ensureLocalApiToken()).rejects.toThrow("Không kết nối được dịch vụ nội bộ");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("chỉ trình duyệt dev bootstrap /auth/token ở cổng mặc định và giữ các route trên HTTP", async () => {
    vi.mocked(isTauri).mockReturnValue(false);
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse("browser-token"));
    const { initTauriAdapter } = await import("../tauriAdapter");
    const { fetchJson } = await import("../client");
    const { ensureLocalApiToken } = await import("../localApiAuth");
    initTauriAdapter();

    await expect(ensureLocalApiToken()).resolves.toBe("browser-token");
    await fetchJson("/story/stories");
    expect(fetch).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8765/auth/token");
    expect(fetch).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8765/story/stories", expect.objectContaining({
      headers: expect.objectContaining({ "X-MK-Token": "browser-token" }),
    }));
    expect(invoke).not.toHaveBeenCalled();
    expect(window.mkStudioDesktop).toBeUndefined();
  });
});
