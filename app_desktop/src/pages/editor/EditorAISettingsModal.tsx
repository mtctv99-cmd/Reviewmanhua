import { useEffect } from "react";
import { Plus, Trash, WifiHigh, X } from "@phosphor-icons/react";

import { Button, Modal, iconSize, iconWeight } from "../../components/ui";
import type {
  AIModelRoles,
  AIProviderConfig,
  AISettings,
  NarrationCallSite,
} from "./editorTypes";
import type { EngineMode } from "./useEditorAISettings";

type EditorAISettingsModalProps = {
  open: boolean;
  onClose: () => void;
  aiSettings: AISettings;
  availableModels: string[];
  providerModels?: Record<string, string[]>;
  testingProviderId?: string | null;
  loadingProviderId?: string | null;
  aiSettingsLoading: boolean;
  aiSettingsSaving: boolean;
  modelsLoading: boolean;
  engineMode: EngineMode;
  onEngineModeChange: (mode: EngineMode) => void;
  onProviderFieldChange: (field: keyof AISettings, value: string) => void;
  onModelFieldChange: (field: keyof AIModelRoles, value: string) => void;
  onCallProfileModelChange: (site: NarrationCallSite, model: string) => void;
  onCallProfileProviderChange?: (site: NarrationCallSite, providerId: string) => void;
  onCallProfileFallbackProvidersChange?: (site: NarrationCallSite, fallbackProviders: string[]) => void;
  onAddProvider?: () => void;
  onUpdateProvider?: (id: string, patch: Partial<AIProviderConfig>) => void;
  onRemoveProvider?: (id: string) => void;
  onTestProvider?: (provider: AIProviderConfig) => Promise<void>;
  onLoadProviderModels?: (provider: AIProviderConfig) => Promise<void>;
  onLoadModels: () => Promise<void>;
  onSaveAll: () => Promise<void>;
};

const CALL_SITES: { key: NarrationCallSite; label: string; hint: string }[] = [
  {
    key: "vision",
    label: "Vision Agent (Trạm 1)",
    hint: "Phân tích ảnh, nhận diện nhân vật, trích xuất OCR.",
  },
  {
    key: "logic",
    label: "Logic Agent (Trạm 2)",
    hint: "Dịch OCR, nối sự kiện, định hướng Writer.",
  },
  {
    key: "writer",
    label: "Writer Agent (Trạm 3)",
    hint: "Viết kịch bản TTS tự nhiên từ dữ kiện Logic.",
  },
  {
    key: "critic",
    label: "QC Agent (Trạm 4)",
    hint: "Kiểm duyệt chéo chất lượng cụm 5 frame.",
  },
  {
    key: "repair",
    label: "Repair Agent (Trạm 5)",
    hint: "Sửa và chốt kịch bản cuối cùng nếu QC báo lỗi.",
  },
];

