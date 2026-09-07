import { LogoPosition } from "../RenderProfileTypes";

import { BrowsePathField, browseSingleFile, Field, Slider, TabProps, ToggleSwitch } from "./_shared";

export function LogoTab({ store }: TabProps) {
  const { logo } = store.profile;
  const enabled = logo.enabled;
  return (
    <div className="render-tab-grid">
      <Field label="Logo overlay" hint="Chèn logo cố định lên video.">
        <ToggleSwitch
          checked={enabled}
          onChange={(next) => store.setLogoField("enabled", next)}
          label={enabled ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt logo overlay"
        />
      </Field>
      <Field label="File logo (PNG/WebP)">
        <BrowsePathField
          value={logo.file_path}
          disabled={!enabled}
          placeholder="Đường dẫn file logo"
          buttonTitle="Chọn file logo PNG/WebP"
          onChange={(next) => store.setLogoField("file_path", next)}
          onBrowse={() =>
            browseSingleFile("Chọn logo", [
              { name: "Ảnh logo", extensions: ["png", "webp", "jpg", "jpeg"] },
            ])
          }
        />
      </Field>
      <Field label="Vị trí">
        <select
          className="modern-select"
          value={logo.position}
          disabled={!enabled}
          onChange={(e) => store.setLogoField("position", e.target.value as LogoPosition)}
        >
          <option value="br">Dưới phải</option>
          <option value="bl">Dưới trái</option>
          <option value="tr">Trên phải</option>
          <option value="tl">Trên trái</option>
        </select>
      </Field>
      <Field label="Lề (px)">
        <input
          className="input"
          type="number"
          min={0}
          max={200}
          step={1}
          value={logo.margin_px}
          disabled={!enabled}
          onChange={(e) => store.setLogoField("margin_px", Number(e.target.value))}
        />
      </Field>
      <Field label="Kích thước tối đa">
        <Slider
          value={logo.max_width_pct}
          min={5}
          max={45}
          step={1}
          disabled={!enabled}
          onChange={(next) => store.setLogoField("max_width_pct", next)}
          formatValue={(v) => `${v.toFixed(0)}%`}
          ariaLabel="Kích thước tối đa của logo theo % chiều ngang"
        />
      </Field>
    </div>
  );
}
