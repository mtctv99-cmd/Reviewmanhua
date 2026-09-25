import { useEffect, useRef, useState } from "react";

export const AUTO_SCROLL_SPEED_MIN = 1;
export const AUTO_SCROLL_SPEED_MAX = 50;
export const AUTO_SCROLL_SPEED_DEFAULT = 15;

export interface UseCropAutoScrollOptions {
  scrollContainerRef: React.RefObject<HTMLDivElement | null>;
}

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
    }, 16);

    return () => {
      if (autoScrollTimerRef.current) {
        clearInterval(autoScrollTimerRef.current);
        autoScrollTimerRef.current = null;
      }
    };
  }, [autoScrollEnabled, scrollContainerRef]);

  const toggleAutoScroll = () => setAutoScrollEnabled((prev) => !prev);

  return {
    autoScrollEnabled,
    setAutoScrollEnabled,
    autoScrollSpeed,
    setAutoScrollSpeed,
    toggleAutoScroll,
  };
}
