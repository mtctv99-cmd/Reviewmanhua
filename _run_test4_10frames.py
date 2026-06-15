"""Run pipeline on test4.mk with 10 frames to verify multi-upload."""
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
    print(f"Project has {len(frames)} frames. Running first 10 frames...")
    
    # We will build agent manually to run it on 10 frames
    from app_backend.narration.engine_builder import build_agent
    pipeline_svc = container.narration_pipeline_service
    agent = build_agent(
        project_service=project_service,
        event_hub=pipeline_svc._event_hub,
        project_dir=pipeline_svc._get_project_dir()
    )
    
    # Use to_frame_refs
    frame_refs = pipeline_svc._to_frame_refs(frames[:10])
    
    def on_frame_done(res):
        print(f"\n[FRAME {res.frame_index} COMPLETED] Score: {res.critic_score}")
        print(f"  Visual: {res.visual_event}")
        print(f"  Narr: {res.narration_text}")
    
    print("\nStarting agent (Watch out for 'Preload visual' progress)...")
    results = await agent.run(
        frame_refs,
        on_frame=on_frame_done,
        on_progress=lambda msg, pct, det=None: print(f"  Progress: {pct}% - {msg}")
    )
    
    print("\n=== FINISHED ===")
    print(f"Total processed: {len(results)}")

asyncio.run(run_pipeline())
