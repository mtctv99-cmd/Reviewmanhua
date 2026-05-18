from __future__ import annotations

import base64
import json
import re
from io import BytesIO
from typing import Any

try:
    from PIL import Image
except Exception:  # pragma: no cover - Pillow is an optional runtime guard here.
    Image = None  # type: ignore[assignment]

from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError
from app_backend.services.story_agent._image_utils import _infer_mime_type, _read_image_b64
from app_backend.services.story_agent._text_utils import (
    _assistant_content_to_text,
    _json_loads_safe,
    _json_text_looks_truncated,
    _safe_text,
    _salvage_partial_json_object,
)


def _ai_image_profiles(runtime: dict[str, Any], safe_runtime_int) -> list[tuple[int, int]]:
    primary_side = safe_runtime_int(
        runtime.get("ai_image_max_side"),
        default=1536,
        min_value=512,
        max_value=4096,
    )
    primary_quality = safe_runtime_int(
        runtime.get("ai_image_quality"),
        default=82,
        min_value=45,
        max_value=95,
    )
    candidates = [
        (primary_side, primary_quality),
        (min(primary_side, 1024), min(primary_quality, 74)),
        (min(primary_side, 768), min(primary_quality, 68)),
    ]
    profiles: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for side, quality in candidates:
        item = (max(512, side), max(45, quality))
        if item not in seen:
            profiles.append(item)
            seen.add(item)
    return profiles


def _prepare_image_data_url(
    image_path: str,
    *,
    max_side: int,
    quality: int,
    logger,
) -> str:
    if Image is not None:
        try:
            with Image.open(image_path) as source:
                if getattr(source, "is_animated", False):
                    source.seek(0)
                image = source.copy()
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            if image.mode != "RGB":
                image = image.convert("RGB")
            output = BytesIO()
            image.save(output, format="JPEG", quality=quality, optimize=True)
            encoded = base64.b64encode(output.getvalue()).decode("utf-8")
            return f"data:image/jpeg;base64,{encoded}"
        except Exception as exc:
            logger.debug(
                "ai_image_compact_failed path=%s max_side=%s quality=%s error=%s",
                image_path,
                max_side,
                quality,
                exc,
            )
    return f"data:{_infer_mime_type(image_path)};base64,{_read_image_b64(image_path)}"


def _tool_model(runtime: dict[str, Any], tool_name: str) -> str:
    return str(runtime.get("models", {}).get(tool_name) or "").strip()


def _stage_for_tool(tool_name: str) -> str:
    name = _safe_text(tool_name)
    vision_tools = {"vision", "unified_vision", "unified_vision_analyzer", "vision_observer"}
    if name in vision_tools:
        return "vision"
    if name in {"summary"}:
        return "summary"
    if name in {"logic", "character_registry", "context"}:
        return "context"
    if name in {"tts_guard", "final_check"}:
        return "final_check"
    if name == "repair":
        return "repair"
    return "writer"


def _stage_pool_metadata(runtime: dict[str, Any], tool_name: str) -> dict[str, Any]:
    pipeline = runtime.get("narration_pipeline")
    pipeline_dict = pipeline if isinstance(pipeline, dict) else {}
    stage_pools = pipeline_dict.get("stage_pools")
    stage_pools_dict = stage_pools if isinstance(stage_pools, dict) else {}
    stage = _stage_for_tool(tool_name)
    pool = stage_pools_dict.get(stage)
    pool_dict = pool if isinstance(pool, dict) else {}
    provider = _safe_text(pool_dict.get("provider"))
    tool_model = _tool_model(runtime, tool_name)
    if not provider and tool_model:
        for candidate in stage_pools_dict.values():
            if not isinstance(candidate, dict):
                continue
            candidate_provider = _safe_text(candidate.get("provider"))
            candidate_model = _safe_text(candidate.get("model"))
            if candidate_provider == "copilot" and candidate_model == tool_model:
                provider = "copilot"
                break
    pool_key = _safe_text(pool_dict.get("pool_key")) or f"narration:{stage}"
    return {
        "stage": stage,
        "pool_key": pool_key,
        "profile": _safe_text(pool_dict.get("profile")),
        "provider": provider,
        "browser_visible": bool(pipeline_dict.get("browser_visible")),
    }


