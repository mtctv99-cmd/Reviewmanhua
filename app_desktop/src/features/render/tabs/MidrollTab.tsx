import { Field, LockedBanner, TabProps } from "./_shared";

export function MidrollTab({ store }: TabProps) {
  const items = store.profile.midroll;
  return (
    <fieldset disabled className="render-tab-grid render-tab-grid--locked">
      <LockedBanner phase={3} message="Mid-roll: chèn quảng bá / logo bumper giữa video" />
      <Field label="Số mid-roll đã cấu hình">
        <input type="number" value={items.length} readOnly />
      </Field>
      <Field label="Trạng thái">
        <input value="(chưa hỗ trợ chỉnh sửa)" readOnly />
      </Field>
    </fieldset>
  );
}
