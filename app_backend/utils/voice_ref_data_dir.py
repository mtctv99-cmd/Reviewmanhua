"""Thư mục chứa giọng tham chiếu (ref audio + ref text) cho TTS local.

OmniVoice là engine local duy nhất hiện tại; nó cần một cặp ``ref.mp3``
+ ``ref.txt`` để clone giọng. Các thư mục data có thể nằm trong
workspace dev hoặc cạnh app bundle (portable Windows). Hàm này gom các
gốc data theo thứ tự ưu tiên để các module khác (capability check,
catalog) tra cứu thống nhất.
"""

from __future__ import annotations

import os
from pathlib import Path

from app_backend.bootstrap import CONFIG


def _existing_dir(raw: str | None) -> Path | None:
    if not raw:
        return None
    try:
        p = Path(raw).expanduser().resolve()
    except OSError:
        return None
    return p if p.is_dir() else None


def voice_ref_data_roots() -> list[Path]:
    """Các gốc dữ liệu có thể chứa ref audio/text, theo thứ tự ưu tiên."""
    roots: list[Path] = []

    env_root = _existing_dir(os.environ.get("MK_STUDIO_VOICE_REF_ROOT")) or _existing_dir(
        os.environ.get("MK_STUDIO_F5_DATA_ROOT")
    )
    if env_root:
        roots.append(env_root)

    resources = _existing_dir(os.environ.get("MK_STUDIO_RESOURCES_PATH"))
    if resources:
        for sub in ("voice-refs", "f5-vivoice"):
            roots.append(resources / sub)

    roots.append(CONFIG.workspace_root / "data" / "vbee")

    out: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            out.append(root)
    return out
