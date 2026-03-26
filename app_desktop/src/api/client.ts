import { createLogger } from '../lib/logger';

const logger = createLogger('ApiClient');

type NotifyMainWindowPayload =
  | { type: "open-editor" }
  | { type: "project-changed" }
  | { type: "workflow-finished" }
  | { type: "session-registered"; sessionId: string };

declare global {
  interface Window {
    mkStudioDesktop: {
      backendUrl: string;
      browseDirectory: () => Promise<{ ok: boolean; path: string }>;
      browseFile: (options: any) => Promise<{ ok: boolean; path: string }>;
      browseFiles: (options: any) => Promise<{ ok: boolean; paths: string[] }>;
      windowAction: (action: string) => Promise<void>;
      openCropToolWindow: (payload: {
        sessionId: string | null;
        launchOrigin: "start_screen" | "editor";
      }) => Promise<void>;
      notifyMainWindow: (payload: NotifyMainWindowPayload) => Promise<void>;
    };
  }
}

export function getBackendUrl() {
  return window.mkStudioDesktop?.backendUrl ?? "http://127.0.0.1:8765";
}

// Default timeout: 30 seconds
const DEFAULT_TIMEOUT_MS = 30000;

export async function fetchJson<T>(
  path: string,
  init?: RequestInit & { timeout?: number }
): Promise<T> {
  const timeout = init?.timeout ?? DEFAULT_TIMEOUT_MS;
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeout);

  const requestId = `req_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
  logger.debug('API request started', { path, requestId, timeout });

  try {
    const response = await fetch(`${getBackendUrl()}${path}`, {
      ...init,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-Request-ID": requestId,
        ...(init?.headers ?? {}),
      },
    });
    clearTimeout(timeoutId);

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
  } catch (error: any) {
    clearTimeout(timeoutId);
    if (error.name === 'AbortError') {
      logger.warn('API request timeout', { path, requestId, timeout });
      throw new Error(`Request timeout after ${timeout}ms`);
    }
    logger.error('API request error', error, { path, requestId });
    throw error;
  }
}
