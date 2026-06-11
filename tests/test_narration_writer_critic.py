"""Stage 4a tests: WriterTool drafting + CriticTool review/repair."""

import asyncio
import json

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatResult
from app_backend.narration.models import CharLocks, Evidence, Scene
from app_backend.narration.tools.critic_tool import CriticTool
from app_backend.narration.tools.writer_tool import WriterTool


class _FakeRouter:
    """Returns queued texts in order; records every prompt seen."""

    def __init__(self, texts=None, raise_exc=None):
        self._texts = list(texts or [])
        self._raise = raise_exc
        self.prompts = []

    def complete(self, messages, *, profile):
        self.prompts.append(messages)
        if self._raise:
            raise self._raise
        text = self._texts.pop(0) if self._texts else ""
        return ChatResult(text=text, provider="fake")


def _profile(site="writer"):
    return CallProfile(call_site=site, backend="provider", model="m")


def _run(coro):
    return asyncio.run(coro)


def _ev(index=0, **kw):
    base = dict(frame_index=index, visual_event="Thiếu niên rút kiếm")
    base.update(kw)
    return Evidence(**base)


# --------------------------- WriterTool ---------------------------


def test_writer_parses_json_draft():
    payload = json.dumps(
        {
            "narration": "Thiếu niên rút kiếm, ánh thép loé sáng.",
            "opener": "Thiếu niên rút kiếm",
            "connector": "",
            "speaker_id": "c1",
        },
        ensure_ascii=False,
    )
    tool = WriterTool(_FakeRouter([payload]), _profile())
    draft = _run(tool.write(0, _ev()))
    assert draft.text.startswith("Thiếu niên rút kiếm")
    assert draft.speaker_id == "c1"


def test_writer_plain_text_becomes_narration():
    tool = WriterTool(_FakeRouter(["Một câu trần trụi."]), _profile())
    draft = _run(tool.write(0, _ev()))
    assert draft.text == "Một câu trần trụi."


def test_writer_prompt_forbids_separate_aside_after_dialogue():
    router = _FakeRouter([json.dumps({"text": "x"}, ensure_ascii=False)])
    tool = WriterTool(router, _profile())
    ev = _ev(ocr_typed=[{"type": "dialogue", "text": "Đứng lại đó.", "speaker_id": ""}])
    _run(tool.write(0, ev))
    system_text = router.prompts[0][0].text
    assert "KHÔNG thêm câu bình luận riêng sau thoại" in system_text
    assert "chỉ được có 2 phần" in system_text


def test_writer_injects_rag_charlocks_scene():
    router = _FakeRouter([json.dumps({"narration": "x"}, ensure_ascii=False)])
    tool = WriterTool(router, _profile())
    locks = CharLocks(
        allowed_names=["Lâm Phong"], forbidden_names=["Hắc Sát"], usage_rule="can_name"
    )
    scene = Scene(scene_id="s", frame_indices=[0], purpose="reveal", tempo="high")
    _run(
        tool.write(
            0,
            _ev(),
            rag_block="=== STORY CONTEXT (RAG) ===\n- Lâm Phong là kiếm khách",
            char_locks=locks,
            recent_narrations=["Câu trước đó."],
            recent_openers=["Bỗng nhiên"],
            scene=scene,
        )
    )
    user_text = router.prompts[0][1].text
    assert "STORY CONTEXT" in user_text
    assert "Được gọi tên: Lâm Phong" in user_text
    assert "CẤM gọi tên: Hắc Sát" in user_text
    assert "purpose=reveal" in user_text
    assert "Bỗng nhiên" in user_text


def test_writer_error_returns_empty_draft():
    tool = WriterTool(_FakeRouter(raise_exc=ChatError("boom")), _profile())
    draft = _run(tool.write(3, _ev(3)))
    assert draft.frame_index == 3
    assert draft.text == ""


def test_writer_same_speaker_pronoun_hint():
    router = _FakeRouter([json.dumps({"narration": "x"}, ensure_ascii=False)])
    tool = WriterTool(router, _profile())
    locks = CharLocks(speaker_ref="Lâm Phong")
    _run(tool.write(1, _ev(1), char_locks=locks, last_speaker_ref="Lâm Phong"))
    assert "Cùng người nói với frame trước" in router.prompts[0][1].text


def test_writer_renders_speaker_metadata_in_prompt():
    router = _FakeRouter([json.dumps({"narration": "x"}, ensure_ascii=False)])
    tool = WriterTool(router, _profile())
    ev = _ev(
        0,
        ocr_typed=[
            {
                "text": "Đợi đã!",
                "type": "dialogue",
                "speaker_id": "c1",
                "speaker_ref": "thiếu niên áo trắng",
                "speaker_confidence": 0.85,
                "speaker_evidence": "đuôi bóng thoại trỏ vào miệng người áo trắng",
                "speaker_visibility": "visible",
            },
        ],
    )
    _run(tool.write(0, ev))
    user_text = router.prompts[0][1].text
    assert "speaker_id: c1" in user_text
    assert "ref: thiếu niên áo trắng" in user_text
    assert "confidence: 0.85" in user_text
    assert "visibility: visible" in user_text
    # High confidence + visible → no warning banner attached to this row.
    assert "KHÔNG đoán tên" not in user_text


