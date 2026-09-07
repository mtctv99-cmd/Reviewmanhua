import { BackgroundMode } from "../RenderProfileTypes";

import { Field, Slider, TabProps } from "./_shared";

export function BackgroundTab({ store }: TabProps) {
  const { background } = store.profile;
  const isBlur = background.mode === "blur";
  return (
    <div className="render-tab-grid">
      <Field label="Chế độ nền">
        <select
          className="modern-select"
          value={background.mode}
          onChange={(e) => store.setBackgroundField("mode", e.target.value as BackgroundMode)}
        >
          <option value="blur">Làm mờ ảnh chính</option>
        </select>
      </Field>
      <Field label="Độ mờ (luma)">
        <Slider
          value={background.blur_luma}
          min={0}
          max={60}
          step={1}
          disabled={!isBlur}
          onChange={(next) => store.setBackgroundField("blur_luma", next)}
          formatValue={(v) => `${v}`}
          ariaLabel="Độ mờ luma"
        />
      </Field>
      <Field label="Độ mờ (chroma)">
        <Slider
          value={background.blur_chroma}
          min={0}
          max={20}
          step={1}
          disabled={!isBlur}
          onChange={(next) => store.setBackgroundField("blur_chroma", next)}
          formatValue={(v) => `${v}`}
          ariaLabel="Độ mờ chroma"
        />
      </Field>
    </div>
  );
}
