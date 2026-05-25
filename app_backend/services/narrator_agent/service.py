"""Narrator Agent — service wiring. Post-processes pipeline output."""
from __future__ import annotations

import logging
import re
from typing import Any

_logger = logging.getLogger("MKStudio.NarratorAgent.Service")

_SERIALIZATION_BUG = re.compile(r'^\{"narration",\s*"')
_CLEAN_TEXT = re.compile(r'[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]')


class NarratorAgentService:
    """Post-processes narrations after pipeline completes.

    Instead of re-generating text (which can make things worse),
    this service:
    1. Reads existing narration_text from project state
    2. Cleans up serialization bugs / corrupted frames
    3. Removes repeated openers across adjacent frames
    4. Persists cleaned text back to project
    """

    def __init__(
        self,
        *,
        copilot_client: Any | None = None,
        openai_client: Any | None = None,
        story_context_service: Any | None = None,
        project_service: Any | None = None,
        event_hub: Any | None = None,
        db_adapter: Any | None = None,
    ) -> None:
        self._project_service = project_service
        self._event_hub = event_hub

    async def run_narrator_agent(
        self,
        payload: dict[str, Any],
        *,
        on_progress: Any | None = None,
        cancel_check: Any | None = None,
    ) -> dict[str, Any]:
        """Clean up narrations from the completed pipeline."""
        if self._project_service is None:
            return {"status": "failed", "error": "No project service"}

        all_frames = self._project_service.list_frames()
        if not all_frames:
            return {"status": "failed", "error": "No frames"}

        start = max(0, int(payload.get("frame_start", 0)))
        end = int(payload.get("frame_end", len(all_frames))) if payload.get("frame_end") else len(all_frames)
        end = min(end, len(all_frames))

        cleaned = 0
        fixed_serialization = 0
        fixed_repeats = 0
        fixed_encoding = 0

        recent_texts: list[str] = []
        recent_openers: list[str] = []

        for idx in range(start, end):
            try:
                state = self._project_service.manager.get_frame_pipeline_state_by_row(idx)
                if not isinstance(state, dict):
                    continue
                text = str(state.get("narration_text") or state.get("caption") or "").strip()
                if not text:
                    continue

                original = text

                # 1. Fix serialization bugs
                text = self._fix_serialization(text)
                if text != original:
                    fixed_serialization += 1
                    original = text

                # 2. Fix mojibake (double-encoded UTF-8)
                text = self._fix_encoding(text)
                if text != original:
                    fixed_encoding += 1
                    original = text

                # 3. Remove repeated openers
                opener = " ".join(text.split()[:4]).lower()
                if opener and opener in recent_openers[-4:]:
                    words = text.split()
                    if len(words) > 6:
                        text = " ".join(words[3:])
                        fixed_repeats += 1

                # 4. Track for anti-repeat
                if text:
                    recent_texts.append(text)
                    recent_texts = recent_texts[-12:]
                    opener = " ".join(text.split()[:4]).lower()
                    recent_openers.append(opener)
                    recent_openers = recent_openers[-8:]

                # 5. Persist if changed
                if text != state.get("narration_text", ""):
                    self._project_service.manager.update_frame_pipeline_state(
                        idx,
                        {"narration_text": text, "caption": text, "stage": "narrator_cleanup"},
                        record_history=False,
                        emit_change=False,
                    )
                    cleaned += 1

            except Exception as exc:
                _logger.debug("narrator_cleanup:frame_error idx=%d %s", idx, exc)

        if self._project_service.manager.file_path:
            try:
                self._project_service.manager.save_project()
            except Exception:
                pass

        _logger.info(
            "narrator_cleanup:done frames=%d cleaned=%d serialization=%d encoding=%d repeats=%d",
            end - start, cleaned, fixed_serialization, fixed_encoding, fixed_repeats,
        )
        return {
            "status": "completed",
            "frames_processed": end - start,
            "cleaned": cleaned,
            "fixed_serialization": fixed_serialization,
            "fixed_encoding": fixed_encoding,
            "fixed_repeats": fixed_repeats,
        }

    @staticmethod
    def _fix_serialization(text: str) -> str:
        """Fix raw Python tuple leaked into text."""
        if not text:
            return text
        if text.startswith('{"narration"') or text.startswith("{'narration'"):
            m = re.search(r'"narration"\s*,\s*"((?:[^"\\]|\\.)*)"', text)
            if m:
                inner = m.group(1)
                return inner.strip()
            if text.startswith('{"narration", "'):
                # Try to extract: {"narration", "actual text", ...}
                parts = text.split('", "')
                if len(parts) >= 2:
                    return parts[1].split('"')[0].strip()
            # Last resort: truncate the JSON portion
            return text.split('}", "')[0].replace('{"narration", "', '').strip('"')
        return text

    @staticmethod
    def _fix_encoding(text: str) -> str:
        """Fix common mojibake/double-encoding issues."""
        if not text:
            return text
        # Remove non-Vietnamese, non-ASCII printable garbage chars
        # that appear from double-encoding
        text = re.sub(r'[^\x20-\x7E\u00C0-\u024F\u1EA0-\u1EFF\u0100-\u017F]', '', text)
        # Normalize whitespace
        text = re.sub(r'\s+', ' ', text).strip()
        return text
