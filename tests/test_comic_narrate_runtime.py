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
    runtime._mark_frame_state = lambda row, state: runtime.project_manager.states.append((row, state))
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
            "narration": "Thanh niên khựng lại trước cánh cửa tối.",
            "ocr_quotes": ["Ai đang ở đó?"],
            "bridge": "Câu hỏi vang lên làm không khí căng hơn",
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
    assert result["text"].startswith("[F1] Kể:")
    assert "OCR:" in result["text"]
    assert "“Ai đang ở đó?”" in result["text"]
    assert "Nối:" in result["text"]
    assert result["pipeline_state"]["text_final"] == result["text"]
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
            "narration": "Cảnh chuyển qua một khung tranh mờ.",
            "ocr_quotes": [],
            "bridge": "Thông tin cần được nối bằng ngữ cảnh kế tiếp",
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
    assert "OCR:" in result["text"]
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
        text = f"[F{row_index + 1}] Kể: Frame {row_index + 1}. OCR: “Text {row_index + 1}”. Nối:"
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
