import { Button, Modal } from "../../components/ui";
import type { AIModelRoles, AISettings, CopilotAccount } from "./editorTypes";

/**
 * AI Settings modal — streaming-pipeline edition.
 *
 * The narration pipeline now runs entirely on the Copilot browser pool
 * (Vision / Summary / Writer rotate through accounts), so the legacy
 * "Connection / Model / Memory-RAG / Reviewer length" sections from the
 * OpenAI-Compatible era no longer shape pipeline behaviour. They have
 * been removed; this modal exposes only the two surfaces that still
 * affect runtime:
 *
 * - **Tài khoản Copilot**: list of accounts the streaming pipeline
 *   round-robins across the 3 pools.
 * - **Model crop**: the model the standalone Crop tool uses; kept here
 *   because that tool still talks to an OpenAI-compatible endpoint.
 */
type EditorAISettingsModalProps = {
  open: boolean;
  onClose: () => void;
  aiSettings: AISettings;
  availableModels: string[];
  aiSettingsLoading: boolean;
  aiSettingsSaving: boolean;
  onModelFieldChange: (field: keyof AIModelRoles, value: string) => void;
  onSave: () => void;
  copilotAccounts: CopilotAccount[];
  copilotAccountsLoading: boolean;
  copilotAccountsSaving: boolean;
  onAddCopilotAccount: () => void;
  onUpdateCopilotAccount: (
    id: string,
    patch: Partial<Pick<CopilotAccount, "label" | "email" | "password">>,
  ) => void;
  onRemoveCopilotAccount: (id: string) => void;
  onSaveCopilotAccounts: () => void;
};

