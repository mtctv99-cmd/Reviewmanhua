import { useCallback, useRef } from "react";

/**
 * Snapshot state cho undo/redo trong crop tool.
 * Chỉ track các field mà user thao tác trực tiếp (cuts, excluded, blur).
 */
export type CropHistorySnapshot = {
  cuts: number[];
  excludedSections: number[];
  blurAreas: { x: number; y: number; radius: number }[];
};

const MAX_HISTORY = 30;

/**
 * Client-side undo/redo hook cho CropModal.
 * Không dùng useReducer vì state gốc đã nằm ở useState riêng lẻ —
 * hook này chỉ quản lý stack và expose push/undo/redo.
 */
export function useUndoHistory() {
  const pastRef = useRef<CropHistorySnapshot[]>([]);
  const futureRef = useRef<CropHistorySnapshot[]>([]);
  const currentRef = useRef<CropHistorySnapshot | null>(null);

  /** Gọi mỗi khi user thay đổi state (trước khi apply). Lưu snapshot hiện tại vào past. */
  const pushSnapshot = useCallback((snapshot: CropHistorySnapshot) => {
    if (currentRef.current !== null) {
      pastRef.current = [...pastRef.current.slice(-(MAX_HISTORY - 1)), currentRef.current];
    }
    currentRef.current = snapshot;
    // Xóa future khi có thay đổi mới
    futureRef.current = [];
  }, []);

  /** Khởi tạo snapshot ban đầu (khi load session / hydrate draft). Không push vào past. */
  const initSnapshot = useCallback((snapshot: CropHistorySnapshot) => {
    currentRef.current = snapshot;
    pastRef.current = [];
    futureRef.current = [];
  }, []);

  /** Undo: trả về snapshot trước đó, hoặc null nếu hết history. */
  const undo = useCallback((): CropHistorySnapshot | null => {
    if (pastRef.current.length === 0) {
      return null;
    }
    const previous = pastRef.current[pastRef.current.length - 1];
    pastRef.current = pastRef.current.slice(0, -1);
    if (currentRef.current !== null) {
      futureRef.current = [currentRef.current, ...futureRef.current];
    }
    currentRef.current = previous;
    return previous;
  }, []);

  /** Redo: trả về snapshot tiếp theo, hoặc null nếu hết future. */
  const redo = useCallback((): CropHistorySnapshot | null => {
    if (futureRef.current.length === 0) {
      return null;
    }
    const next = futureRef.current[0];
    futureRef.current = futureRef.current.slice(1);
    if (currentRef.current !== null) {
      pastRef.current = [...pastRef.current, currentRef.current];
    }
    currentRef.current = next;
    return next;
  }, []);

  const canUndo = useCallback(() => pastRef.current.length > 0, []);
  const canRedo = useCallback(() => futureRef.current.length > 0, []);

  return { pushSnapshot, initSnapshot, undo, redo, canUndo, canRedo };
}
