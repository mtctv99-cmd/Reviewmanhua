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
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests

from app_backend.core.settings import Settings

logger = logging.getLogger("MKStudio.VbeeTts")

# Giọng Ngọc Huyền (mặc định Vbee; có thể ghi đè VBEE_VOICE_CODE)
DEFAULT_VBEE_VOICE_CODE = "hn_female_ngochuyen_full_48k-fhg"

# Endpoint TTS mặc định (tài liệu Vbee). Ghi đè: VBEE_TTS_URL hoặc vbee_tts.url trong settings.
DEFAULT_VBEE_TTS_URL = "https://api.vbee.vn/v1/tts/synthesize"


def _build_request_body(text: str, voice_code: str, url: str = "") -> dict[str, Any]:
    mode = (os.getenv("VBEE_BODY_MODE") or "tts_config").strip().lower()

    # Auto-detect custom generic TTS API signature based on custom urls
    is_custom_server = mode == "custom" or "api.vbee.vn" not in url

    if is_custom_server:
        # Standard format for self-hosted generic TTS servers
        return {
            "text": text,
            "voice_id": int(voice_code) if voice_code.isdigit() else voice_code,
            "language": "vi",
        }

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
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "*/*"}
    if not token:
        return headers

    style = (os.getenv("VBEE_AUTH_STYLE") or "bearer").strip().lower()
    if style in ("x-api-key", "apikey", "api_key"):
        headers["X-API-KEY"] = token
        return headers
    if token.lower().startswith("bearer "):
        headers["Authorization"] = token
    else:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _audio_url_bytes(url: str, base_url: str = "") -> bytes:
    full_url = urljoin(base_url, url) if base_url else url
    r2 = requests.get(full_url, headers=_auth_headers(), timeout=_resolve_timeout_seconds())
    r2.raise_for_status()
    return r2.content


def _wait_for_task(task_url: str, base_url: str = "") -> None:
    full_url = urljoin(base_url, task_url) if base_url else task_url
    deadline = time.monotonic() + _resolve_timeout_seconds()
    while True:
        resp = requests.get(full_url, headers=_auth_headers(), timeout=_resolve_timeout_seconds())
        resp.raise_for_status()
        data = resp.json()
        status = str(data.get("status") or "").upper() if isinstance(data, dict) else ""
        if status in {"COMPLETED", "DONE", "SUCCESS"}:
            return
        if status in {"FAILED", "ERROR", "CANCELLED"}:
            message = data.get("error_message") if isinstance(data, dict) else ""
            raise ValueError(f"Vbee task failed: {message or status}")
        if time.monotonic() >= deadline:
            raise TimeoutError("Vbee task timeout while waiting for audio.")
        time.sleep(1)


def _extract_audio_bytes(resp: requests.Response, base_url: str = "") -> bytes:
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
        if isinstance(url, str) and (url.startswith("http") or url.startswith("/")):
            return _audio_url_bytes(url, base_url)

    if isinstance(data, dict):
        task_url = data.get("task_url") or data.get("taskUrl")
        if isinstance(task_url, str) and (task_url.startswith("http") or task_url.startswith("/")):
            _wait_for_task(task_url, base_url)

    for ukey in ("audioUrl", "audio_url", "url"):
        url = data.get(ukey) if isinstance(data, dict) else None
        if isinstance(url, str) and (url.startswith("http") or url.startswith("/")):
            return _audio_url_bytes(url, base_url)

    raise ValueError(
        "Vbee: không đọc được âm thanh từ phản hồi (JSON không có audio/base64/url). "
        "Kiểm tra URL (VBEE_TTS_URL / mặc định) và định dạng API."
    )


def _resolve_timeout_seconds() -> int:
    default = "300" if "api.vbee.vn" in _resolve_tts_url() else "30"
    raw = str(os.getenv("VBEE_TIMEOUT_SECONDS") or default).strip()
    try:
        value = int(raw)
    except ValueError:
        logger.warning("vbee_invalid_timeout_seconds: %r", raw)
        return int(default)
    return max(10, min(1800, value))


