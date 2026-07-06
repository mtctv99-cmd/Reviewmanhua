"""Phát hiện Cloudflare/Turnstile/captcha và chờ user xác minh."""

from __future__ import annotations

import json
import logging
import time

from app_backend.services.image_workflow.browsers.stealth import run_browser_js
from app_backend.services.image_workflow.constants import VERIFICATION_TEXT_MARKERS
from app_backend.services.image_workflow.errors import HumanVerificationRequiredError

logger = logging.getLogger("MKStudio.DownloadCrop.Verification")


def detect_human_verification(page) -> str | None:
    """Trả về marker text/selector matched, hoặc None nếu không có challenge."""
    try:
        result = run_browser_js(
            page,
            """
            () => {
              const text = `${document.title || ''}\n${document.body?.innerText || ''}`.toLowerCase();
              const markers = %s;
              const selectors = [
                '[name="cf-turnstile-response"]',
                '.cf-turnstile',
                'iframe[src*="turnstile"]',
                'iframe[src*="captcha"]',
                'iframe[src*="challenge"]',
                '.g-recaptcha',
                '.h-captcha',
                '#challenge-running',
                '#cf-challenge-running',
                '[data-sitekey]',
                'input[name="cf_captcha_kind"]',
              ];
              const textMatch = markers.find((item) => text.includes(item));
              const selectorMatch = selectors.find((item) => document.querySelector(item));
              return textMatch || selectorMatch || '';
            }
            """ % json.dumps(list(VERIFICATION_TEXT_MARKERS), ensure_ascii=False),
        )
    except Exception:
        return None
    normalized = str(result or "").strip()
    return normalized or None


def wait_for_human_verification_if_needed(
    page,
    *,
    set_progress,
    session_id: str | None,
    chapter_number: int,
    chapter_total: int | None,
    headless: bool,
    cancel_check=None,
) -> None:
    """Block tới khi user vượt qua challenge — hoặc raise nếu headless."""
    reason = detect_human_verification(page)
    if not reason:
        return

    if headless:
        raise HumanVerificationRequiredError(
            "Trang đang yêu cầu xác minh (Cloudflare / Turnstile). "
            "Hãy tắt «Trình duyệt headless» trong Tùy chọn nâng cao rồi tải lại, "
            "hoặc dán cookie từ Chrome sau khi đã tick xác minh."
        )

    chapter_cap = chapter_total if chapter_total is not None else 1
    if session_id and set_progress is not None:
        set_progress(
            session_id,
            {
                "phase": "verification",
                "chapter_current": chapter_number,
                "chapter_total": chapter_cap,
                "image_current": 0,
                "image_total": 0,
                "message": (
                    f"Chương {chapter_number}/{chapter_cap}: Cloudflare cần xác minh. "
                    "Tick «Xác minh bạn là con người» trong cửa sổ trình duyệt — tool sẽ tự tiếp tục."
                ),
                "percent": None,
            },
        )

    for _ in range(100):
        if cancel_check is not None and cancel_check():
            return
        time.sleep(1.5)
        reason = detect_human_verification(page)
        if not reason:
            time.sleep(1.2)
            return

    raise HumanVerificationRequiredError(
        "Vẫn còn màn xác minh Cloudflare sau vài phút. "
        "Hãy thử dán cookie từ Chrome (sau khi đã xác minh tay) vào ô Cookie HappyMH, rồi tải lại."
    )
