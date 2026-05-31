import { LogoPosition } from "../RenderProfileTypes";

import { browseSingleFile, Field, TabProps } from "./_shared";

export function LogoTab({ store }: TabProps) {
  const { logo } = store.profile;
  return (
    <div className="render-tab-grid">
      <Field label="Bật logo overlay">
        <input
          type="checkbox"
          checked={logo.enabled}
          onChange={(e) => store.setLogoField("enabled", e.target.checked)}
        />
      </Field>
      <Field label="File logo (PNG/WebP)">
        <div className="render-tab-browse">
          <input
            value={logo.file_path}
            onChange={(e) => store.setLogoField("file_path", e.target.value)}
            placeholder="Đường dẫn file logo"
            disabled={!logo.enabled}
          />
          <button
            type="button"
            disabled={!logo.enabled}
            onClick={async () => {
              const picked = await browseSingleFile("Chọn logo", [
                { name: "Ảnh logo", extensions: ["png", "webp", "jpg", "jpeg"] },
              ]);
              if (picked) store.setLogoField("file_path", picked);
            }}
          >
            Chọn…
          </button>
        </div>
      </Field>
      <Field label="Vị trí">
        <select
          value={logo.position}
          onChange={(e) => store.setLogoField("position", e.target.value as LogoPosition)}
          disabled={!logo.enabled}
        >
          <option value="br">Dưới phải</option>
          <option value="bl">Dưới trái</option>
          <option value="tr">Trên phải</option>
          <option value="tl">Trên trái</option>
        </select>
      </Field>
      <Field label="Lề (px)">
        <input
          type="number"
          min={0}
          max={200}
          step={1}
          value={logo.margin_px}
          onChange={(e) => store.setLogoField("margin_px", Number(e.target.value))}
          disabled={!logo.enabled}
        />
      </Field>
      <Field label="Kích thước tối đa (% chiều ngang)">
        <input
          type="range"
          min={5}
          max={45}
          step={1}
          value={logo.max_width_pct}
          onChange={(e) => store.setLogoField("max_width_pct", Number(e.target.value))}
          disabled={!logo.enabled}
        />
        <span className="render-tab-field__value">{logo.max_width_pct.toFixed(0)}%</span>
      </Field>
    </div>
  );
}
