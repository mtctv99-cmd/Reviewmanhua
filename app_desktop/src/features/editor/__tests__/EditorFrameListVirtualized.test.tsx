import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EditorFrameListVirtualized } from "../EditorFrameListVirtualized";
import type { Frame } from "../../../pages/editor/editorTypes";

vi.mock("../FrameZoomableMedia", () => ({
  FrameZoomableMedia: () => <div data-testid="frame-media" />,
}));

function makeFrame(index: number, status = ""): Frame {
  return {
    id: index,
    index,
    image: `frame-${index}.png`,
    video_reup: null,
    text: "",
    text_export: "",
    pipeline_state: {
      status,
    },
  };
}

function renderList(frames: Frame[]) {
  return render(
    <EditorFrameListVirtualized
      frames={frames}
      selectedFrameIndex={0}
      processingFrameIndex={new Set()}
      completedFrameIndex={new Set()}
      hasActiveProcessingJob={false}
      frameImageAspectWarnings={{}}
      ttsPlaying={null}
      highlightedFrameIndex={null}
      onHighlightFrameIndex={() => null}
      onSelectFrame={() => undefined}
      onContextMenu={() => undefined}
      onFrameTextChange={() => undefined}
      onToggleTtsFrame={() => undefined}
      onDeleteFrame={() => undefined}
      onImageLoad={() => undefined}
      onSetRenderZoom={() => undefined}
      onClearRenderZoom={() => undefined}
      draftTexts={new Map()}
      draftTextsVersion={0}
      backendUrl="http://localhost:8765"
      containerHeight={800}
    />,
  );
}

describe("EditorFrameListVirtualized", () => {
  it("không render toàn bộ row cho project lớn", () => {
    const frames = Array.from({ length: 500 }, (_, index) => makeFrame(index));
    const { container } = renderList(frames);

    expect(container.querySelectorAll(".frame-row").length).toBeLessThan(30);
  });

  it("vẫn giữ processing fallback cho frame running đầu tiên", () => {
    const frames = Array.from({ length: 120 }, (_, index) =>
      makeFrame(index, index === 1 || index === 2 ? "running" : ""),
    );
    const { container } = render(
      <EditorFrameListVirtualized
        frames={frames}
        selectedFrameIndex={0}
        processingFrameIndex={new Set()}
        completedFrameIndex={new Set()}
        hasActiveProcessingJob={true}
        frameImageAspectWarnings={{}}
        ttsPlaying={null}
        highlightedFrameIndex={null}
        onHighlightFrameIndex={() => null}
        onSelectFrame={() => undefined}
        onContextMenu={() => undefined}
        onFrameTextChange={() => undefined}
        onToggleTtsFrame={() => undefined}
        onDeleteFrame={() => undefined}
        onImageLoad={() => undefined}
        onSetRenderZoom={() => undefined}
        onClearRenderZoom={() => undefined}
        draftTexts={new Map()}
        draftTextsVersion={0}
        backendUrl="http://localhost:8765"
        containerHeight={800}
      />,
    );

    expect(container.querySelector('[data-frame-index="1"]')?.className).toContain(
      "processing",
    );
    expect(container.querySelector('[data-frame-index="2"]')?.className).not.toContain(
      "processing",
    );
  });
});
