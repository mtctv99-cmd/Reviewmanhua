import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installFetchAdapter } from "../tauriAdapter";
import { invoke } from "@tauri-apps/api/core";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(), isTauri: () => false }));

const BACKEND_URL = "http://127.0.0.1:8765";

type MkWindow = Window & {
  mkStudioFetch?: (path: string, init?: unknown) => Promise<Response>;
};

function jsonResponse(data: unknown): Response {
  return new Response(JSON.stringify({ ok: true, data }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

describe("tauriAdapter route map", () => {
  beforeEach(() => {
    vi.mocked(invoke).mockReset();
  });

  afterEach(() => {
    delete (window as MkWindow).mkStudioFetch;
    vi.unstubAllGlobals();
  });

  it("không map /tools/merge-videos/run qua IPC: fallback sang HTTP đúng contract", async () => {
    installFetchAdapter();
    const fetchMock = vi.fn(async () => jsonResponse({ id: "job_merge_1", status: "running" }));
    vi.stubGlobal("fetch", fetchMock);

    const response = await (window as MkWindow).mkStudioFetch!("/tools/merge-videos/run", {
      method: "POST",
      body: JSON.stringify({ payload: { input_files: ["a.mp4", "b.mp4"], output_file: "out.mp4" } }),
    });

    expect(invoke).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledWith(
      `${BACKEND_URL}/tools/merge-videos/run`,
      expect.objectContaining({ method: "POST" }),
    );
    expect((await response.json()).data).toEqual({ id: "job_merge_1", status: "running" });
  });

  it("vẫn route các endpoint đã map qua invoke (ví dụ /jobs/{id})", async () => {
    installFetchAdapter();
    vi.mocked(invoke).mockResolvedValue({ id: "job_1", status: "running" });

    await (window as MkWindow).mkStudioFetch!("/jobs/job_1");

    expect(invoke).toHaveBeenCalledWith("get_job_status", { jobId: "job_1" });
  });
});
