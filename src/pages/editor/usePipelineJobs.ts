import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { fetchJson, NO_TIMEOUT } from "../../api/client";
import type { RenderProfile } from "../../features/render/RenderProfileTypes";
import { useEventStream, type JobEvent, type NarrationPreviewEvent, type PipelineFrameEvent } from "../../hooks/useEventStream";
import { showToast } from "../../components/ui";
import { fetchJsonCached, apiCache } from "../../utils/requestCache";
import type { ApiResponse, Frame } from "./editorTypes";
import { createRetryPayload } from "./editorImport";
import { createRenderFullPayload } from "./pipelineJobRequest";
import {
  extractJobFramePatches,
  findContinueReviewStartIndex,
  getBatchSummaryMessage,
  isFrameNarrationReady,
  isTerminalJobEvent,
  selectTrackedJobEvent,
} from "./editorUtils";

const EMPTY_NARRATION_PREVIEWS: ReadonlyMap<string, string> = new Map();

/**
 * Coerce any value coming from an SSE/JSON payload into a usable string.
 *
 * Backend code occasionally publishes ``job.message`` as a non-string (dict,
 * number, ``null``) when something upstream went sideways. The renderer then
 * crashes with ``(A.message ?? "").toLowerCase is not a function`` because
 * ``??`` only fills in for ``null``/``undefined`` — it does not coerce to a
 * string. Routing every read of ``message`` through this helper keeps the UI
 * defensive without changing the contract.
 */
function toMessageString(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "";
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return "";
  }
}

type RenderVideoJobState = {
  pct: number;
  message: string;
  detail?: JobEvent["progress_detail"];
  error?: string | null;
};

type QueueBatchRunOptions = {
  continueReview?: boolean;
  force?: boolean;
  startFrameIndex?: number;
};

type QueueFullRenderOptions = {
  mode?: "full" | "tts_only" | "render_only";
  forceText?: boolean;
  forceTts?: boolean;
  startFrameIndex?: number;
  profile?: RenderProfile;
};

const TERMINAL_JOB_STATUSES = new Set(["completed", "failed", "cancelled"]);

export function selectRenderVideoEvent(
  events: JobEvent[],
  trackedRenderJobId: string | null,
  polledEvent: JobEvent | null = null,
): JobEvent | null {
  const isRenderJob = (event: JobEvent) =>
    ["render.full", "render.tts-only", "render.render-only"].includes(event.type) || ["render.full", "render.tts-only", "render.render-only"].includes((event as any).job_type);
  const pollEvent =
    polledEvent && isRenderJob(polledEvent) &&
    (trackedRenderJobId === "__pending__" || polledEvent.id === trackedRenderJobId)
      ? polledEvent
      : null;

  if (trackedRenderJobId === "__pending__") {
    return events.find(
      (event) => isRenderJob(event) && !TERMINAL_JOB_STATUSES.has(event.status),
    ) ?? (pollEvent && !isTerminalJobEvent(pollEvent) ? pollEvent : null);
  }

  if (!trackedRenderJobId) {
    return null;
  }

  const streamEvent = events.find((event) => event.id === trackedRenderJobId) ?? null;
  const terminalEvents = [pollEvent, streamEvent].filter(isTerminalJobEvent);
  if (terminalEvents.length > 0) {
    return terminalEvents.find((event) => event.result !== undefined) ?? terminalEvents[0];
  }
  return streamEvent ?? pollEvent;
}

type UsePipelineJobsArgs = {
  frames: Frame[];
  setFrames: React.Dispatch<React.SetStateAction<Frame[]>>;
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
  setSelectedFrameIndex: React.Dispatch<React.SetStateAction<number>>;
  selectedFrameIndex: number;
  invalidateFrameDraft: (frameIndex: number) => void;
  refreshProjectSummary: () => Promise<void>;
  refreshWorkspaceState: (forceFresh?: boolean, clearDrafts?: boolean) => Promise<void>;
  onHighlightFrames?: (indices: number[]) => void;
  onAutoSelectNextFrame?: (currentFrames: Frame[]) => number | null;
  ensureBeforeSnapshot: (message: string) => Promise<void>;
};

