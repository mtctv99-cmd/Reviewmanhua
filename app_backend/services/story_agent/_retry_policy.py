from __future__ import annotations

from typing import Any

from app_backend.services.story_agent._text_utils import _safe_text


def _frame_error_should_retry(error: str) -> bool:
    if "invalid_json" in _safe_text(error).lower():
        return False
    if _is_temporary_provider_error(error):
        return True
    if _is_permanent_provider_error(error):
        return False
    return not _is_provider_blocking_error(error)


def _is_temporary_provider_error(error: str) -> bool:
    value = _safe_text(error).lower()
    if not value:
        return False
    temporary_markers = [
        "http_429",
        "network_unavailable",
        "http_500",
        "http_502",
        "http_503",
        "http_504",
        "provider temporary error",
        "provider unavailable",
        "provider request failed: 500",
        "provider request failed: 502",
        "provider request failed: 503",
        "provider request failed: 504",
        "temporary error: 429",
        "temporary error: 500",
        "temporary error: 502",
        "temporary error: 503",
        "temporary error: 504",
        "too many requests",
        "rate limit",
        "quota",
        "bad gateway",
        "service unavailable",
        "gateway timeout",
    ]
    return any(marker in value for marker in temporary_markers)


def _is_permanent_provider_error(error: str) -> bool:
    value = _safe_text(error).lower()
    if not value:
        return False
    permanent_markers = [
        "http_400",
        "http_401",
        "http_403",
        "http_404",
        "http_413",
        "provider request failed: 400",
        "provider request failed: 401",
        "provider request failed: 403",
        "provider request failed: 404",
        "provider request failed: 413",
        "[400]",
        "[401]",
        "[403]",
        "[404]",
        "[413]",
        "bad request",
        "invalid request",
        "no_model_configured",
        "request entity too large",
        "model is not supported",
        "model not supported",
        "unsupported model",
        "not supported when using",
        "unauthorized",
        "forbidden",
        "invalid api key",
        "invalid_api_key",
        "model not found",
    ]
    return any(marker in value for marker in permanent_markers)


def _is_provider_blocking_error(error: str) -> bool:
    value = _safe_text(error).lower()
    if not value:
        return False
    provider_markers = [
        "http_400",
        "http_401",
        "http_403",
        "http_404",
        "http_413",
        "http_429",
        "network_unavailable",
        "no_model_configured",
        "provider request failed: 400",
        "provider request failed: 401",
        "provider request failed: 403",
        "provider request failed: 404",
        "provider request failed: 413",
        "provider temporary error",
        "provider unavailable",
        "provider temporary error: 429",
        "bad request",
        "invalid request",
        "request entity too large",
        "model is not supported",
        "model not supported",
        "unsupported model",
        "not supported when using",
        "too many requests",
        "rate limit",
        "quota",
        "unauthorized",
        "forbidden",
        "invalid api key",
        "invalid_api_key",
        "model not found",
    ]
    return any(marker in value for marker in provider_markers)


def _provider_blocked_message(error: str) -> str:
    value = _safe_text(error)
    lower = value.lower()
    if "429" in lower or "rate limit" in lower or "quota" in lower:
        return (
            "Provider AI đang bị giới hạn lượt gọi/quota. Batch đã dừng sớm để không "
            "đốt thêm request; hãy chờ reset limit, đổi key, hoặc đổi model."
        )
    if (
        "400" in lower
        or "bad request" in lower
        or "invalid request" in lower
        or "model is not supported" in lower
        or "model not supported" in lower
        or "unsupported model" in lower
        or "not supported when using" in lower
    ):
        return (
            "Provider AI từ chối model/request. Model đang chọn không được tài khoản "
            "hoặc endpoint hiện tại hỗ trợ; hãy đổi model, key hoặc provider."
        )
    if "401" in lower or "403" in lower or "unauthorized" in lower or "forbidden" in lower:
        return "Provider AI từ chối xác thực. Kiểm tra API key/quyền truy cập model."
    if "404" in lower or "model not found" in lower:
        return "Provider AI không tìm thấy model/endpoint. Kiểm tra model đã chọn và transport."
    if "413" in lower or "request entity too large" in lower:
        return "Provider AI từ chối payload quá lớn. Giảm kích thước ảnh/context hoặc đổi model."
    return "Provider AI đang không khả dụng. Batch đã dừng sớm để tránh lỗi dây chuyền."


def _result_provider_blocked(result: dict[str, Any]) -> bool:
    if bool(result.get("provider_blocked")):
        return True
    pipeline_state = result.get("pipeline_state")
    if isinstance(pipeline_state, dict) and bool(pipeline_state.get("provider_blocked")):
        return True
    error = _safe_text(result.get("error"))
    error_code = _safe_text(result.get("error_code"))
    if isinstance(pipeline_state, dict):
        error = f"{error} {_safe_text(pipeline_state.get('error'))}".strip()
        error_code = f"{error_code} {_safe_text(pipeline_state.get('error_code'))}".strip()
    return _is_provider_blocking_error(f"{error_code} {error}".strip())


def _attach_retry_metadata(
    *,
    mark_frame_state,
    row_index: int,
    result: dict[str, Any],
    attempt: int,
    max_attempts: int,
    max_retries: int,
    retry_errors: list[str],
) -> dict[str, Any]:
    retry_attempt = max(0, attempt - 1)
    result["attempt"] = attempt
    result["max_attempts"] = max_attempts
    result["retry_attempt"] = retry_attempt
    result["max_retry_attempts"] = max_retries
    if retry_errors:
        result["retry_errors"] = retry_errors[:]

    pipeline_state = result.get("pipeline_state")
    if isinstance(pipeline_state, dict):
        pipeline_state["attempt"] = attempt
        pipeline_state["max_attempts"] = max_attempts
        pipeline_state["retry_attempt"] = retry_attempt
        pipeline_state["max_retry_attempts"] = max_retries
        if retry_errors:
            pipeline_state["retry_errors"] = retry_errors[:]
        mark_frame_state(row_index, pipeline_state)
    return result


__all__ = [
    "_attach_retry_metadata",
    "_frame_error_should_retry",
    "_is_permanent_provider_error",
    "_is_provider_blocking_error",
    "_is_temporary_provider_error",
    "_provider_blocked_message",
    "_result_provider_blocked",
]
