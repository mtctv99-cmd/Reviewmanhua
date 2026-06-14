import base64
import logging
import re
from io import BytesIO
from typing import Any

from fastapi import APIRouter
from PIL import Image, ImageDraw, ImageFont

from app_backend.adapters.ai.embedding_factory import (
    build_embedding_model,
    parse_local_embedding_model_id,
)
from app_backend.adapters.ai.openai_compatible_adapter import (
    AIProviderError,
    OpenAICompatibleClient,
    transport_profile_label,
)
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.settings import (
    LoadAIModelsRequest,
    SaveAISettingsRequest,
    SaveCopilotAccountsRequest,
    SaveNarrationStyleRequest,
    SaveRenderToolDefaultsRequest,
    SaveTtsToolDefaultsRequest,
    SaveVbeeTtsRequest,
    TestAISettingsRequest,
)
from app_backend.core.settings import Settings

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


router = APIRouter(prefix="/settings", tags=["settings"])
logger = logging.getLogger("MKStudio.SettingsAPI")


def _validate_ai_settings_payload(payload: SaveAISettingsRequest) -> dict:
    provider_name = payload.provider_name.strip() or "OpenAI Compatible"
    base_url = payload.base_url.strip()
    api_key = payload.api_key.strip()
    models = payload.models.model_dump()

    if not base_url:
        raise ValueError("Hãy nhập Base URL.")

    main_model = str(models.get("main_model") or "").strip()
    crop_model = str(models.get("crop_model") or "").strip() or main_model
    engine_mode = str(payload.engine_mode or "").strip().lower()
    if engine_mode not in {"copilot", "provider"}:
        engine_mode = "copilot"
    out: dict = {
        "provider": "openai_compatible",
        "engine_mode": engine_mode,
        "provider_name": provider_name,
        "base_url": base_url,
        "api_key": api_key,
        "transport_override": str(payload.transport_override or "").strip(),
        "preset": "agent",
        "auto_fallback": bool(payload.auto_fallback),
        "fallback_model": str(payload.fallback_model or "").strip(),
        "reviewer_max_chars": Settings._clamp_reviewer_max_chars(payload.reviewer_max_chars),
        "memory_rag": Settings._normalize_memory_rag(payload.memory_rag.model_dump()),
        "narration_pipeline": Settings._normalize_narration_pipeline(
            payload.narration_pipeline.model_dump()
        ),
        "models": {
            **({"main_model": main_model} if main_model else {}),
            "embedding": "local",
            **({"crop_model": crop_model} if crop_model else {}),
        },
    }
    # Per-site model overrides land here. Skip when the renderer hasn't sent
    # the block (older clients) so we don't wipe call_profiles already on
    # disk — Settings.save_ai_settings deep-merges, but only when the key
    # exists in the payload. Sending the block with empty models is fine,
    # the resolver/adapter falls back to main_model.
    if payload.narration_engine_v3 is not None:
        out["narration_engine_v3"] = payload.narration_engine_v3.model_dump()
    return out


def _build_client(ai_settings: dict) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(
        base_url=ai_settings["base_url"],
        api_key=ai_settings["api_key"],
        transport_profile=str(ai_settings.get("transport_override") or "").strip() or "auto",
        timeout_sec=30,
        max_retries=2,
    )


def _is_provider_blocking_message(message: str) -> bool:
    value = str(message or "").strip().lower()
    if not value:
        return False
    markers = [
        "http_400",
        "[400]",
        "429",
        "500",
        "502",
        "503",
        "504",
        "bad request",
        "invalid request",
        "model is not supported",
        "model not supported",
        "unsupported model",
        "not supported when using",
        "provider temporary error",
        "provider unavailable",
        "provider request failed: 400",
        "too many requests",
        "rate limit",
        "quota",
        "unauthorized",
        "forbidden",
        "invalid api key",
        "model not found",
    ]
    return any(marker in value for marker in markers)


def _skipped_model_test(model_name: str, label: str, reason: str) -> dict:
    return {
        "ok": False,
        "model": model_name,
        "message": f"Bỏ qua test {label}: {reason}",
        "skipped": True,
    }


def _test_connection(client: OpenAICompatibleClient) -> dict:
    probe = client.probe_connection()
    return {
        "ok": bool(probe.get("ok")),
        "message": str(probe.get("message") or ""),
        "transport_profile": str(probe.get("detected_profile") or ""),
        "transport_profile_label": str(
            probe.get("transport_label") or transport_profile_label(probe.get("detected_profile"))
        ),
        "transport_profile_note": str(probe.get("message") or ""),
        "detected_profile": str(probe.get("detected_profile") or ""),
    }


