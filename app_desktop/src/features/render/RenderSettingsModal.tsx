import { useCallback, useEffect, useState } from "react";

import { fetchJson, requireDesktopBridge } from "../../api/client";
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

type TtsEngine = "edge" | "google" | "vbee" | "f5_vivoice";

type TtsDefaults = {
  engine: string;
  voice_id: string;
  mode: "all" | "per_frame";
  f5_model_dir?: string;
  f5_ref_audio_path?: string;
  f5_ref_text?: string;
};

function isTtsEngineId(value: unknown): value is TtsEngine {
  return value === "edge" || value === "google" || value === "vbee" || value === "f5_vivoice";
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

export type RenderToolDefaults = {
  logo_enabled: boolean;
  logo_file_path: string;
  logo_position: "br" | "bl" | "tr" | "tl";
  logo_margin_px: number;
  logo_max_width_pct: number;
  frame_silence_seconds?: number;
  auto_zoom_enabled?: boolean;
};

type RenderSettingsModalProps = {
  open: boolean;
  onClose: () => void;
  frames: { index: number; text: string }[];
  canRender: boolean;
  /** Đã lưu cài đặt + bắt đầu job render (parent gọi POST /pipeline/render-video). */
  onRenderStarted: () => void;
  onOpenTtsSettings?: () => void | Promise<void>;
};

export function RenderSettingsModal({
  open,
  onClose,
  frames,
  canRender,
  onRenderStarted,
  onOpenTtsSettings,
}: RenderSettingsModalProps) {
  const [options, setOptions] = useState<TtsOptions | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const [engine, setEngine] = useState<TtsEngine>("edge");
  const [voiceId, setVoiceId] = useState("");
  const [mode, setMode] = useState<"all" | "per_frame">("per_frame");

  const [logoEnabled, setLogoEnabled] = useState(false);
  const [logoPath, setLogoPath] = useState("");
  const [logoPosition, setLogoPosition] = useState<"br" | "bl" | "tr" | "tl">("br");
  const [logoMargin, setLogoMargin] = useState(16);
  const [logoMaxW, setLogoMaxW] = useState(12);
  const [frameSilence, setFrameSilence] = useState(0.35);
  const [autoZoomEnabled, setAutoZoomEnabled] = useState(true);

  useEffect(() => {
    if (!open) {
      return;
    }
    setLoading(true);
    (async () => {
      try {
        const [optRes, ttsDef, renderDef] = await Promise.all([
          fetchJson<ApiResponse<TtsOptions>>("/tts/options"),
          fetchJson<ApiResponse<TtsDefaults>>("/settings/tts-tool-defaults"),
          fetchJson<ApiResponse<RenderToolDefaults>>("/settings/render-tool-defaults"),
        ]);
        const data = optRes.data;
        if (data) {
          setOptions(data);
          const edgeList = data.voices_by_engine.edge ?? [];
          const vi = edgeList.find((v) => v.id.includes("vi-VN") || v.locale?.startsWith("vi"));
          const firstEdge = vi?.id ?? edgeList[0]?.id ?? "";
          const d = ttsDef.data;
          const nextEngine = normalizeTtsEngine(d?.engine, data);
          setEngine(nextEngine);
          if (d?.mode === "all" || d?.mode === "per_frame") {
            setMode(d.mode);
          }
          const vid = (d?.voice_id ?? "").trim();
          if (vid) {
            setVoiceId(vid);
          } else {
            setVoiceId(
              firstVoiceId(data, nextEngine) ||
                firstEdge ||
                data.voices_by_engine.google?.[0]?.id ||
                data.voices_by_engine.vbee?.[0]?.id ||
                "",
            );
          }
        }
        const r = renderDef.data;
        if (r) {
          setLogoEnabled(Boolean(r.logo_enabled));
          setLogoPath((r.logo_file_path ?? "").trim());
          const p = r.logo_position;
          if (p === "br" || p === "bl" || p === "tr" || p === "tl") {
            setLogoPosition(p);
          }
          setLogoMargin(typeof r.logo_margin_px === "number" ? r.logo_margin_px : 16);
          setLogoMaxW(typeof r.logo_max_width_pct === "number" ? r.logo_max_width_pct : 12);
          setFrameSilence(
            typeof r.frame_silence_seconds === "number" ? r.frame_silence_seconds : 0.35,
          );
          setAutoZoomEnabled(r.auto_zoom_enabled !== false);
        }
      } catch {
        showToast.error("Không tải được cài đặt render / TTS.");
      } finally {
        setLoading(false);
      }
    })().catch(() => {
      setLoading(false);
    });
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

  const persistAll = useCallback(async (): Promise<boolean> => {
    if (logoEnabled && !logoPath.trim()) {
      showToast.error("Bật logo: chọn file PNG/WebP (hoặc tắt logo).");
      return false;
    }
    try {
      await fetchJson<ApiResponse<unknown>>("/settings/tts-tool-defaults", {
        method: "POST",
        body: JSON.stringify({
          engine,
          voice_id: engine === "vbee" ? (voices[0]?.id ?? voiceId).trim() : voiceId.trim(),
          mode,
        }),
      });
      await fetchJson<ApiResponse<unknown>>("/settings/render-tool-defaults", {
        method: "POST",
        body: JSON.stringify({
          logo_enabled: logoEnabled,
          logo_file_path: logoPath.trim(),
          logo_position: logoPosition,
          logo_margin_px: logoMargin,
          logo_max_width_pct: logoMaxW,
          frame_silence_seconds: frameSilence,
          auto_zoom_enabled: autoZoomEnabled,
        }),
      });
      return true;
    } catch (reason) {
      showToast.error(reason instanceof Error ? reason.message : "Không lưu được cài đặt.");
      return false;
    }
  }, [
    engine,
    voiceId,
    voices,
    mode,
    logoEnabled,
    logoPath,
    logoPosition,
    logoMargin,
    logoMaxW,
    frameSilence,
    autoZoomEnabled,
  ]);

  const handleSaveOnly = useCallback(async () => {
    setSaving(true);
    try {
      const ok = await persistAll();
      if (ok) {
        showToast.success("Đã lưu cài đặt render & TTS.");
      }
    } finally {
      setSaving(false);
    }
  }, [persistAll]);

  const handleStartRender = useCallback(async () => {
    if (!canRender) {
      showToast.error("Cần ít nhất một khung có chữ và ảnh/video.");
      return;
    }
    setSaving(true);
    try {
      const ok = await persistAll();
      if (!ok) {
        return;
      }
      onRenderStarted();
      onClose();
    } finally {
      setSaving(false);
    }
  }, [canRender, persistAll, onRenderStarted, onClose]);

  const browseLogo = useCallback(async () => {
    try {
      const resp = await requireDesktopBridge("Chọn logo").browseFiles({
        filters: [{ name: "Ảnh logo", extensions: ["png", "webp", "jpg", "jpeg"] }],
        multiple: false,
      });
      if (resp.ok && resp.paths && resp.paths.length > 0) {
        setLogoPath(resp.paths[0] ?? "");
      }
    } catch {
      showToast.error("Không chọn được file.");
    }
  }, []);

  const nonEmptyCount = frames.filter((f) => f.text.trim()).length;

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="render-settings-modal modern-popup"
      ariaLabelledBy="render-settings-title"
    >
      <div className="modal-header render-settings-header">
        <div>
          <p className="section-label">Công cụ</p>
          <h2 id="render-settings-title">Thiết lập render video</h2>
          <p className="render-settings-lead">
            TTS (giọng mặc định khi render), logo watermark, và chỗ mở rộng sau. Video xuất vào thư mục{" "}
            <code>render/</code> trong project.
          </p>
        </div>
        <button type="button" className="close-btn modal-close" onClick={onClose} aria-label="Đóng">
          ×
        </button>
      </div>

      <div className="modal-body render-settings-body">
        {loading ? (
          <p className="render-settings-muted">Đang tải cài đặt…</p>
        ) : (
          <>
            <section className="render-settings-section">
              <h3 className="render-settings-h3">Giọng TTS (render)</h3>
              <p className="render-settings-hint">
                Render dùng chế độ <strong>từng dòng</strong> để khớp từng khung. Chỉnh giọng ở đây nếu chưa mở công cụ
                TTS — hoặc sau đó bấm «Lưu cài đặt».
              </p>
              <div className="input-group-modern">
                <label htmlFor="render-tts-engine">Engine</label>
                <select
                  id="render-tts-engine"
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
                  <label>Giọng Vbee</label>
                  <p className="tts-vbee-voice-note">
                    <strong>Ngọc Huyền</strong> — API key lưu trong công cụ TTS.{" "}
                    {onOpenTtsSettings ? (
                      <button type="button" className="render-settings-linkish" onClick={() => void onOpenTtsSettings()}>
                        Mở TTS
                      </button>
                    ) : null}
                  </p>
                </div>
              ) : (
                <div className="input-group-modern">
                  <label htmlFor="render-tts-voice">Giọng đọc</label>
                  <select
                    id="render-tts-voice"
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

              <fieldset className="tts-mode-fieldset render-settings-tts-mode">
                <legend className="tts-legend">Mặc định lưu (công cụ TTS)</legend>
                <label className="tts-radio-line">
                  <input type="radio" name="render-tts-mode" checked={mode === "all"} onChange={() => setMode("all")} />
                  <span>
                    <strong>Toàn bộ</strong> — khi bạn mở công cụ TTS và chạy «Toàn bộ».
                  </span>
                </label>
                <label className="tts-radio-line">
                  <input
                    type="radio"
                    name="render-tts-mode"
                    checked={mode === "per_frame"}
                    onChange={() => setMode("per_frame")}
                  />
                  <span>
                    <strong>Từng dòng</strong> — khớp với render video (khuyến nghị).
                  </span>
                </label>
              </fieldset>
            </section>

            <section className="render-settings-section">
              <h3 className="render-settings-h3">Logo (watermark)</h3>
              <label className="render-settings-check">
                <input type="checkbox" checked={logoEnabled} onChange={(e) => setLogoEnabled(e.target.checked)} />
                <span>Gắn logo lên video đã ghép (PNG trong suốt khuyến nghị)</span>
              </label>
              <div className="input-group-modern">
                <label htmlFor="render-logo-path">Đường dẫn file</label>
                <div className="render-settings-logo-row">
                  <input
                    id="render-logo-path"
                    className="render-settings-path-input"
                    value={logoPath}
                    onChange={(e) => setLogoPath(e.target.value)}
                    placeholder="Đường dẫn đầy đủ tới PNG/WebP, hoặc bấm Chọn file…"
                  />
                  <Button type="button" variant="secondary" onClick={() => void browseLogo()}>
                    Chọn file…
                  </Button>
                </div>
              </div>
              <div className="input-group-modern">
                <label htmlFor="render-logo-pos">Vị trí</label>
                <select
                  id="render-logo-pos"
                  className="modern-select"
                  value={logoPosition}
                  onChange={(e) => setLogoPosition(e.target.value as "br" | "bl" | "tr" | "tl")}
                >
                  <option value="br">Góc phải dưới</option>
                  <option value="bl">Góc trái dưới</option>
                  <option value="tr">Góc phải trên</option>
                  <option value="tl">Góc trái trên</option>
                </select>
              </div>
              <div className="render-settings-two-col">
                <div className="input-group-modern">
                  <label htmlFor="render-logo-margin">Lề (px)</label>
                  <input
                    id="render-logo-margin"
                    type="number"
                    min={0}
                    max={120}
                    className="modern-select"
                    value={logoMargin}
                    onChange={(e) => setLogoMargin(Number.parseInt(e.target.value, 10) || 0)}
                  />
                </div>
                <div className="input-group-modern">
                  <label htmlFor="render-logo-w">Rộng tối đa (% khung)</label>
                  <input
                    id="render-logo-w"
                    type="number"
                    min={5}
                    max={45}
                    step={1}
                    className="modern-select"
                    value={logoMaxW}
                    onChange={(e) => setLogoMaxW(Number.parseFloat(e.target.value) || 12)}
                  />
                </div>
              </div>
            </section>

            <section className="render-settings-section">
              <h3 className="render-settings-h3">Nhịp frame</h3>
              <label className="render-settings-check">
                <input
                  type="checkbox"
                  checked={autoZoomEnabled}
                  onChange={(e) => setAutoZoomEnabled(e.target.checked)}
                />
                <span>Tự zoom nhẹ nếu frame chưa có chấm đỏ thủ công</span>
              </label>
              <div className="input-group-modern">
                <label htmlFor="render-frame-silence">Khoảng lặng sau mỗi frame (giây)</label>
                <input
                  id="render-frame-silence"
                  type="number"
                  min={0}
                  max={3}
                  step={0.05}
                  className="modern-select"
                  value={frameSilence}
                  onChange={(e) => setFrameSilence(Number.parseFloat(e.target.value) || 0)}
                />
              </div>
            </section>

            <section className="render-settings-section render-settings-future">
              <h3 className="render-settings-h3">Sau này</h3>
              <p className="render-settings-muted">
                Có thể bổ sung: nhạc nền, intro/outro, preset độ phân giải, v.v. — cùng màn hình này.
              </p>
            </section>

            <p className="render-settings-frame-note">
              {nonEmptyCount} dòng có chữ / {frames.length} khung — render chỉ dùng khung có đủ ảnh + chữ + TTS.
            </p>
          </>
        )}
      </div>

      <div className="modal-footer render-settings-footer">
        <Button type="button" variant="ghost" onClick={onClose} disabled={saving}>
          Đóng
        </Button>
        <Button type="button" variant="secondary" onClick={() => void handleSaveOnly()} disabled={saving || loading}>
          Lưu cài đặt
        </Button>
        <Button
          type="button"
          variant="primary"
          onClick={() => void handleStartRender()}
          disabled={saving || loading || !canRender}
        >
          Bắt đầu render
        </Button>
      </div>
    </Modal>
  );
}
