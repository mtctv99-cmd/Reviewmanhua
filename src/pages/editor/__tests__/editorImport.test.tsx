import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { createImageImportPayload, createRetryPayload, retryableFailuresForStage } from "../editorImport";
import { fireEvent, render, screen } from "@testing-library/react";
import { ImageImportOptionsModal, DuplicateChoiceModal } from "../ImageImportOptionsModal";
import { createRenderFullPayload } from "../pipelineJobRequest";

describe("editor import and retry contracts", () => {
  it("defaults image import to natural order, copy, and duplicate confirmation", () => {
    expect(createImageImportPayload(["a.png", "b.png"], { order: "natural", sourceMode: "copy" })).toEqual({
      file_paths: ["a.png", "b.png"], append_mode: true, order: "natural", source_mode: "copy", duplicates: "ask",
    });
  });

  it("supports selected order, linked files, and explicit duplicate resolution", () => {
    expect(createImageImportPayload(["b.png", "a.png"], { order: "keep_selected", sourceMode: "link", duplicates: "skip" }))
      .toMatchObject({ order: "keep_selected", source_mode: "link", duplicates: "skip" });
  });

  it("shows import defaults together and leaves selection untouched when canceled", () => {
    const onImport = vi.fn();
    const onCancel = vi.fn();
    render(<ImageImportOptionsModal open selectedCount={12} onCancel={onCancel} onImport={onImport} />);
    expect(screen.getByText("Đã chọn 12 ảnh. Chọn thứ tự và cách lưu ảnh trong dự án.")).toBeTruthy();
    expect(screen.getByLabelText("Theo tên (2 trước 10)")).toBeChecked();
    expect(screen.getByLabelText("Sao chép vào dự án")).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Hủy" }));
    expect(onCancel).toHaveBeenCalledOnce();
    expect(onImport).not.toHaveBeenCalled();
  });

  it("maps selected options to import payload and exposes clear duplicate actions", () => {
    const onImport = vi.fn();
    render(<ImageImportOptionsModal open selectedCount={2} onCancel={vi.fn()} onImport={onImport} />);
    fireEvent.click(screen.getByLabelText("Giữ thứ tự đã chọn"));
    fireEvent.click(screen.getByLabelText("Liên kết ảnh gốc"));
    fireEvent.click(screen.getByRole("button", { name: "Nhập ảnh" }));
    expect(createImageImportPayload(["a.png", "b.png"], onImport.mock.calls[0][0])).toMatchObject({
      order: "keep_selected", source_mode: "link", duplicates: "ask",
    });

    const onChoose = vi.fn();
    render(<DuplicateChoiceModal open duplicateCount={3} onCancel={vi.fn()} onChoose={onChoose} />);
    expect(screen.getByText("Phát hiện 3 ảnh trùng. Bạn muốn xử lý thế nào?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Bỏ qua ảnh trùng" }));
    expect(onChoose).toHaveBeenCalledWith("skip");
  });

  it("creates retries with stable scene IDs and separates TTS from narration failures", () => {
    const failures = [
      { scene_id: "s_a", stage: "narration", error: "writer failed" },
      { scene_id: "s_b", stage: "tts", error: "synthesis failed" },
      { scene_id: "", stage: "tts", error: "invalid id" },
    ];
    expect(retryableFailuresForStage(failures, "tts").map((item) => item.scene_id)).toEqual(["s_b"]);
    expect(createRetryPayload("project-1", ["s_b"], "tts")).toEqual({ project_id: "project-1", scene_ids: ["s_b"], stage: "tts" });
  });

  it.each(["tts_only", "render_only"] as const)("never forces text or TTS in %s mode", (mode) => {
    expect(createRenderFullPayload({ mode, forceText: true, forceTts: true })).toEqual({
      mode, force_text: false, force_tts: false, start_frame_index: 0,
    });
  });

  it("keeps the existing full render behavior and optional profile", () => {
    const payload = createRenderFullPayload({ forceText: true, forceTts: true, startFrameIndex: 3 });
    expect(payload).toMatchObject({ mode: "full", force_text: true, force_tts: true, start_frame_index: 3 });
  });
});
