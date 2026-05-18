import { describe, expect, it } from "vitest";

import { formatPipelineProgressPill } from "../EditorRibbon";

describe("formatPipelineProgressPill", () => {
  it("hiển thị tên bước với số frame đã làm và tổng frame", () => {
    expect(
      formatPipelineProgressPill({
        label: "Đang xử lý",
        frameCompleted: 3,
        frameTotal: 12,
      }),
    ).toBe("Đang xử lý: 3/12");
  });

  it("fallback về 0/0 khi backend chưa gửi tiến độ frame", () => {
    expect(formatPipelineProgressPill({ label: "Chuẩn bị" })).toBe("Chuẩn bị: 0/0");
  });
});
