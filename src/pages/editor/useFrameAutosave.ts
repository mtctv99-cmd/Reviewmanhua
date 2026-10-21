import { useCallback, useRef, useState } from "react";

import { fetchJson } from "../../api/client";
import { apiCache } from "../../utils/requestCache";
import type { ApiResponse, Frame, ProjectSummary } from "./editorTypes";

/** Debounce gõ phím trước khi PATCH text lên backend. */
const AUTOSAVE_DEBOUNCE_MS = 300;
/** Giới hạn chờ khi flush trước Save/Close để không treo UI. */
const AUTOSAVE_FLUSH_TIMEOUT_MS = 5000;

type UseFrameAutosaveArgs = {
  setFrames: React.Dispatch<React.SetStateAction<Frame[]>>;
  setProject: React.Dispatch<React.SetStateAction<ProjectSummary | null>>;
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
};

export function useFrameAutosave({ setFrames, setProject, setStatusText }: UseFrameAutosaveArgs) {
  const [saveText, setSaveText] = useState("Lưu");
  const [showAutosaveIndicator, setShowAutosaveIndicator] = useState(false);
  const [autosaveError, setAutosaveError] = useState<string | null>(null);
  const [draftTextsVersion, setDraftTextsVersion] = useState(0);

  const frameAutosaveQueueRef = useRef<Map<number, Promise<void>>>(new Map());
  const frameTextRevisionRef = useRef<Map<number, number>>(new Map());
  const frameAutosaveTimerRef = useRef<Map<number, number>>(new Map());
  const pendingAutosaveCountRef = useRef(0);
  const saveTextResetTimerRef = useRef<number | null>(null);
  const lastAutosaveSucceededRef = useRef(true);
  const draftTextsRef = useRef<Map<number, string>>(new Map());
  /**
   * Tăng mỗi lần discard/cleanup: các promise autosave đang bay của "thế hệ" cũ
   * sẽ không được phép cập nhật state nữa (tránh hồi sinh draft đã bị bỏ, hoặc
   * ghi đè trạng thái sau khi index frame đã đổi).
   */
  const autosaveEpochRef = useRef(0);

  const touchDraftTexts = useCallback(() => {
    setDraftTextsVersion((current) => current + 1);
  }, []);

  const clearSaveTextResetTimer = useCallback(() => {
    if (saveTextResetTimerRef.current !== null) {
      window.clearTimeout(saveTextResetTimerRef.current);
      saveTextResetTimerRef.current = null;
    }
  }, []);

  const setProjectDirtyState = useCallback((dirty: boolean) => {
    setProject((current) => (current ? { ...current, dirty } : current));
  }, [setProject]);

  const cancelPendingFrameAutosave = useCallback((frameIndex: number) => {
    const timerId = frameAutosaveTimerRef.current.get(frameIndex);
    if (timerId !== undefined) {
      window.clearTimeout(timerId);
      frameAutosaveTimerRef.current.delete(frameIndex);
    }
  }, []);

  const invalidateFrameDraft = useCallback((frameIndex: number) => {
    cancelPendingFrameAutosave(frameIndex);
    const hadDraft = draftTextsRef.current.delete(frameIndex);
    if (hadDraft) {
      touchDraftTexts();
    }
    frameTextRevisionRef.current.set(
      frameIndex,
      (frameTextRevisionRef.current.get(frameIndex) ?? 0) + 1,
    );
  }, [cancelPendingFrameAutosave, touchDraftTexts]);

  const clearAllFrameDrafts = useCallback(() => {
    if (draftTextsRef.current.size === 0) {
      return;
    }
    for (const frameIndex of draftTextsRef.current.keys()) {
      cancelPendingFrameAutosave(frameIndex);
      frameTextRevisionRef.current.set(
        frameIndex,
        (frameTextRevisionRef.current.get(frameIndex) ?? 0) + 1,
      );
    }
    draftTextsRef.current.clear();
    touchDraftTexts();
  }, [cancelPendingFrameAutosave, touchDraftTexts]);

  const finalizeAutosaveState = useCallback(() => {
    clearSaveTextResetTimer();
    if (lastAutosaveSucceededRef.current) {
      setSaveText("Đã lưu");
      setProjectDirtyState(false);
      saveTextResetTimerRef.current = window.setTimeout(() => {
        setSaveText("Lưu");
        saveTextResetTimerRef.current = null;
      }, 1200);
      return;
    }
    setSaveText("Lỗi");
    setProjectDirtyState(true);
    saveTextResetTimerRef.current = window.setTimeout(() => {
      setSaveText("Lưu");
      saveTextResetTimerRef.current = null;
    }, 1800);
  }, [clearSaveTextResetTimer, setProjectDirtyState]);

  const queueFrameTextAutosave = useCallback((frameIndex: number, text: string, revision: number) => {
    if (frameTextRevisionRef.current.get(frameIndex) !== revision) {
      return;
    }
    if (draftTextsRef.current.get(frameIndex) !== text) {
      return;
    }

    const epoch = autosaveEpochRef.current;
    pendingAutosaveCountRef.current += 1;
    setShowAutosaveIndicator(true);
    setAutosaveError(null);
    clearSaveTextResetTimer();
    setSaveText("Đang lưu…");

    const queue = frameAutosaveQueueRef.current;
    // Không drop khi nhiều frame cùng chờ: mỗi frame có chain riêng nên vẫn
    // giữ thứ tự, tránh mất draft như biến thể cũ (queue.size >= 10 -> return).
    const previous = queue.get(frameIndex) ?? Promise.resolve();
    const next = previous
      .catch(() => undefined)
      .then(async () => {
        const response = await fetchJson<ApiResponse<Frame>>(
          `/projects/current/frames/${frameIndex}`,
          {
            method: "PATCH",
            body: JSON.stringify({ text }),
            timeout: 10000,
          },
        );
        if (autosaveEpochRef.current !== epoch) {
          return;
        }
        lastAutosaveSucceededRef.current = true;
        setAutosaveError(null);

        apiCache.clear("/projects/current");
        apiCache.clear("/projects/current/frames");
        apiCache.clear("/projects/current/frames/paginated?skip=0&limit=50");

        if (frameTextRevisionRef.current.get(frameIndex) !== revision || !response.data) {
          return;
        }
        if (draftTextsRef.current.get(frameIndex) !== text) {
          return;
        }
        draftTextsRef.current.delete(frameIndex);
        touchDraftTexts();
        setFrames((current) =>
          current.map((frame) =>
            frame.index === frameIndex
              ? {
                  ...frame,
                  ...response.data,
                  text: response.data.text ?? text,
                }
              : frame,
          ),
        );
      })
      .catch((reason) => {
        if (autosaveEpochRef.current !== epoch) {
          return;
        }
        lastAutosaveSucceededRef.current = false;
        const errorMsg = reason instanceof Error ? reason.message : "Tự động lưu thất bại.";
        setStatusText(errorMsg);
        setAutosaveError(errorMsg);
        setProjectDirtyState(true);
      })
      .finally(() => {
        pendingAutosaveCountRef.current = Math.max(0, pendingAutosaveCountRef.current - 1);
        if (queue.get(frameIndex) === next) {
          queue.delete(frameIndex);
        }
        if (autosaveEpochRef.current === epoch && pendingAutosaveCountRef.current === 0) {
          finalizeAutosaveState();
          setShowAutosaveIndicator(false);
        }
      });

    queue.set(frameIndex, next);
  }, [clearSaveTextResetTimer, finalizeAutosaveState, setFrames, setProjectDirtyState, setStatusText, touchDraftTexts]);

  const handleFrameTextChange = useCallback((frameIndex: number, _frameId: number, text: string) => {
    frameTextRevisionRef.current.set(
      frameIndex,
      (frameTextRevisionRef.current.get(frameIndex) ?? 0) + 1,
    );
    const revision = frameTextRevisionRef.current.get(frameIndex) ?? 0;
    lastAutosaveSucceededRef.current = true;
    setProjectDirtyState(true);
    draftTextsRef.current.set(frameIndex, text);
    // ❌ Removed touchDraftTexts() - causes typing lag by triggering re-renders on every keystroke
    // touchDraftTexts() is now only called when autosave completes

    cancelPendingFrameAutosave(frameIndex);
    const timerId = window.setTimeout(() => {
      frameAutosaveTimerRef.current.delete(frameIndex);
      queueFrameTextAutosave(frameIndex, text, revision);
    }, AUTOSAVE_DEBOUNCE_MS);
    frameAutosaveTimerRef.current.set(frameIndex, timerId);
  }, [cancelPendingFrameAutosave, queueFrameTextAutosave, setProjectDirtyState]);

  /**
   * Flush mọi thứ đang chờ autosave: hủy debounce timer (300ms) và đẩy draft
   * vào queue PATCH ngay, rồi chờ tới khi queue rỗng. Dùng trước Save/Close và
   * trước các thao tác làm đổi index frame.
   *
   * Nếu quá AUTOSAVE_FLUSH_TIMEOUT_MS: đánh dấu autosave thất bại và ném lỗi
   * để caller (Save/Close) phản ứng, KHÔNG âm thầm coi như đã lưu.
   */
  const flushPendingAutosaves = useCallback(async () => {
    const queue = frameAutosaveQueueRef.current;

    // 1) Dequeue các draft còn nằm trong debounce window.
    for (const [frameIndex, timerId] of Array.from(frameAutosaveTimerRef.current.entries())) {
      window.clearTimeout(timerId);
      frameAutosaveTimerRef.current.delete(frameIndex);
      const pendingText = draftTextsRef.current.get(frameIndex);
      if (pendingText === undefined) {
        continue;
      }
      const revision = frameTextRevisionRef.current.get(frameIndex) ?? 0;
      queueFrameTextAutosave(frameIndex, pendingText, revision);
    }

    // 2) Retry các draft đã thất bại trước đó (không còn timer/queue entry) để
    // Save/Close không bị kẹt bởi một lần autosave lỗi tạm thời.
    for (const [frameIndex, pendingText] of Array.from(draftTextsRef.current.entries())) {
      if (frameAutosaveTimerRef.current.has(frameIndex) || queue.has(frameIndex)) {
        continue;
      }
      const revision = frameTextRevisionRef.current.get(frameIndex) ?? 0;
      queueFrameTextAutosave(frameIndex, pendingText, revision);
    }

    // 3) Chờ queue rỗng, kể cả task mới được chain thêm trong lúc chờ.
    const deadline = Date.now() + AUTOSAVE_FLUSH_TIMEOUT_MS;
    while (queue.size > 0) {
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        lastAutosaveSucceededRef.current = false;
        setProjectDirtyState(true);
        throw new Error("Tự động lưu quá thời gian chờ (5s).");
      }
      const pending = Array.from(queue.values());
      let timerId: number | null = null;
      await Promise.race([
        Promise.allSettled(pending),
        new Promise<void>((resolve) => {
          timerId = window.setTimeout(resolve, remaining);
        }),
      ]);
      if (timerId !== null) {
        window.clearTimeout(timerId);
      }
    }
  }, [queueFrameTextAutosave, setProjectDirtyState]);

  const ensureAutosavesSettled = useCallback(async (failureMessage: string) => {
    try {
      await flushPendingAutosaves();
    } catch (reason) {
      lastAutosaveSucceededRef.current = false;
      const detail = reason instanceof Error ? reason.message : "";
      throw new Error(detail ? `${failureMessage} ${detail}` : failureMessage);
    }

    if (pendingAutosaveCountRef.current > 0) {
      throw new Error("Tự động lưu vẫn đang chạy. Hãy thử lại sau vài giây.");
    }
    if (!lastAutosaveSucceededRef.current) {
      throw new Error(failureMessage);
    }
  }, [flushPendingAutosaves]);

  const resetSaveTextWithMessage = useCallback((message: string, delayMs = 1800) => {
    clearSaveTextResetTimer();
    setSaveText(message);
    saveTextResetTimerRef.current = window.setTimeout(() => {
      setSaveText("Lưu");
      saveTextResetTimerRef.current = null;
    }, delayMs);
  }, [clearSaveTextResetTimer]);

  const cleanupAutosaveResources = useCallback(() => {
    autosaveEpochRef.current += 1;
    clearSaveTextResetTimer();
    frameAutosaveQueueRef.current.clear();
    frameAutosaveTimerRef.current.forEach((timerId) => {
      window.clearTimeout(timerId);
    });
    frameAutosaveTimerRef.current.clear();
    frameTextRevisionRef.current.clear();
    pendingAutosaveCountRef.current = 0;
  }, [clearSaveTextResetTimer]);

  /**
   * Bỏ mọi autosave/draft đang chờ VÀ xóa draft buffer client-side.
   *
   * Bắt buộc dùng trước các thao tác làm đổi index frame (xóa/chèn/clear-all/
   * đóng/mở project): draft + timer được keyed bằng frame.index nên nếu còn
   * pending, PATCH sẽ ghi vào frame khác sau khi reindex, hoặc text đã xóa bị
   * hồi sinh. Epoch tăng để promise đang bay không cập nhật state nữa.
   */
  const discardPendingAutosaves = useCallback(() => {
    autosaveEpochRef.current += 1;
    frameAutosaveQueueRef.current.clear();
    frameAutosaveTimerRef.current.forEach((timerId) => {
      window.clearTimeout(timerId);
    });
    frameAutosaveTimerRef.current.clear();
    pendingAutosaveCountRef.current = 0;
    // KHÔNG reset lastAutosaveSucceededRef ở đây: discard không phải một lần
    // autosave thất bại; giữ nguyên để Save ngay sau thao tác cấu trúc (đã flush
    // thành công trước đó) không bị chặn oan. Epoch đã đủ để chặn state cũ.
    if (draftTextsRef.current.size > 0) {
      for (const frameIndex of draftTextsRef.current.keys()) {
        frameTextRevisionRef.current.set(
          frameIndex,
          (frameTextRevisionRef.current.get(frameIndex) ?? 0) + 1,
        );
      }
      draftTextsRef.current.clear();
      touchDraftTexts();
    }
  }, [touchDraftTexts]);

  return {
    saveText,
    setSaveText,
    showAutosaveIndicator,
    autosaveError,
    setAutosaveError,
    draftTextsRef,
    draftTextsVersion,
    clearSaveTextResetTimer,
    invalidateFrameDraft,
    clearAllFrameDrafts,
    handleFrameTextChange,
    ensureAutosavesSettled,
    resetSaveTextWithMessage,
    discardPendingAutosaves,
    cleanupAutosaveResources,
  };
}
