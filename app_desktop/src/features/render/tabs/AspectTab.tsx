import { Field, LockedBanner, TabProps } from "./_shared";

export function AspectTab({ store }: TabProps) {
  const { aspect } = store.profile;
  return (
    <fieldset disabled className="render-tab-grid render-tab-grid--locked">
      <LockedBanner phase={2} message="Tỉ lệ khung hình khác 16:9" />
      <Field label="Tỉ lệ">
        <select value={aspect.ratio} onChange={() => undefined}>
          <option value="16:9">16:9 (ngang)</option>
          <option value="9:16">9:16 (dọc)</option>
          <option value="1:1">1:1 (vuông)</option>
        </select>
      </Field>
    </fieldset>
  );
}
