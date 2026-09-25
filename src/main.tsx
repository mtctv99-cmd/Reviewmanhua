import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { initTauriAdapter } from "./api/tauriAdapter";
import { ensureLocalApiToken } from "./api/localApiAuth";
import { DownloadToolWindowRoot } from "./app/DownloadToolWindowRoot";
import { CropToolWindowRoot } from "./app/CropToolWindowRoot";
import { MergeToolWindowRoot } from "./app/MergeToolWindowRoot";
import { ThemeProvider } from "./theme/ThemeContext";
import { ErrorBoundary } from "./components/ErrorBoundary";
import type { DownloadCropLaunchOrigin } from "./features/downloadCrop/downloadCropShared";

import "./styles/tokens.css";
import "./styles/ui-scale.css";
import "./styles/00-fonts.css";
import "./styles/01-globals.css";
import "./styles/02-ui-kit.css";
import "./styles/03-shell-start.css";
import "./styles/04-modal.css";
import "./styles/05-download-crop.css";
import "./styles/06-forms-settings.css";
import "./styles/07-editor.css";
import "./styles/08-misc.css";
import "./styles/pixel-game-ui.css";
import "./styles/layout-fixes.css";
import "./styles/theme-claude-overrides.css";
import "./styles/index.css";
import "./styles/pixel-theme.css";

initTauriAdapter();

function render() {
  const rootEl = document.getElementById("root") as HTMLElement;

  if (downloadTool) {
    ReactDOM.createRoot(rootEl).render(
      <React.StrictMode>
        <ErrorBoundary>
          <ThemeProvider>
            <DownloadToolWindowRoot launchOrigin={downloadTool.launchOrigin} />
          </ThemeProvider>
        </ErrorBoundary>
      </React.StrictMode>,
    );
  } else if (cropTool) {
    ReactDOM.createRoot(rootEl).render(
      <React.StrictMode>
        <ErrorBoundary>
          <ThemeProvider>
            <CropToolWindowRoot sessionId={cropTool.sessionId} launchOrigin={cropTool.launchOrigin} />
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
}

// Lấy token API nội bộ trước khi render để mọi <img src="/assets/..."> có token từ frame đầu
void ensureLocalApiToken()
  .catch(() => null)
  .then((token) => {
    if (!token) {
      // Server chưa lên (khởi động muộn): retry ngắn rồi render, fetchJson tự retry token
      window.setTimeout(() => {
        void ensureLocalApiToken();
        render();
      }, 800);
      return;
    }
    render();
  });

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

function isMergeToolWindow(): boolean {
  return new URLSearchParams(window.location.search).get("mergeTool") === "1";
}

const downloadTool = parseDownloadToolParams();
const cropTool = parseCropToolParams();
const mergeTool = isMergeToolWindow();

