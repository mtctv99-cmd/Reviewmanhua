import type { Rectangle } from "electron";
import { app, BrowserWindow, ipcMain, dialog, nativeTheme, screen, session } from "electron";
import * as fs from "node:fs";
import * as path from "node:path";

import { startBackend, waitForBackendReady, killOrphanBackends, killBackendTree, type BackendHandle } from "./backend-process";
import type { NotifyMainWindowPayload } from "./ipc-types";

// Tăng hạn mức bộ nhớ RAM Heap cho Chromium Renderer Process lên 8GB (tránh bị OOM kill khi render dự án 3,000+ ảnh)
app.commandLine.appendSwitch("js-flags", "--max-old-space-size=8192");

let diagnosticLogFile: string | null = null;
const pendingDiagnosticLines: string[] = [];
const MAX_DIAGNOSTIC_LOG_BYTES = 20 * 1024 * 1024;
const MAX_DIAGNOSTIC_QUEUE_BYTES = 512 * 1024;
const MAX_DIAGNOSTIC_LINE_CHARS = 12_000;
let diagnosticLogBytes = 0;
let diagnosticWriteQueue = "";
let diagnosticWriteQueueBytes = 0;
let diagnosticFlushScheduled = false;
let diagnosticWriteInFlight = false;
const originalConsole = {
  log: console.log.bind(console),
  info: console.info.bind(console),
  warn: console.warn.bind(console),
  error: console.error.bind(console),
};
const rendererConsoleThrottle = new Map<string, { count: number; firstAt: number; lastLoggedAt: number }>();

