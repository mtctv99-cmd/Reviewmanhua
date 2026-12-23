import { useEffect, useState } from "react";

import { getBackendUrl } from "../api/client";
import { localApiTokenQuery } from "../api/localApiAuth";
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
    text_completed?: number;
    tts_completed?: number;
    render_completed?: number;
  } | null;
};

export type PipelineFrameEvent = {
  job_id: string;
  job_type: string;
  frame_result: unknown;
  progress_detail?: JobEvent["progress_detail"];
};

export type NarrationPreviewEvent =
  | { job_id: string; frame_id: string; text: string }
  | { job_id: string; frame_ids: string[] };

export function useEventStream(enabled = true) {
  const [events, setEvents] = useState<JobEvent[]>([]);

  useEffect(() => {
    if (!enabled) return;
    const source = new EventSource(
      `${getBackendUrl()}/events/stream${localApiTokenQuery()}`,
    );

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

    source.addEventListener("narration.preview", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data) as NarrationPreviewEvent;
        window.dispatchEvent(new CustomEvent("mkstudio.narration.preview", { detail: payload }));
      } catch (error) {
        logger.error("Narration preview event parse failed", error);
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

    source.addEventListener("crop:watermark_progress", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.watermark_progress", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop watermark progress event parse failed", error);
      }
    });

    source.addEventListener("crop:watermarks_cleaned", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.watermarks_cleaned", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop watermarks cleaned event parse failed", error);
      }
    });

    source.addEventListener("crop:slice_progress", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.slice_progress", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop slice progress event parse failed", error);
      }
    });

    source.addEventListener("crop:load_progress", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.load_progress", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop load progress event parse failed", error);
      }
    });

    source.addEventListener("crop:load_completed", (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data);
        window.dispatchEvent(
          new CustomEvent("mkstudio.crop.load_completed", { detail: payload }),
        );
      } catch (error) {
        logger.error("Crop load completed event parse failed", error);
      }
    });

    source.addEventListener("error", (event) => {
      logger.warn("Event stream error", { eventType: event.type });
    });

    return () => source.close();
  }, [enabled]);

  return { events };
}
