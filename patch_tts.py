import sys
import re

with open("app_backend/services/tts_service.py", "r", encoding="utf-8") as f:
    content = f.read()

# Make sure AsyncGenerator is imported
if "AsyncGenerator" not in content:
    content = content.replace("from typing import Any, Callable", "from typing import Any, AsyncGenerator, Callable")

if "async def run_stream(" not in content:
    # Rename run to run_stream
    content = content.replace("    async def run(", "    async def run_stream(")
    
    # Replace list accumulation with yield
    content = content.replace("        results = []\n", "")
    content = content.replace("                results.append({\"frame_index\": idx, \"skipped\": True, \"reason\": \"empty\"})", "                yield {\"frame_index\": idx, \"skipped\": True, \"reason\": \"empty\"}")
    content = content.replace("                results.append(", "                yield ")
    
    # In 'all' mode: return -> yield and return
    all_return = """                "engine_fallback": fallback_message,
            }"""
    new_all_yield = """                "engine_fallback": fallback_message,
            }
            return"""
    content = content.replace("return {\n                \"mode\": \"all\",", "yield {\n                \"mode\": \"all\",")
    content = content.replace(all_return, new_all_yield)

    
    # Replace final return
    final_return = """        return {
            "mode": "per_frame",
            "combined": None,
            "frames": results,
            "engine_fallback": fallback_message,
            "reused_existing": reused_count,
            "generated": generated_count,
            "skipped": skipped_count,
        }"""
    
    new_final_yield = """        yield {
            "mode": "per_frame",
            "combined": None,
            "frames": None,
            "engine_fallback": fallback_message,
            "reused_existing": reused_count,
            "generated": generated_count,
            "skipped": skipped_count,
        }"""
    
    content = content.replace(final_return, new_final_yield)
    
    # Add wrapper
    wrapper = """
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
            
        return {}"""
    
    content += wrapper

with open("app_backend/services/tts_service.py", "w", encoding="utf-8") as f:
    f.write(content)
print("Patched tts_service.py")
