import { useState, useRef, useEffect, useMemo, lazy, Suspense } from "react";
import { X, Minus, ArrowsOutSimple, Stop } from "@phosphor-icons/react";

import { Button, ConfirmModal, Modal, iconSize, iconWeight } from "../../components/ui";
import { getBackendUrl } from "../../api/client";
import { withLocalApiToken } from "../../api/localApiAuth";
import type { Frame, AISettings, AIModelRoles, NarrationCallSite } from "./editorTypes";
import { formatEta, cleanRenderMessage } from "./editorUtils";
import type { RenderProfile } from "../../features/render/RenderProfileTypes";

const StoryMemoryModal = lazy(() =>
  import("../../features/storyMemory/StoryMemoryModal").then((m) => ({ default: m.StoryMemoryModal }))
);

const EditorUnifiedSettingsModal = lazy(() =>
  import("./EditorUnifiedSettingsModal").then((m) => ({ default: m.EditorUnifiedSettingsModal }))
);

type RenderVideoProgressDetail = {
  current?: number;
  total_frames?: number;
  frame_index?: number;
  reused_existing?: number;
  generated?: number;
  skipped?: number;
  tts_action?: string;
  tts_attempt?: number;
  tts_max_attempts?: number;
  phase?: string;
  stage?: string;
  message?: string;
  audio_path?: string;
  segments?: number;
  /** Backend emits true khi Resume (không chạy text pipeline) */
  skip_text?: boolean;
  /** Tên file ảnh ngắn của frame đang xử lý */
  image_name?: string;
  /** Streaming pipeline metrics */
  text_completed?: number;
  tts_completed?: number;
  render_completed?: number;
};

type RenderVideoJobState = {
  pct: number;
  message: string;
  detail?: RenderVideoProgressDetail | null;
  error?: string | null;
  /** Epoch ms khi job bắt đầu — để tính ETA */
  startedAt?: number;
};

type EditorWorkspaceModalsProps = {
  showStoryMemoryModal: boolean;
  setShowStoryMemoryModal: React.Dispatch<React.SetStateAction<boolean>>;
  showRenderSettingsModal: boolean;
  setShowRenderSettingsModal: React.Dispatch<React.SetStateAction<boolean>>;
  frames: Frame[];
  renderVideoJob: RenderVideoJobState | null;
  renderMode?: "full" | "tts_only" | "render_only";
  setRenderVideoJob: React.Dispatch<React.SetStateAction<RenderVideoJobState | null>>;
  renderVideoJobIdRef: React.MutableRefObject<string | null>;
  showAISettingsModal: boolean;
  closeAISettingsModal: () => void;
  aiSettings: AISettings;
  availableModels: string[];
  aiSettingsLoading: boolean;
  aiSettingsSaving: boolean;
  modelsLoading: boolean;
  engineMode: import("./useEditorAISettings").EngineMode;
  handleEngineModeChange: (mode: import("./useEditorAISettings").EngineMode) => void;
  handleProviderFieldChange: (field: keyof AISettings, value: string) => void;
  handleAIModelFieldChange: (field: keyof AIModelRoles, value: string) => void;
  handleLoadModels: () => Promise<void>;
  handleSaveAll: () => Promise<void>;
  handlePatchAISettings: (patch: Partial<AISettings>) => void;
  frameDeletePending: number | null;
  setFrameDeletePending: React.Dispatch<React.SetStateAction<number | null>>;
  confirmDeleteFrame: () => Promise<void>;
  clearAllPending: boolean;
  setClearAllPending: React.Dispatch<React.SetStateAction<boolean>>;
  confirmClearAllFrames: () => Promise<void>;
  closeProjectDiscardPending: boolean;
  setCloseProjectDiscardPending: React.Dispatch<React.SetStateAction<boolean>>;
  handleDiscardCloseProject: () => Promise<void>;
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
  showBatchRunChoiceModal: boolean;
  setShowBatchRunChoiceModal: React.Dispatch<React.SetStateAction<boolean>>;
  continueReviewStartIndex: number | null;
  hasAnyFrameText: boolean;
  queueBatchRun: (options?: {
    continueReview?: boolean;
    force?: boolean;
    startFrameIndex?: number;
  }) => Promise<void>;
  queueFullRender: (options?: { mode?: "full" | "tts_only" | "render_only"; forceText?: boolean; forceTts?: boolean; startFrameIndex?: number; profile?: import("../../features/render/RenderProfileTypes").RenderProfile }) => Promise<void>;
  handleCancelActiveJob?: () => Promise<void>;
  stoppingJob?: boolean;
  estimatedTimeMs?: number | null;
};

