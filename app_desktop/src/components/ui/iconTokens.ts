/**
 * Icon size + weight tokens.
 *
 * Standardise icon sizing across the app so we don't end up with
 * `size={14}` / `size={16}` / `size={18}` rải rác. Use these constants
 * with @phosphor-icons/react.
 *
 *   import { iconSize, iconWeight } from "@/components/ui/iconTokens";
 *   import { X } from "@phosphor-icons/react";
 *
 *   <X size={iconSize.sm} weight={iconWeight.regular} />
 *
 * Weight policy:
 *   - `regular` is the default for every icon in the UI (nav, buttons,
 *     labels, headers).
 *   - `fill` is reserved for ACTIVE state: a Play/Pause that is currently
 *     running, a status icon that has resolved, a primary CTA in its hot
 *     state. It should NOT be the default for inert UI.
 *   - Avoid `bold`, `light`, `thin`, `duotone` — they break the visual
 *     rhythm and make the icon set look mixed.
 */
export const iconSize = {
  /** Inline label / status dot scale. 12px. */
  xs: 12,
  /** Compact inline buttons, table-row controls. 14px. */
  sm: 14,
  /** Default icon for buttons, nav items, modal close. 16px. */
  md: 16,
  /** Toolbar / ribbon primary actions. 20px. */
  lg: 20,
  /** Hero badges, large stage indicators. 24px. */
  xl: 24,
} as const;

export type IconSizeKey = keyof typeof iconSize;

export const iconWeight = {
  regular: "regular",
  /** Reserved for active / hot states. */
  fill: "fill",
} as const;

export type IconWeight = (typeof iconWeight)[keyof typeof iconWeight];
