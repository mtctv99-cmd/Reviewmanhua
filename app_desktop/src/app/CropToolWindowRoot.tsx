import { useEffect, useState } from "react";

import { CropModal } from "../features/downloadCrop/CropModal";
import type { DownloadCropLaunchOrigin } from "../features/downloadCrop/downloadCropShared";

type CropToolWindowRootProps = {
  sessionId: string | null;
  launchOrigin: DownloadCropLaunchOrigin;
};

export function CropToolWindowRoot({ sessionId, launchOrigin }: CropToolWindowRootProps) {
  const desktop = window.mkStudioDesktop;
  /** Đồng bộ khi tạo phiên mới từ «Chọn thư mục ảnh» trong cửa cắt (URL ban đầu có thể không có sessionId). */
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
    <CropModal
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
