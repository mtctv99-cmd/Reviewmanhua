"""Stage 4b tests: CharacterTool per-frame naming locks."""

from app_backend.narration.models import Evidence, Scene
from app_backend.narration.tools.character_tool import CharacterTool


def _scene(indices):
    return Scene(scene_id="s0", frame_indices=list(indices))


def _ev(index, *, visible=None, ocr_typed=None, ocr_blocks=None):
    return Evidence(
        frame_index=index,
        visual_event="x",
        characters_visible=visible or [],
        ocr_typed=ocr_typed or [],
        ocr_blocks=ocr_blocks or [],
    )


def _registry():
    return {
        "c1": {
            "display_name": "Lâm Phong",
            "character_reference_lock": "Lâm Phong",
            "usage_rule": "can_name",
            "visual_descriptors": ["áo trắng"],
            "relationships": {"aliases": "Tiểu Phong"},
        },
        "c2": {
            "display_name": "Hắc Sát",
            "character_reference_lock": "kẻ áo đen",
            "usage_rule": "describe_only",
            "visual_descriptors": ["áo đen"],
            "relationships": {},
        },
        "c3": {
            "display_name": "Trưởng lão",
            "character_reference_lock": "vị trưởng lão",
            "usage_rule": "neutral_ref",
            "visual_descriptors": ["râu bạc"],
            "relationships": {},
        },
    }


def _resolve(evs, registry=None):
    return CharacterTool().resolve(
        _scene([e.frame_index for e in evs]), evs, registry or _registry()
    )


def test_can_name_character_allowed():
    locks = _resolve([_ev(0, visible=["c1"])])
    assert "Lâm Phong" in locks[0].allowed_names
    assert locks[0].usage_rule == "can_name"


def test_describe_only_not_visible_is_forbidden():
    # c2 (describe_only) is NOT visible in this frame -> its names forbidden.
    locks = _resolve([_ev(0, visible=["c1"])])
    assert "Hắc Sát" in locks[0].forbidden_names
    assert "kẻ áo đen" in locks[0].forbidden_names


def test_describe_only_visible_not_forbidden_but_not_named():
    locks = _resolve([_ev(0, visible=["c2"])])
    # Dù visible nhưng describe_only vẫn luôn luôn bị cấm gọi tên trong mọi trường hợp 
    # để tránh rò rỉ tên từ RAG/context.
    assert "Hắc Sát" in locks[0].forbidden_names
    # ...và describe_only thì không bao giờ name-able.
    assert "Hắc Sát" not in locks[0].allowed_names
    assert locks[0].usage_rule == "describe_only"


def test_unknown_id_yields_no_allowed_name():
    locks = _resolve([_ev(0, visible=["ghost"])])
    assert locks[0].allowed_names == []
    # neutral_ref default when nothing strong matched.
    assert locks[0].usage_rule == "neutral_ref"


def test_ocr_name_match_promotes_can_name():
    ev = _ev(
        0, ocr_typed=[{"text": "Lâm Phong, ngươi tới rồi", "type": "dialogue", "speaker_id": ""}]
    )
    locks = _resolve([ev])
    assert "Lâm Phong" in locks[0].allowed_names


def test_ocr_alias_match():
    ev = _ev(0, ocr_typed=[{"text": "Tiểu Phong đâu rồi", "type": "dialogue", "speaker_id": ""}])
    locks = _resolve([ev])
    assert "Lâm Phong" in locks[0].allowed_names


def test_speaker_ref_single_speaker():
    ev = _ev(
        0,
        visible=["c1"],
        ocr_typed=[
            {"text": "Ta tới đây", "type": "dialogue", "speaker_id": "c1"},
        ],
    )
    locks = _resolve([ev])
    assert locks[0].speaker_ref == "Lâm Phong"


def test_speaker_ref_empty_when_multiple_speakers():
    ev = _ev(
        0,
        ocr_typed=[
            {"text": "A", "type": "dialogue", "speaker_id": "c1"},
            {"text": "B", "type": "dialogue", "speaker_id": "c3"},
        ],
    )
    locks = _resolve([ev])
    assert locks[0].speaker_ref == ""


def test_neutral_ref_speaker_uses_lock_not_name():
    ev = _ev(
        0,
        visible=["c3"],
        ocr_typed=[
            {"text": "Hừm", "type": "dialogue", "speaker_id": "c3"},
        ],
    )
    locks = _resolve([ev])
    # neutral_ref: speaker_ref is the lock, not a free name.
    assert locks[0].speaker_ref == "vị trưởng lão"


def test_strongest_rule_wins_with_mixed_visible():
    ev = _ev(0, visible=["c2", "c1"])  # describe_only + can_name
    locks = _resolve([ev])
    assert locks[0].usage_rule == "can_name"


def test_one_locks_per_frame():
    evs = [_ev(0, visible=["c1"]), _ev(1, visible=["c2"]), _ev(2, visible=[])]
    locks = _resolve(evs)
    assert set(locks.keys()) == {0, 1, 2}


def test_empty_registry_safe():
    locks = CharacterTool().resolve(_scene([0]), [_ev(0, visible=["c1"])], {})
    assert locks[0].allowed_names == []
    assert locks[0].forbidden_names == []


def test_none_registry_safe():
    locks = CharacterTool().resolve(_scene([0]), [_ev(0, visible=["c1"])], None)
    assert locks[0].allowed_names == []


def test_speaker_ref_uses_vision_ref_when_no_registry_match():
    ev = _ev(
        0,
        ocr_typed=[
            {"text": "Ta", "type": "dialogue", "speaker_id": "", "speaker_ref": "ông lão"},
        ],
    )
    locks = _resolve([ev])
    assert locks[0].speaker_ref == "ông lão"


def test_speaker_ref_prefers_registry_over_vision_ref():
    ev = _ev(
        0,
        visible=["c1"],
        ocr_typed=[
            {"text": "Ta", "type": "dialogue", "speaker_id": "c1", "speaker_ref": "thanh niên"},
        ],
    )
    locks = _resolve([ev])
    assert locks[0].speaker_ref == "Lâm Phong"


def test_speaker_ref_empty_when_no_info():
    ev = _ev(0, ocr_typed=[])
    locks = _resolve([ev])
    assert locks[0].speaker_ref == ""
