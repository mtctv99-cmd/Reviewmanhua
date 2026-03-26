import json
import os
import sys
from datetime import datetime

APP_ORG = "MKStudio"
APP_NAME = "MK Studio"


class Settings:
    """Pure Python app settings using settings.json only."""

    _json_file = None

    @staticmethod
    def _get_json_file():
        if Settings._json_file is None:
            if getattr(sys, "frozen", False):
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
        except Exception:
            pass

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
            "preset": "balanced",
            "auto_fallback": True,
            "fallback_model": "",
            "models": {
                "vision_facts": "gpt-5-mini",
                "text_filter_translate": "gpt-5-mini",
                "narrator": "gpt-5.4",
                "chapter_writer": "gpt-5.4",
                "embedding": "text-embedding-3-small",
                "crop_agent": "gpt-5-mini",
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
    def _migrate_legacy_ai_settings(ai_settings: dict) -> dict:
        incoming = dict(ai_settings or {})
        legacy_models = incoming.get("models") if isinstance(incoming.get("models"), dict) else {}
        if "vision_facts" in legacy_models:
            return incoming

        chat_main = str(legacy_models.get("chat_main") or "").strip()
        vision = str(legacy_models.get("vision") or chat_main).strip()
        summary = str(legacy_models.get("summary") or chat_main).strip()
        embedding = str(legacy_models.get("embedding") or "").strip()

        incoming["models"] = {
            "vision_facts": vision or "gpt-5-mini",
            "text_filter_translate": summary or vision or "gpt-5-mini",
            "narrator": chat_main or summary or "gpt-5.4",
            "chapter_writer": chat_main or summary or "gpt-5.4",
            "embedding": embedding or "text-embedding-3-small",
            "crop_agent": vision or "gpt-5-mini",
        }
        incoming["preset"] = str(incoming.get("preset") or "balanced").strip() or "balanced"
        incoming["auto_fallback"] = Settings._coerce_bool(incoming.get("auto_fallback"), True)
        incoming["fallback_model"] = str(incoming.get("fallback_model") or chat_main or "").strip()
        return incoming

    @staticmethod
    def _normalize_ai_settings(ai_settings: dict | None) -> dict:
        defaults = Settings._default_ai_settings()
        incoming = Settings._migrate_legacy_ai_settings(ai_settings or {})
        merged = Settings._deep_merge(defaults, incoming)

        models = merged.get("models") if isinstance(merged.get("models"), dict) else {}
        preset = str(merged.get("preset") or defaults["preset"]).strip().lower()
        if preset not in {"fast", "balanced", "best_quality"}:
            preset = "balanced"

        vf = str(models.get("vision_facts") or defaults["models"]["vision_facts"]).strip() or defaults["models"]["vision_facts"]
        return {
            "provider": "openai_compatible",
            "provider_name": str(merged.get("provider_name") or defaults["provider_name"]).strip() or defaults["provider_name"],
            "base_url": str(merged.get("base_url") or defaults["base_url"]).strip() or defaults["base_url"],
            "api_key": str(merged.get("api_key") or "").strip(),
            "preset": preset,
            "auto_fallback": Settings._coerce_bool(merged.get("auto_fallback"), True),
            "fallback_model": str(merged.get("fallback_model") or "").strip(),
            "models": {
                "vision_facts": vf,
                "text_filter_translate": str(models.get("text_filter_translate") or defaults["models"]["text_filter_translate"]).strip() or defaults["models"]["text_filter_translate"],
                "narrator": str(models.get("narrator") or defaults["models"]["narrator"]).strip() or defaults["models"]["narrator"],
                "chapter_writer": str(models.get("chapter_writer") or defaults["models"]["chapter_writer"]).strip() or defaults["models"]["chapter_writer"],
                "embedding": str(models.get("embedding") or defaults["models"]["embedding"]).strip() or defaults["models"]["embedding"],
                "crop_agent": str(models.get("crop_agent") or vf).strip() or vf,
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
        models = dict(settings.get("models") or {})
        fallback_model = str(settings.get("fallback_model") or "").strip()
        narrator = str(models.get("narrator") or "").strip()
        vision = str(models.get("vision_facts") or "").strip()
        text_filter = str(models.get("text_filter_translate") or "").strip()
        chapter = str(models.get("chapter_writer") or "").strip()
        embedding = str(models.get("embedding") or "").strip()
        crop_agent = str(models.get("crop_agent") or "").strip()
        preset = str(settings.get("preset") or "balanced").strip().lower()

        if preset == "fast":
            fast_model = fallback_model or text_filter or vision or narrator
            return {
                "vision_facts": vision or fast_model,
                "text_filter_translate": text_filter or fast_model or vision,
                "narrator": fast_model or narrator or text_filter,
                "chapter_writer": fast_model or chapter or narrator,
                "embedding": embedding,
                "crop_agent": crop_agent or vision or fast_model,
            }
        if preset == "best_quality":
            strong_model = narrator or chapter or vision or text_filter
            return {
                "vision_facts": vision or strong_model,
                "text_filter_translate": text_filter or strong_model,
                "narrator": strong_model,
                "chapter_writer": chapter or strong_model,
                "embedding": embedding,
                "crop_agent": crop_agent or vision or strong_model,
            }
        return {
            "vision_facts": vision or narrator or text_filter,
            "text_filter_translate": text_filter or vision or narrator,
            "narrator": narrator or chapter or vision,
            "chapter_writer": chapter or narrator or text_filter,
            "embedding": embedding,
            "crop_agent": crop_agent or vision or narrator,
        }

    @staticmethod
    def resolve_ai_runtime() -> dict:
        settings = Settings.load_ai_settings()
        models = Settings._build_preset_models(settings)
        fallback_model = str(settings.get("fallback_model") or "").strip()
        return {
            "provider": "openai_compatible",
            "provider_name": str(settings.get("provider_name") or "OpenAI Compatible").strip() or "OpenAI Compatible",
            "base_url": str(settings.get("base_url") or "https://api.openai.com/v1").strip() or "https://api.openai.com/v1",
            "api_key": str(settings.get("api_key") or "").strip(),
            "preset": str(settings.get("preset") or "balanced").strip().lower() or "balanced",
            "auto_fallback": Settings._coerce_bool(settings.get("auto_fallback"), True),
            "fallback_model": fallback_model,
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
        return Settings._read_value("window_state", {"width": 1440, "height": 960, "x": None, "y": None})

    @staticmethod
    def save_app_mode(mode: str):
        Settings._write_value("app_mode", mode)

    @staticmethod
    def load_app_mode() -> str:
        return Settings._read_value("app_mode", "generator")