def test_writer_warns_on_low_confidence_speaker():
    router = _FakeRouter([json.dumps({"narration": "x"}, ensure_ascii=False)])
    tool = WriterTool(router, _profile())
    ev = _ev(
        0,
        ocr_typed=[
            {
                "text": "Là ngươi sao?",
                "type": "dialogue",
                "speaker_id": "",
                "speaker_ref": "có người trong đám đông",
                "speaker_confidence": 0.3,
                "speaker_visibility": "ambiguous",
            },
        ],
    )
    _run(tool.write(0, ev))
    user_text = router.prompts[0][1].text
    assert "KHÔNG đoán tên" in user_text
    assert "có người" in user_text


def test_writer_warns_on_offscreen_speaker_even_with_high_confidence():
    router = _FakeRouter([json.dumps({"narration": "x"}, ensure_ascii=False)])
    tool = WriterTool(router, _profile())
    ev = _ev(
        0,
        ocr_typed=[
            {
                "text": "Đứng lại!",
                "type": "dialogue",
                "speaker_ref": "giọng từ ngoài khung",
                "speaker_confidence": 0.9,
                "speaker_visibility": "offscreen",
            },
        ],
    )
    _run(tool.write(0, ev))
    user_text = router.prompts[0][1].text
    # Offscreen still triggers the warning even though confidence is high.
    assert "KHÔNG đoán tên" in user_text
    assert "visibility: offscreen" in user_text


def test_writer_skips_speaker_block_for_narration():
    router = _FakeRouter([json.dumps({"narration": "x"}, ensure_ascii=False)])
    tool = WriterTool(router, _profile())
    ev = _ev(
        0,
        ocr_typed=[
            {
                "text": "Ba năm sau",
                "type": "narration",
                "speaker_id": "",
                "speaker_ref": "",
                "speaker_confidence": 0.0,
                "speaker_visibility": "unknown",
            },
        ],
    )
    _run(tool.write(0, ev))
    user_text = router.prompts[0][1].text
    assert "Ba năm sau" in user_text
    # Narration rows should not carry speaker warning.
    assert "KHÔNG đoán tên" not in user_text


# --------------------------- CriticTool ---------------------------


def _critic(texts=None, raise_exc=None, threshold=7.0):
    router = _FakeRouter(texts, raise_exc=raise_exc)
    return CriticTool(router, _profile("critic"), _profile("repair"), threshold=threshold), router


def test_critic_rule_fail_cjk_skips_scoring():
    critic, router = _critic(texts=['{"score": 9}'])
    report = _run(critic.review(0, "Thiếu niên 修炼 vung kiếm rất mạnh mẽ."))
    assert not report.passed
    assert report.score == 0.0
    assert any("CJK" in i for i in report.issues)
    # Scoring call must NOT happen when a hard rule fails.
    assert router.prompts == []


def test_critic_rule_fail_forbidden_token():
    critic, _ = _critic(texts=['{"score": 9}'])
    report = _run(critic.review(0, "Đây là nhân vật chính của câu chuyện dài này."))
    assert not report.passed
    assert any("cấm" in i.lower() for i in report.issues)


def test_critic_rule_fail_too_long():
    critic, _ = _critic()
    report = _run(critic.review(0, "a" * 700))
    assert any("dài" in i for i in report.issues)


def test_critic_rule_fail_repeated_opener():
    critic, _ = _critic()
    report = _run(
        critic.review(
            0,
            "Bỗng nhiên, hắn vung kiếm chém tới.",
            recent_openers=["Bỗng nhiên"],
        )
    )
    assert any("opener" in i.lower() for i in report.issues)


def test_critic_forbidden_name_flagged():
    critic, _ = _critic()
    report = _run(
        critic.review(
            0,
            "Hắc Sát lao tới với khí thế ngút trời.",
            forbidden_names=["Hắc Sát"],
        )
    )
    assert any("Hắc Sát" in i for i in report.issues)


def test_critic_ai_score_pass():
    critic, router = _critic(texts=['{"score": 8.5, "issues": []}'])
    report = _run(critic.review(0, "Thiếu niên vung kiếm, ánh thép loé sáng giữa màn đêm."))
    assert report.passed
    assert report.score == 8.5
    assert len(router.prompts) == 1  # scoring call happened


def test_critic_ai_score_below_threshold():
    critic, _ = _critic(texts=['{"score": 5, "issues": ["nhạt"]}'])
    report = _run(critic.review(0, "Một câu narration bình thường đủ dài cho hợp lệ."))
    assert not report.passed
    assert report.needs_review
    assert "nhạt" in report.issues


def test_critic_score_failure_needs_review():
    # If the scoring backend errors, do not auto-pass; force a repair/review path.
    critic, _ = _critic(raise_exc=ChatError("down"), threshold=7.0)
    report = _run(critic.review(0, "Một câu narration bình thường đủ dài cho hợp lệ."))
    assert not report.passed
    assert report.needs_review
    assert report.score < 7.0
    assert any("critic_unavailable" in issue for issue in report.issues)


def test_critic_repair_returns_new_text():
    critic, _ = _critic(texts=["Câu đã được sửa lại cho gọn gàng hơn."])
    out = _run(critic.repair("Câu gốc lỗi", ["quá dài"], forbidden_names=["X"]))
    assert out == "Câu đã được sửa lại cho gọn gàng hơn."


def test_critic_repair_failure_keeps_original():
    critic, _ = _critic(raise_exc=ChatError("down"))
    out = _run(critic.repair("Câu gốc", ["lỗi"]))
    assert out == "Câu gốc"


def test_critic_repair_unwraps_json():
    critic, _ = _critic(texts=[json.dumps({"narration": "Bản sửa JSON."}, ensure_ascii=False)])
    out = _run(critic.repair("gốc", ["lỗi"]))
    assert out == "Bản sửa JSON."
