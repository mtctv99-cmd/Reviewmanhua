/**
 * EditorFrameListVirtualized - Virtualized frame list with react-window
 * Renders only visible frames for better performance with large projects
 */

import { memo, type CSSProperties, type MouseEvent, type SyntheticEvent, useEffect, useRef } from "react";
import { List, type ListImperativeAPI } from "react-window";

import { FrameZoomableMedia } from "./FrameZoomableMedia";
import { FrameStatusIndicator } from "./FrameStatusIndicator";
import type { Frame } from "../../pages/editor/editorTypes";

const STAGE_LABELS: Record<string, string> = {
  character_registry: "Dựng nhân vật",
  frame_gatekeeper: "Kiểm tra frame",
  text_classifier: "Phân loại text",
  evidence_extractor_v2: "Rút evidence",
  continuity_resolver: "Nối mạch truyện",
  narration_writer_v2: "Viết lời bình",
  tts_guard: "Kiểm TTS",
  completed: "Hoàn tất",
  failed: "Lỗi",
};

function formatPipelineStage(stage?: string | null): string {
  const key = (stage ?? "").trim();
  if (!key) {
    return "Đang xử lý";
  }
  return STAGE_LABELS[key] ?? key.replace(/_/g, " ");
}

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
  onDeleteFrame: (frameIndex: number) => void;
  onImageLoad: (frameIndex: number, event: SyntheticEvent<HTMLImageElement>) => void;
  onSetRenderZoom: (frameIndex: number, centerX: number, centerY: number) => void;
  onClearRenderZoom: (frameIndex: number) => void;

  // Draft texts (unsaved edits held in ref to avoid re-renders)
  draftTexts: Map<number, string>;
  draftTextsVersion: number;

  // Backend
  backendUrl: string;

  // Container height for virtualization
  containerHeight: number;
}

interface FrameRowProps {
  frame: Frame;
  isActive: boolean;
  isProcessing: boolean;
  isCompleted: boolean;
  isQueued: boolean;
  isEditingLocked: boolean;
  isHighlighted: boolean;
  hasAspectWarning: boolean;
  isTtsPlaying: boolean;
  draftText: string | undefined;
  onSelectFrame: () => void;
  onContextMenu: (event: MouseEvent<HTMLDivElement>) => void;
  onFrameTextChange: (frameIndex: number, frameId: number, text: string) => void;
  onToggleTtsFrame: () => void;
  onDeleteFrame: () => void;
  onImageLoad: (frameIndex: number, event: SyntheticEvent<HTMLImageElement>) => void;
  onSetRenderZoom: (frameIndex: number, centerX: number, centerY: number) => void;
  onClearRenderZoom: (frameIndex: number) => void;
  backendUrl: string;
}

function getEmptyTextStatusMessage(frame: Frame, status: string): string | null {
  if (status === "completed") {
    return "Agent đã chạy xong nhưng model không trả về văn bản.";
  }
  if (status === "cancelled") {
    return "Tác vụ đã bị dừng trước khi frame này kịp ra text.";
  }
  if (status === "skipped_no_image") {
    return "Frame này chưa có ảnh OCR để sinh text.";
  }
  if (status.startsWith("skipped_")) {
    return "Frame này đã bị bỏ qua trong lượt chạy gần nhất.";
  }
  if (frame.video_reup && !frame.image) {
    return "Frame này chỉ có video, chưa có ảnh OCR để sinh text.";
  }
  if (frame.image) {
    return "Frame này chưa được xử lý tới.";
  }
  return "Frame này chưa có đầu vào để chạy AI.";
}

