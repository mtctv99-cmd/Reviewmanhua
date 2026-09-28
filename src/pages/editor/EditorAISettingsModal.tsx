import { useState, useMemo } from "react";
import { X, Plus, ArrowUp, ArrowDown, Trash, Check, Power, Lightning, CircleNotch } from "@phosphor-icons/react";

import { Button, Modal, iconSize, iconWeight, showToast } from "../../components/ui";
import { fetchJson } from "../../api/client";
import type {
  AIModelRoles,
  AiProvider,
  AISettings,
  ApiResponse,
  NarrationTierV2,
} from "./editorTypes";
import type { EngineMode } from "./useEditorAISettings";

type EditorAISettingsModalProps = {
  open: boolean;
  onClose: () => void;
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
};

type V2Site = "analyst" | "narrator" | "crop_vision";

const V2_SITES: { key: V2Site; label: string; sub: string }[] = [
  {
    key: "analyst",
    label: "1. Phân tích ảnh (Analyst)",
    sub: "Vision, OCR & bối cảnh (Yêu cầu model có Vision)",
  },
  {
    key: "narrator",
    label: "2. Viết dẫn chuyện (Narrator)",
    sub: "Kịch bản recap truyện (Model Text / LLM)",
  },
  {
    key: "crop_vision",
    label: "3. Cắt ảnh & Xóa logo AI (Crop Vision)",
    sub: "AI Vision phát hiện đường cắt & Watermark/Logo (Yêu cầu model có Vision)",
  },
];

function isTextOnlyModel(modelName: string): boolean {
  const m = modelName.toLowerCase();
  return (
    m.startsWith("deepseek") ||
    m === "gpt-5.6" ||
    m.startsWith("gpt-3.5") ||
    m.startsWith("o1-mini") ||
    m.startsWith("o1-preview") ||
    m.startsWith("text-embedding")
  );
}

