import sys, json, asyncio, logging
sys.path.insert(0, ".")
logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger("TestRender")

from app_backend.services.service_container import ServiceContainer
from app_backend.core.settings import Settings

PROJECT = r"C:\Users\MaiThanhChu\Downloads\test4.mk"

async def main():
    # 1. Setup Vbee settings
    Settings.save_vbee_tts(
        url="http://192.168.1.117:3355",
        api_key="560250670890dea4708bd1a8073d55f3336fabd011a3c5f9ff5540e5aa155420",
        voices=[{"id": 1, "name": "test_voice", "locale": "vi-VN"}]
    )
    print("Vbee settings updated to port 3355.")

    container = ServiceContainer.get_instance()
    container.project_service.open_project(PROJECT)
    print(f"Project loaded: {PROJECT}")

    profile = {
        "tts": {
            "engine": "vbee",
            "voice_id": "1",
            "ref_audio_path": "",
            "ref_text": "",
            "omnivoice_num_step": None,
            "omnivoice_guidance_scale": None
        },
        "audio": {
            "frame_silence_seconds": 0.25,
            "master_volume": 1.0
        },
        "animation": {
            "auto_zoom_enabled": True,
            "zoom_delta_max": 0.2,
            "zoom_speed": 1.2
        },
        "background": {
            "mode": "blur",
            "blur_luma": 20,
            "blur_chroma": 4,
            "color": "#000000",
            "image_path": ""
        },
        "transition": {
            "type": "fade",
            "duration": 0.3
        },
        "logo": {
            "enabled": False,
            "file_path": "",
            "position": "tr",
            "margin_px": 2,
            "max_width_pct": 7.0
        },
        "output": {
            "resolution": "720p",
            "fps": 30,
            "quality_preset": "balanced"
        },
        "subtitle": {
            "enabled": True,
            "font": "",
            "size": 17,
            "color": "#FFFFFF",
            "stroke": True,
            "position": "bottom"
        },
        "aspect": {
            "ratio": "16:9"
        },
        "intro_outro": {
            "intro_path": "",
            "outro_path": ""
        },
        "bgm": {
            "file_path": "",
            "volume": 0.3,
            "ducking": True
        },
        "midroll": [],
        "playback": {
            "speed": 1.1
        }
    }

    print("Starting rendering process...")
    def on_progress(msg, pct, detail):
        print(f"[{pct}%] {msg}")

    result = await container.render_video_service.run(
        on_progress=on_progress,
        profile=profile,
        force_tts=True
    )
    print("Render finished!")
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    asyncio.run(main())
