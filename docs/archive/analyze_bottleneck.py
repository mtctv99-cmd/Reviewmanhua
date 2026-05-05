"""
Detailed pipeline bottleneck analysis
Measure timing for each step to find where the slowdown is
"""
import asyncio
import time
import json
from pathlib import Path
import sys

project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))


class TimingAnalyzer:
    """Track detailed timing for each operation"""

    def __init__(self):
        self.timings = {}
        self.start_times = {}

    def start(self, operation: str):
        """Start timing an operation"""
        self.start_times[operation] = time.time()

    def end(self, operation: str):
        """End timing and record duration"""
        if operation in self.start_times:
            duration = time.time() - self.start_times[operation]
            self.timings[operation] = duration
            del self.start_times[operation]
            return duration
        return 0

    def report(self):
        """Print timing report"""
        print("\n" + "=" * 70)
        print("DETAILED TIMING ANALYSIS")
        print("=" * 70)

        total = sum(self.timings.values())

        # Sort by duration (slowest first)
        sorted_timings = sorted(self.timings.items(), key=lambda x: x[1], reverse=True)

        for operation, duration in sorted_timings:
            percent = (duration / total * 100) if total > 0 else 0
            print(f"{operation:50s} {duration:8.2f}s ({percent:5.1f}%)")

        print("-" * 70)
        print(f"{'TOTAL':50s} {total:8.2f}s")
        print("=" * 70)


