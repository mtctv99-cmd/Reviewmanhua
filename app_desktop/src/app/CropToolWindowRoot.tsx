import { useEffect, useState } from "react";

import { getDesktopBridge } from "../api/client";
import { CropToolNotebook } from "../features/downloadCrop/CropToolNotebook";
import type { DownloadCropLaunchOrigin } from "../features/downloadCrop/downloadCropShared";

type CropToolWindowRootProps = {
  sessionId: string | null;
  launchOrigin: DownloadCropLaunchOrigin;
};

export function CropToolWindowRoot({ sessionId, launchOrigin }: CropToolWindowRootProps) {
  const desktop = getDesktopBridge();
  /** Sync when a new session is created from “pick image folder” in crop (initial URL may lack sessionId). */
  const [resolvedSessionId, setResolvedSessionId] = useState<string | null>(sessionId);

  useEffect(() => {
    setResolvedSessionId(sessionId);
  }, [sessionId]);

  useEffect(() => {
    document.documentElement.classList.add("crop-tool-window");
    const prevTitle = document.title;
    document.title = "Cắt ảnh — MK Studio";
    return () => {
      document.documentElement.classList.remove("crop-tool-window");
      document.title = prevTitle;
    };
  }, []);

  return (
    <CropToolNotebook
      presentation="standalone"
      sessionId={resolvedSessionId}
      launchOrigin={launchOrigin}
      onClose={() => {
        window.close();
      }}
      onOpenEditor={() => {
        void desktop?.notifyMainWindow({ type: "open-editor" });
      }}
      onProjectChanged={() => {
        void desktop?.notifyMainWindow({ type: "project-changed" });
      }}
      onWorkflowFinished={() => {
        void desktop?.notifyMainWindow({ type: "workflow-finished" });
      }}
      onSessionRegistered={(sid) => {
        setResolvedSessionId(sid);
        void desktop?.notifyMainWindow({ type: "session-registered", sessionId: sid });
      }}
    />
  );
}
