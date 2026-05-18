from app_backend.services.story_agent._narration import NarrationMixin


class _DummyNarrationRuntime(NarrationMixin):
    def __init__(self, max_chars: int = 180) -> None:
        self.runtime = {"reviewer_max_chars": max_chars}
        self.payloads = []
        self.systems = []

    @staticmethod
    def _safe_string_list(value):
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    @staticmethod
    def _contains_cjk_or_hangul(_text: str) -> bool:
        return False

    def _quality_retry_attempts(self) -> int:
        return int(self.runtime.get("quality_retry_attempts", 1))

    def _load_chapter_lines(self):
        return [
            {"row_index": 0, "text": "Main nhà ta vừa phát hiện kẻ thù là Griffin."},
            {"row_index": 1, "text": "Không khí trong trụ sở lập tức căng như dây đàn."},
        ]

    def _chat_json(self, **kwargs):
        self.payloads.append(kwargs["user_payload"])
        self.systems.append(kwargs["system"])
        return {"narration_text": "Main nhà ta lập tức siết chặt tay."}

    def _run_final_check(self, **kwargs):
        text = kwargs.get("text_tts") or ""
        if "bad" in text:
            return {"valid": False, "errors": ["bad_writer_output"]}
        return {"valid": True, "errors": []}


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


