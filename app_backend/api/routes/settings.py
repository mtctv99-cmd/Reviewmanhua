import requests
from fastapi import APIRouter

from app_backend.adapters.ai.openai_compatible_adapter import (
    AIProviderError,
    OpenAICompatibleClient,
)
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.settings import (
    LoadAIModelsRequest,
    SaveAISettingsRequest,
    TestAISettingsRequest,
)
from app_backend.core.settings import Settings

router = APIRouter(prefix="/settings", tags=["settings"])


def _validate_ai_settings_payload(payload: SaveAISettingsRequest) -> dict:
    provider_name = payload.provider_name.strip()
    base_url = payload.base_url.strip()
    api_key = payload.api_key.strip()
    preset = payload.preset.strip().lower() or "balanced"
    if preset not in {"fast", "balanced", "best_quality"}:
        raise ValueError("Preset không hợp lệ.")

    models = payload.models.model_dump()

    if not provider_name:
        raise ValueError("Hãy nhập tên provider.")
    if not base_url:
        raise ValueError("Hãy nhập Base URL.")

    return {
        "provider": "openai_compatible",
        "provider_name": provider_name,
        "base_url": base_url,
        "api_key": api_key,
        "preset": preset,
        "auto_fallback": bool(payload.auto_fallback),
        "fallback_model": str(payload.fallback_model or "").strip(),
        "models": {
            "vision_facts": str(models.get("vision_facts") or "").strip(),
            "text_filter_translate": str(models.get("text_filter_translate") or "").strip(),
            "narrator": str(models.get("narrator") or "").strip(),
            "chapter_writer": str(models.get("chapter_writer") or "").strip(),
            "embedding": str(models.get("embedding") or "").strip(),
            "crop_agent": str(models.get("crop_agent") or "").strip(),
        },
    }


def _build_client(ai_settings: dict) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(
        base_url=ai_settings["base_url"],
        api_key=ai_settings["api_key"],
        timeout_sec=30,
    )


def _test_connection(ai_settings: dict) -> dict:
    headers = {}
    if ai_settings["api_key"]:
        headers["Authorization"] = f"Bearer {ai_settings['api_key']}"
    try:
        response = requests.get(
            ai_settings["base_url"],
            headers=headers,
            timeout=15,
            allow_redirects=True,
        )
        return {"ok": True, "message": f"Server phản hồi HTTP {response.status_code}."}
    except requests.RequestException as exc:
        return {"ok": False, "message": f"Không kết nối được tới provider: {exc}"}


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
        return {"ok": False, "model": "", "message": "Chưa chọn model cho Vision Facts."}
    try:
        client.post_json(
            "/chat/completions",
            {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": "Bạn chỉ cần xác nhận ngắn gọn rằng ảnh đã được nhận."},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Nếu đọc được ảnh thì trả lời OK."},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9VE3d2QAAAAASUVORK5CYII="
                                },
                            },
                        ],
                    },
                ],
                "temperature": 0,
                "max_tokens": 12,
            },
        )
        return {"ok": True, "model": model_name, "message": "Vision model phản hồi thành công."}
    except AIProviderError as exc:
        return {"ok": False, "model": model_name, "message": str(exc)}


def _test_embedding_model(client: OpenAICompatibleClient, model_name: str) -> dict:
    if not model_name:
        return {"ok": False, "model": "", "message": "Chưa chọn model cho Embedding."}
    try:
        client.post_json("/embeddings", {"model": model_name, "input": ["test embedding connection"]})
        return {"ok": True, "model": model_name, "message": "Embedding model phản hồi thành công."}
    except AIProviderError as exc:
        return {"ok": False, "model": model_name, "message": str(exc)}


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
    if not base_url:
        raise ValueError("Hãy nhập Base URL trước khi tải model.")

    client = OpenAICompatibleClient(base_url=base_url, api_key=api_key, timeout_sec=30)
    try:
        models = client.list_models()
    except AIProviderError as exc:
        raise ValueError(f"Không tải được danh sách model. Bạn vẫn có thể nhập tay. Chi tiết: {exc}") from exc

    if not models:
        raise ValueError("Provider không trả về model nào. Bạn vẫn có thể nhập tay.")

    return ApiResponse(data={"models": models, "count": len(models)})


@router.post("/ai/test", response_model=ApiResponse)
def test_ai_settings(payload: TestAISettingsRequest) -> ApiResponse:
    normalized = _validate_ai_settings_payload(payload)
    effective_models = Settings._build_preset_models(normalized)
    connection = _test_connection(normalized)
    empty_roles = {
        "vision_facts": {"ok": False, "model": effective_models["vision_facts"], "message": "Bỏ qua do lỗi kết nối."},
        "text_filter_translate": {"ok": False, "model": effective_models["text_filter_translate"], "message": "Bỏ qua do lỗi kết nối."},
        "narrator": {"ok": False, "model": effective_models["narrator"], "message": "Bỏ qua do lỗi kết nối."},
        "chapter_writer": {"ok": False, "model": effective_models["chapter_writer"], "message": "Bỏ qua do lỗi kết nối."},
        "embedding": {"ok": False, "model": effective_models["embedding"], "message": "Bỏ qua do lỗi kết nối."},
        "crop_agent": {"ok": False, "model": effective_models["crop_agent"], "message": "Bỏ qua do lỗi kết nối."},
    }
    if not connection["ok"]:
        return ApiResponse(data={"connection": connection, "roles": empty_roles, "effective_models": effective_models, "all_ok": False})

    client = _build_client(normalized)
    roles = {
        "vision_facts": _test_vision_model(client, effective_models["vision_facts"]),
        "text_filter_translate": _test_chat_like_model(
            client,
            effective_models["text_filter_translate"],
            "Text Filter & Translate",
            "Trả lời đúng một từ: FILTER_OK",
        ),
        "narrator": _test_chat_like_model(
            client,
            effective_models["narrator"],
            "Narrator",
            "Viết đúng một câu: Người kể đã sẵn sàng.",
        ),
        "chapter_writer": _test_chat_like_model(
            client,
            effective_models["chapter_writer"],
            "Chapter Writer",
            "Viết đúng một câu: Chương truyện đang được kết nối.",
        ),
        "embedding": _test_embedding_model(client, effective_models["embedding"]),
        "crop_agent": _test_vision_model(client, effective_models["crop_agent"]),
    }
    all_ok = connection["ok"] and all(item["ok"] for item in roles.values())
    return ApiResponse(data={"connection": connection, "roles": roles, "effective_models": effective_models, "all_ok": all_ok})