def _salvage_writer_json(raw_text: str, model_name: str) -> dict[str, Any] | None:
    raw = str(raw_text or "").strip()
    object_start = raw.find("{")
    if object_start > 0:
        raw = raw[object_start:].strip()
    if not raw.startswith("{") or '"text_tts"' not in raw:
        return None
    match = re.search(r'"text_tts"\s*:\s*"(?P<text>[\s\S]*?)"\s*,\s*"used_character_refs"', raw)
    if not match:
        return None
    text_tts = match.group("text").replace('\\"', '"').strip()
    if not text_tts:
        return None
    composition_match = re.search(r'"composition_mode"\s*:\s*"([^"]+)"', raw)
    confidence_match = re.search(r'"writer_confidence"\s*:\s*"([^"]+)"', raw)
    reasoning_match = re.search(r'"reasoning_short"\s*:\s*"([\s\S]*?)"\s*,\s*"flags"', raw)
    return {
        "text_tts": text_tts,
        "used_character_refs": {},
        "composition_mode": composition_match.group(1) if composition_match else "narration_plus_quote",
        "writer_confidence": confidence_match.group(1) if confidence_match else "medium",
        "reasoning_short": reasoning_match.group(1).strip() if reasoning_match else "",
        "flags": ["json_quote_salvaged"],
        "_model": model_name,
    }


def _fallback_candidates(runtime: dict[str, Any], tool_name: str) -> list[str]:
    candidates: list[str] = []
    fallback_model = str(runtime.get("fallback_model") or "").strip()
    primary = _tool_model(runtime, tool_name)
    if runtime.get("auto_fallback") and fallback_model and fallback_model != primary:
        candidates.append(fallback_model)
    narrator = _tool_model(runtime, "narrator")
    if runtime.get("auto_fallback") and narrator and narrator not in {primary, fallback_model}:
        candidates.append(narrator)
    return candidates


def _build_chat_content(
    user_payload: dict[str, Any] | str,
    image_paths: list[str],
    *,
    max_side: int,
    quality: int,
    logger,
) -> str | list[dict[str, Any]]:
    if not image_paths:
        if isinstance(user_payload, str):
            return user_payload
        return json.dumps(user_payload, ensure_ascii=False)
    payload_text = (
        user_payload
        if isinstance(user_payload, str)
        else json.dumps(user_payload, ensure_ascii=False)
    )
    if isinstance(user_payload, dict):
        payload_text = (
            f"<DATA_PAYLOAD>\n{payload_text}\n</DATA_PAYLOAD>\n\n"
            f"!!! LỜI NHẮC QUAN TRỌNG TỪ HỆ THỐNG !!!\n"
            f"Nhiệm vụ của bạn là phân tích dữ liệu trên và TRẢ VỀ ĐÚNG MỘT JSON OBJECT. "
            f"KHÔNG thêm phần mở bài hay kết bài. Bắt đầu output của bạn NGAY LẬP TỨC bằng ký tự {{ và kết thúc bằng }}."
        )
    content: list[dict[str, Any]] = [{"type": "text", "text": payload_text}]
    for index, current_image_path in enumerate(image_paths, start=1):
        content.append({"type": "text", "text": f"Image attachment {index}: {current_image_path}"})
        content.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": _prepare_image_data_url(
                        current_image_path,
                        max_side=max_side,
                        quality=quality,
                        logger=logger,
                    )
                },
            }
        )
    return content


