// @vitest-environment jsdom

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { fetchJson } from "../../../api/client";
import { ReviewAgentModal } from "../ReviewAgentModal";

vi.mock("../../../api/client", () => ({
  fetchJson: vi.fn(),
  getBackendUrl: () => "http://localhost:8000",
}));

vi.mock("../../../hooks/useEventStream", () => ({
  useEventStream: () => ({ events: [] }),
}));

vi.mock("../../../components/ui", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../components/ui")>();
  return {
    ...actual,
    showToast: { success: vi.fn(), error: vi.fn() },
  };
});

const mockedFetchJson = vi.mocked(fetchJson);

function mockReviewAgentWorkflow() {
  mockedFetchJson.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path === "/review-agent/scenes") {
      return { ok: true, data: { run_id: null, scenes: [] }, error: null };
    }
    if (path === "/review-agent/run" && init?.method === "POST") {
      return {
        ok: true,
        data: {
          id: "job-review-1",
          type: "review-agent.run",
          status: "running",
          progress: 20,
          message: "Đang đọc frame và lưu evidence...",
          progress_detail: { phase: "scan", message: "Đang đọc frame và lưu evidence..." },
          result: null,
        },
        error: null,
      };
    }
    if (path === "/jobs/job-review-1") {
      return {
        ok: true,
        data: {
          id: "job-review-1",
          type: "review-agent.run",
          status: "completed",
          progress: 100,
          message: "Review Agent đã tạo final script.",
          progress_detail: { phase: "review_agent_completed" },
          result: { run_id: "run-review-1", frame_total: 3, scene_count: 1, segment_count: 1 },
        },
        error: null,
      };
    }
    if (path === "/review-agent/scenes?run_id=run-review-1") {
      return {
        ok: true,
        data: {
          run_id: "run-review-1",
          scenes: [
            {
              id: "scene-1",
              run_id: "run-review-1",
              story_id: "story-1",
              scene_index: 1,
              frame_start: 1,
              frame_end: 3,
              purpose: "hook mở đầu",
              pace: "medium",
              narration_density: "balanced",
              scene: { frames: [1, 2, 3] },
            },
          ],
        },
        error: null,
      };
    }
    if (path === "/review-agent/script?run_id=run-review-1") {
      return {
        ok: true,
        data: {
          run_id: "run-review-1",
          segments: [
            {
              segment_id: "segment-1",
              run_id: "run-review-1",
              story_id: "story-1",
              scene_id: "scene-1",
              segment_index: 1,
              frame_start: 1,
              frame_end: 3,
              frames: [1, 2, 3],
              text_tts: "Không ai ngờ, biến cố đầu tiên đã mở ra ngay trước mắt.",
              target_duration_sec: 7,
              evidence_links: [{ sentence_index: 0, frame: 1, reason: "dựa trên scene outline", risk: "low" }],
              critic_report: { passed: true, score: 0.96, issues: [] },
              status: "draft",
              updated_at: "2026-05-11T00:00:00Z",
            },
          ],
        },
        error: null,
      };
    }
    throw new Error(`Unexpected request: ${path}`);
  });
}

describe("ReviewAgentModal", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  it("runs review agent job and loads script preview from completed run", async () => {
    mockReviewAgentWorkflow();

    render(<ReviewAgentModal open={true} onClose={() => {}} onHighlightFrame={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Chạy Review Agent" }));

    await waitFor(() => {
      expect(screen.getByText("Run: run-review-1")).toBeDefined();
    });
    expect(screen.getByText("Hoàn tất 3 frame · 1 final segment")).toBeDefined();
    expect(screen.getAllByText(/Segment\s+1/).length).toBeGreaterThan(0);
    expect(screen.getByDisplayValue("Không ai ngờ, biến cố đầu tiên đã mở ra ngay trước mắt.")).toBeDefined();
    expect(mockedFetchJson).toHaveBeenCalledWith("/review-agent/run", expect.objectContaining({ method: "POST" }));
    expect(mockedFetchJson).toHaveBeenCalledWith("/jobs/job-review-1");
    expect(mockedFetchJson).toHaveBeenCalledWith("/review-agent/scenes?run_id=run-review-1");
    expect(mockedFetchJson).toHaveBeenCalledWith("/review-agent/script?run_id=run-review-1");
  });
});
