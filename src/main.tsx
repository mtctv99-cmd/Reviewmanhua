import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { initTauriAdapter } from "./api/tauriAdapter";
import { ensureLocalApiToken, getRemoteCropWebSession } from "./api/localApiAuth";
import { DownloadToolWindowRoot } from "./app/DownloadToolWindowRoot";
import { CropToolWindowRoot } from "./app/CropToolWindowRoot";
import { MergeToolWindowRoot } from "./app/MergeToolWindowRoot";
import { ThemeProvider } from "./theme/ThemeContext";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Button, Toaster } from "./components/ui";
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
const root = ReactDOM.createRoot(document.getElementById("root") as HTMLElement);

/**
 * Tool window (download/crop/merge) có store toast riêng theo module nên cần
 * <Toaster/> ngay trong cây của cửa sổ đó; App (main window) đã tự render
 * Toaster bên trong nên chỉ dùng helper này cho tool windows.
 */
function renderToolWindow(content: React.ReactNode) {
  root.render(
    <React.StrictMode>
      <ErrorBoundary>
        <ThemeProvider>
          <Toaster />
          {content}
        </ThemeProvider>
      </ErrorBoundary>
    </React.StrictMode>,
  );
}

function render() {
  const remoteCrop = getRemoteCropWebSession();
  if (remoteCrop) {
    renderToolWindow(
      <CropToolWindowRoot
        sessionId={remoteCrop.sessionId}
        launchOrigin={remoteCrop.launchOrigin}
        remoteWeb
      />,
    );
  } else if (downloadTool) {
    renderToolWindow(<DownloadToolWindowRoot launchOrigin={downloadTool.launchOrigin} />);
  } else if (cropTool) {
    renderToolWindow(
      <CropToolWindowRoot sessionId={cropTool.sessionId} launchOrigin={cropTool.launchOrigin} />,
    );
  } else if (mergeTool) {
    renderToolWindow(<MergeToolWindowRoot />);
  } else {
    root.render(
      <React.StrictMode>
        <App />
      </React.StrictMode>,
    );
  }
}

function renderBootstrap(error?: string) {
  root.render(
    <React.StrictMode>
      <ThemeProvider>
        <main className="error-boundary">
          <div className="error-boundary-content">
            <h2>{error ? "Không thể khởi động MK Studio" : "Đang khởi động MK Studio…"}</h2>
            <p role={error ? "alert" : "status"} className={error ? "error-message" : undefined}>
              {error || "Đang kết nối dịch vụ nội bộ…"}
            </p>
            {error && <Button onClick={() => void bootstrap()}>Thử lại</Button>}
          </div>
        </main>
      </ThemeProvider>
    </React.StrictMode>,
  );
}

let bootstrapping = false;
async function bootstrap() {
  if (bootstrapping) return;
  bootstrapping = true;
  renderBootstrap();
  try {
    // Mỗi cửa sổ phải có địa chỉ listener và token trước mọi fetch/SSE/ảnh.
    await ensureLocalApiToken();
    render();
  } catch (reason) {
    renderBootstrap(
      reason instanceof Error ? reason.message : "Không kết nối được dịch vụ nội bộ của MK Studio.",
    );
  } finally {
    bootstrapping = false;
  }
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

void bootstrap();

