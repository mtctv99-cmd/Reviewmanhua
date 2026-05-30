import { useEffect, useMemo, useState } from "react";
import { X } from "@phosphor-icons/react";

import { Button, Modal, iconSize, iconWeight } from "../../components/ui";
import { fetchJson } from "../../api/client";
import type {
  AIModelRoles,
  AISettings,
  ApiResponse,
  CopilotAccount,
  NarrationCallSite,
} from "./editorTypes";
import type { EngineMode } from "./useEditorAISettings";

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
    label: "Cinematic Dark · phim noir lạnh",
    sample: "Bóng hắn đổ dài trên hành lang vắng, chỉ còn tiếng giày khô khốc.",
  },
  dramatic_recap: {
    label: "Dramatic Recap · kênh review YouTube",
    sample: "Đỉnh điểm, hắn vung kiếm, cả tòa tháp chao đảo theo từng nhịp.",
  },
  cold_observer: {
    label: "Cold Observer · quan sát lạnh, ngắn gọn",
    sample: "Hắn dừng lại ở cửa. Ánh đèn neon vẫn nhấp nháy đều.",
  },
  epic_battle: {
    label: "Epic Battle · chiến đấu hoành tráng",
    sample: "Hắn lao thẳng, kiếm bùng lửa lam, xé toạc cả tầng không.",
  },
};

const GENRE_LABELS: Record<string, string> = {
  "": "Không cố định (model tự đoán)",
  action: "Action · tốc độ, va chạm",
  drama: "Drama · cảm xúc, nội tâm",
  comedy: "Comedy · nhịp lỏng, hài",
  horror: "Horror · ám ảnh, im lặng",
  slice_of_life: "Slice of life · đời thường",
  battle: "Battle · chiến đấu liên tục",
  psychological: "Psychological · tâm lý, suy tư",
};

const MODE_LABELS: Record<string, string> = {
  scene_beat: "Scene-beat (gộp 3-5 khung thành 1 beat)",
  per_frame: "Per-frame (mỗi khung 1 câu, cũ)",
};

type TabKey = "engine" | "provider" | "copilot" | "style" | "crop";

const TABS: { key: TabKey; label: string }[] = [
  { key: "engine", label: "Engine" },
  { key: "provider", label: "Provider" },
  { key: "copilot", label: "Copilot" },
  { key: "style", label: "Phong cách" },
  { key: "crop", label: "Crop" },
];

