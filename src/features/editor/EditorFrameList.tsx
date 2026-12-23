/**
 * EditorFrameList - Memoized frame list component
 * Extracted from EditorWorkspacePage to keep editor row rendering isolated.
 */

import { memo, useEffect, useRef, type MouseEvent, type SyntheticEvent } from "react";

import type { Frame } from "../../pages/editor/editorTypes";
import { EditorFrameRow } from "./EditorFrameRow";

interface EditorFrameListProps {
  frames: Frame[];
  selectedFrameIndex: number;
  processingFrameIndex: ReadonlySet<number>;
  completedFrameIndex: ReadonlySet<number>;
  hasActiveProcessingJob: boolean;
  currentProcessingFrameIndex?: number | null;
  totalProcessingFrames?: number;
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
}

const EditorFrameListComponent = (props: EditorFrameListProps) => {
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
  } = props;
  const runningFallbackFrameIndex =
    hasActiveProcessingJob && processingFrameIndex.size === 0
      ? frames.find((frame) => frame.pipeline_state?.status === "running")?.index ?? null
      : null;

  const lastScrolledIndexRef = useRef<number | null>(null);

  // Auto-scroll to the currently processing frame
  useEffect(() => {
    const targetIndex =
      processingFrameIndex.size > 0
        ? [...processingFrameIndex][0]
        : runningFallbackFrameIndex;
    if (targetIndex === null || targetIndex === undefined) {
      lastScrolledIndexRef.current = null;
      return;
    }
    if (targetIndex !== lastScrolledIndexRef.current) {
      lastScrolledIndexRef.current = targetIndex;
      const el = document.querySelector(`[data-frame-index="${targetIndex}"]`);
      if (el && typeof el.scrollIntoView === "function") {
        el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    }
  }, [processingFrameIndex, runningFallbackFrameIndex]);

  return (
    <>
      {frames.length === 0 ? (
        <div className="empty-state">Chưa có khung nào. Nhập ảnh hoặc video từ tab Nhập liệu.</div>
      ) : (
        <>
          {frames.map((frame) => (
            <EditorFrameRow
              key={frame.id}
              frame={frame}
              isActive={selectedFrameIndex === frame.index}
              isProcessing={processingFrameIndex.has(frame.index) || frame.index === runningFallbackFrameIndex}
              isCompleted={completedFrameIndex.has(frame.index)}
              isQueued={hasActiveProcessingJob && !completedFrameIndex.has(frame.index) && !(processingFrameIndex.has(frame.index) || frame.index === runningFallbackFrameIndex) && frame.index > (currentProcessingFrameIndex ?? -1)}
              isEditingLocked={hasActiveProcessingJob}
              hasAspectWarning={!!frameImageAspectWarnings[frame.index]}
              isTtsPlaying={ttsPlaying === frame.index}
              isHighlighted={highlightedFrameIndex === frame.index}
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
            />
          ))}
        </>
      )}
    </>
  );
};

// Memoize with custom comparison - only re-render if frames array structure changes
export const EditorFrameList = memo(EditorFrameListComponent, (prev, next) => {
  return (
    prev.hasActiveProcessingJob === next.hasActiveProcessingJob &&
    prev.frames === next.frames &&
    prev.selectedFrameIndex === next.selectedFrameIndex &&
    prev.processingFrameIndex === next.processingFrameIndex &&
    prev.completedFrameIndex === next.completedFrameIndex &&
    prev.frameImageAspectWarnings === next.frameImageAspectWarnings &&
    prev.ttsPlaying === next.ttsPlaying &&
    prev.regeneratingTtsFrameId === next.regeneratingTtsFrameId &&
    prev.highlightedFrameIndex === next.highlightedFrameIndex &&
    prev.backendUrl === next.backendUrl &&
    prev.draftTexts === next.draftTexts &&
    prev.narrationPreviews === next.narrationPreviews &&
    prev.draftTextsVersion === next.draftTextsVersion
  );
});

EditorFrameList.displayName = "EditorFrameList";
