from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app_backend.main import create_app as create_app

__all__ = ["create_app"]


def create_app(*args: Any, **kwargs: Any):
    from app_backend.main import create_app as _create_app

    return _create_app(*args, **kwargs)
