import React from "react";
import {
  FolderOpen,
  FloppyDisk,
  Image as ImageIcon,
  FileText,
  Wrench,
  SpeakerHigh,
  VideoCamera,
  Sparkle,
  ArrowCounterClockwise,
  ArrowClockwise,
  Play,
  Pause,
  Stop,
  Trash,
  X,
  DownloadSimple,
  Crop,
  BookOpen,
  CheckCircle,
  WarningCircle,
  SlidersHorizontal,
} from "@phosphor-icons/react";
import type { Icon } from "@phosphor-icons/react";

import { Button, EmptyState, Spinner, ThemeToggle } from "../../components/ui";
import type { ProjectSummary, Frame } from "./editorTypes";

interface EditorRibbonProps {
  statusText: string;
  project: ProjectSummary | null;
  frames: Frame[];
  saveText: string;
  generatorBusy: boolean;
  stoppingJob: boolean;
  jobLaunchPending: boolean;
  currentProcessingFrameIndex: number | null;
  totalProcessingFrames: number;
  pipelineStage: string;
  avgFrameTime: number;
  batchStartTime: number;
  ttsPlaying: "combined" | number | null;
  isPreviewMode: boolean;
  tools: any[];
  onSaveProject: () => void;
  onOpenProject: () => void;
  openProjectPending: boolean;
  onImportFiles: (type: "images" | "text") => void;
  importingType: "images" | "text" | null;
  onOpenAISettings: () => void;
  onOpenStoryMemory: () => void;
  onOpenRenderSettings: () => void;
  onToolAction: (toolId: string) => void;
  onUndo: () => void;
  onRedo: () => void;
  onClearAll: () => void;
  onCloseProject: () => void;
  onToggleTtsCombined: () => void;
  onRunBatch: () => void;
  onRenderFull: () => void;
  canRenderVideo: boolean;
  errorFrameCount: number;
  onRetryFailed: () => void;
}

const STATUS_IDLE = "Sẵn sàng";

/**
 * Map tool.id → icon phù hợp ý nghĩa thay vì cùng dùng Wrench.
 * Backend trả về danh sách tool có id cố định: download-images, crop-images,
 * story-memory, ai-settings, tts. Mỗi cái cần icon riêng để user phân biệt
 * trên ribbon thay vì thấy 5 cờ-lê giống hệt.
 */
function getToolIcon(toolId: string): Icon {
  switch (toolId) {
    case "download-images":
      return DownloadSimple;
    case "crop-images":
      return Crop;
    case "story-memory":
      return BookOpen;
    case "tts":
      return SpeakerHigh;
    case "ai-settings":
      return Sparkle;
    default:
      return Wrench;
  }
}

export function formatPipelineProgressPill(
  progress: { label: string; frameCompleted?: number; frameTotal?: number } | null,
): string {
  if (!progress) {
    return "";
  }
  return `${progress.label}: ${progress.frameCompleted ?? 0}/${progress.frameTotal ?? 0}`;
}

