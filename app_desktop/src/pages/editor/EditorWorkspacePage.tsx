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
import { fetchJson, getBackendUrl, requireDesktopBridge } from "../../api/client";
import { fetchJsonCached, apiCache } from "../../utils/requestCache";
import { EditorFrameList } from "../../features/editor/EditorFrameList";
import { EditorFrameListVirtualized } from "../../features/editor/EditorFrameListVirtualized";
import { ProcessingProgressBar } from "../../features/editor/ProcessingProgressBar";
import { usePipelineProgress } from "../../hooks/usePipelineProgress";
import { ttsAssetUrl } from "../../features/tts/TtsModal";
import type { JobEvent } from "../../hooks/useEventStream";
import { Button, EmptyState, showToast } from "../../components/ui";
import { createLogger } from "../../lib/logger";
import {
  STATUS_IDLE,
  getAISettingsSaveBlockReason,
  isRecord,
  resolveToolTitle,
  toolTitle,
} from "./editorUtils";
import type {
  ApiResponse,
  EditorWorkspaceProps,
  Frame,
  FrameContextMenuState,
  RibbonTab,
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
  const [activeTab, setActiveTab] = useState<RibbonTab>("home");
  const [statusText, setStatusText] = useState(STATUS_IDLE);
  const [showStoryMemoryModal, setShowStoryMemoryModal] = useState(false);
  const [showTtsModal, setShowTtsModal] = useState(false);
  const [showRenderSettingsModal, setShowRenderSettingsModal] = useState(false);
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null);
  const [ttsPlaying, setTtsPlaying] = useState<"combined" | number | null>(null);
  const [frameContextMenu, setFrameContextMenu] = useState<FrameContextMenuState | null>(null);
  const [showBatchRunChoiceModal, setShowBatchRunChoiceModal] = useState(false);
  const [batchRunChoiceAutoRender, setBatchRunChoiceAutoRender] = useState(false);
  const [highlightedFrameIndex, setHighlightedFrameIndex] = useState<number | null>(null);
  const [writerBatchSize, setWriterBatchSize] = useState<25 | 50 | 75 | 100>(25);
  const [visionChunkSize, setVisionChunkSize] = useState<3 | 5 | 10>(5);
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
    handleRenderVideo,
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

  // Pipeline progress tracking (after generatorBusy is defined)
  const { progress: pipelineProgress } = usePipelineProgress(
    generatorBusy, // Auto-refresh when processing
    10000 // Refresh every 10 seconds (reduced from 2s to minimize polling overhead)
  );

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
    aiSettingsTesting,
    aiTransportInfo,
    aiModelsStatus,
    aiModelsStatusTone,
    aiConnecting,
    aiTestResult,
    openAISettingsModal,
    closeAISettingsModal,
    handleAISettingsFieldChange,
    handleMemoryRagFieldChange,
    handleAIModelFieldChange,
    handleConnectProvider,
    handleSaveAISettings,
    handleTestAISettings,
  } = useEditorAISettings({
    setStatusText,
  });
  const aiSettingsSaveBlockReason = getAISettingsSaveBlockReason(aiSettings);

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

  const handleRunAllThenRender = useCallback(async () => {
    if (generatorBusy || jobLaunchPending || frames.length === 0) {
      return;
    }
    if (hasAnyFrameText) {
      setBatchRunChoiceAutoRender(true);
      setShowBatchRunChoiceModal(true);
      return;
    }
    await queueBatchRun({ force: true, startFrameIndex: 0, renderAfterComplete: true });
  }, [
    frames.length,
    generatorBusy,
    hasAnyFrameText,
    jobLaunchPending,
    queueBatchRun,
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

  // Load writer batch size on mount
  useEffect(() => {
    fetchJson<{ batch_size: number }>("/settings/writer-batch-size")
      .then((res) => {
        if (res && typeof res === 'object' && 'batch_size' in res) {
          setWriterBatchSize(res.batch_size as 25 | 50 | 75 | 100);
        }
      })
      .catch((err) => {
        logger.warn("Failed to load writer batch size:", err);
      });
  }, []);

  // Load vision chunk size on mount
  useEffect(() => {
    fetchJson<{ chunk_size: number }>("/settings/vision-chunk-size")
      .then((res) => {
        if (res && typeof res === 'object' && 'chunk_size' in res) {
          setVisionChunkSize(res.chunk_size as 3 | 5 | 10);
        }
      })
      .catch((err) => {
        logger.warn("Failed to load vision chunk size:", err);
      });
  }, []);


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

  const handleBatchSizeChange = useCallback(async (size: 25 | 50 | 75 | 100) => {
    try {
      const res = await fetchJson<{ ok?: boolean; error?: string }>("/settings/writer-batch-size", {
        method: "POST",
        body: JSON.stringify({ batch_size: size }),
      });
      if (res && typeof res === 'object' && 'ok' in res && res.ok) {
        setWriterBatchSize(size);
        showToast.success(`Đã đặt batch size: ${size} frames`);
      } else {
        const errorMsg = (res && typeof res === 'object' && 'error' in res && res.error) || "Không lưu được batch size";
        showToast.error(errorMsg);
      }
    } catch (err) {
      showToast.error("Không lưu được batch size");
      logger.error("Failed to save batch size:", err);
    }
  }, []);

  const handleVisionChunkSizeChange = useCallback(async (size: 3 | 5 | 10) => {
    try {
      const res = await fetchJson<{ ok?: boolean; error?: string }>("/settings/vision-chunk-size", {
        method: "POST",
        body: JSON.stringify({ chunk_size: size }),
      });
      if (res && typeof res === 'object' && 'ok' in res && res.ok) {
        setVisionChunkSize(size);
        showToast.success(`Đã đặt vision chunk: ${size} ảnh`);
      } else {
        const errorMsg = (res && typeof res === 'object' && 'error' in res && res.error) || "Không lưu được vision chunk size";
        showToast.error(errorMsg);
      }
    } catch (err) {
      showToast.error("Không lưu được vision chunk size");
      logger.error("Failed to save vision chunk size:", err);
    }
  }, []);

  async function handleImportFiles(type: "images" | "videos" | "text") {
    try {
      const desktop = requireDesktopBridge("Nhập file");
      const filters = [];
      if (type === "images") filters.push({ name: "Ảnh", extensions: ["jpg", "jpeg", "png", "webp"] });
      else if (type === "videos") filters.push({ name: "Video", extensions: ["mp4", "mov", "avi", "mkv"] });
      else filters.push({ name: "Văn bản", extensions: ["txt", "srt"] });

      const resp = await desktop.browseFiles({ filters, multiple: type !== "text" });

      if (resp.ok && resp.paths && resp.paths.length > 0) {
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

        // Back to Home tab after import
        setActiveTab("home");
      }
    } catch (err) {
      logger.error("Nhập file thất bại", err, { type });
      const message = err instanceof Error ? err.message : `Nhập (${type}) thất bại.`;
      setStatusText(message);
      showToast.error(message);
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
    if (toolId === "tts") {
      setShowTtsModal(true);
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
    const frameMatch = /frame\s+(\d+)(?:\s*-\s*(\d+))?\s*\/\s*(\d+)/i.exec(event.message ?? "");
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
        if (["1", "2", "3", "4"].includes(e.key)) {
          e.preventDefault();
          const tabs: RibbonTab[] = ["home", "import", "tool", "settings"];
          setActiveTab(tabs[parseInt(e.key) - 1]);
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
    window.addEventListener("scroll", handleScroll, true);

    return () => {
      window.removeEventListener("click", handleWindowClick);
      window.removeEventListener("resize", handleResize);
      window.removeEventListener("scroll", handleScroll, true);
    };
  }, [frameContextMenu]);

  const shouldVirtualizeFrameList = frames.length >= VIRTUALIZED_FRAME_THRESHOLD;

  return (
    <section className="page page-editor">
      <EditorRibbon
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        statusText={statusText}
        project={project}
        frames={frames}
        saveText={saveText}
        generatorBusy={generatorBusy}
        stoppingJob={stoppingJob}
        jobLaunchPending={jobLaunchPending}
        currentProcessingFrameIndex={currentProcessingFrameIndex}
        totalProcessingFrames={totalProcessingFrames}
        visionChunkSize={visionChunkSize}
        writerBatchSize={writerBatchSize}
        batchRunLabel={batchRunLabel}
        hasAnyFrameText={hasAnyFrameText}
        canRenderVideo={canRenderVideo}
        ttsPlaying={ttsPlaying}
        isPreviewMode={isPreviewMode}
        tools={tools}
        onSaveProject={() => void handleSaveProject()}
        onVisionChunkSizeChange={handleVisionChunkSizeChange}
        onWriterBatchSizeChange={handleBatchSizeChange}
        onImportFiles={(type) => void handleImportFiles(type)}
        onOpenAISettings={() => void openAISettingsModal()}
        onOpenStoryMemory={() => setShowStoryMemoryModal(true)}
        onOpenTts={() => setShowTtsModal(true)}
        onOpenRenderSettings={() => setShowRenderSettingsModal(true)}
        onToolAction={(toolId) => void handleToolAction(toolId)}
        onUndo={() => void handleUndo()}
        onRedo={() => void handleRedo()}
        onClearAll={() => setClearAllPending(true)}
        onCloseProject={() => void handleCloseProject()}
        onToggleTtsCombined={() => toggleTtsCombined()}
        onRunBatch={() => void handleRunBatch()}
        onRunAllThenRender={() => void handleRunAllThenRender()}
        onOpenRenderModal={() => setShowRenderSettingsModal(true)}
      />



      {/* Error Banner */}
      {autosaveError && (
        <div className="error-banner">
          <div className="error-banner-content">
            <svg className="error-banner-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <circle cx="12" cy="12" r="10" />
              <line x1="12" y1="8" x2="12" y2="12" />
              <line x1="12" y1="16" x2="12.01" y2="16" />
            </svg>
            <span className="error-banner-text">{autosaveError}</span>
            <button
              type="button"
              className="error-banner-close"
              onClick={() => setAutosaveError(null)}
              aria-label="Đóng thông báo lỗi"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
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
        {frames.length === 0 ? (
          <EmptyState
            title="Dự án trống"
            description="Nhập ảnh hoặc văn bản từ tab Nhập liệu."
            icon={
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
                <line x1="16" y1="13" x2="8" y2="13" />
                <line x1="16" y1="17" x2="8" y2="17" />
                <polyline points="10 9 9 9 8 9" />
              </svg>
            }
          />
        ) : (
          <>
            {shouldVirtualizeFrameList ? (
              <EditorFrameListVirtualized
                frames={frames}
                selectedFrameIndex={selectedFrameIndex}
                processingFrameIndex={processingFrameIndices}
                hasActiveProcessingJob={activeJobId !== null || jobLaunchPending}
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
                hasActiveProcessingJob={activeJobId !== null || jobLaunchPending}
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
        showTtsModal={showTtsModal}
        setShowTtsModal={setShowTtsModal}
        showStoryMemoryModal={showStoryMemoryModal}
        setShowStoryMemoryModal={setShowStoryMemoryModal}
        showRenderSettingsModal={showRenderSettingsModal}
        setShowRenderSettingsModal={setShowRenderSettingsModal}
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
        aiSettingsTesting={aiSettingsTesting}
        aiTransportInfo={aiTransportInfo}
        aiModelsStatus={aiModelsStatus}
        aiModelsStatusTone={aiModelsStatusTone}
        aiConnecting={aiConnecting}
        aiTestResult={aiTestResult}
        aiSettingsSaveBlockReason={aiSettingsSaveBlockReason}
        handleAISettingsFieldChange={handleAISettingsFieldChange}
        handleMemoryRagFieldChange={handleMemoryRagFieldChange}
        handleAIModelFieldChange={handleAIModelFieldChange}
        handleConnectProvider={handleConnectProvider}
        handleSaveAISettings={handleSaveAISettings}
        handleTestAISettings={handleTestAISettings}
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
      />

      <ProcessingProgressBar
        progress={
          totalProcessingFrames > 0
            ? ((currentProcessingFrameIndex ?? 0) / totalProcessingFrames) * 100
            : 0
        }
        message={statusText}
        isActive={generatorBusy && statusText !== STATUS_IDLE}
      />


    </section>
  );
}
