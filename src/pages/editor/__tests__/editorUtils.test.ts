import { describe, expect, it } from "vitest";
import { formatEta, cleanRenderMessage } from "../editorUtils";

describe("formatEta", () => {
  it("returns empty string for duration under 1 second", () => {
    expect(formatEta(0)).toBe("");
    expect(formatEta(500)).toBe("");
  });

  it("formats seconds correctly", () => {
    expect(formatEta(15000, "short")).toBe("~15s");
    expect(formatEta(15000, "verbose")).toBe("~15s còn lại");
  });

  it("formats minutes and seconds correctly", () => {
    expect(formatEta(125000, "short")).toBe("~2m5s");
    expect(formatEta(125000, "verbose")).toBe("~2 phút 5s còn lại");
  });

  it("formats hours and minutes instead of huge minute counts", () => {
    // 10548000 ms = 175m 48s -> 2h 55m
    expect(formatEta(10548000, "short")).toBe("~2h55m");
    expect(formatEta(10548000, "verbose")).toBe("~2 giờ 55 phút còn lại");
  });
});

describe("cleanRenderMessage", () => {
  it("strips trailing frame count parentheses to prevent duplication", () => {
    expect(cleanRenderMessage("Đang tạo giọng đọc TTS (297/2053)")).toBe("Đang tạo giọng đọc TTS");
    expect(cleanRenderMessage("Đang dựng video phân đoạn (chunk 1 — 10/2053 frames)")).toBe("Đang dựng video phân đoạn");
    expect(cleanRenderMessage("Đang tạo lời dẫn AI (1/2053)")).toBe("Đang tạo lời dẫn AI");
  });

  it("preserves message without frame count parentheses", () => {
    expect(cleanRenderMessage("Đang chuẩn bị render…")).toBe("Đang chuẩn bị render…");
    expect(cleanRenderMessage("Đang ghép và hậu kỳ")).toBe("Đang ghép và hậu kỳ");
  });
});
