import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useFrameAutosave } from "../useFrameAutosave";
import { fetchJson } from "../../../api/client";

vi.mock("../../../api/client", () => ({ fetchJson: vi.fn() }));

function makeHook() {
  return renderHook(() =>
    useFrameAutosave({
      setFrames: vi.fn(),
      setProject: vi.fn(),
      setStatusText: vi.fn(),
    }),
  );
}

describe("useFrameAutosave — flush trước Save/Close", () => {
  beforeEach(() => {
    vi.mocked(fetchJson).mockReset();
    vi.mocked(fetchJson).mockImplementation(async (path: string, init?: RequestInit) => {
      const body = init?.body ? (JSON.parse(String(init.body)) as { text?: string }) : {};
      const index = Number(String(path).split("/").pop());
      return {
        ok: true,
        data: {
          id: index + 1,
          index,
          image: null,
          video_reup: null,
          text: body.text ?? "",
          text_export: "",
          pipeline_state: {},
        },
      } as never;
    });
  });

  it("cancel debounce 300ms và PATCH ngay khi ensureAutosavesSettled được gọi", async () => {
    const { result } = makeHook();

    act(() => {
      result.current.handleFrameTextChange(0, 1, "hello");
    });
    expect(fetchJson).not.toHaveBeenCalled();

    await act(async () => {
      await result.current.ensureAutosavesSettled("lỗi autosave");
    });

    expect(fetchJson).toHaveBeenCalledTimes(1);
    expect(fetchJson).toHaveBeenCalledWith(
      "/projects/current/frames/0",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ text: "hello" }) }),
    );
  });

  it("không drop autosave khi nhiều frame cùng chờ (11 frame > giới hạn cũ 10)", async () => {
    const { result } = makeHook();

    act(() => {
      for (let i = 0; i < 11; i += 1) {
        result.current.handleFrameTextChange(i, i + 1, `text-${i}`);
      }
    });

    await act(async () => {
      await result.current.ensureAutosavesSettled("lỗi autosave");
    });

    expect(fetchJson).toHaveBeenCalledTimes(11);
  });

  it("retry draft autosave đã thất bại khi ensureAutosavesSettled (không kẹt Save)", async () => {
    vi.mocked(fetchJson).mockRejectedValueOnce(new Error("network down"));
    const { result } = makeHook();

    act(() => {
      result.current.handleFrameTextChange(0, 1, "retry me");
    });
    // Để debounce 300ms chạy và lần PATCH đầu thất bại.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 400));
    });
    expect(fetchJson).toHaveBeenCalledTimes(1);

    await act(async () => {
      await result.current.ensureAutosavesSettled("lỗi autosave");
    });
    expect(fetchJson).toHaveBeenCalledTimes(2);
    expect(result.current.draftTextsRef.current.size).toBe(0);
  });

  it("keeps failed text draft intact when a job cannot flush", async () => {
    vi.mocked(fetchJson).mockRejectedValue(new Error("offline"));
    const { result } = makeHook();
    act(() => result.current.handleFrameTextChange(0, 1, "keep this narration"));

    await act(async () => {
      await expect(result.current.ensureAutosavesSettled("cannot run")).rejects.toThrow("cannot run");
    });

    expect(result.current.draftTextsRef.current.get(0)).toBe("keep this narration");
  });

  it("discardPendingAutosaves hủy timer + draft nên không PATCH hồi sinh text", async () => {
    const { result } = makeHook();

    act(() => {
      result.current.handleFrameTextChange(0, 1, "sẽ bị bỏ");
      result.current.discardPendingAutosaves();
    });

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 400));
    });

    expect(fetchJson).not.toHaveBeenCalled();
    expect(result.current.draftTextsRef.current.size).toBe(0);
  });
});
