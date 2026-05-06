import logging

from app_backend.services.story_agent_runtime import StoryAgentRuntime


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
    runtime._progress_stage = lambda *_args, **_kwargs: None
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
    monkeypatch.setattr(
        runtime,
        "_run_comic_text_final_writer",
        lambda **_kwargs: {
            "text_tts": "Thanh niên khựng lại trước cánh cửa tối. Từ bên trong, một giọng nói vang lên: “Ai đang ở đó?” Không khí lập tức căng lại.",
            "used_ocr_quotes": ["Ai đang ở đó?"],
            "text_roles": [
                {
                    "text": "Ai đang ở đó?",
                    "type": "dialogue",
                    "speaker": "giọng nói sau cửa",
                    "rendered_as": "spoken_dialogue",
                }
            ],
            "character_updates": [{"id": "main_male", "narrator_ref_used": "thanh niên"}],
            "updated_state": {"last_event": "nghe tiếng hỏi sau cửa"},
            "flags": [],
        },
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
    assert result["pipeline_state"]["debug_text"].startswith("[F1] TTS:")
    assert result["pipeline_state"]["text_roles"][0]["type"] == "dialogue"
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
    monkeypatch.setattr(
        runtime,
        "_run_comic_text_final_writer",
        lambda **_kwargs: {
            "text_tts": "Cảnh chuyển qua một khung tranh mờ. Một giọng nói vang lên: “Không đọc rõ chữ trong frame này.”",
            "used_ocr_quotes": [],
            "text_roles": [],
            "updated_state": {},
            "flags": ["OCR_LOW_CONF"],
        },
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
    assert "“Không đọc rõ chữ trong frame này.”" in result["text"]
    assert "OCR_LOW_CONF" in result["pipeline_state"]["flags"]


def test_comic_batch_passes_continuity_between_frames(monkeypatch):
    runtime = _runtime([("frame-0.png", "", ""), ("frame-1.png", "", "")])
    monkeypatch.setattr(
        runtime,
        "_ensure_story_binding",
        lambda: {"story_id": "s1", "story_name": "Story", "project_uid": "p1"},
    )
    seen_states = []

    def fake_process(**kwargs):
        row_index = kwargs["row_index"]
        seen_states.append(kwargs.get("continuity_state"))
        next_state = {"last_frame": row_index + 1}
        text = f"Frame {row_index + 1} tiếp tục diễn biến. Một giọng nói vang lên: “Text {row_index + 1}”."
        return {
            "row_index": row_index,
            "status": "completed",
            "caption": text,
            "text": text,
            "pipeline_state": {"status": "completed", "text_final": text},
            "continuity_state": next_state,
            "used_skills": ["comic_ocr_vision", "comic_text_final_writer"],
        }

    monkeypatch.setattr(runtime, "_process_single_frame_with_retry", fake_process)
    monkeypatch.setattr(runtime, "_emit_frame_completed_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime, "_emit_progress", lambda *_args, **_kwargs: None)

    result = runtime.run_batch(force=True)

    assert result["status"] == "completed"
    assert result["summary"]["completed"] == 2
    assert seen_states == [{}, {"last_frame": 1}]