def synthesize_vbee_to_file(text: str, out_path: Path, voice_code: str | None = None) -> None:
    url = _resolve_tts_url()

    voice = (
        voice_code or os.getenv("VBEE_VOICE_CODE") or DEFAULT_VBEE_VOICE_CODE
    ).strip() or DEFAULT_VBEE_VOICE_CODE
    body = _build_request_body(text, voice, url)
    headers = _auth_headers()

    # Auto-resolve synthesis endpoint if user entered the root / base url or voices url
    if "api.vbee.vn" not in url:
        if "/v1/tts/synthesize" in url:
            url = url.replace("/v1/tts/synthesize", "/api/tts/text")
        elif url.endswith("/voices"):
            url = url.replace("/voices", "/tts/text")
        elif not url.endswith("/tts/text") and not url.endswith("/synthesize"):
            url = url.rstrip("/") + "/api/tts/text"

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
        audio = _extract_audio_bytes(resp, base_url=url)
    except requests.RequestException as exc:
        raise ValueError(f"Vbee: lỗi tải file âm thanh: {exc}") from exc
    if not audio:
        raise ValueError("Vbee: phản hồi rỗng.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio)


def fetch_vbee_voices_from_server(url: str, api_key: str) -> list[dict]:
    style = (os.getenv("VBEE_AUTH_STYLE") or "bearer").strip().lower()
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "*/*"}
    if api_key:
        if style in ("x-api-key", "apikey", "api_key"):
            headers["X-API-KEY"] = api_key
        else:
            if api_key.lower().startswith("bearer "):
                headers["Authorization"] = api_key
            else:
                headers["Authorization"] = f"Bearer {api_key}"

    import urllib.parse

    parsed = urllib.parse.urlparse(url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"

    candidates = []

    if "/synthesize" in url:
        candidates.append(url.replace("/synthesize", "/voices"))
    elif "/tts/text" in url:
        candidates.append(url.replace("/tts/text", "/voices"))
        candidates.append(url.replace("/tts/text", "/api/voices"))

    if url.endswith("/tts"):
        candidates.append(url + "/voices")

    if not url.endswith("/"):
        candidates.append(url + "/voices")
    else:
        candidates.append(url + "voices")

    if parsed.netloc:
        candidates.append(f"{base_url}/api/voices")
        candidates.append(f"{base_url}/v1/voices")
        candidates.append(f"{base_url}/voices")

    unique_candidates = []
    for c in candidates:
        if c not in unique_candidates:
            unique_candidates.append(c)

    data = None
    last_exc = None

    for try_url in unique_candidates:
        logger.info("Fetching Vbee/Cloud voices from URL: %s", try_url)
        try:
            resp = requests.get(try_url, headers=headers, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            break
        except Exception as exc:
            logger.debug("Failed to fetch voices from %s: %s", try_url, exc)
            last_exc = exc

    if data is None:
        raise ValueError(
            f"Không thể kết nối đến máy chủ Cloud TTS. Vui lòng kiểm tra lại URL. Lỗi cuối: {last_exc}"
        )

    raw_list = []
    if isinstance(data, list):
        raw_list = data
    elif isinstance(data, dict):
        if "data" in data and isinstance(data["data"], list):
            raw_list = data["data"]
        elif "voices" in data and isinstance(data["voices"], list):
            raw_list = data["voices"]
        else:
            for val in data.values():
                if isinstance(val, list):
                    raw_list = val
                    break

    if not raw_list:
        raise ValueError("Máy chủ trả về phản hồi hợp lệ nhưng không tìm thấy danh sách giọng đọc.")

    voices = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        voice_code = (
            item.get("voice_code")
            or item.get("voiceCode")
            or item.get("id")
            or item.get("code")
            or item.get("value")
        )
        name = (
            item.get("name")
            or item.get("voice_name")
            or item.get("voiceName")
            or item.get("label")
            or voice_code
        )
        region = item.get("region") or item.get("gender") or item.get("locale") or ""

        if voice_code:
            voices.append(
                {
                    "id": str(voice_code),
                    "name": str(name),
                    "locale": str(region) if region else None,
                }
            )

    if not voices:
        raise ValueError(
            "Không thể phân tích định dạng danh sách giọng đọc từ phản hồi của máy chủ."
        )

    return voices
