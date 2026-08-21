"""Comprehensive test suite for Tier 3 Story Planner & Fact vs Inference Engine.

Validates:
1. EpistemicStatus Enum & Hierarchy (FACT, INFERENCE, UNKNOWN)
2. PlanGuidance data model defaults, structures, and invariants
3. Fact vs Inference vs Unknown classification logic (classify_epistemic_status)
4. StoryPlanner LLM analysis with structured JSON parsing (Scene Goal, Hook, Climax, Key Events)
5. Lookahead Buffer integration (5-10 frames preview, Climax anticipation, Foreshadowing)
6. Hierarchical Story Memory integration (GlobalMemory, ChapterMemory, SceneMemory)
7. Deterministic offline fallback engine (plan_deterministic, zero-crash guardrails)
8. Protagonist Naming Directives and Anti-leak avoid rules
9. Station integration in logic_station_node (plan_guidance & logic_guidance state updates)
10. Boundary, corner cases, and corrupted input resilience
"""

from __future__ import annotations

from typing import Any

import pytest

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatResult
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.graph_state import (
    ChapterMemory,
    EpistemicStatus,
    FrameEvidence,
    GlobalMemory,
    PlanGuidance,
    SceneMemory,
    WriterGuidance,
    create_initial_state,
)
from app_backend.narration.logic_agent import (
    LogicAgent,
    StoryPlanner,
    classify_epistemic_status,
)
from app_backend.narration.models import (
    CharacterResolution,
    LogicOutput,
    OcrTranslation,
)
from app_backend.narration.station_nodes import logic_station_node


class DummyChatRouter:
    """Mock ChatRouter for deterministic LLM testing."""

    def __init__(self, response_text: str = "", should_raise: Exception | None = None):
        self.response_text = response_text
        self.should_raise = should_raise
        self.last_messages: list[Any] = []
        self.last_profile: Any = None

    def complete(self, messages, *, profile):
        self.last_messages = messages
        self.last_profile = profile
        if self.should_raise:
            raise self.should_raise
        return ChatResult(text=self.response_text)


# ── 1. EpistemicStatus & PlanGuidance Invariants ────────────────────────────


def test_epistemic_status_enum_values_and_types():
    """Verify EpistemicStatus enum contains FACT, INFERENCE, UNKNOWN as string enums."""
    assert EpistemicStatus.FACT == "FACT"
    assert EpistemicStatus.INFERENCE == "INFERENCE"
    assert EpistemicStatus.UNKNOWN == "UNKNOWN"

    assert isinstance(EpistemicStatus.FACT, str)
    assert EpistemicStatus("FACT") is EpistemicStatus.FACT
    assert EpistemicStatus("INFERENCE") is EpistemicStatus.INFERENCE
    assert EpistemicStatus("UNKNOWN") is EpistemicStatus.UNKNOWN


def test_plan_guidance_defaults_and_fields():
    """Verify PlanGuidance fields, defaults, and type structures."""
    plan = PlanGuidance()
    assert plan.scene_goal == ""
    assert plan.narrative_hook == ""
    assert plan.climax_target == ""
    assert plan.key_events == []
    assert plan.epistemic_tags == {}
    assert plan.pacing_instruction == ""
    assert plan.foreshadowing_hints == []


def test_plan_guidance_with_epistemic_tagging():
    """Verify PlanGuidance with comprehensive epistemic tagging for a cultivation scene."""
    plan = PlanGuidance(
        scene_goal="Thanh niên vạch trần âm mưu của Trưởng lão và bảo vệ sư muội",
        narrative_hook="Viên đan dược Trưởng lão cầm trên tay phát ra tử khí bất thường",
        climax_target="Khương Thái Hằng hất đổ chén trà độc",
        key_events=[
            "Trưởng lão mời trà",
            "Sư muội chuẩn bị uống",
            "Khương Thái Hằng can thiệp",
        ],
        epistemic_tags={
            "chén_trà_phát_khói": EpistemicStatus.FACT,
            "trưởng_lão_có_sát_ý": EpistemicStatus.INFERENCE,
            "người_đứng_sau_chỉ_đạo": EpistemicStatus.UNKNOWN,
        },
        pacing_instruction="Tăng dần nhịp độ từ từ tốn sang dồn dập",
        foreshadowing_hints=["Bóng đen sau rèm cửa ở Frame 15"],
    )

    assert plan.scene_goal.startswith("Thanh niên vạch trần")
    assert plan.epistemic_tags["chén_trà_phát_khói"] == EpistemicStatus.FACT
    assert plan.epistemic_tags["trưởng_lão_có_sát_ý"] == EpistemicStatus.INFERENCE
    assert plan.epistemic_tags["người_đứng_sau_chỉ_đạo"] == EpistemicStatus.UNKNOWN
    assert len(plan.key_events) == 3
    assert len(plan.foreshadowing_hints) == 1


