import { useCallback, useEffect, useState } from "react";

import { fetchJson, getBackendUrl, NO_TIMEOUT } from "../../api/client";
import { Button, Modal, showToast } from "../../components/ui";

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

type TtsOptions = {
  engines: { id: string; name: string }[];
  voices_by_engine: Record<string, { id: string; name: string; locale?: string }[]>;
};

type TtsEngine = "edge" | "google" | "vbee" | "f5_vivoice" | "omnivoice";

type TtsDefaults = {
  engine: string;
  voice_id: string;
  mode: "all" | "per_frame";
  f5_model_dir?: string;
  f5_ref_audio_path?: string;
  f5_ref_text?: string;
  omnivoice_num_step?: number;
  omnivoice_guidance_scale?: number;
};

const OMNIVOICE_NUM_STEP_DEFAULT = 32;
const OMNIVOICE_GUIDANCE_DEFAULT = 2.0;

function clampNumStep(value: number): number {
  if (!Number.isFinite(value)) {
    return OMNIVOICE_NUM_STEP_DEFAULT;
  }
  return Math.max(8, Math.min(64, Math.round(value)));
}

function clampGuidance(value: number): number {
  if (!Number.isFinite(value)) {
    return OMNIVOICE_GUIDANCE_DEFAULT;
  }
  return Math.max(0, Math.min(5, Math.round(value * 100) / 100));
}

function isTtsEngineId(value: unknown): value is TtsEngine {
  return (
    value === "edge" ||
    value === "google" ||
    value === "vbee" ||
    value === "f5_vivoice" ||
    value === "omnivoice"
  );
}

function normalizeTtsEngine(value: unknown, options?: TtsOptions | null): TtsEngine {
  if (!isTtsEngineId(value)) {
    return "edge";
  }
  if (options && options.engines.length > 0 && !options.engines.some((engine) => engine.id === value)) {
    return "edge";
  }
  return value;
}

function firstVoiceId(options: TtsOptions, engine: TtsEngine): string {
  return options.voices_by_engine[engine]?.[0]?.id ?? "";
}

type TtsModalProps = {
  open: boolean;
  onClose: () => void;
  /** Text theo từng dòng (đồng bộ với editor) */
  frames: { index: number; text: string }[];
  onCompleted: () => void;
};

