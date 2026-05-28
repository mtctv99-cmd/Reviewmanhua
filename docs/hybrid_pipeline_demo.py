"""Demo script for Hybrid Pipeline System.

This script demonstrates how to use the Hybrid Pipeline for fast batch text generation.
"""
import asyncio
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app_backend.services.hybrid_pipeline import (
    HybridPipelineEngine,
    HybridPipelineConfig,
)
from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient


async def demo_hybrid_pipeline():
    """Run a demo of the hybrid pipeline with mock data."""
    print("=== Hybrid Pipeline Demo ===")
    print()
    
    # 1. Setup AI client
    print("1. Setting up AI client...")
    client = OpenAICompatibleClient(
        base_url="http://localhost:11434/v1",  # Example: Ollama
        api_key="dummy",
        transport_profile="auto",
    )
    
    # 2. Configure pipeline
    print("2. Configuring pipeline...")
    config = HybridPipelineConfig(
        batch_size=8,
        enable_batch_writer=True,
        enable_post_processing=True,
        enable_validation=True,
        max_repair_attempts=1,
        parallel_vision_batches=3,
        model="llama3.2-vision",
        temperature=0.7,
    )
    
    # 3. Create engine
    print("3. Creating pipeline engine...")
    engine = HybridPipelineEngine(
        vision_adapter=client,
        ai_client=client,
        config=config,
    )
    
    # 4. Prepare mock frames
    print("4. Preparing mock frames...")
    frames = []
    for i in range(24):  # 24 frames = 3 batches
        frames.append({
            "frame_index": i,
            "media_path": f"path/to/frame_{i:03d}.jpg",
            "image_hash": f"hash_{i}",
        })
    
    # 5. Prepare story context
    story_context = {
        "title": "Demo Story",
        "genre": "action",
        "voice_style": "văn nói tiếng Việt, ngắn gọn, mượt mà",
        "characters": [
            {
                "canonical_name": "Nhân vật A",
                "aliases": ["A", "Nhân vật A"],
                "role": "protagonist",
                "appearance_summary": "Cao, mạnh mẽ",
                "speech_style": "Quyết đoán, tự tin",
            },
        ],
        "character_mapping": {
            "A": "Nhân vật A",
            "nhan vat a": "Nhân vật A",
        },
    }
    
    # 6. Progress callback
    def on_progress(phase: str, progress: int, detail: dict) -> None:
        print(f"  [{progress:3d}%] {phase}: {detail.get(\'message\', \'\')}")
    
    # 7. Run pipeline
    print("5. Running pipeline...")
    print()
    result = await engine.process_frames(
        frames=frames,
        story_context=story_context,
        on_progress=on_progress,
        cancel_check=lambda: False,
    )
    
    # 8. Display results
    print()
    print("=== Results ===")
    print(f"Success: {result.success}")
    print(f"Total frames: {result.total_frames}")
    print(f"Passed: {result.passed_frames}")
    print(f"Failed: {result.failed_frames}")
    print(f"Repaired: {result.repaired_frames}")
    print(f"Total time: {result.total_time_ms:.0f}ms")
    print()
    print("Stage times:")
    for stage, time_ms in result.stage_times.items():
        print(f"  {stage}: {time_ms:.0f}ms")
    print()
    
    # 9. Show sample outputs
    print("Sample outputs:")
    for i, frame_output in enumerate(result.frames[:3]):
        print(f"\nFrame {frame_output.frame_index}:")
        print(f"  Text: {frame_output.narration[:100]}...")
        print(f"  Passed: {frame_output.validation_passed}")
        if frame_output.validation_issues:
            print(f"  Issues: {frame_output.validation_issues}")


if __name__ == "__main__":
    asyncio.run(demo_hybrid_pipeline())
