import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EditorFrameList } from "../EditorFrameList";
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

describe("EditorFrameList", () => {
  it("chỉ animate frame đang được tracking khi batch đang chạy", () => {
    const frames = [makeFrame(0, "running"), makeFrame(1, "running"), makeFrame(2, "completed")];
    const { container } = render(
      <EditorFrameList
        frames={frames}
        selectedFrameIndex={1}
        processingFrameIndex={new Set([1])}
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
      />,
    );

    expect(container.querySelector('[data-frame-index="0"]')?.className).not.toContain("processing");
    expect(container.querySelector('[data-frame-index="1"]')?.className).toContain("processing");
    expect(container.querySelectorAll(".frame-row.processing")).toHaveLength(1);
  });

  it("fallback về frame running đầu tiên khi chưa track được progress index", () => {
    const frames = [makeFrame(0, ""), makeFrame(1, "running"), makeFrame(2, "running")];
    const { container } = render(
      <EditorFrameList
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
      />,
    );

    expect(container.querySelector('[data-frame-index="1"]')?.className).toContain("processing");
    expect(container.querySelector('[data-frame-index="2"]')?.className).not.toContain("processing");
    expect(container.querySelectorAll(".frame-row.processing")).toHaveLength(1);
  });

  it("highlight frame sau khi hoàn tất batch", () => {
    const frames = [makeFrame(0, "completed"), makeFrame(1, "completed"), makeFrame(2, "completed")];
    const { container } = render(
      <EditorFrameList
        frames={frames}
        selectedFrameIndex={0}
        processingFrameIndex={new Set()}
        completedFrameIndex={new Set()}
        hasActiveProcessingJob={false}
        frameImageAspectWarnings={{}}
        ttsPlaying={null}
        highlightedFrameIndex={1}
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
      />,
    );

    expect(container.querySelector('[data-frame-index="1"]')?.className).toContain("highlighted");
  });

  it("khóa sửa text cho mọi frame khi pipeline đang chạy", () => {
    const frames = [makeFrame(0, ""), makeFrame(1, "completed")];
    const { container } = render(
      <EditorFrameList
        frames={frames}
        selectedFrameIndex={0}
        processingFrameIndex={new Set([0])}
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
      />,
    );

    const textareas = Array.from(container.querySelectorAll("textarea"));
    expect(textareas).toHaveLength(2);
    expect(textareas.every((textarea) => textarea.readOnly)).toBe(true);
  });
});
