import type { BrowserWindow } from "electron";

/**
 * Should we reload the crop tool window contents?
 * When a window already exists, preserve its state and just focus.
 */
export function shouldReloadCropToolWindow(exists: boolean): boolean {
  return !exists;
}

/**
 * Close every live tool window in the given list.
 * Null entries and destroyed windows are skipped.
 */
export function closeOpenToolWindows(windows: Array<BrowserWindow | null | undefined>): void {
  for (const w of windows) {
    if (w && !w.isDestroyed()) w.close();
  }
}
