import { useCallback, useEffect, useMemo, useState, lazy, Suspense } from "react";
import { createPortal } from "react-dom";
import { listen } from "@tauri-apps/api/event";

import { fetchJson, getDesktopBridge, NO_TIMEOUT } from "../../api/client";
import type { ApiResponse } from "../../api/types";
import { showToast } from "../../components/ui";
import { createLogger } from "../../lib/logger";
import { SessionManager } from "../../services/SessionManager";
import { CropImportFolderModal } from "../cropEditor/CropImportFolderModal";
import { CropResumeChoiceModal } from "../cropEditor/CropResumeChoiceModal";

const DownloadModal = lazy(() =>
  import("./DownloadModal").then((m) => ({ default: m.DownloadModal }))
);

const CropModal = lazy(() =>
  import("../cropEditor/CropModal").then((m) => ({ default: m.CropModal }))
);
import type {
  CropSessionSummary,
  DownloadCropLaunchOrigin,
  DownloadCropSession,
} from "./downloadCropShared";

const logger = createLogger("DownloadCropWorkflow");

type ToolModalState =
  | { kind: "download" }
  | { kind: "crop_resume_choice" }
  | { kind: "crop_import_folder" }
  | { kind: "crop"; sessionId: string | null };

const LAST_CROP_SESSION_STORAGE_KEY = "mk-studio:last-crop-session-id";

function hasCropToolWindowApi(): boolean {
  return typeof getDesktopBridge()?.openCropToolWindow === "function";
}

function hasDownloadToolWindowApi(): boolean {
  return typeof getDesktopBridge()?.openDownloadToolWindow === "function";
}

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

type UseDownloadCropWorkflowOptions = {
  onOpenEditor: () => void;
  onProjectChanged: () => void;
};

