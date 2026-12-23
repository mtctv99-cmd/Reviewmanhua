import { useCallback, useState } from "react";

import { fetchJson, getDesktopBridge } from "../../api/client";
import { showToast } from "../../components/ui";
import { createLogger } from "../../lib/logger";
import type { ApiResponse, Frame, ProjectSummary } from "./editorTypes";

const logger = createLogger("EditorProjectActions");

/**
 * Lỗi autosave chưa settle trước khi đóng dự án — handleReturnToStart PHẢI
 * rethrow thay vì fallback sang closeProject(false) (tránh âm thầm bỏ text).
 */
type AutosaveBlockedError = Error & { code?: "AUTOSAVE_PENDING" };

function markAutosaveBlockedError(error: Error): AutosaveBlockedError {
  const blocked = error as AutosaveBlockedError;
  blocked.code = "AUTOSAVE_PENDING";
  return blocked;
}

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

    if (saveChanges) {
      // Flush draft/autosave TRƯỚC khi discard; nếu không lưu được thì abort
      // việc đóng (không âm thầm đóng rồi mất text).
      try {
        await ensureAutosavesSettled(
          "Tự động lưu vừa thất bại. Hãy lưu lại thành công trước khi rời dự án.",
        );
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Tự động lưu vừa thất bại.";
        logger.warn("Pre-close autosave check failed; aborting close", { error: err });
        setStatusText(message);
        throw markAutosaveBlockedError(new Error(message));
      }
    }

    // Chỉ bỏ draft SAU khi đã flush autosave thành công (khi cần lưu).
    discardPendingAutosaves();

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
      if (reason instanceof Error && (reason as AutosaveBlockedError).code === "AUTOSAVE_PENDING") {
        // Không được discard text chưa lưu: báo lỗi ra cho người dùng.
        throw reason;
      }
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

  const handleSaveProject = useCallback(async (options?: { silent?: boolean }): Promise<boolean> => {
    const silent = options?.silent === true;
    clearSaveTextResetTimer();
    if (!silent) setSaveText("Đang lưu…");
    try {
      await ensureAutosavesSettled("Tự động lưu vừa thất bại. Hãy sửa lỗi lưu trước khi bấm Lưu.");

      let targetPath = project?.path ?? null;
      if (!targetPath) {
        // Snapshot ngầm trước khi chạy job không được tự mở hộp thoại Save.
        if (silent) return false;
        const defaultName = (project?.name || "Du_An_Moi").replace(/[<>:"/\\|?*]/g, "_");
        const desktop = getDesktopBridge();
        if (desktop?.saveFile) {
          const res = await desktop.saveFile({
            defaultPath: `${defaultName}.mk`,
            filters: [{ name: "Dự án MK", extensions: ["mk", "json"] }],
          });
          if (!res.ok || !res.path) {
            resetSaveTextWithMessage("Đã hủy lưu", 1000);
            return false;
          }
          targetPath = res.path;
        }
      }

      await fetchJson<ApiResponse<ProjectSummary>>("/projects/save", {
        method: "POST",
        body: JSON.stringify({ path: targetPath }),
      });
      setProjectDirtyState(false);
      if (!silent) {
        resetSaveTextWithMessage("Đã lưu", 1200);
        showToast.success("Đã lưu dự án thành công.");
      }
      await refreshWorkspaceState();
      return true;
    } catch (reason) {
      setProjectDirtyState(true);
      if (!silent) {
        resetSaveTextWithMessage(reason instanceof Error ? reason.message : "Lưu thất bại");
      }
      return false;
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
    // Flush text đang gõ trước khi reindex (best-effort), rồi bỏ draft còn sót
    // để PATCH pending không ghi nhầm sang frame khác sau khi index dịch.
    try {
      await ensureAutosavesSettled(
        "Không lưu kịp nội dung đang sửa trước khi xóa dòng.",
      );
    } catch (err) {
      logger.warn("Flush autosave before frame delete failed; discarding drafts", {
        error: err,
      });
    }
    discardPendingAutosaves();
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
  }, [
    discardPendingAutosaves,
    ensureAutosavesSettled,
    frameDeletePending,
    frames.length,
    setFrames,
    setSelectedFrameIndex,
    setStatusText,
  ]);

  const handleUndo = useCallback(async () => {
    // Undo cũng dịch/khôi phục index frame: flush draft đang gõ trước, rồi bỏ
    // draft + timer theo index cũ để không PATCH nhầm frame sau khi undo.
    try {
      await ensureAutosavesSettled("Không thể hoàn tác khi bản nháp chưa lưu được.");
    } catch (reason) {
      setStatusText(reason instanceof Error ? reason.message : "Không thể hoàn tác khi bản nháp chưa lưu được.");
      return;
    }
    discardPendingAutosaves();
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
  }, [discardPendingAutosaves, ensureAutosavesSettled, refreshWorkspaceState, setStatusText]);

  const handleRedo = useCallback(async () => {
    try {
      await ensureAutosavesSettled("Không thể làm lại khi bản nháp chưa lưu được.");
      await fetchJson<ApiResponse<{ applied: boolean; frame_count: number }>>("/projects/current/redo", {
        method: "POST",
        body: "{}",
      });
      setStatusText("Đã làm lại.");
      await refreshWorkspaceState();
    } catch (reason) {
      setStatusText(reason instanceof Error ? reason.message : "Làm lại thất bại.");
    }
  }, [ensureAutosavesSettled, refreshWorkspaceState, setStatusText]);

  const confirmClearAllFrames = useCallback(async () => {
    setClearAllPending(false);
    // Clear-all xóa mọi text: flush draft trước để nội dung đang gõ được lưu
    // trước khi xóa, rồi bỏ draft + timer để PATCH pending không hồi sinh text.
    try {
      await ensureAutosavesSettled("Không thể xóa toàn bộ khi bản nháp chưa lưu được.");
    } catch (reason) {
      setStatusText(reason instanceof Error ? reason.message : "Không thể xóa toàn bộ khi bản nháp chưa lưu được.");
      return;
    }
    discardPendingAutosaves();
    try {
      await fetchJson<ApiResponse<{ ok: boolean; frame_count: number }>>("/projects/current/frames/clear-all", {
        method: "POST",
        body: "{}",
      });
      discardPendingAutosaves();
      setSelectedFrameIndex(0);
      setFrames([]);
      setStatusText("Đã xóa toàn bộ ảnh và văn bản.");
    } catch {
      setStatusText("Không xóa sạch được dự án.");
    }
  }, [discardPendingAutosaves, ensureAutosavesSettled, setFrames, setSelectedFrameIndex, setStatusText]);

  const handleInsertFrame = useCallback(async (index: number) => {
    // Chèn dòng làm index của mọi frame phía sau dịch +1: flush text đang gõ
    // (best-effort) rồi bỏ draft còn sót trước khi splice local state.
    try {
      await ensureAutosavesSettled(
        "Không lưu kịp nội dung đang sửa trước khi chèn dòng.",
      );
    } catch (err) {
      logger.warn("Flush autosave before frame insert failed; discarding drafts", {
        error: err,
      });
    }
    discardPendingAutosaves();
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
  }, [
    discardPendingAutosaves,
    ensureAutosavesSettled,
    frames,
    setFrames,
    setSelectedFrameIndex,
    setStatusText,
  ]);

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
