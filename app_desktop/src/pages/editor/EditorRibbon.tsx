import React from "react";
import { BatchSizeSelector } from "../../features/editor/BatchSizeSelector";
import { VisionChunkSelector } from "../../features/editor/VisionChunkSelector";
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
  visionChunkSize: 3 | 5 | 10;
  writerBatchSize: 25 | 50 | 75 | 100;
  batchRunLabel: string;
  hasAnyFrameText: boolean;
  canRenderVideo: boolean;
  ttsPlaying: "combined" | number | null;
  isPreviewMode: boolean;
  tools: any[];
  onSaveProject: () => void;
  onVisionChunkSizeChange: (size: 3 | 5 | 10) => void;
  onWriterBatchSizeChange: (size: 25 | 50 | 75 | 100) => void;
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
  onRunAllThenRender: () => void;
  onOpenRenderModal: () => void;
}

const STATUS_IDLE = "Sẵn sàng";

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
  visionChunkSize,
  writerBatchSize,
  batchRunLabel,
  hasAnyFrameText,
  canRenderVideo,
  ttsPlaying,
  isPreviewMode,
  tools,
  onSaveProject,
  onVisionChunkSizeChange,
  onWriterBatchSizeChange,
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
  onRunAllThenRender,
  onOpenRenderModal,
}: EditorRibbonProps) {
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
            <div className="ribbon-actions">
              <VisionChunkSelector
                currentSize={visionChunkSize}
                onSelect={onVisionChunkSizeChange}
                disabled={generatorBusy}
              />
            </div>
            <div className="ribbon-group-label">Vision Chunk</div>
          </div>
          <div className="ribbon-group ribbon-group--compact">
            <div className="ribbon-actions">
              <BatchSizeSelector
                currentSize={writerBatchSize}
                onSelect={onWriterBatchSizeChange}
                disabled={generatorBusy}
              />
            </div>
            <div className="ribbon-group-label">Writer Batch</div>
          </div>
        </>
      );
    }

    if (activeTab === "import") {
      return (
        <>
          <div className="ribbon-group">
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
            <div className="ribbon-group-label">{RIBBON_TAB_LABELS.import}</div>
          </div>
        </>
      );
    }

    if (activeTab === "settings") {
      return (
        <>
          <div className="ribbon-group">
            <div className="ribbon-actions large">
              <button type="button" className="ribbon-button primary-accent" onClick={onOpenAISettings}>
                <span>AI Settings</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                onClick={onOpenStoryMemory}
                title="Xem và quản lý Story Memory"
              >
                <span>Story Memory</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                onClick={onOpenTts}
                title="Cài đặt TTS"
              >
                <span>TTS</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                onClick={onOpenRenderSettings}
                title="Cài đặt render video"
              >
                <span>Render Settings</span>
              </button>
            </div>
            <div className="ribbon-group-label">{RIBBON_TAB_LABELS.settings}</div>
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
                .filter((t) => t.id !== "tts")
                .map((tool) => (
                  <button
                    key={tool.id}
                    type="button"
                    className="ribbon-button ribbon-button--tool"
                    onClick={() => onToolAction(tool.id)}
                    title={tool.description || tool.title}
                  >
                    <span>{tool.title}</span>
                  </button>
                ))}
              {tools.length === 0 && (
                <button type="button" className="ribbon-button" disabled>
                  <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 3v12" />
                    <path d="M8 11l4 4 4-4" />
                    <path d="M5 21h14" />
                  </svg>
                  <span>Không có công cụ</span>
                </button>
              )}
            </div>
            <div className="ribbon-group-label">Công cụ</div>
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
          {(["home", "import", "tool", "settings"] as RibbonTab[]).map((tab) => (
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
              {tab === "import" && (
                <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                  <polyline points="17 8 12 3 7 8" />
                  <line x1="12" y1="3" x2="12" y2="15" />
                </svg>
              )}
              {tab === "tool" && (
                <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M12 3v12" />
                  <path d="M8 11l4 4 4-4" />
                  <path d="M5 21h14" />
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
            <div className="titlebar-logo titlebar-logo--meta">
              MK STUDIO
              <div className="titlebar-status-group">
                {generatorBusy && currentProcessingFrameIndex !== null && totalProcessingFrames > 0 && (
                  <span
                    className="status-indicator processing"
                    title={`Đang xử lý khung ${currentProcessingFrameIndex + 1}/${totalProcessingFrames}`}
                  >
                    Khung {currentProcessingFrameIndex + 1}/{totalProcessingFrames}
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
            </div>
            <div className="titlebar-quick-actions" role="toolbar" aria-label="Lịch sử chỉnh sửa">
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
              <button
                type="button"
                className="titlebar-icon-btn titlebar-icon-btn--danger"
                title="Xóa toàn bộ ảnh và văn bản"
                aria-label="Xóa toàn bộ ảnh và văn bản"
                disabled={frames.length === 0}
                onClick={onClearAll}
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                  <polyline points="3 6 5 6 21 6" />
                  <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                  <line x1="10" y1="11" x2="10" y2="17" />
                  <line x1="14" y1="11" x2="14" y2="17" />
                </svg>
              </button>
            </div>
          </div>
        </div>
      </div>
      <div className="ribbon-panel">
        <div className="ribbon-panel-content">{renderRibbonContent()}</div>
        <div className="ribbon-panel-fixed">
          <div className="ribbon-group ribbon-group--close-project ribbon-group--compact">
            <div className="ribbon-actions large">
              <button
                type="button"
                className="ribbon-button"
                title={project?.dirty ? "Đóng dự án (có thay đổi chưa lưu)" : "Đóng dự án"}
                onClick={onCloseProject}
              >
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                  <path d="M18 6L6 18M6 6l12 12" />
                </svg>
                <span>Đóng dự án</span>
              </button>
            </div>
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
          <div className="ribbon-group ribbon-group--render-run">
            <div className="ribbon-actions large ribbon-actions--render-run">
              {/* Batch Processing Controls */}
              <div className="editor-pipeline-group editor-pipeline-group--batch">
                <button
                  type="button"
                  className={`ribbon-button generator-giant-btn${generatorBusy ? " generator-stop-btn" : ""}`}
                  disabled={stoppingJob || (!generatorBusy && frames.length === 0)}
                  title={
                    generatorBusy
                      ? "Dừng quá trình xử lý"
                      : frames.length === 0
                        ? "Chưa có khung nào để chạy."
                        : hasAnyFrameText
                          ? "Project đã có text: bấm để chọn tiếp tục hoặc chạy lại từ đầu."
                          : "Chạy hàng loạt tạo caption (Ctrl/Cmd+Shift+Enter)"
                  }
                  onClick={onRunBatch}
                >
                  <span>{batchRunLabel}</span>
                </button>
              </div>

              {/* Run All Then Render */}
              <div className="editor-pipeline-group editor-pipeline-group--run-all">
                <button
                  type="button"
                  className="ribbon-button run-all-giant-btn"
                  title="Chạy hàng loạt trước, hoàn tất sẽ tự render video bằng thiết lập render/TTS đã lưu."
                  disabled={generatorBusy || jobLaunchPending || frames.length === 0}
                  onClick={onRunAllThenRender}
                >
                  <span>Run all</span>
                </button>
              </div>

              {/* Render Output */}
              <div className="editor-pipeline-group editor-pipeline-group--render">
                <button
                  type="button"
                  className="ribbon-button render-video-giant-btn"
                  title={
                    !canRenderVideo && frames.length > 0
                      ? "Cần ít nhất một khung có chữ và ảnh (hoặc video reup). File MP4: thư mục render/ trong project."
                      : "Mở thiết lập render: giọng TTS, logo watermark, rồi xuất MP4 720p (render/render_<timestamp>.mp4)."
                  }
                  disabled={generatorBusy || frames.length === 0 || !canRenderVideo}
                  onClick={onOpenRenderModal}
                >
                  <span>Render video</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
});
