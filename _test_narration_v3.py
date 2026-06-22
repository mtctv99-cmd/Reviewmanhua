"""Test pipeline v3 trên 15 frames thực — đánh giá narration output."""

import sys, json, asyncio, logging
sys.path.insert(0, '.')

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger("TestV3")
logger.setLevel(logging.INFO)

from app_backend.narration.pipeline import NarrationPipeline
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import FrameRef
from app_backend.narration.engine_builder import build_chat_router
from app_backend.core.settings import Settings
from app_backend.narration.ai.settings_resolver import resolve_call_profiles
from pathlib import Path


PROJECT = r"D:\OneDrive - MSFT\1. Manhwa\Luân Hồi Của Bất Tử Vương\project\1-50part1.mk"
NUM_FRAMES = 15


async def run_test():
    with open(PROJECT, 'r', encoding='utf-8') as f:
        d = json.load(f)

    data = d.get('data', [])
    frames_data = data[:NUM_FRAMES]
    frames = [
        FrameRef(index=i, image_path=item[0] if len(item) > 0 else "")
        for i, item in enumerate(frames_data)
    ]

    project_dir = Path(PROJECT).resolve().parent

    router = build_chat_router(project_dir=project_dir)
    logger.info("Backends: %s", router.available_backends())

    ai_settings = Settings.load_ai_settings()
    profiles = resolve_call_profiles(ai_settings)
    logger.info("Profiles: %s", {k: (v.model or '<default>') for k, v in profiles.items()})

    bible = CharacterBible()

    class MockProjectManager:
        def __init__(self, fp):
            self.file_path = fp
        def get_story_context(self):
            return {"story_id": "test_v3"}

    class MockProjectService:
        def __init__(self, fp):
            self.manager = MockProjectManager(fp)
        def list_frames(self):
            return [{"index": i, "image": d[i][0]} for i in range(len(d))]

    class MockStoryService:
        def get_story_context_cache(self, sid):
            return None
        def save_story_context_cache(self, *args):
            pass

    pipeline = NarrationPipeline(
        router=router,
        profiles=profiles,
        character_bible=bible,
        project_service=MockProjectService(PROJECT),
        story_context_service=MockStoryService()
    )

    logger.info("Running pipeline on %d frames...", NUM_FRAMES)
    results = await pipeline.run(frames, force=True, start_frame_index=0)

    # ── Output ─────────────────────────────────────────────────────
    print("\n" + "=" * 80)
    print(f"PIPELINE v3 RESULTS — {NUM_FRAMES} FRAMES")
    print("=" * 80)

    cjk_leaks = 0
    empty_narrations = 0
    markers_found = 0
    pronoun_he = 0
    named_chars = set()

    for r in results:
        narr = r.narration_text or ""
        visual = r.visual_event or ""
        chars = r.characters_visible or []

        # Quality checks
        if not narr.strip():
            empty_narrations += 1
        if any("一" <= c <= "鿿" for c in narr):
            cjk_leaks += 1
        if any(m in narr for m in ["[Lời dẫn]", "[Âm thanh]", "[Hệ thống]"]):
            markers_found += 1
        for w in ["hắn ", "gã ", "cô ta "]:
            if w in narr.lower():
                pronoun_he += 1
        named_chars.update(chars)

        print(f"\n── F{r.frame_index:03d} ──")
        print(f"  Chars: {chars if chars else '(none)'}")
        print(f"  Narr: {narr[:200] if narr else '(empty)'}")

    print("\n" + "=" * 80)
    print("QUALITY SUMMARY")
    print("=" * 80)
    print(f"  Total frames: {len(results)}")
    print(f"  Empty narration: {empty_narrations}")
    print(f"  CJK leaks: {cjk_leaks}")
    print(f"  [Lời dẫn/Âm thanh/Hệ thống] markers: {markers_found}")
    print(f"  Generic pronouns (hắn/gã/cô ta): {pronoun_he}")
    print(f"  Characters tracked: {named_chars}")

    # ── Bible state ──────────────────────────────────────────────────
    print("\n" + "=" * 80)
    print("CHARACTER BIBLE STATE")
    print("=" * 80)
    for entry in bible.all_entries():
        status = "✓" if entry.unlocked else "✗"
        print(f"  {status} {entry.canonical_name} | age={entry.age_group} ref={entry.age_group_ref}")
        print(f"     descriptors={entry.visual_descriptors[:3]}")
        if entry.unlocked:
            print(f"     unlocked_frame={entry.unlock_frame} last_seen={entry.last_seen_frame}")
        else:
            print(f"     last_seen={entry.last_seen_frame}")

    print("\n" + "=" * 80 + "\n")


if __name__ == "__main__":
    asyncio.run(run_test())
