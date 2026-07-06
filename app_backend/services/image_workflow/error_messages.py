"""Tiện ích sanitize lỗi user-facing."""

from __future__ import annotations

from app_backend.services.image_workflow.constants import VERIFICATION_TEXT_MARKERS


def sanitize_user_error_message(message: str) -> str:
    """Chuyển message kỹ thuật thành thông báo tiếng Việt user dễ hiểu."""
    normalized = (message or "").strip()
    if not normalized:
        return "Lỗi tải chương."
    lowered = normalized.lower()
    if any(marker in lowered for marker in VERIFICATION_TEXT_MARKERS):
        return (
            "Trang nguồn đang yêu cầu xác minh (Cloudflare). "
            "Hãy tắt headless, xác minh trong cửa sổ trình duyệt hoặc dán cookie rồi tải lại."
        )
    if "网络错误" in normalized or "页面可能已经过期" in normalized:
        return (
            "HappyMH đang trả về cảnh báo mạng thay vì ảnh truyện. "
            "Hãy mở bằng Chrome/Edge thật, làm mới hoặc dán cookie HappyMH đã đăng nhập/xác minh rồi tải lại."
        )
    if (
        "javascript running error" in lowered
        or "referenceerror" in lowered
        or "collectfromscripttext" in lowered
    ):
        return (
            "Tool đọc trang chương gặp lỗi nội bộ khi phân tích ảnh. "
            "Hãy mở lại app rồi tải lại. Nếu vẫn còn, hãy cập nhật link chap hiện tại."
        )
    if (
        "target page, context or browser has been closed" in lowered
        or "targetclosederror" in lowered
    ):
        return (
            "Trình duyệt tải chap vừa bị đóng hoặc tự làm mới tab. "
            "Hãy bấm tải lại để mở lại chap hiện tại."
        )
    if "không có ảnh hợp lệ" in lowered or "không tìm thấy ảnh nào sau khi tải" in lowered:
        return "Chương vừa tải không có ảnh hợp lệ, hãy kiểm tra lại link nguồn."
    return normalized


def download_percent_for_image(
    chapter_current: int,
    chapter_total: int,
    image_index: int,
    image_total: int,
) -> int | None:
    """0–99 trong lúc tải; 100 dành cho bước hoàn tất ở caller."""
    if chapter_total <= 0 or image_total <= 0:
        return None
    span = 100.0 / chapter_total
    base = (chapter_current - 1) * span
    frac = min(float(image_index) / float(image_total), 1.0)
    return int(min(99, round(base + frac * span)))
