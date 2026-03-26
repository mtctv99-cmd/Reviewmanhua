import React from "react";
import ReactDOM from "react-dom/client";

import { App } from "./app/App";
import { CropToolWindowRoot } from "./app/CropToolWindowRoot";
import type { DownloadCropLaunchOrigin } from "./features/downloadCrop/downloadCropShared";
import "./styles/index.css";

function parseCropToolParams(): { sessionId: string | null; launchOrigin: DownloadCropLaunchOrigin } | null {
  const params = new URLSearchParams(window.location.search);
  if (params.get("cropTool") !== "1") {
    return null;
  }
  const sessionId = params.get("sessionId");
  const originRaw = params.get("launchOrigin");
  const launchOrigin: DownloadCropLaunchOrigin =
    originRaw === "editor" || originRaw === "start_screen" ? originRaw : "start_screen";
  return { sessionId: sessionId || null, launchOrigin };
}

const cropTool = parseCropToolParams();
const rootEl = document.getElementById("root")!;

if (cropTool) {
  ReactDOM.createRoot(rootEl).render(
    <React.StrictMode>
      <CropToolWindowRoot sessionId={cropTool.sessionId} launchOrigin={cropTool.launchOrigin} />
    </React.StrictMode>,
  );
} else {
  ReactDOM.createRoot(rootEl).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
}
