import { createLogger } from '../lib/logger';
import { ensureLocalApiToken, localApiAuthHeaders } from './localApiAuth';

const logger = createLogger('ApiClient');

export interface DesktopDialogPickResult {
  ok: boolean;
  path?: string;
  error?: string;
}
export interface DesktopDialogPicksResult {
  ok: boolean;
  paths: string[];
  error?: string;
}
export interface DesktopBridge {
  backendUrl: string;
  syncThemeBackground?: (theme: "light" | "dark") => Promise<void>;
  browseDirectory: () => Promise<DesktopDialogPickResult>;
  browseFile: (options?: unknown) => Promise<DesktopDialogPickResult>;
  browseFiles: (options?: unknown) => Promise<DesktopDialogPicksResult>;
  saveFile?: (options?: unknown) => Promise<DesktopDialogPickResult>;
  windowAction: (action: string) => Promise<void>;
  openCropToolWindow: (payload: unknown) => Promise<void>;
  openDownloadToolWindow: (payload: unknown) => Promise<void>;
  openMergeToolWindow: (payload?: unknown) => Promise<void>;
  notifyMainWindow: (payload: unknown) => Promise<void>;
}

export function getDesktopBridge(): DesktopBridge | null {
  return typeof window === "undefined" ? null : window.mkStudioDesktop ?? null;
}

export function requireDesktopBridge(actionLabel?: string): DesktopBridge {
  const desktop = getDesktopBridge();
  if (desktop) {
    return desktop;
  }
  const prefix = actionLabel?.trim() ? `${actionLabel.trim()}: ` : "";
  throw new Error(`${prefix}API desktop không khả dụng trong môi trường hiện tại.`);
}

export async function maximizeDesktopWindow(): Promise<void> {
  await getDesktopBridge()?.windowAction?.("maximize");
}

export function getBackendUrl() {
  return getDesktopBridge()?.backendUrl ?? "http://127.0.0.1:8765";
}

/** Mở URL bằng trình duyệt hệ thống (Electron) hoặc tab mới (dev). Chỉ http(s). */
export async function openExternalUrl(url: string): Promise<boolean> {
  const trimmed = url.trim();
  if (!trimmed || !/^https?:\/\//i.test(trimmed)) {
    return false;
  }
  try {
    window.open(trimmed, "_blank", "noopener,noreferrer");
    return true;
  } catch {
    return false;
  }
}

// Default timeout: 30 seconds
const DEFAULT_TIMEOUT_MS = 30000;

/** Truyền vào `fetchJson(..., { timeout: NO_TIMEOUT })` cho tác vụ rất lâu (vd. tải chapter). */
export const NO_TIMEOUT = 0;

function normalizeFetchFailure(error: unknown): Error {
  if (!(error instanceof Error)) {
    return new Error(String(error));
  }
  const msg = (error.message || "").toLowerCase();
  if (
    msg === "failed to fetch" ||
    msg.includes("networkerror when attempting to fetch resource") ||
    msg === "load failed"
  ) {
    return new Error(
      `Không kết nối được tới backend (${getBackendUrl()}). Hãy đảm bảo backend đã chạy (mở app qua MK Studio hoặc chạy python app_backend/server_entry.py) và terminal không báo lỗi.`,
    );
  }
  return error;
}

