import { useCallback, useState } from "react";

import { fetchJson } from "../../api/client";
import { showToast } from "../../components/ui";
import { EMPTY_AI_SETTINGS, STATUS_IDLE, normalizeAISettings } from "./editorUtils";
import type {
  AIModelRoles,
  AISettings,
  ApiResponse,
  CopilotAccount,
} from "./editorTypes";

type UseEditorAISettingsArgs = {
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
};

/**
 * Editor AI settings hook — streaming-pipeline edition.
 *
 * The narration pipeline runs entirely on the Copilot browser pool, so
 * the legacy provider/connection/test surfaces (OpenAI Compatible, RAG,
 * reviewer length) have been retired from the editor UI. This hook
 * exposes only what the slimmed-down modal needs:
 *
 * - Crop tool model (still uses an OpenAI-compatible endpoint).
 * - Copilot accounts list (round-robin across V/S/W pools).
 *
 * The legacy fields stay on ``AISettings`` for backwards compatibility
 * with ``settings.json`` — we just stop touching them from the UI.
 */
export function useEditorAISettings({ setStatusText }: UseEditorAISettingsArgs) {
  const [showAISettingsModal, setShowAISettingsModal] = useState(false);
  const [aiSettings, setAiSettings] = useState<AISettings>(EMPTY_AI_SETTINGS);
  const [availableModels, setAvailableModels] = useState<string[]>([]);
  const [aiSettingsLoading, setAiSettingsLoading] = useState(false);
  const [aiSettingsSaving, setAiSettingsSaving] = useState(false);

  // Copilot accounts (round-robin pool credentials for the streaming pipeline)
  const [copilotAccounts, setCopilotAccounts] = useState<CopilotAccount[]>([]);
  const [copilotAccountsLoading, setCopilotAccountsLoading] = useState(false);
  const [copilotAccountsSaving, setCopilotAccountsSaving] = useState(false);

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

  const closeAISettingsModal = useCallback(() => {
    if (aiSettingsSaving || copilotAccountsSaving) return;
    setShowAISettingsModal(false);
  }, [aiSettingsSaving, copilotAccountsSaving]);

  const openAISettingsModal = useCallback(async () => {
    setShowAISettingsModal(true);
    setAiSettingsLoading(true);
    setCopilotAccountsLoading(true);
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai");
      setAiSettings(normalizeAISettings(response.data));
      setAvailableModels([]);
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
  }, []);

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
    (id: string, patch: Partial<Pick<CopilotAccount, "label" | "email" | "password">>) => {
      setCopilotAccounts((current) =>
        current.map((account) => {
          if (account.id !== id) return account;
          const next: CopilotAccount = { ...account, ...patch };
          if (typeof patch.password === "string" && patch.password.length > 0) {
            next.has_password = true;
          }
          return next;
        }),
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
              // Empty password = "keep the existing one on the backend"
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

  function handleAIModelFieldChange(field: keyof AIModelRoles, value: string) {
    setAiSettings((current) => ({
      ...current,
      models: { ...current.models, [field]: value },
    }));
  }

  /**
   * Persist only the crop_model field. Other AISettings fields keep their
   * stored values via the backend's deep-merge save semantics — the editor
   * UI does not edit them anymore.
   */
  const handleSaveAISettings = useCallback(async () => {
    setAiSettingsSaving(true);
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai", {
        method: "POST",
        body: JSON.stringify({
          provider_name: aiSettings.provider_name,
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
          transport_override: aiSettings.transport_override,
          auto_fallback: aiSettings.auto_fallback,
          fallback_model: aiSettings.fallback_model,
          reviewer_max_chars: aiSettings.reviewer_max_chars,
          memory_rag: aiSettings.memory_rag,
          models: { ...aiSettings.models },
        }),
      });
      setAiSettings(normalizeAISettings(response.data));
      setShowAISettingsModal(false);
      setStatusText("Đã lưu cài đặt AI");
      window.setTimeout(() => setStatusText(STATUS_IDLE), 1600);
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không lưu được cài đặt AI.");
    } finally {
      setAiSettingsSaving(false);
    }
  }, [aiSettings, setStatusText]);

  return {
    showAISettingsModal,
    aiSettings,
    availableModels,
    aiSettingsLoading,
    aiSettingsSaving,
    openAISettingsModal,
    closeAISettingsModal,
    handleAIModelFieldChange,
    handleSaveAISettings,
    copilotAccounts,
    copilotAccountsLoading,
    copilotAccountsSaving,
    handleAddCopilotAccount,
    handleUpdateCopilotAccount,
    handleRemoveCopilotAccount,
    handleSaveCopilotAccounts,
  };
}
