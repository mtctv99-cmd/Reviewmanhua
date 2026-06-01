import { Field, Slider, TabProps } from "./_shared";

export function AudioTab({ store }: TabProps) {
  const { audio } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field
        label="Khoảng lặng giữa frame"
        hint="Thêm khoảng lặng giữa các frame để tránh cảm giác liền mạch."
      >
        <Slider
          value={audio.frame_silence_seconds}
          min={0}
          max={3}
          step={0.05}
          onChange={(next) => store.setAudioField("frame_silence_seconds", next)}
          formatValue={(v) => `${v.toFixed(2)}s`}
          ariaLabel="Khoảng lặng giữa frame"
        />
      </Field>
      <Field label="Âm lượng tổng" hint="Áp dụng cho toàn bộ track âm thanh.">
        <Slider
          value={audio.master_volume}
          min={0}
          max={1.5}
          step={0.05}
          onChange={(next) => store.setAudioField("master_volume", next)}
          formatValue={(v) => `${Math.round(v * 100)}%`}
          ariaLabel="Âm lượng tổng"
        />
      </Field>
    </div>
  );
}
