import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StartScreenPage } from "../StartScreenPage";

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), open: vi.fn(), maximize: vi.fn(), error: vi.fn() }));
vi.mock("../../../api/client", () => ({
  fetchJson: mocks.fetch,
  maximizeDesktopWindow: mocks.maximize,
  getDesktopBridge: () => ({ windowAction: vi.fn(), browseDirectory: async () => ({ ok: true, path: "C:/Projects" }) }),
}));
vi.mock("../../../components/ui", () => ({
  Button: ({ children, loading, variant, size, ...props }: any) => <button {...props} disabled={props.disabled || loading}>{children}</button>,
  Input: ({ label, ...props }: any) => <label>{label}<input {...props} /></label>,
  Modal: ({ open, children }: any) => open ? <div role="dialog">{children}</div> : null,
  ThemeToggle: () => null, Skeleton: () => null, EmptyState: () => null, Spinner: () => null,
  showToast: { success: vi.fn(), error: mocks.error },
}));
vi.mock("@phosphor-icons/react", () => {
  const Icon = () => <span />;
  return { Plus: Icon, FolderOpen: Icon, CalendarBlank: Icon, Gear: Icon, Toolbox: Icon,
    X: Icon, DownloadSimple: Icon, Crop: Icon, BookOpen: Icon, VideoCamera: Icon,
    Sparkle: Icon, SpeakerHigh: Icon };
});
const ok = (data: unknown) => ({ ok: true, data, error: null });
const contexts = [
  { project_id: "chapter-old", summary: "Tóm tắt chương cũ", recent_narrations: [], updated_at: 10, last_frame: 4 },
  { project_id: "chapter-latest", summary: "Tóm tắt gần nhất", recent_narrations: [], updated_at: 20, last_frame: 8 },
];
let patchFails = false;
let profileFails = false;
let slowProfile: Promise<unknown> | null = null;
beforeEach(() => {
  vi.clearAllMocks(); patchFails = false; profileFails = false; slowProfile = null;
  mocks.fetch.mockImplementation(async (url: string, options?: RequestInit) => {
    if (url === "/projects/recent" || url === "/tools") return ok([]);
    if (url === "/story/stories") return options?.method === "POST" ? ok({ id: "new-story", name: "Truyện mới của tôi" }) : ok([{ id: "story-a", name: "Truyện A" }, { id: "story-b", name: "Truyện B" }]);
    if (url.endsWith("/profile") && options?.method === "PATCH") return patchFails ? { ok: false, data: false, error: "Lỗi lưu liên kết" } : ok(true);
    if (url.endsWith("/profile")) {
      if (url.includes("story-a") && slowProfile) return slowProfile;
      return profileFails ? { ok: false, data: null, error: "Lỗi tải hồ sơ" } : ok({ summary: "Tóm tắt truyện", tone: "", style_guide: "", narration_notes: "", project_contexts: contexts });
    }
    if (url === "/projects/create") return ok({ project_id: "created-project" });
    throw new Error(`Unexpected request: ${url}`);
  });
});
afterEach(cleanup);
function select(id: string, value: string) { fireEvent.change(document.getElementById(id)!, { target: { value } }); }
const creations = () => mocks.fetch.mock.calls.filter(([url]) => url === "/projects/create");
const patches = () => mocks.fetch.mock.calls.filter(([, options]) => options?.method === "PATCH");
const storyCreations = () => mocks.fetch.mock.calls.filter(([url, options]) => url === "/story/stories" && options?.method === "POST");

async function start() {
  render(<StartScreenPage onOpenEditor={mocks.open} onOpenDownload={vi.fn()} onOpenCrop={vi.fn()} />);
  fireEvent.click(document.querySelector(".primary-btn")!);
  await waitFor(() => expect(mocks.fetch).toHaveBeenCalledWith("/story/stories"));
  const inputs = screen.getByRole("dialog").querySelectorAll("input");
  fireEvent.change(inputs[0], { target: { value: "Chương mới" } });
  fireEvent.click(screen.getByRole("dialog").querySelector(".ui-inline-action")!);
  await waitFor(() => expect((document.getElementById("project-path") as HTMLInputElement).value).toBe("C:/Projects"));
}
function create() { fireEvent.click(screen.getByRole("dialog").querySelector(".modal-footer button:last-child")!); }

describe("StartScreen Story Art creation", () => {
  it("creates standalone project without a story or lineage request by default", async () => {
    await start();
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(creations()[0][1].body)).toEqual({ name: "Chương mới", path: "C:/Projects" });
    expect(patches()).toHaveLength(0);
  });

  it("creates project with an existing story and links SQLite profile", async () => {
    await start();
    select("project-story-context", "story-a");
    await screen.findByLabelText("Nối tiếp chương (tùy chọn)");
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(creations()[0][1].body)).toMatchObject({ story_id: "story-a" });
    expect(JSON.parse(patches()[0][1].body)).toEqual({
      context_project_id: "created-project",
      predecessor_project_id: "chapter-latest",
    });
  });

  it("supports explicit no-predecessor choice for existing story", async () => {
    await start();
    select("project-story-context", "story-a");
    await screen.findByLabelText("Nối tiếp chương (tùy chọn)");
    select("project-predecessor", "");
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(patches()[0][1].body).predecessor_project_id).toBeNull();
  });

  it("supports selecting an older predecessor chapter", async () => {
    await start();
    select("project-story-context", "story-a");
    await screen.findByLabelText("Nối tiếp chương (tùy chọn)");
    select("project-predecessor", "chapter-old");
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(patches()[0][1].body)).toEqual({
      context_project_id: "created-project",
      predecessor_project_id: "chapter-old",
    });
  });

  it("automatically creates a new story when entering name and clicking Create", async () => {
    await start();
    fireEvent.click(screen.getByText("+ Mới"));
    const storyInput = screen.getByLabelText("Tên Story Art mới");
    fireEvent.change(storyInput, { target: { value: "Truyện mới của tôi" } });
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(storyCreations()).toHaveLength(1);
    expect(JSON.parse(storyCreations()[0][1].body)).toEqual({ name: "Truyện mới của tôi" });
    expect(JSON.parse(creations()[0][1].body).story_id).toBe("new-story");
    expect(JSON.parse(patches()[0][1].body).predecessor_project_id).toBeNull();
  });

  it("validates empty name when creating new story", async () => {
    await start();
    fireEvent.click(screen.getByText("+ Mới"));
    create();
    expect(creations()).toHaveLength(0);
    expect(mocks.open).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain("Nhập tên Story Art mới");
  });

  it("allows cancelling inline new story to return to dropdown", async () => {
  await start();
  fireEvent.click(screen.getByText("+ Mới"));
  expect(screen.getByLabelText("Tên Story Art mới")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Hủy tạo mới" }));
  expect(screen.queryByLabelText("Tên Story Art mới")).toBeNull();
  expect(screen.getByLabelText("Story Art")).toBeDefined();
});

  it("blocks opening on a failed PATCH and retries without recreating the project", async () => {
    await start();
    select("project-story-context", "story-a");
    await screen.findByLabelText("Nối tiếp chương (tùy chọn)");
    patchFails = true;
    create();
    await screen.findByText(/Dự án đã tạo/);
    expect(mocks.open).not.toHaveBeenCalled();
    patchFails = false;
    fireEvent.click(screen.getByText("Thử lại"));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(creations()).toHaveLength(1);
    expect(patches()).toHaveLength(2);
  });
});
