import { contextBridge, ipcRenderer } from "electron";

import type {
  CropToolWindowPayload,
  DesktopBridge,
  DesktopWindowAction,
  DownloadToolWindowPayload,
  MergeToolWindowPayload,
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
  openDownloadToolWindow: (payload: DownloadToolWindowPayload) =>
    ipcRenderer.invoke("system:open-download-tool-window", payload),
  openMergeToolWindow: (payload?: MergeToolWindowPayload) =>
    ipcRenderer.invoke("system:open-merge-tool-window", payload ?? {}),
  notifyMainWindow: (payload: NotifyMainWindowPayload) =>
    ipcRenderer.invoke("system:notify-main-window", payload),
};

contextBridge.exposeInMainWorld("mkStudioDesktop", desktopBridge);

const _ipcListeners: Array<{ channel: string; handler: (...args: any[]) => void }> = [];

function _registerIpcListener(channel: string, handler: (...args: any[]) => void) {
  ipcRenderer.on(channel, handler);
  _ipcListeners.push({ channel, handler });
}

window.addEventListener("beforeunload", () => {
  for (const { channel, handler } of _ipcListeners) {
    ipcRenderer.removeListener(channel, handler);
  }
  _ipcListeners.length = 0;
});

_registerIpcListener("app:navigate", (_event, payload: { view: string }) => {
  window.dispatchEvent(new CustomEvent("mk-studio-navigate", { detail: payload }));
});
_registerIpcListener("app:project-changed", () => {
  window.dispatchEvent(new CustomEvent("mk-studio-project-changed"));
});
_registerIpcListener("app:workflow-finished", () => {
  window.dispatchEvent(new CustomEvent("mk-studio-workflow-finished"));
});
_registerIpcListener("app:session-registered", (_event, payload: { sessionId: string }) => {
  window.dispatchEvent(new CustomEvent("mk-studio-session-registered", { detail: payload }));
});
