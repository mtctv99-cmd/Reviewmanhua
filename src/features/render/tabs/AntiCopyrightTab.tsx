import { Button } from "../../../components/ui";
import { BrowsePathField, browseSingleFile, Field, Slider, TabProps, ToggleSwitch } from "./_shared";

export function AntiCopyrightTab({ store }: TabProps) {
  const ac = store.profile.anti_copyright;

  return (
    <div className="render-tab-grid">
      <Field
        label="Bật chống nhận diện bản quyền"
        hint="Áp dụng bộ lọc đa tầng phá fingerprint ảnh khi dựng video. Bot Content ID sẽ khó khớp frame."
      >
        <ToggleSwitch
          checked={ac.enabled}
          onChange={(next) => store.setAntiCopyrightField("enabled", next)}
          label={ac.enabled ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt chống nhận diện"
        />
      </Field>

      <Field
        label="Mức độ lách (Presets)"
        hint="Chọn nhanh cấu hình tối ưu sẵn theo nhu cầu."
      >
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <Button
            size="sm"
            variant={ac.preset === "gentle" ? "primary" : "secondary"}
            disabled={!ac.enabled}
            onClick={() => store.applyAntiCopyrightPreset("gentle")}
            title="Grain 8, crop 4%, lệch màu nhẹ, giữ nguyên thẩm mỹ"
          >
            Nhẹ (An toàn)
          </Button>
          <Button
            size="sm"
            variant={ac.preset === "medium" ? "primary" : "secondary"}
            disabled={!ac.enabled}
            onClick={() => store.applyAntiCopyrightPreset("medium")}
            title="Grain 12, crop 6%, lệch màu + hue shift, tối 4 góc"
          >
            Vừa (Khuyên dùng)
          </Button>
          <Button
            size="sm"
            variant={ac.preset === "aggressive" ? "primary" : "secondary"}
            disabled={!ac.enabled}
            onClick={() => store.applyAntiCopyrightPreset("aggressive")}
            title="Grain 18, crop 8%, lệch màu mạnh, hue 5°, tối 4 góc sâu"
          >
            Mạnh (Triệt để)
          </Button>
        </div>
      </Field>

      <Field
        label="Hạt nhiễu (Film Grain)"
        hint="Thêm nhiễu ngẫu nhiên phá vỡ DCT hash. Mức 8-12 vừa mắt, mức 16-25 phá quét bot tối đa."
      >
        <Slider
          value={ac.grain_strength}
          min={0}
          max={30}
          step={1}
          disabled={!ac.enabled}
          onChange={(next) => {
            store.setAntiCopyrightField("grain_strength", next);
          }}
          formatValue={(v) => `${v}`}
          ariaLabel="Mức nhiễu"
        />
      </Field>

      <Field
        label="Micro-crop viền (Phóng to tỷ lệ)"
        hint="Cắt viền mỗi bên và phóng to lại, làm bot lệch hoàn toàn bounding box nhận diện."
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          <ToggleSwitch
            checked={ac.micro_crop}
            onChange={(next) => store.setAntiCopyrightField("micro_crop", next)}
            disabled={!ac.enabled}
            label={ac.micro_crop ? `Đang bật (cắt ${ac.crop_percent || 4}%)` : "Đang tắt"}
            title="Bật/tắt micro-crop"
          />
          {ac.micro_crop && (
            <Slider
              value={ac.crop_percent || 4}
              min={2}
              max={15}
              step={1}
              disabled={!ac.enabled}
              onChange={(next) => store.setAntiCopyrightField("crop_percent", next)}
              formatValue={(v) => `${v}% (Zoom ${100 + v}%)`}
              ariaLabel="Tỷ lệ cắt viền"
            />
          )}
        </div>
      </Field>

      <Field
        label="Chỉnh lệch màu (Color Shift)"
        hint="Tăng tương phản và độ bão hòa để phá biểu đồ histogram màu của ảnh gốc."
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
        label="Xoay trục màu (Hue Shift)"
        hint="Lệch nhẹ 3°-5° phổ màu, mắt người nhìn tự nhiên nhưng bot so màu không khớp."
      >
        <ToggleSwitch
          checked={ac.hue_shift}
          onChange={(next) => store.setAntiCopyrightField("hue_shift", next)}
          disabled={!ac.enabled}
          label={ac.hue_shift ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt xoay trục màu"
        />
      </Field>

      <Field
        label="Làm tối 4 góc (Vignette)"
        hint="Thay đổi phân bố sáng tối toàn khung hình, bot khó khớp vùng rìa và góc ảnh."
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
        label="Lật gương ngang (Flip Horizontal)"
        hint="Lật ảnh trái ↔ phải toàn bộ video, phá 100% nhận diện vị trí và bố cục ban đầu."
      >
        <ToggleSwitch
          checked={ac.flip_horizontal}
          onChange={(next) => store.setAntiCopyrightField("flip_horizontal", next)}
          disabled={!ac.enabled}
          label={ac.flip_horizontal ? "Đang bật" : "Đang tắt"}
          title="Bật/tắt lật gương"
        />
      </Field>

      <Field
        label="Chữ động bản quyền (Dynamic Watermark)"
        hint="Chữ mờ tự động nhảy ngẫu nhiên lung tung hoặc lượn quanh màn hình, không nền, chống reup và phá quét bot."
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
          <ToggleSwitch
            checked={ac.running_watermark}
            onChange={(next) => store.setAntiCopyrightField("running_watermark", next)}
            disabled={!ac.enabled}
            label={ac.running_watermark ? "Đang bật" : "Đang tắt"}
            title="Bật/tắt chữ động"
          />
          {ac.running_watermark && (
            <>
              <input
                type="text"
                className="render-tab-input"
                value={ac.running_text}
                disabled={!ac.enabled}
                onChange={(e) => store.setAntiCopyrightField("running_text", e.target.value)}
                placeholder="@maikastudio"
                style={{
                  width: "100%",
                  padding: "6px 10px",
                  background: "var(--color-bg-secondary, #1a1a1a)",
                  color: "var(--color-text-primary, #ffffff)",
                  border: "1px solid var(--color-border, #333333)",
                  borderRadius: "4px",
                  fontFamily: "inherit",
                }}
              />
              <div style={{ display: "flex", gap: "8px" }}>
                <Button
                  size="sm"
                  variant={ac.watermark_motion !== "orbit" ? "primary" : "secondary"}
                  disabled={!ac.enabled}
                  onClick={() => store.setAntiCopyrightField("watermark_motion", "jump")}
                  title="Nhảy ngẫu nhiên lung tung trên màn hình mỗi 1.5 giây"
                >
                  Nhảy ngẫu nhiên (Khuyên dùng)
                </Button>
                <Button
                  size="sm"
                  variant={ac.watermark_motion === "orbit" ? "primary" : "secondary"}
                  disabled={!ac.enabled}
                  onClick={() => store.setAntiCopyrightField("watermark_motion", "orbit")}
                  title="Lượn vòng quanh 4 mép viền"
                >
                  Lượn vòng quanh
                </Button>
              </div>
              <Slider
                value={ac.running_opacity ?? 30}
                min={5}
                max={100}
                step={5}
                disabled={!ac.enabled}
                onChange={(next) => store.setAntiCopyrightField("running_opacity", next)}
                formatValue={(v) => `${v}%`}
                ariaLabel="Độ mờ chữ"
              />
            </>
          )}
        </div>
      </Field>

      <Field
        label="Viền khung video (Neon Flush Border)"
        hint="Phủ khung viền Neon kép mảnh công nghệ cao ôm sát mép viền video (cách mép 3px), bảo vệ bản quyền ngoại biên và không lấn vào tranh."
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
          <ToggleSwitch
            checked={ac.overlay_border ?? false}
            onChange={(next) => store.setAntiCopyrightField("overlay_border", next)}
            disabled={!ac.enabled}
            label={ac.overlay_border ? "Đang bật" : "Đang tắt"}
            title="Bật/tắt viền neon sát mép"
          />
          {ac.overlay_border && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "12px",
                background: "var(--color-bg-secondary, #1a1a1a)",
                padding: "8px 12px",
                borderRadius: "4px",
                border: "1px solid var(--color-border, #333)",
              }}
            >
              <div
                style={{
                  width: "48px",
                  height: "27px",
                  border: "1px solid #00ffff",
                  borderRadius: "2px",
                  boxShadow: "0 0 6px #ff00ff, inset 0 0 4px #00ffff",
                  background: "#080812",
                }}
              />
              <div>
                <div style={{ fontSize: "13px", fontWeight: 600, color: "#00ffff" }}>
                  Neon Minimalist (Sát mép)
                </div>
                <div style={{ fontSize: "11px", color: "var(--color-text-secondary, #888)" }}>
                  Viền kép Neon Tím/Cyan ôm sát 4 cạnh màn hình + 4 góc cách điệu
                </div>
              </div>
            </div>
          )}
        </div>
      </Field>

      <Field
        label="Video phủ hiệu ứng (Green Screen Overlay)"
        hint="Phủ video hiệu ứng (bong bóng, hạt bụi, nhân vật) lên video, tự động tăng tốc 1.2x và xóa phông xanh, lặp vô tận suốt video để phá quét Content ID."
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
          <ToggleSwitch
            checked={ac.overlay_video ?? false}
            onChange={(next) => store.setAntiCopyrightField("overlay_video", next)}
            disabled={!ac.enabled}
            label={ac.overlay_video ? "Đang bật" : "Đang tắt"}
            title="Bật/tắt video phủ hiệu ứng"
          />
          {ac.overlay_video && (
            <>
              <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span style={{ fontSize: "12px", color: "var(--color-text-secondary, #aaa)" }}>File video overlay:</span>
                  {ac.overlay_video_path && ac.overlay_video_path !== "builtin:bubbles" && (
                    <button
                      type="button"
                      onClick={() => store.setAntiCopyrightField("overlay_video_path", "builtin:bubbles")}
                      style={{
                        background: "none",
                        border: "none",
                        color: "var(--color-accent, #00ffff)",
                        fontSize: "11px",
                        cursor: "pointer",
                        textDecoration: "underline",
                        padding: 0,
                      }}
                    >
                      Dùng video tích hợp sẵn
                    </button>
                  )}
                </div>
                <BrowsePathField
                  value={
                    !ac.overlay_video_path || ac.overlay_video_path === "builtin:bubbles"
                      ? "builtin:bubbles"
                      : ac.overlay_video_path
                  }
                  disabled={!ac.enabled}
                  placeholder="builtin:bubbles (Bong bóng nhúng sẵn trong app)"
                  buttonTitle="Chọn file video MP4/MOV"
                  onChange={(next) => store.setAntiCopyrightField("overlay_video_path", next)}
                  onBrowse={() =>
                    browseSingleFile("Chọn video overlay", [
                      { name: "Video", extensions: ["mp4", "mov", "webm", "mkv"] },
                    ])
                  }
                />
                {(!ac.overlay_video_path || ac.overlay_video_path === "builtin:bubbles") && (
                  <div style={{ fontSize: "11px", color: "#00ffff" }}>
                    ✓ Đang sử dụng video bong bóng phông xanh nhúng sẵn trong App (không phụ thuộc file ngoài)
                  </div>
                )}
              </div>

              <div style={{ display: "flex", gap: "12px", alignItems: "center" }}>
                <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: "4px" }}>
                  <span style={{ fontSize: "12px", color: "var(--color-text-secondary, #aaa)" }}>Tốc độ video overlay:</span>
                  <Slider
                    value={Math.round((ac.overlay_video_speed || 1.2) * 10)}
                    min={5}
                    max={30}
                    step={1}
                    disabled={!ac.enabled}
                    onChange={(next) => store.setAntiCopyrightField("overlay_video_speed", next / 10)}
                    formatValue={(v) => `${(v / 10).toFixed(1)}x`}
                    ariaLabel="Tốc độ phát video overlay"
                  />
                </div>
                <div style={{ width: "130px", display: "flex", flexDirection: "column", gap: "4px" }}>
                  <span style={{ fontSize: "12px", color: "var(--color-text-secondary, #aaa)" }}>Màu phông xóa:</span>
                  <input
                    type="text"
                    className="render-tab-input"
                    value={ac.overlay_video_chromakey || "#2BBF80"}
                    disabled={!ac.enabled}
                    onChange={(e) => store.setAntiCopyrightField("overlay_video_chromakey", e.target.value)}
                    placeholder="#2BBF80"
                    style={{
                      width: "100%",
                      padding: "6px 10px",
                      background: "var(--color-bg-secondary, #1a1a1a)",
                      color: "var(--color-text-primary, #ffffff)",
                      border: "1px solid var(--color-border, #333333)",
                      borderRadius: "4px",
                      fontFamily: "inherit",
                      fontSize: "12px",
                    }}
                  />
                </div>
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                <span style={{ fontSize: "12px", color: "var(--color-text-secondary, #aaa)" }}>Độ trong suốt overlay:</span>
                <Slider
                  value={ac.overlay_video_opacity ?? 100}
                  min={10}
                  max={100}
                  step={5}
                  disabled={!ac.enabled}
                  onChange={(next) => store.setAntiCopyrightField("overlay_video_opacity", next)}
                  formatValue={(v) => `${v}%`}
                  ariaLabel="Độ mờ overlay"
                />
              </div>
            </>
          )}
        </div>
      </Field>
    </div>
  );
}
