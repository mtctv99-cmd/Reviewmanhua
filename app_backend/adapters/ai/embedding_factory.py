from __future__ import annotations

import logging
import warnings

from app_backend.adapters.ai.openai_compatible_adapter import (
    OpenAICompatibleClient,
    OpenAICompatibleEmbeddingAdapter,
)
from app_backend.core.ports.ai_ports import EmbeddingModelPort

LOGGER = logging.getLogger("MKStudio.EmbeddingFactory")

# ONNX đa ngôn ngữ (~0.22GB lần đầu tải); phù hợp Việt + Hàn/Trung/Nhật trong truyện.
DEFAULT_LOCAL_EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
LOCAL_EMBEDDING_MODEL_ALIASES = {
    "harrier-270m": DEFAULT_LOCAL_EMBEDDING_MODEL,
    "harrier-0.6b": DEFAULT_LOCAL_EMBEDDING_MODEL,
    "harrier-27b": DEFAULT_LOCAL_EMBEDDING_MODEL,
}


def _normalize_local_embedding_model_id(model_id: str) -> str:
    cleaned = str(model_id or "").strip()
    if not cleaned:
        return DEFAULT_LOCAL_EMBEDDING_MODEL
    return LOCAL_EMBEDDING_MODEL_ALIASES.get(cleaned.lower(), cleaned)


def canonicalize_local_embedding_field(embedding_field: str) -> str:
    """
    Chuẩn hóa field local để lưu settings ổn định.

    - ``local`` / alias Harrier cũ → ``local`` (dùng model mặc định).
    - ``local:<model_id>`` hợp lệ → giữ nguyên ``local:<model_id>``.
    """
    raw = str(embedding_field or "").strip()
    if not raw:
        return "local"
    low = raw.lower()
    if low == "local":
        return "local"
    if not low.startswith("local:"):
        return raw

    normalized_model_id = _normalize_local_embedding_model_id(raw[6:].strip())
    if normalized_model_id == DEFAULT_LOCAL_EMBEDDING_MODEL:
        return "local"
    return f"local:{normalized_model_id}"


def parse_local_embedding_model_id(embedding_field: str) -> str | None:
    """
    Trả về id model fastembed nếu user chọn embedding local.

    - ``local`` → model mặc định đa ngôn ngữ.
    - ``local:<model_id>`` → model trong TextEmbedding.list_supported_models().
    """
    raw = str(embedding_field or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if low == "local":
        return DEFAULT_LOCAL_EMBEDDING_MODEL
    if low.startswith("local:"):
        rest = raw[6:].strip()
        return _normalize_local_embedding_model_id(rest)
    return None


class FastEmbedLocalEmbeddingAdapter(EmbeddingModelPort):
    """Embedding local qua fastembed (ONNX); lần đầu chạy tải model vào cache."""

    def __init__(self, model_name: str) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise ImportError("Cần fastembed cho embedding local: pip install fastembed") from exc

        self.model_id = model_name
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message=(
                    r"The model sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 now uses mean pooling.*"
                ),
                category=UserWarning,
            )
            self._embed = TextEmbedding(model_name=model_name)
        LOGGER.info("local_embedding:ready model=%s", model_name)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for row in self._embed.embed(texts):
            vectors.append([float(x) for x in row.tolist()])
        if len(vectors) != len(texts):
            raise RuntimeError(
                f"fastembed: {len(vectors)} vector / {len(texts)} câu ({self.model_id})"
            )
        return vectors


def ensure_local_embedding_warmup() -> None:
    """
    Gọi khi khởi động backend: nếu cấu hình dùng embedding local (local / local:...),
    tải/cache model ONNX qua fastembed (lần đầu có thể mất vài phút).
    """
    try:
        from app_backend.core.settings import Settings
    except Exception as exc:
        LOGGER.warning("local_embedding:warmup_skip settings import: %s", exc)
        return

    settings = Settings.load_ai_settings()
    raw = str((settings.get("models") or {}).get("embedding") or "").strip()
    local_id = parse_local_embedding_model_id(raw)
    if local_id is None:
        LOGGER.info("local_embedding:warmup_skip embedding=%r (không phải chế độ local)", raw)
        return

    try:
        from fastembed import TextEmbedding
    except ImportError:
        LOGGER.warning("local_embedding:warmup_skip chưa cài fastembed — pip install fastembed")
        return

    try:
        LOGGER.info("local_embedding:warmup_start model=%s", local_id)
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message=(
                    r"The model sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 now uses mean pooling.*"
                ),
                category=UserWarning,
            )
            _ = TextEmbedding(model_name=local_id)
        LOGGER.info("local_embedding:warmup_ok model=%s", local_id)
    except Exception as exc:
        LOGGER.warning("local_embedding:warmup_failed model=%s error=%s", local_id, exc)


def build_embedding_model(
    *,
    embedding_field: str,
    client: OpenAICompatibleClient,
) -> EmbeddingModelPort | None:
    """``local`` / ``local:...`` hoặc tên model trên endpoint ``/embeddings``."""
    name = str(embedding_field or "").strip()
    if not name:
        return None

    local_id = parse_local_embedding_model_id(name)
    if local_id is not None:
        return FastEmbedLocalEmbeddingAdapter(local_id)

    return OpenAICompatibleEmbeddingAdapter(client=client, model=name)
