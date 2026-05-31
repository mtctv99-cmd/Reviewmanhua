import { Field, TabProps } from "./_shared";

export function AnimationTab({ store }: TabProps) {
  const { animation } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field label="Bật zoom tự động (Ken Burns)">
        <input
          type="checkbox"
          checked={animation.auto_zoom_enabled}
          onChange={(e) => store.setAnimationField("auto_zoom_enabled", e.target.checked)}
        />
      </Field>
      <Field label="Mức zoom tối đa">
        <input
          type="range"
          min={0}
          max={0.2}
          step={0.01}
          value={animation.zoom_delta_max}
          onChange={(e) =>
            store.setAnimationField("zoom_delta_max", Number(e.target.value))
          }
          disabled={!animation.auto_zoom_enabled}
        />
        <span className="render-tab-field__value">
          {(animation.zoom_delta_max * 100).toFixed(0)}%
        </span>
      </Field>
      <Field label="Tốc độ zoom">
        <input
          type="range"
          min={0.5}
          max={2}
          step={0.1}
          value={animation.zoom_speed}
          onChange={(e) => store.setAnimationField("zoom_speed", Number(e.target.value))}
          disabled={!animation.auto_zoom_enabled}
        />
        <span className="render-tab-field__value">{animation.zoom_speed.toFixed(1)}x</span>
      </Field>
    </div>
  );
}
