import { useState, useCallback, useEffect, useMemo, useRef } from "react";
import { ArrowClockwise, ArrowDown, ArrowUp, Plus, Trash, X } from "@phosphor-icons/react";
import { Button, Modal, Spinner, showToast } from "../../components/ui";
import { fetchJson, getBackendUrl } from "../../api/client";
import { tauriApi } from "../../api/tauriClient";
import { withLocalApiToken } from "../../api/localApiAuth";
import type { AIModelRoles, AiProvider, AISettings, ApiResponse, NarrationTierV2, Frame } from "./editorTypes";
import type { EngineMode } from "./useEditorAISettings";
import { RenderPreviewCanvas } from "../../features/render/RenderPreviewCanvas";
import { getRenderProfile, saveRenderProfile, TtsOptions } from "../../features/render/renderProfileApi";
import { RenderProfile, TtsEngineId } from "../../features/render/RenderProfileTypes";
import { useRenderProfileStore } from "../../features/render/useRenderProfileStore";
import { AnimationTab } from "../../features/render/tabs/AnimationTab";
import { AudioTab } from "../../features/render/tabs/AudioTab";
import { IntroOutroTab } from "../../features/render/tabs/IntroOutroTab";
import { LogoTab } from "../../features/render/tabs/LogoTab";
import { AntiCopyrightTab } from "../../features/render/tabs/AntiCopyrightTab";

export type EditorUnifiedSettingsModalProps = {
  open: boolean;
  initialTab?: "ai" | "tts" | "studio";
  onClose: () => void;
  // AI props
  aiSettings: AISettings;
  availableModels: string[];
  aiSettingsLoading: boolean;
  aiSettingsSaving: boolean;
  modelsLoading: boolean;
  engineMode: EngineMode;
  onEngineModeChange: (mode: EngineMode) => void;
  onProviderFieldChange: (field: keyof AISettings, value: string) => void;
  onModelFieldChange: (field: keyof AIModelRoles, value: string) => void;
  onLoadModels: () => Promise<void>;
  onSaveAll: (overrideSettings?: Partial<AISettings>) => Promise<void>;
  onPatchAISettings: (patch: Partial<AISettings>) => void;
  // Studio Render props
  frames: Frame[];
  onRenderStarted: (profile: RenderProfile) => void;
};

type RenderSubTabId =
  | "audio"
  | "animation"
  | "anti_copyright"
  | "logo"
  | "intro_outro";

type RenderTabSpec = {
  id: RenderSubTabId;
  label: string;
  description: string;
};

const RENDER_TABS: RenderTabSpec[] = [
  { id: "audio", label: "Âm thanh & Tốc độ", description: "Giọng đọc TTS, tốc độ đọc, khoảng lặng" },
  { id: "animation", label: "Hiệu ứng Zoom", description: "Ken Burns chuyển động tranh tự động" },
  { id: "anti_copyright", label: "Kháng bản quyền", description: "Hạt phim, lật tranh, vignette, viền neon" },
  { id: "logo", label: "Logo", description: "Overlay logo kênh và vị trí hiển thị" },
  { id: "intro_outro", label: "Intro / Outro", description: "Ghép đoạn mở đầu và kết thúc kênh" },
];

function isTextOnlyModel(modelName: string): boolean {
  const m = modelName.toLowerCase();
  return (
    m.startsWith("deepseek") ||
    m.startsWith("gpt-3.5") ||
    m.startsWith("o1-mini") ||
    m.startsWith("o1-preview") ||
    m.startsWith("text-embedding")
  );
}

