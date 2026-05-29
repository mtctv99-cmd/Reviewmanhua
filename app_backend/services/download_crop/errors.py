"""Lỗi domain cho download/crop."""

from __future__ import annotations


class HumanVerificationRequiredError(RuntimeError):
    """Trang nguồn đang yêu cầu xác minh (Cloudflare/Turnstile/captcha)."""

    pass
