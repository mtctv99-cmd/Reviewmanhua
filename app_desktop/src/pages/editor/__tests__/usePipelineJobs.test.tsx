import { renderHook, act, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, beforeEach, vi } from "vitest";

import { selectRenderVideoEvent, usePipelineJobs } from "../usePipelineJobs";
import type { Frame } from "../editorTypes";

const {
  fetchJsonMock,
  fetchJsonCachedMock,
  toastErrorMock,
} = vi.hoisted(() => ({
  fetchJsonMock: vi.fn(),
  fetchJsonCachedMock: vi.fn(),
  toastErrorMock: vi.fn(),
}));

vi.mock("../../../api/client", () => ({
  fetchJson: fetchJsonMock,
  NO_TIMEOUT: 0,
}));

vi.mock("../../../hooks/useEventStream", () => ({
  useEventStream: () => ({ events: [] }),
}));

vi.mock("../../../components/ui", () => ({
  showToast: {
    error: toastErrorMock,
    success: vi.fn(),
    custom: vi.fn(),
  },
}));

vi.mock("../../../utils/requestCache", () => ({
  fetchJsonCached: fetchJsonCachedMock,
  apiCache: {
    clear: vi.fn(),
  },
}));

function createFrame(overrides: Partial<Frame> = {}): Frame {
  return {
    id: 1,
    index: 0,
    image: "frame-1.png",
    video_reup: null,
    text: "Caption goc",
    text_export: "",
    pipeline_state: {
      status: "completed",
      stage: "story_narration_writer",
      error: "",
      caption: "Caption goc",
      retrieved_context_count: 3,
      needs_review: true,
      narration_text: "Caption goc",
      writer_confidence: "low",
      composition_mode: "narrative",
    },
    ...overrides,
  };
}

function useHarness(
  initialFrames: Frame[],
  refreshWorkspaceState = vi.fn(async () => undefined),
) {
  const [frames, setFrames] = useState(initialFrames);
  const [statusText, setStatusText] = useState("");
  const [selectedFrameIndex, setSelectedFrameIndex] = useState(0);

  const pipelineJobs = usePipelineJobs({
    frames,
    setFrames,
    setStatusText,
    setSelectedFrameIndex,
    selectedFrameIndex,
    invalidateFrameDraft: vi.fn(),
    clearAllFrameDrafts: vi.fn(),
    refreshProjectSummary: vi.fn(async () => undefined),
    refreshWorkspaceState,
  });

  return {
    frames,
    statusText,
    selectedFrameIndex,
    queueBatchRun: pipelineJobs.queueBatchRun,
  };
}

