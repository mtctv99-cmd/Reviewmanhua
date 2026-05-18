import { useState } from "react";

import { Button } from "../../components/ui";
import type { ReviewAgentScriptSegment } from "./types";

type ReviewScriptPreviewProps = {
  segments: ReviewAgentScriptSegment[];
  savingSegmentId: string | null;
  onSaveSegment: (segmentId: string, textTts: string, userEdited: boolean) => void;
  onHighlightFrame: (frameIndex: number) => void;
};

export function ReviewScriptPreview({
  segments,
  savingSegmentId,
  onSaveSegment,
  onHighlightFrame,
}: ReviewScriptPreviewProps) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});

  if (segments.length === 0) {
    return <div className="review-agent-empty">Chưa có segment nào.</div>;
  }

  return (
    <div className="review-agent-script-list">
      <div className="review-agent-run-line">Run: {segments[0]?.run_id}</div>
      {segments.map((segment) => {
        const draft = drafts[segment.segment_id] ?? segment.text_tts;
        const saving = savingSegmentId === segment.segment_id;
        return (
          <article key={segment.segment_id} className="review-agent-script-card">
            <header className="review-agent-script-header">
              <button
                type="button"
                className="review-agent-frame-link"
                onClick={() => onHighlightFrame(segment.frame_start)}
              >
                <strong>Segment {segment.segment_index}</strong>
                <span>Frame {segment.frame_start}</span>
              </button>
            </header>
            <textarea
              className="review-agent-script-textarea"
              value={draft}
              onChange={(event) => setDrafts((current) => ({
                ...current,
                [segment.segment_id]: event.target.value,
              }))}
            />
            <footer className="review-agent-script-actions">
              <Button
                variant="secondary"
                size="sm"
                disabled={saving || draft.trim() === segment.text_tts.trim()}
                onClick={() => onSaveSegment(segment.segment_id, draft, true)}
              >
                Lưu
              </Button>
            </footer>
          </article>
        );
      })}
    </div>
  );
}
