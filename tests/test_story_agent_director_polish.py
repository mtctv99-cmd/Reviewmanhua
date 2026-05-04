from __future__ import annotations

from app_backend.services.story_agent._director import DirectorMixin
from app_backend.services.story_agent._narration import NarrationMixin


class _FakeProjectManager:
    def __init__(self, rows, states=None):
        self.rows = rows
        self.states = states or {}

    def get_project_data(self):
        return self.rows

    def get_frame_pipeline_state_by_row(self, frame_index):
        return self.states.get(frame_index, {})


class _Runtime(DirectorMixin, NarrationMixin):
    def __init__(self):
        self.runtime = {"final_polish_chunk_size": 30, "reviewer_max_chars": 40}
        self.chat_payloads = []
        self.marked_states = {}
        self.rows = [
            ["f0.jpg", None, "Trước đó main vừa thức tỉnh.", "", None],
            ["f1.jpg", None, "Hắn chỉ dựa vào Tử Linh Thuật.", "", None],
            ["f2.jpg", None, "Sau đó đội quân xương xuất hiện.", "", None],
            ["f3.jpg", None, "Người đời gọi hắn là Bất Tử Vương.", "", None],
        ]
        self.project_manager = _FakeProjectManager(self.rows, self.marked_states)

    def _is_fast_preset(self):
        return False

    @staticmethod
    def _safe_runtime_int(value, *, default, min_value, max_value):
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = default
        return max(min_value, min(max_value, number))

    def _chat_json(self, **kwargs):
        self.chat_payloads.append(kwargs["user_payload"])
        return {
            "frames": [
                {
                    "frame_index": 1,
                    "final_text": "Ban đầu, hắn chỉ có trong tay Tử Linh Thuật.",
                }
            ]
        }

    def _update_row_text(self, frame_index, text):
        self.rows[frame_index][2] = text

    def _mark_frame_state(self, frame_index, state):
        self.marked_states[frame_index] = state

    def _store_chapter_line(self, *_args, **_kwargs):
        return "", []

    def _load_working_state(self):
        return {}

    def _emit_frame_completed_progress(self, *_args, **_kwargs):
        return None


def _result(frame_index: int, draft_text: str):
    return {
        "row_index": frame_index,
        "status": "completed",
        "text": draft_text,
        "pipeline_state": {
            "status": "completed",
            "draft_narration_text": draft_text,
            "narration_text": draft_text,
            "frame_card": {
                "frame_index": frame_index,
                "image_event": "Main giơ tay, pháp trận xanh hiện ra.",
                "scene": "hành lang tối",
                "mood": "huyền bí",
                "must_use": ["Tử Linh Thuật"],
                "text_blocks": [
                    {
                        "text": "Tử Linh Thuật",
                        "type": "narration",
                        "tts_include": True,
                        "narrative_weight": 4,
                    }
                ],
            },
            "text_story_router_decision": {
                "writing_mode": "narration_led",
                "rewrite_policy": "preserve_verbatim",
                "must_use": ["Tử Linh Thuật"],
            },
            "validation_errors": [],
        },
    }


def test_chapter_polish_editor_payload_contains_chunk_context_and_project_rules():
    runtime = _Runtime()

    output = runtime._run_chapter_polish_editor(
        frame_items=[
            {
                "frame_index": 1,
                "draft_text": "Hắn chỉ dựa vào Tử Linh Thuật.",
                "must_keep": ["Tử Linh Thuật"],
            }
        ],
        chunk_context={"previous_tail": [{"frame_index": 0, "text": "Mở đầu."}]},
        project_context={"story_profile": {"tone": "kịch tính vừa phải"}},
        identity_sheet={
            "safe_main_aliases": ["main", "hắn"],
            "avoid_aliases": ["nhân vật"],
        },
    )

    payload = runtime.chat_payloads[-1]
    assert output[0]["final_text"].startswith("Ban đầu")
    assert payload["chunk_context"]["previous_tail"][0]["text"] == "Mở đầu."
    assert payload["project_context"]["project_rules"][0].startswith("Project context")
    assert any("TTS" in rule for rule in payload["rules"])
    assert any("Tên tiếng Anh" in rule for rule in payload["rules"])
    assert payload["description_budget_chars"] == 40
    assert payload["length_policy"]["budget_applies_to"] == "prompt_guidance_only_no_hard_truncate"
    assert (
        payload["project_context"]["proper_name_policy"]["examples"]["keep_english"][0] == "Griffin"
    )
    assert payload["chunk_context"]["naming_policy"]["proper_name_policy"]["summary"].startswith(
        "Tên tiếng Anh"
    )


def test_character_reference_lock_uses_stable_short_labels():
    runtime = _Runtime()

    identity = runtime._build_identity_sheet(
        {
            "characters": [
                {
                    "char_id": "c_old_red",
                    "canonical_name": "",
                    "alias_safe": "lão gia áo đỏ",
                    "gender": "male",
                    "role": "support",
                    "visual_signature": "người lớn tuổi mặc áo đỏ",
                },
                {
                    "char_id": "c_fat_young",
                    "canonical_name": "",
                    "alias_safe": "thanh niên mập tóc đen",
                    "gender": "male",
                    "role": "support",
                    "visual_signature": "nam trẻ tóc đen thân hình mập",
                },
            ]
        },
        {"characters": []},
    )

    lock = identity["character_reference_lock"]["characters"]
    assert lock["c_old_red"]["first_label"] == "lão gia áo đỏ"
    assert lock["c_old_red"]["short_label"] == "lão ta"
    assert "hắn ta" in lock["c_old_red"]["forbidden_refs"]
    assert lock["c_fat_young"]["short_label"] == "gã mập"


