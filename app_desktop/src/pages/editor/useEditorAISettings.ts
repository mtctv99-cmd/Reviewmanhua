import { useCallback, useState } from "react";

import { fetchJson } from "../../api/client";
import { showToast } from "../../components/ui";
import {
  EMPTY_AI_SETTINGS,
  STATUS_IDLE,
  normalizeAISettings,
  normalizeNarrationEngineV3,
} from "./editorUtils";
import type {
  AIModelRoles,
  AISettings,
  ApiResponse,
  CopilotAccount,
  NarrationCallSite,
} from "./editorTypes";

type UseEditorAISettingsArgs = {
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
};

export type EngineMode = "copilot" | "provider";

/**
 * Editor AI settings hook — streaming-pipeline edition.
 *
 * Exposes:
 * - Engine mode selector (copilot vs provider)
 * - Copilot accounts list (compact, popup-based add)
 * - Provider settings (url, api_key, model dropdown)
 * - Narration style (delegated to modal)
 */
export function useEditorAISettings({ setStatusText }: UseEditorAISettingsArgs) {
  const [showAISettingsModal, setShowAISettingsModal] = useState(false);
  const [aiSettings, setAiSettings] = useState<AISettings>(EMPTY_AI_SETTINGS);
  const [availableModels, setAvailableModels] = useState<string[]>([]);
  const [aiSettingsLoading, setAiSettingsLoading] = useState(false);
  const [aiSettingsSaving, setAiSettingsSaving] = useState(false);
  // Guard: chỉ true sau khi GET /settings/ai trả về thành công. Nếu user
  // bấm Save trong khi flag = false, ta abort — tránh trường hợp save
  // EMPTY_AI_SETTINGS đè lên file đĩa (data loss).
  const [aiSettingsLoaded, setAiSettingsLoaded] = useState(false);
  const [modelsLoading, setModelsLoading] = useState(false);

  // Engine mode: copilot (default) or provider (OpenAI-compatible)
  const [engineMode, setEngineMode] = useState<EngineMode>("copilot");

  // Copilot accounts (round-robin pool credentials for the streaming pipeline)
  const [copilotAccounts, setCopilotAccounts] = useState<CopilotAccount[]>([]);
  const [copilotAccountsLoading, setCopilotAccountsLoading] = useState(false);
  const [copilotAccountsSaving, setCopilotAccountsSaving] = useState(false);

  // Add account popup state
  const [showAddAccountPopup, setShowAddAccountPopup] = useState(false);

  function makeCopilotAccountId(): string {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return `acc_${crypto.randomUUID().slice(0, 8)}`;
    }
    return `acc_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
  }

  function normalizeCopilotAccountList(raw: unknown): CopilotAccount[] {
    if (!Array.isArray(raw)) return [];
    return raw
      .map((entry) => {
        if (!entry || typeof entry !== "object") return null;
        const item = entry as Record<string, unknown>;
        const id = typeof item.id === "string" ? item.id.trim() : "";
        if (!id) return null;
        return {
          id,
          label: typeof item.label === "string" ? item.label : "",
          email: typeof item.email === "string" ? item.email : "",
          password: "",
          has_password: Boolean(item.has_password),
        } satisfies CopilotAccount;
      })
      .filter((item): item is CopilotAccount => item !== null);
  }

  function deriveEngineMode(settings: AISettings): EngineMode {
    return (settings.engine_mode || "").trim().toLowerCase() === "provider"
      ? "provider"
      : "copilot";
  }

  const closeAISettingsModal = useCallback(() => {
    if (aiSettingsSaving || copilotAccountsSaving) return;
    setShowAISettingsModal(false);
  }, [aiSettingsSaving, copilotAccountsSaving]);

  const openAISettingsModal = useCallback(async () => {
    setShowAISettingsModal(true);
    setAiSettingsLoading(true);
    setAiSettingsLoaded(false);
    setCopilotAccountsLoading(true);
    let loadedSettings: AISettings | null = null;
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai");
      const normalized = normalizeAISettings(response.data);
      setAiSettings(normalized);
      setEngineMode(deriveEngineMode(normalized));
      setAiSettingsLoaded(true);
      loadedSettings = normalized;
      // KHÔNG wipe availableModels ở đây — wipe khiến user tưởng save thất
      // bại (dropdown trống dù aiSettings đã có model đúng). Giữ list cũ và
      // refresh ngầm bên dưới sau khi load settings.
    } catch (reason) {
      setAiSettings(normalizeAISettings());
      showToast.error(reason instanceof Error ? reason.message : "Không tải được cài đặt AI.");
    } finally {
      setAiSettingsLoading(false);
    }

    try {
      const response = await fetchJson<ApiResponse<{ accounts: unknown }>>(
        "/settings/copilot-accounts",
      );
      setCopilotAccounts(normalizeCopilotAccountList(response.data?.accounts));
    } catch (reason) {
      setCopilotAccounts([]);
      showToast.error(
        reason instanceof Error
          ? reason.message
          : "Không tải được danh sách tài khoản Copilot.",
      );
    } finally {
      setCopilotAccountsLoading(false);
    }

    // Auto-load model list ngầm khi modal mở — nếu đã có base_url + api_key
    // (lần thứ 2 trở đi). Tránh tình trạng dropdown trống làm user tưởng
    // settings chưa lưu, dù aiSettings đã có model đúng từ backend.
    if (loadedSettings?.base_url && loadedSettings.api_key) {
      try {
        const resp = await fetchJson<ApiResponse<{ models: string[] }>>(
          "/settings/ai/load-models",
          {
            method: "POST",
            body: JSON.stringify({
              base_url: loadedSettings.base_url,
              api_key: loadedSettings.api_key,
            }),
          },
        );
        const models = resp.data?.models ?? [];
        if (models.length > 0) {
          setAvailableModels(models);
        }
      } catch {
        // Im lặng — user vẫn có thể bấm "Tải models" thủ công nếu cần.
      }
    }
  }, []);

  // --- Engine mode ---
  const handleEngineModeChange = useCallback((mode: EngineMode) => {
    setEngineMode(mode);
    setAiSettings((current) => ({
      ...current,
      engine_mode: mode,
    }));
  }, []);

  // --- Copilot accounts ---
  const handleAddCopilotAccount = useCallback(() => {
    setCopilotAccounts((current) => [
      ...current,
      {
        id: makeCopilotAccountId(),
        label: "",
        email: "",
        password: "",
        has_password: false,
      },
    ]);
  }, []);

  const handleUpdateCopilotAccount = useCallback(
    (id: string, patch: Partial<CopilotAccount>) => {
      setCopilotAccounts((current) =>
        current.map((account) =>
          account.id === id
            ? {
                ...account,
                ...patch,
                has_password:
                  patch.password !== undefined
                    ? patch.password.length > 0
                    : account.has_password,
              }
            : account,
        ),
      );
    },
    [],
  );

  const handleRemoveCopilotAccount = useCallback((id: string) => {
    setCopilotAccounts((current) => current.filter((account) => account.id !== id));
  }, []);

  const handleSaveCopilotAccounts = useCallback(async () => {
    setCopilotAccountsSaving(true);
    try {
      const response = await fetchJson<ApiResponse<{ accounts: unknown }>>(
        "/settings/copilot-accounts",
        {
          method: "POST",
          body: JSON.stringify({
            accounts: copilotAccounts.map((account) => ({
              id: account.id,
              label: account.label,
              email: account.email,
              password: account.password,
            })),
          }),
        },
      );
      setCopilotAccounts(normalizeCopilotAccountList(response.data?.accounts));
      showToast.success("Đã lưu tài khoản Copilot.");
    } catch (reason) {
      showToast.error(
        reason instanceof Error
          ? reason.message
          : "Không lưu được danh sách tài khoản Copilot.",
      );
    } finally {
      setCopilotAccountsSaving(false);
    }
  }, [copilotAccounts]);

  // --- Provider settings ---
  function handleProviderFieldChange(field: keyof AISettings, value: string) {
    setAiSettings((current) => ({ ...current, [field]: value }));
  }

  function handleAIModelFieldChange(field: keyof AIModelRoles, value: string) {
    setAiSettings((current) => ({
      ...current,
      models: { ...current.models, [field]: value },
    }));
  }

  // Per-site model picker (scene_plan/writer/critic/repair). Empty string =
  // "Dùng Model chính" — backend adapter falls back to runtime main_model.
  function handleCallProfileModelChange(site: NarrationCallSite, model: string) {
    setAiSettings((current) => {
      const v3 = normalizeNarrationEngineV3(current.narration_engine_v3);
      const existing = v3.call_profiles[site] ?? v3.call_profiles.writer;
      const isCopilot = model.trim().toLowerCase() === "copilot";
      return {
        ...current,
        narration_engine_v3: {
          ...v3,
          call_profiles: {
            ...v3.call_profiles,
            [site]: { 
              ...existing, 
              model: model.trim(),
              backend: isCopilot ? "copilot" : "provider",
            },
          },
        },
      };
    });
  }

  const handleLoadModels = useCallback(async () => {
    setModelsLoading(true);
    try {
      const response = await fetchJson<ApiResponse<{ models: string[] }>>(
        "/settings/ai/load-models",
        {
          method: "POST",
          body: JSON.stringify({
            base_url: aiSettings.base_url,
            api_key: aiSettings.api_key,
          }),
        },
      );
      const models = response.data?.models ?? [];
      setAvailableModels(models);
      if (models.length > 0) {
        showToast.success(`Đã tải ${models.length} model.`);
      } else {
        showToast.custom("Không tìm thấy model nào từ endpoint.");
      }
    } catch (reason) {
      showToast.error(
        reason instanceof Error ? reason.message : "Không tải được danh sách model.",
      );
    } finally {
      setModelsLoading(false);
    }
  }, [aiSettings.base_url, aiSettings.api_key]);

  const handleSaveAISettings = useCallback(async () => {
    // Guard: nếu settings chưa load xong từ backend (state vẫn là
    // EMPTY_AI_SETTINGS), abort save ngay để KHÔNG đè defaults rỗng lên
    // file đĩa. Đây là root cause của data loss khi user bấm "Lưu tất cả"
    // trước khi GET /settings/ai kịp trả về.
    if (!aiSettingsLoaded) {
      showToast.error("Cài đặt AI chưa load xong. Đợi 1 giây rồi bấm Lưu lại.");
      return;
    }
    setAiSettingsSaving(true);
    try {
      const response = await fetchJson<ApiResponse<AISettings & { copilot_accounts?: CopilotAccount[] }>>("/settings/ai", {
        method: "POST",
        body: JSON.stringify({
          engine_mode: engineMode,
          provider_name: aiSettings.provider_name,
          provider: aiSettings.provider,
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
          transport_override: aiSettings.transport_override,
          auto_fallback: aiSettings.auto_fallback,
          fallback_model: aiSettings.fallback_model,
          reviewer_max_chars: aiSettings.reviewer_max_chars,
          memory_rag: aiSettings.memory_rag,
          models: { ...aiSettings.models },
          narration_engine_v3: aiSettings.narration_engine_v3,
          copilot_accounts: copilotAccounts.map((account) => ({
            id: account.id,
            label: account.label,
            email: account.email,
            password: account.password,
          })),
        }),
      });
      
      const newSettings = normalizeAISettings(response.data);
      setAiSettings(newSettings);
      
      if (response.data?.copilot_accounts) {
        setCopilotAccounts(normalizeCopilotAccountList(response.data.copilot_accounts));
      }
      
      showToast.success("Đã lưu tất cả cài đặt.");
      setStatusText("Đã lưu cài đặt AI");
      window.setTimeout(() => setStatusText(STATUS_IDLE), 1600);
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không lưu được cài đặt AI.");
    } finally {
      setAiSettingsSaving(false);
    }
  }, [aiSettings, engineMode, copilotAccounts, setStatusText, aiSettingsLoaded]);

  // Single-button save: batch AI settings + Copilot accounts in one click so
  // the modal footer has one obvious primary action.
  const handleSaveAll = useCallback(async () => {
    await handleSaveAISettings();
  }, [handleSaveAISettings]);

  return {
    showAISettingsModal,
    aiSettings,
    availableModels,
    aiSettingsLoading,
    aiSettingsSaving,
    modelsLoading,
    engineMode,
    openAISettingsModal,
    closeAISettingsModal,
    handleEngineModeChange,
    handleAIModelFieldChange,
    handleCallProfileModelChange,
    handleProviderFieldChange,
    handleLoadModels,
    handleSaveAISettings,
    handleSaveAll,
    copilotAccounts,
    copilotAccountsLoading,
    copilotAccountsSaving,
    showAddAccountPopup,
    setShowAddAccountPopup,
    handleAddCopilotAccount,
    handleUpdateCopilotAccount,
    handleRemoveCopilotAccount,
    handleSaveCopilotAccounts,
  };
}