export function TtsModal({ open, onClose, frames, onCompleted }: TtsModalProps) {
  const [options, setOptions] = useState<TtsOptions | null>(null);
  const [loadingOptions, setLoadingOptions] = useState(false);
  const [engine, setEngine] = useState<TtsEngine>("edge");
  const [voiceId, setVoiceId] = useState("");
  const [mode, setMode] = useState<"all" | "per_frame">("all");
  const [running, setRunning] = useState(false);
  const [vbeeApiKey, setVbeeApiKey] = useState("");
  const [vbeeApiKeySet, setVbeeApiKeySet] = useState(false);
  const [vbeeSaving, setVbeeSaving] = useState(false);
  const [defaultsSaving, setDefaultsSaving] = useState(false);
  const [omniNumStep, setOmniNumStep] = useState(OMNIVOICE_NUM_STEP_DEFAULT);
  const [omniGuidance, setOmniGuidance] = useState(OMNIVOICE_GUIDANCE_DEFAULT);

  useEffect(() => {
    if (!open) {
      return;
    }
    setLoadingOptions(true);
    fetchJson<ApiResponse<TtsOptions>>("/tts/options")
      .then(async (optRes) => {
        const data = optRes.data;
        if (!data) {
          return;
        }
        setOptions(data);
        const edgeList = data.voices_by_engine.edge ?? [];
        const vi = edgeList.find((v) => v.id.includes("vi-VN") || v.locale?.startsWith("vi"));
        const firstEdge = vi?.id ?? edgeList[0]?.id ?? "";
        const firstGoogle = data.voices_by_engine.google?.[0]?.id ?? "vi";
        const vbeeVoice = data.voices_by_engine.vbee?.[0]?.id ?? "";
        let d: TtsDefaults | null = null;
        try {
          const defRes = await fetchJson<ApiResponse<TtsDefaults>>("/settings/tts-tool-defaults");
          d = defRes.data ?? null;
        } catch {
          d = null;
        }
        const nextEngine = normalizeTtsEngine(d?.engine, data);
        setEngine(nextEngine);
        if (d?.mode === "all" || d?.mode === "per_frame") {
          setMode(d.mode);
        }
        if (typeof d?.omnivoice_num_step === "number") {
          setOmniNumStep(clampNumStep(d.omnivoice_num_step));
        }
        if (typeof d?.omnivoice_guidance_scale === "number") {
          setOmniGuidance(clampGuidance(d.omnivoice_guidance_scale));
        }
        const vid = (d?.voice_id ?? "").trim();
        if (vid) {
          setVoiceId(vid);
        } else {
          setVoiceId(firstVoiceId(data, nextEngine) || firstEdge || firstGoogle || vbeeVoice);
        }
        try {
          const vbee = await fetchJson<ApiResponse<{ url: string; api_key_set: boolean }>>("/settings/vbee-tts");
          setVbeeApiKeySet(Boolean(vbee.data?.api_key_set));
          setVbeeApiKey("");
        } catch {
          setVbeeApiKeySet(false);
          setVbeeApiKey("");
        }
      })
      .catch(() => {
        showToast.error("Không tải được danh sách giọng TTS.");
      })
      .finally(() => setLoadingOptions(false));
  }, [open]);

  const voices = options?.voices_by_engine[engine] ?? [];

  useEffect(() => {
    if (!voices.length) {
      return;
    }
    const has = voices.some((v) => v.id === voiceId);
    if (!has) {
      setVoiceId(voices[0].id);
    }
  }, [engine, voices, voiceId]);

  useEffect(() => {
    if (engine !== "vbee" || !options?.voices_by_engine.vbee?.[0]) {
      return;
    }
    setVoiceId(options.voices_by_engine.vbee[0].id);
  }, [engine, options]);

  const handleSaveDefaults = useCallback(async () => {
    setDefaultsSaving(true);
    try {
      await fetchJson<ApiResponse<unknown>>("/settings/tts-tool-defaults", {
        method: "POST",
        body: JSON.stringify({
          engine,
          voice_id: engine === "vbee" ? (voices[0]?.id ?? voiceId).trim() : voiceId.trim(),
          mode,
          omnivoice_num_step: omniNumStep,
          omnivoice_guidance_scale: omniGuidance,
        }),
      });
      showToast.success("Đã lưu mặc định TTS (engine, giọng, phạm vi).");
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Lưu mặc định thất bại.");
    } finally {
      setDefaultsSaving(false);
    }
  }, [engine, voiceId, voices, mode, omniNumStep, omniGuidance]);

  const handleSaveVbeeSettings = useCallback(async () => {
    if (!vbeeApiKeySet && !vbeeApiKey.trim()) {
      showToast.error("Nhập API key Vbee.");
      return;
    }
    setVbeeSaving(true);
    try {
      const response = await fetchJson<ApiResponse<{ url: string; api_key_set: boolean }>>("/settings/vbee-tts", {
        method: "POST",
        body: JSON.stringify({ api_key: vbeeApiKey }),
      });
      setVbeeApiKeySet(Boolean(response.data?.api_key_set));
      setVbeeApiKey("");
      showToast.success("Đã lưu API key Vbee.");
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không lưu được Vbee.");
    } finally {
      setVbeeSaving(false);
    }
  }, [vbeeApiKey, vbeeApiKeySet]);

  const handleRun = useCallback(async () => {
    if (engine !== "vbee" && !voiceId.trim()) {
      showToast.error("Chọn giọng đọc.");
      return;
    }
    setRunning(true);
    try {
      await fetchJson<ApiResponse<unknown>>(
        "/projects/current/tts/run",
        {
          method: "POST",
          body: JSON.stringify({
            mode,
            engine,
            voice_id: engine === "vbee" ? (voices[0]?.id ?? voiceId).trim() : voiceId.trim(),
            ...(engine === "omnivoice"
              ? {
                  omnivoice_num_step: omniNumStep,
                  omnivoice_guidance_scale: omniGuidance,
                }
              : {}),
          }),
          timeout: NO_TIMEOUT,
        },
      );
      showToast.success(mode === "all" ? "Đã tạo TTS bản gộp." : "Đã tạo TTS cho từng dòng.");
      onCompleted();
      onClose();
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "TTS thất bại.");
    } finally {
      setRunning(false);
    }
  }, [mode, engine, voiceId, voices, omniNumStep, omniGuidance, onCompleted, onClose]);

  const nonEmptyCount = frames.filter((f) => f.text.trim()).length;

  return (
    <Modal open={open} onClose={onClose} panelClassName="tts-tool-modal modern-popup" ariaLabelledBy="tts-modal-title">
      <div className="modal-header tts-tool-header">
        <div>
          <p className="section-label">Công cụ</p>
          <h2 id="tts-modal-title">Text-to-speech</h2>
          <p className="tts-tool-lead">
            Nội dung lấy từ các ô văn bản trong editor ({nonEmptyCount} dòng có chữ / {frames.length} dòng).
          </p>
        </div>
        <button
          type="button"
          className="close-btn modal-close"
          onClick={onClose}
          aria-label="Đóng"
          disabled={running || vbeeSaving}
        >
          ×
        </button>
      </div>

      <div className="modal-body tts-tool-body">
        {loadingOptions ? (
          <p className="tts-tool-muted">Đang tải engine &amp; giọng…</p>
        ) : (
          <>
            <div className="input-group-modern">
              <label htmlFor="tts-engine">Engine</label>
              <select
                id="tts-engine"
                className="modern-select"
                value={engine}
                onChange={(e) => setEngine(normalizeTtsEngine(e.target.value, options))}
              >
                {(options?.engines ?? []).map((en) => (
                  <option key={en.id} value={en.id}>
                    {en.name}
                  </option>
                ))}
              </select>
            </div>

            {engine === "vbee" ? (
              <div className="input-group-modern">
                <label>Giọng đọc</label>
                <p className="tts-vbee-voice-note">
                  <strong>Ngọc Huyền</strong>: giọng mặc định của Vbee.{" "}
                  <a href="https://documenter.getpostman.com/view/12951168/Uz5FHbSd" target="_blank" rel="noreferrer">
                    Tài liệu API
                  </a>
                </p>
                <div className="tts-vbee-key-row">
                  <input
                    type="password"
                    value={vbeeApiKey}
                    onChange={(event) => setVbeeApiKey(event.target.value)}
                    placeholder={vbeeApiKeySet ? "Để trống để giữ key đã lưu" : "Dán API key Vbee"}
                    autoComplete="off"
                    disabled={running || vbeeSaving}
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => void handleSaveVbeeSettings()}
                    disabled={running || vbeeSaving || (!vbeeApiKeySet && !vbeeApiKey.trim())}
                    loading={vbeeSaving}
                  >
                    Lưu key
                  </Button>
                </div>
                {vbeeApiKeySet ? (
                  <p className="tts-vbee-saved-note">Đã có key lưu. Nhập key mới nếu muốn thay.</p>
                ) : null}
              </div>
            ) : (
              <div className="input-group-modern">
                <label htmlFor="tts-voice">Giọng đọc</label>
                <select
                  id="tts-voice"
                  className="modern-select"
                  value={voiceId}
                  onChange={(e) => setVoiceId(e.target.value)}
                >
                  {voices.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.name}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {engine === "omnivoice" ? (
              <div className="input-group-modern tts-omni-advanced">
                <label htmlFor="tts-omni-step">
                  Số bước khử nhiễu (num_step): <strong>{omniNumStep}</strong>
                </label>
                <input
                  id="tts-omni-step"
                  type="range"
                  min={8}
                  max={64}
                  step={1}
                  value={omniNumStep}
                  onChange={(e) => setOmniNumStep(clampNumStep(Number(e.target.value)))}
                  disabled={running}
                />
                <p className="tts-tool-muted">
                  Thấp hơn = nhanh hơn (vd 16), cao hơn = mượt hơn (vd 48). Mặc định 32.
                </p>
                <label htmlFor="tts-omni-guidance">
                  Độ bám giọng mẫu (guidance_scale): <strong>{omniGuidance.toFixed(1)}</strong>
                </label>
                <input
                  id="tts-omni-guidance"
                  type="range"
                  min={0}
                  max={5}
                  step={0.1}
                  value={omniGuidance}
                  onChange={(e) => setOmniGuidance(clampGuidance(Number(e.target.value)))}
                  disabled={running}
                />
                <p className="tts-tool-muted">
                  Cao hơn = bám giọng mẫu chặt hơn (ít ngẫu nhiên). Mặc định 2.0.
                </p>
              </div>
            ) : null}

            <fieldset className="tts-mode-fieldset">
              <legend className="tts-legend">Phạm vi</legend>
              <label className="tts-radio-line">
                <input
                  type="radio"
                  name="tts-mode"
                  checked={mode === "all"}
                  onChange={() => setMode("all")}
                />
                <span>
                  <strong>Toàn bộ</strong>: ghép văn bản các dòng (giới hạn mềm ~20k ký tự, cắt tại chỗ ngắt dòng/khoảng trắng nếu dài).
                </span>
              </label>
              <label className="tts-radio-line">
                <input
                  type="radio"
                  name="tts-mode"
                  checked={mode === "per_frame"}
                  onChange={() => setMode("per_frame")}
                />
                <span>
                  <strong>Từng dòng</strong>: một file âm thanh cho mỗi dòng có chữ; lưu trong thư mục project (tts/).
                </span>
              </label>
            </fieldset>
          </>
        )}
      </div>

      <div className="modal-footer tts-tool-footer">
        <Button variant="ghost" onClick={onClose} disabled={running || vbeeSaving}>
          Đóng
        </Button>
        <Button
          type="button"
          variant="secondary"
          onClick={() => void handleSaveDefaults()}
          disabled={running || loadingOptions || vbeeSaving}
          loading={defaultsSaving}
        >
          Lưu mặc định
        </Button>
        <Button
          variant="primary"
          onClick={() => void handleRun()}
          disabled={running || loadingOptions || vbeeSaving || nonEmptyCount === 0}
          loading={running}
        >
          Chạy TTS
        </Button>
      </div>
    </Modal>
  );
}

/** URL phát file TTS trong project (đường dẫn tương đối từ API). */
export function ttsAssetUrl(relativePath: string): string {
  return `${getBackendUrl()}/assets/${encodeURIComponent(relativePath)}`;
}
