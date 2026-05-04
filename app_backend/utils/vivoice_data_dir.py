"""Thư mục model F5 ViVoice đặt sẵn trong workspace hoặc app bundle."""

from __future__ import annotations

import os
from pathlib import Path

from app_backend.bootstrap import CONFIG

_VIVOICE_RELS = (
    ("data", "vbee", "F5-TTS-Vietnamese-ViVoice"),
    ("data", "vbee", "f5_vivoice"),
)


def _existing_dir(raw: str | None) -> Path | None:
    if not raw:
        return None
    try:
        p = Path(raw).expanduser().resolve()
    except OSError:
        return None
    return p if p.is_dir() else None


def f5_data_roots() -> list[Path]:
    """Các gốc dữ liệu có thể chứa model/ref F5, theo thứ tự ưu tiên."""
    roots: list[Path] = []

    env_root = _existing_dir(os.environ.get("MK_STUDIO_F5_DATA_ROOT"))
    if env_root:
        roots.append(env_root)

    resources = _existing_dir(os.environ.get("MK_STUDIO_RESOURCES_PATH"))
    if resources:
        roots.append(resources / "f5-vivoice")

    roots.append(CONFIG.workspace_root / "data" / "vbee")

    out: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            out.append(root)
    return out


def _model_candidates() -> list[Path]:
    candidates: list[Path] = []
    for root in f5_data_roots():
        candidates.append(root)
        for rel in _VIVOICE_RELS:
            candidates.append(root.joinpath(*rel[-1:]))
        candidates.append(root / "model")
    for rel in _VIVOICE_RELS:
        candidates.append(CONFIG.workspace_root.joinpath(*rel))
    return candidates


def f5_vivoice_bundled_model_dir() -> Path:
    for p in _model_candidates():
        if p.is_dir():
            return p
    return CONFIG.workspace_root.joinpath(*_VIVOICE_RELS[0])


def default_f5_vivoice_model_dir() -> str:
    """Trả về model dir hợp lệ nếu có vocab.txt + model_last.pt; không thì rỗng."""
    for p in _model_candidates():
        vocab = p / "vocab.txt"
        ckpt = p / "model_last.pt"
        if p.is_dir() and vocab.is_file() and ckpt.is_file():
            return str(p.resolve())
    return ""
