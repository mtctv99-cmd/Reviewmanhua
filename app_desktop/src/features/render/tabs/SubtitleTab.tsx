import { Field, LockedBanner, TabProps } from "./_shared";

export function SubtitleTab({ store }: TabProps) {
  const { subtitle } = store.profile;
  return (
    <fieldset disabled className="render-tab-grid render-tab-grid--locked">
      <LockedBanner phase={2} message="Phụ đề tự động" />
      <Field label="Bật phụ đề">
        <input type="checkbox" checked={subtitle.enabled} readOnly />
      </Field>
      <Field label="Font">
        <input value={subtitle.font} readOnly placeholder="Arial" />
      </Field>
      <Field label="Cỡ chữ">
        <input type="number" value={subtitle.size} readOnly />
      </Field>
      <Field label="Màu chữ">
        <input type="text" value={subtitle.color} readOnly />
      </Field>
      <Field label="Vị trí">
        <input value={subtitle.position} readOnly />
      </Field>
    </fieldset>
  );
}
