from app_backend.services.story_agent._batch_context import (
    DEFAULT_WINDOW_SIZE,
    build_window_story_context,
    update_global_story_context,
)


def test_build_window_story_context_extracts_reveals_characters_and_beats():
    evidence_by_frame = {
        4: {
            "key_event": "Danh xưng Bất Tử Vương được nêu ra.",
            "visual_event": "Màn đêm khép lại quanh danh xưng.",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "type": "narration_box",
                    "translated_text": "đó là lý do người đời gọi hắn là Bất Tử Vương",
                    "importance": "high",
                    "confidence": 0.96,
                }
            ],
        },
        6: {
            "key_event": "Tên Khương Thái Hằng xuất hiện.",
            "visual_event": "Năng lượng xanh tụ nơi tay.",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "type": "narration_box",
                    "translated_text": "Khương Thái Hằng",
                    "importance": "high",
                    "confidence": 0.98,
                }
            ],
        },
        13: {
            "key_event": "Phe truy sát lao lên vì tiền thưởng.",
            "visual_event": "Đám người cầm kiếm đồng loạt xông tới.",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "type": "dialogue",
                    "translated_text": "Bắt được hắn sẽ nhận 5 tỷ tiền vàng!!",
                    "importance": "high",
                    "confidence": 0.94,
                }
            ],
        },
    }

    context = build_window_story_context(
        window_id="0-14",
        frame_indices=list(range(15)),
        evidence_by_frame=evidence_by_frame,
        previous_global_context={},
    )

    assert context["window_id"] == "0-14"
    assert context["frame_range"] == [0, 14]
    assert "Khương Thái Hằng" in context["arc_summary"]
    assert "Bất Tử Vương" in context["arc_summary"]
    assert context["main_characters"][0]["name"] == "Khương Thái Hằng"
    assert "Bất Tử Vương" in context["main_characters"][0]["aliases"]
    assert any(item["frame"] == 13 for item in context["beat_map"])
    assert "lạnh" in context["style_contract"]["avoid_words_if_overused"]


def test_update_global_story_context_carries_window_memory_forward():
    window_context = {
        "arc_summary": "Khương Thái Hằng bị truy sát tại Griffin.",
        "main_characters": [
            {
                "char_id": "main_1",
                "name": "Khương Thái Hằng",
                "aliases": ["Bất Tử Vương"],
                "allowed_refs": ["Khương Thái Hằng", "hắn"],
            }
        ],
        "open_threads": ["Khương Thái Hằng chuẩn bị phản công"],
        "style_contract": {"recent_openers": ["Ngay sau đó"]},
    }

    updated = update_global_story_context({}, window_context, last_completed_window="0-14")

    assert updated["last_completed_window"] == "0-14"
    assert "Khương Thái Hằng bị truy sát" in updated["chapter_summary_so_far"]
    assert updated["locked_characters"]["main_1"]["name"] == "Khương Thái Hằng"
    assert updated["open_threads"] == ["Khương Thái Hằng chuẩn bị phản công"]
    assert updated["style_memory"]["recent_openers"] == ["Ngay sau đó"]


def test_default_window_size_is_fifteen():
    assert DEFAULT_WINDOW_SIZE == 15


from app_backend.services.story_agent._frame import FrameProcessor
from app_backend.services.story_agent._vision import VisionMixin


class _VisionNormalizer(VisionMixin):
    def _character_registry_map(self, registry):
        return {}

    def _contains_cjk_or_hangul(self, text):
        return False

    @staticmethod
    def _normalize_block_type(value):
        raw = str(value or "").strip().lower()
        return (
            raw
            if raw in {"speech_bubble", "thought_bubble", "narration_box", "system_ui"}
            else "unknown"
        )

    @staticmethod
    def _normalize_story_role(value):
        raw = str(value or "").strip().lower()
        return (
            raw if raw in {"dialogue", "thought", "narration", "system", "unknown"} else "unknown"
        )


def test_vision_unknown_and_system_text_do_not_default_to_tts():
    normalizer = _VisionNormalizer()

    unknown = normalizer._normalize_classified_text_block(
        {"story_role": "weird", "translated_text": "???"}, 0, {}
    )
    system = normalizer._normalize_classified_text_block(
        {"story_role": "system", "block_type": "system_ui", "translated_text": "Cấp độ tăng"}, 1, {}
    )
    missing_type_dialogue = normalizer._normalize_classified_text_block(
        {"story_role": "dialogue", "translated_text": "Đừng đọc bừa"}, 2, {}
    )

    assert unknown["story_role"] == "unknown"
    assert unknown["tts_include"] is False
    assert system["story_role"] == "system"
    assert system["tts_include"] is False
    assert missing_type_dialogue["story_role"] == "unknown"
    assert missing_type_dialogue["tts_include"] is False


