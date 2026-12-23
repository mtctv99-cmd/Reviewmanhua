export type DuplicatePolicy = "ask" | "keep" | "skip";
export type ImageImportOrder = "natural" | "keep_selected";
export type ImageImportSource = "copy" | "link";

export function createImageImportPayload(
  filePaths: string[],
  options: { order: ImageImportOrder; sourceMode: ImageImportSource; duplicates?: DuplicatePolicy },
) {
  return {
    file_paths: filePaths,
    append_mode: true,
    order: options.order,
    source_mode: options.sourceMode,
    duplicates: options.duplicates ?? "ask",
  } as const;
}

export type RetryableFailure = { scene_id: string; stage: string; error: string };
export function retryableFailuresForStage<T extends RetryableFailure>(items: T[], stage: "narration" | "tts"): T[] {
  return items.filter((item) => item.stage === stage && item.scene_id.length > 0);
}

export function createRetryPayload(projectId: string, sceneIds: string[], stage: "narration" | "tts") {
  if (!projectId || sceneIds.length === 0) throw new Error("Thiếu dự án hoặc khung lỗi để thử lại.");
  return { project_id: projectId, scene_ids: sceneIds, stage } as const;
}
