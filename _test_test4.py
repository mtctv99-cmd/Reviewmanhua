"""Test pipeline v3 on test4.mk project."""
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

PROJECT = r"C:\Users\MaiThanhChu\Downloads\test4.mk"

async def run():
    with open(PROJECT, 'r', encoding='utf-8') as f:
        d = json.load(f)
    data = d.get('data', [])
    frames_all = data[:20]
    frames = [FrameRef(index=i, image_path=item[0]) for i, item in enumerate(frames_all)]

    router = build_chat_router(project_dir=Path(PROJECT).resolve().parent)
    ai_settings = Settings.load_ai_settings()
    profiles = resolve_call_profiles(ai_settings)
    bible = CharacterBible()

    class Svc:
        def __init__(self):
            self.manager = type('m',(),{'file_path':PROJECT,'get_story_context':lambda s:{'story_id':'t'}})()
    class StSvc:
        @staticmethod
        def get_story_context_cache(sid): return None
        @staticmethod
        def save_story_context_cache(*a): pass

    pipe = NarrationPipeline(router=router, profiles=profiles, character_bible=bible,
        project_service=Svc(), story_context_service=StSvc())
    results = await pipe.run(frames, force=True, start_frame_index=0)

    for i in [6,7,8,10,11,12,14,15,16]:
        r = results[i]
        print(f'F{i:02d}: {r.narration_text[:200]}')

    print()
    print('=== BIBLE STATE ===')
    for e in bible.all_entries():
        status = '✓' if e.unlocked else '✗'
        print(f'  {status} {e.canonical_name} | age={e.age_group} ref={e.age_group_ref} | last_seen={e.last_seen_frame}')

asyncio.run(run())
