import { TransitionType } from "../RenderProfileTypes";

import { Field, Slider, TabProps } from "./_shared";

export function TransitionTab({ store }: TabProps) {
  const { transition } = store.profile;
  const isNone = transition.type === "none";
  return (
    <div className="render-tab-grid">
      <Field label="Kiểu chuyển cảnh">
        <select
          className="modern-select"
          value={transition.type}
          onChange={(e) =>
            store.setTransitionField("type", e.target.value as TransitionType)
          }
        >
          <option value="none">Không</option>
          <option value="fade">Mờ dần (fade)</option>
        </select>
      </Field>
      <Field label="Thời lượng">
        <Slider
          value={transition.duration}
          min={0}
          max={1}
          step={0.05}
          disabled={isNone}
          onChange={(next) => store.setTransitionField("duration", next)}
          formatValue={(v) => `${v.toFixed(2)}s`}
          ariaLabel="Thời lượng chuyển cảnh"
        />
      </Field>
    </div>
  );
}
