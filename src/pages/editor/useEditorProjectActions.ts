import { useCallback, useState } from "react";

import { fetchJson, getDesktopBridge } from "../../api/client";
import { showToast } from "../../components/ui";
import { createLogger } from "../../lib/logger";
import type { ApiResponse, Frame, ProjectSummary } from "./editorTypes";

const logger = createLogger("EditorProjectActions");

type UseEditorProjectActionsArgs = {
  project: ProjectSummary | null;
  frames: Frame[];
  selectedFrameIndex: number;
  setFrames: React.Dispatch<React.SetStateAction<Frame[]>>;
  setSelectedFrameIndex: React.Dispatch<React.SetStateAction<number>>;
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
  setSaveText: React.Dispatch<React.SetStateAction<string>>;
  setProjectDirtyState: (dirty: boolean) => void;
  clearSaveTextResetTimer: () => void;
  ensureAutosavesSettled: (failureMessage: string) => Promise<void>;
  resetSaveTextWithMessage: (message: string, delayMs?: number) => void;
  discardPendingAutosaves: () => void;
  refreshWorkspaceState: (forceFresh?: boolean, clearDrafts?: boolean) => Promise<void>;
  activeJobId: string | null;
  setActiveJobId: React.Dispatch<React.SetStateAction<string | null>>;
  onBack?: () => void;
};

