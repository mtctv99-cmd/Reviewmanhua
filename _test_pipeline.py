import sys
import json
import asyncio
import logging

# Ensure logging is shown
logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s: %(message)s")
logger = logging.getLogger("TestRun")

sys.path.insert(0, '.')
from app_backend.narration.pipeline import NarrationPipeline
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.models import FrameRef

# Mock classes to run without full app context
class MockAdapter:
    def complete(self, *args, **kwargs):
        pass

class MockRouter:
    def __init__(self):
        # We'll just use the real router if possible, but let's connect to the local server
        pass

async def run_test():
    project_path = r"D:\OneDrive - MSFT\1. Manhwa\Luân Hồi Của Bất Tử Vương\project\1-50part1.mk"
    
    with open(project_path, 'r', encoding='utf-8') as f:
        d = json.load(f)
    
    data = d.get('data', [])
    frames = [
        FrameRef(index=i, image_path=item[0] if len(item) > 0 else "")
        for i, item in enumerate(data[:5])
    ]
    
    # We need to initialize the router and profiles
    from app_backend.core.settings_ai import load_ai_settings
    from app_backend.narration.ai.settings_resolver import resolve_call_profiles
    from app_backend.narration.ai.chat_adapters import ProviderChatAdapter, CopilotChatAdapter
    from app_backend.narration.ai.router import ChatRouter
    
    settings = load_ai_settings()
    profiles = resolve_call_profiles(settings)
    
    adapters = {}
    
    base_url = settings.get('base_url', 'http://127.0.0.1:20128/v1')
    api_key = settings.get('api_key', 'sk-xxx')
    
    provider_adapter = ProviderChatAdapter()
    provider_adapter.configure(base_url=base_url, api_key=api_key)
    adapters["provider"] = provider_adapter
    
    router = ChatRouter(adapters)
    bible = CharacterBible()
    
    class MockProjectManager:
        def __init__(self, fp):
            self.file_path = fp
        def get_story_context(self):
            return {"story_id": "test_story_1"}
            
    class MockProjectService:
        def __init__(self, fp):
            self.manager = MockProjectManager(fp)
            
    class MockStoryService:
        def get_story_context_cache(self, sid):
            return None
        def save_story_context_cache(self, *args):
            pass

    pipeline = NarrationPipeline(
        router=router,
        profiles=profiles,
        character_bible=bible,
        project_service=MockProjectService(project_path),
        story_context_service=MockStoryService()
    )
    
    logger.info("Starting pipeline on first 5 frames...")
    results = await pipeline.run(frames, force=True, start_frame_index=0)
    
    print("\n" + "="*50)
    for r in results:
        print(f"\n[FRAME {r.frame_index}]")
        print(f"Visual: {r.visual_event}")
        print(f"Narration: {r.narration_text}")
        
    print("="*50 + "\n")

if __name__ == "__main__":
    asyncio.run(run_test())
