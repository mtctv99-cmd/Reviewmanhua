import { describe, it, expect, vi } from "vitest";

import { shouldReloadCropToolWindow, closeOpenToolWindows } from "../tool-window-utils";

function fakeWindow() {
  return {
    close: vi.fn(),
    isDestroyed: vi.fn(() => false),
  };
}

function destroyedWindow() {
  return {
    close: vi.fn(),
    isDestroyed: vi.fn(() => true),
  };
}

describe("shouldReloadCropToolWindow", () => {
  it("returns false when window already exists", () => {
    expect(shouldReloadCropToolWindow(true)).toBe(false);
  });

  it("returns true when no existing window", () => {
    expect(shouldReloadCropToolWindow(false)).toBe(true);
  });
});

describe("closeOpenToolWindows", () => {
  it("closes every live tool window", () => {
    const a = fakeWindow();
    const b = fakeWindow();
    const c = fakeWindow();
    closeOpenToolWindows([a, b, c]);
    expect(a.close).toHaveBeenCalledTimes(1);
    expect(b.close).toHaveBeenCalledTimes(1);
    expect(c.close).toHaveBeenCalledTimes(1);
  });

  it("skips destroyed windows", () => {
    const a = fakeWindow();
    const b = destroyedWindow();
    closeOpenToolWindows([a, b]);
    expect(a.close).toHaveBeenCalledTimes(1);
    expect(b.close).not.toHaveBeenCalled();
  });

  it("handles null entries", () => {
    closeOpenToolWindows([null, undefined]);
  });
});
