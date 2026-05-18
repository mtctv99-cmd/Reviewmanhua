from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def _row_get(row: Mapping[str, Any], key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except (KeyError, TypeError):
        return default


def _frame_number_to_project_index(frame_number: Any) -> int | None:
    try:
        value = int(frame_number)
    except (TypeError, ValueError):
        return None
    if value < 1:
        return 0
    return value - 1


def apply_review_segments_to_project(
    project_service: Any,
    rows: Sequence[Mapping[str, Any]],
    *,
    segment_ids: Sequence[str] | None = None,
    overwrite_user_edited: bool = False,
) -> dict[str, Any]:
    """Copy Review Agent script segment text into project frames.

    Review Agent stores frame numbers as 1-based story frame numbers. ProjectService
    updates rows by 0-based project index, so all callers must pass through this
    helper instead of calling update_frame directly.
    """

    target_ids = set(segment_ids) if segment_ids else None
    applied_segments: list[str] = []
    skipped_segments: list[str] = []
    applied_frames: list[int] = []
    failed_frames: list[int] = []

    for row in rows:
        segment_id = str(_row_get(row, "id", "") or "")
        if not segment_id:
            skipped_segments.append("")
            continue
        if target_ids is not None and segment_id not in target_ids:
            continue

        status = str(_row_get(row, "status", "") or "")
        if status in {"user_edited", "approved"} and not overwrite_user_edited:
            skipped_segments.append(segment_id)
            continue

        text_tts = str(_row_get(row, "text_tts", "") or "").strip()
        if not text_tts:
            skipped_segments.append(segment_id)
            continue

        frame_start = _frame_number_to_project_index(_row_get(row, "frame_start"))
        frame_end = _frame_number_to_project_index(_row_get(row, "frame_end"))
        if frame_start is None or frame_end is None:
            skipped_segments.append(segment_id)
            continue

        start = min(frame_start, frame_end)
        end = max(frame_start, frame_end)
        segment_applied = False
        for frame_index in range(start, end + 1):
            try:
                updated = project_service.update_frame(
                    frame_index,
                    {"text": text_tts},
                )
            except Exception:
                failed_frames.append(frame_index)
                continue
            if updated is None:
                failed_frames.append(frame_index)
                continue
            applied_frames.append(frame_index)
            segment_applied = True

        if segment_applied:
            applied_segments.append(segment_id)
        else:
            skipped_segments.append(segment_id)

    return {
        "applied_segments": applied_segments,
        "skipped_segments": skipped_segments,
        "applied_frames": applied_frames,
        "failed_frames": failed_frames,
    }
