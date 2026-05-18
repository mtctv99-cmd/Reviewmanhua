from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import threading
import time
from io import BytesIO
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

from app_backend.adapters.ai.embedding_factory import build_embedding_model
from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.copilot_engine.client import BuiltinCopilotClient
from app_backend.core.settings import Settings
from app_backend.core.story_context_service import StoryContextService
from app_backend.events.hub import EventHub
from app_backend.services.story_agent_runtime import StoryAgentRuntime

AI_PREFLIGHT_TIMEOUT_SEC = 30
AI_RUNTIME_TIMEOUT_SEC = 300
AI_PREFLIGHT_VISION_TOKEN = "MK42"
AI_PREFLIGHT_VISION_ACCEPT_TOKENS = ("MK42", "MK", "42")


def _assistant_content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, dict):
                chunks.append(str(item.get("text") or item.get("content") or ""))
            elif item:
                chunks.append(str(item))
        return " ".join(chunks)
    if isinstance(content, dict):
        return str(content.get("text") or content.get("content") or "")
    return ""


def _normalize_vision_probe_response(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", str(text or "").upper())


def _is_vision_probe_response_acceptable(text: str) -> bool:
    normalized = _normalize_vision_probe_response(text)
    return any(token in normalized for token in AI_PREFLIGHT_VISION_ACCEPT_TOKENS)


def _build_preflight_vision_probe_data_url() -> str:
    probe = Image.new("RGB", (512, 256), "white")
    draw = ImageDraw.Draw(probe)
    try:
        font = ImageFont.truetype("arial.ttf", 96)
    except Exception:
        font = ImageFont.load_default()
    draw.rectangle([20, 20, 492, 236], outline="black", width=8)
    draw.text((126, 72), AI_PREFLIGHT_VISION_TOKEN, fill="black", font=font)
    probe_buf = BytesIO()
    probe.save(probe_buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(probe_buf.getvalue()).decode("ascii")


class StageRoutingAIClient:
    def __init__(self, default_client: Any, copilot_client: Any, runtime: dict[str, Any]):
        self.default_client = default_client
        self.copilot_client = copilot_client
        self.runtime = runtime
        self.base_url = getattr(default_client, "base_url", "")

    def post_json(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        request_payload = dict(payload or {})
        stage_pool = request_payload.get("_mk_stage_pool")
        provider = ""
        if isinstance(stage_pool, dict):
            provider = str(stage_pool.get("provider") or "").strip().lower()
        model = str(request_payload.get("model") or "").strip().lower()
        if provider == "copilot" or model == "copilot":
            request_payload["model"] = "copilot"
            return self.copilot_client.post_json(endpoint, request_payload)
        return self.default_client.post_json(endpoint, request_payload)

    def get_effective_transport_profile(self) -> str:
        return getattr(self.default_client, "get_effective_transport_profile", lambda: "auto")()

    def get_effective_transport_label(self) -> str:
        return getattr(self.default_client, "get_effective_transport_label", lambda: "AI Router")()


class PipelineService:
    def __init__(self, project_service: Any, event_hub: EventHub | None = None):
        self.logger = logging.getLogger("MKStudio.PipelineService")
        self.project_service = project_service
        self._event_hub = event_hub
        self._pipeline: StoryAgentRuntime | None = None
        self._last_config_hash: str | None = None
        self._last_preflight_hash: str | None = None
        self._last_preflight_ok_at: float = 0.0
        self._init_lock = threading.Lock()

    def _get_config_hash(self, runtime: dict) -> str:
        return hashlib.md5(
            json.dumps(runtime, sort_keys=True).encode(), usedforsecurity=False
        ).hexdigest()

    def _ensure_supported(self, dry_run: bool) -> None:
        if dry_run:
            raise ValueError("dry_run chưa được hỗ trợ trong pipeline hiện tại.")

    def _build_preflight_error_message(self, *, model: str, error: str) -> str:
        runtime = Settings.resolve_ai_runtime()
        base_url = str(runtime.get("base_url") or "").strip() or "chưa cấu hình"
        detail = str(error or "").strip()
        lower = detail.lower()
        if "read timed out" in lower or "timeout" in lower or "timed out" in lower:
            return (
                f"Provider AI không phản hồi sau {AI_PREFLIGHT_TIMEOUT_SEC} giây. "
                f"Kiểm tra provider {base_url} và model {model}. Chi tiết: {detail}"
            )
        return (
            f"Không kiểm tra được provider AI trước khi chạy pipeline. "
            f"Provider: {base_url}; model: {model}. Chi tiết: {detail}"
        )

    def validate_ai_runtime_ready(self) -> None:
        runtime = Settings.resolve_ai_runtime()
        config_hash = self._get_config_hash(runtime)
        if (
            self._last_preflight_hash == config_hash
            and time.monotonic() - self._last_preflight_ok_at < 300
        ):
            return

        models = runtime.get("models", {})
        narrator_model = str(models.get("narrator") or "").strip()
        if not narrator_model:
            raise ValueError("Chưa chọn model AI chính để chạy pipeline.")

        narration_pipeline = runtime.get("narration_pipeline") if isinstance(runtime.get("narration_pipeline"), dict) else {}
        stage_pools = narration_pipeline.get("stage_pools") if isinstance(narration_pipeline.get("stage_pools"), dict) else {}
        uses_stage_copilot = any(
            isinstance(pool, dict) and str(pool.get("provider") or "").strip().lower() == "copilot"
            for pool in stage_pools.values()
        )
        if uses_stage_copilot or narrator_model.lower() == "copilot":
            self._last_preflight_hash = config_hash
            self._last_preflight_ok_at = time.monotonic()
            return

        client = OpenAICompatibleClient(
            base_url=runtime["base_url"],
            api_key=runtime["api_key"],
            transport_profile=str(runtime.get("transport_override") or "").strip() or "auto",
            timeout_sec=AI_PREFLIGHT_TIMEOUT_SEC,
            max_retries=1,
        )
        payload = {
            "model": narrator_model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a health check. Reply with exactly: ok",
                },
                {"role": "user", "content": "ok"},
            ],
            "temperature": 0,
            "max_tokens": 8,
        }
        try:
            client.post_json("/chat/completions", payload)
        except Exception as exc:
            error_text = str(exc)
            raise ValueError(
                self._build_preflight_error_message(model=narrator_model, error=error_text)
            ) from exc
        vision_model = str(models.get("unified_vision_analyzer") or narrator_model).strip()
        vision_payload = {
            "model": vision_model,
            "messages": [
                {
                    "role": "system",
                    "content": "Bạn là endpoint test vision. Hãy đọc mã trong ảnh và chỉ trả lời mã đó.",
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "Trong ảnh có một mã. Chỉ trả lời đúng mã đó, không thêm chữ.",
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": _build_preflight_vision_probe_data_url()},
                        },
                    ],
                },
            ],
            "temperature": 0,
            "max_tokens": 32,
        }
        try:
            vision_response = client.post_json("/chat/completions", vision_payload)
            choices = vision_response.get("choices") if isinstance(vision_response, dict) else None
            message = choices[0].get("message") if isinstance(choices, list) and choices else {}
            content = message.get("content") if isinstance(message, dict) else ""
            content_text = _assistant_content_to_text(content).strip()
            if not _is_vision_probe_response_acceptable(content_text):
                response_snippet = content_text[:160]
                self.logger.warning(
                    "vision_preflight_probe_weak model=%s expected=%s received=%s",
                    vision_model,
                    AI_PREFLIGHT_VISION_TOKEN,
                    response_snippet or "<empty>",
                )
        except Exception as exc:
            error_text = str(exc)
            self.logger.warning(
                "vision_preflight_probe_failed model=%s error=%s", vision_model, error_text
            )
        self._last_preflight_hash = config_hash
        self._last_preflight_ok_at = time.monotonic()

    def _get_copilot_credentials(self) -> tuple[str, str]:
        accounts = Settings._read_value("ai/copilot_accounts", [])
        if isinstance(accounts, list):
            for account in accounts:
                if not isinstance(account, dict) or account.get("enabled") is False:
                    continue
                email = str(account.get("email") or "").strip()
                password = str(account.get("password") or "")
                if email or password:
                    return email, password
        return "", ""

    def get_pipeline(self) -> StoryAgentRuntime:
        runtime = Settings.resolve_ai_runtime()
        config_hash = self._get_config_hash(runtime)
        with self._init_lock:
            if self._pipeline and self._last_config_hash == config_hash:
                return self._pipeline

            copilot_email, copilot_password = self._get_copilot_credentials()
            default_client = OpenAICompatibleClient(
                base_url=runtime["base_url"],
                api_key=runtime["api_key"],
                transport_profile=str(runtime.get("transport_override") or "").strip() or "auto",
                timeout_sec=AI_RUNTIME_TIMEOUT_SEC,
                max_retries=2,
            )
            copilot_client = BuiltinCopilotClient(
                timeout_sec=AI_RUNTIME_TIMEOUT_SEC,
                login_email=copilot_email,
                login_password=copilot_password,
            )
            client = StageRoutingAIClient(default_client, copilot_client, runtime)
            embedding_model = build_embedding_model(
                embedding_field="local",
                client=default_client,
            )
            self._pipeline = StoryAgentRuntime(
                client=client,
                project_manager=self.project_service.manager,
                story_context_service=StoryContextService.get_instance(),
                embedding_model=embedding_model,
                runtime_config=runtime,
            )
            self._last_config_hash = config_hash
            self.logger.info("StoryAgentRuntime initialized preset=%s", runtime.get("preset"))
            return self._pipeline

    async def run_frame(
        self,
        frame_index: int,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Callable | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict:
        self._ensure_supported(dry_run=dry_run)
        pipeline = self.get_pipeline()
        result = await asyncio.to_thread(
            pipeline.run_frame,
            frame_index=frame_index,
            force=force,
            progress_callback=on_progress,
            cancel_check=cancel_check,
        )
        self.project_service.manager.save_project()
        return result

    async def run_batch(
        self,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Callable | None = None,
        cancel_check: Callable[[], bool] | None = None,
        start_frame_index: int = 0,
    ) -> dict:
        self._ensure_supported(dry_run=dry_run)
        pipeline = self.get_pipeline()
        return await asyncio.to_thread(
            pipeline.run_batch,
            force=force,
            progress_callback=on_progress,
            start_frame_index=start_frame_index,
            cancel_check=cancel_check,
        )

    def get_error_frames(self) -> list[int]:
        return self.get_pipeline().get_error_frames()

    def find_continue_review_start_index(self) -> int | None:
        return self.get_pipeline().find_continue_review_start_index()
