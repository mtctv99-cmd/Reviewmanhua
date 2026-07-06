import { useCallback, useRef, useState } from "react";
import { fetchJson, NO_TIMEOUT } from "../../api/client";
import type { RenderProfile } from "../../features/render/RenderProfileTypes";
import type { JobEvent } from "../../hooks/useEventStream";
import type { ApiResponse } from "./editorTypes";

type QueueBatchRunOptions = {
  continueReview?: boolean;
  force?: boolean;
  startFrameIndex?: number;
  renderAfterComplete?: boolean;
};

type QueueFullRenderOptions = {
  forceText?: boolean;
  startFrameIndex?: number;
  profile?: RenderProfile;
};

export function usePipelineSubmit() {
  const [jobLaunchPending, setJobLaunchPending] = useState(false);

  const enqueueJob = useCallback(async (endpoint: string, body: Record<string, unknown>): Promise<string | null> => {
    setJobLaunchPending(true);
    try {
      const response = await fetchJson<ApiResponse<{ id: string }>>(endpoint, {
        method: "POST",
        body: JSON.stringify(body),
      });
      return response.data?.id ?? null;
    } finally {
      setJobLaunchPending(false);
    }
  }, []);

  const queueBatchJob = useCallback(async (options: QueueBatchRunOptions = {}): Promise<string | null> => {
    return enqueueJob("/pipeline/v4/batch", {
      force: options.force ?? false,
      dry_run: false,
      start_frame_index: options.startFrameIndex ?? 0,
      continue_review: options.continueReview ?? false,
      render_after_complete: options.renderAfterComplete ?? false,
    });
  }, [enqueueJob]);

  const queueFrameJob = useCallback(async (frameIndex: number, force?: boolean): Promise<string | null> => {
    return enqueueJob("/pipeline/v4/frame", {
      frame_index: frameIndex,
      force: force ?? false,
      dry_run: false,
    });
  }, [enqueueJob]);

  const queueRenderVideoJob = useCallback(async (profile?: Record<string, unknown>, force_tts?: boolean): Promise<string | null> => {
    return enqueueJob("/render/video", { profile, force_tts: force_tts ?? false });
  }, [enqueueJob]);

  const queueFullRenderJob = useCallback(async (options: QueueFullRenderOptions = {}): Promise<string | null> => {
    return enqueueJob("/render/full", {
      force_text: options.forceText ?? false,
      start_frame_index: options.startFrameIndex ?? 0,
      profile: options.profile ?? null,
    });
  }, [enqueueJob]);

  const cancelJob = useCallback(async (jobId: string): Promise<void> => {
    await fetchJson<ApiResponse<unknown>>(`/jobs/${jobId}/cancel`, { method: "POST" });
  }, []);

  return {
    jobLaunchPending, setJobLaunchPending,
    queueBatchJob, queueFrameJob, queueRenderVideoJob, queueFullRenderJob, cancelJob,
    enqueueJob,
  };
}
