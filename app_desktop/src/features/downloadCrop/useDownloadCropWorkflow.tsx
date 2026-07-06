import { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";

import { fetchJson, getDesktopBridge } from "../../api/client";
import { showToast } from "../../components/ui";
import { SessionManager } from "../../services/SessionManager";
import { CropImportFolderModal } from "../cropEditor/CropImportFolderModal";
import { CropModal } from "../cropEditor/CropModal";
import { CropResumeChoiceModal } from "../cropEditor/CropResumeChoiceModal";
import { DownloadModal } from "./DownloadModal";
import type {
  CropSessionSummary,
  DownloadCropLaunchOrigin,
  DownloadCropSession,
} from "./downloadCropShared";
import type { ApiResponse } from "../../api/types";

type ToolModalState =
  | { kind: "download" }
  | { kind: "crop_resume_choice"; sessionId: string }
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

  const clearWorkflowSession = useCallback(() => {
    setLastDownloadSessionId(null);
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
    if (lastDownloadSessionId) {
      return;
    }

    async function fetchLastSession() {
      try {
        const response = await fetchJson<ApiResponse<CropSessionSummary[]>>("/workflows/download-crop/sessions");
        if (!response.ok || response.data.length === 0) {
          return;
        }
        const sessionWithDraft = response.data.find(
          (session) => session.has_crop_draft && session.downloaded_count > 0,
        );
        if (sessionWithDraft) {
          setLastDownloadSessionId(sessionWithDraft.session_id);
        }
      } catch {
        /* ignore */
      }
    }

    void fetchLastSession();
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
    return () => {
      window.removeEventListener("mk-studio-navigate", onNav);
      window.removeEventListener("mk-studio-project-changed", onProject);
      window.removeEventListener("mk-studio-workflow-finished", onWorkflow);
      window.removeEventListener("mk-studio-session-registered", onSession);
    };
  }, [clearWorkflowSession, onOpenEditor, onProjectChanged]);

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

  const linkSessionToCurrentProject = useCallback(async (sessionId: string, saveDir?: string | null) => {
    await fetchJson<ApiResponse<DownloadCropSession>>(
      `/workflows/download-crop/${sessionId}/project-link`,
      {
        method: "POST",
        body: JSON.stringify({ save_dir: saveDir ?? null }),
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
      setImportFolderError("API desktop không khả dụng. Hãy mở bằng Electron để chọn thư mục ảnh.");
      return;
    }
    setImportFolderError(null);
    try {
      setImportFolderBusy(true);
      const pick = await desktop.browseDirectory();
      if (!pick.ok || !pick.path) {
        return;
      }
      const savePick = await desktop.browseDirectory();
      if (!savePick.ok || !savePick.path) {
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
          timeout: 5 * 60 * 1000,
        },
      );
      await lockSessionSaveDirectory(loaded.data.session_id, savePick.path);
      const sessionId = loaded.data.session_id;
      if (toolOrigin === "editor") {
        await linkSessionToCurrentProject(sessionId, savePick.path);
      }
      setLastDownloadSessionId(sessionId);
      setToolModal(null);
      await openCropToolWindow(toolOrigin, sessionId);
    } catch (reason) {
      setImportFolderError(reason instanceof Error ? reason.message : "Không nhập được ảnh từ thư mục.");
    } finally {
      setImportFolderBusy(false);
    }
  }, [linkSessionToCurrentProject, lockSessionSaveDirectory, openCropToolWindow, toolOrigin]);

  const openCrop = useCallback(
    (origin: DownloadCropLaunchOrigin) => {
      setToolOrigin(origin);
      if (lastDownloadSessionId) {
        setToolModal({ kind: "crop_resume_choice", sessionId: lastDownloadSessionId });
        return;
      }
      setToolModal({ kind: "crop_import_folder" });
    },
    [lastDownloadSessionId],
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
    setToolModal({ kind: "crop_import_folder" });
  }, []);

  const handleDownloadComplete = useCallback(
    (sessionId: string) => {
      setLastDownloadSessionId(sessionId);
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
            onResume={() => {
              if (resumeBusy) return;
              void handleResumeSession(toolModal.sessionId);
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
          <DownloadModal
            launchOrigin={toolOrigin}
            onClose={closeToolModal}
            onDownloadComplete={handleDownloadComplete}
            onChooseCrop={(sessionId) => {
              void handleChooseCropFromDownload(sessionId);
            }}
            onSavedDownloadsOnly={clearWorkflowSession}
          />
        ) : null}
        {toolModal.kind === "crop" && !hasCropToolWindowApi() ? (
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
    onOpenEditor,
    onProjectChanged,
    resumeBusy,
    runImportFolderThenOpenCropWindow,
    toolModal,
    toolOrigin,
  ]);

  return {
    hasCropSession: Boolean(lastDownloadSessionId),
    openDownload,
    openCrop,
    modalLayer,
  };
}
