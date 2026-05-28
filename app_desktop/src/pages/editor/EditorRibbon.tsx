import React from "react";
import { ThemeToggle } from "../../components/ui";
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
              <button className="ribbon-button primary-accent" type="button" disabled title="Tính năng chưa triển khai">
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                  <line x1="12" y1="18" x2="12" y2="12" />
                  <line x1="9" y1="15" x2="15" y2="15" />
                </svg>
                <span>Mới</span>
              </button>
              <button type="button" className="ribbon-button" disabled title="Tính năng chưa triển khai">
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
                </svg>
                <span>Mở</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                disabled={isPreviewMode}
                title="Lưu project (Ctrl/Cmd+S)"
                onClick={onSaveProject}
              >
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z" />
                  <polyline points="17 21 17 13 7 13 7 21" />
                  <polyline points="7 3 7 8 15 8" />
                </svg>
                <span>{saveText}</span>
              </button>
            </div>
          </div>
          <div className="ribbon-group ribbon-group--compact">
            <div className="ribbon-actions large">
              <button type="button" className="ribbon-button primary-accent" onClick={() => onImportFiles("images")}>
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
                  <circle cx="8.5" cy="8.5" r="1.5" />
                  <polyline points="21 15 16 10 5 21" />
                </svg>
                <span>Nhập ảnh</span>
              </button>
              <button type="button" className="ribbon-button" onClick={() => onImportFiles("text")}>
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                  <line x1="16" y1="13" x2="8" y2="13" />
                  <line x1="16" y1="17" x2="8" y2="17" />
                  <polyline points="10 9 9 9 8 9" />
                </svg>
                <span>Nhập text</span>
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
                .map((tool) => (
                  <button
                    key={tool.id}
                    type="button"
                    className="ribbon-button ribbon-button--tool"
                    onClick={() => onToolAction(tool.id)}
                    title={tool.description || tool.title}
                  >
                    <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
                    </svg>
                    <span>{tool.title}</span>
                  </button>
                ))}
              <button type="button" className="ribbon-button" onClick={onOpenTts} title="TTS">
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
                  <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
                  <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
                </svg>
                <span>TTS</span>
              </button>
              <button type="button" className="ribbon-button" onClick={onOpenRenderSettings} title="Render Settings">
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <polygon points="23 7 16 12 23 17 23 7" />
                  <rect x="1" y="5" width="15" height="14" rx="2" ry="2" />
                </svg>
                <span>Render</span>
              </button>
              {tools.filter((t) => t.id !== "tts" && t.id !== "ai-settings").length === 0 && (
                <button type="button" className="ribbon-button" disabled>
                  <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
                  </svg>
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
              <button type="button" className="ribbon-button primary-accent" onClick={onOpenAISettings} title="AI Settings">
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M12 2a10 10 0 1 0 10 10H12V2z" />
                  <path d="M20 12a8 8 0 0 0-8-8v8h8z" opacity="0.5" />
                </svg>
                <span>AI</span>
              </button>
              <button type="button" className="ribbon-button" onClick={onOpenStoryMemory} title="Story Memory">
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
                  <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
                  <line x1="8" y1="7" x2="16" y2="7" />
                  <line x1="8" y1="11" x2="14" y2="11" />
                </svg>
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
              {tab === "home" && (
                <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
                  <polyline points="9 22 9 12 15 12 15 22" />
                </svg>
              )}
              {tab === "tool" && (
                <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
                </svg>
              )}
              {tab === "settings" && (
                <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                </svg>
              )}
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
                title="Hoàn tác"
                aria-label="Hoàn tác"
                disabled={!project?.can_undo}
                onClick={onUndo}
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                  <path d="M3 7v6h6" />
                  <path d="M21 17a9 9 0 0 1-9 9 9 9 0 0 1-6-2.3L3 13" />
                </svg>
              </button>
              <button
                type="button"
                className="titlebar-icon-btn"
                title="Làm lại"
                aria-label="Làm lại"
                disabled={!project?.can_redo}
                onClick={onRedo}
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                  <path d="M21 7v6h-6" />
                  <path d="M3 17a9 9 0 0 0 9 9 9 9 0 0 0 6-2.3L21 13" />
                </svg>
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
              title={
                generatorBusy
                  ? "Dừng quá trình xử lý"
                  : frames.length === 0
                    ? "Chưa có frame để xử lý."
                    : "Run pipeline tạo lời"
              }
              onClick={onRunBatch}
            >
              <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                {hasActiveProcessingJob ? <rect x="6" y="6" width="12" height="12" rx="2" /> : <polygon points="5 3 19 12 5 21 5 3" />}
              </svg>
              <span>{hasActiveProcessingJob ? "Dừng" : "Run"}</span>
            </button>
            <button
              type="button"
              className="ribbon-button ribbon-button--bottom ribbon-button--render"
              disabled={stoppingJob || jobLaunchPending || frames.length === 0}
              title={
                frames.length === 0
                  ? "Chưa có frame để render."
                  : canRenderVideo
                    ? "Render video hoàn chỉnh"
                    : "Sinh text, TTS, ghép segment và xuất video"
              }
              onClick={onRenderFull}
            >
              <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polygon points="23 7 16 12 23 17 23 7" />
                <rect x="1" y="5" width="15" height="14" rx="2" ry="2" />
              </svg>
              <span>Render</span>
            </button>
            <button
              type="button"
              className="ribbon-button ribbon-button--bottom ribbon-button--danger"
              disabled={frames.length === 0}
              title="Xóa toàn bộ"
              onClick={onClearAll}
            >
              <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="3 6 5 6 21 6" />
                <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
              </svg>
              <span>Xóa</span>
            </button>
            <div className="ribbon-bottom-divider" aria-hidden />
            <button
              type="button"
              className="ribbon-button ribbon-button--bottom ribbon-button--close"
              title={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
              onClick={onCloseProject}
            >
              <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <path d="M18 6L6 18M6 6l12 12" />
              </svg>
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
                  title={ttsPlaying === "combined" ? "Tạm dừng TTS gộp" : "Phát TTS gộp"}
                  onClick={onToggleTtsCombined}
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                    {ttsPlaying === "combined" ? (
                      <>
                        <rect x="7" y="5" width="3" height="14" rx="1" />
                        <rect x="14" y="5" width="3" height="14" rx="1" />
                      </>
                    ) : (
                      <polygon points="8 5 8 19 19 12 8 5" />
                    )}
                  </svg>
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
