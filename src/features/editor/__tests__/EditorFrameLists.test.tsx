import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EditorFrameList } from "../EditorFrameList";
import { EditorFrameListVirtualized } from "../EditorFrameListVirtualized";
import { shouldVirtualizeFrameList } from "../frameListUtils";
import type { Frame } from "../../../pages/editor/editorTypes";

vi.mock("react-window", async () => {
  const { createElement } = await import("react");

  return {
    List: ({
      rowComponent: Row,
      rowCount,
      rowProps,
      style,
    }: {
      rowComponent: React.ComponentType<any>;
      rowCount: number;
      rowProps: Record<string, unknown>;
      style: React.CSSProperties;
    }) =>
      createElement(
        "div",
        { "data-testid": "virtualized-frame-list", style },
        ...Array.from({ length: rowCount }, (_, index) =>
          createElement(Row, {
            ...rowProps,
            key: index,
            index,
            style: { position: "absolute", top: index * 300, height: 300 },
          }),
        ),
      ),
  };
});

vi.mock("../FrameZoomableMedia", () => ({
  FrameZoomableMedia: ({ frame, loading }: { frame: Frame; loading: string }) => (
    <div data-testid={`frame-media-${frame.index}`} data-loading-mode={loading} />
  ),
}));

function makeFrame(index: number): Frame {
  const sceneChunk = index === 0
    ? { primary_beat: true, purpose: "battle", emotion: "fear", chunk_size: 2 }
    : index === 1
      ? { primary_beat: false, primary_frame_index: 0, purpose: "battle", emotion: "fear", chunk_size: 2 }
      : undefined;

  return {
    id: index + 1,
    index,
    scene_id: `scene-${index}`,
    image: `frame-${index}.jpg`,
    video_reup: null,
    text: index === 1 ? "" : index === 2 ? "" : `Narration ${index}`,
    text_export: "",
    pipeline_state: {
      status: index < 2 ? "completed" : "idle",
      scene_chunk: sceneChunk,
      tts: index === 1 ? { audio_path: "merged.wav" } : undefined,
    },
  };
}

describe("frame list parity at the virtualization threshold", () => {
  it.each([
    { frameCount: 79, virtualized: false },
    { frameCount: 80, virtualized: true },
  ])("renders shared scene and status UI for $frameCount frames", ({ frameCount, virtualized }) => {
    const frames = Array.from({ length: frameCount }, (_, index) => makeFrame(index));
    const onSelectFrame = vi.fn();
    const onContextMenu = vi.fn();
    const onFrameTextChange = vi.fn();
    const onToggleTtsFrame = vi.fn();
    const onRegenerateTts = vi.fn();
    const onDeleteFrame = vi.fn();
    const commonProps = {
      frames,
      selectedFrameIndex: 0,
      processingFrameIndex: new Set<number>(),
      completedFrameIndex: new Set<number>([0, 1]),
      hasActiveProcessingJob: false,
      frameImageAspectWarnings: {},
      ttsPlaying: null,
      highlightedFrameIndex: null,
      onHighlightFrameIndex: vi.fn(),
      onSelectFrame,
      onContextMenu,
      onFrameTextChange,
      onToggleTtsFrame,
      onRegenerateTts,
      regeneratingTtsFrameId: null,
      onDeleteFrame,
      onImageLoad: vi.fn(),
      onSetRenderZoom: vi.fn(),
      onClearRenderZoom: vi.fn(),
      draftTexts: new Map<number, string>(),
      draftTextsVersion: 0,
      backendUrl: "http://localhost:8765",
    };

    expect(shouldVirtualizeFrameList(frameCount)).toBe(virtualized);
    const frameList = (narrationPreviews: ReadonlyMap<string, string>) => (
      virtualized
        ? <EditorFrameListVirtualized {...commonProps} narrationPreviews={narrationPreviews} containerHeight={640} />
        : <EditorFrameList {...commonProps} narrationPreviews={narrationPreviews} />
    );
    const { rerender } = render(frameList(new Map()));

    if (virtualized) {
      expect(screen.getByTestId("virtualized-frame-list")).toBeTruthy();
      expect(screen.getByTestId("frame-media-0").getAttribute("data-loading-mode")).toBe("eager");
    } else {
      expect(screen.queryByTestId("virtualized-frame-list")).toBeNull();
      expect(screen.getByTestId("frame-media-0").getAttribute("data-loading-mode")).toBe("lazy");
    }

    const primaryFrame = document.querySelector<HTMLElement>('[data-frame-index="0"]')!;
    const mergedFrame = document.querySelector<HTMLElement>('[data-frame-index="1"]')!;
    const emptyUnmergedFrame = document.querySelector<HTMLElement>('[data-frame-index="2"]')!;
    expect(primaryFrame.className).toContain("scene-primary");
    expect(primaryFrame.querySelector(".scene-primary-note")?.textContent?.trim().length).toBeGreaterThan(0);
    expect(primaryFrame.querySelector(".scene-primary-note")?.getAttribute("title")).toContain("Beat");
    expect(primaryFrame.querySelector(".frame-status-completed")).toBeTruthy();
    const regenerateTts = within(primaryFrame).getByLabelText("Tạo lại TTS cho khung này");
    expect((regenerateTts as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(regenerateTts);
    expect(onRegenerateTts).toHaveBeenCalledWith("scene-0");
    expect(mergedFrame.querySelector(".frame-tts-play-btn")).toBeTruthy();

    expect(mergedFrame.className).toContain("scene-merged");
    const mergedNote = mergedFrame.querySelector(".frame-status-note.scene-merged-note");
    expect(mergedNote).toBeTruthy();
    expect(mergedNote?.textContent).toContain("khung 1");
    expect(mergedFrame.querySelector(".frame-status-note.warn")).toBeNull();
    expect(emptyUnmergedFrame.querySelector(".frame-status-note.warn")).toBeTruthy();

    fireEvent.click(mergedFrame);
    expect(onSelectFrame).toHaveBeenCalledWith(1);

    fireEvent.change(within(mergedFrame).getByRole("textbox"), { target: { value: "Updated text" } });
    expect(onFrameTextChange).toHaveBeenCalledWith(1, frames[1]!.id, "Updated text");

    fireEvent.click(mergedFrame.querySelector(".frame-tts-play-btn")!);
    expect(onToggleTtsFrame).toHaveBeenCalledWith(1, "merged.wav");

    fireEvent.contextMenu(mergedFrame);
    expect(onContextMenu).toHaveBeenCalledWith(expect.anything(), frames[1]);

    fireEvent.click(mergedFrame.querySelector(".frame-delete-btn")!);
    expect(onDeleteFrame).toHaveBeenCalledWith(1);

    rerender(frameList(new Map([["scene-12", "Lời xem trước của F13"]])));
    const row = (index: number) => document.querySelector<HTMLElement>(`[data-frame-index="${index}"]`)!;
    const preview = within(row(12)).getByRole("textbox") as HTMLTextAreaElement;
    expect(preview.value).toBe("Lời xem trước của F13");
    expect(preview.readOnly).toBe(true);
    expect(within(row(12)).getByText("Xem trước · Chờ xác nhận")).toBeTruthy();
    expect((within(row(13)).getByRole("textbox") as HTMLTextAreaElement).value).toBe(frames[13].text);
    onFrameTextChange.mockClear();
    fireEvent.change(preview, { target: { value: "Do not store temporary text" } });
    expect(onFrameTextChange).not.toHaveBeenCalled();
    rerender(frameList(new Map()));
    expect((within(row(12)).getByRole("textbox") as HTMLTextAreaElement).value).toBe(frames[12].text);
  });
});
