import { useEffect } from "react";
import { X } from "@phosphor-icons/react";

import { Button, Modal, iconSize, iconWeight } from "../../components/ui";
import type {
  AIModelRoles,
  AISettings,
  CopilotAccount,
  NarrationCallSite,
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
  onCallProfileModelChange: (site: NarrationCallSite, model: string) => void;
  onLoadModels: () => Promise<void>;
  onSaveAll: () => Promise<void>;
  copilotAccounts?: CopilotAccount[];
  copilotAccountsLoading?: boolean;
  copilotAccountsSaving?: boolean;
  onAddCopilotAccount?: () => void;
  onUpdateCopilotAccount?: (
    id: string,
    patch: Partial<Pick<CopilotAccount, "label" | "email" | "password">>,
  ) => void;
  onRemoveCopilotAccount?: (id: string) => void;
};

const CALL_SITES: { key: NarrationCallSite; label: string; hint: string }[] = [
  {
    key: "vision",
    label: "Vision Agent",
    hint: "Phân tích ảnh, nhận diện nhân vật, ánh xạ OCR.",
  },
  {
    key: "writer",
    label: "Writer Agent",
    hint: "Viết lời dẫn từ dữ kiện Vision và bối cảnh truyện.",
  },
];

export function EditorAISettingsModal({
  open,
  onClose,
  aiSettings,
  availableModels,
  aiSettingsLoading,
  aiSettingsSaving,
  modelsLoading,
  engineMode,
  onEngineModeChange,
  onProviderFieldChange,
  onModelFieldChange,
  onCallProfileModelChange,
  onLoadModels,
  onSaveAll,
  copilotAccountsSaving = false,
}: EditorAISettingsModalProps) {
  useEffect(() => {
    if (open && engineMode !== "provider") {
      onEngineModeChange("provider");
    }
  }, [engineMode, onEngineModeChange, open]);

  const formBusy = aiSettingsLoading || aiSettingsSaving || copilotAccountsSaving;
  const providerName = aiSettings.provider_name || "OpenAI Compatible";
  const mainModel = aiSettings.models.main_model || "";
  const modelOptions = getModelSelectOptions(availableModels, mainModel);

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="ai-settings-popup"
      ariaLabelledBy="ai-settings-title"
    >
      <div className="modal-header">
        <div>
          <p className="section-label">AI Provider</p>
          <h2 id="ai-settings-title">Cài đặt Provider & Model</h2>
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
          <section className="modern-card" aria-label="Provider OpenAI-compatible">
            <h3>Provider</h3>
            <p className="ai-settings-memory-hint">
              Cấu hình endpoint OpenAI-compatible dùng cho Vision và Writer. Copilot,
              Crop Tool và Phong cách đã được bỏ khỏi màn này để tránh nhầm luồng.
            </p>

            <div className="input-group-modern">
              <label htmlFor="provider-name">Tên provider</label>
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
          </section>

          <section className="modern-card" aria-label="Thiết lập model">
            <h3>Thiết lập model</h3>
            <div className="input-group-modern" style={{ marginTop: 0 }}>
              <label htmlFor="provider-main-model">Model chính</label>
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
              <p className="ai-settings-memory-hint">
                Model mặc định. Nếu model theo Agent để trống, backend dùng model này.
              </p>
            </div>

            <div className="input-group-modern" style={{ marginTop: 24 }}>
              <label>Model theo Agent</label>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                {CALL_SITES.map((site) => {
                  const currentModel = aiSettings.narration_engine_v3.call_profiles[site.key]?.model ?? "";
                  const options = getModelSelectOptions(availableModels, currentModel);
                  const id = `provider-callsite-${site.key}`;
                  return (
                    <div key={site.key}>
                      <label htmlFor={id} style={{ fontSize: 13, fontWeight: 500 }}>
                        {site.label}
                      </label>
                      <select
                        id={id}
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
                      <p className="ai-settings-memory-hint" style={{ fontSize: 11, marginTop: 4 }}>
                        {site.hint}
                      </p>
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
            disabled={aiSettingsLoading || aiSettingsSaving || copilotAccountsSaving}
            loading={aiSettingsSaving || copilotAccountsSaving}
            title="Lưu provider và model"
          >
            Lưu provider + model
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
