import { FrameRetryPicker, type RetrySelection } from "./FrameRetryPicker";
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
import { invoke } from "@tauri-apps/api/core";
import { fetchJson, getBackendUrl, NO_TIMEOUT, requireDesktopBridge } from "../../api/client";
import { EditorFrameList } from "../../features/editor/EditorFrameList";
import { EditorFrameListVirtualized } from "../../features/editor/EditorFrameListVirtualized";
import { shouldVirtualizeFrameList } from "../../features/editor/frameListUtils";
import { ttsAssetUrl } from "../../features/tts/ttsAssetUrl";
import { Button, EmptyState, Modal, Skeleton, showToast } from "../../components/ui";
import { createLogger } from "../../lib/logger";
import {
  STATUS_IDLE,
  resolveToolTitle,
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
import { createImageImportPayload, retryableFailuresForStage } from "./editorImport";
import { DuplicateChoiceModal, ImageImportOptionsModal, type ImageImportOptions } from "./ImageImportOptionsModal";
import { frameMoveArgs, type OrderedProject } from "./frameOrder";

const logger = createLogger("EditorWorkspacePage");
const FALLBACK_EDITOR_GRID_HEIGHT = 640;

export function EditorWorkspacePage({
  onBack,
  onOpenDownload,
  onOpenCrop,
  onOpenMergeVideos,
  refreshToken,
}: EditorWorkspaceProps) {
  const [statusText, setStatusText] = useState(STATUS_IDLE);
  const [importingType, setImportingType] = useState<"images" | "text" | null>(null);
  const [imageImportSelection, setImageImportSelection] = useState<{ paths: string[]; projectId: string | null } | null>(null);
  const [duplicatePrompt, setDuplicatePrompt] = useState<{ count: number; resolve: (choice: "skip" | "keep" | null) => void } | null>(null);
  const [retryPrompt, setRetryPrompt] = useState<{ failed: Record<RetrySelection["stage"], string[]>; resolve: (selection: RetrySelection | null) => void } | null>(null);
  const importBusyRef = useRef(false);
  const duplicatePromptRef = useRef<typeof duplicatePrompt>(null);
  const retryPromptRef = useRef<typeof retryPrompt>(null);
  const currentProjectIdRef = useRef<string | null>(null);
  const [showStoryMemoryModal, setShowStoryMemoryModal] = useState(false);
  const [showRenderSettingsModal, setShowRenderSettingsModal] = useState(false);
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null);
  const [ttsPlaying, setTtsPlaying] = useState<"combined" | number | null>(null);
  const [frameContextMenu, setFrameContextMenu] = useState<FrameContextMenuState | null>(null);
  const [showBatchRunChoiceModal, setShowBatchRunChoiceModal] = useState(false);
  const [highlightedFrameIndex, setHighlightedFrameIndex] = useState<number | null>(null);
  const [regeneratingTtsFrameId, setRegeneratingTtsFrameId] = useState<string | null>(null);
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
  currentProjectIdRef.current = project?.project_id ?? null;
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
  const saveForSnapshotRef = useRef<() => Promise<boolean>>(async () => true);
  const ensureBeforeSnapshot = useCallback(async (message: string) => {
    await ensureAutosavesSettled(message);
    if (!(await saveForSnapshotRef.current())) {
      throw new Error("Không thể tiếp tục khi chưa lưu được dự án.");
    }
  }, [ensureAutosavesSettled]);
  const refreshWorkspaceStateWithDraftHandling = useCallback(
    async (forceFresh = false, clearDrafts = false) => {
      await refreshWorkspaceState(forceFresh);
      if (clearDrafts) {
        clearAllFrameDrafts();
      }
    },
    [clearAllFrameDrafts, refreshWorkspaceState],
  );
  const {
    processingFrameIndices,
    narrationPreviews,
    activeJobId,
    setActiveJobId,
    setJobLaunchPending,
    jobLaunchPending,
    stoppingJob,
    errorFrameCount,
    fetchErrorFrameCount,
    renderVideoJob,
    renderMode,
    setRenderVideoJob,
    renderVideoJobIdRef,
    generatorBusy,
    hasAnyFrameText,
    continueReviewStartIndex,
    currentProcessingFrameIndex,
    totalProcessingFrames,
    pipelineStage,
    avgFrameTime,
    batchStartTime,
    estimatedTimeMs,
    queueFullRender,
    handleCancelActiveJob,
    handleRunFrame,
    queueBatchRun,
    cleanupPipelineJobResources,
    submitRetry,
  } = usePipelineJobs({
    frames,
    setFrames,
    setStatusText,
    setSelectedFrameIndex,
    selectedFrameIndex,
    invalidateFrameDraft,
    refreshProjectSummary,
    refreshWorkspaceState: refreshWorkspaceStateWithDraftHandling,
    ensureBeforeSnapshot,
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
  saveForSnapshotRef.current = async () => project?.dirty ? handleSaveProject({ silent: true }) : true;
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
    handleProviderFieldChange,
    handleLoadModels,
    handleSaveAll,
    handlePatchAISettings,
  } = useEditorAISettings({
    setStatusText,
  });

  const handleRunBatch = useCallback(async () => {
    if (generatorBusy) {
      await handleCancelActiveJob();
      return;
    }
    if (frames.length === 0) {
      showToast.error("Chưa có frame nào để chạy.");
      return;
    }
    setShowBatchRunChoiceModal(true);
  }, [
    frames.length,
    generatorBusy,
    handleCancelActiveJob,
  ]);

  const handleMoveFrame = async (frameIndex: number, direction: -1 | 1) => {
    closeFrameContextMenu();
    if (generatorBusy || jobLaunchPending || stoppingJob || importingType !== null || !project?.project_id) return;
    setJobLaunchPending(true);
    try {
      await ensureBeforeSnapshot("Không thể đổi thứ tự frame khi bản nháp chưa lưu được.");
      const current = await invoke<OrderedProject | null>("get_current_project");
      const args = frameMoveArgs(current, project.project_id, frames, frameIndex, direction);
      await invoke("reorder_scenes", args);
      await refreshWorkspaceState(true);
      setSelectedFrameIndex(frameIndex + direction);
    } catch (error) {
      showToast.error(String(error));
    } finally {
      setJobLaunchPending(false);
    }
  };

  const handleRetryFailed = useCallback(async () => {
    if (generatorBusy || jobLaunchPending || !project?.project_id) return;
    let submitted = false;
    setJobLaunchPending(true);
    try {
      await ensureBeforeSnapshot("Không thể thử lại khi bản nháp chưa lưu được.");
      const errors = await fetchJson<ApiResponse<{ error_frames: Array<{ scene_id: string; stage: string; error: string }>; total: number }>>("/pipeline/error-frames", { timeout: NO_TIMEOUT });
      const allErrors = errors.data?.error_frames ?? [];
      const narrationErrors = retryableFailuresForStage(allErrors, "narration");
      const ttsErrors = retryableFailuresForStage(allErrors, "tts");
      const selection = await new Promise<RetrySelection | null>((resolve) => {
        const prompt = {
          failed: {
            narration: narrationErrors.map(item => item.scene_id),
            tts: ttsErrors.map(item => item.scene_id),
          },
          resolve,
        };
        retryPromptRef.current = prompt;
        setRetryPrompt(prompt);
      });
      if (!selection) return;
      const { stage, sceneIds: targets } = selection;
      submitted = true;
      await submitRetry(project.project_id, targets, stage);
    } catch (reason) {
      if (submitted) {
        void refreshWorkspaceState(true).catch(() => undefined);
        void fetchErrorFrameCount();
      }
      showToast.error(reason instanceof Error ? reason.message : "Thử lại thất bại.");
    } finally {
      setJobLaunchPending(false);
    }
  }, [ensureBeforeSnapshot, fetchErrorFrameCount, generatorBusy, jobLaunchPending, project?.project_id, refreshWorkspaceState, setJobLaunchPending, submitRetry]);

  function setProjectDirtyState(dirty: boolean) {
    setProject((current) => (current ? { ...current, dirty } : current));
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
    if (importBusyRef.current || importingType !== null || generatorBusy || jobLaunchPending) return;
    importBusyRef.current = true;
    let awaitingImageOptions = false;
    try {
      const desktop = requireDesktopBridge("Nhập file");
      const filters = [];
      if (type === "images") filters.push({ name: "Ảnh", extensions: ["jpg", "jpeg", "png", "webp"] });
      else if (type === "videos") filters.push({ name: "Video", extensions: ["mp4", "mov", "avi", "mkv"] });
      else filters.push({ name: "Văn bản", extensions: ["txt", "srt"] });
      const resp = await desktop.browseFiles({ filters, multiple: type !== "text" });
      if (resp.ok && resp.paths && resp.paths.length > 0) {
        if (type === "images") {
          setImageImportSelection({ paths: resp.paths, projectId: currentProjectIdRef.current });
          awaitingImageOptions = true;
          return;
        }
        setJobLaunchPending(true);
        await ensureBeforeSnapshot("Không thể nhập file khi bản nháp chưa lưu được.");
        if (type === "text") setImportingType(type);
        setStatusText(`Đang nhập ${resp.paths.length} file (${type}).`);
        const endpoint = `/projects/current/frames/import-${type}`;
        const payload = type === "text" ? { file_path: resp.paths[0], append_mode: true } : { file_paths: resp.paths, append_mode: true };
        await fetchJson(endpoint, { method: "POST", body: JSON.stringify(payload) });
        setStatusText("Nhập xong.");
        await refreshWorkspaceState(true);
      }
    } catch (err) {
      logger.error("Nhập file thất bại", err, { type });
      const message = err instanceof Error ? err.message : `Nhập (${type}) thất bại.`;
      setStatusText(message);
      showToast.error(message);
    } finally {
      if (!awaitingImageOptions) {
        importBusyRef.current = false;
        setImportingType(null);
        setJobLaunchPending(false);
      }
    }
  }

  async function commitImageImport(options: ImageImportOptions) {
    const selection = imageImportSelection;
    setImageImportSelection(null);
    if (!selection || currentProjectIdRef.current !== selection.projectId) { importBusyRef.current = false; return; }
    setJobLaunchPending(true);
    setImportingType("images");
    try {
      await ensureBeforeSnapshot("Không thể nhập ảnh khi bản nháp chưa lưu được.");
      if (currentProjectIdRef.current !== selection.projectId) return;
      setStatusText(`Đang nhập ${selection.paths.length} ảnh.`);
      const payload = createImageImportPayload(selection.paths, options);
      const endpoint = "/projects/current/frames/import-images";
      const response = await fetchJson<ApiResponse<{ requires_duplicate_choice?: boolean; duplicates?: unknown[] }>>(endpoint, {
        method: "POST", body: JSON.stringify(payload),
      });
      if (response.data?.requires_duplicate_choice) {
        const choice = await new Promise<"skip" | "keep" | null>((resolve) => {
          const prompt = { count: response.data?.duplicates?.length ?? 0, resolve };
          duplicatePromptRef.current = prompt;
          setDuplicatePrompt(prompt);
        });
        if (choice === null || currentProjectIdRef.current !== selection.projectId) return;
        await fetchJson(endpoint, { method: "POST", body: JSON.stringify({ ...payload, duplicates: choice }) });
      }
      if (currentProjectIdRef.current !== selection.projectId) return;
      setStatusText("Nhập xong.");
      await refreshWorkspaceState(true);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "Không thể nhập ảnh.";
      setStatusText(message);
      showToast.error(message);
    } finally {
      importBusyRef.current = false;
      setImportingType(null);
      setJobLaunchPending(false);
    }
  }

  useEffect(() => () => {
    duplicatePromptRef.current?.resolve(null);
    retryPromptRef.current?.resolve(null);
  }, []);

  async function handleToolAction(toolId: string) {
    if (generatorBusy || jobLaunchPending || stoppingJob) return;
    console.log("EditorWorkspacePage: Tool clicked:", toolId);
    // Khi mở công cụ khác, tự động thu nhỏ popup render xuống góc để người dùng thao tác thoải mái
    window.dispatchEvent(new CustomEvent("mk-studio:minimize-render-modal"));
    if (toolId === "download-images") {
      onOpenDownload();
      return;
    }
    if (toolId === "crop-images") {
      onOpenCrop();
      return;
    }
    if (toolId === "merge-videos") {
      onOpenMergeVideos();
      return;
    }
    if (toolId === "story-memory") {
      setShowStoryMemoryModal(true);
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
    const menuHeight = 260;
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

  const handleRegenerateFrameTts = useCallback(async (sceneId: string) => {
    if (generatorBusy || jobLaunchPending || regeneratingTtsFrameId !== null) return;
    const frame = frames.find((item) => item.scene_id === sceneId);
    if (!frame?.text.trim()) {
      showToast.error("Khung này chưa có lời kể để tạo giọng.");
      return;
    }
    setRegeneratingTtsFrameId(sceneId);
    setJobLaunchPending(true);
    try {
      await ensureBeforeSnapshot("Không thể tạo giọng khi bản nháp chưa lưu được.");
      await fetchJson<ApiResponse<{ tts?: unknown }>>("/pipeline/tts-frame", {
        method: "POST",
        body: JSON.stringify({ project_id: project?.project_id, scene_id: sceneId }),
        timeout: NO_TIMEOUT,
      });
      await refreshWorkspaceState(true);
      await fetchErrorFrameCount();
      showToast.success("Đã tạo lại giọng cho khung.");
    } catch (reason) {
      await refreshWorkspaceState(true).catch(() => undefined);
      await fetchErrorFrameCount();
      const message = reason instanceof Error ? reason.message : "Không thể tạo lại giọng cho khung.";
      showToast.error(message);
    } finally {
      setRegeneratingTtsFrameId(null);
      setJobLaunchPending(false);
    }
  }, [ensureBeforeSnapshot, fetchErrorFrameCount, frames, generatorBusy, jobLaunchPending, project?.project_id, refreshWorkspaceState, regeneratingTtsFrameId, setJobLaunchPending]);

  const isPreviewMode = !project?.has_project;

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
          if (importingType === null) void handleSaveProject();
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
          if (selectedFrameRef.current && !generatorBusy && !jobLaunchPending && !stoppingJob) requestDeleteFrame(selectedFrameRef.current.index);
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [frameContextMenu, handleRunBatch, handleRunFrame, handleSaveProject, importingType, requestDeleteFrame]);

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

  const useVirtualizedFrameList = shouldVirtualizeFrameList(frames.length);
  const completedFrameIndices = useMemo<ReadonlySet<number>>(() => {
    return new Set(frames.filter((f) => f.text && f.text.length > 0).map((f) => f.index));
  }, [frames]);

  return (
    <section className="page page-editor">
      <ImageImportOptionsModal
        open={imageImportSelection !== null}
        selectedCount={imageImportSelection?.paths.length ?? 0}
        onCancel={() => { setImageImportSelection(null); importBusyRef.current = false; }}
        onImport={(options) => void commitImageImport(options)}
      />
      <DuplicateChoiceModal
        open={duplicatePrompt !== null}
        duplicateCount={duplicatePrompt?.count ?? 0}
        onCancel={() => { duplicatePrompt?.resolve(null); setDuplicatePrompt(null); duplicatePromptRef.current = null; }}
        onChoose={(choice) => { duplicatePrompt?.resolve(choice); setDuplicatePrompt(null); duplicatePromptRef.current = null; }}
      />
      <Modal open={retryPrompt !== null} onClose={() => { retryPrompt?.resolve(null); setRetryPrompt(null); retryPromptRef.current = null; }} panelClassName="image-import-modal" closeOnBackdropClick>
          <div className="modal-header">Chọn khung làm lại</div>
          <div className="modal-body">
            {retryPrompt && <FrameRetryPicker frames={frames} failed={retryPrompt.failed} onConfirm={selection => {
              retryPrompt.resolve(selection);
              setRetryPrompt(null);
              retryPromptRef.current = null;
            }} />}
          </div>
        <div className="modal-footer image-import-modal__duplicate-actions">
          <Button variant="ghost" onClick={() => { retryPrompt?.resolve(null); setRetryPrompt(null); retryPromptRef.current = null; }}>Hủy</Button>
        </div>
      </Modal>
      <EditorRibbon
        statusText={statusText}
        project={project}
        frames={frames}
        saveText={saveText}
        generatorBusy={generatorBusy}
        activeJobId={activeJobId}
        stoppingJob={stoppingJob}
        jobLaunchPending={jobLaunchPending}
        currentProcessingFrameIndex={currentProcessingFrameIndex}
        totalProcessingFrames={totalProcessingFrames}
        pipelineStage={pipelineStage}
        avgFrameTime={avgFrameTime}
        batchStartTime={batchStartTime}
        estimatedTimeMs={estimatedTimeMs}
        ttsPlaying={ttsPlaying}
        isPreviewMode={isPreviewMode}
        tools={tools}
        onOpenProject={() => void handleOpenProject()}
        openProjectPending={openProjectPending || imageImportSelection !== null || importingType === "images"}
        onSaveProject={() => { if (importingType === null) void handleSaveProject(); }}
        onImportFiles={(type) => void handleImportFiles(type)}
        importingType={importingType}
        onOpenAISettings={() => void openAISettingsModal()}
        onOpenRenderSettings={() => setShowRenderSettingsModal(true)}
        onToolAction={(toolId) => void handleToolAction(toolId)}
        onUndo={() => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) void handleUndo(); }}
        onRedo={() => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) void handleRedo(); }}
        onClearAll={() => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) setClearAllPending(true); }}
        onCloseProject={() => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) void handleCloseProject(); }}
        onToggleTtsCombined={toggleTtsCombined}
        onRunBatch={() => void handleRunBatch()}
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
        className={`editor-grid${useVirtualizedFrameList ? " editor-grid--virtualized" : ""}`}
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
            {useVirtualizedFrameList ? (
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
                onRegenerateTts={handleRegenerateFrameTts}
                regeneratingTtsFrameId={regeneratingTtsFrameId}
                onDeleteFrame={(index) => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) requestDeleteFrame(index); }}
                onFrameTextChange={handleFrameTextChange}
                draftTexts={draftTextsRef.current}
                draftTextsVersion={draftTextsVersion}
                narrationPreviews={narrationPreviews}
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
                onRegenerateTts={handleRegenerateFrameTts}
                regeneratingTtsFrameId={regeneratingTtsFrameId}
                onDeleteFrame={(index) => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) requestDeleteFrame(index); }}
                onFrameTextChange={handleFrameTextChange}
                draftTexts={draftTextsRef.current}
                draftTextsVersion={draftTextsVersion}
                narrationPreviews={narrationPreviews}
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
            disabled={!frameContextMenu.canProcess || generatorBusy || jobLaunchPending || stoppingJob}
            onClick={() => void handleProcessSingleFrame(frameContextMenu.frameIndex)}
          >
            Chạy khung này
          </Button>
          {([-1, 1] as const).map(direction => (
            <Button key={direction} variant="secondary" size="sm" className="frame-context-menu-item"
              disabled={generatorBusy || jobLaunchPending || stoppingJob || importingType !== null || !frames[frameContextMenu.frameIndex + direction]?.scene_id}
              onClick={() => void handleMoveFrame(frameContextMenu.frameIndex, direction)}>
              {direction === -1 ? "Di chuyển lên" : "Di chuyển xuống"}
            </Button>
          ))}
          <Button
            variant="secondary"
            size="sm"
            className="frame-context-menu-item"
            disabled={generatorBusy || jobLaunchPending || stoppingJob}
            onClick={() => {
              closeFrameContextMenu();
              if (!generatorBusy && !jobLaunchPending && !stoppingJob) void handleInsertFrame(frameContextMenu.frameIndex);
            }}
          >
            Chèn phía trên
          </Button>
          <Button
            variant="secondary"
            size="sm"
            className="frame-context-menu-item"
            disabled={generatorBusy || jobLaunchPending || stoppingJob}
            onClick={() => {
              closeFrameContextMenu();
              if (!generatorBusy && !jobLaunchPending && !stoppingJob) void handleInsertFrame(frameContextMenu.frameIndex + 1);
            }}
          >
            Chèn phía dưới
          </Button>
          <Button
            variant="secondary"
            size="sm"
            className="frame-context-menu-item"
            disabled={!frameContextMenu.canDelete || generatorBusy || jobLaunchPending || stoppingJob}
            onClick={() => {
              closeFrameContextMenu();
              if (!generatorBusy && !jobLaunchPending && !stoppingJob) requestDeleteFrame(frameContextMenu.frameIndex);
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
        frames={frames}
        renderVideoJob={renderVideoJob}
        renderMode={renderMode}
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
        handleLoadModels={handleLoadModels}
        handleSaveAll={handleSaveAll}
        handlePatchAISettings={handlePatchAISettings}
        frameDeletePending={frameDeletePending}
        setFrameDeletePending={setFrameDeletePending}
        confirmDeleteFrame={async () => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) await confirmDeleteFrame(); }}
        clearAllPending={clearAllPending}
        setClearAllPending={setClearAllPending}
        confirmClearAllFrames={async () => { if (!generatorBusy && !jobLaunchPending && !stoppingJob) await confirmClearAllFrames(); }}
        closeProjectDiscardPending={closeProjectDiscardPending}
        setCloseProjectDiscardPending={setCloseProjectDiscardPending}
        handleDiscardCloseProject={handleDiscardCloseProject}
        setStatusText={setStatusText}
        showBatchRunChoiceModal={showBatchRunChoiceModal}
        setShowBatchRunChoiceModal={setShowBatchRunChoiceModal}
        continueReviewStartIndex={continueReviewStartIndex}
        hasAnyFrameText={hasAnyFrameText}
        queueBatchRun={queueBatchRun}
        queueFullRender={queueFullRender}
        handleCancelActiveJob={handleCancelActiveJob}
        stoppingJob={stoppingJob}
        estimatedTimeMs={estimatedTimeMs}
      />


    </section>
  );
}
