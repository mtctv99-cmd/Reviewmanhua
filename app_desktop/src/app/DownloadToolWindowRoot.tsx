import { useEffect } from "react";

import { getDesktopBridge } from "../api/client";
import { DownloadModal } from "../features/downloadCrop/DownloadModal";
import type { DownloadCropLaunchOrigin } from "../features/downloadCrop/downloadCropShared";

type DownloadToolWindowRootProps = {
  launchOrigin: DownloadCropLaunchOrigin;
};

export function DownloadToolWindowRoot({ launchOrigin }: DownloadToolWindowRootProps) {
  const desktop = getDesktopBridge();

  useEffect(() => {
    document.documentElement.classList.add("crop-tool-window");
    const prevTitle = document.title;
    document.title = "Tải truyện · MK Studio";
    return () => {
      document.documentElement.classList.remove("crop-tool-window");
      document.title = prevTitle;
    };
  }, []);

  return (
    <DownloadModal
      presentation="standalone"
      launchOrigin={launchOrigin}
      onClose={() => {
        window.close();
      }}
      onDownloadComplete={(sessionId) => {
        void desktop?.notifyMainWindow({ type: "session-registered", sessionId });
      }}
      onChooseCrop={(sessionId) => {
        void desktop?.openCropToolWindow({ sessionId, launchOrigin });
        window.close();
      }}
      onSavedDownloadsOnly={() => {
        void desktop?.notifyMainWindow({ type: "open-editor" });
        void desktop?.notifyMainWindow({ type: "workflow-finished" });
        window.close();
      }}
    />
  );
}
