import { useEffect, useRef, useState } from "react";

import { fetchJson } from "../../api/client";
import { useDialogA11y } from "../../hooks/useDialogA11y";

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

type RecentProject = {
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
  hasCropSession: boolean;
};

const START_SCREEN_FETCH_RETRY_MS = 600;
const START_SCREEN_FETCH_MAX_ATTEMPTS = 6;
const FALLBACK_TOOLS: ToolItem[] = [
  { id: "ai-settings", title: "Cài đặt AI", kind: "global" },
  { id: "text-validation", title: "Kiểm tra văn bản", kind: "contextual" },
  { id: "download-images", title: "Tải ảnh", kind: "contextual" },
  { id: "crop-images", title: "Cắt ảnh", kind: "contextual" },
];

function toolSubtitle(tool: ToolItem): string {
  switch (tool.id) {
    case "ai-settings":
      return "API, model và chế độ chạy.";
    case "text-validation":
      return "Kiểm tra theo frame đang chọn.";
    case "download-images":
      return "Tải chapter / comic về máy.";
    case "crop-images":
      return "Cắt ảnh đã tải (đúng thứ tự ghép).";
    default:
      return "Công cụ workflow.";
  }
}

function toolBadgeLabel(kind: string): string {
  if (kind === "global") return "Toàn cục";
  if (kind === "contextual") return "Theo ngữ cảnh";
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
    return "Hãy nhập tên dự án.";
  }
  if (INVALID_PROJECT_NAME_CHARS.test(trimmed)) {
    return 'Tên dự án không được chứa các ký tự <>:"/\\|?*';
  }
  if (trimmed.endsWith(".") || trimmed.endsWith(" ")) {
    return "Tên dự án không được kết thúc bằng dấu chấm hoặc khoảng trắng.";
  }
  if (RESERVED_WINDOWS_NAMES.has(trimmed.toUpperCase())) {
    return "Tên dự án đang trùng với tên hệ thống của Windows.";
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
  return id === "download-images" || id === "crop-images";
}

