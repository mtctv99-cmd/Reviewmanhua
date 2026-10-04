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
async function chooseExisting() {
  select("project-story-mode", "existing"); select("project-story-context", "story-a");
  await screen.findByLabelText("Chương tiền nhiệm");
}

describe("StartScreen Story Art creation", () => {
  it("requires an explicit mode and never selects the first story", async () => {
    await start(); create(); expect(creations()).toHaveLength(0);
    select("project-story-mode", "existing");
    expect((document.getElementById("project-story-context") as HTMLSelectElement).value).toBe("");
    create(); expect(creations()).toHaveLength(0); expect(mocks.open).not.toHaveBeenCalled();
  });
  it("loads completeness/latest summary and pins the explicitly selected older chapter", async () => {
    await start(); await chooseExisting();
    expect(screen.getByText(/Hồ sơ:/).textContent).toContain("1/4");
    expect(screen.getByText("Tóm tắt gần nhất")).toBeDefined();
    create(); expect(creations()).toHaveLength(0);
    select("project-predecessor", "chapter-old"); create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(creations()[0][1].body)).toMatchObject({ story_id: "story-a" });
    expect(JSON.parse(patches()[0][1].body)).toEqual({ context_project_id: "created-project", predecessor_project_id: "chapter-old" });
  });
  it("saves an explicit no-predecessor choice as null", async () => {
    await start(); await chooseExisting(); select("project-predecessor", ""); create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(patches()[0][1].body).predecessor_project_id).toBeNull();
  });
  it("creates standalone without a story or lineage request", async () => {
    await start(); select("project-story-mode", "standalone"); create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(creations()[0][1].body)).toEqual({ name: "Chương mới", path: "C:/Projects" });
    expect(patches()).toHaveLength(0);
  });
  it("creates a new story then links its project with no predecessor", async () => {
    await start(); select("project-story-mode", "new"); create(); expect(creations()).toHaveLength(0);
    select("new-story-context-name", "Truyện mới của tôi");
    fireEvent.click(screen.getByText("Thêm truyện"));
    await screen.findByText(/Truyện mới: Truyện mới của tôi/); create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(creations()[0][1].body).story_id).toBe("new-story");
    expect(JSON.parse(patches()[0][1].body).predecessor_project_id).toBeNull();
  });
  it("blocks opening on a failed PATCH and retries without recreating the project", async () => {
    await start(); await chooseExisting(); select("project-predecessor", "chapter-old"); patchFails = true; create();
    await screen.findByText(/Dự án đã tạo/); expect(mocks.open).not.toHaveBeenCalled();
    expect((document.getElementById("project-story-mode")!.closest("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
    patchFails = false; fireEvent.click(screen.getByText("Thử lại"));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(creations()).toHaveLength(1); expect(patches()).toHaveLength(2);
  });
  it("blocks failed profile loads and supports retry", async () => {
    await start(); profileFails = true;
    select("project-story-mode", "existing"); select("project-story-context", "story-a");
    await screen.findByText("Lỗi tải hồ sơ"); create(); expect(creations()).toHaveLength(0);
    profileFails = false; fireEvent.click(screen.getByText("Tải lại hồ sơ"));
    await screen.findByLabelText("Chương tiền nhiệm");
  });
  it("ignores a stale profile response after changing stories and clears predecessor", async () => {
    await start(); let resolve!: (value: unknown) => void;
    slowProfile = new Promise(r => { resolve = r; });
    select("project-story-mode", "existing"); select("project-story-context", "story-a");
    select("project-story-context", "story-b");
    await screen.findByLabelText("Chương tiền nhiệm"); select("project-predecessor", "chapter-old");
    await act(async () => { resolve(ok({ project_contexts: [{ project_id: "wrong-chapter", updated_at: 99, summary: "Sai truyện" }] })); });
    await waitFor(() => expect(screen.queryByText("Sai truyện")).toBeNull());
    select("project-story-context", ""); expect(screen.queryByLabelText("Chương tiền nhiệm")).toBeNull();
    create(); expect(creations()).toHaveLength(0);
  });
});
