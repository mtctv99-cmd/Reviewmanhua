import logging

from app_backend.services.story_agent._state import (
    _build_chapter_script,
    _finalize_chapter_script,
    _load_chapter_lines,
    _store_chapter_line,
)


class _FakeProjectManager:
    def __init__(self, pipeline_settings=None):
        self._pipeline_settings = pipeline_settings or {}
        self.updated = []

    def get_pipeline_settings(self):
        return self._pipeline_settings

    def update_pipeline_settings(self, **kwargs):
        self.updated.append(kwargs)


def test_load_chapter_lines_filters_invalid_rows() -> None:
    project_manager = _FakeProjectManager(
        {
            "agent_runtime_state": {
                "chapter_script_lines": [
                    {"row_index": 0, "text": "line 0"},
                    {"row_index": 1, "text": ""},
                    "bad",
                ]
            }
        }
    )

    assert _load_chapter_lines(project_manager) == [{"row_index": 0, "text": "line 0"}]


def test_store_chapter_line_without_finalize_updates_sorted_lines() -> None:
    project_manager = _FakeProjectManager(
        {"agent_runtime_state": {"chapter_script_lines": [{"row_index": 2, "text": "line 2"}]}}
    )

    chapter_script, chapter_lines = _store_chapter_line(
        project_manager,
        row_index=1,
        line_text="line 1",
        working_state={"ok": True},
        finalize=False,
        load_chapter_lines_fn=lambda: _load_chapter_lines(project_manager),
        build_chapter_script_fn=lambda *, chapter_lines: ("should-not-run", chapter_lines),
        save_working_state_fn=lambda working_state, chapter_script, chapter_lines: project_manager.update_pipeline_settings(
            agent_runtime_state={
                "working_state": working_state,
                "chapter_script": chapter_script,
                "chapter_script_lines": chapter_lines,
            }
        ),
    )

    assert chapter_script == "line 1\nline 2"
    assert chapter_lines == [
        {"row_index": 1, "text": "line 1"},
        {"row_index": 2, "text": "line 2"},
    ]
    assert project_manager.updated[-1]["agent_runtime_state"]["chapter_script"] == "line 1\nline 2"


def test_build_chapter_script_fast_preset_returns_joined_source() -> None:
    chapter_script, clean_lines = _build_chapter_script(
        chapter_lines=[{"row_index": 1, "text": "a"}, {"row_index": 2, "text": "b"}],
        is_fast_preset_fn=lambda: True,
        chat_json_fn=lambda **kwargs: {"chapter_script": "should not use"},
        cleanup_final_vietnamese_fn=lambda text: text,
        logger=logging.getLogger("test.story_agent_state"),
    )

    assert chapter_script == "a\nb"
    assert clean_lines == [{"row_index": 1, "text": "a"}, {"row_index": 2, "text": "b"}]


def test_build_chapter_script_uses_chat_json_when_available() -> None:
    chapter_script, clean_lines = _build_chapter_script(
        chapter_lines=[{"row_index": 1, "text": "a"}],
        is_fast_preset_fn=lambda: False,
        chat_json_fn=lambda **kwargs: {"chapter_script": " đoạn mượt "},
        cleanup_final_vietnamese_fn=lambda text: text.strip() + ".",
        logger=logging.getLogger("test.story_agent_state"),
    )

    assert chapter_script == "đoạn mượt."
    assert clean_lines == [{"row_index": 1, "text": "a"}]


def test_finalize_chapter_script_reuses_build_and_save() -> None:
    saved = []

    chapter_script, chapter_lines = _finalize_chapter_script(
        project_manager=_FakeProjectManager(
            {"agent_runtime_state": {"chapter_script_lines": [{"row_index": 1, "text": "a"}]}}
        ),
        working_state={"state": 1},
        load_chapter_lines_fn=lambda: [{"row_index": 1, "text": "a"}],
        build_chapter_script_fn=lambda *, chapter_lines: ("joined", chapter_lines),
        save_working_state_fn=lambda working_state, chapter_script, chapter_lines: saved.append(
            (working_state, chapter_script, chapter_lines)
        ),
    )

    assert chapter_script == "joined"
    assert chapter_lines == [{"row_index": 1, "text": "a"}]
    assert saved[-1] == ({"state": 1}, "joined", [{"row_index": 1, "text": "a"}])
