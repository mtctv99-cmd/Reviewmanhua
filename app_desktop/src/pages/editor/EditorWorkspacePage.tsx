import { type MouseEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { fetchJson, getBackendUrl } from "../../api/client";
import { useDialogA11y } from "../../hooks/useDialogA11y";
import { useEventStream, type JobEvent } from "../../hooks/useEventStream";

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

type Frame = {
  id: number;
  index: number;
  image: string | null;
  video_reup: string | null;
  text: string;
  text_export: string;
  pipeline_state: {
    status?: string;
    error?: string;
    caption?: string;
    needs_review?: boolean;
  };
};

type ProjectSummary = {
  name: string;
  path: string | null;
  has_project: boolean;
  frame_count: number;
  dirty: boolean;
};

type ToolItem = {
  id: string;
  title: string;
  kind: string;
};

type AIModelRoles = {
  vision_facts: string;
  text_filter_translate: string;
  narrator: string;
  chapter_writer: string;
  embedding: string;
  crop_agent: string;
};

type AISettings = {
  provider: string;
  provider_name: string;
  base_url: string;
  api_key: string;
  preset: "fast" | "balanced" | "best_quality";
  auto_fallback: boolean;
  fallback_model: string;
  models: AIModelRoles;
};

type AIModelCatalog = {
  models: string[];
  count: number;
};

type AISettingsTestItem = {
  ok: boolean;
  model?: string;
  message: string;
};

type AISettingsTestResult = {
  connection: {
    ok: boolean;
    message: string;
  };
  roles: {
    vision_facts: AISettingsTestItem;
    text_filter_translate: AISettingsTestItem;
    narrator: AISettingsTestItem;
    chapter_writer: AISettingsTestItem;
    embedding: AISettingsTestItem;
    crop_agent: AISettingsTestItem;
  };
  all_ok: boolean;
};

type FrameContextMenuState = {
  x: number;
  y: number;
  frameIndex: number;
  canProcess: boolean;
};

type RibbonTab = "home" | "import" | "tool" | "settings";

const STATUS_IDLE = "Sẵn sàng";

const RIBBON_TAB_LABELS: Record<RibbonTab, string> = {
  home: "Trang chủ",
  import: "Nhập",
  tool: "Công cụ",
  settings: "Cài đặt",
};

const TOOL_TITLE_VI: Record<string, string> = {
  "ai-settings": "Cài đặt AI",
  "text-validation": "Kiểm tra văn bản",
  "download-images": "Tải ảnh",
  "crop-images": "Cắt ảnh",
};

function toolTitle(tool: ToolItem): string {
  return TOOL_TITLE_VI[tool.id] ?? tool.title;
}

const EMPTY_AI_SETTINGS: AISettings = {
  provider: "openai_compatible",
  provider_name: "OpenAI Compatible",
  base_url: "https://api.openai.com/v1",
  api_key: "",
  preset: "balanced",
  auto_fallback: true,
  fallback_model: "",
  models: {
    vision_facts: "gpt-5-mini",
    text_filter_translate: "gpt-5-mini",
    narrator: "gpt-5.4",
    chapter_writer: "gpt-5.4",
    embedding: "text-embedding-3-small",
    crop_agent: "gpt-5-mini",
  },
};

function normalizeAISettings(value?: Partial<AISettings> | null): AISettings {
  const models: Partial<AIModelRoles> = value?.models ?? {};
  return {
    provider: value?.provider?.trim() || EMPTY_AI_SETTINGS.provider,
    provider_name: value?.provider_name?.trim() || EMPTY_AI_SETTINGS.provider_name,
    base_url: value?.base_url?.trim() || EMPTY_AI_SETTINGS.base_url,
    api_key: value?.api_key ?? "",
    preset: value?.preset || EMPTY_AI_SETTINGS.preset,
    auto_fallback: value?.auto_fallback ?? EMPTY_AI_SETTINGS.auto_fallback,
    fallback_model: value?.fallback_model?.trim() || EMPTY_AI_SETTINGS.fallback_model,
    models: {
      vision_facts: models.vision_facts?.trim() || EMPTY_AI_SETTINGS.models.vision_facts,
      text_filter_translate:
        models.text_filter_translate?.trim() || EMPTY_AI_SETTINGS.models.text_filter_translate,
      narrator: models.narrator?.trim() || EMPTY_AI_SETTINGS.models.narrator,
      chapter_writer: models.chapter_writer?.trim() || EMPTY_AI_SETTINGS.models.chapter_writer,
      embedding: models.embedding?.trim() || EMPTY_AI_SETTINGS.models.embedding,
      crop_agent: models.crop_agent?.trim() || EMPTY_AI_SETTINGS.models.crop_agent,
    },
  };
}

type EditorWorkspaceProps = {
  onBack?: () => void;
  onOpenDownload: () => void;
  onOpenCrop: () => void;
  hasCropSession: boolean;
  refreshToken?: number;
};

export function EditorWorkspacePage({
  onBack,
  onOpenDownload,
  onOpenCrop,
  hasCropSession,
  refreshToken,
}: EditorWorkspaceProps) {
  const [frames, setFrames] = useState<Frame[]>([]);
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [tools, setTools] = useState<ToolItem[]>([]);
  const [activeTab, setActiveTab] = useState<RibbonTab>("home");
  const [selectedFrameIndex, setSelectedFrameIndex] = useState(0);
  const [statusText, setStatusText] = useState(STATUS_IDLE);
  const [saveText, setSaveText] = useState("Lưu");
  const [showAISettingsModal, setShowAISettingsModal] = useState(false);
  const [aiSettings, setAiSettings] = useState<AISettings>(EMPTY_AI_SETTINGS);
  const [availableModels, setAvailableModels] = useState<string[]>([]);
  const [aiSettingsLoading, setAiSettingsLoading] = useState(false);
  const [aiSettingsSaving, setAiSettingsSaving] = useState(false);
  const [aiSettingsTesting, setAiSettingsTesting] = useState(false);
  const [aiSettingsError, setAiSettingsError] = useState("");
  const [aiModelsStatus, setAiModelsStatus] = useState("Bạn có thể tải danh sách model hoặc nhập tay.");
  const [aiModelsStatusTone, setAiModelsStatusTone] = useState<"neutral" | "success" | "error">("neutral");
  const [useManualModelEntry, setUseManualModelEntry] = useState(true);
  const [aiTestResult, setAiTestResult] = useState<AISettingsTestResult | null>(null);
  const [frameContextMenu, setFrameContextMenu] = useState<FrameContextMenuState | null>(null);
  const [processingFrameIndex, setProcessingFrameIndex] = useState<number | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [stoppingJob, setStoppingJob] = useState(false);
  const jobEvents = useEventStream();
  const lastProgressRefreshAtRef = useRef(0);
  const frameAutosaveQueueRef = useRef<Map<number, Promise<void>>>(new Map());
  const frameTextRevisionRef = useRef<Map<number, number>>(new Map());
  const pendingAutosaveCountRef = useRef(0);
  const saveTextResetTimerRef = useRef<number | null>(null);
  const lastAutosaveSucceededRef = useRef(true);
  const aiSettingsDialogRef = useRef<HTMLDivElement>(null);

  const closeAISettingsModal = useCallback(() => {
    if (aiSettingsSaving || aiSettingsTesting) return;
    setShowAISettingsModal(false);
    setAiSettingsError("");
    setAiModelsStatus("Bạn có thể tải danh sách model hoặc nhập tay.");
    setAiModelsStatusTone("neutral");
    setUseManualModelEntry(true);
    setAiTestResult(null);
  }, [aiSettingsSaving, aiSettingsTesting]);

  useDialogA11y({
    open: showAISettingsModal,
    onClose: closeAISettingsModal,
    containerRef: aiSettingsDialogRef,
  });

  function clearSaveTextResetTimer() {
    if (saveTextResetTimerRef.current !== null) {
      window.clearTimeout(saveTextResetTimerRef.current);
      saveTextResetTimerRef.current = null;
    }
  }

  function setProjectDirtyState(dirty: boolean) {
    setProject((current) => (current ? { ...current, dirty } : current));
  }

  function finalizeAutosaveState() {
    clearSaveTextResetTimer();
    if (lastAutosaveSucceededRef.current) {
      setSaveText("Đã lưu");
      setProjectDirtyState(false);
      saveTextResetTimerRef.current = window.setTimeout(() => {
        setSaveText("Lưu");
        saveTextResetTimerRef.current = null;
      }, 1200);
      return;
    }
    setSaveText("Lỗi");
    setProjectDirtyState(true);
    saveTextResetTimerRef.current = window.setTimeout(() => {
      setSaveText("Lưu");
      saveTextResetTimerRef.current = null;
    }, 1800);
  }

  function queueFrameTextAutosave(
    frameIndex: number,
    text: string,
    revision: number,
  ) {
    pendingAutosaveCountRef.current += 1;
    clearSaveTextResetTimer();
    setSaveText("Đang lưu...");

    const queue = frameAutosaveQueueRef.current;
    const previous = queue.get(frameIndex) ?? Promise.resolve();
    const next = previous
      .catch(() => undefined)
      .then(async () => {
        const response = await fetchJson<ApiResponse<Frame>>(
          `/projects/current/frames/${frameIndex}`,
          {
            method: "PATCH",
            body: JSON.stringify({ text }),
          },
        );
        lastAutosaveSucceededRef.current = true;
        if (frameTextRevisionRef.current.get(frameIndex) !== revision || !response.data) {
          return;
        }
        setFrames((current) =>
          current.map((frame) =>
            frame.index === frameIndex
              ? {
                ...frame,
                ...response.data,
                text: response.data.text ?? text,
              }
              : frame,
          ),
        );
      })
      .catch((reason) => {
        lastAutosaveSucceededRef.current = false;
        setStatusText(reason instanceof Error ? reason.message : "Tự lưu thất bại.");
        setProjectDirtyState(true);
      })
      .finally(() => {
        pendingAutosaveCountRef.current = Math.max(
          0,
          pendingAutosaveCountRef.current - 1,
        );
        if (queue.get(frameIndex) === next) {
          queue.delete(frameIndex);
        }
        if (pendingAutosaveCountRef.current === 0) {
          finalizeAutosaveState();
        }
      });

    queue.set(frameIndex, next);
  }

  function handleFrameTextChange(frameIndex: number, frameId: number, text: string) {
    frameTextRevisionRef.current.set(
      frameIndex,
      (frameTextRevisionRef.current.get(frameIndex) ?? 0) + 1,
    );
    const revision = frameTextRevisionRef.current.get(frameIndex) ?? 0;
    lastAutosaveSucceededRef.current = true;
    setProjectDirtyState(true);
    setFrames((current) =>
      current.map((frame) =>
        frame.id === frameId
          ? {
            ...frame,
            text,
          }
          : frame,
      ),
    );
    queueFrameTextAutosave(frameIndex, text, revision);
  }

  async function refreshWorkspaceState() {
    const [projectResponse, frameResponse] = await Promise.all([
      fetchJson<ApiResponse<ProjectSummary>>("/projects/current").catch(() => null),
      fetchJson<ApiResponse<Frame[]>>("/projects/current/frames").catch(() => null),
    ]);
    if (projectResponse?.data) {
      setProject(projectResponse.data);
    }
    if (frameResponse?.data) {
      setFrames(frameResponse.data);
    }
  }

  useEffect(() => {
    void refreshWorkspaceState().catch(() => {
      setProject(null);
      setFrames([]);
    });
    fetchJson<ApiResponse<ToolItem[]>>("/tools")
      .then((response) => setTools(response.data ?? []))
      .catch(() => setTools([]));
  }, []);

  useEffect(() => {
    if (refreshToken === undefined) {
      return;
    }
    void refreshWorkspaceState().catch(() => {
      setStatusText("Không thể làm mới dự án sau khi nhập.");
    });
  }, [refreshToken]);

  useEffect(
    () => () => {
      clearSaveTextResetTimer();
    },
    [],
  );

  useEffect(() => {
    if (frames.length === 0) {
      setSelectedFrameIndex(0);
      return;
    }
    if (selectedFrameIndex >= frames.length) {
      setSelectedFrameIndex(frames.length - 1);
    }
  }, [frames, selectedFrameIndex]);

  useEffect(() => {
    const latestEvent = jobEvents[0];
    if (!latestEvent) {
      return;
    }
    if (activeJobId && latestEvent.id !== activeJobId) {
      return;
    }

    console.log("editor_apply_job_event", latestEvent);
    const nextStatus = latestEvent.error
      ? `${latestEvent.message ?? latestEvent.type}: ${latestEvent.error}`
      : latestEvent.message || `${latestEvent.type} ${latestEvent.status}`;
    setStatusText(nextStatus);

    if (latestEvent.type === "pipeline.run-batch") {
      const frameMatch = /frame\s+(\d+)\s*\/\s*(\d+)/i.exec(latestEvent.message ?? "");
      if (frameMatch) {
        const frameNumber = Number.parseInt(frameMatch[1] ?? "", 10);
        if (!Number.isNaN(frameNumber) && frameNumber > 0) {
          setProcessingFrameIndex(frameNumber - 1);
        }
      }
    }

    if (latestEvent.status === "running") {
      const now = Date.now();
      if (now - lastProgressRefreshAtRef.current >= 700) {
        lastProgressRefreshAtRef.current = now;
        void refreshWorkspaceState();
      }
    }

    if (latestEvent.status === "completed" || latestEvent.status === "failed" || latestEvent.status === "cancelled") {
      setActiveJobId(null);
      setProcessingFrameIndex(null);
      setStoppingJob(false);
      lastProgressRefreshAtRef.current = 0;
      void refreshWorkspaceState();
    }
  }, [jobEvents, activeJobId]);

  const generatorBusy = activeJobId !== null;
  const generatorLabel = stoppingJob
    ? "Đang dừng..."
    : generatorBusy
      ? "Dừng"
      : "Chạy hàng loạt";


  async function handleRunBatch() {
    if (generatorBusy) {
      await handleCancelActiveJob();
      return;
    }
    console.log("generator_batch_click", {
      frameCount: frames.length,
      timestamp: new Date().toISOString(),
    });
    setStatusText("Đang xếp hàng chạy hàng loạt…");
    setProcessingFrameIndex(frames.length > 0 ? 0 : null);
    try {
      const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/run-batch", {
        method: "POST",
        body: JSON.stringify({ force: true, dry_run: false }),
      });
      setActiveJobId(response.data?.id ?? null);
      setStatusText("Đã xếp hàng tạo lại hàng loạt.");
    } catch (reason) {
      setProcessingFrameIndex(null);
      setStatusText(reason instanceof Error ? reason.message : "Chạy hàng loạt thất bại.");
    }
  }

  async function handleCancelActiveJob() {
    if (!activeJobId) return;
    console.log("generator_cancel_click", {
      jobId: activeJobId,
      timestamp: new Date().toISOString(),
    });
    setStoppingJob(true);
    setStatusText("Đang dừng tác vụ…");
    try {
      await fetchJson<ApiResponse<Record<string, unknown>>>(`/pipeline/cancel-job/${activeJobId}`, {
        method: "POST",
      });
      setStatusText("Đã yêu cầu dừng.");
    } catch (reason) {
      setStoppingJob(false);
      setStatusText(reason instanceof Error ? reason.message : "Hủy tác vụ thất bại.");
    }
  }

  async function handleRunFrame(frameIndex: number) {
    console.log("generator_frame_click", {
      frameIndex,
      timestamp: new Date().toISOString(),
    });
    setSelectedFrameIndex(frameIndex);
    setStatusText(`Đang xếp hàng frame ${frameIndex + 1}…`);
    setProcessingFrameIndex(frameIndex);
    try {
      const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/run-frame", {
        method: "POST",
        body: JSON.stringify({
          frame_index: frameIndex,
          force: true,
          dry_run: false,
        }),
      });
      setActiveJobId(response.data?.id ?? null);
      setStatusText(`Đã xếp hàng frame ${frameIndex + 1}.`);
    } catch (reason) {
      setProcessingFrameIndex(null);
      setStatusText(reason instanceof Error ? reason.message : "Chạy frame thất bại.");
    }
  }

  async function handleWindowAction(action: "min" | "max" | "close") {
    const desktop = window.mkStudioDesktop;
    if (!desktop?.windowAction) {
      console.warn("windowAction không có (không chạy trong Electron preload).");
      if (action === "close") {
        window.close();
      }
      return;
    }
    try {
      console.log("renderer_window_action_click", {
        action,
        selectedFrameIndex,
        timestamp: new Date().toISOString(),
      });
      await desktop.windowAction(action);
    } catch (reason) {
      console.error("windowAction thất bại:", reason);
      if (action === "close") {
        window.close();
      }
    }
  }

  async function handleImportFiles(type: "images" | "videos" | "text") {
    try {
      const filters = [];
      if (type === "images") filters.push({ name: "Images", extensions: ["jpg", "jpeg", "png", "webp"] });
      else if (type === "videos") filters.push({ name: "Videos", extensions: ["mp4", "mov", "avi", "mkv"] });
      else filters.push({ name: "Text", extensions: ["txt", "srt"] }); // Đổi json thành srt cho đúng support hiện tại

      const resp = await window.mkStudioDesktop.browseFiles({ filters, multiple: type !== "text" });

      if (resp.ok && resp.paths && resp.paths.length > 0) {
        setStatusText(`Đang nhập ${resp.paths.length} tệp (${type})…`);

        let endpoint = `/projects/current/frames/import-${type}`;
        let payload: any = { file_paths: resp.paths, append_mode: true };

        // API text yêu cầu file_path dạng chuỗi đơn, không phải array
        if (type === "text") {
          payload = { file_path: resp.paths[0], append_mode: true };
        }

        await fetchJson(endpoint, {
          method: "POST",
          body: JSON.stringify(payload),
        });

        setStatusText("Nhập xong.");

        await refreshWorkspaceState();

        // Chuyển về Home Tab sau khi import xong
        setActiveTab("home");
      }
    } catch (err) {
      console.error(err);
      setStatusText(`Nhập (${type}) thất bại.`);
    }
  }

  async function handleSaveProject() {
    clearSaveTextResetTimer();
    setSaveText("Đang lưu...");
    try {
      await fetchJson<ApiResponse<ProjectSummary>>("/projects/save", {
        method: "POST",
        body: JSON.stringify({ path: project?.path ?? null }),
      });
      lastAutosaveSucceededRef.current = true;
      finalizeAutosaveState();
    } catch (reason) {
      lastAutosaveSucceededRef.current = false;
      setSaveText(reason instanceof Error ? reason.message : "Lưu thất bại");
      saveTextResetTimerRef.current = window.setTimeout(() => {
        setSaveText("Lưu");
        saveTextResetTimerRef.current = null;
      }, 1800);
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
    if (!selectedFrame) {
      setStatusText("Hãy chọn một dòng để thực hiện.");
      return;
    }
    setStatusText(`Đang chạy ${TOOL_TITLE_VI[toolId] ?? toolId}…`);
    try {
      await fetchJson(`/tools/${toolId}/run`, {
        method: "POST",
        body: JSON.stringify({
          payload: {
            frame_index: selectedFrame.index,
          },
        }),
      });
      setStatusText(`${TOOL_TITLE_VI[toolId] ?? toolId} xong.`);
      // Refresh frame
      const resp = await fetchJson<ApiResponse<Frame>>(`/projects/current/frames/${selectedFrame.index}`);
      if (resp.data) {
        setFrames(prev => prev.map(f => f.index === selectedFrame.index ? resp.data : f));
      }
    } catch {
      setStatusText(`${TOOL_TITLE_VI[toolId] ?? toolId} thất bại.`);
    }
  }

  async function handleDeleteFrame(index: number) {
    if (!window.confirm("Bạn có chắc muốn xóa dòng này?")) return;
    try {
      await fetchJson(`/projects/current/frames/${index}/delete`, { method: "POST" });
      setFrames(prev => prev.filter(f => f.index !== index).map((f, i) => ({ ...f, index: i })));
      if (selectedFrameIndex >= frames.length - 1) setSelectedFrameIndex(Math.max(0, frames.length - 2));
      await refreshWorkspaceState();
    } catch {
      setStatusText("Xóa dòng thất bại.");
    }
  }

  async function handleInsertFrame(index: number) {
    try {
      const resp = await fetchJson<ApiResponse<Frame>>(`/projects/current/frames`, {
        method: "POST",
        body: JSON.stringify({ insert_at: index }),
      });
      if (resp.data) {
        const newFrames = [...frames];
        newFrames.splice(index, 0, resp.data);
        setFrames(newFrames.map((f, i) => ({ ...f, index: i })));
      }
    } catch {
      setStatusText("Thêm dòng thất bại.");
    }
  }

  function closeFrameContextMenu() {
    setFrameContextMenu(null);
  }

  function handleFrameContextMenu(
    event: MouseEvent<HTMLDivElement>,
    frame: Frame,
  ) {
    event.preventDefault();
    setSelectedFrameIndex(frame.index);

    const menuWidth = 196;
    const menuHeight = 60;
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;

    setFrameContextMenu({
      x: Math.min(event.clientX, viewportWidth - menuWidth - 12),
      y: Math.min(event.clientY, viewportHeight - menuHeight - 12),
      frameIndex: frame.index,
      canProcess: Boolean(frame.image),
    });
  }

  async function handleProcessSingleFrame(frameIndex: number) {
    closeFrameContextMenu();
    await handleRunFrame(frameIndex);
  }

  async function openAISettingsModal() {
    setShowAISettingsModal(true);
    setAiSettingsLoading(true);
    setAiSettingsError("");
    setAiModelsStatus("Bạn có thể tải danh sách model hoặc nhập tay.");
    setAiModelsStatusTone("neutral");
    setUseManualModelEntry(true);
    setAiTestResult(null);
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai");
      setAiSettings(normalizeAISettings(response.data));
      setAvailableModels([]);
    } catch (reason) {
      setAiSettings(normalizeAISettings());
      setAiSettingsError(
        reason instanceof Error ? reason.message : "Không tải được cấu hình AI.",
      );
      setAiModelsStatus("Không tải được cấu hình cũ. Bạn vẫn có thể nhập lại.");
      setAiModelsStatusTone("error");
    } finally {
      setAiSettingsLoading(false);
    }
  }

  function handleAISettingsFieldChange<
    K extends "provider_name" | "base_url" | "api_key" | "fallback_model" | "auto_fallback",
  >(field: K, value: AISettings[K]) {
    setAiSettings((current) => ({
      ...current,
      [field]: value,
    }));
  }

  function handleAIPresetChange(value: AISettings["preset"]) {
    setAiSettings((current) => ({
      ...current,
      preset: value,
    }));
  }

  function handleAIModelFieldChange(field: keyof AIModelRoles, value: string) {
    setAiSettings((current) => ({
      ...current,
      models: {
        ...current.models,
        [field]: value,
      },
    }));
  }

  async function handleLoadModels() {
    setAiSettingsError("");
    setAiModelsStatus("Đang tải danh sách model...");
    setAiModelsStatusTone("neutral");
    try {
      const response = await fetchJson<ApiResponse<AIModelCatalog>>("/settings/ai/load-models", {
        method: "POST",
        body: JSON.stringify({
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
        }),
      });
      const nextModels = response.data?.models ?? [];
      setAvailableModels(nextModels);
      setAiModelsStatus(`Đã tải ${response.data?.count ?? nextModels.length} model.`);
      setAiModelsStatusTone("success");
      setUseManualModelEntry(false);
    } catch (reason) {
      setAvailableModels([]);
      setAiModelsStatus(
        reason instanceof Error
          ? reason.message
          : "Không tải được danh sách model. Bạn vẫn có thể nhập tay.",
      );
      setAiModelsStatusTone("error");
      setUseManualModelEntry(true);
    }
  }

  async function handleSaveAISettings() {
    setAiSettingsSaving(true);
    setAiSettingsError("");
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai", {
        method: "POST",
        body: JSON.stringify({
          provider_name: aiSettings.provider_name,
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
          preset: aiSettings.preset,
          auto_fallback: aiSettings.auto_fallback,
          fallback_model: aiSettings.fallback_model,
          models: aiSettings.models,
        }),
      });
      setAiSettings(normalizeAISettings(response.data));
      setShowAISettingsModal(false);
      setStatusText("Đã lưu cài đặt AI");
      window.setTimeout(() => setStatusText(STATUS_IDLE), 1600);
    } catch (reason) {
      setAiSettingsError(
        reason instanceof Error ? reason.message : "Lưu cấu hình AI thất bại.",
      );
    } finally {
      setAiSettingsSaving(false);
    }
  }

  async function handleTestAISettings() {
    setAiSettingsTesting(true);
    setAiSettingsError("");
    setAiTestResult(null);
    try {
      const response = await fetchJson<ApiResponse<AISettingsTestResult>>("/settings/ai/test", {
        method: "POST",
        body: JSON.stringify({
          provider_name: aiSettings.provider_name,
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
          preset: aiSettings.preset,
          auto_fallback: aiSettings.auto_fallback,
          fallback_model: aiSettings.fallback_model,
          models: aiSettings.models,
        }),
      });
      setAiTestResult(response.data ?? null);
    } catch (reason) {
      setAiSettingsError(
        reason instanceof Error ? reason.message : "Kiểm tra cấu hình AI thất bại.",
      );
    } finally {
      setAiSettingsTesting(false);
    }
  }

  const isPreviewMode = !project?.has_project;
  const selectedFrame = frames[selectedFrameIndex] ?? null;
  const contextualTools = useMemo(
    () => tools.filter((tool) => tool.kind === "contextual"),
    [tools],
  );

  function getModelSelectOptions(currentValue: string) {
    const normalizedCurrent = currentValue.trim();
    const baseOptions = availableModels.filter((modelName) => modelName.trim());
    if (!normalizedCurrent || baseOptions.includes(normalizedCurrent)) {
      return baseOptions;
    }
    return [normalizedCurrent, ...baseOptions];
  }

  function renderModelField(
    field: keyof AIModelRoles,
    label: string,
    placeholder: string,
  ) {
    const currentValue = aiSettings.models[field];
    const hasLoadedOptions = availableModels.length > 0 && !useManualModelEntry;
    const optionList = getModelSelectOptions(currentValue);

    if (hasLoadedOptions) {
      return (
        <div className="input-group-modern">
          <label htmlFor={`ai-model-${field}`}>{label}</label>
          <select
            id={`ai-model-${field}`}
            className="modern-select"
            value={currentValue}
            onChange={(event) => handleAIModelFieldChange(field, event.target.value)}
            disabled={aiSettingsLoading || aiSettingsSaving}
          >
            {optionList.map((modelName) => (
              <option key={`${field}-${modelName}`} value={modelName}>
                {modelName}
              </option>
            ))}
          </select>
        </div>
      );
    }

    return (
      <div className="input-group-modern">
        <label htmlFor={`ai-model-${field}`}>{label}</label>
        <input
          id={`ai-model-${field}`}
          value={currentValue}
          onChange={(event) => handleAIModelFieldChange(field, event.target.value)}
          placeholder={placeholder}
          disabled={aiSettingsLoading || aiSettingsSaving}
        />
      </div>
    );
  }

  // Keyboard Shortcuts handler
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
          handleSaveProject();
          return;
        }
        if (e.key === "Enter") {
          e.preventDefault();
          if (selectedFrame) handleRunFrame(selectedFrame.index);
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
          setSelectedFrameIndex(prev => (frames.length > 0 ? Math.min(frames.length - 1, prev + 1) : 0));
        } else if (e.key === "Delete") {
          e.preventDefault();
          if (selectedFrame) handleDeleteFrame(selectedFrame.index);
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [frames, selectedFrame, saveText, project, frameContextMenu]);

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
          <div className="ribbon-group">
            <div className="ribbon-actions large">
              <button className="ribbon-button primary-accent" type="button" onClick={onBack}>
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /><line x1="12" y1="18" x2="12" y2="12" /><line x1="9" y1="15" x2="15" y2="15" /></svg>
                <span>Mới</span>
              </button>
              <button className="ribbon-button" type="button" onClick={onBack}>
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" /></svg>
                <span>Mở</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                disabled={isPreviewMode}
                onClick={() => void handleSaveProject()}
              >
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z" /><polyline points="17 21 17 13 7 13 7 21" /><polyline points="7 3 7 8 15 8" /></svg>
                <span>{saveText}</span>
              </button>
              <button
                type="button"
                className="ribbon-button"
                onClick={async () => {
                  try {
                    await fetchJson("/projects/close", { method: "POST", body: JSON.stringify({ save_changes: true }) });
                    onBack?.();
                  } catch (err) {
                    onBack?.();
                  }
                }}
              >
                <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
                <span>Đóng dự án</span>
              </button>
            </div>
            <div className="ribbon-group-label">Dự án</div>
          </div>
          <div className="ribbon-group">
            <div className="ribbon-actions">
              <button type="button" className="ribbon-button">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 7v6h6" /><path d="M21 17a9 9 0 0 1-9 9 9 9 0 0 1-6-2.3L3 13" /></svg>
                <span>Hoàn tác</span>
              </button>
              <button type="button" className="ribbon-button">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 7v6h-6" /><path d="M3 17a9 9 0 0 0 9 9 9 9 0 0 0 6-2.3L21 13" /></svg>
                <span>Làm lại</span>
              </button>
            </div>
          </div>
        </>
      );
    }

    if (activeTab === "import") {
      return (
        <>
          <div className="ribbon-group">
            <div className="ribbon-actions">
              <button type="button" className="ribbon-button" onClick={() => void handleImportFiles("images")}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="18" height="18" rx="2" ry="2" /><circle cx="8.5" cy="8.5" r="1.5" /><polyline points="21 15 16 10 5 21" /></svg>
                <span>Ảnh</span>
              </button>
              <button type="button" className="ribbon-button" onClick={() => void handleImportFiles("text")}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /><line x1="16" y1="13" x2="8" y2="13" /><line x1="16" y1="17" x2="8" y2="17" /><polyline points="10 9 9 9 8 9" /></svg>
                <span>Văn bản</span>
              </button>
            </div>
          </div>
        </>
      );
    }

    if (activeTab === "settings") {
      return (
        <>
          <div className="ribbon-group">
            <div className="ribbon-actions">
              <button
                type="button"
                className="ribbon-button primary-accent"
                onClick={() => void openAISettingsModal()}
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" /></svg>
                <span>Cài đặt AI</span>
              </button>
              <button type="button" className="ribbon-button">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" /><circle cx="12" cy="7" r="4" /></svg>
                <span>Tài khoản</span>
              </button>
              <button type="button" className="ribbon-button">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" /></svg>
                <span>Tùy chọn</span>
              </button>
              <button type="button" className="ribbon-button">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38" /></svg>
                <span>Cập nhật</span>
              </button>
            </div>
          </div>
        </>
      );
    }

    if (activeTab === "tool") {
      return (
        <>
          <div className="ribbon-group">
            <div className="ribbon-actions">
              {contextualTools.length > 0 ? (
                contextualTools.map((tool) => (
                  <button
                    key={tool.id}
                    type="button"
                    className="ribbon-button"
                    disabled={tool.id !== "download-images" && tool.id !== "crop-images" && !selectedFrame}
                    onClick={() => void handleToolAction(tool.id)}
                    title={
                      tool.id === "crop-images" && !hasCropSession
                        ? "Chưa có ảnh đã tải — dùng «Tải ảnh» trước"
                        : undefined
                    }
                  >
                    <svg
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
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
    <section className="page page-editor">
      <section className="ribbon-shell">
        <div className="custom-titlebar">
          <div className="titlebar-logo">
            MK STUDIO
            <div className="titlebar-status-group">
              {statusText !== STATUS_IDLE && (
                <span
                  className="status-indicator working blink processing-indicator"
                  aria-label={statusText}
                  title={statusText}
                />
              )}
              <span className={`status-indicator ${project?.dirty ? 'dirty' : 'saved'}`}>
                {project?.dirty ? "● Chưa lưu" : "✓ Đã lưu"}
              </span>
            </div>
          </div>
          <div className="titlebar-drag-region"></div>
          <div className="window-controls">
            <button type="button" className="window-control-btn min" title="Thu nhỏ" onClick={() => void handleWindowAction("min")}>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="5" y1="12" x2="19" y2="12" /></svg>
            </button>
            <button type="button" className="window-control-btn max" title="Phóng to" onClick={() => void handleWindowAction("max")}>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="5" y="5" width="14" height="14" rx="2" /></svg>
            </button>
            <button type="button" className="window-control-btn close" title="Đóng" onClick={() => void handleWindowAction("close")}>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
            </button>
          </div>
        </div>
        <div className="ribbon-tabs">
          {(["home", "import", "tool", "settings"] as RibbonTab[]).map((tab) => (
            <button
              key={tab}
              type="button"
              className={activeTab === tab ? "ribbon-tab active" : "ribbon-tab"}
              onClick={() => setActiveTab(tab)}
            >
              {tab === "home" && <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" /><polyline points="9 22 9 12 15 12 15 22" /></svg>}
              {tab === "import" && <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><polyline points="17 8 12 3 7 8" /><line x1="12" y1="3" x2="12" y2="15" /></svg>}
              {tab === "tool" && <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3v12" /><path d="M8 11l4 4 4-4" /><path d="M5 21h14" /></svg>}
              {tab === "settings" && <svg className="ribbon-tab-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" /></svg>}
              {RIBBON_TAB_LABELS[tab]}
            </button>
          ))}
        </div>
        <div className="ribbon-panel">
          <div className="ribbon-panel-content">{renderRibbonContent()}</div>
          <div className="ribbon-panel-fixed">
            <div className="ribbon-group">
              <div className="ribbon-actions large">
                <button
                  type="button"
                  className={generatorBusy ? "ribbon-button generator-giant-btn generator-stop-btn" : "ribbon-button generator-giant-btn"}
                  onClick={() => void handleRunBatch()}
                >
                  <span>{generatorLabel}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </section>



      <div className="editor-grid">
        {frames.length === 0 ? (
          <div className="empty-state">
            <p>Dự án đang trống. Hãy nhập ảnh hoặc văn bản từ tab Nhập.</p>
          </div>
        ) : (
          frames.map((frame) => (
            <div
              key={frame.id}
              className={`frame-row ${selectedFrameIndex === frame.index ? 'active' : ''} ${processingFrameIndex === frame.index ? 'processing' : ''} ${frame.pipeline_state?.status === 'failed' ? 'failed' : ''}`}
              onClick={() => setSelectedFrameIndex(frame.index)}
              onContextMenu={(event) => handleFrameContextMenu(event, frame)}
            >
              <div className="frame-media">
                {/* Wrapper cố định 16:9 theo chiều ngang cột (pattern embed) — tránh engine tính sai chiều cao */}
                <div className="media-aspect-wrap">
                  <div className="media-container">
                    {frame.image || frame.video_reup ? (
                      <img
                        className="preview-image-real"
                        src={`${getBackendUrl()}/assets/${encodeURIComponent(frame.image ?? frame.video_reup ?? "")}`}
                        alt={`Xem trước frame ${frame.index + 1}`}
                        onError={(e) => {
                          (e.target as HTMLImageElement).src = "";
                          (e.target as HTMLImageElement).alt = "Không tải được ảnh";
                        }}
                      />
                    ) : (
                      <div className="preview-placeholder">Chưa có media</div>
                    )}
                  </div>
                </div>
              </div>

              <div className="frame-text frame-text-editor-wrap">
                {processingFrameIndex === frame.index && (
                  <div className="frame-processing-badge">
                    <span className="frame-processing-dot" />
                    Đang xử lý...
                  </div>
                )}
                {frame.pipeline_state?.status === "failed" && (
                  <div className="frame-status-note error">
                    AI lỗi: {frame.pipeline_state.error || "Không lấy được kết quả từ model."}
                  </div>
                )}
                {frame.pipeline_state?.status === "completed" && !frame.text.trim() && (
                  <div className="frame-status-note warn">
                    Frame đã chạy xong nhưng model chưa trả ra nội dung text.
                  </div>
                )}
                <button
                  type="button"
                  className="mini-action-btn del frame-delete-btn"
                  title="Xóa dòng"
                  onClick={(e) => { e.stopPropagation(); handleDeleteFrame(frame.index); }}
                >
                  ×
                </button>
                <textarea
                  placeholder="Nhập nội dung hoặc chờ AI xử lý..."
                  value={frame.text}
                  onContextMenu={(event) => event.stopPropagation()}
                  onChange={(event) => {
                    const nextText = event.target.value;
                    handleFrameTextChange(frame.index, frame.id, nextText);
                  }}
                />
              </div>
            </div>
          ))
        )}
      </div>

      {frameContextMenu && (
        <div
          className="frame-context-menu"
          style={{ left: `${frameContextMenu.x}px`, top: `${frameContextMenu.y}px` }}
          onClick={(event) => event.stopPropagation()}
        >
          <button
            type="button"
            className="frame-context-menu-item"
            disabled={!frameContextMenu.canProcess}
            onClick={() => void handleProcessSingleFrame(frameContextMenu.frameIndex)}
          >
            Xử lý ảnh này
          </button>
        </div>
      )}

      {showAISettingsModal && (
        <div className="modal-overlay" role="presentation" onClick={closeAISettingsModal}>
          <div
            ref={aiSettingsDialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="ai-settings-title"
            className="modal-content modern-popup ai-settings-popup"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="modal-header">
              <div>
                <p className="section-label">Cài đặt</p>
                <h2 id="ai-settings-title">Trợ lý AI</h2>
              </div>
              <button
                type="button"
                className="close-btn"
                onClick={closeAISettingsModal}
                aria-label="Đóng hộp thoại"
                disabled={aiSettingsSaving || aiSettingsTesting}
              >
                &times;
              </button>
            </div>

            <div className="modal-body ai-settings-body">
              <section className="settings-section-card">
                <div className="settings-section-head">
                  <div>
                    <h3>Kết nối</h3>
                    <p>Lưu cấu hình dùng chung cho cả app. Pipeline / generator sẽ đọc từ đây.</p>
                  </div>
                </div>
                <div className="ai-settings-grid">
                  <div className="input-group-modern">
                    <label htmlFor="ai-provider-name">Tên nhà cung cấp</label>
                    <input
                      id="ai-provider-name"
                      value={aiSettings.provider_name}
                      onChange={(event) =>
                        handleAISettingsFieldChange("provider_name", event.target.value)
                      }
                      placeholder="Ví dụ: OpenAI / OpenRouter / Local LM Studio"
                      disabled={aiSettingsLoading || aiSettingsSaving}
                    />
                  </div>
                  <div className="input-group-modern">
                    <label htmlFor="ai-base-url">URL gốc (base)</label>
                    <input
                      id="ai-base-url"
                      value={aiSettings.base_url}
                      onChange={(event) =>
                        handleAISettingsFieldChange("base_url", event.target.value)
                      }
                      placeholder="https://api.openai.com/v1"
                      disabled={aiSettingsLoading || aiSettingsSaving}
                    />
                  </div>
                </div>
                <div className="input-group-modern">
                  <label htmlFor="ai-api-key">Khóa API</label>
                  <input
                    id="ai-api-key"
                    type="password"
                    value={aiSettings.api_key}
                    onChange={(event) =>
                      handleAISettingsFieldChange("api_key", event.target.value)
                    }
                      placeholder="Nhập khóa API nếu nhà cung cấp yêu cầu"
                    disabled={aiSettingsLoading || aiSettingsSaving}
                  />
                </div>
                <div className="settings-inline-grid">
                  <div className="input-group-modern">
                    <label htmlFor="ai-preset">Chế độ chạy</label>
                    <select
                      id="ai-preset"
                      className="modern-select"
                      value={aiSettings.preset}
                      onChange={(event) =>
                        handleAIPresetChange(event.target.value as AISettings["preset"])
                      }
                      disabled={aiSettingsLoading || aiSettingsSaving}
                    >
                      <option value="fast">Nhanh</option>
                      <option value="balanced">Cân bằng</option>
                      <option value="best_quality">Chất lượng cao</option>
                    </select>
                  </div>
                  <div className="input-group-modern">
                    <label htmlFor="ai-fallback-model">Model dự phòng</label>
                    <input
                      id="ai-fallback-model"
                      value={aiSettings.fallback_model}
                      onChange={(event) =>
                        handleAISettingsFieldChange("fallback_model", event.target.value)
                      }
                      placeholder="Ví dụ: gpt-5-mini"
                      disabled={aiSettingsLoading || aiSettingsSaving}
                    />
                  </div>
                </div>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={aiSettings.auto_fallback}
                    onChange={(event) =>
                      handleAISettingsFieldChange("auto_fallback", event.target.checked)
                    }
                    disabled={aiSettingsLoading || aiSettingsSaving}
                  />
                  <span>Tự fallback khi model chính lỗi</span>
                </label>
              </section>

              <section className="settings-section-card">
                <div className="settings-section-head">
                  <div>
                    <h3>Gán model chi tiết</h3>
                    <p>
                      Preset quyết định ưu tiên tốc độ / chất lượng. Phần này gán từng model cho
                      từng bước khi cần tinh chỉnh sâu.
                    </p>
                  </div>
                  <div className="settings-section-actions">
                    <button
                      type="button"
                      className="action-small-btn"
                      onClick={() => void handleLoadModels()}
                      disabled={aiSettingsLoading || aiSettingsSaving}
                    >
                      Tải danh sách model
                    </button>
                    <button
                      type="button"
                      className="action-small-btn"
                      onClick={() => setUseManualModelEntry((current) => !current)}
                      disabled={aiSettingsLoading || aiSettingsSaving}
                    >
                      {useManualModelEntry ? "Dùng danh sách" : "Nhập tay"}
                    </button>
                  </div>
                </div>

                <p className={`ai-settings-status ${aiModelsStatusTone}`}>
                  {aiModelsStatus}
                </p>

                <div className="ai-settings-grid">
                  {renderModelField("vision_facts", "Thị giác / dữ kiện ảnh", "gpt-5-mini")}
                  {renderModelField("text_filter_translate", "Lọc & dịch văn bản", "gpt-5-mini")}
                  {renderModelField("narrator", "Người kể", "gpt-5.4")}
                  {renderModelField("chapter_writer", "Viết chương", "gpt-5.4")}
                  {renderModelField("embedding", "Model nhúng (embedding)", "text-embedding-3-small")}
                  {renderModelField(
                    "crop_agent",
                    "Agent cắt ảnh (vision)",
                    "gpt-5-mini",
                  )}
                </div>
              </section>

              {aiTestResult && (
                <section className="settings-section-card">
                  <div className="settings-section-head">
                    <div>
                      <h3>Kết quả kiểm tra</h3>
                      <p>
                        Kiểm tra nhanh kết nối và từng model theo cấu hình hiện tại; không ghi
                        vào tệp cấu hình.
                      </p>
                    </div>
                  </div>
                  <div className="ai-test-grid">
                    <div
                      className={`ai-test-card ${
                        aiTestResult.connection.ok ? "ok" : "fail"
                      }`}
                    >
                      <strong>Kết nối</strong>
                      <span>{aiTestResult.connection.message}</span>
                    </div>
                    <div
                      className={`ai-test-card ${
                        aiTestResult.roles.vision_facts.ok ? "ok" : "fail"
                      }`}
                    >
                      <strong>Thị giác</strong>
                      <span>{aiTestResult.roles.vision_facts.model || "Chưa chọn model"}</span>
                      <p>{aiTestResult.roles.vision_facts.message}</p>
                    </div>
                    <div
                      className={`ai-test-card ${
                        aiTestResult.roles.text_filter_translate.ok ? "ok" : "fail"
                      }`}
                    >
                      <strong>Lọc văn</strong>
                      <span>{aiTestResult.roles.text_filter_translate.model || "Chưa chọn model"}</span>
                      <p>{aiTestResult.roles.text_filter_translate.message}</p>
                    </div>
                    <div
                      className={`ai-test-card ${
                        aiTestResult.roles.narrator.ok ? "ok" : "fail"
                      }`}
                    >
                      <strong>Người kể</strong>
                      <span>{aiTestResult.roles.narrator.model || "Chưa chọn model"}</span>
                      <p>{aiTestResult.roles.narrator.message}</p>
                    </div>
                    <div
                      className={`ai-test-card ${
                        aiTestResult.roles.chapter_writer.ok ? "ok" : "fail"
                      }`}
                    >
                      <strong>Viết chương</strong>
                      <span>{aiTestResult.roles.chapter_writer.model || "Chưa chọn model"}</span>
                      <p>{aiTestResult.roles.chapter_writer.message}</p>
                    </div>
                    <div
                      className={`ai-test-card ${
                        aiTestResult.roles.embedding.ok ? "ok" : "fail"
                      }`}
                    >
                      <strong>Nhúng</strong>
                      <span>{aiTestResult.roles.embedding.model || "Chưa chọn model"}</span>
                      <p>{aiTestResult.roles.embedding.message}</p>
                    </div>
                    <div
                      className={`ai-test-card ${
                        aiTestResult.roles.crop_agent.ok ? "ok" : "fail"
                      }`}
                    >
                      <strong>Cắt ảnh</strong>
                      <span>{aiTestResult.roles.crop_agent.model || "Chưa chọn model"}</span>
                      <p>{aiTestResult.roles.crop_agent.message}</p>
                    </div>
                  </div>
                </section>
              )}

              {aiSettingsError && <div className="error-banner-minimal">{aiSettingsError}</div>}
            </div>

            <div className="modal-footer">
              <button
                type="button"
                className="btn-cancel"
                onClick={closeAISettingsModal}
                disabled={aiSettingsSaving || aiSettingsTesting}
              >
                Hủy
              </button>
              <button
                type="button"
                className="action-small-btn modal-test-button"
                onClick={() => void handleTestAISettings()}
                disabled={aiSettingsLoading || aiSettingsSaving || aiSettingsTesting}
              >
                {aiSettingsTesting ? "Đang thử..." : "Thử kết nối"}
              </button>
              <button
                type="button"
                className="btn-primary-gradient"
                onClick={() => void handleSaveAISettings()}
                disabled={aiSettingsLoading || aiSettingsSaving || aiSettingsTesting}
              >
                {aiSettingsSaving ? "Đang lưu..." : "Lưu"}
              </button>
            </div>
          </div>
        </div>
      )}

    </section>
  );
}
