import { Button, Modal } from "../../components/ui";
import {
  EMPTY_AI_SETTINGS,
  REVIEWER_CHAR_PRESETS,
  TRANSPORT_OVERRIDE_OPTIONS,
  clampReviewerMaxChars,
  describeDetectedTransport,
} from "./editorUtils";
import type { AIModelRoles, AISettings, AISettingsTestResult, MemoryRagSettings } from "./editorTypes";

type EditorAISettingsModalProps = {
  open: boolean;
  onClose: () => void;
  aiSettings: AISettings;
  availableModels: string[];
  aiSettingsLoading: boolean;
  aiSettingsSaving: boolean;
  aiSettingsTesting: boolean;
  aiTransportInfo: string | null;
  aiModelsStatus: string;
  aiModelsStatusTone: "neutral" | "success" | "error";
  aiConnecting: boolean;
  aiTestResult: AISettingsTestResult | null;
  aiSettingsSaveBlockReason: string | null;
  onFieldChange: <K extends "provider_name" | "base_url" | "api_key" | "transport_override" | "fallback_model" | "auto_fallback" | "reviewer_max_chars">(field: K, value: AISettings[K]) => void;
  onMemoryRagFieldChange: <K extends keyof MemoryRagSettings>(field: K, value: MemoryRagSettings[K]) => void;
  onModelFieldChange: (field: keyof AIModelRoles, value: string) => void;
  onConnectProvider: () => void;
  onSave: () => void;
  onTest: () => void;
};

