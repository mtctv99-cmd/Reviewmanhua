import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { fetchJson } from "../api/client";
import { AppShell } from "../components/layout/AppShell";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Toaster } from "../components/ui";
import { CropModal } from "../features/downloadCrop/CropModal";
import { CropImportFolderModal } from "../features/downloadCrop/CropImportFolderModal";
import { CropResumeChoiceModal } from "../features/downloadCrop/CropResumeChoiceModal";
import { DownloadModal } from "../features/downloadCrop/DownloadModal";
import type { DownloadCropLaunchOrigin, DownloadCropSession } from "../features/downloadCrop/downloadCropShared";
import { EditorWorkspacePage } from "../pages/editor/EditorWorkspacePage";
import { StartScreenPage } from "../pages/start/StartScreenPage";

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

export type AppView = "start" | "editor";

/** Khi chạy trong Electron (preload), cắt ảnh mở cửa sổ riêng — không dùng modal phủ trên app. */
function hasCropToolWindowApi(): boolean {
  return typeof window.mkStudioDesktop?.openCropToolWindow === "function";
}

/** Một dialog workflow tại một thời điểm — tải, chọn tiếp/phiên mới cắt, hoặc cắt (fallback modal khi không có API). */
type ToolModalState =
  | { kind: "download" }
  | { kind: "crop_choice" }
  | { kind: "crop_import_folder" }
  | { kind: "crop"; sessionId: string | null };

const LAST_CROP_SESSION_STORAGE_KEY = "mk-studio:last-crop-session-id";

