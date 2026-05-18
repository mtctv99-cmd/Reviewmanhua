"""
_state.py — Working State, Session Window, Chapter Script management.

Chứa các methods liên quan đến state management từ StoryAgentRuntime:
  - _default_working_state
  - _load_working_state
  - _load_context_window_size
  - _save_working_state
  - _update_working_state
  - _build_session_window
  - _build_recent_narrations
  - _build_recent_openers
  - _ensure_story_binding
  - _load_chapter_lines
  - _store_chapter_line
  - _finalize_chapter_script
  - _build_chapter_script
"""

from __future__ import annotations

from typing import Any

from app_backend.services.story_agent._text_utils import (
    _canonical_character_key,
    _cleanup_final_vietnamese,
    _safe_text,
    _utc_now,
)


def _default_working_state() -> dict[str, Any]:
    return {
        "current_plot": "",
        "active_characters": [],
        "character_aliases": {},
        "character_reference_memory": {},
        "character_reference_lock": {},
        "current_scene": "",
        "emotional_tone": "",
        "current_conflict": "",
        "open_loops": [],
        "open_threads": [],  # T7: unresolved story threads, max 6
        "recent_events": [],
        "last_frame_index": 0,
        "current_arc": "",
        "active_chars": [],
        "tension_level": 4,
        "tension_curve": [],  # T7: list[int] last 10 tension values
        "consecutive_emphasis_count": 0,  # T7: for tempo anti-repeat logic
        "plot_threads": [],
        "chapter_mood": "building",
        "opener_history": [],
        "rhythm_pattern": [],
        "frames_since_dialogue": 0,
        "last_character_speaking": "",
        "last_key_event": "",
    }


def _load_working_state(project_manager) -> dict[str, Any]:
    pipeline = project_manager.get_pipeline_settings()
    raw = pipeline.get("agent_runtime_state", {}) if isinstance(pipeline, dict) else {}
    if isinstance(raw, dict):
        state = dict(_default_working_state())
        state.update({k: v for k, v in raw.get("working_state", {}).items() if k in state})
        state["active_characters"] = [
            _safe_text(item) for item in state.get("active_characters", []) if _safe_text(item)
        ]
        aliases = state.get("character_aliases")
        if isinstance(aliases, dict):
            state["character_aliases"] = {
                _canonical_character_key(key): _safe_text(value)
                for key, value in aliases.items()
                if _canonical_character_key(key) and _safe_text(value)
            }
        else:
            state["character_aliases"] = {}
        reference_memory = state.get("character_reference_memory")
        if isinstance(reference_memory, dict):
            state["character_reference_memory"] = {
                _safe_text(key): _safe_text(value)
                for key, value in reference_memory.items()
                if _safe_text(key) and _safe_text(value)
            }
        else:
            state["character_reference_memory"] = {}
        state["open_loops"] = [
            _safe_text(item) for item in state.get("open_loops", []) if _safe_text(item)
        ]
        state["recent_events"] = [
            _safe_text(item) for item in state.get("recent_events", []) if _safe_text(item)
        ]
        state["active_chars"] = [
            _safe_text(item) for item in state.get("active_chars", []) if _safe_text(item)
        ]
        state["opener_history"] = [
            _safe_text(item) for item in state.get("opener_history", []) if _safe_text(item)
        ][-10:]
        state["rhythm_pattern"] = [
            _safe_text(item) for item in state.get("rhythm_pattern", []) if _safe_text(item)
        ][-10:]
        state["plot_threads"] = [
            item
            for item in state.get("plot_threads", [])
            if isinstance(item, dict) and _safe_text(item.get("desc"))
        ][:10]
        try:
            state["tension_level"] = max(1, min(10, int(state.get("tension_level") or 4)))
        except (TypeError, ValueError):
            state["tension_level"] = 4
        return state
    return _default_working_state()


def _load_context_window_size(project_manager) -> int:
    pipeline = project_manager.get_pipeline_settings() or {}
    raw = pipeline.get("session_window_size", 10) if isinstance(pipeline, dict) else 10
    try:
        size = int(raw)
    except (TypeError, ValueError):
        size = 10
    return max(1, min(20, size))