def _chat_json(
    *,
    runtime: dict[str, Any],
    client,
    logger,
    safe_runtime_int,
    tool_name: str,
    system: str,
    user_payload: dict[str, Any] | str,
    image_path: str | None = None,
    image_paths: list[str] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 900,
    allow_fallback: bool = False,
    model_override: str | None = None,
    tool_model_fn=None,
    fallback_candidates_fn=None,
    ai_image_profiles_fn=None,
    build_chat_content_fn=None,
) -> dict[str, Any]:
    resolved_tool_model = tool_model_fn or (lambda name: _tool_model(runtime, name))
    resolved_fallback_candidates = fallback_candidates_fn or (
        lambda name: _fallback_candidates(runtime, name)
    )
    resolved_ai_image_profiles = ai_image_profiles_fn or (
        lambda: _ai_image_profiles(runtime, safe_runtime_int)
    )
    resolved_build_chat_content = build_chat_content_fn or (
        lambda payload, paths, *, max_side, quality: _build_chat_content(
            payload,
            paths,
            max_side=max_side,
            quality=quality,
            logger=logger,
        )
    )
    primary_model = _safe_text(model_override or resolved_tool_model(tool_name))
    model_candidates = [primary_model]
    if allow_fallback:
        model_candidates.extend(resolved_fallback_candidates(tool_name))
    system_with_json_contract = (
        f"{_safe_text(system)}\n\n"
        "--- LƯU Ý TỐI QUAN TRỌNG ---\n"
        "Bạn LÀ MỘT API SERVER. Bạn KHÔNG có khả năng giao tiếp ngôn ngữ tự nhiên bên ngoài JSON.\n"
        "Bạn CHỈ ĐƯỢC PHÉP TRẢ VỀ ĐÚNG MỘT OBJECT JSON DUY NHẤT. Bắt đầu ngay bằng dấu '{' và kết thúc bằng dấu '}'.\n"
        "TUYỆT ĐỐI KHÔNG giải thích, KHÔNG chào hỏi, KHÔNG có thought process, KHÔNG markdown code block. Nếu bạn viết bất kỳ chữ nào bên ngoài JSON, hệ thống sẽ sập."
    ).strip()
    max_json_repair_attempts = safe_runtime_int(
        runtime.get("json_repair_attempts"),
        default=1,
        min_value=0,
        max_value=2,
    )
    errors: list[str] = []
    for model_name in [item for item in model_candidates if item]:
        effective_image_paths = [item for item in (image_paths or []) if _safe_text(item)]
        if image_path and not effective_image_paths:
            effective_image_paths = [image_path]
        image_profiles = resolved_ai_image_profiles() if effective_image_paths else [(1536, 82)]
        for profile_index, (image_max_side, image_quality) in enumerate(image_profiles):
            token_budget = max_tokens
            json_repair_attempt = 0
            try:
                while True:
                    content = resolved_build_chat_content(
                        user_payload,
                        effective_image_paths,
                        max_side=image_max_side,
                        quality=image_quality,
                    )
                    response = client.post_json(
                        "/chat/completions",
                        {
                            "model": model_name,
                            "_mk_stage_pool": _stage_pool_metadata(runtime, tool_name),
                            "response_format": {"type": "json_object"},
                            "messages": [
                                {"role": "system", "content": system_with_json_contract},
                                {
                                    "role": "user",
                                    "content": "Tôi chuẩn bị gửi dữ liệu (text/image) và yêu cầu bạn phân tích. BẠN PHẢI TRẢ VỀ DUY NHẤT 1 JSON OBJECT THEO SCHEMA CỦA TÔI. KHÔNG ĐƯỢC sinh ra bất kỳ ký tự nào khác ngoài JSON. Bạn đã hiểu rõ chưa?",
                                },
                                {
                                    "role": "assistant",
                                    "content": "Tôi đã hiểu rõ. Tôi là một API Server thuần túy. Tôi sẽ CHỈ trả về dữ liệu định dạng JSON hợp lệ, tuân thủ chính xác schema được yêu cầu. Tôi sẽ KHÔNG bao giờ sinh ra bất kỳ văn bản, lời giải thích, hay markdown blocks nào ngoài JSON.",
                                },
                                {"role": "user", "content": content},
                            ],
                            "temperature": temperature,
                            "max_tokens": token_budget,
                        },
                    )
                    raw_text = ""
                    finish_reason = ""
                    choices = response.get("choices") if isinstance(response, dict) else None
                    if isinstance(choices, list) and choices:
                        choice = choices[0] if isinstance(choices[0], dict) else {}
                        finish_reason = _safe_text(choice.get("finish_reason"))
                        message = choice.get("message") or {}
                        raw_text = _assistant_content_to_text(message.get("content"))
                    parsed = _json_loads_safe(raw_text, None)
                    if isinstance(parsed, dict):
                        parsed["_model"] = model_name
                        return parsed
                    snippet = re.sub(r"\s+", " ", raw_text)[:500]
                    salvaged = _salvage_partial_json_object(raw_text)
                    if isinstance(salvaged, dict):
                        salvaged["_model"] = model_name
                        logger.warning(
                            "agent_tool_partial_json_salvaged tool=%s model=%s finish_reason=%s raw_len=%s max_tokens=%s keys=%s snippet=%s",
                            tool_name,
                            model_name,
                            finish_reason or "unknown",
                            len(raw_text),
                            token_budget,
                            ",".join(sorted(salvaged.keys())[:8]),
                            snippet,
                        )
                        return salvaged
                    if tool_name in {"story_narration_writer", "narrator", "story_narrator", "repair"}:
                        writer_salvaged = _salvage_writer_json(raw_text, model_name)
                        if isinstance(writer_salvaged, dict):
                            logger.warning(
                                "agent_tool_writer_json_salvaged tool=%s model=%s finish_reason=%s raw_len=%s snippet=%s",
                                tool_name,
                                model_name,
                                finish_reason or "unknown",
                                len(raw_text),
                                snippet,
                            )
                            return writer_salvaged
                    if (
                        json_repair_attempt < max_json_repair_attempts
                        and _json_text_looks_truncated(raw_text, finish_reason)
                    ):
                        json_repair_attempt += 1
                        next_budget = min(max(token_budget * 2, token_budget + 1000), 8000)
                        if next_budget > token_budget:
                            logger.warning(
                                "agent_tool_invalid_json_retry tool=%s model=%s finish_reason=%s raw_len=%s max_tokens=%s next_max_tokens=%s snippet=%s",
                                tool_name,
                                model_name,
                                finish_reason or "unknown",
                                len(raw_text),
                                token_budget,
                                next_budget,
                                snippet,
                            )
                            token_budget = next_budget
                            continue
                    logger.warning(
                        "agent_tool_invalid_json tool=%s model=%s finish_reason=%s raw_len=%s max_tokens=%s snippet=%s",
                        tool_name,
                        model_name,
                        finish_reason or "unknown",
                        len(raw_text),
                        token_budget,
                        snippet,
                    )
                    if len(raw_text.strip()) > 5:
                        cleaned = re.sub(
                            r"<think>.*?</think>",
                            "",
                            raw_text.strip(),
                            flags=re.IGNORECASE | re.DOTALL,
                        ).strip()
                        cleaned = re.sub(
                            r"```(?:json)?\s*(.*?)\s*```",
                            r"\1",
                            cleaned,
                            flags=re.IGNORECASE | re.DOTALL,
                        ).strip()
                        cleaned = re.sub(
                            r"^\*\*[^*]+\*\*\s*:?\s*", "", cleaned, flags=re.IGNORECASE
                        )
                        cleaned = re.sub(
                            r"^(Phân tích|Tóm tắt|Caption|Narrator|Text|Kết quả|Observation)[^:]*:\s*",
                            "",
                            cleaned,
                            flags=re.IGNORECASE,
                        )

                        if tool_name in ("narrator", "story_narrator"):
                            return {
                                "narration_text": cleaned,
                                "composition_mode": "narration_only",
                                "_model": model_name,
                            }
                        elif tool_name in (
                            "vision",
                            "unified_vision",
                            "unified_vision_analyzer",
                            "vision_observer",
                        ):
                            return {
                                "scene_context": cleaned,
                                "text_blocks": [],
                                "focus_point": "unknown",
                                "page_visual_reading": cleaned,  # Backward compatibility
                                "_model": model_name,
                            }
                        elif tool_name == "logic":
                            return {
                                "continuity_hint": cleaned,
                                "scene_delta": {},
                                "_model": model_name,
                            }
                        elif tool_name == "tts_guard":
                            return {"text": cleaned, "_model": model_name}
                    errors.append(f"{model_name}: invalid_json")
                    break
            except AIProviderError as exc:
                logger.warning(
                    "agent_tool_failed tool=%s model=%s image_profile=%sx%s error=%s",
                    tool_name,
                    model_name,
                    image_max_side,
                    image_quality,
                    exc,
                )
                errors.append(f"{model_name}: {exc}")
                if (
                    effective_image_paths
                    and exc.error_code == "http_413"
                    and profile_index < len(image_profiles) - 1
                ):
                    continue
                break
    raise AIProviderError(
        f"{tool_name} failed: {' | '.join(errors) if errors else 'no_model_configured'}",
        error_code="agent_tool_failed",
        retryable=False,
    )


__all__ = [
    "_ai_image_profiles",
    "_build_chat_content",
    "_chat_json",
    "_fallback_candidates",
    "_prepare_image_data_url",
    "_tool_model",
]