export function EditorUnifiedSettingsModal({
  open,
  initialTab = "ai",
  onClose,
  aiSettings,
  availableModels,
  aiSettingsLoading,
  aiSettingsSaving,
  onSaveAll,
  onPatchAISettings,
  frames,
  onRenderStarted,
}: EditorUnifiedSettingsModalProps) {
  const [activeMainTab, setActiveMainTab] = useState<"ai" | "tts" | "studio">(initialTab);

  useEffect(() => {
    if (open) {
      setActiveMainTab(initialTab);
    }
  }, [open, initialTab]);

  // AI
  const formBusy = aiSettingsLoading || aiSettingsSaving;
  // Giữ identity ổn định: mảng mới mỗi render sẽ làm effect tải model chạy lại.
  const providers = useMemo(() => aiSettings.providers || [], [aiSettings.providers]);
  const [showAddForm, setShowAddForm] = useState(false);
  const [newName, setNewName] = useState("");
  const [newUrl, setNewUrl] = useState("");
  const [newKey, setNewKey] = useState("");
  const [addingLoading, setAddingLoading] = useState(false);
  const [providerModelsCache, setProviderModelsCache] = useState<Record<string, string[]>>({});
  const [providerModelsError, setProviderModelsError] = useState<Record<string, string>>({});
  const [providerSubTab, setProviderSubTab] = useState<"ai_provider" | "tts_server">("ai_provider");

  function slugify(name: string, index: number): string {
    const slug = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_");
    return slug || ("provider_" + (index + 1));
  }

  async function handleConfirmAddProvider() {
    const cleanName = newName.trim() || ("Provider " + (providers.length + 1));
    const cleanUrl = newUrl.trim();
    const cleanKey = newKey.trim();

    if (!cleanUrl) {
      showToast.error("Vui lòng nhập Base URL!");
      return;
    }

    setAddingLoading(true);
    let loadedModels: string[] = [];

    try {
      const resp = await fetchJson<ApiResponse<{ models: string[] }>>(
        "/settings/ai/load-models",
        {
          method: "POST",
          body: JSON.stringify({ base_url: cleanUrl, api_key: cleanKey }),
        },
      );
      loadedModels = resp.data?.models ?? [];
    } catch {
      // bỏ qua
    }

    const newId = slugify(cleanName, providers.length) + "_" + Date.now().toString(36);
    const newProvider: AiProvider = {
      id: newId,
      name: cleanName,
      base_url: cleanUrl,
      api_key: cleanKey,
      enabled: true,
    };

    if (loadedModels.length > 0) {
      setProviderModelsCache((prev) => ({ ...prev, [newId]: loadedModels }));
      showToast.success("Đã thêm " + cleanName + " (" + loadedModels.length + " models)");
    } else {
      showToast.success("Đã thêm " + cleanName);
    }

    const nextProviders = [...providers, newProvider];
    onPatchAISettings({ providers: nextProviders });
    void onSaveAll({ providers: nextProviders });
    setNewName("");
    setNewUrl("");
    setNewKey("");
    setAddingLoading(false);
    setShowAddForm(false);
  }

  function handleToggleProvider(index: number) {
    const next = providers.map((p, i) => (i === index ? { ...p, enabled: !p.enabled } : p));
    onPatchAISettings({ providers: next });
    void onSaveAll({ providers: next });
  }

  function handleRemoveProvider(index: number) {
    const target = providers[index];
    if (!target) return;
    const next = providers.filter((_, i) => i !== index);
    onPatchAISettings({ providers: next });
    void onSaveAll({ providers: next });
  }

  const [loadingProviderId, setLoadingProviderId] = useState<string | null>(null);
  // Ref thay cho providerModelsLoading trong deps: tránh effect chạy lại vô hạn.
  const inFlightProviderIdsRef = useRef<Set<string>>(new Set());

  const handleFetchProviderModels = useCallback(async (provider: AiProvider) => {
    if (!provider.base_url || inFlightProviderIdsRef.current.has(provider.id)) return;
    inFlightProviderIdsRef.current.add(provider.id);
    setLoadingProviderId(provider.id);
    setProviderModelsError((prev) => {
      const next = { ...prev };
      delete next[provider.id];
      return next;
    });
    try {
      const resp = await fetchJson<ApiResponse<{ models: string[] }>>(
        "/settings/ai/load-models",
        {
          method: "POST",
          body: JSON.stringify({ base_url: provider.base_url, api_key: provider.api_key }),
        },
      );
      if (resp.data?.models && resp.data.models.length > 0) {
        setProviderModelsCache((prev) => ({
          ...prev,
          [provider.id]: resp.data!.models,
        }));
        setProviderModelsError((prev) => {
          const next = { ...prev };
          delete next[provider.id];
          return next;
        });
      } else {
        throw new Error("Provider không trả về danh sách model.");
      }
    } catch (err) {
      console.error("Failed to load models for provider", provider.id, err);
      setProviderModelsError((prev) => ({
        ...prev,
        [provider.id]: err instanceof Error ? err.message : "Không tải được danh sách model.",
      }));
    } finally {
      inFlightProviderIdsRef.current.delete(provider.id);
      setLoadingProviderId(null);
    }
  }, []);

  useEffect(() => {
    if (!open) return;

    providers.forEach((provider) => {
      // Chỉ tải provider chưa có cache và chưa lỗi; ref chặn gọi trùng khi đang bay.
      if (!provider.base_url || providerModelsCache[provider.id]?.length || providerModelsError[provider.id]) return;
      void handleFetchProviderModels(provider);
    });
  }, [open, providers, providerModelsCache, providerModelsError, handleFetchProviderModels]);

  useEffect(() => {
    if (!open) {
      setProviderModelsCache({});
      setProviderModelsError({});
    }
  }, [open]);



  type ModelOption = { providerId: string; providerName: string; model: string };

  const modelsCatalog = useMemo<ModelOption[]>(() => {
    const list: ModelOption[] = [];
    providers.filter(p => p.enabled).forEach(p => {
      const cached = providerModelsCache[p.id] || [];
      if (cached.length > 0) {
        cached.forEach(m => list.push({ providerId: p.id, providerName: p.name, model: m }));
      } else {
        // Không bịa model cho provider; hiển thị lựa chọn tạm khi chưa tải được.
      }
    });
    return list;
  }, [providers, providerModelsCache]);

  function getModelsForProvider(providerId: string): string[] {
    const list = providerModelsCache[providerId];
    if (list && list.length > 0) return list;
    return allKnownModels;
  }

  const allKnownModels = useMemo(() => {
    const set = new Set<string>();
    availableModels.forEach((m) => m && set.add(m));
    Object.values(providerModelsCache).forEach((list) => {
      list.forEach((m) => m && set.add(m));
    });
    return Array.from(set);
  }, [availableModels, providerModelsCache]);

  const narraTiers = aiSettings.narration_engine_v2?.analyst.tiers ?? [];

  function updateTiers(tiers: NarrationTierV2[]) {
    onPatchAISettings({
      narration_engine_v2: {
        ...aiSettings.narration_engine_v2,
        analyst: { tiers },
      },
    });
  }

  function addTier() {
    updateTiers([...narraTiers, { provider_id: "", model: "" }]);
  }

  function moveTier(index: number, dir: -1 | 1) {
    const tiers = [...narraTiers];
    const target = index + dir;
    if (target < 0 || target >= tiers.length) return;
    [tiers[index], tiers[target]] = [tiers[target], tiers[index]];
    updateTiers(tiers);
  }

  function removeTier(index: number) {
    updateTiers(narraTiers.filter((_, i) => i !== index));
  }

  const [narraRuntime, setNarraRuntime] = useState("");
  const [narraRuntimeError, setNarraRuntimeError] = useState(false);
  const checkNarraRuntime = useCallback(async () => {
    setNarraRuntime("");
    setNarraRuntimeError(false);
    try {
      setNarraRuntime(await tauriApi.getNarraRuntime());
    } catch (error) {
      setNarraRuntimeError(true);
      setNarraRuntime(String(error));
    }
  }, []);
  useEffect(() => {
    if (open && activeMainTab === "ai") void checkNarraRuntime();
  }, [open, activeMainTab, checkNarraRuntime]);

  // Render Studio
  const store = useRenderProfileStore();

  // TTS State
  const { tts } = store.profile;
  const [ttsOptions, setTtsOptions] = useState<TtsOptions | null>(null);
  const voices = ttsOptions?.voices_by_engine[tts.engine] ?? ttsOptions?.voices_by_engine["vbee"] ?? [];
  const [vbeeUrl, setVbeeUrl] = useState("https://hub.maika.sbs/v1");
  const [vbeeApiKey, setVbeeApiKey] = useState("sk-sp-unlimited-master-key");
  const [isApiKeySet, setIsApiKeySet] = useState(false);
  const [isLoadingVbee, setIsLoadingVbee] = useState(false);
  const [isSavingVbee, setIsSavingVbee] = useState(false);

  useEffect(() => {
    if (!open) return;
    setIsLoadingVbee(true);
    fetchJson<{ ok: boolean; data: { url: string; api_key?: string; api_key_set: boolean; voices: any[] } }>("/settings/vbee-tts")
      .then((res) => {
        if (res.ok && res.data) {
          setVbeeUrl(res.data.url || "https://hub.maika.sbs/v1");
          if (res.data.api_key) {
            setVbeeApiKey(res.data.api_key);
          }
          setIsApiKeySet(res.data.api_key_set);
          if (res.data.voices && res.data.voices.length > 0) {
            setTtsOptions((prev) => ({
              engines: prev?.engines || [
                { id: "vbee", name: "Vbee TTS (Cloud)" },
                { id: "edge", name: "Edge TTS (Miễn phí)" },
                { id: "mock", name: "Mock Test" },
              ],
              voices_by_engine: {
                ...(prev?.voices_by_engine || {}),
                vbee: res.data.voices,
              },
            }));
          }
        }
      })
      .catch(() => {})
      .finally(() => setIsLoadingVbee(false));
  }, [open]);

  const handleSaveVbee = useCallback(async () => {
    setIsSavingVbee(true);
    try {
      const res = await fetchJson<{ ok: boolean; data: { url: string; api_key?: string; api_key_set: boolean; voices: any[] } }>("/settings/vbee-tts", {
        method: "POST",
        body: JSON.stringify({ url: vbeeUrl, api_key: vbeeApiKey, voices: [] }),
      });
      if (res.ok && res.data) {
        setIsApiKeySet(res.data.api_key_set);
        if (res.data.api_key) {
          setVbeeApiKey(res.data.api_key);
        }
        showToast.success("Đã lưu cấu hình Server TTS & tải giọng!");
        const updatedVoices = res.data.voices || [];
        setTtsOptions((prev) => ({
          engines: prev?.engines || [
            { id: "vbee", name: "Vbee TTS (Cloud)" },
            { id: "edge", name: "Edge TTS (Miễn phí)" },
            { id: "mock", name: "Mock Test" },
          ],
          voices_by_engine: {
            ...(prev?.voices_by_engine || {}),
            vbee: updatedVoices,
          },
        }));
        showToast.success("Đã kết nối Server TTS & tải " + updatedVoices.length + " giọng đọc!");
      }
    } catch (err: any) {
      showToast.error(err.message || "Không lưu được Server TTS.");
    } finally {
      setIsSavingVbee(false);
    }
  }, [vbeeUrl, vbeeApiKey, ttsOptions]);

  const [activeRenderSubTab, setActiveRenderSubTab] = useState<RenderSubTabId>("audio");
  const [renderLoading, setRenderLoading] = useState(false);
  const [renderSaving, setRenderSaving] = useState(false);

  useEffect(() => {
    if (!open || activeMainTab !== "studio") return;
    let cancelled = false;
    setRenderLoading(true);
    void getRenderProfile()
      .then((payload) => {
        if (cancelled) return;
        store.hydrate(payload.profile);
        setTtsOptions((prev) => {
          const vbeeVoices = (prev?.voices_by_engine?.vbee && prev.voices_by_engine.vbee.length > 0)
            ? prev.voices_by_engine.vbee
            : payload.options.voices_by_engine.vbee;
          return {
            engines: payload.options.engines,
            voices_by_engine: {
              ...payload.options.voices_by_engine,
              vbee: vbeeVoices,
            }
          };
        });
      })
      .catch((reason) => {
        if (cancelled) return;
        showToast.error(
          reason instanceof Error
            ? ("Không tải được profile render: " + reason.message)
            : "Không tải được profile render.",
        );
      })
      .finally(() => {
        if (!cancelled) setRenderLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, activeMainTab]);

  const previewFrame = useMemo(() => frames[0] ?? null, [frames]);
  const previewFrameImageUrl = useMemo(() => {
    if (!previewFrame) return null;
    const asset = previewFrame.image ?? previewFrame.video_reup ?? null;
    return asset ? withLocalApiToken(getBackendUrl() + "/assets/" + encodeURIComponent(asset)) : null;
  }, [previewFrame]);

  const handleSaveRenderDefault = useCallback(async () => {
    setRenderSaving(true);
    try {
      const saved = await saveRenderProfile(store.profile);
      store.hydrate(saved);
      showToast.success("Đã lưu mặc định render.");
    } catch (reason) {
      showToast.error(
        reason instanceof Error ? reason.message : "Không lưu được mặc định render.",
      );
    } finally {
      setRenderSaving(false);
    }
  }, [store]);

  const handleRenderNow = useCallback(async () => {
    if (frames.length === 0) {
      showToast.error("Chưa có frame để render.");
      return;
    }
    if (renderSaving) return;
    setRenderSaving(true);
    try {
      const saved = await saveRenderProfile(store.profile);
      store.hydrate(saved);
      onRenderStarted(saved);
      onClose();
    } catch (reason) {
      showToast.error(
        reason instanceof Error ? reason.message : "Không lưu được cấu hình render.",
      );
    } finally {
      setRenderSaving(false);
    }
  }, [frames.length, onClose, onRenderStarted, renderSaving, store]);
  const modalTitle = activeMainTab === "ai" ? "Cài đặt AI" : "Studio dựng video";

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="render-settings-modal modern-popup"
      ariaLabelledBy="unified-settings-title"
    >
      <div className="modal-header unified-settings-header">
        <h2 id="unified-settings-title">{modalTitle}</h2>
        <div className="unified-settings-switcher" role="tablist" aria-label="Chọn nhóm cài đặt">
          <button
            type="button"
            role="tab"
            aria-selected={activeMainTab === "ai"}
            className={activeMainTab === "ai" ? "is-active" : ""}
            onClick={() => setActiveMainTab("ai")}
          >
            AI
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeMainTab === "studio"}
            className={activeMainTab === "studio" ? "is-active" : ""}
            onClick={() => setActiveMainTab("studio")}
          >
            Studio
          </button>
        </div>
        <button
          type="button"
          className="close-btn modal-close render-modal__close"
          onClick={onClose}
          aria-label="Đóng"
        >
          <X size={16} weight="regular" />
        </button>
      </div>

      {activeMainTab === "ai" ? (
        <div className="modal-body unified-ai-body">
          <section className="settings-section">
            <div className="unified-ai-card-head">
              <div className="unified-subtabs" role="tablist" aria-label="AI Providers / Server TTS">
                <button
                  type="button"
                  role="tab"
                  aria-selected={providerSubTab === "ai_provider"}
                  className={providerSubTab === "ai_provider" ? "is-active" : ""}
                  onClick={() => setProviderSubTab("ai_provider")}
                >
                  AI Providers
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={providerSubTab === "tts_server"}
                  className={providerSubTab === "tts_server" ? "is-active" : ""}
                  onClick={() => setProviderSubTab("tts_server")}
                >
                  Server TTS
                </button>
              </div>
              {providerSubTab === "ai_provider" && !showAddForm && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  className="unified-add-provider"
                  onClick={() => setShowAddForm(true)}
                  disabled={formBusy}
                >
                  <Plus size={16} weight="regular" /> Thêm provider
                </Button>
              )}
            </div>

            {providerSubTab === "ai_provider" && (
              <>
                {showAddForm && (
                  <div className="settings-add-form">
                    <div className="settings-form-grid">
                      <div className="settings-field">
                        <label className="settings-label" htmlFor="provider-name">Tên provider</label>
                        <input
                          id="provider-name"
                          type="text"
                          placeholder="VD: OpenRouter"
                          value={newName}
                          onChange={(e) => setNewName(e.target.value)}
                          disabled={addingLoading}
                          autoFocus
                        />
                      </div>
                      <div className="settings-field">
                        <label className="settings-label" htmlFor="provider-url">Base URL</label>
                        <input
                          id="provider-url"
                          type="url"
                          placeholder="https://openrouter.ai/api/v1"
                          value={newUrl}
                          onChange={(e) => setNewUrl(e.target.value)}
                          disabled={addingLoading}
                        />
                      </div>
                      <div className="settings-field">
                        <label className="settings-label" htmlFor="provider-key">API Key</label>
                        <input
                          id="provider-key"
                          type="password"
                          placeholder="sk-..."
                          value={newKey}
                          onChange={(e) => setNewKey(e.target.value)}
                          disabled={addingLoading}
                        />
                      </div>
                    </div>
                    <div className="settings-form-actions">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setShowAddForm(false);
                          setNewName("");
                          setNewUrl("");
                          setNewKey("");
                        }}
                        disabled={addingLoading}
                      >
                        Hủy
                      </Button>
                      <Button
                        type="button"
                        variant="primary"
                        size="sm"
                        onClick={() => void handleConfirmAddProvider()}
                        disabled={addingLoading || !newUrl.trim()}
                        loading={addingLoading}
                      >
                        Lưu provider
                      </Button>
                    </div>
                  </div>
                )}

                {providers.length === 0 ? (
                  <p className="settings-empty">
                    Chưa có AI provider nào. Bấm "Thêm provider" để cấu hình endpoint.
                  </p>
                ) : (
                  <div className="settings-provider-list">
                    {providers.map((p, i) => (
                      <div
                        key={p.id}
                        className={`settings-provider-row${p.enabled ? "" : " is-disabled"}`}
                      >
                        <div className="settings-provider-main">
                          <div className="settings-provider-title">
                            <span className="settings-provider-name">{p.name}</span>
                            <span className={`settings-status-dot${p.enabled ? " is-on" : ""}`} aria-hidden />
                            {providerModelsCache[p.id] && providerModelsCache[p.id].length > 0 && (
                              <span className="settings-count">{providerModelsCache[p.id].length} model</span>
                            )}
                          </div>
                          <span className="settings-provider-url" title={p.base_url}>{p.base_url}</span>
                          {providerModelsError[p.id] && (
                            <span className="settings-provider-error" role="status">{providerModelsError[p.id]}</span>
                          )}
                        </div>
                        <div className="settings-provider-actions">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="settings-icon-btn"
                            title="Tải danh sách model"
                            aria-label={`Tải danh sách model của ${p.name}`}
                            disabled={loadingProviderId === p.id}
                            onClick={() => handleFetchProviderModels(p)}
                          >
                            {loadingProviderId === p.id
                              ? <Spinner size={14} />
                              : <ArrowClockwise size={16} weight="regular" aria-hidden />}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => handleToggleProvider(i)}
                            aria-pressed={p.enabled}
                          >
                            {p.enabled ? "Đang bật" : "Đang tắt"}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="settings-icon-btn is-danger"
                            title="Xóa provider"
                            aria-label={`Xóa ${p.name}`}
                            onClick={() => handleRemoveProvider(i)}
                          >
                            <Trash size={16} weight="regular" aria-hidden />
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}

            {providerSubTab === "tts_server" && (
              <div className="settings-tts-form">
                <div className="settings-form-grid settings-form-grid--tts">
                  <div className="settings-field">
                    <label className="settings-label" htmlFor="tts-url">URL Server TTS (bắt buộc)</label>
                    <input
                      id="tts-url"
                      type="text"
                      placeholder="https://api.your-tts.com/v1/tts/synthesize"
                      value={vbeeUrl}
                      onChange={(e) => setVbeeUrl(e.target.value)}
                      disabled={isLoadingVbee || isSavingVbee}
                    />
                  </div>
                  <div className="settings-field">
                    <label className="settings-label" htmlFor="tts-key">API Key / Token</label>
                    <input
                      id="tts-key"
                      type="password"
                      placeholder={isApiKeySet ? "••••••••••••••••" : "Nhập API Key nếu có"}
                      value={vbeeApiKey}
                      onChange={(e) => setVbeeApiKey(e.target.value)}
                      disabled={isLoadingVbee || isSavingVbee}
                    />
                  </div>
                  <Button
                    variant="primary"
                    size="md"
                    type="button"
                    disabled={isLoadingVbee || isSavingVbee}
                    onClick={handleSaveVbee}
                  >
                    {isSavingVbee ? "Đang kết nối…" : "Lưu & tải giọng"}
                  </Button>
                </div>

                {voices.length > 0 && (
                  <div className="settings-voices">
                    <span className="settings-status success">Đã kết nối · {voices.length} giọng đọc</span>
                    <div className="settings-voice-list">
                      {voices.map(v => (
                        <span key={v.id} className="settings-voice-chip">{v.name}</span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>

          <section className="settings-section">
            <div className="settings-section-head">
              <h3 className="settings-section-title">Model fallback mặc định</h3>
              <span className="settings-section-desc">Dự phòng nếu tính năng chưa chọn model riêng</span>
            </div>
            <select
              className="modern-select settings-select"
              aria-label="Model fallback mặc định"
              value={(() => {
                const fm = aiSettings.models?.fallback_model || aiSettings.models?.main_model || "";
                const match = modelsCatalog.find(opt => opt.model === fm);
                return match ? match.providerId + ":::" + match.model : "custom:::" + fm;
              })()}
              onChange={(e) => {
                const val = e.target.value;
                if (!val) return;
                const [, mName] = val.split(":::");
                onPatchAISettings({
                  models: {
                    ...aiSettings.models,
                    fallback_model: mName || "",
                  },
                });
              }}
              disabled={formBusy}
            >
              <option value="">— Chọn model fallback mặc định —</option>
              {modelsCatalog.map((opt, oi) => (
                <option key={"fallback-opt-" + oi} value={opt.providerId + ":::" + opt.model}>
                  [{opt.providerName}] {opt.model}
                </option>
              ))}
              {aiSettings.models?.fallback_model && !modelsCatalog.some(opt => opt.model === aiSettings.models.fallback_model) && (
                <option value={"custom:::" + aiSettings.models.fallback_model}>
                  [Custom] {aiSettings.models.fallback_model}
                </option>
              )}
            </select>
          </section>

          <section className="settings-section">
            <div className="settings-section-head">
              <h3 className="settings-section-title">Narra · OpenCode</h3>
              <div className="settings-runtime">
                <span role="status" className={`settings-status${narraRuntimeError ? " error" : ""}`}>
                  {narraRuntime || "Đang kiểm tra OpenCode…"}
                </span>
                <Button type="button" variant="ghost" size="sm" disabled={!narraRuntime} onClick={() => void checkNarraRuntime()}>
                  Kiểm tra lại
                </Button>
              </div>
            </div>
            <p className="settings-section-desc">
              6 ảnh mỗi sheet, tối đa 2 sheet mỗi lượt. TTS và dựng video theo từng sheet.
            </p>

            <div className="settings-tier-box">
              <div className="settings-tier-head">
                <div>
                  <span className="settings-tier-title">Thiết lập model cho OpenCode</span>
                  <span className="settings-section-desc"> Chọn provider và model hỗ trợ ảnh; app ưu tiên model ở đầu danh sách.</span>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={addTier}
                  disabled={formBusy || aiSettings.narration_engine_v2.opencode_model_source !== "app"}
                >
                  <Plus size={16} weight="regular" /> Thêm tầng
                </Button>
              </div>

              <label>
                Nguồn model lời kể
                <select
                  value={aiSettings.narration_engine_v2.opencode_model_source}
                  disabled={formBusy}
                  onChange={(event) => onPatchAISettings({
                    narration_engine_v2: {
                      ...aiSettings.narration_engine_v2,
                      opencode_model_source: event.target.value === "app" || event.target.value === "codex"
                        ? event.target.value : "external",
                    },
                  })}
                >
                  <option value="external">Model mặc định của OpenCode</option>
                  <option value="app">Model trong cài đặt MK Studio</option>
                  <option value="codex">Model mặc định của Codex CLI</option>
                </select>
              </label>
              {aiSettings.narration_engine_v2.opencode_model_source !== "app" ? null : narraTiers.length === 0 ? (
                <p className="settings-empty">Chưa cấu hình. Bấm "Thêm tầng" để chỉ định provider và model.</p>
              ) : (
                <div className="settings-tier-rows">
                  {narraTiers.map((tier, ti) => (
                    <div className="settings-tier-row" key={ti}>
                      <span className="settings-tier-index">{ti + 1}</span>
                      <div className="settings-tier-select">
                        <select
                          className="modern-select settings-select"
                          aria-label={`Tầng ${ti + 1}`}
                          value={tier.provider_id + ":::" + tier.model}
                          onChange={(e) => {
                            const val = e.target.value;
                            if (!val) return;
                            const [pId, mName] = val.split(":::");
                            const next = narraTiers.map((t, i) => (i === ti ? { ...t, provider_id: pId || "", model: mName || "" } : t));
                            updateTiers(next);
                          }}
                          disabled={formBusy}
                        >
                          <option value="">— Chọn model từ tất cả provider —</option>
                          {tier.model && !modelsCatalog.some(opt => opt.providerId === tier.provider_id && opt.model === tier.model) && (
                            <option value={tier.provider_id + ":::" + tier.model}>
                              [{providers.find(p => p.id === tier.provider_id)?.name || tier.provider_id || "Provider chính"}] {tier.model} (đã lưu)
                            </option>
                          )}
                          {modelsCatalog.map((opt, oi) => (
                            <option key={ti + "-" + oi} value={opt.providerId + ":::" + opt.model}>
                              [{opt.providerName}] {opt.model}
                            </option>
                          ))}
                        </select>
                        {isTextOnlyModel(tier.model) && (
                          <span className="settings-provider-error">Model này chỉ nhận văn bản. Chọn model hỗ trợ ảnh.</span>
                        )}
                      </div>
                      <div className="settings-tier-actions">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="settings-icon-btn"
                          title="Đưa lên"
                          aria-label="Đưa tầng lên"
                          onClick={() => moveTier(ti, -1)}
                          disabled={formBusy || ti === 0}
                        >
                          <ArrowUp size={16} weight="regular" aria-hidden />
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="settings-icon-btn"
                          title="Đưa xuống"
                          aria-label="Đưa tầng xuống"
                          onClick={() => moveTier(ti, 1)}
                          disabled={formBusy || ti === narraTiers.length - 1}
                        >
                          <ArrowDown size={16} weight="regular" aria-hidden />
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="settings-icon-btn is-danger"
                          title="Xóa tầng"
                          aria-label="Xóa tầng"
                          onClick={() => removeTier(ti)}
                          disabled={formBusy}
                        >
                          <Trash size={16} weight="regular" aria-hidden />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        </div>
      ) : (
        <div className="modal-body render-modal">
          <div className="render-modal__preview">
            <RenderPreviewCanvas
              profile={store.profile}
              frameImageUrl={previewFrameImageUrl}
            />
          </div>
          <div className="render-modal__tabstrip" role="tablist">
            {RENDER_TABS.map((tab) => (
              <button
                type="button"
                key={tab.id}
                role="tab"
                aria-selected={activeRenderSubTab === tab.id}
                title={tab.description}
                className={"render-modal__tab" + (activeRenderSubTab === tab.id ? " is-active" : "")}
                onClick={() => setActiveRenderSubTab(tab.id)}
              >
                <span className="render-modal__tab-label">{tab.label}</span>
              </button>
            ))}
          </div>

          <div className="render-modal__panel">
            {renderLoading ? (
              <div className="render-modal__loading"><Spinner size={18} /><span>Đang tải cấu hình…</span></div>
            ) : (
              <>
                {activeRenderSubTab === "audio" && <AudioTab store={store} ttsOptions={ttsOptions} />}
                {activeRenderSubTab === "animation" && <AnimationTab store={store} />}
                {activeRenderSubTab === "anti_copyright" && <AntiCopyrightTab store={store} />}
                {activeRenderSubTab === "logo" && <LogoTab store={store} />}
                {activeRenderSubTab === "intro_outro" && <IntroOutroTab store={store} />}
              </>
            )}
          </div>
        </div>
      )}

      <div className="modal-footer unified-settings-footer">
        <Button variant="ghost" onClick={onClose}>
          Đóng
        </Button>
        <Button
          variant={activeMainTab === "studio" ? "secondary" : "primary"}
          onClick={async () => {
            try {
              await handleSaveVbee();
            } catch {}
            await onSaveAll();
            if (activeMainTab === "studio") {
              await handleSaveRenderDefault();
            }
          }}
          disabled={aiSettingsLoading || aiSettingsSaving || isSavingVbee || renderSaving}
          loading={aiSettingsSaving || isSavingVbee || renderSaving}
        >
          Lưu tất cả cài đặt
        </Button>
        {activeMainTab === "studio" && (
          <Button
            variant="primary"
            onClick={handleRenderNow}
            disabled={renderSaving || renderLoading || frames.length === 0}
            title={
              frames.length === 0
                ? "Chưa có frame nào để dựng"
                : "Dựng video ngay với cấu hình này"
            }
          >
            Dựng video ngay
          </Button>
        )}
      </div>
    </Modal>
  );
}
