import { useCallback, useRef, useState } from "react";

import { fetchJson } from "../../api/client";
import { apiCache } from "../../utils/requestCache";
import type { ApiResponse, Frame, ProjectSummary } from "./editorTypes";

const MAX_CONCURRENT_AUTOSAVES = 10;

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

    pendingAutosaveCountRef.current += 1;
    setShowAutosaveIndicator(true);
    setAutosaveError(null);
    clearSaveTextResetTimer();
    setSaveText("Đang lưu…");

    const queue = frameAutosaveQueueRef.current;
    if (queue.size >= MAX_CONCURRENT_AUTOSAVES) {
      pendingAutosaveCountRef.current -= 1;
      return;
    }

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
        lastAutosaveSucceededRef.current = true;
        setAutosaveError(null);

        apiCache.clear("/projects/current");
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
        if (pendingAutosaveCountRef.current === 0) {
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
    // touchDraftTexts() is now only called when autosave completes (line 143)

    cancelPendingFrameAutosave(frameIndex);
    const timerId = window.setTimeout(() => {
      frameAutosaveTimerRef.current.delete(frameIndex);
      queueFrameTextAutosave(frameIndex, text, revision);
    }, 300);
    frameAutosaveTimerRef.current.set(frameIndex, timerId);
  }, [cancelPendingFrameAutosave, queueFrameTextAutosave, setProjectDirtyState]);

  const flushPendingAutosaves = useCallback(async () => {
    const pending = Array.from(frameAutosaveQueueRef.current.values());
    if (!pending.length) {
      return;
    }
    const timeoutPromise = new Promise<void>((_, reject) =>
      setTimeout(() => reject(new Error("Autosave timeout (5s)")), 5000),
    );
    await Promise.race([Promise.allSettled(pending), timeoutPromise]);
  }, []);

  const ensureAutosavesSettled = useCallback(async (failureMessage: string) => {
    try {
      await flushPendingAutosaves();
    } catch {
      frameAutosaveQueueRef.current.clear();
      pendingAutosaveCountRef.current = 0;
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
    clearSaveTextResetTimer();
    frameAutosaveQueueRef.current.clear();
    frameAutosaveTimerRef.current.forEach((timerId) => {
      window.clearTimeout(timerId);
    });
    frameAutosaveTimerRef.current.clear();
    frameTextRevisionRef.current.clear();
    pendingAutosaveCountRef.current = 0;
  }, [clearSaveTextResetTimer]);

  const discardPendingAutosaves = useCallback(() => {
    frameAutosaveQueueRef.current.clear();
    frameAutosaveTimerRef.current.forEach((timerId) => {
      window.clearTimeout(timerId);
    });
    frameAutosaveTimerRef.current.clear();
    pendingAutosaveCountRef.current = 0;
  }, []);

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
