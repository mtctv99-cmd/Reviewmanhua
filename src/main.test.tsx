import React from "react";
import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  ensure: vi.fn(),
  init: vi.fn(),
  mounted: vi.fn(),
  roots: [] as Array<{ unmount: () => void }>,
}));

vi.mock("react-dom/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-dom/client")>();
  const createRoot: typeof actual.createRoot = (...args) => {
    const root = actual.createRoot(...args);
    mocks.roots.push(root);
    return root;
  };
  return { ...actual, createRoot, default: { createRoot } };
});
vi.mock("./api/localApiAuth", () => ({
  ensureLocalApiToken: mocks.ensure,
  getRemoteCropWebSession: () => null,
}));
vi.mock("./api/tauriAdapter", () => ({ initTauriAdapter: mocks.init }));
vi.mock("./App", () => ({ default: () => {
  mocks.mounted("main");
  return <div data-testid="main">Màn hình chính</div>;
} }));
vi.mock("./app/DownloadToolWindowRoot", () => ({ DownloadToolWindowRoot: ({ launchOrigin }: any) => {
  mocks.mounted("download", launchOrigin);
  return <div data-testid="download">Tải truyện</div>;
} }));
vi.mock("./app/CropToolWindowRoot", () => ({ CropToolWindowRoot: ({ sessionId, launchOrigin }: any) => {
  mocks.mounted("crop", sessionId, launchOrigin);
  return <div data-testid="crop">Cắt ảnh</div>;
} }));
vi.mock("./app/MergeToolWindowRoot", () => ({ MergeToolWindowRoot: () => {
  mocks.mounted("merge");
  return <div data-testid="merge">Ghép video</div>;
} }));
vi.mock("./theme/ThemeContext", () => ({ ThemeProvider: ({ children }: any) => <>{children}</> }));
vi.mock("./components/ErrorBoundary", () => ({ ErrorBoundary: ({ children }: any) => <>{children}</> }));
vi.mock("./components/ui", () => ({
  Button: ({ children, onClick }: any) => <button onClick={onClick}>{children}</button>,
  Toaster: () => null,
}));

beforeEach(() => {
  vi.resetModules();
  mocks.ensure.mockReset();
  mocks.init.mockClear();
  mocks.mounted.mockClear();
  document.body.innerHTML = '<div id="root"></div><div id="modal-portal"></div>';
  window.history.replaceState(null, "", "/");
});

afterEach(async () => {
  await act(async () => {
    for (const root of mocks.roots.splice(0)) root.unmount();
  });
  document.body.innerHTML = "";
  window.history.replaceState(null, "", "/");
});

describe("bootstrap mọi cửa sổ trước khi mount nội dung", () => {
  it.each([
    { query: "", root: "main" },
    { query: "?downloadTool=1&launchOrigin=editor", root: "download" },
    { query: "?cropTool=1&sessionId=session-test&launchOrigin=editor", root: "crop" },
    { query: "?mergeTool=1", root: "merge" },
  ])("chờ discovery ở cửa sổ $root", async ({ query, root }) => {
    let resolveDiscovery!: (token: string) => void;
    mocks.ensure.mockReturnValueOnce(new Promise<string>((resolve) => { resolveDiscovery = resolve; }));
    window.history.replaceState(null, "", `/${query}`);
    await act(async () => { await import("./main"); });

    expect(screen.getByRole("status").textContent).toContain("Đang kết nối dịch vụ nội bộ");
    expect(mocks.mounted).not.toHaveBeenCalled();
    expect(mocks.ensure).toHaveBeenCalledOnce();
    await act(async () => { resolveDiscovery("session-token"); });

    expect(screen.getByTestId(root)).toBeTruthy();
    if (root === "download") expect(mocks.mounted).toHaveBeenCalledWith("download", "editor");
    if (root === "crop") expect(mocks.mounted).toHaveBeenCalledWith("crop", "session-test", "editor");
    expect(mocks.roots).toHaveLength(1);
  });

  it("giữ màn hình lỗi tiếng Việt và thử lại discovery trước khi mount app", async () => {
    mocks.ensure.mockRejectedValueOnce(new Error("Dịch vụ nội bộ chưa sẵn sàng."));
    mocks.ensure.mockResolvedValueOnce("session-token");
    await act(async () => { await import("./main"); });

    expect(screen.getByRole("alert").textContent).toBe("Dịch vụ nội bộ chưa sẵn sàng.");
    expect(mocks.mounted).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Thử lại" })); });

    expect(screen.getByTestId("main")).toBeTruthy();
    expect(mocks.ensure).toHaveBeenCalledTimes(2);
    expect(mocks.init).toHaveBeenCalledOnce();
    expect(mocks.roots).toHaveLength(1);
  });
});
