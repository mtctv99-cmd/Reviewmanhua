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
    frame_total?: number;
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
    stage_key?: string;
    stage_label?: string;
    stage_current?: number;
    stage_total?: number;
    message?: string;
  } | null;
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
          new CustomEvent("review.frame.updated", {
            detail: {
              job_id: payload.job_id,
              job_type: payload.job_type,
              frame_result: payload.frame_result,
              progress_detail: payload.progress_detail,
            },
          }),
        );
        window.dispatchEvent(
          new CustomEvent("mkstudio.pipeline.frame.updated", {
            detail: {
              job_id: payload.job_id,
              job_type: payload.job_type,
              frame_result: payload.frame_result,
              progress_detail: payload.progress_detail,
            },
          }),
        );
      } catch (error) {
        logger.error("Pipeline frame event parse failed", error);
      }
    });

    source.addEventListener("review.frame.updated", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("review.frame.updated", { detail: payload }),
        );
      } catch (error) {
        logger.error("Review frame event parse failed", error);
      }
    });

    // Streaming-pipeline per-frame narration. Pool_W publishes this the
    // moment a single frame's narration is ready, before the rest of the
    // batch finishes. We re-emit it as a window event so the editor list
    // can patch the text cell live without waiting for the job's final
    // ``progress_detail.frame_result`` payload.
    source.addEventListener("streaming_pipeline.frame.completed", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data) as {
          frame_index?: number;
          narration_text?: string;
          batch_index?: number;
          batch_progress?: string;
          job_id?: string;
        };
        window.dispatchEvent(
          new CustomEvent("mkstudio.streaming_pipeline.frame.completed", {
            detail: payload,
          }),
        );
      } catch (error) {
        logger.error("Streaming pipeline frame event parse failed", error);
      }
    });

        source.addEventListener("crop:suggest_progress", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.suggest_progress", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop suggest progress event parse failed", error);
      }
    });

    source.addEventListener("crop:section_suggested", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.section_suggested", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop section suggested event parse failed", error);
      }
    });

    source.addEventListener("crop:heuristic_suggested", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.heuristic_suggested", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop heuristic suggested event parse failed", error);
      }
    });

    source.addEventListener("error", (event) => {
      logger.warn("Event stream error", { eventType: event.type });
    });

    return () => source.close();
  }, []);

  return { events };
}
