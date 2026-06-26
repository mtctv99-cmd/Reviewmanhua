"""Unit tests cho Story Brain models + packer + loader (sau khi bỏ L1)."""

from app_backend.story_brain import loader, packer
from app_backend.story_brain.models import (
    BrainSeed,
    ChapterArc,
    CharacterCard,
    ContextPack,
)

# --------------------------- models ---------------------------


def test_context_pack_empty():
    p = ContextPack.empty("s1")
    assert p.is_empty()
    assert p.story_id == "s1"


def test_character_card_display_short():
    c = CharacterCard(character_id="c1", canonical_name="A", role="boss", appearance="cao")
    assert c.display_short() == "A | boss | cao"


def test_chapter_arc_display_short():
    a = ChapterArc(chapter_index=3, title="X", arc_label="war")
    assert a.display_short() == "Chap 3 — X [war]"


# --------------------------- packer ---------------------------


def _full_pack():
    c = CharacterCard(
        character_id="c1",
        canonical_name="Nam",
        role="chính",
        appearance="cao",
        speech_style="trầm",
        catchphrase="auto win",
    )
    arc = ChapterArc(chapter_index=1, beats=["HOOK: a", "END: b"], emotional_arc="x→y")
    return ContextPack(
        story_id="s1",
        active_characters=(c,),
        chapter_summaries=(arc,),
        rag_block="=== RAG ===\n- fact",
    )


def test_packer_empty_pack_returns_empty():
    p = ContextPack.empty("s1")
    assert packer.for_writer(p) == ""
    assert packer.for_vision(p) == ""
    assert packer.for_critic(p) == ""
    assert packer.for_scene_planner(p) == ""


def test_packer_for_writer_has_chars_chapter_rag():
    out = packer.for_writer(_full_pack())
    assert "Nam" in out
    assert "HOOK: a" in out
    assert "RAG" in out
    assert "auto win" in out


def test_packer_for_vision_only_chars():
    out = packer.for_vision(_full_pack())
    assert "Nam" in out
    assert "HOOK: a" not in out  # vision không cần chap
    assert "fact" not in out  # vision không cần RAG


def test_packer_for_critic_has_rag_no_chapter():
    out = packer.for_critic(_full_pack())
    assert "fact" in out
    assert "Nam" in out
    assert "HOOK: a" not in out


def test_packer_for_scene_planner_only_chapter():
    out = packer.for_scene_planner(_full_pack())
    assert "HOOK: a" in out
    assert "fact" not in out


# --------------------------- loader ---------------------------


class _FakeStory:
    def __init__(self, name):
        self.story_name = name
        self.style_profile = "{}"


class _FakeAdapter:
    def __init__(self, story, chars=None, chaps=None):
        self._story = story
        self._chars = chars or []
        self._chaps = chaps or []

    def get_story(self, story_id):
        return self._story

    def get_characters(self, story_id):
        return self._chars

    def get_chapters(self, story_id):
        return self._chaps


class _FakeService:
    def __init__(self, adapter):
        self.adapter = adapter


def test_loader_empty_story_id():
    seed = loader.load_seed("", _FakeService(_FakeAdapter(None)))
    assert seed.story_id == ""
    pack = loader.build_pack(seed)
    assert pack.is_empty()


def test_loader_builds_pack_with_chars():
    class _Char:
        def __init__(self, cid, name):
            self.character_id = cid
            self.canonical_name = name
            self.aliases = []
            self.role = ""
            self.appearance_summary = ""
            self.speech_style = ""
            self.relationship_notes = ""
            self.status_notes = ""
            self.confidence = 1.0

    chars = [_Char("c1", "A"), _Char("c2", "B")]
    svc = _FakeService(_FakeAdapter(_FakeStory("Bộ B"), chars=chars))
    pack = loader.load_context_pack("s9", svc, rag_block="=== RAG ===\n- z")
    names = {c.canonical_name for c in pack.active_characters}
    assert names == {"A", "B"}
    assert pack.rag_block == "=== RAG ===\n- z"


def test_loader_filters_active_characters():
    class _Char:
        def __init__(self, cid, name):
            self.character_id = cid
            self.canonical_name = name
            self.aliases = []
            self.role = ""
            self.appearance_summary = ""
            self.speech_style = ""
            self.relationship_notes = ""
            self.status_notes = ""
            self.confidence = 1.0

    chars = [_Char("c1", "A"), _Char("c2", "B"), _Char("c3", "C")]
    svc = _FakeService(_FakeAdapter(_FakeStory("Bộ C"), chars=chars))
    pack = loader.load_context_pack("s1", svc, active_char_ids=["c1", "c3"])
    names = {c.canonical_name for c in pack.active_characters}
    assert names == {"A", "C"}
