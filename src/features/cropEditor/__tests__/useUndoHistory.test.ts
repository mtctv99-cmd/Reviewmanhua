import { renderHook, act } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useUndoHistory, type CropHistorySnapshot } from "../useUndoHistory";

const makeSnap = (cuts: number[], excludedSections: number[] = []): CropHistorySnapshot => ({
  cuts,
  excludedSections,
  blurAreas: [],
});

describe("useUndoHistory", () => {
  it("khởi tạo và undo/redo đúng thứ tự", () => {
    const { result } = renderHook(() => useUndoHistory());

    act(() => {
      result.current.initSnapshot(makeSnap([100]));
    });
    expect(result.current.canUndo()).toBe(false);
    expect(result.current.canRedo()).toBe(false);

    act(() => {
      result.current.pushSnapshot(makeSnap([100, 200]));
      result.current.pushSnapshot(makeSnap([100, 200, 300], [1]));
    });
    expect(result.current.canUndo()).toBe(true);

    let restored: CropHistorySnapshot | null = null;
    act(() => {
      restored = result.current.undo();
    });
    expect(restored).toEqual(makeSnap([100, 200]));
    expect(result.current.canRedo()).toBe(true);

    act(() => {
      restored = result.current.redo();
    });
    expect(restored).toEqual(makeSnap([100, 200, 300], [1]));
    expect(result.current.canRedo()).toBe(false);
  });

  it("xóa future khi pushSnapshot mới sau khi undo", () => {
    const { result } = renderHook(() => useUndoHistory());

    act(() => {
      result.current.initSnapshot(makeSnap([10]));
      result.current.pushSnapshot(makeSnap([10, 20]));
      result.current.pushSnapshot(makeSnap([10, 20, 30]));
      result.current.undo();
    });
    expect(result.current.canRedo()).toBe(true);

    act(() => {
      result.current.pushSnapshot(makeSnap([10, 25]));
    });
    expect(result.current.canRedo()).toBe(false);
    expect(result.current.redo()).toBeNull();
  });

  it("giới hạn tối đa 30 bước trong past", () => {
    const { result } = renderHook(() => useUndoHistory());

    act(() => {
      result.current.initSnapshot(makeSnap([0]));
      for (let i = 1; i <= 35; i++) {
        result.current.pushSnapshot(makeSnap([i]));
      }
    });

    let count = 0;
    let last: CropHistorySnapshot | null = null;
    act(() => {
      while (true) {
        const snap = result.current.undo();
        if (!snap) break;
        last = snap;
        count += 1;
      }
    });
    expect(count).toBe(30);
    expect(last).toEqual(makeSnap([5]));
  });
});
