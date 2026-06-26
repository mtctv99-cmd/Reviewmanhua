import { BrowsePathField, browseSingleFile, Field, Slider, TabProps, ToggleSwitch } from "./_shared";

export function BgmTab({ store }: TabProps) {
  const { bgm } = store.profile;
  const isEnabled = bgm.file_path !== "";

  return (
    <div className="render-tab">
      <Field label="Chọn nhạc nền (BGM)" hint="Nhạc nền chạy dọc suốt video. Hỗ trợ file MP3, WAV, M4A.">
        <BrowsePathField
          value={bgm.file_path}
          placeholder="Đường dẫn file nhạc nền..."
          buttonTitle="Chọn file nhạc nền"
          onChange={(next) => store.setBgmField("file_path", next)}
          onBrowse={() =>
            browseSingleFile("Chọn nhạc nền", [
              { name: "File âm thanh", extensions: ["mp3", "wav", "m4a", "aac", "wma"] },
            ])
          }
        />
      </Field>

      {isEnabled && (
        <div className="render-tab-group" style={{ marginTop: "1rem" }}>
          <Field label="Âm lượng nhạc nền">
            <Slider
              value={bgm.volume * 100}
              min={5}
              max={100}
              step={5}
              onChange={(next) => store.setBgmField("volume", next / 100)}
              formatValue={(v) => `${v.toFixed(0)}%`}
              ariaLabel="Âm lượng nhạc nền"
            />
          </Field>

          <Field label="Tự động giảm âm (Audio Ducking)" hint="Nhạc nền tự động nhỏ đi khi có giọng thoại AI phát ra.">
            <ToggleSwitch
              checked={bgm.ducking}
              onChange={(next) => store.setBgmField("ducking", next)}
              label={bgm.ducking ? "Đang bật" : "Đang tắt"}
              title="Tự động giảm âm lượng nhạc nền khi có giọng thoại"
            />
          </Field>
        </div>
      )}
      
      {!isEnabled && (
        <p className="render-tab-hint" style={{ marginTop: "1rem" }}>
          Hãy chọn một tệp âm thanh để kích hoạt cài đặt nhạc nền và hiệu ứng giảm âm lượng tự động.
        </p>
      )}
    </div>
  );
}