def test_logic_output_with_plan_and_writer_guidance():
    """Verify LogicOutput integrates PlanGuidance, WriterGuidance, OCR, and Character resolutions."""
    plan = PlanGuidance(
        scene_goal="Đột phá vòng vây",
        narrative_hook="Quân địch tràn vào như kiến",
        epistemic_tags={"số_lượng_địch": EpistemicStatus.FACT},
    )
    writer_g = WriterGuidance(
        focus="Sự bình tĩnh của Main trước hiểm cảnh",
        must_include_lines=[
            {"speaker": "Khương Thái Hằng", "text": "Tất cả xông lên cùng lúc đi!"}
        ],
        ocr_plan=[{"type": "dialogue", "action": "quote", "text": "Tất cả xông lên cùng lúc đi!"}],
        avoid=["trong ảnh", "khung tranh"],
        tone="hào hùng, tự tin",
        naming_directive="Gọi Khương Thái Hằng hoặc main",
    )
    ocr_trans = OcrTranslation(
        raw_ocr="你们一起上吧！",
        corrected_ocr="你们一起上吧！",
        translated_vi="Tất cả xông lên cùng lúc đi!",
        must_include=True,
        type="dialogue",
        speaker="Khương Thái Hằng",
    )
    char_res = CharacterResolution(
        temp_id="speaker_001",
        resolved_character_id="char_main",
        confidence=0.98,
        reason="Trang phục áo đen và lời thoại thách thức đặc trưng",
    )

    logic_out = LogicOutput(
        ocr_translations=[ocr_trans],
        character_resolutions=[char_res],
        event_summary="Khương Thái Hằng bao vây bởi kẻ địch nhưng không hề nao núng",
        writer_guidance=writer_g,
        plan_guidance=plan,
    )

    assert logic_out.plan_guidance is not None
    assert logic_out.plan_guidance.scene_goal == "Đột phá vòng vây"
    assert logic_out.writer_guidance.naming_directive == "Gọi Khương Thái Hằng hoặc main"
    assert len(logic_out.ocr_translations) == 1
    assert logic_out.ocr_translations[0].translated_vi == "Tất cả xông lên cùng lúc đi!"
    assert logic_out.character_resolutions[0].resolved_character_id == "char_main"


# ── 2. Fact vs Inference vs Unknown Classification Logic ───────────────────


def test_classify_epistemic_status_facts():
    """Observable actions, physical objects, and direct OCR matches are classified as FACT."""
    ev = FrameEvidence(
        frame_index=1,
        visual_event="Khương Thái Hằng vung kiếm chém đứt cánh tay thích khách",
        dialogue_ocr=["Chết đi!"],
        ocr_typed=[{"type": "dialogue", "text": "Chết đi!"}],
    )

    assert classify_epistemic_status("Khương Thái Hằng vung kiếm", ev) == EpistemicStatus.FACT
    assert classify_epistemic_status("Chém đứt cánh tay thích khách", ev) == EpistemicStatus.FACT
    assert classify_epistemic_status("Thoại: Chết đi!", ev) == EpistemicStatus.FACT
    assert classify_epistemic_status("Chén trà phát khói trên bàn") == EpistemicStatus.FACT
    assert classify_epistemic_status("Tấn công dồn dập vào đối thủ") == EpistemicStatus.FACT


