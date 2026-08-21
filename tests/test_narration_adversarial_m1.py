"""Adversarial stress testing and validation harness for Milestone 1 (M1: Data Schemas & Test Infrastructure).

Tests stress-test:
1. Mutable default argument isolation in `create_initial_state` and 4-tier memory dataclasses.
2. JSON serialization / deserialization roundtrip and SQLite-friendly format compatibility.
3. Deepcopy invariance across full `NarrationGraphState` and all memory tiers.
4. `EpistemicStatus` enum boundary conditions, invalid string handling, and string inheritance.
5. Null, None, empty fields, and edge case resilience in `PlanGuidance`, `PageFrameMemory`, `QCReport`.
6. Large payload stress testing with 1000 `FrameEvidence` items and massive state dictionaries.
7. Backward compatibility and dynamic attribute / import invariants.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import time
from enum import Enum
from typing import Any

import pytest

from app_backend.narration.graph_state import (
    NarrationGraphState,
    create_initial_state,
)
from app_backend.narration.models import (
    ChapterMemory,
    CharacterBibleEntry,
    DirectorPlan,
    EpistemicStatus,
    Evidence,
    FrameEvidence,
    FrameRef,
    GlobalMemory,
    PageFrameMemory,
    PlanGuidance,
    QCIssue,
    QCReport,
    RepairOutput,
    SceneMemory,
    WriterGuidance,
    WriterOutput,
)


class CustomJSONEncoder(json.JSONEncoder):
    """JSON Encoder that handles Enums and sets for LangGraph/SQLite checkpointer."""

    def default(self, obj: Any) -> Any:
        if isinstance(obj, Enum):
            return obj.value
        if isinstance(obj, set):
            return list(obj)
        if dataclasses.is_dataclass(obj):
            return dataclasses.asdict(obj)
        return super().default(obj)


# ── 1. MUTABLE DEFAULT ARGUMENT & REFERENCE SHARING TESTS ────────────────────


def test_create_initial_state_mutable_defaults_isolation():
    """Verify that multiple create_initial_state calls return isolated collections without shared refs."""
    state1 = create_initial_state()
    state2 = create_initial_state()

    # Mutate top-level collections in state1
    state1["current_frame_ids"].append(999)
    state1["unlocked_characters"].add("protagonist_1")
    state1["images_paths"][1] = "/path/to/frame1.jpg"
    state1["lookahead_evidences"][1] = FrameEvidence(frame_index=1, visual_event="lookahead")
    state1["evidences"][1] = FrameEvidence(frame_index=1, visual_event="evidence")
    state1["plan_guidance"][1] = PlanGuidance(scene_goal="Goal 1")
    state1["logic_guidance"][1] = WriterGuidance(focus="Action")
    state1["draft_scripts"][1] = "Draft 1"
    state1["final_scripts"][1] = "Final 1"

    # Verify state2 collections remain completely empty and untouched
    assert state2["current_frame_ids"] == []
    assert state2["unlocked_characters"] == set()
    assert state2["images_paths"] == {}
    assert state2["lookahead_evidences"] == {}
    assert state2["evidences"] == {}
    assert state2["plan_guidance"] == {}
    assert state2["logic_guidance"] == {}
    assert state2["draft_scripts"] == {}
    assert state2["final_scripts"] == {}

    # Mutate nested memory dataclasses in state1
    assert state1["global_memory"] is not None
    assert state1["chapter_memory"] is not None
    assert state1["scene_memory"] is not None
    assert state2["global_memory"] is not None
    assert state2["chapter_memory"] is not None
    assert state2["scene_memory"] is not None

    state1["global_memory"].forbidden_terms.append("spoilers")
    state1["chapter_memory"].key_milestones.append("boss_defeated")
    state1["chapter_memory"].character_states["hero"] = {"hp": 100}
    state1["scene_memory"].frame_indices.append(101)
    state1["scene_memory"].recent_narrations.append("Narration text")
    state1["scene_memory"].energy_curve.append(0.95)

    # Verify state2 memory dataclass collections are untouched
    assert state2["global_memory"].forbidden_terms == []
    assert state2["chapter_memory"].key_milestones == []
    assert state2["chapter_memory"].character_states == {}
    assert state2["scene_memory"].frame_indices == []
    assert state2["scene_memory"].recent_narrations == []
    assert state2["scene_memory"].energy_curve == []


def test_create_initial_state_defensive_copying_of_passed_arguments():
    """Verify that passing mutable arguments to create_initial_state creates defensive copies."""
    input_frame_ids = [1, 2, 3]
    input_images = {1: "/img1.jpg", 2: "/img2.jpg"}
    input_unlocked = {"char_a", "char_b"}
    input_lookahead = {1: FrameEvidence(frame_index=1)}
    input_plans = {1: PlanGuidance(scene_goal="Initial")}

    state = create_initial_state(
        current_frame_ids=input_frame_ids,
        images_paths=input_images,
        unlocked_characters=input_unlocked,
        lookahead_evidences=input_lookahead,
        plan_guidance=input_plans,
    )

    # Modify caller's original objects
    input_frame_ids.append(999)
    input_images[999] = "/img999.jpg"
    input_unlocked.add("char_mutated")
    input_lookahead[999] = FrameEvidence(frame_index=999)
    input_plans[999] = PlanGuidance(scene_goal="Mutated")

    # State must be isolated from caller modifications
    assert 999 not in state["current_frame_ids"]
    assert 999 not in state["images_paths"]
    assert "char_mutated" not in state["unlocked_characters"]
    assert 999 not in state["lookahead_evidences"]
    assert 999 not in state["plan_guidance"]


# ── 2. JSON SERIALIZATION & DESERIALIZATION ROUNDTRIP ────────────────────────


def test_json_serialization_and_deserialization_roundtrip():
    """Verify that all 4-tier models, memories, and QCReports cleanly serialize to JSON and back."""
    evidence = FrameEvidence(
        frame_index=10,
        frame_type="climax",
        visual_event="Khương Thái Hằng tung tuyệt kỹ kiếm trận",
        characters=[{"name": "Khương Thái Hằng", "role": "protagonist", "confidence": 0.99}],
        location="Cổ kiếm phong",
        visual_events=["Kiếm khí bay lượn", "Đất đá vỡ vụn"],
        dialogue_ocr=["Chết đi!"],
        importance=0.95,
        scene_tempo="fast",
        director_plan=DirectorPlan(
            story_function="climax",
            beat="action_climax",
            must_mention=["Khương Thái Hằng"],
            avoid=["từ sáo rỗng"],
        ),
    )

    plan = PlanGuidance(
        scene_goal="Đánh bại đối thủ trong 3 chiêu",
        narrative_hook="Liệu kiếm chiêu này có đủ hạ gục kẻ thù?",
        climax_target="Tung tuyệt kỹ tầng 9",
        key_events=["Rút kiếm", "Tung kiếm khí", "Kẻ thù ngã xuống"],
        epistemic_tags={
            "Khương Thái Hằng xuất kiếm": EpistemicStatus.FACT,
            "Có thể hắn đã đạt tầng 9 Cổ Kiếm Quyết": EpistemicStatus.INFERENCE,
            "Nguồn gốc thanh kiếm": EpistemicStatus.UNKNOWN,
        },
        pacing_instruction="Dồn dập, câu ngắn",
        foreshadowing_hints=["Bóng đen sau tán cây"],
    )

    qc_report = QCReport(
        status="fail",
        issues=[
            QCIssue(
                type="fact_error",
                frame_index=10,
                severity="critical",
                description="Tên nhân vật bị nhầm",
                suggested_fix="Đổi thành Khương Thái Hằng",
                dimension="Fact Check",
            ),
            QCIssue(
                type="tts_rhythm",
                frame_index=10,
                severity="medium",
                description="Câu quá dài (>25 từ)",
                suggested_fix="Ngắt làm 2 câu",
                dimension="TTS Flow",
            ),
        ],
        repair_instructions={10: "Sửa tên nhân vật và ngắt câu ngắn lại"},
        dimension_scores={
            "Fact Check": 0.5,
            "Continuity": 1.0,
            "Narrative Hook": 0.9,
            "TTS Flow": 0.6,
        },
    )

    global_mem = GlobalMemory(
        story_id="story_manhua_001",
        world_setting="Tu tiên giới",
        style_guide="Văn phong YouTube review nhanh kịch tính",
        forbidden_terms=["trong ảnh", "bức tranh"],
    )
    chapter_mem = ChapterMemory(
        chapter_index=5,
        chapter_goal="Tiêu diệt Ma tông",
        rolling_summary="Khương Thái Hằng tiến vào sào huyệt Ma tông...",
        key_milestones=["Phá trận pháp", "Gặp thủ lĩnh Ma tông"],
        character_states={"Khương Thái Hằng": {"status": "ready", "sword": "Thanh Vân Kiếm"}},
    )
    scene_mem = SceneMemory(
        scene_id="scene_05_01",
        scene_goal="Giao chiến đỉnh phong",
        frame_indices=[10, 11, 12],
        recent_narrations=["Hắn lập tức vung tay xuất chiêu!"],
        compressed_scene_history="Trận chiến bùng nổ.",
        energy_curve=[0.6, 0.8, 0.95],
        current_beat="climax",
    )

    state = create_initial_state(
        current_frame_ids=[10],
        images_paths={10: "/imgs/frame10.jpg"},
        unlocked_characters={"Khương Thái Hằng"},
        chapter_index=5,
        story_id="story_manhua_001",
        job_id="job_test_001",
        global_memory=global_mem,
        chapter_memory=chapter_mem,
        scene_memory=scene_mem,
        lookahead_evidences={10: evidence},
        plan_guidance={10: plan},
    )
    state["evidences"][10] = evidence
    state["qc_report"] = qc_report
    state["draft_scripts"][10] = "Khương Thái Hằng lập tức xuất kiếm..."
    state["final_scripts"][10] = "Khương Thái Hằng lập tức xuất chiêu kiếm quyết!"

    # Serialize entire state to JSON using custom encoder
    state_json = json.dumps(state, cls=CustomJSONEncoder, ensure_ascii=False)
    assert isinstance(state_json, str)
    assert len(state_json) > 500

    # Deserialize back from JSON
    parsed = json.loads(state_json)
    assert parsed["story_id"] == "story_manhua_001"
    assert parsed["chapter_index"] == 5
    assert "Khương Thái Hằng" in parsed["unlocked_characters"]
    assert parsed["qc_report"]["status"] == "fail"
    assert len(parsed["qc_report"]["issues"]) == 2
    assert parsed["qc_report"]["issues"][0]["dimension"] == "Fact Check"
    assert parsed["qc_report"]["issues"][1]["dimension"] == "TTS Flow"

    # Reconstruct EpistemicStatus from serialized string
    epistemic_raw = parsed["plan_guidance"]["10"]["epistemic_tags"]
    assert EpistemicStatus(epistemic_raw["Khương Thái Hằng xuất kiếm"]) == EpistemicStatus.FACT
    assert (
        EpistemicStatus(epistemic_raw["Có thể hắn đã đạt tầng 9 Cổ Kiếm Quyết"])
        == EpistemicStatus.INFERENCE
    )
    assert EpistemicStatus(epistemic_raw["Nguồn gốc thanh kiếm"]) == EpistemicStatus.UNKNOWN


# ── 3. DEEPCOPY INVARIANCE TESTS ─────────────────────────────────────────────


def test_deepcopy_invariance_full_graph_state():
    """Verify copy.deepcopy correctly isolates all nested structures without recursion or reference leaks."""
    state = create_initial_state(
        current_frame_ids=[1, 2],
        images_paths={1: "f1.png", 2: "f2.png"},
        unlocked_characters={"hero"},
        chapter_index=2,
        story_id="s1",
        job_id="j1",
    )
    state["evidences"][1] = FrameEvidence(
        frame_index=1,
        characters=[{"name": "Hero"}],
        director_plan=DirectorPlan(story_function="setup"),
    )
    state["plan_guidance"][1] = PlanGuidance(
        scene_goal="Goal",
        epistemic_tags={"Fact 1": EpistemicStatus.FACT},
    )
    state["qc_report"] = QCReport(
        status="pass",
        issues=[QCIssue(type="none", dimension="Fact Check")],
    )

    copied = copy.deepcopy(state)

    # Mutate deepcopied state
    copied["current_frame_ids"].append(3)
    copied["unlocked_characters"].add("villain")
    copied["evidences"][1].characters.append({"name": "Villain"})
    assert copied["evidences"][1].director_plan is not None
    copied["evidences"][1].director_plan.story_function = "climax"
    copied["plan_guidance"][1].epistemic_tags["New fact"] = EpistemicStatus.INFERENCE
    assert copied["qc_report"] is not None
    copied["qc_report"].status = "fail"
    copied["qc_report"].issues[0].dimension = "TTS Flow"

    # Verify original state remains untouched
    assert state["current_frame_ids"] == [1, 2]
    assert state["unlocked_characters"] == {"hero"}
    assert len(state["evidences"][1].characters) == 1
    assert state["evidences"][1].director_plan is not None
    assert state["evidences"][1].director_plan.story_function == "setup"
    assert "New fact" not in state["plan_guidance"][1].epistemic_tags
    assert state["qc_report"] is not None
    assert state["qc_report"].status == "pass"
    assert state["qc_report"].issues[0].dimension == "Fact Check"


# ── 4. EPISTEMIC STATUS BOUNDARY & TYPE RIGOR ────────────────────────────────


def test_epistemic_status_boundaries_and_invalid_inputs():
    """Verify EpistemicStatus enum strict typing, string coercion, and invalid input handling."""
    # Enum membership and string equivalence
    assert EpistemicStatus.FACT == "FACT"
    assert EpistemicStatus.INFERENCE == "INFERENCE"
    assert EpistemicStatus.UNKNOWN == "UNKNOWN"

    assert isinstance(EpistemicStatus.FACT, str)
    assert isinstance(EpistemicStatus.FACT, Enum)

    # Valid string construction
    assert EpistemicStatus("FACT") is EpistemicStatus.FACT
    assert EpistemicStatus("INFERENCE") is EpistemicStatus.INFERENCE
    assert EpistemicStatus("UNKNOWN") is EpistemicStatus.UNKNOWN

    # Invalid string values must raise ValueError
    with pytest.raises(ValueError):
        EpistemicStatus("INVALID")

    with pytest.raises(ValueError):
        EpistemicStatus("")

    with pytest.raises(ValueError):
        EpistemicStatus("fact")  # Case sensitivity required

    with pytest.raises(ValueError):
        EpistemicStatus(None)  # type: ignore

    # Test dictionary hashing and set operations
    status_map: dict[EpistemicStatus, int] = {
        EpistemicStatus.FACT: 1,
        EpistemicStatus.INFERENCE: 2,
        EpistemicStatus.UNKNOWN: 3,
    }
    assert status_map[EpistemicStatus.FACT] == 1
    assert status_map["FACT"] == 1  # str subclass allows string key lookup


# ── 5. NULL, NONE & EMPTY FIELD RESILIENCE IN MODELS ─────────────────────────


def test_null_empty_and_default_field_resilience():
    """Verify models handle empty collections, empty strings, and None values safely."""
    # PageFrameMemory with None sub-objects
    page_mem = PageFrameMemory(
        frame_index=0,
        evidence=None,
        plan_guidance=None,
        writer_guidance=None,
        raw_ocr_lines=[],
        unlocked_in_this_frame=[],
    )
    assert page_mem.frame_index == 0
    assert page_mem.evidence is None
    assert page_mem.plan_guidance is None
    assert page_mem.writer_guidance is None

    # PlanGuidance completely empty
    plan = PlanGuidance()
    assert plan.scene_goal == ""
    assert plan.narrative_hook == ""
    assert plan.climax_target == ""
    assert plan.key_events == []
    assert plan.epistemic_tags == {}
    assert plan.pacing_instruction == ""
    assert plan.foreshadowing_hints == []

    # FrameEvidence is_thin() exhaustive boundary checks
    # 1. Default instance: visual_event="" and visual_events=[] -> is_thin() is True
    fe_default = FrameEvidence(frame_index=1)
    assert fe_default.is_thin() is True

    # 2. extraction_failed=True -> is_thin() is True
    fe_failed = FrameEvidence(frame_index=1, visual_event="Valid event", extraction_failed=True)
    assert fe_failed.is_thin() is True

    # 3. visual_event present, high confidence -> is_thin() is False
    fe_valid1 = FrameEvidence(frame_index=1, visual_event="Valid event", confidence=0.8)
    assert fe_valid1.is_thin() is False

    # 4. visual_events list present, visual_event empty, high confidence -> is_thin() is False
    fe_valid2 = FrameEvidence(
        frame_index=1, visual_event="", visual_events=["Event 1"], confidence=0.7
    )
    assert fe_valid2.is_thin() is False

    # 5. Whitespace-only visual_event and empty visual_events -> is_thin() is True
    fe_spaces = FrameEvidence(frame_index=1, visual_event="   ", confidence=0.9)
    assert fe_spaces.is_thin() is True

    # 6. Low confidence (<0.35) -> is_thin() is True
    fe_low_conf = FrameEvidence(frame_index=1, visual_event="Valid event", confidence=0.34)
    assert fe_low_conf.is_thin() is True

    # QCReport empty defaults
    report = QCReport()
    assert report.status == "pass"
    assert report.issues == []
    assert report.repair_instructions == {}
    assert report.dimension_scores == {}


# ── 6. MASSIVE PAYLOAD STRESS TEST (1000 ITEMS) ──────────────────────────────


def test_massive_payload_stress_1000_items():
    """Stress test FrameEvidence, Memories, and NarrationGraphState with 1000 items.

    Ensures sub-second execution, no recursion limits, and tight memory bounding.
    """
    start_time = time.perf_counter()

    num_items = 1000
    evidences: dict[int, FrameEvidence] = {}
    plan_guidances: dict[int, PlanGuidance] = {}
    images_paths: dict[int, str] = {}
    frame_ids = list(range(1, num_items + 1))

    for i in frame_ids:
        images_paths[i] = f"/storage/chapter_01/frame_{i:04d}.jpg"
        evidences[i] = FrameEvidence(
            frame_index=i,
            frame_type="action" if i % 2 == 0 else "dialogue",
            visual_event=f"Nhân vật A thực hiện hành động tại frame {i}",
            location=f"Khu vực {i % 10}",
            characters=[{"name": f"Character_{j}", "confidence": 0.9} for j in range(i % 5 + 1)],
            visual_events=[f"Sự kiện phụ 1 của frame {i}", f"Sự kiện phụ 2 của frame {i}"],
            dialogue_ocr=[f"Lời thoại {k} tại frame {i}" for k in range(i % 3 + 1)],
            importance=0.5 + (i % 50) / 100.0,
            confidence=0.85,
            director_plan=DirectorPlan(
                story_function="buildup",
                must_mention=[f"Char_{i}"],
                must_keep_ocr=[f"OCR_{i}"],
            ),
        )
        plan_guidances[i] = PlanGuidance(
            scene_goal=f"Mục tiêu phân cảnh tại frame {i}",
            narrative_hook=f"Điểm nhấn kịch tính {i}",
            key_events=[f"Event {i}.1", f"Event {i}.2"],
            epistemic_tags={
                f"Fact at {i}": EpistemicStatus.FACT,
                f"Inference at {i}": EpistemicStatus.INFERENCE,
            },
        )

    # Construct large NarrationGraphState
    state = create_initial_state(
        current_frame_ids=frame_ids,
        images_paths=images_paths,
        unlocked_characters={f"Character_{i}" for i in range(100)},
        chapter_index=1,
        story_id="stress_test_story_1000",
        job_id="stress_job_1000",
        lookahead_evidences=evidences,
        plan_guidance=plan_guidances,
    )
    state["evidences"] = evidences

    setup_duration = time.perf_counter() - start_time
    assert setup_duration < 1.0, f"Setup 1000 items took {setup_duration:.3f}s (expected < 1.0s)"

    # Test deepcopy of 1000 items
    copy_start = time.perf_counter()
    state_copy = copy.deepcopy(state)
    copy_duration = time.perf_counter() - copy_start
    assert copy_duration < 1.5, f"Deepcopy 1000 items took {copy_duration:.3f}s (expected < 1.5s)"
    assert len(state_copy["evidences"]) == 1000
    assert len(state_copy["current_frame_ids"]) == 1000

    # Test JSON serialization of 1000 items
    json_start = time.perf_counter()
    json_str = json.dumps(state, cls=CustomJSONEncoder)
    json_duration = time.perf_counter() - json_start
    assert (
        json_duration < 1.5
    ), f"JSON encoding 1000 items took {json_duration:.3f}s (expected < 1.5s)"
    assert len(json_str) > 100_000

    # Test JSON deserialization of 1000 items
    parse_start = time.perf_counter()
    parsed = json.loads(json_str)
    parse_duration = time.perf_counter() - parse_start
    assert (
        parse_duration < 1.0
    ), f"JSON parsing 1000 items took {parse_duration:.3f}s (expected < 1.0s)"
    assert len(parsed["evidences"]) == 1000


# ── 7. SLOTS AND INHERITANCE INVARIANTS ──────────────────────────────────────


def test_slots_and_backward_compatibility_invariants():
    """Verify slots enforcement on lightweight dataclasses and backward compatibility aliases."""
    # Evidence is an alias for FrameEvidence
    assert Evidence is FrameEvidence

    # Slots classes prevent arbitrary attribute pollution
    frame_ref = FrameRef(index=1, image_path="p.png")
    with pytest.raises(AttributeError):
        frame_ref.arbitrary_attr = "not_allowed"  # type: ignore

    director_plan = DirectorPlan(story_function="climax")
    with pytest.raises(AttributeError):
        director_plan.arbitrary_attr = "not_allowed"  # type: ignore

    char_entry = CharacterBibleEntry(character_id="c1", display_name="Hero")
    with pytest.raises(AttributeError):
        char_entry.arbitrary_attr = "not_allowed"  # type: ignore

    writer_out = WriterOutput(tts_script="Script")
    with pytest.raises(AttributeError):
        writer_out.arbitrary_attr = "not_allowed"  # type: ignore

    repair_out = RepairOutput(repaired_scripts={1: "Repaired"})
    with pytest.raises(AttributeError):
        repair_out.arbitrary_attr = "not_allowed"  # type: ignore


def test_dynamic_reexport_in_models():
    """Verify __getattr__ dynamic re-export in app_backend.narration.models."""
    import app_backend.narration.models as models_mod

    # Access lazy attributes
    state_cls = getattr(models_mod, "NarrationGraphState")
    factory_fn = getattr(models_mod, "create_initial_state")

    assert state_cls is NarrationGraphState
    assert factory_fn is create_initial_state

    # Access nonexistent attribute
    with pytest.raises(AttributeError):
        getattr(models_mod, "NonExistentModel12345")