export function useDownloadCropWorkflow(options: UseDownloadCropWorkflowOptions) {
  const { onOpenEditor, onProjectChanged } = options;
  const [toolModal, setToolModal] = useState<ToolModalState | null>(null);
  const [lastDownloadSessionId, setLastDownloadSessionId] = useState<string | null>(readStoredLastCropSessionId);
  const [toolOrigin, setToolOrigin] = useState<DownloadCropLaunchOrigin>("start_screen");
  const [importFolderBusy, setImportFolderBusy] = useState(false);
  const [importFolderError, setImportFolderError] = useState<string | null>(null);
  const [resumeBusy, setResumeBusy] = useState(false);
  const [recentSessions, setRecentSessions] = useState<CropSessionSummary[]>([]);
  const [recentLoading, setRecentLoading] = useState(false);
  const [recentError, setRecentError] = useState("");

  const loadRecentSessions = useCallback(async () => {
    setRecentLoading(true);
    setRecentError("");
    try {
      const response = await fetchJson<ApiResponse<CropSessionSummary[]>>("/workflows/download-crop/sessions");
      setRecentSessions(response.data);
    } catch (reason) {
      setRecentError(reason instanceof Error ? reason.message : "Không tải được các phiên gần đây.");
    } finally {
      setRecentLoading(false);
    }
  }, []);

  const clearWorkflowSession = useCallback(() => {
    setLastDownloadSessionId(null);
  }, []);

  const linkSessionToCurrentProject = useCallback(async (sessionId: string, saveDir?: string | null) => {
    await fetchJson<ApiResponse<DownloadCropSession>>(
      `/workflows/download-crop/${sessionId}/project-link`,
      {
        method: "POST",
        body: JSON.stringify({ save_dir: saveDir ?? null }),
      },
    );
  }, []);

  useEffect(() => {
    SessionManager.cleanupOldSessions();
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
      const detail = (e as CustomEvent<{ view: string }>).detail;
      if (detail?.view === "editor") {
        onOpenEditor();
      }
    };
    const onProject = () => {
      onProjectChanged();
    };
    const onWorkflow = () => {
      clearWorkflowSession();
    };
    const onSession = (e: Event) => {
      const detail = (e as CustomEvent<{ sessionId: string }>).detail;
      if (detail?.sessionId) {
        setLastDownloadSessionId(detail.sessionId);
      }
    };

    window.addEventListener("mk-studio-navigate", onNav);
    window.addEventListener("mk-studio-project-changed", onProject);
    window.addEventListener("mk-studio-workflow-finished", onWorkflow);
    window.addEventListener("mk-studio-session-registered", onSession);

    // Cầu nối Tauri event từ cửa sổ tool (crop/download) → CustomEvent nội bộ.
    // Trước đây notifyMainWindow là no-op nên finalize ở cửa sổ crop không bao giờ
    // refresh/open editor ở cửa sổ chính.
    let unlisten: (() => void) | null = null;
    let disposed = false;
    void listen<{
      type: string;
      sessionId?: string;
    }>("mk-studio://main-notify", ({ payload }) => {
      switch (payload?.type) {
        case "open-editor":
          onOpenEditor();
          break;
        case "project-changed":
          onProjectChanged();
          break;
        case "workflow-finished":
          clearWorkflowSession();
          break;
        case "session-registered":
          if (payload.sessionId) {
            setLastDownloadSessionId(payload.sessionId);
          }
          break;
        case "download-completed":
          if (payload.sessionId && toolOrigin === "editor") {
            void linkSessionToCurrentProject(payload.sessionId).catch(() => undefined);
          }
          break;
      }
    })
      .then((fn) => {
        if (disposed) {
          fn();
        } else {
          unlisten = fn;
        }
      })
      .catch(() => undefined);

    return () => {
      disposed = true;
      unlisten?.();
      window.removeEventListener("mk-studio-navigate", onNav);
      window.removeEventListener("mk-studio-project-changed", onProject);
      window.removeEventListener("mk-studio-workflow-finished", onWorkflow);
      window.removeEventListener("mk-studio-session-registered", onSession);
    };
  }, [clearWorkflowSession, linkSessionToCurrentProject, onOpenEditor, onProjectChanged, toolOrigin]);

  const openCropToolWindow = useCallback(async (origin: DownloadCropLaunchOrigin, sessionId: string | null) => {
    const desktop = getDesktopBridge();
    if (desktop?.openCropToolWindow) {
      await desktop.openCropToolWindow({ sessionId, launchOrigin: origin });
      return;
    }
    setToolOrigin(origin);
    setToolModal({ kind: "crop", sessionId });
  }, []);

  const promptForSaveDirectory = useCallback(async () => {
    const desktop = getDesktopBridge();
    if (!desktop?.browseDirectory) {
      throw new Error("API desktop không khả dụng. Hãy mở app bằng Electron.");
    }
    const pick = await desktop.browseDirectory();
    if (!pick.ok || !pick.path) {
      return null;
    }
    return pick.path;
  }, []);

  const lockSessionSaveDirectory = useCallback(async (sessionId: string, saveDir: string) => {
    await fetchJson<ApiResponse<DownloadCropSession>>(
      `/workflows/download-crop/${sessionId}/crop/save-dir`,
      {
        method: "POST",
        body: JSON.stringify({ save_dir: saveDir }),
      },
    );
  }, []);

  const openDownload = useCallback((origin: DownloadCropLaunchOrigin) => {
    setToolOrigin(origin);
    const desktop = getDesktopBridge();
    if (desktop?.openDownloadToolWindow) {
      void desktop.openDownloadToolWindow({ launchOrigin: origin });
      return;
    }
    setToolModal({ kind: "download" });
  }, []);

  const runImportFolderThenOpenCropWindow = useCallback(async () => {
    const desktop = getDesktopBridge();
    if (!desktop?.browseDirectory) {
      const err = "API desktop không khả dụng. Hãy mở app bằng Electron hoặc Desktop.";
      logger.error(err);
      showToast.error(err);
      setImportFolderError(err);
      return;
    }
    setImportFolderError(null);
    try {
      setImportFolderBusy(true);
      logger.info("Mở hộp thoại chọn thư mục ảnh...");
      const pick = await desktop.browseDirectory();
      if (!pick.ok || !pick.path) {
        logger.info("Người dùng đã hủy chọn thư mục.");
        return;
      }
      logger.info(`Đã chọn thư mục: ${pick.path}. Đang tạo phiên làm việc...`);
      const created = await fetchJson<ApiResponse<DownloadCropSession>>("/workflows/download-crop/session", {
        method: "POST",
        body: JSON.stringify({ launch_origin: toolOrigin }),
      });
      const sid = created.data.session_id;
      setLastDownloadSessionId(sid);
      setToolModal(null);

      // Mở ngay cửa sổ CropToolWindow để người dùng thấy giao diện và thanh tiến trình nạp ảnh
      logger.info(`Session tạo thành công: ${sid}. Mở cửa sổ cắt và bắt đầu nạp ảnh...`);
      await openCropToolWindow(toolOrigin, sid);

      // Gọi API nạp ảnh nền (CropModal bên trong cửa sổ sẽ bắt SSE crop:load_progress và hiển thị %)
      void fetchJson<ApiResponse<DownloadCropSession>>(
        `/workflows/download-crop/${sid}/load-from-dir`,
        {
          method: "POST",
          body: JSON.stringify({ source_dir: pick.path }),
          timeout: NO_TIMEOUT,
        },
      ).then((loaded) => {
        const fileCount = loaded.data.downloaded_files?.length || 0;
        logger.info(`Đã nhập thành công ${fileCount} ảnh cho session ${sid}.`);
        showToast.success(`Đã nạp ${fileCount} ảnh từ thư mục.`);
      }).catch((reason) => {
        const err = reason instanceof Error ? reason.message : "Không nhập được ảnh từ thư mục.";
        logger.error("Lỗi khi nhập ảnh từ thư mục", reason);
        showToast.error(err);
      });
    } catch (reason) {
      const err = reason instanceof Error ? reason.message : "Không nhập được ảnh từ thư mục.";
      logger.error("Lỗi khi nhập ảnh từ thư mục", reason);
      showToast.error(err);
      setImportFolderError(err);
    } finally {
      setImportFolderBusy(false);
    }
  }, [openCropToolWindow, toolOrigin]);

  const openCrop = useCallback(
    (origin: DownloadCropLaunchOrigin) => {
      setToolOrigin(origin);
      setRecentSessions([]);
      setToolModal({ kind: "crop_resume_choice" });
      void loadRecentSessions();
    },
    [loadRecentSessions],
  );

  const closeToolModal = useCallback(() => {
    setImportFolderError(null);
    setToolModal(null);
  }, []);

  const handleResumeSession = useCallback(
    async (sessionId: string) => {
      try {
        setResumeBusy(true);
        if (toolOrigin === "editor") {
          const response = await fetchJson<ApiResponse<DownloadCropSession>>(
            `/workflows/download-crop/${sessionId}`,
          );
          const resolvedSaveDir = response.data.crop_draft?.save_dir?.trim() || "";
          if (resolvedSaveDir) {
            await linkSessionToCurrentProject(sessionId, resolvedSaveDir);
          }
        }
        setToolModal(null);
        await openCropToolWindow(toolOrigin, sessionId);
        setLastDownloadSessionId(sessionId);
      } catch (reason) {
        showToast.error(
          reason instanceof Error ? reason.message : "Không mở được phiên cắt.",
        );
      } finally {
        setResumeBusy(false);
      }
    },
    [linkSessionToCurrentProject, openCropToolWindow, toolOrigin],
  );

  const handleNewCropSession = useCallback(() => {
    setToolModal(null);
    void runImportFolderThenOpenCropWindow();
  }, [runImportFolderThenOpenCropWindow]);

  const handleDownloadComplete = useCallback(
    (sessionId: string) => {
      if (toolOrigin === "editor") {
        void linkSessionToCurrentProject(sessionId).catch(() => undefined);
      }
    },
    [linkSessionToCurrentProject, toolOrigin],
  );

  const handleChooseCropFromDownload = useCallback(
    async (sessionId: string) => {
      try {
        let resolvedSaveDir = "";
        if (toolOrigin === "editor") {
          const response = await fetchJson<ApiResponse<DownloadCropSession>>(
            `/workflows/download-crop/${sessionId}`,
          );
          resolvedSaveDir = response.data.crop_draft?.save_dir?.trim() || "";
          if (!resolvedSaveDir) {
            resolvedSaveDir = (await promptForSaveDirectory()) ?? "";
            if (!resolvedSaveDir) {
              return;
            }
            await lockSessionSaveDirectory(sessionId, resolvedSaveDir);
          }
          await linkSessionToCurrentProject(sessionId, resolvedSaveDir);
        }
        setLastDownloadSessionId(sessionId);
        setToolModal(null);
        await openCropToolWindow(toolOrigin, sessionId);
      } catch (reason) {
        showToast.error(
          reason instanceof Error ? reason.message : "Không mở được công cụ cắt cho session này.",
        );
      }
    },
    [linkSessionToCurrentProject, lockSessionSaveDirectory, openCropToolWindow, promptForSaveDirectory, toolOrigin],
  );

  const modalPortalHost = typeof document !== "undefined" ? document.getElementById("modal-portal") : null;

  const modalLayer = useMemo(() => {
    if (toolModal === null || !modalPortalHost) {
      return null;
    }
    return createPortal(
      <>
        {toolModal.kind === "crop_resume_choice" ? (
          <CropResumeChoiceModal
            sessions={recentSessions}
            loading={recentLoading}
            errorMessage={recentError}
            busy={resumeBusy}
            onRetry={() => void loadRecentSessions()}
            onResume={(sessionId) => {
              if (resumeBusy) return;
              void handleResumeSession(sessionId);
            }}
            onNewSession={handleNewCropSession}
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
        {toolModal.kind === "download" && !hasDownloadToolWindowApi() ? (
          <Suspense fallback={null}>
            <DownloadModal
              launchOrigin={toolOrigin}
              onClose={closeToolModal}
              onDownloadComplete={handleDownloadComplete}
              onChooseCrop={(sessionId) => {
                void handleChooseCropFromDownload(sessionId);
              }}
              onSavedDownloadsOnly={clearWorkflowSession}
            />
          </Suspense>
        ) : null}
        {toolModal.kind === "crop" && !hasCropToolWindowApi() ? (
          <Suspense fallback={null}>
            <CropModal
              sessionId={toolModal.sessionId}
              launchOrigin={toolOrigin}
              onClose={closeToolModal}
              onOpenEditor={onOpenEditor}
              onProjectChanged={onProjectChanged}
              onWorkflowFinished={clearWorkflowSession}
              onSessionRegistered={(sessionId) => {
                setLastDownloadSessionId(sessionId);
                setToolModal((prev) =>
                  prev?.kind === "crop" ? { kind: "crop", sessionId } : prev,
                );
              }}
            />
          </Suspense>
        ) : null}
      </>,
      modalPortalHost,
    );
  }, [
    clearWorkflowSession,
    closeToolModal,
    handleChooseCropFromDownload,
    handleDownloadComplete,
    handleNewCropSession,
    handleResumeSession,
    importFolderBusy,
    importFolderError,
    modalPortalHost,
    loadRecentSessions,
    onOpenEditor,
    onProjectChanged,
    resumeBusy,
    recentError,
    recentLoading,
    recentSessions,
    runImportFolderThenOpenCropWindow,
    toolModal,
    toolOrigin,
  ]);

  return {
    openDownload,
    openCrop,
    modalLayer,
  };
}


