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
import { BatchSizeSelector } from "../../features/editor/BatchSizeSelector";
import { VisionChunkSelector } from "../../features/editor/VisionChunkSelector";
import { ProcessingProgressBar } from "../../features/editor/ProcessingProgressBar";
import { ttsAssetUrl } from "../../features/tts/TtsModal";
import type { JobEvent } from "../../hooks/useEventStream";
import { Button, EmptyState, showToast, ThemeToggle } from "../../components/ui";
import { createLogger } from "../../lib/logger";
import {
  RIBBON_TAB_LABELS,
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
                onClick={() => void handleSaveProject()}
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
                onSelect={handleVisionChunkSizeChange}
                disabled={generatorBusy}
              />
            </div>
            <div className="ribbon-group-label">Vision Chunk</div>
          </div>
          <div className="ribbon-group ribbon-group--compact">
            <div className="ribbon-actions">
              <BatchSizeSelector
                currentSize={writerBatchSize}
                onSelect={handleBatchSizeChange}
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
              <button type="button" className="ribbon-button primary-accent" onClick={() => void handleImportFiles("images")}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
                  <circle cx="8.5" cy="8.5" r="1.5" />
                  <polyline points="21 15 16 10 5 21" />
                </svg>
                <span>Nhập ảnh</span>
              </button>
              <button type="button" className="ribbon-button" onClick={() => void handleImportFiles("text")}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                  <line x1="16" y1="13" x2="8" y2="13" />
                  <line x1="16" y1="17" x2="8" y2="17" />
                  <polyline points="10 9 9 9 8 9" />
                </svg>
                <span>Nhập văn bản</span>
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
              <button type="button" className="ribbon-button primary-accent" onClick={() => void openAISettingsModal()}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
                </svg>
                <span>Cài đặt AI</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                disabled={!project?.has_project}
                onClick={() => setShowStoryMemoryModal(true)}
                title={
                  !project?.has_project
                    ? "Mở hoặc tạo project trước khi chỉnh context."
                    : "Mở thiết lập context cho project hiện tại"
                }
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
                  <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
                  <path d="M8 7h8" />
                  <path d="M8 11h8" />
                  <path d="M8 15h5" />
                </svg>
                <span>Story context</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                disabled
                title="Tính năng chưa triển khai"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
                  <circle cx="12" cy="7" r="4" />
                </svg>
                <span>Tài khoản</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                disabled
                title="Tính năng chưa triển khai"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                </svg>
                <span>Tùy chọn</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                disabled
                title="Tính năng chưa triển khai"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38" />
                </svg>
                <span>Cập nhật</span>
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
              {contextualTools.length > 0 ? (
                contextualTools.map((tool) => (
                  <button
                    key={tool.id}
                    type="button"
                    className="ribbon-button ribbon-button--tool"
                    disabled={
                      tool.id !== "download-images" &&
                      tool.id !== "crop-images" &&
                      tool.id !== "tts" &&
                      !selectedFrame
                    }
                    onClick={() => void handleToolAction(tool.id)}
                    title={
                      tool.id === "crop-images" && !hasCropSession
                        ? "Chưa có ảnh đã tải — hãy dùng Tải ảnh trước"
                        : undefined
                    }
                  >
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      {tool.id === "download-images" ? (
                        <>
                          <path d="M12 3v12" />
                          <path d="M8 11l4 4 4-4" />
                          <path d="M5 21h14" />
                        </>
                      ) : tool.id === "crop-images" ? (
                        <>
                          <path d="M6 3h12v18H6z" />
                          <path d="M9 9h6" />
                          <path d="M9 14h2" />
                        </>
                      ) : tool.id === "tts" ? (
                        <>
                          <path d="M11 5 6 9H2v6h4l5 4V5z" fill="none" />
                          <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
                          <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
                        </>
                      ) : (
                        <>
                          <path d="M21 15v4a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v4" />
                          <path d="M17 8l4 4-4 4" />
                          <path d="M13 12h8" />
                        </>
                      )}
                    </svg>
                    <span>{toolTitle(tool)}</span>
                  </button>
                ))
              ) : (
                <button type="button" className="ribbon-button" disabled>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <circle cx="12" cy="12" r="9" />
                    <line x1="12" y1="8" x2="12" y2="12" />
                    <line x1="12" y1="16" x2="12.01" y2="16" />
                  </svg>
                  <span>Chưa có công cụ</span>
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

  const shouldVirtualizeFrameList = frames.length >= VIRTUALIZED_FRAME_THRESHOLD;

  return (
    <section className="page page-editor">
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
                  onClick={() => void handleUndo()}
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
                  onClick={() => void handleRedo()}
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
                  onClick={() => setClearAllPending(true)}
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
                  onClick={() => {
                    void handleCloseProject();
                  }}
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
                    onClick={() => toggleTtsCombined()}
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
                    onClick={() => {
                      void handleRunBatch();
                    }}
                  >
                    <span>{batchRunLabel}</span>
                  </button>
                </div>

                {/* Render Output */}
                <div className="editor-pipeline-group editor-pipeline-group--run-all">
                  <button
                    type="button"
                    className="ribbon-button run-all-giant-btn"
                    title="Chạy hàng loạt trước, hoàn tất sẽ tự render video bằng thiết lập render/TTS đã lưu."
                    disabled={generatorBusy || jobLaunchPending || frames.length === 0}
                    onClick={() => {
                      void handleRunAllThenRender();
                    }}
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
                    onClick={() => setShowRenderSettingsModal(true)}
                  >
                    <span>Render video</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>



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
