import { useCallback, useState } from "react";

import { fetchJson } from "../../api/client";
import { showToast } from "../../components/ui";
import {
  EMPTY_AI_SETTINGS,
  STATUS_IDLE,
  buildAISettingsTestSignature,
  clampReviewerMaxChars,
  describeDetectedTransport,
  normalizeAISettings,
  normalizeMemoryRagSettings,
} from "./editorUtils";
import type {
  AIModelCatalog,
  AIModelRoles,
  AISettings,
  AISettingsTestResult,
  ApiResponse,
  MemoryRagSettings,
} from "./editorTypes";

type UseEditorAISettingsArgs = {
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
};

export function useEditorAISettings({ setStatusText }: UseEditorAISettingsArgs) {
  const [showAISettingsModal, setShowAISettingsModal] = useState(false);
  const [aiSettings, setAiSettings] = useState<AISettings>(EMPTY_AI_SETTINGS);
  const [availableModels, setAvailableModels] = useState<string[]>([]);
  const [aiSettingsLoading, setAiSettingsLoading] = useState(false);
  const [aiSettingsSaving, setAiSettingsSaving] = useState(false);
  const [aiSettingsTesting, setAiSettingsTesting] = useState(false);
  const [aiTransportInfo, setAiTransportInfo] = useState<string | null>(null);
  const [aiModelsStatus, setAiModelsStatus] = useState(
    "Nhập URL và khóa API, bấm Kết nối để tải danh sách model.",
  );
  const [aiModelsStatusTone, setAiModelsStatusTone] = useState<"neutral" | "success" | "error">("neutral");
  const [aiConnecting, setAiConnecting] = useState(false);
  const [aiTestResult, setAiTestResult] = useState<AISettingsTestResult | null>(null);
  const [aiTestSignature, setAiTestSignature] = useState<string | null>(null);

  const closeAISettingsModal = useCallback(() => {
    if (aiSettingsSaving || aiSettingsTesting || aiConnecting) return;
    setShowAISettingsModal(false);
    setAiModelsStatus("Nhập URL và khóa API, bấm Kết nối để tải danh sách model.");
    setAiModelsStatusTone("neutral");
    setAiTestResult(null);
    setAiTestSignature(null);
  }, [aiSettingsSaving, aiSettingsTesting, aiConnecting]);

  const openAISettingsModal = useCallback(async () => {
    setShowAISettingsModal(true);
    setAiSettingsLoading(true);
    setAiModelsStatus("Nhập URL và khóa API, bấm Kết nối để tải danh sách model.");
    setAiModelsStatusTone("neutral");
    setAiTestResult(null);
    setAiTestSignature(null);
    setAiTransportInfo(null);
    try {
      const response = await fetchJson<ApiResponse<AISettings>>("/settings/ai");
      setAiSettings(normalizeAISettings(response.data));
      setAiTransportInfo(
        describeDetectedTransport(
          response.data?.transport_profile,
          response.data?.transport_profile_label,
          response.data?.transport_profile_note,
        ),
      );
      setAvailableModels([]);
    } catch (reason) {
      setAiSettings(normalizeAISettings());
      showToast.error(reason instanceof Error ? reason.message : "Không tải được cài đặt AI.");
      setAiModelsStatus("Không tải được cài đặt đã lưu. Bấm Kết nối sau khi chỉnh URL/khóa.");
      setAiModelsStatusTone("error");
    } finally {
      setAiSettingsLoading(false);
    }
  }, []);

  function handleAISettingsFieldChange<
    K extends
      | "provider_name"
      | "base_url"
      | "api_key"
      | "transport_override"
      | "fallback_model"
      | "auto_fallback"
      | "reviewer_max_chars",
  >(field: K, value: AISettings[K]) {
    setAiSettings((current) => ({
      ...current,
      [field]: value,
    }));
    setAiTestResult(null);
    setAiTestSignature(null);
    if (field === "transport_override") {
      setAiTransportInfo(null);
    }
  }

  function handleMemoryRagFieldChange<K extends keyof MemoryRagSettings>(
    field: K,
    value: MemoryRagSettings[K],
  ) {
    setAiSettings((current) => {
      const nextMemoryRag = normalizeMemoryRagSettings({
        ...current.memory_rag,
        [field]: value,
      });
      return {
        ...current,
        memory_rag: nextMemoryRag,
      };
    });
    setAiTestResult(null);
    setAiTestSignature(null);
  }

  function handleAIModelFieldChange(field: keyof AIModelRoles, value: string) {
    setAiSettings((current) => ({
      ...current,
      models: { ...current.models, [field]: value },
    }));
    setAiTestResult(null);
    setAiTestSignature(null);
  }

  const handleConnectProvider = useCallback(async () => {
    if (!(aiSettings.base_url ?? "").trim()) {
      showToast.error("Nhập Base URL trước khi kết nối.");
      return;
    }
    setAiConnecting(true);
    setAiModelsStatus("Đang kết nối và tải danh sách model…");
    setAiModelsStatusTone("neutral");
    setAiTransportInfo(null);
    try {
      const response = await fetchJson<ApiResponse<AIModelCatalog>>("/settings/ai/load-models", {
        method: "POST",
        body: JSON.stringify({
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
          transport_override: aiSettings.transport_override,
        }),
      });
      const nextModels = response.data?.models ?? [];
      setAvailableModels(nextModels);
      setAiTransportInfo(
        describeDetectedTransport(
          response.data?.transport_profile,
          response.data?.transport_profile_label,
          response.data?.transport_profile_note,
        ),
      );
      setAiModelsStatus(
        `Đã kết nối — ${response.data?.count ?? nextModels.length} model có sẵn. Chọn model cho từng vai trò bên dưới.`,
      );
      setAiModelsStatusTone("success");
    } catch (reason) {
      setAvailableModels([]);
      setAiModelsStatus(
        reason instanceof Error
          ? reason.message
          : "Không tải được danh sách model. Kiểm tra URL/khóa và thử Kết nối lại.",
      );
      setAiModelsStatusTone("error");
    } finally {
      setAiConnecting(false);
    }
  }, [aiSettings.api_key, aiSettings.base_url, aiSettings.transport_override]);

  const handleSaveAISettings = useCallback(async (saveBlockReason: string | null) => {
    if (saveBlockReason) {
      showToast.error(saveBlockReason);
      return;
    }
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
          reviewer_max_chars: clampReviewerMaxChars(aiSettings.reviewer_max_chars),
          memory_rag: aiSettings.memory_rag,
          models: { ...aiSettings.models },
        }),
      });
      setAiSettings(normalizeAISettings(response.data));
      setAiTestResult(null);
      setAiTestSignature(null);
      setAiTransportInfo((current) => {
        const detected = describeDetectedTransport(
          response.data?.transport_profile,
          response.data?.transport_profile_label,
          response.data?.transport_profile_note,
        );
        return detected ?? current;
      });
      setShowAISettingsModal(false);
      setStatusText("Đã lưu cài đặt AI");
      window.setTimeout(() => setStatusText(STATUS_IDLE), 1600);
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không lưu được cài đặt AI.");
    } finally {
      setAiSettingsSaving(false);
    }
  }, [aiSettings, setStatusText]);

  const handleTestAISettings = useCallback(async () => {
    const testSignature = buildAISettingsTestSignature(aiSettings);
    setAiSettingsTesting(true);
    setAiTestResult(null);
    setAiTestSignature(null);
    try {
      const response = await fetchJson<ApiResponse<AISettingsTestResult>>("/settings/ai/test", {
        method: "POST",
        body: JSON.stringify({
          provider_name: aiSettings.provider_name,
          base_url: aiSettings.base_url,
          api_key: aiSettings.api_key,
          transport_override: aiSettings.transport_override,
          auto_fallback: aiSettings.auto_fallback,
          fallback_model: aiSettings.fallback_model,
          reviewer_max_chars: clampReviewerMaxChars(aiSettings.reviewer_max_chars),
          memory_rag: aiSettings.memory_rag,
          models: { ...aiSettings.models },
        }),
      });
      setAiTestResult(response.data ?? null);
      setAiTestSignature(testSignature);
      setAiTransportInfo((current) => {
        const detected = describeDetectedTransport(
          response.data?.transport_profile,
          response.data?.transport_profile_label,
          response.data?.transport_profile_note,
        );
        return detected ?? current;
      });
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Kiểm tra cấu hình AI thất bại.");
    } finally {
      setAiSettingsTesting(false);
    }
  }, [aiSettings]);

  return {
    showAISettingsModal,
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
    aiTestSignature,
    setAiTestResult,
    setAiTestSignature,
    openAISettingsModal,
    closeAISettingsModal,
    handleAISettingsFieldChange,
    handleMemoryRagFieldChange,
    handleAIModelFieldChange,
    handleConnectProvider,
    handleSaveAISettings,
    handleTestAISettings,
  };
}