export function usePipelineJobs({
  frames,
  setFrames,
  setStatusText,
  setSelectedFrameIndex,
  selectedFrameIndex,
  invalidateFrameDraft,
  refreshProjectSummary,
  refreshWorkspaceState,
  onHighlightFrames,
  onAutoSelectNextFrame,
  ensureBeforeSnapshot,
}: UsePipelineJobsArgs) {
  const [processingFrameIndices, setProcessingFrameIndices] = useState<ReadonlySet<number>>(new Set());
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [previewByJob, setPreviewByJob] = useState<Map<string, Map<string, string>>>(() => new Map());
  const [activeFrameRefreshJobId, setActiveFrameRefreshJobId] = useState<string | null>(null);
  const [jobLaunchPending, setJobLaunchPending] = useState(false);
  const [polledJobEvent, setPolledJobEvent] = useState<JobEvent | null>(null);
  const [stoppingJob, setStoppingJob] = useState(false);
  const [errorFrameCount, setErrorFrameCount] = useState(0);
  const [renderVideoJob, setRenderVideoJob] = useState<RenderVideoJobState | null>(null);
  const [renderMode, setRenderMode] = useState<"full" | "tts_only" | "render_only">("full");
  const [currentProcessingFrameIndex, setCurrentProcessingFrameIndex] = useState<number | null>(null);
  const [totalProcessingFrames, setTotalProcessingFrames] = useState<number>(0);
  const [pipelineStage, setPipelineStage] = useState<string>("");
  const [batchStartTime, setBatchStartTime] = useState(0);
  const [avgFrameTime, setAvgFrameTime] = useState(0);
  const completedFramesRef = useRef(0);
  const completedFrameIndicesRef = useRef<Set<number>>(new Set());
  const lastFrameTimeRef = useRef(0);

  const { events: jobEvents } = useEventStream();
  const renderToastJobIdRef = useRef<string | null>(null);
  const renderVideoJobIdRef = useRef<string | null>(null);
  const renderModeRef = useRef<"full" | "tts_only" | "render_only">("full");
  const renderAutoCloseTimerRef = useRef<number | null>(null);
  const terminalRefreshTimersRef = useRef<number[]>([]);
  const pipelineFrameRefreshTimerRef = useRef<number | null>(null);
  const lastPipelineFrameRefreshAtRef = useRef(0);
  const batchCompletedToastIdRef = useRef<string | null>(null);

  const clearRenderAutoCloseTimer = useCallback(() => {
    if (renderAutoCloseTimerRef.current !== null) {
      window.clearTimeout(renderAutoCloseTimerRef.current);
      renderAutoCloseTimerRef.current = null;
    }
  }, []);

  const clearTerminalRefreshTimers = useCallback(() => {
    for (const timerId of terminalRefreshTimersRef.current) {
      window.clearTimeout(timerId);
    }
    terminalRefreshTimersRef.current = [];
  }, []);

  const clearPipelineFrameRefreshTimer = useCallback(() => {
    if (pipelineFrameRefreshTimerRef.current !== null) {
      window.clearTimeout(pipelineFrameRefreshTimerRef.current);
      pipelineFrameRefreshTimerRef.current = null;
    }
  }, []);

  const schedulePipelineFrameRefresh = useCallback((options?: {
    delayMs?: number;
    clearDrafts?: boolean;
    throttleMs?: number;
  }) => {
    const delayMs = Math.max(0, options?.delayMs ?? 700);
    const clearDrafts = options?.clearDrafts ?? false;
    const throttleMs = Math.max(0, options?.throttleMs ?? 3500);
    const now = Date.now();
    const elapsed = now - lastPipelineFrameRefreshAtRef.current;

    if (elapsed < throttleMs && pipelineFrameRefreshTimerRef.current !== null) {
      return;
    }

    clearPipelineFrameRefreshTimer();
    pipelineFrameRefreshTimerRef.current = window.setTimeout(() => {
      pipelineFrameRefreshTimerRef.current = null;
      lastPipelineFrameRefreshAtRef.current = Date.now();
      void refreshWorkspaceState(true, clearDrafts).catch(() => undefined);
    }, elapsed >= throttleMs ? delayMs : Math.max(delayMs, throttleMs - elapsed));
  }, [clearPipelineFrameRefreshTimer, refreshWorkspaceState]);

  const scheduleTerminalPipelineFrameRefresh = useCallback(() => {
    clearPipelineFrameRefreshTimer();
    clearTerminalRefreshTimers();
    const delays = [0, 450, 1400, 3000];
    for (const delayMs of delays) {
      const timerId = window.setTimeout(() => {
        lastPipelineFrameRefreshAtRef.current = Date.now();
        void refreshWorkspaceState(true, false).catch(() => undefined);
      }, delayMs);
      terminalRefreshTimersRef.current.push(timerId);
    }
  }, [clearPipelineFrameRefreshTimer, clearTerminalRefreshTimers, refreshWorkspaceState]);

  const clearNarrationPreview = useCallback((jobId: string, frameIds: readonly string[]) => {
    setPreviewByJob((current) => {
      const previousFrames = current.get(jobId);
      if (!previousFrames || !frameIds.some((id) => previousFrames.has(id))) return current;
      const nextFrames = new Map(previousFrames);
      for (const id of frameIds) nextFrames.delete(id);
      const next = new Map(current);
      if (nextFrames.size > 0) next.set(jobId, nextFrames);
      else next.delete(jobId);
      return next;
    });
  }, []);

  const currentFramesRef = useRef(frames);
  useEffect(() => {
    currentFramesRef.current = frames;
  }, [frames]);

  const applyJobResultLocally = useCallback((jobEvent: JobEvent): boolean => {
    const patches = extractJobFramePatches(jobEvent.result);
    if (patches.length === 0) {
      return false;
    }

    const patchMap = new Map<number, Partial<Frame>>();
    const committedFrameIds: string[] = [];
    for (const { rowIndex, patch } of patches) {
      patchMap.set(rowIndex, patch);
      invalidateFrameDraft(rowIndex);
      if (patch.text !== undefined) {
        const id = currentFramesRef.current.find((frame) => frame.index === rowIndex)?.scene_id;
        if (id) committedFrameIds.push(id);
      }
    }
    if (committedFrameIds.length > 0) clearNarrationPreview(jobEvent.id, committedFrameIds);

    setFrames((current) => {
      let changed = false;
      const next = current.map((frame) => {
        const patch = patchMap.get(frame.index);
        if (!patch) {
          return frame;
        }
        changed = true;
        return {
          ...frame,
          ...patch,
          pipeline_state: {
            ...frame.pipeline_state,
            ...(patch.pipeline_state ?? {}),
          },
        };
      });
      return changed ? next : current;
    });

    return true;
  }, [clearNarrationPreview, invalidateFrameDraft, setFrames]);

  const applyProgressFrameResultLocally = useCallback((jobEvent: JobEvent): boolean => {
    const frameResult = jobEvent.progress_detail && typeof jobEvent.progress_detail === "object"
      ? (jobEvent.progress_detail as Record<string, unknown>).frame_result
      : undefined;
    if (!frameResult) {
      return false;
    }
    const syntheticEvent: JobEvent = {
      ...jobEvent,
      result: { frame_result: frameResult },
    };
    return applyJobResultLocally(syntheticEvent);
  }, [applyJobResultLocally]);

  const scheduleRefreshWhenProgressMayHaveMissedFrameResult = useCallback((
    jobEvent: JobEvent,
    appliedLocalPatch: boolean,
  ) => {
    if (appliedLocalPatch || (jobEvent.type !== "pipeline.run-batch" && jobEvent.type !== "pipeline.retry-failed" && !["render.full", "render.tts-only", "render.render-only"].includes(jobEvent.type))) {
      return;
    }
    const detail = jobEvent.progress_detail;
    const completed = typeof detail?.completed === "number" ? detail.completed : 0;
    if (completed <= 0) {
      return;
    }
    schedulePipelineFrameRefresh({ delayMs: 250, clearDrafts: false, throttleMs: 1500 });
  }, [schedulePipelineFrameRefresh]);

  const fetchErrorFrameCount = useCallback(async () => {
    try {
      const response = await fetchJsonCached<ApiResponse<{ error_frames: unknown[]; total: number }>>(
        "/pipeline/error-frames",
        { cacheTtl: 10000 },
      );
      setErrorFrameCount(response.data?.total ?? 0);
    } catch {
      // non-critical
    }
  }, []);

  const setFocusedProcessingFrames = useCallback((indices: ReadonlySet<number>) => {
    setProcessingFrameIndices(indices);
    if (indices.size > 0) {
      setSelectedFrameIndex(Math.min(...indices));
    }
  }, [setSelectedFrameIndex]);

  const setFocusedProcessingFrame = useCallback((frameIndex: number | null) => {
    setProcessingFrameIndices(frameIndex !== null ? new Set([frameIndex]) : new Set());
    if (frameIndex !== null) {
      setSelectedFrameIndex(frameIndex);
    }
  }, [setSelectedFrameIndex]);

  const buildJobStatusMessage = useCallback((event: JobEvent): string => {
    const detail = event.progress_detail;
    if (detail?.message) {
      return detail.message;
    }
    if (event.cancel_requested && event.status === "stopping") {
      return "Đang yêu cầu dừng tác vụ…";
    }
    return event.error
      ? `${event.message ?? event.type}: ${event.error}`
      : event.message || `${event.type} ${event.status}`;
  }, []);

  const extractJobFocusFrame = useCallback((event: JobEvent): number | null => {
    const detail = event.progress_detail;
    if (typeof detail?.frame_index === "number" && detail.frame_index >= 0) {
      return detail.frame_index;
    }
    const currentFrame = typeof detail?.current_frame === "number" ? detail.current_frame : null;
    if (currentFrame !== null && currentFrame > 0) {
      return currentFrame - 1;
    }
    const frameMatch = /frame\s+(\d+)(?:\s*-\s*(\d+))?\s*\/\s*(\d+)/i.exec(toMessageString(event.message));
    if (!frameMatch) {
      return null;
    }
    const frameNumber = Number.parseInt(frameMatch[1] ?? "", 10);
    return !Number.isNaN(frameNumber) && frameNumber > 0 ? frameNumber - 1 : null;
  }, []);

  const hasAnyFrameText = useMemo(() => frames.some(isFrameNarrationReady), [frames]);
  const continueReviewStartIndex = useMemo(() => findContinueReviewStartIndex(frames), [frames]);
  const generatorBusy = activeJobId !== null || jobLaunchPending;

  useEffect(() => {
    if (jobLaunchPending && !activeJobId) return;
    setPreviewByJob((current) => {
      if (current.size === 0 || (activeJobId && current.size === 1 && current.has(activeJobId))) return current;
      const active = activeJobId ? current.get(activeJobId) : undefined;
      return activeJobId && active ? new Map([[activeJobId, active]]) : new Map();
    });
  }, [activeJobId, jobLaunchPending]);

  useEffect(() => {
    const handlePreview = (event: Event) => {
      const preview = (event as CustomEvent<NarrationPreviewEvent>).detail;
      if (!preview || typeof preview.job_id !== "string" ||
          (activeJobId ? preview.job_id !== activeJobId : !jobLaunchPending) || stoppingJob) return;
      if ("frame_ids" in preview) {
        if (Array.isArray(preview.frame_ids)) clearNarrationPreview(preview.job_id, preview.frame_ids);
        return;
      }
      if (typeof preview.frame_id !== "string" || typeof preview.text !== "string") return;
      const { job_id, frame_id, text } = preview;
      setPreviewByJob((current) => {
        const previousFrames = current.get(job_id);
        if (previousFrames?.get(frame_id) === text) return current;
        const next = new Map(current);
        // A fast agent can send a preview before the POST acknowledges its job.
        if (next.size >= 4 && !next.has(job_id)) {
          const oldest = next.keys().next().value;
          if (oldest !== undefined) next.delete(oldest);
        }
        next.set(job_id, new Map(previousFrames).set(frame_id, text));
        return next;
      });
    };
    window.addEventListener("mkstudio.narration.preview", handlePreview);
    return () => window.removeEventListener("mkstudio.narration.preview", handlePreview);
  }, [activeJobId, jobLaunchPending, stoppingJob, clearNarrationPreview]);
  const queueFullRender = useCallback(async (options?: QueueFullRenderOptions) => {
    if (generatorBusy || jobLaunchPending || frames.length === 0) {
      return;
    }
    const mode = options?.mode ?? "full";
    renderModeRef.current = mode;
    setRenderMode(mode);
    setJobLaunchPending(true);
    setRenderVideoJob({ pct: 0, message: "Đang chuẩn bị render…" });
    renderVideoJobIdRef.current = "__pending__";
    setCurrentProcessingFrameIndex(frames.length > 0 ? (options?.startFrameIndex ?? 0) : null);
    setTotalProcessingFrames(frames.length);
    setPipelineStage("Đang tạo lời dẫn");
    setBatchStartTime(Date.now());
    setAvgFrameTime(0);
    completedFramesRef.current = 0;
    completedFrameIndicesRef.current = new Set();
    setFocusedProcessingFrame(frames.length > 0 ? (options?.startFrameIndex ?? 0) : null);
    setStatusText("Đang chuẩn bị render…");
    try {
      await ensureBeforeSnapshot("Không thể render khi bản nháp chưa lưu được.");
      const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/render-full", {
        method: "POST",
        body: JSON.stringify(createRenderFullPayload({ ...options, mode })),
        timeout: NO_TIMEOUT,
      });
      const jobId = response.data?.id ?? null;
      renderVideoJobIdRef.current = jobId;
      setActiveJobId(jobId);
      setActiveFrameRefreshJobId(jobId);

      setStatusText("Đã bắt đầu render.");
    } catch (reason) {
      renderVideoJobIdRef.current = null;
      renderModeRef.current = "full";
      setRenderVideoJob(null);
      const message = reason instanceof Error ? reason.message : "Render thất bại.";
      setStatusText(message);
      showToast.error(message);
    } finally {
      setJobLaunchPending(false);
    }
  }, [frames.length, generatorBusy, jobLaunchPending, setStatusText, ensureBeforeSnapshot]);

  const handleCancelActiveJob = useCallback(async () => {
    if (!activeJobId) {
      return;
    }
    setStoppingJob(true);
    setStatusText("Đang dừng tác vụ…");
    try {
      await fetchJson<ApiResponse<Record<string, unknown>>>(`/pipeline/cancel-job/${activeJobId}`, {
        method: "POST",
      });
      setStatusText("Đã yêu cầu dừng.");
    } catch (reason) {
      setStoppingJob(false);
      setStatusText(reason instanceof Error ? reason.message : "Không hủy được tác vụ.");
    }
  }, [activeJobId, setStatusText]);

  const submitRetry = useCallback(async (projectId: string, sceneIds: string[], stage: "narration" | "tts") => {
    const response = await fetchJson<ApiResponse<{ id: string }>>("/pipeline/retry-failed", {
      method: "POST",
      body: JSON.stringify(createRetryPayload(projectId, sceneIds, stage)),
    });
    const jobId = response.data?.id;
    if (!response.ok || !jobId) {
      throw new Error(response.error || "Không nhận được mã tác vụ thử lại.");
    }
    setActiveJobId(jobId);
    setActiveFrameRefreshJobId(jobId);
    setStatusText(stage === "narration" ? "Đang thử lại lời kể." : "Đang thử lại giọng đọc.");
  }, [setStatusText]);

  const handleRunFrame = useCallback(async (frameIndex: number) => {
    if (generatorBusy || jobLaunchPending) {
      return;
    }
    setJobLaunchPending(true);
    setSelectedFrameIndex(frameIndex);
    setStatusText(`Đang xếp hàng khung ${frameIndex + 1}…`);
    setFocusedProcessingFrame(frameIndex);
    try {
      await ensureBeforeSnapshot("Không thể chạy khung khi bản nháp chưa lưu được.");
      const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/run-frame", {
        method: "POST",
        body: JSON.stringify({
          frame_index: frameIndex,
          force: true,
          dry_run: false,
        }),
      });
      const jobId = response.data?.id ?? null;
      setActiveJobId(jobId);
      setActiveFrameRefreshJobId(jobId);
      setStatusText(`Đã xếp hàng khung ${frameIndex + 1}.`);
    } catch (reason) {
      setFocusedProcessingFrame(null);
      setStatusText(reason instanceof Error ? reason.message : "Chạy khung thất bại.");
    } finally {
      setJobLaunchPending(false);
    }
  }, [generatorBusy, ensureBeforeSnapshot, jobLaunchPending, setFocusedProcessingFrame, setSelectedFrameIndex, setStatusText]);

  const queueBatchRun = useCallback(async (options?: QueueBatchRunOptions) => {
    if (generatorBusy || jobLaunchPending) {
      return;
    }
    setJobLaunchPending(true);
    const continueReview = options?.continueReview ?? false;
    const force = options?.force ?? !continueReview;
    const startFrameIndex = options?.startFrameIndex ?? 0;
    const resumeStart = continueReview ? continueReviewStartIndex : startFrameIndex;
    const queuedLabel = continueReview ? "tiếp tục Run" : "Run";
    const queuedDoneLabel = continueReview ? "tiếp tục Run" : "Run";

    setStatusText(`Đang xếp hàng ${queuedLabel}…`);
    setCurrentProcessingFrameIndex(null);
    setTotalProcessingFrames(0);
    setPipelineStage("");
    setBatchStartTime(Date.now());
    setAvgFrameTime(0);
    completedFramesRef.current = 0;
    completedFrameIndicesRef.current = new Set();
    lastFrameTimeRef.current = 0;
    setFocusedProcessingFrame(frames.length > 0 ? (resumeStart ?? 0) : null);
    try {
      await ensureBeforeSnapshot("Không thể chạy khi bản nháp chưa lưu được.");
      const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/run-batch", {
        method: "POST",
        body: JSON.stringify({
          force,
          dry_run: false,
          continue_review: continueReview,
          start_frame_index: continueReview ? undefined : startFrameIndex,
        }),
        timeout: NO_TIMEOUT,
      });
      const jobId = response.data?.id ?? null;
      setActiveJobId(jobId);
      setActiveFrameRefreshJobId(jobId);
      setCurrentProcessingFrameIndex(resumeStart ?? 0);
      setTotalProcessingFrames(frames.length);
      setStatusText(`Đã xếp hàng ${queuedDoneLabel}.`);
    } catch (reason) {
      setFocusedProcessingFrame(null);
      setCurrentProcessingFrameIndex(null);
      setTotalProcessingFrames(0);
      const message = reason instanceof Error ? reason.message : "Run thất bại.";
      setStatusText(message);
      showToast.error(message);
    } finally {
      setJobLaunchPending(false);
    }
  }, [continueReviewStartIndex, ensureBeforeSnapshot, frames.length, generatorBusy, jobLaunchPending, setStatusText, setFocusedProcessingFrame]);

  useEffect(() => {
    if (!activeFrameRefreshJobId) {
      return;
    }

    let cancelled = false;
    const refresh = () => {
      if (cancelled) {
        return;
      }
      lastPipelineFrameRefreshAtRef.current = Date.now();
      void refreshWorkspaceState(false, false).catch(() => undefined);
    };

    refresh();
    const intervalId = window.setInterval(refresh, 30000); // Reduced from 1500ms to 5000ms - SSE already provides realtime updates
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeFrameRefreshJobId]);

  useEffect(() => {
    void fetchErrorFrameCount();
  }, [fetchErrorFrameCount]);

  useEffect(() => {
    const trackedRenderJobId = renderVideoJobIdRef.current;
    const renderEvent = selectRenderVideoEvent(jobEvents, trackedRenderJobId, polledJobEvent);

    if (!renderEvent) {
      return;
    }

    if (trackedRenderJobId === "__pending__") {
      renderVideoJobIdRef.current = renderEvent.id;
    }

    const resObj = renderEvent.result as { output_path?: string; absolute_path?: string } | undefined;
    const resDetail = renderEvent.progress_detail ?? (resObj ? (resObj as any) : null);

    setRenderVideoJob({
      pct: Math.min(100, Math.max(0, (renderEvent.progress ?? 0) * (renderEvent.progress && renderEvent.progress <= 1.0 ? 100 : 1))),
      message:
        toMessageString(
          renderEvent.progress_detail?.message ?? renderEvent.message,
        ).trim() || "Đang render…",
      detail: resDetail,
      error: renderEvent.status === "failed" ? (renderEvent.error || renderEvent.message) : undefined,
    });

    if (renderEvent.status === "completed" && renderEvent.id !== renderToastJobIdRef.current) {
      renderToastJobIdRef.current = renderEvent.id;
      const outputPath = resObj?.output_path ?? resObj?.absolute_path ?? "";
      if (renderModeRef.current === "tts_only") {
        showToast.success("Đã tạo giọng đọc xong.");
      } else {
        showToast.success(
          outputPath
            ? `Đã xuất video (trong thư mục dự án): ${outputPath}`
            : "Đã xuất video vào thư mục dự án (render/).",
        );
      }
    }

    if (
      renderEvent.status === "completed" ||
      renderEvent.status === "failed" ||
      renderEvent.status === "cancelled"
    ) {
      renderVideoJobIdRef.current = null;
      setActiveJobId(null);
      clearRenderAutoCloseTimer();
      // Không tự đóng popup để người dùng bấm nút OK / Mở thư mục
    }
  }, [clearRenderAutoCloseTimer, jobEvents, polledJobEvent]);

  useEffect(() => {
    if (activeJobId) {
      batchCompletedToastIdRef.current = null;
    }
  }, [activeJobId]);

  useEffect(() => {
    if (!activeJobId || !/^job_[0-9a-f]{32,}$/i.test(activeJobId)) {
      setPolledJobEvent(null);
      return;
    }

    let cancelled = false;
    let timeoutId: number | null = null;

    const pollJob = async () => {
      try {
        const response = await fetchJson<ApiResponse<JobEvent>>(`/jobs/${activeJobId}`, {
          timeout: 10000,
        });
        if (cancelled || !response?.data) {
          return;
        }
        const jobData = response.data as any;
        const normalizedEvent: JobEvent = {
          ...jobData,
          type: jobData.type || jobData.job_type || "",
        };
        setPolledJobEvent(normalizedEvent);
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error ?? "");
        if (message.includes("job_not_found") || message.includes("Request failed: 404")) {
          setStatusText("Backend đã restart hoặc job cũ đã mất. Hãy bấm Run để chạy tiếp từ frame chưa có text.");
          setActiveJobId(null);
          setPolledJobEvent(null);
          cancelled = true;
          return;
        }
        // SSE is primary, polling is fallback.
      } finally {
        if (!cancelled) {
          timeoutId = window.setTimeout(pollJob, 5000);
        }
      }
    };

    void pollJob();

    return () => {
      cancelled = true;
      if (timeoutId !== null) {
        window.clearTimeout(timeoutId);
      }
    };
  }, [activeJobId]);

  useEffect(() => {
    const handleFrameUpdated = (e: Event) => {
      const customEvent = e as CustomEvent<PipelineFrameEvent>;
      const frameEvent = customEvent.detail;
      if (
        activeJobId &&
        frameEvent.job_id === activeJobId &&
        (frameEvent.job_type === "pipeline.run-batch" || frameEvent.job_type === "pipeline.run-frame" || frameEvent.job_type === "pipeline.retry-failed" || ["render.full", "render.tts-only", "render.render-only"].includes(frameEvent.job_type))
      ) {
        applyJobResultLocally({
          id: frameEvent.job_id,
          type: frameEvent.job_type,
          status: "running",
          progress: 0,
          result: { frame_result: frameEvent.frame_result },
          progress_detail: frameEvent.progress_detail,
        });
        const fi = (frameEvent.frame_result as any)?.frame_index;
        if (typeof fi === "number" && fi >= 0) {
          setCurrentProcessingFrameIndex(fi);
          setFocusedProcessingFrame(fi);
          const total = frames.length;
          const retryProgress = frameEvent.job_type === "pipeline.retry-failed"
            ? frameEvent.progress_detail : undefined;
          if (typeof retryProgress?.completed === "number" && typeof retryProgress.total_frames === "number") {
            const label = retryProgress.phase === "tts" ? "Thử lại giọng đọc" : "Thử lại lời kể";
            setStatusText(`${label} ${retryProgress.completed}/${retryProgress.total_frames} khung.`);
          } else if (total > 0) {
            setStatusText(`Đang xử lý khung ${fi + 1}/${total}…`);
          }
          if (!completedFrameIndicesRef.current.has(fi)) {
            completedFrameIndicesRef.current.add(fi);
            const newTotal = completedFramesRef.current + 1;
            completedFramesRef.current = newTotal;
            if (newTotal >= 2 && batchStartTime > 0) {
              const now = Date.now();
              const elapsed = now - batchStartTime;
              setAvgFrameTime(elapsed / newTotal);
            }
            lastFrameTimeRef.current = Date.now();
          }
        }
      }
    };
    window.addEventListener("mkstudio.pipeline.frame.updated", handleFrameUpdated);
    return () => window.removeEventListener("mkstudio.pipeline.frame.updated", handleFrameUpdated);
  }, [activeJobId, frames.length, applyJobResultLocally, setFrames, setStatusText]);

  // ❌ Removed streaming_pipeline.frame.completed listener — no backend publisher
  // Per-frame progress comes via jobEvents polling + applyProgressFrameResultLocally.
  // This was causing double-update pattern: CustomEvent + jobEvents state change
  // The useEffect with jobEvents (line ~597) already handles all job updates

  useEffect(() => {
    if (!activeJobId) {
      return;
    }

    const trackedJobEvent = selectTrackedJobEvent(activeJobId, jobEvents, polledJobEvent);
    if (!trackedJobEvent) {
      return;
    }

    setStatusText(buildJobStatusMessage(trackedJobEvent));

    if (trackedJobEvent.type === "pipeline.run-batch" || trackedJobEvent.type === "pipeline.run-frame" || trackedJobEvent.type === "pipeline.retry-failed" || ["render.full", "render.tts-only", "render.render-only"].includes(trackedJobEvent.type)) {
      const appliedLocalPatch = applyProgressFrameResultLocally(trackedJobEvent);
      scheduleRefreshWhenProgressMayHaveMissedFrameResult(trackedJobEvent, appliedLocalPatch);
    }

    if (trackedJobEvent.type === "pipeline.run-batch" || ["render.full", "render.tts-only", "render.render-only"].includes(trackedJobEvent.type)) {
      const focusFrame = extractJobFocusFrame(trackedJobEvent);
      if (focusFrame !== null) {
        setFocusedProcessingFrame(focusFrame);
        setCurrentProcessingFrameIndex(focusFrame);
        // Removed `schedulePipelineFrameRefresh` to prevent racing condition with applyProgressFrameResultLocally
      } else if (trackedJobEvent.status === "running") {
        const message = toMessageString(trackedJobEvent.message).toLowerCase();
        if (
          message.includes("chương") ||
          message.includes("chapter") ||
          message.includes("chỉnh lại") ||
          message.includes("viết lại") ||
          message.includes("polish")
        ) {
          setFocusedProcessingFrame(null);
          setCurrentProcessingFrameIndex(null);
        }
      }
      const progressDetail = trackedJobEvent.progress_detail;
      if (trackedJobEvent.status === "running" && progressDetail) {
        const total = progressDetail.total_frames ?? totalProcessingFrames ?? "?";
        const currentFrameNumber =
          typeof progressDetail.frame_index === "number"
            ? progressDetail.frame_index + 1
            : typeof progressDetail.current_frame === "number"
              ? progressDetail.current_frame
              : typeof progressDetail.current === "number"
                ? progressDetail.current
                : typeof progressDetail.completed === "number"
                  ? progressDetail.completed
                  : null;
        const phaseLabel =
          progressDetail.phase === "tts" || progressDetail.phase === "tts_segment"
            ? "Đang tạo giọng đọc"
            : progressDetail.phase === "render_segments" || progressDetail.stage === "segment_build"
              ? "Đang dựng phân đoạn"
              : progressDetail.stage === "segment_reused"
                ? "Dùng lại phân đoạn"
                : progressDetail.phase === "render_concat" || progressDetail.phase === "subtitle_gen" || progressDetail.phase === "post_processing"
                  ? "Đang ghép và hậu kỳ"
                  : "Đang tạo lời dẫn";
        setPipelineStage(phaseLabel);
        if (currentFrameNumber !== null) {
          setStatusText(`${phaseLabel} khung ${currentFrameNumber}/${total}…`);
          if (currentFrameNumber >= 2 && batchStartTime > 0) {
            const elapsed = Date.now() - batchStartTime;
            setAvgFrameTime(elapsed / currentFrameNumber);
          }
        }
      }
    }

    if (trackedJobEvent.type === "pipeline.run-frame" && trackedJobEvent.status === "running") {
      // Removed `schedulePipelineFrameRefresh` to prevent racing condition
    }

    if (trackedJobEvent.type === "pipeline.run-batch" && trackedJobEvent.status === "completed") {
      const batchSummaryMessage = getBatchSummaryMessage(trackedJobEvent);
      if (batchSummaryMessage && trackedJobEvent.id !== batchCompletedToastIdRef.current) {
        batchCompletedToastIdRef.current = trackedJobEvent.id;
        showToast.success(batchSummaryMessage);
      }
    }

    if (trackedJobEvent.type === "pipeline.run-batch" && trackedJobEvent.status === "cancelled") {
      const batchSummaryMessage = getBatchSummaryMessage(trackedJobEvent);
      if (batchSummaryMessage && trackedJobEvent.id !== batchCompletedToastIdRef.current) {
        batchCompletedToastIdRef.current = trackedJobEvent.id;
        showToast.custom(batchSummaryMessage);
      }
    }

    const isTerminal =
      trackedJobEvent.status === "completed" ||
      trackedJobEvent.status === "failed" ||
      trackedJobEvent.status === "cancelled";

    if (isTerminal) {

      const isBatchLike =
        trackedJobEvent.type === "pipeline.run-frame" ||
        trackedJobEvent.type === "pipeline.retry-failed" ||
        trackedJobEvent.type === "pipeline.run-batch" ||
        ["render.full", "render.tts-only", "render.render-only"].includes(trackedJobEvent.type);
      if (isBatchLike) {
        applyJobResultLocally(trackedJobEvent);
        apiCache.clear("/projects/current");
        apiCache.clear("/projects/current/frames");
        scheduleTerminalPipelineFrameRefresh();
        const focusIdx = extractJobFocusFrame(trackedJobEvent);
        if (focusIdx !== null && onHighlightFrames) {
          onHighlightFrames([focusIdx]);
        }
        if (trackedJobEvent.type === "pipeline.run-batch" && onAutoSelectNextFrame) {
          const nextIdx = onAutoSelectNextFrame(frames);
          if (nextIdx !== null && nextIdx !== selectedFrameIndex) {
            setSelectedFrameIndex(nextIdx);
          }
        }
      } else {
        apiCache.clear("/projects/current");
        void refreshProjectSummary();
      }

      setActiveJobId(null);
      renderModeRef.current = "full";
      setActiveFrameRefreshJobId(null);
      setFocusedProcessingFrames(new Set());
      setStoppingJob(false);
      setCurrentProcessingFrameIndex(null);
      setTotalProcessingFrames(0);
      setPipelineStage("");
      setBatchStartTime(0);
      setAvgFrameTime(0);
      completedFramesRef.current = 0;
      void fetchErrorFrameCount();
    }
  }, [
    activeJobId,
    activeFrameRefreshJobId,
    applyProgressFrameResultLocally,
    applyJobResultLocally,
    buildJobStatusMessage,
    extractJobFocusFrame,
    fetchErrorFrameCount,
    jobEvents,
    onAutoSelectNextFrame,
    onHighlightFrames,
    polledJobEvent,
    refreshProjectSummary,
    schedulePipelineFrameRefresh,
    scheduleRefreshWhenProgressMayHaveMissedFrameResult,
    scheduleTerminalPipelineFrameRefresh,
    selectedFrameIndex,
    setFocusedProcessingFrame,
    setFocusedProcessingFrames,
    setSelectedFrameIndex,
    setStatusText,
    batchStartTime,
  ]);

  const estimatedTimeMs = useMemo(() => {
    if (batchStartTime <= 0) return null;
    const currentCompleted =
      currentProcessingFrameIndex !== null
        ? currentProcessingFrameIndex + 1
        : (renderVideoJob?.detail?.current ?? renderVideoJob?.detail?.completed ?? 0);
    const total = totalProcessingFrames > 0 ? totalProcessingFrames : (renderVideoJob?.detail?.total_frames ?? frames.length);
    if (total <= 0) return null;
    const remainingFrames = Math.max(0, total - currentCompleted);
    if (remainingFrames === 0) return 0;

    if (avgFrameTime > 0) {
      return Math.round(remainingFrames * avgFrameTime);
    }
    const currentPct = renderVideoJob?.pct ?? 0;
    if (currentPct > 2 && currentPct < 99) {
      const elapsed = Date.now() - batchStartTime;
      return Math.round((elapsed / (currentPct / 100)) - elapsed);
    }
    return null;
  }, [batchStartTime, currentProcessingFrameIndex, totalProcessingFrames, renderVideoJob, frames.length, avgFrameTime]);

  const cleanupPipelineJobResources = useCallback(() => {
    clearPipelineFrameRefreshTimer();
    clearRenderAutoCloseTimer();
    clearTerminalRefreshTimers();
    renderToastJobIdRef.current = null;
    batchCompletedToastIdRef.current = null;
    renderVideoJobIdRef.current = null;
  }, [clearPipelineFrameRefreshTimer, clearRenderAutoCloseTimer, clearTerminalRefreshTimers]);

  return {
    processingFrameIndices,
    narrationPreviews: (!stoppingJob && activeJobId ? previewByJob.get(activeJobId) : undefined)
      ?? EMPTY_NARRATION_PREVIEWS,
    activeJobId,
    setActiveJobId,
    setJobLaunchPending,
    jobLaunchPending,
    stoppingJob,
    errorFrameCount,
    renderVideoJob,
    renderMode,
    setRenderVideoJob,
    renderVideoJobIdRef,
    generatorBusy,
    hasAnyFrameText,
    continueReviewStartIndex,
    currentProcessingFrameIndex,
    totalProcessingFrames,
    pipelineStage,
    avgFrameTime,
    batchStartTime,
    estimatedTimeMs,
    queueFullRender,
    handleCancelActiveJob,
    submitRetry,
    handleRunFrame,
    queueBatchRun,
    fetchErrorFrameCount,
    cleanupPipelineJobResources,
  };
}
