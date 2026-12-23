import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

import { APP_VERSION } from "../lib/appVersion";
import { getDesktopBridge } from "../api/client";
import { useEventStream } from "../hooks/useEventStream";
import { CropModal } from "../features/cropEditor/CropModal";
import type { DownloadCropLaunchOrigin } from "../features/downloadCrop/downloadCropShared";

type CropToolWindowRootProps = {
  sessionId: string | null;
  launchOrigin: DownloadCropLaunchOrigin;
  remoteWeb?: boolean;
};

export function CropToolWindowRoot({ sessionId, launchOrigin, remoteWeb = false }: CropToolWindowRootProps) {
  const desktop = getDesktopBridge();
  const [resolvedSessionId, setResolvedSessionId] = useState<string | null>(sessionId);
  // Bắt SSE crop:suggest_progress / crop:heuristic_suggested — trước đây cửa sổ
  // standalone không mount useEventStream nên progress bar đứng yên.
  useEventStream(!remoteWeb);

  useEffect(() => {
    setResolvedSessionId(sessionId);
  }, [sessionId]);

  useEffect(() => {
    document.documentElement.classList.add("crop-tool-window");
    const prevTitle = document.title;
    document.title = `Cắt ảnh · MK Studio v${APP_VERSION}`;
    return () => {
      document.documentElement.classList.remove("crop-tool-window");
      document.title = prevTitle;
    };
  }, []);

  const handleCloseWindow = async () => {
    if (remoteWeb) return;
    try {
      await invoke("close_current_window");
    } catch {
      window.close();
    }
  };

  return (
    <CropModal
      presentation="standalone"
      remoteWeb={remoteWeb}
      sessionId={resolvedSessionId}
      launchOrigin={launchOrigin}
      onClose={handleCloseWindow}
      onOpenEditor={async () => {
        void desktop?.notifyMainWindow({ type: "open-editor" });
        await handleCloseWindow();
      }}
      onProjectChanged={() => {
        void desktop?.notifyMainWindow({ type: "project-changed" });
      }}
      onWorkflowFinished={async () => {
        void desktop?.notifyMainWindow({ type: "workflow-finished" });
        await handleCloseWindow();
      }}
      onSessionRegistered={(sid) => {
        setResolvedSessionId(sid);
        void desktop?.notifyMainWindow({ type: "session-registered", sessionId: sid });
      }}
    />
  );
}
