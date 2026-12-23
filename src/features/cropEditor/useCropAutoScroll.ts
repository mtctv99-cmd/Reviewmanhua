import { useCallback, useEffect, useRef, useState } from "react";

export const AUTO_SCROLL_SPEED_MIN = 20;
export const AUTO_SCROLL_SPEED_MAX = 600;
export const AUTO_SCROLL_SPEED_STEP = 20;
export const AUTO_SCROLL_SPEED_DEFAULT = 120;

export interface UseCropAutoScrollOptions {
  scrollContainerRef: React.RefObject<HTMLDivElement | null>;
}

/**
 * Hook quản lý tự động cuộn mượt trong vùng preview cắt ảnh.
 * Dùng interval 100ms (bước cuộn = speed * 0.1 px) để khớp tốc độ px/giây hiển thị trên UI.
 */
export function useCropAutoScroll({ scrollContainerRef }: UseCropAutoScrollOptions) {
  const [autoScrollEnabled, setAutoScrollEnabled] = useState(false);
  const [autoScrollSpeed, setAutoScrollSpeed] = useState(AUTO_SCROLL_SPEED_DEFAULT);
  const autoScrollSpeedRef = useRef(autoScrollSpeed);
  useEffect(() => {
    autoScrollSpeedRef.current = autoScrollSpeed;
  }, [autoScrollSpeed]);

  const autoScrollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    if (!autoScrollEnabled) {
      if (autoScrollTimerRef.current) {
        clearInterval(autoScrollTimerRef.current);
        autoScrollTimerRef.current = null;
      }
      return;
    }

    autoScrollTimerRef.current = setInterval(() => {
      const el = scrollContainerRef.current;
      if (!el) return;
      el.scrollTop += Math.round(autoScrollSpeedRef.current * 0.1);
    }, 100);

    return () => {
      if (autoScrollTimerRef.current) {
        clearInterval(autoScrollTimerRef.current);
        autoScrollTimerRef.current = null;
      }
    };
  }, [autoScrollEnabled, scrollContainerRef]);

  const toggleAutoScroll = useCallback(() => setAutoScrollEnabled((prev) => !prev), []);

  return {
    autoScrollEnabled,
    setAutoScrollEnabled,
    autoScrollSpeed,
    setAutoScrollSpeed,
    toggleAutoScroll,
  };
}
