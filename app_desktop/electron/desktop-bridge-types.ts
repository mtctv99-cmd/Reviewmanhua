import type { NotifyMainWindowPayload } from "./ipc-types";

export type DesktopWindowAction = "min" | "max" | "close" | "maximize" | "reset-start";

export type CropToolWindowPayload = {
  sessionId: string | null;
  launchOrigin: "start_screen" | "editor";
};

export type DownloadToolWindowPayload = {
  launchOrigin: "start_screen" | "editor";
};

export type MergeToolWindowPayload = Record<string, never>;

export type DesktopDialogPickResult = {
  ok: boolean;
  path?: string;
  error?: string;
};

export type DesktopDialogPicksResult = {
  ok: boolean;
  paths: string[];
  error?: string;
};

export type DesktopBridge = {
  backendUrl: string;
  syncThemeBackground?: (theme: "light" | "dark") => Promise<void>;
  browseDirectory: () => Promise<DesktopDialogPickResult>;
  browseFile: (options: unknown) => Promise<DesktopDialogPickResult>;
  browseFiles: (options: unknown) => Promise<DesktopDialogPicksResult>;
  windowAction: (action: DesktopWindowAction) => Promise<void>;
  openCropToolWindow: (payload: CropToolWindowPayload) => Promise<void>;
  openDownloadToolWindow: (payload: DownloadToolWindowPayload) => Promise<void>;
  openMergeToolWindow: (payload?: MergeToolWindowPayload) => Promise<void>;
  notifyMainWindow: (payload: NotifyMainWindowPayload) => Promise<void>;
};

declare global {
  interface Window {
    mkStudioDesktop?: DesktopBridge;
  }
}
