import { BackgroundMode } from "../RenderProfileTypes";

import { Field, TabProps } from "./_shared";

export function BackgroundTab({ store }: TabProps) {
  const { background } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field label="Chế độ nền">
        <select
          value={background.mode}
          onChange={(e) => store.setBackgroundField("mode", e.target.value as BackgroundMode)}
        >
          <option value="blur">Làm mờ ảnh chính</option>
          <option value="solid" disabled>
            Màu đặc (sắp có)
          </option>
          <option value="image" disabled>
            Ảnh nền (sắp có)
          </option>
        </select>
      </Field>
      <Field label="Độ mờ (luma)">
        <input
          type="range"
          min={0}
          max={60}
          step={1}
          value={background.blur_luma}
          onChange={(e) => store.setBackgroundField("blur_luma", Number(e.target.value))}
          disabled={background.mode !== "blur"}
        />
        <span className="render-tab-field__value">{background.blur_luma}</span>
      </Field>
      <Field label="Độ mờ (chroma)">
        <input
          type="range"
          min={0}
          max={20}
          step={1}
          value={background.blur_chroma}
          onChange={(e) => store.setBackgroundField("blur_chroma", Number(e.target.value))}
          disabled={background.mode !== "blur"}
        />
        <span className="render-tab-field__value">{background.blur_chroma}</span>
      </Field>
    </div>
  );
}
