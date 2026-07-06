import React from "react";
import ReactDOM from "react-dom/client";

import { App } from "./app/App";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ThemeProvider } from "./theme/ThemeContext";
import { CropToolWindowRoot } from "./app/CropToolWindowRoot";
import { DownloadToolWindowRoot } from "./app/DownloadToolWindowRoot";
import { MergeToolWindowRoot } from "./app/MergeToolWindowRoot";
import type { DownloadCropLaunchOrigin } from "./features/downloadCrop/downloadCropShared";
import "./styles/index.css";
import "./styles/pixel-theme.css";
import "./styles/pixel-game-ui.css";

/** Entry cửa sổ tool riêng (cropTool=1). Tool mới: thêm query + root tương ứng; Electron dùng createToolBrowserWindow trong main.ts. */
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

function parseDownloadToolParams(): { launchOrigin: DownloadCropLaunchOrigin } | null {
  const params = new URLSearchParams(window.location.search);
  if (params.get("downloadTool") !== "1") {
    return null;
  }
  const originRaw = params.get("launchOrigin");
  const launchOrigin: DownloadCropLaunchOrigin =
    originRaw === "editor" || originRaw === "start_screen" ? originRaw : "start_screen";
  return { launchOrigin };
}

function isMergeToolWindow(): boolean {
  return new URLSearchParams(window.location.search).get("mergeTool") === "1";
}

const cropTool = parseCropToolParams();
const downloadTool = parseDownloadToolParams();
const mergeTool = isMergeToolWindow();
const rootEl = document.getElementById("root")!;

if (cropTool) {
  ReactDOM.createRoot(rootEl).render(
    <React.StrictMode>
      <ErrorBoundary>
        <ThemeProvider>
          <CropToolWindowRoot sessionId={cropTool.sessionId} launchOrigin={cropTool.launchOrigin} />
        </ThemeProvider>
      </ErrorBoundary>
    </React.StrictMode>,
  );
} else if (downloadTool) {
  ReactDOM.createRoot(rootEl).render(
    <React.StrictMode>
      <ErrorBoundary>
        <ThemeProvider>
          <DownloadToolWindowRoot launchOrigin={downloadTool.launchOrigin} />
        </ThemeProvider>
      </ErrorBoundary>
    </React.StrictMode>,
  );
} else if (mergeTool) {
  ReactDOM.createRoot(rootEl).render(
    <React.StrictMode>
      <ErrorBoundary>
        <ThemeProvider>
          <MergeToolWindowRoot />
        </ThemeProvider>
      </ErrorBoundary>
    </React.StrictMode>,
  );
} else {
  ReactDOM.createRoot(rootEl).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
}
