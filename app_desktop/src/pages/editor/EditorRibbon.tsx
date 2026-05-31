import React from "react";
import {
  FilePlus,
  FolderOpen,
  FloppyDisk,
  Image as ImageIcon,
  FileText,
  Wrench,
  SpeakerHigh,
  VideoCamera,
  Sparkle,
  Notebook,
  House,
  Gear,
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
} from "@phosphor-icons/react";
import type { Icon } from "@phosphor-icons/react";

import { Spinner, ThemeToggle } from "../../components/ui";
import { RIBBON_TAB_LABELS } from "./editorUtils";
import type { RibbonTab, ProjectSummary, Frame } from "./editorTypes";

interface EditorRibbonProps {
  activeTab: RibbonTab;
  setActiveTab: (tab: RibbonTab) => void;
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
  onImportFiles: (type: "images" | "text") => void;
  importingType: "images" | "text" | null;
  onOpenAISettings: () => void;
  onOpenStoryMemory: () => void;
  onOpenTts: () => void;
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
  activeTab,
  setActiveTab,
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
  onImportFiles,
  importingType,
  onOpenAISettings,
  onOpenStoryMemory,
  onOpenTts,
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

  function renderRibbonContent() {
    if (activeTab === "home") {
      return (
        <>
          <div className="ribbon-group ribbon-group--compact">
            <div className="ribbon-actions large">
              <button className="ribbon-button primary-accent" type="button" disabled data-tooltip="Tính năng chưa triển khai" aria-label="Mới (chưa triển khai)">
                <FilePlus className="ribbon-btn-icon" weight="regular" />
                <span>Mới</span>
              </button>
              <button type="button" className="ribbon-button" disabled data-tooltip="Tính năng chưa triển khai" aria-label="Mở (chưa triển khai)">
                <FolderOpen className="ribbon-btn-icon" weight="regular" />
                <span>Mở</span>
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
          </div>
          <div className="ribbon-group ribbon-group--compact">
            <div className="ribbon-actions large">
              <button
                type="button"
                className={`ribbon-button primary-accent${importingType === "images" ? " is-loading" : ""}`}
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
          </div>
        </>
      );
    }

    if (activeTab === "tool") {
      return (
        <>
          <div className="ribbon-group">
            <div className="ribbon-actions large">
              {tools
                .filter((t) => t.id !== "tts" && t.id !== "ai-settings")
                .map((tool) => {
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
              <button type="button" className="ribbon-button" onClick={onOpenTts} data-tooltip="TTS" aria-label="TTS">
                <SpeakerHigh className="ribbon-btn-icon" weight="regular" />
                <span>TTS</span>
              </button>
              <button type="button" className="ribbon-button" onClick={onOpenRenderSettings} data-tooltip="Render Settings" aria-label="Render Settings">
                <VideoCamera className="ribbon-btn-icon" weight="regular" />
                <span>Render</span>
              </button>
              {tools.filter((t) => t.id !== "tts" && t.id !== "ai-settings").length === 0 && (
                <button type="button" className="ribbon-button" disabled>
                  <Wrench className="ribbon-btn-icon" weight="regular" />
                  <span>Không có công cụ</span>
                </button>
              )}
            </div>
          </div>
        </>
      );
    }

    if (activeTab === "settings") {
      return (
        <>
          <div className="ribbon-group">
            <div className="ribbon-actions large">
              <button type="button" className="ribbon-button primary-accent" onClick={onOpenAISettings} data-tooltip="AI Settings" aria-label="AI Settings">
                <Sparkle className="ribbon-btn-icon" weight="regular" />
                <span>AI</span>
              </button>
              <button type="button" className="ribbon-button" onClick={onOpenStoryMemory} data-tooltip="Story Memory" aria-label="Story Memory">
                <Notebook className="ribbon-btn-icon" weight="regular" />
                <span>Memory</span>
              </button>
            </div>
          </div>
        </>
      );
    }

    return null;
  }

  return (
    <section className="ribbon-shell">
      <div className="ribbon-tab-strip">
        <div className="ribbon-tabs">
          {(["home", "tool", "settings"] as RibbonTab[]).map((tab) => (
            <button
              key={tab}
              type="button"
              className={activeTab === tab ? "ribbon-tab active" : "ribbon-tab"}
              onClick={() => setActiveTab(tab)}
            >
              {tab === "home" && <House className="ribbon-tab-icon" weight="regular" />}
              {tab === "tool" && <Wrench className="ribbon-tab-icon" weight="regular" />}
              {tab === "settings" && <Gear className="ribbon-tab-icon" weight="regular" />}
              {RIBBON_TAB_LABELS[tab]}
            </button>
          ))}
        </div>
        <div className="ribbon-meta" role="region" aria-label="Dự án">
          <div className="ribbon-meta-inner">
            <div className="titlebar-status-group">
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
                  <button
                    type="button"
                    className="ribbon-retry-btn"
                    title="Chạy lại các khung bị lỗi"
                    aria-label="Chạy lại các khung bị lỗi"
                    onClick={onRetryFailed}
                  >
                    ↵ Retry
                  </button>
                </span>
              )}
              {statusText !== STATUS_IDLE && (
                <span
                  className="status-indicator working blink processing-indicator"
                  aria-label={statusText}
                  title={statusText}
                />
              )}
              <span className={`status-indicator ${project?.dirty ? "dirty" : "saved"}`}>
                {project?.dirty ? "● Chưa lưu" : "✓ Đã lưu"}
              </span>
            </div>
            <div className="titlebar-quick-actions" role="toolbar" aria-label="Hành động nhanh">
              <ThemeToggle className="titlebar-theme-toggle" />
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
            </div>
          </div>
        </div>
      </div>
      <div className="ribbon-panel">
        <div className="ribbon-panel-content">{renderRibbonContent()}</div>
        <div className="ribbon-panel-fixed">
          <div className="ribbon-actions ribbon-actions--bottom">
            <button
              type="button"
              className="ribbon-button ribbon-button--bottom ribbon-button--run"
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
            <button
              type="button"
              className="ribbon-button ribbon-button--bottom ribbon-button--render"
              disabled={stoppingJob || jobLaunchPending || frames.length === 0}
              data-tooltip={
                frames.length === 0
                  ? "Chưa có frame để render."
                  : canRenderVideo
                    ? "Render video hoàn chỉnh"
                    : "Sinh text, TTS, ghép segment và xuất video"
              }
              aria-label={
                frames.length === 0
                  ? "Chưa có frame để render"
                  : canRenderVideo
                    ? "Render video hoàn chỉnh"
                    : "Sinh text, TTS, ghép segment và xuất video"
              }
              onClick={onRenderFull}
            >
              <VideoCamera className="ribbon-btn-icon" weight="regular" />
              <span>Render</span>
            </button>
            <button
              type="button"
              className="ribbon-button ribbon-button--bottom ribbon-button--danger"
              disabled={frames.length === 0}
              data-tooltip="Xóa toàn bộ"
              aria-label="Xóa toàn bộ"
              onClick={onClearAll}
            >
              <Trash className="ribbon-btn-icon" weight="regular" />
              <span>Xóa</span>
            </button>
            <div className="ribbon-bottom-divider" aria-hidden />
            <button
              type="button"
              className="ribbon-button ribbon-button--bottom ribbon-button--close"
              data-tooltip={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
              aria-label={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
              onClick={onCloseProject}
            >
              <X className="ribbon-btn-icon" weight="regular" />
              <span>Đóng</span>
            </button>
          </div>
          <div
            className={`ribbon-group ribbon-group--tts-combined${project?.tts?.combined?.audio_path ? "" : " ribbon-group--tts-combined--empty"}`}
            aria-hidden={!project?.tts?.combined?.audio_path}
          >
            {project?.tts?.combined?.audio_path ? (
              <div className="ribbon-actions">
                <button
                  type="button"
                  className="ribbon-button ribbon-button--tts-play"
                  data-tooltip={ttsPlaying === "combined" ? "Tạm dừng TTS gộp" : "Phát TTS gộp"}
                  aria-label={ttsPlaying === "combined" ? "Tạm dừng TTS gộp" : "Phát TTS gộp"}
                  onClick={onToggleTtsCombined}
                >
                  {ttsPlaying === "combined" ? (
                    <Pause weight="fill" aria-hidden />
                  ) : (
                    <Play weight="fill" aria-hidden />
                  )}
                  <span>TTS gộp</span>
                </button>
              </div>
            ) : (
              <div className="ribbon-tts-slot-placeholder" aria-hidden />
            )}
          </div>
        </div>
      </div>
    </section>
  );
});
