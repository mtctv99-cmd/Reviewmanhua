import { Field, Slider, TabProps } from "./_shared";
import { TtsOptions } from "../renderProfileApi";

type AudioTabProps = TabProps & {
  ttsOptions?: TtsOptions | null;
};

export function AudioTab({ store, ttsOptions }: AudioTabProps) {
  const { audio, tts, playback } = store.profile;
  const voices = ttsOptions?.voices_by_engine[tts.engine] ?? ttsOptions?.voices_by_engine["vbee"] ?? [];

  return (
    <div className="render-tab-grid">
      <Field label="Giọng đọc video" hint="Chọn giọng đọc cho video (được nạp từ Cấu hình Server TTS).">
        <select
          className="modern-select"
          value={tts.voice_id}
          onChange={(e) => store.setTtsField("voice_id", e.target.value)}
        >
          <option value="">— Mặc định từ Server TTS —</option>
          {voices.map((voice) => (
            <option key={voice.id} value={voice.id}>
              {voice.name} {voice.locale ? "(" + voice.locale + ")" : ""}
            </option>
          ))}
        </select>
      </Field>

      <Field
        label="Tốc độ phát & đọc"
        hint="Tốc độ đọc và nhịp chuyển cảnh của video (1.0x = chuẩn, 1.1x = nhanh vừa, 1.2x = nhanh)."
      >
        <Slider
          value={playback.speed}
          min={0.5}
          max={2}
          step={0.05}
          onChange={(next) => store.setPlaybackField("speed", next)}
          formatValue={(v) => `${v.toFixed(2)}x`}
          ariaLabel="Tốc độ phát & đọc"
        />
      </Field>

      <Field
        label="Khoảng lặng giữa frame"
        hint="Thêm khoảng nghỉ tự nhiên giữa các tranh."
      >
        <Slider
          value={audio.frame_silence_seconds}
          min={0}
          max={1.5}
          step={0.05}
          onChange={(next) => store.setAudioField("frame_silence_seconds", next)}
          formatValue={(v) => `${v.toFixed(2)}s`}
          ariaLabel="Khoảng lặng giữa frame"
        />
      </Field>

      <Field label="Âm lượng giọng đọc" hint="Âm lượng track giọng đọc TTS (100% là chuẩn).">
        <Slider
          value={audio.master_volume}
          min={0}
          max={1.5}
          step={0.05}
          onChange={(next) => store.setAudioField("master_volume", next)}
          formatValue={(v) => `${Math.round(v * 100)}%`}
          ariaLabel="Âm lượng giọng đọc"
        />
      </Field>
    </div>
  );
}
