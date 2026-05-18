import { useEffect, useState } from "react";

import { fetchJson } from "../../api/client";
import { Button, Modal, showToast } from "../../components/ui";
import { useEventStream, type JobEvent } from "../../hooks/useEventStream";
import type { ApiResponse } from "../../pages/editor/editorTypes";
import { ReviewScriptPreview } from "./ReviewScriptPreview";
import type { ReviewAgentScriptSegment } from "./types";

import "./ReviewAgentModal.css";

type ReviewAgentModalProps = {
  open: boolean;
  onClose: () => void;
  onHighlightFrame: (frameIndex: number) => void;
};

type ReviewAgentScriptPayload = {
  run_id: string;
  segments: ReviewAgentScriptSegment[];
};

type ReviewAgentJobResult = {
  run_id?: string;
  frame_total?: number;
  segment_count?: number;
};

type ReviewAgentJobPayload = JobEvent & {
  payload?: Record<string, unknown>;
  result?: ReviewAgentJobResult | null;
};

function describeReviewAgentJob(job: ReviewAgentJobPayload): string {
  const detail = job.progress_detail;
  const message = detail?.message ?? job.message;
  if (job.status === "completed") {
    const result = job.result;
    return `Hoàn tất ${result?.frame_total ?? 0} frame · ${result?.segment_count ?? 0} final segment`;
  }
  if (job.status === "failed") {
    return job.error ? `Lỗi: ${job.error}` : "Review Agent chạy lỗi.";
  }
  if (job.status === "cancelled") {
    return "Đã dừng Review Agent.";
  }
  return `${Math.round(job.progress ?? 0)}% · ${message ?? detail?.phase ?? "Đang chạy Review Agent…"}`;
}