const FrameRow = memo(function FrameRow({
  frame,
  isActive,
  isProcessing,
  isCompleted,
  isQueued,
  isEditingLocked,
  isHighlighted,
  hasAspectWarning,
  isTtsPlaying,
  draftText,
  onSelectFrame,
  onContextMenu,
  onFrameTextChange,
  onToggleTtsFrame,
  onDeleteFrame,
  onImageLoad,
  onSetRenderZoom,
  onClearRenderZoom,
  backendUrl,
}: FrameRowProps) {
  const displayText = draftText !== undefined ? draftText : frame.text;
  const pipelineStatus = frame.pipeline_state?.status ?? "";
  const isFrameRunning = isProcessing;
  const emptyTextStatusMessage =
    !displayText.trim() && pipelineStatus !== "failed" && !isFrameRunning
      ? getEmptyTextStatusMessage(frame, pipelineStatus)
      : null;
  const hasTopOverlayStatus =
    isFrameRunning ||
    isCompleted ||
    (frame.pipeline_state?.needs_review && frame.pipeline_state?.status !== "failed") ||
    pipelineStatus === "failed" ||
    Boolean(emptyTextStatusMessage) ||
    isQueued;

  return (
    <div
      className={`frame-row ${isActive ? "active" : ""} ${isFrameRunning ? "processing" : ""
        } ${frame.pipeline_state?.status === "failed" ? "failed" : ""} ${isHighlighted ? "highlighted" : ""
        } ${isQueued ? "queued" : ""}`}
      data-frame-index={frame.index}
      onClick={onSelectFrame}
      onContextMenu={onContextMenu}
    >
      <div className="frame-media">
        <div className="media-aspect-wrap">
          <FrameZoomableMedia
            frame={frame}
            backendBase={backendUrl}
            assetPath={frame.image ?? frame.video_reup ?? ""}
            loading="eager"
            onImageLoad={onImageLoad}
            onSetRenderZoom={onSetRenderZoom}
            onClearRenderZoom={onClearRenderZoom}
          />
        </div>
        {hasAspectWarning && (
          <p className="frame-image-aspect-warn" role="status">
            Ảnh rất rộng theo chiều ngang — bản xem trước có thể như một dải mỏng (đúng tỷ lệ file).
          </p>
        )}
      </div>

      <div className="frame-text frame-text-editor-wrap">
        <FrameStatusIndicator
          status={
            isFrameRunning
              ? 'processing'
              : isCompleted || frame.pipeline_state?.status === 'completed'
              ? 'completed'
              : frame.pipeline_state?.status === 'failed'
              ? 'failed'
              : 'idle'
          }
          show={isFrameRunning || isCompleted || frame.pipeline_state?.status === 'completed' || frame.pipeline_state?.status === 'failed'}
        />
        {frame.pipeline_state?.needs_review && frame.pipeline_state?.status !== "failed" && (
          <div className="frame-status-note warn frame-needs-review-badge" role="status" title="Cần xem lại">
            ⚠ Cần review
          </div>
        )}
        {frame.pipeline_state?.status === "failed" && (
          <div className="frame-status-note error">
            Lỗi AI: {frame.pipeline_state.error || "Model không trả về nội dung."}
          </div>
        )}
        {emptyTextStatusMessage && (
          <div className="frame-status-note warn">
            {emptyTextStatusMessage}
          </div>
        )}
        {frame.pipeline_state?.writer_confidence && (
          <span
            className="frame-confidence-dot"
            title={`Confidence: ${frame.pipeline_state.writer_confidence}`}
            style={{
              display: "inline-block",
              width: 8,
              height: 8,
              borderRadius: "50%",
              backgroundColor:
                frame.pipeline_state.writer_confidence === "high"
                  ? "#22c55e"
                  : frame.pipeline_state.writer_confidence === "medium"
                    ? "#eab308"
                    : "#ef4444",
              flexShrink: 0,
            }}
          />
        )}
        {frame.pipeline_state?.tts?.audio_path ? (
          <button
            type="button"
            className="mini-action-btn frame-tts-play-btn"
            title={isTtsPlaying ? "Tạm dừng TTS" : "Phát TTS dòng này"}
            aria-label={isTtsPlaying ? "Tạm dừng" : "Phát"}
            onClick={(e) => {
              e.stopPropagation();
              onToggleTtsFrame();
            }}
          >
            {isTtsPlaying ? (
              <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden>
                <rect x="6" y="5" width="4" height="14" rx="1" />
                <rect x="14" y="5" width="4" height="14" rx="1" />
              </svg>
            ) : (
              <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden>
                <polygon points="8 5 8 19 19 12 8 5" />
              </svg>
            )}
          </button>
        ) : null}
        <button
          type="button"
          className="mini-action-btn del frame-delete-btn"
          title="Xóa dòng"
          onClick={(e) => {
            e.stopPropagation();
            onDeleteFrame();
          }}
        >
          ×
        </button>
        <textarea
          className={`frame-editor-textarea ${hasTopOverlayStatus ? "has-overlay-status" : ""} ${isQueued ? "textarea-queued" : ""}`}
          placeholder={isQueued ? "Đang chờ xử lý…" : "Nhập văn bản hoặc chờ AI…"}
          value={displayText}
          readOnly={isFrameRunning || isEditingLocked || isQueued}
          onChange={(event) => {
            onFrameTextChange(frame.index, frame.id, event.target.value);
          }}
        />
        {isQueued && <div className="frame-queued-overlay"><span>⏳ Chờ…</span></div>}
      </div>
    </div>
  );
});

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
    onDeleteFrame,
    onImageLoad,
    onSetRenderZoom,
    onClearRenderZoom,
    draftTexts,
    draftTextsVersion,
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
    const explicitIndex =
      processingFrameIndex.size > 0
        ? Math.max(...processingFrameIndex)
        : null;
    const targetIndex =
      explicitIndex !== null ? explicitIndex : runningFallbackFrameIndex;
    if (targetIndex === null || targetIndex < 0 || targetIndex >= frames.length) {
      return;
    }
    listRef.current.scrollToRow({ index: targetIndex, align: "smart" });
  }, [hasActiveProcessingJob, processingFrameIndex, runningFallbackFrameIndex, frames.length]);

  const FRAME_ROW_HEIGHT = 300;

  const Row = ({ index, style }: { index: number; style: CSSProperties }) => {
    const frame = frames[index];

    return (
      <div style={{ ...style, boxSizing: "border-box", paddingBottom: 10 }}>
        <FrameRow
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
          onSelectFrame={() => onSelectFrame(frame.index)}
          onContextMenu={(event) => onContextMenu(event, frame)}
          onFrameTextChange={onFrameTextChange}
          onToggleTtsFrame={() => onToggleTtsFrame(frame.index, frame.pipeline_state!.tts!.audio_path!)}
          onDeleteFrame={() => onDeleteFrame(frame.index)}
          onImageLoad={onImageLoad}
          onSetRenderZoom={onSetRenderZoom}
          onClearRenderZoom={onClearRenderZoom}
          backendUrl={backendUrl}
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
    prev.draftTextsVersion === next.draftTextsVersion &&
    prev.containerHeight === next.containerHeight
  );
});

EditorFrameListVirtualized.displayName = "EditorFrameListVirtualized";
