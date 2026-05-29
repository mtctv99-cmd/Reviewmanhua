"""Image fetching: dual-method (context.request + JS fetch) + capture listener."""

from __future__ import annotations

import base64
import json
import logging

from app_backend.services.download_crop.browsers.cookies import (
    looks_like_html,
    reader_image_passes_filter,
    run_browser_js,
)

logger = logging.getLogger("MKStudio.DownloadCrop.ImageFetch")


def begin_image_capture(page):
    """Lắng nghe response để bắt ảnh từ network — trả về capture state để finish sau."""
    responses: list = []

    def _handle_response(response) -> None:
        try:
            resource_type = str(getattr(response.request, "resource_type", "") or "").lower()
        except Exception:
            resource_type = ""
        if resource_type not in {"image", "media"}:
            return
        responses.append(response)

    try:
        page.on("response", _handle_response)
        return {
            "page": page,
            "handler": _handle_response,
            "responses": responses,
        }
    except Exception:
        logger.debug("download_crop:image_listener_start_failed")
        return None


def finish_image_capture(capture_state) -> list[dict]:
    if not capture_state:
        return []

    page = capture_state.get("page")
    handler = capture_state.get("handler")
    responses = capture_state.get("responses") or []
    try:
        if page is not None and handler is not None and hasattr(page, "remove_listener"):
            page.remove_listener("response", handler)
    except Exception:
        logger.debug("download_crop:image_listener_stop_failed")

    captured: list[dict] = []
    seen_urls: set[str] = set()
    for response in responses:
        try:
            url = str(response.url or "").strip()
            if not url or url in seen_urls:
                continue
            status = int(response.status or 0)
            if status >= 400:
                continue
            body = response.body()
            if not reader_image_passes_filter(body):
                continue
        except Exception:
            continue
        seen_urls.add(url)
        captured.append({"url": url, "body": body})
    return captured


def fetch_image_via_js(page, image_url: str) -> bytes | None:
    """Fetch ảnh qua JS trong page context — bypass CORS/hotlink."""
    try:
        result = run_browser_js(
            page,
            f"""
            async () => {{
                try {{
                    const response = await fetch({json.dumps(image_url)}, {{
                        credentials: 'include',
                        mode: 'no-cors',
                        cache: 'no-cache'
                    }});

                    if (!response.ok && response.status !== 0) {{
                        throw new Error('HTTP ' + response.status);
                    }}

                    const arrayBuffer = await response.arrayBuffer();
                    const bytes = new Uint8Array(arrayBuffer);

                    let base64 = '';
                    const chunkSize = 8192;
                    for (let i = 0; i < bytes.length; i += chunkSize) {{
                        const chunk = bytes.subarray(i, Math.min(i + chunkSize, bytes.length));
                        base64 += String.fromCharCode(...chunk);
                    }}

                    return btoa(base64);
                }} catch (e) {{
                    return null;
                }}
            }}
            """,
        )

        if not result:
            return None

        return base64.b64decode(result)

    except Exception:
        return None


def fetch_image_bytes(
    page,
    image_url: str,
    referer_url: str,
    *,
    user_agent: str,
) -> bytes | None:
    """Fetch ảnh dual-method: context.request → JS fetch → navigation fallback."""
    context = getattr(page, "context", None)
    if callable(context):
        context = context()
    request_api = getattr(context, "request", None) if context is not None else None

    if request_api is not None:
        try:
            response = request_api.get(
                image_url,
                timeout=30_000,
                headers={
                    "User-Agent": user_agent,
                    "Referer": referer_url,
                    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
                    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
                    "Cache-Control": "no-cache",
                    "Pragma": "no-cache",
                },
            )
            if response.ok:
                body = response.body()
                if body:
                    content_type = str(response.headers.get("content-type") or "").lower()
                    if (
                        "text/html" in content_type or "application/xhtml+xml" in content_type
                    ) and looks_like_html(body):
                        pass
                    elif looks_like_html(body):
                        pass
                    elif reader_image_passes_filter(body):
                        return body
        except Exception:
            pass

    logger.debug("download_crop:trying_js_fetch url=%s", image_url)
    body = fetch_image_via_js(page, image_url)
    if body and reader_image_passes_filter(body):
        logger.info("download_crop:js_fetch_success url=%s", image_url)
        return body

    if context is not None:
        img_page = None
        try:
            img_page = context.new_page()
            nav = img_page.goto(image_url, wait_until="commit", timeout=30_000)
            if nav and getattr(nav, "ok", False):
                body = nav.body()
                if body and reader_image_passes_filter(body):
                    logger.info(
                        "download_crop:navigation_fetch_success url=%s", image_url
                    )
                    return body
        except Exception:
            pass
        finally:
            if img_page is not None:
                try:
                    img_page.close()
                except Exception:
                    pass

    return None
