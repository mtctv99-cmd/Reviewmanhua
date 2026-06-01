import { ChangeEvent, ReactNode, useId } from "react";

import { requireDesktopBridge } from "../../../api/client";
import { Button, showToast } from "../../../components/ui";

import { RenderProfileStore } from "../useRenderProfileStore";

export type TabProps = {
  store: RenderProfileStore;
};

export function Field({
  label,
  hint,
  htmlFor,
  children,
}: {
  label: string;
  hint?: string;
  htmlFor?: string;
  children: ReactNode;
}) {
  return (
    <div className="render-tab-field">
      <label className="render-tab-field__label" htmlFor={htmlFor}>
        {label}
      </label>
      <div className="render-tab-field__control">{children}</div>
      {hint ? <span className="render-tab-field__hint">{hint}</span> : null}
    </div>
  );
}

type BrowseFilter = { name: string; extensions: string[] };

export async function browseSingleFile(
  label: string,
  filters: BrowseFilter[],
): Promise<string | null> {
  try {
    const resp = await requireDesktopBridge(label).browseFiles({
      filters,
      multiple: false,
    });
    if (resp.ok && resp.paths && resp.paths.length > 0) {
      return resp.paths[0] ?? null;
    }
  } catch {
    showToast.error("Không chọn được file.");
  }
  return null;
}

export function ToggleSwitch({
  checked,
  onChange,
  disabled,
  label,
  title,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  label?: string;
  title?: string;
}) {
  return (
    <label
      className={`render-toggle${disabled ? " is-disabled" : ""}`}
      title={title}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span className="render-toggle__track" aria-hidden="true">
        <span className="render-toggle__thumb" />
      </span>
      {label ? <span className="render-toggle__label">{label}</span> : null}
    </label>
  );
}

export function Slider({
  value,
  min,
  max,
  step,
  onChange,
  disabled,
  formatValue,
  ariaLabel,
}: {
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (next: number) => void;
  disabled?: boolean;
  formatValue: (value: number) => string;
  ariaLabel?: string;
}) {
  return (
    <>
      <input
        className="render-slider"
        type="range"
        value={value}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        aria-label={ariaLabel}
        onChange={(event: ChangeEvent<HTMLInputElement>) =>
          onChange(Number(event.target.value))
        }
      />
      <span className="render-tab-field__value">{formatValue(value)}</span>
    </>
  );
}

export function BrowsePathField({
  value,
  onChange,
  disabled,
  placeholder,
  buttonLabel,
  buttonTitle,
  onBrowse,
}: {
  value: string;
  onChange: (next: string) => void;
  disabled?: boolean;
  placeholder?: string;
  buttonLabel?: string;
  buttonTitle?: string;
  onBrowse: () => Promise<string | null>;
}) {
  const inputId = useId();
  return (
    <div className="render-tab-browse">
      <input
        id={inputId}
        className="input render-tab-browse__input"
        value={value}
        disabled={disabled}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
      <Button
        variant="secondary"
        size="sm"
        type="button"
        disabled={disabled}
        title={buttonTitle ?? "Chọn từ máy"}
        onClick={async () => {
          const picked = await onBrowse();
          if (picked) onChange(picked);
        }}
      >
        {buttonLabel ?? "Chọn…"}
      </Button>
    </div>
  );
}
