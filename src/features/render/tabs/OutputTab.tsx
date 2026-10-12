import { FpsValue, QualityPreset, ResolutionId } from "../RenderProfileTypes";

import { Field, TabProps } from "./_shared";

export function OutputTab({ store }: TabProps) {
  const { output } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field label="Độ phân giải">
        <select
          className="modern-select"
          value={output.resolution}
          onChange={(e) =>
            store.setOutputField("resolution", e.target.value as ResolutionId)
          }
        >
          <option value="720p">720p (HD)</option>
        </select>
      </Field>
      <Field label="FPS">
        <select
          className="modern-select"
          value={output.fps}
          onChange={(e) =>
            store.setOutputField("fps", Number(e.target.value) as FpsValue)
          }
        >
          <option value={24}>24 fps (nhanh nhất, kiểu điện ảnh)</option>
          <option value={25}>25 fps</option>
          <option value={30}>30 fps</option>
          <option value={60}>60 fps</option>
        </select>
      </Field>
      <Field label="Chất lượng">
        <select
          className="modern-select"
          value={output.quality_preset}
          onChange={(e) =>
            store.setOutputField("quality_preset", e.target.value as QualityPreset)
          }
        >
          <option value="fast">Nhanh (CRF 26, truyện 720p)</option>
          <option value="balanced">Cân bằng</option>
          <option value="high">Cao</option>
        </select>
      </Field>
    </div>
  );
}
