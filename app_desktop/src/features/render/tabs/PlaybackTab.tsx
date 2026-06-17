import { Field, Slider, TabProps } from "./_shared";

export function PlaybackTab({ store }: TabProps) {
  const { playback } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field
        label="Tốc độ video"
        hint="Điều chỉnh tốc độ phát của video final. 1x = bình thường, 2x = nhanh gấp đôi."
      >
        <Slider
          value={playback.speed}
          min={0.5}
          max={2}
          step={0.1}
          onChange={(next) => store.setPlaybackField("speed", next)}
          formatValue={(v) => `${v.toFixed(1)}x`}
          ariaLabel="Tốc độ video"
        />
      </Field>
    </div>
  );
}
