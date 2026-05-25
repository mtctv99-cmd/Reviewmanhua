import { useEffect, useState } from "react";

import { fetchJson, getDesktopBridge, maximizeDesktopWindow } from "../../api/client";
import { Button, Input, Modal, Skeleton, EmptyState, showToast, ThemeToggle } from "../../components/ui";
import { StoryMemoryModal } from "../../features/storyMemory/StoryMemoryModal";

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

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

type StartScreenProps = {
  onOpenEditor: () => void;
  onOpenDownload: () => void;
  onOpenCrop: () => void;
  onOpenMemory?: () => void;
  hasCropSession: boolean;
};

const START_SCREEN_FETCH_RETRY_MS = 600;
const START_SCREEN_FETCH_MAX_ATTEMPTS = 6;
const FALLBACK_TOOLS: ToolItem[] = [
  { id: "download-images", title: "Tải ảnh chương", kind: "contextual" },
  { id: "crop-images", title: "Cắt ảnh ghép", kind: "contextual" },
  { id: "story-memory", title: "Sổ tay cốt truyện", kind: "global" },
];

function toolSubtitle(tool: ToolItem): string {
  switch (tool.id) {
    case "ai-settings":
      return "API và gán model cho agent.";
    case "download-images":
      return "Tải chương truyện về máy.";
    case "crop-images":
      return "Cắt ảnh ghép theo thứ tự.";
    case "story-memory":
      return "Quản lý trí nhớ AI cho câu chuyện.";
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

function formatProjectPath(path: string) {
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
  return id === "download-images" || id === "crop-images" || id === "story-memory";
}

export function StartScreenPage({
  onOpenEditor,
  onOpenDownload,
  onOpenCrop,
  onOpenMemory,
  hasCropSession,
}: StartScreenProps) {
  const [bootstrapProgress, setBootstrapProgress] = useState({ step: "Đang kết nối backend…", pct: 0 });
  const [recentProjects, setRecentProjects] = useState<RecentProject[]>([]);
  const [tools, setTools] = useState<ToolItem[]>(FALLBACK_TOOLS);
  const [createName, setCreateName] = useState("");
  const [createPath, setCreatePath] = useState("");
  const [showNewDialog, setShowNewDialog] = useState(false);
  const [storyContexts, setStoryContexts] = useState<StoryContextOption[]>([]);
  const [selectedStoryContextId, setSelectedStoryContextId] = useState("");
  const [showInlineContextCreate, setShowInlineContextCreate] = useState(false);
  const [newStoryContextName, setNewStoryContextName] = useState("");
  const [error, setError] = useState("");
  const [showMemoryModal, setShowMemoryModal] = useState(false);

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
        setRecentProjects(value);
        recentDone = true;
        setBootstrapProgress(toolsDone ? { step: "Sẵn sàng", pct: 100 } : { step: "Đã tải dự án", pct: 50 });
      },
      (reason) => showToast.error(reason.message),
    );

    void fetchWithRetry<ToolItem[]>(
      "/tools",
      FALLBACK_TOOLS,
      (value) => {
        setTools(value);
        toolsDone = true;
        setBootstrapProgress(recentDone ? { step: "Sẵn sàng", pct: 100 } : { step: "Đã tải công cụ", pct: 50 });
      },
      () => setTools(FALLBACK_TOOLS),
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

    try {
      await fetchJson<ApiResponse<unknown>>("/projects/open", {
        method: "POST",
        body: JSON.stringify({ path: targetPath }),
      });
      await maximizeDesktopWindow();
      onOpenEditor();
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không mở được dự án.");
    }
  }

  useEffect(() => {
    if (!showNewDialog) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const res = await fetchJson<ApiResponse<StoryContextOption[]>>("/story/stories");
        if (cancelled) {
          return;
        }
        const list = res.data ?? [];
        setStoryContexts(list);
        setSelectedStoryContextId((prev) => {
          if (prev && list.some((x) => x.id === prev)) {
            return prev;
          }
          return list[0]?.id ?? "";
        });
      } catch {
        if (!cancelled) {
          showToast.error("Không tải được danh sách story arc.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [showNewDialog]);

  async function handleCreate() {
    const nameError = validateProjectName(createName);
    if (nameError) {
      showToast.error(nameError);
      return;
    }
    if (!createPath.trim()) {
      showToast.error("Chọn thư mục lưu.");
      return;
    }

    setError("");

    try {
      await fetchJson<ApiResponse<unknown>>("/projects/create", {
        method: "POST",
        body: JSON.stringify({
          name: createName.trim(),
          path: createPath.trim(),
          ...(selectedStoryContextId.trim() ? { story_id: selectedStoryContextId.trim() } : {}),
        }),
      });
      await maximizeDesktopWindow();
      showToast.success("Đã tạo dự án.");
      onOpenEditor();
    } catch (reason) {
      const errorMsg = reason instanceof Error ? reason.message : "Không tạo được dự án.";
      showToast.error(errorMsg);
      setError(errorMsg);
    }
  }

  async function handleCreateStoryContext() {
    const trimmed = newStoryContextName.trim();
    if (!trimmed) {
      showToast.error("Nhập tên story arc.");
      return;
    }

    try {
      const res = await fetchJson<ApiResponse<StoryContextOption>>("/story/stories", {
        method: "POST",
        body: JSON.stringify({ name: trimmed }),
      });
      if (res.data) {
        setStoryContexts((current) => {
          if (current.some((c) => c.id === res.data!.id)) {
            return current;
          }
          return [...current, res.data!];
        });
        setSelectedStoryContextId(res.data.id);
      }
      setNewStoryContextName("");
      setShowInlineContextCreate(false);
      showToast.success("Đã thêm story arc.");
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không tạo được story arc.");
    }
  }

  return (
    <section className="page page-start">
      <div className="start-hero-container">
        <div className="start-top-bar">
          <ThemeToggle />
        </div>

        <div className="start-content-frame">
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
                  stroke="#d97757"
                  strokeWidth="12"
                  strokeLinecap="square"
                  strokeLinejoin="miter"
                />
                <path
                  d="M50 50L85 15M50 50L85 85"
                  stroke="#d97757"
                  strokeWidth="12"
                  strokeLinecap="square"
                  strokeLinejoin="miter"
                />
              </svg>
            </div>
            <h1 className="brand-title">MK Studio</h1>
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
              onClick={() => setShowNewDialog(true)}
            >
              <div className="card-icon-modern ui-icon-chip">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M12 5v14M5 12h14" />
                </svg>
              </div>
              <div className="card-body-center">
                <h3>Dự án mới</h3>
              </div>
            </button>

            <button
              type="button"
              className="action-card-hero ui-surface-row ui-focus-ring secondary-btn"
              onClick={() => void handleOpen("")}
            >
              <div className="card-icon-modern ui-icon-chip">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
                </svg>
              </div>
              <div className="card-body-center">
                <h3>Mở dự án</h3>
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
                {recentProjects.length > 0 ? (
                  <div className="recent-rows-list">
                    {recentProjects.map((project) => (
                      <button
                        type="button"
                        className="recent-row-item ui-surface-row ui-focus-ring"
                        key={project.path}
                        onClick={() => void handleOpen(project.path)}
                      >
                        <div className="row-item-info">
                          <span className="info-name">{project.name}</span>
                          <span className="info-path" title={project.path}>
                            {formatProjectPath(project.path)}
                          </span>
                        </div>
                      </button>
                    ))}
                  </div>
                ) : recentProjects.length === 0 ? (
                  <>
                    <Skeleton height={48} />
                    <Skeleton height={48} />
                    <Skeleton height={48} />
                  </>
                ) : (
                  <EmptyState
                    title="Chưa có dự án gần đây"
                    description="Tạo dự án mới hoặc mở file để thấy danh sách tại đây."
                    icon={
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
                        <path d="M3 7V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v2" />
                        <path d="M8 5V7" />
                        <path d="M16 5V7" />
                        <rect x="5" y="9" width="14" height="10" rx="2" />
                      </svg>
                    }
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
                {tools.length > 0 ? (
                  tools
                    .filter((tool) => tool.id !== "tts" && tool.id !== "ai-settings")
                    .map((tool) => (
                    <div
                      className={`tool-row-start ui-surface-row ${isWorkflowTool(tool.id) ? "is-actionable ui-focus-ring" : ""}${tool.id === "crop-images" && !hasCropSession ? " tool-row-needs-prep" : ""}`}
                      key={tool.id}
                      title={
                        tool.id === "crop-images" && !hasCropSession
                          ? "Chưa có ảnh đã tải — hãy dùng Tải ảnh trước"
                          : !isWorkflowTool(tool.id)
                            ? "Công cụ này chưa được triển khai"
                            : undefined
                      }
                      onClick={
                        tool.id === "download-images"
                          ? onOpenDownload
                          : tool.id === "crop-images"
                            ? onOpenCrop
                            : tool.id === "story-memory"
                              ? () => setShowMemoryModal(true)
                              : undefined
                      }
                      role={isWorkflowTool(tool.id) ? "button" : undefined}
                      tabIndex={isWorkflowTool(tool.id) ? 0 : undefined}
                      onKeyDown={
                        isWorkflowTool(tool.id)
                          ? (event) => {
                              if (event.key === "Enter" || event.key === " ") {
                                event.preventDefault();
                                if (tool.id === "download-images") {
                                  onOpenDownload();
                                }
                                if (tool.id === "crop-images") {
                                  onOpenCrop();
                                }
                                if (tool.id === "story-memory") {
                                  setShowMemoryModal(true);
                                }
                              }
                            }
                          : undefined
                      }
                    >
                      <div className={`tool-row-icon ui-icon-chip ${tool.kind}`}>
                        {tool.kind === "global" ? (
                          <svg
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <circle cx="12" cy="12" r="3" />
                            <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                          </svg>
                        ) : (
                          <svg
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <path d="M21 15v4a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v4" />
                            <path d="M17 8l4 4-4 4" />
                            <path d="M13 12h8" />
                          </svg>
                        )}
                      </div>
                      <div className="tool-row-copy">
                        <span className="tool-row-title ui-title-row">{tool.title}</span>
                        <span className="tool-row-subtitle ui-copy-meta">{toolSubtitle(tool)}</span>
                      </div>
                      <span className={`tool-row-badge ui-badge ${tool.kind}`}>{toolBadgeLabel(tool.kind)}</span>
                    </div>
                  ))
                ) : tools.length === 0 ? (
                  <>
                    <Skeleton height={64} />
                    <Skeleton height={64} />
                  </>
                ) : (
                  <EmptyState
                    title="Chưa có công cụ"
                    description="Danh sách sẽ hiện khi backend sẵn sàng."
                    icon={
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
                        <path d="M12 2v4" />
                        <path d="M3.64 6.36L6 8" />
                        <path d="M2 12h4" />
                        <path d="M6 16l-2.36 1.64" />
                        <path d="M12 22v-4" />
                        <path d="M16 8l2.36-1.64" />
                        <path d="M22 12h-4" />
                        <path d="M18 16l2.36 1.64" />
                        <circle cx="12" cy="12" r="2" />
                      </svg>
                    }
                  />
                )}
              </div>
            </div>
          </section>

          <div className="start-footer-exit">
            <button
              type="button"
              className="exit-btn-minimal ui-focus-ring"
              onClick={() => window.close()}
              title="Thoát MK Studio"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
              <span>Thoát</span>
            </button>
          </div>
        </div>

        <Modal
          open={showNewDialog}
          onClose={() => setShowNewDialog(false)}
          panelClassName="ui-surface-modal"
          ariaLabelledBy="new-project-title"
        >
          <div className="modal-header">
            <div>
              <p className="section-label">Dự án mới</p>
              <h2 id="new-project-title">Tạo dự án</h2>
            </div>
            <button
              type="button"
              className="close-btn modal-close"
              onClick={() => setShowNewDialog(false)}
              aria-label="Đóng hộp thoại"
            >
              &times;
            </button>
          </div>

          <div className="modal-body">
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
                  Story arc
                </label>
                <select
                  id="project-story-context"
                  className="modern-select"
                  value={selectedStoryContextId}
                  onChange={(event) => setSelectedStoryContextId(event.target.value)}
                >
                  <option value="">Chọn story arc có sẵn…</option>
                  {storyContexts.map((context) => (
                    <option key={context.id} value={context.id}>
                      {context.name}
                      {context.profileCount > 0 ? ` (${context.profileCount} hồ sơ)` : ""}
                    </option>
                  ))}
                </select>
                <span className="input-hint">
                  Dự án sẽ dùng story arc này từ giờ trở đi.
                </span>
              </div>
              <Button
                variant="secondary"
                size="sm"
                className="ui-inline-action"
                onClick={() => {
                  setShowInlineContextCreate((current) => !current);
                }}
              >
                Mới
              </Button>
            </div>

            {showInlineContextCreate && (
              <div className="context-inline-create">
                <div className="input-with-action">
                  <Input
                    label="Tên story arc mới"
                    id="new-story-context-name"
                    placeholder="Ví dụ: Tên bộ truyện"
                    value={newStoryContextName}
                    onChange={(event) => setNewStoryContextName(event.target.value)}
                  />
                  <Button
                    variant="secondary"
                    size="sm"
                    className="ui-inline-action"
                    onClick={() => void handleCreateStoryContext()}
                  >
                    Thêm
                  </Button>
                </div>
              </div>
            )}
          </div>

          <div className="modal-footer">
            <Button variant="ghost" onClick={() => setShowNewDialog(false)}>
              Hủy
            </Button>
            <Button variant="primary" onClick={() => void handleCreate()}>
              Tạo
            </Button>
          </div>
        </Modal>

        <StoryMemoryModal
          open={showMemoryModal}
          onClose={() => setShowMemoryModal(false)}
          availableProjects={recentProjects}
        />
      </div>
    </section>
  );
}