def test_frame_evidence_builder_keeps_invalid_ocr_type_unknown():
    processor = FrameProcessor(object())

    evidence = processor._build_evidence_from_vision(
        {
            "visual_summary": "Cảnh mờ.",
            "ocr_blocks": [{"translated_text": "???", "type": "strange_type"}],
            "flags": [],
        },
        0,
        "sig",
    )

    assert evidence["ocr_blocks"][0]["type"] == "unknown"


class _VisionOnlyRuntime:
    PIPELINE_VERSION = "test"

    def __init__(self):
        self.marked = []
        self.writer_called = False
        self.project_manager = self
        self.logger = self

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def exception(self, *args, **kwargs):
        pass

    def _mark_frame_state(self, row_index, state):
        self.marked.append((row_index, state))

    def _progress_stage(self, *args, **kwargs):
        pass

    def _image_signature(self, image_path):
        return "sig"

    def _get_vision_cache(self, signature):
        return None

    def _set_vision_cache(self, signature, evidence):
        self.cached = evidence

    def _run_comic_ocr_vision(self, **kwargs):
        return {
            "visual_summary": "Khương Thái Hằng giơ tay gọi ma pháp.",
            "setting": "Tổng bộ Griffin",
            "mood": "căng thẳng",
            "focus_point": "bàn tay phát sáng",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "raw_text": "姜太恒",
                    "translated_text": "Khương Thái Hằng",
                    "type": "narration_box",
                    "importance": "high",
                    "confidence": 0.98,
                }
            ],
            "flags": ["OCR_OK"],
        }

    def _run_writer_with_context(self, **kwargs):
        self.writer_called = True
        return {"text_tts": "should not happen"}


def test_run_vision_only_persists_evidence_without_writer(tmp_path):
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"fake")
    runtime = _VisionOnlyRuntime()
    processor = FrameProcessor(runtime)

    result = processor.run_vision_only(
        row_index=0,
        rows=[(str(image), None, "", "", None)],
        story_runtime={},
        force=True,
        rolling_context={"known_characters": []},
        progress_callback=None,
        cancel_check=None,
    )

    assert result["status"] == "vision_completed"
    assert result["pipeline_state"]["stage"] == "vision_completed"
    assert (
        result["pipeline_state"]["evidence_packet"]["ocr_blocks"][0]["translated_text"]
        == "Khương Thái Hằng"
    )
    assert runtime.writer_called is False


class _WriterEmptyRuntime(_VisionOnlyRuntime):
    def __init__(self):
        super().__init__()
        self.compose_called = False
        self.saved_text = ""

    def _build_context_packet(self, **kwargs):
        return {
            "frame_role": "action",
            "target_text_shape": {"max_chars": 240},
            "continuity_state_update": {"last_event": "ma pháp bùng lên"},
            "ocr_blocks": kwargs["evidence_packet"].get("ocr_blocks") or [],
            "composition_mode": "narration_only",
        }

    def _retrieve_memory(self, **kwargs):
        return []

    def _run_writer_with_context(self, **kwargs):
        return {"text_tts": "", "validation_errors": ["empty_writer_result"]}

    def _compose_text_by_role(self, **kwargs):
        self.compose_called = True
        return "fallback text"

    def _run_final_check(self, **kwargs):
        return {"valid": False, "needs_human_review": True, "errors": ["empty_writer_result"]}

    def _update_row_text(self, row_index, text):
        self.saved_text = text


def test_writer_from_evidence_does_not_fallback_when_writer_returns_empty():
    runtime = _WriterEmptyRuntime()
    processor = FrameProcessor(runtime)
    evidence = {
        "schema_version": "1.0",
        "target_key": "frame-0",
        "frame_index": 0,
        "image_signature": "sig",
        "visual_event": "Khương Thái Hằng giơ tay.",
        "scene": {"setting": "Griffin", "mood": "căng"},
        "characters_visible": [],
        "ocr_blocks": [
            {
                "block_id": "b1",
                "raw_text": "姜太恒",
                "translated_text": "Khương Thái Hằng",
                "type": "narration_box",
                "importance": "high",
                "confidence": 0.98,
                "order": 1,
            }
        ],
        "flags": ["OCR_OK"],
        "key_event": "Khương Thái Hằng giơ tay.",
    }

    result = processor.run_writer_from_evidence(
        row_index=0,
        rows=[("frame.jpg", None, "", "", None)],
        story_runtime={},
        evidence_packet=evidence,
        window_story_context={"arc_summary": "Khương Thái Hằng bị truy sát."},
        global_story_context={},
        recent_narrations=[],
        next_beats=[],
        progress_callback=None,
        cancel_check=None,
        continuity_state={},
    )

    assert result["status"] == "needs_review"
    assert runtime.compose_called is False
    assert result["pipeline_state"]["error"] == "empty_writer_result"


