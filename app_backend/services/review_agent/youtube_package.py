from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.services.project_service import ProjectService


class YouTubePackageGenerator:
    def __init__(
        self, db_adapter: StoryContextSQLiteAdapter, project_service: ProjectService
    ) -> None:
        self._db = db_adapter
        self._project_service = project_service

    def generate_metadata(self, run_id: str) -> dict[str, Any]:
        rows = self._db.list_review_script_segments(run_id)
        story_id = str(rows[0].get("story_id") or "") if rows else ""
        characters = self._db.get_characters(story_id) if story_id else []

        segments_approved = [r for r in rows if r.get("status") == "approved"]
        full_text = " ".join(str(r.get("text_tts") or "") for r in segments_approved)
        word_count = len(full_text.split())

        char_names = [str(c.canonical_name or "") for c in characters if c.canonical_name]
        char_snippet = (
            f"{', '.join(char_names[:3])}{'...' if len(char_names) > 3 else ''}"
            if char_names
            else "các nhân vật chính"
        )

        first_line = ""
        if full_text:
            sentences = full_text.replace("...", ".").split(".")
            for s in sentences:
                stripped = s.strip()
                if len(stripped) > 10:
                    first_line = stripped
                    break

        title = f"Review Truyện: {char_snippet}"
        if len(title) > 80:
            title = title[:77] + "..."

        description_parts = [
            f"📖 Review truyện {char_snippet}",
            "",
        ]
        if first_line:
            description_parts.append(first_line)
            description_parts.append("")
        description_parts.extend(
            [
                "───",
                "",
                "📌 Nội dung: Phân tích tình tiết, nhân vật và diễn biến chính.",
                "📌 Đây là bản review tổng hợp từ các frame truyện.",
                "",
                "───",
                "",
                "🔔 Đừng quên Like & Subscribe để xem thêm review truyện hấp dẫn!",
            ]
        )
        description = "\n".join(description_parts)

        tags = [
            "review truyện",
            "truyện tranh",
            "tóm tắt truyện",
            *[f"nhân vật {n}" for n in char_names[:5]],
            "story review",
            "manga review",
        ]
        tags = tags[:10]

        thumbnail_prompt = (
            f"Tạo thumbnail cho video review truyện với nhân vật {char_snippet}. "
            f"Phong cách gay cấn, màu sắc nổi bật. "
            f"Có dòng chữ lớn 'REVIEW TRUYỆN' ở giữa."
        )

        short_summary = (
            f"Review {char_snippet}. "
            f"Tổng hợp từ {len(segments_approved)} đoạn script, "
            f"{word_count} từ."
        )

        metadata = {
            "run_id": run_id,
            "story_id": story_id,
            "generated_at": datetime.now().isoformat(),
            "title": title,
            "description": description,
            "tags": tags,
            "tags_text": ", ".join(tags),
            "thumbnail_prompt": thumbnail_prompt,
            "short_summary": short_summary,
            "stats": {
                "segments_approved": len(segments_approved),
                "total_segments": len(rows),
                "word_count": word_count,
                "character_count": len(char_names),
            },
        }
        return {"ok": True, "metadata": metadata, "issues": []}

    def export_package(self, run_id: str, output_dir: str | Path | None = None) -> dict[str, Any]:
        result = self.generate_metadata(run_id)
        if not result["ok"]:
            return result
        metadata = result["metadata"]
        rows = self._db.list_review_script_segments(run_id)

        root = self._project_root()
        if output_dir is None:
            output_dir = root / "publish" / datetime.now().strftime("%Y%m%d_%H%M%S")
        else:
            output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        (output_dir / "title.txt").write_text(metadata["title"], encoding="utf-8")
        (output_dir / "description.txt").write_text(metadata["description"], encoding="utf-8")
        (output_dir / "tags.txt").write_text(metadata["tags_text"], encoding="utf-8")
        (output_dir / "thumbnail_prompt.txt").write_text(
            metadata["thumbnail_prompt"], encoding="utf-8"
        )
        script_text = "\n\n".join(
            f"[Segment {r['segment_index']}] {r.get('text_tts', '')}" for r in rows
        )
        (output_dir / "review_script.txt").write_text(script_text, encoding="utf-8")
        (output_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        try:
            preview_dir = root / "review_agent_render" / run_id
            if preview_dir.is_dir():
                mp4_files = list(preview_dir.glob("*.mp4"))
                if mp4_files:
                    import shutil

                    latest_mp4 = max(mp4_files, key=lambda f: f.stat().st_mtime)
                    shutil.copy2(latest_mp4, output_dir / "video.mp4")
        except Exception:
            pass

        return {
            "ok": True,
            "output_dir": str(output_dir),
            "metadata": metadata,
            "issues": [],
        }

    def _project_root(self) -> Path:
        project_file = str(self._project_service.manager.file_path or "").strip()
        if not project_file:
            raise ValueError("Chưa mở project.")
        return Path(project_file).resolve().parent
