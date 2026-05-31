import { TransitionType } from "../RenderProfileTypes";

import { Field, TabProps } from "./_shared";

export function TransitionTab({ store }: TabProps) {
  const { transition } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field label="Kiểu chuyển cảnh">
        <select
          value={transition.type}
          onChange={(e) =>
            store.setTransitionField("type", e.target.value as TransitionType)
          }
        >
          <option value="none">Không</option>
          <option value="fade">Mờ dần (fade)</option>
          <option value="wipe" disabled>
            Wipe (sắp có)
          </option>
          <option value="slide" disabled>
            Slide (sắp có)
          </option>
          <option value="dissolve" disabled>
            Dissolve (sắp có)
          </option>
        </select>
      </Field>
      <Field label="Thời lượng (giây)">
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={transition.duration}
          onChange={(e) => store.setTransitionField("duration", Number(e.target.value))}
          disabled={transition.type === "none"}
        />
        <span className="render-tab-field__value">{transition.duration.toFixed(2)}s</span>
      </Field>
    </div>
  );
}