def _build_session_window(
    project_manager, rows: list[tuple[Any, ...]], idx: int, window_size: int = 5
) -> list[str]:
    session_window: list[str] = []
    start = max(0, idx - max(1, window_size * 3))
    for row_index in range(start, idx):
        frame_state = project_manager.get_frame_pipeline_state_by_row(row_index)
        state_caption = ""
        if isinstance(frame_state, dict) and _safe_text(frame_state.get("status")) == "completed":
            state_caption = _safe_text(
                frame_state.get("narration_text") or frame_state.get("caption")
            )
        if state_caption:
            session_window.append(state_caption)
            continue
        if isinstance(frame_state, dict) and _safe_text(frame_state.get("status")):
            continue
        row = rows[row_index]
        value = _safe_text(row[2] if len(row) > 2 else "")
        if value:
            session_window.append(value)
    return session_window[-max(1, window_size) :]


def _build_recent_narrations(
    project_manager, rows: list[tuple[Any, ...]], idx: int, window_size: int = 8
) -> list[str]:
    recent: list[str] = []
    start = max(0, idx - max(2, window_size * 2))
    for row_index in range(start, idx):
        frame_state = project_manager.get_frame_pipeline_state_by_row(row_index)
        state_narration = ""
        if isinstance(frame_state, dict) and _safe_text(frame_state.get("status")) == "completed":
            state_narration = _safe_text(
                frame_state.get("narration_text") or frame_state.get("caption")
            )
        if state_narration:
            recent.append(state_narration)
            continue
        if isinstance(frame_state, dict) and _safe_text(frame_state.get("status")):
            continue
        row = rows[row_index]
        value = _safe_text(row[2] if len(row) > 2 else "")
        if value:
            recent.append(value)
    return recent[-max(1, window_size) :]


def _save_working_state(
    project_manager,
    working_state: dict[str, Any],
    chapter_script: str,
    chapter_lines: list[dict[str, Any]],
) -> None:
    project_manager.update_pipeline_settings(
        agent_runtime_state={
            "working_state": working_state,
            "chapter_script": chapter_script,
            "chapter_script_lines": chapter_lines,
            "updated_at": _utc_now(),
        }
    )


def _load_chapter_lines(project_manager) -> list[dict[str, Any]]:
    runtime_payload = project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
    chapter_lines = (
        list(runtime_payload.get("chapter_script_lines") or [])
        if isinstance(runtime_payload, dict)
        else []
    )
    return [
        item for item in chapter_lines if isinstance(item, dict) and _safe_text(item.get("text"))
    ]


def _build_chapter_script(
    *,
    chapter_lines: list[dict[str, Any]],
    is_fast_preset_fn,
    chat_json_fn,
    cleanup_final_vietnamese_fn,
    logger,
) -> tuple[str, list[dict[str, Any]]]:
    clean_lines = [item for item in chapter_lines if _safe_text(item.get("text"))]
    if not clean_lines:
        return "", []
    joined_source = "\n".join(item["text"] for item in clean_lines)
    if is_fast_preset_fn():
        return joined_source, clean_lines
    try:
        data = chat_json_fn(
            tool_name="chapter_writer",
            system=(
                "Bạn là công cụ nối các dòng review truyện thành chapter script "
                "tiếng Việt mượt mà. "
                "Không bịa thêm dữ kiện. Chỉ làm mượt nhịp kể, giữ ngắn gọn. "
                "Trả JSON với key chapter_script."
            ),
            user_payload={
                "lines": clean_lines,
                "requirements": [
                    "chapter_script chỉ dùng tiếng Việt.",
                    "Không lặp mở đầu máy móc.",
                    "Không thêm dữ kiện ngoài các dòng được cung cấp.",
                ],
            },
            temperature=0.25,
            max_tokens=1200,
        )
        chapter_script = cleanup_final_vietnamese_fn(data.get("chapter_script") or "")
        if chapter_script:
            return chapter_script, clean_lines
    except Exception as exc:
        logger.warning("chapter_writer_failed error=%s", exc)
    return joined_source, clean_lines