def _test_chat_like_model(
    client: OpenAICompatibleClient,
    model_name: str,
    label: str,
    prompt: str,
) -> dict:
    if not model_name:
        return {"ok": False, "model": "", "message": f"Chưa chọn model cho {label}."}
    try:
        client.post_json(
            "/chat/completions",
            {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": f"Bạn là endpoint test cho {label}."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0,
                "max_tokens": 16,
            },
        )
        return {"ok": True, "model": model_name, "message": "Model phản hồi thành công."}
    except AIProviderError as exc:
        return {"ok": False, "model": model_name, "message": str(exc)}


def _test_vision_model(client: OpenAICompatibleClient, model_name: str) -> dict:
    if not model_name:
        return {"ok": False, "model": "", "message": "Chưa chọn model cho Vision."}
    try:
        response = client.post_json(
            "/chat/completions",
            {
                "model": model_name,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Bạn là endpoint test vision. "
                            "Hãy đọc mã trong ảnh và chỉ trả lời mã đó."
                        ),
                    },
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "Trong ảnh có một mã. "
                                    "Chỉ trả lời đúng mã đó, không thêm chữ."
                                ),
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": _build_preflight_vision_probe_data_url(),
                                },
                            },
                        ],
                    },
                ],
                "temperature": 0,
                "max_tokens": 64,
            },
        )
        choices = response.get("choices") if isinstance(response, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices else {}
        content = message.get("content") if isinstance(message, dict) else ""
        content_text = _assistant_content_to_text(content).strip()
        if not _is_vision_probe_response_acceptable(content_text):
            response_snippet = content_text[:160]
            return {
                "ok": False,
                "model": model_name,
                "message": (
                    "Vision model không xác nhận được ảnh probe "
                    f"(mong đợi {AI_PREFLIGHT_VISION_TOKEN}, nhận: {response_snippet or '<rỗng>'})."
                ),
            }
        return {"ok": True, "model": model_name, "message": "Vision model phản hồi thành công."}
    except AIProviderError as exc:
        return {"ok": False, "model": model_name, "message": str(exc)}


def _test_embedding_model(client: OpenAICompatibleClient, embedding_field: str) -> dict:
    raw = str(embedding_field or "").strip()
    if not raw:
        return {"ok": False, "model": "", "message": "Chưa chọn model cho Embedding."}
    try:
        adapter = build_embedding_model(embedding_field=raw, client=client)
        if adapter is None:
            return {"ok": False, "model": "", "message": "Chưa chọn model cho Embedding."}
        vecs = adapter.embed_texts(["kiểm tra embedding MK Studio"])
        if not vecs or not vecs[0]:
            return {"ok": False, "model": raw, "message": "Embedding trả về vector rỗng."}
        if parse_local_embedding_model_id(raw):
            return {
                "ok": True,
                "model": raw,
                "message": "Embedding local (sentence-transformers) chạy được.",
            }
        return {"ok": True, "model": raw, "message": "Embedding qua API phản hồi thành công."}
    except ImportError as exc:
        return {"ok": False, "model": raw, "message": str(exc)}
    except AIProviderError as exc:
        return {"ok": False, "model": raw, "message": str(exc)}
    except Exception as exc:
        return {"ok": False, "model": raw, "message": str(exc)}


@router.get("/vbee-tts", response_model=ApiResponse)
def get_vbee_tts_settings() -> ApiResponse:
    from app_backend.services.vbee_tts_client import get_effective_vbee_tts_url

    cur = Settings.load_vbee_tts()
    return ApiResponse(
        data={
            "url": get_effective_vbee_tts_url() or cur.get("url") or "",
            "api_key_set": bool((cur.get("api_key") or "").strip()),
            "voices": cur.get("voices") or [],
        }
    )


@router.post("/vbee-tts", response_model=ApiResponse)
def save_vbee_tts_settings(payload: SaveVbeeTtsRequest) -> ApiResponse:
    from app_backend.services.vbee_tts_client import (
        fetch_vbee_voices_from_server,
        get_effective_vbee_tts_url,
    )

    cur = Settings.load_vbee_tts()
    new_url = payload.url or cur.get("url") or ""
    new_api_key = payload.api_key if payload.api_key is not None else (cur.get("api_key") or "")

    voices = []
    if new_url:
        try:
            voices = fetch_vbee_voices_from_server(new_url, new_api_key)
        except Exception as exc:
            raise ValueError(f"Lỗi kết nối đến máy chủ Cloud TTS hoặc API key sai: {exc}")

    Settings.save_vbee_tts(payload.url, payload.api_key, voices=voices, keep_key_if_empty=True)
    cur = Settings.load_vbee_tts()
    return ApiResponse(
        data={
            "url": get_effective_vbee_tts_url() or cur.get("url") or "",
            "api_key_set": bool((cur.get("api_key") or "").strip()),
            "voices": cur.get("voices") or [],
        }
    )

    cur = Settings.load_vbee_tts()
    new_url = payload.url or cur.get("url") or ""
    new_api_key = payload.api_key or cur.get("api_key") or ""

    voices = []
    if new_url and new_api_key:
        try:
            voices = fetch_vbee_voices_from_server(new_url, new_api_key)
        except Exception as exc:
            raise ValueError(f"Lỗi kết nối đến máy chủ Cloud TTS hoặc API key sai: {exc}")

    Settings.save_vbee_tts(payload.url, payload.api_key, voices=voices, keep_key_if_empty=True)
    cur = Settings.load_vbee_tts()
    return ApiResponse(
        data={
            "url": get_effective_vbee_tts_url() or cur.get("url") or "",
            "api_key_set": bool((cur.get("api_key") or "").strip()),
            "voices": cur.get("voices") or [],
        }
    )


@router.get("/tts-tool-defaults", response_model=ApiResponse)
def get_tts_tool_defaults() -> ApiResponse:
    return ApiResponse(data=Settings.load_tts_tool_defaults())


@router.post("/tts-tool-defaults", response_model=ApiResponse)
def save_tts_tool_defaults(payload: SaveTtsToolDefaultsRequest) -> ApiResponse:
    current = Settings.load_tts_tool_defaults()
    saved = Settings.save_tts_tool_defaults(
        engine=payload.engine,
        voice_id=payload.voice_id,
        mode=payload.mode,
        ref_audio_path=(
            payload.ref_audio_path
            if payload.ref_audio_path is not None
            else str(current.get("ref_audio_path") or "")
        ),
        ref_text=(
            payload.ref_text if payload.ref_text is not None else str(current.get("ref_text") or "")
        ),
        omnivoice_num_step=payload.omnivoice_num_step,
        omnivoice_guidance_scale=payload.omnivoice_guidance_scale,
    )
    return ApiResponse(data=saved)


@router.get("/render-tool-defaults", response_model=ApiResponse)
def get_render_tool_defaults() -> ApiResponse:
    return ApiResponse(data=Settings.load_render_tool_defaults())


@router.post("/render-tool-defaults", response_model=ApiResponse)
def save_render_tool_defaults(payload: SaveRenderToolDefaultsRequest) -> ApiResponse:
    saved = Settings.save_render_tool_defaults(
        logo_enabled=payload.logo_enabled,
        logo_file_path=payload.logo_file_path,
        logo_position=payload.logo_position,
        logo_margin_px=payload.logo_margin_px,
        logo_max_width_pct=payload.logo_max_width_pct,
        frame_silence_seconds=payload.frame_silence_seconds,
        auto_zoom_enabled=payload.auto_zoom_enabled,
    )
    return ApiResponse(data=saved)


@router.get("/ai", response_model=ApiResponse)
def get_ai_settings() -> ApiResponse:
    return ApiResponse(data=Settings.load_ai_settings())


@router.get("/copilot-accounts", response_model=ApiResponse)
def list_copilot_accounts() -> ApiResponse:
    """Return Copilot accounts available to the streaming pipeline.

    Passwords are never echoed back — only ``has_password`` so the UI can
    show whether auto-login is configured. Use POST to overwrite.
    """
    return ApiResponse(data={"accounts": Settings.list_copilot_accounts_public()})


@router.post("/copilot-accounts", response_model=ApiResponse)
def save_copilot_accounts(payload: SaveCopilotAccountsRequest) -> ApiResponse:
    """Persist the full list of Copilot accounts.

    The pipeline rotates through these accounts round-robin across the 3
    pools (V/S/W). 1 account → reused 3 times; 2+ accounts → distributed.
    Empty password is accepted: the user can log in via the browser the
    first time the pool opens, and the cookie is reused afterwards.

    Behaviour: each call REPLACES the entire list — the renderer always
    sends the merged final state. To preserve a previously saved password
    when the user did not retype it, the renderer must re-send the old
    password (it never receives it). For now we keep the existing entry's
    password if the incoming one is blank and the id matches.
    """
    incoming = [item.model_dump() for item in payload.accounts]
    existing_by_id = {acc["id"]: acc for acc in Settings.load_copilot_accounts()}
    merged: list[dict] = []
    for entry in incoming:
        prior = existing_by_id.get(str(entry.get("id") or ""))
        if not (entry.get("password") or "") and prior:
            entry = {**entry, "password": prior.get("password") or ""}
        merged.append(entry)
    Settings.save_copilot_accounts(merged)
    return ApiResponse(data={"accounts": Settings.list_copilot_accounts_public()})


@router.post("/ai", response_model=ApiResponse)
def save_ai_settings(payload: SaveAISettingsRequest) -> ApiResponse:
    normalized = _validate_ai_settings_payload(payload)
    copilot_list = None
    if payload.copilot_accounts is not None:
        incoming = [item.model_dump() for item in payload.copilot_accounts]
        existing_by_id = {acc["id"]: acc for acc in Settings.load_copilot_accounts()}
        merged: list[dict] = []
        for entry in incoming:
            prior = existing_by_id.get(str(entry.get("id") or ""))
            if not (entry.get("password") or "") and prior:
                entry = {**entry, "password": prior.get("password") or ""}
            merged.append(entry)
        copilot_list = merged

    Settings.save_ai_settings_and_copilot_accounts(normalized, copilot_list)

    res_data = Settings.load_ai_settings()
    if payload.copilot_accounts is not None:
        res_data["copilot_accounts"] = Settings.list_copilot_accounts_public()

    return ApiResponse(data=res_data)


@router.post("/ai/load-models", response_model=ApiResponse)
def load_ai_models(payload: LoadAIModelsRequest) -> ApiResponse:
    base_url = payload.base_url.strip()
    api_key = payload.api_key.strip()
    transport_override = str(payload.transport_override or "").strip()
    if not base_url:
        raise ValueError("Hãy nhập Base URL trước khi tải model.")

    client = OpenAICompatibleClient(
        base_url=base_url,
        api_key=api_key,
        transport_profile=transport_override or "auto",
        timeout_sec=30,
        max_retries=2,
    )
    try:
        models = client.list_models()
    except AIProviderError as exc:
        raise ValueError(
            f"Không tải được danh sách model. Bạn vẫn có thể nhập tay. Chi tiết: {exc}"
        ) from exc

    if not models:
        raise ValueError("Provider không trả về model nào. Bạn vẫn có thể nhập tay.")

    return ApiResponse(
        data={
            "models": models,
            "count": len(models),
            "transport_profile": client.get_effective_transport_profile(),
            "transport_profile_label": client.get_effective_transport_label(),
            "transport_profile_note": client.get_last_probe_message(),
            "detected_profile": client.get_effective_transport_profile(),
            "transport_label": client.get_effective_transport_label(),
            "message": client.get_last_probe_message(),
        }
    )


@router.post("/ai/test", response_model=ApiResponse)
def test_ai_settings(payload: TestAISettingsRequest) -> ApiResponse:
    try:
        normalized = _validate_ai_settings_payload(payload)
        effective_models = Settings._build_preset_models(normalized)
        client = _build_client(normalized)
        connection = _test_connection(client)
        effective_transport_profile = (
            client.get_effective_transport_profile()
            if hasattr(client, "get_effective_transport_profile")
            else connection.get("transport_profile", "")
        )
        effective_transport_label = (
            client.get_effective_transport_label()
            if hasattr(client, "get_effective_transport_label")
            else ""
        )
        last_probe_message = (
            client.get_last_probe_message() if hasattr(client, "get_last_probe_message") else ""
        )

        main_model = effective_models.get("narrator", "")
        crop_model = effective_models.get("crop_agent", "")
        main_role = _test_chat_like_model(
            client,
            main_model,
            "Model chính",
            "Viết đúng một câu final ngắn để xác nhận model hoạt động.",
        )
        provider_blocked = _is_provider_blocking_message(main_role.get("message", ""))
        skip_reason = (
            "model chính/provider đang lỗi hoặc bị giới hạn, tránh đốt thêm request."
            if provider_blocked
            else ""
        )
        embedding_role = (
            _skipped_model_test("local", "Embedding", skip_reason)
            if provider_blocked
            else _test_embedding_model(client, "local")
        )
        crop_role = (
            _skipped_model_test(crop_model, "Vision/Crop", skip_reason)
            if provider_blocked
            else _test_vision_model(client, crop_model)
        )
        roles = {
            "main_model": main_role,
            "embedding": embedding_role,
            "crop_model": crop_role,
        }
        if not connection["ok"] and any(
            item.get("ok") for key, item in roles.items() if key != "embedding"
        ):
            connection = {
                **connection,
                "ok": True,
                "message": (
                    f"{connection['message']} "
                    f"Nhưng runtime vẫn phản hồi qua {effective_transport_label}."
                ).strip(),
                "transport_profile": effective_transport_profile,
                "transport_profile_label": effective_transport_label,
                "transport_profile_note": last_probe_message,
                "detected_profile": effective_transport_profile,
            }
        all_ok = connection["ok"] and all(item["ok"] for item in roles.values())
        return ApiResponse(
            data={
                "connection": connection,
                "roles": roles,
                "effective_models": {
                    "main_model": effective_models.get("narrator", ""),
                    "embedding": "local",
                    "crop_model": effective_models.get("crop_agent", ""),
                },
                "all_ok": all_ok,
                "transport_profile": effective_transport_profile,
                "transport_profile_label": effective_transport_label,
                "transport_profile_note": last_probe_message,
                "detected_profile": effective_transport_profile,
                "transport_label": effective_transport_label,
            }
        )
    except Exception as exc:
        error_msg = f"Lỗi hệ thống khi test: {str(exc)}"
        logger.exception("ai_settings_test_failed")
        return ApiResponse(
            ok=False,
            error=error_msg,
            data={"all_ok": False, "connection": {"ok": False, "message": error_msg}, "roles": {}},
        )


# ---------------------------------------------------------------------------
# Narration style / genre — Phase 3 / 6 surfaces.
# Stored under top-level ``narration_engine`` in settings.json so the
# streaming pipeline picks them up via ``StreamingPipelineSettings``.
# ---------------------------------------------------------------------------

_ALLOWED_NARRATOR_STYLES = (
    "",  # default — no preset
    "cinematic_dark",
    "dramatic_recap",
    "cold_observer",
    "epic_battle",
)
_ALLOWED_GENRES = (
    "",
    "action",
    "drama",
    "comedy",
    "horror",
    "slice_of_life",
    "battle",
    "psychological",
)
_ALLOWED_NARRATION_MODES = ("scene_beat", "per_frame")


def _read_full_settings_dict() -> dict:
    """Load the raw settings.json so we can patch ``narration_engine``."""
    return dict(Settings._load_json_settings() or {})


def _write_full_settings_dict(data: dict) -> None:
    Settings._save_json_settings(data)


def _read_narration_engine_block() -> dict:
    block = _read_full_settings_dict().get("narration_engine")
    if isinstance(block, dict):
        return block
    return {}


@router.get("/narration-style", response_model=ApiResponse)
def get_narration_style() -> ApiResponse:
    """Return the persisted narrator style / genre / mode for the picker."""
    block = _read_narration_engine_block()
    return ApiResponse(
        data={
            "narrator_style": str(block.get("narrator_style") or ""),
            "genre": str(block.get("genre") or ""),
            "narration_mode": str(block.get("narration_mode") or "scene_beat"),
            "critic_enabled": bool(block.get("critic_enabled", True)),
            "allowed_narrator_styles": list(_ALLOWED_NARRATOR_STYLES),
            "allowed_genres": list(_ALLOWED_GENRES),
            "allowed_narration_modes": list(_ALLOWED_NARRATION_MODES),
        }
    )


@router.post("/narration-style", response_model=ApiResponse)
def save_narration_style(payload: SaveNarrationStyleRequest) -> ApiResponse:
    style = (payload.narrator_style or "").strip()
    genre = (payload.genre or "").strip()
    mode = (payload.narration_mode or "scene_beat").strip() or "scene_beat"

    if style not in _ALLOWED_NARRATOR_STYLES:
        raise ValueError(
            f"narrator_style không hợp lệ: {style!r}. Phải thuộc {_ALLOWED_NARRATOR_STYLES}."
        )
    if genre not in _ALLOWED_GENRES:
        raise ValueError(f"genre không hợp lệ: {genre!r}. Phải thuộc {_ALLOWED_GENRES}.")
    if mode not in _ALLOWED_NARRATION_MODES:
        raise ValueError(
            f"narration_mode không hợp lệ: {mode!r}. Phải thuộc {_ALLOWED_NARRATION_MODES}."
        )

    full = _read_full_settings_dict()
    block = full.get("narration_engine")
    if not isinstance(block, dict):
        block = {}
    block["narrator_style"] = style
    block["genre"] = genre
    block["narration_mode"] = mode
    block["critic_enabled"] = bool(payload.critic_enabled)
    full["narration_engine"] = block
    _write_full_settings_dict(full)

    return ApiResponse(
        data={
            "narrator_style": style,
            "genre": genre,
            "narration_mode": mode,
            "critic_enabled": bool(payload.critic_enabled),
        }
    )
