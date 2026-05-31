import { ReactNode } from "react";

import { requireDesktopBridge } from "../../../api/client";
import { showToast } from "../../../components/ui";

import { RenderProfileStore } from "../useRenderProfileStore";

export type TabProps = {
  store: RenderProfileStore;
};

export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="render-tab-field">
      <span className="render-tab-field__label">{label}</span>
      <span className="render-tab-field__control">{children}</span>
      {hint ? <span className="render-tab-field__hint">{hint}</span> : null}
    </label>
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

export function LockedBanner({ phase, message }: { phase: 2 | 3; message: string }) {
  return (
    <p className="render-tab-locked-banner">
      🔒 {message} (phase {phase})
    </p>
  );
}