def _store_chapter_line(
    project_manager,
    *,
    row_index: int,
    line_text: str,
    working_state: dict[str, Any],
    finalize: bool,
    load_chapter_lines_fn,
    build_chapter_script_fn,
    save_working_state_fn,
) -> tuple[str, list[dict[str, Any]]]:
    chapter_lines = [
        item for item in load_chapter_lines_fn() if int(item.get("row_index", -1)) != row_index
    ]
    chapter_lines.append({"row_index": row_index, "text": line_text})
    chapter_lines.sort(key=lambda item: int(item.get("row_index", 0)))
    if finalize:
        chapter_script, chapter_lines = build_chapter_script_fn(chapter_lines=chapter_lines)
    else:
        chapter_script = "\n".join(
            _safe_text(item.get("text")) for item in chapter_lines if _safe_text(item.get("text"))
        )
    save_working_state_fn(working_state, chapter_script, chapter_lines)
    return chapter_script, chapter_lines


def _finalize_chapter_script(
    *,
    project_manager,
    working_state: dict[str, Any],
    load_chapter_lines_fn,
    build_chapter_script_fn,
    save_working_state_fn,
) -> tuple[str, list[dict[str, Any]]]:
    chapter_lines = load_chapter_lines_fn()
    chapter_script, chapter_lines = build_chapter_script_fn(chapter_lines=chapter_lines)
    save_working_state_fn(working_state, chapter_script, chapter_lines)
    return chapter_script, chapter_lines