export async function fetchJson<T>(
  path: string,
  init?: RequestInit & { timeout?: number; retries?: number; retryDelay?: number }
): Promise<T> {
  const timeout = init?.timeout ?? DEFAULT_TIMEOUT_MS;
  const maxRetries = init?.retries ?? 0;
  const retryDelay = init?.retryDelay ?? 1000;
  let lastError: Error | null = null;

  // Token auth cho HTTP server nội bộ (fetch qua adapter cũng cần header này)
  await ensureLocalApiToken();
  const authHeaders = localApiAuthHeaders();

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    if (attempt > 0) {
      await new Promise((resolve) => setTimeout(resolve, retryDelay * Math.pow(2, attempt - 1)));
    }

    const controller = new AbortController();
    const timeoutId =
      timeout > 0 ? setTimeout(() => controller.abort(), timeout) : undefined;
    let adapterTimeoutId: ReturnType<typeof setTimeout> | undefined;

    const requestId = `req_${Date.now()}_${Math.random().toString(36).slice(2, 11)}`;
    logger.debug('API request started', { path, requestId, timeout, attempt });

    try {
      // Route through Tauri adapter if available, otherwise fallback to real fetch.
      // Adapter không nhận AbortSignal nên phải race với timer, nếu không autosave có thể treo.
      const adapter = window.mkStudioFetch;
      const response = await (adapter
        ? (() => {
            const call = adapter(path, {
              ...init,
              headers: { ...authHeaders, ...(init?.headers ?? {}) },
            });
            if (timeout <= 0) return call;
            return Promise.race([
              call,
              new Promise<Response>((_, reject) => {
                adapterTimeoutId = setTimeout(
                  () => reject(new DOMException(`Request timeout after ${timeout}ms`, 'AbortError')),
                  timeout,
                );
              }),
            ]);
          })()
        : fetch(`${getBackendUrl()}${path}`, {
            ...init,
            ...(timeout > 0 ? { signal: controller.signal } : {}),
            headers: {
              "Content-Type": "application/json",
              "X-Request-ID": requestId,
              ...authHeaders,
              ...(init?.headers ?? {}),
            },
          }));
      if (timeoutId !== undefined) {
        clearTimeout(timeoutId);
      }
      if (adapterTimeoutId !== undefined) {
        clearTimeout(adapterTimeoutId);
      }

      const contentType = response.headers.get("content-type") ?? "";
      const payload = contentType.includes("application/json")
        ? await response.json().catch(() => null)
        : null;

      if (!response.ok) {
        const message =
          payload &&
          typeof payload === "object" &&
          "error" in payload &&
          typeof payload.error === "string" &&
          payload.error
            ? payload.error
            : payload &&
                typeof payload === "object" &&
                "detail" in payload &&
                typeof payload.detail === "string" &&
                payload.detail
              ? payload.detail
              : `Request failed: ${response.status}`;

        logger.error('API request failed', new Error(message), {
          path,
          requestId,
          status: response.status,
        });
        const err = new Error(message);
        (err as Error & { isBusinessError?: boolean }).isBusinessError = true;
        lastError = err;
        throw err;
      }

      // Business error từ backend: HTTP 200 nhưng envelope {ok:false,error}.
      // Trước đây bị trả về bình thường → caller không check .ok nhận data null
      // và hiện lỗi vô nghĩa ("Đã tải xong undefined chap").
      if (
        payload &&
        typeof payload === "object" &&
        payload.ok === false &&
        typeof payload.error === "string" &&
        payload.error
      ) {
        logger.warn('API business error', { path, requestId, error: payload.error });
        const err = new Error(payload.error);
        (err as Error & { isBusinessError?: boolean }).isBusinessError = true;
        lastError = err;
        throw err;
      }

      logger.debug('API request completed', { path, requestId, status: response.status });
      return payload as T;
    } catch (error: unknown) {
      if (timeoutId !== undefined) {
        clearTimeout(timeoutId);
      }
      if (adapterTimeoutId !== undefined) {
        clearTimeout(adapterTimeoutId);
      }
      const err = error instanceof Error ? error : new Error(String(error));
      if ((err as Error & { isBusinessError?: boolean }).isBusinessError) {
        // Lỗi nghiệp vụ không retry — ném thẳng cho caller
        throw err;
      }
      if (err.name === 'AbortError') {
        logger.warn('API request timeout', { path, requestId, timeout });
        lastError = new Error(
          timeout > 0
            ? `Request timeout after ${timeout}ms`
            : 'Request aborted',
        );
      } else {
        lastError = normalizeFetchFailure(err);
        logger.error('API request error', lastError, { path, requestId });
      }
      if (attempt >= maxRetries) {
        throw lastError;
      }
    }
  }
  throw lastError ?? new Error('Request failed');
}
