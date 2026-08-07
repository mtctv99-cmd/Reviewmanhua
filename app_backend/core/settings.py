import hashlib
import json
import os
import sys
import threading
from datetime import datetime
from typing import Optional

APP_ORG = "MKStudio"
APP_NAME = "MK Studio"


class Settings:
    """Pure Python app settings using settings.json only."""

    _json_file = None
    _lock = threading.RLock()

    @staticmethod
    def _get_json_file():
        if Settings._json_file is None:
            env = os.environ.get("MK_STUDIO_WORKSPACE_ROOT")
            if env:
                base_dir = env
            elif getattr(sys, "frozen", False):
                base_dir = os.path.dirname(sys.executable)
            else:
                base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            Settings._json_file = os.path.join(base_dir, "settings.json")
        return Settings._json_file

    @staticmethod
    def _load_json_settings():
        with Settings._lock:
            path = Settings._get_json_file()
            if not os.path.exists(path):
                return {}
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    return json.load(handle)
            except Exception:
                return {}

    @staticmethod
    def _save_json_settings(data: dict):
        with Settings._lock:
            path = Settings._get_json_file()
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp_path = f"{path}.tmp"
                with open(tmp_path, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, ensure_ascii=False, indent=2)
                os.replace(tmp_path, path)
            except Exception:  # noqa: BLE001
                import logging

                logging.getLogger("MKStudio.Settings").warning(
                    "Could not save settings to %s", path
                )

    @staticmethod
    def _read_value(key, default=None):
        with Settings._lock:
            return Settings._load_json_settings().get(key, default)

    @staticmethod
    def _write_value(key, value):
        with Settings._lock:
            data = Settings._load_json_settings()
            data[key] = value
            Settings._save_json_settings(data)

    @staticmethod
    def _read_json_blob(key: str, default: dict):
        raw = Settings._read_value(key, {})
        if isinstance(raw, dict):
            return raw
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else dict(default)
        except Exception:
            return dict(default)

    @staticmethod
    def _write_json_blob(key: str, data: dict):
        Settings._write_value(key, data or {})

    @staticmethod
    def _deep_merge(base: dict, incoming: dict):
        out = dict(base or {})
        for key, value in (incoming or {}).items():
            if isinstance(value, dict) and isinstance(out.get(key), dict):
                out[key] = Settings._deep_merge(out[key], value)
            else:
                out[key] = value
        return out

    # --- AI Settings Delegation ---

    @staticmethod
    def _default_ai_settings() -> dict:
        from app_backend.core.settings_ai import _default_ai_settings

        return _default_ai_settings()

    @staticmethod
    def _coerce_bool(value, default=True):
        from app_backend.core.settings_ai import _coerce_bool

        return _coerce_bool(value, default)

    @staticmethod
    def _clamp_reviewer_max_chars(val):
        from app_backend.core.settings_ai import _clamp_reviewer_max_chars

        return _clamp_reviewer_max_chars(val)

    @staticmethod
    def _normalize_memory_rag(value: dict | None) -> dict:
        from app_backend.core.settings_ai import _normalize_memory_rag

        return _normalize_memory_rag(Settings, value)

    @staticmethod
    def _normalize_narration_pipeline(value: dict | None) -> dict:
        from app_backend.core.settings_ai import _normalize_narration_pipeline

        return _normalize_narration_pipeline(Settings, value)

    @staticmethod
    def _migrate_ai_settings_from_previous_schema(ai_settings: dict) -> dict:
        from app_backend.core.settings_ai import _migrate_ai_settings_from_previous_schema

        return _migrate_ai_settings_from_previous_schema(Settings, ai_settings)

    @staticmethod
    def _normalize_ai_settings(ai_settings: dict | None) -> dict:
        from app_backend.core.settings_ai import _normalize_ai_settings

        return _normalize_ai_settings(Settings, ai_settings)

    @staticmethod
    def load_ai_settings() -> dict:
        from app_backend.core.settings_ai import load_ai_settings

        return load_ai_settings(Settings)

    @staticmethod
    def save_ai_settings(ai_settings: dict):
        from app_backend.core.settings_ai import save_ai_settings

        save_ai_settings(Settings, ai_settings)

    @staticmethod
    def save_ai_settings_and_copilot_accounts(
        ai_settings: dict, copilot_accounts: list[dict] | None
    ):
        from app_backend.core.settings_ai import save_ai_settings_and_copilot_accounts

        save_ai_settings_and_copilot_accounts(Settings, ai_settings, copilot_accounts)

    @staticmethod
    def _build_preset_models(settings: dict) -> dict:
        from app_backend.core.settings_ai import _build_preset_models

        return _build_preset_models(Settings, settings)

    @staticmethod
    def resolve_ai_runtime() -> dict:
        from app_backend.core.settings_ai import resolve_ai_runtime

        return resolve_ai_runtime(Settings)

    # --- Copilot Accounts Delegation ---

    @staticmethod
    def _coerce_copilot_account(raw: dict) -> dict | None:
        from app_backend.core.settings_copilot import coerce_copilot_account

        return coerce_copilot_account(raw)

    @staticmethod
    def load_copilot_accounts() -> list[dict]:
        from app_backend.core.settings_copilot import load_copilot_accounts

        return load_copilot_accounts(Settings)

    @staticmethod
    def save_copilot_accounts(accounts: list[dict]) -> list[dict]:
        from app_backend.core.settings_copilot import save_copilot_accounts

        return save_copilot_accounts(Settings, accounts)

    @staticmethod
    def list_copilot_accounts_public() -> list[dict]:
        from app_backend.core.settings_copilot import list_copilot_accounts_public

        return list_copilot_accounts_public(Settings)

    # --- Window, App Mode, and Recent Files ---

    @staticmethod
    def get_recent():
        recent_paths = Settings._read_value("recent_files", []) or []
        out = []
        for path in recent_paths:
            if os.path.exists(path):
                try:
                    stat = os.stat(path)
                    out.append(
                        {
                            "id": hashlib.md5(
                                os.path.abspath(path).lower().encode("utf-8"), usedforsecurity=False
                            ).hexdigest(),
                            "name": os.path.splitext(os.path.basename(path))[0],
                            "path": path,
                            "last_modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                        }
                    )
                except Exception:
                    continue
        return out

    @staticmethod
    def add_recent(path):
        if not path:
            return
        recent_paths = [item for item in Settings._read_value("recent_files", []) if item != path]
        recent_paths.insert(0, path)
        Settings._write_value("recent_files", recent_paths[:10])

    @staticmethod
    def save_window_state(state: dict):
        Settings._write_value("window_state", state)

    @staticmethod
    def load_window_state() -> dict:
        return Settings._read_value(
            "window_state", {"width": 1440, "height": 960, "x": None, "y": None}
        )

    @staticmethod
    def save_app_mode(mode: str):
        Settings._write_value("app_mode", mode)

    @staticmethod
    def load_app_mode() -> str:
        return Settings._read_value("app_mode", "generator")

    # --- TTS Settings Delegation ---

    @staticmethod
    def load_vbee_tts() -> dict:
        from app_backend.core.settings_tts import load_vbee_tts

        return load_vbee_tts(Settings)

    @staticmethod
    def save_vbee_tts(
        url: Optional[str] = None,
        api_key: str = "",
        voices: Optional[list] = None,
        *,
        keep_key_if_empty: bool = True,
    ) -> dict:
        from app_backend.core.settings_tts import save_vbee_tts

        return save_vbee_tts(
            Settings,
            url=url,
            api_key=api_key,
            voices=voices,
            keep_key_if_empty=keep_key_if_empty,
        )

    @staticmethod
    def _clamp_omnivoice_num_step(value, default: int = 32) -> int:
        from app_backend.core.settings_tts import _clamp_omnivoice_num_step

        return _clamp_omnivoice_num_step(value, default)

    @staticmethod
    def _clamp_omnivoice_guidance(value, default: float = 2.0) -> float:
        from app_backend.core.settings_tts import _clamp_omnivoice_guidance

        return _clamp_omnivoice_guidance(value, default)

    @staticmethod
    def _default_tts_tool_defaults() -> dict:
        from app_backend.core.settings_tts import _default_tts_tool_defaults

        return _default_tts_tool_defaults()

    @staticmethod
    def load_tts_tool_defaults() -> dict:
        from app_backend.core.settings_tts import load_tts_tool_defaults

        return load_tts_tool_defaults(Settings)

    @staticmethod
    def save_tts_tool_defaults(
        engine: str,
        voice_id: str,
        mode: str,
        *,
        ref_audio_path: str = "",
        ref_text: str = "",
        omnivoice_num_step=None,
        omnivoice_guidance_scale=None,
    ) -> dict:
        from app_backend.core.settings_tts import save_tts_tool_defaults

        return save_tts_tool_defaults(
            Settings,
            engine,
            voice_id,
            mode,
            ref_audio_path=ref_audio_path,
            ref_text=ref_text,
            omnivoice_num_step=omnivoice_num_step,
            omnivoice_guidance_scale=omnivoice_guidance_scale,
        )

    # --- Render Settings Delegation ---

    @staticmethod
    def _default_render_tool_defaults() -> dict:
        from app_backend.core.settings_render import _default_render_tool_defaults

        return _default_render_tool_defaults()

    @staticmethod
    def load_render_tool_defaults() -> dict:
        from app_backend.core.settings_render import load_render_tool_defaults

        return load_render_tool_defaults(Settings)

    @staticmethod
    def save_render_tool_defaults(
        *,
        logo_enabled: bool,
        logo_file_path: str,
        logo_position: str,
        logo_margin_px: int,
        logo_max_width_pct: float,
        frame_silence_seconds: float = 0.35,
        auto_zoom_enabled: bool = True,
    ) -> dict:
        from app_backend.core.settings_render import save_render_tool_defaults

        return save_render_tool_defaults(
            Settings,
            logo_enabled=logo_enabled,
            logo_file_path=logo_file_path,
            logo_position=logo_position,
            logo_margin_px=logo_margin_px,
            logo_max_width_pct=logo_max_width_pct,
            frame_silence_seconds=frame_silence_seconds,
            auto_zoom_enabled=auto_zoom_enabled,
        )

    @staticmethod
    def _default_render_profile() -> dict:
        from app_backend.core.settings_render import _default_render_profile

        return _default_render_profile(Settings)

    @staticmethod
    def _migrate_render_profile_from_legacy() -> dict:
        from app_backend.core.settings_render import _migrate_render_profile_from_legacy

        return _migrate_render_profile_from_legacy(Settings)

    @staticmethod
    def load_render_profile() -> dict:
        from app_backend.core.settings_render import load_render_profile

        return load_render_profile(Settings)

    @staticmethod
    def save_render_profile(payload: dict) -> dict:
        from app_backend.core.settings_render import save_render_profile

        return save_render_profile(Settings, payload)
