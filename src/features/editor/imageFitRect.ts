/**
 * Vùng hiển thị thật của ảnh trong khung object-fit: contain (letterbox).
 */
export function getImageObjectFitContainRect(img: HTMLImageElement): DOMRectReadOnly | null {
  const r = img.getBoundingClientRect();
  const iw = img.naturalWidth;
  const ih = img.naturalHeight;
  if (!iw || !ih) {
    return null;
  }
  const wr = r.width;
  const hr = r.height;
  const ir = iw / ih;
  const rr = wr / hr;
  let dw: number;
  let dh: number;
  let ox: number;
  let oy: number;
  if (ir > rr) {
    dw = wr;
    dh = wr / ir;
    ox = 0;
    oy = (hr - dh) / 2;
  } else {
    dh = hr;
    dw = hr * ir;
    ox = (wr - dw) / 2;
    oy = 0;
  }
  return {
    x: r.left + ox,
    y: r.top + oy,
    width: dw,
    height: dh,
    top: r.top + oy,
    left: r.left + ox,
    right: r.left + ox + dw,
    bottom: r.top + oy + dh,
    toJSON() {
      return {};
    },
  } as DOMRectReadOnly;
}
