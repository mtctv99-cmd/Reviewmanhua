import { contextBridge, ipcRenderer } from "electron";

import type {
  CropToolWindowPayload,
  DesktopBridge,
  DesktopWindowAction,
} from "./desktop-bridge-types";
import type { NotifyMainWindowPayload } from "./ipc-types";

const desktopBridge: DesktopBridge = {
  backendUrl: process.env.MK_STUDIO_BACKEND_URL ?? "http://127.0.0.1:8765",
  syncThemeBackground: (theme: "light" | "dark") =>
    ipcRenderer.invoke("system:sync-theme-background", theme),
  browseDirectory: () => ipcRenderer.invoke("system:browse-directory"),
  browseFile: (options: unknown) => ipcRenderer.invoke("system:browse-file", options),
  browseFiles: (options: unknown) => ipcRenderer.invoke("system:browse-files", options),
  windowAction: (action: DesktopWindowAction) => ipcRenderer.invoke("system:window-action", { action }),
  openCropToolWindow: (payload: CropToolWindowPayload) =>
    ipcRenderer.invoke("system:open-crop-tool-window", payload),
  notifyMainWindow: (payload: NotifyMainWindowPayload) =>
    ipcRenderer.invoke("system:notify-main-window", payload),
};

contextBridge.exposeInMainWorld("mkStudioDesktop", desktopBridge);

ipcRenderer.on("app:navigate", (_event, payload: { view: string }) => {
  window.dispatchEvent(new CustomEvent("mk-studio-navigate", { detail: payload }));
});
ipcRenderer.on("app:project-changed", () => {
  window.dispatchEvent(new CustomEvent("mk-studio-project-changed"));
});
ipcRenderer.on("app:workflow-finished", () => {
  window.dispatchEvent(new CustomEvent("mk-studio-workflow-finished"));
});
ipcRenderer.on("app:session-registered", (_event, payload: { sessionId: string }) => {
  window.dispatchEvent(new CustomEvent("mk-studio-session-registered", { detail: payload }));
});
