import { invoke } from "@tauri-apps/api/core";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));

beforeEach(() => {
  vi.mocked(invoke).mockReset();
});

describe("tauriApi", () => {
  it("calls the registered runtime command", async () => {
    vi.mocked(invoke).mockResolvedValueOnce("runtime info");
    const { tauriApi } = await import("../tauriClient");

    await expect(tauriApi.getNarraRuntime()).resolves.toBe("runtime info");
    expect(invoke).toHaveBeenCalledExactlyOnceWith("get_narra_runtime");
  });

  it("opens the requested path in Explorer", async () => {
    vi.mocked(invoke).mockResolvedValueOnce(undefined);
    const { tauriApi } = await import("../tauriClient");

    await expect(tauriApi.openInExplorer("C:/exports")).resolves.toBeUndefined();
    expect(invoke).toHaveBeenCalledExactlyOnceWith("open_in_explorer", { path: "C:/exports" });
  });
});
