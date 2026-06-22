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
  } = props;

  const [renderChoice, setRenderChoice] = useState<{ profile: import("../../features/render/RenderProfileTypes").RenderProfile; startFromScratch: boolean } | null>(null);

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
          // Đếm frame có text. Nếu MỌI frame đã có text → chỉ render-video (TTS + FFmpeg, KHÔNG chạy lại vision/writer).
          // Nếu thiếu text → full pipeline (vision → writer → tts → render).
          const allHaveText = frames.length > 0 && frames.every((f) => (f.text ?? "").trim().length > 0);
          if (allHaveText) {
            setRenderChoice({ profile, startFromScratch: false });
          } else {
            void queueFullRender({ forceText: true, startFrameIndex: 0, profile });
          }
        }}
      />

      <ConfirmModal
        open={renderChoice !== null}
        title="Render video"
        message="Dự án đã có sẵn âm thanh ở một số khung hình. Bạn muốn Render tiếp (từ các khung chưa xong) hay Render lại từ đầu?"
        confirmLabel="Render tiếp"
        cancelLabel="Render từ đầu"
        onConfirm={() => {
          if (renderChoice) void handleRenderVideo(renderChoice.profile); // Render tiếp (force_tts=False mặc định)
          setRenderChoice(null);
        }}
        onCancel={() => {
          if (renderChoice) void handleRenderVideo({ ...renderChoice.profile, force_tts: true });
          setRenderChoice(null);
        }}
      />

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
          <progress
            className="render-video-progress-bar"
            max={100}
            value={renderVideoJob?.pct ?? 0}
            aria-valuenow={renderVideoJob?.pct ?? 0}
            aria-valuemin={0}
            aria-valuemax={100}
          />
          <p className="render-video-progress-pct">{Math.round(renderVideoJob?.pct ?? 0)}%</p>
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
