import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { fetchJson } from "../../../api/client";
import { usePipelineJobs } from "../usePipelineJobs";
import type { JobEvent } from "../../../hooks/useEventStream";

const stream = vi.hoisted(() => ({ events: [] as JobEvent[] }));
vi.mock("../../../api/client", () => ({ fetchJson: vi.fn(), NO_TIMEOUT: 0 }));
vi.mock("../../../hooks/useEventStream", () => ({ useEventStream: () => stream }));
vi.mock("../../../components/ui", () => ({ showToast: { custom: vi.fn(), error: vi.fn(), success: vi.fn() } }));
vi.mock("../../../utils/requestCache", () => ({ fetchJsonCached: vi.fn(), apiCache: { clear: vi.fn() } }));

const baseArgs = () => ({
  frames: [{ id: 0, index: 0, scene_id: "s_0", image: "a.png", video_reup: null, text: "Manual narration", text_export: "", pipeline_state: {} }],
  setFrames: vi.fn(),
  setStatusText: vi.fn(),
  setSelectedFrameIndex: vi.fn(),
  selectedFrameIndex: 0,
  invalidateFrameDraft: vi.fn(),
  clearAllFrameDrafts: vi.fn(),
  refreshProjectSummary: vi.fn().mockResolvedValue(undefined),
  refreshWorkspaceState: vi.fn().mockResolvedValue(undefined),
  ensureBeforeSnapshot: vi.fn().mockResolvedValue(undefined),
});

