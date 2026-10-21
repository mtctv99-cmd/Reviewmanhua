import { describe, expect, it } from "vitest";
import { formatEta, cleanRenderMessage, normalizeAISettings } from "../editorUtils";
import type { AISettings } from "../editorTypes";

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

describe("normalizeAISettings — round-trip persistence", () => {
  it("keeps models.fallback_model/embedding and full memory_rag so Save does not reset them", () => {
    const normalized = normalizeAISettings({
      models: {
        main_model: "gemini-3.8-flash",
        fallback_model: "deepseek-chat",
        embedding: "text-embedding-3-small",
      },
      memory_rag: {
        enabled: false,
        mode: "custom",
        top_k: 12,
        prefer_recent_frames: false,
      },
    });

    expect(normalized.models).toEqual({
      main_model: "gemini-3.8-flash",
      fallback_model: "deepseek-chat",
      embedding: "text-embedding-3-small",
    });
    expect(normalized.memory_rag).toEqual({
      enabled: false,
      mode: "custom",
      top_k: 12,
      prefer_recent_frames: false,
    });
  });

  it("falls back to backend-compatible defaults when fields are absent (old settings.json)", () => {
    // settings.json cũ có thể thiếu field -> cast để mô phỏng payload runtime.
    const legacy = {
      models: { main_model: "m1" },
      memory_rag: { top_k: 6 },
    } as unknown as Partial<AISettings>;
    const normalized = normalizeAISettings(legacy);

    expect(normalized.models).toEqual({
      main_model: "m1",
      fallback_model: "gemini-3.8-flash",
      embedding: "local",
    });
    expect(normalized.memory_rag).toEqual({
      enabled: true,
      mode: "story",
      top_k: 6,
      prefer_recent_frames: true,
    });
  });
});