export function EditorAISettingsModal({
  open,
  onClose,
  aiSettings,
  availableModels,
  aiSettingsLoading,
  aiSettingsSaving,
  aiSettingsTesting,
  aiTransportInfo,
  aiModelsStatus,
  aiModelsStatusTone,
  aiConnecting,
  aiTestResult,
  aiSettingsSaveBlockReason,
  onFieldChange,
  onMemoryRagFieldChange,
  onModelFieldChange,
  onConnectProvider,
  onSave,
  onTest,
}: EditorAISettingsModalProps) {
  function getModelSelectOptions(currentValue: string) {
    const normalizedCurrent = currentValue.trim();
    const baseOptions = availableModels.filter((modelName) => modelName.trim());
    if (!normalizedCurrent || baseOptions.includes(normalizedCurrent)) {
      return baseOptions;
    }
    return [normalizedCurrent, ...baseOptions];
  }

  function renderModelField(field: keyof AIModelRoles, label: string) {
    const currentValue = aiSettings.models[field];
    const optionList = getModelSelectOptions(currentValue);
    const selectDisabled =
      aiSettingsLoading || aiSettingsSaving || aiConnecting || optionList.length === 0;

    return (
      <div className="input-group-modern">
        <label htmlFor={`ai-model-${field}`}>{label}</label>
        <select
          id={`ai-model-${field}`}
          className="modern-select"
          value={optionList.length === 0 ? "" : currentValue}
          onChange={(event) => onModelFieldChange(field, event.target.value)}
          disabled={selectDisabled}
        >
          {optionList.length === 0 ? (
            <option value="">— Kết nối provider để chọn model —</option>
          ) : (
            <>
              {!currentValue.trim() ? <option value="">— Chọn model —</option> : null}
              {optionList.map((modelName) => (
                <option key={`${field}-${modelName}`} value={modelName}>
                  {modelName}
                </option>
              ))}
            </>
          )}
        </select>
      </div>
    );
  }

  function renderFallbackModelField() {
    const currentValue = aiSettings.fallback_model;
    const optionList = getModelSelectOptions(currentValue);
    const selectDisabled =
      aiSettingsLoading || aiSettingsSaving || aiConnecting || optionList.length === 0;

    return (
      <div className="input-group-modern">
        <label htmlFor="ai-fallback-model">Model dự phòng</label>
        <select
          id="ai-fallback-model"
          className="modern-select"
          value={optionList.length === 0 ? "" : currentValue}
          onChange={(event) => onFieldChange("fallback_model", event.target.value)}
          disabled={selectDisabled || !aiSettings.auto_fallback}
        >
          {optionList.length === 0 ? (
            <option value="">— Tùy chọn — kết nối để chọn —</option>
          ) : (
            <>
              {!currentValue.trim() ? <option value="">— Không dùng —</option> : null}
              {optionList.map((modelName) => (
                <option key={`fallback-${modelName}`} value={modelName}>
                  {modelName}
                </option>
              ))}
            </>
          )}
        </select>
      </div>
    );
  }


  function renderProviderField() {
    return (
      <div className="input-group-modern">
        <label htmlFor="ai-provider-name">Nhà cung cấp (Provider)</label>
        <select
          id="ai-provider-name"
          className="modern-select"
          value={aiSettings.provider_name || "openai_compatible"}
          onChange={(event) => {
            const val = event.target.value as AISettings["provider_name"];
            onFieldChange("provider_name", val);
            if (val === "ollama") {
              onFieldChange("base_url", "http://127.0.0.1:11434");
              onFieldChange("api_key", "");
            } else if (val === "openai_compatible" && aiSettings.base_url?.includes("11434")) {
              onFieldChange("base_url", "https://api.openai.com/v1");
            }
          }}
          disabled={aiSettingsLoading || aiSettingsSaving || aiConnecting}
        >
          <option value="openai_compatible">OpenAI Compatible (Cloud/Local proxy)</option>
          <option value="ollama">Ollama (Local)</option>
        </select>
        <p className="ai-settings-memory-hint">
          Chọn chuẩn API tương ứng với nguồn cung cấp model của bạn.
        </p>
      </div>
    );
  }

  function renderTransportOverrideField() {
    return (
      <div className="input-group-modern">
        <label htmlFor="ai-transport-override">Kiểu kết nối</label>
        <select
          id="ai-transport-override"
          className="modern-select"
          value={aiSettings.transport_override}
          onChange={(event) => onFieldChange("transport_override", event.target.value)}
          disabled={aiSettingsLoading || aiSettingsSaving || aiConnecting}
        >
          {TRANSPORT_OVERRIDE_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <p className="ai-settings-memory-hint">
          Để Auto nếu chưa chắc. Chỉ đổi khi provider cần kiểu riêng.
        </p>
      </div>
    );
  }

  function renderMemoryRagField() {
    const memoryRag = aiSettings.memory_rag;
    return (
      <div className="ai-memory-rag-panel">
        <div className="ai-memory-rag-row">
          <div className="input-group-modern ai-memory-rag-topk">
            <label htmlFor="ai-memory-rag-topk">Số context lấy lại</label>
            <input
              id="ai-memory-rag-topk"
              type="number"
              min={1}
              max={12}
              value={memoryRag.top_k}
              onChange={(event) =>
                onMemoryRagFieldChange(
                  "top_k",
                  Math.min(12, Math.max(1, parseInt(event.target.value || "5", 10))),
                )
              }
              disabled={aiSettingsLoading || aiSettingsSaving}
            />
            <p className="ai-settings-memory-hint">
              Số đoạn context RAG truy xuất mỗi frame (1–12).
            </p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="ai-settings-popup"
      ariaLabelledBy="ai-settings-title"
    >
      <div className="modal-header">
        <div>
          <p className="section-label">AI</p>
          <h2 id="ai-settings-title">Cài đặt model</h2>
        </div>
        <button
          type="button"
          className="close-btn modal-close"
          onClick={onClose}
          aria-label="Đóng hộp thoại"
          disabled={aiSettingsSaving || aiSettingsTesting || aiConnecting}
        >
          &times;
        </button>
      </div>

      <div className="modal-body ai-settings-body">
        <section className="ai-settings-mode-group">
          <div className="ai-settings-mode-header">
            <p className="section-label">Cốt lõi</p>
            <h3>Kết nối và model</h3>
            <p>Chỉ giữ các mục AI thật sự cần cho editor.</p>
          </div>

          <section className="settings-section-card">
            <div className="settings-section-head">
              <div>
                <h3>Kết nối</h3>
                <p>
                  Nhập URL, khóa API, rồi bấm <strong>Kết nối</strong>.
                </p>
              </div>
            </div>
            <div className="ai-settings-grid">
              {renderProviderField()}
              {renderTransportOverrideField()}
            </div>
            <div className="ai-settings-url-row">
              <div className="input-group-modern">
                <label htmlFor="ai-base-url">Base URL</label>
                <input
                  id="ai-base-url"
                  value={aiSettings.base_url}
                  onChange={(event) => onFieldChange("base_url", event.target.value)}
                  placeholder="https://api.openai.com/v1"
                  disabled={aiSettingsLoading || aiSettingsSaving || aiConnecting}
                />
              </div>
              <Button
                type="button"
                variant="primary"
                onClick={onConnectProvider}
                disabled={
                  aiSettingsLoading ||
                  aiSettingsSaving ||
                  aiConnecting ||
                  !(aiSettings.base_url ?? "").trim()
                }
                loading={aiConnecting}
              >
                Kết nối
              </Button>
            </div>
            {aiTransportInfo ? (
              <p className="ai-settings-memory-hint">
                Đang dùng: <strong>{aiTransportInfo}</strong>
              </p>
            ) : null}
            <div className="input-group-modern">
              <label htmlFor="ai-api-key">API key</label>
              <input
                id="ai-api-key"
                type="password"
                value={aiSettings.api_key}
                onChange={(event) => onFieldChange("api_key", event.target.value)}
                placeholder="Nhập khóa API nếu nhà cung cấp yêu cầu"
                disabled={aiSettingsLoading || aiSettingsSaving || aiConnecting}
              />
            </div>
            <div className="ai-settings-fallback-row">{renderFallbackModelField()}</div>
            <label className="checkbox-line">
              <input
                type="checkbox"
                checked={aiSettings.auto_fallback}
                onChange={(event) => onFieldChange("auto_fallback", event.target.checked)}
                disabled={aiSettingsLoading || aiSettingsSaving}
              />
              <span>Tự động dùng model dự phòng khi model chính lỗi</span>
            </label>
          </section>

          <section className="settings-section-card">
            <div className="settings-section-head">
              <div>
                <h3>Model</h3>
                <p>Chọn model chính. Crop model nằm trong phần tùy chọn.</p>
              </div>
            </div>

            <p className={`ai-settings-status ${aiModelsStatusTone}`}>{aiModelsStatus}</p>
            <div className="ai-settings-grid ai-settings-grid--single">
              {renderModelField("main_model", "Model chính")}
            </div>
          </section>

          <section className="settings-section-card">
            <div className="settings-section-head">
              <div>
                <h3>Memory / RAG</h3>
                <p>Context dài hạn cho AI khi xử lý truyện.</p>
              </div>
            </div>
            {renderMemoryRagField()}
          </section>
        </section>

        <section className="ai-settings-mode-group ai-settings-mode-group--advanced">
          <div className="ai-settings-mode-header">
            <p className="section-label">Tùy chọn</p>
            <h3>Crop và đầu ra</h3>
          <p>Chỉnh khi cần kiểm soát crop hoặc gợi ý độ dài lời bình.</p>
          </div>

          <section className="settings-section-card">
            <div className="settings-section-head">
              <div>
                <h3>Đầu ra</h3>
                <p>Model crop và gợi ý độ dài lời bình hiển thị trong editor.</p>
              </div>
            </div>

            <div className="ai-settings-grid ai-settings-grid--single">
              {renderModelField("crop_model", "Model crop")}
            </div>
            <div style={{ marginTop: "1.25rem", maxWidth: "min(100%, 28rem)" }}>
              <span className="input-label" style={{ display: "block", marginBottom: 8 }}>
                Gợi ý độ dài lời bình
              </span>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 12,
                  flexWrap: "wrap",
                }}
              >
                <input
                  type="range"
                  min={20}
                  max={600}
                  step={5}
                  aria-label="Kéo để chọn gợi ý độ dài lời bình"
                  style={{
                    flex: "1 1 200px",
                    minWidth: 160,
                    maxWidth: "100%",
                    cursor: aiSettingsLoading || aiSettingsSaving ? "not-allowed" : "pointer",
                  }}
                  value={aiSettings.reviewer_max_chars}
                  onChange={(event) =>
                    onFieldChange("reviewer_max_chars", clampReviewerMaxChars(parseInt(event.target.value, 10)))
                  }
                  disabled={aiSettingsLoading || aiSettingsSaving}
                />
                <span
                  style={{
                    fontVariantNumeric: "tabular-nums",
                    fontWeight: 600,
                    minWidth: "5.5rem",
                    color: "var(--text-primary)",
                  }}
                >
                  {aiSettings.reviewer_max_chars} ký tự
                </span>
              </div>
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: 8,
                  marginTop: 10,
                  alignItems: "center",
                }}
              >
                <span style={{ fontSize: "var(--text-sm)", color: "var(--text-tertiary)" }}>Chọn nhanh:</span>
                {REVIEWER_CHAR_PRESETS.map((n) => (
                  <Button
                    key={n}
                    type="button"
                    size="sm"
                    variant={aiSettings.reviewer_max_chars === n ? "primary" : "secondary"}
                    disabled={aiSettingsLoading || aiSettingsSaving}
                    onClick={() => onFieldChange("reviewer_max_chars", n)}
                  >
                    {n}
                  </Button>
                ))}
              </div>
              <p
                style={{
                  marginTop: 10,
                  fontSize: "var(--text-sm)",
                  color: "var(--text-secondary)",
                  lineHeight: 1.45,
                }}
              >
                Đây chỉ là gợi ý để model viết gọn, app không cắt cụt câu theo số này.
              </p>
            </div>
          </section>
        </section>

        {aiTestResult && (
          <section className="settings-section-card">
            <div className="settings-section-head">
              <div>
                <h3>Kết quả kiểm tra</h3>
                <p>Kiểm tra nhanh với cấu hình hiện tại.</p>
              </div>
            </div>
            {aiTestResult.transport_profile_label || aiTestResult.transport_profile_note ? (
              <p className="ai-settings-memory-hint">
                Kiểu proxy đã test: <strong>{describeDetectedTransport(
                  aiTestResult.transport_profile,
                  aiTestResult.transport_profile_label,
                  aiTestResult.transport_profile_note,
                ) || "Không rõ"}</strong>
              </p>
            ) : null}
            <div className="ai-test-grid">
              <div className={`ai-test-card ${aiTestResult.connection.ok ? "ok" : "fail"}`}>
                <strong>Kết nối</strong>
                <span>{aiTestResult.connection.message}</span>
              </div>
              <div className={`ai-test-card ${aiTestResult?.roles?.main_model?.ok ? "ok" : "fail"}`}>
                <strong>Model chính</strong>
                <span>{aiTestResult?.roles?.main_model?.model || "Chưa chọn model"}</span>
                <p>{aiTestResult?.roles?.main_model?.message}</p>
              </div>
              <div className={`ai-test-card ${aiTestResult?.roles?.crop_model?.ok ? "ok" : "fail"}`}>
                <strong>Model crop</strong>
                <span>{aiTestResult?.roles?.crop_model?.model || "Chưa chọn model"}</span>
                <p>{aiTestResult?.roles?.crop_model?.message}</p>
              </div>
            </div>
          </section>
        )}

        {aiSettingsSaveBlockReason && !aiSettingsLoading && (
          <p className="ai-settings-save-guard">{aiSettingsSaveBlockReason}</p>
        )}

        <div className="modal-footer">
          <Button
            variant="ghost"
            onClick={onClose}
            disabled={aiSettingsSaving || aiSettingsTesting || aiConnecting}
          >
            Hủy
          </Button>
          <Button
            variant="secondary"
            onClick={onTest}
            disabled={aiSettingsLoading || aiSettingsSaving || aiSettingsTesting || aiConnecting}
            loading={aiSettingsTesting}
          >
            Kiểm tra kết nối
          </Button>
          <Button
            variant="primary"
            onClick={onSave}
            disabled={
              aiSettingsLoading ||
              aiSettingsSaving ||
              aiSettingsTesting ||
              aiConnecting ||
              Boolean(aiSettingsSaveBlockReason)
            }
            loading={aiSettingsSaving}
            title={aiSettingsSaveBlockReason || "Lưu cài đặt AI"}
          >
            Lưu
          </Button>
        </div>
      </div>
    </Modal>
  );
}
