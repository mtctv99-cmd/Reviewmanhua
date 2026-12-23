import { describe, expect, it } from "vitest";
import { retryTargets } from "../FrameRetryPicker";
import { frameMoveArgs } from "../frameOrder";

const frames = [
  { scene_id: "first", text: "Một" },
  { scene_id: "second", text: "   " },
  { scene_id: "third", text: "Ba" },
  { text: "Thiếu ID" },
];

describe("retryTargets", () => {
  it("keeps disjoint TTS targets in timeline order and skips missing text or IDs", () => {
    expect(retryTargets(frames, "tts", new Set(["third", "second", "first", ""]))).toEqual(["first", "third"]);
  });

  it("allows empty narration to be rewritten only when selected", () => {
    expect(retryTargets(frames, "narration", new Set(["second", "stale"]))).toEqual(["second"]);
    expect(retryTargets(frames, "tts", new Set())).toEqual([]);
  });
});

describe("frameMoveArgs", () => {
  const current = { project_id: "demo", chapters: [
    { scenes: [{ id: "first" }] },
    { scenes: [{ id: "second" }, { id: "third" }] },
  ] };

  it("uses chapter-local offsets and the source scene ID in both directions", () => {
    expect(frameMoveArgs(current, "demo", frames, 1, 1)).toEqual({
      chapterIdx: 1, fromIdx: 0, toIdx: 1, expectedProjectId: "demo", expectedSceneId: "second",
    });
    expect(frameMoveArgs(current, "demo", frames, 2, -1)).toEqual({
      chapterIdx: 1, fromIdx: 1, toIdx: 0, expectedProjectId: "demo", expectedSceneId: "third",
    });
  });

  it("rejects changed projects, chapter boundaries and missing IDs", () => {
    expect(() => frameMoveArgs(current, "other", frames, 1, 1)).toThrow();
    expect(() => frameMoveArgs(current, "demo", frames, 1, -1)).toThrow();
    expect(() => frameMoveArgs(current, "demo", frames, 2, 1)).toThrow();
    expect(() => frameMoveArgs(current, "demo", frames, 3, -1)).toThrow();
  });
});