def test_story_narration_writer_retries_missing_required_text_for_quote_with_action():
    runtime = _DummyNarrationRuntime()
    runtime.runtime["quality_retry_attempts"] = 2
    extracted = "Griffin, hôm nay ngươi phải trả giá."
    calls = []

    def fake_chat_json(**kwargs):
        calls.append(kwargs["user_payload"])
        if len(calls) == 1:
            return {"narration_text": "Main nhà ta lập tức chĩa kiếm về phía Griffin."}
        return {"narration_text": f"Main nhà ta chĩa kiếm và gằn giọng: {extracted}"}

    runtime._chat_json = fake_chat_json

    result = runtime._run_story_narration_writer(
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

    assert extracted in result["narration_text"]
    assert len(calls) == 2
    assert calls[1]["repair_errors"] == ["missing_required_text"]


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
    # length_policy removed per user request


def test_story_narration_writer_retries_wrong_focus_reference():
    runtime = _DummyNarrationRuntime()
    runtime.runtime["quality_retry_attempts"] = 2
    calls = []

    def fake_chat_json(**kwargs):
        calls.append(kwargs["user_payload"])
        if len(calls) == 1:
            return {"narration_text": "Ông ta lập tức chặn đường vị đệ tử."}
        return {"narration_text": "Lão ta lập tức chặn đường vị đệ tử."}

    runtime._chat_json = fake_chat_json

    result = runtime._run_story_narration_writer(
        enriched_evidence={
            "classified_text_blocks": [],
            "visual_only_action": "lão áo đỏ chặn đường",
        },
        story_name="Test",
        frame_index=1,
        total_frames=5,
        story_context={},
        working_state={},
        recent_narrations=[],
        retrieved_docs=[],
        frame_card={
            "focus_reference": {
                "required_label": "lão ta",
                "forbidden_refs": ["ông ta"],
            }
        },
    )

    assert result["narration_text"] == "Lão ta lập tức chặn đường vị đệ tử."
    assert len(calls) == 2
    assert "missing_required_focus_reference" in calls[1]["repair_errors"]
    assert "forbidden_focus_reference" in calls[1]["repair_errors"]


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


def test_run_writer_with_context_sends_summary_payload_and_writer_rules():
    runtime = _DummyNarrationRuntime()

    runtime._run_writer_with_context(
        frame_index=0,
        total_frames=3,
        evidence_packet={
            "visual_event": "đệ tử hoang mang nhìn về phía trưởng bối",
            "ocr_blocks": [
                {
                    "translated_text": "Sư thúc tổ, bây giờ ta nên làm gì?",
                    "type": "dialogue",
                    "speaker_hint": "đệ tử",
                    "importance": "high",
                    "confidence": 0.9,
                }
            ],
        },
        context_packet={"frame_role": "dialogue", "tempo": "fast"},
        retrieved_docs=[],
        recent_narrations=["Vị đệ tử lập tức sững lại."],
        opener_history=["Vị đệ tử lập"],
        character_registry={},
        summary_payload={
            "speech_type": "quote",
            "core_message_vi": "Sư thúc tổ, bây giờ ta nên làm gì?",
        },
    )

    payload = runtime.payloads[-1]
    assert payload["summary_payload"]["speech_type"] == "quote"
    assert payload["summary_payload"]["core_message_vi"] == "Sư thúc tổ, bây giờ ta nên làm gì?"
    assert "writer_rules" in payload
    assert any("70-115 ký tự" in rule for rule in payload["writer_rules"])
    assert any("YouTube drama nhẹ" in rule for rule in payload["writer_rules"])
    assert any("Gen Z nhẹ" in rule for rule in payload["writer_rules"])
    assert any("mạch lạc" in rule for rule in payload["writer_rules"])
    assert any("text trích xuất" in rule for rule in payload["writer_rules"])
    assert any("text_role/rewrite_policy" in rule for rule in payload["writer_rules"])
    assert payload["style_policy"]["voice"].startswith("Manhua/tiên hiệp hiện đại")
    assert "recent_narrations" in payload["style_policy"]["flow_rule"]
    assert "chất truyện manhua" in payload["style_policy"]["manhua_texture_rule"]
    assert "không cứng như bản tóm tắt" in payload["style_policy"]["prose_rule"]
    assert "tối đa 1 cụm Gen Z nhẹ" in payload["style_policy"]["gen_z_slang_rule"]
    assert "toang" in payload["style_policy"]["gen_z_slang_rule"]
    assert payload["max_chars"] <= 135
    assert "manhua/tiên hiệp" in runtime.systems[-1]
    assert "Gen Z nhẹ" in runtime.systems[-1]


def test_run_writer_with_context_prefers_enriched_context_text_blocks():
    runtime = _DummyNarrationRuntime()

    runtime._run_writer_with_context(
        frame_index=0,
        total_frames=1,
        evidence_packet={
            "visual_event": "dòng dẫn truyện hiện lên",
            "ocr_blocks": [
                {
                    "type": "other",
                    "translated_text": "Ba năm sau, tại Vân Lam Tông.",
                }
            ],
        },
        context_packet={
            "frame_role": "transition",
            "tempo": "medium",
            "ocr_blocks": [
                {
                    "type": "narration_box",
                    "text_role": "narration",
                    "rewrite_policy": "rewrite_or_lightly_extend",
                    "writer_hint": "Có thể viết lại như lời dẫn truyện hoặc chèn mô tả nhẹ để mượt hơn.",
                    "translated_text": "Ba năm sau, tại Vân Lam Tông.",
                }
            ],
        },
        retrieved_docs=[],
        recent_narrations=[],
        opener_history=[],
        character_registry={},
        summary_payload={"speech_type": "narration"},
    )

    block = runtime.payloads[-1]["ocr_blocks"][0]
    assert block["text_role"] == "narration"
    assert block["rewrite_policy"] == "rewrite_or_lightly_extend"
    assert "lời dẫn truyện" in block["writer_hint"]


def test_run_writer_with_context_sends_identity_policy_and_repair_rules():
    runtime = _DummyNarrationRuntime()

    runtime._run_writer_with_context(
        frame_index=0,
        total_frames=2,
        evidence_packet={"visual_event": "lão áo đỏ chặn đường đệ tử", "ocr_blocks": []},
        context_packet={
            "frame_role": "action",
            "tempo": "medium",
            "focus_subject": "lão ta",
            "must_avoid": ["ông ta"],
            "character_reference_lock": {
                "c_old_red": {
                    "display_name": "Trần Bá",
                    "narrator_ref": "lão gia áo đỏ",
                    "usage_rule": "describe_only",
                    "short_label": "lão ta",
                    "forbidden_refs": ["ông ta"],
                }
            },
            "resolved_characters": [
                {
                    "character_id": "c_old_red",
                    "narrator_ref": "lão gia áo đỏ",
                    "usage_rule": "describe_only",
                    "short_label": "lão ta",
                    "confidence": 0.88,
                }
            ],
        },
        retrieved_docs=[],
        recent_narrations=["Vị đệ tử lập tức lùi lại."],
        opener_history=[],
        character_registry={},
        summary_payload={"speech_type": "action"},
        tool_name="repair",
    )

    payload = runtime.payloads[-1]
    assert payload["identity_policy"]["use_locked_reference_first"] is True
    assert "describe_only" in payload["identity_policy"]["describe_only_rule"]
    assert "ông ta" in payload["must_avoid"]
    assert payload["character_reference_lock"]["c_old_red"]["forbidden_refs"] == ["ông ta"]
    assert payload["character_memory"]["active_characters"][0]["allowed_refs"] == [
        "lão gia áo đỏ",
        "lão ta",
    ]
    assert payload["character_memory"]["active_characters"][0]["confidence"] == 0.88
    assert "người đàn ông" in payload["character_memory"]["generic_refs_to_avoid"]
    assert "lượt sửa lỗi" in runtime.systems[-1]
    assert any("identity_policy" in rule for rule in payload["writer_rules"])


def test_run_writer_with_context_retries_failed_quality_check():
    runtime = _DummyNarrationRuntime()
    runtime.runtime["quality_retry_attempts"] = 2
    calls = []

    def fake_chat_json(**kwargs):
        calls.append(kwargs["user_payload"])
        if len(calls) == 1:
            return {"text_tts": "bad writer output"}
        return {"text_tts": "Dương Trần siết chặt tay trước luồng sát khí."}

    runtime._chat_json = fake_chat_json

    packet = runtime._run_writer_with_context(
        frame_index=0,
        total_frames=1,
        evidence_packet={"visual_event": "Dương Trần đối mặt kẻ thù", "ocr_blocks": []},
        context_packet={"frame_role": "action", "tempo": "medium"},
        retrieved_docs=[],
        recent_narrations=[],
        opener_history=[],
        character_registry={},
        summary_payload={"speech_type": "action"},
    )

    assert packet["text_tts"] == "Dương Trần siết chặt tay trước luồng sát khí."
    assert packet["writer_attempt"] == 2
    assert calls[1]["previous_validation_errors"] == ["bad_writer_output"]