function serializeDiagnosticPart(value: unknown): string {
  if (value instanceof Error) {
    return `${value.name}: ${value.message}\n${value.stack ?? ""}`;
  }
  if (typeof value === "string") {
    return value;
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function appendDiagnosticLine(level: string, parts: unknown[]): void {
  let line = `${new Date().toISOString()} [${level}] ${parts.map(serializeDiagnosticPart).join(" ")}\n`;
  if (line.length > MAX_DIAGNOSTIC_LINE_CHARS) {
    line = `${line.slice(0, MAX_DIAGNOSTIC_LINE_CHARS)}... [truncated]\n`;
  }
  if (!diagnosticLogFile) {
    pendingDiagnosticLines.push(line);
    return;
  }
  queueDiagnosticLine(line);
}

function rotateDiagnosticLogIfNeeded(nextBytes: number): void {
  if (!diagnosticLogFile || diagnosticLogBytes + nextBytes <= MAX_DIAGNOSTIC_LOG_BYTES) {
    return;
  }
  try {
    const rotated = `${diagnosticLogFile}.1`;
    if (fs.existsSync(rotated)) {
      fs.unlinkSync(rotated);
    }
    if (fs.existsSync(diagnosticLogFile)) {
      fs.renameSync(diagnosticLogFile, rotated);
    }
    const header = `${new Date().toISOString()} [INFO] diagnostic_log_rotated max_bytes=${MAX_DIAGNOSTIC_LOG_BYTES}\n`;
    fs.writeFileSync(diagnosticLogFile, header, "utf-8");
    diagnosticLogBytes = Buffer.byteLength(header, "utf-8");
  } catch {
    diagnosticLogBytes = 0;
  }
}

function scheduleDiagnosticFlush(): void {
  if (diagnosticFlushScheduled || diagnosticWriteInFlight) {
    return;
  }
  diagnosticFlushScheduled = true;
  setTimeout(flushDiagnosticQueue, 75);
}

function queueDiagnosticLine(line: string): void {
  if (!diagnosticLogFile) {
    return;
  }
  const bytes = Buffer.byteLength(line, "utf-8");
  if (diagnosticWriteQueueBytes + bytes > MAX_DIAGNOSTIC_QUEUE_BYTES) {
    const dropped = `${new Date().toISOString()} [WARN] diagnostic_log_queue_full dropped_line_bytes=${bytes}\n`;
    diagnosticWriteQueue = dropped;
    diagnosticWriteQueueBytes = Buffer.byteLength(dropped, "utf-8");
    scheduleDiagnosticFlush();
    return;
  }
  diagnosticWriteQueue += line;
  diagnosticWriteQueueBytes += bytes;
  scheduleDiagnosticFlush();
}

function flushDiagnosticQueue(): void {
  diagnosticFlushScheduled = false;
  if (!diagnosticLogFile || diagnosticWriteInFlight || !diagnosticWriteQueue) {
    return;
  }
  const chunk = diagnosticWriteQueue;
  const bytes = diagnosticWriteQueueBytes;
  diagnosticWriteQueue = "";
  diagnosticWriteQueueBytes = 0;
  rotateDiagnosticLogIfNeeded(bytes);
  diagnosticWriteInFlight = true;
  fs.appendFile(diagnosticLogFile, chunk, "utf-8", () => {
    diagnosticWriteInFlight = false;
    diagnosticLogBytes += bytes;
    if (diagnosticWriteQueue) {
      scheduleDiagnosticFlush();
    }
  });
}

function normalizeRendererConsoleMessage(message: string): string {
  return message
    .replace(/\[\d{4}-\d{2}-\d{2}T[^"\]]+\]\s*/g, "")
    .replace(/req_\d+_[a-z0-9]+/gi, "req_*")
    .replace(/"stack":"[^"]+"/g, '"stack":"*"')
    .replace(/line":\d+/g, "line:*")
    .slice(0, 1000);
}

function shouldLogRendererConsole(level: number, message: string): boolean {
  if (level < 2) {
    return false;
  }
  const key = normalizeRendererConsoleMessage(message);
  const now = Date.now();
  const current = rendererConsoleThrottle.get(key);
  if (!current || now - current.firstAt > 30_000) {
    rendererConsoleThrottle.set(key, { count: 1, firstAt: now, lastLoggedAt: now });
    return true;
  }
  current.count += 1;
  if (current.count <= 3 || now - current.lastLoggedAt > 10_000) {
    current.lastLoggedAt = now;
    return true;
  }
  return false;
}

function installConsoleFileLogging(): void {
  console.log = (...args: unknown[]) => {
    originalConsole.log(...args);
    appendDiagnosticLine("INFO", args);
  };
  console.info = (...args: unknown[]) => {
    originalConsole.info(...args);
    appendDiagnosticLine("INFO", args);
  };
  console.warn = (...args: unknown[]) => {
    originalConsole.warn(...args);
    appendDiagnosticLine("WARN", args);
  };
  console.error = (...args: unknown[]) => {
    originalConsole.error(...args);
    appendDiagnosticLine("ERROR", args);
  };

  process.on("uncaughtException", (error) => {
    console.error("electron_uncaught_exception", error);
  });
  process.on("unhandledRejection", (reason) => {
    console.error("electron_unhandled_rejection", reason);
  });
}

function initializeDiagnosticLogging(): void {
  try {
    const logDir = path.join(app.getPath("userData"), "logs");
    fs.mkdirSync(logDir, { recursive: true });
    diagnosticLogFile = path.join(logDir, "main.log");
    const header = `${new Date().toISOString()} [INFO] MK Studio main process starting\n`;
    fs.writeFileSync(diagnosticLogFile, header, "utf-8");
    diagnosticLogBytes = Buffer.byteLength(header, "utf-8");
    if (pendingDiagnosticLines.length > 0) {
      const pending = pendingDiagnosticLines.join("");
      fs.appendFileSync(diagnosticLogFile, pending, "utf-8");
      diagnosticLogBytes += Buffer.byteLength(pending, "utf-8");
      pendingDiagnosticLines.length = 0;
    }
    console.log("diagnostic_log_file", diagnosticLogFile);
  } catch (error) {
    originalConsole.error("diagnostic_log_init_failed", error);
  }
}

installConsoleFileLogging();

// SỬA QUAN TRỌNG: Tắt tăng tốc GPU trên Windows để Transparency ổn định nhất
if (process.platform === "win32") {
  app.disableHardwareAcceleration();
}

// __filename và __dirname có sẵn trong CommonJS
// Không cần define lại từ import.meta.url

function resolveAppIconPath(): string | undefined {
  const candidate = path.join(__dirname, "..", "build", "icon.png");
  if (fs.existsSync(candidate)) {
    return candidate;
  }
  return undefined;
}

function getWindowStateSnapshot(win: BrowserWindow) {
  const bounds = win.getBounds();
  return {
    isMinimized: win.isMinimized(),
    isMaximized: win.isMaximized(),
    isEffectivelyMaximized: isWindowEffectivelyMaximized(win),
    isFullScreen: win.isFullScreen(),
    bounds,
  };
}

/**
 * Trên Windows, cửa sổ frameless (nhất là transparent) thường báo isMaximized() = false
 * dù đã gọi maximize() — khiến nút thu phóng chỉ gọi maximize() lặp lại thay vì thu nhỏ.
 * So khớp bounds với workArea để bù (Electron #12559, #9092).
 */
function isWindowEffectivelyMaximized(win: BrowserWindow): boolean {
  if (win.isMinimized()) {
    return false;
  }
  if (win.isMaximized()) {
    return true;
  }
  if (process.platform !== "win32") {
    return false;
  }
  try {
    const bounds = win.getBounds();
    const wa = screen.getDisplayMatching(bounds).workArea;
    /* DPI / làm tròn: nới hơn 12px để không bỏ sót trạng thái “đã full vùng làm việc” */
    const tol = 28;
    return (
      Math.abs(bounds.x - wa.x) <= tol &&
      Math.abs(bounds.y - wa.y) <= tol &&
      Math.abs(bounds.width - wa.width) <= tol &&
      Math.abs(bounds.height - wa.height) <= tol
    );
  } catch {
    return false;
  }
}

/** Bounds trước khi gọi maximize() — unmaximize() thường không tác dụng với frameless + transparent. */
const preMaximizeBounds = new WeakMap<BrowserWindow, Rectangle>();

function restoreWindowFromMaximized(win: BrowserWindow) {
  const saved = preMaximizeBounds.get(win);
  const normal = saved ?? win.getNormalBounds();
  win.unmaximize();
  const applyBounds = () => {
    if (win.isDestroyed()) {
      return;
    }
    win.setBounds(normal);
  };
  /* Windows frameless: luôn áp bounds đã lưu / getNormalBounds */
  if (process.platform === "win32") {
    applyBounds();
    setImmediate(() => {
      if (win.isDestroyed()) {
        return;
      }
      if (isWindowEffectivelyMaximized(win)) {
        applyBounds();
      }
    });
  } else if (isWindowEffectivelyMaximized(win)) {
    applyBounds();
  }
  preMaximizeBounds.delete(win);
}

function toggleMaximize(win: BrowserWindow) {
  if (win.isFullScreen()) {
    win.setFullScreen(false);
  }
  if (win.isMinimized()) {
    win.restore();
    return;
  }
  if (isWindowEffectivelyMaximized(win)) {
    restoreWindowFromMaximized(win);
    return;
  }
  preMaximizeBounds.set(win, win.getBounds());
  win.maximize();
}

// IPC Handlers
ipcMain.handle("system:browse-directory", async () => {
  try {
    console.log("ipc_browse_directory_start");
    const result = await dialog.showOpenDialog({
      properties: ["openDirectory"],
    });
    console.log("ipc_browse_directory_result", result);
    return { ok: !result.canceled, path: result.filePaths[0] };
  } catch (err) {
    console.error("ipc_browse_directory_error", err);
    return { ok: false, error: String(err) };
  }
});

ipcMain.handle("system:browse-file", async (_event, options) => {
  try {
    console.log("ipc_browse_file_start", options);
    const result = await dialog.showOpenDialog({
      properties: ["openFile"],
      filters: options?.filters || [],
    });
    return { ok: !result.canceled, path: result.filePaths[0] };
  } catch (err) {
    console.error("ipc_browse_file_error", err);
    return { ok: false, error: String(err) };
  }
});

ipcMain.handle("system:browse-files", async (_event, options) => {
  try {
    console.log("ipc_browse_files_start", options);
    const result = await dialog.showOpenDialog({
      properties: ["openFile", "multiSelections"],
      filters: options?.filters || [],
    });
    return { ok: !result.canceled, paths: result.filePaths };
  } catch (err) {
    console.error("ipc_browse_files_error", err);
    return { ok: false, error: String(err) };
  }
});

/** Khớp nền cửa sổ native với token sáng/tối (tránh viền/client lệch màu). */
const THEME_BG = { dark: "#0f0e0c", light: "#e8e4dc" } as const;

ipcMain.handle("system:sync-theme-background", (_event, theme: unknown) => {
  applyNativeThemeToWindows(theme);
  return undefined;
});

ipcMain.handle("system:window-action", (event, { action }) => {
  try {
    console.log("ipc_window_action_received", {
      action,
      senderUrl: event.sender.getURL(),
      timestamp: new Date().toISOString(),
    });
    // Use the sender's window first. Focus-based lookup is flaky with
    // frameless/transparent windows and can cause no-op titlebar actions.
    const win =
      BrowserWindow.fromWebContents(event.sender) ??
      BrowserWindow.getFocusedWindow() ??
      mainWindow;
    if (!win) return;
    console.log("ipc_window_action_before", {
      action,
      state: getWindowStateSnapshot(win),
    });
    if (action === "min") win.minimize();
    else if (action === "max") {
      toggleMaximize(win);
    }
    else if (action === "close") win.close();
    else if (action === "maximize") {
      win.setResizable(true);
      win.setMaximizable(true);
      win.setMinimumSize(760, 560);
      win.maximize();
    }
    else if (action === "reset-start") {
      if (win.isFullScreen()) {
        win.setFullScreen(false);
      }
      if (win.isMinimized()) {
        win.restore();
      } else if (isWindowEffectivelyMaximized(win)) {
        restoreWindowFromMaximized(win);
      }
      win.setMinimumSize(920, 640);
      win.setSize(920, 640);
      win.setResizable(false);
      win.setMaximizable(false);
      win.center();
    }
    console.log("ipc_window_action_after", {
      action,
      state: getWindowStateSnapshot(win),
    });
  } catch (err) {
    console.error("ipc_window_action_error", err);
  }
});

function getMkStudioWorkspaceRoot(): string {
  try {
    if (app.isPackaged) {
      return path.dirname(process.execPath);
    }
  } catch {
    /* ignore */
  }
  return path.resolve(__dirname, "..", "..");
}

const SETTINGS_FILE = path.join(getMkStudioWorkspaceRoot(), "settings.json");

function seedPortableSettingsFromUserData(): void {
  if (!app.isPackaged) {
    return;
  }
  try {
    const portableSettings = path.join(getMkStudioWorkspaceRoot(), "settings.json");
    const appDataSettings = path.join(app.getPath("userData"), "settings.json");
    if (fs.existsSync(portableSettings) || !fs.existsSync(appDataSettings)) {
      return;
    }
    fs.copyFileSync(appDataSettings, portableSettings);
    console.log("portable_settings_seeded", {
      from: appDataSettings,
      to: portableSettings,
    });
  } catch (error) {
    console.warn("portable_settings_seed_failed", error);
  }
}

function loadWindowState() {
  try {
    if (fs.existsSync(SETTINGS_FILE)) {
      const data = JSON.parse(fs.readFileSync(SETTINGS_FILE, "utf-8"));
      return data.window_state || { width: 1440, height: 960 };
    }
  } catch (e) {
    console.error("Failed to load window state", e);
  }
  return { width: 1440, height: 960 };
}

function saveWindowState(win: BrowserWindow) {
  try {
    const bounds = win.getBounds();
    let data: any = {};
    if (fs.existsSync(SETTINGS_FILE)) {
      try {
        data = JSON.parse(fs.readFileSync(SETTINGS_FILE, "utf-8"));
      } catch (e) {
        console.error("settings.json unreadable, skip window state save", e);
        return;
      }
    }
    data.window_state = {
      width: bounds.width,
      height: bounds.height,
      x: bounds.x,
      y: bounds.y,
    };
    fs.writeFileSync(SETTINGS_FILE, JSON.stringify(data, null, 2));
  } catch (e) {
    console.error("Failed to save window state", e);
  }
}

let mainWindow: BrowserWindow | null = null;
let cropToolWindow: BrowserWindow | null = null;
let downloadToolWindow: BrowserWindow | null = null;
let mergeToolWindow: BrowserWindow | null = null;
let backendHandle: BackendHandle | null = null;
let isQuitting = false;
let backendRestartCount = 0;
const BACKEND_MAX_RESTARTS = 5;
let backendRestartTimer: ReturnType<typeof setTimeout> | null = null;

function enableBackendWatchdog(): void {
  if (!backendHandle) return;
  const child = backendHandle.process;
  // Nếu process đã chết thì không watch được nữa
  if (child.exitCode !== null) return;
  child.on("exit", (code, signal) => {
    // Chỉ auto-restart nếu app chưa quit và code lỗi
    if (code === 0) return;
    if (isQuitting) return;
    backendRestartCount += 1;
    if (backendRestartCount > BACKEND_MAX_RESTARTS) {
      console.error("backend_restart_exceeded_max", { count: backendRestartCount });
      return;
    }
    console.log("backend_restart_watchdog", { code, signal, attempt: backendRestartCount });
    // Thông báo cho renderer backend đã ngắt
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("backend:disconnected", { reason: `exit_code_${code}` });
    }
    // Chờ 2s rồi restart
    if (backendRestartTimer) clearTimeout(backendRestartTimer);
    backendRestartTimer = setTimeout(async () => {
      console.log("backend_restart_spawning", { attempt: backendRestartCount });
      // Kill thủ công nếu còn sống
      killBackendTree(backendHandle);
      try {
        backendHandle = await startBackend();
        await waitForBackendReady(backendHandle.url, { maxAttempts: 120, intervalMs: 500 });
        console.log("backend_restart_ok", backendHandle?.url);
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send("backend:reconnected", { url: backendHandle.url });
        }
        enableBackendWatchdog();
      } catch (err) {
        console.error("backend_restart_failed", err);
        // Thử lại 1 lần nữa sau 5s
        setTimeout(async () => {
          try {
            backendHandle = await startBackend();
            await waitForBackendReady(backendHandle.url);
            if (mainWindow && !mainWindow.isDestroyed()) {
              mainWindow.webContents.send("backend:reconnected", { url: backendHandle.url });
            }
            enableBackendWatchdog();
          } catch (err2) {
            console.error("backend_restart_retry_failed", err2);
          }
        }, 5000);
      }
    }, 2000);
  });
}

/** Dừng Python backend: SIGTERM trên macOS/Linux (uvicorn thoát gọn), kill trực tiếp trên Windows. */
function shutdownBackend(handle: BackendHandle | null): void {
  if (!handle) {
    return;
  }
  const child = handle.process;
  if (child.exitCode !== null) {
    return;
  }
  try {
    if (process.platform === "win32") {
      child.kill();
    } else {
      child.kill("SIGTERM");
      const t = setTimeout(() => {
        if (child.exitCode === null) {
          try {
            child.kill("SIGKILL");
          } catch {
            /* ignore */
          }
        }
      }, 3000);
      child.once("exit", () => clearTimeout(t));
    }
  } catch {
    /* ignore */
  }
}

function applyNativeThemeToWindows(theme: unknown): void {
  const t = theme === "light" || theme === "dark" ? theme : "dark";
  const color = THEME_BG[t];
  try {
    nativeTheme.themeSource = t === "light" ? "light" : "dark";
  } catch {
    /* ignore */
  }
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.setBackgroundColor(color);
    try {
      // Sync caption overlay với theme (Electron ≥ 14, Windows 10+).
      mainWindow.setTitleBarOverlay({
        color,
        symbolColor: t === "light" ? "#1f1d18" : "#ffffff",
        height: 32,
      });
    } catch {
      /* ignore — non-Windows hoặc API không sẵn sàng */
    }
  }
  if (cropToolWindow && !cropToolWindow.isDestroyed()) {
    cropToolWindow.setBackgroundColor(color);
  }
  if (downloadToolWindow && !downloadToolWindow.isDestroyed()) {
    downloadToolWindow.setBackgroundColor(color);
  }
  if (mergeToolWindow && !mergeToolWindow.isDestroyed()) {
    mergeToolWindow.setBackgroundColor(color);
  }
}

const PRELOAD_SCRIPT = path.join(__dirname, "preload.js");

/**
 * Cửa sổ tool (crop, tool sau này): luôn thanh tiêu đề Windows gốc — frame, không frameless/transparent.
 * Khi thêm tool mới: tạo BrowserWindow chỉ qua hàm này để đồng bộ hành vi.
 */
type ToolBrowserWindowOptions = {
  title: string;
  width: number;
  height: number;
  minWidth?: number;
  minHeight?: number;
  backgroundColor?: string;
  nativeFrame?: boolean;
};

function createToolBrowserWindow(options: ToolBrowserWindowOptions): BrowserWindow {
  const appIcon = resolveAppIconPath();
  const nativeFrame = options.nativeFrame === true;
  return new BrowserWindow({
    title: options.title,
    width: options.width,
    height: options.height,
    minWidth: options.minWidth ?? 400,
    minHeight: options.minHeight ?? 300,
    show: false,
    frame: nativeFrame,
    ...(nativeFrame
      ? {}
      : {
          titleBarStyle: "hidden" as const,
          titleBarOverlay: {
            color: THEME_BG.dark,
            symbolColor: "#ffffff",
            height: 32,
          },
        }),
    transparent: false,
    backgroundColor: options.backgroundColor ?? THEME_BG.dark,
    ...(appIcon ? { icon: appIcon } : {}),
    webPreferences: {
      preload: PRELOAD_SCRIPT,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
}

const THEME_STORAGE_SCRIPT = `(() => { try { const t = localStorage.getItem("mk-studio-theme"); return t === "light" || t === "dark" ? t : "dark"; } catch (e) { return "dark"; } })()`;

function syncBrowserWindowBackgroundFromThemeStorage(win: BrowserWindow): void {
  win.webContents.once("did-finish-load", async () => {
    if (win.isDestroyed()) {
      return;
    }
    try {
      const raw = await win.webContents.executeJavaScript(THEME_STORAGE_SCRIPT);
      const t: "light" | "dark" = raw === "light" || raw === "dark" ? raw : "dark";
      win.setBackgroundColor(THEME_BG[t]);
    } catch {
      win.setBackgroundColor(THEME_BG.dark);
    }
  });
}

function setupToolWindowChrome(win: BrowserWindow): void {
  win.once("ready-to-show", () => {
    if (win.isDestroyed()) {
      return;
    }
    win.setMenu(null);
    win.show();
  });
  syncBrowserWindowBackgroundFromThemeStorage(win);
}

function buildCropToolQuery(payload: { sessionId: string | null; launchOrigin: string }): Record<string, string> {
  const query: Record<string, string> = {
    cropTool: "1",
    launchOrigin: payload.launchOrigin,
  };
  if (payload.sessionId) {
    query.sessionId = payload.sessionId;
  }
  return query;
}

function loadCropToolWindowContents(win: BrowserWindow, payload: { sessionId: string | null; launchOrigin: string }) {
  const devUrl = process.env.MK_STUDIO_RENDERER_URL;
  const distHtmlPath = path.resolve(__dirname, "..", "dist", "index.html");
  const query = buildCropToolQuery(payload);
  if (devUrl) {
    const u = new URL(devUrl);
    Object.entries(query).forEach(([key, value]) => {
      u.searchParams.set(key, value);
    });
    void win.loadURL(u.toString());
  } else {
    void win.loadFile(distHtmlPath, { query });
  }
}

function buildDownloadToolQuery(payload: { launchOrigin: string }): Record<string, string> {
  return {
    downloadTool: "1",
    launchOrigin: payload.launchOrigin,
  };
}

function loadDownloadToolWindowContents(win: BrowserWindow, payload: { launchOrigin: string }) {
  const devUrl = process.env.MK_STUDIO_RENDERER_URL;
  const distHtmlPath = path.resolve(__dirname, "..", "dist", "index.html");
  const query = buildDownloadToolQuery(payload);
  if (devUrl) {
    const u = new URL(devUrl);
    Object.entries(query).forEach(([key, value]) => {
      u.searchParams.set(key, value);
    });
    void win.loadURL(u.toString());
  } else {
    void win.loadFile(distHtmlPath, { query });
  }
}

ipcMain.handle(
  "system:open-crop-tool-window",
  async (_event, payload: { sessionId: string | null; launchOrigin: string }) => {
    if (cropToolWindow && !cropToolWindow.isDestroyed()) {
      cropToolWindow.focus();
      return;
    }

    cropToolWindow = createToolBrowserWindow({
      title: "Cắt ảnh — MK Studio",
      width: 1040,
      height: 780,
      minWidth: 520,
      minHeight: 400,
    });

    setupToolWindowChrome(cropToolWindow);

    cropToolWindow.on("closed", () => {
      cropToolWindow = null;
    });

    loadCropToolWindowContents(cropToolWindow, payload);
  },
);

ipcMain.handle(
  "system:open-download-tool-window",
  async (_event, payload: { launchOrigin: string }) => {
    if (downloadToolWindow && !downloadToolWindow.isDestroyed()) {
      loadDownloadToolWindowContents(downloadToolWindow, payload);
      downloadToolWindow.focus();
      return;
    }

    downloadToolWindow = createToolBrowserWindow({
      title: "Tải truyện — MK Studio",
      width: 1040,
      height: 780,
      minWidth: 520,
      minHeight: 400,
      nativeFrame: true,
    });

    setupToolWindowChrome(downloadToolWindow);

    downloadToolWindow.on("closed", () => {
      downloadToolWindow = null;
    });

    loadDownloadToolWindowContents(downloadToolWindow, payload);
  },
);

ipcMain.handle("system:open-merge-tool-window", async () => {
  if (mergeToolWindow && !mergeToolWindow.isDestroyed()) {
    mergeToolWindow.focus();
    return;
  }
  mergeToolWindow = createToolBrowserWindow({
    title: "Ghép video — MK Studio",
    width: 740,
    height: 540,
    minWidth: 480,
    minHeight: 360,
    nativeFrame: true,
  });
  setupToolWindowChrome(mergeToolWindow);
  mergeToolWindow.on("closed", () => { mergeToolWindow = null; });
  loadMergeToolWindowContents(mergeToolWindow);
});

ipcMain.handle("system:notify-main-window", (event, payload: NotifyMainWindowPayload) => {
  const sender = BrowserWindow.fromWebContents(event.sender);
  if (!mainWindow || mainWindow.isDestroyed() || !sender || sender === mainWindow) {
    return;
  }
  if (payload.type === "open-editor") {
    mainWindow.webContents.send("app:navigate", { view: "editor" });
    mainWindow.focus();
  } else if (payload.type === "project-changed") {
    mainWindow.webContents.send("app:project-changed");
  } else if (payload.type === "workflow-finished") {
    mainWindow.webContents.send("app:workflow-finished");
  } else if (payload.type === "session-registered") {
    mainWindow.webContents.send("app:session-registered", { sessionId: payload.sessionId });
  }
});

function getVisibleWorkAreaForBounds(bounds: Rectangle): Rectangle | null {
  const displays = screen.getAllDisplays();
  return (
    displays.find(({ workArea }) => {
      const overlapX = Math.max(
        0,
        Math.min(bounds.x + bounds.width, workArea.x + workArea.width) - Math.max(bounds.x, workArea.x),
      );
      const overlapY = Math.max(
        0,
        Math.min(bounds.y + bounds.height, workArea.y + workArea.height) - Math.max(bounds.y, workArea.y),
      );
      return overlapX >= 80 && overlapY >= 80;
    })?.workArea ?? null
  );
}

function resolveMainWindowBounds(state: { width?: number; height?: number; x?: number; y?: number }) {
  const primaryWorkArea = screen.getPrimaryDisplay().workArea;
  const width =
    Number.isFinite(state.width) && (state.width ?? 0) > 0
      ? Math.min(Number(state.width), primaryWorkArea.width)
      : 920;
  const height =
    Number.isFinite(state.height) && (state.height ?? 0) > 0
      ? Math.min(Number(state.height), primaryWorkArea.height)
      : 640;
  const bounds: Electron.BrowserWindowConstructorOptions = {
    width,
    height,
  };
  if (Number.isFinite(state.x) && Number.isFinite(state.y)) {
    const savedBounds = {
      x: Number(state.x),
      y: Number(state.y),
      width,
      height,
    };
    const visibleWorkArea = getVisibleWorkAreaForBounds(savedBounds);
    if (visibleWorkArea) {
      bounds.x = Math.min(Math.max(savedBounds.x, visibleWorkArea.x), visibleWorkArea.x + visibleWorkArea.width - width);
      bounds.y = Math.min(Math.max(savedBounds.y, visibleWorkArea.y), visibleWorkArea.y + visibleWorkArea.height - height);
    } else {
      console.warn("window_state_offscreen_ignored", savedBounds);
    }
  }
  return bounds;
}

function revealWindow(win: BrowserWindow, reason: string): void {
  if (win.isDestroyed() || win.isVisible()) {
    return;
  }
  console.log("browser_window_show", { reason, state: getWindowStateSnapshot(win) });
  win.setMenu(null);
  win.show();
}


let splashWindow: BrowserWindow | null = null;

function buildSplashHtml(): string {
  const bg = THEME_BG.dark;
  return `<!doctype html><html><head><meta charset="utf-8"><title>MK Studio</title>
<style>
  *{box-sizing:border-box}
  html,body{margin:0;height:100%;background:${bg};font-family:'Consolas','Courier New',monospace;font-weight:700;-webkit-user-select:none;overflow:hidden;image-rendering:pixelated}
  .wrap{height:100%;display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:12px;padding:0 16px}
  .logo{font-size:14px;color:#e9c987;letter-spacing:2px;text-shadow:2px 2px 0 #4a3520;line-height:1}
  .bar-wrap{width:100%;height:14px;border:2px solid #e9c987;background:#1a1408;box-shadow:inset 0 0 0 1px #0f0e0c;position:relative;overflow:hidden}
  .bar-fill{height:100%;width:0%;background:linear-gradient(90deg,#e85d04,#f48c06);transition:width 0.3s steps(10);box-shadow:0 0 6px rgba(232,93,4,0.6)}
  .pct{font-size:11px;color:#cbb98a;letter-spacing:1px;white-space:nowrap;min-width:54px;text-align:right;line-height:1}
  @keyframes blink{0%,100%{opacity:1}50%{opacity:0.3}}
  .blink{animation:blink 1s steps(2) infinite}
</style></head><body><div class="wrap">
  <div class="logo">MK</div>
  <div class="bar-wrap"><div class="bar-fill" id="bar"></div></div>
  <div class="pct blink" id="pct">...</div>
</div><script>
  window.addEventListener("message",(e)=>{
    if(!e.data) return;
    const bar=document.getElementById("bar");
    const pct=document.getElementById("pct");
    if(typeof e.data.pct==="number"&&bar&&pct){
      bar.style.width=e.data.pct+"%";
      pct.textContent=e.data.pct<100?e.data.pct+"%":"OK!";
      if(e.data.pct>=100)pct.classList.remove("blink");
    }
  });
</script></body></html>`;
}

function createSplashWindow(): void {
  if (splashWindow && !splashWindow.isDestroyed()) return;
  splashWindow = new BrowserWindow({
    width: 360,
    height: 56,
    frame: false,
    resizable: false,
    movable: true,
    skipTaskbar: false,
    alwaysOnTop: false,
    backgroundColor: THEME_BG.dark,
    show: false,
    webPreferences: { contextIsolation: true, nodeIntegration: false },
  });
  splashWindow.setMenu(null);
  splashWindow.once("ready-to-show", () => {
    splashWindow?.show();
  });
  const html = `data:text/html;charset=UTF-8,${encodeURIComponent(buildSplashHtml())}`;
  void splashWindow.loadURL(html);
  splashWindow.on("closed", () => { splashWindow = null; });
}

function setSplashStatus(text: string, pct?: number): void {
  if (!splashWindow || splashWindow.isDestroyed()) return;
  const payload = JSON.stringify({ text, pct: typeof pct === "number" ? Math.max(0, Math.min(100, Math.round(pct))) : undefined });
  splashWindow.webContents
    .executeJavaScript(`(()=>{const d=${payload};const bar=document.getElementById("bar");const pct=document.getElementById("pct");const msg=document.getElementById("msg");if(typeof d.pct==="number"&&bar&&pct){bar.style.width=d.pct+"%";pct.textContent=d.pct<100?d.pct+"%":"Ready!";if(d.pct>=100)pct.classList.remove("blink");}if(typeof d.text==="string"&&msg)msg.textContent=d.text;})()`)
    .catch(() => undefined);
}

function closeSplashWindow(): void {
  if (splashWindow && !splashWindow.isDestroyed()) {
    try { splashWindow.close(); } catch { /* ignore */ }
  }
  splashWindow = null;
}

function createWindow() {
  const distHtmlPath = path.resolve(__dirname, "..", "dist", "index.html");
  const devUrl = process.env.MK_STUDIO_RENDERER_URL;
  const state = loadWindowState();
  const appIcon = resolveAppIconPath();
  const persistedBounds = resolveMainWindowBounds(state);

  mainWindow = new BrowserWindow({
    title: "MK Studio",
    width: 920,
    height: 640,
    minWidth: 920,
    minHeight: 640,
    resizable: false,
    maximizable: false,
    show: false,
    frame: false,
    titleBarStyle: "hidden",
    titleBarOverlay: {
      color: THEME_BG.dark,
      symbolColor: "#ffffff",
      height: 32,
    },
    transparent: false,
    backgroundColor: THEME_BG.dark,
    ...(appIcon ? { icon: appIcon } : {}),
    webPreferences: {
      preload: PRELOAD_SCRIPT,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.center();


  mainWindow.webContents.once("did-finish-load", async () => {
    try {
      const raw = await mainWindow!.webContents.executeJavaScript(
        `(() => { try { const t = localStorage.getItem("mk-studio-theme"); return t === "light" || t === "dark" ? t : "dark"; } catch (e) { return "dark"; } })()`,
      );
      applyNativeThemeToWindows(raw);
    } catch {
      applyNativeThemeToWindows("dark");
    }
  });

  mainWindow.once("ready-to-show", () => {
    if (mainWindow) {
      revealWindow(mainWindow, "ready-to-show");
    }
    setTimeout(() => closeSplashWindow(), 150);
  });

  const showFallbackTimer = setTimeout(() => {
    if (mainWindow) {
      revealWindow(mainWindow, "fallback-timeout");
    }
    closeSplashWindow();
  }, 5000);

  mainWindow.webContents.once("did-finish-load", () => {
    clearTimeout(showFallbackTimer);
    if (mainWindow) {
      revealWindow(mainWindow, "did-finish-load");
    }
    setTimeout(() => closeSplashWindow(), 150);
  });

  mainWindow.on("maximize", () => {
    if (!mainWindow) return;
    console.log("browser_window_maximize", getWindowStateSnapshot(mainWindow));
  });

  mainWindow.on("unmaximize", () => {
    if (!mainWindow) return;
    console.log("browser_window_unmaximize", getWindowStateSnapshot(mainWindow));
  });

  mainWindow.on("restore", () => {
    if (!mainWindow) return;
    console.log("browser_window_restore", getWindowStateSnapshot(mainWindow));
  });

  mainWindow.on("minimize", () => {
    if (!mainWindow) return;
    console.log("browser_window_minimize", getWindowStateSnapshot(mainWindow));
  });

  mainWindow.on("close", () => {
    if (mainWindow) saveWindowState(mainWindow);
    for (const w of [cropToolWindow, downloadToolWindow, mergeToolWindow]) {
      if (w && !w.isDestroyed()) w.close();
    }
  });

  mainWindow.on("closed", () => {
    clearTimeout(showFallbackTimer);
    mainWindow = null;
  });

  mainWindow.webContents.on(
    "did-fail-load",
    (_event, errorCode, errorDescription, validatedUrl) => {
      if (mainWindow) {
        revealWindow(mainWindow, "did-fail-load");
      }
      console.error("electron_did_fail_load", {
        errorCode,
        errorDescription,
        validatedUrl,
      });
    },
  );

  mainWindow.webContents.on("console-message", (_event, level, message, line, sourceId) => {
    if (!shouldLogRendererConsole(level, message)) {
      return;
    }
    const compactMessage =
      message.length > 4000 ? `${message.slice(0, 4000)}... [truncated]` : message;
    console.log("renderer_console_message", { level, message: compactMessage, line, sourceId });
  });

  mainWindow.webContents.on("did-fail-provisional-load", (_event, errorCode, errorDescription, validatedUrl) => {
    console.error("electron_did_fail_provisional_load", {
      errorCode,
      errorDescription,
      validatedUrl,
    });
  });

  mainWindow.webContents.on("render-process-gone", (_event, details) => {
    console.error("electron_render_process_gone", details);
    if (mainWindow && !mainWindow.isDestroyed()) {
      revealWindow(mainWindow, "render-process-gone");
      dialog.showErrorBox(
        "Sự cố bộ nhớ (Renderer Crash)",
        `Giao diện ứng dụng bị quá tải bộ nhớ (${details.reason}). Hệ thống sẽ tự động tải lại giao diện.`
      );
      mainWindow.reload();
    }
  });

  if (devUrl) {
    void mainWindow.loadURL(devUrl);
  } else {
    void mainWindow.loadFile(distHtmlPath);
  }
}

app
  .whenReady()
  .then(async () => {
    initializeDiagnosticLogging();
    session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
      callback({
        responseHeaders: {
          ...details.responseHeaders,
          "Content-Security-Policy": [
            "default-src 'self' 'unsafe-inline' 'unsafe-eval' http://127.0.0.1:* http://localhost:* ws://127.0.0.1:* ws://localhost:*; script-src 'self' 'unsafe-inline' 'unsafe-eval' http://127.0.0.1:* http://localhost:*; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data: blob: http: https:; connect-src 'self' http://127.0.0.1:* http://localhost:* ws://127.0.0.1:* ws://localhost:*;",
          ],
        },
      });
    });
    seedPortableSettingsFromUserData();
    process.env.MK_STUDIO_WORKSPACE_ROOT = getMkStudioWorkspaceRoot();
    if (app.isPackaged) {
      process.env.MK_STUDIO_RESOURCES_PATH = process.resourcesPath;
    }
    console.log("electron_boot_context", {
      isPackaged: app.isPackaged,
      appPath: app.getAppPath(),
      userData: app.getPath("userData"),
      resourcesPath: process.resourcesPath,
      platform: process.platform,
      versions: process.versions,
    });
    createSplashWindow();
    setSplashStatus("Đang dọn tiến trình cũ…", 15);
    await killOrphanBackends();
    setSplashStatus("Đang khởi động backend…", 35);
    backendHandle = await startBackend();
    setSplashStatus("Đang chờ backend sẵn sàng…", 65);
    void waitForBackendReady(backendHandle.url)
      .then(() => {
        console.log("backend_health_ready", backendHandle?.url);
        setSplashStatus("Sẵn sàng — đang mở giao diện…", 100);
        createWindow();
        // Splash giữ tới khi renderer load xong (đóng trong did-finish-load)
      })
      .catch((err) => {
        console.error("backend_health_wait_failed", err);
        setSplashStatus("Backend phản hồi chậm — tiếp tục mở UI…", 90);
        createWindow();
      });
  })
  .catch((error) => {
    console.error("electron_window_boot_failed", error);
  });

app.on("before-quit", () => {
  isQuitting = true;
  if (backendRestartTimer) clearTimeout(backendRestartTimer);
  killBackendTree(backendHandle);
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    createWindow();
  }
});
function buildMergeToolQuery(): Record<string, string> {
  return { mergeTool: "1" };
}

function loadMergeToolWindowContents(win: BrowserWindow) {
  const devUrl = process.env.MK_STUDIO_RENDERER_URL;
  const distHtmlPath = path.resolve(__dirname, "..", "dist", "index.html");
  const query = buildMergeToolQuery();
  if (devUrl) {
    const u = new URL(devUrl);
    Object.entries(query).forEach(([key, value]) => {
      u.searchParams.set(key, value);
    });
    void win.loadURL(u.toString());
  } else {
    void win.loadFile(distHtmlPath, { query });
  }
}