/**
 * AI Settings modal — Narration Engine v3 edition.
 *
 * Sidebar tabs split the surface into 5 focused panels so the modal stays
 * shallow and the user always knows what each section saves:
 *
 * - Engine: copilot vs provider as primary backend (top-level engine_mode).
 * - Provider: base_url / api_key / load models / role-to-model mapping.
 * - Copilot: account list (round-robin pool, vision tool default backend).
 * - Phong cách: narrator_style / genre / narration_mode / critic toggle.
 * - Crop: standalone Crop tool's model — kept separate because it does NOT
 *   feed into the narration agent.
 *
 * Footer has one primary "Lưu tất cả" button that batches AI settings +
 * Copilot accounts saves in parallel. Style has its own Save inside the
 * tab because it goes to a different endpoint with a different payload.
 */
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
  copilotAccounts: CopilotAccount[];
  copilotAccountsLoading: boolean;
  copilotAccountsSaving: boolean;
  onAddCopilotAccount: () => void;
  onUpdateCopilotAccount: (
    id: string,
    patch: Partial<Pick<CopilotAccount, "label" | "email" | "password">>,
  ) => void;
  onRemoveCopilotAccount: (id: string) => void;
};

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
  copilotAccounts,
  copilotAccountsLoading,
  copilotAccountsSaving,
  onAddCopilotAccount,
  onUpdateCopilotAccount,
  onRemoveCopilotAccount,
}: EditorAISettingsModalProps) {
  const [activeTab, setActiveTab] = useState<TabKey>("engine");

  // Narration style is fetched + saved through its own endpoint. Keeping it
  // local to the modal avoids bloating the global AI settings hook.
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

  const formBusy = aiSettingsLoading || aiSettingsSaving || copilotAccountsSaving;

  function renderEngineTab() {
    return (
      <div>
        <h3>Engine mode</h3>
        <p className="ai-settings-memory-hint">
          Quyết định backend mặc định cho VisionTool. Các call site khác
          (writer, critic, repair) luôn dùng provider OpenAI-compatible.
        </p>
        <div className="engine-mode-list">
          <label
            className="engine-mode-card"
            data-selected={engineMode === "copilot"}
          >
            <input
              type="radio"
              name="engine-mode"
              checked={engineMode === "copilot"}
              onChange={() => onEngineModeChange("copilot")}
              disabled={formBusy}
            />
            <div className="engine-mode-card-body">
              <span className="engine-mode-card-title">
                Copilot Vision (khuyến nghị)
              </span>
              <span className="engine-mode-card-desc">
                Vision: Copilot · 5 ảnh/lần, đọc bảng tên tốt, miễn phí.
                Writer/Critic/Repair: Provider.
              </span>
              <div className="engine-mode-card-meta">
                <span>Tốt cho dự án dài</span>
                <span>Cần ít nhất 1 tài khoản Copilot</span>
              </div>
            </div>
          </label>

          <label
            className="engine-mode-card"
            data-selected={engineMode === "provider"}
          >
            <input
              type="radio"
              name="engine-mode"
              checked={engineMode === "provider"}
              onChange={() => onEngineModeChange("provider")}
              disabled={formBusy}
            />
            <div className="engine-mode-card-body">
              <span className="engine-mode-card-title">Provider only</span>
              <span className="engine-mode-card-desc">
                Mọi call (vision + text + critic) đi qua provider OpenAI-compatible.
                Copilot dùng làm fallback khi 429.
              </span>
              <div className="engine-mode-card-meta">
                <span>Cần API key + model hỗ trợ vision</span>
                <span>Tốc độ đều, có thể tốn quota</span>
              </div>
            </div>
          </label>
        </div>
      </div>
    );
  }

  function renderProviderTab() {
    const optionList = getModelSelectOptions(aiSettings.models.main_model);
    return (
      <div>
        <h3>Provider OpenAI-compatible</h3>
        <p className="ai-settings-memory-hint">
          Endpoint backend cho writer / critic / repair (và vision nếu Engine
          mode = Provider). Phải hỗ trợ chat/completions + vision input.
        </p>

        <div className="input-group-modern">
          <label htmlFor="provider-base-url">Base URL</label>
          <input
            id="provider-base-url"
            type="url"
            placeholder="http://localhost:20128/v1"
            value={aiSettings.base_url}
            onChange={(e) => onProviderFieldChange("base_url", e.target.value)}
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
            onChange={(e) => onProviderFieldChange("api_key", e.target.value)}
            disabled={formBusy}
            autoComplete="new-password"
          />
        </div>

        <div className="input-group-modern">
          <label htmlFor="provider-main-model">Model chính (writer/critic)</label>
          <div style={{ display: "flex", gap: 8, alignItems: "stretch" }}>
            <select
              id="provider-main-model"
              className="modern-select"
              value={optionList.length === 0 ? "" : aiSettings.models.main_model}
              onChange={(e) => onModelFieldChange("main_model", e.target.value)}
              disabled={formBusy || optionList.length === 0}
              style={{ flex: 1 }}
            >
              {optionList.length === 0 ? (
                <option value="">Bấm "Tải model" để lấy danh sách</option>
              ) : (
                <>
                  {!aiSettings.models.main_model.trim() ? (
                    <option value="">Chọn model</option>
                  ) : null}
                  {optionList.map((modelName) => (
                    <option key={`main-${modelName}`} value={modelName}>
                      {modelName}
                    </option>
                  ))}
                </>
              )}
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
            Model này dùng cho ScenePlanner, WriterTool, CriticTool, RepairTool.
            Khi Engine mode = Provider, VisionTool cũng dùng model này nên cần
            chọn loại có vision input.
          </p>
        </div>

        {renderPerSiteModelPickers(optionList)}
      </div>
    );
  }

  /**
   * Per-site model overrides for the narration agent. Each site falls back
   * to "Model chính" when left empty, so default users can ignore this
   * block entirely. Power users (different model per stage to balance
   * quality/cost) get the picker without leaving the modal.
   */
  function renderPerSiteModelPickers(optionList: string[]) {
    const v3 = aiSettings.narration_engine_v3;
    const sites: { key: NarrationCallSite; label: string; hint: string }[] = [
      {
        key: "scene_plan",
        label: "Scene Planner",
        hint: "Gom frame thành scene (≤5 frame). Cần model JSON ổn định.",
      },
      {
        key: "writer",
        label: "Writer",
        hint: "Viết 1 câu narration drama TTS-friendly. Đây là model dùng nhiều nhất.",
      },
      {
        key: "critic",
        label: "Critic",
        hint: "Chấm 0-10 và liệt kê issue. Cần model strict, ít hallucinate.",
      },
      {
        key: "repair",
        label: "Repair",
        hint: "Sửa câu theo issue critic. Thường dùng cùng model với Writer.",
      },
    ];

    return (
      <div className="input-group-modern" style={{ marginTop: 16 }}>
        <label>Model theo từng bước (tùy chỉnh nâng cao)</label>
        <p className="ai-settings-memory-hint" style={{ marginBottom: 8 }}>
          Để trống = "Dùng Model chính". Vision có toggle Engine ở tab đầu nên
          không liệt kê ở đây.
        </p>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
          {sites.map((site) => {
            const profile = v3.call_profiles[site.key];
            const currentModel = profile?.model ?? "";
            const id = `provider-callsite-${site.key}`;
            return (
              <div key={site.key}>
                <label htmlFor={id} style={{ fontSize: 13, fontWeight: 500 }}>
                  {site.label}
                </label>
                <select
                  id={id}
                  className="modern-select"
                  value={optionList.length === 0 ? "" : currentModel}
                  onChange={(e) => onCallProfileModelChange(site.key, e.target.value)}
                  disabled={formBusy || optionList.length === 0}
                  style={{ width: "100%" }}
                >
                  <option value="">— Dùng Model chính —</option>
                  {optionList.map((modelName) => (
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
    );
  }

  function renderCopilotTab() {
    const formDisabled = copilotAccountsLoading || copilotAccountsSaving;
    return (
      <div>
        <h3>Tài khoản Copilot</h3>
        <p className="ai-settings-memory-hint">
          Pool round-robin cho VisionTool khi Engine = Copilot, hoặc fallback
          khi Engine = Provider gặp 429. Lần đầu mỗi tài khoản sẽ mở browser
          để bạn đăng nhập tay rồi cookie được cache.
        </p>

        {copilotAccounts.length === 0 ? (
          <div className="copilot-accounts-empty">
            <p>Chưa có tài khoản nào. Thêm ít nhất 1 tài khoản nếu Engine = Copilot.</p>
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
                          {" "}
                          (đã lưu, để trống nếu không đổi)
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
        </div>
      </div>
    );
  }

  function renderStyleTab() {
    if (styleLoading || !styleState) {
      return (
        <div>
          <h3>Phong cách kể chuyện</h3>
          <p className="ai-settings-memory-hint">Đang tải…</p>
        </div>
      );
    }
    return (
      <div>
        <h3>Phong cách kể chuyện</h3>
        <p className="ai-settings-memory-hint">
          WriterTool dùng preset bên dưới chọn giọng kể; genre nudge mật độ lời
          (action thưa hơn drama). Lưu phong cách bằng nút riêng vì nó đi qua
          endpoint khác (/settings/narration-style).
        </p>
        <div className="narration-style-panel">
          <div className="input-group-modern">
            <label htmlFor="narration-style-preset">
              Giọng kể (narrator_style)
            </label>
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
            <span>
              Bật CriticTool (review &amp; rewrite frame yếu cho tới khi đạt
              ngưỡng điểm)
            </span>
          </label>

          {styleError ? (
            <p
              className="ai-settings-memory-hint"
              style={{ color: "var(--error)" }}
            >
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
      </div>
    );
  }

  function renderCropTab() {
    const currentValue = aiSettings.models.crop_model;
    const optionList = getModelSelectOptions(currentValue);
    return (
      <div>
        <h3>Crop tool</h3>
        <p className="ai-settings-memory-hint">
          Chỉ ảnh hưởng tới Crop tool độc lập trong editor. KHÔNG dùng trong
          narration agent — pipeline narration đi qua Engine + Provider hoặc
          Copilot ở các tab trên.
        </p>
        <div className="input-group-modern">
          <label htmlFor="ai-model-crop_model">Model crop</label>
          <select
            id="ai-model-crop_model"
            className="modern-select"
            value={optionList.length === 0 ? "" : currentValue}
            onChange={(event) => onModelFieldChange("crop_model", event.target.value)}
            disabled={formBusy}
          >
            {optionList.length === 0 ? (
              <option value="">Tải model ở tab Provider trước</option>
            ) : (
              <>
                {!currentValue.trim() ? <option value="">Chọn model</option> : null}
                {optionList.map((modelName) => (
                  <option key={`crop-${modelName}`} value={modelName}>
                    {modelName}
                  </option>
                ))}
              </>
            )}
          </select>
        </div>
      </div>
    );
  }

  function renderActiveTab() {
    switch (activeTab) {
      case "engine":
        return renderEngineTab();
      case "provider":
        return renderProviderTab();
      case "copilot":
        return renderCopilotTab();
      case "style":
        return renderStyleTab();
      case "crop":
        return renderCropTab();
      default:
        return null;
    }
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
          <X size={iconSize.md} weight={iconWeight.regular} />
        </button>
      </div>

      <div className="modal-body ai-settings-body">
        <div className="ai-settings-tabs">
          <div
            className="ai-settings-tab-list"
            role="tablist"
            aria-label="Các nhóm cài đặt AI"
          >
            {TABS.map((tab) => {
              const badge =
                tab.key === "copilot" && copilotAccounts.length > 0
                  ? String(copilotAccounts.length)
                  : null;
              return (
                <button
                  key={tab.key}
                  role="tab"
                  type="button"
                  aria-selected={activeTab === tab.key}
                  className="ai-settings-tab-button"
                  onClick={() => setActiveTab(tab.key)}
                >
                  <span>{tab.label}</span>
                  {badge ? (
                    <span className="ai-settings-tab-badge">{badge}</span>
                  ) : null}
                </button>
              );
            })}
          </div>

          <div className="ai-settings-tab-content" role="tabpanel">
            {renderActiveTab()}
          </div>
        </div>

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
            onClick={() => void onSaveAll()}
            disabled={aiSettingsLoading || aiSettingsSaving || copilotAccountsSaving}
            loading={aiSettingsSaving || copilotAccountsSaving}
            title="Lưu engine mode + provider + tài khoản Copilot + crop model"
          >
            Lưu tất cả
          </Button>
        </div>
      </div>
    </Modal>
  );
}
