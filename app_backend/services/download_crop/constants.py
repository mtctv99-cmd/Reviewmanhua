"""Constants dùng chung cho download/crop module."""

from __future__ import annotations

IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")

BLOCKED_URL_PATH_EXTS = (".html", ".htm", ".js", ".css", ".json", ".svg", ".ico", ".woff", ".woff2")

EDGE_DARK_PIXEL_THRESHOLD = 20
EDGE_DARK_COVERAGE_THRESHOLD = 0.90
EDGE_MAX_TRIM_ROWS = 12
EDGE_MIN_RETAINED_HEIGHT = 32

NEXT_LABELS = (
    "下一章",
    "下一话",
    "下一节",
    "下一页",
    "次の",
    "次へ",
    "다음",
    "다음화",
    "다음편",
    "next",
    "next chapter",
    "next ch",
    "chap tiep",
    "chương tiếp",
    "chuong tiep",
    "chương sau",
    "chapter tiếp",
)

PLAYWRIGHT_CDP_PRIORITY_HOST_MARKERS = ("happymh.com",)

VERIFICATION_TEXT_MARKERS = (
    "verify you are human",
    "verification required",
    "are you human",
    "i am human",
    "security check",
    "captcha",
    "cloudflare",
    "turnstile",
    "recaptcha",
    "hcaptcha",
    "人机验证",
    "人机验证中",
    "xác minh bạn là con người",
    "đang kiểm tra trình duyệt",
    "chờ một chút",
    "just a moment",
    "checking your browser",
)

DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

MOBILE_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)

CHROMIUM_AUTOMATION_STABILITY_ARGS: tuple[str, ...] = (
    "--disable-infobars",
    "--disable-session-crashed-bubble",
)

DUPLICATE_HISTORY_LINK_ERROR = (
    "Chương/link này đã có trong lịch sử tải. Hãy chọn tải tiếp hoặc cập nhật link."
)
STALE_NEXT_URL_ERROR = (
    "Chap tiếp theo đã có trong lịch sử tải. Hãy cập nhật link để tránh tải trùng."
)
