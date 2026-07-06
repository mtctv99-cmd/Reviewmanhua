import { useState, useCallback, useRef } from "react";
import type { JobEvent } from "../../hooks/useEventStream";

type RenderVideoJobState = {
  pct: number;
  message: string;
  detail?: JobEvent["progress_detail"];
  error?: string | null;
};

const TERMINAL_JOB_STATUSES = new Set(["completed", "failed", "cancelled"]);

export function selectRenderVideoEvent(
  events: JobEvent[],
  trackedRenderJobId: string | null,
  polledEvent: JobEvent | null = null,
): JobEvent | null {
  const isRenderJob = (event: JobEvent) => event.type === "render.video" || event.type === "render.full";
  const pollEvent = polledEvent && isRenderJob(polledEvent) &&
    (trackedRenderJobId === "__pending__" || polledEvent.id === trackedRenderJobId) ? polledEvent : null;
  if (trackedRenderJobId === "__pending__") {
    return events.find((event) => isRenderJob(event) && !TERMINAL_JOB_STATUSES.has(event.status))
      ?? (pollEvent && !isTerminalJobEvent(pollEvent) ? pollEvent : null);
  }
  if (!trackedRenderJobId) return null;
  const streamEvent = events.find((event) => event.id === trackedRenderJobId) ?? null;
  const terminalEvents = [pollEvent, streamEvent].filter((e): e is JobEvent => e !== null && isTerminalJobEvent(e));
  if (terminalEvents.length > 0) return terminalEvents.find((event) => event.result !== undefined) ?? terminalEvents[0];
  return streamEvent ?? pollEvent;
}

function isTerminalJobEvent(event: JobEvent): boolean {
  return TERMINAL_JOB_STATUSES.has(event.status);
}

export function useRenderProgress() {
  const [renderVideoJob, setRenderVideoJob] = useState<RenderVideoJobState | null>(null);
  const renderToastJobIdRef = useRef<string | null>(null);
  const renderVideoJobIdRef = useRef<string | null>(null);

  const updateRenderProgress = useCallback((event: JobEvent) => {
    if (event.status === "running") {
      setRenderVideoJob({
        pct: event.progress ?? 0,
        message: event.message ?? "Đang render…",
        detail: event.progress_detail,
      });
    } else if (TERMINAL_JOB_STATUSES.has(event.status)) {
      if (event.status === "completed") {
        setRenderVideoJob(null);
      } else {
        setRenderVideoJob((prev) => prev ? { ...prev, error: event.error ?? event.message } : null);
      }
    }
  }, []);

  return {
    renderVideoJob,
    setRenderVideoJob,
    renderToastJobIdRef,
    renderVideoJobIdRef,
    updateRenderProgress,
  };
}