async def analyze_single_frame():
    """Analyze timing for processing a single frame"""

    print("=" * 70)
    print("SINGLE FRAME BOTTLENECK ANALYSIS")
    print("=" * 70)
    print(f"Start time: {time.strftime('%H:%M:%S')}\n")

    timer = TimingAnalyzer()

    try:
        from app_backend.core.project_manager import ProjectManager
        from app_backend.services.story_agent_runtime import StoryAgentRuntime
        from app_backend.core.settings import Settings

        # Load project
        timer.start("project_load")
        project_manager = ProjectManager()
        project_manager.load_project(project_manager.project_path)
        project_data = project_manager.get_project_data()
        timer.end("project_load")

        if not project_data:
            print("[ERROR] No project data")
            return

        print(f"[OK] Project loaded: {len(project_data)} frames")

        # Get first frame
        test_frame = project_data[0]
        print(f"[OK] Testing frame 0: {test_frame.get('image_path', 'N/A')}\n")

        # Initialize runtime
        timer.start("runtime_init")
        runtime = StoryAgentRuntime(
            project_manager=project_manager,
            state_manager=None,
        )
        timer.end("runtime_init")

        # Test vision phase
        print("\n[PHASE] Vision Analysis")
        print("-" * 70)

        timer.start("vision_total")

        # Prepare frame data
        timer.start("vision_prepare")
        frame_data = {
            'frame_index': 0,
            'image_path': test_frame.get('image_path'),
            'story_name': project_manager.project_name,
            'total_frames': len(project_data),
        }
        timer.end("vision_prepare")

        # Run vision analysis
        timer.start("vision_api_call")
        try:
            vision_result = await runtime._process_single_vision_frame(
                frame_data=frame_data,
                story_runtime={
                    'story_id': project_manager.project_id,
                    'story_name': project_manager.project_name,
                },
                registry={},
                working_state={},
            )
            timer.end("vision_api_call")
            print(f"[OK] Vision completed")
        except Exception as e:
            timer.end("vision_api_call")
            print(f"[ERROR] Vision failed: {e}")
            vision_result = None

        timer.end("vision_total")

        # Test writer phase
        if vision_result:
            print("\n[PHASE] Writer (Narration)")
            print("-" * 70)

            timer.start("writer_total")

            # Prepare writer data
            timer.start("writer_prepare")
            writer_frame = {
                'frame_index': 0,
                'page_visual_reading': vision_result.get('page_visual_reading', {}),
                'classified_text_blocks': vision_result.get('classified_text_blocks', []),
            }
            timer.end("writer_prepare")

            # Build context
            timer.start("writer_context")
            identity_sheet = runtime._build_identity_sheet({}, {})
            chapter_outline = runtime._build_chapter_outline([vision_result])
            chapter_reference_lock = runtime._build_chapter_reference_lock([vision_result], {})
            timer.end("writer_context")

            # Retrieve memory
            timer.start("writer_memory")
            chapter_rag = runtime._retrieve_memory(
                story_id=project_manager.project_id,
                query_text="",
                include_frame_vision=True,
            ) if project_manager.project_id else []
            timer.end("writer_memory")

            # Run writer
            timer.start("writer_api_call")
            try:
                writer_result = runtime._run_batch_narration_writer(
                    frames_data=[writer_frame],
                    chapter_rag=chapter_rag,
                    chapter_outline=chapter_outline,
                    chapter_reference_lock=chapter_reference_lock,
                    batch_size=1,
                    story_name=project_manager.project_name,
                    story_context={},
                    project_context={},
                    identity_sheet=identity_sheet,
                    working_state={},
                )
                timer.end("writer_api_call")
                print(f"[OK] Writer completed")
            except Exception as e:
                timer.end("writer_api_call")
                print(f"[ERROR] Writer failed: {e}")

            timer.end("writer_total")

        # Test zoom phase
        print("\n[PHASE] Zoom Detection")
        print("-" * 70)

        timer.start("zoom_total")

        timer.start("zoom_api_call")
        try:
            zoom_result = await runtime._process_single_zoom_frame(
                frame_data=frame_data,
                story_runtime={
                    'story_id': project_manager.project_id,
                    'story_name': project_manager.project_name,
                },
                registry={},
                working_state={},
            )
            timer.end("zoom_api_call")
            print(f"[OK] Zoom completed")
        except Exception as e:
            timer.end("zoom_api_call")
            print(f"[ERROR] Zoom failed: {e}")

        timer.end("zoom_total")

        # Test TTS phase
        print("\n[PHASE] TTS Generation")
        print("-" * 70)

        timer.start("tts_total")

        timer.start("tts_api_call")
        try:
            # TTS needs narration text
            tts_frame = {
                'frame_index': 0,
                'narration_text': 'Test narration for TTS',
            }
            tts_result = await runtime._process_single_tts_frame(
                frame_data=tts_frame,
                story_runtime={
                    'story_id': project_manager.project_id,
                    'story_name': project_manager.project_name,
                },
                registry={},
                working_state={},
            )
            timer.end("tts_api_call")
            print(f"[OK] TTS completed")
        except Exception as e:
            timer.end("tts_api_call")
            print(f"[ERROR] TTS failed: {e}")

        timer.end("tts_total")

        # Print detailed report
        timer.report()

        # Identify bottlenecks
        print("\n" + "=" * 70)
        print("BOTTLENECK ANALYSIS")
        print("=" * 70)

        vision_time = timer.timings.get('vision_api_call', 0)
        writer_time = timer.timings.get('writer_api_call', 0)
        zoom_time = timer.timings.get('zoom_api_call', 0)
        tts_time = timer.timings.get('tts_api_call', 0)

        total_api_time = vision_time + writer_time + zoom_time + tts_time

        print(f"\nAPI Call Times (actual model inference):")
        print(f"  Vision:  {vision_time:6.2f}s")
        print(f"  Writer:  {writer_time:6.2f}s")
        print(f"  Zoom:    {zoom_time:6.2f}s")
        print(f"  TTS:     {tts_time:6.2f}s")
        print(f"  Total:   {total_api_time:6.2f}s")

        print(f"\nOverhead Times:")
        overhead = sum(timer.timings.values()) - total_api_time
        print(f"  Total overhead: {overhead:6.2f}s")

        # Find slowest operation
        slowest = max(timer.timings.items(), key=lambda x: x[1])
        print(f"\nSlowest operation: {slowest[0]} ({slowest[1]:.2f}s)")

        # Recommendations
        print("\n" + "=" * 70)
        print("RECOMMENDATIONS")
        print("=" * 70)

        if vision_time > 10:
            print("[!] Vision API is slow (>10s per frame)")
            print("    - Check provider response time")
            print("    - Consider using faster vision model")
            print("    - Check network latency")

        if writer_time > 8:
            print("[!] Writer API is slow (>8s per frame)")
            print("    - Check provider response time")
            print("    - Consider using faster model")
            print("    - Reduce context size")

        if zoom_time > 5:
            print("[!] Zoom API is slow (>5s per frame)")
            print("    - Consider caching zoom points")
            print("    - Use simpler zoom detection")

        if tts_time > 5:
            print("[!] TTS is slow (>5s per frame)")
            print("    - Check TTS provider")
            print("    - Consider caching common phrases")

        memory_time = timer.timings.get('writer_memory', 0)
        if memory_time > 2:
            print("[!] Memory retrieval is slow (>2s)")
            print("    - Add caching for memory queries")
            print("    - Optimize vector search")

        print("\n" + "=" * 70)
        print(f"End time: {time.strftime('%H:%M:%S')}")
        print("=" * 70)

    except Exception as e:
        print(f"\n[ERROR] Analysis failed: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(analyze_single_frame())
