import { Field, Slider, TabProps, ToggleSwitch } from "./_shared";

export function AntiCopyrightTab({ store }: TabProps) {
  const ac = store.profile.anti_copyright;
  return (
    <div className="render-tab-grid">
      <Field
        label="Bật chống nhận diện bản quyền"
        hint="Áp dụng bộ lọc phá fingerprint ảnh khi dựng video. Bot Content ID sẽ khó khớp frame."
      >
        <ToggleSwitch
          checked={ac.enabled}
          onChange={(next) => store.setAntiCopyrightField("enabled", next)}
          label={ac.enabled ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt chống nhận diện"
        />
      </Field>
      <Field
        label="Hạt nhiễu (Film Grain)"
        hint="Thêm nhiễu ngẫu nhiên phá vỡ DCT hash. Giá trị 5-12 là đủ, cao hơn sẽ thấy rõ hạt."
      >
        <Slider
          value={ac.grain_strength}
          min={0}
          max={25}
          step={1}
          disabled={!ac.enabled}
          onChange={(next) => store.setAntiCopyrightField("grain_strength", next)}
          formatValue={(v) => `${v}`}
          ariaLabel="Mức nhiễu"
        />
      </Field>
      <Field
        label="Chỉnh lệch màu (Color Shift)"
        hint="Tăng nhẹ contrast + saturation để phá biểu đồ histogram màu gốc."
      >
        <ToggleSwitch
          checked={ac.color_shift}
          onChange={(next) => store.setAntiCopyrightField("color_shift", next)}
          disabled={!ac.enabled}
          label={ac.color_shift ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt chỉnh lệch màu"
        />
      </Field>
      <Field
        label="Làm tối 4 góc (Vignette)"
        hint="Thay đổi phân bố sáng tối toàn khung hình, bot khó khớp vùng rìa."
      >
        <ToggleSwitch
          checked={ac.vignette}
          onChange={(next) => store.setAntiCopyrightField("vignette", next)}
          disabled={!ac.enabled}
          label={ac.vignette ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt vignette"
        />
      </Field>
      <Field
        label="Micro-crop (Phóng to 104%)"
        hint="Cắt 2% viền mỗi bên, bot lệch tỷ lệ bounding box so với ảnh gốc."
      >
        <ToggleSwitch
          checked={ac.micro_crop}
          onChange={(next) => store.setAntiCopyrightField("micro_crop", next)}
          disabled={!ac.enabled}
          label={ac.micro_crop ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt micro-crop"
        />
      </Field>
    </div>
  );
}
