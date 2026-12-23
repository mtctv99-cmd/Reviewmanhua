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
let profileThrows = false;
let slowProfile: Promise<unknown> | null = null;
beforeEach(() => {
  vi.clearAllMocks(); patchFails = false; profileFails = false; profileThrows = false; slowProfile = null;
  mocks.fetch.mockImplementation(async (url: string, options?: RequestInit) => {
    if (url === "/projects/recent" || url === "/tools") return ok([]);
    if (url === "/projects/check-create") return ok({ exists: false, path: "C:/Projects/Chuong.mks" });
    if (url === "/story/stories") return options?.method === "POST" ? ok({ id: "new-story", name: "Truyện mới của tôi" }) : ok([{ id: "story-a", name: "Truyện A" }, { id: "story-b", name: "Truyện B" }]);
    if (url.endsWith("/profile") && options?.method === "PATCH") return patchFails ? { ok: false, data: false, error: "Lỗi lưu liên kết" } : ok(true);
    if (url.endsWith("/profile")) {
      if (url.includes("story-b") && slowProfile) return slowProfile;
      if (profileThrows) throw new Error("Profile request failed");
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
  it.each([false, true])("replays a committed project after losing its response (unique: %s)", async (createUnique) => {
    await start();
    select("project-story-context", "story-a");
    await waitFor(() => expect(document.getElementById("project-predecessor")).toBeTruthy());
    select("project-predecessor", "chapter-old");
    const fallback = mocks.fetch.getMockImplementation()!;
    const savedProjects = new Map<string | undefined, string>();
    const steps: string[] = [];
    mocks.fetch.mockImplementation(async (url: string, options?: RequestInit) => {
      if (url === "/projects/check-create") {
        return ok({ exists: createUnique || savedProjects.size > 0, path: "C:/Projects/Chuong.mks" });
      }
      if (url === "/projects/create") {
        const { request_id: requestId } = JSON.parse(String(options?.body));
        const savedId = savedProjects.get(requestId);
        if (savedId) return ok({ project_id: savedId });
        const projectId = "recovered-project-" + (savedProjects.size + 1);
        savedProjects.set(requestId, projectId);
        throw new Error("Mất phản hồi sau khi lưu dự án");
      }
      if (url === "/story/stories/story-a/profile" && options?.method === "PATCH") {
        steps.push("link");
        return ok(true);
      }
      return fallback(url, options);
    });
    mocks.open.mockImplementationOnce(() => steps.push("open"));
    create();
    if (createUnique) {
      await screen.findByText("C:/Projects/Chuong.mks");
      fireEvent.click(screen.getByText("Tạo mới"));
    }
    await screen.findByText(/Mất phản hồi sau khi lưu dự án/);
    fireEvent.click(screen.getByText("Thử lại"));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    const bodies = creations().map(([, options]) => JSON.parse(options.body));
    expect(bodies).toHaveLength(2);
    expect(bodies[0]).toMatchObject({ request_id: expect.any(String), story_id: "story-a" });
    expect(bodies[1]).toEqual(bodies[0]);
    expect(bodies[0].create_unique ?? false).toBe(createUnique);
    expect(savedProjects.size).toBe(1);
    expect(mocks.fetch.mock.calls.filter(([url]) => url === "/projects/check-create")).toHaveLength(1);
    expect(mocks.fetch.mock.calls.some(([url]) => url === "/projects/open")).toBe(false);
    expect(JSON.parse(patches()[0][1].body)).toEqual({
      context_project_id: "recovered-project-1",
      predecessor_project_id: "chapter-old",
    });
    expect(steps).toEqual(["link", "open"]);
  });

  it("retries only unfinished steps after creating a uniquely named project", async () => {
    await start();
    fireEvent.click(screen.getByText("+ Mới"));
    fireEvent.change(screen.getByLabelText("Tên Story Art mới"), { target: { value: "New story" } });
    patchFails = true;
    mocks.fetch.mockResolvedValueOnce(ok({ exists: true, path: "C:/Projects/Chuong.mks" }));
    create();
    await screen.findByText("C:/Projects/Chuong.mks");
    fireEvent.click(document.querySelector(".project-collision-warning button")!);
    await screen.findByText(/Dự án đã tạo/);
    expect(document.querySelector(".project-collision-warning")).toBeNull();
    patchFails = false;
    mocks.maximize.mockRejectedValueOnce(new Error("maximize failed"));
    create();
    await screen.findByText(/chưa mở được trình chỉnh sửa/);
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(storyCreations()).toHaveLength(1);
    expect(creations()).toHaveLength(1);
    expect(patches()).toHaveLength(2);
  });

  it("uses a fresh project request when the title changes after a lost response", async () => {
    await start();
    const fallback = mocks.fetch.getMockImplementation()!;
    mocks.fetch.mockImplementation(async (url: string, options?: RequestInit) => {
      if (url === "/projects/create" && JSON.parse(String(options?.body)).name === "Chương mới") {
        throw new Error("Mất phản hồi sau khi lưu dự án");
      }
      return fallback(url, options);
    });
    create();
    await screen.findByText("Mất phản hồi sau khi lưu dự án");
    const title = screen.getByRole("dialog").querySelector("input")!;
    fireEvent.change(title, { target: { value: "Tên dự án khác" } });
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());

    const [original, changed] = creations().map(([, options]) => JSON.parse(options.body));
    expect(changed.name).toBe("Tên dự án khác");
    expect(changed.request_id).not.toBe(original.request_id);
    expect(mocks.fetch.mock.calls.filter(([url]) => url === "/projects/check-create")).toHaveLength(2);
  });

  it("creates standalone project without a story or lineage request by default", async () => {
    await start();
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(creations()[0][1].body)).toEqual({ name: "Chương mới", path: "C:/Projects", request_id: expect.any(String) });
    expect(patches()).toHaveLength(0);
  });

  it("checks collisions before creating Story Art and can reuse the existing project", async () => {
    await start();
    fireEvent.click(screen.getByText("+ Mới"));
    fireEvent.change(screen.getByLabelText("T\u00ean Story Art m\u1edbi"), { target: { value: "New story" } });
    mocks.fetch.mockImplementation(async (url: string, options?: RequestInit) => {
      if (url === "/projects/check-create") return ok({ exists: true, path: "C:/Projects/Chuong.mks" });
      if (url === "/story/stories" && options?.method === "POST") return ok({ id: "new-story", name: "New story" });
      if (url === "/projects/open") return ok(true);
      if (url === "/projects/recent" || url === "/tools") return ok([]);
      return ok({ summary: "", project_contexts: [] });
    });
    create();
    await screen.findByText("C:/Projects/Chuong.mks");
    expect(storyCreations()).toHaveLength(0);
    fireEvent.click(screen.getByText("D\u00f9ng l\u1ea1i"));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(creations()).toHaveLength(0);
  });

  it("creates a separate uniquely named project after the collision warning", async () => {
    await start();
    mocks.fetch.mockImplementation(async (url: string, options?: RequestInit) => {
      if (url === "/projects/check-create") return ok({ exists: true, path: "C:/Projects/Chuong.mks" });
      if (url === "/projects/create") return ok({ project_id: "unique-project" });
      if (url === "/projects/recent" || url === "/tools") return ok([]);
      return ok({ summary: "", project_contexts: [] });
    });
    create();
    await screen.findByText("C:/Projects/Chuong.mks");
    fireEvent.click(screen.getByText("Tạo mới"));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(creations()[0][1].body)).toMatchObject({ create_unique: true, name: "Chương mới" });
  });

  it("rechecks a PROJECT_EXISTS race and offers a unique retry", async () => {
    await start();
    let createAttempts = 0;
    let checks = 0;
    mocks.fetch.mockImplementation(async (url: string) => {
      if (url === "/projects/check-create") {
        checks += 1;
        return ok(checks === 1 ? { exists: false, path: "" } : { exists: true, path: "C:/Projects/Chuong.mks" });
      }
      if (url === "/projects/create") {
        createAttempts += 1;
        return createAttempts === 1 ? { ok: false, data: null, error: "PROJECT_EXISTS" } : ok({ project_id: "unique-project" });
      }
      if (url === "/projects/recent" || url === "/tools") return ok([]);
      return ok({ summary: "", project_contexts: [] });
    });
    create();
    await screen.findByText("C:/Projects/Chuong.mks");
    expect(checks).toBe(2);
    fireEvent.click(document.querySelector(".project-collision-warning button")!);
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    const [original, unique] = creations().map(([, options]) => JSON.parse(options.body));
    expect(unique.create_unique).toBe(true);
    expect(unique.request_id).not.toBe(original.request_id);
  });

  it("keeps the warning open and does not enter the editor when reusing an invalid project", async () => {
    await start();
    mocks.fetch.mockImplementation(async (url: string) => {
      if (url === "/projects/check-create") return ok({ exists: true, path: "C:/Projects/Chuong.mks" });
      if (url === "/projects/open") return { ok: false, data: null, error: "Project file is invalid" };
      if (url === "/projects/recent" || url === "/tools") return ok([]);
      return ok([]);
    });
    create();
    await screen.findByText("C:/Projects/Chuong.mks");
    fireEvent.click(screen.getByText("Dùng lại"));
    await waitFor(() => expect(mocks.error).toHaveBeenCalledWith("Project file is invalid"));
    expect(mocks.open).not.toHaveBeenCalled();
    expect(screen.getByText("C:/Projects/Chuong.mks")).toBeDefined();
  });

  it("reuses a newly created Story Art ID when linking fails and the user retries", async () => {
    await start();
    fireEvent.click(screen.getByText("+ Mới"));
    fireEvent.change(screen.getByLabelText("T\u00ean Story Art m\u1edbi"), { target: { value: "New story" } });
    patchFails = true;
    create();
    await screen.findByText(/D\u1ef1 \u00e1n \u0111\u00e3 t\u1ea1o/);
    patchFails = false;
    fireEvent.click(screen.getByText("Th\u1eed l\u1ea1i"));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(storyCreations()).toHaveLength(1);
    expect(creations()).toHaveLength(1);
    expect(JSON.parse(creations()[0][1].body).story_id).toBe("new-story");
    expect(patches().every(([url]) => url === "/story/stories/new-story/profile")).toBe(true);
  });

  it.each(["response", "exception"])("blocks creation after a profile %s failure until retry succeeds", async (failure) => {
    profileFails = failure === "response";
    profileThrows = failure === "exception";
    await start();
    select("project-story-context", "story-b");
    await screen.findByRole("alert");
    expect(screen.getByRole("alert").textContent).toBe("Không tải được hồ sơ Story Art. Vui lòng thử lại.");
    const createButton = screen.getByRole("dialog").querySelector(".modal-footer button:last-child") as HTMLButtonElement;
    expect(createButton.disabled).toBe(true);
    create();
    expect(creations()).toHaveLength(0);
    expect(patches()).toHaveLength(0);
    expect(mocks.open).not.toHaveBeenCalled();
    expect(mocks.fetch.mock.calls.filter(([url]) => url === "/projects/check-create")).toHaveLength(0);

    profileFails = false;
    profileThrows = false;
    let resolveProfile!: (value: unknown) => void;
    slowProfile = new Promise((resolve) => { resolveProfile = resolve; });
    fireEvent.click(screen.getByRole("button", { name: "Thử tải lại" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(createButton.disabled).toBe(true);
    create();
    expect(creations()).toHaveLength(0);
    await act(async () => resolveProfile(ok({ summary: "Story B", project_contexts: contexts })));
    await waitFor(() => expect(createButton.disabled).toBe(false));
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(patches()[0][0]).toContain("story-b");
    expect(JSON.parse(patches()[0][1].body).predecessor_project_id).toBe("chapter-latest");
  });

  it.each(["success", "response", "exception"])("ignores a stale profile %s after switching Story Art", async (outcome) => {
    await start();
    let resolveProfile!: (value: unknown) => void;
    let rejectProfile!: (reason: Error) => void;
    slowProfile = new Promise((resolve, reject) => { resolveProfile = resolve; rejectProfile = reject; });
    select("project-story-context", "story-b");
    await waitFor(() => expect(mocks.fetch.mock.calls.some(([url]) => url.includes("story-b") && url.endsWith("/profile"))).toBe(true));
    select("project-story-context", "story-a");
    const createButton = screen.getByRole("dialog").querySelector(".modal-footer button:last-child") as HTMLButtonElement;
    await waitFor(() => expect(createButton.disabled).toBe(false));
    await act(async () => {
      if (outcome === "exception") rejectProfile(new Error("Stale failure"));
      else resolveProfile(outcome === "response" ? { ok: false, data: null, error: "Stale failure" } : ok({ summary: "Stale B", project_contexts: [] }));
    });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(createButton.disabled).toBe(false);
    expect((document.getElementById("project-predecessor") as HTMLSelectElement).value).toBe("chapter-latest");
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(patches()[0][0]).toContain("story-a");
    expect(JSON.parse(patches()[0][1].body).predecessor_project_id).toBe("chapter-latest");
  });

  it("blocks creation while the newly selected Story Art profile is still loading", async () => {
    await start();
    select("project-story-context", "story-a");
    await waitFor(() => expect(document.getElementById("project-predecessor")).not.toBeNull());

    let resolveProfile!: (value: unknown) => void;
    slowProfile = new Promise((resolve) => { resolveProfile = resolve; });
    select("project-story-context", "story-b");
    const createButton = screen.getByRole("dialog").querySelector(".modal-footer button:last-child") as HTMLButtonElement;
    await waitFor(() => expect(createButton.disabled).toBe(true));
    expect(creations()).toHaveLength(0);

    await act(async () => resolveProfile(ok({
      summary: "Story B",
      project_contexts: [{ project_id: "chapter-b", summary: "B", recent_narrations: [], updated_at: 30 }],
    })));
    await waitFor(() => expect(createButton.disabled).toBe(false));
    select("project-predecessor", "chapter-b");
    create();
    await waitFor(() => expect(mocks.open).toHaveBeenCalledOnce());
    expect(JSON.parse(patches()[0][1].body).predecessor_project_id).toBe("chapter-b");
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
    expect(JSON.parse(storyCreations()[0][1].body)).toEqual({
      name: "Truyện mới của tôi",
      request_id: expect.any(String),
    });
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
