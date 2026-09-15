import { Field, Slider, TabProps, ToggleSwitch } from "./_shared";

export function AnimationTab({ store }: TabProps) {
  const { animation } = store.profile;
  const enabled = animation.auto_zoom_enabled;
  return (
    <div className="render-tab-grid">
      <Field
        label="Zoom tự động (Ken Burns)"
        hint="Phóng to nhẹ theo thời gian để frame tĩnh trông sống động."
      >
        <ToggleSwitch
          checked={enabled}
          onChange={(next) => store.setAnimationField("auto_zoom_enabled", next)}
          label={enabled ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt hiệu ứng Ken Burns"
        />
      </Field>
      <Field
        label="Mức zoom tối đa"
        hint="Tỷ lệ phóng to tối đa trong suốt thời gian hiển thị khung (0% đến 25%). Khuyên dùng 8%."
      >
        <Slider
          value={animation.zoom_delta_max}
          min={0}
          max={1}
          step={0.01}
          disabled={!enabled}
          onChange={(next) => store.setAnimationField("zoom_delta_max", next)}
          formatValue={(v) => `${(v * 100).toFixed(0)}%`}
          ariaLabel="Mức zoom tối đa"
        />
      </Field>
      <Field label="Tốc độ zoom">
        <Slider
          value={animation.zoom_speed}
          min={0.5}
          max={2}
          step={0.1}
          disabled={!enabled}
          onChange={(next) => store.setAnimationField("zoom_speed", next)}
          formatValue={(v) => `${v.toFixed(1)}x`}
          ariaLabel="Tốc độ zoom"
        />
      </Field>
      <Field
        label="Lật ảnh ngang (Mirror)"
        hint="Lật ngược ảnh theo chiều ngang khi tạo frame tĩnh và dựng video (hỗ trợ kháng bản quyền)."
      >
        <ToggleSwitch
          checked={animation.flip_horizontal}
          onChange={(next) => store.setAnimationField("flip_horizontal", next)}
          label={animation.flip_horizontal ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt lật ảnh ngang"
        />
      </Field>
    </div>
  );
}
