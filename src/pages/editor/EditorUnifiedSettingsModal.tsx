import { useState, useCallback, useEffect, useMemo } from "react";
import { X, Plus, Trash, ArrowUp, ArrowDown, Sparkle, VideoCamera, SpeakerHigh } from "@phosphor-icons/react";
import { Button, Modal, Spinner, showToast } from "../../components/ui";
import { fetchJson, getBackendUrl } from "../../api/client";
import { withLocalApiToken } from "../../api/localApiAuth";
import type { AIModelRoles, AiProvider, AISettings, ApiResponse, NarrationTierV2, Frame } from "./editorTypes";
import type { EngineMode } from "./useEditorAISettings";
import { RenderPreviewCanvas } from "../../features/render/RenderPreviewCanvas";
import { getRenderProfile, saveRenderProfile, TtsOptions } from "../../features/render/renderProfileApi";
import { RenderProfile, TtsEngineId } from "../../features/render/RenderProfileTypes";
import { useRenderProfileStore } from "../../features/render/useRenderProfileStore";
import { AnimationTab } from "../../features/render/tabs/AnimationTab";
import { AspectTab } from "../../features/render/tabs/AspectTab";
import { AudioTab } from "../../features/render/tabs/AudioTab";
import { BackgroundTab } from "../../features/render/tabs/BackgroundTab";
import { BgmTab } from "../../features/render/tabs/BgmTab";
import { IntroOutroTab } from "../../features/render/tabs/IntroOutroTab";
import { LogoTab } from "../../features/render/tabs/LogoTab";
import { MidrollTab } from "../../features/render/tabs/MidrollTab";
import { OutputTab } from "../../features/render/tabs/OutputTab";
import { PlaybackTab } from "../../features/render/tabs/PlaybackTab";
import { SubtitleTab } from "../../features/render/tabs/SubtitleTab";
import { TabBadge } from "../../features/render/tabs/TabBadge";
import { TransitionTab } from "../../features/render/tabs/TransitionTab";
import { TtsTab } from "../../features/render/tabs/TtsTab";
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
  onSaveAll: () => Promise<void>;
  onPatchAISettings: (patch: Partial<AISettings>) => void;
  // Studio Render props
  frames: Frame[];
  onRenderStarted: (profile: RenderProfile, options?: { exportCapcut?: boolean }) => void;
};

type RenderSubTabId =
  
  | "audio"
  | "animation"
  | "background"
  
  | "logo"
  | "output"
  | "playback"
  
  | "aspect"
  | "intro_outro"
  | "bgm"
  | "anti_copyright"
  ;

type RenderTabSpec = {
  id: RenderSubTabId;
  label: string;
  description: string;
  phase: 1 | 2 | 3;
};

const RENDER_TABS: RenderTabSpec[] = [
    { id: "audio", label: "Âm thanh", description: "Khoảng lặng và âm lượng tổng", phase: 1 },
  { id: "animation", label: "Hiệu ứng", description: "Ken Burns / zoom tự động", phase: 1 },
  { id: "background", label: "Nền", description: "Nền mờ, màu hoặc ảnh nền", phase: 1 },
  
  { id: "aspect", label: "Tỉ lệ", description: "Tỉ lệ khung hình (16:9, 9:16, 1:1)", phase: 1 },
  { id: "logo", label: "Logo", description: "Overlay logo: vị trí, kích thước", phase: 1 },
  { id: "output", label: "Xuất", description: "Độ phân giải, FPS, chất lượng", phase: 1 },
  { id: "playback", label: "Tốc độ", description: "Tốc độ phát video final", phase: 1 },
  { id: "intro_outro", label: "Intro/Outro", description: "Ghép video Intro và Outro", phase: 1 },
  { id: "bgm", label: "Nhạc nền", description: "Nhạc nền: chọn file, âm lượng", phase: 1 },
  { id: "anti_copyright", label: "Kháng bản quyền", description: "Nhiễu hạt, lệch màu, vignette", phase: 1 },
];

type V2Site = "analyst" | "narrator" | "crop_vision";

