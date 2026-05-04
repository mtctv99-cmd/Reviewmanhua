/**
 * Vietnamese labels for simplified pipeline progress states.
 */
export const CHUNK_STATE_LABELS: Record<string, string> = {
  queued: "Đang chờ...",
  running: "Đang xử lý...",
  progress: "Đang xử lý...",
  completed: "Hoàn tất",
  failed: "Lỗi",
  cancelled: "Đã hủy",
};

export function getChunkStateLabel(
  chunkState: string | undefined,
  chunkIndex?: number,
  totalChunks?: number,
  attempt?: number,
): string {
  if (!chunkState) return "";
  const base = CHUNK_STATE_LABELS[chunkState] ?? chunkState;
  if (
    (chunkState === "running" || chunkState === "progress") &&
    chunkIndex !== undefined &&
    totalChunks !== undefined
  ) {
    const attemptStr = attempt && attempt > 1 ? `, lần ${attempt}` : "";
    return `Đang xử lý ${chunkIndex + 1}/${totalChunks}${attemptStr}...`;
  }
  return base;
}