export function EditorAISettingsModal({
  open,
  onClose,
  aiSettings,
  availableModels,
  aiSettingsLoading,
  aiSettingsSaving,
  onSaveAll,
  onPatchAISettings,
}: EditorAISettingsModalProps) {
  const formBusy = aiSettingsLoading || aiSettingsSaving;
  const providers = aiSettings.providers || [];

  const [showAddForm, setShowAddForm] = useState(false);
  const [newName, setNewName] = useState("");
  const [newUrl, setNewUrl] = useState("");
  const [newKey, setNewKey] = useState("");
  const [addingLoading, setAddingLoading] = useState(false);

  const [providerModelsCache, setProviderModelsCache] = useState<Record<string, string[]>>({});

  function slugify(name: string, index: number): string {
    const slug = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_");
    return slug || `provider_${index + 1}`;
  }

  async function handleConfirmAddProvider() {
    const cleanName = newName.trim() || `Provider ${providers.length + 1}`;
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
          body: JSON.stringify({
            base_url: cleanUrl,
            api_key: cleanKey,
          }),
        },
      );
      loadedModels = resp.data?.models ?? [];
    } catch {
      // bỏ qua
    }

    const newId = `${slugify(cleanName, providers.length)}_${Date.now().toString(36)}`;
    const newProvider: AiProvider = {
      id: newId,
      name: cleanName,
      base_url: cleanUrl,
      api_key: cleanKey,
      enabled: true,
    };

    if (loadedModels.length > 0) {
      setProviderModelsCache((prev) => ({
        ...prev,
        [newId]: loadedModels,
      }));
      showToast.success(`Đã thêm "${cleanName}" (${loadedModels.length} models)`);
    } else {
      showToast.success(`Đã thêm "${cleanName}"`);
    }

    const nextProviders = [...providers, newProvider];
    onPatchAISettings({
      providers: nextProviders,
    });
    void onSaveAll({ providers: nextProviders });

    setNewName("");
    setNewUrl("");
    setNewKey("");
    setAddingLoading(false);
    setShowAddForm(false);
  }

  function handleToggleProvider(index: number) {
    const next = providers.map((p, i) =>
      i === index ? { ...p, enabled: !p.enabled } : p,
    );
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

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="ai-settings-popup"
      ariaLabelledBy="ai-settings-title"
    >
      <div className="modal-header" style={{ marginBottom: "16px", paddingBottom: "12px", borderBottom: "1px solid var(--border-subtle)", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <h2 id="ai-settings-title" style={{ margin: 0, fontSize: "16px", fontWeight: 600, color: "var(--text-primary)" }}>
          Cấu hình AI
        </h2>
        <button
          type="button"
          className="close-btn modal-close"
          onClick={onClose}
          aria-label="Đóng"
          disabled={formBusy}
        >
          <X size={16} weight="bold" />
        </button>
      </div>

      <div className="modal-body" style={{ display: "flex", flexDirection: "column", gap: "20px", maxHeight: "65vh", overflowY: "auto", paddingRight: "2px" }}>
        {/* 1. Providers */}
        <div>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
            <span style={{ fontSize: "13px", fontWeight: 600, color: "var(--text-primary)" }}>
              Providers
            </span>
            {!showAddForm && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setShowAddForm(true)}
                disabled={formBusy}
              >
                <Plus size={13} weight="bold" /> Thêm Provider
              </Button>
            )}
          </div>

          {showAddForm && (
            <div
              style={{
                padding: "12px",
                marginBottom: "10px",
                background: "var(--bg-elevated)",
                border: "1px solid var(--border-default)",
                borderRadius: "var(--radius-md)",
                display: "flex",
                flexDirection: "column",
                gap: "10px",
              }}
            >
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1.6fr 1.2fr", gap: "8px" }}>
                <div>
                  <label style={{ display: "block", fontSize: "11px", marginBottom: "4px", color: "var(--text-secondary)" }}>Tên</label>
                  <input
                    type="text"
                    placeholder="VD: OpenRouter"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    disabled={addingLoading}
                    style={{ width: "100%", padding: "6px 8px", fontSize: "12px" }}
                    autoFocus
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: "11px", marginBottom: "4px", color: "var(--text-secondary)" }}>Base URL</label>
                  <input
                    type="url"
                    placeholder="https://openrouter.ai/api/v1"
                    value={newUrl}
                    onChange={(e) => setNewUrl(e.target.value)}
                    disabled={addingLoading}
                    style={{ width: "100%", padding: "6px 8px", fontSize: "12px" }}
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: "11px", marginBottom: "4px", color: "var(--text-secondary)" }}>API Key</label>
                  <input
                    type="password"
                    placeholder="sk-..."
                    value={newKey}
                    onChange={(e) => setNewKey(e.target.value)}
                    disabled={addingLoading}
                    style={{ width: "100%", padding: "6px 8px", fontSize: "12px" }}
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
                  Lưu Provider
                </Button>
              </div>
            </div>
          )}

          {providers.length === 0 ? (
            <div style={{ padding: "14px", textAlign: "center", fontSize: "12px", color: "var(--text-tertiary)", background: "var(--bg-elevated)", borderRadius: "var(--radius-md)", border: "1px dashed var(--border-subtle)" }}>
              Chưa có provider. Nhấn <strong>"+ Thêm Provider"</strong> để cấu hình endpoint AI.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
              {providers.map((p, i) => (
                <div
                  key={p.id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    padding: "6px 10px",
                    background: "var(--bg-elevated)",
                    borderRadius: "var(--radius-control)",
                    border: "1px solid var(--border-subtle)",
                    opacity: p.enabled ? 1 : 0.6,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0 }}>
                    <span style={{ fontSize: "13px", fontWeight: 500, color: "var(--text-primary)" }}>{p.name}</span>
                    <span style={{ fontSize: "11px", color: "var(--text-tertiary)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: "260px" }}>{p.base_url}</span>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => handleToggleProvider(i)}
                      style={{ padding: "4px 8px", fontSize: "11px", color: p.enabled ? "var(--success)" : "var(--text-tertiary)" }}
                    >
                      {p.enabled ? "Bật" : "Tắt"}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => handleRemoveProvider(i)}
                      style={{ padding: "4px 6px" }}
                    >
                      <Trash size={13} color="var(--error)" />
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* 2. Crop Tool Vision Model */}
        <div>
          <div style={{ marginBottom: "8px" }}>
            <span style={{ fontSize: "13px", fontWeight: 600, color: "var(--text-primary)" }}>
              Model mặc định cho Crop Tool (AI Vision)
            </span>
          </div>
          <div
            style={{
              padding: "10px 12px",
              background: "var(--bg-elevated)",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--border-subtle)",
              display: "flex",
              alignItems: "center",
              gap: "10px",
            }}
          >
            <span style={{ fontSize: "12px", color: "var(--text-secondary)", whiteSpace: "nowrap" }}>
              Crop Vision Model:
            </span>
            <div style={{ flex: 1, position: "relative" }}>
              <input
                type="text"
                list="crop-models-list"
                placeholder="VD: gemini-2.0-flash hoặc qwen-vl..."
                value={aiSettings.models?.crop_model || ""}
                onChange={(e) =>
                  onPatchAISettings({
                    models: {
                      ...aiSettings.models,
                      crop_model: e.target.value,
                    },
                  })
                }
                disabled={formBusy}
                style={{ width: "100%", fontSize: "12px", padding: "6px 10px" }}
              />
              <datalist id="crop-models-list">
                {allKnownModels.map((m) => (
                  <option key={`crop-${m}`} value={m} />
                ))}
              </datalist>
            </div>
          </div>
        </div>

        {/* 3. Fallback Tiers */}
        <div>
          <div style={{ marginBottom: "10px" }}>
            <span style={{ fontSize: "13px", fontWeight: 600, color: "var(--text-primary)" }}>
              Thứ tự ưu tiên Fallback
            </span>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
            {V2_SITES.map((site) => {
              const tiers = aiSettings.narration_engine_v2?.[site.key]?.tiers || [];
              return (
                <div
                  key={site.key}
                  style={{
                    padding: "10px 12px",
                    background: "var(--bg-elevated)",
                    borderRadius: "var(--radius-md)",
                    border: "1px solid var(--border-subtle)",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "8px" }}>
                    <div>
                      <span style={{ fontSize: "12px", fontWeight: 600, color: "var(--text-primary)" }}>{site.label}</span>
                      <span style={{ fontSize: "11px", color: "var(--text-tertiary)", marginLeft: "6px" }}>— {site.sub}</span>
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => addTier(site.key)}
                      disabled={formBusy}
                      style={{ fontSize: "11px", padding: "2px 8px" }}
                    >
                      <Plus size={11} weight="bold" /> Thêm tầng
                    </Button>
                  </div>

                  {tiers.length === 0 ? (
                    <div style={{ fontSize: "11px", color: "var(--text-tertiary)", fontStyle: "italic", padding: "4px 0" }}>
                      Chưa cấu hình. Bấm "+ Thêm tầng" để chọn Provider & Model.
                    </div>
                  ) : (
                    <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
                      {tiers.map((tier, ti) => (
                        <div
                          key={`${site.key}-${ti}`}
                          style={{
                            display: "grid",
                            gridTemplateColumns: "24px 1fr 1.4fr auto",
                            gap: "6px",
                            alignItems: "center",
                          }}
                        >
                          <span style={{ fontSize: "11px", fontWeight: 600, color: ti === 0 ? "var(--text-primary)" : "var(--text-tertiary)" }}>
                            #{ti + 1}
                          </span>

                          <select
                            className="modern-select"
                            value={tier.provider_id}
                            onChange={(e) => {
                              const next = tiers.map((t, i) => (i === ti ? { ...t, provider_id: e.target.value } : t));
                              updateTiers(site.key, next);
                            }}
                            disabled={formBusy}
                            style={{ fontSize: "12px", padding: "4px 8px" }}
                          >
                            <option value="">— Provider —</option>
                            {providers.map((p) => (
                              <option key={`${site.key}-${p.id}`} value={p.id}>
                                {p.name} {!p.enabled ? "(Tắt)" : ""}
                              </option>
                            ))}
                          </select>

                          <div style={{ display: "flex", flexDirection: "column", gap: "2px" }}>
                            <div style={{ display: "flex", gap: "4px", alignItems: "center" }}>
                              <input
                                type="text"
                                list={`models-list-${site.key}-${ti}`}
                                placeholder="Tên model..."
                                value={tier.model}
                                onChange={(e) => {
                                  const next = tiers.map((t, i) => (i === ti ? { ...t, model: e.target.value } : t));
                                  updateTiers(site.key, next);
                                }}
                                disabled={formBusy}
                                style={{ width: "100%", fontSize: "12px", padding: "4px 8px" }}
                              />
                              <datalist id={`models-list-${site.key}-${ti}`}>
                                {allKnownModels.map((m) => (
                                  <option key={`${site.key}-${ti}-${m}`} value={m} />
                                ))}
                              </datalist>
                            </div>
                            {(site.key === "analyst" || site.key === "crop_vision") && isTextOnlyModel(tier.model) && (
                              <div style={{ color: "var(--danger, #ff4d4f)", fontSize: "10px", fontWeight: 500 }}>
                                ⚠️ Model Text-only (không có mắt nhìn ảnh). Hãy chọn Gemini, AGY, Claude hoặc GPT-4o!
                              </div>
                            )}
                          </div>

                          <div style={{ display: "inline-flex", gap: "2px" }}>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => moveTier(site.key, ti, -1)}
                              disabled={formBusy || ti === 0}
                              style={{ padding: "4px 4px" }}
                            >
                              <ArrowUp size={12} weight="bold" />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => moveTier(site.key, ti, 1)}
                              disabled={formBusy || ti === tiers.length - 1}
                              style={{ padding: "4px 4px" }}
                            >
                              <ArrowDown size={12} weight="bold" />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => removeTier(site.key, ti)}
                              disabled={formBusy}
                              style={{ padding: "4px 4px" }}
                            >
                              <Trash size={12} color="var(--error)" />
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

      <div className="modal-footer" style={{ marginTop: "16px", paddingTop: "12px", borderTop: "1px solid var(--border-subtle)", display: "flex", justifyContent: "flex-end", gap: "8px" }}>
        <Button variant="ghost" onClick={onClose} disabled={formBusy}>
          Đóng
        </Button>
        <Button
          variant="primary"
          onClick={() => void onSaveAll()}
          disabled={aiSettingsLoading || aiSettingsSaving}
          loading={aiSettingsSaving}
        >
          Lưu cài đặt
        </Button>
      </div>
    </Modal>
  );
}
