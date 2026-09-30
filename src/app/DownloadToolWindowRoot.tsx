import { useEffect } from "react";
import { invoke } from "@tauri-apps/api/core";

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

  const handleCloseWindow = async () => {
    try {
      await invoke("close_current_window");
    } catch {
      window.close();
    }
  };

  return (
    <DownloadModal
      presentation="standalone"
      launchOrigin={launchOrigin}
      onClose={handleCloseWindow}
      onDownloadComplete={(sessionId) => {
        if (launchOrigin === "editor") {
          void desktop?.notifyMainWindow({ type: "download-completed", sessionId });
        }
      }}
      onChooseCrop={async (sessionId) => {
        void desktop?.openCropToolWindow({ sessionId, launchOrigin });
        await handleCloseWindow();
      }}
      onSavedDownloadsOnly={() => {
        // Chỉ thông báo lưu thành công, không đóng cửa sổ và không tự động nhảy vào editor để user có thể tải tiếp
        void desktop?.notifyMainWindow({ type: "workflow-finished" });
      }}
    />
  );
}
