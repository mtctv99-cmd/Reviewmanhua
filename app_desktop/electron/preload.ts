console.log("preload_script_loading");
import { contextBridge, ipcRenderer } from "electron";

type NotifyMainWindowPayload =
  | { type: "open-editor" }
  | { type: "project-changed" }
  | { type: "workflow-finished" }
  | { type: "session-registered"; sessionId: string };

contextBridge.exposeInMainWorld("mkStudioDesktop", {
  backendUrl: process.env.MK_STUDIO_BACKEND_URL ?? "http://127.0.0.1:8765",
  browseDirectory: () => ipcRenderer.invoke("system:browse-directory"),
  browseFile: (options: any) => ipcRenderer.invoke("system:browse-file", options),
  browseFiles: (options: any) => ipcRenderer.invoke("system:browse-files", options),
  windowAction: (action: string) => ipcRenderer.invoke("system:window-action", { action }),
  openCropToolWindow: (payload: { sessionId: string | null; launchOrigin: string }) =>
    ipcRenderer.invoke("system:open-crop-tool-window", payload),
  notifyMainWindow: (payload: NotifyMainWindowPayload) =>
    ipcRenderer.invoke("system:notify-main-window", payload),
});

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
