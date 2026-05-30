import { Sun, Moon } from "@phosphor-icons/react";

import { useTheme } from "../../theme/ThemeContext";

type ThemeToggleProps = {
  className?: string;
};

/** Icon-only: sun in dark mode (→ switch to light), moon in light mode (→ switch to dark). */
export function ThemeToggle({ className = "" }: ThemeToggleProps) {
  const { theme, toggleTheme } = useTheme();
  const isDark = theme === "dark";
  const label = isDark ? "Chế độ sáng" : "Chế độ tối";

  return (
    <button
      type="button"
      className={`theme-toggle-btn ${className}`.trim()}
      onClick={toggleTheme}
      title={label}
      aria-label={label}
    >
      {isDark ? <Sun weight="regular" aria-hidden /> : <Moon weight="regular" aria-hidden />}
    </button>
  );
}