describe("usePipelineJobs", () => {
  beforeEach(() => {
    vi.useRealTimers();
    fetchJsonMock.mockReset();
    fetchJsonCachedMock.mockReset();
    toastErrorMock.mockReset();
    fetchJsonCachedMock.mockResolvedValue({ data: { error_frames: [], total: 0 } });
  });

  it("khong xoa du lieu frame neu full batch rerun enqueue that bai", async () => {
    const initialFrames = [createFrame()];
    fetchJsonMock.mockRejectedValueOnce(new Error("Provider AI tu choi request."));

    const { result } = renderHook(() => useHarness(initialFrames));

    await act(async () => {
      await result.current.queueBatchRun({ force: true, startFrameIndex: 0 });
    });

    await waitFor(() => {
      expect(result.current.statusText).toBe("Provider AI tu choi request.");
    });
    expect(result.current.frames).toEqual(initialFrames);
    expect(toastErrorMock).toHaveBeenCalledWith("Provider AI tu choi request.");
  });

  it("refresh frames khi batch progress co completed nhung thieu frame_result", async () => {
    vi.useFakeTimers();
    const refreshWorkspaceState = vi.fn(async () => undefined);
    fetchJsonMock.mockResolvedValueOnce({
      data: {
        id: "job-1",
        type: "pipeline.run-batch",
        status: "queued",
        progress: 0,
      },
    });

    const { result } = renderHook(() => useHarness([createFrame()], refreshWorkspaceState));

    await act(async () => {
      await result.current.queueBatchRun({ force: false, startFrameIndex: 0 });
    });
    await act(async () => {
      await Promise.resolve();
    });

    await act(async () => {
      window.dispatchEvent(
        new CustomEvent("mkstudio.job.updated", {
          detail: {
            id: "job-1",
            type: "pipeline.run-batch",
            status: "running",
            progress: 20,
            progress_detail: {
              completed: 1,
              total_frames: 1,
            },
          },
        }),
      );
      await vi.advanceTimersByTimeAsync(300);
    });

    expect(refreshWorkspaceState).toHaveBeenCalledWith(true, false);
  });

  it("cap nhat live text tu pipeline.frame.updated", async () => {
    fetchJsonMock.mockResolvedValueOnce({
      data: {
        id: "job-live-text",
        type: "pipeline.run-batch",
        status: "queued",
        progress: 0,
      },
    });

    const { result } = renderHook(() => useHarness([createFrame({ text: "" })]));

    await act(async () => {
      await result.current.queueBatchRun({ force: false, startFrameIndex: 0 });
    });

    await act(async () => {
      window.dispatchEvent(
        new CustomEvent("mkstudio.pipeline.frame.updated", {
          detail: {
            job_id: "job-live-text",
            job_type: "pipeline.run-batch",
            frame_result: {
              frame_index: 0,
              narration_text: "Text final mới.",
              error: "",
            },
            progress_detail: { completed: 1, total_frames: 1 },
          },
        }),
      );
    });

    expect(result.current.frames[0].text).toBe("Text final mới.");
    expect(result.current.frames[0].pipeline_state.caption).toBe("Text final mới.");
    expect(result.current.frames[0].pipeline_state.narration_text).toBe("Text final mới.");
    expect(result.current.frames[0].pipeline_state.status).toBe("completed");
    expect(result.current.frames[0].pipeline_state.needs_review).toBe(true);
  });

  it("bo qua pipeline.frame.updated khong thuoc active job", async () => {
    fetchJsonMock.mockResolvedValueOnce({
      data: {
        id: "job-current",
        type: "pipeline.run-batch",
        status: "queued",
        progress: 0,
      },
    });

    const { result } = renderHook(() => useHarness([createFrame({ text: "Text hiện tại" })]));

    await act(async () => {
      await result.current.queueBatchRun({ force: false, startFrameIndex: 0 });
    });

    await act(async () => {
      window.dispatchEvent(
        new CustomEvent("mkstudio.pipeline.frame.updated", {
          detail: {
            job_id: "job-old",
            job_type: "pipeline.run-batch",
            frame_result: {
              frame_index: 0,
              narration_text: "Text job cũ.",
              error: "",
            },
            progress_detail: { completed: 1, total_frames: 1 },
          },
        }),
      );
    });

    expect(result.current.frames[0].text).toBe("Text hiện tại");
    expect(result.current.frames[0].pipeline_state.narration_text).toBe("Caption goc");
  });

  it("khong hien dang xu ly frame tiep theo khi batch da completed", async () => {
    vi.useFakeTimers();
    fetchJsonMock.mockResolvedValueOnce({
      data: {
        id: "job-completed-progress",
        type: "pipeline.run-batch",
        status: "queued",
        progress: 0,
      },
    });

    const { result } = renderHook(() => useHarness([createFrame()]));

    await act(async () => {
      await result.current.queueBatchRun({ force: false, startFrameIndex: 0 });
    });

    await act(async () => {
      window.dispatchEvent(
        new CustomEvent("mkstudio.job.updated", {
          detail: {
            id: "job-completed-progress",
            type: "pipeline.run-batch",
            status: "completed",
            progress: 100,
            message: "Hoàn tất batch: 1/1 khung thành công, 0 lỗi, 0 bỏ qua.",
            result: {
              summary: { completed: 1, failed: 0, skipped: 0, total: 1 },
            },
            progress_detail: {
              phase: "completed",
              completed: 1,
              total_frames: 1,
            },
          },
        }),
      );
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(result.current.statusText).not.toContain("Đang xử lý khung 2/1");
  });

  it("run all enqueue render video sau khi batch completed", async () => {
    fetchJsonMock.mockImplementation(async (path: string) => {
      if (path === "/pipeline/run-batch") {
        return {
          data: {
            id: "batch-1",
            type: "pipeline.run-batch",
            status: "queued",
            progress: 0,
          },
        };
      }
      if (path === "/jobs/batch-1") {
        return {
          data: {
            id: "batch-1",
            type: "pipeline.run-batch",
            status: "completed",
            progress: 100,
            message: "Hoàn tất batch.",
            result: {
              summary: { completed: 1, failed: 0, skipped: 0, total: 1 },
            },
            progress_detail: {
              phase: "completed",
              completed: 1,
              total_frames: 1,
            },
          },
        };
      }
      if (path === "/pipeline/render-video") {
        return {
          data: {
            id: "render-1",
            type: "render.video",
            status: "queued",
            progress: 0,
          },
        };
      }
      return { data: {} };
    });

    const { result } = renderHook(() => useHarness([createFrame({ text: "" })]));

    await act(async () => {
      await result.current.queueBatchRun({
        force: true,
        startFrameIndex: 0,
        renderAfterComplete: true,
      });
    });

    await waitFor(() => {
      expect(fetchJsonMock).toHaveBeenCalledWith("/jobs/batch-1", expect.any(Object));
    });

    await waitFor(() => {
      expect(fetchJsonMock).toHaveBeenCalledWith(
        "/pipeline/render-video",
        expect.objectContaining({ method: "POST" }),
      );
    }, { timeout: 2500 });
  }, 4000);

  it("khong chon render event cu khi job moi dang pending", () => {
    const selected = selectRenderVideoEvent([
      {
        id: "old-render",
        type: "render.video",
        status: "completed",
        progress: 100,
      },
    ], "__pending__");

    expect(selected).toBeNull();
  });

  it("chon render event dang chay khi job moi dang pending", () => {
    const selected = selectRenderVideoEvent([
      {
        id: "old-render",
        type: "render.video",
        status: "completed",
        progress: 100,
      },
      {
        id: "new-render",
        type: "render.video",
        status: "running",
        progress: 12,
      },
    ], "__pending__");

    expect(selected?.id).toBe("new-render");
  });

  it("uu tien render poll terminal neu stream bi ket o progress cu", () => {
    const selected = selectRenderVideoEvent([
      {
        id: "render-1",
        type: "render.video",
        status: "running",
        progress: 32,
        message: "TTS xong.",
      },
    ], "render-1", {
      id: "render-1",
      type: "render.video",
      status: "completed",
      progress: 100,
      message: "Render video hoàn tất.",
      result: {
        output_path: "render/out.mp4",
      },
    });

    expect(selected?.status).toBe("completed");
    expect(selected?.progress).toBe(100);
  });
});
