import { AspectRatio } from "../RenderProfileTypes";
import { Field, TabProps } from "./_shared";

export function AspectTab({ store }: TabProps) {
  const { aspect } = store.profile;

  return (
    <div className="render-tab">
      <Field label="Tỉ lệ khung hình (Video gốc)">
        <select
          className="modern-select"
          value={aspect.ratio}
          onChange={(e) => store.setAspectField("ratio", e.target.value as AspectRatio)}
        >
          <option value="16:9">16:9 (YouTube, Màn hình ngang)</option>
          <option value="9:16">9:16 (Shorts, TikTok, Reels)</option>
          <option value="1:1">1:1 (Facebook, Vuông)</option>
        </select>
      </Field>
      <p className="render-tab-hint" style={{ marginTop: "1rem" }}>
        Tính năng đổi kích thước màn canvas và crop content đang được tích hợp (Phase 2). Tạm thời video xuất ra sẽ theo 16:9 mặc định.
      </p>
    </div>
  );
}
