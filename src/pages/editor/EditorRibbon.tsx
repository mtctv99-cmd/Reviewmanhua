import React, { useState, useRef, useEffect } from "react";
import { APP_VERSION } from "../../lib/appVersion";
import {
  FolderOpen,
  FloppyDisk,
  Image as ImageIcon,
  FileText,
  Wrench,
  SpeakerHigh,
  VideoCamera,
  GitMerge,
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
  CaretDown,
} from "@phosphor-icons/react";
import type { Icon } from "@phosphor-icons/react";

import { Button, EmptyState, Spinner, ThemeToggle } from "../../components/ui";
import type { ProjectSummary, Frame } from "./editorTypes";
import { formatEta } from "./editorUtils";

interface EditorRibbonProps {
  statusText: string;
  project: ProjectSummary | null;
  frames: Frame[];
  saveText: string;
  generatorBusy: boolean;
  activeJobId: string | null;
  stoppingJob: boolean;
  jobLaunchPending: boolean;
  currentProcessingFrameIndex: number | null;
  totalProcessingFrames: number;
  pipelineStage: string;
  avgFrameTime: number;
  batchStartTime: number;
  estimatedTimeMs?: number | null;
  ttsPlaying: "combined" | number | null;
  isPreviewMode: boolean;
  tools: any[];
  onSaveProject: () => void;
  onOpenProject: () => void;
  openProjectPending: boolean;
  onImportFiles: (type: "images" | "text") => void;
  importingType: "images" | "text" | null;
  onOpenAISettings: () => void;
  onOpenRenderSettings: () => void;
  onToolAction: (toolId: string) => void;
  onUndo: () => void;
  onRedo: () => void;
  onClearAll: () => void;
  onCloseProject: () => void;
  onToggleTtsCombined: () => void;
  onRunBatch: () => void;
  errorFrameCount: number;
  onRetryFailed: () => void;
}

const STATUS_IDLE = "Sẵn sàng";

