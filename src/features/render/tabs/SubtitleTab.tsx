import { Field, Slider, TabProps, ToggleSwitch } from "./_shared";

export function SubtitleTab({ store }: TabProps) {
  const { subtitle } = store.profile;
  const enabled = subtitle.enabled;

  return (
    <div className="render-tab">
      <Field label="Bật phụ đề">
        <ToggleSwitch
          checked={enabled}
          onChange={(next) => store.setSubtitleField("enabled", next)}
          label={enabled ? "Đang bật" : "Đang tắt"}
        />
      </Field>
      <div className="render-tab-group">
        <Field label="Kích thước chữ (px)">
          <Slider
            value={subtitle.size}
            min={12}
            max={100}
            step={1}
            disabled={!enabled}
            onChange={(next) => store.setSubtitleField("size", next)}
            formatValue={(v) => `${v}px`}
          />
        </Field>
        <Field label="Màu chữ (Hex)">
          <input
            className="input"
            type="text"
            value={subtitle.color}
            disabled={!enabled}
            onChange={(e) => store.setSubtitleField("color", e.target.value)}
          />
        </Field>
        <Field label="Hiệu ứng viền">
          <ToggleSwitch
            checked={subtitle.stroke}
            disabled={!enabled}
            onChange={(next) => store.setSubtitleField("stroke", next)}
            label={subtitle.stroke ? "Viền đen nổi bật" : "Không có"}
          />
        </Field>
        <Field label="Vị trí">
          <select
            className="modern-select"
            value={subtitle.position}
            disabled={!enabled}
            onChange={(e) => store.setSubtitleField("position", e.target.value as "top" | "bottom")}
          >
            <option value="bottom">Cạnh dưới</option>
            <option value="top">Cạnh trên</option>
          </select>
        </Field>
        <Field label="Font chữ (Tên File)">
          <input
            className="input"
            type="text"
            value={subtitle.font}
            disabled={!enabled}
            placeholder="Mặc định hệ thống"
            onChange={(e) => store.setSubtitleField("font", e.target.value)}
          />
        </Field>
      </div>
      <p className="render-tab-hint" style={{ marginTop: "1rem" }}>
        Lưu ý: Phụ đề sẽ được tự động đồng bộ thời gian (sync) dựa trên lời thoại sinh ra từ AI Text-to-Speech (TTS). Backend đang áp dụng tính năng này (Phase 2).
      </p>
    </div>
  );
}