def test_classify_epistemic_status_inferences():
    """Psychological intent, emotions, power assessments, and predictions are classified as INFERENCE."""
    assert classify_epistemic_status("Trưởng lão có vẻ đang toan tính điều gì đó") == EpistemicStatus.INFERENCE
    assert classify_epistemic_status("Ánh mắt lão ta dường như lộ rõ sát ý") == EpistemicStatus.INFERENCE
    assert classify_epistemic_status("Main tự tin không hề nao núng trước đối thủ") == EpistemicStatus.INFERENCE
    assert classify_epistemic_status("Khả năng cao kẻ địch đang nhắm tới sư muội") == EpistemicStatus.INFERENCE
    assert classify_epistemic_status("Nghi ngờ trong chén trà có độc dược") == EpistemicStatus.INFERENCE
    assert classify_epistemic_status("Đang tìm cách thăm dò thực lực đối phương") == EpistemicStatus.INFERENCE


def test_classify_epistemic_status_unknowns():
    """Unrevealed identities, mystery figures, and unlocked secrets are classified as UNKNOWN."""
    assert classify_epistemic_status("Kẻ áo đen giấu mặt đứng sau rèm cửa") == EpistemicStatus.UNKNOWN
    assert classify_epistemic_status("Người đứng sau chỉ đạo thích khách chưa rõ là ai") == EpistemicStatus.UNKNOWN
    assert classify_epistemic_status("Thân phận bí ẩn của vị lão giả") == EpistemicStatus.UNKNOWN
    assert classify_epistemic_status("Lai lịch chưa được tác giả hé lộ") == EpistemicStatus.UNKNOWN
    assert classify_epistemic_status("Tung tích của bang chủ hiện tại chưa xác định") == EpistemicStatus.UNKNOWN
    assert classify_epistemic_status("") == EpistemicStatus.UNKNOWN


# ── 3. StoryPlanner LLM Structured Analysis & Parsing ──────────────────────


@pytest.mark.asyncio
async def test_story_planner_llm_json_analysis():
    """StoryPlanner processes LLM response into rich PlanGuidance and WriterGuidance."""
    mock_json = """{
      "plan_guidance": {
        "scene_goal": "Khương Thái Hằng vạch trần độc kế của Tam Trưởng Lão và bảo vệ sư môn",
        "narrative_hook": "Chén linh trà bốc lên làn khói tím nồng nặc mùi tử khí",
        "climax_target": "Frame 10: Khương Thái Hằng hất tung chén độc và điểm huyệt kẻ phản bội",
        "key_events": [
          "Tam Trưởng Lão mời trà giải hòa",
          "Khương Thái Hằng phát hiện linh dược bị tráo đổi",
          "Bầu không khí căng như dây đàn"
        ],
        "epistemic_tags": {
          "khói_tím_bốc_lên": "FACT",
          "tam_trưởng_lão_có_sát_ý": "INFERENCE",
          "kẻ_chỉ_đạo_thượng_giới": "UNKNOWN"
        },
        "pacing_instruction": "Khởi đầu từ tốn, kìm nén căng thẳng rồi tăng tốc dồn dập",
        "foreshadowing_hints": ["Thích khách phục kích tại Frame 8"]
      },
      "ocr_translations": [
        {
          "raw_ocr": "请喝茶",
          "corrected_ocr": "请喝茶",
          "translated_vi": "Mời hiền điệt dùng trà.",
          "must_include": true,
          "type": "dialogue",
          "speaker": "Tam Trưởng Lão"
        }
      ],
      "character_resolutions": [
        {
          "temp_id": "old_man_01",
          "resolved_character_id": "Tam Trưởng Lão",
          "confidence": 0.99,
          "reason": "Y phục trưởng lão Huyền Môn và chòm râu xám"
        }
      ],
      "event_summary": "Tam Trưởng Lão đưa chén trà độc cho Khương Thái Hằng",
      "writer_guidance": {
        "focus": "Sự điềm tĩnh và cái nhìn thấu suốt của Main",
        "must_include_lines": [
          {"speaker": "Tam Trưởng Lão", "text": "Mời hiền điệt dùng trà.", "type": "dialogue"}
        ],
        "ocr_plan": [],
        "avoid": ["trong ảnh", "khung hình này", "bức tranh"],
        "tone": "bí ẩn, hồi hộp",
        "naming_directive": "Luân phiên gọi Khương Thái Hằng bằng 'main', 'thanh niên', 'hắn'"
      }
    }"""

    router = DummyChatRouter(mock_json)
    planner = StoryPlanner(router=router, profile=CallProfile(call_site="logic"))

    ev = FrameEvidence(
        frame_index=5,
        visual_event="Tam Trưởng Lão mời trà",
        ocr_typed=[{"type": "dialogue", "text": "请喝茶", "speaker_id": "Tam Trưởng Lão"}],
    )

    out: LogicOutput = await planner.plan_frame(ev, image_path="fake/path/5.jpg")

    assert out.plan_guidance is not None
    assert "vạch trần độc kế" in out.plan_guidance.scene_goal
    assert "làn khói tím" in out.plan_guidance.narrative_hook
    assert out.plan_guidance.climax_target.startswith("Frame 10:")
    assert len(out.plan_guidance.key_events) == 3
    assert out.plan_guidance.epistemic_tags["khói_tím_bốc_lên"] == EpistemicStatus.FACT
    assert out.plan_guidance.epistemic_tags["tam_trưởng_lão_có_sát_ý"] == EpistemicStatus.INFERENCE
    assert out.plan_guidance.epistemic_tags["kẻ_chỉ_đạo_thượng_giới"] == EpistemicStatus.UNKNOWN

    assert len(out.ocr_translations) == 1
    assert out.ocr_translations[0].translated_vi == "Mời hiền điệt dùng trà."
    assert len(out.writer_guidance.must_include_lines) == 1
    assert "Khương Thái Hằng" in out.writer_guidance.naming_directive


