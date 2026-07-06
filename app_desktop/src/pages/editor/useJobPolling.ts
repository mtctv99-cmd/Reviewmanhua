import { useState, useCallback, useRef, useEffect } from "react";
import { useEventStream, type JobEvent } from "../../hooks/useEventStream";
import { fetchJson } from "../../api/client";
import type { ApiResponse, Frame } from "./editorTypes";

const TERMINAL_JOB_STATUSES = new Set(["completed", "failed", "cancelled"]);

function toMessageString(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "";
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try { return JSON.stringify(value); } catch { return ""; }
}

export function isTerminalJobEvent(event: JobEvent): boolean {
  return TERMINAL_JOB_STATUSES.has(event.status);
}

export function useJobPolling() {
  const { events: jobEvents } = useEventStream();
  const [polledJobEvent, setPolledJobEvent] = useState<JobEvent | null>(null);
  const pollIntervalRef = useRef<number | null>(null);

  const startPolling = useCallback((jobId: string, intervalMs = 1000) => {
    if (pollIntervalRef.current !== null) {
      clearInterval(pollIntervalRef.current);
    }
    pollIntervalRef.current = window.setInterval(async () => {
      try {
        const response = await fetchJson<ApiResponse<{ event: JobEvent }>>(`/jobs/${jobId}/poll`);
        setPolledJobEvent(response.data?.event ?? null);
      } catch {
        // polling error — ignore, next tick will retry
      }
    }, intervalMs);
  }, []);

  const stopPolling = useCallback(() => {
    if (pollIntervalRef.current !== null) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => { if (pollIntervalRef.current !== null) clearInterval(pollIntervalRef.current); };
  }, []);

  return {
    jobEvents,
    polledJobEvent,
    setPolledJobEvent,
    startPolling,
    stopPolling,
    isTerminalJobEvent,
    toMessageString,
  };
}
