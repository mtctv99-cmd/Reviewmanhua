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
  NarrationCallSite,
} from "./editorTypes";

type UseEditorAISettingsArgs = {
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
};

export type EngineMode = "copilot" | "provider";

/**
 * Editor AI settings hook — provider-focused modal.
 *
 * Exposes provider settings, model dropdown, and per-agent model picker.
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

  // Engine mode vẫn lưu để backend resolver nhận provider-only từ modal này.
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
      // KHÔNG wipe availableModels ở đây — wipe khiến user tưởng save thất
      // bại (dropdown trống dù aiSettings đã có model đúng). Giữ list cũ và
      // refresh ngầm bên dưới sau khi load settings.
    } catch (reason) {
      setAiSettings(normalizeAISettings());
      showToast.error(reason instanceof Error ? reason.message : "Không tải được cài đặt AI.");
    } finally {
      setAiSettingsLoading(false);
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

  // Per-site model picker. Empty string = "Dùng Model chính".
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

  const handleSaveAISettings = useCallback(async (overrideSettings?: Partial<AISettings>) => {
    // Guard: nếu settings chưa load xong từ backend (state vẫn là
    // EMPTY_AI_SETTINGS), abort save ngay để KHÔNG đè defaults rỗng lên
    // file đĩa. Đây là root cause của data loss khi user bấm "Lưu tất cả"
    // trước khi GET /settings/ai kịp trả về.
    if (!aiSettingsLoaded) {
      showToast.error("Cài đặt AI chưa load xong. Đợi 1 giây rồi bấm Lưu lại.");
      return;
    }
    const current = overrideSettings ? { ...aiSettings, ...overrideSettings } : aiSettings;
    setAiSettingsSaving(true);
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai", {
        method: "POST",
        body: JSON.stringify({
          engine_mode: engineMode,
          provider_name: current.provider_name,
          provider: current.provider,
          base_url: current.base_url,
          api_key: current.api_key,
          transport_override: current.transport_override,
          auto_fallback: current.auto_fallback,
          fallback_model: current.fallback_model,
          reviewer_max_chars: current.reviewer_max_chars,
          memory_rag: current.memory_rag,
          providers: current.providers,
          models: { ...current.models },
          narration_engine_v2: current.narration_engine_v2,
          narration_engine_v3: current.narration_engine_v3,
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

  const handleSaveAll = useCallback(async (overrideSettings?: Partial<AISettings>) => {
    await handleSaveAISettings(overrideSettings);
  }, [handleSaveAISettings]);

  /** Patch cục bộ cho các editor phức tạp (providers / tiers Narration V2). */
  const handlePatchAISettings = useCallback((patch: Partial<AISettings>) => {
    setAiSettings((current) => ({ ...current, ...patch }));
  }, []);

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
    handleSaveAll,
    handlePatchAISettings,
  };
}