# ── 4. Lookahead Buffer Integration (5-10 Frames) ──────────────────────────


@pytest.mark.asyncio
async def test_story_planner_lookahead_integration_anticipates_climax_and_foreshadowing():
    """StoryPlanner inspects lookahead frames to identify upcoming climax and plant foreshadowing hints."""
    current_ev = FrameEvidence(
        frame_index=1,
        frame_type="setup",
        visual_event="Khương Thái Hằng bước vào đại điện",
        scene_tension=0.2,
    )

    lookaheads = [
        FrameEvidence(frame_index=2, visual_event="Trưởng lão đứng đón", scene_tension=0.3),
        FrameEvidence(frame_index=3, visual_event="Hai bên ngồi đối ẩm", scene_tension=0.4),
        FrameEvidence(frame_index=4, visual_event="Khói độc bốc lên từ tách trà", scene_tension=0.7),
        FrameEvidence(
            frame_index=5,
            frame_type="action",
            visual_event="Khương Thái Hằng tung chưởng phá tan đại điện",
            scene_tension=0.95,
            importance=0.9,
        ),
        FrameEvidence(frame_index=6, visual_event="Kẻ thù bị đánh văng ra sân", scene_tension=0.6),
    ]

    planner = StoryPlanner(router=None)  # deterministic mode
    out: LogicOutput = await planner.plan_frame(
        current_ev,
        lookahead_evidences=lookaheads,
    )

    assert out.plan_guidance is not None
    assert "Frame 5" in out.plan_guidance.climax_target
    assert "tung chưởng phá tan đại điện" in out.plan_guidance.climax_target
    assert len(out.plan_guidance.foreshadowing_hints) >= 4
    assert any("F4" in h or "F5" in h for h in out.plan_guidance.foreshadowing_hints)


# ── 5. Hierarchical Story Memory Integration ───────────────────────────────


