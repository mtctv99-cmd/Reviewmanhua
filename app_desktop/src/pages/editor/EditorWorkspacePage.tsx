import {
  type MouseEvent,
  type SyntheticEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Warning, X, FileText } from "@phosphor-icons/react";
import { fetchJson, getBackendUrl, requireDesktopBridge } from "../../api/client";
import { fetchJsonCached, apiCache } from "../../utils/requestCache";
import { EditorFrameList } from "../../features/editor/EditorFrameList";
import { EditorFrameListVirtualized } from "../../features/editor/EditorFrameListVirtualized";
import { ttsAssetUrl } from "../../features/tts/ttsAssetUrl";
import type { JobEvent } from "../../hooks/useEventStream";
import { Button, EmptyState, Skeleton, showToast } from "../../components/ui";
import { createLogger } from "../../lib/logger";
import {
  STATUS_IDLE,
  isRecord,
  resolveToolTitle,
  toolTitle,
} from "./editorUtils";
import type {
  ApiResponse,
  EditorWorkspaceProps,
  Frame,
  FrameContextMenuState,
} from "./editorTypes";
import { useFrameAutosave } from "./useFrameAutosave";
import { useEditorWorkspaceData } from "./useEditorWorkspaceData";
import { useEditorProjectActions } from "./useEditorProjectActions";
import { usePipelineJobs } from "./usePipelineJobs";
import { useEditorAISettings } from "./useEditorAISettings";
import { EditorWorkspaceModals } from "./EditorWorkspaceModals";
import { EditorRibbon } from "./EditorRibbon";

const logger = createLogger("EditorWorkspacePage");
const VIRTUALIZED_FRAME_THRESHOLD = 80;
const FALLBACK_EDITOR_GRID_HEIGHT = 640;

