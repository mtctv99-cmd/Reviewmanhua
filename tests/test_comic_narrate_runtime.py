import logging

from app_backend.services.story_agent._frame import FrameProcessor
from app_backend.services.story_agent_runtime import DISPLAY_STAGE_LABELS, StoryAgentRuntime


class FakeProjectManager:
    def __init__(self, rows):
        self.rows = rows
        self.states = []

    def get_project_data(self):
        return self.rows

    def get_pipeline_settings(self):
        return {"agent_runtime_state": {}}

    def save_project(self):
        pass


def _runtime(rows):
    runtime = object.__new__(StoryAgentRuntime)
    runtime.runtime = {}
    runtime.logger = logging.getLogger("test.comic_narrate_runtime")
    runtime.PIPELINE_VERSION = "comic2narrate-test"
    runtime.project_manager = FakeProjectManager(rows)
    runtime._mark_frame_state = lambda row, state: runtime.project_manager.states.append(
        (row, state)
    )
    runtime._update_row_text = lambda row, text: runtime.project_manager.rows.__setitem__(
        row,
        (runtime.project_manager.rows[row][0], "", text),
    )
    return runtime


def test_comic_frame_output_requires_text_final_sections(monkeypatch):
    runtime = _runtime([("frame-0.png", "", "")])
    monkeypatch.setattr(
        runtime,
        "_run_comic_ocr_vision",
        lambda **_kwargs: {
            "visual_summary": "Một thanh niên đứng trước cánh cửa tối.",
            "ocr_blocks": [
                {
                    "raw_text": "Ai đang ở đó?",
                    "translated_text": "Ai đang ở đó?",
                    "type": "dialogue",
                    "confidence": 0.92,
                    "order": 1,
                }
            ],
            "ocr_quotes": ["Ai đang ở đó?"],
            "flags": ["OCR_OK"],
        },
    )
    monkeypatch.setattr(runtime, "_image_signature", lambda _path: "sig-frame-0")
    monkeypatch.setattr(runtime, "_set_vision_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_is_fast_preset", lambda: True)
    monkeypatch.setattr(
        runtime,
        "_build_context_packet",
        lambda **_kwargs: {
            "frame_role": "dialogue",
            "continuity_state_update": {"last_event": "nghe tiếng hỏi sau cửa"},
            "character_constraints": [],
            "resolved_characters": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_writer_with_context",
        lambda **_kwargs: {
            "text_tts": (
                "Thanh niên khựng lại trước cánh cửa tối. Từ bên trong, "
                "một giọng nói vang lên: “Ai đang ở đó?” Không khí lập tức căng lại."
            ),
            "used_ocr_quotes": ["Ai đang ở đó?"],
            "used_character_refs": {"main_male": "thanh niên"},
            "flags": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_final_check",
        lambda **_kwargs: {"valid": True, "errors": [], "flags": []},
    )

    result = runtime._process_single_frame(
        row_index=0,
        rows=runtime.project_manager.rows,
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        continuity_state={},
    )

    assert result["status"] == "completed"
    assert not result["text"].startswith("[F1]")
    assert "OCR:" not in result["text"]
    assert "Kể:" not in result["text"]
    assert "Nối:" not in result["text"]
    assert "“Ai đang ở đó?”" in result["text"]
    assert result["pipeline_state"]["text_tts"] == result["text"]
    assert result["pipeline_state"]["summary_payload"]["speech_type"] == "quote"
    assert result["pipeline_state"]["summary_payload"]["source_ocr_quotes"] == ["Ai đang ở đó?"]
    assert result["pipeline_state"]["writer_packet"]["used_character_refs"] == {
        "main_male": "thanh niên"
    }
    assert result["continuity_state"] == {"last_event": "nghe tiếng hỏi sau cửa"}


def test_comic_frame_fallback_quotes_when_writer_omits_ocr(monkeypatch):
    runtime = _runtime([("frame-0.png", "", "")])
    monkeypatch.setattr(
        runtime,
        "_run_comic_ocr_vision",
        lambda **_kwargs: {
            "visual_summary": "Khung chữ mờ không đọc rõ.",
            "ocr_blocks": [
                {
                    "raw_text": "Không đọc rõ chữ trong frame này.",
                    "translated_text": "Không đọc rõ chữ trong frame này.",
                    "type": "other",
                    "confidence": 0.0,
                    "order": 1,
                }
            ],
            "ocr_quotes": ["Không đọc rõ chữ trong frame này."],
            "flags": ["OCR_LOW_CONF"],
        },
    )
    monkeypatch.setattr(runtime, "_image_signature", lambda _path: "sig-frame-0")
    monkeypatch.setattr(runtime, "_set_vision_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_is_fast_preset", lambda: True)
    monkeypatch.setattr(
        runtime,
        "_build_context_packet",
        lambda **_kwargs: {
            "frame_role": "action",
            "continuity_state_update": {},
            "character_constraints": [],
            "resolved_characters": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_writer_with_context",
        lambda **_kwargs: {
            "text_tts": (
                "Cảnh chuyển qua một khung tranh mờ. Một giọng nói vang lên: "
                "“Không đọc rõ chữ trong frame này.”"
            ),
            "used_ocr_quotes": [],
            "used_character_refs": {},
            "flags": ["OCR_LOW_CONF"],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_final_check",
        lambda **_kwargs: {"valid": True, "errors": [], "flags": []},
    )

    result = runtime._process_single_frame(
        row_index=0,
        rows=runtime.project_manager.rows,
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        continuity_state={},
    )

    assert result["status"] == "completed"
    assert "OCR:" not in result["text"]
    assert "frame" not in result["text"].lower()
    assert "OCR_LOW_CONF" in result["pipeline_state"]["flags"]
    assert "POSTPROCESS_CHANGED" in result["pipeline_state"]["flags"]
    assert result["pipeline_state"]["summary_payload"]["speech_type"] == "action"
    assert result["pipeline_state"]["summary_payload"]["flags"] == ["OCR_LOW_CONF"]


def test_comic_batch_runs_vision_window_before_writer(monkeypatch):
    runtime = _runtime([("frame-0.png", "", ""), ("frame-1.png", "", "")])
    monkeypatch.setattr(
        runtime,
        "_ensure_story_binding",
        lambda: {"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
    )
    monkeypatch.setattr(runtime, "_load_working_state", lambda: {"last_frame_index": 0})
    monkeypatch.setattr(runtime, "_load_chapter_lines", lambda: [])
    monkeypatch.setattr(runtime, "_save_working_state", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_max_frame_error_retries", lambda: 1)
    monkeypatch.setattr(runtime, "_attach_retry_metadata", lambda **kwargs: kwargs["result"])
    monkeypatch.setattr(runtime, "_emit_frame_completed_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_emit_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        runtime,
        "_update_working_state",
        lambda state, **kwargs: {**state, "last_frame_index": kwargs["row_index"] + 1},
    )
    calls = []

    def fake_vision(self, **kwargs):
        row_index = kwargs["row_index"]
        calls.append(("vision", row_index))
        return {
            "row_index": row_index,
            "status": "vision_completed",
            "evidence_packet": {
                "frame_index": row_index,
                "key_event": f"Frame {row_index + 1} vision.",
                "visual_event": f"Frame {row_index + 1} vision.",
                "ocr_blocks": [],
                "flags": [],
            },
            "pipeline_state": {"status": "vision_completed"},
        }

    def fake_writer(self, **kwargs):
        row_index = kwargs["row_index"]
        calls.append(("writer", row_index))
        assert kwargs["window_story_context"]["window_id"] == "0-1"
        text = f"Frame {row_index + 1} đã có batch context."
        return {
            "row_index": row_index,
            "status": "completed",
            "caption": text,
            "text": text,
            "pipeline_state": {
                "status": "completed",
                "text_tts": text,
                "evidence_packet": kwargs["evidence_packet"],
            },
        }

    monkeypatch.setattr(FrameProcessor, "run_vision_only", fake_vision)
    monkeypatch.setattr(FrameProcessor, "run_writer_from_evidence", fake_writer)

    result = runtime.run_batch(force=True)

    assert result["status"] == "completed"
    assert result["summary"]["completed"] == 2
    assert calls == [("vision", 0), ("vision", 1), ("writer", 0), ("writer", 1)]


def test_comic_frame_passes_working_state_and_registry_to_vision(monkeypatch):
    runtime = _runtime([("frame-0.png", "", "")])
    captured_kwargs = {}

    def fake_vision(**kwargs):
        captured_kwargs.update(kwargs)
        return {
            "visual_summary": "Dương Trần đứng giữa đại điện.",
            "ocr_blocks": [],
            "ocr_quotes": [],
            "flags": [],
        }

    monkeypatch.setattr(runtime, "_run_comic_ocr_vision", fake_vision)
    monkeypatch.setattr(runtime, "_image_signature", lambda _path: "sig-frame-0")
    monkeypatch.setattr(runtime, "_set_vision_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_is_fast_preset", lambda: True)
    monkeypatch.setattr(
        runtime,
        "_build_context_packet",
        lambda **_kwargs: {
            "frame_role": "action",
            "continuity_state_update": {"last_event": "Dương Trần xuất hiện"},
            "character_constraints": [],
            "resolved_characters": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_writer_with_context",
        lambda **_kwargs: {
            "text_tts": "Dương Trần bước vào đại điện trong ánh nhìn căng thẳng.",
            "used_ocr_quotes": [],
            "used_character_refs": {"duong_tran": "Dương Trần"},
            "updated_state": {},
            "flags": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_final_check",
        lambda **_kwargs: {"ok": True, "errors": [], "flags": []},
    )

    result = runtime._process_single_frame(
        row_index=0,
        rows=runtime.project_manager.rows,
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        continuity_state={"current_scene": "đại điện"},
        character_registry={
            "characters": [
                {
                    "char_id": "duong_tran",
                    "canonical_name": "Dương Trần",
                    "alias_safe": "Dương Trần",
                    "visual_signature": "áo đen, khí chất trầm ổn",
                }
            ]
        },
    )

    assert result["status"] == "completed"
    assert captured_kwargs["working_state"]["current_scene"] == "đại điện"
    assert "Dương Trần" in str(captured_kwargs["character_registry"])


def test_comic_frame_action_summary_does_not_add_fake_quote(monkeypatch):
    runtime = _runtime([("frame-0.png", "", "")])
    monkeypatch.setattr(
        runtime,
        "_run_comic_ocr_vision",
        lambda **_kwargs: {
            "visual_summary": "Dương Trần lao qua hành lang tối.",
            "ocr_blocks": [],
            "ocr_quotes": [],
            "flags": [],
        },
    )
    monkeypatch.setattr(runtime, "_image_signature", lambda _path: "sig-frame-0")
    monkeypatch.setattr(runtime, "_set_vision_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_is_fast_preset", lambda: True)
    monkeypatch.setattr(
        runtime,
        "_build_context_packet",
        lambda **_kwargs: {
            "frame_role": "action",
            "continuity_state_update": {},
            "character_constraints": [],
            "resolved_characters": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_writer_with_context",
        lambda **_kwargs: {
            "text_tts": "Dương Trần lao qua hành lang tối, sát khí cuộn lên sau lưng.",
            "used_ocr_quotes": [],
            "used_character_refs": {"duong_tran": "Dương Trần"},
            "flags": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_final_check",
        lambda **_kwargs: {"valid": True, "errors": [], "flags": []},
    )

    result = runtime._process_single_frame(
        row_index=0,
        rows=runtime.project_manager.rows,
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        continuity_state={},
    )

    assert result["status"] == "completed"
    assert "“" not in result["text"]
    assert result["pipeline_state"]["summary_payload"]["speech_type"] == "action"
    assert result["pipeline_state"]["summary_payload"]["source_ocr_quotes"] == []


def test_comic_frame_does_not_duplicate_ocr_quote(monkeypatch):
    runtime = _runtime([("frame-0.png", "", "")])
    monkeypatch.setattr(
        runtime,
        "_run_comic_ocr_vision",
        lambda **_kwargs: {
            "visual_summary": "Dương Trần nhìn về phía cửa đá.",
            "ocr_blocks": [
                {
                    "raw_text": "Ai đang ở đó?",
                    "translated_text": "Ai đang ở đó?",
                    "type": "dialogue",
                    "confidence": 0.93,
                    "order": 1,
                }
            ],
            "ocr_quotes": ["Ai đang ở đó?"],
            "flags": [],
        },
    )
    monkeypatch.setattr(runtime, "_image_signature", lambda _path: "sig-frame-0")
    monkeypatch.setattr(runtime, "_set_vision_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_is_fast_preset", lambda: True)
    monkeypatch.setattr(
        runtime,
        "_build_context_packet",
        lambda **_kwargs: {
            "frame_role": "dialogue",
            "continuity_state_update": {},
            "character_constraints": [],
            "resolved_characters": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_writer_with_context",
        lambda **_kwargs: {
            "text_tts": "Dương Trần khựng lại khi một giọng nói vang lên: “Ai đang ở đó?”",
            "used_ocr_quotes": ["Ai đang ở đó?"],
            "used_character_refs": {},
            "flags": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_final_check",
        lambda **_kwargs: {"valid": True, "errors": [], "flags": []},
    )

    result = runtime._process_single_frame(
        row_index=0,
        rows=runtime.project_manager.rows,
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        continuity_state={},
    )

    assert result["status"] == "completed"
    assert result["text"].count("Ai đang ở đó?") == 1
    assert result["pipeline_state"]["summary_payload"]["source_ocr_quotes"] == ["Ai đang ở đó?"]


def test_comic_frame_progress_details_include_display_stage_labels(monkeypatch):
    runtime = _runtime([("frame-0.png", "", "")])
    progress_details = []

    def collect_progress(_message, _percent, detail):
        progress_details.append(detail)

    monkeypatch.setattr(
        runtime,
        "_run_comic_ocr_vision",
        lambda **_kwargs: {
            "visual_summary": "Dương Trần bước vào đại điện.",
            "ocr_blocks": [],
            "ocr_quotes": [],
            "flags": [],
        },
    )
    monkeypatch.setattr(runtime, "_image_signature", lambda _path: "sig-frame-0")
    monkeypatch.setattr(runtime, "_set_vision_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_is_fast_preset", lambda: True)
    monkeypatch.setattr(
        runtime,
        "_build_context_packet",
        lambda **_kwargs: {
            "frame_role": "action",
            "continuity_state_update": {"last_event": "Dương Trần xuất hiện"},
            "character_constraints": [],
            "resolved_characters": [],
            "target_text_shape": {"max_chars": 240},
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_writer_with_context",
        lambda **_kwargs: {
            "text_tts": "Dương Trần bước vào đại điện trong ánh nhìn căng thẳng.",
            "used_ocr_quotes": [],
            "used_character_refs": {"duong_tran": "Dương Trần"},
            "updated_state": {},
            "flags": [],
        },
    )
    monkeypatch.setattr(
        runtime,
        "_run_final_check",
        lambda **_kwargs: {"ok": True, "errors": [], "flags": []},
    )

    result = runtime._process_single_frame(
        row_index=0,
        rows=runtime.project_manager.rows,
        story_runtime={"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
        force=True,
        continuity_state={},
        progress_callback=collect_progress,
    )

    assert result["status"] == "completed"
    emitted_stages = [detail.get("stage") for detail in progress_details]
    assert "vision" in emitted_stages
    assert "summary" in emitted_stages
    assert "writer" in emitted_stages
    assert "postprocess" in emitted_stages
    assert "final_check" in emitted_stages

    expected_labels = set(DISPLAY_STAGE_LABELS.values())
    display_stages = [detail.get("display_stage") for detail in progress_details]
    assert display_stages
    assert all(label in expected_labels for label in display_stages if label)
