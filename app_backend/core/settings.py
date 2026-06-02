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
            # Engine driving the narration pipeline:
            #   "copilot"  → 3-pool browser Copilot (default)
            #   "provider" → OpenAI-compatible endpoint (base_url/api_key/models)
            # The provider block below is always kept (the standalone Crop tool
            # uses it regardless), but it only drives narration when this is
            # "provider".
            "engine_mode": "copilot",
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
            "narration_pipeline": {
                "executor": "serial_stage_pools",
                "frame_concurrency": 1,
                "browser_visible": False,
                "stage_pools": {
                    "vision": {"model": "", "provider": ""},
                    "summary": {"model": "", "provider": ""},
                    "context": {"model": "", "provider": ""},
                    "writer": {"model": "", "provider": ""},
                    "final_check": {"model": "", "provider": ""},
                    "repair": {"model": "", "provider": ""},
                },
            },
            # Narration Engine v3 (agent). executor="agent" routes the Run
            # button through the NarrationAgent; anything else keeps the legacy
            # V->S->W pipeline. call_profiles select backend/model per call site.
            "narration_engine_v3": {
                "executor": "",
                "critic_threshold": 7.0,
                "critic_rounds": 3,
                "vision_images_per_call": 5,
                "rag": {"enabled": True, "top_k": 6, "deep_top_k": 10, "per_scene": True},
                "call_profiles": {
                    "scene_plan": {
                        "backend": "provider",
                        "model": "",
                        "temperature": 0.2,
                        "max_tokens": 120000,
                        "fallback": ["copilot"],
                    },
                    "vision": {
                        "backend": "copilot",
                        "model": "copilot",
                        "temperature": 0.3,
                        "max_tokens": 120000,
                        "fallback": ["provider"],
                    },
                    "summary": {
                        "backend": "provider",
                        "model": "",
                        "temperature": 0.2,
                        "max_tokens": 120000,
                        "fallback": ["copilot"],
                    },
                    "writer": {
                        "backend": "provider",
                        "model": "",
                        "temperature": 0.55,
                        "max_tokens": 120000,
                        "fallback": ["copilot"],
                    },
                    "critic": {
                        "backend": "provider",
                        "model": "",
                        "temperature": 0.0,
                        "max_tokens": 120000,
                        "fallback": [],
                    },
                    "repair": {
                        "backend": "provider",
                        "model": "",
                        "temperature": 0.5,
                        "max_tokens": 120000,
                        "fallback": ["copilot"],
                    },
                },
            },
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
            "top_k": max(1, min(40, top_k)),
            "prefer_recent_frames": True,
        }

    @staticmethod
    def _normalize_narration_pipeline(value: dict | None) -> dict:
        defaults = Settings._default_ai_settings()["narration_pipeline"]
        incoming = value if isinstance(value, dict) else {}
        raw_stage_pools = incoming.get("stage_pools")
        stage_pools = raw_stage_pools if isinstance(raw_stage_pools, dict) else {}
        normalized_stage_pools = {}
        for stage, stage_default in defaults["stage_pools"].items():
            raw_pool = stage_pools.get(stage)
            pool = raw_pool if isinstance(raw_pool, dict) else {}
            normalized_stage_pools[stage] = {
                "model": str(pool.get("model") or stage_default["model"]).strip(),
                "provider": str(pool.get("provider") or stage_default["provider"]).strip(),
                "pool_key": str(pool.get("pool_key") or f"narration:{stage}").strip(),
                "profile": str(pool.get("profile") or "").strip(),
            }
        for stage, raw_pool in stage_pools.items():
            if stage in normalized_stage_pools or not isinstance(raw_pool, dict):
                continue
            stage_name = str(stage or "").strip()
            if not stage_name:
                continue
            normalized_stage_pools[stage_name] = {
                "model": str(raw_pool.get("model") or "").strip(),
                "provider": str(raw_pool.get("provider") or "").strip(),
                "pool_key": str(raw_pool.get("pool_key") or f"narration:{stage_name}").strip(),
                "profile": str(raw_pool.get("profile") or "").strip(),
            }
        return {
            "executor": "serial_stage_pools",
            "frame_concurrency": 1,
            "browser_visible": Settings._coerce_bool(
                incoming.get("browser_visible"), defaults["browser_visible"]
            ),
            "stage_pools": normalized_stage_pools,
        }

    @staticmethod
    def _migrate_ai_settings_from_previous_schema(ai_settings: dict) -> dict:
        incoming = dict(ai_settings or {})
        raw_models = incoming.get("models")
        models: dict = raw_models if isinstance(raw_models, dict) else {}

        if all(key in models for key in ("main_model", "embedding", "crop_model")):
            incoming["narration_pipeline"] = Settings._normalize_narration_pipeline(
                incoming.get("narration_pipeline")
            )
            incoming.pop("frames_per_vision_request", None)
            incoming.pop("tool_pools", None)
            incoming.pop("copilot_pool", None)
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
        incoming["narration_pipeline"] = Settings._normalize_narration_pipeline(
            incoming.get("narration_pipeline")
        )
        incoming.pop("frames_per_vision_request", None)
        incoming.pop("tool_pools", None)
        incoming.pop("copilot_pool", None)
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

        engine_mode = str(merged.get("engine_mode") or defaults["engine_mode"]).strip().lower()
        if engine_mode not in {"copilot", "provider"}:
            engine_mode = "copilot"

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

        return {
            "provider": "openai_compatible",
            "engine_mode": engine_mode,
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
            "narration_pipeline": Settings._normalize_narration_pipeline(
                merged.get("narration_pipeline")
            ),
            "narration_engine_v3": Settings._deep_merge(
                defaults.get("narration_engine_v3", {}),
                (
                    merged.get("narration_engine_v3", {})
                    if isinstance(merged.get("narration_engine_v3"), dict)
                    else {}
                ),
            ),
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

    # ------------------------------------------------------------------
    # Copilot accounts (used by streaming_pipeline pool round-robin)
    # ------------------------------------------------------------------
    #
    # Stored as a top-level ``copilot_accounts`` list in settings.json:
    #   [{"id": "acc_001", "label": "Main", "email": "...", "password": "..."}]
    # Email/password are optional — the streaming pool will pop a visible
    # browser for the user to log in interactively if no credentials are
    # set, then reuse the cookie. The pipeline cycles through accounts
    # round-robin across the 3 pools (V/S/W) so a single account works
    # too (it just gets used three times).
    @staticmethod
    def _coerce_copilot_account(raw: dict) -> dict | None:
        if not isinstance(raw, dict):
            return None
        account_id = str(raw.get("id") or "").strip()
        if not account_id:
            return None
        return {
            "id": account_id,
            "label": str(raw.get("label") or "").strip(),
            "email": str(raw.get("email") or "").strip(),
            "password": str(raw.get("password") or ""),
        }

    @staticmethod
    def load_copilot_accounts() -> list[dict]:
        raw = Settings._read_value("copilot_accounts", []) or []
        if not isinstance(raw, list):
            return []
        out: list[dict] = []
        seen_ids: set[str] = set()
        for entry in raw:
            normalized = Settings._coerce_copilot_account(entry)
            if normalized is None:
                continue
            if normalized["id"] in seen_ids:
                continue
            seen_ids.add(normalized["id"])
            out.append(normalized)
        return out

    @staticmethod
    def save_copilot_accounts(accounts: list[dict]) -> list[dict]:
        normalized: list[dict] = []
        seen_ids: set[str] = set()
        for raw in accounts or []:
            entry = Settings._coerce_copilot_account(raw)
            if entry is None:
                continue
            if entry["id"] in seen_ids:
                continue
            seen_ids.add(entry["id"])
            normalized.append(entry)
        Settings._write_value("copilot_accounts", normalized)
        return normalized

    @staticmethod
    def list_copilot_accounts_public() -> list[dict]:
        """Return accounts safe for the renderer (no plaintext passwords)."""
        return [
            {
                "id": acc["id"],
                "label": acc["label"],
                "email": acc["email"],
                "has_password": bool(acc.get("password")),
            }
            for acc in Settings.load_copilot_accounts()
        ]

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
        narration_pipeline = Settings._normalize_narration_pipeline(
            settings.get("narration_pipeline")
        )
        stage_pools = narration_pipeline.get("stage_pools") or {}

        def resolve_stage_model(stage: str, fallback: str) -> str:
            pool = stage_pools.get(stage) if isinstance(stage_pools, dict) else {}
            raw_model = pool.get("model") if isinstance(pool, dict) else ""
            model = str(raw_model or "").strip()
            return resolve_model(model) if model else fallback

        vision_model = resolve_stage_model("vision", resolved_main)
        summary_model = resolve_stage_model("summary", resolved_main)
        context_model = resolve_stage_model("context", resolved_main)
        writer_model = resolve_stage_model("writer", resolved_main)
        final_check_model = resolve_stage_model("final_check", resolved_main)
        repair_model = resolve_stage_model("repair", writer_model)

        return {
            "vision_facts": vision_model,
            "text_filter_translate": vision_model,
            "narrator": writer_model,
            "chapter_writer": writer_model,
            "embedding": embedding,
            "crop_agent": resolved_crop,
            "unified_vision_analyzer": vision_model,
            "vision_observer": vision_model,
            "logic": context_model,
            "story_narrator": writer_model,
            "tts_guard": final_check_model,
            "character_registry": context_model,
            "vision": vision_model,
            "unified_vision": vision_model,
            "summary": summary_model,
            "context": context_model,
            "final_check": final_check_model,
            "repair": repair_model,
            "final_text": writer_model,
            "story_narration_writer": writer_model,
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
            "narration_pipeline": Settings._normalize_narration_pipeline(
                settings.get("narration_pipeline")
            ),
            "narration_engine_v3": (
                settings.get("narration_engine_v3", {})
                if isinstance(settings.get("narration_engine_v3"), dict)
                else {}
            ),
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
    def _clamp_omnivoice_num_step(value, default: int = 32) -> int:
        try:
            n = int(value)
        except (TypeError, ValueError):
            return default
        return max(8, min(64, n))

    @staticmethod
    def _clamp_omnivoice_guidance(value, default: float = 2.0) -> float:
        try:
            g = float(value)
        except (TypeError, ValueError):
            return default
        return max(0.0, min(5.0, round(g, 2)))

    @staticmethod
    def _default_tts_tool_defaults() -> dict:
        return {
            "engine": "omnivoice",
            "voice_id": "ngoc_huyen",
            "mode": "per_frame",
            "ref_audio_path": "",
            "ref_text": "",
            "omnivoice_num_step": 32,
            "omnivoice_guidance_scale": 2.0,
        }

    @staticmethod
    def load_tts_tool_defaults() -> dict:
        raw = Settings._read_json_blob("tts_tool_defaults", {})
        base = Settings._default_tts_tool_defaults()
        engine = str(raw.get("engine") or base["engine"]).strip().lower()
        if engine not in ("edge", "google", "vbee", "omnivoice"):
            engine = base["engine"]
        mode = str(raw.get("mode") or base["mode"]).strip().lower()
        if mode not in ("all", "per_frame"):
            mode = base["mode"]
        voice_id = str(raw.get("voice_id") or base["voice_id"]).strip() or base["voice_id"]
        # Tương thích key cũ ``f5_ref_audio_path`` / ``f5_ref_text`` từ settings.json đã ghi.
        ref_audio_path = str(
            raw.get("ref_audio_path") or raw.get("f5_ref_audio_path") or ""
        ).strip()
        ref_text = str(raw.get("ref_text") or raw.get("f5_ref_text") or "").strip()
        omnivoice_num_step = Settings._clamp_omnivoice_num_step(
            raw.get("omnivoice_num_step"), base["omnivoice_num_step"]
        )
        omnivoice_guidance_scale = Settings._clamp_omnivoice_guidance(
            raw.get("omnivoice_guidance_scale"), base["omnivoice_guidance_scale"]
        )
        return {
            "engine": engine,
            "voice_id": voice_id,
            "mode": mode,
            "ref_audio_path": ref_audio_path,
            "ref_text": ref_text,
            "omnivoice_num_step": omnivoice_num_step,
            "omnivoice_guidance_scale": omnivoice_guidance_scale,
        }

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
        eng = str(engine or "").strip().lower()
        if eng not in ("edge", "google", "vbee", "omnivoice"):
            eng = Settings._default_tts_tool_defaults()["engine"]
        m = str(mode or "").strip().lower()
        if m not in ("all", "per_frame"):
            m = Settings._default_tts_tool_defaults()["mode"]
        vid = str(voice_id or "").strip()
        if not vid:
            vid = Settings._default_tts_tool_defaults()["voice_id"]
        base = Settings._default_tts_tool_defaults()
        current = Settings.load_tts_tool_defaults()
        step_src = (
            omnivoice_num_step
            if omnivoice_num_step is not None
            else current.get("omnivoice_num_step", base["omnivoice_num_step"])
        )
        guidance_src = (
            omnivoice_guidance_scale
            if omnivoice_guidance_scale is not None
            else current.get("omnivoice_guidance_scale", base["omnivoice_guidance_scale"])
        )
        out = {
            "engine": eng,
            "voice_id": vid,
            "mode": m,
            "ref_audio_path": str(ref_audio_path or "").strip(),
            "ref_text": str(ref_text or "").strip(),
            "omnivoice_num_step": Settings._clamp_omnivoice_num_step(
                step_src, base["omnivoice_num_step"]
            ),
            "omnivoice_guidance_scale": Settings._clamp_omnivoice_guidance(
                guidance_src, base["omnivoice_guidance_scale"]
            ),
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
    def _default_render_profile() -> dict:
        from app_backend.api.schemas.render_profile import RenderProfile

        return RenderProfile().model_dump()

    @staticmethod
    def _migrate_render_profile_from_legacy() -> dict:
        """Map render_tool_defaults + tts_tool_defaults cu vao RenderProfile moi.

        Chi chay khi key ``render_profile`` trong VA co it nhat 1 trong 2 key
        legacy ton tai thuc su trong settings.json. Neu ca hai deu trong, tra
        ve ``{}`` de schema dung default RenderProfile (engine=edge,...).

        KHONG xoa key cu vi ``/settings/render-tool-defaults`` va
        ``/settings/tts-tool-defaults`` van la alias doc/ghi tuong thich cho
        frontend chua doi sang ``/render/profile``.
        """
        raw_tts = Settings._read_value("tts_tool_defaults", None)
        raw_render = Settings._read_value("render_tool_defaults", None)
        if not isinstance(raw_tts, dict) and not isinstance(raw_render, dict):
            return {}
        legacy_tts = Settings.load_tts_tool_defaults()
        legacy_render = Settings.load_render_tool_defaults()
        return {
            "tts": {
                "engine": legacy_tts.get("engine", "omnivoice"),
                "voice_id": legacy_tts.get("voice_id", ""),
                "ref_audio_path": legacy_tts.get("ref_audio_path", ""),
                "ref_text": legacy_tts.get("ref_text", ""),
                "omnivoice_num_step": legacy_tts.get("omnivoice_num_step"),
                "omnivoice_guidance_scale": legacy_tts.get("omnivoice_guidance_scale"),
            },
            "audio": {
                "frame_silence_seconds": float(legacy_render.get("frame_silence_seconds", 0.35)),
                "master_volume": 1.0,
            },
            "animation": {
                "auto_zoom_enabled": bool(legacy_render.get("auto_zoom_enabled", True)),
            },
            "logo": {
                "enabled": bool(legacy_render.get("logo_enabled", False)),
                "file_path": legacy_render.get("logo_file_path", ""),
                "position": legacy_render.get("logo_position", "br"),
                "margin_px": int(legacy_render.get("logo_margin_px", 16)),
                "max_width_pct": float(legacy_render.get("logo_max_width_pct", 12.0)),
            },
        }

    @staticmethod
    def load_render_profile() -> dict:
        from app_backend.api.schemas.render_profile import RenderProfile

        raw = Settings._read_json_blob("render_profile", None)
        if not isinstance(raw, dict) or not raw:
            raw = Settings._migrate_render_profile_from_legacy()
        validated = RenderProfile.model_validate(raw)
        return validated.model_dump()

    @staticmethod
    def save_render_profile(payload: dict) -> dict:
        """Save profile (da validate). Tra ve profile da clamp/normalize."""
        from app_backend.api.schemas.render_profile import RenderProfile

        validated = RenderProfile.model_validate(payload or {})
        out = validated.model_dump()
        Settings._write_json_blob("render_profile", out)
        return out