function readStoredLastCropSessionId(): string | null {
  try {
    if (typeof localStorage === "undefined") {
      return null;
    }
    return localStorage.getItem(LAST_CROP_SESSION_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function App() {
  const [view, setView] = useState<AppView>("start");
  const [toolModal, setToolModal] = useState<ToolModalState | null>(null);
  const [lastDownloadSessionId, setLastDownloadSessionId] = useState<string | null>(readStoredLastCropSessionId);
  const [toolOrigin, setToolOrigin] = useState<DownloadCropLaunchOrigin>("start_screen");
  const [editorRefreshToken, setEditorRefreshToken] = useState(0);
  const [importFolderBusy, setImportFolderBusy] = useState(false);
  const [importFolderError, setImportFolderError] = useState<string | null>(null);

  const clearWorkflowSession = useCallback(() => {
    setLastDownloadSessionId(null);
  }, []);

  useEffect(() => {
    try {
      if (lastDownloadSessionId) {
        localStorage.setItem(LAST_CROP_SESSION_STORAGE_KEY, lastDownloadSessionId);
      } else {
        localStorage.removeItem(LAST_CROP_SESSION_STORAGE_KEY);
      }
    } catch {
      /* ignore quota / private mode */
    }
  }, [lastDownloadSessionId]);

  useEffect(() => {
    const onNav = (e: Event) => {
      const d = (e as CustomEvent<{ view: string }>).detail;
      if (d?.view === "editor") setView("editor");
    };
    const onProject = () => setEditorRefreshToken((x) => x + 1);
    const onWorkflow = () => {
      clearWorkflowSession();
    };
    const onSession = (e: Event) => {
      const d = (e as CustomEvent<{ sessionId: string }>).detail;
      if (d?.sessionId) setLastDownloadSessionId(d.sessionId);
    };
    window.addEventListener("mk-studio-navigate", onNav);
    window.addEventListener("mk-studio-project-changed", onProject);
    window.addEventListener("mk-studio-workflow-finished", onWorkflow);
    window.addEventListener("mk-studio-session-registered", onSession);
    return () => {
      window.removeEventListener("mk-studio-navigate", onNav);
      window.removeEventListener("mk-studio-project-changed", onProject);
      window.removeEventListener("mk-studio-workflow-finished", onWorkflow);
      window.removeEventListener("mk-studio-session-registered", onSession);
    };
  }, [clearWorkflowSession]);

  const openCropToolWindow = useCallback(async (origin: DownloadCropLaunchOrigin, sessionId: string | null) => {
    if (hasCropToolWindowApi()) {
      await window.mkStudioDesktop.openCropToolWindow({ sessionId, launchOrigin: origin });
      return;
    }
    setToolOrigin(origin);
    setToolModal({ kind: "crop", sessionId });
  }, []);

  const openDownload = useCallback((origin: DownloadCropLaunchOrigin) => {
    setToolOrigin(origin);
    setToolModal({ kind: "download" });
  }, []);

  const runImportFolderThenOpenCropWindow = useCallback(async () => {
    if (!window.mkStudioDesktop?.browseDirectory) {
      return;
    }
    setImportFolderError(null);
    try {
      setImportFolderBusy(true);
      const pick = await window.mkStudioDesktop.browseDirectory();
      if (!pick.ok || !pick.path) {
        return;
      }
      const created = await fetchJson<ApiResponse<DownloadCropSession>>("/workflows/download-crop/session", {
        method: "POST",
        body: JSON.stringify({ launch_origin: toolOrigin }),
      });
      const loaded = await fetchJson<ApiResponse<DownloadCropSession>>(
        `/workflows/download-crop/${created.data.session_id}/load-from-dir`,
        {
          method: "POST",
          body: JSON.stringify({ source_dir: pick.path }),
        },
      );
      const sid = loaded.data.session_id;
      setLastDownloadSessionId(sid);
      setToolModal(null);
      await openCropToolWindow(toolOrigin, sid);
    } catch (reason) {
      setImportFolderError(reason instanceof Error ? reason.message : "Không nhập được ảnh từ thư mục.");
    } finally {
      setImportFolderBusy(false);
    }
  }, [toolOrigin, openCropToolWindow]);

  const openCrop = useCallback(
    (origin: DownloadCropLaunchOrigin) => {
      setToolOrigin(origin);
      if (lastDownloadSessionId) {
        setToolModal({ kind: "crop_choice" });
      } else if (hasCropToolWindowApi()) {
        setImportFolderError(null);
        setToolModal({ kind: "crop_import_folder" });
      } else {
        void openCropToolWindow(origin, null);
      }
    },
    [lastDownloadSessionId, openCropToolWindow],
  );

  const closeToolModal = useCallback(() => {
    setImportFolderError(null);
    setToolModal(null);
  }, []);

  const handleCropResumeFromChoice = useCallback(() => {
    if (!lastDownloadSessionId) {
      return;
    }
    const sid = lastDownloadSessionId;
    setToolModal(null);
    void openCropToolWindow(toolOrigin, sid);
  }, [lastDownloadSessionId, toolOrigin, openCropToolWindow]);

  const handleCropNewSessionFromChoice = useCallback(() => {
    setLastDownloadSessionId(null);
    setImportFolderError(null);
    if (hasCropToolWindowApi()) {
      setToolModal({ kind: "crop_import_folder" });
    } else {
      void openCropToolWindow(toolOrigin, null);
    }
  }, [toolOrigin, openCropToolWindow]);

  const modalPortalHost =
    typeof document !== "undefined" ? document.getElementById("modal-portal") : null;

  const toolModalLayer =
    toolModal === null || !modalPortalHost
      ? null
      : createPortal(
          <>
            {toolModal.kind === "crop_choice" ? (
              <CropResumeChoiceModal
                onResume={handleCropResumeFromChoice}
                onNewSession={handleCropNewSessionFromChoice}
                onCancel={closeToolModal}
              />
            ) : null}
            {toolModal.kind === "crop_import_folder" ? (
              <CropImportFolderModal
                busy={importFolderBusy}
                errorMessage={importFolderError}
                onPickFolder={() => void runImportFolderThenOpenCropWindow()}
                onCancel={closeToolModal}
              />
            ) : null}
            {toolModal.kind === "download" ? (
              <DownloadModal
                launchOrigin={toolOrigin}
                onClose={closeToolModal}
                onDownloadComplete={(sessionId) => setLastDownloadSessionId(sessionId)}
                onChooseCrop={(sessionId) => {
                  setLastDownloadSessionId(sessionId);
                  setToolModal(null);
                  void openCropToolWindow(toolOrigin, sessionId);
                }}
                onSavedDownloadsOnly={clearWorkflowSession}
              />
            ) : null}
            {toolModal.kind === "crop" && !hasCropToolWindowApi() ? (
              <CropModal
                sessionId={toolModal.sessionId}
                launchOrigin={toolOrigin}
                onClose={closeToolModal}
                onOpenEditor={() => setView("editor")}
                onProjectChanged={() => setEditorRefreshToken((value) => value + 1)}
                onWorkflowFinished={clearWorkflowSession}
                onSessionRegistered={(sid) => {
                  setLastDownloadSessionId(sid);
                  setToolModal((prev) =>
                    prev?.kind === "crop" ? { kind: "crop", sessionId: sid } : prev,
                  );
                }}
              />
            ) : null}
          </>,
          modalPortalHost,
        );

  return (
    <ErrorBoundary>
      <Toaster />
      <AppShell currentView={view}>
        {view === "start" ? (
          <StartScreenPage
            onOpenEditor={() => setView("editor")}
            onOpenDownload={() => openDownload("start_screen")}
            onOpenCrop={() => openCrop("start_screen")}
            hasCropSession={Boolean(lastDownloadSessionId)}
          />
        ) : null}
        {view === "editor" ? (
          <EditorWorkspacePage
            onBack={() => setView("start")}
            onOpenDownload={() => openDownload("editor")}
            onOpenCrop={() => openCrop("editor")}
            hasCropSession={Boolean(lastDownloadSessionId)}
            refreshToken={editorRefreshToken}
          />
        ) : null}
        {toolModalLayer}
      </AppShell>
    </ErrorBoundary>
  );
}