class _WriterSuccessRuntime(_WriterEmptyRuntime):
    def __init__(self):
        super().__init__()
        self.writer_calls = 0
        self.process_single_frame_called = False

    def _run_writer_with_context(self, **kwargs):
        self.writer_calls += 1
        assert kwargs["context_packet"]["window_story_context"]["arc_summary"] == "Batch arc"
        assert (
            kwargs["context_packet"]["global_story_context"]["chapter_summary_so_far"]
            == "Global arc"
        )
        return {"text_tts": "Khương Thái Hằng tung ma pháp, cả đại sảnh rung lên."}

    def _run_final_check(self, **kwargs):
        return {"valid": True, "needs_human_review": False, "errors": []}


class _NoLegacyFrameProcessor(FrameProcessor):
    def process_single_frame(self, **kwargs):
        raise AssertionError("legacy frame pipeline should not run")


def test_writer_from_evidence_success_uses_precomputed_context_without_rerun():
    runtime = _WriterSuccessRuntime()
    processor = _NoLegacyFrameProcessor(runtime)
    evidence = {
        "schema_version": "1.0",
        "target_key": "frame-0",
        "frame_index": 0,
        "image_signature": "sig",
        "visual_event": "Khương Thái Hằng tung ma pháp.",
        "scene": {"setting": "Griffin", "mood": "căng"},
        "characters_visible": [],
        "ocr_blocks": [],
        "flags": ["OCR_OK"],
        "key_event": "Khương Thái Hằng tung ma pháp.",
    }

    result = processor.run_writer_from_evidence(
        row_index=0,
        rows=[("frame.jpg", None, "", "", None)],
        story_runtime={},
        evidence_packet=evidence,
        window_story_context={"arc_summary": "Batch arc"},
        global_story_context={"chapter_summary_so_far": "Global arc"},
        recent_narrations=[],
        next_beats=[],
        progress_callback=None,
        cancel_check=None,
        continuity_state={},
    )

    assert result["status"] == "completed"
    assert runtime.writer_calls == 1
    assert runtime.saved_text == "Khương Thái Hằng tung ma pháp, cả đại sảnh rung lên."
    assert result["pipeline_state"]["evidence_packet"] is evidence
    assert (
        result["pipeline_state"]["context_packet"]["window_story_context"]["arc_summary"]
        == "Batch arc"
    )


from app_backend.services.story_agent._narration import NarrationMixin


class _WriterPayloadRuntime(NarrationMixin):
    def __init__(self):
        self.last_payload = None

    def _chat_json(self, **kwargs):
        self.last_payload = kwargs["user_payload"]
        return {
            "text_tts": "Khương Thái Hằng vừa ra tay, cả thế cục lập tức căng lên.",
            "writer_confidence": "high",
        }

    def _quality_retry_attempts(self):
        return 1

    def _run_final_check(self, **kwargs):
        return {"valid": True, "needs_human_review": False, "errors": []}


def test_writer_payload_includes_window_and_global_story_context():
    runtime = _WriterPayloadRuntime()
    context_packet = {
        "frame_role": "action",
        "target_text_shape": {"max_chars_soft": 160},
        "composition_mode": "narration_only",
        "window_story_context": {
            "window_id": "0-14",
            "arc_summary": "Khương Thái Hằng bị truy sát.",
            "main_characters": [{"name": "Khương Thái Hằng", "aliases": ["Bất Tử Vương"]}],
            "beat_map": [{"frame": 0, "beat": "Khương Thái Hằng giơ tay."}],
            "style_contract": {"avoid_words_if_overused": ["lạnh"]},
        },
        "global_story_context": {
            "chapter_summary_so_far": "Khương Thái Hằng đang bị bao vây.",
            "locked_characters": {"main_1": {"name": "Khương Thái Hằng"}},
        },
        "next_beats": [{"frame": 1, "beat": "Đòn phản kích bắt đầu."}],
    }

    packet = runtime._run_writer_with_context(
        frame_index=0,
        total_frames=15,
        evidence_packet={"key_event": "Khương Thái Hằng giơ tay.", "ocr_blocks": []},
        context_packet=context_packet,
        retrieved_docs=[],
        recent_narrations=[],
        opener_history=[],
        character_registry={},
        summary_payload={"character_refs": ["Khương Thái Hằng"]},
    )

    assert packet["text_tts"]
    assert (
        runtime.last_payload["window_story_context"]["arc_summary"]
        == "Khương Thái Hằng bị truy sát."
    )
    assert (
        runtime.last_payload["global_story_context"]["locked_characters"]["main_1"]["name"]
        == "Khương Thái Hằng"
    )
    assert runtime.last_payload["next_beats"][0]["beat"] == "Đòn phản kích bắt đầu."
    assert runtime.last_payload["window_story_context"]["style_contract"][
        "avoid_words_if_overused"
    ] == ["lạnh"]