export function EditorAISettingsModal({
  open,
  onClose,
  aiSettings,
  availableModels,
  aiSettingsLoading,
  aiSettingsSaving,
  onModelFieldChange,
  onSave,
  copilotAccounts,
  copilotAccountsLoading,
  copilotAccountsSaving,
  onAddCopilotAccount,
  onUpdateCopilotAccount,
  onRemoveCopilotAccount,
  onSaveCopilotAccounts,
}: EditorAISettingsModalProps) {
  function getModelSelectOptions(currentValue: string) {
    const normalizedCurrent = currentValue.trim();
    const baseOptions = availableModels.filter((modelName) => modelName.trim());
    if (!normalizedCurrent || baseOptions.includes(normalizedCurrent)) {
      return baseOptions;
    }
    return [normalizedCurrent, ...baseOptions];
  }

  function renderCropModelField() {
    const currentValue = aiSettings.models.crop_model;
    const optionList = getModelSelectOptions(currentValue);
    const selectDisabled = aiSettingsLoading || aiSettingsSaving;

    return (
      <div className="input-group-modern">
        <label htmlFor="ai-model-crop_model">Model crop</label>
        <select
          id="ai-model-crop_model"
          className="modern-select"
          value={optionList.length === 0 ? "" : currentValue}
          onChange={(event) => onModelFieldChange("crop_model", event.target.value)}
          disabled={selectDisabled}
        >
          {optionList.length === 0 ? (
            <option value="">— Nhập tay nếu provider crop chưa kết nối —</option>
          ) : (
            <>
              {!currentValue.trim() ? <option value="">— Chọn model —</option> : null}
              {optionList.map((modelName) => (
                <option key={`crop-${modelName}`} value={modelName}>
                  {modelName}
                </option>
              ))}
            </>
          )}
        </select>
        <p className="ai-settings-memory-hint">
          Chỉ ảnh hưởng tới Crop tool độc lập. Pipeline narration không dùng
          model này — nó chạy qua tài khoản Copilot bên dưới.
        </p>
      </div>
    );
  }

  function renderCopilotAccounts() {
    const formDisabled = copilotAccountsLoading || copilotAccountsSaving;
    return (
      <div className="copilot-accounts-panel">
        <p className="ai-settings-memory-hint">
          Pipeline streaming dùng các tài khoản Copilot này luân phiên cho 3 pool
          (Vision / Summary / Writer). Có 1 tài khoản: cả 3 pool dùng chung. Có
          nhiều tài khoản: phân phối round-robin để tránh rate-limit chung.
          Email/mật khẩu để trống cũng được — lần đầu pool sẽ mở browser cho bạn
          đăng nhập tay rồi cookie được lưu lại.
        </p>

        {copilotAccounts.length === 0 ? (
          <div className="copilot-accounts-empty">
            <p>Chưa có tài khoản nào. Thêm ít nhất 1 tài khoản để chạy pipeline.</p>
          </div>
        ) : (
          <ul className="copilot-accounts-list">
            {copilotAccounts.map((account, index) => (
              <li key={account.id} className="copilot-account-row">
                <div className="copilot-account-row__head">
                  <span className="copilot-account-row__index">#{index + 1}</span>
                  <input
                    type="text"
                    aria-label={`Nhãn tài khoản ${index + 1}`}
                    placeholder="Nhãn (vd: Account chính)"
                    value={account.label}
                    onChange={(event) =>
                      onUpdateCopilotAccount(account.id, { label: event.target.value })
                    }
                    disabled={formDisabled}
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => onRemoveCopilotAccount(account.id)}
                    disabled={formDisabled}
                  >
                    Xoá
                  </Button>
                </div>
                <div className="copilot-account-row__fields">
                  <div className="input-group-modern">
                    <label htmlFor={`copilot-email-${account.id}`}>Email</label>
                    <input
                      id={`copilot-email-${account.id}`}
                      type="email"
                      placeholder="user@outlook.com"
                      autoComplete="off"
                      value={account.email}
                      onChange={(event) =>
                        onUpdateCopilotAccount(account.id, { email: event.target.value })
                      }
                      disabled={formDisabled}
                    />
                  </div>
                  <div className="input-group-modern">
                    <label htmlFor={`copilot-password-${account.id}`}>
                      Mật khẩu
                      {account.has_password && !account.password ? (
                        <span className="copilot-account-row__hint">
                          {" "}(đã lưu — để trống nếu không đổi)
                        </span>
                      ) : null}
                    </label>
                    <input
                      id={`copilot-password-${account.id}`}
                      type="password"
                      placeholder={
                        account.has_password
                          ? "•••••••• (đã lưu)"
                          : "Để trống nếu muốn đăng nhập thủ công"
                      }
                      autoComplete="new-password"
                      value={account.password}
                      onChange={(event) =>
                        onUpdateCopilotAccount(account.id, { password: event.target.value })
                      }
                      disabled={formDisabled}
                    />
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}

        <div className="copilot-accounts-actions">
          <Button
            type="button"
            variant="secondary"
            onClick={onAddCopilotAccount}
            disabled={formDisabled}
          >
            + Thêm tài khoản
          </Button>
          <Button
            type="button"
            variant="primary"
            onClick={onSaveCopilotAccounts}
            disabled={formDisabled || copilotAccounts.length === 0}
            loading={copilotAccountsSaving}
          >
            Lưu tài khoản
          </Button>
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
          <h2 id="ai-settings-title">Cài đặt AI</h2>
        </div>
        <button
          type="button"
          className="close-btn modal-close"
          onClick={onClose}
          aria-label="Đóng hộp thoại"
          disabled={aiSettingsSaving || copilotAccountsSaving}
        >
          &times;
        </button>
      </div>

      <div className="modal-body ai-settings-body">
        <section className="settings-section-card">
          <div className="settings-section-head">
            <div>
              <h3>Tài khoản Copilot</h3>
              <p>
                Danh sách tài khoản dùng cho streaming pipeline (Vision /
                Summary / Writer). Lưu riêng với cài đặt model.
              </p>
            </div>
          </div>
          {renderCopilotAccounts()}
        </section>

        <section className="settings-section-card">
          <div className="settings-section-head">
            <div>
              <h3>Crop tool</h3>
              <p>Chỉ ảnh hưởng tool crop độc lập trong editor.</p>
            </div>
          </div>
          {renderCropModelField()}
        </section>

        <div className="modal-footer">
          <Button
            variant="ghost"
            onClick={onClose}
            disabled={aiSettingsSaving || copilotAccountsSaving}
          >
            Đóng
          </Button>
          <Button
            variant="primary"
            onClick={onSave}
            disabled={aiSettingsLoading || aiSettingsSaving}
            loading={aiSettingsSaving}
            title="Lưu cài đặt model crop"
          >
            Lưu
          </Button>
        </div>
      </div>
    </Modal>
  );
}
