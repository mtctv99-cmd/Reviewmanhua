"""
Client gọi Vbee TTS API (một giọng mặc định: Ngọc Huyền).

URL mặc định cố định trong app; ghi đè bằng VBEE_TTS_URL hoặc settings.json.
API key: VBEE_API_KEY hoặc lưu trong Cài đặt (`vbee_tts.api_key`).

Tùy chọn nâng cao: VBEE_AUTH_STYLE, VBEE_BODY_MODE, VBEE_VOICE_CODE.

Tham khảo: https://documenter.getpostman.com/view/12951168/Uz5FHbSd
"""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
from typing import Any

import requests

from app_backend.core.settings import Settings

logger = logging.getLogger("MKStudio.VbeeTts")

# Giọng Ngọc Huyền (mặc định Vbee; có thể ghi đè VBEE_VOICE_CODE)
DEFAULT_VBEE_VOICE_CODE = "hn_female_ngochuyen_full_48k-fhg"

# Endpoint TTS mặc định (tài liệu Vbee). Ghi đè: VBEE_TTS_URL hoặc vbee_tts.url trong settings.
DEFAULT_VBEE_TTS_URL = "https://api.vbee.vn/v1/tts/synthesize"


def _build_request_body(text: str, voice_code: str) -> dict[str, Any]:
    mode = (os.getenv("VBEE_BODY_MODE") or "tts_config").strip().lower()
    if mode == "flat":
        return {
            "text": text,
            "voiceCode": voice_code,
            "voice": voice_code,
            "language": "vi-VN",
            "speed": 1.0,
        }
    # Mặc định: khối ttsConfig (phổ biến trong tài liệu Vbee)
    return {
        "text": text,
        "ttsConfig": {
            "language": "vi-VN",
            "speed": 1,
            "voice_code": voice_code,
        },
    }


def _resolve_api_key() -> str:
    env = (os.getenv("VBEE_API_KEY") or "").strip()
    if env:
        return env
    return (Settings.load_vbee_tts().get("api_key") or "").strip()


def _resolve_tts_url() -> str:
    env = (os.getenv("VBEE_TTS_URL") or "").strip()
    if env:
        return env
    stored = (Settings.load_vbee_tts().get("url") or "").strip()
    if stored:
        return stored
    return DEFAULT_VBEE_TTS_URL


def get_effective_vbee_tts_url() -> str:
    """URL thực tế sẽ dùng khi gọi Vbee (env > settings > mặc định)."""
    return _resolve_tts_url()


def _auth_headers() -> dict[str, str]:
    token = _resolve_api_key()
    if not token:
        raise ValueError(
            "Thiếu API key Vbee: thêm VBEE_API_KEY trong .env hoặc lưu trong Cài đặt (Vbee TTS)."
        )

    style = (os.getenv("VBEE_AUTH_STYLE") or "bearer").strip().lower()
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "*/*"}
    if style in ("x-api-key", "apikey", "api_key"):
        headers["X-API-KEY"] = token
        return headers
    if token.lower().startswith("bearer "):
        headers["Authorization"] = token
    else:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _extract_audio_bytes(resp: requests.Response) -> bytes:
    ct = (resp.headers.get("content-type") or "").lower()
    if "json" not in ct:
        # Trả trực tiếp file âm thanh
        if resp.content[:10] and (
            b"ftyp" in resp.content[:32]
            or resp.content[:3] == b"ID3"
            or resp.content[:2] == b"\xff\xfb"
            or resp.content[:4] == b"RIFF"
        ):
            return resp.content
        if "audio" in ct or "octet-stream" in ct or "mpeg" in ct:
            return resp.content

    try:
        data = resp.json()
    except json.JSONDecodeError:
        return resp.content

    # Base64 trực tiếp
    for key in ("audioBase64", "audio_base64", "audioData", "audio", "content"):
        val = data.get(key) if isinstance(data, dict) else None
        if isinstance(val, str) and len(val) > 64:
            try:
                return base64.b64decode(val)
            except Exception:
                pass

    inner = data.get("data") if isinstance(data, dict) else None
    if isinstance(inner, dict):
        for key in ("audio", "audioBase64", "content", "file"):
            val = inner.get(key)
            if isinstance(val, str) and len(val) > 64:
                try:
                    return base64.b64decode(val)
                except Exception:
                    pass
        url = inner.get("audioUrl") or inner.get("audio_url") or inner.get("url")
        if isinstance(url, str) and url.startswith("http"):
            r2 = requests.get(url, timeout=_resolve_timeout_seconds())
            r2.raise_for_status()
            return r2.content

    for ukey in ("audioUrl", "audio_url", "url"):
        url = data.get(ukey) if isinstance(data, dict) else None
        if isinstance(url, str) and url.startswith("http"):
            r2 = requests.get(url, timeout=_resolve_timeout_seconds())
            r2.raise_for_status()
            return r2.content

    raise ValueError(
        "Vbee: không đọc được âm thanh từ phản hồi (JSON không có audio/base64/url). "
        "Kiểm tra URL (VBEE_TTS_URL / mặc định) và định dạng API."
    )


def _resolve_timeout_seconds() -> int:
    raw = str(os.getenv("VBEE_TIMEOUT_SECONDS") or "300").strip()
    try:
        value = int(raw)
    except ValueError:
        logger.warning("vbee_invalid_timeout_seconds: %r", raw)
        return 300
    return max(10, min(1800, value))


def synthesize_vbee_to_file(text: str, out_path: Path) -> None:
    url = _resolve_tts_url()

    voice = (
        os.getenv("VBEE_VOICE_CODE") or DEFAULT_VBEE_VOICE_CODE
    ).strip() or DEFAULT_VBEE_VOICE_CODE
    body = _build_request_body(text, voice)
    headers = _auth_headers()

    timeout = _resolve_timeout_seconds()
    logger.info("vbee_tts_request url=%s voice=%s text_len=%s", url, voice, len(text))

    try:
        resp = requests.post(url, json=body, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise ValueError(f"Vbee: lỗi kết nối hoặc timeout: {exc}") from exc
    try:
        resp.raise_for_status()
    except requests.HTTPError as exc:
        detail = resp.text[:500] if resp.text else str(exc)
        raise ValueError(f"Vbee HTTP {resp.status_code}: {detail}") from exc

    try:
        audio = _extract_audio_bytes(resp)
    except requests.RequestException as exc:
        raise ValueError(f"Vbee: lỗi tải file âm thanh: {exc}") from exc
    if not audio:
        raise ValueError("Vbee: phản hồi rỗng.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio)