@pytest.mark.asyncio
async def test_story_planner_hierarchical_memory_integration():
    """StoryPlanner formats 4-tier memory into prompt context and harmonizes scene goal."""
    router = DummyChatRouter("{}")  # will trigger deterministic fallback after sending messages
    bible = CharacterBible()
    bible.add_character("main_01", "Khương Thái Hằng", ["áo đen"], role="protagonist")

    global_mem = GlobalMemory(
        story_id="story_cultivation_01",
        world_setting="Tu tiên giới tàn khốc, lấy thực lực vi tôn.",
        style_guide="Kịch tính, hào hùng, cuốn hút",
        forbidden_terms=["trong ảnh", "khung tranh"],
    )
    chapter_mem = ChapterMemory(
        chapter_index=12,
        chapter_goal="Khương Thái Hằng đại náo Thanh Vân Môn",
        rolling_summary="Main đã đột phá Kim Đan kỳ và đến tông môn đòi lại công đạo.",
    )
    scene_mem = SceneMemory(
        scene_id="scene_03",
        scene_goal="Thanh trừng phản đồ tại Chánh Điện",
        recent_narrations=["Hắn bước từng bước lạnh lùng.", "Cả hội trường im phăng phắc."],
    )

    planner = StoryPlanner(router=router, character_bible=bible, global_memory=global_mem)

    ev = FrameEvidence(frame_index=20, visual_event="Main giơ kiếm chỉ thẳng vào Môn chủ")
    out = await planner.plan_frame(
        ev,
        global_memory=global_mem,
        chapter_memory=chapter_mem,
        scene_memory=scene_mem,
    )

    # Verify prompt received hierarchical memories
    user_prompt = router.last_messages[1].text
    assert "[Global Lore] Tu tiên giới tàn khốc" in user_prompt
    assert "[Chapter Goal] Khương Thái Hằng đại náo" in user_prompt
    assert "[Scene Goal] Thanh trừng phản đồ" in user_prompt
    assert "[Recent Narrations" in user_prompt

    # Verify PlanGuidance captures scene goal
    assert out.plan_guidance.scene_goal == "Thanh trừng phản đồ tại Chánh Điện"


# ── 6. Deterministic Offline Fallback Logic ─────────────────────────────────


def test_story_planner_deterministic_fallback_when_offline():
    """When router is None or offline, StoryPlanner generates valid, rich PlanGuidance without crashing."""
    bible = CharacterBible()
    bible.add_character("c1", "Lâm Phong", ["áo xanh"], role="protagonist")
    planner = StoryPlanner(router=None, character_bible=bible)

    ev = FrameEvidence(
        frame_index=15,
        frame_type="action",
        visual_event="Lâm Phong tung lôi đình quyền kích nổ kết giới",
        ocr_typed=[
            {"type": "dialogue", "text": "Phá cho ta!", "speaker_id": "c1"},
            {"type": "system", "text": "Kết giới phòng ngự giảm 80%", "speaker_id": ""},
            {"type": "sound_effect", "text": "OÀNG!", "speaker_id": ""},
        ],
        emotion="quyết liệt",
        scene_tension=0.85,
    )

    out = planner.plan_deterministic(ev)

    assert out.plan_guidance is not None
    assert out.plan_guidance.pacing_instruction.startswith("Dồn dập, căng thẳng")
    assert out.plan_guidance.epistemic_tags["Lâm Phong tung lôi đình quyền kích nổ kết giới"] == EpistemicStatus.FACT
    assert out.plan_guidance.epistemic_tags["Thoại: Phá cho ta!"] == EpistemicStatus.FACT

    # Writer guidance verification
    assert len(out.writer_guidance.must_include_lines) == 1
    assert out.writer_guidance.must_include_lines[0]["text"] == "Phá cho ta!"
    assert len(out.writer_guidance.ocr_plan) == 2
    assert "Lâm Phong" in out.writer_guidance.naming_directive


# ── 7. Protagonist Naming Directive & Anti-leak Rules ──────────────────────


def test_story_planner_protagonist_naming_directive():
    """Naming directive strictly follows YouTube recap rules: Name, main, thanh niên, hắn."""
    bible = CharacterBible()
    bible.add_character("char_main", "Khương Thái Hằng", ["kiếm gãy"], role="protagonist")

    planner = StoryPlanner(router=None, character_bible=bible)
    ev = FrameEvidence(frame_index=1, visual_event="Thanh niên mỉm cười")
    out = planner.plan_deterministic(ev)

    directive = out.writer_guidance.naming_directive
    assert "Khương Thái Hằng" in directive
    assert "'main'" in directive
    assert "'thanh niên'" in directive
    assert "'hắn'" in directive
    assert "char_" not in directive

    assert "trong ảnh" in out.writer_guidance.avoid
    assert "khung tranh" in out.writer_guidance.avoid


