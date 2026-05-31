"""Giọng tham chiếu «Ngọc Huyền» cho TTS local (OmniVoice).

Thư mục tham chiếu: data/vbee/f5_voice_refs/ngoc_huyen/
- ref.txt — cùng nội dung với đoạn đã đọc trong ref.mp3 (bắt buộc khớp).
- ref.mp3 hoặc ref.wav

Thư mục cũ vbee_ngoc_huyen/ vẫn được đọc / tự sao chép sang ngoc_huyen/ nếu cần.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from app_backend.bootstrap import CONFIG
from app_backend.utils.voice_ref_data_dir import voice_ref_data_roots

logger = logging.getLogger("MKStudio.VoiceRefCatalog")

VOICE_REFS_ROOT = CONFIG.workspace_root / "data" / "vbee" / "f5_voice_refs"

NGOC_HUYEN_VOICE_ID = "ngoc_huyen"
PREVIOUS_NGOC_HUYEN_DIR = "vbee_ngoc_huyen"
NGOC_HUYEN_VOICE_LABEL = "Ngọc Huyền"
NGOC_HUYEN_REF_TEXT = (
    "Xin chào, tôi là giọng Ngọc Huyền, giọng nữ tiếng Việt trong bộ dữ liệu Vbee."
)


def _ref_audio_path(voice_dir: Path) -> Path | None:
    for name in ("ref.mp3", "ref.wav", "ref.m4a", "ref.flac"):
        p = voice_dir / name
        if p.is_file():
            return p
    return None


def voice_refs_root() -> Path:
    for root in voice_ref_data_roots():
        direct = root / "f5_voice_refs"
        if direct.is_dir():
            return direct
        nested = root / "data" / "vbee" / "f5_voice_refs"
        if nested.is_dir():
            return nested
    return VOICE_REFS_ROOT


def _has_complete_ref(d: Path) -> bool:
    return bool(_ref_audio_path(d)) and (d / "ref.txt").is_file()


def _primary_dir() -> Path:
    return voice_refs_root() / NGOC_HUYEN_VOICE_ID


def _previous_voice_dir() -> Path:
    return voice_refs_root() / PREVIOUS_NGOC_HUYEN_DIR


def has_voice_ref() -> bool:
    """True nếu đã có ref audio + ref.txt local, không gọi API để tự tạo."""
    return _has_complete_ref(_primary_dir()) or _has_complete_ref(_previous_voice_dir())


def _migrate_previous_voice_dir_if_needed() -> None:
    """Sao chép ref từ thư mục cũ vbee_ngoc_huyen/ sang ngoc_huyen/ nếu chưa có."""
    prim = _primary_dir()
    if _has_complete_ref(prim):
        return
    previous = _previous_voice_dir()
    if not _has_complete_ref(previous):
        return
    prim.mkdir(parents=True, exist_ok=True)
    for name in ("ref.txt", "ref.mp3", "ref.wav", "ref.m4a", "ref.flac"):
        src = previous / name
        if src.is_file():
            shutil.copy2(src, prim / name)
    logger.info("voice_ref_migrated_previous_to: %s", prim)


def ensure_ngoc_huyen_ref() -> None:
    """Tạo ref.mp3 + ref.txt bằng Vbee (giọng Ngọc Huyền API) nếu chưa có file đầy đủ."""
    from app_backend.services.vbee_tts_client import synthesize_vbee_to_file

    voice_refs_root().mkdir(parents=True, exist_ok=True)
    _migrate_previous_voice_dir_if_needed()

    d = _primary_dir()
    d.mkdir(parents=True, exist_ok=True)
    if _has_complete_ref(d):
        return
    ref_mp3 = d / "ref.mp3"
    ref_txt = d / "ref.txt"
    synthesize_vbee_to_file(NGOC_HUYEN_REF_TEXT, ref_mp3)
    ref_txt.write_text(NGOC_HUYEN_REF_TEXT, encoding="utf-8")


def list_voice_refs_for_ui() -> list[dict[str, str]]:
    """Một mục: Ngọc Huyền — thư mục data/vbee/f5_voice_refs/ngoc_huyen/."""
    voice_refs_root().mkdir(parents=True, exist_ok=True)
    return [
        {
            "id": NGOC_HUYEN_VOICE_ID,
            "name": NGOC_HUYEN_VOICE_LABEL,
            "locale": "vi-VN",
        },
    ]


def resolve_voice_ref(voice_id: str) -> tuple[str, str]:
    """Trả về (đường dẫn ref audio, ref_text) — giọng Ngọc Huyền trong data/vbee."""
    _ = voice_id
    _migrate_previous_voice_dir_if_needed()
    try:
        ensure_ngoc_huyen_ref()
    except Exception as exc:
        logger.warning("ensure_ngoc_huyen_ref: %s", exc)

    d = _primary_dir()
    if not _has_complete_ref(d):
        d = _previous_voice_dir()
    audio = _ref_audio_path(d)
    rt_path = d / "ref.txt"
    if not audio or not rt_path.is_file():
        refs_root = voice_refs_root()
        ref_dir = refs_root / NGOC_HUYEN_VOICE_ID
        prev_dir = refs_root / PREVIOUS_NGOC_HUYEN_DIR
        ws = CONFIG.workspace_root
        raise ValueError(
            "Thiếu tham chiếu giọng Ngọc Huyền cho OmniVoice. "
            "Cách 1: mở công cụ TTS, chọn Vbee, rồi lưu API key để app tạo ref. "
            f"Cách 2: đặt ref.txt + ref.mp3 hoặc ref.wav vào {ref_dir} "
            f"(hoặc thư mục cũ {prev_dir}). "
            f"Workspace backend đang dùng: {ws}."
        )
    text = rt_path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"ref.txt trống trong {d}")
    return str(audio.resolve()), text
