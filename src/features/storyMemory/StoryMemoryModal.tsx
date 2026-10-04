import { useEffect, useState } from "react";
import { PencilSimple, Trash, X } from "@phosphor-icons/react";

import { fetchJson } from "../../api/client";
import "./StoryMemoryModal.css";
import {
  Button,
  ConfirmModal,
  EmptyState,
  Modal,
  Skeleton,
  TextArea,
  showToast,
} from "../../components/ui";

type StoryMemoryItem = {
  id: string;
  memory: string;
  created_at?: string;
  metadata?: Record<string, unknown>;
};

type ProjectContextSettings = {
  session_window_size: number;
};

type StoryContextOption = {
  id: string;
  name: string;
  profileCount: number;
};

type CurrentProjectSummary = {
  has_project: boolean;
  name?: string;
  story?: {
    story_id?: string;
    story_name?: string;
    locked?: boolean;
  } | null;
};

import type { ApiResponse } from "../../api/types";

interface StoryMemoryModalProps {
  open: boolean;
  onClose: () => void;
  preselectedProjectId?: string;
  useCurrentProject?: boolean;
  availableProjects?: { name: string; path: string; id?: string }[];
}

export function StoryMemoryModal({
  open,
  onClose,
  preselectedProjectId,
  useCurrentProject = false,
  availableProjects = [],
}: StoryMemoryModalProps) {
  const [memories, setMemories] = useState<StoryMemoryItem[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [selectedProjectId, setSelectedProjectId] = useState<string>(
    preselectedProjectId || "",
  );
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editValue, setEditValue] = useState("");
  const [newMemoryValue, setNewMemoryValue] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isClearing, setIsClearing] = useState(false);
  const [contextSettings, setContextSettings] = useState<ProjectContextSettings>({
    session_window_size: 10,
  });
  const [contextSettingsLoading, setContextSettingsLoading] = useState(false);
  const [contextSettingsSaving, setContextSettingsSaving] = useState(false);
  const [storyContexts, setStoryContexts] = useState<StoryContextOption[]>([]);
  const [storyContextsLoading, setStoryContextsLoading] = useState(false);
  const [currentProjectName, setCurrentProjectName] = useState("");
  const [contextProjectId, setContextProjectId] = useState("");
  const [activeStoryId, setActiveStoryId] = useState("");
  const [activeStoryName, setActiveStoryName] = useState("");
  const [storyActionId, setStoryActionId] = useState<string | null>(null);

  // Tab state
  const [activeTab, setActiveTab] = useState<"memory" | "profile" | "characters" | "lore">("memory");

  // Story profile tab state
  const [storyProfile, setStoryProfile] = useState<{
    tone: string;
    style_guide: string;
    narration_notes: string;
    tts_notes: string;
    forbidden_patterns: string[];
    writing_language: string;
    vision_session_id: string;
    writer_session_id: string;
    sessions: Array<{ role: string; provider_id: string; provider_name: string; model: string; session_id: string; status: string }>;
    project_contexts: Array<{ project_id: string; summary: string; recent_narrations: string[]; predecessor_project_id?: string | null }>;
  } | null>(null);
  const [profileLoaded, setProfileLoaded] = useState(false);
  const [profileLoadedStoryId, setProfileLoadedStoryId] = useState("");
  const [profileSaving, setProfileSaving] = useState(false);

  // Characters tab state
  const [characters, setCharacters] = useState<Array<{
    id?: string;
    character_id?: string;
    canonical_name: string;
    aliases: string[];
    role: string;
    gender?: string;
    gender_hint?: string;
  }>>([]);
  const [charactersLoaded, setCharactersLoaded] = useState(false);
  const [charactersLoadedStoryId, setCharactersLoadedStoryId] = useState("");
  const [newCharName, setNewCharName] = useState("");
  const [newCharRole, setNewCharRole] = useState("");
  const [newCharGender, setNewCharGender] = useState("Nam");
  const [charSaving, setCharSaving] = useState(false);

  // Lore docs tab state
  const [loreDocs, setLoreDocs] = useState<Array<{
    doc_id: number;
    doc_type: string;
    content: string;
    tags: string[];
    priority: number;
  }>>([]);
  const [loreLoaded, setLoreLoaded] = useState(false);
  const [loreLoadedStoryId, setLoreLoadedStoryId] = useState("");
  const [newLoreContent, setNewLoreContent] = useState("");
  const [newLoreType, setNewLoreType] = useState("fact");
  const [loreSaving, setLoreSaving] = useState(false);
  const [confirmState, setConfirmState] = useState<{
    open: boolean;
    title: string;
    message: string;
    danger: boolean;
    onConfirm: () => void;
  }>({ open: false, title: "", message: "", danger: false, onConfirm: () => {} });

  function askConfirm(title: string, message: string, danger = true): Promise<boolean> {
    return new Promise((resolve) => {
      setConfirmState({
        open: true,
        title,
        message,
        danger,
        onConfirm: () => {
          setConfirmState((s) => ({ ...s, open: false }));
          resolve(true);
        },
      });
    });
  }

  function handleConfirmCancel() {
    setConfirmState((s) => ({ ...s, open: false }));
  }

  const shouldUseCurrentProject = useCurrentProject && !preselectedProjectId;
  const hasTargetProject = shouldUseCurrentProject || Boolean(selectedProjectId);
  const canEditContextWindow = shouldUseCurrentProject;
  const canManageActiveStory = shouldUseCurrentProject;

  function normalizeMemoryItem(item: any): StoryMemoryItem {
    const metadata =
      item?.metadata && typeof item.metadata === "object" ? item.metadata : {};
    const fallbackTimestamp =
      typeof metadata.timestamp === "string" ? metadata.timestamp : undefined;
    return {
      id: String(item?.id ?? item?.memory_id ?? ""),
      memory: String(item?.memory ?? item?.text ?? item?.content ?? ""),
      created_at:
        typeof item?.created_at === "string"
          ? item.created_at
          : typeof item?.updated_at === "string"
            ? item.updated_at
            : fallbackTimestamp,
      metadata,
    };
  }

  async function loadMemories() {
    if (!hasTargetProject) {
      setMemories([]);
      return;
    }

    setIsLoading(true);
    try {
      const query =
        !shouldUseCurrentProject && selectedProjectId
          ? `?project_id=${encodeURIComponent(selectedProjectId)}`
          : "";
      const res = await fetchJson<ApiResponse<any[]>>(`/memory/list${query}`);
      if (!res.ok) {
        throw new Error(res.error || "Không tải được context");
      }
      setMemories(
        Array.isArray(res.data)
          ? res.data.map(normalizeMemoryItem).filter((item) => item.id)
          : [],
      );
    } catch (_err) {
      showToast.error("Không tải được dữ liệu context.");
    } finally {
      setIsLoading(false);
    }
  }

  async function loadContextSettings() {
    if (!canEditContextWindow) {
      setContextSettings({ session_window_size: 10 });
      return;
    }
    setContextSettingsLoading(true);
    try {
      const res = await fetchJson<ApiResponse<ProjectContextSettings>>(
        "/projects/current/context-settings",
      );
      if (!res.ok || !res.data) {
        throw new Error(res.error || "Không tải được cài đặt context");
      }
      const raw = Number(res.data.session_window_size ?? 10);
      const safeValue = Number.isFinite(raw)
        ? Math.max(1, Math.min(20, Math.round(raw)))
        : 10;
      setContextSettings({ session_window_size: safeValue });
    } catch (_err) {
      showToast.error("Không tải được cài đặt context của project.");
      setContextSettings({ session_window_size: 10 });
    } finally {
      setContextSettingsLoading(false);
    }
  }

  async function loadStoryContexts() {
    setStoryContextsLoading(true);
    try {
      const [storiesResponse, currentProjectResponse] = await Promise.all([
        fetchJson<ApiResponse<StoryContextOption[]>>("/story/stories"),
        canManageActiveStory
          ? fetchJson<ApiResponse<CurrentProjectSummary>>("/projects/current")
          : Promise.resolve(null),
      ]);

      const stories = Array.isArray(storiesResponse.data)
        ? storiesResponse.data
        : [];
      setStoryContexts(stories);

      if (currentProjectResponse?.data) {
        const story = currentProjectResponse.data.story ?? null;
        setCurrentProjectName(currentProjectResponse.data.name ?? "");
        setActiveStoryId(story?.story_id ?? "");
        setActiveStoryName(story?.story_name ?? "");
      } else {
        setCurrentProjectName("");
        setActiveStoryId("");
        setActiveStoryName("");
      }
    } catch (_err) {
      showToast.error("Không tải được danh sách ngữ cảnh.");
    } finally {
      setStoryContextsLoading(false);
    }
  }

  async function loadStoryProfile(force = false) {
    if (!activeStoryId || (!force && profileLoaded && profileLoadedStoryId === activeStoryId)) return;
    try {
      if (shouldUseCurrentProject) {
        const current = await fetchJson<ApiResponse<{project_id: string}>>("/projects/current");
        if (current.ok && current.data) setContextProjectId(current.data.project_id);
      }
      const res = await fetchJson<ApiResponse<any>>(`/story/stories/${activeStoryId}/profile`);
      if (res.ok && res.data) {
        setStoryProfile({
          tone: res.data.tone ?? "neutral",
          style_guide: res.data.style_guide ?? "",
          narration_notes: res.data.narration_notes ?? "",
          tts_notes: res.data.tts_notes ?? "",
          forbidden_patterns: res.data.forbidden_patterns ?? [],
          writing_language: res.data.writing_language ?? "vi",
          vision_session_id: res.data.vision_session_id ?? "",
          writer_session_id: res.data.writer_session_id ?? "",
          sessions: res.data.sessions ?? [],
          project_contexts: res.data.project_contexts ?? [],
        });
        setProfileLoaded(true);
        setProfileLoadedStoryId(activeStoryId);
      }
    } catch (_err) {
      showToast.error("Không tải được hồ sơ truyện.");
    }
  }

  async function savePredecessor(projectId: string, predecessor: string) {
    try {
      const res = await fetchJson<ApiResponse<boolean>>(`/story/stories/${activeStoryId}/profile`, { method: "PATCH", body: JSON.stringify({context_project_id: projectId, predecessor_project_id: predecessor || null}) });
      if (!res.ok) throw new Error(res.error || "Không lưu được chương tiền nhiệm");
      showToast.success("Đã lưu chương tiền nhiệm. Lần chạy tiếp theo dùng ngữ cảnh đã chọn.");
      await loadStoryProfile(true);
    } catch (error) { showToast.error(error instanceof Error ? error.message : "Không lưu được chương tiền nhiệm"); }
  }

  async function loadCharacters(force = false) {
    if (!activeStoryId || (!force && charactersLoaded && charactersLoadedStoryId === activeStoryId)) return;
    try {
      const res = await fetchJson<ApiResponse<any[]>>(`/story/stories/${activeStoryId}/characters`);
      if (res.ok && Array.isArray(res.data)) {
        setCharacters(res.data);
        setCharactersLoaded(true);
        setCharactersLoadedStoryId(activeStoryId);
      }
    } catch (_err) {
      showToast.error("Không tải được danh sách nhân vật.");
    }
  }

  async function loadLoreDocs(force = false) {
    if (!activeStoryId || (!force && loreLoaded && loreLoadedStoryId === activeStoryId)) return;
    try {
      const res = await fetchJson<ApiResponse<any[]>>(`/story/stories/${activeStoryId}/lore-docs`);
      if (res.ok && Array.isArray(res.data)) {
        setLoreDocs(res.data);
        setLoreLoaded(true);
        setLoreLoadedStoryId(activeStoryId);
      }
    } catch (_err) {
      showToast.error("Không tải được lore docs.");
    }
  }

  async function handleSaveProfile() {
    if (!activeStoryId || !storyProfile) return;
    setProfileSaving(true);
    try {
      const res = await fetchJson<ApiResponse<any>>(`/story/stories/${activeStoryId}/profile`, {
        method: "PATCH",
        body: JSON.stringify(storyProfile),
      });
      if (!res.ok) throw new Error(res.error || "Lỗi lưu hồ sơ");
      showToast.success("Đã lưu hồ sơ truyện.");
    } catch (_err) {
      showToast.error("Lưu hồ sơ thất bại.");
    } finally {
      setProfileSaving(false);
    }
  }

  async function handleAddCharacter() {
    if (!activeStoryId || !newCharName.trim()) return;
    setCharSaving(true);
    try {
      const res = await fetchJson<ApiResponse<any>>(`/story/stories/${activeStoryId}/characters`, {
        method: "POST",
        body: JSON.stringify({
          canonical_name: newCharName.trim(),
          role: newCharRole.trim(),
          gender: newCharGender.trim(),
        }),
      });
      if (!res.ok) throw new Error(res.error || "Lỗi thêm nhân vật");
      setNewCharName("");
      setNewCharRole("");
      setNewCharGender("Nam");
      setCharactersLoaded(false);
      await loadCharacters(true);
      showToast.success("Đã thêm nhân vật.");
    } catch (_err) {
      showToast.error("Thêm nhân vật thất bại.");
    } finally {
      setCharSaving(false);
    }
  }

  async function handleDeleteCharacter(characterId: string) {
    if (!characterId) return;
    if (!await askConfirm("Xóa nhân vật", "Xóa nhân vật này?")) return;
    try {
      const res = await fetchJson<ApiResponse<any>>(`/story/stories/${activeStoryId}/characters/${characterId}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(res.error || "Lỗi xóa");
      setCharacters((prev) => prev.filter((c) => (c.id || c.character_id) !== characterId));
      showToast.success("Đã xóa nhân vật.");
    } catch (_err) {
      showToast.error("Xóa nhân vật thất bại.");
    }
  }

  async function handleAddLoreDoc() {
    if (!activeStoryId || !newLoreContent.trim()) return;
    setLoreSaving(true);
    try {
      const res = await fetchJson<ApiResponse<any>>(`/story/stories/${activeStoryId}/lore-docs`, {
        method: "POST",
        body: JSON.stringify({ doc_type: newLoreType, content: newLoreContent.trim() }),
      });
      if (!res.ok) throw new Error(res.error || "Lỗi thêm lore doc");
      setNewLoreContent("");
      setLoreLoaded(false);
      await loadLoreDocs(true);
      showToast.success("Đã thêm lore doc.");
    } catch (_err) {
      showToast.error("Thêm lore doc thất bại.");
    } finally {
      setLoreSaving(false);
    }
  }

  async function handleDeleteLoreDoc(docId: number) {
    if (!await askConfirm("Xóa lore doc", "Xóa lore doc này?")) return;
    try {
      const res = await fetchJson<ApiResponse<any>>(`/story/stories/${activeStoryId}/lore-docs/${docId}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(res.error || "Lỗi xóa");
      setLoreDocs((prev) => prev.filter((d) => d.doc_id !== docId));
      showToast.success("Đã xóa lore doc.");
    } catch (_err) {
      showToast.error("Xóa lore doc thất bại.");
    }
  }

  useEffect(() => {
    if (!open) {
      return;
    }
    void loadMemories();
    void loadContextSettings();
    void loadStoryContexts();
  }, [open, selectedProjectId, shouldUseCurrentProject]);

  useEffect(() => {
    setStoryProfile(null);
    setProfileLoaded(false);
    setProfileLoadedStoryId("");
    setCharacters([]);
    setCharactersLoaded(false);
    setCharactersLoadedStoryId("");
    setLoreDocs([]);
    setLoreLoaded(false);
    setLoreLoadedStoryId("");
    setNewCharName("");
    setNewCharRole("");
    setNewLoreContent("");
  }, [activeStoryId]);

  useEffect(() => {
    if (!open || !activeStoryId) return;
    if (activeTab === "profile") void loadStoryProfile(true);
    if (activeTab === "characters") void loadCharacters();
    if (activeTab === "lore") void loadLoreDocs();
  }, [activeTab, activeStoryId, open]);

  useEffect(() => {
    if (preselectedProjectId) {
      setSelectedProjectId(preselectedProjectId);
    }
  }, [preselectedProjectId]);

  async function handleAddMemory() {
    const trimmed = newMemoryValue.trim();
    if (!trimmed) {
      showToast.error("Nhập context trước khi thêm.");
      return;
    }
    setIsSubmitting(true);
    try {
      const body: Record<string, string> = { memory_text: trimmed };
      if (!shouldUseCurrentProject && selectedProjectId) {
        body.project_id = selectedProjectId;
      }
      const res = await fetchJson<ApiResponse<any>>("/memory/add", {
        method: "POST",
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        throw new Error(res.error || "Lỗi thêm context");
      }
      setNewMemoryValue("");
      await loadMemories();
      showToast.success("Đã thêm context mới.");
    } catch (_err) {
      showToast.error("Thêm context thất bại.");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleDelete(id: string) {
    if (!await askConfirm("Xóa ký ức", "Bạn có chắc muốn xóa ký ức này không? AI sẽ quên chi tiết này.")) {
      return;
    }

    try {
      const body: Record<string, string> = { memory_id: id };
      if (!shouldUseCurrentProject && selectedProjectId) {
        body.project_id = selectedProjectId;
      }
      const res = await fetchJson<ApiResponse<any>>("/memory/delete", {
        method: "DELETE",
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        throw new Error(res.error || "Lỗi xóa");
      }
      setMemories((prev) => prev.filter((m) => m.id !== id));
      showToast.success("Đã xóa context.");
    } catch (_err) {
      showToast.error("Xóa thất bại.");
    }
  }

  async function handleSaveEdit() {
    if (!editingId || !editValue.trim()) {
      return;
    }

    try {
      const body: Record<string, string> = {
        memory_id: editingId,
        new_text: editValue.trim(),
      };
      if (!shouldUseCurrentProject && selectedProjectId) {
        body.project_id = selectedProjectId;
      }
      const res = await fetchJson<ApiResponse<any>>("/memory/update", {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        throw new Error(res.error || "Lỗi cập nhật");
      }
      setMemories((prev) =>
        prev.map((m) =>
          m.id === editingId ? { ...m, memory: editValue.trim() } : m,
        ),
      );
      setEditingId(null);
      setEditValue("");
      showToast.success("Đã cập nhật context.");
    } catch (_err) {
      showToast.error("Cập nhật thất bại.");
    }
  }

  async function handleClearAll() {
    if (!hasTargetProject) {
      return;
    }
    if (!await askConfirm("Xóa toàn bộ context", "Xóa toàn bộ context của project này? AI sẽ quên các fact đã lưu.")) {
      return;
    }
    setIsClearing(true);
    try {
      const res = await fetchJson<ApiResponse<any>>("/memory/clear", {
        method: "POST",
        body: JSON.stringify(
          shouldUseCurrentProject ? {} : { project_id: selectedProjectId },
        ),
      });
      if (!res.ok) {
        throw new Error(res.error || "Lỗi xóa toàn bộ context");
      }
      setMemories([]);
      setEditingId(null);
      setEditValue("");
      showToast.success("Đã xóa toàn bộ context.");
    } catch (_err) {
      showToast.error("Không xóa được toàn bộ context.");
    } finally {
      setIsClearing(false);
    }
  }

  async function handleSaveContextSettings() {
    setContextSettingsSaving(true);
    try {
      const res = await fetchJson<ApiResponse<ProjectContextSettings>>(
        "/projects/current/context-settings",
        {
          method: "PATCH",
          body: JSON.stringify({
            session_window_size: contextSettings.session_window_size,
          }),
        },
      );
      if (!res.ok || !res.data) {
        throw new Error(res.error || "Không lưu được cài đặt context");
      }
      const raw = Number(
        res.data.session_window_size ?? contextSettings.session_window_size,
      );
      const safeValue = Number.isFinite(raw)
        ? Math.max(1, Math.min(20, Math.round(raw)))
        : 10;
      setContextSettings({ session_window_size: safeValue });
      showToast.success("Đã lưu độ rộng context cho project.");
    } catch (_err) {
      showToast.error("Không lưu được cài đặt context.");
    } finally {
      setContextSettingsSaving(false);
    }
  }

  async function handleActivateStory(story: StoryContextOption) {
    if (!canManageActiveStory) {
      return;
    }
    setStoryActionId(story.id);
    try {
      const res = await fetchJson<ApiResponse<CurrentProjectSummary>>(
        "/projects/current/story-context",
        {
          method: "PATCH",
          body: JSON.stringify({ story_id: story.id }),
        },
      );
      if (!res.ok || !res.data) {
        throw new Error(res.error || "Không đổi được ngữ cảnh.");
      }
      setActiveStoryId(story.id);
      setActiveStoryName(story.name);
      setCurrentProjectName(res.data.name ?? currentProjectName);
      await loadStoryContexts();
      showToast.success(`Đã chuyển sang ngữ cảnh "${story.name}".`);
    } catch (_err) {
      showToast.error("Không đổi được ngữ cảnh đang dùng.");
    } finally {
      setStoryActionId(null);
    }
  }

  async function handleDeleteStory(story: StoryContextOption) {
    if (
      !await askConfirm(
        "Xóa ngữ cảnh",
        `Xóa ngữ cảnh "${story.name}"? Chỉ ngữ cảnh không còn project dùng mới được xóa.`,
      )
    ) {
      return;
    }
    setStoryActionId(story.id);
    try {
      const res = await fetchJson<ApiResponse<{ deleted: boolean }>>(
        `/story/stories/${encodeURIComponent(story.id)}`,
        { method: "DELETE" },
      );
      if (!res.ok || !res.data?.deleted) {
        throw new Error(res.error || "Không xóa được ngữ cảnh.");
      }
      setStoryContexts((prev) => prev.filter((item) => item.id !== story.id));
      showToast.success(`Đã xóa ngữ cảnh "${story.name}".`);
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Không xóa được ngữ cảnh.";
      showToast.error(message);
    } finally {
      setStoryActionId(null);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="modern-popup memory-modal-panel"
      ariaLabelledBy="memory-modal-title"
    >
      <div className="modal-header">
        <h2 id="memory-modal-title">Thiết lập context</h2>
        <button type="button" className="close-btn modal-close" onClick={onClose} aria-label="Đóng">
          <X size={16} weight="bold" />
        </button>
      </div>

      <div className="modal-body">
        {/* Tab navigation */}
        <div className="memory-tabs" role="tablist">
          {(["memory", "profile", "characters", "lore"] as const).map((tab) => {
            const labels = { memory: "Trí nhớ", profile: "Hồ sơ truyện", characters: "Nhân vật", lore: "Lore docs" };
            return (
              <button
                key={tab}
                role="tab"
                type="button"
                className={`memory-tab-btn${activeTab === tab ? " active" : ""}`}
                aria-selected={activeTab === tab}
                onClick={() => setActiveTab(tab)}
              >
                {labels[tab]}
              </button>
            );
          })}
        </div>

        {activeTab === "memory" && (<>
        <div className="memory-overview-card">
          <p className="memory-overview-title">Ngữ cảnh truyện đang dùng</p>
          <p className="memory-overview-text">
            Màn này giờ chỉ còn một chỗ để quản lý context: chọn story arc cho
            project hiện tại, xóa ngữ cảnh không còn dùng, và chỉnh bộ nhớ thủ công
            cho AI ngay bên dưới.
          </p>
          <div className="story-context-current-row">
            <div className="story-context-current-copy">
              <span className="memory-window-label">Ngữ cảnh hoạt động</span>
              <span className="memory-window-subtitle">
                {canManageActiveStory
                  ? activeStoryName
                    ? `${activeStoryName}${currentProjectName ? ` • ${currentProjectName}` : ""}`
                    : "Project hiện tại chưa gắn story arc."
                  : "Mở project trong editor để đổi ngữ cảnh hoạt động."}
              </span>
            </div>
            {canManageActiveStory && activeStoryName ? (
              <span className="story-context-active-badge">Đang dùng</span>
            ) : null}
          </div>
          <div className="story-context-list">
            {storyContextsLoading ? (
              <>
                <Skeleton height={72} />
                <Skeleton height={72} />
              </>
            ) : storyContexts.length === 0 ? (
              <EmptyState
                title="Chưa có ngữ cảnh"
                description="Tạo story arc từ màn tạo project trước, rồi quay lại đây để gán hoặc dọn dẹp."
              />
            ) : (
              storyContexts.map((story) => {
                const isActive = story.id === activeStoryId;
                const isBusy = storyActionId === story.id;
                const canDelete = story.profileCount === 0;
                return (
                  <div
                    key={story.id}
                    className={`ui-surface-row story-context-item${
                      isActive ? " is-active" : ""
                    }`}
                  >
                    <div className="story-context-item-copy">
                      <div className="story-context-item-head">
                        <strong>{story.name}</strong>
                        {isActive ? (
                          <span className="story-context-inline-badge">
                            Đang dùng
                          </span>
                        ) : null}
                      </div>
                      <span className="story-context-item-meta">
                        {story.profileCount > 0
                          ? `${story.profileCount} project đang dùng`
                          : "Chưa có project nào dùng"}
                      </span>
                    </div>
                    <div className="story-context-item-actions">
                      {canManageActiveStory ? (
                        <Button
                          variant={isActive ? "secondary" : "primary"}
                          size="sm"
                          disabled={isActive}
                          loading={!isActive && isBusy}
                          onClick={() => void handleActivateStory(story)}
                        >
                          {isActive ? "Đang dùng" : "Dùng ngữ cảnh này"}
                        </Button>
                      ) : null}
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={!canDelete || isBusy}
                        onClick={() => void handleDeleteStory(story)}
                        title={
                          canDelete
                            ? "Xóa ngữ cảnh này"
                            : "Chỉ xóa được ngữ cảnh không còn project sử dụng"
                        }
                      >
                        Xóa
                      </Button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>

        <div className="memory-overview-card">
          <p className="memory-overview-title">Context ngắn hạn của project</p>
          <div className="memory-window-controls">
            <div className="memory-window-copy">
              <span className="memory-window-label">Độ rộng context ngắn hạn</span>
              <span className="memory-window-subtitle">
                Số câu narration ở các khung trước được bơm vào mỗi lượt chạy của story agent cho project này.
                Unified AI dùng nó để hiểu ảnh theo đúng mạch truyện, còn cụm Self-Review dùng nó để tối ưu từ nối và kiểm tra xưng hô.
              </span>
            </div>
            <div className="memory-window-editor">
              <input
                type="range"
                min={1}
                max={20}
                step={1}
                value={contextSettings.session_window_size}
                onChange={(event) =>
                  setContextSettings((current) => ({
                    ...current,
                    session_window_size: Math.max(
                      1,
                      Math.min(
                        20,
                        parseInt(event.target.value, 10) || 10,
                      ),
                    ),
                  }))
                }
                disabled={
                  !canEditContextWindow ||
                  contextSettingsLoading ||
                  contextSettingsSaving
                }
              />
              <strong>{contextSettings.session_window_size} khung</strong>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void handleSaveContextSettings()}
                disabled={!canEditContextWindow || contextSettingsLoading}
                loading={contextSettingsSaving}
              >
                Lưu độ rộng
              </Button>
            </div>
          </div>
        </div>

        {!preselectedProjectId && !shouldUseCurrentProject && (
          <div className="memory-project-selector memory-toolbar">
            <label
              className="input-label"
              style={{ display: "block", marginBottom: "0.5rem" }}
            >
              Chọn Dự Án
            </label>
            <select
              className="modern-select"
              value={selectedProjectId}
              onChange={(e) => setSelectedProjectId(e.target.value)}
              style={{ width: "100%" }}
            >
              <option value="">-- Chọn dự án gần đây --</option>
              {availableProjects.map((proj, idx) => (
                <option key={proj.id || proj.path || idx} value={proj.id || proj.path || proj.name}>
                  {proj.name}
                </option>
              ))}
            </select>
          </div>
        )}

        {hasTargetProject && (
          <div className="memory-composer">
            <div className="memory-section-copy">
              <p className="memory-overview-title">Bộ nhớ thủ công</p>
              <p className="memory-overview-text">
                Thêm các fact cố định để AI bám lore, quan hệ nhân vật và chi tiết
                cần nhớ xuyên suốt.
              </p>
            </div>
            <TextArea
              rows={4}
              value={newMemoryValue}
              onChange={(event) => setNewMemoryValue(event.target.value)}
              placeholder="Ví dụ: Nhân vật tóc bạc tên là Hạo, là sư huynh của Lâm và luôn che giấu vết thương ở tay trái."
            />
            <div className="memory-composer-actions">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void loadMemories()}
                disabled={isLoading || isSubmitting}
              >
                Làm mới
              </Button>
              <Button
                variant="danger"
                size="sm"
                onClick={() => void handleClearAll()}
                disabled={
                  isLoading ||
                  isSubmitting ||
                  isClearing ||
                  memories.length === 0
                }
              >
                Xóa hết
              </Button>
              <Button
                variant="primary"
                size="sm"
                onClick={() => void handleAddMemory()}
                loading={isSubmitting}
              >
                Thêm context
              </Button>
            </div>
          </div>
        )}

        <div className="memory-list-container">
          {!hasTargetProject ? (
            <EmptyState
              title="Chưa chọn dự án"
              description="Vui lòng chọn một dự án để xem context thủ công đã lưu."
            />
          ) : isLoading ? (
            <div className="memory-list-skeletons">
              <Skeleton height={60} />
              <Skeleton height={60} />
              <Skeleton height={60} />
            </div>
          ) : memories.length === 0 ? (
            <EmptyState
              title="Bộ nhớ thủ công đang trống"
              description="Thêm fact ở phía trên để AI bám theo khi viết lại caption và nhớ nhân vật."
            />
          ) : (
            <div className="memory-list">
              {memories.map((item) => (
                <div key={item.id} className="ui-surface-row memory-item">
                  {editingId === item.id ? (
                    <>
                      <TextArea
                        rows={5}
                        className="memory-item-editor"
                        value={editValue}
                        onChange={(e) => setEditValue(e.target.value)}
                        autoFocus
                      />
                      <div className="memory-item-actions memory-item-actions--editing">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => {
                            setEditingId(null);
                            setEditValue("");
                          }}
                        >
                          Hủy
                        </Button>
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => void handleSaveEdit()}
                        >
                          Lưu
                        </Button>
                      </div>
                    </>
                  ) : (
                    <>
                      <p className="memory-item-text">{item.memory}</p>
                      <div className="memory-item-footer">
                        <span className="memory-item-date">
                          {item.created_at
                            ? new Date(item.created_at).toLocaleString("vi-VN")
                            : "Mới cập nhật"}
                        </span>
                        <div className="memory-item-actions">
                          <button
                            className="mini-action-btn"
                            type="button"
                            title="Sửa context"
                            onClick={() => {
                              setEditingId(item.id);
                              setEditValue(item.memory);
                            }}
                          >
                            <PencilSimple weight="regular" size={14} aria-hidden />
                          </button>
                          <button
                            className="mini-action-btn del"
                            type="button"
                            title="Xóa context"
                            onClick={() => void handleDelete(item.id)}
                          >
                            <Trash weight="regular" size={14} aria-hidden />
                          </button>
                        </div>
                      </div>
                    </>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
        </>)}

        {/* Hồ sơ truyện tab */}
        {activeTab === "profile" && (
          <div className="memory-tab-panel">
            {!activeStoryId ? (
              <p className="memory-overview-text">Chưa có story arc hoạt động.</p>
            ) : !storyProfile ? (
              <Skeleton height={200} />
            ) : (
              <div className="memory-profile-form">
                <p className="memory-overview-text">Phiên được lưu theo truyện, vai trò và provider/model đã gọi. Chọn lại truyện cho chap mới để tiếp tục dùng hồ sơ và ngữ cảnh đã lưu.</p>
                <label className="input-label">Các phiên AI đã sử dụng</label>
                {storyProfile.sessions.length === 0 ? <p className="memory-overview-text">Chưa gọi AI bằng phiên của truyện này.</p> : storyProfile.sessions.map((session) => (
                  <div key={session.session_id}>
                    <label className="input-label">{session.role === "writer" ? "Writer" : "Vision"} · {session.provider_name} · {session.model} · {session.status === "ok" ? "Thành công" : session.status === "failed" ? "Lần gọi cuối lỗi" : "Đã tạo"}</label>
                    <input className="modern-input" readOnly value={session.session_id} />
                  </div>
                ))}
                {contextProjectId && <>
                  <label className="input-label">Chương tiền nhiệm của project đang mở</label>
                  <select className="modern-input" value={storyProfile.project_contexts.find(c => c.project_id === contextProjectId)?.predecessor_project_id || ""} onChange={e => void savePredecessor(contextProjectId, e.target.value)}>
                    <option value="">Bắt đầu độc lập / không kế thừa chương trước</option>
                    {storyProfile.project_contexts.filter(c => c.project_id !== contextProjectId).map(c => <option key={c.project_id} value={c.project_id}>{availableProjects.find(p => p.id === c.project_id)?.name || c.project_id}</option>)}
                  </select>
                  <p className="memory-overview-text">Chọn chương trước khi tiếp tục truyện. App không tự lấy project vừa sửa gần nhất.</p>
                </>}
                <label className="input-label">Ngữ cảnh từ các project / chap</label>
                {storyProfile.project_contexts.length === 0 ? <p className="memory-overview-text">Chưa có diễn biến được lưu từ Narra.</p> : storyProfile.project_contexts.map((context) => (
                  <details key={context.project_id}>
                    <summary>{context.project_id} · {context.recent_narrations.length} câu gần nhất</summary>
                    <p>{context.summary}</p>
                  </details>
                ))}
                <label className="input-label">Tone</label>
                <input className="modern-input" value={storyProfile.tone} onChange={(e) => setStoryProfile((p) => p ? { ...p, tone: e.target.value } : p)} />
                <label className="input-label">Style guide</label>
                <TextArea rows={3} value={storyProfile.style_guide} onChange={(e) => setStoryProfile((p) => p ? { ...p, style_guide: e.target.value } : p)} />
                <label className="input-label">Narration notes</label>
                <TextArea rows={2} value={storyProfile.narration_notes} onChange={(e) => setStoryProfile((p) => p ? { ...p, narration_notes: e.target.value } : p)} />
                <label className="input-label">Ghi chú chuẩn bị lời đọc (không thay thiết lập giọng TTS)</label>
                <TextArea rows={2} value={storyProfile.tts_notes} onChange={(e) => setStoryProfile((p) => p ? { ...p, tts_notes: e.target.value } : p)} />
                <label className="input-label">Writing language</label>
                <select className="modern-input" value="vi" onChange={() => setStoryProfile(p => p ? {...p, writing_language: "vi"} : p)}><option value="vi">Tiếng Việt</option></select>
                <Button variant="primary" size="sm" loading={profileSaving} onClick={() => void handleSaveProfile()}>
                  Lưu hồ sơ
                </Button>
              </div>
            )}
          </div>
        )}

        {/* Nhân vật tab */}
        {activeTab === "characters" && (
          <div className="memory-tab-panel" data-testid="characters-tab">
            {!activeStoryId ? (
              <p className="memory-overview-text">Chưa có story arc hoạt động.</p>
            ) : !charactersLoaded ? (
              <Skeleton height={120} />
            ) : (
              <>
                <div className="memory-char-list">
                  {characters.length === 0 ? (
                    <EmptyState title="Chưa có nhân vật" description="Thêm nhân vật bên dưới." />
                  ) : (
                    characters.map((c) => {
                      const cid = c.id || c.character_id || "";
                      const g = c.gender || c.gender_hint || "";
                      const isMale = g.toLowerCase() === "nam" || g.toLowerCase() === "male";
                      return (
                        <div key={cid || c.canonical_name} className="ui-surface-row memory-char-item">
                          <div>
                            <strong>{c.canonical_name}</strong>
                            {c.role && <span className="memory-char-role"> · {c.role}</span>}
                            {g && g !== "unknown" && (
                              <span
                                className="memory-char-gender"
                                style={{
                                  color: isMale ? "#4dabf7" : "#ff8787",
                                  fontWeight: 600,
                                  marginLeft: "6px",
                                }}
                              >
                                ({g})
                              </span>
                            )}
                            {c.aliases && c.aliases.length > 0 && <div className="memory-char-aliases">Alias: {c.aliases.join(", ")}</div>}
                          </div>
                          <Button variant="ghost" size="sm" onClick={() => void handleDeleteCharacter(cid)}>Xóa</Button>
                        </div>
                      );
                    })
                  )}
                </div>
                <div className="memory-char-add" style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
                  <input
                    className="modern-input"
                    style={{ flex: "1 1 140px" }}
                    placeholder="Tên chuẩn (vd: Cố Trường Ca) *"
                    value={newCharName}
                    onChange={(e) => setNewCharName(e.target.value)}
                  />
                  <select
                    className="modern-select"
                    style={{ width: "95px" }}
                    value={newCharGender}
                    onChange={(e) => setNewCharGender(e.target.value)}
                    title="Giới tính"
                  >
                    <option value="Nam">Nam</option>
                    <option value="Nữ">Nữ</option>
                    <option value="Khác">Khác</option>
                  </select>
                  <input
                    className="modern-input"
                    style={{ flex: "1 1 140px" }}
                    placeholder="Vai trò (vd: Nhân vật chính)"
                    value={newCharRole}
                    onChange={(e) => setNewCharRole(e.target.value)}
                  />
                  <Button variant="primary" size="sm" loading={charSaving} onClick={() => void handleAddCharacter()}>Thêm nhân vật</Button>
                </div>
              </>
            )}
          </div>
        )}

        {/* Lore docs tab */}
        {activeTab === "lore" && (
          <div className="memory-tab-panel" data-testid="lore-docs-tab">
            {!activeStoryId ? (
              <p className="memory-overview-text">Chưa có story arc hoạt động.</p>
            ) : !loreLoaded ? (
              <Skeleton height={120} />
            ) : (
              <>
                <div className="memory-lore-list">
                  {loreDocs.length === 0 ? (
                    <EmptyState title="Chưa có lore doc" description="Thêm lore doc bên dưới." />
                  ) : (
                    loreDocs.map((d) => (
                      <div key={d.doc_id} className="ui-surface-row memory-lore-item">
                        <div>
                          <span className="memory-lore-type">[{d.doc_type}]</span>
                          <span className="memory-lore-content"> {d.content.slice(0, 100)}{d.content.length > 100 ? "..." : ""}</span>
                          {d.tags.length > 0 && <div className="memory-lore-tags">{d.tags.join(", ")}</div>}
                        </div>
                        <Button variant="ghost" size="sm" onClick={() => void handleDeleteLoreDoc(d.doc_id)}>Xóa</Button>
                      </div>
                    ))
                  )}
                </div>
                <div className="memory-lore-add">
                  <select className="modern-select" value={newLoreType} onChange={(e) => setNewLoreType(e.target.value)}>
                    <option value="fact">Fact</option>
                    <option value="event">Event</option>
                    <option value="rule">Rule</option>
                    <option value="character_note">Character note</option>
                  </select>
                  <TextArea rows={3} placeholder="Nội dung lore doc..." value={newLoreContent} onChange={(e) => setNewLoreContent(e.target.value)} />
                  <Button variant="primary" size="sm" loading={loreSaving} onClick={() => void handleAddLoreDoc()}>Thêm lore doc</Button>
                </div>
              </>
            )}
          </div>
        )}
      </div>
      <ConfirmModal
        open={confirmState.open}
        title={confirmState.title}
        message={confirmState.message}
        danger={confirmState.danger}
        onConfirm={confirmState.onConfirm}
        onCancel={handleConfirmCancel}
      />
    </Modal>
  );
}
