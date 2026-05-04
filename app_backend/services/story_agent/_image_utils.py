from __future__ import annotations

import base64
import mimetypes
import os


def _image_signature(image_path: str | None) -> str:
    if not image_path:
        return ""
    try:
        stat = os.stat(image_path)
        return f"{os.path.abspath(image_path).lower()}::{stat.st_size}::{stat.st_mtime_ns}"
    except OSError:
        return os.path.abspath(image_path).lower()


def _infer_mime_type(image_path: str) -> str:
    guessed, _ = mimetypes.guess_type(image_path)
    return guessed or "image/jpeg"


def _read_image_b64(image_path: str) -> str:
    with open(image_path, "rb") as handle:
        return base64.b64encode(handle.read()).decode("utf-8")


__all__ = ["_image_signature", "_infer_mime_type", "_read_image_b64"]
