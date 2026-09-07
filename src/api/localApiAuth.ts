/**
 * Token auth cho HTTP server nội bộ (127.0.0.1:8765).
 *
 * Server sinh token mỗi lần chạy app và chỉ trả token qua `/auth/token`
 * cho các Origin trong whitelist (webview Tauri + Vite dev). Website lạ
 * không lấy được token → không đọc được file qua /assets, không gọi được API.
 */
import { getBackendUrl } from "./client";

let cachedToken: string | null = null;
let inflight: Promise<string | null> | null = null;

export function getLocalApiToken(): string | null {
  return cachedToken;
}

export function ensureLocalApiToken(): Promise<string | null> {
  if (cachedToken) {
    return Promise.resolve(cachedToken);
  }
  if (!inflight) {
    inflight = (async () => {
      try {
        const res = await fetch(`${getBackendUrl()}/auth/token`);
        const json = (await res.json().catch(() => null)) as
          | { ok?: boolean; data?: unknown }
          | null;
        const token =
          json && json.ok && typeof json.data === "string" ? json.data : null;
        if (token) {
          cachedToken = token;
        }
        return cachedToken;
      } catch {
        return null;
      } finally {
        // Cho phép retry nếu lần sau thất bại (server khởi động muộn)
        window.setTimeout(() => {
          inflight = null;
        }, 3000);
      }
    })();
  }
  return inflight;
}

/** Headers auth để dùng với fetchJson / fetch thủ công. */
export function localApiAuthHeaders(): Record<string, string> {
  const token = getLocalApiToken();
  return token ? { "X-MK-Token": token } : {};
}

/** Query string "?token=..." (hoặc rỗng) — dùng cho EventSource và <img src>. */
export function localApiTokenQuery(prefix: "?" | "&" = "?"): string {
  const token = getLocalApiToken();
  return token ? `${prefix}token=${encodeURIComponent(token)}` : "";
}

/** Gắn token vào URL /assets hoặc endpoint bất kỳ. */
export function withLocalApiToken(url: string): string {
  if (
    !url ||
    url.startsWith("data:") ||
    url.startsWith("blob:") ||
    /^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)
  ) {
    return url;
  }
  return `${url}${localApiTokenQuery(url.includes("?") ? "&" : "?")}`;
}
