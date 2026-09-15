import { useState, useRef, useEffect, useMemo } from "react";
import { X, Minus, ArrowsOutSimple, Stop } from "@phosphor-icons/react";

import { Button, ConfirmModal, Modal, iconSize, iconWeight } from "../../components/ui";
import { getBackendUrl } from "../../api/client";
import { withLocalApiToken } from "../../api/localApiAuth";
import { StoryMemoryModal } from "../../features/storyMemory/StoryMemoryModal";
import type { Frame, AISettings, AIModelRoles, NarrationCallSite } from "./editorTypes";
import type { RenderProfile } from "../../features/render/RenderProfileTypes";
import { EditorUnifiedSettingsModal } from "./EditorUnifiedSettingsModal";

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
  queueFullRender: (options?: { forceText?: boolean; forceTts?: boolean; startFrameIndex?: number; profile?: import("../../features/render/RenderProfileTypes").RenderProfile; exportCapcut?: boolean }) => Promise<void>;
  handleCancelActiveJob?: () => Promise<void>;
  stoppingJob?: boolean;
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
  const h = mini ? 7 : 12;
  const r = h / 2;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: bold ? "13px" : "12px", fontWeight: bold ? 600 : 400 }}>
        <span style={{ opacity: pct > 0 ? 1 : 0.5 }}>{label}</span>
        <span>{pct > 0 && pct < 10 ? (pct < 0.1 ? "0.1" : pct.toFixed(1)) : Math.round(pct)}%</span>
      </div>
      <progress
        className={mini ? "render-video-progress-bar-mini" : "render-video-progress-bar"}
        style={{ width: "100%", height: `${h}px`, borderRadius: `${r}px`, overflow: "hidden" }}
        max={100}
        value={pct}
      />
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
  } = props;

  const [renderChoiceStep, setRenderChoiceStep] = useState<"resume_or_fresh" | "fresh_step_choice" | null>(null);
  const [pendingProfile, setPendingProfile] = useState<any>(null);
  const [pendingExportCapCut, setPendingExportCapCut] = useState(false);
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
      exportCapcut: pendingExportCapCut,
    });
  };

  const handleInstantCapCut = () => {
    setRenderChoiceStep(null);
    void queueFullRender({
      forceText: false,
      forceTts: false,
      startFrameIndex: 0,
      profile: pendingProfile ?? undefined,
      exportCapcut: true,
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
      exportCapcut: pendingExportCapCut,
    });
  };

  const handleFreshFromTts = () => {
    setRenderChoiceStep(null);
    void queueFullRender({
      forceText: false,
      forceTts: true,
      startFrameIndex: 0,
      profile: pendingProfile ?? undefined,
      exportCapcut: pendingExportCapCut,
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
  if (renderStartedAtRef.current && currentPct > 2 && currentPct < 99) {
    const elapsed = (Date.now() - renderStartedAtRef.current) / 1000;
    const remaining = elapsed / (currentPct / 100) - elapsed;
    if (remaining > 5) {
      const mins = Math.floor(remaining / 60);
      const secs = Math.floor(remaining % 60);
      etaText = mins > 0 ? `~${mins} phút ${secs}s còn lại` : `~${secs}s còn lại`;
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
      <StoryMemoryModal
        open={showStoryMemoryModal}
        onClose={() => setShowStoryMemoryModal(false)}
        useCurrentProject
      />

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
        onRenderStarted={(profile: RenderProfile, options?: { exportCapcut?: boolean }) => {
          setShowRenderSettingsModal(false);
          closeAISettingsModal();
          const isCapcut = options?.exportCapcut ?? false;
          setPendingExportCapCut(isCapcut);
          if (!hasAnyFrameText) {
            setPendingProfile(null);
            setRenderChoiceStep(null);
            void queueFullRender({
              forceText: true,
              forceTts: true,
              startFrameIndex: 0,
              profile,
              exportCapcut: isCapcut,
            });
            return;
          }
          setPendingProfile(profile);
          setRenderChoiceStep("resume_or_fresh");
        }}
      />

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
        panelClassName="modern-popup"
        ariaLabelledBy="batch-run-choice-title"
      >
        <div className="modal-header" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "12px", paddingBottom: "8px", borderBottom: "1px solid var(--border-subtle)" }}>
          <h2 id="batch-run-choice-title" style={{ margin: 0, fontSize: "15px", fontWeight: 600, color: "var(--text-primary)" }}>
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

        <div className="modal-body" style={{ display: "flex", flexDirection: "column", gap: "10px", padding: 0 }}>
          {/* Lựa chọn 1: Chỉ tạo text */}
          <div
            style={{
              padding: "10px 12px",
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-default)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "10px",
            }}
          >
            <span style={{ fontSize: "13px", fontWeight: 600, color: "var(--text-primary)" }}>
              ✦ Tạo Text Narration
            </span>
            <div style={{ display: "flex", gap: "6px" }}>
              {continueReviewStartIndex !== null ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => runBatchFromChoice({ continueReview: true, force: false })}
                >
                  Chạy tiếp (#{continueReviewStartIndex + 1})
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
          <div
            style={{
              padding: "10px 12px",
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-default)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "10px",
            }}
          >
            <span style={{ fontSize: "13px", fontWeight: 600, color: "var(--text-primary)" }}>
              🎥 Dựng Video Hoàn Chỉnh (Native)
            </span>
            <Button
              variant="primary"
              size="sm"
              onClick={() => {
                setShowBatchRunChoiceModal(false);
                setPendingExportCapCut(false);
                if (!hasAnyFrameText) {
                  setPendingProfile(null);
                  setRenderChoiceStep(null);
                  void queueFullRender({
                    forceText: true,
                    forceTts: true,
                    startFrameIndex: 0,
                    exportCapcut: false,
                  });
                  return;
                }
                setPendingProfile(null);
                setRenderChoiceStep("resume_or_fresh");
              }}
            >
              Dựng video ngay
            </Button>
          </div>

          {/* Lựa chọn 3: Dựng bằng CapCut */}
          <div
            style={{
              padding: "10px 12px",
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid #10b98155",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "10px",
            }}
          >
            <div style={{ display: "flex", flexDirection: "column", gap: "2px" }}>
              <span style={{ fontSize: "13px", fontWeight: 600, color: "#10b981" }}>
                🎬 Dựng bằng CapCut
              </span>
              <span style={{ fontSize: "11px", color: "var(--text-secondary)" }}>
                Tạo Text + TTS rồi mở project trong CapCut để preview & render
              </span>
            </div>
            <Button
              variant="secondary"
              size="sm"
              style={{ borderColor: "#10b981", color: "#10b981", fontWeight: 600 }}
              onClick={() => {
                setShowBatchRunChoiceModal(false);
                setPendingExportCapCut(true);
                if (!hasAnyFrameText) {
                  setPendingProfile(null);
                  setRenderChoiceStep(null);
                  void queueFullRender({
                    forceText: true,
                    forceTts: true,
                    startFrameIndex: 0,
                    exportCapcut: true,
                  });
                  return;
                }
                setPendingProfile(null);
                setRenderChoiceStep("resume_or_fresh");
              }}
            >
              Dựng CapCut
            </Button>
          </div>
        </div>

        <div className="modal-footer" style={{ marginTop: "12px", paddingTop: "8px", borderTop: "1px solid var(--border-subtle)", display: "flex", justifyContent: "flex-end" }}>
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
        <div className="modal-header" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", paddingBottom: "10px", borderBottom: "1px solid var(--border-subtle)" }}>
          <h2 id="render-choice-title-step1" style={{ margin: 0, fontSize: "16px", fontWeight: 600 }}>
            {pendingExportCapCut ? "Lựa chọn chế độ dựng CapCut" : "Lựa chọn chế độ dựng Video"}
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
        <div className="modal-body" style={{ padding: "16px 0", lineHeight: 1.6 }}>
          <p style={{ margin: 0, fontSize: "13px", color: "var(--text-secondary)" }}>
            Dự án này đã có một số dữ liệu kịch bản (Text) hoặc âm thanh (TTS).
            <br />
            {pendingExportCapCut ? (
              <>Bạn muốn <strong>Chạy tiếp</strong> phần còn thiếu rồi đóng gói CapCut, hay <strong>Chạy mới hoàn toàn</strong> từ đầu?</>
            ) : (
              <>Bạn muốn <strong>Chạy tiếp (Resume)</strong> phần còn thiếu hay <strong>Chạy mới hoàn toàn (Fresh Run)</strong> từ đầu?</>
            )}
          </p>
        </div>
        <div className="modal-footer" style={{ display: "flex", flexDirection: "column", gap: "8px", width: "100%", borderTop: "1px solid var(--border-subtle)", paddingTop: "12px" }}>
          {pendingExportCapCut && hasAllFramesTextAndAudio && (
            <Button
              variant="primary"
              onClick={handleInstantCapCut}
              style={{ width: "100%", justifyContent: "center", background: "#10b981", borderColor: "#10b981" }}
            >
              ⚡ Xuất ngay sang CapCut (Đã có đủ Text & TTS)
            </Button>
          )}
          <Button
            variant={pendingExportCapCut && hasAllFramesTextAndAudio ? "secondary" : "primary"}
            onClick={handleResumeChoice}
            style={{ width: "100%", justifyContent: "center" }}
          >
            {pendingExportCapCut ? "Chạy tiếp (Bỏ qua frame đã xong TTS rồi xuất CapCut)" : "Chạy tiếp (Bỏ qua frame đã xong TTS)"}
          </Button>
          <Button
            variant="secondary"
            onClick={handleFreshChoice}
            style={{ width: "100%", justifyContent: "center" }}
          >
            {pendingExportCapCut ? "Chạy mới hoàn toàn (Tạo lại rồi xuất CapCut)" : "Chạy mới hoàn toàn (Fresh Run)"}
          </Button>
          <Button
            variant="ghost"
            onClick={() => setRenderChoiceStep(null)}
            style={{ width: "100%", justifyContent: "center" }}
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
        <div className="modal-header" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", paddingBottom: "10px", borderBottom: "1px solid var(--border-subtle)" }}>
          <h2 id="render-choice-title-step2" style={{ margin: 0, fontSize: "16px", fontWeight: 600 }}>
            Phạm vi Chạy mới (Fresh Run)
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
        <div className="modal-body" style={{ padding: "16px 0", lineHeight: 1.6 }}>
          <p style={{ margin: 0, fontSize: "13px", color: "var(--text-secondary)" }}>
            Bạn muốn chạy lại từ bước nào:
          </p>
        </div>
        <div className="modal-footer" style={{ display: "flex", flexDirection: "column", gap: "8px", width: "100%", borderTop: "1px solid var(--border-subtle)", paddingTop: "12px" }}>
          <Button
            variant="primary"
            onClick={handleFreshFromText}
            style={{ width: "100%", justifyContent: "center" }}
          >
            Chạy mới từ đầu (Tạo lại cả Text + TTS)
          </Button>
          <Button
            variant="secondary"
            onClick={handleFreshFromTts}
            style={{ width: "100%", justifyContent: "center" }}
          >
            Giữ nguyên Text cũ (Chỉ tạo lại TTS + Video)
          </Button>
          <Button
            variant="ghost"
            onClick={() => setRenderChoiceStep("resume_or_fresh")}
            style={{ width: "100%", justifyContent: "center" }}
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
        <div className="modal-header render-video-progress-header" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "12px", paddingBottom: "8px", borderBottom: "1px solid var(--border-subtle)" }}>
          <h2 id="render-progress-title" className="render-video-progress-title" style={{ margin: 0, fontSize: "15px", fontWeight: 600, color: "var(--text-primary)" }}>
            {renderVideoJob?.error
              ? (pendingExportCapCut ? "❌ Dựng CapCut thất bại" : "❌ Render thất bại")
              : renderVideoJob?.pct === 100
              ? (pendingExportCapCut || (renderVideoJob.detail as any)?.capcut_exported ? "🎬 Dự án CapCut đã sẵn sàng!" : "🎉 Dựng video hoàn tất!")
              : (pendingExportCapCut ? "🎬 Tiến trình dựng CapCut" : "🎬 Tiến trình dựng Video")}
          </h2>
          <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
            {renderVideoJob?.pct !== 100 && !renderVideoJob?.error && (
              <button
                type="button"
                className="close-btn modal-close"
                onClick={() => setIsRenderMinimized(true)}
                title="Thu nhỏ xuống góc (Chạy ngầm để dùng công cụ khác)"
                aria-label="Thu nhỏ"
              >
                <Minus size={16} weight="bold" />
              </button>
            )}
            <button
              type="button"
              className="close-btn modal-close"
              onClick={() => {
                if (renderVideoJob?.pct === 100 || renderVideoJob?.error) {
                  setRenderVideoJob(null);
                } else {
                  setIsRenderMinimized(true);
                }
              }}
              title={renderVideoJob?.pct === 100 || renderVideoJob?.error ? "Đóng" : "Ẩn xuống góc (Tiếp tục chạy ngầm)"}
              aria-label="Đóng hoặc ẩn"
            >
              <X size={16} weight="bold" />
            </button>
          </div>
        </div>

        <div className="modal-body render-video-progress-body" style={{ display: "flex", flexDirection: "column", gap: "12px", padding: 0 }}>
          {renderVideoJob?.error ? (
            <div style={{ padding: "10px 12px", background: "rgba(255, 60, 60, 0.1)", border: "1px solid #ff4d4f", borderRadius: "var(--radius-md)" }}>
              <p className="render-video-progress-err" style={{ color: "#ff4d4f", fontSize: "13px", margin: 0, lineHeight: 1.5 }}>
                {renderVideoJob.error}
              </p>
            </div>
          ) : (
            <>
              <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                {pendingExportCapCut ? (
                  <>
                    {!isResume && <PhaseBar label="1. Lời dẫn AI (Narration)" pct={textPct} />}
                    <PhaseBar label={!isResume ? "2. Giọng đọc (TTS)" : "1. Giọng đọc (TTS)"} pct={ttsPct} />
                    <PhaseBar label={!isResume ? "3. Đóng gói dự án CapCut" : "2. Đóng gói dự án CapCut"} pct={renderVideoJob?.pct === 100 ? 100 : (ttsPct >= 100 ? 60 : 0)} />
                  </>
                ) : (
                  <>
                    {!isResume && <PhaseBar label="1. Lời dẫn AI (Narration)" pct={textPct} />}
                    <PhaseBar label={!isResume ? "2. Giọng đọc (TTS)" : "1. Giọng đọc (TTS)"} pct={ttsPct} />
                    <PhaseBar label={!isResume ? "3. Dựng phân đoạn (Ken Burns)" : "2. Dựng phân đoạn (Ken Burns)"} pct={videoPct} />
                    <PhaseBar label={!isResume ? "4. Ghép nối & Hậu kỳ (Concat/BGM)" : "3. Ghép nối & Hậu kỳ (Concat/BGM)"} pct={concatPct} />
                  </>
                )}
              </div>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: "12px", color: "var(--text-secondary)", marginTop: "4px" }}>
                <span>{renderVideoJob?.message ? (frameInfoText ? `${frameInfoText} • ${renderVideoJob.message}` : renderVideoJob.message) : (frameInfoText || "Đang xử lý...")}</span>
                {etaText && <span style={{ color: "var(--accent-primary)", fontWeight: 600 }}>{etaText}</span>}
              </div>

              {renderVideoJob?.pct !== 100 && !renderVideoJob?.error && (
                <div style={{ display: "flex", justifyContent: "flex-end", marginTop: "8px" }}>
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

          {renderVideoJob?.pct === 100 && (
            <div style={{ display: "flex", flexDirection: "column", gap: "8px", marginTop: "8px", padding: "10px 12px", background: "var(--bg-elevated)", border: "1px solid var(--border-default)", borderRadius: "var(--radius-md)" }}>
              {(renderVideoJob.detail as any)?.capcut_exported ? (
                <>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                    <span style={{ fontSize: "18px" }}>🎬</span>
                    <span style={{ fontSize: "13px", fontWeight: 600, color: "#10b981" }}>
                      Đã tạo xong dự án CapCut: {(renderVideoJob.detail as any)?.capcut_result?.draft_name || "Dự án mới"}
                    </span>
                  </div>
                  <div style={{ fontSize: "12px", color: "var(--text-secondary)", lineHeight: 1.5 }}>
                    Dự án đã sẵn sàng với <strong>{(renderVideoJob.detail as any)?.capcut_result?.total_scenes || frames.length} phân cảnh</strong> (hình ảnh, âm thanh TTS, phụ đề) và thời lượng <strong>{Math.round((renderVideoJob.detail as any)?.capcut_result?.total_duration_sec || 0)}s</strong>.
                    <br />
                    Bạn có muốn mở CapCut để xem trước, biên tập và render không?
                  </div>
                  <div style={{ display: "flex", justifyContent: "flex-end", gap: "8px", marginTop: "6px" }}>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={async () => {
                        const folder = (renderVideoJob.detail as any)?.capcut_result?.draft_folder;
                        if (folder) {
                          try {
                            const { invoke } = await import("@tauri-apps/api/core");
                            await invoke("open_in_explorer", { path: folder });
                          } catch (e) {
                            console.error(e);
                          }
                        }
                      }}
                    >
                      Mở thư mục Draft
                    </Button>
                    <Button
                      variant="primary"
                      size="sm"
                      style={{ background: "#10b981", borderColor: "#10b981", color: "#fff", fontWeight: 600 }}
                      onClick={async () => {
                        try {
                          const { invoke } = await import("@tauri-apps/api/core");
                          await invoke("open_capcut_app");
                        } catch (e) {
                          console.error("Không mở được CapCut:", e);
                        }
                        setRenderVideoJob(null);
                      }}
                    >
                      Mở CapCut ngay
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setRenderVideoJob(null)}
                    >
                      Để sau
                    </Button>
                  </div>
                </>
              ) : (
                <>
                  <span style={{ fontSize: "13px", color: "var(--text-primary)" }}>
                    Video đã xuất thành công vào thư mục <strong>render/</strong> của dự án.
                  </span>
                  <div style={{ display: "flex", justifyContent: "flex-end", gap: "8px", marginTop: "4px" }}>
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
                      Đồng ý (OK)
                    </Button>
                  </div>
                </>
              )}
            </div>
          )}

          {renderVideoJob?.error && (
            <div style={{ display: "flex", justifyContent: "flex-end", marginTop: "8px" }}>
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
          <span className="render-mini-widget-pulse" style={{ fontSize: "16px" }}>🎬</span>
          <div className="render-mini-widget-info">
            <div className="render-mini-widget-title">
              <span>Đang dựng: {Math.round(currentPct)}%</span>
            </div>
            <div className="render-mini-widget-sub">
              {etaText ? `Còn ~${etaText}` : (frameInfoText || renderVideoJob?.message || "Đang xử lý...")}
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