export function EditorAISettingsModal({
  open,
  onClose,
  aiSettings,
  availableModels,
  providerModels = {},
  testingProviderId,
  loadingProviderId,
  aiSettingsLoading,
  aiSettingsSaving,
  modelsLoading,
  engineMode,
  onEngineModeChange,
  onProviderFieldChange,
  onModelFieldChange,
  onCallProfileModelChange,
  onCallProfileProviderChange,
  onCallProfileFallbackProvidersChange,
  onAddProvider,
  onUpdateProvider,
  onRemoveProvider,
  onTestProvider,
  onLoadProviderModels,
  onLoadModels,
  onSaveAll,
}: EditorAISettingsModalProps) {
  useEffect(() => {
    if (open && engineMode !== "provider") {
      onEngineModeChange("provider");
    }
  }, [engineMode, onEngineModeChange, open]);

  const formBusy = aiSettingsLoading || aiSettingsSaving;
  const providerName = aiSettings.provider_name || "OpenAI Compatible";
  const mainModel = aiSettings.models.main_model || "";
  const modelOptions = getModelSelectOptions(availableModels, mainModel);

  const effectiveProviders: AIProviderConfig[] = aiSettings.providers && aiSettings.providers.length > 0
    ? aiSettings.providers
    : [
        {
          id: "default",
          name: providerName,
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
          transport_override: aiSettings.transport_override || "auto",
        },
      ];

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="ai-settings-popup"
      ariaLabelledBy="ai-settings-title"
    >
      <div className="modal-header">
        <div>
          <p className="section-label">AI Provider & Multi-Fallback Pooling</p>
          <h2 id="ai-settings-title">Cài đặt Danh sách Provider & Model</h2>
        </div>
        <button
          type="button"
          className="close-btn modal-close"
          onClick={onClose}
          aria-label="Đóng hộp thoại"
          disabled={formBusy}
        >
          <X size={iconSize.md} weight={iconWeight.regular} />
        </button>
      </div>

      <div className="modal-body ai-settings-body">
        <div className="ai-settings-tab-content" role="tabpanel">
          {/* Main / Default Endpoint Section */}
          <section className="modern-card" aria-label="Provider mặc định">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <h3 style={{ margin: 0 }}>Endpoint mặc định</h3>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>Dùng khi provider riêng để trống</span>
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1.5fr 1fr", gap: 10 }}>
              <div className="input-group-modern">
                <label htmlFor="provider-name">Tên hiển thị</label>
                <input
                  id="provider-name"
                  type="text"
                  placeholder="OpenAI Compatible"
                  value={providerName}
                  onChange={(event) => onProviderFieldChange("provider_name", event.target.value)}
                  disabled={formBusy}
                  autoComplete="off"
                />
              </div>

              <div className="input-group-modern">
                <label htmlFor="provider-base-url">Base URL</label>
                <input
                  id="provider-base-url"
                  type="url"
                  placeholder="http://localhost:20128/v1"
                  value={aiSettings.base_url}
                  onChange={(event) => onProviderFieldChange("base_url", event.target.value)}
                  disabled={formBusy}
                  autoComplete="off"
                />
              </div>

              <div className="input-group-modern">
                <label htmlFor="provider-api-key">API key</label>
                <input
                  id="provider-api-key"
                  type="password"
                  placeholder="sk-..."
                  value={aiSettings.api_key}
                  onChange={(event) => onProviderFieldChange("api_key", event.target.value)}
                  disabled={formBusy}
                  autoComplete="new-password"
                />
              </div>
            </div>
          </section>

          {/* Multi-Provider Pooling List */}
          <section className="modern-card" aria-label="Danh sách Provider dự phòng & Pooling">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <div>
                <h3 style={{ margin: 0 }}>Danh sách Provider bổ sung (Pooling & Fallback)</h3>
                <p className="ai-settings-memory-hint" style={{ marginTop: 2 }}>
                  Thêm nhiều gateway/provider khác nhau để tự động failover/fallback khi lỗi hoặc rate limit.
                </p>
              </div>
              {onAddProvider && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={onAddProvider}
                  disabled={formBusy}
                >
                  <Plus size={14} style={{ marginRight: 4 }} /> Thêm Provider
                </Button>
              )}
            </div>

            {aiSettings.providers && aiSettings.providers.length > 0 ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                {aiSettings.providers.map((p) => {
                  const isTesting = testingProviderId === p.id;
                  const isLoadingM = loadingProviderId === p.id;
                  return (
                    <div
                      key={p.id}
                      style={{
                        padding: 12,
                        borderRadius: 6,
                        border: "1px solid var(--border-color, #333)",
                        background: "var(--bg-card-sub, rgba(255, 255, 255, 0.03))",
                        display: "flex",
                        flexDirection: "column",
                        gap: 8,
                      }}
                    >
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.5fr 1fr auto", gap: 8, alignItems: "flex-end" }}>
                        <div className="input-group-modern" style={{ margin: 0 }}>
                          <label style={{ fontSize: 11 }}>Tên Provider</label>
                          <input
                            type="text"
                            placeholder="Gemini / DeepSeek / Ollama"
                            value={p.name}
                            onChange={(e) => onUpdateProvider?.(p.id, { name: e.target.value })}
                            disabled={formBusy}
                          />
                        </div>

                        <div className="input-group-modern" style={{ margin: 0 }}>
                          <label style={{ fontSize: 11 }}>Base URL</label>
                          <input
                            type="url"
                            placeholder="https://..."
                            value={p.base_url}
                            onChange={(e) => onUpdateProvider?.(p.id, { base_url: e.target.value })}
                            disabled={formBusy}
                          />
                        </div>

                        <div className="input-group-modern" style={{ margin: 0 }}>
                          <label style={{ fontSize: 11 }}>API Key</label>
                          <input
                            type="password"
                            placeholder="sk-..."
                            value={p.api_key}
                            onChange={(e) => onUpdateProvider?.(p.id, { api_key: e.target.value })}
                            disabled={formBusy}
                          />
                        </div>

                        <div style={{ display: "flex", gap: 6 }}>
                          {onTestProvider && (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              title="Kiểm tra kết nối"
                              onClick={() => void onTestProvider(p)}
                              loading={isTesting}
                              disabled={formBusy || isTesting}
                            >
                              <WifiHigh size={14} />
                            </Button>
                          )}
                          {onLoadProviderModels && (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              title="Tải model"
                              onClick={() => void onLoadProviderModels(p)}
                              loading={isLoadingM}
                              disabled={formBusy || isLoadingM}
                            >
                              Tải model
                            </Button>
                          )}
                          {onRemoveProvider && (
                            <Button
                              type="button"
                              variant="danger"
                              size="sm"
                              title="Xóa provider"
                              onClick={() => onRemoveProvider(p.id)}
                              disabled={formBusy}
                            >
                              <Trash size={14} />
                            </Button>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p style={{ fontSize: 12, color: "var(--text-muted)", fontStyle: "italic", margin: "4px 0" }}>
                Chưa có provider bổ sung nào. Bấm &quot;Thêm Provider&quot; để thiết lập gateway dự phòng.
              </p>
            )}
          </section>

          {/* Model & Agent Matrix Section */}
          <section className="modern-card" aria-label="Thiết lập model & Call Profiles">
            <h3>Thiết lập model theo Agent & Fallback</h3>
            <div className="input-group-modern" style={{ marginTop: 0 }}>
              <label htmlFor="provider-main-model">Model chính (Default)</label>
              <div style={{ display: "flex", gap: 8, alignItems: "stretch" }}>
                <select
                  id="provider-main-model"
                  className="modern-select"
                  value={mainModel}
                  onChange={(event) => onModelFieldChange("main_model", event.target.value)}
                  disabled={formBusy}
                  style={{ flex: 1 }}
                >
                  <option value="">Chọn model chính</option>
                  {modelOptions.map((modelName) => (
                    <option key={`main-${modelName}`} value={modelName}>
                      {modelName}
                    </option>
                  ))}
                </select>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void onLoadModels()}
                  disabled={formBusy || modelsLoading || !aiSettings.base_url.trim()}
                  loading={modelsLoading}
                >
                  Tải model
                </Button>
              </div>
            </div>

            <div className="input-group-modern" style={{ marginTop: 16 }}>
              <label>Cấu hình Agent Call Site (Chính & Fallback Provider)</label>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {CALL_SITES.map((site) => {
                  const profile = aiSettings.narration_engine_v3.call_profiles[site.key] ?? {};
                  const currentModel = profile.model ?? "";
                  const currentProvId = profile.provider_id || (profile.backend === "copilot" ? "copilot" : "default");
                  const selectedFallbackProviders = profile.fallback_providers || [];
                  const options = getModelSelectOptions(
                    providerModels[currentProvId] || availableModels,
                    currentModel,
                  );

                  return (
                    <div
                      key={site.key}
                      style={{
                        padding: 10,
                        borderRadius: 6,
                        border: "1px solid var(--border-color, #2a2a2a)",
                        background: "var(--bg-card-sub, rgba(255, 255, 255, 0.02))",
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                        <span style={{ fontSize: 13, fontWeight: 600 }}>{site.label}</span>
                        <span style={{ fontSize: 11, color: "var(--text-muted)" }}>{site.hint}</span>
                      </div>

                      <div style={{ display: "grid", gridTemplateColumns: "1.2fr 1.5fr 1.5fr", gap: 10, alignItems: "center" }}>
                        {/* Provider Selector */}
                        <div>
                          <label style={{ fontSize: 11, color: "var(--text-muted)" }}>Provider chính</label>
                          <select
                            className="modern-select"
                            value={currentProvId}
                            onChange={(e) => onCallProfileProviderChange?.(site.key, e.target.value)}
                            disabled={formBusy}
                            style={{ width: "100%" }}
                          >
                            <option value="default">Mặc định ({providerName})</option>
                            <option value="copilot">Local Copilot</option>
                            {aiSettings.providers?.map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.name}
                              </option>
                            ))}
                          </select>
                        </div>

                        {/* Model Selector */}
                        <div>
                          <label style={{ fontSize: 11, color: "var(--text-muted)" }}>Model</label>
                          <select
                            className="modern-select"
                            value={currentModel}
                            onChange={(event) => onCallProfileModelChange(site.key, event.target.value)}
                            disabled={formBusy}
                            style={{ width: "100%" }}
                          >
                            <option value="">— Dùng Model chính —</option>
                            {options.map((modelName) => (
                              <option key={`${site.key}-${modelName}`} value={modelName}>
                                {modelName}
                              </option>
                            ))}
                          </select>
                        </div>

                        {/* Fallback Providers Multi-selector */}
                        <div>
                          <label style={{ fontSize: 11, color: "var(--text-muted)" }}>Fallback Gateway</label>
                          <select
                            className="modern-select"
                            value={selectedFallbackProviders[0] || ""}
                            onChange={(e) => {
                              const val = e.target.value;
                              onCallProfileFallbackProvidersChange?.(site.key, val ? [val] : []);
                            }}
                            disabled={formBusy}
                            style={{ width: "100%" }}
                          >
                            <option value="">— Tự động / Không fallback —</option>
                            <option value="copilot">Local Copilot</option>
                            <option value="default">Default Gateway ({providerName})</option>
                            {effectiveProviders
                              .filter((p) => p.id !== currentProvId)
                              .map((p) => (
                                <option key={`fb-${p.id}`} value={p.id}>
                                  {p.name}
                                </option>
                              ))}
                          </select>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </section>
        </div>

        <div className="modal-footer">
          <Button variant="ghost" onClick={onClose} disabled={formBusy}>
            Đóng
          </Button>
          <Button
            variant="primary"
            onClick={() => void onSaveAll()}
            disabled={aiSettingsLoading || aiSettingsSaving}
            loading={aiSettingsSaving}
            title="Lưu danh sách provider và model"
          >
            Lưu cài đặt AI
          </Button>
        </div>
      </div>
    </Modal>
  );
}

function getModelSelectOptions(models: string[], currentValue?: string | null) {
  const current = (currentValue ?? "").trim();
  const options = models.map((modelName) => String(modelName ?? "").trim()).filter(Boolean);
  if (!current || options.includes(current)) return options;
  return [current, ...options];
}
