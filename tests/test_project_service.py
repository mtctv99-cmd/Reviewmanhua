"""Tests for ProjectService."""

from __future__ import annotations

import pytest

from app_backend.services.project_service import ProjectService


def test_get_tool_catalog_returns_list():
    svc = ProjectService()
    catalog = svc.get_tool_catalog()
    assert isinstance(catalog, list)
    assert len(catalog) >= 3
    ids = [item["id"] for item in catalog]
    assert "ai-settings" in ids
    assert "download-images" in ids


def test_get_context_settings_has_session_window_size():
    svc = ProjectService()
    settings = svc.get_context_settings()
    assert "session_window_size" in settings
    assert 1 <= settings["session_window_size"] <= 20
