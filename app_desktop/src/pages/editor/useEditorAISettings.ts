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
  AIProviderConfig,
  AISettings,
  ApiResponse,
  NarrationCallSite,
} from "./editorTypes";

type UseEditorAISettingsArgs = {
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
};

export type EngineMode = "copilot" | "provider";

/**
 * Editor AI settings hook — multi-provider and fallback pooling support.
 */
export function useEditorAISettings({ setStatusText }: UseEditorAISettingsArgs) {
  const [showAISettingsModal, setShowAISettingsModal] = useState(false);
  const [aiSettings, setAiSettings] = useState<AISettings>(EMPTY_AI_SETTINGS);
  const [availableModels, setAvailableModels] = useState<string[]>([]);
  const [providerModels, setProviderModels] = useState<Record<string, string[]>>({});
  const [testingProviderId, setTestingProviderId] = useState<string | null>(null);
  const [loadingProviderId, setLoadingProviderId] = useState<string | null>(null);
  const [aiSettingsLoading, setAiSettingsLoading] = useState(false);
  const [aiSettingsSaving, setAiSettingsSaving] = useState(false);
  const [aiSettingsLoaded, setAiSettingsLoaded] = useState(false);
  const [modelsLoading, setModelsLoading] = useState(false);

  const [engineMode, setEngineMode] = useState<EngineMode>("copilot");

  function deriveEngineMode(settings: AISettings): EngineMode {
    return (settings.engine_mode || "").trim().toLowerCase() === "provider"
      ? "provider"
      : "copilot";
  }

  const closeAISettingsModal = useCallback(() => {
    if (aiSettingsSaving) return;
    setShowAISettingsModal(false);
  }, [aiSettingsSaving]);

  const openAISettingsModal = useCallback(async () => {
    setShowAISettingsModal(true);
    setAiSettingsLoading(true);
    setAiSettingsLoaded(false);
    let loadedSettings: AISettings | null = null;
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai");
      const normalized = normalizeAISettings(response.data);
      setAiSettings(normalized);
      setEngineMode(deriveEngineMode(normalized));
      setAiSettingsLoaded(true);
      loadedSettings = normalized;
    } catch (reason) {
      setAiSettings(normalizeAISettings());
      showToast.error(reason instanceof Error ? reason.message : "Không tải được cài đặt AI.");
    } finally {
      setAiSettingsLoading(false);
    }

    if (loadedSettings?.base_url && loadedSettings.api_key) {
      try {
        const resp = await fetchJson<ApiResponse<{ models: string[] }>>(
          "/settings/ai/load-models",
          {
            method: "POST",
            body: JSON.stringify({
              base_url: loadedSettings.base_url,
              api_key: loadedSettings.api_key,
              transport_override: loadedSettings.transport_override,
            }),
          },
        );
        const models = resp.data?.models ?? [];
        if (models.length > 0) {
          setAvailableModels(models);
        }
      } catch {
        // Silent
      }
    }
  }, []);

  const handleEngineModeChange = useCallback((mode: EngineMode) => {
    setEngineMode(mode);
    setAiSettings((current) => ({
      ...current,
      engine_mode: mode,
    }));
  }, []);

  function handleProviderFieldChange(field: keyof AISettings, value: string) {
    setAiSettings((current) => ({ ...current, [field]: value }));
  }

  function handleAIModelFieldChange(field: keyof AIModelRoles, value: string) {
    setAiSettings((current) => ({
      ...current,
      models: { ...current.models, [field]: value },
    }));
  }

  // --- Multi-provider CRUD ---
  const handleAddProvider = useCallback(() => {
    setAiSettings((current) => {
      const idx = current.providers.length + 1;
      const newId = `prov_${Date.now().toString(36)}`;
      const newProv: AIProviderConfig = {
        id: newId,
        name: `Provider ${idx}`,
        base_url: "https://api.openai.com/v1",
        api_key: "",
        transport_override: "auto",
      };
      return {
        ...current,
        providers: [...current.providers, newProv],
      };
    });
  }, []);

  const handleUpdateProvider = useCallback((id: string, patch: Partial<AIProviderConfig>) => {
    setAiSettings((current) => ({
      ...current,
      providers: current.providers.map((p) => (p.id === id ? { ...p, ...patch } : p)),
    }));
  }, []);

  const handleRemoveProvider = useCallback((id: string) => {
    setAiSettings((current) => ({
      ...current,
      providers: current.providers.filter((p) => p.id !== id),
    }));
  }, []);

  const handleTestProvider = useCallback(async (provider: AIProviderConfig) => {
    if (!provider.base_url.trim()) {
      showToast.error("Hãy nhập Base URL cho Provider.");
      return;
    }
    setTestingProviderId(provider.id);
    try {
      const resp = await fetchJson<ApiResponse<{ all_ok: boolean; connection: { ok: boolean; message: string } }>>(
        "/settings/ai/test-provider",
        {
          method: "POST",
          body: JSON.stringify({
            id: provider.id,
            name: provider.name,
            base_url: provider.base_url,
            api_key: provider.api_key,
            transport_override: provider.transport_override || "auto",
          }),
        },
      );
      if (resp.data?.all_ok || resp.data?.connection?.ok) {
        showToast.success(`Kết nối tới "${provider.name}" thành công!`);
      } else {
        showToast.error(`Lỗi kết nối "${provider.name}": ${resp.data?.connection?.message || "Không phản hồi"}`);
      }
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Kiểm tra kết nối thất bại.");
    } finally {
      setTestingProviderId(null);
    }
  }, []);

  const handleLoadProviderModels = useCallback(async (provider: AIProviderConfig) => {
    if (!provider.base_url.trim()) {
      showToast.error("Hãy nhập Base URL trước khi tải model.");
      return;
    }
    setLoadingProviderId(provider.id);
    try {
      const resp = await fetchJson<ApiResponse<{ models: string[] }>>(
        "/settings/ai/load-models",
        {
          method: "POST",
          body: JSON.stringify({
            base_url: provider.base_url,
            api_key: provider.api_key,
            transport_override: provider.transport_override || "auto",
          }),
        },
      );
      const models = resp.data?.models ?? [];
      if (models.length > 0) {
        setProviderModels((prev) => ({ ...prev, [provider.id]: models }));
        setAvailableModels((prev) => Array.from(new Set([...prev, ...models])));
        showToast.success(`Đã tải ${models.length} model từ "${provider.name}".`);
      } else {
        showToast.custom("Không tìm thấy model nào.");
      }
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Không tải được model.");
    } finally {
      setLoadingProviderId(null);
    }
  }, []);

  // Per-site call profile updates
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
              backend: isCopilot ? "copilot" : (existing.backend || "provider"),
            },
          },
        },
      };
    });
  }

  function handleCallProfileProviderChange(site: NarrationCallSite, providerId: string) {
    setAiSettings((current) => {
      const v3 = normalizeNarrationEngineV3(current.narration_engine_v3);
      const existing = v3.call_profiles[site] ?? v3.call_profiles.writer;
      const isCopilot = providerId === "copilot";
      return {
        ...current,
        narration_engine_v3: {
          ...v3,
          call_profiles: {
            ...v3.call_profiles,
            [site]: {
              ...existing,
              provider_id: isCopilot ? "" : providerId,
              backend: isCopilot ? "copilot" : "provider",
            },
          },
        },
      };
    });
  }

  function handleCallProfileFallbackProvidersChange(site: NarrationCallSite, fallbackProviders: string[]) {
    setAiSettings((current) => {
      const v3 = normalizeNarrationEngineV3(current.narration_engine_v3);
      const existing = v3.call_profiles[site] ?? v3.call_profiles.writer;
      return {
        ...current,
        narration_engine_v3: {
          ...v3,
          call_profiles: {
            ...v3.call_profiles,
            [site]: {
              ...existing,
              fallback_providers: fallbackProviders,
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
            transport_override: aiSettings.transport_override,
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
  }, [aiSettings.base_url, aiSettings.api_key, aiSettings.transport_override]);

  const handleSaveAISettings = useCallback(async () => {
    if (!aiSettingsLoaded) {
      showToast.error("Cài đặt AI chưa load xong. Đợi 1 giây rồi bấm Lưu lại.");
      return;
    }
    setAiSettingsSaving(true);
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai", {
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
          providers: aiSettings.providers,
          memory_rag: aiSettings.memory_rag,
          models: { ...aiSettings.models },
          narration_engine_v3: aiSettings.narration_engine_v3,
        }),
      });

      setAiSettings(normalizeAISettings(response.data));
      showToast.success("Đã lưu tất cả cài đặt.");
      setStatusText("Đã lưu cài đặt AI");
      window.setTimeout(() => setStatusText(STATUS_IDLE), 1600);
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không lưu được cài đặt AI.");
    } finally {
      setAiSettingsSaving(false);
    }
  }, [aiSettings, engineMode, setStatusText, aiSettingsLoaded]);

  const handleSaveAll = useCallback(async () => {
    await handleSaveAISettings();
  }, [handleSaveAISettings]);

  return {
    showAISettingsModal,
    aiSettings,
    availableModels,
    providerModels,
    testingProviderId,
    loadingProviderId,
    aiSettingsLoading,
    aiSettingsSaving,
    modelsLoading,
    engineMode,
    openAISettingsModal,
    closeAISettingsModal,
    handleEngineModeChange,
    handleAIModelFieldChange,
    handleCallProfileModelChange,
    handleCallProfileProviderChange,
    handleCallProfileFallbackProvidersChange,
    handleProviderFieldChange,
    handleAddProvider,
    handleUpdateProvider,
    handleRemoveProvider,
    handleTestProvider,
    handleLoadProviderModels,
    handleLoadModels,
    handleSaveAll,
  };
}
