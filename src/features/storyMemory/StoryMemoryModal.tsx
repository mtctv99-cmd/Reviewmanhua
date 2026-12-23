import { useEffect, useRef, useState } from "react";
import { PencilSimple, Trash, X } from "@phosphor-icons/react";

import { fetchJson, getBackendUrl } from "../../api/client";
import "./StoryMemoryModal.css";
import { localApiTokenQuery } from "../../api/localApiAuth";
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
  category: string;
  tags: string[];
  created_at?: string;
  metadata?: Record<string, unknown>;
};

type LiveMemorySnapshot = {
  story_id: string;
  revision: number;
  last_project: string;
  last_frame: number | null;
  entities: Array<{ id: string; name: string; appearance: string; status: string; source_project: string; source_frame: number; user_locked: boolean }>;
  facts: Array<{ kind: string; key: string; value: string; status: string; source_project: string; source_frame: number; source_quote: string }>;
  conflicts: string[];
  session_revisions?: Record<string, number>;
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
  const [liveMemory, setLiveMemory] = useState<LiveMemorySnapshot | null>(null);
  const [entityNames, setEntityNames] = useState<Record<string, string>>({});
  const [factValues, setFactValues] = useState<Record<string, string>>({});
  const [mergeTargets, setMergeTargets] = useState<Record<string, string>>({});
  const [entitySaving, setEntitySaving] = useState<string | null>(null);
  const [storyActionId, setStoryActionId] = useState<string | null>(null);

  // Tab state
  const [activeTab, setActiveTab] = useState<"memory" | "profile" | "characters" | "lore">("memory");

  // Story profile tab state
  const [storyProfile, setStoryProfile] = useState<{
    summary: string;
    tone: string;
    style_guide: string;
    narration_notes: string;
    tts_notes: string;
    world_notes: string;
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
    appearance?: string;
    speech_style?: string;
    description?: string;
  }>>([]);
  const [editingCharacter, setEditingCharacter] = useState<{ id: string; canonical_name: string; gender: string; role: string; appearance: string; speech_style: string; description: string } | null>(null);
  const [charactersLoaded, setCharactersLoaded] = useState(false);
  const [charactersLoadedStoryId, setCharactersLoadedStoryId] = useState("");
  const [newCharName, setNewCharName] = useState("");
  const [newCharRole, setNewCharRole] = useState("");
  const [newCharGender, setNewCharGender] = useState("Nam");
  const [charSaving, setCharSaving] = useState(false);

  // Lore docs tab state
  const [loreDocs, setLoreDocs] = useState<Array<{
    doc_id: string;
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
  const scopeKey = `${open}:${shouldUseCurrentProject}:${activeStoryId}:${selectedProjectId}`;
  const latestScope = useRef(scopeKey);
  latestScope.current = scopeKey;

  function normalizeMemoryItem(item: any): StoryMemoryItem {
    const metadata =
      item?.metadata && typeof item.metadata === "object" ? item.metadata : {};
    const fallbackTimestamp =
      typeof metadata.timestamp === "string" ? metadata.timestamp : undefined;
    return {
      id: String(item?.id ?? item?.memory_id ?? ""),
      memory: String(item?.memory ?? item?.text ?? item?.content ?? ""),
      category: item?.category ?? "general",
      tags: Array.isArray(item?.tags) ? item.tags : [],
      created_at:
        typeof item?.created_at === "string"
          ? item.created_at
          : typeof item?.created_at === "number"
            ? new Date(item.created_at * 1000).toISOString()
          : typeof item?.updated_at === "string"
            ? item.updated_at
            : fallbackTimestamp,
      metadata,
    };
  }

  function memoryScope(): Record<string, string> {
    return shouldUseCurrentProject
      ? (activeStoryId ? { story_id: activeStoryId } : {})
      : { project_id: selectedProjectId };
  }

  async function loadLiveMemory() {
    if (!activeStoryId) { setLiveMemory(null); return; }
    const requestedScope = scopeKey;
    try {
      const res = await fetchJson<ApiResponse<LiveMemorySnapshot>>(`/story/stories/${encodeURIComponent(activeStoryId)}/memory-state`);
      if (res.ok && latestScope.current === requestedScope) setLiveMemory(res.data ?? null);
    } catch { /* Snapshot is optional while the engine module is being integrated. */ }
  }

  async function loadMemories() {
    if (!hasTargetProject || (shouldUseCurrentProject && !activeStoryId)) {
      setMemories([]);
      setIsLoading(false);
      return;
    }

    const requestedScope = scopeKey;
    setIsLoading(true);
    try {
      const query = new URLSearchParams(memoryScope()).toString();
      const res = await fetchJson<ApiResponse<any[]>>(`/memory/list?${query}`);
      if (latestScope.current !== requestedScope) return;
      if (!res.ok) {
        throw new Error(res.error || "Không tải được context");
      }
      setMemories(
        Array.isArray(res.data)
          ? res.data.map(normalizeMemoryItem).filter((item) => item.id)
          : [],
      );
    } catch (_err) {
      if (latestScope.current !== requestedScope) return;
      setMemories([]);
      showToast.error(_err instanceof Error ? _err.message : "Không tải được dữ liệu context.");
    } finally {
      if (latestScope.current === requestedScope) setIsLoading(false);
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
          summary: res.data.summary ?? "",
          tone: res.data.tone ?? "neutral",
          style_guide: res.data.style_guide ?? "",
          narration_notes: res.data.narration_notes ?? "",
          tts_notes: res.data.tts_notes ?? "",
          world_notes: res.data.world_notes ?? "",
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
      showToast.success("Đã lưu chương tiền nhiệm. Chọn Chạy mới từ lời kể để áp dụng ngữ cảnh mới cho chương đã có lời kể.");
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
        setLoreDocs(res.data.map((doc) => ({ ...doc, doc_id: String(doc.id ?? doc.doc_id) })));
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

  async function handleSaveCharacter() {
    if (!activeStoryId || !editingCharacter || !editingCharacter.canonical_name.trim()) return;
    setCharSaving(true);
    try {
      const { id, ...body } = editingCharacter;
      const res = await fetchJson<ApiResponse<boolean>>(`/story/stories/${activeStoryId}/characters/${id}`, { method: "PATCH", body: JSON.stringify(body) });
      if (!res.ok) throw new Error(res.error || "Không lưu được nhân vật");
      setEditingCharacter(null);
      await loadCharacters(true);
      showToast.success("Đã lưu nhân vật.");
    } catch (error) {
      showToast.error(error instanceof Error ? error.message : "Không lưu được nhân vật.");
    } finally { setCharSaving(false); }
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

  async function handleDeleteLoreDoc(docId: string) {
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
    void loadContextSettings();
    void loadStoryContexts();
  }, [open, selectedProjectId, shouldUseCurrentProject]);

  useEffect(() => {
    setStoryProfile(null);
    setProfileLoaded(false);
    setProfileLoadedStoryId("");
    setCharacters([]);
    setEditingCharacter(null);
    setCharactersLoaded(false);
    setCharactersLoadedStoryId("");
    setLoreDocs([]);
    setLoreLoaded(false);
    setLoreLoadedStoryId("");
    setNewCharName("");
    setNewCharRole("");
    setNewLoreContent("");
    setEditingId(null);
    setEditValue("");
    setMemories([]);
    setLiveMemory(null);
    setEntityNames({});
    setFactValues({});
    setMergeTargets({});
  }, [activeStoryId, selectedProjectId]);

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

  useEffect(() => {
    if (!open) return;
    void loadMemories();
    void loadLiveMemory();
  }, [open, activeStoryId, selectedProjectId, shouldUseCurrentProject]);

  useEffect(() => {
    if (!open || !activeStoryId) return;
    const reload = (payload: { story_id?: string }) => {
      if (payload.story_id !== activeStoryId) return;
      void loadMemories();
      void loadLiveMemory();
      void loadStoryProfile(true);
      void loadCharacters(true);
      void loadLoreDocs(true);
    };
    const onUpdated = (event: Event) => reload((event as CustomEvent).detail ?? {});
    window.addEventListener("mkstudio.story-memory.updated", onUpdated);
    window.addEventListener("story-memory.updated", onUpdated);
    // Subscribe here so the modal also works outside the editor's event stream.
    const source = typeof EventSource !== "undefined" ? new EventSource(`${getBackendUrl()}/events/stream${localApiTokenQuery()}`) : null;
    source?.addEventListener("story-memory.updated", (event) => {
      try { window.dispatchEvent(new CustomEvent("story-memory.updated", { detail: JSON.parse((event as MessageEvent).data) })); } catch { /* Ignore malformed events. */ }
    });
    return () => { window.removeEventListener("mkstudio.story-memory.updated", onUpdated); window.removeEventListener("story-memory.updated", onUpdated); source?.close(); };
  }, [open, activeStoryId, selectedProjectId]);

  async function reviewMemory(kind: "entity" | "fact" | "merge", key: string, value: string, appearance?: string) {
    if (!value.trim() || !activeStoryId) { showToast.error("Nhập nội dung đã kiểm chứng trước khi lưu."); return; }
    setEntitySaving(key);
    try {
      const body = { kind, key, value: value.trim(), ...(appearance !== undefined ? { appearance } : {}) };
      const res = await fetchJson<ApiResponse<boolean>>(`/story/stories/${encodeURIComponent(activeStoryId)}/memory-state`, {
        method: "PATCH", body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(res.error || "Không lưu được xác nhận");
      await loadLiveMemory();
      showToast.success("Đã lưu và khóa xác nhận của người dùng.");
    } catch (error) { showToast.error(error instanceof Error ? error.message : "Không lưu được xác nhận"); }
    finally { setEntitySaving(null); }
  }

  async function handleAddMemory() {
    const trimmed = newMemoryValue.trim();
    if (shouldUseCurrentProject && !activeStoryId) { showToast.error("Dự án chưa gắn truyện."); return; }
    if (!trimmed) {
      showToast.error("Nhập context trước khi thêm.");
      return;
    }
    setIsSubmitting(true);
    try {
      const body = { ...memoryScope(), content: trimmed, category: "general", tags: [] };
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
      const body = { ...memoryScope(), id };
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
      const existing = memories.find((m) => m.id === editingId);
      const body = { ...memoryScope(), id: editingId, content: editValue.trim(), category: existing?.category ?? "general", tags: existing?.tags ?? [] };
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
    if (!await askConfirm("Xóa toàn bộ context", "Xóa toàn bộ bộ nhớ thủ công của truyện này? AI sẽ quên các fact đã lưu.")) {
      return;
    }
    setIsClearing(true);
    try {
      const res = await fetchJson<ApiResponse<any>>("/memory/clear", {
        method: "POST",
        body: JSON.stringify(
          memoryScope(),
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

        {liveMemory && (
          <section className="memory-overview-card" aria-label="Bộ nhớ truyện đang dùng">
            <p className="memory-overview-title">Bộ nhớ truyện đang dùng · Phiên bản {liveMemory.revision}</p>
            <p>Cập nhật cuối: {liveMemory.last_frame === null ? "Chưa có frame" : `Frame ${liveMemory.last_frame + 1}`} {liveMemory.last_project && `· ${liveMemory.last_project}`}</p>
            {(liveMemory.entities ?? []).map((entity) => (
              <div key={entity.id} className="ui-surface-row">
                <small>ID: {entity.id}</small>
                <p>{entity.name || "Nhân vật chưa rõ tên"} · {entity.status === "confirmed" ? "Đã xác nhận" : "Chờ xác nhận"}{entity.user_locked ? " · Người dùng khóa" : ""}</p>
                <p>{entity.appearance}</p>
                <small>Nguồn: {entity.source_project} · Frame {entity.source_frame + 1}</small>
                {(
                  <div>
                    <input aria-label={`Tên xác nhận ${entity.id}`} placeholder="Tên đã kiểm chứng" value={entityNames[entity.id] ?? entity.name} onChange={(event) => setEntityNames((names) => ({ ...names, [entity.id]: event.target.value }))} />
                    <Button size="sm" disabled={entitySaving !== null || !(entityNames[entity.id] ?? entity.name).trim()} onClick={() => void reviewMemory("entity", entity.id, entityNames[entity.id] ?? entity.name, entity.appearance)}>{entity.user_locked ? "Lưu chỉnh sửa" : "Xác nhận"}</Button>
                    <input aria-label={`ID gộp ${entity.id}`} placeholder="ID nhân vật đích (nếu gộp)" value={mergeTargets[entity.id] ?? ""} onChange={(event) => setMergeTargets((targets) => ({ ...targets, [entity.id]: event.target.value }))} />
                    <Button size="sm" disabled={entitySaving !== null || !mergeTargets[entity.id]?.trim() || mergeTargets[entity.id]?.trim() === entity.id} onClick={() => void reviewMemory("merge", entity.id, mergeTargets[entity.id])}>Gộp nhân vật</Button>
                  </div>
                )}
              </div>
            ))}
            {(liveMemory.facts ?? []).map((fact, index) => (
              <div key={`${fact.kind}:${fact.key}:${index}`} className="ui-surface-row">
                <p>{fact.key}: {fact.value} · {fact.status === "confirmed" ? "Đã xác nhận" : fact.status === "observed" ? "Đã quan sát" : "Chờ xác nhận"}</p>
                <small>Nguồn: {fact.source_project} · Frame {fact.source_frame + 1}{fact.source_quote && ` · ${fact.source_quote}`}</small>
                <div>
                  <input aria-label={`Xác nhận dữ kiện ${fact.kind}:${fact.key}`} value={factValues[`${fact.kind}:${fact.key}`] ?? fact.value} onChange={(event) => setFactValues((values) => ({ ...values, [`${fact.kind}:${fact.key}`]: event.target.value }))} />
                  <Button size="sm" disabled={entitySaving !== null || !(factValues[`${fact.kind}:${fact.key}`] ?? fact.value).trim()} onClick={() => void reviewMemory("fact", `${fact.kind}:${fact.key}`, factValues[`${fact.kind}:${fact.key}`] ?? fact.value)}>Xác nhận dữ kiện</Button>
                </div>
              </div>
            ))}
            {(liveMemory.conflicts ?? []).length > 0 && <div role="status"><p>Mâu thuẫn cần xem lại</p>{liveMemory.conflicts.map((conflict, index) => <p key={index}>{conflict}</p>)}</div>}
          </section>
        )}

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
              <p className="memory-overview-title">Bộ nhớ thủ công của truyện</p>
              {liveMemory?.revision !== undefined && <p>Phiên bản bộ nhớ: {liveMemory.revision}</p>}
              {shouldUseCurrentProject && !activeStoryId && <p>Dự án chưa gắn truyện. Chọn truyện trước khi thêm bộ nhớ.</p>}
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
                disabled={shouldUseCurrentProject && !activeStoryId}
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
                  <div key={`${session.role}:${session.provider_id}:${session.model}`}>
                    <label className="input-label">{session.role === "writer" ? "Sửa lời kể" : "Đọc ảnh & OCR"} · {session.provider_name} · {session.model} · {session.status === "ok" ? "Thành công" : session.status === "failed" ? "Lần gọi cuối lỗi" : "Đã tạo"}</label>
                    <input className="modern-input" readOnly value={session.session_id} />
                    <small>Bộ nhớ đã nạp: {liveMemory?.session_revisions?.[session.session_id] === undefined ? "Chưa có lần nạp thành công" : `Phiên bản ${liveMemory.session_revisions[session.session_id]}`}</small>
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
                <label className="input-label">Tóm tắt truyện (dùng cho mọi lần chạy Narra)</label>
                <TextArea rows={4} value={storyProfile.summary} onChange={(e) => setStoryProfile((p) => p ? { ...p, summary: e.target.value } : p)} />
                <label className="input-label">Thế giới quan</label>
                <TextArea rows={3} value={storyProfile.world_notes} onChange={(e) => setStoryProfile((p) => p ? { ...p, world_notes: e.target.value } : p)} />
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
                          <Button variant="ghost" size="sm" aria-label={`Sửa nhân vật ${c.canonical_name}`} onClick={() => setEditingCharacter({ id: cid, canonical_name: c.canonical_name, gender: g, role: c.role || "", appearance: c.appearance || "", speech_style: c.speech_style || "", description: c.description || "" })}>Sửa</Button>
                          <Button variant="ghost" size="sm" onClick={() => void handleDeleteCharacter(cid)}>Xóa</Button>
                        </div>
                      );
                    })
                  )}
                </div>
                {editingCharacter && <div className="memory-char-edit">
                  <label>Tên chuẩn<input className="modern-input" value={editingCharacter.canonical_name} onChange={e => setEditingCharacter({ ...editingCharacter, canonical_name: e.target.value })} /></label>
                  <label>Giới tính<input className="modern-input" value={editingCharacter.gender} onChange={e => setEditingCharacter({ ...editingCharacter, gender: e.target.value })} /></label>
                  <label>Vai trò<input className="modern-input" value={editingCharacter.role} onChange={e => setEditingCharacter({ ...editingCharacter, role: e.target.value })} /></label>
                  <label>Đặc điểm nhận dạng<TextArea value={editingCharacter.appearance} onChange={e => setEditingCharacter({ ...editingCharacter, appearance: e.target.value })} /></label>
                  <label>Cách xưng hô và nói năng<TextArea value={editingCharacter.speech_style} onChange={e => setEditingCharacter({ ...editingCharacter, speech_style: e.target.value })} /></label>
                  <label>Mô tả<TextArea value={editingCharacter.description} onChange={e => setEditingCharacter({ ...editingCharacter, description: e.target.value })} /></label>
                  <Button variant="primary" size="sm" loading={charSaving} onClick={() => void handleSaveCharacter()}>Lưu nhân vật</Button>
                  <Button size="sm" onClick={() => setEditingCharacter(null)}>Hủy</Button>
                </div>}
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
