export type OrderedProject = { project_id: string; chapters: { scenes: { id: string }[] }[] };

export function frameMoveArgs(current: OrderedProject | null, projectId: string, frames: readonly { scene_id?: string }[], frameIndex: number, direction: -1 | 1) {
  const source = frames[frameIndex]?.scene_id;
  const target = frames[frameIndex + direction]?.scene_id;
  if (current?.project_id === projectId && source && target && source !== target) {
    for (const [chapterIdx, chapter] of current.chapters.entries()) {
      const fromIdx = chapter.scenes.findIndex(scene => scene.id === source);
      const toIdx = fromIdx + direction;
      if (fromIdx >= 0 && chapter.scenes[toIdx]?.id === target) {
        return { chapterIdx, fromIdx, toIdx, expectedProjectId: projectId, expectedSceneId: source };
      }
    }
  }
  throw new Error("Chỉ có thể đổi vị trí hai khung liền nhau trong cùng chương. Hãy tải lại nếu thứ tự đã thay đổi.");
}
