export const VIRTUALIZED_FRAME_THRESHOLD = 80;

export function shouldVirtualizeFrameList(frameCount: number): boolean {
  return frameCount >= VIRTUALIZED_FRAME_THRESHOLD;
}
