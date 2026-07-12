import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { fetchJson, NO_TIMEOUT } from "../../api/client";
import type { RenderProfile } from "../../features/render/RenderProfileTypes";
import { useEventStream, type JobEvent, type PipelineFrameEvent } from "../../hooks/useEventStream";
import { showToast } from "../../components/ui";
import { fetchJsonCached, apiCache } from "../../utils/requestCache";
import type { ApiResponse, Frame } from "./editorTypes";
import {
  extractJobFramePatches,
  findContinueReviewStartIndex,
  getBatchSummaryMessage,
  isTerminalJobEvent,
  selectTrackedJobEvent,
} from "./editorUtils";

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
  renderAfterComplete?: boolean;
};

type QueueFullRenderOptions = {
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
  const isRenderJob = (event: JobEvent) => event.type === "render.video" || event.type === "render.full";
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
  clearAllFrameDrafts: () => void;
  refreshProjectSummary: () => Promise<void>;
  refreshWorkspaceState: (forceFresh?: boolean, clearDrafts?: boolean) => Promise<void>;
  onHighlightFrames?: (indices: number[]) => void;
  onAutoSelectNextFrame?: (currentFrames: Frame[]) => number | null;
};

export function usePipelineJobs({
  frames,
  setFrames,
  setStatusText,
  setSelectedFrameIndex,
  selectedFrameIndex,
  invalidateFrameDraft,
  clearAllFrameDrafts,
  refreshProjectSummary,
  refreshWorkspaceState,
  onHighlightFrames,
  onAutoSelectNextFrame,
}: UsePipelineJobsArgs) {
  const [processingFrameIndices, setProcessingFrameIndices] = useState<ReadonlySet<number>>(new Set());
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [activeFrameRefreshJobId, setActiveFrameRefreshJobId] = useState<string | null>(null);
  const [jobLaunchPending, setJobLaunchPending] = useState(false);
  const [polledJobEvent, setPolledJobEvent] = useState<JobEvent | null>(null);
  const [stoppingJob, setStoppingJob] = useState(false);
  const [errorFrameCount, setErrorFrameCount] = useState(0);
  const [renderVideoJob, setRenderVideoJob] = useState<RenderVideoJobState | null>(null);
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
  const autoRenderAfterBatchJobIdRef = useRef<string | null>(null);
  const pipelineFrameRefreshTimerRef = useRef<number | null>(null);
  const lastPipelineFrameRefreshAtRef = useRef(0);
  const batchCompletedToastIdRef = useRef<string | null>(null);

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
    const delays = [0, 450, 1400, 3000];
    for (const delayMs of delays) {
      window.setTimeout(() => {
        lastPipelineFrameRefreshAtRef.current = Date.now();
        void refreshWorkspaceState(true, true).catch(() => undefined);
      }, delayMs);
    }
  }, [clearPipelineFrameRefreshTimer, refreshWorkspaceState]);

  const applyJobResultLocally = useCallback((jobEvent: JobEvent): boolean => {
    const patches = extractJobFramePatches(jobEvent.result);
    if (patches.length === 0) {
      return false;
    }

    const patchMap = new Map<number, Partial<Frame>>();
    for (const { rowIndex, patch } of patches) {
      patchMap.set(rowIndex, patch);
      invalidateFrameDraft(rowIndex);
    }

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
  }, [invalidateFrameDraft, setFrames]);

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
    if (appliedLocalPatch || (jobEvent.type !== "pipeline.run-batch" && jobEvent.type !== "render.full")) {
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

  const canRenderVideo = useMemo(
    () =>
      frames.some((frame) => {
        const hasText = (frame.text ?? "").trim().length > 0;
        const hasMedia = Boolean((frame.image ?? "").trim()) || Boolean((frame.video_reup ?? "").trim());
        return hasText && hasMedia;
      }),
    [frames],
  );
  const hasAnyFrameText = useMemo(() => frames.some((frame) => (frame.text ?? "").trim().length > 0), [frames]);
  const continueReviewStartIndex = useMemo(() => findContinueReviewStartIndex(frames), [frames]);
  const generatorBusy = activeJobId !== null || jobLaunchPending;
  const enqueueRenderVideo = useCallback(async (options?: {
    skipBusyCheck?: boolean;
    skipClientCanRenderCheck?: boolean;
    profile?: RenderProfile & { force_tts?: boolean };
  }): Promise<boolean> => {
    const skipBusyCheck = options?.skipBusyCheck ?? false;
    const skipClientCanRenderCheck = options?.skipClientCanRenderCheck ?? false;
    if ((!skipBusyCheck && generatorBusy) || frames.length === 0) {
      return false;
    }
    if (!skipClientCanRenderCheck && !canRenderVideo) {
      return false;
    }
    setRenderVideoJob({ pct: 0, message: "Đang xếp hàng render…" });
    renderVideoJobIdRef.current = "__pending__";
    setStatusText("Đang xếp hàng render video…");
    
    // Tách riêng force_tts ra khỏi profile nếu có
    const { force_tts, ...restProfile } = options?.profile ?? {};
    
    try {
      const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/render-video", {
        method: "POST",
        body: JSON.stringify({ 
            ...(Object.keys(restProfile).length > 0 ? { profile: restProfile } : {}),
            force_tts: force_tts ?? false 
        }),
        timeout: NO_TIMEOUT,
      });
      const jobId = response.data?.id ?? null;
      if (renderVideoJobIdRef.current === "__pending__") {
        renderVideoJobIdRef.current = jobId;
      }
      setActiveJobId(jobId);
      setStatusText("Đã xếp hàng render video (TTS + FFmpeg)…");
      return true;
    } catch (reason) {
      renderVideoJobIdRef.current = null;
      setRenderVideoJob(null);
      setStatusText(reason instanceof Error ? reason.message : "Render video thất bại.");
      return false;
    }
  }, [canRenderVideo, frames.length, generatorBusy, setStatusText]);

  const handleRenderVideo = useCallback(
    async (profile?: RenderProfile & { force_tts?: boolean }) => {
      await enqueueRenderVideo(profile ? { profile } : undefined);
    },
    [enqueueRenderVideo],
  );

  const queueFullRender = useCallback(async (options?: QueueFullRenderOptions) => {
    if (generatorBusy || jobLaunchPending || frames.length === 0) {
      return;
    }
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
      const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/render-full", {
        method: "POST",
        body: JSON.stringify({
          force_text: options?.forceText ?? false,
          force_tts: options?.forceTts ?? false,
          start_frame_index: options?.startFrameIndex ?? 0,
          ...(options?.profile ? { profile: options.profile } : {}),
        }),
        timeout: NO_TIMEOUT,
      });
      const jobId = response.data?.id ?? null;
      renderVideoJobIdRef.current = jobId;
      setActiveJobId(jobId);
      setActiveFrameRefreshJobId(jobId);
      setStatusText("Đã bắt đầu render.");
    } catch (reason) {
      renderVideoJobIdRef.current = null;
      setRenderVideoJob(null);
      const message = reason instanceof Error ? reason.message : "Render thất bại.";
      setStatusText(message);
      showToast.error(message);
    } finally {
      setJobLaunchPending(false);
    }
  }, [frames.length, generatorBusy, jobLaunchPending, setStatusText]);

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

  const handleRunFrame = useCallback(async (frameIndex: number) => {
    if (generatorBusy || jobLaunchPending) {
      return;
    }
    setJobLaunchPending(true);
    setSelectedFrameIndex(frameIndex);
    invalidateFrameDraft(frameIndex);
    setStatusText(`Đang xếp hàng khung ${frameIndex + 1}…`);
    setFocusedProcessingFrame(frameIndex);
    try {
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
  }, [generatorBusy, invalidateFrameDraft, jobLaunchPending, setFocusedProcessingFrame, setSelectedFrameIndex, setStatusText]);

  const queueBatchRun = useCallback(async (options?: QueueBatchRunOptions) => {
    if (generatorBusy || jobLaunchPending) {
      return;
    }
    setJobLaunchPending(true);
    const continueReview = options?.continueReview ?? false;
    const force = options?.force ?? !continueReview;
    const startFrameIndex = options?.startFrameIndex ?? 0;
    const renderAfterComplete = options?.renderAfterComplete ?? false;
    const resumeStart = continueReview ? continueReviewStartIndex : startFrameIndex;
    const queuedLabel = continueReview ? "tiếp tục Run" : "Run";
    const queuedDoneLabel = continueReview ? "tiếp tục Run" : "Run";
    const isFullRerunFromStart = force && !continueReview && startFrameIndex === 0;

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
      autoRenderAfterBatchJobIdRef.current = renderAfterComplete && jobId ? jobId : null;
      if (isFullRerunFromStart) {
        clearAllFrameDrafts();
        setFrames((current) =>
          current.map((frame) => ({
            ...frame,
            text: "",
            pipeline_state: {
              ...frame.pipeline_state,
              status: "",
              stage: "",
              error: "",
              caption: "",
              retrieved_context_count: 0,
              needs_review: false,
              narration_text: "",
              writer_confidence: null,
              composition_mode: null,
            },
          })),
        );
      }
      setCurrentProcessingFrameIndex(resumeStart ?? 0);
      setTotalProcessingFrames(frames.length);
      setStatusText(
        renderAfterComplete
          ? `Đã xếp hàng ${queuedDoneLabel}; xong sẽ tự render video.`
          : `Đã xếp hàng ${queuedDoneLabel}.`,
      );
    } catch (reason) {
      if (renderAfterComplete) {
        autoRenderAfterBatchJobIdRef.current = null;
      }
      setFocusedProcessingFrame(null);
      setCurrentProcessingFrameIndex(null);
      setTotalProcessingFrames(0);
      const message = reason instanceof Error ? reason.message : "Run thất bại.";
      setStatusText(message);
      showToast.error(message);
    } finally {
      setJobLaunchPending(false);
    }
  }, [clearAllFrameDrafts, continueReviewStartIndex, frames.length, generatorBusy, jobLaunchPending, setFrames, setStatusText, setFocusedProcessingFrame]);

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
      void refreshWorkspaceState(true, false).catch(() => undefined);
    };

    refresh();
    const intervalId = window.setInterval(refresh, 5000); // Reduced from 1500ms to 5000ms - SSE already provides realtime updates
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

    setRenderVideoJob({
      pct: Math.min(100, Math.max(0, renderEvent.progress ?? 0)),
      message:
        toMessageString(
          renderEvent.progress_detail?.message ?? renderEvent.message,
        ).trim() || "Đang render…",
      detail: renderEvent.progress_detail ?? null,
      error: renderEvent.status === "failed" ? renderEvent.error : undefined,
    });

    if (renderEvent.status === "completed" && renderEvent.id !== renderToastJobIdRef.current) {
      renderToastJobIdRef.current = renderEvent.id;
      const result = renderEvent.result as { output_path?: string; absolute_path?: string } | undefined;
      const outputPath = result?.output_path ?? result?.absolute_path ?? "";
      showToast.success(
        outputPath
          ? `Đã xuất video (trong thư mục dự án): ${outputPath}`
          : "Đã xuất video vào thư mục dự án (render/).",
      );
    }

    if (
      renderEvent.status === "completed" ||
      renderEvent.status === "failed" ||
      renderEvent.status === "cancelled"
    ) {
      renderVideoJobIdRef.current = null;
      window.setTimeout(() => {
        setRenderVideoJob(null);
      }, renderEvent.status === "completed" ? 2200 : 5000);
    }
  }, [jobEvents, polledJobEvent]);

  useEffect(() => {
    if (activeJobId) {
      batchCompletedToastIdRef.current = null;
    }
  }, [activeJobId]);

  useEffect(() => {
    if (!activeJobId) {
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
        setPolledJobEvent(response.data);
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
        (frameEvent.job_type === "pipeline.run-batch" || frameEvent.job_type === "pipeline.run-frame" || frameEvent.job_type === "render.full")
      ) {
        applyJobResultLocally({
          id: frameEvent.job_id,
          type: frameEvent.job_type,
          status: "running",
          progress: 0,
          result: { frame_result: frameEvent.frame_result },
          progress_detail: frameEvent.progress_detail,
        });
      }
    };
    window.addEventListener("mkstudio.pipeline.frame.updated", handleFrameUpdated);
    return () => window.removeEventListener("mkstudio.pipeline.frame.updated", handleFrameUpdated);
  }, [activeJobId, applyJobResultLocally]);

  // Streaming pipeline (Pool_W) publishes ``streaming_pipeline.frame.completed``
  // the moment a single frame's narration is ready. Patch the editor list
  // text cell live so the user sees output flow in instead of waiting for
  // the whole batch to finish. We only honour events for the active job
  // and ignore them otherwise — stale events from a cancelled run must
  // not overwrite freshly edited text.
  useEffect(() => {
    const handler = (e: Event) => {
      if (!activeJobId) return;
      const detail = (e as CustomEvent<{
        frame_index?: number;
        narration_text?: string;
        batch_index?: number;
        batch_progress?: string;
        job_id?: string;
      }>).detail;
      if (!detail || detail.job_id !== activeJobId) return;
      const frameIndex =
        typeof detail.frame_index === "number" ? detail.frame_index : null;
      const narrationText =
        typeof detail.narration_text === "string" ? detail.narration_text : "";
      if (frameIndex === null || frameIndex < 0 || !narrationText) return;
      setFrames((current) => {
        let changed = false;
        const next = current.map((frame) => {
          if (frame.index !== frameIndex) return frame;
          const nextPipelineState = {
            ...frame.pipeline_state,
            status: "completed",
            stage: "writer",
            error: "",
            caption: narrationText,
            narration_text: narrationText,
            needs_review: false,
          };
          if (
            (frame.text || "") === narrationText &&
            frame.pipeline_state?.caption === narrationText &&
            frame.pipeline_state?.narration_text === narrationText &&
            frame.pipeline_state?.status === "completed"
          ) return frame;
          changed = true;
          return {
            ...frame,
            text: narrationText,
            pipeline_state: nextPipelineState,
          };
        });
        return changed ? next : current;
      });
      invalidateFrameDraft(frameIndex);
      // Drive the ribbon's progress pill + status indicator from the
      // streaming SSE so the user sees Pool_W's per-frame cadence
      // instead of waiting on the slower batch-level job progress.
      setCurrentProcessingFrameIndex(frameIndex);
      setFocusedProcessingFrame(frameIndex);
      const total = typeof frames.length === "number" ? frames.length : 0;
      if (total > 0) {
        setStatusText(`Đang xử lý khung ${frameIndex + 1}/${total}…`);
      }
      const firstCompletionForFrame = !completedFrameIndicesRef.current.has(frameIndex);
      if (firstCompletionForFrame) {
        completedFrameIndicesRef.current.add(frameIndex);
        completedFramesRef.current += 1;
        const now = Date.now();
        if (completedFramesRef.current >= 2 && batchStartTime > 0) {
          const elapsed = now - batchStartTime;
          const avg = elapsed / completedFramesRef.current;
          setAvgFrameTime(avg);
        }
        lastFrameTimeRef.current = now;
      }
    };
    window.addEventListener("mkstudio.streaming_pipeline.frame.completed", handler);
    return () =>
      window.removeEventListener("mkstudio.streaming_pipeline.frame.completed", handler);
  }, [activeJobId, frames.length, invalidateFrameDraft, setFrames, setStatusText]);

  // ❌ Removed CustomEvent listener - duplicate logic with jobEvents useEffect below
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

    if (trackedJobEvent.type === "pipeline.run-batch" || trackedJobEvent.type === "pipeline.run-frame" || trackedJobEvent.type === "render.full") {
      const appliedLocalPatch = applyProgressFrameResultLocally(trackedJobEvent);
      scheduleRefreshWhenProgressMayHaveMissedFrameResult(trackedJobEvent, appliedLocalPatch);
    }

    if (trackedJobEvent.type === "pipeline.run-batch" || trackedJobEvent.type === "render.full") {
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
          progressDetail.phase === "tts"
            ? "Đang tạo giọng đọc"
            : progressDetail.phase === "render_segments"
              ? "Đang dựng phân đoạn"
              : progressDetail.phase === "render_concat" || progressDetail.phase === "subtitle_gen" || progressDetail.phase === "post_processing"
                ? "Đang ghép và hậu kỳ"
                : "Đang tạo lời dẫn";
        setPipelineStage(phaseLabel);
        if (currentFrameNumber !== null) {
          setStatusText(`${phaseLabel} khung ${currentFrameNumber}/${total}…`);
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
      const shouldAutoRenderAfterBatch =
        trackedJobEvent.type === "pipeline.run-batch" &&
        trackedJobEvent.status === "completed" &&
        autoRenderAfterBatchJobIdRef.current === trackedJobEvent.id;
      if (
        trackedJobEvent.type === "pipeline.run-batch" &&
        trackedJobEvent.status !== "completed" &&
        autoRenderAfterBatchJobIdRef.current === trackedJobEvent.id
      ) {
        autoRenderAfterBatchJobIdRef.current = null;
      }
      const isBatchLike =
        trackedJobEvent.type === "pipeline.run-frame" ||
        trackedJobEvent.type === "pipeline.run-batch" ||
        trackedJobEvent.type === "render.full";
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

      if (shouldAutoRenderAfterBatch) {
        autoRenderAfterBatchJobIdRef.current = null;
        setStatusText("Batch đã xong, đang chuẩn bị render video…");
        window.setTimeout(() => {
          void enqueueRenderVideo({
            skipBusyCheck: true,
            skipClientCanRenderCheck: true,
          });
        }, 700);
      }
    }
  }, [
    activeJobId,
    activeFrameRefreshJobId,
    applyProgressFrameResultLocally,
    applyJobResultLocally,
    buildJobStatusMessage,
    enqueueRenderVideo,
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
  ]);

  const cleanupPipelineJobResources = useCallback(() => {
    clearPipelineFrameRefreshTimer();
    renderToastJobIdRef.current = null;
    batchCompletedToastIdRef.current = null;
    renderVideoJobIdRef.current = null;
    autoRenderAfterBatchJobIdRef.current = null;
  }, [clearPipelineFrameRefreshTimer]);

  return {
    processingFrameIndices,
    activeJobId,
    setActiveJobId,
    jobLaunchPending,
    stoppingJob,
    errorFrameCount,
    renderVideoJob,
    setRenderVideoJob,
    renderVideoJobIdRef,
    generatorBusy,
    canRenderVideo,
    hasAnyFrameText,
    continueReviewStartIndex,
    currentProcessingFrameIndex,
    totalProcessingFrames,
    pipelineStage,
    avgFrameTime,
    batchStartTime,
    handleRenderVideo,
    queueFullRender,
    handleCancelActiveJob,
    handleRunFrame,
    queueBatchRun,
    fetchErrorFrameCount,
    cleanupPipelineJobResources,
  };
}
