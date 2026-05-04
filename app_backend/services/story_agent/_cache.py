from __future__ import annotations

from typing import Any

from app_backend.services.story_agent._text_utils import _safe_text, _utc_now


class CacheMixin:
    def _mark_frame_state(self, row_index: int, payload: dict[str, Any]) -> None:
        self.project_manager.update_frame_pipeline_state(row_index, payload)

    def _update_row_text(self, row_index: int, text: str) -> None:
        self.project_manager.update_row_data(row_index, text=text)

    @staticmethod
    def _emit_progress(progress_callback, *, current: int, total: int) -> None:
        if not progress_callback:
            return
        safe_total = max(1, total)
        percent = int((current / safe_total) * 100)
        progress_callback(
            f"frame {current}/{safe_total}",
            percent,
            {
                "phase": "running",
                "current": current,
                "total_frames": safe_total,
                "message": f"frame {current}/{safe_total}",
            },
        )

    def _load_cached_frame_agent_result(
        self, row_index: int, image_path: str | None
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        signature = self._image_signature(image_path)
        if not signature:
            return None, None, ""
        frame_state = self.project_manager.get_frame_pipeline_state_by_row(row_index)
        if not isinstance(frame_state, dict):
            return None, None, signature
        if _safe_text(frame_state.get("image_signature")) != signature:
            return None, None, signature
        cached_evidence = (
            frame_state.get("cached_evidence_packet")
            if isinstance(frame_state.get("cached_evidence_packet"), dict)
            else None
        )
        cached_narration = (
            frame_state.get("cached_narration_packet")
            if isinstance(frame_state.get("cached_narration_packet"), dict)
            else None
        )
        return cached_evidence, cached_narration, signature

    def _save_cached_frame_agent_result(
        self,
        row_index: int,
        *,
        image_signature: str,
        evidence_packet: dict[str, Any],
        narration_packet: dict[str, Any],
    ) -> None:
        self._mark_frame_state(
            row_index,
            {
                "image_signature": image_signature,
                "cached_evidence_packet": evidence_packet,
                "cached_narration_packet": narration_packet,
                "updated_at": _utc_now(),
            },
        )
