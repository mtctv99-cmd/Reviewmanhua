import { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";

import { fetchJson, getDesktopBridge } from "../../api/client";
import { showToast } from "../../components/ui";
import { SessionManager } from "../../services/SessionManager";
import { CropImportFolderModal } from "./CropImportFolderModal";
import { CropModal } from "./CropModal";
import { CropProjectSessionPickerModal } from "./CropProjectSessionPickerModal";
import { DownloadModal } from "./DownloadModal";
import type {
  CropSessionSummary,
  DownloadCropLaunchOrigin,
  DownloadCropSession,
  ProjectCropSessionList,
} from "./downloadCropShared";

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

type ToolModalState =
  | { kind: "download" }
  | { kind: "crop_sessions" }
  | { kind: "crop_project_sessions" }
  | { kind: "crop_import_folder" }
  | { kind: "crop"; sessionId: string | null };

const LAST_CROP_SESSION_STORAGE_KEY = "mk-studio:last-crop-session-id";

function hasCropToolWindowApi(): boolean {
  return typeof getDesktopBridge()?.openCropToolWindow === "function";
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
  const [projectCropSessions, setProjectCropSessions] = useState<ProjectCropSessionList>({
    has_project: false,
    project_path: null,
    sessions: [],
  });
  const [projectCropSessionsLoading, setProjectCropSessionsLoading] = useState(false);
  const [projectCropSessionsError, setProjectCropSessionsError] = useState<string | null>(null);
  const [cropSessions, setCropSessions] = useState<CropSessionSummary[]>([]);
  const [cropSessionsLoading, setCropSessionsLoading] = useState(false);
  const [cropSessionsError, setCropSessionsError] = useState<string | null>(null);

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

  const loadProjectCropSessions = useCallback(async () => {
    setProjectCropSessionsLoading(true);
    setProjectCropSessionsError(null);
    try {
      const response = await fetchJson<ApiResponse<ProjectCropSessionList>>(
        "/workflows/download-crop/project-sessions",
      );
      setProjectCropSessions(response.data);
    } catch (reason) {
      setProjectCropSessions({
        has_project: false,
        project_path: null,
        sessions: [],
      });
      setProjectCropSessionsError(
        reason instanceof Error ? reason.message : "Không tải được danh sách session crop.",
      );
    } finally {
      setProjectCropSessionsLoading(false);
    }
  }, []);

  const loadCropSessions = useCallback(async () => {
    setCropSessionsLoading(true);
    setCropSessionsError(null);
    try {
      const response = await fetchJson<ApiResponse<CropSessionSummary[]>>("/workflows/download-crop/sessions");
      setCropSessions(response.data);
    } catch (reason) {
      setCropSessions([]);
      setCropSessionsError(
        reason instanceof Error ? reason.message : "Không tải được danh sách session crop.",
      );
    } finally {
      setCropSessionsLoading(false);
    }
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
      setLastDownloadSessionId(sessionId);
      setToolModal(null);
      await openCropToolWindow(toolOrigin, sessionId);
    } catch (reason) {
      setImportFolderError(reason instanceof Error ? reason.message : "Không nhập được ảnh từ thư mục.");
    } finally {
      setImportFolderBusy(false);
    }
  }, [lockSessionSaveDirectory, openCropToolWindow, toolOrigin]);

  const openCrop = useCallback(
    (origin: DownloadCropLaunchOrigin) => {
      setToolOrigin(origin);
      if (origin === "editor") {
        setToolModal({ kind: "crop_project_sessions" });
        void loadProjectCropSessions();
        return;
      }
      setToolModal({ kind: "crop_sessions" });
      void loadCropSessions();
    },
    [loadCropSessions, loadProjectCropSessions],
  );

  const closeToolModal = useCallback(() => {
    setImportFolderError(null);
    setCropSessionsError(null);
    setProjectCropSessionsError(null);
    setToolModal(null);
  }, []);

  const handleOpenProjectCropSession = useCallback(
    async (session: CropSessionSummary) => {
      try {
        setProjectCropSessionsLoading(true);
        setProjectCropSessionsError(null);
        let resolvedSaveDir = session.save_dir?.trim() || "";
        if (!resolvedSaveDir) {
          resolvedSaveDir = (await promptForSaveDirectory()) ?? "";
          if (!resolvedSaveDir) {
            return;
          }
          await lockSessionSaveDirectory(session.session_id, resolvedSaveDir);
        }
        await linkSessionToCurrentProject(session.session_id, resolvedSaveDir);
        setLastDownloadSessionId(session.session_id);
        setToolModal(null);
        await openCropToolWindow("editor", session.session_id);
      } catch (reason) {
        setProjectCropSessionsError(
          reason instanceof Error ? reason.message : "Không mở được session crop.",
        );
      } finally {
        setProjectCropSessionsLoading(false);
      }
    },
    [linkSessionToCurrentProject, lockSessionSaveDirectory, openCropToolWindow, promptForSaveDirectory],
  );

  const handleOpenCropSession = useCallback(
    async (session: CropSessionSummary) => {
      try {
        setCropSessionsLoading(true);
        setCropSessionsError(null);
        let resolvedSaveDir = session.save_dir?.trim() || "";
        if (!resolvedSaveDir) {
          resolvedSaveDir = (await promptForSaveDirectory()) ?? "";
          if (!resolvedSaveDir) {
            return;
          }
          await lockSessionSaveDirectory(session.session_id, resolvedSaveDir);
        }
        setLastDownloadSessionId(session.session_id);
        setToolModal(null);
        await openCropToolWindow(toolOrigin, session.session_id);
      } catch (reason) {
        setCropSessionsError(
          reason instanceof Error ? reason.message : "Không mở được session crop.",
        );
      } finally {
        setCropSessionsLoading(false);
      }
    },
    [lockSessionSaveDirectory, openCropToolWindow, promptForSaveDirectory, toolOrigin],
  );

  const handleCreateProjectCropSession = useCallback(async () => {
    try {
      const desktop = getDesktopBridge();
      if (!desktop?.browseDirectory) {
        setProjectCropSessionsError("API desktop không khả dụng. Hãy mở app bằng Electron.");
        return;
      }
      setProjectCropSessionsLoading(true);
      setProjectCropSessionsError(null);

      const sourcePick = await desktop.browseDirectory();
      if (!sourcePick.ok || !sourcePick.path) {
        return;
      }

      const saveDir = await promptForSaveDirectory();
      if (!saveDir) {
        return;
      }

      const created = await fetchJson<ApiResponse<DownloadCropSession>>(
        "/workflows/download-crop/project-sessions",
        {
          method: "POST",
          body: JSON.stringify({
            launch_origin: "editor",
            source_dir: sourcePick.path,
            save_dir: saveDir,
          }),
          timeout: 5 * 60 * 1000,
        },
      );
      const sessionId = created.data.session_id;
      setLastDownloadSessionId(sessionId);
      setToolModal(null);
      await openCropToolWindow("editor", sessionId);
    } catch (reason) {
      setProjectCropSessionsError(
        reason instanceof Error ? reason.message : "Không tạo được session crop mới.",
      );
    } finally {
      setProjectCropSessionsLoading(false);
    }
  }, [openCropToolWindow, promptForSaveDirectory]);

  const handleCreateCropSession = useCallback(async () => {
    try {
      const desktop = getDesktopBridge();
      if (!desktop?.browseDirectory) {
        setCropSessionsError("API desktop không khả dụng. Hãy mở app bằng Electron.");
        return;
      }
      setCropSessionsLoading(true);
      setCropSessionsError(null);

      const sourcePick = await desktop.browseDirectory();
      if (!sourcePick.ok || !sourcePick.path) {
        return;
      }

      const saveDir = await promptForSaveDirectory();
      if (!saveDir) {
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
          body: JSON.stringify({ source_dir: sourcePick.path }),
          timeout: 5 * 60 * 1000,
        },
      );
      await lockSessionSaveDirectory(loaded.data.session_id, saveDir);
      setLastDownloadSessionId(loaded.data.session_id);
      setToolModal(null);
      await openCropToolWindow(toolOrigin, loaded.data.session_id);
    } catch (reason) {
      setCropSessionsError(
        reason instanceof Error ? reason.message : "Không tạo được session crop mới.",
      );
    } finally {
      setCropSessionsLoading(false);
    }
  }, [lockSessionSaveDirectory, openCropToolWindow, promptForSaveDirectory, toolOrigin]);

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
        {toolModal.kind === "crop_sessions" ? (
          <CropProjectSessionPickerModal
            projectPath={null}
            sessions={cropSessions}
            loading={cropSessionsLoading}
            errorMessage={cropSessionsError}
            leadText="Chọn một session crop đã lưu để mở lại, hoặc bấm New để tạo phiên mới."
            emptyDescription="Chưa có session nào. Bấm New để chọn thư mục ảnh nguồn rồi chọn thư mục lưu ảnh cắt."
            onOpenSession={handleOpenCropSession}
            onCreateNew={() => void handleCreateCropSession()}
            onCancel={closeToolModal}
          />
        ) : null}
        {toolModal.kind === "crop_project_sessions" ? (
          <CropProjectSessionPickerModal
            hasProject={projectCropSessions.has_project}
            projectPath={projectCropSessions.project_path}
            sessions={projectCropSessions.sessions}
            loading={projectCropSessionsLoading}
            errorMessage={projectCropSessionsError}
            onOpenSession={handleOpenProjectCropSession}
            onCreateNew={() => void handleCreateProjectCropSession()}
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
    cropSessions,
    cropSessionsError,
    cropSessionsLoading,
    handleChooseCropFromDownload,
    handleCreateCropSession,
    handleCreateProjectCropSession,
    handleDownloadComplete,
    handleOpenCropSession,
    handleOpenProjectCropSession,
    importFolderBusy,
    importFolderError,
    modalPortalHost,
    onOpenEditor,
    onProjectChanged,
    projectCropSessions,
    projectCropSessionsError,
    projectCropSessionsLoading,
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
