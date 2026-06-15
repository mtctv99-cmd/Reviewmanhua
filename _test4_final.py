"""Run pipeline on test4.mk first 2 frames for Narration Box fix validation."""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

import asyncio
from pathlib import Path
from app_backend.services.service_container import ServiceContainer
from app_backend.core.settings import Settings

async def run_pipeline():
    project_path = r"C:\Users\MaiThanhChu\Downloads\test4.mk"
    print(f"Loading project: {project_path}")
    
    container = ServiceContainer.get_instance()
    project_service = container.project_service
    project_service.open_project(project_path)
    
    frames = project_service.list_frames()
    print(f"Project has {len(frames)} frames. Running first 2 frames...")
    
    # Force critic rounds=1 for quick test
    ai = Settings.load_ai_settings()
    v3 = ai.get("narration_engine_v3", {})
    v3["critic_rounds"] = 1
    
    from app_backend.narration.engine_builder import build_agent
    agent = build_agent(
        project_service=project_service,
        event_hub=container.narration_pipeline_service._event_hub,
        project_dir=Path(Settings.resolve_ai_runtime().get("workspace_root", "."))
    )
    agent._cfg.max_critic_rounds = 1
    
    frame_refs = [
        {"index": i, "image": str(project_service.get_frame(i)["image"])} 
        for i in range(2)
    ]
    from app_backend.narration.models import FrameRef
    refs = [FrameRef(index=f["index"], image_path=f["image"]) for f in frame_refs]
    
    print("Starting agent...")
    results = await agent.run(refs)
    
    print("\n=== VERIFY NARRATION BOX HANDLING ===")
    for r in results:
        print(f"Frame {r.frame_index}: {r.narration_text}")

asyncio.run(run_pipeline())
