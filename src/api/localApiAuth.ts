/**
 * Kết nối HTTP nội bộ của đúng phiên MK Studio đang chạy.
 * Tauri cấp địa chỉ listener và token qua IPC; chỉ Vite dev dùng cổng cố định.
 */
import { invoke, isTauri } from "@tauri-apps/api/core";

interface LocalApiConnection {
  base_url: string;
  token: string;
}

export interface RemoteCropWebSession {
  sessionId: string;
  launchOrigin: "editor" | "start_screen";
}

const BROWSER_DEV_BASE = "http://127.0.0.1:8765";
const CONNECTION_TIMEOUT_MS = 15000;
const CONNECTION_ERROR = "Không kết nối được dịch vụ nội bộ của MK Studio. Hãy thử lại.";

let connection: LocalApiConnection | null = null;
let inflight: Promise<string> | null = null;
let remoteCropWebSession: RemoteCropWebSession | null = null;

function readRemoteCropWebToken(): string | null {
  if (typeof window === "undefined" || isTauri()) return null;
  const raw = window.location.hash.slice(1).trim();
  return /^[a-f0-9]{64}$/.test(raw) ? raw : null;
}

export function getRemoteCropWebSession(): RemoteCropWebSession | null {
  return remoteCropWebSession;
}

/** Không đoán cổng trong Tauri, kể cả khi IPC khởi động thất bại. */
export function getLocalApiBaseUrl(): string {
  if (connection) {
    return connection.base_url;
  }
  if (!isTauri() && import.meta.env.DEV) {
    return BROWSER_DEV_BASE;
  }
  throw new Error(CONNECTION_ERROR);
}

export function getLocalApiToken(): string | null {
  return connection?.token ?? null;
}

function validateConnection(value: LocalApiConnection): LocalApiConnection {
  const url = new URL(value.base_url);
  if (
    url.protocol !== "http:" ||
    url.hostname !== "127.0.0.1" ||
    !url.port ||
    url.username || url.password ||
    url.pathname !== "/" || url.search || url.hash ||
    typeof value.token !== "string" || !value.token.trim()
  ) {
    throw new Error(CONNECTION_ERROR);
  }
  return { base_url: url.origin, token: value.token };
}

async function discoverConnection(): Promise<LocalApiConnection> {
  if (isTauri()) {
    return validateConnection(await invoke<LocalApiConnection>("get_local_api_connection"));
  }
  const remoteToken = readRemoteCropWebToken();
  if (remoteToken) {
    const res = await fetch(`${window.location.origin}/__crop_web/auth`, {
      method: "POST",
      headers: { Authorization: `Bearer ${remoteToken}` },
      cache: "no-store",
    });
    const json = await res.json();
    if (!res.ok || !json?.ok || typeof json?.data?.session_id !== "string") {
      throw new Error("Link xem Crop Tool không hợp lệ hoặc đã hết hạn.");
    }
    remoteCropWebSession = {
      sessionId: json.data.session_id,
      launchOrigin: json.data.launch_origin === "editor" ? "editor" : "start_screen",
    };
    return { base_url: window.location.origin, token: remoteToken };
  }
  if (!import.meta.env.DEV) {
    throw new Error(CONNECTION_ERROR);
  }
  // Dev trong trình duyệt: /auth/token vẫn được backend kiểm tra Origin.
  const res = await fetch(`${BROWSER_DEV_BASE}/auth/token`);
  const json = await res.json();
  if (!res.ok || !json?.ok || typeof json.data !== "string" || !json.data.trim()) {
    throw new Error(CONNECTION_ERROR);
  }
  return { base_url: BROWSER_DEV_BASE, token: json.data };
}

export function ensureLocalApiToken(): Promise<string> {
  if (connection) {
    return Promise.resolve(connection.token);
  }
  if (!inflight) {
    inflight = (async () => {
      let timeoutId: ReturnType<typeof setTimeout> | undefined;
      try {
        const discovered = await Promise.race([
          discoverConnection(),
          new Promise<never>((_, reject) => {
            timeoutId = setTimeout(() => reject(new Error(CONNECTION_ERROR)), CONNECTION_TIMEOUT_MS);
          }),
        ]);
        connection = discovered;
        return discovered.token;
      } catch {
        throw new Error(CONNECTION_ERROR);
      } finally {
        if (timeoutId !== undefined) clearTimeout(timeoutId);
      }
    })().finally(() => {
      // Lỗi discovery có thể thử lại ngay; không giữ promise bị reject trong cache.
      inflight = null;
    });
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
  const token = remoteCropWebSession ? null : getLocalApiToken();
  return token ? `${prefix}token=${encodeURIComponent(token)}` : "";
}

/** Gắn token vào URL /assets hoặc endpoint bất kỳ. */
export function withLocalApiToken(url: string): string {
  if (
    !url ||
    url.startsWith("data:") ||
    url.startsWith("blob:") ||
    (!remoteCropWebSession && /^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url))
  ) {
    return url;
  }
  return `${url}${localApiTokenQuery(url.includes("?") ? "&" : "?")}`;
}
