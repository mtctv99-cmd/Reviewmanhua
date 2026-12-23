import { useState } from "react";

export type RetrySelection = { stage: "narration" | "tts"; sceneIds: string[] };
type RetryFrame = { scene_id?: string; text: string };

export function retryTargets(frames: readonly RetryFrame[], stage: RetrySelection["stage"], selected: Set<string>) {
  return frames.flatMap(frame => frame.scene_id && selected.has(frame.scene_id) && (stage === "narration" || frame.text.trim())
    ? [frame.scene_id] : []);
}

export function FrameRetryPicker({ frames, failed, onConfirm }: {
  frames: readonly RetryFrame[];
  failed: Record<RetrySelection["stage"], string[]>;
  onConfirm: (selection: RetrySelection) => void;
}) {
  const [stage, setStage] = useState<RetrySelection["stage"]>(failed.narration.length ? "narration" : "tts");
  const [selected, setSelected] = useState(() => new Set(failed[stage]));
  const sceneIds = retryTargets(frames, stage, selected);
  const errors = new Set(failed[stage]);
  return <>
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
      {(["narration", "tts"] as const).map(option => <button key={option} type="button" aria-pressed={stage === option}
        className={stage === option ? "btn primary" : "btn"} onClick={() => {
          if (stage === option) return;
          setStage(option);
          setSelected(new Set(failed[option]));
        }}>{option === "tts" ? "Tạo lại TTS" : "Viết lại lời"} ({failed[option].length} lỗi)</button>)}
      <button type="button" onClick={() => setSelected(errors)}>Chỉ chọn lỗi</button>
      <button type="button" onClick={() => setSelected(new Set())}>Bỏ chọn</button>
    </div>
    <p>{stage === "tts" ? "Giữ nguyên lời kể. Frame chưa có lời không thể tạo TTS." : "Viết lại lời cho các frame đã chọn."}</p>
    <div style={{ maxHeight: "40vh", overflowY: "auto" }}>
      {frames.map((frame, index) => {
        if (!frame.scene_id) return null;
        const sceneId = frame.scene_id;
        const disabled = stage === "tts" && !frame.text.trim();
        return <label key={frame.scene_id} style={{ display: "flex", gap: 8, padding: 4 }}>
          <input type="checkbox" disabled={disabled} checked={!disabled && selected.has(frame.scene_id)} onChange={() => {
            const next = new Set(selected);
            if (!next.delete(sceneId)) next.add(sceneId);
            setSelected(next);
          }} />
          <span>#{index + 1} {errors.has(frame.scene_id) && "[Lỗi] "}{frame.text.slice(0, 100) || "Chưa có lời"}</span>
        </label>;
      })}
    </div>
    <button type="button" disabled={!sceneIds.length} onClick={() => onConfirm({ stage, sceneIds })}>
      {stage === "tts" ? "Tạo lại TTS" : "Viết lại lời"} cho {sceneIds.length} frame
    </button>
  </>;
}
