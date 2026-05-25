import { useEffect, useMemo, useState } from "react";

import { Button, Modal } from "../../components/ui";
import { fetchJson } from "../../api/client";
import type { AIModelRoles, AISettings, ApiResponse, CopilotAccount } from "./editorTypes";

type NarrationStyleResponse = {
  narrator_style: string;
  genre: string;
  narration_mode: string;
  critic_enabled: boolean;
  allowed_narrator_styles: string[];
  allowed_genres: string[];
  allowed_narration_modes: string[];
};

const STYLE_LABELS: Record<string, { label: string; sample: string }> = {
  "": {
    label: "Mặc định (theo prompt gốc)",
    sample: "Hắn dừng lại trước cánh cửa, ánh đèn vàng vọt phủ lên bóng người đứng ngoài.",
  },
  cinematic_dark: {
    label: "Cinematic Dark — phim noir lạnh",
    sample: "Bóng hắn đổ dài trên hành lang vắng, chỉ còn tiếng giày khô khốc.",
  },
  dramatic_recap: {
    label: "Dramatic Recap — kênh review YouTube",
    sample: "Đỉnh điểm, hắn vung kiếm, cả tòa tháp chao đảo theo từng nhịp.",
  },
  cold_observer: {
    label: "Cold Observer — quan sát lạnh, ngắn gọn",
    sample: "Hắn dừng lại ở cửa. Ánh đèn neon vẫn nhấp nháy đều.",
  },
  epic_battle: {
    label: "Epic Battle — chiến đấu hoành tráng",
    sample: "Hắn lao thẳng, kiếm bùng lửa lam, xé toạc cả tầng không.",
  },
};

const GENRE_LABELS: Record<string, string> = {
  "": "Không cố định (model tự đoán)",
  action: "Action — tốc độ, va chạm",
  drama: "Drama — cảm xúc, nội tâm",
  comedy: "Comedy — nhịp lỏng, hài",
  horror: "Horror — ám ảnh, im lặng",
  slice_of_life: "Slice of life — đời thường",
  battle: "Battle — chiến đấu liên tục",
  psychological: "Psychological — tâm lý, suy tư",
};

const MODE_LABELS: Record<string, string> = {
  scene_beat: "Scene-beat (gộp 3–5 khung thành 1 beat)",
  per_frame: "Per-frame (mỗi khung 1 câu — cũ)",
};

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
  const [styleState, setStyleState] = useState<NarrationStyleResponse | null>(null);
  const [styleLoading, setStyleLoading] = useState(false);
  const [styleSaving, setStyleSaving] = useState(false);
  const [styleError, setStyleError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setStyleLoading(true);
    setStyleError(null);
    fetchJson<ApiResponse<NarrationStyleResponse>>("/settings/narration-style")
      .then((resp) => {
        if (cancelled) return;
        if (resp.ok) {
          setStyleState(resp.data);
        } else {
          setStyleError(resp.error || "Không tải được narration_style.");
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setStyleError(err instanceof Error ? err.message : String(err));
        }
      })
      .finally(() => {
        if (!cancelled) setStyleLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  const styleSample = useMemo(() => {
    const id = styleState?.narrator_style ?? "";
    return STYLE_LABELS[id]?.sample ?? STYLE_LABELS[""].sample;
  }, [styleState?.narrator_style]);

  function patchStyle(patch: Partial<NarrationStyleResponse>) {
    setStyleState((prev) => (prev ? { ...prev, ...patch } : prev));
  }

  async function handleSaveNarrationStyle() {
    if (!styleState) return;
    setStyleSaving(true);
    setStyleError(null);
    try {
      const resp = await fetchJson<ApiResponse<NarrationStyleResponse>>(
        "/settings/narration-style",
        {
          method: "POST",
          body: JSON.stringify({
            narrator_style: styleState.narrator_style,
            genre: styleState.genre,
            narration_mode: styleState.narration_mode,
            critic_enabled: styleState.critic_enabled,
          }),
        },
      );
      if (!resp.ok) {
        setStyleError(resp.error || "Lưu narration_style thất bại.");
      }
    } catch (err) {
      setStyleError(err instanceof Error ? err.message : String(err));
    } finally {
      setStyleSaving(false);
    }
  }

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
              <h3>Phong cách kể chuyện</h3>
              <p>
                Pool_W dùng preset bên dưới để chọn giọng kể; genre nudge mật độ
                lời (action sẽ thưa hơn drama). Đổi xong nhớ bấm "Lưu phong cách".
              </p>
            </div>
          </div>
          {styleLoading || !styleState ? (
            <p className="ai-settings-memory-hint">Đang tải…</p>
          ) : (
            <div className="narration-style-panel">
              <div className="input-group-modern">
                <label htmlFor="narration-style-preset">Giọng kể (narrator_style)</label>
                <select
                  id="narration-style-preset"
                  className="modern-select"
                  value={styleState.narrator_style}
                  onChange={(e) => patchStyle({ narrator_style: e.target.value })}
                  disabled={styleSaving}
                >
                  {styleState.allowed_narrator_styles.map((id) => (
                    <option key={`style-${id || "default"}`} value={id}>
                      {STYLE_LABELS[id]?.label ?? id}
                    </option>
                  ))}
                </select>
                <p className="ai-settings-memory-hint">Ví dụ: {styleSample}</p>
              </div>

              <div className="input-group-modern">
                <label htmlFor="narration-genre">Genre</label>
                <select
                  id="narration-genre"
                  className="modern-select"
                  value={styleState.genre}
                  onChange={(e) => patchStyle({ genre: e.target.value })}
                  disabled={styleSaving}
                >
                  {styleState.allowed_genres.map((id) => (
                    <option key={`genre-${id || "auto"}`} value={id}>
                      {GENRE_LABELS[id] ?? id}
                    </option>
                  ))}
                </select>
              </div>

              <div className="input-group-modern">
                <label htmlFor="narration-mode">Chế độ narration</label>
                <select
                  id="narration-mode"
                  className="modern-select"
                  value={styleState.narration_mode}
                  onChange={(e) => patchStyle({ narration_mode: e.target.value })}
                  disabled={styleSaving}
                >
                  {styleState.allowed_narration_modes.map((id) => (
                    <option key={`mode-${id}`} value={id}>
                      {MODE_LABELS[id] ?? id}
                    </option>
                  ))}
                </select>
              </div>

              <label className="ai-settings-checkbox">
                <input
                  type="checkbox"
                  checked={styleState.critic_enabled}
                  onChange={(e) => patchStyle({ critic_enabled: e.target.checked })}
                  disabled={styleSaving}
                />
                <span>Bật Narrative Critic (Pool_C review &amp; rewrite frame yếu)</span>
              </label>

              {styleError ? (
                <p className="ai-settings-memory-hint" style={{ color: "var(--error)" }}>
                  {styleError}
                </p>
              ) : null}

              <div className="copilot-accounts-actions">
                <Button
                  type="button"
                  variant="primary"
                  onClick={() => void handleSaveNarrationStyle()}
                  disabled={styleSaving}
                  loading={styleSaving}
                >
                  Lưu phong cách
                </Button>
              </div>
            </div>
          )}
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
