import hashlib
import json
import os
import sys
from datetime import datetime
from typing import Optional

from app_backend.adapters.ai.embedding_factory import canonicalize_local_embedding_field

APP_ORG = "MKStudio"
APP_NAME = "MK Studio"


class Settings:
    """Pure Python app settings using settings.json only."""

    _json_file = None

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
        path = Settings._get_json_file()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
        except Exception:  # noqa: BLE001
            import logging

            logging.getLogger("MKStudio.Settings").warning("Could not save settings to %s", path)

    @staticmethod
    def _read_value(key, default=None):
        return Settings._load_json_settings().get(key, default)

    @staticmethod
    def _write_value(key, value):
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

    @staticmethod
    def _default_ai_settings() -> dict:
        return {
            "provider": "openai_compatible",
            "provider_name": "OpenAI Compatible",
            "base_url": "https://api.openai.com/v1",
            "api_key": "",
            "transport_override": "",
            "preset": "agent",
            "auto_fallback": True,
            "fallback_model": "",
            "reviewer_max_chars": 180,
            "memory_rag": {
                "enabled": True,
                "mode": "story",
                "top_k": 5,
                "prefer_recent_frames": True,
            },
            "writer_batch_size": 25,
            "vision_chunk_size": 5,
            "prompt_versions": {
                "analysis": "story-analysis-unified-2026-04-21",
                "narrator": "story-caption-unified-2026-04-21",
                "output": "story-output-unified-2026-04-21",
            },
            "models": {
                "main_model": "gpt-5.4",
                "embedding": "local",
                "crop_model": "gpt-5-mini",
            },
        }

    @staticmethod
    def _coerce_bool(value, default=True):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() not in {"0", "false", "off", "no"}
        return default

    @staticmethod
    def _clamp_reviewer_max_chars(val):
        try:
            v = int(val)
        except (TypeError, ValueError):
            return 180
        return max(50, min(1000, v))

    @staticmethod
    def _normalize_memory_rag(value: dict | None) -> dict:
        """Memory RAG luôn bật, mode=story, prefer_recent=True. User chỉ chỉnh top_k."""
        defaults = Settings._default_ai_settings()["memory_rag"]
        incoming = value if isinstance(value, dict) else {}
        try:
            top_k = int(incoming.get("top_k", defaults["top_k"]))
        except (TypeError, ValueError):
            top_k = int(defaults["top_k"])
        return {
            "enabled": True,
            "mode": "story",
            "top_k": max(1, min(12, top_k)),
            "prefer_recent_frames": True,
        }

    @staticmethod
    def _migrate_ai_settings_from_previous_schema(ai_settings: dict) -> dict:
        incoming = dict(ai_settings or {})
        raw_models = incoming.get("models")
        models: dict = raw_models if isinstance(raw_models, dict) else {}

        if all(key in models for key in ("main_model", "embedding", "crop_model")):
            return incoming

        main_model = (
            str(models.get("main_model") or "").strip()
            or str(models.get("chat_main") or "").strip()
            or str(models.get("narrator") or "").strip()
            or str(models.get("vision") or "").strip()
        )
        embedding = str(models.get("embedding") or "").strip()
        crop_model = (
            str(models.get("crop_model") or "").strip()
            or str(models.get("crop_agent") or "").strip()
            or main_model
        )

        incoming["models"] = {
            "main_model": main_model or "gpt-5.4",
            "embedding": embedding or "local",
            "crop_model": crop_model or main_model or "gpt-5-mini",
        }
        incoming["preset"] = str(incoming.get("preset") or "agent").strip() or "agent"
        incoming["auto_fallback"] = Settings._coerce_bool(incoming.get("auto_fallback"), True)
        incoming["fallback_model"] = str(incoming.get("fallback_model") or "").strip()
        incoming["reviewer_max_chars"] = Settings._clamp_reviewer_max_chars(
            incoming.get("reviewer_max_chars", 180)
        )
        incoming["memory_rag"] = Settings._normalize_memory_rag(incoming.get("memory_rag"))
        incoming.pop("frames_per_vision_request", None)
        return incoming

    @staticmethod
    def _normalize_ai_settings(ai_settings: dict | None) -> dict:
        defaults = Settings._default_ai_settings()
        incoming = Settings._migrate_ai_settings_from_previous_schema(ai_settings or {})
        merged = Settings._deep_merge(defaults, incoming)

        models = merged.get("models") if isinstance(merged.get("models"), dict) else {}
        prompt_versions = (
            merged.get("prompt_versions") if isinstance(merged.get("prompt_versions"), dict) else {}
        )
        preset = str(merged.get("preset") or defaults["preset"]).strip().lower()
        if preset != "agent":
            preset = "agent"

        def _resolve_model_field(*keys: str, fallback: str = "") -> str:
            saw_key = False
            for key in keys:
                if key in models:
                    saw_key = True
                    value = str(models.get(key) or "").strip()
                    if value:
                        return value
            return "" if saw_key else fallback

        main_model_val = _resolve_model_field(
            "main_model", fallback=defaults["models"]["main_model"]
        )
        embedding_out = canonicalize_local_embedding_field(
            _resolve_model_field("embedding", fallback=defaults["models"]["embedding"])
        )
        crop_model_val = _resolve_model_field(
            "crop_model", fallback=defaults["models"]["crop_model"]
        )

        # Normalize writer_batch_size
        writer_batch_size = merged.get("writer_batch_size", defaults["writer_batch_size"])
        try:
            size = int(writer_batch_size)
        except (TypeError, ValueError):
            size = defaults["writer_batch_size"]

        # Clamp to allowed values
        if size not in [25, 50, 75, 100]:
            # Find nearest allowed value
            if size <= 25:
                size = 25
            elif size <= 37:
                size = 25
            elif size <= 62:
                size = 50
            elif size <= 87:
                size = 75
            else:
                size = 100

        # Normalize vision_chunk_size
        vision_chunk_size = merged.get("vision_chunk_size", defaults["vision_chunk_size"])
        try:
            chunk_size = int(vision_chunk_size)
        except (TypeError, ValueError):
            chunk_size = defaults["vision_chunk_size"]

        # Clamp to allowed values [3, 5, 10]
        if chunk_size not in [3, 5, 10]:
            if chunk_size <= 3:
                chunk_size = 3
            elif chunk_size <= 7:
                chunk_size = 5
            else:
                chunk_size = 10

        return {
            "provider": "openai_compatible",
            "provider_name": str(merged.get("provider_name") or defaults["provider_name"]).strip()
            or defaults["provider_name"],
            "base_url": str(merged.get("base_url") or defaults["base_url"]).strip()
            or defaults["base_url"],
            "api_key": str(merged.get("api_key") or "").strip(),
            "transport_override": str(merged.get("transport_override") or "").strip(),
            "preset": preset,
            "auto_fallback": Settings._coerce_bool(merged.get("auto_fallback"), True),
            "fallback_model": str(merged.get("fallback_model") or "").strip(),
            "reviewer_max_chars": Settings._clamp_reviewer_max_chars(
                merged.get("reviewer_max_chars", 180)
            ),
            "memory_rag": Settings._normalize_memory_rag(merged.get("memory_rag")),
            "writer_batch_size": size,
            "vision_chunk_size": chunk_size,
            "prompt_versions": {
                "analysis": str(
                    prompt_versions.get("analysis") or defaults["prompt_versions"]["analysis"]
                ).strip()
                or defaults["prompt_versions"]["analysis"],
                "narrator": str(
                    prompt_versions.get("narrator") or defaults["prompt_versions"]["narrator"]
                ).strip()
                or defaults["prompt_versions"]["narrator"],
                "output": str(
                    prompt_versions.get("output") or defaults["prompt_versions"]["output"]
                ).strip()
                or defaults["prompt_versions"]["output"],
            },
            "models": {
                "main_model": main_model_val,
                "embedding": embedding_out,
                "crop_model": crop_model_val or main_model_val,
            },
        }

    @staticmethod
    def load_ai_settings() -> dict:
        defaults = Settings._default_ai_settings()
        stored = Settings._read_json_blob("ai/settings_json", defaults)
        normalized = Settings._normalize_ai_settings(stored)
        if normalized != stored:
            Settings._write_json_blob("ai/settings_json", normalized)
        return normalized

    @staticmethod
    def save_ai_settings(ai_settings: dict):
        current = Settings.load_ai_settings()
        merged = Settings._deep_merge(current, ai_settings or {})
        normalized = Settings._normalize_ai_settings(merged)
        Settings._write_json_blob("ai/settings_json", normalized)

    @staticmethod
    def _build_preset_models(settings: dict) -> dict:
        """Ánh xạ model theo từng vai trò (một chế độ agent duy nhất)."""
        # Mapping tên ngắn -> full model ID cho API
        MODEL_ALIASES = {
            "gemini-3-flash": "ag/gemini-3-flash",
            "gemini-3-flash-preview": "ag/gemini-3-flash-preview",
            "gemini-3-pro-preview": "ag/gemini-3-pro-preview",
        }

        def resolve_model(name: str) -> str:
            name = name.strip()
            return MODEL_ALIASES.get(name, name)

        models = dict(settings.get("models") or {})
        main_model = str(models.get("main_model") or "").strip()
        embedding = str(models.get("embedding") or "").strip() or "local"
        crop_model = str(models.get("crop_model") or "").strip()

        resolved_main = resolve_model(main_model)
        resolved_crop = resolve_model(crop_model or main_model)

        return {
            "vision_facts": resolved_main,
            "text_filter_translate": resolved_main,
            "narrator": resolved_main,
            "chapter_writer": resolved_main,
            "embedding": embedding,
            "crop_agent": resolved_crop,
            "unified_vision_analyzer": resolved_main,
            "vision_observer": resolved_main,
            "logic": resolved_main,
            "story_narrator": resolved_main,
            "tts_guard": resolved_main,
            "character_registry": resolved_main,
            "vision": resolved_main,
            "unified_vision": resolved_main,
            "summary": resolved_main,
            "final_text": resolved_main,
            "story_narration_writer": resolved_main,
        }

    @staticmethod
    def resolve_ai_runtime() -> dict:
        settings = Settings.load_ai_settings()
        models = Settings._build_preset_models(settings)
        fallback_model = str(settings.get("fallback_model") or "").strip()
        return {
            "provider": "openai_compatible",
            "provider_name": str(settings.get("provider_name") or "OpenAI Compatible").strip()
            or "OpenAI Compatible",
            "base_url": str(settings.get("base_url") or "https://api.openai.com/v1").strip()
            or "https://api.openai.com/v1",
            "api_key": str(settings.get("api_key") or "").strip(),
            "transport_override": str(settings.get("transport_override") or "").strip(),
            "preset": "agent",
            "auto_fallback": Settings._coerce_bool(settings.get("auto_fallback"), True),
            "fallback_model": fallback_model,
            "reviewer_max_chars": Settings._clamp_reviewer_max_chars(
                settings.get("reviewer_max_chars", 180)
            ),
            "memory_rag": Settings._normalize_memory_rag(settings.get("memory_rag")),
            "prompt_versions": dict(settings.get("prompt_versions") or {}),
            "models": models,
        }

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

    @staticmethod
    def load_vbee_tts() -> dict:
        raw = Settings._read_json_blob("vbee_tts", {})
        return {
            "url": str(raw.get("url") or "").strip(),
            "api_key": str(raw.get("api_key") or "").strip(),
        }

    @staticmethod
    def save_vbee_tts(
        url: Optional[str] = None,
        api_key: str = "",
        *,
        keep_key_if_empty: bool = True,
    ) -> dict:
        """Lưu API key Vbee; url None hoặc api_key rỗng có thể giữ giá trị cũ."""
        current = Settings.load_vbee_tts()
        if url is None:
            out_url = (current.get("url") or "").strip()
        else:
            out_url = (url or "").strip()
        key = (api_key or "").strip()
        if not key and keep_key_if_empty:
            key = current.get("api_key") or ""
        merged = {"url": out_url, "api_key": key}
        Settings._write_json_blob("vbee_tts", merged)
        return merged

    @staticmethod
    def _default_tts_tool_defaults() -> dict:
        return {
            "engine": "edge",
            "voice_id": "vi-VN-HoaiMyNeural",
            "mode": "per_frame",
            "f5_model_dir": "",
            "f5_ref_audio_path": "",
            "f5_ref_text": "",
        }

    @staticmethod
    def load_tts_tool_defaults() -> dict:
        raw = Settings._read_json_blob("tts_tool_defaults", {})
        base = Settings._default_tts_tool_defaults()
        engine = str(raw.get("engine") or base["engine"]).strip().lower()
        if engine not in ("edge", "google", "vbee", "f5_vivoice"):
            engine = base["engine"]
        mode = str(raw.get("mode") or base["mode"]).strip().lower()
        if mode not in ("all", "per_frame"):
            mode = base["mode"]
        voice_id = str(raw.get("voice_id") or base["voice_id"]).strip() or base["voice_id"]
        f5_model_dir = str(raw.get("f5_model_dir") or "").strip()
        f5_ref_audio_path = str(raw.get("f5_ref_audio_path") or "").strip()
        f5_ref_text = str(raw.get("f5_ref_text") or "").strip()
        return {
            "engine": engine,
            "voice_id": voice_id,
            "mode": mode,
            "f5_model_dir": f5_model_dir,
            "f5_ref_audio_path": f5_ref_audio_path,
            "f5_ref_text": f5_ref_text,
        }

    @staticmethod
    def save_tts_tool_defaults(
        engine: str,
        voice_id: str,
        mode: str,
        *,
        f5_model_dir: str = "",
        f5_ref_audio_path: str = "",
        f5_ref_text: str = "",
    ) -> dict:
        eng = str(engine or "").strip().lower()
        if eng not in ("edge", "google", "vbee", "f5_vivoice"):
            eng = Settings._default_tts_tool_defaults()["engine"]
        m = str(mode or "").strip().lower()
        if m not in ("all", "per_frame"):
            m = Settings._default_tts_tool_defaults()["mode"]
        vid = str(voice_id or "").strip()
        if not vid:
            vid = Settings._default_tts_tool_defaults()["voice_id"]
        out = {
            "engine": eng,
            "voice_id": vid,
            "mode": m,
            "f5_model_dir": str(f5_model_dir or "").strip(),
            "f5_ref_audio_path": str(f5_ref_audio_path or "").strip(),
            "f5_ref_text": str(f5_ref_text or "").strip(),
        }
        Settings._write_json_blob("tts_tool_defaults", out)
        return out

    @staticmethod
    def _default_render_tool_defaults() -> dict:
        return {
            "logo_enabled": False,
            "logo_file_path": "",
            "logo_position": "br",
            "logo_margin_px": 16,
            "logo_max_width_pct": 12.0,
            "frame_silence_seconds": 0.35,
            "auto_zoom_enabled": True,
        }

    @staticmethod
    def load_render_tool_defaults() -> dict:
        raw = Settings._read_json_blob("render_tool_defaults", {})
        base = Settings._default_render_tool_defaults()
        enabled = bool(raw.get("logo_enabled", base["logo_enabled"]))
        path = str(raw.get("logo_file_path") or base["logo_file_path"]).strip()
        pos = str(raw.get("logo_position") or base["logo_position"]).strip().lower()
        if pos not in ("br", "bl", "tr", "tl"):
            pos = base["logo_position"]
        try:
            margin = int(raw.get("logo_margin_px", base["logo_margin_px"]))
        except (TypeError, ValueError):
            margin = int(base["logo_margin_px"])
        margin = max(0, min(200, margin))
        try:
            pct = float(raw.get("logo_max_width_pct", base["logo_max_width_pct"]))
        except (TypeError, ValueError):
            pct = float(base["logo_max_width_pct"])
        pct = max(5.0, min(45.0, pct))
        try:
            silence = float(raw.get("frame_silence_seconds", base["frame_silence_seconds"]))
        except (TypeError, ValueError):
            silence = float(base["frame_silence_seconds"])
        silence = max(0.0, min(3.0, silence))
        return {
            "logo_enabled": enabled,
            "logo_file_path": path,
            "logo_position": pos,
            "logo_margin_px": margin,
            "logo_max_width_pct": pct,
            "frame_silence_seconds": silence,
            "auto_zoom_enabled": bool(raw.get("auto_zoom_enabled", base["auto_zoom_enabled"])),
        }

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
        base = Settings._default_render_tool_defaults()
        pos = str(logo_position or base["logo_position"]).strip().lower()
        if pos not in ("br", "bl", "tr", "tl"):
            pos = base["logo_position"]
        try:
            margin = int(logo_margin_px)
        except (TypeError, ValueError):
            margin = int(base["logo_margin_px"])
        margin = max(0, min(200, margin))
        try:
            pct = float(logo_max_width_pct)
        except (TypeError, ValueError):
            pct = float(base["logo_max_width_pct"])
        pct = max(5.0, min(45.0, pct))
        try:
            silence = float(frame_silence_seconds)
        except (TypeError, ValueError):
            silence = float(base["frame_silence_seconds"])
        silence = max(0.0, min(3.0, silence))
        out = {
            "logo_enabled": bool(logo_enabled),
            "logo_file_path": str(logo_file_path or "").strip(),
            "logo_position": pos,
            "logo_margin_px": margin,
            "logo_max_width_pct": pct,
            "frame_silence_seconds": silence,
            "auto_zoom_enabled": bool(auto_zoom_enabled),
        }
        Settings._write_json_blob("render_tool_defaults", out)
        return Settings.load_render_tool_defaults()

    @staticmethod
    def get_writer_batch_size() -> int:
        """
        Get writer batch size from AI settings.

        Returns:
            Batch size (25, 50, 75, or 100)
        """
        ai_settings = Settings.load_ai_settings()
        batch_size = ai_settings.get("writer_batch_size", 25)

        # Validate and clamp to allowed values
        try:
            size = int(batch_size)
        except (TypeError, ValueError):
            return 25

        # Clamp to nearest allowed value [25, 50, 75, 100]
        if size <= 25:
            return 25
        elif size <= 37:  # midpoint between 25 and 50
            return 25
        elif size <= 62:  # midpoint between 50 and 75
            return 50
        elif size <= 87:  # midpoint between 75 and 100
            return 75
        else:
            return 100

    @staticmethod
    def set_writer_batch_size(size: int) -> dict:
        """
        Set writer batch size in AI settings.

        Args:
            size: Batch size (25, 50, 75, or 100)

        Returns:
            Updated AI settings
        """
        # Validate size
        allowed = [25, 50, 75, 100]
        if size not in allowed:
            raise ValueError(f"Invalid batch size {size}. Must be one of {allowed}")

        # Load current settings
        ai_settings = Settings.load_ai_settings()

        # Update batch size
        ai_settings["writer_batch_size"] = size

        # Save settings
        Settings.save_ai_settings(ai_settings)

        return Settings.load_ai_settings()

    @staticmethod
    def get_vision_chunk_size() -> int:
        """
        Get vision chunk size from AI settings.

        Returns:
            Chunk size (3, 5, or 10)
        """
        ai_settings = Settings.load_ai_settings()
        chunk_size = ai_settings.get("vision_chunk_size", 5)

        # Validate and clamp to allowed values
        try:
            size = int(chunk_size)
        except (TypeError, ValueError):
            return 5

        # Clamp to nearest allowed value [3, 5, 10]
        if size <= 3:
            return 3
        elif size <= 7:  # midpoint between 5 and 10
            return 5
        else:
            return 10

    @staticmethod
    def set_vision_chunk_size(size: int) -> dict:
        """
        Set vision chunk size in AI settings.

        Args:
            size: Chunk size (3, 5, or 10)

        Returns:
            Updated AI settings
        """
        # Validate size
        allowed = [3, 5, 10]
        if size not in allowed:
            raise ValueError(f"Invalid chunk size {size}. Must be one of {allowed}")

        # Load current settings
        ai_settings = Settings.load_ai_settings()

        # Update chunk size
        ai_settings["vision_chunk_size"] = size

        # Save settings
        Settings.save_ai_settings(ai_settings)

        return Settings.load_ai_settings()
