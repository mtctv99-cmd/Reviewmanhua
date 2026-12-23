/**
 * EditorFrameListVirtualized - Virtualized frame list with react-window
 * Renders only visible frames for better performance with large projects
 */

import { memo, type CSSProperties, type MouseEvent, type SyntheticEvent, useEffect, useRef } from "react";
import { List, type ListImperativeAPI } from "react-window";

import type { Frame } from "../../pages/editor/editorTypes";
import { EditorFrameRow } from "./EditorFrameRow";

interface EditorFrameListVirtualizedProps {
  frames: Frame[];
  selectedFrameIndex: number;
  processingFrameIndex: ReadonlySet<number>;
  completedFrameIndex: ReadonlySet<number>;
  hasActiveProcessingJob: boolean;
  currentProcessingFrameIndex?: number | null;
  frameImageAspectWarnings: Record<number, boolean>;
  ttsPlaying: "combined" | number | null;
  highlightedFrameIndex: number | null;
  onHighlightFrameIndex: (index: number | null) => void;

  // Callbacks
  onSelectFrame: (index: number) => void;
  onContextMenu: (event: MouseEvent<HTMLDivElement>, frame: Frame) => void;
  onFrameTextChange: (frameIndex: number, frameId: number, text: string) => void;
  onToggleTtsFrame: (frameIndex: number, path: string) => void;
  onRegenerateTts: (sceneId: string) => void;
  regeneratingTtsFrameId: string | null;
  onDeleteFrame: (frameIndex: number) => void;
  onImageLoad: (frameIndex: number, event: SyntheticEvent<HTMLImageElement>) => void;
  onSetRenderZoom: (frameIndex: number, centerX: number, centerY: number) => void;
  onClearRenderZoom: (frameIndex: number) => void;

  // Draft texts (unsaved edits held in ref to avoid re-renders)
  draftTexts: Map<number, string>;
  draftTextsVersion: number;
  narrationPreviews: ReadonlyMap<string, string>;

  // Backend
  backendUrl: string;

  // Container height for virtualization
  containerHeight: number;
}