function getRenderFrameNumber(detail: RenderVideoProgressDetail): number | null {
  if (typeof detail.current === "number" && detail.current > 0) {
    return detail.current;
  }
  if (typeof detail.frame_index === "number" && detail.frame_index >= 0) {
    return detail.frame_index + 1;
  }
  return null;
}

function formatTtsCounters(detail: RenderVideoProgressDetail): string | null {
  const hasCounters =
    typeof detail.reused_existing === "number" ||
    typeof detail.generated === "number" ||
    typeof detail.skipped === "number";
  if (!hasCounters) {
    return null;
  }
  return `dùng lại ${detail.reused_existing ?? 0}, tạo mới ${detail.generated ?? 0}, bỏ qua ${
    detail.skipped ?? 0
  }`;
}

function PhaseBar({ label, pct, mini, bold }: { label: string; pct: number; mini?: boolean; bold?: boolean }) {
  return (
    <div className={`render-phase${mini ? " is-mini" : ""}${bold ? " is-bold" : ""}`}>
      <div className="render-phase-row">
        <span className={pct > 0 ? "" : "is-dim"}>{label}</span>
        <span>{pct > 0 && pct < 10 ? (pct < 0.1 ? "0.1" : pct.toFixed(1)) : Math.round(pct)}%</span>
      </div>
      <div className={mini ? "render-video-progress-bar-mini" : "render-video-progress-bar"} role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
        <div className="render-video-progress-fill" style={{ width: `${Math.min(100, Math.max(0, pct))}%` }} />
      </div>
    </div>
  );
}

export function buildRenderVideoProgressDetailText(detail: RenderVideoProgressDetail | null | undefined): string {
  if (!detail) {
    return "";
  }

  const frameNumber = getRenderFrameNumber(detail);
  const frameText = frameNumber
    ? `frame ${frameNumber}${detail.total_frames ? `/${detail.total_frames}` : ""}`
    : "";
  const counters = formatTtsCounters(detail);
  const action = detail.tts_action ?? detail.phase ?? detail.stage ?? "";

  if (action === "generating") {
    const attempts =
      detail.tts_attempt && detail.tts_max_attempts
        ? ` lần ${detail.tts_attempt}/${detail.tts_max_attempts}`
        : "";
    return `Đang tạo audio ${frameText || "hiện tại"}${attempts}. ${
      counters ? `Đã ${counters}; ` : ""
    }file mới sẽ hiện sau khi frame này xong.`;
  }

  if (action === "generated") {
    return `Đã tạo audio ${frameText || "hiện tại"}. ${counters ? `Tổng: ${counters}.` : ""}`;
  }

  if (action === "reused") {
    return `Đã có audio ${frameText || "hiện tại"}. ${counters ? `Tổng: ${counters}.` : ""}`;
  }

  if (action === "tts_completed") {
    return `TTS xong${detail.total_frames ? ` ${detail.total_frames} frame` : ""}. ${
      counters ? `Tổng: ${counters}.` : ""
    }`;
  }

  if (action.includes("concat") || action.includes("render")) {
    const segments = typeof detail.segments === "number" ? detail.segments : detail.total_frames;
    return `Đang ghép video${segments ? ` từ ${segments} đoạn` : ""}${
      typeof detail.skipped === "number" ? `, bỏ qua ${detail.skipped}` : ""
    }.`;
  }

  if (frameText || counters) {
    return `${frameText ? `Đang xử lý ${frameText}. ` : ""}${counters ? `TTS: ${counters}.` : ""}`;
  }

  return typeof detail.message === "string" ? detail.message : "";
}

