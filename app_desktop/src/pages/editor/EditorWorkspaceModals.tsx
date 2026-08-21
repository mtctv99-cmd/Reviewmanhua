import { useState, useRef, useEffect } from "react";
import { X } from "@phosphor-icons/react";

import { Button, ConfirmModal, Modal, iconSize, iconWeight } from "../../components/ui";
import { getBackendUrl } from "../../api/client";
import { RenderSettingsModal } from "../../features/render/RenderSettingsModal";
import { StoryMemoryModal } from "../../features/storyMemory/StoryMemoryModal";
import type {
  Frame,
  AISettings,
  AIModelRoles,
  NarrationCallSite,
} from "./editorTypes";
import { EditorAISettingsModal } from "./EditorAISettingsModal";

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
  providerModels?: Record<string, string[]>;
  testingProviderId?: string | null;
  loadingProviderId?: string | null;
  aiSettingsLoading: boolean;
  aiSettingsSaving: boolean;
  modelsLoading: boolean;
  engineMode: import("./useEditorAISettings").EngineMode;
  handleEngineModeChange: (mode: import("./useEditorAISettings").EngineMode) => void;
  handleProviderFieldChange: (field: keyof AISettings, value: string) => void;
  handleAIModelFieldChange: (field: keyof AIModelRoles, value: string) => void;
  handleCallProfileModelChange: (site: NarrationCallSite, value: string) => void;
  handleCallProfileProviderChange?: (site: NarrationCallSite, providerId: string) => void;
  handleCallProfileFallbackProvidersChange?: (site: NarrationCallSite, fallbackProviders: string[]) => void;
  handleAddProvider?: () => void;
  handleUpdateProvider?: (id: string, patch: Partial<import("./editorTypes").AIProviderConfig>) => void;
  handleRemoveProvider?: (id: string) => void;
  handleTestProvider?: (provider: import("./editorTypes").AIProviderConfig) => Promise<void>;
  handleLoadProviderModels?: (provider: import("./editorTypes").AIProviderConfig) => Promise<void>;
  handleLoadModels: () => Promise<void>;
  handleSaveAll: () => Promise<void>;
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
  queueFullRender: (options?: { forceText?: boolean; forceTts?: boolean; startFrameIndex?: number; profile?: import("../../features/render/RenderProfileTypes").RenderProfile }) => Promise<void>;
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
        <span>{Math.round(pct)}%</span>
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
    providerModels,
    testingProviderId,
    loadingProviderId,
    aiSettingsLoading,
    aiSettingsSaving,
    modelsLoading,
    engineMode,
    handleEngineModeChange,
    handleProviderFieldChange,
    handleAIModelFieldChange,
    handleCallProfileModelChange,
    handleCallProfileProviderChange,
    handleCallProfileFallbackProvidersChange,
    handleAddProvider,
    handleUpdateProvider,
    handleRemoveProvider,
    handleTestProvider,
    handleLoadProviderModels,
    handleLoadModels,
    handleSaveAll,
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

  // ETA tracking
  const renderStartedAtRef = useRef<number | null>(null);
  const prevPctRef = useRef<number>(0);

  useEffect(() => {
    if (renderVideoJob === null) {
      renderStartedAtRef.current = null;
      prevPctRef.current = 0;
    } else if (renderStartedAtRef.current === null && (renderVideoJob.pct ?? 0) > 0) {
      renderStartedAtRef.current = Date.now();
      prevPctRef.current = renderVideoJob.pct;
    }
  }, [renderVideoJob]);

  const handleResumeChoice = () => {
    setRenderChoiceStep(null);
    if (!pendingProfile) return;
    void queueFullRender({
      forceText: false,
      forceTts: false,
      startFrameIndex: continueReviewStartIndex ?? 0,
      profile: pendingProfile,
    });
  };

  const handleFreshChoice = () => {
    setRenderChoiceStep("fresh_step_choice");
  };

  const handleFreshFromText = () => {
    setRenderChoiceStep(null);
    if (!pendingProfile) return;
    void queueFullRender({
      forceText: true,
      forceTts: true,
      startFrameIndex: 0,
      profile: pendingProfile,
    });
  };

  const handleFreshFromTts = () => {
    setRenderChoiceStep(null);
    if (!pendingProfile) return;
    void queueFullRender({
      forceText: false,
      forceTts: true,
      startFrameIndex: 0,
      profile: pendingProfile,
    });
  };

  const runBatchFromChoice = (options: { continueReview?: boolean; force?: boolean; startFrameIndex?: number }) => {
    setShowBatchRunChoiceModal(false);
    void queueBatchRun(options);
  };
  const detail = renderVideoJob?.detail;
  const totalFrames = (detail && typeof detail === 'object' && 'text_total' in detail ? (detail as any).text_total : 0) || frames.length || 1;
  const isResume = Boolean(detail?.skip_text);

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

    if (phase === "text") {
      textPct = renderVideoJob?.pct ?? 0;
    } else if (phase === "tts" || phase === "tts_segment") {
      textPct = isResume ? 0 : 100;  // Resume: text bar ẩn (0), Fresh: 100
      const cur = detail.current ?? 0;
      const total = detail.total_frames ?? totalFrames;
      // Fix: khi cur=0 (frame đầu tiên đang xử lý), dùng 0 thay vì fallback về pct cũ
      ttsPct = total > 0 ? (cur / total) * 100 : 0;
      // tts_segment bao gồm cả build segment → dùng ttsPct cho cả video bar
      if (phase === "tts_segment") {
        videoPct = ttsPct;
      }
    } else if (phase === "render_segments") {
      textPct = 100;
      ttsPct = 100;
      videoPct = ((detail.current ?? 0) / totalFrames) * 100;
    } else if (phase === "render_concat" || phase === "subtitle_gen" || phase === "post_processing") {
      textPct = isResume ? 0 : 100;
      ttsPct = 100;
      videoPct = 100;
      const pct = renderVideoJob?.pct ?? 90;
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
    if (cur && total) return `Frame ${cur}/${total}${imgName}`;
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

      <RenderSettingsModal
        open={showRenderSettingsModal}
        onClose={() => setShowRenderSettingsModal(false)}
        frames={frames.map((f) => {
          const asset = f.image ?? f.video_reup ?? null;
          return {
            index: f.index,
            text: f.text,
            imageUrl: asset ? `${getBackendUrl()}/assets/${encodeURIComponent(asset)}` : null,
          };
        })}
        onRenderStarted={(profile) => {
          setShowRenderSettingsModal(false);
          // Project mới (chưa có text nào) -> không hỏi chạy tiếp, chạy thẳng từ đầu
          if (!hasAnyFrameText) {
            setPendingProfile(null);
            setRenderChoiceStep(null);
            void queueFullRender({
              forceText: true,
              forceTts: true,
              startFrameIndex: 0,
              profile,
            });
            return;
          }
          setPendingProfile(profile);
          setRenderChoiceStep("resume_or_fresh");
        }}
      />

      {/* Modal Step 1: Resume or Fresh Run */}
      <Modal
        open={renderChoiceStep === "resume_or_fresh"}
        onClose={() => setRenderChoiceStep(null)}
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="render-choice-title-step1"
      >
        <div className="modal-header">
          <h2 id="render-choice-title-step1">
            Lựa chọn chế độ dựng Video
          </h2>
          <button
            type="button"
            className="close-btn modal-close"
            onClick={() => setRenderChoiceStep(null)}
            aria-label="Đóng"
          >
            <X size={iconSize.md} weight={iconWeight.regular} />
          </button>
        </div>
        <div className="modal-body">
          <p className="confirm-modal-message" style={{ lineHeight: "1.6" }}>
            Dự án này đã có một số dữ liệu kịch bản (Text) hoặc âm thanh (TTS). 
            <br />
            Bạn muốn <strong>Chạy tiếp (Resume)</strong> phần còn thiếu hay muốn <strong>Chạy mới hoàn toàn (Fresh Run)</strong> từ đầu?
          </p>
        </div>
        <div className="modal-footer" style={{ display: "flex", flexDirection: "column", gap: "8px", width: "100%", marginTop: "16px" }}>
          <Button
            variant="primary"
            style={{ width: "100%", justifyContent: "center" }}
            onClick={handleResumeChoice}
          >
            Chạy tiếp (Resume)
          </Button>
          <Button
            variant="secondary"
            style={{ width: "100%", justifyContent: "center" }}
            onClick={handleFreshChoice}
          >
            Chạy mới (Fresh Run)
          </Button>
          <Button variant="ghost" style={{ width: "100%", justifyContent: "center" }} onClick={() => setRenderChoiceStep(null)}>
            Hủy
          </Button>
        </div>
      </Modal>

      {/* Modal Step 2: Fresh Run Step Choice */}
      <Modal
        open={renderChoiceStep === "fresh_step_choice"}
        onClose={() => setRenderChoiceStep("resume_or_fresh")}
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="render-choice-title-step2"
      >
        <div className="modal-header">
          <h2 id="render-choice-title-step2">
            Chạy mới dự án
          </h2>
          <button
            type="button"
            className="close-btn modal-close"
            onClick={() => setRenderChoiceStep("resume_or_fresh")}
            aria-label="Quay lại"
          >
            <X size={iconSize.md} weight={iconWeight.regular} />
          </button>
        </div>
        <div className="modal-body">
          <p className="confirm-modal-message" style={{ lineHeight: "1.6" }}>
            Bạn muốn chạy mới dự án bắt đầu từ khâu nào?
            <br />
            <strong>A. Tạo kịch bản AI (Text):</strong> Sẽ viết lại toàn bộ lời thoại/lời kể từ đầu.
            <br />
            <strong>B. Tạo âm thanh (TTS):</strong> Giữ nguyên văn bản hiện tại, chỉ làm mới giọng đọc và dựng lại video.
          </p>
        </div>
        <div className="modal-footer" style={{ display: "flex", flexDirection: "column", gap: "8px", width: "100%", marginTop: "16px" }}>
          <Button
            variant="primary"
            style={{ width: "100%", justifyContent: "center" }}
            onClick={handleFreshFromText}
          >
            Bắt đầu từ Text (Tạo kịch bản AI)
          </Button>
          <Button
            variant="secondary"
            style={{ width: "100%", justifyContent: "center" }}
            onClick={handleFreshFromTts}
          >
            Bắt đầu từ TTS (Giữ kịch bản)
          </Button>
          <Button variant="ghost" style={{ width: "100%", justifyContent: "center" }} onClick={() => setRenderChoiceStep("resume_or_fresh")}>
            Quay lại
          </Button>
        </div>
      </Modal>

      <Modal
        open={renderVideoJob !== null}
        onClose={() => {
          setRenderVideoJob(null);
          renderVideoJobIdRef.current = null;
        }}
        panelClassName="render-video-progress-modal"
        closeOnBackdropClick={(renderVideoJob?.pct ?? 0) >= 100 || Boolean(renderVideoJob?.error)}
        ariaLabelledBy="render-video-progress-title"
        canClose={() => (renderVideoJob?.pct ?? 0) >= 100 || Boolean(renderVideoJob?.error)}
      >
        <div className="modal-header render-video-progress-header">
          <h2 id="render-video-progress-title" className="render-video-progress-title">
            Đang render video
          </h2>
        </div>
        <div className="modal-body render-video-progress-body">
          {renderVideoJob?.error ? (
            <p className="render-video-progress-err" role="alert">
              {renderVideoJob.error}
            </p>
          ) : null}

          {/* Status message */}
          <p className="render-video-progress-msg" style={{ marginBottom: 2 }}>
            {renderVideoJob?.message ?? "…"}
          </p>

          {/* Frame info + detail */}
          {(frameInfoText || renderVideoDetailText) ? (
            <p className="render-video-progress-msg" style={{ fontSize: "12px", opacity: 0.75, marginTop: 2 }}>
              {frameInfoText ? <span style={{ marginRight: 8 }}>{frameInfoText}</span> : null}
              {renderVideoDetailText || null}
            </p>
          ) : null}

          {/* Phase bars */}
          <div className="render-mini-progress-bars" style={{ display: "flex", flexDirection: "column", gap: "10px", margin: "16px 0 12px", padding: "0 2px" }}>
            {/* Text phase — ẩn khi Resume */}
            {!isResume && (
              <PhaseBar label="1. Tạo lời dẫn (AI)" pct={textPct} mini />
            )}
            <PhaseBar
              label={isResume ? "1. Âm thanh (TTS)" : "2. Âm thanh (TTS)"}
              pct={ttsPct}
              mini
            />
            <PhaseBar
              label={isResume ? "2. Dựng phân đoạn (Video)" : "3. Dựng phân đoạn (Video)"}
              pct={videoPct}
              mini
            />

            <hr style={{ border: "none", borderTop: "1px solid rgba(255,255,255,0.12)", margin: "4px 0" }} />

            <PhaseBar
              label={isResume ? "3. Ghép nối & Hậu kỳ" : "4. Ghép nối & Hậu kỳ"}
              pct={concatPct}
              bold
            />
          </div>

          {/* Footer: tổng % + ETA + nút hủy */}
          <div className="render-video-progress-footer" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "8px" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
              <p className="render-video-progress-pct" style={{ margin: 0 }}>
                {Math.round(renderVideoJob?.pct ?? 0)}%
              </p>
              {etaText ? (
                <span style={{ fontSize: "11px", opacity: 0.6 }}>{etaText}</span>
              ) : null}
            </div>
            {handleCancelActiveJob && (renderVideoJob?.pct ?? 0) < 100 && !renderVideoJob?.error && (
              <Button
                variant="secondary"
                size="sm"
                disabled={stoppingJob}
                onClick={() => void handleCancelActiveJob()}
              >
                {stoppingJob ? "Đang hủy…" : "Hủy Render"}
              </Button>
            )}
          </div>
        </div>
      </Modal>

      <EditorAISettingsModal
        open={showAISettingsModal}
        onClose={closeAISettingsModal}
        aiSettings={aiSettings}
        availableModels={availableModels}
        providerModels={providerModels}
        testingProviderId={testingProviderId}
        loadingProviderId={loadingProviderId}
        aiSettingsLoading={aiSettingsLoading}
        aiSettingsSaving={aiSettingsSaving}
        modelsLoading={modelsLoading}
        engineMode={engineMode}
        onEngineModeChange={handleEngineModeChange}
        onProviderFieldChange={handleProviderFieldChange}
        onModelFieldChange={handleAIModelFieldChange}
        onCallProfileModelChange={handleCallProfileModelChange}
        onCallProfileProviderChange={handleCallProfileProviderChange}
        onCallProfileFallbackProvidersChange={handleCallProfileFallbackProvidersChange}
        onAddProvider={handleAddProvider}
        onUpdateProvider={handleUpdateProvider}
        onRemoveProvider={handleRemoveProvider}
        onTestProvider={handleTestProvider}
        onLoadProviderModels={handleLoadProviderModels}
        onLoadModels={handleLoadModels}
        onSaveAll={handleSaveAll}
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
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="batch-run-choice-title"
      >
        <div className="modal-header">
          <h2 id="batch-run-choice-title">
            Project đã có dữ liệu
          </h2>
          <button
            type="button"
            className="close-btn modal-close"
            onClick={() => setShowBatchRunChoiceModal(false)}
            aria-label="Đóng"
          >
            <X size={iconSize.md} weight={iconWeight.regular} />
          </button>
        </div>
        <div className="modal-body">
          <p className="confirm-modal-message">Dự án này đã có văn bản (text) ở một hoặc nhiều khung (frame).</p>
          <p className="confirm-modal-message">
            {continueReviewStartIndex !== null
              ? `Bạn muốn chạy tiếp để tạo text cho các khung còn trống (từ khung ${continueReviewStartIndex + 1}), hay tạo lại văn bản từ đầu (ghi đè văn bản cũ)?`
              : "Tất cả các khung đều đã có văn bản. Bạn chỉ có thể chạy lại từ đầu (ghi đè)."}
          </p>
        </div>
        <div className="modal-footer">
          <Button variant="ghost" onClick={() => setShowBatchRunChoiceModal(false)}>
            Hủy
          </Button>
          {continueReviewStartIndex !== null ? (
            <Button
              variant="secondary"
              onClick={() => runBatchFromChoice({ continueReview: true, force: false })}
            >
              Chạy tiếp
            </Button>
          ) : null}
          <Button variant="primary" onClick={() => runBatchFromChoice({ force: true, startFrameIndex: 0 })}>
            Chạy lại từ đầu
          </Button>
        </div>
      </Modal>
    </>
  );
}