const EditorFrameListVirtualizedComponent = (props: EditorFrameListVirtualizedProps) => {
  const {
    frames,
    hasActiveProcessingJob,
    selectedFrameIndex,
    processingFrameIndex,
    completedFrameIndex,
    currentProcessingFrameIndex,
    frameImageAspectWarnings,
    ttsPlaying,
    highlightedFrameIndex,
    onHighlightFrameIndex,
    onSelectFrame,
    onContextMenu,
    onFrameTextChange,
    onToggleTtsFrame,
    onRegenerateTts,
    regeneratingTtsFrameId,
    onDeleteFrame,
    onImageLoad,
    onSetRenderZoom,
    onClearRenderZoom,
    draftTexts,
    draftTextsVersion,
    narrationPreviews,
    backendUrl,
    containerHeight,
  } = props;

  const listRef = useRef<ListImperativeAPI | null>(null);
  const runningFallbackFrameIndex =
    hasActiveProcessingJob && processingFrameIndex.size === 0
      ? frames.find((frame) => frame.pipeline_state?.status === "running")?.index ?? null
      : null;

  useEffect(() => {
    if (listRef.current && selectedFrameIndex >= 0 && selectedFrameIndex < frames.length) {
      listRef.current.scrollToRow({ index: selectedFrameIndex, align: "smart" });
    }
  }, [selectedFrameIndex, frames.length]);

  const explicitIndex =
    processingFrameIndex.size > 0
      ? Math.max(...processingFrameIndex)
      : null;
  const targetIndex =
    explicitIndex !== null ? explicitIndex : runningFallbackFrameIndex;

  // Auto-scroll to follow the frame currently being processed by the
  // pipeline. Without this, when a batch runs the user has to scroll
  // manually to keep up with which frame just produced narration. We
  // scroll to whichever frame is "running" right now: prefer the explicit
  // processing set, fall back to the running pipeline_state. Only nudge
  // the viewport when the row is offscreen (``align: "smart"``) so user
  // scrolls during the run aren't fought by this effect.
  useEffect(() => {
    if (!listRef.current || !hasActiveProcessingJob || frames.length === 0) {
      return;
    }
    if (targetIndex === null || targetIndex < 0 || targetIndex >= frames.length) {
      return;
    }
    listRef.current.scrollToRow({ index: targetIndex, align: "smart" });
  }, [hasActiveProcessingJob, targetIndex, frames.length]);

  const FRAME_ROW_HEIGHT = 300;

  const Row = ({ index, style }: { index: number; style: CSSProperties }) => {
    const frame = frames[index];

    return (
      <div style={{ ...style, boxSizing: "border-box", paddingBottom: 10 }}>
        <EditorFrameRow
          key={frame.id}
          frame={frame}
          isActive={selectedFrameIndex === frame.index}
          isProcessing={processingFrameIndex.has(frame.index) || frame.index === runningFallbackFrameIndex}
          isCompleted={completedFrameIndex.has(frame.index)}
          isQueued={hasActiveProcessingJob && !completedFrameIndex.has(frame.index) && !(processingFrameIndex.has(frame.index) || frame.index === runningFallbackFrameIndex) && frame.index > (currentProcessingFrameIndex ?? -1)}
          isEditingLocked={hasActiveProcessingJob}
          isHighlighted={highlightedFrameIndex === frame.index}
          hasAspectWarning={!!frameImageAspectWarnings[frame.index]}
          isTtsPlaying={ttsPlaying === frame.index}
          draftText={draftTexts.get(frame.index)}
          narrationPreview={frame.scene_id ? narrationPreviews.get(frame.scene_id) : undefined}
          onSelectFrame={() => onSelectFrame(frame.index)}
          onContextMenu={(event) => onContextMenu(event, frame)}
          onFrameTextChange={onFrameTextChange}
          onToggleTtsFrame={() => onToggleTtsFrame(frame.index, frame.pipeline_state!.tts!.audio_path!)}
          onRegenerateTts={() => frame.scene_id && onRegenerateTts(frame.scene_id)}
          isRegeneratingTts={regeneratingTtsFrameId === frame.scene_id}
          sceneIdAvailable={Boolean(frame.scene_id)}
          onDeleteFrame={() => onDeleteFrame(frame.index)}
          onImageLoad={onImageLoad}
          onSetRenderZoom={onSetRenderZoom}
          onClearRenderZoom={onClearRenderZoom}
          backendUrl={backendUrl}
          loading="eager"
        />
      </div>
    );
  };

  if (frames.length === 0) {
    return (
      <div className="empty-state">Chưa có khung nào. Nhập ảnh hoặc video từ tab Nhập liệu.</div>
    );
  }

  return (
    <List
      listRef={listRef}
      defaultHeight={containerHeight}
      rowCount={frames.length}
      rowHeight={FRAME_ROW_HEIGHT}
      rowComponent={Row as any}
      rowProps={{} as any}
      style={{ height: containerHeight, width: "100%" }}
      overscanCount={2}
    />
  );
};

// Memoize with custom comparison
export const EditorFrameListVirtualized = memo(EditorFrameListVirtualizedComponent, (prev, next) => {
  return (
    prev.frames === next.frames &&
    prev.selectedFrameIndex === next.selectedFrameIndex &&
    prev.processingFrameIndex === next.processingFrameIndex &&
    prev.completedFrameIndex === next.completedFrameIndex &&
    prev.hasActiveProcessingJob === next.hasActiveProcessingJob &&
    prev.frameImageAspectWarnings === next.frameImageAspectWarnings &&
    prev.ttsPlaying === next.ttsPlaying &&
    prev.highlightedFrameIndex === next.highlightedFrameIndex &&
    prev.backendUrl === next.backendUrl &&
    prev.draftTexts === next.draftTexts &&
    prev.narrationPreviews === next.narrationPreviews &&
    prev.draftTextsVersion === next.draftTextsVersion &&
    prev.containerHeight === next.containerHeight
  );
});

EditorFrameListVirtualized.displayName = "EditorFrameListVirtualized";
