from app_backend.services.story_agent._narration import NarrationMixin


class _DummyNarrationRuntime(NarrationMixin):
    def __init__(self, max_chars: int = 180) -> None:
        self.runtime = {"reviewer_max_chars": max_chars}
        self.payloads = []

    @staticmethod
    def _safe_string_list(value):
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    @staticmethod
    def _contains_cjk_or_hangul(_text: str) -> bool:
        return False

    def _quality_retry_attempts(self) -> int:
        return 1

    def _load_chapter_lines(self):
        return [
            {"row_index": 0, "text": "Main nhà ta vừa phát hiện kẻ thù là Griffin."},
            {"row_index": 1, "text": "Không khí trong trụ sở lập tức căng như dây đàn."},
        ]

    def _chat_json(self, **kwargs):
        self.payloads.append(kwargs["user_payload"])
        return {"narration_text": "Main nhà ta lập tức siết chặt tay."}


def test_normalize_story_narration_packet_does_not_hard_truncate_long_narration():
    runtime = _DummyNarrationRuntime(max_chars=40)

    original = (
        "Thanh niên vừa lao lên tung đòn quyết định rồi còn định truy sát "
        "đối phương thêm một nhịp nữa."
    )
    packet = runtime._normalize_story_narration_packet(
        {
            "narration_text": original,
            "style_notes": "model_output",
        },
        {},
    )

    assert packet["narration_text"] == original
    assert packet["chapter_line"] == packet["narration_text"]
    assert packet["style_notes"] == "model_output"


def test_validate_story_narration_packet_accepts_complete_narration_over_hint():
    runtime = _DummyNarrationRuntime(max_chars=40)

    packet = runtime._normalize_story_narration_packet(
        {
            "narration_text": (
                "Thanh niên vừa lao lên tung đòn quyết định rồi còn định truy sát "
                "đối phương thêm một nhịp nữa."
            ),
        },
        {},
    )

    errors = runtime._validate_story_narration_packet(packet, {"opener_blacklist": []}, [])

    assert "narration_too_long" not in errors
    assert "missing_story_action_beat" not in errors


def test_reviewer_limit_is_prompt_guidance_and_keeps_full_text():
    runtime = _DummyNarrationRuntime(max_chars=28)
    extracted = "Ta sẽ không lùi bước trước ngươi dù phải chết."

    packet = runtime._normalize_story_narration_packet(
        {
            "narration_text": (
                "Thanh niên lập tức khựng lại khi đối phương lạnh lùng nói: "
                f"{extracted} Rồi bầu không khí càng lúc càng nặng nề hơn."
            ),
            "style_notes": "model_output",
        },
        {
            "primary_dialogue": {"translated_text": extracted},
            "text_binding": {"must_use": ["b1"]},
            "classified_text_blocks": [
                {
                    "block_id": "b1",
                    "translated_text": extracted,
                    "tts_include": True,
                }
            ],
        },
    )

    assert extracted in packet["narration_text"]
    assert len(packet["narration_text"]) > 28
    assert "Rồi bầu không khí càng lúc càng nặng nề hơn" in packet["narration_text"]
    assert packet["selected_text_extracts"] == [extracted]
    assert packet["style_notes"] == "model_output"


def test_story_narration_writer_sends_description_budget_separate_from_extracts():
    runtime = _DummyNarrationRuntime(max_chars=55)
    extracted = "Griffin, hôm nay ngươi phải trả giá."

    runtime._run_story_narration_writer(
        enriched_evidence={
            "classified_text_blocks": [
                {
                    "block_id": "b1",
                    "translated_text": extracted,
                    "tts_include": True,
                    "narrative_weight": 5,
                }
            ],
            "text_binding": {"must_use": ["b1"]},
            "primary_dialogue": {"translated_text": extracted},
            "visual_only_action": "main nhà ta chĩa kiếm về phía Griffin",
        },
        story_name="Test",
        frame_index=1,
        total_frames=5,
        story_context={},
        working_state={},
        recent_narrations=[],
        retrieved_docs=[],
        text_route={"must_use": [extracted], "rewrite_policy": "quote_with_action"},
    )

    payload = runtime.payloads[-1]
    assert payload["description_budget_chars"] == 55
    assert payload["required_text_extracts"] == [extracted]
    assert payload["length_policy"]["budget_applies_to"] == "prompt_guidance_only_no_hard_truncate"


def test_story_narration_writer_sends_continuity_payload():
    runtime = _DummyNarrationRuntime()

    result = runtime._run_story_narration_writer(
        enriched_evidence={
            "classified_text_blocks": [],
            "visual_only_action": "main nhà ta bước sâu vào trụ sở",
            "mood": "căng thẳng",
            "raw_observer_data": {"visual_reading": "Một thanh niên đứng trước đám đông."},
        },
        story_name="Test",
        frame_index=2,
        total_frames=5,
        story_context={},
        working_state={
            "current_arc": "đột nhập trụ sở Griffin",
            "current_plot": "main nhà ta đối mặt Griffin",
            "active_characters": ["main nhà ta"],
            "recent_events": ["Griffin lộ mặt."],
        },
        recent_narrations=["Bởi kẻ thù trước mặt anh chính là Griffin."],
        retrieved_docs=[],
    )

    payload = runtime.payloads[-1]
    assert result["narration_text"] == "Main nhà ta lập tức siết chặt tay."
    assert payload["story_state"]["current_arc"] == "đột nhập trụ sở Griffin"
    assert payload["chapter_lines"][-1]["text"] == (
        "Không khí trong trụ sở lập tức căng như dây đàn."
    )
    assert "character_reference_lock" in payload["continuity_instruction"]
    assert payload["proper_name_policy"]["rules"][0].startswith("Tên tiếng Anh")
    assert "Griffin" in payload["proper_name_policy"]["examples"]["keep_english"]


def test_story_narration_writer_sends_character_reference_lock_and_focus():
    runtime = _DummyNarrationRuntime()

    runtime._run_story_narration_writer(
        enriched_evidence={"classified_text_blocks": [], "visual_only_action": "lão gia phân bua"},
        story_name="Test",
        frame_index=3,
        total_frames=5,
        story_context={},
        working_state={},
        recent_narrations=["Thanh niên mập vừa chất vấn."],
        retrieved_docs=[],
        frame_card={
            "focus_reference": {
                "char_id": "c_old_red",
                "required_label": "lão ta",
                "forbidden_refs": ["ông ta", "hắn ta"],
            },
            "character_reference_lock": {
                "characters": {
                    "c_old_red": {
                        "first_label": "lão gia áo đỏ",
                        "short_label": "lão ta",
                    }
                }
            },
        },
    )

    call = runtime.payloads[-1]
    assert call["focus_reference"]["required_label"] == "lão ta"
    assert "character_reference_lock" in call
    assert "focus_reference.required_label" in call["continuity_instruction"]
    assert any("forbidden_refs" in rule for rule in call["reference_rules"])
