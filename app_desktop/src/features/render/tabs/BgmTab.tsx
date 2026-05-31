import { Field, LockedBanner, TabProps } from "./_shared";

export function BgmTab({ store }: TabProps) {
  const { bgm } = store.profile;
  return (
    <fieldset disabled className="render-tab-grid render-tab-grid--locked">
      <LockedBanner phase={3} message="Nhạc nền (BGM) + ducking" />
      <Field label="File BGM">
        <input value={bgm.file_path} readOnly placeholder="(chưa hỗ trợ)" />
      </Field>
      <Field label="Âm lượng BGM">
        <input type="range" min={0} max={1} step={0.05} value={bgm.volume} readOnly />
        <span className="render-tab-field__value">{Math.round(bgm.volume * 100)}%</span>
      </Field>
      <Field label="Ducking khi có thoại">
        <input type="checkbox" checked={bgm.ducking} readOnly />
      </Field>
    </fieldset>
  );
}
