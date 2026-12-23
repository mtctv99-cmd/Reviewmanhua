import { memo, type MouseEvent, type SyntheticEvent } from "react";
import { ArrowClockwise, Pause, Play, Trash, Warning } from "@phosphor-icons/react";

import { FrameZoomableMedia } from "./FrameZoomableMedia";
import { FrameStatusIndicator } from "./FrameStatusIndicator";
import type { Frame } from "../../pages/editor/editorTypes";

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
  narrationPreview?: string;
  onSelectFrame: () => void;
  onContextMenu: (event: MouseEvent<HTMLDivElement>) => void;
  onFrameTextChange: (frameIndex: number, frameId: number, text: string) => void;
  onToggleTtsFrame: () => void;
  onRegenerateTts: () => void;
  isRegeneratingTts: boolean;
  sceneIdAvailable: boolean;
  onDeleteFrame: () => void;
  onImageLoad: (frameIndex: number, event: SyntheticEvent<HTMLImageElement>) => void;
  onSetRenderZoom: (frameIndex: number, centerX: number, centerY: number) => void;
  onClearRenderZoom: (frameIndex: number) => void;
  backendUrl: string;
  loading?: "eager" | "lazy";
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

export const EditorFrameRow = memo(function EditorFrameRow({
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
  narrationPreview,
  onSelectFrame,
  onContextMenu,
  onFrameTextChange,
  onToggleTtsFrame,
  onRegenerateTts,
  isRegeneratingTts,
  sceneIdAvailable,
  onDeleteFrame,
  onImageLoad,
  onSetRenderZoom,
  onClearRenderZoom,
  backendUrl,
  loading = "lazy",
}: FrameRowProps) {
  const displayText = draftText !== undefined ? draftText : frame.text;
  const hasNarrationPreview = narrationPreview !== undefined;
  const showQueued = isQueued && !hasNarrationPreview;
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
    !hasNarrationPreview && !displayText.trim() && pipelineStatus !== "failed" && !isFrameRunning && !isMergedNonPrimary
      ? getEmptyTextStatusMessage(frame, pipelineStatus)
      : null;
  const showStatusIndicator =
    isFrameRunning ||
    isCompleted ||
    frame.pipeline_state?.status === "completed" ||
    pipelineStatus === "failed";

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
              ? `Beat chính (${sceneChunk.purpose ?? ""}${sceneChunk.emotion ? " · " + sceneChunk.emotion : ""}) · gồm ${sceneChunk.chunk_size ?? "?"} khung`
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
            loading={loading}
            onImageLoad={onImageLoad}
            onSetRenderZoom={onSetRenderZoom}
            onClearRenderZoom={onClearRenderZoom}
          />
        </div>
        {hasAspectWarning && (
          <p className="frame-image-aspect-warn" role="status">
            Ảnh rất rộng theo chiều ngang. Bản xem trước có thể như một dải mỏng (đúng tỷ lệ file).
          </p>
        )}
      </div>

      <div className="frame-text frame-text-editor-wrap">
        <div className="frame-toolbar">
          <div className="frame-status-group">
            {hasNarrationPreview && <div className="frame-status-note" role="status">Xem trước · Chờ xác nhận</div>}
            <FrameStatusIndicator
              status={
                isFrameRunning
                  ? "processing"
                  : isCompleted || frame.pipeline_state?.status === "completed"
                  ? "completed"
                  : frame.pipeline_state?.status === "failed"
                  ? "failed"
                  : "idle"
              }
              show={showStatusIndicator}
            />
            {frame.pipeline_state?.writer_confidence && (
              <span
                className={`frame-confidence-dot is-${frame.pipeline_state.writer_confidence}`}
                title={`Confidence: ${frame.pipeline_state.writer_confidence}`}
              />
            )}
            {frame.pipeline_state?.needs_review && frame.pipeline_state?.status !== "failed" && (
              <div className="frame-status-note warn" role="status" title={frame.pipeline_state?.warnings?.join("\n") || "Cần xem lại"}>
                <Warning size={14} weight="regular" aria-hidden />
                <span>Cần review</span>
              </div>
            )}
            {frame.pipeline_state?.status === "failed" && (
              <div className="frame-status-note error">
                <Warning size={14} weight="regular" aria-hidden />
                <span>Lỗi AI: {frame.pipeline_state.error || "Model không trả về nội dung."}</span>
              </div>
            )}
            {emptyTextStatusMessage && (
              <div className="frame-status-note warn">
                <span>{emptyTextStatusMessage}</span>
              </div>
            )}
            {isMergedNonPrimary && (
              <div
                className="frame-status-note scene-merged-note"
                role="status"
                title="Khung này được gộp vào beat chính để TTS có nhịp"
              >
                <span>
                  Gộp với khung {typeof sceneChunk!.primary_frame_index === "number" ? sceneChunk!.primary_frame_index + 1 : "?"}
                  {sceneChunk?.purpose ? ` · ${sceneChunk.purpose}` : ""}
                </span>
              </div>
            )}
            {sceneChunk?.primary_beat && (
              <div
                className="frame-status-note scene-primary-note"
                role="status"
                title={`Beat chính của ${sceneChunk.chunk_size ?? "?"} khung`}
              >
                <span>
                  Beat chính
                  {sceneChunk.purpose ? ` · ${sceneChunk.purpose}` : ""}
                  {sceneChunk.emotion ? ` · ${sceneChunk.emotion}` : ""}
                </span>
              </div>
            )}
          </div>

          <div className="frame-actions">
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
                  <Pause weight="fill" size={16} aria-hidden />
                ) : (
                  <Play weight="fill" size={16} aria-hidden />
                )}
              </button>
            ) : null}
            <button
              type="button"
              className="mini-action-btn frame-regenerate-tts-btn"
              title="Tạo lại giọng với cấu hình đã lưu"
              aria-label="Tạo lại TTS cho khung này"
              disabled={isEditingLocked || isRegeneratingTts || !sceneIdAvailable || !displayText.trim()}
              onClick={(event) => {
                event.stopPropagation();
                onRegenerateTts();
              }}
            >
              {isRegeneratingTts ? "…" : <ArrowClockwise size={16} weight="regular" aria-hidden />}
            </button>
            <button
              type="button"
              className="mini-action-btn del frame-delete-btn"
              title="Xóa dòng"
              aria-label="Xóa dòng"
              onClick={(e) => {
                e.stopPropagation();
                onDeleteFrame();
              }}
            >
              <Trash size={16} weight="regular" aria-hidden />
            </button>
          </div>
        </div>
        <textarea
          className={`frame-editor-textarea ${showQueued ? "textarea-queued" : ""}`}
          placeholder={isQueued ? "Đang chờ xử lý…" : "Nhập văn bản hoặc chờ AI…"}
          value={narrationPreview ?? displayText}
          readOnly={hasNarrationPreview || isFrameRunning || isEditingLocked || isQueued}
          onChange={(event) => {
            if (!hasNarrationPreview) onFrameTextChange(frame.index, frame.id, event.target.value);
          }}
        />
        {showQueued && <div className="frame-queued-overlay"><span>Đang chờ…</span></div>}
      </div>
    </div>
  );
});