class WorkingStateMixin:
    """Mixin chứa toàn bộ logic working state và chapter script cho StoryAgentRuntime."""

    def _default_working_state(self) -> dict[str, Any]:
        return {
            "current_plot": "",
            "active_characters": [],
            "character_aliases": {},
            "character_reference_memory": {},
            "character_reference_lock": {},
            "current_scene": "",
            "emotional_tone": "",
            "current_conflict": "",
            "open_loops": [],
            "open_threads": [],  # T7: unresolved story threads, max 6
            "recent_events": [],
            "last_frame_index": 0,
            "current_arc": "",
            "active_chars": [],
            "tension_level": 4,
            "tension_curve": [],  # T7: list[int] last 10 tension values
            "consecutive_emphasis_count": 0,  # T7: for tempo anti-repeat logic
            "plot_threads": [],
            "chapter_mood": "building",
            "opener_history": [],
            "rhythm_pattern": [],
            "frames_since_dialogue": 0,
            "last_character_speaking": "",
            "last_key_event": "",
            "failure_patterns": {},  # T7/Req29: adaptive failure tracking
            "scene_memory_summary": "",  # T7/Req26: scene memory
            "arc_memory_threads": [],  # T7/Req26: arc memory
        }

    def _load_working_state(self) -> dict[str, Any]:
        pipeline = self.project_manager.get_pipeline_settings()
        raw = pipeline.get("agent_runtime_state", {}) if isinstance(pipeline, dict) else {}
        if isinstance(raw, dict):
            state = dict(self._default_working_state())
            state.update({k: v for k, v in raw.get("working_state", {}).items() if k in state})
            state["active_characters"] = [
                _safe_text(item) for item in state.get("active_characters", []) if _safe_text(item)
            ]
            aliases = state.get("character_aliases")
            if isinstance(aliases, dict):
                state["character_aliases"] = {
                    _canonical_character_key(key): _safe_text(value)
                    for key, value in aliases.items()
                    if _canonical_character_key(key) and _safe_text(value)
                }
            else:
                state["character_aliases"] = {}
            reference_memory = state.get("character_reference_memory")
            if isinstance(reference_memory, dict):
                state["character_reference_memory"] = {
                    _safe_text(key): _safe_text(value)
                    for key, value in reference_memory.items()
                    if _safe_text(key) and _safe_text(value)
                }
            else:
                state["character_reference_memory"] = {}
            state["open_loops"] = [
                _safe_text(item) for item in state.get("open_loops", []) if _safe_text(item)
            ]
            state["recent_events"] = [
                _safe_text(item) for item in state.get("recent_events", []) if _safe_text(item)
            ]
            state["active_chars"] = [
                _safe_text(item) for item in state.get("active_chars", []) if _safe_text(item)
            ]
            state["opener_history"] = [
                _safe_text(item) for item in state.get("opener_history", []) if _safe_text(item)
            ][-10:]
            state["rhythm_pattern"] = [
                _safe_text(item) for item in state.get("rhythm_pattern", []) if _safe_text(item)
            ][-10:]
            state["plot_threads"] = [
                item
                for item in state.get("plot_threads", [])
                if isinstance(item, dict) and _safe_text(item.get("desc"))
            ][:10]
            try:
                state["tension_level"] = max(1, min(10, int(state.get("tension_level") or 4)))
            except (TypeError, ValueError):
                state["tension_level"] = 4

            # T7: Sanitize open_threads (max 6)
            state["open_threads"] = [
                _safe_text(item) for item in state.get("open_threads", []) if _safe_text(item)
            ][:6]

            # T7: Sanitize tension_curve (list[int], last 10)
            raw_curve = state.get("tension_curve", [])
            if isinstance(raw_curve, list):
                sanitized_curve = []
                for v in raw_curve:
                    try:
                        sanitized_curve.append(max(1, min(10, int(v))))
                    except (TypeError, ValueError):
                        pass
                state["tension_curve"] = sanitized_curve[-10:]
            else:
                state["tension_curve"] = []

            # T7: Sanitize consecutive_emphasis_count
            try:
                state["consecutive_emphasis_count"] = max(
                    0, int(state.get("consecutive_emphasis_count", 0))
                )
            except (TypeError, ValueError):
                state["consecutive_emphasis_count"] = 0

            # T7/Req29: Sanitize failure_patterns
            fp = state.get("failure_patterns")
            if not isinstance(fp, dict):
                state["failure_patterns"] = {}

            return state
        return self._default_working_state()

    def _load_context_window_size(self) -> int:
        pipeline = self.project_manager.get_pipeline_settings() or {}
        raw = pipeline.get("session_window_size", 10) if isinstance(pipeline, dict) else 10
        try:
            size = int(raw)
        except (TypeError, ValueError):
            size = 10
        return max(1, min(20, size))

    def _save_working_state(
        self,
        working_state: dict[str, Any],
        chapter_script: str,
        chapter_lines: list[dict[str, Any]],
    ):
        self.project_manager.update_pipeline_settings(
            agent_runtime_state={
                "working_state": working_state,
                "chapter_script": chapter_script,
                "chapter_script_lines": chapter_lines,
                "updated_at": _utc_now(),
            }
        )

    def _update_working_state(
        self,
        current_state: dict[str, Any],
        *,
        row_index: int,
        frame_facts: dict[str, Any],
        frame_output: dict[str, Any],
        character_aliases: dict[str, str],
    ) -> dict[str, Any]:
        next_state = dict(self._default_working_state())
        next_state.update(current_state or {})
        update = (
            frame_output.get("working_state_update")
            if isinstance(frame_output.get("working_state_update"), dict)
            else {}
        )

        next_state["current_plot"] = _safe_text(
            update.get("current_plot")
            or frame_output.get("episodic_fact")
            or next_state.get("current_plot")
        )
        next_state["current_scene"] = _safe_text(
            update.get("current_scene")
            or frame_facts.get("scene")
            or next_state.get("current_scene")
        )
        next_state["emotional_tone"] = _safe_text(
            update.get("emotional_tone")
            or frame_facts.get("emotion")
            or next_state.get("emotional_tone")
        )
        next_state["current_conflict"] = _safe_text(
            update.get("current_conflict") or next_state.get("current_conflict")
        )
        active_characters: list[str] = []
        for item in update.get("active_characters") or frame_facts.get("characters") or []:
            clean_item = _safe_text(item)
            if not clean_item:
                continue
            alias = _safe_text(character_aliases.get(_canonical_character_key(clean_item)))
            active_characters.append(alias or clean_item)
        next_state["active_characters"] = active_characters[:6]
        next_state["character_aliases"] = dict(character_aliases)

        # Use _sync_referent_memory for prioritized label management (T10)
        writer_packet = (
            frame_output.get("writer_packet")
            if isinstance(frame_output.get("writer_packet"), dict)
            else {}
        )
        context_packet = (
            frame_output.get("context_packet")
            if isinstance(frame_output.get("context_packet"), dict)
            else {}
        )
        summary_payload = (
            frame_output.get("summary_payload")
            if isinstance(frame_output.get("summary_payload"), dict)
            else {}
        )
        used_refs = (
            writer_packet.get("used_character_refs")
            or frame_output.get("used_character_refs")
            or {}
        )
        used_character_refs: dict[str, str] = {}
        if isinstance(used_refs, dict):
            used_character_refs.update(used_refs)
        elif isinstance(used_refs, list):
            for item in used_refs:
                if not isinstance(item, dict):
                    continue
                char_id = _safe_text(
                    item.get("character_id") or item.get("char_id") or item.get("id")
                )
                label = _safe_text(
                    item.get("narrator_ref")
                    or item.get("label")
                    or item.get("display_name")
                    or item.get("canonical_name")
                    or item.get("name")
                )
                if char_id and label:
                    used_character_refs[char_id] = label
        summary_refs = summary_payload.get("character_refs") or []
        if isinstance(summary_refs, list):
            for item in summary_refs:
                if not isinstance(item, dict):
                    continue
                char_id = _safe_text(
                    item.get("character_id") or item.get("char_id") or item.get("id")
                )
                label = _safe_text(
                    item.get("narrator_ref")
                    or item.get("label")
                    or item.get("display_name")
                    or item.get("canonical_name")
                    or item.get("name")
                )
                if char_id and label and char_id not in used_character_refs:
                    used_character_refs[char_id] = label
        resolved_characters = (
            context_packet.get("resolved_characters")
            if isinstance(context_packet.get("resolved_characters"), list)
            else (
                frame_output.get("resolved_characters")
                if isinstance(frame_output.get("resolved_characters"), list)
                else frame_facts.get("resolved_characters", [])
            )
        )
        synced_memory = self._sync_referent_memory(
            working_state=next_state,
            used_character_refs=used_character_refs,
            resolved_characters=resolved_characters,
        )
        next_state["character_reference_memory"] = synced_memory
        next_state["open_loops"] = [
            _safe_text(item)
            for item in (update.get("open_loops") or next_state.get("open_loops") or [])
            if _safe_text(item)
        ][:6]
        recent_events = [
            _safe_text(item) for item in next_state.get("recent_events", []) if _safe_text(item)
        ]
        latest_event = _safe_text(update.get("latest_event") or frame_output.get("episodic_fact"))
        if latest_event:
            recent_events.append(latest_event)
        next_state["recent_events"] = recent_events[-8:]
        next_state["last_frame_index"] = row_index + 1

        # --- T7: Update open_threads từ context_packet ---
        if context_packet.get("open_threads"):
            next_state["open_threads"] = [
                _safe_text(t) for t in context_packet["open_threads"] if _safe_text(t)
            ][:6]

        # --- T7: Update tension_curve và consecutive_emphasis_count ---
        continuity_update = context_packet.get("continuity_state_update", {})
        if isinstance(continuity_update, dict):
            new_tension = continuity_update.get("tension_level")
            if new_tension is not None:
                try:
                    new_tension = max(1, min(10, int(new_tension)))
                except (TypeError, ValueError):
                    new_tension = next_state.get("tension_level", 4)
                next_state["tension_level"] = new_tension
                # Append vào tension_curve, giữ tối đa 10 entries
                curve = list(next_state.get("tension_curve") or [])
                curve.append(new_tension)
                next_state["tension_curve"] = curve[-10:]

        # Update consecutive_emphasis_count dựa trên tempo hiện tại
        current_tempo = _safe_text(context_packet.get("tempo", ""))
        if current_tempo == "emphasis":
            next_state["consecutive_emphasis_count"] = (
                int(next_state.get("consecutive_emphasis_count", 0)) + 1
            )
        else:
            next_state["consecutive_emphasis_count"] = 0

        # --- T7: Update last_key_event ---
        main_event = _safe_text(
            context_packet.get("main_event") or frame_output.get("episodic_fact") or ""
        )
        if main_event:
            next_state["last_key_event"] = main_event[:120]

        return next_state

    def _build_session_window(
        self, rows: list[tuple[Any, ...]], idx: int, window_size: int = 5
    ) -> list[str]:
        session_window: list[str] = []
        start = max(0, idx - max(1, window_size * 3))
        for row_index in range(start, idx):
            frame_state = self.project_manager.get_frame_pipeline_state_by_row(row_index)
            state_caption = ""
            if (
                isinstance(frame_state, dict)
                and _safe_text(frame_state.get("status")) == "completed"
            ):
                state_caption = _safe_text(
                    frame_state.get("narration_text") or frame_state.get("caption")
                )
            if state_caption:
                session_window.append(state_caption)
                continue
            if isinstance(frame_state, dict) and _safe_text(frame_state.get("status")):
                continue
            row = rows[row_index]
            value = _safe_text(row[2] if len(row) > 2 else "")
            if value:
                session_window.append(value)
        return session_window[-max(1, window_size) :]

    def _build_recent_narrations(
        self, rows: list[tuple[Any, ...]], idx: int, window_size: int = 8
    ) -> list[str]:
        recent: list[str] = []
        start = max(0, idx - max(2, window_size * 2))
        for row_index in range(start, idx):
            frame_state = self.project_manager.get_frame_pipeline_state_by_row(row_index)
            state_narration = ""
            if (
                isinstance(frame_state, dict)
                and _safe_text(frame_state.get("status")) == "completed"
            ):
                state_narration = _safe_text(
                    frame_state.get("narration_text") or frame_state.get("caption")
                )
            if state_narration:
                recent.append(state_narration)
                continue
            if isinstance(frame_state, dict) and _safe_text(frame_state.get("status")):
                continue
            row = rows[row_index]
            value = _safe_text(row[2] if len(row) > 2 else "")
            if value:
                recent.append(value)
        return recent[-max(1, window_size) :]

    @staticmethod
    def _build_recent_openers(recent_narrations: list[str], limit: int = 6) -> list[str]:
        seen: list[str] = []
        for item in recent_narrations:
            opener = " ".join(_safe_text(item).split()[:4]).strip()
            if opener and opener not in seen:
                seen.append(opener)
        return seen[-max(1, limit) :]

    def _ensure_story_binding(self) -> dict[str, Any]:
        story = dict(self.project_manager.get_story_context() or {})
        story_id = str(story.get("story_id") or "").strip()
        story_name = str(story.get("story_name") or "").strip()
        if not story_id:
            record = self.story_context.create_story(
                story_name=story_name or self.project_manager.project_name or "Untitled Story"
            )
            story_id = record.story_id
            story_name = record.story_name
            self.project_manager.set_story_context(
                {
                    "story_id": story_id,
                    "story_name": story_name,
                    "locked": True,
                    "migration_version": 2,
                }
            )

        project_uid = self.project_manager.get_project_uid()
        if self.story_context.get_project_story_binding(project_uid) is None:
            self.story_context.bind_project_to_story(
                project_uid=project_uid,
                project_name=self.project_manager.project_name or story_name or project_uid,
                story_id=story_id,
                project_path=self.project_manager.file_path,
            )

        chapter_id = self.story_context.ensure_chapter(
            project_uid=project_uid,
            story_id=story_id,
            chapter_index=1,
        )
        return {
            "story_id": story_id,
            "story_name": story_name or self.project_manager.project_name or "Untitled Story",
            "project_uid": project_uid,
            "chapter_id": chapter_id,
            "story_context": dict(self.project_manager.get_story_context() or {}),
        }

    def _load_chapter_lines(self) -> list[dict[str, Any]]:
        runtime_payload = (
            self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        )
        chapter_lines = (
            list(runtime_payload.get("chapter_script_lines") or [])
            if isinstance(runtime_payload, dict)
            else []
        )
        return [
            item
            for item in chapter_lines
            if isinstance(item, dict) and _safe_text(item.get("text"))
        ]

    def _store_chapter_line(
        self, row_index: int, line_text: str, working_state: dict[str, Any], *, finalize: bool
    ) -> tuple[str, list[dict[str, Any]]]:
        chapter_lines = [
            item
            for item in self._load_chapter_lines()
            if int(item.get("row_index", -1)) != row_index
        ]
        chapter_lines.append({"row_index": row_index, "text": line_text})
        chapter_lines.sort(key=lambda item: int(item.get("row_index", 0)))
        if finalize:
            chapter_script, chapter_lines = self._build_chapter_script(chapter_lines=chapter_lines)
        else:
            chapter_script = "\n".join(
                _safe_text(item.get("text"))
                for item in chapter_lines
                if _safe_text(item.get("text"))
            )
        self._save_working_state(working_state, chapter_script, chapter_lines)
        return chapter_script, chapter_lines

    def _finalize_chapter_script(
        self, working_state: dict[str, Any]
    ) -> tuple[str, list[dict[str, Any]]]:
        chapter_lines = self._load_chapter_lines()
        chapter_script, chapter_lines = self._build_chapter_script(chapter_lines=chapter_lines)
        self._save_working_state(working_state, chapter_script, chapter_lines)
        return chapter_script, chapter_lines

    def _build_chapter_script(
        self,
        *,
        chapter_lines: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]]]:
        clean_lines = [item for item in chapter_lines if _safe_text(item.get("text"))]
        if not clean_lines:
            return "", []
        joined_source = "\n".join(item["text"] for item in clean_lines)
        if self._is_fast_preset():
            return joined_source, clean_lines
        try:
            data = self._chat_json(
                tool_name="chapter_writer",
                system=(
                    "Bạn là công cụ nối các dòng review truyện thành chapter script "
                    "tiếng Việt mượt mà. "
                    "Không bịa thêm dữ kiện. Chỉ làm mượt nhịp kể, giữ ngắn gọn. "
                    "Trả JSON với key chapter_script."
                ),
                user_payload={
                    "lines": clean_lines,
                    "requirements": [
                        "chapter_script chỉ dùng tiếng Việt.",
                        "Không lặp mở đầu máy móc.",
                        "Không thêm dữ kiện ngoài các dòng được cung cấp.",
                    ],
                },
                temperature=0.25,
                max_tokens=1200,
            )
            chapter_script = _cleanup_final_vietnamese(data.get("chapter_script") or "")
            if chapter_script:
                return chapter_script, clean_lines
        except Exception as exc:
            self.logger.warning("chapter_writer_failed error=%s", exc)
        return joined_source, clean_lines

    def _sync_referent_memory(
        self,
        working_state: dict[str, Any],
        used_character_refs: dict[str, str],
        resolved_characters: list[dict[str, Any]],
    ) -> dict[str, str]:
        """Đồng bộ character_reference_memory với used_character_refs từ WriterPacket.

        - Nếu char_id đã có trong memory, ưu tiên stored label (không ghi đè).
        - Nếu char_id chưa có nhưng usage_rule đã lên can_name, lưu narrator_ref.
        - Nếu usage_rule thay đổi từ describe_only → can_name, update memory.
        - Xóa refs cho char_id không còn active.

        Args:
            working_state: Working state hiện tại
            used_character_refs: Dict char_id -> label từ WriterPacket
            resolved_characters: Danh sách resolved character dicts từ ContextPacket

        Returns:
            Updated character_reference_memory dict
        """
        current_memory = dict(
            working_state.get("character_reference_memory")
            if isinstance(working_state.get("character_reference_memory"), dict)
            else {}
        )

        # Build lookup: char_id -> resolved character info
        resolved_map: dict[str, dict[str, Any]] = {}
        for rc in resolved_characters:
            if not isinstance(rc, dict):
                continue
            cid = rc.get("character_id") or rc.get("char_id", "")
            if cid:
                resolved_map[cid] = rc

        # 1. Update từ used_character_refs (WriterPacket)
        for char_id, label in used_character_refs.items():
            clean_id = str(char_id).strip()
            clean_label = str(label).strip()
            if not clean_id or not clean_label:
                continue

            # Nếu đã có trong memory, giữ nguyên
            if clean_id in current_memory:
                continue

            # Nếu chưa có, lưu label
            current_memory[clean_id] = clean_label

        # 2. Update từ resolved characters khi usage_rule thay đổi
        for char_id, rc in resolved_map.items():
            if not char_id:
                continue
            usage = str(rc.get("usage_rule", "describe_only"))
            narrator_ref = str(rc.get("narrator_ref", ""))
            display_name = str(rc.get("display_name", ""))

            already_had = char_id in current_memory
            if not already_had and usage == "can_name" and narrator_ref:
                # Chưa có memory, lưu narrator_ref
                current_memory[char_id] = narrator_ref
            elif already_had and usage == "can_name" and display_name:
                # Đã có memory, nhưng nếu memory cũ là describe_only label, upgrade
                old_label = current_memory[char_id]
                if (
                    old_label == rc.get("first_label", old_label)
                    and display_name
                    and usage == "can_name"
                ):
                    current_memory[char_id] = narrator_ref or display_name

        # 3. Giới hạn kích thước
        if len(current_memory) > 20:
            sorted_keys = sorted(current_memory.keys())
            current_memory = {k: current_memory[k] for k in sorted_keys[-20:]}

        return current_memory

    def _build_chapter_reference_lock(
        self,
        vision_results: list[dict],
        registry: dict,
    ) -> dict[str, dict]:
        """
        Build chapter-level character reference lock from vision results.

        Args:
            vision_results: List of vision results with page_visual_reading
            registry: Character registry

        Returns:
            Dict mapping char_id to reference lock:
            {
                "char_1": {
                    "first_reference": "người đàn ông áo đen",
                    "short_reference": "anh ta",
                    "forbidden_refs": ["hắn ta", "lão ta"],
                    "locked_at_frame": 0,
                }
            }
        """
        # Collect all character appearances from vision results
        char_appearances = {}  # char_id -> list of descriptions

        for vision_data in vision_results:
            page_visual = vision_data.get("page_visual_reading", {})
            if not isinstance(page_visual, dict):
                continue

            characters_visible = page_visual.get("characters_visible", [])
            if not isinstance(characters_visible, list):
                continue

            frame_index = vision_data.get("frame_index", 0)

            for char_desc in characters_visible:
                char_desc_clean = _safe_text(char_desc)
                if not char_desc_clean:
                    continue

                # Try to match with registry
                char_id = self._match_character_from_description(char_desc_clean, registry)
                if not char_id:
                    continue

                if char_id not in char_appearances:
                    char_appearances[char_id] = []

                char_appearances[char_id].append(
                    {
                        "frame_index": frame_index,
                        "description": char_desc_clean,
                    }
                )

        # Build reference lock for each character
        reference_lock = {}

        for char_id, appearances in char_appearances.items():
            if not appearances:
                continue

            # Sort by frame_index
            appearances.sort(key=lambda x: x["frame_index"])

            # First appearance description
            first_appearance = appearances[0]
            first_reference = first_appearance["description"]

            # Generate short reference based on character type
            short_reference = self._generate_short_reference(first_reference, char_id, registry)

            # Generate forbidden references
            forbidden_refs = self._generate_forbidden_references(first_reference, char_id, registry)

            reference_lock[char_id] = {
                "first_reference": first_reference,
                "short_reference": short_reference,
                "forbidden_refs": forbidden_refs,
                "locked_at_frame": first_appearance["frame_index"],
            }

        return reference_lock

    def _match_character_from_description(self, description: str, registry: dict) -> str:
        """Match character description to registry char_id."""
        char_map = self._character_registry_map(registry)
        desc_lower = description.lower()

        # Try exact match with canonical name
        for char_id, char_data in char_map.items():
            canonical = _safe_text(char_data.get("canonical_name", "")).lower()
            if canonical and canonical in desc_lower:
                return char_id

        # Try match with visual signature keywords
        for char_id, char_data in char_map.items():
            visual_sig = _safe_text(char_data.get("visual_signature", "")).lower()
            if not visual_sig:
                continue

            # Split visual signature into keywords
            keywords = [kw.strip() for kw in visual_sig.replace(",", " ").split() if kw.strip()]

            # Check if any keyword matches
            for keyword in keywords:
                if len(keyword) >= 3 and keyword in desc_lower:
                    return char_id

        return ""

    def _generate_short_reference(self, first_reference: str, char_id: str, registry: dict) -> str:
        """Generate short reference for character."""
        first_ref_lower = first_reference.lower()

        # Detect gender/type from first reference
        if any(word in first_ref_lower for word in ["cô gái", "cô ấy", "nữ", "gái"]):
            return "cô ấy"
        elif any(word in first_ref_lower for word in ["chàng trai", "anh", "nam", "trai"]):
            return "anh ta"
        elif any(word in first_ref_lower for word in ["người đàn ông", "ông", "đàn ông"]):
            return "anh ta"
        elif any(word in first_ref_lower for word in ["người phụ nữ", "bà", "phụ nữ"]):
            return "cô ấy"
        elif any(word in first_ref_lower for word in ["quỷ", "ma", "yêu", "quái"]):
            return "hắn"
        else:
            return "người đó"

    def _generate_forbidden_references(
        self, first_reference: str, char_id: str, registry: dict
    ) -> list[str]:
        """Generate forbidden references for character."""
        forbidden = []
        first_ref_lower = first_reference.lower()

        # If using polite reference, forbid rude ones
        if any(word in first_ref_lower for word in ["anh ta", "cô ấy", "người đó"]):
            forbidden.extend(["hắn ta", "lão ta", "con này", "thằng này"])

        # If using specific title, forbid generic ones
        if "cô gái" in first_ref_lower:
            forbidden.extend(["người phụ nữ", "bà ấy"])
        elif "chàng trai" in first_ref_lower:
            forbidden.extend(["người đàn ông", "ông ấy"])

        return forbidden[:6]  # Limit to 6 forbidden refs