# ── 8. Station Integration: logic_station_node ──────────────────────────────


@pytest.mark.asyncio
async def test_logic_station_node_updates_both_plan_and_logic_guidance():
    """logic_station_node generates and updates both plan_guidance and logic_guidance in state."""
    bible = CharacterBible()
    bible.add_character("char_01", "Diệp Phàm", [], role="protagonist")

    evidences = {
        10: FrameEvidence(
            frame_index=10,
            visual_event="Diệp Phàm phi thân lên đỉnh núi",
            ocr_typed=[{"type": "dialogue", "text": "Hôm nay quyết một trận tử chiến!", "speaker_id": "char_01"}],
            scene_tension=0.75,
        ),
        11: FrameEvidence(
            frame_index=11,
            visual_event="Ma tôn xuất hiện từ trong hư không",
            ocr_typed=[{"type": "dialogue", "text": "Muốn chết!", "speaker_id": "unknown"}],
            scene_tension=0.9,
        ),
    }

    state = create_initial_state(
        current_frame_ids=[10, 11],
        character_bible=bible,
    )
    state["evidences"] = evidences

    updates = await logic_station_node(state)

    assert "logic_guidance" in updates
    assert "plan_guidance" in updates
    assert 10 in updates["logic_guidance"]
    assert 11 in updates["logic_guidance"]
    assert 10 in updates["plan_guidance"]
    assert 11 in updates["plan_guidance"]

    plan10: PlanGuidance = updates["plan_guidance"][10]
    guidance10: WriterGuidance = updates["logic_guidance"][10]

    assert isinstance(plan10, PlanGuidance)
    assert isinstance(guidance10, WriterGuidance)
    assert len(guidance10.must_include_lines) == 1
    assert guidance10.must_include_lines[0]["text"] == "Hôm nay quyết một trận tử chiến!"
    assert "Diệp Phàm" in guidance10.naming_directive


# ── 9. Error Handling, ChatError & Timeout Resilience ───────────────────────


@pytest.mark.asyncio
async def test_story_planner_handles_chaterror_gracefully():
    """StoryPlanner handles ChatError seamlessly by returning deterministic fallback."""
    router = DummyChatRouter(should_raise=ChatError("Rate limit exceeded"))
    planner = StoryPlanner(router=router)

    ev = FrameEvidence(frame_index=3, visual_event="Thanh niên vung đao")
    out = await planner.plan_frame(ev)

    assert out is not None
    assert out.plan_guidance is not None
    assert out.writer_guidance is not None
    assert out.event_summary == "Thanh niên vung đao"


# ── 10. Boundary & Corrupted Inputs Resilience ──────────────────────────────


def test_story_planner_boundary_and_corrupted_inputs():
    """StoryPlanner gracefully handles empty evidences, missing fields, and corrupted structures."""
    planner = StoryPlanner(router=None)

    empty_ev = FrameEvidence(frame_index=0)
    out_empty = planner.plan_deterministic(empty_ev)
    assert out_empty.plan_guidance is not None
    assert out_empty.writer_guidance is not None

    corrupted_ev = FrameEvidence(
        frame_index=99,
        visual_event="",
        extraction_failed=True,
        ocr_typed=[{"invalid_field": 123}],
    )
    out_corrupted = planner.plan_deterministic(corrupted_ev)
    assert out_corrupted.plan_guidance is not None
    assert out_corrupted.writer_guidance is not None


@pytest.mark.asyncio
async def test_logic_agent_backward_compatibility_alias():
    """Verify LogicAgent alias behaves identically to StoryPlanner and supports analyze()."""
    assert LogicAgent is StoryPlanner
    agent = LogicAgent(router=None)
    ev = FrameEvidence(frame_index=1, visual_event="Thử nghiệm alias")
    out = await agent.analyze(ev)
    assert out.plan_guidance is not None
    assert out.writer_guidance is not None