/**
 * Map tool.id → icon phù hợp ý nghĩa thay vì cùng dùng Wrench.
 * Backend trả về danh sách tool có id cố định. Mỗi cái cần icon riêng
 * để user phân biệt trên ribbon thay vì thấy nhiều cờ-lê giống hệt.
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
      return SlidersHorizontal;
    case "merge-videos":
      return GitMerge;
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
  activeJobId,
  stoppingJob,
  jobLaunchPending,
  currentProcessingFrameIndex,
  totalProcessingFrames,
  pipelineStage = "",
  avgFrameTime = 0,
  batchStartTime = 0,
  estimatedTimeMs,
  ttsPlaying,
  isPreviewMode,
  tools,
  onSaveProject,
  onOpenProject,
  openProjectPending,
  onImportFiles,
  importingType,
  onOpenAISettings,
  onOpenRenderSettings,
  onToolAction,
  onUndo,
  onRedo,
  onClearAll,
  onCloseProject,
  onToggleTtsCombined,
  onRunBatch,
  errorFrameCount,
  onRetryFailed,
}: EditorRibbonProps) {
  const hasActiveProcessingJob = generatorBusy || stoppingJob || jobLaunchPending;
  const isWaitingForJob = jobLaunchPending && activeJobId === null;
  const pipelineProgress =
    generatorBusy && currentProcessingFrameIndex !== null && totalProcessingFrames > 0
      ? {
          label: pipelineStage || "Đang xử lý",
          frameCompleted: currentProcessingFrameIndex + 1,
          frameTotal: totalProcessingFrames,
        }
      : null;

  const estimatedTimeRemaining = (() => {
    if (typeof estimatedTimeMs === "number" && estimatedTimeMs > 0) {
      return formatEta(estimatedTimeMs, "short");
    }
    if (!pipelineProgress || avgFrameTime <= 0 || batchStartTime <= 0) return "";
    const remaining = pipelineProgress.frameTotal - pipelineProgress.frameCompleted;
    return formatEta(Math.round(remaining * avgFrameTime), "short");
  })();

  const filteredTools = tools.filter(
    (t) => t.id !== "tts" && t.id !== "ai-settings" && t.id !== "story-memory",
  );
  const [fileMenuOpen, setFileMenuOpen] = useState(false);
  const [toolMenuOpen, setToolMenuOpen] = useState(false);
  const fileMenuRef = useRef<HTMLDivElement>(null);
  const toolMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (fileMenuRef.current && !fileMenuRef.current.contains(e.target as Node)) {
        setFileMenuOpen(false);
      }
      if (toolMenuRef.current && !toolMenuRef.current.contains(e.target as Node)) {
        setToolMenuOpen(false);
      }
    }
    if (fileMenuOpen || toolMenuOpen) {
      document.addEventListener("mousedown", handleClickOutside);
    }
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, [fileMenuOpen, toolMenuOpen]);

  return (
    <section className="ribbon-shell">
      <div className="ribbon-titlebar">
        <div className="ribbon-titlebar-left" role="region" aria-label="Tên dự án">
          <span className="titlebar-app-name">MK Studio v{APP_VERSION}</span>
          {project?.name && (
            <>
              <span className="titlebar-sep" aria-hidden>:</span>
              <span className="titlebar-project-name" title={project.name}>{project.name}</span>
            </>
          )}
          <span
            className={`titlebar-save-pill status-indicator ${project?.dirty ? "dirty" : "saved"}`}
            title={project?.dirty ? "Chưa lưu" : "Đã lưu"}
            aria-label={project?.dirty ? "Chưa lưu" : "Đã lưu"}
          >
            {project?.dirty ? (
              <WarningCircle size={15} className="status-indicator-icon" weight="fill" aria-hidden />
            ) : (
              <CheckCircle size={15} className="status-indicator-icon" weight="fill" aria-hidden />
            )}
          </span>

          {pipelineProgress && (
            <>
              <div className="titlebar-divider" aria-hidden />
              <span
                className="ribbon-agent-pill"
                onClick={() => window.dispatchEvent(new CustomEvent("mk-studio:expand-render-modal"))}
                title="Bấm để mở bảng tiến trình chi tiết"
                style={{ cursor: "pointer" }}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    window.dispatchEvent(new CustomEvent("mk-studio:expand-render-modal"));
                  }
                }}
              >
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
            </>
          )}
          {project?.project_id && (
            <span className={`ribbon-error-badge${errorFrameCount > 0 ? " has-errors" : ""}`}>
              {errorFrameCount > 0 && (
                <span className="ribbon-error-count">{errorFrameCount} khung lỗi</span>
              )}
              <Button
                variant="ghost"
                size="sm"
                className="ribbon-retry-btn"
                title="Chọn khung để viết lại lời hoặc tạo lại giọng đọc"
                aria-label="Chọn khung chạy lại lời hoặc TTS"
                icon={<ArrowClockwise weight="regular" aria-hidden />}
                onClick={onRetryFailed}
                disabled={generatorBusy || jobLaunchPending || !project?.project_id}
              >
                Chạy lại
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
        <div className="ribbon-titlebar-right" role="region" aria-label="Tùy chọn giao diện">
          <ThemeToggle className="titlebar-theme-toggle" />
        </div>
      </div>

            <div className="ribbon-panel">
        <div className="ribbon-panel-content">
          <div className="ribbon-actions ribbon-actions--unified">
            {/* 1. File Dropdown */}
            <div className="ribbon-group ribbon-group--file" ref={fileMenuRef} style={{ position: "relative" }}>
              <button
                type="button"
                className={`ribbon-button ribbon-button--file-dropdown ${fileMenuOpen ? "is-active" : ""}`}
                onClick={() => setFileMenuOpen((prev) => !prev)}
                data-tooltip="Thao tác Tệp & Dự án"
                aria-label="Thao tác Tệp & Dự án"
                aria-expanded={fileMenuOpen}
              >
                <FolderOpen className="ribbon-btn-icon" weight="regular" />
                <span>Tệp</span>
                <CaretDown size={12} weight="regular" style={{ opacity: 0.7 }} />
              </button>

              {fileMenuOpen && (
                <div className="ribbon-tool-menu">
                  <button
                    type="button"
                    className="ribbon-tool-menu-item"
                    onClick={() => {
                      setFileMenuOpen(false);
                      onOpenProject();
                    }}
                    disabled={openProjectPending}
                  >
                    {openProjectPending ? (
                      <Spinner size={16} className="ribbon-tool-menu-icon" />
                    ) : (
                      <FolderOpen size={16} className="ribbon-tool-menu-icon" weight="regular" />
                    )}
                    <div className="ribbon-tool-menu-text">
                      <span className="ribbon-tool-menu-title">Mở dự án…</span>
                      <span className="ribbon-tool-menu-desc">Mở file .mk từ máy</span>
                    </div>
                  </button>

                  <button
                    type="button"
                    className="ribbon-tool-menu-item"
                    onClick={() => {
                      setFileMenuOpen(false);
                      onSaveProject();
                    }}
                    disabled={isPreviewMode || importingType !== null}
                  >
                    <FloppyDisk size={16} className="ribbon-tool-menu-icon" weight="regular" />
                    <div className="ribbon-tool-menu-text">
                      <span className="ribbon-tool-menu-title">{saveText}</span>
                      <span className="ribbon-tool-menu-desc">Lưu thay đổi (Ctrl+S)</span>
                    </div>
                  </button>

                  <div className="ribbon-tool-menu-divider" />

                  <button
                    type="button"
                    className="ribbon-tool-menu-item"
                    onClick={() => {
                      setFileMenuOpen(false);
                      onImportFiles("images");
                    }}
                    disabled={importingType !== null || hasActiveProcessingJob}
                  >
                    {importingType === "images" ? (
                      <Spinner size={16} className="ribbon-tool-menu-icon" />
                    ) : (
                      <ImageIcon size={16} className="ribbon-tool-menu-icon" weight="regular" />
                    )}
                    <div className="ribbon-tool-menu-text">
                      <span className="ribbon-tool-menu-title">Nhập ảnh…</span>
                      <span className="ribbon-tool-menu-desc">Thêm ảnh các frame vào dự án</span>
                    </div>
                  </button>

                  <button
                    type="button"
                    className="ribbon-tool-menu-item"
                    onClick={() => {
                      setFileMenuOpen(false);
                      onImportFiles("text");
                    }}
                    disabled={importingType !== null || hasActiveProcessingJob}
                  >
                    {importingType === "text" ? (
                      <Spinner size={16} className="ribbon-tool-menu-icon" />
                    ) : (
                      <FileText size={16} className="ribbon-tool-menu-icon" weight="regular" />
                    )}
                    <div className="ribbon-tool-menu-text">
                      <span className="ribbon-tool-menu-title">Nhập text…</span>
                      <span className="ribbon-tool-menu-desc">Nhập phụ đề / thoại từ file</span>
                    </div>
                  </button>
                </div>
              )}
            </div>

            {/* 2. Tools Dropdown */}
            <div className="ribbon-group ribbon-group--tools" ref={toolMenuRef} style={{ position: "relative" }}>
              <button
                type="button"
                className={`ribbon-button ribbon-button--tool-dropdown ${toolMenuOpen ? "is-active" : ""}`}
                onClick={() => setToolMenuOpen((prev) => !prev)}
                data-tooltip="Danh sách công cụ"
                aria-label="Danh sách công cụ"
                aria-expanded={toolMenuOpen}
              >
                <Wrench className="ribbon-btn-icon" weight="regular" />
                <span>Công cụ</span>
                <CaretDown size={12} weight="regular" style={{ opacity: 0.7 }} />
              </button>

              {toolMenuOpen && (
                <div className="ribbon-tool-menu">
                  {filteredTools.map((tool) => {
                    const ToolIcon = getToolIcon(tool.id);
                    return (
                      <button
                        key={tool.id}
                        type="button"
                        className="ribbon-tool-menu-item"
                        onClick={() => {
                          setToolMenuOpen(false);
                          onToolAction(tool.id);
                        }}
                        title={tool.description || tool.title}
                      >
                        <ToolIcon size={16} className="ribbon-tool-menu-icon" weight="regular" />
                        <div className="ribbon-tool-menu-text">
                          <span className="ribbon-tool-menu-title">{tool.title}</span>
                          {tool.description && (
                            <span className="ribbon-tool-menu-desc">{tool.description}</span>
                          )}
                        </div>
                      </button>
                    );
                  })}
                  {filteredTools.length === 0 && (
                    <div className="ribbon-tool-menu-empty">Không có công cụ</div>
                  )}
                </div>
              )}
            </div>

            {/* 3. Unified Settings */}
            <div className="ribbon-group ribbon-group--settings">
              <button
                type="button"
                className="ribbon-button"
                onClick={onOpenAISettings}
                data-tooltip="Cài đặt AI & Studio dựng video"
                aria-label="Cài đặt"
              >
                <SlidersHorizontal className="ribbon-btn-icon" weight="regular" />
                <span>Cài đặt</span>
              </button>
            </div>

            {/* 4. Primary Run Action */}
            <div className="ribbon-group ribbon-group--run">
              <button
                type="button"
                className="ribbon-button ribbon-button--run"
                disabled={stoppingJob || isWaitingForJob || (!generatorBusy && frames.length === 0)}
                data-tooltip={
                  isWaitingForJob
                    ? "Đang xử lý, vui lòng chờ"
                    : generatorBusy
                    ? "Dừng tác vụ hiện tại"
                    : frames.length === 0
                      ? "Chưa có frame nào"
                      : "Chạy tạo lời và dựng video"
                }
                aria-label={
                  isWaitingForJob
                    ? "Đang chạy"
                    : generatorBusy
                    ? "Dừng"
                    : frames.length === 0
                      ? "Chưa có frame"
                      : "Chạy"
                }
                onClick={onRunBatch}
              >
                {isWaitingForJob ? (
                  <Spinner size={16} className="ribbon-btn-icon" />
                ) : hasActiveProcessingJob ? (
                  <Stop className="ribbon-btn-icon" weight="fill" />
                ) : (
                  <Play className="ribbon-btn-icon" weight="fill" />
                )}
                <span>{isWaitingForJob ? "Đang chạy…" : hasActiveProcessingJob ? "Dừng" : "Chạy"}</span>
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

            <div className="ribbon-spacer" style={{ flex: 1 }} />

            {/* 5. Undo / Redo */}
            <div className="ribbon-group ribbon-group--history">
              <button
                type="button"
                className="ribbon-button ribbon-button--icon-only"
                data-tooltip="Hoàn tác (Ctrl+Z)"
                aria-label="Hoàn tác"
                disabled={!project?.can_undo || hasActiveProcessingJob}
                onClick={onUndo}
              >
                <ArrowCounterClockwise className="ribbon-btn-icon" weight="regular" aria-hidden />
              </button>
              <button
                type="button"
                className="ribbon-button ribbon-button--icon-only"
                data-tooltip="Làm lại (Ctrl+Y)"
                aria-label="Làm lại"
                disabled={!project?.can_redo || hasActiveProcessingJob}
                onClick={onRedo}
              >
                <ArrowClockwise className="ribbon-btn-icon" weight="regular" aria-hidden />
              </button>
            </div>

            {/* 6. Danger / Utility */}
            <div className="ribbon-group ribbon-group--danger">
              <button
                type="button"
                className="ribbon-button ribbon-button--icon-only ribbon-button--danger"
                disabled={frames.length === 0 || hasActiveProcessingJob}
                data-tooltip="Xóa toàn bộ frames"
                aria-label="Xóa toàn bộ"
                onClick={onClearAll}
              >
                <Trash className="ribbon-btn-icon" weight="regular" />
              </button>
            </div>

            {/* 7. Close */}
            <div className="ribbon-group ribbon-group--close">
              <button
                type="button"
                className="ribbon-button ribbon-button--icon-only ribbon-button--close"
                disabled={hasActiveProcessingJob}
                data-tooltip={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
                aria-label={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
                onClick={onCloseProject}
              >
                <X className="ribbon-btn-icon" weight="bold" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
});
