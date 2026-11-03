import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StoryMemoryModal } from "../StoryMemoryModal";
import { fetchJson } from "../../../api/client";
import { invoke } from "@tauri-apps/api/core";
import { installFetchAdapter } from "../../../api/tauriAdapter";

vi.mock("../../../api/client", () => ({ fetchJson: vi.fn(), getBackendUrl: () => "http://localhost:8765" }));
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("../../../api/localApiAuth", () => ({ localApiTokenQuery: () => "?token=test", localApiAuthHeaders: () => ({}) }));
vi.mock("../../../components/ui", async (original) => ({
  ...await original<typeof import("../../../components/ui")>(), showToast: { error: vi.fn(), success: vi.fn() },
}));

const snapshot = {
  story_id: "s1", revision: 3, last_project: "p1", last_frame: 7,
  entities: [{ id: "e1", name: "", appearance: "Áo xanh", status: "candidate", source_project: "p1", source_frame: 4, user_locked: false }],
  facts: [{ kind: "glossary", key: "skill", value: "Tên kỹ năng", status: "candidate", source_project: "p1", source_frame: 4, source_quote: "OCR" }], conflicts: ["Tên chưa thống nhất"],
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchJson).mockImplementation(async (path) => {
    if (path === "/projects/current") return { ok: true, data: { has_project: true, project_id: "p1", name: "P1", story: { story_id: "s1", story_name: "S1" } } } as any;
    if (path === "/story/stories") return { ok: true, data: [{ id: "s1", name: "S1", profileCount: 0 }] } as any;
    if (path.includes("memory-state")) return { ok: true, data: snapshot } as any;
    if (path.startsWith("/memory/list")) return { ok: true, data: [{ id: "m1", story_id: "s1", content: "Fact cũ", category: "canon", tags: ["keep"] }] } as any;
    return { ok: true, data: [] } as any;
  });
  vi.mocked(invoke).mockResolvedValue(true);
});
afterEach(() => { cleanup(); delete window.mkStudioFetch; });