export function StartScreenPage({
  onOpenEditor,
  onOpenDownload,
  onOpenCrop,
  hasCropSession,
}: StartScreenProps) {
  const [recentProjects, setRecentProjects] = useState<RecentProject[]>([]);
  const [tools, setTools] = useState<ToolItem[]>(FALLBACK_TOOLS);
  const [error, setError] = useState("");
  const [createName, setCreateName] = useState("");
  const [createPath, setCreatePath] = useState("");
  const [showNewDialog, setShowNewDialog] = useState(false);
  const [storyContexts, setStoryContexts] = useState<StoryContextOption[]>([]);
  const [selectedStoryContextId, setSelectedStoryContextId] = useState("");
  const [showInlineContextCreate, setShowInlineContextCreate] = useState(false);
  const [newStoryContextName, setNewStoryContextName] = useState("");
  const newProjectDialogRef = useRef<HTMLDivElement>(null);

  useDialogA11y({
    open: showNewDialog,
    onClose: () => setShowNewDialog(false),
    containerRef: newProjectDialogRef,
  });

  useEffect(() => {
    void window.mkStudioDesktop?.windowAction("reset-start");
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

    void fetchWithRetry<RecentProject[]>(
      "/projects/recent",
      [],
      (value) => setRecentProjects(value),
      (reason) => setError(reason.message),
    );

    void fetchWithRetry<ToolItem[]>(
      "/tools",
      FALLBACK_TOOLS,
      (value) => setTools(value),
      () => setTools(FALLBACK_TOOLS),
    );

    return () => {
      disposed = true;
    };
  }, []);

  async function handleBrowseDirectory() {
    const desktopApi = window.mkStudioDesktop;

    if (!desktopApi) {
      alert("Lỗi: Desktop API chưa được nạp. Hãy khởi động lại ứng dụng.");
      return;
    }

    try {
      const resp = await desktopApi.browseDirectory();
      if (resp.ok && resp.path) {
        setCreatePath(resp.path);
        setError("");
      }
    } catch {
      setError("Không thể mở hộp thoại chọn thư mục.");
    }
  }

  async function handleOpen(path?: string) {
    const desktopApi = window.mkStudioDesktop;
    let targetPath = path;

    setError("");

    if (!targetPath) {
      if (!desktopApi) {
        alert("Lỗi: Không tìm thấy Desktop API. Hãy thử Alt+R để tải lại trang.");
        return;
      }

      try {
        const resp = await desktopApi.browseFile({
          filters: [{ name: "MK Project", extensions: ["mk", "json"] }],
        });

        if (resp.ok && resp.path) {
          targetPath = resp.path;
        } else {
          return;
        }
      } catch {
        setError("Không thể mở hộp thoại chọn file.");
        return;
      }
    }

    try {
      await fetchJson<ApiResponse<unknown>>("/projects/open", {
        method: "POST",
        body: JSON.stringify({ path: targetPath }),
      });
      await window.mkStudioDesktop.windowAction("maximize");
      onOpenEditor();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Mở dự án thất bại.");
    }
  }

  async function handleCreate() {
    const nameError = validateProjectName(createName);
    if (nameError) {
      setError(nameError);
      return;
    }
    if (!createPath.trim()) {
      setError("Hãy chọn thư mục lưu trữ.");
      return;
    }

    setError("");

    try {
      await fetchJson<ApiResponse<unknown>>("/projects/create", {
        method: "POST",
        body: JSON.stringify({ name: createName.trim(), path: createPath.trim() }),
      });
      await window.mkStudioDesktop.windowAction("maximize");
      onOpenEditor();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Tạo dự án thất bại.");
    }
  }

  function handleCreateStoryContextPreview() {
    const trimmed = newStoryContextName.trim();
    if (!trimmed) {
      setError("Hãy nhập tên mạch truyện.");
      return;
    }

    const duplicated = storyContexts.some(
      (context) => context.name.trim().toLowerCase() === trimmed.toLowerCase(),
    );
    if (duplicated) {
      setError("Mạch truyện này đã có trong danh sách tạm.");
      return;
    }

    const storyContextId = `draft-${Date.now()}`;
    setStoryContexts((current) => [
      ...current,
      { id: storyContextId, name: trimmed, profileCount: 0 },
    ]);
    setSelectedStoryContextId(storyContextId);
    setNewStoryContextName("");
    setShowInlineContextCreate(false);
    setError("");
  }

  return (
    <section className="page page-start">
      <div className="start-hero-container">
        <div className="start-drag-strip" aria-hidden="true">
          <div className="start-drag-pill" />
          <span className="start-drag-caption">MK Studio</span>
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

          <div className="action-grid-hero">
            <button
              type="button"
              className="action-card-hero primary-btn"
              onClick={() => setShowNewDialog(true)}
            >
              <div className="card-icon-modern">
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
              className="action-card-hero secondary-btn"
              onClick={() => void handleOpen("")}
            >
              <div className="card-icon-modern">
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
            <div className="start-recent-section start-info-panel" aria-labelledby="recent-projects-title">
              <div className="start-panel-head">
                <h2 id="recent-projects-title" className="recent-section-title">
                  Gần đây
                </h2>
                <span className="section-meta">{recentProjects.length} mục</span>
              </div>

              <div className="recent-list-container">
                {recentProjects.length > 0 ? (
                  <div className="recent-rows-list">
                    {recentProjects.map((project) => (
                      <button
                        type="button"
                        className="recent-row-item"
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
                ) : (
                  <div className="recent-empty-placeholder">
                    <strong>Chưa có dự án gần đây</strong>
                    <span>Tạo dự án mới hoặc mở một file để thấy danh sách tại đây.</span>
                  </div>
                )}
              </div>
            </div>

            <div className="start-info-panel start-tool-section" aria-labelledby="tool-section-title">
              <div className="start-panel-head">
                <h2 id="tool-section-title" className="recent-section-title">
                  Công cụ
                </h2>
                <span className="section-meta">{tools.length} mục</span>
              </div>

              <div className="tool-list-start">
                {tools.length > 0 ? (
                  tools.map((tool) => (
                    <div
                      className={`tool-row-start ${isWorkflowTool(tool.id) ? "is-actionable" : ""}${tool.id === "crop-images" && !hasCropSession ? " tool-row-needs-prep" : ""}`}
                      key={tool.id}
                      title={
                        tool.id === "crop-images" && !hasCropSession
                          ? "Chưa có ảnh đã tải — dùng «Tải ảnh» trước"
                          : undefined
                      }
                      onClick={
                        tool.id === "download-images"
                          ? onOpenDownload
                          : tool.id === "crop-images"
                            ? onOpenCrop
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
                              }
                            }
                          : undefined
                      }
                    >
                      <div className={`tool-row-icon ${tool.kind}`}>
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
                        <span className="tool-row-title">{tool.title}</span>
                        <span className="tool-row-subtitle">{toolSubtitle(tool)}</span>
                      </div>
                      <span className={`tool-row-badge ${tool.kind}`}>{toolBadgeLabel(tool.kind)}</span>
                    </div>
                  ))
                ) : (
                  <div className="recent-empty-placeholder">
                    <strong>Chưa có công cụ</strong>
                    <span>Danh sách sẽ hiện khi backend sẵn sàng.</span>
                  </div>
                )}
              </div>
            </div>
          </section>

          <div className="start-footer-exit">
            <button
              type="button"
              className="exit-btn-minimal"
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
              <span>Thoát ứng dụng</span>
            </button>
          </div>
        </div>

        {showNewDialog && (
          <div
            className="modal-overlay"
            role="presentation"
            onClick={() => setShowNewDialog(false)}
          >
            <div
              ref={newProjectDialogRef}
              role="dialog"
              aria-modal="true"
              aria-labelledby="new-project-title"
              className="modal-content modern-popup"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="modal-header">
                <div>
                  <p className="section-label">Dự án mới</p>
                  <h2 id="new-project-title">Tạo dự án</h2>
                </div>
                <button
                  type="button"
                  className="close-btn"
                  onClick={() => setShowNewDialog(false)}
                  aria-label="Đóng hộp thoại"
                >
                  &times;
                </button>
              </div>

              <div className="modal-body">
                <div className="input-group-modern">
                  <label htmlFor="project-name">Tên dự án</label>
                  <input
                    id="project-name"
                    placeholder="Nhập tên dự án..."
                    value={createName}
                    onChange={(event) => setCreateName(event.target.value)}
                  />
                </div>

                <div className="input-group-modern">
                  <label htmlFor="project-path">Thư mục lưu</label>
                  <div className="input-with-action">
                    <input
                      id="project-path"
                      readOnly
                      placeholder="Chọn thư mục..."
                      value={createPath}
                    />
                    <button
                      type="button"
                      className="action-small-btn"
                      onClick={() => void handleBrowseDirectory()}
                    >
                      Duyệt
                    </button>
                  </div>
                </div>

                <div className="input-group-modern">
                  <label htmlFor="project-story-context">Mạch truyện</label>
                  <div className="input-with-action context-picker-row">
                    <select
                      id="project-story-context"
                      className="modern-select context-select"
                      value={selectedStoryContextId}
                      onChange={(event) => setSelectedStoryContextId(event.target.value)}
                    >
                      <option value="">Chọn mạch truyện có sẵn...</option>
                      {storyContexts.map((context) => (
                        <option key={context.id} value={context.id}>
                          {context.name}
                          {context.profileCount > 0 ? ` (${context.profileCount} hồ sơ)` : ""}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="action-small-btn"
                      onClick={() => {
                        setShowInlineContextCreate((current) => !current);
                        setError("");
                      }}
                    >
                      Mới
                    </button>
                  </div>
                  <span className="context-helper-text">
                    Sau này dự án sẽ gắn với mạch truyện bạn chọn ở đây.
                  </span>
                </div>

                {showInlineContextCreate && (
                  <div className="context-inline-create">
                    <div className="input-group-modern compact">
                      <label htmlFor="new-story-context-name">Tên mạch truyện mới</label>
                      <div className="input-with-action">
                        <input
                          id="new-story-context-name"
                          placeholder="Ví dụ: Đấu La Đại Lục"
                          value={newStoryContextName}
                          onChange={(event) => setNewStoryContextName(event.target.value)}
                        />
                        <button
                          type="button"
                          className="action-small-btn"
                          onClick={handleCreateStoryContextPreview}
                        >
                          Thêm
                        </button>
                      </div>
                    </div>
                  </div>
                )}
              </div>

              <div className="modal-footer">
                <button
                  type="button"
                  className="btn-cancel"
                  onClick={() => setShowNewDialog(false)}
                >
                  Hủy
                </button>
                <button
                  type="button"
                  className="btn-primary-gradient"
                  onClick={() => void handleCreate()}
                >
                  Tạo dự án
                </button>
              </div>
            </div>
          </div>
        )}

        {error && <div className="error-banner-minimal">{error}</div>}
      </div>
    </section>
  );
}
