import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FrameZoomableMedia } from "../FrameZoomableMedia";

const frame = {
  index: 0,
  image: "D:\\Story\\frame 001.jpg",
  video_reup: null,
  pipeline_state: {},
};

function renderMedia(loading?: "eager" | "lazy") {
  return render(
    <FrameZoomableMedia
      frame={frame}
      backendBase="http://127.0.0.1:8765"
      assetPath={frame.image}
      loading={loading}
      onImageLoad={() => undefined}
      onSetRenderZoom={() => undefined}
      onClearRenderZoom={() => undefined}
    />,
  );
}

describe("FrameZoomableMedia", () => {
  it("dung asset goc cho editor de tranh resize preview lan dau", () => {
    renderMedia();

    const img = screen.getByRole("img") as HTMLImageElement;
    expect(img.src).toContain("/assets/");
    expect(img.src).not.toContain("/assets/preview/");
    expect(img.getAttribute("loading")).toBe("lazy");
    expect(img.getAttribute("fetchpriority")).toBe("auto");
  });

  it("fallback ve preview resize neu asset goc khong tai duoc", () => {
    renderMedia("eager");

    const img = screen.getByRole("img") as HTMLImageElement;
    fireEvent.error(img);

    expect(img.src).toContain("/assets/preview/");
    expect(img.src).toContain("width=480");
    expect(img.getAttribute("loading")).toBe("eager");
    expect(img.getAttribute("fetchpriority")).toBe("high");
  });
});
