import { type SelectHTMLAttributes, forwardRef } from "react";

import "./Input.css";

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string;
  hint?: string;
  error?: string;
}

/**
 * Quy ước: mọi &lt;select&gt; dùng class `modern-select` (cùng nhãn/chữ với `input-group-modern`).
 */
export const Select = forwardRef<HTMLSelectElement, SelectProps>(
  ({ label, hint, error, className = "", id, children, ...props }, ref) => {
    const selectId = id ?? `select-${Math.random().toString(36).slice(2, 11)}`;
    const hasError = !!error;

    return (
      <div
        className={`input-group-modern ${hasError ? "input-group-error" : ""}`.trim()}
      >
        {label ? (
          <label htmlFor={selectId} className="input-label">
            {label}
          </label>
        ) : null}
        <select
          ref={ref}
          id={selectId}
          className={`modern-select ${className}`.trim()}
          {...props}
        >
          {children}
        </select>
        {(hint || error) ? (
          <span className={`input-hint ${hasError ? "input-hint-error" : ""}`}>
            {error || hint}
          </span>
        ) : null}
      </div>
    );
  },
);

Select.displayName = "Select";
