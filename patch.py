import re

file_path = "app_backend/services/tts_service.py"
with open(file_path, "r", encoding="utf-8") as f:
    content = f.read()

# 1. Update imports
content = re.sub(
    r"from typing import Any, Callable",
    "from typing import Any, AsyncGenerator, Callable",
    content
)

# 2. Rename run to run_stream
content = content.replace("async def run(", "async def run_stream(")

# 3. Change return type of run_stream
content = content.replace(
    ") -> dict[str, Any]:",
    ") -> AsyncGenerator[dict[str, Any], None]:",
    1 # Only the first one which is run_stream
)

# 4. Modify run_stream to yield results and summary
# First replace the mode == "all" return:
# From:
#             return {
#                 "mode": "all",
#                 "combined": tts_block["combined"],
#                 "frames": None,
#                 "engine_fallback": fallback_message,
#             }
# To:
#             yield {
#                 "mode": "all",
#                 "combined": tts_block["combined"],
#                 "frames": None,
#                 "engine_fallback": fallback_message,
#             }
#             return
content = content.replace(
    '''            return {
                "mode": "all",
                "combined": tts_block["combined"],
                "frames": None,
                "engine_fallback": fallback_message,
            }''',
    '''            yield {
                "mode": "all",
                "combined": tts_block["combined"],
                "frames": None,
                "engine_fallback": fallback_message,
            }
            return'''
)

# Replace 'results: list[dict[str, Any]] = []' with 'count = 0'
content = content.replace("results: list[dict[str, Any]] = []", "count = 0")

# Replace len(results) + 1 with count + 1
# Actually, let's just replace len(results) + 1 with count + 1 and increment count
content = content.replace("len(results)", "count")
content = content.replace(
    "pct = 5 + int(((count + 1) / max(1, total_frames)) * 25)",
    "count += 1\n            pct = 5 + int((count / max(1, total_frames)) * 25)"
)

# Replace results.append(...) with yield ...
content = content.replace("results.append({\"frame_index\": idx, \"skipped\": True, \"reason\": \"empty\"})", "yield {\"frame_index\": idx, \"skipped\": True, \"reason\": \"empty\"}")
content = content.replace(
    '''                results.append(
                    {
                        "frame_index": idx,
                        "audio_path": existing_meta["audio_path"],
                        "skipped": False,
                        "reused_existing": True,
                    }
                )''',
    '''                yield {
                    "frame_index": idx,
                    "audio_path": existing_meta["audio_path"],
                    "skipped": False,
                    "reused_existing": True,
                }'''
)
content = content.replace("results.append({\"frame_index\": idx, \"audio_path\": meta[\"audio_path\"], \"skipped\": False})", "yield {\"frame_index\": idx, \"audio_path\": meta[\"audio_path\"], \"skipped\": False}")

# Replace the final return with yield
content = content.replace(
    '''        return {
            "mode": "per_frame",
            "combined": None,
            "frames": results,
            "engine_fallback": fallback_message,
            "reused_existing": reused_count,
            "generated": generated_count,
            "skipped": skipped_count,
        }''',
    '''        yield {
            "mode": "per_frame",
            "combined": None,
            "frames": None,
            "engine_fallback": fallback_message,
            "reused_existing": reused_count,
            "generated": generated_count,
            "skipped": skipped_count,
        }'''
)

# Now append the new run method
new_run_method = '''
    async def run(
        self,
        mode: str,
        engine: str,
        voice_id: str,
        *,
        ref_audio_path: str = "",
        ref_text: str = "",
        omnivoice_num_step: int | None = None,
        omnivoice_guidance_scale: float | None = None,
        skip_existing_per_frame_files: bool = False,
        progress_callback: ProgressCb | None = None,
        cancel_check=None,
    ) -> dict[str, Any]:
        results = []
        final_summary = None
        async for item in self.run_stream(
            mode,
            engine,
            voice_id,
            ref_audio_path=ref_audio_path,
            ref_text=ref_text,
            omnivoice_num_step=omnivoice_num_step,
            omnivoice_guidance_scale=omnivoice_guidance_scale,
            skip_existing_per_frame_files=skip_existing_per_frame_files,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
        ):
            if "mode" in item:
                final_summary = item
            else:
                results.append(item)
                
        if final_summary:
            if final_summary.get("mode") == "per_frame":
                final_summary["frames"] = results
            return final_summary
            
        return {}
'''

content = content + new_run_method

with open(file_path, "w", encoding="utf-8") as f:
    f.write(content)