describe("StoryMemory manual facts contracts", () => {
  it("edits and saves a character's narrator guidance in its story", async () => {
    vi.mocked(fetchJson).mockImplementation(async (path) => {
      if (path === "/projects/current") return { ok: true, data: { has_project: true, project_id: "p1", name: "P1", story: { story_id: "s1", story_name: "S1" } } } as any;
      if (path === "/story/stories") return { ok: true, data: [{ id: "s1", name: "S1" }] } as any;
      if (path === "/story/stories/s1/characters") return { ok: true, data: [{ id: "c1", canonical_name: "Lâm Mặc Ngữ", aliases: [], gender: "nam", role: "main", appearance: "tóc đen", speech_style: "gọi là cậu", description: "" }] } as any;
      return { ok: true, data: [] } as any;
    });
    render(<StoryMemoryModal open onClose={() => {}} useCurrentProject />);
    fireEvent.click(await screen.findByRole("tab", { name: "Nhân vật" }));
    fireEvent.click(await screen.findByRole("button", { name: "Sửa nhân vật Lâm Mặc Ngữ" }));
    fireEvent.change(screen.getByLabelText("Cách xưng hô và nói năng"), { target: { value: "người kể gọi là cậu" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu nhân vật" }));
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/story/stories/s1/characters/c1", expect.objectContaining({ method: "PATCH", body: expect.stringContaining("người kể gọi là cậu") })));
  });
  it("loads and adds facts with the active story scope and canonical fields", async () => {
    render(<StoryMemoryModal open onClose={() => {}} useCurrentProject />);
    await screen.findByText("Fact cũ");
    expect(fetchJson).toHaveBeenCalledWith("/memory/list?story_id=s1");
    fireEvent.change(screen.getByPlaceholderText(/Ví dụ:/), { target: { value: " Fact mới " } });
    fireEvent.click(screen.getByRole("button", { name: "Thêm context" }));
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/memory/add", expect.objectContaining({ method: "POST", body: JSON.stringify({ story_id: "s1", content: "Fact mới", category: "general", tags: [] }) })));
  });

  it("refreshes only matching story events and displays live evidence", async () => {
    render(<StoryMemoryModal open onClose={() => {}} useCurrentProject />);
    await screen.findByText(/Phiên bản 3/);
    expect(screen.getByText("Tên chưa thống nhất")).toBeDefined();
    expect(screen.getByText(/Nhân vật chưa rõ tên/)).toBeDefined();
    vi.mocked(fetchJson).mockClear();
    fireEvent(window, new CustomEvent("story-memory.updated", { detail: { story_id: "other" } }));
    expect(fetchJson).not.toHaveBeenCalled();
    fireEvent(window, new CustomEvent("story-memory.updated", { detail: { story_id: "s1" } }));
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/story/stories/s1/memory-state"));
  });

  it("requires an explicit name before manually confirming a candidate", async () => {
    render(<StoryMemoryModal open onClose={() => {}} useCurrentProject />);
    const button = await screen.findByRole("button", { name: "Xác nhận" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Tên xác nhận e1"), { target: { value: "Tên thật" } });
    fireEvent.click(button);
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/story/stories/s1/memory-state", expect.objectContaining({ method: "PATCH", body: JSON.stringify({ kind: "entity", key: "e1", value: "Tên thật", appearance: "Áo xanh" }) })));
  });

  it("edits manual facts without dropping category or tags and clears only the story", async () => {
    render(<StoryMemoryModal open onClose={() => {}} useCurrentProject />);
    await screen.findByText("Fact cũ");
    fireEvent.click(screen.getByTitle("Sửa context"));
    fireEvent.change(screen.getByDisplayValue("Fact cũ"), { target: { value: "Đã sửa" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/memory/update", expect.objectContaining({ method: "PATCH", body: JSON.stringify({ story_id: "s1", id: "m1", content: "Đã sửa", category: "canon", tags: ["keep"] }) })));
    fireEvent.click(screen.getByRole("button", { name: "Xóa hết" }));
    const dialog = await screen.findByRole("dialog", { name: "Xóa toàn bộ context" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Xác nhận" }));
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/memory/clear", expect.objectContaining({ method: "POST", body: JSON.stringify({ story_id: "s1" }) })));
  });

  it("reviews canonical glossary values and merges stable entity IDs", async () => {
    render(<StoryMemoryModal open onClose={() => {}} useCurrentProject />);
    await screen.findByLabelText("Xác nhận dữ kiện glossary:skill");
    fireEvent.change(screen.getByLabelText("Xác nhận dữ kiện glossary:skill"), { target: { value: "Tên chuẩn" } });
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận dữ kiện" }));
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/story/stories/s1/memory-state", expect.objectContaining({ method: "PATCH", body: JSON.stringify({ kind: "fact", key: "glossary:skill", value: "Tên chuẩn" }) })));
    await waitFor(() => expect((screen.getByRole("button", { name: "Xác nhận dữ kiện" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.change(screen.getByLabelText("ID gộp e1"), { target: { value: "e2" } });
    fireEvent.click(screen.getByRole("button", { name: "Gộp nhân vật" }));
    await waitFor(() => expect(fetchJson).toHaveBeenCalledWith("/story/stories/s1/memory-state", expect.objectContaining({ method: "PATCH", body: JSON.stringify({ kind: "merge", key: "e1", value: "e2" }) })));
  });
});

describe("StoryMemory IPC contracts", () => {
  it("routes story, character and lore DELETE separately", async () => {
    installFetchAdapter();
    await window.mkStudioFetch!("/story/stories/s1/characters/c1", { method: "DELETE" });
    expect(invoke).toHaveBeenLastCalledWith("delete_character", { storyId: "s1", charId: "c1" });
    await window.mkStudioFetch!("/story/stories/s1/lore-docs/d1", { method: "DELETE" });
    expect(invoke).toHaveBeenLastCalledWith("delete_lore_doc", { storyId: "s1", docId: "d1" });
    expect(invoke).not.toHaveBeenCalledWith("delete_story", expect.anything());
    await window.mkStudioFetch!("/story/stories/s1", { method: "DELETE" });
    expect(invoke).toHaveBeenLastCalledWith("delete_story", { storyId: "s1" });
  });

  it("passes CRUD scope, supports PATCH/DELETE aliases, and returns clear row count", async () => {
    installFetchAdapter();
    await window.mkStudioFetch!("/memory/list?story_id=s1");
    expect(invoke).toHaveBeenLastCalledWith("list_memories", { storyId: "s1", projectId: null });
    await window.mkStudioFetch!("/memory/update", { method: "PATCH", body: JSON.stringify({ story_id: "s1", id: "m1", content: "edited", category: "canon", tags: ["keep"] }) });
    expect(invoke).toHaveBeenLastCalledWith("update_memory", { storyId: "s1", projectId: null, memId: "m1", content: "edited", category: "canon", tags: ["keep"] });
    await window.mkStudioFetch!("/memory/delete", { method: "DELETE", body: JSON.stringify({ story_id: "s1", id: "m1" }) });
    expect(invoke).toHaveBeenLastCalledWith("delete_memory", { storyId: "s1", projectId: null, memId: "m1" });
    vi.mocked(invoke).mockResolvedValueOnce(2);
    const response = await window.mkStudioFetch!("/memory/clear", { method: "POST", body: JSON.stringify({ story_id: "s1" }) });
    expect(await response.json()).toEqual({ ok: true, data: 2 });
    await window.mkStudioFetch!("/story/stories/s1/memory-state?project_id=p1&before_frame=8");
    expect(invoke).toHaveBeenLastCalledWith("get_story_memory_state", { storyId: "s1", projectId: "p1", beforeFrame: 8 });
    const review = { kind: "entity", key: "e1", value: "Name" };
    await window.mkStudioFetch!("/story/stories/s1/memory-state", { method: "PATCH", body: JSON.stringify(review) });
    expect(invoke).toHaveBeenLastCalledWith("review_story_memory", { storyId: "s1", body: review });
  });
});
