import logging

from fastapi import APIRouter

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
    SaveRenderToolDefaultsRequest,
    SaveTtsToolDefaultsRequest,
    SaveVbeeTtsRequest,
    TestAISettingsRequest,
)
from app_backend.core.settings import Settings
from app_backend.services.pipeline_service import (
    AI_PREFLIGHT_VISION_TOKEN,
    _assistant_content_to_text,
    _build_preflight_vision_probe_data_url,
    _is_vision_probe_response_acceptable,
)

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
    return {
        "provider": "openai_compatible",
        "provider_name": provider_name,
        "base_url": base_url,
        "api_key": api_key,
        "transport_override": str(payload.transport_override or "").strip(),
        "preset": "agent",
        "auto_fallback": bool(payload.auto_fallback),
        "fallback_model": str(payload.fallback_model or "").strip(),
        "reviewer_max_chars": Settings._clamp_reviewer_max_chars(payload.reviewer_max_chars),
        "memory_rag": Settings._normalize_memory_rag(payload.memory_rag.model_dump()),
        "frames_per_request": max(1, min(10, int(payload.frames_per_request or 1))),
        "models": {
            "main_model": main_model,
            "embedding": "local",
            "crop_model": crop_model,
        },
    }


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
                            "Bạn là endpoint test vision. Hãy đọc mã trong ảnh và chỉ trả lời mã đó."
                        ),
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
            "url": get_effective_vbee_tts_url(),
            "api_key_set": bool((cur.get("api_key") or "").strip()),
        }
    )


@router.post("/vbee-tts", response_model=ApiResponse)
def save_vbee_tts_settings(payload: SaveVbeeTtsRequest) -> ApiResponse:
    from app_backend.services.vbee_tts_client import get_effective_vbee_tts_url

    Settings.save_vbee_tts(payload.url, payload.api_key, keep_key_if_empty=True)
    cur = Settings.load_vbee_tts()
    return ApiResponse(
        data={
            "url": get_effective_vbee_tts_url(),
            "api_key_set": bool((cur.get("api_key") or "").strip()),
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
        f5_model_dir=(
            payload.f5_model_dir
            if payload.f5_model_dir is not None
            else str(current.get("f5_model_dir") or "")
        ),
        f5_ref_audio_path=(
            payload.f5_ref_audio_path
            if payload.f5_ref_audio_path is not None
            else str(current.get("f5_ref_audio_path") or "")
        ),
        f5_ref_text=(
            payload.f5_ref_text
            if payload.f5_ref_text is not None
            else str(current.get("f5_ref_text") or "")
        ),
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


@router.post("/ai", response_model=ApiResponse)
def save_ai_settings(payload: SaveAISettingsRequest) -> ApiResponse:
    normalized = _validate_ai_settings_payload(payload)
    Settings.save_ai_settings(normalized)
    return ApiResponse(data=Settings.load_ai_settings())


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


@router.get("/writer-batch-size")
async def get_writer_batch_size():
    """
    Get current writer batch size.

    Returns:
        ApiResponse with batch_size (25/50/75/100)
    """
    try:
        batch_size = Settings.get_writer_batch_size()
        return ApiResponse(data={"batch_size": batch_size})
    except Exception as exc:
        logger.exception("get_writer_batch_size_failed")
        return ApiResponse(ok=False, error=f"Lỗi khi lấy batch size: {str(exc)}")


@router.post("/writer-batch-size")
async def set_writer_batch_size(payload: dict):
    """
    Set writer batch size.

    Args:
        payload: {"batch_size": 25 | 50 | 75 | 100}

    Returns:
        ApiResponse with updated batch_size
    """
    try:
        batch_size = payload.get("batch_size")

        if batch_size is None:
            return ApiResponse(ok=False, error="Thiếu batch_size trong request")

        # Validate
        if batch_size not in [25, 50, 75, 100]:
            return ApiResponse(
                ok=False,
                error=f"Batch size không hợp lệ: {batch_size}. Phải là 25, 50, 75 hoặc 100"
            )

        # Save
        Settings.set_writer_batch_size(batch_size)

        return ApiResponse(data={"batch_size": batch_size})

    except ValueError as exc:
        return ApiResponse(ok=False, error=str(exc))
    except Exception as exc:
        logger.exception("set_writer_batch_size_failed")
        return ApiResponse(ok=False, error=f"Lỗi khi lưu batch size: {str(exc)}")


@router.get("/vision-chunk-size")
async def get_vision_chunk_size():
    """
    Get current vision chunk size.

    Returns:
        ApiResponse with chunk_size (3/5/10)
    """
    try:
        chunk_size = Settings.get_vision_chunk_size()
        return ApiResponse(data={"chunk_size": chunk_size})
    except Exception as exc:
        logger.exception("get_vision_chunk_size_failed")
        return ApiResponse(ok=False, error=f"Lỗi khi lấy chunk size: {str(exc)}")


@router.post("/vision-chunk-size")
async def set_vision_chunk_size(payload: dict):
    """
    Set vision chunk size.

    Args:
        payload: {"chunk_size": 3 | 5 | 10}

    Returns:
        ApiResponse with updated chunk_size
    """
    try:
        chunk_size = payload.get("chunk_size")

        if chunk_size is None:
            return ApiResponse(ok=False, error="Thiếu chunk_size trong request")

        # Validate
        if chunk_size not in [3, 5, 10]:
            return ApiResponse(
                ok=False,
                error=f"Chunk size không hợp lệ: {chunk_size}. Phải là 3, 5 hoặc 10"
            )

        # Save
        Settings.set_vision_chunk_size(chunk_size)

        return ApiResponse(data={"chunk_size": chunk_size})

    except ValueError as exc:
        return ApiResponse(ok=False, error=str(exc))
    except Exception as exc:
        logger.exception("set_vision_chunk_size_failed")
        return ApiResponse(ok=False, error=f"Lỗi khi lưu chunk size: {str(exc)}")
