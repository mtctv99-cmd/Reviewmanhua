import csv
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger("MKStudio.Narration.VisualHistory")

_CHAR_PER_TOKEN_VI = 2.5


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(str(text)) / _CHAR_PER_TOKEN_VI))


def get_csv_path(project_dir: Path | str | None) -> Path | None:
    if not project_dir:
        return None
    p = Path(project_dir)
    if p.is_file():
        p = p.parent
    return p / "visual_history.csv"


def append_visual_event(
    project_dir: Path | str | None,
    frame_index: int,
    visual_event: str,
    characters: list[str] | str = "",
    emotion: str = "",
) -> None:
    csv_path = get_csv_path(project_dir)
    if not csv_path:
        return

    # Chuẩn hóa characters thành chuỗi
    if isinstance(characters, list):
        char_str = ", ".join(str(c) for c in characters)
    else:
        char_str = str(characters)

    row = {
        "frame_index": str(frame_index),
        "visual_event": str(visual_event).strip(),
        "characters": char_str.strip(),
        "emotion": str(emotion).strip(),
    }

    file_exists = csv_path.exists()
    try:
        # Đảm bảo thư mục cha tồn tại
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f, fieldnames=["frame_index", "visual_event", "characters", "emotion"]
            )
            if not file_exists:
                writer.writeheader()
            writer.writerow(row)
    except Exception as exc:
        logger.warning("visual_history.append_failed path=%s err=%s", csv_path, exc)


def load_visual_history_by_budget(
    project_dir: Path | str | None, max_tokens: int = 30000
) -> list[str]:
    """Đọc file CSV từ dưới lên và gom các visual_event cho đến khi vượt token budget."""
    csv_path = get_csv_path(project_dir)
    if not csv_path or not csv_path.exists():
        return []

    rows: list[dict[str, str]] = []
    try:
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            # Kiểm tra xem header có đủ cột không
            if reader.fieldnames and all(
                col in reader.fieldnames for col in ["frame_index", "visual_event"]
            ):
                rows = list(reader)
    except Exception as exc:
        logger.warning("visual_history.load_failed path=%s err=%s", csv_path, exc)
        return []

    # Đi ngược từ cuối lên
    selected_events: list[str] = []
    current_tokens = 0

    for row in reversed(rows):
        frame_idx = row.get("frame_index") or ""
        event = row.get("visual_event") or ""
        chars = row.get("characters") or ""
        emo = row.get("emotion") or ""

        if not event:
            continue

        # Format dòng tóm tắt trực quan phong phú
        char_suffix = f" (Nhân vật: {chars})" if chars else ""
        emo_suffix = f" (Cảm xúc: {emo})" if emo else ""
        line = f"F{frame_idx}: {event}{char_suffix}{emo_suffix}"

        cost = _estimate_tokens(line) + 8  # Dự phòng overhead
        if current_tokens + cost > max_tokens:
            break

        selected_events.insert(0, line)
        current_tokens += cost

    return selected_events


def truncate_visual_history(project_dir: Path | str | None, start_frame_index: int) -> None:
    """Làm sạch file CSV: xoá trắng nếu start_frame_index=0, hoặc chỉ giữ dòng < start_frame_index."""
    csv_path = get_csv_path(project_dir)
    if not csv_path or not csv_path.exists():
        return

    if start_frame_index == 0:
        try:
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(
                    f, fieldnames=["frame_index", "visual_event", "characters", "emotion"]
                )
                writer.writeheader()
            logger.info("visual_history.truncated_all path=%s", csv_path)
        except Exception as exc:
            logger.warning("visual_history.truncate_failed path=%s err=%s", csv_path, exc)
        return

    rows: list[dict[str, str]] = []
    try:
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames and all(
                col in reader.fieldnames for col in ["frame_index", "visual_event"]
            ):
                rows = list(reader)
    except Exception as exc:
        logger.warning("visual_history.truncate_read_failed path=%s err=%s", csv_path, exc)
        return

    filtered_rows: list[dict[str, str]] = []
    for row in rows:
        try:
            idx = int(row.get("frame_index") or -1)
        except ValueError:
            idx = -1
        if idx >= 0 and idx < start_frame_index:
            filtered_rows.append(row)

    try:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f, fieldnames=["frame_index", "visual_event", "characters", "emotion"]
            )
            writer.writeheader()
            writer.writerows(filtered_rows)
        logger.info(
            "visual_history.truncated_to frame=%d path=%s kept=%d",
            start_frame_index,
            csv_path,
            len(filtered_rows),
        )
    except Exception as exc:
        logger.warning("visual_history.truncate_write_failed path=%s err=%s", csv_path, exc)


def append_visual_events_batch(project_dir: Path | str | None, events: list[dict]) -> None:
    if not events:
        return
    csv_path = get_csv_path(project_dir)
    if not csv_path:
        return
    file_exists = csv_path.exists()
    try:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "a", newline="", encoding="utf-8") as f_csv:
            writer = csv.DictWriter(
                f_csv, fieldnames=["frame_index", "visual_event", "characters", "emotion"]
            )
            if not file_exists:
                writer.writeheader()
            for ev in events:
                chars = ev.get("characters", "")
                if isinstance(chars, list):
                    char_str = ", ".join(str(c) for c in chars)
                else:
                    char_str = str(chars)
                row = {
                    "frame_index": str(ev.get("frame_index")),
                    "visual_event": str(ev.get("visual_event", "")).strip(),
                    "characters": char_str.strip(),
                    "emotion": str(ev.get("emotion", "")).strip(),
                }
                writer.writerow(row)
    except Exception as exc:
        logger.warning("visual_history.append_batch_failed path=%s err=%s", csv_path, exc)
