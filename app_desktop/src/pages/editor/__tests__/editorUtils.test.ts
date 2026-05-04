import { describe, expect, it } from "vitest";

import { buildFramePatch } from "../editorUtils";

describe("buildFramePatch", () => {
  it("ưu tiên final_text/narration_text để cập nhật text hiển thị", () => {
    const patch = buildFramePatch({
      row_index: 4,
      final_text: "Final narration",
      pipeline_state: {
        status: "completed",
      },
    });

    expect(patch).toEqual({
      text: "Final narration",
      pipeline_state: {
        status: "completed",
        caption: "Final narration",
        narration_text: "Final narration",
      },
    });
  });

  it("fallback từ pipeline_state khi top-level không có text", () => {
    const patch = buildFramePatch({
      row_index: 2,
      pipeline_state: {
        status: "completed",
        narration_text: "Narration from pipeline state",
      },
    });

    expect(patch).toEqual({
      text: "Narration from pipeline state",
      pipeline_state: {
        status: "completed",
        caption: "Narration from pipeline state",
        narration_text: "Narration from pipeline state",
      },
    });
  });

  it("bỏ qua caption rỗng khi pipeline_state có narration_text", () => {
    const patch = buildFramePatch({
      row_index: 2,
      caption: "",
      text: "",
      pipeline_state: {
        status: "completed",
        caption: "",
        narration_text: "Narration survived in pipeline state",
      },
    });

    expect(patch).toEqual({
      text: "Narration survived in pipeline state",
      pipeline_state: {
        status: "completed",
        caption: "",
        narration_text: "Narration survived in pipeline state",
      },
    });
  });
});