export function EditorWorkspaceModals(props: EditorWorkspaceModalsProps) {
  const {
    showStoryMemoryModal,
    setShowStoryMemoryModal,
    showRenderSettingsModal,
    setShowRenderSettingsModal,
    frames,
    renderVideoJob,
    renderMode = "full",
    setRenderVideoJob,
    renderVideoJobIdRef,
    showAISettingsModal,
    closeAISettingsModal,
    aiSettings,
    availableModels,
    aiSettingsLoading,
    aiSettingsSaving,
    modelsLoading,
    engineMode,
    handleEngineModeChange,
    handleProviderFieldChange,
    handleAIModelFieldChange,
    handleLoadModels,
    handleSaveAll,
    handlePatchAISettings,
    frameDeletePending,
    setFrameDeletePending,
    confirmDeleteFrame,
    clearAllPending,
    setClearAllPending,
    confirmClearAllFrames,
    closeProjectDiscardPending,
    setCloseProjectDiscardPending,
    handleDiscardCloseProject,
    setStatusText,
    showBatchRunChoiceModal,
    setShowBatchRunChoiceModal,
    continueReviewStartIndex,
    hasAnyFrameText,
    queueBatchRun,
    queueFullRender,
    handleCancelActiveJob,
    stoppingJob,
    estimatedTimeMs,
  } = props;

  const [renderChoiceStep, setRenderChoiceStep] = useState<"resume_or_fresh" | "fresh_step_choice" | null>(null);
  const [pendingProfile, setPendingProfile] = useState<any>(null);
  const [isRenderMinimized, setIsRenderMinimized] = useState(false);

  const hasAllFramesTextAndAudio = useMemo(() => {
    return frames.length > 0 && frames.every((f) => {
      const hasText = (f.text ?? "").trim().length > 0;
      const hasAudio = Boolean(f.pipeline_state?.tts?.audio_path || f.sync_status?.audio_path);
      return hasText && hasAudio;
    });
  }, [frames]);

  useEffect(() => {
    const handleExpand = () => setIsRenderMinimized(false);
    const handleMinimize = () => setIsRenderMinimized(true);
    window.addEventListener("mk-studio:expand-render-modal", handleExpand);
    window.addEventListener("mk-studio:minimize-render-modal", handleMinimize);
    return () => {
      window.removeEventListener("mk-studio:expand-render-modal", handleExpand);
      window.removeEventListener("mk-studio:minimize-render-modal", handleMinimize);
    };
  }, []);

  // ETA tracking
  const renderStartedAtRef = useRef<number | null>(null);
  const prevPctRef = useRef<number>(0);

  useEffect(() => {
    if (renderVideoJob === null) {
      renderStartedAtRef.current = null;
      prevPctRef.current = 0;
      setIsRenderMinimized(false);
    } else if (renderStartedAtRef.current === null && (renderVideoJob.pct ?? 0) > 0) {
      renderStartedAtRef.current = Date.now();
      prevPctRef.current = renderVideoJob.pct;
    }

    // Tự động bung bảng tiến trình khi render hoàn tất hoặc lỗi
    if (renderVideoJob?.pct === 100 || renderVideoJob?.error) {
      setIsRenderMinimized(false);
    }
  }, [renderVideoJob]);

  const handleResumeChoice = () => {
    setRenderChoiceStep(null);
    void queueFullRender({
      forceText: false,
      forceTts: false,
      startFrameIndex: continueReviewStartIndex ?? 0,
      profile: pendingProfile ?? undefined,
    });
  };

  const handleFreshChoice = () => {
    setRenderChoiceStep("fresh_step_choice");
  };

  const handleFreshFromText = () => {
    setRenderChoiceStep(null);
    void queueFullRender({
      forceText: true,
      forceTts: true,
      startFrameIndex: 0,
      profile: pendingProfile ?? undefined,
    });
  };

  const handleFreshFromTts = () => {
    setRenderChoiceStep(null);
    void queueFullRender({
      forceText: false,
      forceTts: true,
      startFrameIndex: 0,
      profile: pendingProfile ?? undefined,
    });
  };

  const runBatchFromChoice = (options: { continueReview?: boolean; force?: boolean; startFrameIndex?: number }) => {
    setShowBatchRunChoiceModal(false);
    void queueBatchRun(options);
  };
  const detail = renderVideoJob?.detail;
  const totalFrames = (detail && typeof detail === 'object' && 'text_total' in detail ? (detail as any).text_total : 0) || frames.length || 1;
  const isResume = Boolean(detail?.skip_text || (detail === null && renderChoiceStep === null));

  let textPct = 0;
  let ttsPct = 0;
  let videoPct = 0;
  let concatPct = 0;

  if (renderVideoJob?.pct === 100) {
    textPct = 100;
    ttsPct = 100;
    videoPct = 100;
    concatPct = 100;
  } else if (detail && typeof detail === 'object') {
    const phase = detail.phase ?? '';
    const cur = detail.current ?? (typeof detail.frame_index === "number" ? detail.frame_index + 1 : 0);
    const total = detail.total_frames ?? totalFrames;

    // Nếu backend phát ra metrics streaming gối đầu: cập nhật song song cả 3 thanh
    if (
      typeof detail.text_completed === "number" ||
      typeof detail.tts_completed === "number" ||
      typeof detail.render_completed === "number"
    ) {
      const txt = detail.text_completed ?? (isResume ? total : 0);
      const tts = detail.tts_completed ?? 0;
      const rnd = detail.render_completed ?? 0;

      textPct = total > 0 ? (txt / total) * 100 : 0;
      ttsPct = total > 0 ? (tts / total) * 100 : 0;
      videoPct = total > 0 ? (rnd / total) * 100 : 0;

      if (phase === "render_concat" || phase === "subtitle_gen" || phase === "post_processing") {
        const pct = renderVideoJob?.pct ?? 92;
        concatPct = Math.min(100, Math.max(0, ((pct - 90) / 10) * 100));
      } else {
        concatPct = 0;
      }
    } else if (phase === "text") {
      textPct = total > 0 ? (cur / total) * 100 : (renderVideoJob?.pct ?? 0);
      ttsPct = 0;
      videoPct = 0;
      concatPct = 0;
    } else if (phase === "tts" || phase === "tts_segment") {
      textPct = isResume ? 0 : 100;
      ttsPct = total > 0 ? (cur / total) * 100 : 0;
      videoPct = 0;
      concatPct = 0;
    } else if (phase === "render_segments") {
      textPct = isResume ? 0 : 100;
      ttsPct = 100;
      videoPct = total > 0 ? (cur / total) * 100 : 0;
      concatPct = 0;
    } else if (phase === "render_concat" || phase === "subtitle_gen" || phase === "post_processing") {
      textPct = isResume ? 0 : 100;
      ttsPct = 100;
      videoPct = 100;
      const pct = renderVideoJob?.pct ?? 92;
      // Map progress từ mốc 90% tới 100% của backend sang 0% tới 100% của thanh Concat UI
      concatPct = Math.min(100, Math.max(0, ((pct - 90) / 10) * 100));
    } else {
      textPct = isResume ? 0 : (renderVideoJob?.pct ?? 0);
    }
  }

  textPct = Math.min(100, Math.max(0, textPct));
  ttsPct = Math.min(100, Math.max(0, ttsPct));
  videoPct = Math.min(100, Math.max(0, videoPct));
  concatPct = Math.min(100, Math.max(0, concatPct));

  // ETA
  let etaText = "";
  const currentPct = renderVideoJob?.pct ?? 0;
  if (typeof estimatedTimeMs === "number" && estimatedTimeMs > 0) {
    etaText = formatEta(estimatedTimeMs, "verbose");
  } else {
    if (renderStartedAtRef.current && currentPct > 2 && currentPct < 99) {
      const elapsed = Date.now() - renderStartedAtRef.current;
      const remainingMs = (elapsed / (currentPct / 100)) - elapsed;
      etaText = formatEta(remainingMs, "verbose");
    }
  }

  // Frame info text
  const frameInfoText = (() => {
    if (!detail) return "";
    const cur = detail.current ?? (typeof detail.frame_index === "number" ? detail.frame_index + 1 : null);
    const total = detail.total_frames ?? totalFrames;
    const imgName = detail.image_name ? ` — ${detail.image_name}` : "";
    if (typeof cur === "number" && total) return `Khung ${cur}/${total}${imgName}`;
    return "";
  })();

  const renderVideoDetailText = buildRenderVideoProgressDetailText(renderVideoJob?.detail);

  return (
    <>
      {showStoryMemoryModal ? (
        <Suspense fallback={null}>
          <StoryMemoryModal
            open={showStoryMemoryModal}
            onClose={() => setShowStoryMemoryModal(false)}
            useCurrentProject
          />
        </Suspense>
      ) : null}

      {showAISettingsModal || showRenderSettingsModal ? (
        <Suspense fallback={null}>
          <EditorUnifiedSettingsModal
            open={showAISettingsModal || showRenderSettingsModal}
            initialTab={showRenderSettingsModal ? "studio" : "ai"}
            onClose={() => {
              closeAISettingsModal();
              setShowRenderSettingsModal(false);
            }}
            aiSettings={aiSettings}
            availableModels={availableModels}
            aiSettingsLoading={aiSettingsLoading}
            aiSettingsSaving={aiSettingsSaving}
            modelsLoading={modelsLoading}
            engineMode={engineMode}
            onEngineModeChange={handleEngineModeChange}
            onProviderFieldChange={handleProviderFieldChange}
            onModelFieldChange={handleAIModelFieldChange}
            onLoadModels={handleLoadModels}
            onSaveAll={handleSaveAll}
            onPatchAISettings={handlePatchAISettings}
            frames={frames}
            onRenderStarted={(profile: RenderProfile) => {
              setShowRenderSettingsModal(false);
              closeAISettingsModal();
              setPendingProfile(profile);
              setRenderChoiceStep("resume_or_fresh");
            }}
          />
        </Suspense>
      ) : null}

      <ConfirmModal
        open={frameDeletePending !== null}
        title="Xóa dòng"
        message="Xóa dòng này?"
        confirmLabel="Xóa"
        cancelLabel="Hủy"
        danger
        onConfirm={() => void confirmDeleteFrame()}
        onCancel={() => setFrameDeletePending(null)}
      />

      <ConfirmModal
        open={clearAllPending}
        title="Xóa nội dung dự án"
        message="Xóa toàn bộ dòng (mọi ảnh và văn bản) khỏi dự án này?"
        confirmLabel="Xóa hết"
        cancelLabel="Hủy"
        danger
        onConfirm={() => void confirmClearAllFrames()}
        onCancel={() => setClearAllPending(false)}
      />

      <ConfirmModal
        open={closeProjectDiscardPending}
        title="Đóng project chưa lưu"
        message="Project này chưa có file .mk để lưu. Bạn có muốn đóng và bỏ các thay đổi hiện tại không?"
        confirmLabel="Đóng không lưu"
        cancelLabel="Ở lại"
        danger
        onConfirm={() => void handleDiscardCloseProject()}
        onCancel={() => {
          setCloseProjectDiscardPending(false);
          setStatusText("Đã hủy đóng project.");
        }}
      />

                        <Modal
        open={showBatchRunChoiceModal}
        onClose={() => setShowBatchRunChoiceModal(false)}
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="batch-run-choice-title"
      >
        <div className="modal-header">
          <h2 id="batch-run-choice-title">
            Chọn tác vụ Run ({frames.length} frame)
          </h2>
          <button
            type="button"
            className="close-btn modal-close"
            onClick={() => setShowBatchRunChoiceModal(false)}
            aria-label="Đóng"
          >
            <X size={16} weight="bold" />
          </button>
        </div>

        <div className="modal-body">
          {/* Lựa chọn 1: Chỉ tạo text */}
          <div className="render-choice-row">
            <span className="render-choice-label">
              Tạo Text Narration
            </span>
            <div style={{ display: "flex", gap: "6px" }}>
              {continueReviewStartIndex !== null ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => runBatchFromChoice({ continueReview: true, force: false })}
                >
                  Chạy tiếp
                </Button>
              ) : null}
              <Button
                variant="primary"
                size="sm"
                onClick={() => runBatchFromChoice({ force: true, startFrameIndex: 0 })}
              >
                {hasAnyFrameText ? "Tạo lại từ đầu" : "Bắt đầu"}
              </Button>
            </div>
          </div>

          {/* Lựa chọn 2: Dựng video ngay */}
          <div className="render-choice-row">
            <span className="render-choice-label">
              Dựng video hoàn chỉnh
            </span>
            <Button
              variant="primary"
              size="sm"
              onClick={() => {
                setShowBatchRunChoiceModal(false);
                setPendingProfile(null);
                setRenderChoiceStep("resume_or_fresh");
              }}
            >
              Dựng video ngay
            </Button>
          </div>
          <div className="render-choice-row">
            <span className="render-choice-label">Chỉ tạo giọng</span>
            <span className="render-choice-description">Dùng lời đã có, bổ sung giọng còn thiếu</span>
            <Button variant="secondary" size="sm" onClick={() => {
              setShowBatchRunChoiceModal(false);
              void queueFullRender({ mode: "tts_only", forceText: false, forceTts: false });
            }}>Tạo giọng</Button>
          </div>
          <div className="render-choice-row">
            <span className="render-choice-label">Chỉ dựng video</span>
            <span className="render-choice-description">Dùng giọng đã có, không gọi AI hoặc TTS</span>
            <Button variant="secondary" size="sm" onClick={() => {
              setShowBatchRunChoiceModal(false);
              void queueFullRender({ mode: "render_only", forceText: false, forceTts: false });
            }}>Dựng video</Button>
          </div>
        </div>

        <div className="modal-footer">
          <Button variant="ghost" size="sm" onClick={() => setShowBatchRunChoiceModal(false)}>
            Hủy
          </Button>
        </div>
      </Modal>

      {/* Modal Step 1: Resume or Fresh Run (Render Video) */}
      <Modal
        open={renderChoiceStep === "resume_or_fresh"}
        onClose={() => setRenderChoiceStep(null)}
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="render-choice-title-step1"
      >
        <div className="modal-header">
          <h2 id="render-choice-title-step1">
            Dựng video
          </h2>
          <button
            type="button"
            className="close-btn modal-close"
            onClick={() => setRenderChoiceStep(null)}
            aria-label="Đóng"
          >
            <X size={16} weight="bold" />
          </button>
        </div>
        <div className="modal-body">
          <p className="render-choice-lead">
            Dự án đã có kịch bản hoặc âm thanh.
            Chạy tiếp phần còn thiếu hay chạy mới từ đầu?
          </p>
        </div>
        <div className="modal-footer is-stacked">
          <Button
            variant="primary"
            onClick={handleResumeChoice}
          >
            Chạy tiếp
          </Button>
          <Button
            variant="secondary"
            onClick={handleFreshChoice}
          >
            Chạy mới
          </Button>
          <Button
            variant="ghost"
            onClick={() => setRenderChoiceStep(null)}
          >
            Hủy
          </Button>
        </div>
      </Modal>

      {/* Modal Step 2: Fresh Run Scope (Tạo lại từ Text hay từ TTS) */}
      <Modal
        open={renderChoiceStep === "fresh_step_choice"}
        onClose={() => setRenderChoiceStep(null)}
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="render-choice-title-step2"
      >
        <div className="modal-header">
          <h2 id="render-choice-title-step2">
            Phạm vi chạy mới
          </h2>
          <button
            type="button"
            className="close-btn modal-close"
            onClick={() => setRenderChoiceStep(null)}
            aria-label="Đóng"
          >
            <X size={16} weight="bold" />
          </button>
        </div>
        <div className="modal-body">
          <p className="render-choice-lead">
            Chạy lại từ bước nào:
          </p>
        </div>
        <div className="modal-footer is-stacked">
          <Button
            variant="primary"
            onClick={handleFreshFromText}
          >
            Tạo lại cả Text + TTS
          </Button>
          <Button
            variant="secondary"
            onClick={handleFreshFromTts}
          >
            Giữ Text, tạo lại TTS + Video
          </Button>
          <Button
            variant="ghost"
            onClick={() => setRenderChoiceStep("resume_or_fresh")}
          >
            Quay lại
          </Button>
        </div>
      </Modal>

      {/* Render Video Progress Modal */}
      <Modal
        open={renderVideoJob !== null && !isRenderMinimized}
        onClose={() => {
          if (renderVideoJob?.pct === 100 || renderVideoJob?.error) {
            setRenderVideoJob(null);
          } else {
            setIsRenderMinimized(true);
          }
        }}
        shellClassName="render-video-progress-shell"
        panelClassName="modern-popup render-video-progress-modal"
        ariaLabelledBy="render-progress-title"
      >
        <div className="modal-header render-video-progress-header">
          <h2 id="render-progress-title" className="render-video-progress-title">
            {renderVideoJob?.error
              ? "Tác vụ thất bại"
              : renderVideoJob?.pct === 100
                ? renderMode === "tts_only" ? "Tạo giọng hoàn tất" : "Dựng video hoàn tất"
                : renderMode === "tts_only" ? "Đang tạo giọng" : renderMode === "render_only" ? "Đang dựng video" : "Tiến trình dựng video"}
          </h2>
          <div className="render-progress-actions">
            {renderVideoJob?.pct !== 100 && !renderVideoJob?.error ? (
              <button
                type="button"
                className="close-btn modal-close"
                onClick={() => setIsRenderMinimized(true)}
                title="Thu nhỏ xuống góc"
                aria-label="Thu nhỏ"
              >
                <Minus size={16} weight="bold" />
              </button>
            ) : (
              <button
                type="button"
                className="close-btn modal-close"
                onClick={() => setRenderVideoJob(null)}
                title="Đóng"
                aria-label="Đóng"
              >
                <X size={16} weight="bold" />
              </button>
            )}
          </div>
        </div>

        <div className="modal-body render-video-progress-body">
          {renderVideoJob?.error ? (
            <div className="render-video-progress-errbox">
              <p className="render-video-progress-err">
                {renderVideoJob.error}
              </p>
            </div>
          ) : (
            <>
              <div className="render-phase-list">
                {renderMode === "full" && !isResume && <PhaseBar label="1. Lời dẫn AI" pct={textPct} />}
                {renderMode !== "render_only" && <PhaseBar label={renderMode === "full" && !isResume ? "2. Giọng đọc" : "Giọng đọc"} pct={ttsPct} />}
                {renderMode !== "tts_only" && <PhaseBar label={renderMode === "full" && !isResume ? "3. Dựng phân đoạn" : "Dựng phân đoạn"} pct={videoPct} />}
                {renderMode !== "tts_only" && <PhaseBar label={renderMode === "full" && !isResume ? "4. Ghép nối & hậu kỳ" : "Ghép nối & hậu kỳ"} pct={concatPct} />}
              </div>

              <div className="render-progress-status">
                <span>
                  {renderVideoJob?.message
                    ? frameInfoText
                      ? `${frameInfoText} • ${cleanRenderMessage(renderVideoJob.message)}`
                      : renderVideoJob.message
                    : frameInfoText || "Đang xử lý..."}
                </span>
                {etaText && <span className="render-progress-eta">{etaText}</span>}
              </div>

              {renderVideoJob?.pct !== 100 && !renderVideoJob?.error && (
                <div className="render-progress-cancel">
                  <Button
                    variant="danger"
                    size="sm"
                    disabled={stoppingJob}
                    onClick={async () => {
                      if (handleCancelActiveJob) {
                        await handleCancelActiveJob();
                      }
                      setRenderVideoJob(null);
                    }}
                  >
                    {stoppingJob ? "Đang dừng..." : "Dừng tác vụ"}
                  </Button>
                </div>
              )}
            </>
          )}

          {renderVideoJob?.pct === 100 && renderMode === "tts_only" && (
            <div className="render-success-box">
              <span className="render-success-text">Đã tạo giọng đọc xong.</span>
              <div className="render-success-actions">
                <Button variant="primary" size="sm" onClick={() => setRenderVideoJob(null)}>Đóng</Button>
              </div>
            </div>
          )}

          {renderVideoJob?.pct === 100 && renderMode !== "tts_only" && (
            <div className="render-success-box">
              <span className="render-success-text">
                Video đã xuất thành công vào thư mục <strong>render/</strong> của dự án.
              </span>
              <div className="render-success-actions">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={async () => {
                    const result = renderVideoJob.detail as any;
                    const path = result?.output_path || result?.absolute_path;
                    if (path) {
                      try {
                        const { invoke } = await import("@tauri-apps/api/core");
                        await invoke("open_in_explorer", { path });
                      } catch (e) {
                        console.error(e);
                      }
                    }
                  }}
                >
                  Mở thư mục video
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => setRenderVideoJob(null)}
                >
                  Đồng ý
                </Button>
              </div>
            </div>
          )}

          {renderVideoJob?.error && (
            <div className="render-progress-cancel">
              <Button
                variant="primary"
                size="sm"
                onClick={() => setRenderVideoJob(null)}
              >
                Đóng
              </Button>
            </div>
          )}
        </div>
      </Modal>

      {/* Floating Mini Widget khi render thu nhỏ */}
      {renderVideoJob !== null && isRenderMinimized && (
        <div
          className="render-mini-widget"
          onClick={() => setIsRenderMinimized(false)}
          title="Bấm để mở rộng bảng tiến trình dựng video"
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              setIsRenderMinimized(false);
            }
          }}
        >
          <span className="render-mini-widget-pulse">▸</span>
          <div className="render-mini-widget-info">
            <div className="render-mini-widget-title">
              <span>Đang dựng: {Math.round(currentPct)}%</span>
            </div>
            <div className="render-mini-widget-sub">
              {etaText || (frameInfoText || renderVideoJob?.message || "Đang xử lý...")}
            </div>
          </div>
          <div
            className="render-mini-widget-actions"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              className="render-mini-btn"
              title="Mở rộng bảng tiến trình"
              aria-label="Mở rộng bảng tiến trình"
              onClick={() => setIsRenderMinimized(false)}
            >
              <ArrowsOutSimple size={14} weight="bold" />
            </button>
            <button
              type="button"
              className="render-mini-btn render-mini-btn--danger"
              title="Dừng tác vụ render"
              aria-label="Dừng tác vụ render"
              disabled={stoppingJob}
              onClick={async () => {
                if (handleCancelActiveJob) {
                  await handleCancelActiveJob();
                }
                setRenderVideoJob(null);
                setIsRenderMinimized(false);
              }}
            >
              <Stop size={14} weight="fill" />
            </button>
          </div>
        </div>
      )}

    </>
  );
}
