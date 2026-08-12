"""
OmniVoice Remote TTS client (async job-based API).

Server API (v1.1.0, Master-Satellite Auto-Scaling):
  POST /api/tts/generate  — create TTS job (JSON body with voice_id, quality)
  GET  /api/tts/voices    — list pre-configured voices
  GET  /api/tts/jobs/{id} — poll job status
  GET  /api/tts/jobs/{id}/audio — download result WAV

Auth: X-API-Key header.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

import requests

from app_backend.core.settings import Settings

logger = logging.getLogger("MKStudio.OmniVoiceRemote")

# Default voice ID on the remote OmniVoice server
DEFAULT_VOICE_ID = "ngoc_huyen"
DEFAULT_QUALITY = "thuong"
POLL_INTERVAL_SEC = 0.5
# 40s quá gắt khi server OmniVoice xếp hàng tuần tự + submit 3s/frame;
# job đã fire có thể chờ >1 phút trước khi synth xong.
MAX_POLL_TIME_SEC = 120.0

# Kept for backward compatibility with existing imports
DEFAULT_VBEE_VOICE_CODE = DEFAULT_VOICE_ID


# ── helpers ────────────────────────────────────────────────────────────────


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
    return stored


def get_effective_vbee_tts_url() -> str:
    """URL thực tế sẽ dùng khi gọi OmniVoice Remote (env > settings)."""
    return _resolve_tts_url()


def _headers() -> dict[str, str]:
    token = _resolve_api_key()
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "*/*"}
    if token:
        headers["X-API-Key"] = token
    return headers


# ── voices ─────────────────────────────────────────────────────────────────


def fetch_vbee_voices_from_server(url: str, api_key: str) -> list[dict[str, Any]]:
    """Fetch available pre-configured voices from the remote OmniVoice server.

    Calls GET /api/tts/voices with X-API-Key auth.
    Returns a list of ``{id, name, locale}`` dicts compatible with the UI.
    """
    h: dict[str, str] = {"Accept": "*/*"}
    if api_key:
        h["X-API-Key"] = api_key

    base = url.rstrip("/")
    voices_url = f"{base}/api/tts/voices"

    logger.info("omnivoice_remote_voices url=%s", voices_url)
    try:
        resp = requests.get(voices_url, headers=h, timeout=10)
        resp.raise_for_status()
        data: Any = resp.json()
    except requests.RequestException as exc:
        raise ValueError(f"Không thể kết nối đến máy chủ OmniVoice TTS. Lỗi: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("Máy chủ trả về phản hồi không hợp lệ (không phải JSON object).")
    raw_list: list[dict[str, Any]] = data.get("voices") or []
    if not raw_list:
        raise ValueError("Máy chủ trả về danh sách giọng đọc rỗng.")

    voices: list[dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        vid = item.get("voice_id") or item.get("id") or ""
        name = item.get("name") or item.get("filename") or vid
        # Strip file extension if present (e.g. "ngoc_huyen.wav" -> "ngoc_huyen")
        if "." in name:
            name = name.rsplit(".", 1)[0]
        if vid:
            voices.append({"id": str(vid), "name": str(name), "locale": "vi-VN"})

    if not voices:
        raise ValueError("Không thể phân tích danh sách giọng đọc từ phản hồi.")
    return voices


# ── synthesis (async job model) ────────────────────────────────────────────


def synthesize_vbee_to_file(text: str, out_path: Path, voice_code: str | None = None) -> None:
    """Synthesize text to MP3 via the remote OmniVoice server (async job API).

    Flow:
      1. POST ``/api/tts/generate`` → receive ``job_id`` (PENDING)
      2. Poll ``GET /api/tts/jobs/{job_id}`` until COMPLETED
      3. Download audio via ``GET /api/tts/jobs/{job_id}/audio`` → write to *out_path*
    """
    url = _resolve_tts_url()
    if not url:
        raise ValueError("Chưa cấu hình URL server OmniVoice TTS.")
    api_key = _resolve_api_key()
    if not api_key:
        raise ValueError("Chưa cấu hình API key server OmniVoice TTS.")

    voice = (
        voice_code or os.getenv("VBEE_VOICE_CODE") or DEFAULT_VOICE_ID
    ).strip() or DEFAULT_VOICE_ID
    quality = (os.getenv("VBEE_QUALITY") or DEFAULT_QUALITY).strip() or DEFAULT_QUALITY

    base = url.rstrip("/")
    generate_url = f"{base}/api/tts/generate"
    body = {"text": text, "voice_id": voice, "quality": quality}
    h = _headers()

    logger.info(
        "omnivoice_remote_generate url=%s voice=%s quality=%s text_len=%d",
        generate_url,
        voice,
        quality,
        len(text),
    )

    # ── Step 1: create job ──
    try:
        resp = requests.post(generate_url, json=body, headers=h, timeout=30)
    except requests.RequestException as exc:
        raise ValueError(f"OmniVoice Remote: lỗi kết nối: {exc}") from exc
    try:
        resp.raise_for_status()
    except requests.HTTPError as exc:
        detail = resp.text[:500] if resp.text else str(exc)
        raise ValueError(f"OmniVoice Remote HTTP {resp.status_code}: {detail}") from exc

    job_data: Any = resp.json()
    job_id: str | None = job_data.get("job_id") if isinstance(job_data, dict) else None
    if not job_id:
        raise ValueError(f"OmniVoice Remote: không nhận được job_id. Response: {resp.text[:300]}")

    # ── Step 2: poll for completion ──
    status_url = f"{base}/api/tts/jobs/{job_id}"
    deadline = time.monotonic() + MAX_POLL_TIME_SEC
    while True:
        try:
            poll_resp = requests.get(status_url, headers=h, timeout=10)
            poll_resp.raise_for_status()
            poll_data: Any = poll_resp.json()
        except requests.RequestException as exc:
            raise ValueError(f"OmniVoice Remote: lỗi poll job {job_id}: {exc}") from exc
        if not isinstance(poll_data, dict):
            raise ValueError(
                f"OmniVoice Remote: poll response không hợp lệ: {poll_resp.text[:200]}"
            )
        status = str(poll_data.get("status") or "").upper()
        if status == "COMPLETED":
            break
        if status in ("FAILED", "ERROR", "CANCELLED"):
            error_msg = poll_data.get("error") or status
            raise ValueError(f"OmniVoice Remote: job {job_id} thất bại: {error_msg}")
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"OmniVoice Remote: job {job_id} không hoàn thành sau {MAX_POLL_TIME_SEC}s"
            )
        time.sleep(POLL_INTERVAL_SEC)

    # ── Step 3: download audio ──
    audio_url = f"{base}/api/tts/jobs/{job_id}/audio"
    try:
        audio_resp = requests.get(audio_url, headers=h, timeout=30)
        audio_resp.raise_for_status()
    except requests.RequestException as exc:
        raise ValueError(f"OmniVoice Remote: lỗi tải audio job {job_id}: {exc}") from exc

    audio_bytes = audio_resp.content
    if not audio_bytes or len(audio_bytes) < 64:
        raise ValueError("OmniVoice Remote: audio rỗng hoặc quá nhỏ.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio_bytes)
    logger.info("omnivoice_remote_done job=%s out=%s size=%d", job_id, out_path, len(audio_bytes))


# ── async fire-and-collect API ──────────────────────────────────────────────


async def submit_vbee_job(text: str, voice_code: str | None = None, max_retries: int = 3) -> str:
    """Fire POST /generate, return job_id immediately (non-blocking)."""
    url = _resolve_tts_url()
    api_key = _resolve_api_key()
    if not url or not api_key:
        raise ValueError("Chưa cấu hình URL/API key OmniVoice TTS.")
    voice = (voice_code or DEFAULT_VOICE_ID).strip() or DEFAULT_VOICE_ID
    quality = (os.getenv("VBEE_QUALITY") or DEFAULT_QUALITY).strip() or DEFAULT_QUALITY
    base = url.rstrip("/")
    body = {"text": text, "voice_id": voice, "quality": quality}

    def _post() -> str:
        resp = requests.post(f"{base}/api/tts/generate", json=body, headers=_headers(), timeout=30)
        resp.raise_for_status()
        job_id = (resp.json() or {}).get("job_id")
        if not job_id:
            raise ValueError(f"OmniVoice Remote: không nhận được job_id. {resp.text[:200]}")
        return str(job_id)

    # Step 1: Submit job with 3-strike retry
    for attempt in range(1, max_retries + 1):
        try:
            job_id = await asyncio.to_thread(_post)
            break
        except Exception as exc:
            if attempt >= max_retries:
                raise ValueError(
                    f"OmniVoice Remote: lỗi submit job sau {max_retries} lần: {exc}"
                ) from exc
            await asyncio.sleep(2.0)

    # Rate-limit 3s giữa các lần submit được quản lý ở tầng orchestrator
    # (JobManager._tts_submitter) — hàm này chỉ fire-and-forget, không chờ.
    return job_id


async def await_vbee_job(job_id: str, out_path: Path, max_retries: int = 3) -> None:
    """Poll job until COMPLETED then download audio with auto-retry.

    Pure async: asyncio.sleep giữa mỗi lần poll — không chiếm thread pool slot.
    Mỗi HTTP request chạy trong asyncio.to_thread riêng (~10ms/request).
    N consumers poll song song mà không tranh nhau thread.
    """
    url = _resolve_tts_url()
    base = (url or "").rstrip("/")
    h = _headers()
    status_url = f"{base}/api/tts/jobs/{job_id}"
    deadline = time.monotonic() + MAX_POLL_TIME_SEC

    def _get_status() -> str:
        r = requests.get(status_url, headers=h, timeout=10)
        r.raise_for_status()
        data: Any = r.json()
        return str((data or {}).get("status") or "").upper()

    def _download() -> bytes:
        r = requests.get(f"{base}/api/tts/jobs/{job_id}/audio", headers=h, timeout=30)
        r.raise_for_status()
        return r.content

    consecutive_poll_errors = 0
    # Poll loop: asyncio.sleep nhả event loop giữa mỗi lần chờ
    while True:
        try:
            status = await asyncio.to_thread(_get_status)
            consecutive_poll_errors = 0
        except requests.RequestException as exc:
            consecutive_poll_errors += 1
            if consecutive_poll_errors > max_retries:
                raise ValueError(
                    f"OmniVoice Remote: lỗi poll {job_id} (thử {max_retries} lần không thành công): {exc}"
                ) from exc
            await asyncio.sleep(2.0)
            continue

        if status == "COMPLETED":
            break
        if status in ("FAILED", "ERROR", "CANCELLED"):
            raise ValueError(f"OmniVoice Remote: job {job_id} thất bại: {status}")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"OmniVoice Remote: job {job_id} timeout {MAX_POLL_TIME_SEC}s")
        await asyncio.sleep(POLL_INTERVAL_SEC)  # nhả event loop, không giữ thread

    audio_bytes = await asyncio.to_thread(_download)
    if not audio_bytes or len(audio_bytes) < 64:
        raise ValueError("OmniVoice Remote: audio rỗng hoặc quá nhỏ.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio_bytes)
    logger.info("omnivoice_remote_done job=%s out=%s size=%d", job_id, out_path, len(audio_bytes))
