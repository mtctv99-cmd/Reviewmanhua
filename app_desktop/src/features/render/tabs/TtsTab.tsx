import { useState, useEffect, useCallback } from "react";
import { TtsOptions } from "../renderProfileApi";
import { TtsEngineId } from "../RenderProfileTypes";
import { fetchJson } from "../../../api/client";
import { showToast, Button } from "../../../components/ui";
import { BrowsePathField, browseSingleFile, Field, TabProps } from "./_shared";

type TtsTabProps = TabProps & {
  ttsOptions: TtsOptions | null;
  onUpdateTtsOptions?: (newOptions: TtsOptions) => void;
};

type VbeeSettingsPayload = {
  url: string;
  api_key_set: boolean;
  voices: Array<{ id: string; name: string; locale?: string }>;
};

export function TtsTab({ store, ttsOptions, onUpdateTtsOptions }: TtsTabProps) {
  const { tts } = store.profile;
  const engines = ttsOptions?.engines ?? [];
  const voices = ttsOptions?.voices_by_engine[tts.engine] ?? [];

  const [vbeeUrl, setVbeeUrl] = useState("");
  const [vbeeApiKey, setVbeeApiKey] = useState("");
  const [isApiKeySet, setIsApiKeySet] = useState(false);
  const [isLoadingVbee, setIsLoadingVbee] = useState(false);
  const [isSavingVbee, setIsSavingVbee] = useState(false);

  // Load Vbee/Cloud settings when engine is vbee
  useEffect(() => {
    let active = true;
    if (tts.engine === "vbee") {
      setIsLoadingVbee(true);
      fetchJson<{ ok: boolean; data: VbeeSettingsPayload }>("/settings/vbee-tts")
        .then((res) => {
          if (!active) return;
          if (res.ok && res.data) {
            setVbeeUrl(res.data.url || "");
            setIsApiKeySet(res.data.api_key_set);
            setVbeeApiKey(""); // Keep API key hidden
          }
        })
        .catch((err) => {
          console.error("Lỗi khi tải cấu hình Cloud TTS:", err);
        })
        .finally(() => {
          if (active) setIsLoadingVbee(false);
        });
    }
    return () => {
      active = false;
    };
  }, [tts.engine]);

  const handleSaveVbee = useCallback(async () => {
    setIsSavingVbee(true);
    try {
      const res = await fetchJson<{ ok: boolean; data: VbeeSettingsPayload }>("/settings/vbee-tts", {
        method: "POST",
        body: JSON.stringify({
          url: vbeeUrl,
          api_key: vbeeApiKey,
        }),
      });
      if (res.ok && res.data) {
        setIsApiKeySet(res.data.api_key_set);
        setVbeeApiKey("");
        showToast.success("Lưu cấu hình Cloud TTS và tải giọng đọc thành công!");

        if (ttsOptions && onUpdateTtsOptions) {
          const updatedVoices = res.data.voices || [];
          const newOptions: TtsOptions = {
            ...ttsOptions,
            voices_by_engine: {
              ...ttsOptions.voices_by_engine,
              vbee: updatedVoices,
            },
          };
          onUpdateTtsOptions(newOptions);
        }
      }
    } catch (err: any) {
      showToast.error(err.message || "Không lưu được cấu hình Cloud TTS.");
    } finally {
      setIsSavingVbee(false);
    }
  }, [vbeeUrl, vbeeApiKey, ttsOptions, onUpdateTtsOptions]);

  return (
    <div className="render-tab-grid">
      <Field label="Engine">
        <select
          className="modern-select"
          value={tts.engine}
          onChange={(e) => store.setTtsField("engine", e.target.value as TtsEngineId)}
        >
          {engines.length === 0 ? <option value={tts.engine}>{tts.engine}</option> : null}
          {engines.map((engine) => (
            <option key={engine.id} value={engine.id}>
              {engine.name}
            </option>
          ))}
        </select>
      </Field>

      <Field label="Giọng">
        <select
          className="modern-select"
          value={tts.voice_id}
          onChange={(e) => store.setTtsField("voice_id", e.target.value)}
        >
          <option value="">— mặc định —</option>
          {voices.map((voice) => (
            <option key={voice.id} value={voice.id}>
              {voice.name}
              {voice.locale ? ` (${voice.locale})` : ""}
            </option>
          ))}
        </select>
      </Field>

      {tts.engine === "vbee" ? (
        <>
          <Field label="URL Server TTS" hint="Nhập URL API tổng hợp giọng đọc (vd: https://api.your-tts.com/v1/tts/synthesize)">
            <input
              className="input"
              type="text"
              placeholder="https://api.your-tts.com/v1/tts/synthesize"
              value={vbeeUrl}
              onChange={(e) => setVbeeUrl(e.target.value)}
              disabled={isLoadingVbee || isSavingVbee}
            />
          </Field>
          <Field
            label="API Key / Token"
            hint={isApiKeySet ? "API Key đã được lưu. Nhập lại nếu muốn thay đổi." : "Nhập API Key hoặc Token xác thực từ server (để trống nếu server không yêu cầu)."}
          >
            <input
              className="input"
              type="password"
              placeholder={isApiKeySet ? "••••••••••••••••" : "Nhập API Key hoặc Token"}
              value={vbeeApiKey}
              onChange={(e) => setVbeeApiKey(e.target.value)}
              disabled={isLoadingVbee || isSavingVbee}
            />
          </Field>
          <div className="render-tab-field" style={{ gridColumn: "span 2", display: "flex", justifyContent: "flex-end", gap: "10px", marginTop: "5px" }}>
            <Button
              variant="secondary"
              size="sm"
              type="button"
              disabled={isLoadingVbee || isSavingVbee}
              onClick={handleSaveVbee}
            >
              {isSavingVbee ? "Đang lưu & tải giọng..." : "Lưu & tải giọng"}
            </Button>
          </div>
        </>
      ) : null}
    </div>
  );
}