export const EditorRibbon = React.memo(function EditorRibbon({
  statusText,
  project,
  frames,
  saveText,
  generatorBusy,
  stoppingJob,
  jobLaunchPending,
  currentProcessingFrameIndex,
  totalProcessingFrames,
  pipelineStage = "",
  avgFrameTime = 0,
  batchStartTime = 0,
  ttsPlaying,
  isPreviewMode,
  tools,
  onSaveProject,
  onOpenProject,
  openProjectPending,
  onImportFiles,
  importingType,
  onOpenAISettings,
  onOpenStoryMemory,
  onOpenRenderSettings,
  onToolAction,
  onUndo,
  onRedo,
  onClearAll,
  onCloseProject,
  onToggleTtsCombined,
  onRunBatch,
  onRenderFull,
  canRenderVideo,
  errorFrameCount,
  onRetryFailed,
}: EditorRibbonProps) {
  const hasActiveProcessingJob = generatorBusy || stoppingJob || jobLaunchPending;
  const pipelineProgress =
    generatorBusy && currentProcessingFrameIndex !== null && totalProcessingFrames > 0
      ? {
          label: pipelineStage || "Đang xử lý",
          frameCompleted: currentProcessingFrameIndex + 1,
          frameTotal: totalProcessingFrames,
        }
      : null;

  const estimatedTimeRemaining = (() => {
    if (!pipelineProgress || avgFrameTime <= 0 || batchStartTime <= 0) return "";
    const remaining = pipelineProgress.frameTotal - pipelineProgress.frameCompleted;
    const estMs = Math.round(remaining * avgFrameTime);
    if (estMs < 1000) return "";
    if (estMs < 60000) return `~${Math.round(estMs / 1000)}s`;
    const min = Math.floor(estMs / 60000);
    const sec = Math.round((estMs % 60000) / 1000);
    return `~${min}m${sec > 0 ? `${sec}s` : ""}`;
  })();

  const filteredTools = tools.filter((t) => t.id !== "tts" && t.id !== "ai-settings" && t.id !== "story-memory");

  return (
    <section className="ribbon-shell">
      <div className="ribbon-titlebar">
        <div className="ribbon-titlebar-left" role="region" aria-label="Hành động và trạng thái">
          <button
            type="button"
            className="titlebar-icon-btn"
            data-tooltip="Hoàn tác"
            aria-label="Hoàn tác"
            disabled={!project?.can_undo}
            onClick={onUndo}
          >
            <ArrowCounterClockwise weight="regular" aria-hidden />
          </button>
          <button
            type="button"
            className="titlebar-icon-btn"
            data-tooltip="Làm lại"
            aria-label="Làm lại"
            disabled={!project?.can_redo}
            onClick={onRedo}
          >
            <ArrowClockwise weight="regular" aria-hidden />
          </button>
          <div className="titlebar-divider" aria-hidden />
          {pipelineProgress && (
            <span className="ribbon-agent-pill">
              <span className="ribbon-progress-label">{formatPipelineProgressPill(pipelineProgress)}</span>
              {estimatedTimeRemaining && (
                <span className="ribbon-progress-eta">{estimatedTimeRemaining}</span>
              )}
              <progress
                className="ribbon-progress-bar"
                max={pipelineProgress.frameTotal}
                value={pipelineProgress.frameCompleted}
                aria-label="Tiến trình xử lý"
              />
            </span>
          )}
          {errorFrameCount > 0 && (
            <span className="ribbon-error-badge">
              <span className="ribbon-error-count">{errorFrameCount}</span>
              <span className="ribbon-error-label">lỗi</span>
              <Button
                variant="danger"
                size="sm"
                className="ribbon-retry-btn"
                title="Chạy lại các khung bị lỗi"
                aria-label="Chạy lại các khung bị lỗi"
                icon={<ArrowClockwise weight="bold" aria-hidden />}
                onClick={onRetryFailed}
              >
                Retry
              </Button>
            </span>
          )}
          {statusText !== STATUS_IDLE && (
            <span
              className="status-indicator working blink processing-indicator"
              aria-label={statusText}
              title={statusText}
            />
          )}
        </div>
        <div className="ribbon-titlebar-center" aria-label="Tên dự án">
          <span className="titlebar-app-name">MK Studio</span>
          {project?.name && (
            <>
              <span className="titlebar-sep" aria-hidden>:</span>
              <span className="titlebar-project-name" title={project.name}>{project.name}</span>
            </>
          )}
          <span className={`titlebar-save-pill status-indicator ${project?.dirty ? "dirty" : "saved"}`}>
            {project?.dirty ? (
              <>
                <WarningCircle className="status-indicator-icon" weight="fill" aria-hidden />
                <span>Chưa lưu</span>
              </>
            ) : (
              <>
                <CheckCircle className="status-indicator-icon" weight="fill" aria-hidden />
                <span>Đã lưu</span>
              </>
            )}
          </span>
        </div>
        <div className="ribbon-titlebar-right" aria-hidden />
      </div>

      <div className="ribbon-panel">
        <div className="ribbon-panel-content">
          <div className="ribbon-actions ribbon-actions--unified">
            <div className="ribbon-group ribbon-group--run">
              <button
                type="button"
                className="ribbon-button ribbon-button--run"
                disabled={stoppingJob || (!generatorBusy && frames.length === 0)}
                data-tooltip={
                  generatorBusy
                    ? "Dừng quá trình xử lý"
                    : frames.length === 0
                      ? "Chưa có frame để xử lý."
                      : "Run pipeline tạo lời"
                }
                aria-label={
                  generatorBusy
                    ? "Dừng quá trình xử lý"
                    : frames.length === 0
                      ? "Chưa có frame để xử lý"
                      : "Run pipeline tạo lời"
                }
                onClick={onRunBatch}
              >
                {hasActiveProcessingJob ? (
                  <Stop className="ribbon-btn-icon" weight="fill" />
                ) : (
                  <Play className="ribbon-btn-icon" weight="fill" />
                )}
                <span>{hasActiveProcessingJob ? "Dừng" : "Run"}</span>
              </button>
              {project?.tts?.combined?.audio_path && (
                <button
                  type="button"
                  className="ribbon-button ribbon-button--tts-play"
                  data-tooltip={ttsPlaying === "combined" ? "Tạm dừng TTS gộp" : "Phát TTS gộp"}
                  aria-label={ttsPlaying === "combined" ? "Tạm dừng TTS gộp" : "Phát TTS gộp"}
                  onClick={onToggleTtsCombined}
                >
                  {ttsPlaying === "combined" ? (
                    <Pause className="ribbon-btn-icon" weight="fill" aria-hidden />
                  ) : (
                    <Play className="ribbon-btn-icon" weight="fill" aria-hidden />
                  )}
                  <span>TTS gộp</span>
                </button>
              )}
            </div>

            <div className="ribbon-group ribbon-group--file">
              <button
                type="button"
                className={`ribbon-button${openProjectPending ? " is-loading" : ""}`}
                data-tooltip="Mở dự án (.mk) từ máy"
                aria-label="Mở dự án từ máy"
                onClick={onOpenProject}
                disabled={openProjectPending}
                aria-busy={openProjectPending || undefined}
              >
                {openProjectPending ? (
                  <Spinner size={16} className="ribbon-btn-icon" />
                ) : (
                  <FolderOpen className="ribbon-btn-icon" weight="regular" />
                )}
                <span>{openProjectPending ? "Đang mở…" : "Mở"}</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                disabled={isPreviewMode}
                data-tooltip="Lưu project (Ctrl/Cmd+S)"
                aria-label="Lưu project (Ctrl/Cmd+S)"
                onClick={onSaveProject}
              >
                <FloppyDisk className="ribbon-btn-icon" weight="regular" />
                <span>{saveText}</span>
              </button>
            </div>

            <div className="ribbon-group ribbon-group--import">
              <button
                type="button"
                className={`ribbon-button${importingType === "images" ? " is-loading" : ""}`}
                data-tooltip="Nhập ảnh vào dự án"
                aria-label="Nhập ảnh"
                onClick={() => onImportFiles("images")}
                disabled={importingType !== null}
                aria-busy={importingType === "images" || undefined}
              >
                {importingType === "images" ? (
                  <Spinner size={16} className="ribbon-btn-icon" />
                ) : (
                  <ImageIcon className="ribbon-btn-icon" weight="regular" />
                )}
                <span>{importingType === "images" ? "Đang nhập…" : "Nhập ảnh"}</span>
              </button>
              <button
                type="button"
                className={`ribbon-button${importingType === "text" ? " is-loading" : ""}`}
                data-tooltip="Nhập text vào dự án"
                aria-label="Nhập text"
                onClick={() => onImportFiles("text")}
                disabled={importingType !== null}
                aria-busy={importingType === "text" || undefined}
              >
                {importingType === "text" ? (
                  <Spinner size={16} className="ribbon-btn-icon" />
                ) : (
                  <FileText className="ribbon-btn-icon" weight="regular" />
                )}
                <span>{importingType === "text" ? "Đang nhập…" : "Nhập text"}</span>
              </button>
            </div>

            <div className="ribbon-group ribbon-group--tools">
              {filteredTools.map((tool) => {
                const ToolIcon = getToolIcon(tool.id);
                return (
                  <button
                    key={tool.id}
                    type="button"
                    className="ribbon-button ribbon-button--tool"
                    onClick={() => onToolAction(tool.id)}
                    data-tooltip={tool.description || tool.title}
                    aria-label={tool.description || tool.title}
                  >
                    <ToolIcon className="ribbon-btn-icon" weight="regular" />
                    <span>{tool.title}</span>
                  </button>
                );
              })}
              {filteredTools.length === 0 && (
                <div className="ribbon-tool-empty">
                  <EmptyState
                    icon={<Wrench size={24} weight="regular" />}
                    title="Chưa có công cụ"
                    description="Không tìm thấy công cụ khả dụng cho dự án này."
                  />
                </div>
              )}
            </div>

            <div className="ribbon-group ribbon-group--ai">
              <button
                type="button"
                className="ribbon-button"
                onClick={onOpenAISettings}
                data-tooltip="AI Settings"
                aria-label="AI Settings"
              >
                <Sparkle className="ribbon-btn-icon" weight="regular" />
                <span>AI</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                onClick={onOpenRenderSettings}
                data-tooltip="Studio — mở cửa sổ thiết lập render"
                aria-label="Studio render settings"
              >
                <SlidersHorizontal className="ribbon-btn-icon" weight="regular" />
                <span>Studio</span>
              </button>
            </div>

            <div className="ribbon-group ribbon-group--danger">
              <button
                type="button"
                className="ribbon-button ribbon-button--danger"
                disabled={frames.length === 0}
                data-tooltip="Xóa toàn bộ"
                aria-label="Xóa toàn bộ"
                onClick={onClearAll}
              >
                <Trash className="ribbon-btn-icon" weight="regular" />
                <span>Xóa</span>
              </button>
            </div>

            <div className="ribbon-group ribbon-group--render">
              <button
                type="button"
                className="ribbon-button ribbon-button--render-cta"
                disabled={stoppingJob || jobLaunchPending || frames.length === 0}
                data-tooltip={
                  frames.length === 0
                    ? "Chưa có frame để render."
                    : canRenderVideo
                      ? "Render video ngay"
                      : "Sinh text, TTS, ghép segment và xuất video ngay"
                }
                aria-label={
                  frames.length === 0
                    ? "Chưa có frame để render"
                    : canRenderVideo
                      ? "Render video ngay"
                      : "Sinh text, TTS, ghép segment và xuất video ngay"
                }
                onClick={onRenderFull}
              >
                <VideoCamera className="ribbon-btn-icon" weight="fill" />
                <span>Render</span>
              </button>
            </div>

            <div className="ribbon-group ribbon-group--close">
              <button
                type="button"
                className="ribbon-button ribbon-button--close"
                data-tooltip={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
                aria-label={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
                onClick={onCloseProject}
              >
                <X className="ribbon-btn-icon" weight="bold" />
                <span>Đóng</span>
              </button>
            </div>
          </div>
        </div>
        <div className="ribbon-panel-fixed">
          <ThemeToggle className="ribbon-theme-toggle" />
        </div>
      </div>
    </section>
  );
});
