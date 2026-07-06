import { useState } from "react";
import { X } from "@phosphor-icons/react";

import { Button, ConfirmModal, Modal, iconSize, iconWeight } from "../../components/ui";
import { getBackendUrl } from "../../api/client";
import { RenderSettingsModal } from "../../features/render/RenderSettingsModal";
import { StoryMemoryModal } from "../../features/storyMemory/StoryMemoryModal";
import type {
  Frame,
  AISettings,
  AIModelRoles,
  CopilotAccount,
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
};

type RenderVideoJobState = {
  pct: number;
  message: string;
  detail?: RenderVideoProgressDetail | null;
  error?: string | null;
};

type EditorWorkspaceModalsProps = {
  showStoryMemoryModal: boolean;
  setShowStoryMemoryModal: React.Dispatch<React.SetStateAction<boolean>>;
  showRenderSettingsModal: boolean;
  setShowRenderSettingsModal: React.Dispatch<React.SetStateAction<boolean>>;
  frames: Frame[];
  refreshWorkspaceState: (forceFresh?: boolean, clearDrafts?: boolean) => Promise<void>;
  canRenderVideo: boolean;
  handleRenderVideo: (profile?: import("../../features/render/RenderProfileTypes").RenderProfile & { force_tts?: boolean }) => Promise<void>;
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
  handleCallProfileModelChange: (site: NarrationCallSite, value: string) => void;
  handleLoadModels: () => Promise<void>;
  handleSaveAll: () => Promise<void>;
  copilotAccounts: CopilotAccount[];
  copilotAccountsLoading: boolean;
  copilotAccountsSaving: boolean;
  handleAddCopilotAccount: () => void;
  handleUpdateCopilotAccount: (
    id: string,
    patch: Partial<Pick<CopilotAccount, "label" | "email" | "password">>,
  ) => void;
  handleRemoveCopilotAccount: (id: string) => void;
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
  batchRunChoiceAutoRender: boolean;
  continueReviewStartIndex: number | null;
  queueBatchRun: (options?: {
    continueReview?: boolean;
    force?: boolean;
    startFrameIndex?: number;
    renderAfterComplete?: boolean;
  }) => Promise<void>;
  queueFullRender: (options?: { forceText?: boolean; startFrameIndex?: number; profile?: import("../../features/render/RenderProfileTypes").RenderProfile }) => Promise<void>;
  handleCancelActiveJob?: () => Promise<void>;
  stoppingJob?: boolean;
  renderChoice: {
    profile?: import("../../features/render/RenderProfileTypes").RenderProfile;
    type: "stale_audio" | "missing_audio" | "all_audio_matching";
  } | null;
  setRenderChoice: React.Dispatch<React.SetStateAction<{
    profile?: import("../../features/render/RenderProfileTypes").RenderProfile;
    type: "stale_audio" | "missing_audio" | "all_audio_matching";
  } | null>>;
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
    refreshWorkspaceState,
    canRenderVideo,
    handleRenderVideo,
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
    handleCallProfileModelChange,
    handleLoadModels,
    handleSaveAll,
    copilotAccounts,
    copilotAccountsLoading,
    copilotAccountsSaving,
    handleAddCopilotAccount,
    handleUpdateCopilotAccount,
    handleRemoveCopilotAccount,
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
    batchRunChoiceAutoRender,
    continueReviewStartIndex,
    queueBatchRun,
    queueFullRender,
    handleCancelActiveJob,
    stoppingJob,
    renderChoice,
    setRenderChoice,
  } = props;

  const [renderChoiceStep, setRenderChoiceStep] = useState<"resume_or_fresh" | "fresh_step_choice" | null>(null);
  const [pendingProfile, setPendingProfile] = useState<any>(null);

  const handleResumeChoice = () => {
    setRenderChoiceStep(null);
    if (!pendingProfile) return;

    const firstEmptyTextIndex = frames.findIndex(
      (f) => !(f.text ?? "").trim() && !(f.pipeline_state?.narration_text ?? "").trim()
    );

    if (firstEmptyTextIndex !== -1) {
      void queueFullRender({
        forceText: false,
        startFrameIndex: firstEmptyTextIndex,
        profile: pendingProfile,
      });
    } else {
      const anyStale = frames.some((f) => f.sync_status?.audio_stale);
      const anyMissing = frames.some((f) => f.sync_status?.audio_missing || (f.text && !f.sync_status?.has_audio));
      if (anyStale || anyMissing) {
        void handleRenderVideo({ ...pendingProfile, force_tts: false } as any);
      } else {
        void handleRenderVideo(pendingProfile);
      }
    }
  };

  const handleFreshChoice = () => {
    setRenderChoiceStep("fresh_step_choice");
  };

  const handleFreshFromText = () => {
    setRenderChoiceStep(null);
    if (!pendingProfile) return;
    void queueFullRender({
      forceText: true,
      startFrameIndex: 0,
      profile: pendingProfile,
    });
  };

  const handleFreshFromTts = () => {
    setRenderChoiceStep(null);
    if (!pendingProfile) return;
    void handleRenderVideo({
      ...pendingProfile,
      force_tts: true,
    } as any);
  };

  

  const runBatchFromChoice = (options: { continueReview?: boolean; force?: boolean; startFrameIndex?: number }) => {
    setShowBatchRunChoiceModal(false);
    if (batchRunChoiceAutoRender) {
      void queueFullRender({
        forceText: options.force ?? false,
        startFrameIndex: options.continueReview ? (continueReviewStartIndex ?? 0) : (options.startFrameIndex ?? 0),
      });
      return;
    }
    void queueBatchRun(options);
  };
  const detail = renderVideoJob?.detail;
  const totalFrames = (detail && typeof detail === 'object' && 'text_total' in detail ? (detail as any).text_total : 0) || frames.length || 1;

  let textPct = 0;
  if (detail && typeof detail === 'object' && 'text_done' in detail) {
    textPct = ((detail as any).text_done / totalFrames) * 100;
  } else if (renderVideoJob?.pct !== undefined) {
    textPct = (detail as any)?.phase === "text" ? renderVideoJob.pct : 100;
  }
  if (detail && typeof detail === 'object' && (detail as any).phase && (detail as any).phase !== "text" && (detail as any).phase !== "text_pipelined") {
    textPct = 100;
  }
  textPct = Math.min(100, Math.max(0, textPct));

  let ttsPct = 0;
  if (detail && typeof detail === 'object' && (detail as any).phase === "tts") {
    const reused = (detail as any).reused_existing ?? 0;
    const gen = (detail as any).generated ?? 0;
    const sk = (detail as any).skipped ?? 0;
    ttsPct = ((reused + gen + sk) / totalFrames) * 100;
  } else if (detail && typeof detail === 'object' && 'tts_done' in detail) {
    ttsPct = ((detail as any).tts_done / totalFrames) * 100;
  }
  if (detail && typeof detail === 'object' && (detail as any).phase && !["text", "text_pipelined", "tts"].includes((detail as any).phase)) {
    ttsPct = 100;
  }
  ttsPct = Math.min(100, Math.max(0, ttsPct));

  let videoPct = 0;
  if (detail && typeof detail === 'object' && (detail as any).phase === "render_segments") {
    const curSeg = (detail as any).current ?? 0;
    videoPct = (curSeg / totalFrames) * 100;
  } else if (detail && typeof detail === 'object' && 'video_done' in detail) {
    videoPct = ((detail as any).video_done / totalFrames) * 100;
  }
  if (detail && typeof detail === 'object' && (detail as any).phase && !["text", "text_pipelined", "tts", "render_segments"].includes((detail as any).phase)) {
    videoPct = 100;
  }
  videoPct = Math.min(100, Math.max(0, videoPct));

  let concatPct = 0;
  if (detail && typeof detail === 'object') {
    const ph = (detail as any).phase;
    if (ph === "render_concat") {
      concatPct = 30;
    } else if (ph === "subtitle_gen") {
      concatPct = 60;
    } else if (ph === "post_processing") {
      concatPct = 90;
    } else if (ph === "completed") {
      concatPct = 100;
    }
  }
  if (renderVideoJob?.pct === 100) {
    concatPct = 100;
  }
  concatPct = Math.min(100, Math.max(0, concatPct));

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
        canRender={canRenderVideo}
        onRenderStarted={(profile) => {
          setPendingProfile(profile);
          setRenderChoiceStep("resume_or_fresh");
          setShowRenderSettingsModal(false);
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
          <p className="render-video-progress-msg">{renderVideoJob?.message ?? "…"}</p>
          {renderVideoDetailText ? (
            <p className="render-video-progress-msg">
              {renderVideoDetailText}
            </p>
          ) : null}
          <div className="render-mini-progress-bars" style={{ display: "flex", flexDirection: "column", gap: "12px", margin: "20px 0", padding: "0 4px" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: "13px" }}>
                <span>1. Tạo lời dẫn (Text)</span>
                <span>{Math.round(textPct)}%</span>
              </div>
              <progress
                className="render-video-progress-bar-mini"
                style={{ width: "100%", height: "8px", borderRadius: "4px", overflow: "hidden" }}
                max={100}
                value={textPct}
              />
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: "13px" }}>
                <span>2. Chuyển giọng đọc (TTS)</span>
                <span>{Math.round(ttsPct)}%</span>
              </div>
              <progress
                className="render-video-progress-bar-mini"
                style={{ width: "100%", height: "8px", borderRadius: "4px", overflow: "hidden" }}
                max={100}
                value={ttsPct}
              />
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: "13px" }}>
                <span>3. Dựng phân đoạn (Video)</span>
                <span>{Math.round(videoPct)}%</span>
              </div>
              <progress
                className="render-video-progress-bar-mini"
                style={{ width: "100%", height: "8px", borderRadius: "4px", overflow: "hidden" }}
                max={100}
                value={videoPct}
              />
            </div>

            <hr style={{ border: "none", borderTop: "1px solid rgba(255, 255, 255, 0.15)", margin: "10px 0" }} />

            <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontWeight: "bold", fontSize: "14px" }}>
                <span>4. Ghép nối & Hậu kỳ (Final Video)</span>
                <span>{Math.round(concatPct)}%</span>
              </div>
              <progress
                className="render-video-progress-bar"
                style={{ width: "100%", height: "14px", borderRadius: "7px", overflow: "hidden" }}
                max={100}
                value={concatPct}
              />
            </div>
          </div>
          <div className="render-video-progress-footer" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "12px" }}>
            <p className="render-video-progress-pct" style={{ margin: 0 }}>{Math.round(renderVideoJob?.pct ?? 0)}%</p>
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
        aiSettingsLoading={aiSettingsLoading}
        aiSettingsSaving={aiSettingsSaving}
        modelsLoading={modelsLoading}
        engineMode={engineMode}
        onEngineModeChange={handleEngineModeChange}
        onProviderFieldChange={handleProviderFieldChange}
        onModelFieldChange={handleAIModelFieldChange}
        onCallProfileModelChange={handleCallProfileModelChange}
        onLoadModels={handleLoadModels}
        onSaveAll={handleSaveAll}
        copilotAccounts={copilotAccounts}
        copilotAccountsLoading={copilotAccountsLoading}
        copilotAccountsSaving={copilotAccountsSaving}
        onAddCopilotAccount={handleAddCopilotAccount}
        onUpdateCopilotAccount={handleUpdateCopilotAccount}
        onRemoveCopilotAccount={handleRemoveCopilotAccount}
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
            {batchRunChoiceAutoRender ? "Run với project đã có dữ liệu" : "Project đã có dữ liệu"}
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
          <p className="confirm-modal-message">Project này đã có text ở một hoặc nhiều frame.</p>
          <p className="confirm-modal-message">
            {continueReviewStartIndex !== null
              ? `Bạn muốn chạy các frame chưa xử lý từ frame ${continueReviewStartIndex + 1}, hay chạy lại toàn bộ từ đầu?`
              : "Hiện không còn frame có ảnh và ô chữ trống để tiếp tục, nên bạn chỉ có thể chạy lại toàn bộ từ đầu."}
          </p>
          {batchRunChoiceAutoRender ? (
            <p className="confirm-modal-message">
              Sau khi batch hoàn tất, app sẽ tự render video bằng thiết lập render/TTS đã lưu.
            </p>
          ) : null}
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
              {batchRunChoiceAutoRender ? "Chạy tiếp rồi render" : "Chạy frame chưa xử lý"}
            </Button>
          ) : null}
          <Button variant="primary" onClick={() => runBatchFromChoice({ force: true, startFrameIndex: 0 })}>
            {batchRunChoiceAutoRender ? "Chạy lại rồi render" : "Chạy lại từ đầu"}
          </Button>
        </div>
      </Modal>
    </>
  );
}
