import type { DesktopBridge } from "../../electron/desktop-bridge-types";

import { createLogger } from '../lib/logger';

const logger = createLogger('ApiClient');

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

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    if (attempt > 0) {
      await new Promise((resolve) => setTimeout(resolve, retryDelay * Math.pow(2, attempt - 1)));
    }

    const controller = new AbortController();
    const timeoutId =
      timeout > 0 ? setTimeout(() => controller.abort(), timeout) : undefined;

    const requestId = `req_${Date.now()}_${Math.random().toString(36).slice(2, 11)}`;
    logger.debug('API request started', { path, requestId, timeout, attempt });

    try {
      const response = await fetch(`${getBackendUrl()}${path}`, {
        ...init,
        ...(timeout > 0 ? { signal: controller.signal } : {}),
        headers: {
          "Content-Type": "application/json",
          "X-Request-ID": requestId,
          ...(init?.headers ?? {}),
        },
      });
      if (timeoutId !== undefined) {
        clearTimeout(timeoutId);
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
        throw new Error(message);
      }

      logger.debug('API request completed', { path, requestId, status: response.status });
      return payload as T;
    } catch (error: unknown) {
      if (timeoutId !== undefined) {
        clearTimeout(timeoutId);
      }
      const err = error instanceof Error ? error : new Error(String(error));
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
