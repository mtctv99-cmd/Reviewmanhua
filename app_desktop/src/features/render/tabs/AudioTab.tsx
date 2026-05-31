import { Field, TabProps } from "./_shared";

export function AudioTab({ store }: TabProps) {
  const { audio } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field label="Khoảng lặng giữa frame (giây)">
        <input
          type="range"
          min={0}
          max={3}
          step={0.05}
          value={audio.frame_silence_seconds}
          onChange={(e) =>
            store.setAudioField("frame_silence_seconds", Number(e.target.value))
          }
        />
        <span className="render-tab-field__value">
          {audio.frame_silence_seconds.toFixed(2)}s
        </span>
      </Field>
      <Field label="Âm lượng tổng">
        <input
          type="range"
          min={0}
          max={1.5}
          step={0.05}
          value={audio.master_volume}
          onChange={(e) => store.setAudioField("master_volume", Number(e.target.value))}
        />
        <span className="render-tab-field__value">
          {Math.round(audio.master_volume * 100)}%
        </span>
      </Field>
    </div>
  );
}
