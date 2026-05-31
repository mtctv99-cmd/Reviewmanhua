import { Field, LockedBanner, TabProps } from "./_shared";

export function IntroOutroTab({ store }: TabProps) {
  const { intro_outro } = store.profile;
  return (
    <fieldset disabled className="render-tab-grid render-tab-grid--locked">
      <LockedBanner phase={3} message="Intro / Outro tự động" />
      <Field label="File intro">
        <input value={intro_outro.intro_path} readOnly placeholder="(chưa hỗ trợ)" />
      </Field>
      <Field label="File outro">
        <input value={intro_outro.outro_path} readOnly placeholder="(chưa hỗ trợ)" />
      </Field>
    </fieldset>
  );
}