def test_character_reference_lock_naturalizes_middle_aged_alias():
    runtime = _Runtime()

    identity = runtime._build_identity_sheet(
        {
            "characters": [
                {
                    "char_id": "c_gray_man",
                    "canonical_name": "",
                    "alias_safe": "trung niên mặc áo xám",
                    "gender": "male",
                    "role": "support",
                }
            ]
        },
        {"characters": []},
    )

    ref = identity["character_reference_lock"]["characters"]["c_gray_man"]
    assert ref["first_label"] == "người đàn ông mặc áo xám"
    assert ref["short_label"] == "ông ta"


def test_select_frame_focus_reference_uses_short_label_after_first_mention():
    runtime = _Runtime()
    identity = runtime._build_identity_sheet(
        {
            "characters": [
                {
                    "char_id": "c_old_red",
                    "canonical_name": "",
                    "alias_safe": "lão gia áo đỏ",
                    "gender": "male",
                    "role": "support",
                }
            ]
        },
        {"characters": []},
    )

    focus = runtime._select_frame_focus_reference(
        frame_card={"visible_characters": [{"char_id": "c_old_red"}]},
        evidence_packet={"primary_dialogue": {"speaker_char_id": "c_old_red"}},
        working_state={"character_reference_memory": {"c_old_red": "lão gia áo đỏ"}},
        identity_sheet=identity,
    )

    assert focus["required_label"] == "lão ta"


def test_polish_batch_results_updates_final_text_with_neighbor_context():
    runtime = _Runtime()

    results = runtime._polish_batch_results(
        results=[_result(1, "Hắn chỉ dựa vào Tử Linh Thuật.")],
        project_context={"story_profile": {"tone": "kịch tính vừa phải"}},
        identity_sheet={"safe_main_aliases": ["main", "hắn"], "avoid_aliases": ["nhân vật"]},
        total_frames=4,
    )

    payload = runtime.chat_payloads[-1]
    assert payload["frames"][0]["neighbor_context"]["previous"][0]["frame_index"] == 0
    assert payload["chunk_context"]["next_preview"][0]["frame_index"] == 2
    assert runtime.rows[1][2] == "Ban đầu, hắn chỉ có trong tay Tử Linh Thuật."
    assert runtime.marked_states[1]["polish_status"] == "polished"
    assert results[0]["text"] == "Ban đầu, hắn chỉ có trong tay Tử Linh Thuật."


def test_polish_batch_results_keeps_complete_polish_without_hard_truncate():
    runtime = _Runtime()

    def long_chat(**kwargs):
        runtime.chat_payloads.append(kwargs["user_payload"])
        return {
            "frames": [{"frame_index": 1, "final_text": "Ban đầu hắn kích hoạt Tử Linh Thuật."}]
        }

    runtime._chat_json = long_chat

    runtime._polish_batch_results(
        results=[_result(1, "Hắn chỉ dựa vào Tử Linh Thuật.")],
        project_context={"story_profile": {}},
        identity_sheet={"safe_main_aliases": ["main", "hắn"], "avoid_aliases": ["nhân vật"]},
        total_frames=4,
    )

    final_text = runtime.rows[1][2]
    assert final_text == "Ban đầu hắn kích hoạt Tử Linh Thuật."
    assert runtime.marked_states[1]["polish_status"] == "polished"


def test_polish_batch_results_keeps_draft_when_final_uses_forbidden_reference():
    runtime = _Runtime()

    def bad_chat(**kwargs):
        runtime.chat_payloads.append(kwargs["user_payload"])
        return {"frames": [{"frame_index": 1, "final_text": "Nhân vật này dùng Tử Linh Thuật."}]}

    runtime._chat_json = bad_chat

    runtime._polish_batch_results(
        results=[_result(1, "Hắn chỉ dựa vào Tử Linh Thuật.")],
        project_context={"story_profile": {}},
        identity_sheet={"safe_main_aliases": ["main", "hắn"], "avoid_aliases": ["nhân vật"]},
        total_frames=4,
    )

    assert runtime.rows[1][2] == "Hắn chỉ dựa vào Tử Linh Thuật."
    assert runtime.marked_states[1]["polish_status"] == "kept_draft_grounding_failed"


def test_polish_batch_results_keeps_draft_when_polish_expands_too_much():
    runtime = _Runtime()

    def rambling_chat(**kwargs):
        runtime.chat_payloads.append(kwargs["user_payload"])
        return {
            "frames": [
                {
                    "frame_index": 1,
                    "final_text": (
                        "Hắn khựng lại, nhưng điều đó cũng hé lộ "
                        "rằng cả vận mệnh của chiến trường, những mâu thuẫn cũ và toàn bộ "
                        "kế hoạch phía sau đều đang dần bị cuốn vào một vòng xoáy mới."
                    ),
                }
            ]
        }

    runtime._chat_json = rambling_chat

    runtime.rows[1][2] = "Hắn khựng lại."
    result = _result(1, "Hắn khựng lại.")
    result["pipeline_state"]["frame_card"]["must_use"] = []
    result["pipeline_state"]["text_story_router_decision"]["must_use"] = []
    runtime._polish_batch_results(
        results=[result],
        project_context={"story_profile": {}},
        identity_sheet={"safe_main_aliases": ["main", "hắn"], "avoid_aliases": ["nhân vật"]},
        total_frames=4,
    )

    assert runtime.rows[1][2] == "Hắn khựng lại."
    assert runtime.marked_states[1]["polish_status"] == "kept_draft_too_expanded"
