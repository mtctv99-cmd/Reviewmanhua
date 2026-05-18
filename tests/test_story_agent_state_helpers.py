from app_backend.services.story_agent._state import WorkingStateMixin


class _FakeProjectManager:
    def __init__(self, pipeline_settings=None, frame_states=None):
        self._pipeline_settings = pipeline_settings or {}
        self._frame_states = frame_states or {}
        self.updated = []

    def get_pipeline_settings(self):
        return self._pipeline_settings

    def get_frame_pipeline_state_by_row(self, row_index):
        return self._frame_states.get(row_index, {})

    def update_pipeline_settings(self, **kwargs):
        self.updated.append(kwargs)


class _Runtime(WorkingStateMixin):
    def __init__(self, pipeline_settings=None, frame_states=None):
        self.project_manager = _FakeProjectManager(pipeline_settings, frame_states)
        self.runtime = {}
        self.logger = None

    def _is_fast_preset(self):
        return False

    def _chat_json(self, **_kwargs):
        return {"chapter_script": " đoạn tổng kết "}


def test_load_working_state_normalizes_fields() -> None:
    runtime = _Runtime(
        {
            "agent_runtime_state": {
                "working_state": {
                    "active_characters": ["  Main  ", ""],
                    "character_aliases": {"Main Nhà Ta": "thanh niên", "": "x"},
                    "open_loops": [" loop 1 ", ""],
                    "recent_events": [" event 1 ", ""],
                    "active_chars": [" hero ", ""],
                    "opener_history": [str(i) for i in range(12)],
                    "rhythm_pattern": [str(i) for i in range(12)],
                    "plot_threads": [{"desc": "A"}, {"desc": ""}],
                    "tension_level": "12",
                }
            }
        }
    )

    state = runtime._load_working_state()

    assert state["active_characters"] == ["Main"]
    assert state["character_aliases"] == {"main nha ta": "thanh niên"}
    assert state["open_loops"] == ["loop 1"]
    assert state["recent_events"] == ["event 1"]
    assert state["active_chars"] == ["hero"]
    assert len(state["opener_history"]) == 10
    assert len(state["rhythm_pattern"]) == 10
    assert state["plot_threads"] == [{"desc": "A"}]
    assert state["tension_level"] == 10


def test_load_context_window_size_clamps_value() -> None:
    runtime = _Runtime({"session_window_size": "50"})

    assert runtime._load_context_window_size() == 20


def test_build_recent_narrations_prefers_completed_frame_state() -> None:
    runtime = _Runtime(
        frame_states={
            0: {"status": "completed", "narration_text": "narration state"},
            1: {},
        }
    )
    rows = [("a.png", "", "row 0"), ("b.png", "", "row 1"), ("c.png", "", "row 2")]

    recent = runtime._build_recent_narrations(rows, 2, window_size=8)

    assert recent == ["narration state", "row 1"]


def test_build_recent_narrations_skips_failed_stale_row_text() -> None:
    runtime = _Runtime(
        frame_states={
            0: {"status": "failed", "narration_text": "bad state"},
            1: {"status": "completed", "narration_text": "good state"},
        }
    )
    rows = [("a.png", "", "stale bad row"), ("b.png", "", "row 1"), ("c.png", "", "row 2")]

    recent = runtime._build_recent_narrations(rows, 2, window_size=8)

    assert recent == ["good state"]


def test_build_session_window_limits_to_requested_size() -> None:
    runtime = _Runtime(frame_states={})
    rows = [(f"{i}.png", "", f"caption {i}") for i in range(6)]

    session_window = runtime._build_session_window(rows, 6, window_size=3)

    assert session_window == ["caption 3", "caption 4", "caption 5"]


def test_build_chapter_script_does_not_require_runtime_cleanup_method() -> None:
    runtime = _Runtime()

    chapter_script, clean_lines = runtime._build_chapter_script(
        chapter_lines=[{"row_index": 0, "text": "line 0"}]
    )

    assert chapter_script == "đoạn tổng kết."
    assert clean_lines == [{"row_index": 0, "text": "line 0"}]


def test_update_working_state_merges_nested_character_refs_without_dropping_existing() -> None:
    runtime = _Runtime()

    next_state = runtime._update_working_state(
        {
            "character_reference_memory": {
                "old_master": "vị trưởng lão áo trắng",
            },
            "current_scene": "đại điện cũ",
        },
        row_index=2,
        frame_facts={
            "scene": "đại điện",
            "characters": ["Dương Trần"],
            "resolved_characters": [],
        },
        frame_output={
            "writer_packet": {
                "used_character_refs": {
                    "duong_tran": "Dương Trần",
                }
            },
            "summary_payload": {
                "character_refs": [
                    {
                        "character_id": "linh_nhi",
                        "narrator_ref": "Linh Nhi",
                    }
                ]
            },
        },
        character_aliases={},
    )

    assert next_state["character_reference_memory"]["old_master"] == "vị trưởng lão áo trắng"
    assert next_state["character_reference_memory"]["duong_tran"] == "Dương Trần"
    assert next_state["character_reference_memory"]["linh_nhi"] == "Linh Nhi"