export function EditorWorkspacePage({
  onBack,
  onOpenDownload,
  onOpenCrop,
  hasCropSession,
  refreshToken,
}: EditorWorkspaceProps) {
  const [statusText, setStatusText] = useState(STATUS_IDLE);
  const [importingType, setImportingType] = useState<"images" | "text" | null>(null);
  const [showStoryMemoryModal, setShowStoryMemoryModal] = useState(false);
  const [showRenderSettingsModal, setShowRenderSettingsModal] = useState(false);
  const [showMergeVideosModal, setShowMergeVideosModal] = useState(false);
  const [renderChoice, setRenderChoice] = useState<{
    profile?: import("../../features/render/RenderProfileTypes").RenderProfile;
    type: "stale_audio" | "missing_audio" | "all_audio_matching";
  } | null>(null);
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null);
  const [ttsPlaying, setTtsPlaying] = useState<"combined" | number | null>(null);
  const [frameContextMenu, setFrameContextMenu] = useState<FrameContextMenuState | null>(null);
  const [showBatchRunChoiceModal, setShowBatchRunChoiceModal] = useState(false);
  const [batchRunChoiceAutoRender, setBatchRunChoiceAutoRender] = useState(false);
  const [highlightedFrameIndex, setHighlightedFrameIndex] = useState<number | null>(null);
  const editorGridRef = useRef<HTMLDivElement | null>(null);
  const [editorGridHeight, setEditorGridHeight] = useState(0);

  const {
    frames,
    setFrames,
    project,
    setProject,
    tools,
    selectedFrameIndex,
    setSelectedFrameIndex,
    selectedFrame,
    frameImageAspectWarnings,
    setFrameImageAspectWarnings,
    refreshWorkspaceState,
    refreshProjectSummary,
    initialLoading,
  } = useEditorWorkspaceData({
    refreshToken,
    setStatusText,
  });
  const {
    saveText,
    setSaveText,
    showAutosaveIndicator,
    autosaveError,
    setAutosaveError,
    draftTextsRef,
    draftTextsVersion,
    clearSaveTextResetTimer,
    invalidateFrameDraft,
    clearAllFrameDrafts,
    handleFrameTextChange,
    ensureAutosavesSettled,
    resetSaveTextWithMessage,
    discardPendingAutosaves,
    cleanupAutosaveResources,
  } = useFrameAutosave({
    setFrames,
    setProject,
    setStatusText,
  });
  const refreshWorkspaceStateWithDraftHandling = useCallback(
    async (forceFresh = false, clearDrafts = true) => {
      await refreshWorkspaceState(forceFresh);
      if (clearDrafts) {
        clearAllFrameDrafts();
      }
    },
    [clearAllFrameDrafts, refreshWorkspaceState],
  );
  const {
    processingFrameIndices,
    activeJobId,
    setActiveJobId,
    jobLaunchPending,
    stoppingJob,
    errorFrameCount,
    renderVideoJob,
    setRenderVideoJob,
    renderVideoJobIdRef,
    generatorBusy,
    canRenderVideo,
    hasAnyFrameText,
    continueReviewStartIndex,
    batchRunLabel,
    currentProcessingFrameIndex,
    totalProcessingFrames,
    pipelineStage,
    avgFrameTime,
    batchStartTime,
    handleRenderVideo,
    queueFullRender,
    handleCancelActiveJob,
    handleRunFrame,
    queueBatchRun,
    fetchErrorFrameCount,
    cleanupPipelineJobResources,
  } = usePipelineJobs({
    frames,
    setFrames,
    setStatusText,
    setSelectedFrameIndex,
    selectedFrameIndex,
    invalidateFrameDraft,
    clearAllFrameDrafts,
    refreshProjectSummary,
    refreshWorkspaceState: refreshWorkspaceStateWithDraftHandling,
    onHighlightFrames: (indices) => {
      if (indices.length > 0) {
        setHighlightedFrameIndex(indices[0]);
      }
    },
    onAutoSelectNextFrame: (currentFrames) => {
      const next = currentFrames.findIndex(
        (f) =>
          f.pipeline_state?.status !== "completed" &&
          f.pipeline_state?.status !== "failed" &&
          !((f.text ?? "").trim()),
      );
      return next >= 0 ? next : null;
    },
  });

  const {
    frameDeletePending,
    setFrameDeletePending,
    clearAllPending,
    setClearAllPending,
    closeProjectDiscardPending,
    setCloseProjectDiscardPending,
    requestDeleteFrame,
    confirmDeleteFrame,
    handleUndo,
    handleRedo,
    confirmClearAllFrames,
    handleInsertFrame,
    handleOpenProject,
    openProjectPending,
    handleSaveProject,
    handleCloseProject,
    handleDiscardCloseProject,
  } = useEditorProjectActions({
    project,
    frames,
    selectedFrameIndex,
    setFrames,
    setSelectedFrameIndex,
    setStatusText,
    setSaveText,
    setProjectDirtyState,
    clearSaveTextResetTimer,
    ensureAutosavesSettled,
    resetSaveTextWithMessage,
    discardPendingAutosaves,
    refreshWorkspaceState: refreshWorkspaceStateWithDraftHandling,
    activeJobId,
    setActiveJobId,
    onBack,
  });
  const {
    showAISettingsModal,
    aiSettings,
    availableModels,
    aiSettingsLoading,
    aiSettingsSaving,
    modelsLoading,
    engineMode,
    openAISettingsModal,
    closeAISettingsModal,
    handleEngineModeChange,
    handleAIModelFieldChange,
    handleCallProfileModelChange,
    handleProviderFieldChange,
    handleLoadModels,
    handleSaveAll,
    copilotAccounts,
    copilotAccountsLoading,
    copilotAccountsSaving,
    handleAddCopilotAccount,
    handleUpdateCopilotAccount,
    handleRemoveCopilotAccount,
  } = useEditorAISettings({
    setStatusText,
  });

  const handleRunBatch = useCallback(async () => {
    if (generatorBusy) {
      await handleCancelActiveJob();
      return;
    }
    if (frames.length === 0) {
      return;
    }
    if (hasAnyFrameText) {
      setBatchRunChoiceAutoRender(false);
      setShowBatchRunChoiceModal(true);
      return;
    }
    await queueBatchRun({ force: true, startFrameIndex: 0 });
  }, [
    frames.length,
    generatorBusy,
    handleCancelActiveJob,
    hasAnyFrameText,
    queueBatchRun,
  ]);

  const handleRetryFailed = useCallback(async () => {
    if (generatorBusy) return;
    try {
      const resp = await fetchJson<ApiResponse<{ retried: number; message?: string }>>(
        "/pipeline/retry-failed",
        { method: "POST" },
      );
      if (resp.data?.retried && resp.data.retried > 0) {
        showToast.custom(`Đang chạy lại ${resp.data.retried} khung bị lỗi…`);
      }
    } catch (reason) {
      showToast.error(
        reason instanceof Error ? reason.message : "Retry thất bại.",
      );
    }
  }, [generatorBusy]);

  const handleRenderFull = useCallback(async () => {
    if (generatorBusy || jobLaunchPending || frames.length === 0) {
      return;
    }
    if (canRenderVideo) {
      const hasAnyEmptyText = frames.length === 0 || frames.some((f) => !(f.text ?? "").trim());
      if (hasAnyEmptyText) {
        void queueFullRender({ forceText: true, startFrameIndex: 0 });
        return;
      }
      const anyStale = frames.some((f) => f.sync_status?.audio_stale);
      const anyMissing = frames.some((f) => f.sync_status?.audio_missing || (f.text && !f.sync_status?.has_audio));
      const allMatching = frames.every((f) => f.sync_status?.has_audio && !f.sync_status?.audio_stale);

      if (anyStale) {
        setRenderChoice({ type: "stale_audio" });
      } else if (anyMissing) {
        setRenderChoice({ type: "missing_audio" });
      } else if (allMatching) {
        setRenderChoice({ type: "all_audio_matching" });
      } else {
        void handleRenderVideo();
      }
    } else {
      if (!hasAnyFrameText) {
        void queueFullRender({ forceText: true, startFrameIndex: 0 });
      } else {
        setBatchRunChoiceAutoRender(true);
        setShowBatchRunChoiceModal(true);
      }
    }
  }, [
    generatorBusy,
    jobLaunchPending,
    frames,
    canRenderVideo,
    hasAnyFrameText,
    queueFullRender,
    handleRenderVideo,
    setRenderChoice,
    setBatchRunChoiceAutoRender,
    setShowBatchRunChoiceModal
  ]);

  function setProjectDirtyState(dirty: boolean) {
    setProject((current) => (current ? { ...current, dirty } : current));
  }

  function getBatchPolishStatus(result: unknown): string {
    if (!isRecord(result) || !isRecord(result.polish)) {
      return "";
    }
    return typeof result.polish.status === "string" ? result.polish.status : "";
  }

  useEffect(
    () => () => {
      cleanupAutosaveResources();
      cleanupPipelineJobResources();
    },
    [],
  );

  useEffect(() => {
    if (highlightedFrameIndex === null) {
      return;
    }
    const timeoutId = window.setTimeout(() => {
      setHighlightedFrameIndex(null);
    }, 2000);
    return () => window.clearTimeout(timeoutId);
  }, [highlightedFrameIndex]);


  const handleSetRenderZoom = useCallback(async (frameIndex: number, centerX: number, centerY: number) => {
    try {
      const response = await fetchJson<ApiResponse<Frame>>(`/projects/current/frames/${frameIndex}`, {
        method: "PATCH",
        body: JSON.stringify({ render_zoom: { center_x: centerX, center_y: centerY } }),
      });
      if (response.data) {
        setFrames((cur) =>
          cur.map((f) => (f.index === frameIndex ? { ...f, ...response.data } : f)),
        );
      }
      setProjectDirtyState(true);
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không lưu được điểm zoom.");
    }
  }, []);

  const handleClearRenderZoom = useCallback(async (frameIndex: number) => {
    try {
      const response = await fetchJson<ApiResponse<Frame>>(`/projects/current/frames/${frameIndex}`, {
        method: "PATCH",
        body: JSON.stringify({ render_zoom: null }),
      });
      if (response.data) {
        setFrames((cur) =>
          cur.map((f) => (f.index === frameIndex ? { ...f, ...response.data } : f)),
        );
      }
      setProjectDirtyState(true);
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không xóa được điểm zoom.");
    }
  }, []);

  async function handleImportFiles(type: "images" | "videos" | "text") {
    if (importingType !== null) {
      return;
    }
    try {
      const desktop = requireDesktopBridge("Nhập file");
      const filters = [];
      if (type === "images") filters.push({ name: "Ảnh", extensions: ["jpg", "jpeg", "png", "webp"] });
      else if (type === "videos") filters.push({ name: "Video", extensions: ["mp4", "mov", "avi", "mkv"] });
      else filters.push({ name: "Văn bản", extensions: ["txt", "srt"] });

      const resp = await desktop.browseFiles({ filters, multiple: type !== "text" });

      if (resp.ok && resp.paths && resp.paths.length > 0) {
        if (type === "images" || type === "text") {
          setImportingType(type);
        }
        setStatusText(`Đang nhập ${resp.paths.length} file (${type})…`);

        let endpoint = `/projects/current/frames/import-${type}`;
        let payload: any = { file_paths: resp.paths, append_mode: true };

        // Text API expects a single file_path string
        if (type === "text") {
          payload = { file_path: resp.paths[0], append_mode: true };
        }

        await fetchJson(endpoint, {
          method: "POST",
          body: JSON.stringify(payload),
        });

        setStatusText("Nhập xong.");

        await refreshWorkspaceState();
      }
    } catch (err) {
      logger.error("Nhập file thất bại", err, { type });
      const message = err instanceof Error ? err.message : `Nhập (${type}) thất bại.`;
      setStatusText(message);
      showToast.error(message);
    } finally {
      setImportingType(null);
    }
  }

  async function handleToolAction(toolId: string) {
    if (toolId === "download-images") {
      onOpenDownload();
      return;
    }
    if (toolId === "crop-images") {
      onOpenCrop();
      return;
    }
    if (toolId === "merge-videos") {
      setShowMergeVideosModal(true);
      return;
    }
    if (!selectedFrame) {
      setStatusText("Chọn một dòng để chạy công cụ.");
      return;
    }
    setStatusText(`Đang chạy ${resolveToolTitle(toolId, tools)}…`);
    try {
      await fetchJson(`/tools/${toolId}/run`, {
        method: "POST",
        body: JSON.stringify({
          payload: {
            frame_index: selectedFrame.index,
          },
        }),
      });
      setStatusText(`${resolveToolTitle(toolId, tools)} xong.`);
      // Refresh frame
      const resp = await fetchJson<ApiResponse<Frame>>(`/projects/current/frames/${selectedFrame.index}`);
      if (resp.data) {
        setFrames(prev => prev.map(f => f.index === selectedFrame.index ? resp.data : f));
      }
    } catch {
      setStatusText(`${resolveToolTitle(toolId, tools)} thất bại.`);
    }
  }

  function closeFrameContextMenu() {
    setFrameContextMenu(null);
  }

  function handleFramePreviewImageLoad(frameIndex: number, event: SyntheticEvent<HTMLImageElement>) {
    const img = event.currentTarget;
    const w = img.naturalWidth;
    const h = img.naturalHeight;
    if (w <= 0 || h <= 0) {
      return;
    }
    const heightToWidth = h / w;
    if (heightToWidth < 0.05 || h < 8) {
      setFrameImageAspectWarnings((prev) => ({ ...prev, [frameIndex]: true }));
    } else {
      setFrameImageAspectWarnings((prev) => {
        if (!(frameIndex in prev)) {
          return prev;
        }
        const next = { ...prev };
        delete next[frameIndex];
        return next;
      });
    }
  }

  function handleFrameContextMenu(
    event: MouseEvent<HTMLDivElement>,
    frame: Frame,
  ) {
    event.preventDefault();
    setSelectedFrameIndex(frame.index);

    const menuWidth = 220;
    const menuHeight = 176;
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;

    setFrameContextMenu({
      x: Math.min(event.clientX, viewportWidth - menuWidth - 12),
      y: Math.min(event.clientY, viewportHeight - menuHeight - 12),
      frameIndex: frame.index,
      canProcess: Boolean(frame.image),
      canDelete: frames.length > 0,
    });
  }

  function buildJobStatusMessage(event: JobEvent): string {
    const detail = event.progress_detail;
    if (detail?.message) {
      return detail.message;
    }
    if (event.cancel_requested && event.status === "stopping") {
      return "Đang yêu cầu dừng tác vụ…";
    }
    return event.error
      ? `${event.message ?? event.type}: ${event.error}`
      : event.message || `${event.type} ${event.status}`;
  }

  function extractJobFocusFrame(event: JobEvent): number | null {
    const detail = event.progress_detail;
    if (typeof detail?.frame_index === "number" && detail.frame_index >= 0) {
      return detail.frame_index;
    }
    const currentFrame = typeof detail?.current_frame === "number" ? detail.current_frame : null;
    if (currentFrame !== null && currentFrame > 0) {
      return currentFrame - 1;
    }
    const messageText =
      typeof event.message === "string" ? event.message : "";
    const frameMatch = /frame\s+(\d+)(?:\s*-\s*(\d+))?\s*\/\s*(\d+)/i.exec(messageText);
    if (!frameMatch) {
      return null;
    }
    const frameNumber = Number.parseInt(frameMatch[1] ?? "", 10);
    return !Number.isNaN(frameNumber) && frameNumber > 0 ? frameNumber - 1 : null;
  }

  async function handleProcessSingleFrame(frameIndex: number) {
    closeFrameContextMenu();
    await handleRunFrame(frameIndex);
  }

  const toggleTtsCombined = useCallback(() => {
    const rel = project?.tts?.combined?.audio_path;
    if (!rel) {
      return;
    }
    const audio = ttsAudioRef.current;
    if (!audio) {
      return;
    }
    const url = ttsAssetUrl(rel);
    if (ttsPlaying === "combined" && !audio.paused) {
      audio.pause();
      setTtsPlaying(null);
      return;
    }
    audio.pause();
    audio.src = url;
    void audio.play().then(() => setTtsPlaying("combined")).catch(() => setTtsPlaying(null));
  }, [project?.tts?.combined?.audio_path, ttsPlaying]);

  const toggleTtsFrame = useCallback(
    (frameIndex: number, rel: string) => {
      const audio = ttsAudioRef.current;
      if (!audio) {
        return;
      }
      const url = ttsAssetUrl(rel);
      if (ttsPlaying === frameIndex && !audio.paused) {
        audio.pause();
        setTtsPlaying(null);
        return;
      }
      audio.pause();
      audio.src = url;
      void audio.play().then(() => setTtsPlaying(frameIndex)).catch(() => setTtsPlaying(null));
    },
    [ttsPlaying],
  );

  const isPreviewMode = !project?.has_project;
  const contextualTools = useMemo(
    () => tools.filter((tool) => tool.kind === "contextual"),
    [tools],
  );

  // Keyboard Shortcuts handler - use refs to avoid re-subscription on state changes
  const framesLengthRef = useRef(0);
  framesLengthRef.current = frames.length;
  const selectedFrameIndexRef = useRef(0);
  selectedFrameIndexRef.current = selectedFrameIndex;
  const selectedFrameRef = useRef(selectedFrame);
  selectedFrameRef.current = selectedFrame;

  useLayoutEffect(() => {
    const node = editorGridRef.current;
    if (!node) {
      return;
    }

    const updateHeight = () => {
      setEditorGridHeight(Math.max(0, Math.floor(node.clientHeight)));
    };
    updateHeight();

    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", updateHeight);
      return () => window.removeEventListener("resize", updateHeight);
    }

    const observer = new ResizeObserver(updateHeight);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      const isInput = document.activeElement?.tagName === "INPUT" || document.activeElement?.tagName === "TEXTAREA";

      if (e.key === "Escape" && frameContextMenu) {
        setFrameContextMenu(null);
        return;
      }

      if (e.ctrlKey || e.metaKey) {
        if (e.key === "s") {
          e.preventDefault();
          void handleSaveProject();
          return;
        }
        if (e.key === "Enter" && e.shiftKey) {
          e.preventDefault();
          void handleRunBatch();
          return;
        }
        if (e.key === "Enter" && !isInput) {
          e.preventDefault();
          if (selectedFrameRef.current) handleRunFrame(selectedFrameRef.current.index);
          return;
        }
      }

      if (!isInput) {
        if (e.key === "ArrowUp") {
          e.preventDefault();
          setSelectedFrameIndex(prev => Math.max(0, prev - 1));
        } else if (e.key === "ArrowDown") {
          e.preventDefault();
          setSelectedFrameIndex(prev => (framesLengthRef.current > 0 ? Math.min(framesLengthRef.current - 1, prev + 1) : 0));
        } else if (e.key === "Delete") {
          e.preventDefault();
          if (selectedFrameRef.current) requestDeleteFrame(selectedFrameRef.current.index);
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [frameContextMenu, handleRunBatch, handleRunFrame, handleSaveProject, requestDeleteFrame]);

  useEffect(() => {
    if (!frameContextMenu) return;

    const handleWindowClick = () => setFrameContextMenu(null);
    const handleResize = () => setFrameContextMenu(null);
    const handleScroll = () => setFrameContextMenu(null);

    window.addEventListener("click", handleWindowClick);
    window.addEventListener("resize", handleResize);
    window.addEventListener("scroll", handleScroll, { capture: true, passive: true });

    return () => {
      window.removeEventListener("click", handleWindowClick);
      window.removeEventListener("resize", handleResize);
      window.removeEventListener("scroll", handleScroll, { capture: true });
    };
  }, [frameContextMenu]);

  const shouldVirtualizeFrameList = frames.length >= VIRTUALIZED_FRAME_THRESHOLD;
  const completedFrameIndices = useMemo<ReadonlySet<number>>(() => {
    return new Set(frames.filter((f) => f.text && f.text.length > 0).map((f) => f.index));
  }, [frames]);

  return (
    <section className="page page-editor">
      <EditorRibbon
        statusText={statusText}
        project={project}
        frames={frames}
        saveText={saveText}
        generatorBusy={generatorBusy}
        stoppingJob={stoppingJob}
        jobLaunchPending={jobLaunchPending}
        currentProcessingFrameIndex={currentProcessingFrameIndex}
        totalProcessingFrames={totalProcessingFrames}
        pipelineStage={pipelineStage}
        avgFrameTime={avgFrameTime}
        batchStartTime={batchStartTime}
        ttsPlaying={ttsPlaying}
        isPreviewMode={isPreviewMode}
        tools={tools}
        onOpenProject={() => void handleOpenProject()}
        openProjectPending={openProjectPending}
        onSaveProject={() => void handleSaveProject()}
        onImportFiles={(type) => void handleImportFiles(type)}
        importingType={importingType}
        onOpenAISettings={() => void openAISettingsModal()}
        onOpenStoryMemory={() => setShowStoryMemoryModal(true)}
        onOpenRenderSettings={() => setShowRenderSettingsModal(true)}
        onToolAction={(toolId) => void handleToolAction(toolId)}
        onUndo={() => void handleUndo()}
        onRedo={() => void handleRedo()}
        onClearAll={() => setClearAllPending(true)}
        onCloseProject={() => void handleCloseProject()}
        onToggleTtsCombined={() => toggleTtsCombined()}
        onRunBatch={() => void handleRunBatch()}
        onRenderFull={() => void handleRenderFull()}
        canRenderVideo={canRenderVideo}
        errorFrameCount={errorFrameCount}
        onRetryFailed={() => void handleRetryFailed()}
      />



      {/* Error Banner */}
      {autosaveError && (
        <div className="error-banner">
          <div className="error-banner-content">
            <Warning className="error-banner-icon" weight="regular" aria-hidden />
            <span className="error-banner-text">{autosaveError}</span>
            <button
              type="button"
              className="error-banner-close"
              onClick={() => setAutosaveError(null)}
              aria-label="Đóng thông báo lỗi"
            >
              <X weight="regular" aria-hidden />
            </button>
          </div>
        </div>
      )}

      {/* Autosave Indicator */}
      {showAutosaveIndicator && (
        <div className="autosave-indicator">
          <div className="autosave-indicator-spinner" />
          <span>Đang tự động lưu...</span>
        </div>
      )}

      <audio
        ref={ttsAudioRef}
        className="sr-only"
        preload="none"
        onEnded={() => setTtsPlaying(null)}
        aria-hidden
      />

      <div
        className={`editor-grid${shouldVirtualizeFrameList ? " editor-grid--virtualized" : ""}`}
        ref={editorGridRef}
      >
        {initialLoading && frames.length === 0 ? (
          <div className="editor-frame-skeletons" aria-busy="true" aria-label="Đang tải khung dự án">
            <Skeleton height={140} />
            <Skeleton height={140} />
            <Skeleton height={140} />
          </div>
        ) : frames.length === 0 ? (
          <EmptyState
            title="Dự án trống"
            description="Nhập ảnh hoặc văn bản từ tab Nhập liệu."
            icon={<FileText weight="regular" />}
          />
        ) : (
          <>
            {shouldVirtualizeFrameList ? (
              <EditorFrameListVirtualized
                frames={frames}
                selectedFrameIndex={selectedFrameIndex}
                processingFrameIndex={processingFrameIndices}
                completedFrameIndex={completedFrameIndices}
                hasActiveProcessingJob={activeJobId !== null || jobLaunchPending}
                currentProcessingFrameIndex={currentProcessingFrameIndex}
                frameImageAspectWarnings={frameImageAspectWarnings}
                ttsPlaying={ttsPlaying}
                highlightedFrameIndex={highlightedFrameIndex}
                onHighlightFrameIndex={setHighlightedFrameIndex}
                onSelectFrame={(index) => setSelectedFrameIndex(index)}
                onContextMenu={handleFrameContextMenu}
                onImageLoad={handleFramePreviewImageLoad}
                onSetRenderZoom={handleSetRenderZoom}
                onClearRenderZoom={handleClearRenderZoom}
                onToggleTtsFrame={toggleTtsFrame}
                onDeleteFrame={requestDeleteFrame}
                onFrameTextChange={handleFrameTextChange}
                draftTexts={draftTextsRef.current}
                draftTextsVersion={draftTextsVersion}
                backendUrl={getBackendUrl()}
                containerHeight={editorGridHeight || FALLBACK_EDITOR_GRID_HEIGHT}
              />
            ) : (
              <EditorFrameList
                frames={frames}
                selectedFrameIndex={selectedFrameIndex}
                processingFrameIndex={processingFrameIndices}
                completedFrameIndex={completedFrameIndices}
                hasActiveProcessingJob={activeJobId !== null || jobLaunchPending}
                currentProcessingFrameIndex={currentProcessingFrameIndex}
                frameImageAspectWarnings={frameImageAspectWarnings}
                ttsPlaying={ttsPlaying}
                highlightedFrameIndex={highlightedFrameIndex}
                onHighlightFrameIndex={setHighlightedFrameIndex}
                onSelectFrame={(index) => setSelectedFrameIndex(index)}
                onContextMenu={handleFrameContextMenu}
                onImageLoad={handleFramePreviewImageLoad}
                onSetRenderZoom={handleSetRenderZoom}
                onClearRenderZoom={handleClearRenderZoom}
                onToggleTtsFrame={toggleTtsFrame}
                onDeleteFrame={requestDeleteFrame}
                onFrameTextChange={handleFrameTextChange}
                draftTexts={draftTextsRef.current}
                draftTextsVersion={draftTextsVersion}
                backendUrl={getBackendUrl()}
              />
            )}
          </>
        )}
      </div>

      {frameContextMenu && (
        <div
          className="frame-context-menu"
          style={{ left: `${frameContextMenu.x}px`, top: `${frameContextMenu.y}px` }}
          onClick={(event) => event.stopPropagation()}
        >
          <Button
            variant="secondary"
            size="sm"
            className="frame-context-menu-item"
            disabled={!frameContextMenu.canProcess || generatorBusy}
            onClick={() => void handleProcessSingleFrame(frameContextMenu.frameIndex)}
          >
            Chạy khung này
          </Button>
          <Button
            variant="secondary"
            size="sm"
            className="frame-context-menu-item"
            onClick={() => {
              closeFrameContextMenu();
              void handleInsertFrame(frameContextMenu.frameIndex);
            }}
          >
            Chèn phía trên
          </Button>
          <Button
            variant="secondary"
            size="sm"
            className="frame-context-menu-item"
            onClick={() => {
              closeFrameContextMenu();
              void handleInsertFrame(frameContextMenu.frameIndex + 1);
            }}
          >
            Chèn phía dưới
          </Button>
          <Button
            variant="secondary"
            size="sm"
            className="frame-context-menu-item"
            disabled={!frameContextMenu.canDelete}
            onClick={() => {
              closeFrameContextMenu();
              requestDeleteFrame(frameContextMenu.frameIndex);
            }}
          >
            Xóa dòng
          </Button>
        </div>
      )}

      <EditorWorkspaceModals
        showStoryMemoryModal={showStoryMemoryModal}
        setShowStoryMemoryModal={setShowStoryMemoryModal}
        showRenderSettingsModal={showRenderSettingsModal}
        setShowRenderSettingsModal={setShowRenderSettingsModal}
        showMergeVideosModal={showMergeVideosModal}
        setShowMergeVideosModal={setShowMergeVideosModal}
        renderChoice={renderChoice}
        setRenderChoice={setRenderChoice}
        frames={frames}
        refreshWorkspaceState={refreshWorkspaceStateWithDraftHandling}
        canRenderVideo={canRenderVideo}
        handleRenderVideo={handleRenderVideo}
        renderVideoJob={renderVideoJob}
        setRenderVideoJob={setRenderVideoJob}
        renderVideoJobIdRef={renderVideoJobIdRef}
        showAISettingsModal={showAISettingsModal}
        closeAISettingsModal={closeAISettingsModal}
        aiSettings={aiSettings}
        availableModels={availableModels}
        aiSettingsLoading={aiSettingsLoading}
        aiSettingsSaving={aiSettingsSaving}
        modelsLoading={modelsLoading}
        engineMode={engineMode}
        handleEngineModeChange={handleEngineModeChange}
        handleProviderFieldChange={handleProviderFieldChange}
        handleAIModelFieldChange={handleAIModelFieldChange}
        handleCallProfileModelChange={handleCallProfileModelChange}
        handleLoadModels={handleLoadModels}
        handleSaveAll={handleSaveAll}
        copilotAccounts={copilotAccounts}
        copilotAccountsLoading={copilotAccountsLoading}
        copilotAccountsSaving={copilotAccountsSaving}
        handleAddCopilotAccount={handleAddCopilotAccount}
        handleUpdateCopilotAccount={handleUpdateCopilotAccount}
        handleRemoveCopilotAccount={handleRemoveCopilotAccount}
        frameDeletePending={frameDeletePending}
        setFrameDeletePending={setFrameDeletePending}
        confirmDeleteFrame={confirmDeleteFrame}
        clearAllPending={clearAllPending}
        setClearAllPending={setClearAllPending}
        confirmClearAllFrames={confirmClearAllFrames}
        closeProjectDiscardPending={closeProjectDiscardPending}
        setCloseProjectDiscardPending={setCloseProjectDiscardPending}
        handleDiscardCloseProject={handleDiscardCloseProject}
        setStatusText={setStatusText}
        showBatchRunChoiceModal={showBatchRunChoiceModal}
        setShowBatchRunChoiceModal={setShowBatchRunChoiceModal}
        batchRunChoiceAutoRender={batchRunChoiceAutoRender}
        continueReviewStartIndex={continueReviewStartIndex}
        queueBatchRun={queueBatchRun}
        queueFullRender={queueFullRender}
      />


    </section>
  );
}