export function useEditorProjectActions({
  project,
  frames,
  setFrames,
  setSelectedFrameIndex,
  setStatusText,
  setSaveText,
  setProjectDirtyState,
  clearSaveTextResetTimer,
  ensureAutosavesSettled,
  resetSaveTextWithMessage,
  discardPendingAutosaves,
  refreshWorkspaceState,
  activeJobId,
  setActiveJobId,
  onBack,
}: Omit<UseEditorProjectActionsArgs, "selectedFrameIndex">) {
  const [frameDeletePending, setFrameDeletePending] = useState<number | null>(null);
  const [clearAllPending, setClearAllPending] = useState(false);
  const [closeProjectDiscardPending, setCloseProjectDiscardPending] = useState(false);
  const [openProjectPending, setOpenProjectPending] = useState(false);

  const isUnsavedDraftWithoutPath = useCallback((summary: ProjectSummary | null) => {
    if (!summary || summary.path) {
      return false;
    }
    return Boolean((summary.dirty || summary.frame_count > 0 || (summary.name ?? "").trim()));
  }, []);

  const shouldOfferDiscardClose = useCallback(() => {
    return isUnsavedDraftWithoutPath(project);
  }, [isUnsavedDraftWithoutPath, project]);

  const closeProject = useCallback(async (saveChanges: boolean) => {
    setStatusText(saveChanges ? "Đang lưu và đóng dự án…" : "Đang đóng dự án…");

    if (activeJobId) {
      try {
        await fetchJson<ApiResponse<Record<string, unknown>>>(`/pipeline/cancel-job/${activeJobId}`, {
          method: "POST",
        }).catch(() => undefined);
        setActiveJobId(null);
      } catch {
        // ignore cleanup failure
      }
    }

    clearSaveTextResetTimer();
    discardPendingAutosaves();

    if (saveChanges) {
      try {
        await ensureAutosavesSettled("Tự động lưu vừa thất bại. Hãy lưu lại thành công trước khi rời dự án.");
      } catch (err) {
        logger.warn("Pre-close autosave check failed", { error: err });
      }
    }

    await fetchJson("/projects/close", {
      method: "POST",
      body: JSON.stringify({ save_changes: saveChanges }),
    });

    let cleanupTimeout: number | null = null;
    fetchJson("/projects/cleanup-cache", {
      method: "POST",
    })
      .then(() => {
        if (cleanupTimeout !== null) window.clearTimeout(cleanupTimeout);
      })
      .catch((cleanupErr) => {
        logger.warn("Cache cleanup failed (non-critical)", { error: cleanupErr });
        if (cleanupTimeout !== null) window.clearTimeout(cleanupTimeout);
      });
    cleanupTimeout = window.setTimeout(() => undefined, 3000);

    setStatusText("Đã đóng dự án.");
    onBack?.();
  }, [
    activeJobId,
    clearSaveTextResetTimer,
    discardPendingAutosaves,
    ensureAutosavesSettled,
    onBack,
    setActiveJobId,
    setStatusText,
  ]);

    const handleReturnToStart = useCallback(async () => {
    try {
      // Nếu có path hoặc có thể lưu -> lưu và đóng, ngược lại đóng ngay
      await closeProject(true);
    } catch (reason) {
      // Nếu không lưu được (do draft chưa có file), đóng ngay lập tức
      await closeProject(false);
    }
  }, [closeProject]);

  const handleDiscardCloseProject = useCallback(async () => {
    try {
      setCloseProjectDiscardPending(false);
      await closeProject(false);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "Không thể đóng dự án hiện tại.";
      setStatusText(message);
      showToast.error(message);
    }
  }, [closeProject, setStatusText]);

  const handleSaveProject = useCallback(async () => {
    clearSaveTextResetTimer();
    setSaveText("Đang lưu…");
    try {
      await ensureAutosavesSettled("Tự động lưu vừa thất bại. Hãy sửa lỗi lưu trước khi bấm Lưu.");
      
      let targetPath = project?.path ?? null;
      if (!targetPath) {
        const defaultName = (project?.name || "Du_An_Moi").replace(/[<>:"/\\|?*]/g, "_");
        const desktop = getDesktopBridge();
        if (desktop?.saveFile) {
          const res = await desktop.saveFile({
            defaultPath: `${defaultName}.mk`,
            filters: [{ name: "Dự án MK", extensions: ["mk", "json"] }],
          });
          if (!res.ok || !res.path) {
            resetSaveTextWithMessage("Đã hủy lưu", 1000);
            return;
          }
          targetPath = res.path;
        }
      }

      await fetchJson<ApiResponse<ProjectSummary>>("/projects/save", {
        method: "POST",
        body: JSON.stringify({ path: targetPath }),
      });
      setProjectDirtyState(false);
      resetSaveTextWithMessage("Đã lưu", 1200);
      showToast.success("Đã lưu dự án thành công.");
      await refreshWorkspaceState();
    } catch (reason) {
      setProjectDirtyState(true);
      resetSaveTextWithMessage(reason instanceof Error ? reason.message : "Lưu thất bại");
    }
  }, [
    clearSaveTextResetTimer,
    ensureAutosavesSettled,
    project?.name,
    project?.path,
    refreshWorkspaceState,
    resetSaveTextWithMessage,
    setProjectDirtyState,
    setSaveText,
  ]);

  const handleCloseProject = useCallback(async () => {
    try {
      await handleReturnToStart();
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "Không thể đóng dự án hiện tại.";
      setStatusText(message);
      showToast.error(message);
    }
  }, [handleReturnToStart, setStatusText]);

  const requestDeleteFrame = useCallback((index: number) => {
    setFrameDeletePending(index);
  }, []);

  const confirmDeleteFrame = useCallback(async () => {
    if (frameDeletePending === null) {
      return;
    }
    const index = frameDeletePending;
    setFrameDeletePending(null);
    try {
      await fetchJson(`/projects/current/frames/${index}/delete`, { method: "POST" });
      setFrames((prev) => prev.filter((frame) => frame.index !== index).map((frame, i) => ({ ...frame, index: i })));
      const nextLength = Math.max(0, frames.length - 1);
      setSelectedFrameIndex((current) => {
        if (nextLength === 0) {
          return 0;
        }
        if (current === index) {
          return Math.min(index, nextLength - 1);
        }
        if (current > index) {
          return Math.max(0, current - 1);
        }
        return Math.min(current, nextLength - 1);
      });
    } catch {
      setStatusText("Không xóa được dòng.");
    }
  }, [frameDeletePending, frames.length, setFrames, setSelectedFrameIndex, setStatusText]);

  const handleUndo = useCallback(async () => {
    try {
      await fetchJson<ApiResponse<{ applied: boolean; frame_count: number }>>("/projects/current/undo", {
        method: "POST",
        body: "{}",
      });
      setStatusText("Đã hoàn tác.");
      await refreshWorkspaceState();
    } catch {
      setStatusText("Hoàn tác thất bại.");
    }
  }, [refreshWorkspaceState, setStatusText]);

  const handleRedo = useCallback(async () => {
    try {
      await fetchJson<ApiResponse<{ applied: boolean; frame_count: number }>>("/projects/current/redo", {
        method: "POST",
        body: "{}",
      });
      setStatusText("Đã làm lại.");
      await refreshWorkspaceState();
    } catch {
      setStatusText("Làm lại thất bại.");
    }
  }, [refreshWorkspaceState, setStatusText]);

  const confirmClearAllFrames = useCallback(async () => {
    setClearAllPending(false);
    try {
      await fetchJson<ApiResponse<{ ok: boolean; frame_count: number }>>("/projects/current/frames/clear-all", {
        method: "POST",
        body: "{}",
      });
      setSelectedFrameIndex(0);
      setFrames([]);
      setStatusText("Đã xóa toàn bộ ảnh và văn bản.");
    } catch {
      setStatusText("Không xóa sạch được dự án.");
    }
  }, [setFrames, setSelectedFrameIndex, setStatusText]);

  const handleInsertFrame = useCallback(async (index: number) => {
    try {
      const response = await fetchJson<ApiResponse<Frame>>("/projects/current/frames", {
        method: "POST",
        body: JSON.stringify({ insert_at: index }),
      });
      if (response.data) {
        const newFrames = [...frames];
        newFrames.splice(index, 0, response.data);
        setFrames(newFrames.map((frame, i) => ({ ...frame, index: i })));
        setSelectedFrameIndex(index);
      }
    } catch {
      setStatusText("Không chèn được dòng.");
    }
  }, [frames, setFrames, setSelectedFrameIndex, setStatusText]);

  const handleOpenProject = useCallback(async () => {
    if (openProjectPending) {
      return;
    }
    const desktopApi = getDesktopBridge();
    if (!desktopApi) {
      showToast.error("Không tìm thấy API desktop. Thử tải lại (ví dụ Alt+R).");
      return;
    }

    let targetPath: string | null = null;
    try {
      const resp = await desktopApi.browseFile({
        filters: [{ name: "Dự án MK", extensions: ["mk", "json"] }],
      });
      if (resp.ok && resp.path) {
        targetPath = resp.path;
      } else {
        return;
      }
    } catch {
      showToast.error("Không mở được hộp thoại chọn file.");
      return;
    }

    setOpenProjectPending(true);
    setStatusText("Đang mở dự án…");
    try {
      if (activeJobId) {
        await fetchJson<ApiResponse<Record<string, unknown>>>(
          `/pipeline/cancel-job/${activeJobId}`,
          { method: "POST" },
        ).catch(() => undefined);
        setActiveJobId(null);
      }
      discardPendingAutosaves();
      await fetchJson<ApiResponse<unknown>>("/projects/open", {
        method: "POST",
        body: JSON.stringify({ path: targetPath }),
      });
      await refreshWorkspaceState(true, true);
      setSelectedFrameIndex(0);
      setStatusText("Đã mở dự án.");
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "Không mở được dự án.";
      setStatusText(message);
      showToast.error(message);
    } finally {
      setOpenProjectPending(false);
    }
  }, [
    activeJobId,
    discardPendingAutosaves,
    openProjectPending,
    refreshWorkspaceState,
    setActiveJobId,
    setSelectedFrameIndex,
    setStatusText,
  ]);

  return {
    frameDeletePending,
    setFrameDeletePending,
    clearAllPending,
    setClearAllPending,
    closeProjectDiscardPending,
    setCloseProjectDiscardPending,
    requestDeleteFrame,
    confirmDeleteFrame,
    handleUndo,
    handleRedo,
    confirmClearAllFrames,
    handleInsertFrame,
    openProjectPending,
    handleOpenProject,
    handleSaveProject,
    handleCloseProject,
    handleDiscardCloseProject,
    handleImportFiles: undefined,
  };
}
