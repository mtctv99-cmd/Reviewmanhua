import type { Rectangle } from "electron";
import { app, BrowserWindow, ipcMain, dialog, screen } from "electron";
import * as fs from "node:fs";
import * as path from "node:path";

import { startBackend } from "./backend-process";

// SỬA QUAN TRỌNG: Tắt tăng tốc GPU trên Windows để Transparency ổn định nhất
if (process.platform === "win32") {
  app.disableHardwareAcceleration();
}

// __filename và __dirname có sẵn trong CommonJS
// Không cần define lại từ import.meta.url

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
    else if (action === "maximize") win.maximize(); // Lệnh cưỡng bức phóng to
    else if (action === "reset-start") {
      if (win.isFullScreen()) {
        win.setFullScreen(false);
      }
      if (win.isMinimized()) {
        win.restore();
      } else if (isWindowEffectivelyMaximized(win)) {
        restoreWindowFromMaximized(win);
      }
      win.setSize(920, 640);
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

const SETTINGS_FILE = path.resolve(__dirname, "..", "..", "settings.json");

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
      data = JSON.parse(fs.readFileSync(SETTINGS_FILE, "utf-8"));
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
const backendProcess = startBackend();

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

ipcMain.handle(
  "system:open-crop-tool-window",
  async (_event, payload: { sessionId: string | null; launchOrigin: string }) => {
    if (cropToolWindow && !cropToolWindow.isDestroyed()) {
      loadCropToolWindowContents(cropToolWindow, payload);
      cropToolWindow.focus();
      return;
    }

    cropToolWindow = new BrowserWindow({
      width: 1040,
      height: 780,
      minWidth: 520,
      minHeight: 400,
      show: false,
      frame: true,
      title: "Cắt ảnh — MK Studio",
      backgroundColor: "#181a1f",
      webPreferences: {
        preload: path.join(__dirname, "preload.js"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });

    cropToolWindow.once("ready-to-show", () => {
      cropToolWindow?.setMenu(null);
      cropToolWindow?.show();
    });

    cropToolWindow.on("closed", () => {
      cropToolWindow = null;
    });

    loadCropToolWindowContents(cropToolWindow, payload);
  },
);

type NotifyMainWindowPayload =
  | { type: "open-editor" }
  | { type: "project-changed" }
  | { type: "workflow-finished" }
  | { type: "session-registered"; sessionId: string };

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

function createWindow() {
  const preloadPath = path.join(__dirname, "preload.js");
  const distHtmlPath = path.resolve(__dirname, "..", "dist", "index.html");
  const devUrl = process.env.MK_STUDIO_RENDERER_URL;
  const state = loadWindowState();

  mainWindow = new BrowserWindow({
    width: 920,
    height: 640,
    minWidth: 760,
    minHeight: 560,
    show: false,
    frame: false,
    transparent: true, // Cực kỳ quan trọng
    hasShadow: false, // Tắt bóng mặc định của Windows nếu có
    backgroundColor: "#00000000", // Trong suốt hoàn toàn
    webPreferences: {
      preload: preloadPath,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.once("ready-to-show", () => {
    mainWindow?.setMenu(null);
    mainWindow?.show();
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
    if (cropToolWindow && !cropToolWindow.isDestroyed()) {
      cropToolWindow.close();
    }
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });

  mainWindow.webContents.on(
    "did-fail-load",
    (_event, errorCode, errorDescription, validatedUrl) => {
      console.error("electron_did_fail_load", {
        errorCode,
        errorDescription,
        validatedUrl,
      });
    },
  );

  mainWindow.webContents.on("render-process-gone", (_event, details) => {
    console.error("electron_render_process_gone", details);
  });

  if (devUrl) {
    void mainWindow.loadURL(devUrl);
  } else {
    void mainWindow.loadFile(distHtmlPath);
  }
}

app.whenReady().then(createWindow).catch((error) => {
  console.error("electron_window_boot_failed", error);
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    backendProcess.process.kill();
    app.quit();
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    createWindow();
  }
});
