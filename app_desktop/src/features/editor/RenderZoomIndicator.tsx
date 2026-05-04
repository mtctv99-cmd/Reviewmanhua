import { useCallback, useLayoutEffect, useState, type RefObject } from "react";

import { getImageObjectFitContainRect } from "./imageFitRect";

type Props = {
  /** null = không hiển thị chấm */
  center: { center_x: number; center_y: number } | null | undefined;
  containerRef: RefObject<HTMLDivElement | null>;
  imgRef: RefObject<HTMLImageElement | null>;
};

/**
 * Chấm đỏ theo tọa độ zoom (0–1) trên vùng ảnh object-fit: contain.
 */
export function RenderZoomIndicator({ center, containerRef, imgRef }: Props) {
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);

  const cx = center?.center_x;
  const cy = center?.center_y;

  const update = useCallback(() => {
    const img = imgRef.current;
    const c = containerRef.current;
    if (!img || !c || cx === undefined || cy === undefined) {
      setPos(null);
      return;
    }
    const rect = getImageObjectFitContainRect(img);
    if (!rect || rect.width <= 0 || rect.height <= 0) {
      setPos(null);
      return;
    }
    const cr = c.getBoundingClientRect();
    const left = rect.left - cr.left + cx * rect.width;
    const top = rect.top - cr.top + cy * rect.height;
    setPos({ left, top });
  }, [cx, cy, containerRef, imgRef]);

  useLayoutEffect(() => {
    update();
  }, [update]);

  useLayoutEffect(() => {
    const img = imgRef.current;
    if (!img) {
      return;
    }
    const onLoad = () => update();
    img.addEventListener("load", onLoad);
    if (img.complete && img.naturalWidth > 0 && img.naturalHeight > 0) {
      update();
    }
    return () => img.removeEventListener("load", onLoad);
  }, [imgRef, update]);

  useLayoutEffect(() => {
    const c = containerRef.current;
    if (!c) {
      return;
    }
    const ro = new ResizeObserver(() => update());
    ro.observe(c);
    return () => ro.disconnect();
  }, [containerRef, update]);

  if (cx === undefined || cy === undefined || pos === null) {
    return null;
  }

  return (
    <span
      className="render-zoom-dot"
      style={{ left: pos.left, top: pos.top }}
      aria-hidden
    />
  );
}
