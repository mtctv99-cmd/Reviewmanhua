/**
 * EditorFrameList - Memoized frame list component
 * Extracted from EditorWorkspacePage to keep editor row rendering isolated.
 */

import { memo, useEffect, type MouseEvent, type SyntheticEvent } from "react";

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

const FRAME_INDEX_STORAGE_KEY = "mkstudio:last_highlighted_frame";

function getLastHighlightedFrameIndex(): number | null {
  try {
    const raw = sessionStorage.getItem(FRAME_INDEX_STORAGE_KEY);
    return raw !== null ? Number.parseInt(raw, 10) : null;
  } catch {
    return null;
  }
}

function setLastHighlightedFrameIndex(index: number): void {
  try {
    sessionStorage.setItem(FRAME_INDEX_STORAGE_KEY, String(index));
  } catch {
    // ignore
  }
}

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
  onDeleteFrame: (frameIndex: number) => void;
  onImageLoad: (frameIndex: number, event: SyntheticEvent<HTMLImageElement>) => void;
  onSetRenderZoom: (frameIndex: number, centerX: number, centerY: number) => void;
  onClearRenderZoom: (frameIndex: number) => void;
  
  // Draft texts (unsaved edits held in ref to avoid re-renders)
  draftTexts: Map<number, string>;
  draftTextsVersion: number;
  
  // Backend
  backendUrl: string;
}

interface FrameRowProps {
  frame: Frame;
  isActive: boolean;
  isProcessing: boolean;
  isCompleted: boolean;
  isQueued: boolean;
  isEditingLocked: boolean;
  hasAspectWarning: boolean;
  isTtsPlaying: boolean;
  isHighlighted: boolean;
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
  hasAspectWarning,
  isTtsPlaying,
  isHighlighted,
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
  const sceneChunk = frame.pipeline_state?.scene_chunk ?? null;
  const isMergedNonPrimary =
    !!sceneChunk &&
    sceneChunk.primary_beat === false &&
    typeof sceneChunk.primary_frame_index === "number";
  // For merged non-primary frames the empty narration is intentional
  // (Pool_W's beat-mode skip), so we suppress the "chưa được xử lý" hint.
  const emptyTextStatusMessage =
    !displayText.trim() && pipelineStatus !== "failed" && !isFrameRunning && !isMergedNonPrimary
      ? getEmptyTextStatusMessage(frame, pipelineStatus)
      : null;
  const hasTopOverlayStatus =
    isFrameRunning ||
    isCompleted ||
    isQueued ||
    (frame.pipeline_state?.needs_review && frame.pipeline_state?.status !== "failed") ||
    pipelineStatus === "failed" ||
    Boolean(emptyTextStatusMessage) ||
    isMergedNonPrimary;

  return (
    <div
      className={`frame-row ${isActive ? "active" : ""} ${
        isFrameRunning ? "processing" : ""
      } ${frame.pipeline_state?.status === "failed" ? "failed" : ""} ${
        isHighlighted ? "highlighted" : ""
      } ${isMergedNonPrimary ? "scene-merged" : ""} ${
        sceneChunk?.primary_beat ? "scene-primary" : ""
      } ${isQueued ? "queued" : ""}`}
      data-frame-index={frame.index}
      onClick={onSelectFrame}
      onContextMenu={onContextMenu}
    >
      {sceneChunk && (
        <div
          className={`scene-chunk-band ${sceneChunk.primary_beat ? "primary" : "merged"}`}
          title={
            sceneChunk.primary_beat
              ? `Beat chính (${sceneChunk.purpose ?? ""}${sceneChunk.emotion ? " · " + sceneChunk.emotion : ""}) — gồm ${sceneChunk.chunk_size ?? "?"} khung`
              : `Gộp với khung ${typeof sceneChunk.primary_frame_index === "number" ? sceneChunk.primary_frame_index + 1 : "?"} (${sceneChunk.purpose ?? ""}${sceneChunk.emotion ? " · " + sceneChunk.emotion : ""})`
          }
          aria-hidden="true"
        />
      )}
      <div className="frame-media">
        <div className="media-aspect-wrap">
          <FrameZoomableMedia
            frame={frame}
            backendBase={backendUrl}
            assetPath={frame.image ?? frame.video_reup ?? ""}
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
        {/* Task 20.3 — needs_review badge (Requirements: 21.2, 21.3) */}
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
        {isMergedNonPrimary && (
          <div
            className="frame-status-note scene-merged-note"
            role="status"
            title="Khung này được gộp vào beat chính để TTS có nhịp"
          >
            ↳ Gộp với khung {typeof sceneChunk!.primary_frame_index === "number" ? sceneChunk!.primary_frame_index + 1 : "?"}
            {sceneChunk?.purpose ? ` · ${sceneChunk.purpose}` : ""}
          </div>
        )}
        {sceneChunk?.primary_beat && (
          <div
            className="frame-status-note scene-primary-note"
            role="status"
            title={`Beat chính của ${sceneChunk.chunk_size ?? "?"} khung`}
          >
            ★ Beat chính
            {sceneChunk.purpose ? ` · ${sceneChunk.purpose}` : ""}
            {sceneChunk.emotion ? ` · ${sceneChunk.emotion}` : ""}
          </div>
        )}
        {/* Task 20.4 — writer_confidence dot indicator */}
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
    onDeleteFrame,
    onImageLoad,
    onSetRenderZoom,
    onClearRenderZoom,
    draftTexts,
    draftTextsVersion,
    backendUrl,
  } = props;
  const runningFallbackFrameIndex =
    hasActiveProcessingJob && processingFrameIndex.size === 0
      ? frames.find((frame) => frame.pipeline_state?.status === "running")?.index ?? null
      : null;

  // Auto-scroll to the currently processing frame
  useEffect(() => {
    const targetIndex =
      processingFrameIndex.size > 0
        ? [...processingFrameIndex][0]
        : runningFallbackFrameIndex;
    if (targetIndex === null || targetIndex === undefined) return;
    const el = document.querySelector(`[data-frame-index="${targetIndex}"]`);
    if (el) {
      el.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [processingFrameIndex, runningFallbackFrameIndex]);

  return (
    <>
      {frames.length === 0 ? (
        <div className="empty-state">Chưa có khung nào. Nhập ảnh hoặc video từ tab Nhập liệu.</div>
      ) : (
        <>
          {frames.map((frame) => (
              <FrameRow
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
    prev.highlightedFrameIndex === next.highlightedFrameIndex &&
    prev.backendUrl === next.backendUrl &&
    prev.draftTexts === next.draftTexts &&
    prev.draftTextsVersion === next.draftTextsVersion
  );
});

EditorFrameList.displayName = "EditorFrameList";
