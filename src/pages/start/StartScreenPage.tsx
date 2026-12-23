import { useEffect, useRef, useState, lazy, Suspense } from "react";
import { Plus, FolderOpen, CalendarBlank, Gear, Toolbox, X, DownloadSimple, Crop, BookOpen, VideoCamera, Sparkle, SpeakerHigh } from "@phosphor-icons/react";

import { fetchJson, getDesktopBridge, maximizeDesktopWindow } from "../../api/client";
import type { ApiResponse } from "../../api/types";
import { Button, Input, Modal, Skeleton, EmptyState, showToast, ThemeToggle, Spinner } from "../../components/ui";
import { APP_VERSION } from "../../lib/appVersion";

const StoryMemoryModal = lazy(() =>
  import("../../features/storyMemory/StoryMemoryModal").then((m) => ({ default: m.StoryMemoryModal }))
);

type RecentProject = {
  id?: string;
  name: string;
  path: string;
  last_modified: string;
};

type ToolItem = {
  id: string;
  title: string;
  kind: string;
};

type StoryContextOption = {
  id: string;
  name: string;
  profileCount: number;
};

type ChapterContext = {
  project_id: string;
  summary: string;
  recent_narrations: string[];
  updated_at: number;
  last_frame?: number;
};
type ProjectCollision = { path: string };
type CreationStoryProfile = {
  summary?: string;
  tone?: string;
  style_guide?: string;
  narration_notes?: string;
  project_contexts: ChapterContext[];
};

type StartScreenProps = {
  onOpenEditor: () => void;
  onOpenDownload: () => void;
  onOpenCrop: () => void;
  onOpenMemory?: () => void;
  onOpenMergeVideos?: () => void;
};

const START_SCREEN_FETCH_RETRY_MS = 600;
const START_SCREEN_FETCH_MAX_ATTEMPTS = 6;
const FALLBACK_TOOLS: ToolItem[] = [
  { id: "download-images", title: "Tải ảnh chương", kind: "contextual" },
  { id: "crop-images", title: "Cắt ảnh ghép", kind: "contextual" },
  { id: "merge-videos", title: "Ghép video", kind: "global" },
];

function toolSubtitle(tool: ToolItem): string {
  switch (tool.id) {
    case "ai-settings":
      return "API và gán model cho agent.";
    case "download-images":
      return "Tải chương truyện về máy.";
    case "crop-images":
      return "Cắt ảnh ghép theo thứ tự.";
    case "merge-videos":
      return "Ghép các video đã render thành một video dài.";
    default:
      return "Công cụ hỗ trợ.";
  }
}