export function ReviewAgentModal({ open, onClose, onHighlightFrame }: ReviewAgentModalProps) {
  const { events } = useEventStream();
  const [segments, setSegments] = useState<ReviewAgentScriptSegment[]>([]);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [currentRunId, setCurrentRunId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [runSummary, setRunSummary] = useState<string | null>(null);
  const [savingSegmentId, setSavingSegmentId] = useState<string | null>(null);

  async function loadReviewAgentPreview(runId: string) {
    const encodedRunId = encodeURIComponent(runId);
    await fetchJson<ApiResponse<unknown>>(`/review-agent/scenes?run_id=${encodedRunId}`);
    const response = await fetchJson<ApiResponse<ReviewAgentScriptPayload>>(
      `/review-agent/script?run_id=${encodedRunId}`,
    );
    setCurrentRunId(response.data?.run_id || runId);
    setSegments(response.data?.segments ?? []);
  }

  async function loadInitialSegments() {
    try {
      if (currentRunId) {
        await loadReviewAgentPreview(currentRunId);
      }
    } catch {
      setSegments([]);
    }
  }

  useEffect(() => {
    if (open) {
      void loadInitialSegments();
    }
  }, [open]);

  useEffect(() => {
    function handleReviewFrameUpdated(event: Event) {
      const detail = (event as CustomEvent).detail ?? {};
      const frameResult = detail.frame_result ?? detail;
      if (!frameResult?.segment_id || typeof frameResult.frame_index !== "number") {
        return;
      }
      const segmentId: string = frameResult.segment_id;
      const textTts: string = frameResult.text_tts ?? "";
      const frameIndex: number = frameResult.frame_index;
      const runId: string = frameResult.run_id ?? "";
      if (runId) {
        setCurrentRunId(runId);
      }

      setSegments((prev) => {
        const idx = prev.findIndex((s) => s.segment_id === segmentId);
        if (idx >= 0) {
          const updated = prev.slice();
          updated[idx] = { ...updated[idx], text_tts: textTts };
          return updated;
        }
        const newSegment: ReviewAgentScriptSegment = {
          segment_id: segmentId,
          run_id: runId,
          story_id: "",
          scene_id: null,
          segment_index: frameIndex,
          frame_start: frameIndex,
          frame_end: frameIndex,
          frames: [frameIndex],
          text_tts: textTts,
          target_duration_sec: null,
          evidence_links: [],
          critic_report: {},
          status: "draft",
        };
        return [...prev, newSegment].sort((a, b) => a.segment_index - b.segment_index);
      });
    }

    window.addEventListener("review.frame.updated", handleReviewFrameUpdated);
    return () => window.removeEventListener("review.frame.updated", handleReviewFrameUpdated);
  }, []);

  useEffect(() => {
    if (!activeJobId) {
      return;
    }
    const job = events.find((event) => event.id === activeJobId && event.type === "review-agent.run") as
      | ReviewAgentJobPayload
      | undefined;
    if (!job) {
      return;
    }
    setRunSummary(describeReviewAgentJob(job));
    if (job.status === "completed") {
      setRunning(false);
      setActiveJobId(null);
    } else if (job.status === "failed" || job.status === "cancelled") {
      setRunning(false);
      setActiveJobId(null);
      if (job.status === "failed") {
        showToast.error(job.error ?? "Review Agent chạy lỗi.");
      }
    }
  }, [activeJobId, events]);

  async function pollReviewAgentJob(jobId: string): Promise<ReviewAgentJobPayload | null> {
    for (let attempt = 0; attempt < 120; attempt += 1) {
      const response = await fetchJson<ApiResponse<ReviewAgentJobPayload>>(`/jobs/${encodeURIComponent(jobId)}`);
      const job = response.data;
      if (!job) {
        throw new Error("Không đọc được trạng thái job Review Agent.");
      }
      setRunSummary(describeReviewAgentJob(job));
      if (job.status === "completed") {
        return job;
      }
      if (job.status === "failed") {
        throw new Error(job.error ?? "Review Agent chạy lỗi.");
      }
      if (job.status === "cancelled") {
        return job;
      }
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }
    throw new Error("Review Agent chạy quá lâu, hãy kiểm tra Jobs để xem trạng thái.");
  }

  async function runReviewAgent() {
    setRunning(true);
    setRunSummary("Đang xếp hàng Review Agent…");
    try {
      const response = await fetchJson<ApiResponse<ReviewAgentJobPayload>>("/review-agent/run", {
        method: "POST",
        body: JSON.stringify({ mode: "quick" }),
      });
      const job = response.data;
      if (!job?.id) {
        throw new Error("Review Agent chưa trả job id.");
      }
      setActiveJobId(job.id);
      setRunSummary(describeReviewAgentJob(job));
      const completedJob = await pollReviewAgentJob(job.id);
      const runId = completedJob?.result?.run_id;
      if (completedJob?.status === "completed" && runId) {
        await loadReviewAgentPreview(runId);
      }
    } catch (error) {
      setActiveJobId(null);
      setRunSummary(null);
      showToast.error(error instanceof Error ? error.message : "Không chạy được Review Agent.");
    } finally {
      setRunning(false);
    }
  }

  async function cancelReviewAgent() {
    if (!activeJobId) {
      return;
    }
    try {
      await fetchJson<ApiResponse<unknown>>(`/jobs/${encodeURIComponent(activeJobId)}/cancel`, {
        method: "POST",
      });
      setRunSummary("Đang yêu cầu dừng Review Agent…");
    } catch (error) {
      showToast.error(error instanceof Error ? error.message : "Không dừng được Review Agent.");
    }
  }

  async function saveSegment(segmentId: string, textTts: string, userEdited: boolean) {
    const runId = segments.find((segment) => segment.segment_id === segmentId)?.run_id || currentRunId;
    if (!runId) {
      showToast.error("Thiếu run_id để lưu segment.");
      return;
    }
    setSavingSegmentId(segmentId);
    try {
      await fetchJson<ApiResponse<unknown>>(`/review-agent/script/${encodeURIComponent(segmentId)}`, {
        method: "PATCH",
        body: JSON.stringify({ run_id: runId, text_tts: textTts, user_edited: userEdited }),
      });
      setSegments((prev) =>
        prev.map((s) => (s.segment_id === segmentId ? { ...s, text_tts: textTts } : s)),
      );
      showToast.success("Đã lưu segment.");
    } catch (error) {
      showToast.error(error instanceof Error ? error.message : "Không lưu được segment.");
    } finally {
      setSavingSegmentId(null);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="review-agent-modal"
      ariaLabelledBy="review-agent-modal-title"
    >
      <div className="modal-header review-agent-modal-header">
        <div>
          <p className="ui-kicker">Review Agent</p>
          <h2 id="review-agent-modal-title">Script Preview</h2>
        </div>
        <button type="button" className="modal-close" onClick={onClose} aria-label="Đóng">
          ×
        </button>
      </div>

      <div className="review-agent-toolbar">
        <div className="review-agent-run-status">
          {runSummary ? <small>{runSummary}</small> : <small>{segments.length} segment</small>}
        </div>
        <div className="review-agent-toolbar-actions">
          <Button variant="primary" size="sm" disabled={running} onClick={() => void runReviewAgent()}>
            {running ? "Đang chạy…" : "Chạy Review Agent"}
          </Button>
          {running && activeJobId ? (
            <Button variant="secondary" size="sm" onClick={() => void cancelReviewAgent()}>
              Dừng
            </Button>
          ) : null}
        </div>
      </div>

      <ReviewScriptPreview
        segments={segments}
        savingSegmentId={savingSegmentId}
        onSaveSegment={(segmentId, textTts, userEdited) => void saveSegment(segmentId, textTts, userEdited)}
        onHighlightFrame={onHighlightFrame}
      />
    </Modal>
  );
}
