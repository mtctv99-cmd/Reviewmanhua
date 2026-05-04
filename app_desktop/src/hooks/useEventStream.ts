import { useEffect, useState } from "react";

import { getBackendUrl } from "../api/client";
import { createLogger } from "../lib/logger";

const logger = createLogger("EventStream");

export type JobEvent = {
  id: string;
  type: string;
  status: string;
  progress: number;
  message?: string;
  error?: string;
  result?: unknown;
  cancel_requested?: boolean;
  progress_detail?: {
    phase?: string;
    current_frame?: number;
    total_frames?: number;
    frame_index?: number;
    completed?: number;
    failed?: number;
    skipped?: number;
    cancelled?: number;
    current?: number;
    generated?: number;
    reused_existing?: number;
    tts_action?: string;
    tts_attempt?: number;
    tts_max_attempts?: number;
    audio_path?: string;
    stage?: string;
    message?: string;
  } | null;
  chunk_index?: number;
  chunk_state?: string;
  frame_indices?: number[];
  attempt?: number;
  total_chunks?: number;
  completed_chunks?: number;
  failed_chunks?: number;
};

export type PipelineFrameEvent = {
  job_id: string;
  job_type: string;
  frame_result: unknown;
  progress_detail?: JobEvent["progress_detail"];
};

export function useEventStream() {
  const [events, setEvents] = useState<JobEvent[]>([]);

  useEffect(() => {
    const source = new EventSource(`${getBackendUrl()}/events/stream`);

    source.addEventListener("open", () => {
      logger.debug("Event stream opened");
    });

    source.addEventListener("job.updated", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data) as JobEvent;
        logger.debug("Job event received", {
          id: payload.id,
          type: payload.type,
          status: payload.status,
          progress: payload.progress,
        });

        // ❌ Removed CustomEvent dispatch - causes double-update pattern
        // State update via setEvents is sufficient to trigger re-renders
        // window.dispatchEvent(new CustomEvent<JobEvent>("mkstudio.job.updated", { detail: payload }));

        setEvents((current) => {
          const next = current.filter((item) => item.id !== payload.id);
          return [payload, ...next].slice(0, 20);
        });
      } catch (error) {
        logger.error("Job event parse failed", error);
      }
    });

    source.addEventListener("pipeline.frame.updated", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data) as PipelineFrameEvent;
        window.dispatchEvent(
          new CustomEvent<PipelineFrameEvent>("mkstudio.pipeline.frame.updated", {
            detail: payload,
          }),
        );
      } catch (error) {
        logger.error("Pipeline frame event parse failed", error);
      }
    });

    source.addEventListener("error", (event) => {
      logger.warn("Event stream error", { eventType: event.type });
    });

    return () => source.close();
  }, []);

  return { events };
}