function toolBadgeLabel(kind: string): string {
  if (kind === "global") return "Chung";
  if (kind === "contextual") return "Ngữ cảnh";
  return "Công cụ";
}
const INVALID_PROJECT_NAME_CHARS = /[<>:"/\\|?*\x00-\x1F]/;
const RESERVED_WINDOWS_NAMES = new Set([
  "CON",
  "PRN",
  "AUX",
  "NUL",
  "COM1",
  "COM2",
  "COM3",
  "COM4",
  "COM5",
  "COM6",
  "COM7",
  "COM8",
  "COM9",
  "LPT1",
  "LPT2",
  "LPT3",
  "LPT4",
  "LPT5",
  "LPT6",
  "LPT7",
  "LPT8",
  "LPT9",
]);

function validateProjectName(name: string) {
  const trimmed = name.trim();
  if (!trimmed) {
    return "Nhập tên dự án.";
  }
  if (INVALID_PROJECT_NAME_CHARS.test(trimmed)) {
    return 'Tên dự án không được chứa ký tự <>:"/\\|?*';
  }
  if (trimmed.endsWith(".") || trimmed.endsWith(" ")) {
    return "Tên dự án không được kết thúc bằng dấu chấm hoặc khoảng trắng.";
  }
  if (RESERVED_WINDOWS_NAMES.has(trimmed.toUpperCase())) {
    return "Tên này là tên dành riêng trên Windows.";
  }
  return "";
}

function formatProjectPath(path?: string) {
  if (!path || typeof path !== "string") {
    return "";
  }

  if (path.length <= 58) {
    return path;
  }

  const parts = path.split(/[/\\]/).filter(Boolean);

  if (parts.length < 3) {
    return `${path.slice(0, 26)}...${path.slice(-24)}`;
  }

  return `${parts[0]}\\...\\${parts.slice(-2).join("\\")}`;
}

function isWorkflowTool(id: string) {
  return id === "download-images" || id === "crop-images" || id === "story-memory" || id === "merge-videos";
}

export function StartScreenPage({
  onOpenEditor,
  onOpenDownload,
  onOpenCrop,
  onOpenMergeVideos,
}: Omit<StartScreenProps, "onOpenMemory"> & { onOpenMemory?: () => void }) {
  const [bootstrapProgress, setBootstrapProgress] = useState({ step: "Đang kết nối backend…", pct: 0 });
  const [recentProjects, setRecentProjects] = useState<RecentProject[]>([]);
  const [tools, setTools] = useState<ToolItem[]>(FALLBACK_TOOLS);
  const [createName, setCreateName] = useState("");
  const [createPath, setCreatePath] = useState("");
  const [showNewDialog, setShowNewDialog] = useState(false);
  const [storyContexts, setStoryContexts] = useState<StoryContextOption[]>([]);
  const [selectedStoryContextId, setSelectedStoryContextId] = useState("");
  const [isCreatingNewStory, setIsCreatingNewStory] = useState(false);
  const [newStoryContextName, setNewStoryContextName] = useState("");
  const [predecessorId, setPredecessorId] = useState<string>("");
  const [storyProfile, setStoryProfile] = useState<CreationStoryProfile | null>(null);
  const [loadedStoryProfileId, setLoadedStoryProfileId] = useState("");
  const [storyProfileError, setStoryProfileError] = useState("");
  const [storyProfileRetry, setStoryProfileRetry] = useState(0);
  const [creationError, setCreationError] = useState("");
  const [pendingProjectId, setPendingProjectId] = useState<string | null>(null);
  const linkedProjectRef = useRef<string | null>(null);
  const pendingStoryRef = useRef<{ key: string; id: string; name: string } | null>(null);
  const creationRequests = useRef(new Map<string, string>());
  const projectCreationBodies = useRef(new Map<string, string>());
  const projectIntentKey = JSON.stringify([
    createName.trim(),
    createPath.trim(),
    isCreatingNewStory ? ["new", newStoryContextName.trim()] : ["existing", selectedStoryContextId, predecessorId],
  ]);
  function requestIdFor(key: string) {
    const requestId = creationRequests.current.get(key) ?? crypto.randomUUID();
    creationRequests.current.set(key, requestId);
    return requestId;
  }
  const [projectCollision, setProjectCollision] = useState<ProjectCollision | null>(null);
  const [showMemoryModal, setShowMemoryModal] = useState(false);
  const [recentLoading, setRecentLoading] = useState(true);
  const [toolsLoading, setToolsLoading] = useState(true);
  const [openingProjectPath, setOpeningProjectPath] = useState<string | null>(null);
  const [creatingProject, setCreatingProject] = useState(false);
  const [creatingStoryContext, setCreatingStoryContext] = useState(false);

  const isOpeningProject = openingProjectPath !== null;
  const isStoryProfilePending = Boolean(
    showNewDialog && !isCreatingNewStory && selectedStoryContextId && loadedStoryProfileId !== selectedStoryContextId,
  );

  useEffect(() => {
    void getDesktopBridge()?.windowAction("reset-start");
    let disposed = false;

    async function fetchWithRetry<T>(
      endpoint: string,
      fallbackValue: T,
      onSuccess: (value: T) => void,
      onFailure?: (reason: Error) => void,
    ) {
      let lastError: Error | null = null;
      for (let attempt = 1; attempt <= START_SCREEN_FETCH_MAX_ATTEMPTS; attempt += 1) {
        try {
          const response = await fetchJson<ApiResponse<T>>(endpoint);
          if (disposed) return;
          onSuccess(response.data ?? fallbackValue);
          return;
        } catch (reason) {
          lastError = reason instanceof Error ? reason : new Error("bootstrap_fetch_failed");
          if (attempt < START_SCREEN_FETCH_MAX_ATTEMPTS) {
            await new Promise((resolve) => window.setTimeout(resolve, START_SCREEN_FETCH_RETRY_MS));
          }
        }
      }
      if (disposed) return;
      onSuccess(fallbackValue);
      if (lastError && onFailure) {
        onFailure(lastError);
      }
    }

    let recentDone = false;
    let toolsDone = false;

    void fetchWithRetry<RecentProject[]>(
      "/projects/recent",
      [],
      (value) => {
        const rawList = Array.isArray(value) ? value : [];
        const normalized: RecentProject[] = rawList.map((item: any) => {
          if (typeof item === "string") {
            const name = item.split(/[/\\]/).pop() || item;
            return { id: item, name, path: item, last_modified: "" };
          }
          return {
            id: item?.id || item?.path || "",
            name: item?.name || item?.path?.split(/[/\\]/).pop() || "Dự án",
            path: item?.path || "",
            last_modified: item?.last_modified || "",
          };
        });
        setRecentProjects(normalized);
        recentDone = true;
        setRecentLoading(false);
        setBootstrapProgress(toolsDone ? { step: "Sẵn sàng", pct: 100 } : { step: "Đã tải dự án", pct: 50 });
      },
      (reason) => {
        setRecentLoading(false);
        showToast.error(reason.message);
      },
    );

    void fetchWithRetry<ToolItem[]>(
      "/tools",
      FALLBACK_TOOLS,
      (value) => {
        setTools(value);
        toolsDone = true;
        setToolsLoading(false);
        setBootstrapProgress(recentDone ? { step: "Sẵn sàng", pct: 100 } : { step: "Đã tải công cụ", pct: 50 });
      },
      () => {
        setTools(FALLBACK_TOOLS);
        setToolsLoading(false);
      },
    );

    return () => {
      disposed = true;
    };
  }, []);

  async function handleBrowseDirectory() {
    const desktopApi = getDesktopBridge();

    if (!desktopApi) {
      showToast.error("API desktop không khả dụng. Hãy khởi động lại ứng dụng.");
      return;
    }

    try {
      const resp = await desktopApi.browseDirectory();
      if (resp.ok && resp.path) {
        setCreatePath(resp.path);
      }
    } catch {
      showToast.error("Không mở được hộp thoại chọn thư mục.");
    }
  }

  async function handleOpen(path?: string) {
    if (isOpeningProject || creatingProject) {
      return;
    }
    const desktopApi = getDesktopBridge();
    let targetPath = path;

    if (!targetPath) {
      if (!desktopApi) {
        showToast.error("Không tìm thấy API desktop. Thử tải lại (ví dụ Alt+R).");
        return;
      }

      try {
        const resp = await desktopApi.browseFile({
          filters: [{ name: "Dự án MK", extensions: ["mk", "json"] }],
        });

        if (resp.ok && resp.path) {
          targetPath = resp.path;
        } else {
          return;
        }
      } catch {
        showToast.error("Không mở được hộp thoại chọn file.");
        return;
      }
    }

    setOpeningProjectPath(targetPath);
    try {
      await fetchJson<ApiResponse<unknown>>("/projects/open", {
        method: "POST",
        body: JSON.stringify({ path: targetPath }),
      });
      await maximizeDesktopWindow();
      onOpenEditor();
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không mở được dự án.");
      setOpeningProjectPath(null);
    }
  }

  useEffect(() => {
    if (!showNewDialog) {
      pendingStoryRef.current = null;
      creationRequests.current.clear();
      projectCreationBodies.current.clear();
      setPendingProjectId("");
      linkedProjectRef.current = null;
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const res = await fetchJson<ApiResponse<StoryContextOption[]>>("/story/stories");
        if (cancelled) {
          return;
        }
        if (!res.ok) throw new Error(res.error || "Không tải được danh sách truyện.");
        const list = res.data ?? [];
        setStoryContexts(list);
        setSelectedStoryContextId((prev) => {
          if (prev && list.some((x) => x.id === prev)) {
            return prev;
          }
          return "";
        });
      } catch {
        if (!cancelled) {
          showToast.error("Không tải được danh sách truyện.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [showNewDialog]);

  useEffect(() => {
    if (!showNewDialog || isCreatingNewStory || !selectedStoryContextId) {
      setStoryProfile(null);
      setPredecessorId("");
      setLoadedStoryProfileId("");
      setStoryProfileError("");
      return;
    }
    let cancelled = false;
    setLoadedStoryProfileId("");
    setStoryProfileError("");
    setStoryProfile(null);
    setPredecessorId("");
    void (async () => {
      try {
        const res = await fetchJson<ApiResponse<CreationStoryProfile>>(
          `/story/stories/${encodeURIComponent(selectedStoryContextId)}/profile`
        );
        if (!res.ok || !res.data) {
          throw new Error("Story profile load failed");
        }
        if (!cancelled) {
          setStoryProfile({ ...res.data, project_contexts: res.data.project_contexts ?? [] });
          const sorted = [...(res.data.project_contexts ?? [])].sort((a, b) => b.updated_at - a.updated_at);
          setPredecessorId(sorted[0]?.project_id || "");
          setLoadedStoryProfileId(selectedStoryContextId);
        }
      } catch {
        if (!cancelled) {
          setStoryProfile(null);
          setPredecessorId("");
          setStoryProfileError("Không tải được hồ sơ Story Art. Vui lòng thử lại.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [showNewDialog, isCreatingNewStory, selectedStoryContextId, storyProfileRetry]);

  async function handleCreate() {
    if (creatingProject || creatingStoryContext || isOpeningProject) return;
    if (!isCreatingNewStory && selectedStoryContextId && loadedStoryProfileId !== selectedStoryContextId) return;
    const nameError = validateProjectName(createName);
    if (nameError) {
      setCreationError(nameError);
      showToast.error(nameError);
      return;
    }
    if (!createPath.trim()) {
      const err = "Chọn thư mục lưu.";
      setCreationError(err);
      showToast.error(err);
      return;
    }
    if (isCreatingNewStory && !newStoryContextName.trim()) {
      const err = "Nhập tên Story Art mới hoặc nhấn Hủy.";
      setCreationError(err);
      showToast.error(err);
      return;
    }

    setCreatingProject(true);
    setCreationError("");
    let createdId = pendingProjectId;
    let createBody = projectCreationBodies.current.get(projectIntentKey);
    try {
      if (!createdId && !projectCollision && !createBody) {
        const check = await fetchJson<ApiResponse<{ exists: boolean; path: string }>>("/projects/check-create", {
          method: "POST",
          body: JSON.stringify({ name: createName.trim(), path: createPath.trim() }),
        });
        if (!check.ok) throw new Error(check.error || "Không kiểm tra được dự án.");
        if (check.data?.exists) {
          setProjectCollision({ path: check.data.path });
          return;
        }
      }
      let finalStoryId = selectedStoryContextId;
      let finalStoryName = storyContexts.find((c) => c.id === selectedStoryContextId)?.name || "";

      // 1. Tự động tạo Story Art mới vào SQLite nếu người dùng đang ở chế độ tạo mới
      if (isCreatingNewStory) {
        setCreatingStoryContext(true);
        const storyKey = newStoryContextName.trim();
        if (pendingStoryRef.current?.key === storyKey) {
          finalStoryId = pendingStoryRef.current.id;
          finalStoryName = pendingStoryRef.current.name;
        } else {
          const storyRes = await fetchJson<ApiResponse<StoryContextOption>>("/story/stories", {
            method: "POST",
            body: JSON.stringify({ name: storyKey, request_id: requestIdFor('story:' + storyKey) }),
          });
          if (!storyRes.ok || !storyRes.data?.id) throw new Error(storyRes.error || "Không tạo được Story Art.");
          finalStoryId = storyRes.data.id;
          finalStoryName = storyRes.data.name;
          pendingStoryRef.current = { key: storyKey, id: finalStoryId, name: finalStoryName };
          setStoryContexts((current) => current.some((c) => c.id === storyRes.data!.id) ? current : [...current, storyRes.data!]);
        }
      }

      // 2. Tạo dự án file .mk
      if (!createdId) {
        if (!createBody) {
          createBody = JSON.stringify({
            request_id: crypto.randomUUID(),
            name: createName.trim(),
            path: createPath.trim(),
            ...(finalStoryId ? { story_id: finalStoryId, story_arc_name: finalStoryName } : {}),
            ...(projectCollision ? { create_unique: true } : {}),
          });
          projectCreationBodies.current.set(projectIntentKey, createBody);
        }
        setProjectCollision(null);
        const res = await fetchJson<ApiResponse<{ project_id: string }>>("/projects/create", {
          method: "POST",
          body: createBody,
        });
        if (!res.ok || !res.data?.project_id) {
          if ((res.error || "").includes("PROJECT_EXISTS")) {
            projectCreationBodies.current.delete(projectIntentKey);
            const check = await fetchJson<ApiResponse<{ exists: boolean; path: string }>>("/projects/check-create", {
              method: "POST",
              body: JSON.stringify({ name: createName.trim(), path: createPath.trim() }),
            });
            if (check.ok && check.data?.exists) setProjectCollision({ path: check.data.path });
          }
          throw new Error(res.error || "Không nhận được ID dự án đã tạo.");
        }
        createdId = res.data.project_id;
        setPendingProjectId(createdId);
        setProjectCollision(null);
      }

      // 3. Liên kết Story Art vào SQLite database (đảm bảo logic không bị lủng giữa file .mk và DB)
      if (finalStoryId && linkedProjectRef.current !== createdId) {
        const res = await fetchJson<ApiResponse<boolean>>(
          `/story/stories/${encodeURIComponent(finalStoryId)}/profile`,
          {
            method: "PATCH",
            body: JSON.stringify({
              context_project_id: createdId,
              predecessor_project_id: isCreatingNewStory ? null : (predecessorId || null),
            }),
          }
        );
        if (!res.ok || res.data !== true) {
          throw new Error(res.error || "Không lưu được liên kết Story Art vào database.");
        }
        linkedProjectRef.current = createdId;
      }

      await maximizeDesktopWindow();
      showToast.success("Đã tạo dự án.");
      onOpenEditor();
      setShowNewDialog(false);
      setPendingProjectId(null);
      linkedProjectRef.current = null;
      pendingStoryRef.current = null;
      setProjectCollision(null);
      setIsCreatingNewStory(false);
      setNewStoryContextName("");
      setSelectedStoryContextId("");
      setPredecessorId("");
    } catch (reason) {
      const detail = reason instanceof Error ? reason.message : "Không tạo được dự án.";
      const message = createdId && linkedProjectRef.current !== createdId && (isCreatingNewStory || selectedStoryContextId)
        ? `Dự án đã tạo (${createdId}) nhưng chưa hoàn tất liên kết Story Art. ${detail} Nhấn Thử lại để tiếp tục.`
        : createdId ? `Dự án đã tạo (${createdId}) nhưng chưa mở được trình chỉnh sửa. ${detail} Nhấn Thử lại để tiếp tục.` : detail;
      setCreationError(message);
      showToast.error(message);
    } finally {
      setCreatingProject(false);
      setCreatingStoryContext(false);
    }
  }

  async function handleReuseCollision() {
    if (!projectCollision || creatingProject || creatingStoryContext) return;
    setOpeningProjectPath(projectCollision.path);
    try {
      const response = await fetchJson<ApiResponse<unknown>>("/projects/open", { method: "POST", body: JSON.stringify({ path: projectCollision.path }) });
      if (!response.ok) throw new Error(response.error || "Không mở được dự án hiện có.");
      await maximizeDesktopWindow();
      onOpenEditor();
      setShowNewDialog(false);
      setProjectCollision(null);
      setCreationError("");
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không mở được dự án.");
      setOpeningProjectPath(null);
    }
  }
  return (
    <section className="page page-start">
      <div className="start-top-bar">
        <ThemeToggle />
      </div>
      <div className="start-hero-container">
        <div className="start-content-frame">
          <div className="start-main">
          <header className="brand-intro">
            <div className="app-logo-brand">
              <svg
                viewBox="0 0 100 100"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
                className="brand-logo-svg"
              >
                <path
                  d="M15 85V15L50 50L85 15V85"
                  stroke="currentColor"
                  strokeWidth="12"
                  strokeLinecap="square"
                  strokeLinejoin="miter"
                />
                <path
                  d="M50 50L85 15M50 50L85 85"
                  stroke="currentColor"
                  strokeWidth="12"
                  strokeLinecap="square"
                  strokeLinejoin="miter"
                />
              </svg>
            </div>
            <div className="brand-copy">
              <h1 className="brand-title">
                MK Studio <span className="brand-version">v{APP_VERSION}</span>
              </h1>
              <p className="brand-subtitle">Dựng video truyện tranh từ ảnh, lời kể và giọng đọc.</p>
            </div>
          </header>

          {bootstrapProgress.pct < 100 && (
            <div className="bootstrap-progress-wrap">
              <div className="bootstrap-progress-bar">
                <div className="bootstrap-progress-fill" style={{ width: `${bootstrapProgress.pct}%` }} />
              </div>
              <span className="bootstrap-progress-label">{bootstrapProgress.step}</span>
            </div>
          )}

          <div className="action-grid-hero">
            <button
              type="button"
              className="action-card-hero ui-surface-row ui-focus-ring primary-btn"
              onClick={() => { setCreationError(""); setProjectCollision(null); setShowNewDialog(true); }}
              disabled={isOpeningProject || creatingProject}
            >
              <div className="card-icon-modern">
                <Plus weight="regular" />
              </div>
              <div className="card-body-center">
                <h3>Dự án mới</h3>
              </div>
            </button>

            <button
              type="button"
              className="action-card-hero ui-surface-row ui-focus-ring secondary-btn"
              onClick={() => void handleOpen("")}
              disabled={isOpeningProject || creatingProject}
            >
              <div className="card-icon-modern">
                <FolderOpen weight="regular" />
              </div>
              <div className="card-body-center">
                <h3>{isOpeningProject ? "Đang mở dự án…" : "Mở dự án"}</h3>
              </div>
            </button>
          </div>

          <section className="start-lower-grid">
            <div className="start-recent-section start-info-panel ui-surface-panel" aria-labelledby="recent-projects-title">
              <div className="start-panel-head">
                <h2 id="recent-projects-title" className="recent-section-title">
                  Gần đây
                </h2>
                <span className="section-meta ui-meta-pill">{recentProjects.length} mục</span>
              </div>

              <div className="recent-list-container">
                {recentLoading ? (
                  <>
                    <Skeleton height={60} />
                    <Skeleton height={60} />
                    <Skeleton height={60} />
                  </>
                ) : recentProjects.length > 0 ? (
                  <div className="recent-rows-list">
                    {recentProjects.map((project) => {
                      const isThisOpening = openingProjectPath === project.path;
                      return (
                        <button
                          type="button"
                          className={`recent-row-item ui-surface-row ui-focus-ring${isThisOpening ? " is-loading" : ""}`}
                          key={project.path}
                          onClick={() => void handleOpen(project.path)}
                          disabled={isOpeningProject || creatingProject}
                          aria-busy={isThisOpening || undefined}
                        >
                          <div className="row-item-info">
                            <span className="info-name">
                              {isThisOpening ? `Đang mở ${project.name}…` : project.name}
                            </span>
                            <span className="info-path" title={project.path}>
                              {formatProjectPath(project.path)}
                            </span>
                          </div>
                          {isThisOpening && <Spinner size={16} className="recent-row-spinner" />}
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <EmptyState
                    title="Chưa có dự án gần đây"
                    description="Tạo dự án mới hoặc mở file để thấy danh sách tại đây."
                    icon={<CalendarBlank weight="regular" />}
                  />
                )}
              </div>
            </div>

            <div className="start-info-panel start-tool-section ui-surface-panel" aria-labelledby="tool-section-title">
              <div className="start-panel-head">
                <h2 id="tool-section-title" className="recent-section-title">
                  Công cụ
                </h2>
                <span className="section-meta ui-meta-pill">
                  {tools.filter((t) => t.id !== "tts").length} mục
                </span>
              </div>

              <div className="tool-list-start">
                {toolsLoading ? (
                  <>
                    <Skeleton height={60} />
                    <Skeleton height={60} />
                  </>
                ) : tools.length > 0 ? (
                  tools
                    .filter((tool) => tool.id !== "tts" && tool.id !== "ai-settings")
                    .map((tool) => (
                    <div
                      className={`tool-row-start ui-surface-row ${isWorkflowTool(tool.id) ? "is-actionable ui-focus-ring" : ""}`}
                      key={tool.id}
                      title={
                        tool.id === "crop-images"
                          ? "Mở phiên cắt gần đây hoặc tạo phiên mới"
                          : !isWorkflowTool(tool.id)
                            ? "Công cụ này chưa được triển khai"
                            : undefined
                      }
                      onClick={() => {
                        console.log("StartScreenPage: Tool clicked:", tool.id);
                        if (tool.id === "download-images") onOpenDownload();
                        else if (tool.id === "crop-images") onOpenCrop();
                        else if (tool.id === "story-memory") setShowMemoryModal(true);
                        else if (tool.id === "merge-videos") onOpenMergeVideos?.();
                      }}
                      role={isWorkflowTool(tool.id) ? "button" : undefined}
                      tabIndex={isWorkflowTool(tool.id) ? 0 : undefined}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          console.log("StartScreenPage: Tool keydown:", tool.id);
                          if (tool.id === "download-images") onOpenDownload();
                          else if (tool.id === "crop-images") onOpenCrop();
                          else if (tool.id === "story-memory") setShowMemoryModal(true);
                          else if (tool.id === "merge-videos") onOpenMergeVideos?.();
                        }
                      }}
                    >
                      <div className={`tool-row-icon ui-icon-chip ${tool.kind}`}>
                        {tool.id === "download-images" ? <DownloadSimple weight="regular" /> :
                         tool.id === "crop-images" ? <Crop weight="regular" /> :
                         tool.id === "story-memory" ? <BookOpen weight="regular" /> :
                         tool.id === "merge-videos" ? <VideoCamera weight="regular" /> :
                         tool.id === "ai-settings" ? <Sparkle weight="regular" /> :
                         tool.id === "tts" ? <SpeakerHigh weight="regular" /> :
                         tool.kind === "global" ? <Gear weight="regular" /> : <Toolbox weight="regular" />}
                      </div>
                      <div className="tool-row-copy">
                        <span className="tool-row-title ui-title-row">{tool.title}</span>
                        <span className="tool-row-subtitle ui-copy-meta">{toolSubtitle(tool)}</span>
                      </div>
                      
                    </div>
                  ))
                ) : (
                  <EmptyState
                    title="Chưa có công cụ"
                    description="Danh sách sẽ hiện khi backend sẵn sàng."
                    icon={<Toolbox weight="regular" />}
                  />
                )}
              </div>
            </div>
          </section>
          </div>

          <div className="start-footer-exit">
            <button
              type="button"
              className="exit-btn-minimal ui-focus-ring"
              onClick={async () => {
                try {
                  const { getCurrentWebviewWindow } = await import("@tauri-apps/api/webviewWindow");
                  await getCurrentWebviewWindow().close();
                } catch {
                  window.close();
                }
              }}
              title="Thoát MK Studio"
            >
              <X weight="regular" />
              <span>Thoát</span>
            </button>
          </div>
        </div>

        <Modal
          open={showNewDialog}
          onClose={() => { if (!creatingProject && !creatingStoryContext && !pendingProjectId) setShowNewDialog(false); }}
          panelClassName="modern-popup"
          ariaLabelledBy="new-project-title"
        >
          <div className="modal-header">
            <h2 id="new-project-title">Tạo dự án</h2>
            <button
              type="button"
              className="close-btn modal-close"
              disabled={creatingProject || creatingStoryContext || !!pendingProjectId}
              onClick={() => setShowNewDialog(false)}
              aria-label="Đóng"
            >
              <X size={16} weight="bold" />
            </button>
          </div>

          <div className="modal-body">
            {projectCollision && (
              <div role="alert" className="project-collision-warning">
                <p>Dự án này đã tồn tại. Chọn tạo mới thành bản riêng hoặc dùng lại dự án đang có.</p>
                <p className="project-collision-path">{projectCollision.path}</p>
                <div className="project-collision-actions">
                  <Button variant="primary" disabled={creatingProject || creatingStoryContext || isOpeningProject} onClick={() => void handleCreate()}>Tạo mới</Button>
                  <Button variant="secondary" disabled={creatingProject || creatingStoryContext || isOpeningProject} onClick={() => void handleReuseCollision()}>Dùng lại</Button>
                  <Button variant="ghost" disabled={creatingProject || creatingStoryContext || isOpeningProject} onClick={() => { setProjectCollision(null); setCreationError(""); }}>Hủy</Button>
                </div>
              </div>
            )}
            <fieldset disabled={creatingProject || creatingStoryContext || !!pendingProjectId || !!projectCollision} style={{ border: 0, padding: 0, margin: 0, minWidth: 0, display: "flex", flexDirection: "column", gap: 16 }}>
            <Input
              label="Tên dự án"
              placeholder="Nhập tên dự án…"
              value={createName}
              onChange={(event) => setCreateName(event.target.value)}
            />

            <div className="input-with-action">
              <Input
                label="Thư mục lưu"
                id="project-path"
                readOnly
                placeholder="Chọn thư mục…"
                value={createPath}
              />
              <Button
                variant="secondary"
                size="sm"
                className="ui-inline-action"
                onClick={() => void handleBrowseDirectory()}
              >
                Duyệt
              </Button>
            </div>

            <div className="input-with-action context-picker-row">
              <div className="ui-field-span">
                <label htmlFor="project-story-context" className="input-label">
                  Story Art
                </label>
                <select
                  id="project-story-context"
                  className="modern-select"
                  value={isCreatingNewStory ? "__new__" : selectedStoryContextId}
                  disabled={isCreatingNewStory}
                  onChange={(event) => {
                    const val = event.target.value;
                    if (val === "__new__") {
                      setIsCreatingNewStory(true);
                      setSelectedStoryContextId("");
                    } else {
                      setSelectedStoryContextId(val);
                    }
                  }}
                >
                  <option value="">Không dùng (Dự án độc lập)</option>
                  {storyContexts.map((context) => (
                    <option key={context.id} value={context.id}>
                      {context.name}
                      {context.profileCount > 0 ? ` (${context.profileCount} chương)` : ""}
                    </option>
                  ))}
                </select>
              </div>
              {!isCreatingNewStory ? (
                <Button
                  variant="secondary"
                  size="sm"
                  className="ui-inline-action"
                  type="button"
                  onClick={() => {
                    setIsCreatingNewStory(true);
                    setSelectedStoryContextId("");
                  }}
                >
                  + Mới
                </Button>
              ) : null}
            </div>

            {isCreatingNewStory && (
              <div className="context-inline-create" style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
                <div style={{ flex: 1 }}>
                  <Input
                    label="Tên Story Art mới"
                    id="new-story-context-name"
                    placeholder="Ví dụ: Tên bộ truyện…"
                    value={newStoryContextName}
                    autoFocus
                    onChange={(event) => setNewStoryContextName(event.target.value)}
                  />
                </div>
                <Button
                  variant="ghost"
                  size="sm"
                  type="button"
                  aria-label="Hủy tạo mới"
                  onClick={() => {
                    setIsCreatingNewStory(false);
                    setNewStoryContextName("");
                  }}
                >
                  Hủy
                </Button>
              </div>
            )}

            {!isCreatingNewStory && selectedStoryContextId && storyProfileError && (
              <div className="ui-field-span">
                <p role="alert">{storyProfileError}</p>
                <Button type="button" onClick={() => setStoryProfileRetry(retry => retry + 1)}>
                  Thử tải lại
                </Button>
              </div>
            )}
            {!isCreatingNewStory && selectedStoryContextId && storyProfile && storyProfile.project_contexts.length > 0 && (
              <div className="ui-field-span">
                <label htmlFor="project-predecessor" className="input-label">
                  Nối tiếp chương (tùy chọn)
                </label>
                <select
                  id="project-predecessor"
                  className="modern-select"
                  value={predecessorId}
                  onChange={(event) => setPredecessorId(event.target.value)}
                >
                  <option value="">Không kế thừa chương trước</option>
                  {storyProfile.project_contexts.map((context) => (
                    <option key={context.project_id} value={context.project_id}>
                      {recentProjects.find((p) => p.id === context.project_id)?.name || context.project_id}
                    </option>
                  ))}
                </select>
                <span className="input-hint">
                  {predecessorId
                    ? "Kế thừa tóm tắt và nhân vật từ chương đã chọn."
                    : "Chương này sẽ bắt đầu độc lập trong bộ truyện."}
                </span>
              </div>
            )}
            </fieldset>
            {creationError && <p role="alert">{creationError}</p>}
          </div>

          {!projectCollision && <div className="modal-footer">
            <Button
              variant="ghost"
              onClick={() => {
                setShowNewDialog(false);
                setIsCreatingNewStory(false);
                setNewStoryContextName("");
                setSelectedStoryContextId("");
                setPredecessorId("");
                setCreationError("");
              }}
              disabled={creatingProject || creatingStoryContext || !!pendingProjectId}
            >
              Hủy
            </Button>
            <Button
              variant="primary"
              loading={creatingProject || creatingStoryContext}
              onClick={() => void handleCreate()}
              disabled={isStoryProfilePending}
            >
              {pendingProjectId || projectCreationBodies.current.has(projectIntentKey) ? "Thử lại" : "Tạo"}
            </Button>
          </div>}
        </Modal>

        {showMemoryModal ? (
          <Suspense fallback={null}>
            <StoryMemoryModal
              open={showMemoryModal}
              onClose={() => setShowMemoryModal(false)}
              availableProjects={recentProjects}
            />
          </Suspense>
        ) : null}
      </div>
    </section>
  );
}