const V2_SITES: { key: V2Site; label: string; sub: string }[] = [
  {
    key: "analyst",
    label: "1. Phân tích ảnh (Analyst)",
    sub: "Vision, OCR & bối cảnh",
  },
  {
    key: "narrator",
    label: "2. Viết dẫn chuyện (Narrator)",
    sub: "Kịch bản recap truyện",
  },
  {
    key: "crop_vision",
    label: "3. Gợi ý cắt ảnh (Crop Vision)",
    sub: "Multimodal Vision chia ô truyện",
  },
];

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
  const providers = aiSettings.providers || [];
  const [showAddForm, setShowAddForm] = useState(false);
  const [newName, setNewName] = useState("");
  const [newUrl, setNewUrl] = useState("");
  const [newKey, setNewKey] = useState("");
  const [addingLoading, setAddingLoading] = useState(false);
  const [providerModelsCache, setProviderModelsCache] = useState<Record<string, string[]>>({});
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

    onPatchAISettings({ providers: [...providers, newProvider] });
    setNewName("");
    setNewUrl("");
    setNewKey("");
    setAddingLoading(false);
    setShowAddForm(false);
  }

  function handleToggleProvider(index: number) {
    const next = providers.map((p, i) => (i === index ? { ...p, enabled: !p.enabled } : p));
    onPatchAISettings({ providers: next });
  }

  function handleRemoveProvider(index: number) {
    const target = providers[index];
    if (!target) return;
    const next = providers.filter((_, i) => i !== index);
    onPatchAISettings({ providers: next });
  }

  const [loadingProviderId, setLoadingProviderId] = useState<string | null>(null);

  const handleFetchProviderModels = useCallback(async (provider: AiProvider) => {
    if (!provider.base_url) return;
    setLoadingProviderId(provider.id);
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
      } else {
        const url = provider.base_url.endsWith("/models") ? provider.base_url : provider.base_url.replace(/\/+$/, "") + "/models";
        const headers: Record<string, string> = {};
        if (provider.api_key) headers["Authorization"] = "Bearer " + provider.api_key;
        const directRes = await fetch(url, { headers });
        if (directRes.ok) {
          const data = await directRes.json();
          const list = data.data || data.models || (Array.isArray(data) ? data : []);
          const models = list.map((item: any) => item.id || item.name || item).filter(Boolean);
          if (models.length > 0) {
            setProviderModelsCache((prev) => ({
              ...prev,
              [provider.id]: models,
            }));
          }
        }
      }
    } catch (err) {
      console.error("Failed to load models for provider", provider.id, err);
    } finally {
      setLoadingProviderId(null);
    }
  }, []);

  useEffect(() => {
    if (!open || providers.length === 0) return;

    providers.forEach((provider) => {
      if (!provider.base_url || providerModelsCache[provider.id]) return;
      handleFetchProviderModels(provider);
    });
  }, [open, providers, providerModelsCache, handleFetchProviderModels]);


    
  type ModelOption = { providerId: string; providerName: string; model: string };

  const modelsCatalog = useMemo<ModelOption[]>(() => {
    const list: ModelOption[] = [];
    providers.filter(p => p.enabled).forEach(p => {
      const cached = providerModelsCache[p.id] || [];
      if (cached.length > 0) {
        cached.forEach(m => list.push({ providerId: p.id, providerName: p.name, model: m }));
      } else {
        // Fallback models cho provider này
        ["gemini-2.0-flash", "gemini-1.5-flash", "gpt-4o", "gpt-4o-mini", "claude-3-5-sonnet-20241022"].forEach(m => {
          list.push({ providerId: p.id, providerName: p.name, model: m });
        });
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
    ["gpt-4o", "gpt-4o-mini", "gemini-1.5-flash", "gemini-1.5-pro", "claude-3-5-sonnet-20241022"].forEach((m) => set.add(m));
    return Array.from(set);
  }, [availableModels, providerModelsCache]);

  function updateTiers(site: V2Site, tiers: NarrationTierV2[]) {
    onPatchAISettings({
      narration_engine_v2: {
        ...aiSettings.narration_engine_v2,
        [site]: { tiers },
      },
    });
  }

  function addTier(site: V2Site) {
    const currentTiers = aiSettings.narration_engine_v2?.[site]?.tiers || [];
    const firstProvider = providers.find((p) => p.enabled);
    const defaultModel = allKnownModels[0] || "gpt-4o-mini";
    updateTiers(site, [
      ...currentTiers,
      { provider_id: firstProvider ? firstProvider.id : "", model: defaultModel },
    ]);
  }

  function moveTier(site: V2Site, index: number, dir: -1 | 1) {
    const tiers = [...(aiSettings.narration_engine_v2?.[site]?.tiers || [])];
    const target = index + dir;
    if (target < 0 || target >= tiers.length) return;
    [tiers[index], tiers[target]] = [tiers[target], tiers[index]];
    updateTiers(site, tiers);
  }

  function removeTier(site: V2Site, index: number) {
    const tiers = (aiSettings.narration_engine_v2?.[site]?.tiers || []).filter((_, i) => i !== index);
    updateTiers(site, tiers);
  }

  // Render Studio
  const store = useRenderProfileStore();

  // TTS State
  const { tts } = store.profile;
  const [ttsOptions, setTtsOptions] = useState<TtsOptions | null>(null);
  const voices = ttsOptions?.voices_by_engine[tts.engine] ?? ttsOptions?.voices_by_engine["vbee"] ?? [];
  const [vbeeUrl, setVbeeUrl] = useState("https://tts.maika.sbs");
  const [vbeeApiKey, setVbeeApiKey] = useState("omni-secret-key-123");
  const [isApiKeySet, setIsApiKeySet] = useState(false);
  const [isLoadingVbee, setIsLoadingVbee] = useState(false);
  const [isSavingVbee, setIsSavingVbee] = useState(false);

  useEffect(() => {
    if (!open) return;
    setIsLoadingVbee(true);
    fetchJson<{ ok: boolean; data: { url: string; api_key_set: boolean; voices: any[] } }>("/settings/vbee-tts")
      .then((res) => {
        if (res.ok && res.data) {
          setVbeeUrl(res.data.url || "");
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
      const res = await fetchJson<{ ok: boolean; data: { url: string; api_key_set: boolean; voices: any[] } }>("/settings/vbee-tts", {
        method: "POST",
        body: JSON.stringify({ url: vbeeUrl, api_key: vbeeApiKey, voices: [] }),
      });
      if (res.ok && res.data) {
        setIsApiKeySet(res.data.api_key_set);
        setVbeeApiKey("");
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

  const handleRenderCapCut = useCallback(async () => {
    if (frames.length === 0) {
      showToast.error("Chưa có frame để dựng CapCut.");
      return;
    }
    if (renderSaving) return;
    setRenderSaving(true);
    try {
      const saved = await saveRenderProfile(store.profile);
      store.hydrate(saved);
      onRenderStarted(saved, { exportCapcut: true });
      onClose();
    } catch (reason) {
      showToast.error(
        reason instanceof Error ? reason.message : "Không lưu được cấu hình render.",
      );
    } finally {
      setRenderSaving(false);
    }
  }, [frames.length, onClose, onRenderStarted, renderSaving, store]);

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="render-settings-modal modern-popup"
      ariaLabelledBy="unified-settings-title"
    >
      <div className="modal-header render-settings-header" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "4px 14px", minHeight: "38px" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <div style={{ display: "inline-flex", background: "var(--bg-elevated)", padding: "2px", borderRadius: "var(--radius-control)" }}>
            <button
              type="button"
              onClick={() => setActiveMainTab("ai")}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "6px",
                padding: "4px 14px",
                border: "none",
                borderRadius: "var(--radius-sm)",
                fontSize: "13px",
                fontWeight: activeMainTab === "ai" ? 600 : 400,
                background: activeMainTab === "ai" ? "var(--accent-primary)" : "transparent",
                color: activeMainTab === "ai" ? "var(--text-inverse)" : "var(--text-secondary)",
                cursor: "pointer",
                transition: "all 0.15s ease",
              }}
            >
              <Sparkle size={14} weight="bold" />
              <span>Cấu hình AI</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveMainTab("studio")}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "6px",
                padding: "4px 14px",
                border: "none",
                borderRadius: "var(--radius-sm)",
                fontSize: "13px",
                fontWeight: activeMainTab === "studio" ? 600 : 400,
                background: activeMainTab === "studio" ? "var(--accent-primary)" : "transparent",
                color: activeMainTab === "studio" ? "var(--text-inverse)" : "var(--text-secondary)",
                cursor: "pointer",
                transition: "all 0.15s ease",
              }}
            >
              <VideoCamera size={14} weight="bold" />
              <span>Studio Dựng Video</span>
            </button>
          </div>
        </div>

        <button
          type="button"
          className="close-btn modal-close render-modal__close"
          onClick={onClose}
          aria-label="Đóng"
        >
          ×
        </button>
      </div>

      {activeMainTab === "ai" ? (
        <div className="modal-body" style={{ padding: "12px 16px", display: "flex", flexDirection: "column", gap: "10px", flex: "1 1 auto", minHeight: 0, overflowY: "auto" }}>
          
          {/* Card chứa 2 sub-tab: AI Provider & Server TTS */}
          <div style={{ padding: "10px 12px", background: "var(--bg-elevated)", borderRadius: "var(--radius-md)", border: "1px solid var(--border-default)" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "8px" }}>
              {/* 2 sub-tab switcher */}
              <div style={{ display: "inline-flex", background: "rgba(0,0,0,0.25)", padding: "2px", borderRadius: "var(--radius-control)", border: "1px solid var(--border-subtle)" }}>
                <button
                  type="button"
                  onClick={() => setProviderSubTab("ai_provider")}
                  style={{
                    padding: "3px 10px",
                    border: "none",
                    borderRadius: "var(--radius-sm)",
                    fontSize: "12px",
                    fontWeight: providerSubTab === "ai_provider" ? 600 : 400,
                    background: providerSubTab === "ai_provider" ? "var(--accent-primary)" : "transparent",
                    color: providerSubTab === "ai_provider" ? "var(--text-inverse)" : "var(--text-secondary)",
                    cursor: "pointer",
                  }}
                >
                  AI Providers
                </button>
                <button
                  type="button"
                  onClick={() => setProviderSubTab("tts_server")}
                  style={{
                    padding: "3px 10px",
                    border: "none",
                    borderRadius: "var(--radius-sm)",
                    fontSize: "12px",
                    fontWeight: providerSubTab === "tts_server" ? 600 : 400,
                    background: providerSubTab === "tts_server" ? "var(--accent-primary)" : "transparent",
                    color: providerSubTab === "tts_server" ? "var(--text-inverse)" : "var(--text-secondary)",
                    cursor: "pointer",
                  }}
                >
                  Server TTS
                </button>
              </div>

              {providerSubTab === "ai_provider" && !showAddForm && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => setShowAddForm(true)}
                  disabled={formBusy}
                  style={{ padding: "2px 8px", fontSize: "11px" }}
                >
                  <Plus size={12} weight="bold" /> Thêm Provider
                </Button>
              )}
            </div>

            {/* Sub-tab 1: AI Providers */}
            {providerSubTab === "ai_provider" && (
              <>
                {showAddForm && (
                  <div
                    style={{
                      padding: "8px 10px",
                      marginBottom: "8px",
                      background: "rgba(0,0,0,0.2)",
                      border: "1px solid var(--border-default)",
                      borderRadius: "var(--radius-sm)",
                      display: "flex",
                      flexDirection: "column",
                      gap: "6px",
                    }}
                  >
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1.6fr 1.2fr", gap: "6px" }}>
                      <div>
                        <label style={{ display: "block", fontSize: "10px", marginBottom: "2px", color: "var(--text-secondary)" }}>Tên Provider</label>
                        <input
                          type="text"
                          placeholder="VD: OpenRouter"
                          value={newName}
                          onChange={(e) => setNewName(e.target.value)}
                          disabled={addingLoading}
                          style={{ width: "100%", padding: "4px 6px", fontSize: "11px" }}
                          autoFocus
                        />
                      </div>
                      <div>
                        <label style={{ display: "block", fontSize: "10px", marginBottom: "2px", color: "var(--text-secondary)" }}>Base URL</label>
                        <input
                          type="url"
                          placeholder="https://openrouter.ai/api/v1"
                          value={newUrl}
                          onChange={(e) => setNewUrl(e.target.value)}
                          disabled={addingLoading}
                          style={{ width: "100%", padding: "4px 6px", fontSize: "11px" }}
                        />
                      </div>
                      <div>
                        <label style={{ display: "block", fontSize: "10px", marginBottom: "2px", color: "var(--text-secondary)" }}>API Key</label>
                        <input
                          type="password"
                          placeholder="sk-..."
                          value={newKey}
                          onChange={(e) => setNewKey(e.target.value)}
                          disabled={addingLoading}
                          style={{ width: "100%", padding: "4px 6px", fontSize: "11px" }}
                        />
                      </div>
                    </div>

                    <div style={{ display: "flex", justifyContent: "flex-end", gap: "6px" }}>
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
                        style={{ padding: "2px 8px", fontSize: "11px" }}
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
                        style={{ padding: "2px 8px", fontSize: "11px" }}
                      >
                        Lưu Provider
                      </Button>
                    </div>
                  </div>
                )}

                {providers.length === 0 ? (
                  <div style={{ padding: "8px", textAlign: "center", fontSize: "11px", color: "var(--text-tertiary)", background: "rgba(0,0,0,0.15)", borderRadius: "var(--radius-sm)", border: "1px dashed var(--border-subtle)" }}>
                    Chưa có AI provider nào. Bấm <strong>"+ Thêm Provider"</strong> để cấu hình endpoint.
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                    {providers.map((p, i) => (
                      <div
                        key={p.id}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          padding: "4px 8px",
                          background: "rgba(0,0,0,0.15)",
                          borderRadius: "var(--radius-sm)",
                          border: "1px solid var(--border-subtle)",
                          opacity: p.enabled ? 1 : 0.6,
                        }}
                      >
                        <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0 }}>
                          <span style={{ fontSize: "12px", fontWeight: 500, color: "var(--text-primary)" }}>{p.name}</span>
                          {providerModelsCache[p.id] && providerModelsCache[p.id].length > 0 && (
                            <span style={{ fontSize: "10px", padding: "1px 6px", background: "rgba(0, 200, 100, 0.15)", color: "var(--success)", borderRadius: "4px" }}>
                              {providerModelsCache[p.id].length} models
                            </span>
                          )}
                          <span style={{ fontSize: "10px", color: "var(--text-tertiary)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: "220px" }}>{p.base_url}</span>
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: "4px" }}>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={loadingProviderId === p.id}
                            onClick={() => handleFetchProviderModels(p)}
                            style={{ padding: "1px 6px", fontSize: "10px", color: "var(--text-secondary)" }}
                          >
                            {loadingProviderId === p.id ? "Đang tải..." : "🔄 Tải models"}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => handleToggleProvider(i)}
                            style={{ padding: "1px 6px", fontSize: "10px", color: p.enabled ? "var(--success)" : "var(--text-tertiary)" }}
                          >
                            {p.enabled ? "Bật" : "Tắt"}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => handleRemoveProvider(i)}
                            style={{ padding: "1px 4px" }}
                          >
                            <Trash size={12} color="var(--error)" />
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}

            {/* Sub-tab 2: Server TTS */}
            {providerSubTab === "tts_server" && (
              <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                <div style={{ display: "grid", gridTemplateColumns: "1.5fr 1.2fr auto", gap: "6px", alignItems: "flex-end" }}>
                  <div>
                    <label style={{ display: "block", fontSize: "10px", marginBottom: "2px", color: "var(--text-secondary)" }}>URL Server TTS (bắt buộc)</label>
                    <input
                      type="text"
                      placeholder="https://api.your-tts.com/v1/tts/synthesize"
                      value={vbeeUrl}
                      onChange={(e) => setVbeeUrl(e.target.value)}
                      disabled={isLoadingVbee || isSavingVbee}
                      style={{ width: "100%", padding: "4px 6px", fontSize: "11px" }}
                    />
                  </div>
                  <div>
                    <label style={{ display: "block", fontSize: "10px", marginBottom: "2px", color: "var(--text-secondary)" }}>API Key / Token</label>
                    <input
                      type="password"
                      placeholder={isApiKeySet ? "••••••••••••••••" : "Nhập API Key nếu có"}
                      value={vbeeApiKey}
                      onChange={(e) => setVbeeApiKey(e.target.value)}
                      disabled={isLoadingVbee || isSavingVbee}
                      style={{ width: "100%", padding: "4px 6px", fontSize: "11px" }}
                    />
                  </div>
                  <Button
                    variant="primary"
                    size="sm"
                    type="button"
                    disabled={isLoadingVbee || isSavingVbee}
                    onClick={handleSaveVbee}
                    style={{ padding: "4px 10px", fontSize: "11px" }}
                  >
                    {isSavingVbee ? "Đang kết nối..." : "Lưu & Tải giọng"}
                  </Button>
                </div>

                {/* Danh sách giọng đọc đã tải */}
                {voices.length > 0 && (
                  <div style={{ marginTop: "4px", padding: "6px 8px", background: "rgba(0,0,0,0.2)", borderRadius: "var(--radius-sm)", border: "1px solid var(--border-subtle)" }}>
                    <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--success)", marginBottom: "4px" }}>
                      ✓ Đã kết nối: {voices.length} giọng đọc sẵn sàng
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "4px", maxHeight: "80px", overflowY: "auto" }}>
                      {voices.map(v => (
                        <span key={v.id} style={{ fontSize: "10px", padding: "2px 6px", background: "var(--bg-hover)", borderRadius: "3px", color: "var(--text-primary)" }}>
                          {v.name}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

              </div>
            )}
          </div>

          {/* Card: Model Fallback mặc định cho Toàn hệ thống */}
          <div style={{ padding: "8px 10px", background: "var(--bg-elevated)", borderRadius: "var(--radius-md)", border: "1px solid var(--border-default)", display: "flex", flexDirection: "column", gap: "6px" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <span style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-primary)" }}>
                Model Fallback mặc định (Dành cho tất cả tính năng)
              </span>
              <span style={{ fontSize: "10px", color: "var(--text-tertiary)" }}>Dự phòng nếu tính năng chưa chọn Model riêng</span>
            </div>
            <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
              <select
                className="modern-select"
                value={(() => {
                  const fm = aiSettings.models?.fallback_model || aiSettings.models?.crop_model || aiSettings.models?.main_model || "";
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
                      crop_model: mName || "",
                    },
                  });
                }}
                disabled={formBusy}
                style={{ width: "100%", fontSize: "12px", padding: "4px 8px" }}
              >
                <option value="">— Chọn Model Fallback mặc định toàn hệ thống —</option>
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
            </div>
          </div>

          {/* Phía dưới: Fallback Tiers */}
          <div>
            <div style={{ marginBottom: "6px" }}>
              <span style={{ fontSize: "12px", fontWeight: 600, color: "var(--text-primary)" }}>
                Thứ tự ưu tiên Fallback
              </span>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              {V2_SITES.map((site) => {
                const tiers = aiSettings.narration_engine_v2?.[site.key]?.tiers || [];
                return (
                  <div
                    key={site.key}
                    style={{
                      padding: "6px 10px",
                      background: "var(--bg-elevated)",
                      borderRadius: "var(--radius-md)",
                      border: "1px solid var(--border-subtle)",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "4px" }}>
                      <div>
                        <span style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-primary)" }}>{site.label}</span>
                        <span style={{ fontSize: "10px", color: "var(--text-tertiary)", marginLeft: "4px" }}>— {site.sub}</span>
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => addTier(site.key)}
                        disabled={formBusy}
                        style={{ fontSize: "10px", padding: "1px 6px" }}
                      >
                        <Plus size={10} weight="bold" /> Thêm tầng
                      </Button>
                    </div>

                    {tiers.length === 0 ? (
                      <div style={{ fontSize: "10px", color: "var(--text-tertiary)", fontStyle: "italic", padding: "1px 0" }}>
                        Chưa cấu hình. Bấm "+ Thêm tầng" để chỉ định Provider & Model.
                      </div>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                        {tiers.map((tier, ti) => (
                          <div
                            key={site.key + "-" + ti}
                            style={{
                              display: "grid",
                              gridTemplateColumns: "24px 1fr auto",
                              gap: "6px",
                              alignItems: "center",
                            }}
                          >
                            <span style={{ fontSize: "11px", fontWeight: 600, color: ti === 0 ? "var(--text-primary)" : "var(--text-tertiary)" }}>
                              #{ti + 1}
                            </span>

                            <select
                              className="modern-select"
                              value={tier.provider_id + ":::" + tier.model}
                              onChange={(e) => {
                                const val = e.target.value;
                                if (!val) return;
                                const [pId, mName] = val.split(":::");
                                const next = tiers.map((t, i) => (i === ti ? { ...t, provider_id: pId || "", model: mName || "" } : t));
                                updateTiers(site.key, next);
                              }}
                              disabled={formBusy}
                              style={{ width: "100%", fontSize: "12px", padding: "4px 8px" }}
                            >
                              <option value="">— Chọn Model từ tất cả Provider —</option>
                              {modelsCatalog.map((opt, oi) => (
                                <option key={site.key + "-" + ti + "-" + oi} value={opt.providerId + ":::" + opt.model}>
                                  [{opt.providerName}] {opt.model}
                                </option>
                              ))}
                              {tier.model && !modelsCatalog.some(opt => opt.model === tier.model && opt.providerId === tier.provider_id) && (
                                <option value={tier.provider_id + ":::" + tier.model}>
                                  [{providers.find(p => p.id === tier.provider_id)?.name || "Custom"}] {tier.model} (hiện tại)
                                </option>
                              )}
                            </select>

                            <div style={{ display: "inline-flex", gap: "2px" }}>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => moveTier(site.key, ti, -1)}
                                disabled={formBusy || ti === 0}
                                style={{ padding: "2px 3px" }}
                              >
                                <ArrowUp size={10} weight="bold" />
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => moveTier(site.key, ti, 1)}
                                disabled={formBusy || ti === tiers.length - 1}
                                style={{ padding: "2px 3px" }}
                              >
                                <ArrowDown size={10} weight="bold" />
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => removeTier(site.key, ti)}
                                disabled={formBusy}
                                style={{ padding: "2px 3px" }}
                              >
                                <Trash size={10} color="var(--error)" />
                              </Button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      ) : (
        <div className="modal-body render-modal" style={{ paddingTop: "2px", gap: "6px" }}>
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
                <TabBadge phase={tab.phase} />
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
                {activeRenderSubTab === "background" && <BackgroundTab store={store} />}
                
                {activeRenderSubTab === "logo" && <LogoTab store={store} />}
                {activeRenderSubTab === "output" && <OutputTab store={store} />}
                {activeRenderSubTab === "playback" && <PlaybackTab store={store} />}
                
                {activeRenderSubTab === "aspect" && <AspectTab store={store} />}
                {activeRenderSubTab === "intro_outro" && <IntroOutroTab store={store} />}
                {activeRenderSubTab === "bgm" && <BgmTab store={store} />}
                {activeRenderSubTab === "anti_copyright" && <AntiCopyrightTab store={store} />}
                
              </>
            )}
          </div>
        </div>
      )}

      <div className="modal-footer render-modal__footer" style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: "8px", padding: "8px 16px" }}>
        <Button variant="ghost" onClick={onClose}>
          Đóng
        </Button>

        {activeMainTab === "ai" ? (
          <Button
            variant="primary"
            onClick={() => void onSaveAll()}
            disabled={aiSettingsLoading || aiSettingsSaving}
            loading={aiSettingsSaving}
          >
            Lưu cài đặt AI & TTS
          </Button>
        ) : (
          <>
            <Button
              variant="secondary"
              onClick={handleSaveRenderDefault}
              disabled={renderSaving || renderLoading}
            >
              {renderSaving ? "Đang lưu…" : "Lưu mặc định"}
            </Button>
            <Button
              variant="secondary"
              onClick={handleRenderCapCut}
              disabled={renderSaving || renderLoading || frames.length === 0}
              style={{
                borderColor: "#10b981",
                color: "#10b981",
                fontWeight: 600,
              }}
              title={
                frames.length === 0
                  ? "Chưa có frame nào"
                  : "Tạo Text & TTS rồi tự động xuất sang CapCut để xem trước & dựng video"
              }
            >
              🎬 Dựng bằng CapCut
            </Button>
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
          </>
        )}
      </div>
    </Modal>
  );
}
