/**
 * Unit tests for StoryMemoryModal — tabs rendering.
 * Requirements: 19.1, 19.3, 19.7
 */
import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import React from "react";

import { StoryMemoryModal } from "../StoryMemoryModal";

vi.mock("@phosphor-icons/react", () => ({
  PencilSimple: () => React.createElement("span", null, "pencil"),
  Trash: () => React.createElement("span", null, "trash"),
  Plus: () => React.createElement("span", null, "plus"),
  X: () => React.createElement("span", null, "x"),
}));

// Mock fetchJson
vi.mock("../../../api/client", () => ({
  fetchJson: vi.fn().mockResolvedValue({ ok: true, data: [], error: null }),
  getBackendUrl: () => "http://localhost:8000",
}));

// Mock showToast
vi.mock("../../../components/ui", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../components/ui")>();
  return {
    ...actual,
    showToast: { success: vi.fn(), error: vi.fn() },
  };
});

describe("StoryMemoryModal", () => {
  it("test_tabs_rendered — all 4 tabs are rendered", () => {
    render(<StoryMemoryModal open={true} onClose={() => {}} />);
    expect(screen.getByRole("tab", { name: "Trí nhớ" })).toBeDefined();
    expect(screen.getByRole("tab", { name: "Hồ sơ truyện" })).toBeDefined();
    expect(screen.getByRole("tab", { name: "Nhân vật" })).toBeDefined();
    expect(screen.getByRole("tab", { name: "Lore docs" })).toBeDefined();
  });

  it("test_character_tab_shows_registry — clicking Nhân vật tab shows characters panel", () => {
    render(<StoryMemoryModal open={true} onClose={() => {}} />);
    const charTab = screen.getByRole("tab", { name: "Nhân vật" });
    fireEvent.click(charTab);
    expect(screen.getByTestId("characters-tab")).toBeDefined();
  });

  it("test_lore_docs_tab_shows_docs — clicking Lore docs tab shows lore panel", () => {
    render(<StoryMemoryModal open={true} onClose={() => {}} />);
    const loreTab = screen.getByRole("tab", { name: "Lore docs" });
    fireEvent.click(loreTab);
    expect(screen.getByTestId("lore-docs-tab")).toBeDefined();
  });
});