describe("usePipelineJobs preflight and optimistic state", () => {
  beforeEach(() => {
    stream.events = [];
    vi.mocked(fetchJson).mockReset();
  });

  it("flushes before a forced batch and preserves visible narration until results arrive", async () => {
    vi.mocked(fetchJson).mockResolvedValue({ data: { id: "job-1" } } as never);
    const args = baseArgs();
    const { result, unmount } = renderHook(() => usePipelineJobs(args));

    await act(async () => result.current.queueBatchRun({ force: true }));

    expect(args.ensureBeforeSnapshot).toHaveBeenCalledOnce();
    expect(fetchJson).toHaveBeenCalledWith("/pipeline/run-batch", expect.objectContaining({ method: "POST" }));
    expect(args.setFrames).not.toHaveBeenCalled();
    expect(args.clearAllFrameDrafts).not.toHaveBeenCalled();
    unmount();
  });

  it("does not submit a job or clear text when flush fails", async () => {
    const args = baseArgs();
    args.ensureBeforeSnapshot.mockRejectedValue(new Error("offline"));
    const { result, unmount } = renderHook(() => usePipelineJobs(args));

    await act(async () => result.current.queueBatchRun({ force: true }));

    expect(fetchJson).not.toHaveBeenCalled();
    expect(args.setFrames).not.toHaveBeenCalled();
    expect(args.clearAllFrameDrafts).not.toHaveBeenCalled();
    unmount();
  });

  it("shows F13 before F14 and keeps previews out of committed frames", async () => {
    const args = baseArgs();
    args.frames = [
      { ...args.frames[0], id: 12, index: 12, scene_id: "s_12" },
      { ...args.frames[0], id: 13, index: 13, scene_id: "s_13" },
    ];
    let acknowledge!: (value: { ok: true; data: { id: string } }) => void;
    const pending = new Promise<{ ok: true; data: { id: string } }>((resolve) => {
      acknowledge = resolve;
    });
    vi.mocked(fetchJson).mockImplementation(() => pending);
    const { result, rerender } = renderHook(() => usePipelineJobs(args));
    let launch!: Promise<void>;
    act(() => { launch = result.current.queueBatchRun({ force: true }); });
    await waitFor(() => expect(fetchJson).toHaveBeenCalled());

    const sendPreview = (detail: object) => {
      act(() => window.dispatchEvent(new CustomEvent("mkstudio.narration.preview", { detail })));
    };
    sendPreview({ job_id: "job-1", frame_id: "s_12", text: "Bản thử F13" });
    await act(async () => {
      acknowledge({ ok: true, data: { id: "job-1" } });
      await launch;
    });
    expect(result.current.narrationPreviews.get("s_12")).toBe("Bản thử F13");
    expect(result.current.narrationPreviews.has("s_13")).toBe(false);
    expect(args.setFrames).not.toHaveBeenCalled();
    expect(args.invalidateFrameDraft).not.toHaveBeenCalled();

    sendPreview({ job_id: "job-old", frame_id: "s_12", text: "Muộn" });
    expect(result.current.narrationPreviews.get("s_12")).toBe("Bản thử F13");
    sendPreview({ job_id: "job-1", frame_ids: ["s_12", "s_13"] });
    expect(result.current.narrationPreviews.size).toBe(0);
    sendPreview({ job_id: "job-1", frame_id: "s_12", text: "Lời thử lại F13" });
    act(() => window.dispatchEvent(new CustomEvent("mkstudio.pipeline.frame.updated", {
      detail: {
        job_id: "job-1",
        job_type: "pipeline.run-batch",
        frame_result: { frame_index: 12, scene_id: "s_12", status: "completed", narration_text: "Lời đã lưu F13" },
      },
    })));
    expect(result.current.narrationPreviews.size).toBe(0);
    expect(args.setFrames).toHaveBeenCalledOnce();

    sendPreview({ job_id: "job-1", frame_id: "s_13", text: "" });
    expect(result.current.narrationPreviews.get("s_13")).toBe("");
    stream.events = [{ id: "job-1", type: "pipeline.run-batch", status: "failed", progress: 50 }];
    rerender();
    expect(result.current.narrationPreviews.size).toBe(0);
    sendPreview({ job_id: "job-1", frame_id: "s_13", text: "Muộn" });
    expect(result.current.narrationPreviews.size).toBe(0);
  });

  it.each(["narration", "tts"] as const)(
    "tracks a running %s retry from its acknowledgement and sends a stop request",
    async (stage) => {
      const id = "job_1234567890abcdef1234567890abcdef";
      const running = { id, type: "pipeline.retry-failed", status: "running", progress: 0 };
      vi.mocked(fetchJson).mockImplementation(async (path) => {
        if (path === "/pipeline/retry-failed") return { ok: true, data: { id } };
        if (path === `/jobs/${id}`) return { ok: true, data: running };
        return { ok: true, data: {} };
      });
      const args = baseArgs();
      const { result, rerender } = renderHook(() => usePipelineJobs(args));

      await act(async () => result.current.submitRetry("project-1", ["s_0"], stage));

      expect(fetchJson).toHaveBeenCalledWith("/pipeline/retry-failed", expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ project_id: "project-1", scene_ids: ["s_0"], stage }),
      }));
      expect(result.current.activeJobId).toBe(id);
      expect(result.current.generatorBusy).toBe(true);
      act(() => window.dispatchEvent(new CustomEvent("mkstudio.pipeline.frame.updated", {
        detail: {
          job_id: id,
          job_type: "pipeline.retry-failed",
          frame_result: { frame_index: 0, scene_id: "s_0", status: "completed" },
          progress_detail: { phase: stage, completed: 1, total_frames: 2 },
        },
      })));
      const label = stage === "tts" ? "Thử lại giọng đọc" : "Thử lại lời kể";
      expect(args.setStatusText).toHaveBeenCalledWith(`${label} 1/2 khung.`);
      await act(async () => result.current.handleCancelActiveJob());
      expect(fetchJson).toHaveBeenCalledWith(`/pipeline/cancel-job/${id}`, { method: "POST" });
      stream.events = [{ ...running, status: "cancelled" }];
      rerender();
      expect(result.current.activeJobId).toBeNull();
    },
  );

  it("refreshes the workspace when a tracked narration retry fails after partial writes", async () => {
    const id = "job_1234567890abcdef1234567890abcdef";
    const terminal = { id, type: "pipeline.retry-failed", status: "failed", progress: 50, error: "batch failed" };
    vi.mocked(fetchJson).mockImplementation(async (path) => {
      if (path === "/pipeline/retry-failed") return { ok: true, data: { id } };
      if (path === `/jobs/${id}`) return { ok: true, data: terminal };
      return { ok: true, data: {} };
    });
    const args = baseArgs();
    const { result } = renderHook(() => usePipelineJobs(args));
    await act(async () => result.current.submitRetry("project-1", ["s_0"], "narration"));
    await waitFor(() => expect(args.refreshWorkspaceState).toHaveBeenCalledWith(true, false));
    expect(result.current.activeJobId).toBeNull();
    expect(args.setStatusText).toHaveBeenCalledWith(expect.stringContaining("batch failed"));
  });
});
