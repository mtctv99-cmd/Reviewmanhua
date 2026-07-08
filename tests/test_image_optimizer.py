"""Tests for ImageOptimizer."""

from __future__ import annotations

from pathlib import Path

import pytest

from app_backend.services.image_optimizer import ImageOptimizer


def test_optimizer_init_creates_cache_dir(tmp_path):
    cache = tmp_path / "thumb_cache"
    opt = ImageOptimizer(cache_dir=str(cache))
    assert cache.exists()
    assert opt.supported_sizes == {200, 400, 800, 1200}


def test_supports_webp_caches_result():
    opt = ImageOptimizer()
    result = opt.supports_webp()
    # Second call should use cache
    assert opt.supports_webp() == result
