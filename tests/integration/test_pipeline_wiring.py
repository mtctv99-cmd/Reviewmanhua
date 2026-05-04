"""Integration tests for pipeline wiring — verifies API contract is unchanged."""

from __future__ import annotations

import os
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient


def _make_test_app():
    """Create a minimal FastAPI app with the story router for testing."""
    from fastapi import FastAPI

    from app_backend.api.routes.story import router as story_router

    app = FastAPI()
    app.include_router(story_router)
    return app


def test_story_profile_endpoints_exist():
    """GET and PATCH /story/stories/{id}/profile endpoints exist and return ApiResponse."""
    from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
    from app_backend.core.story_context_service import StoryContextService

    tmp = tempfile.mktemp(suffix=".db")
    adapter = StoryContextSQLiteAdapter(tmp)
    service = StoryContextService(adapter)
    story = adapter.upsert_story("Test Story")

    app = _make_test_app()
    client = TestClient(app)

    with patch(
        "app_backend.core.story_context_service.StoryContextService.get_instance",
        return_value=service,
    ):
        resp = client.get(f"/story/stories/{story.story_id}/profile")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert "tone" in data["data"]

        resp2 = client.patch(
            f"/story/stories/{story.story_id}/profile",
            json={"tone": "dramatic"},
        )
        assert resp2.status_code == 200
        assert resp2.json()["ok"] is True

    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(tmp + suffix)
        except OSError:
            pass


def test_character_endpoints_exist():
    """Character CRUD endpoints exist and return ApiResponse."""
    from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
    from app_backend.core.story_context_service import StoryContextService

    tmp = tempfile.mktemp(suffix=".db")
    adapter = StoryContextSQLiteAdapter(tmp)
    service = StoryContextService(adapter)
    story = adapter.upsert_story("Test Story")

    app = _make_test_app()
    client = TestClient(app)

    with patch(
        "app_backend.core.story_context_service.StoryContextService.get_instance",
        return_value=service,
    ):
        # Create
        resp = client.post(
            f"/story/stories/{story.story_id}/characters",
            json={"canonical_name": "Hero", "role": "protagonist"},
        )
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        char_id = resp.json()["data"]["character_id"]

        # List
        resp2 = client.get(f"/story/stories/{story.story_id}/characters")
        assert resp2.status_code == 200
        assert len(resp2.json()["data"]) == 1

        # Delete
        resp3 = client.delete(f"/story/stories/{story.story_id}/characters/{char_id}")
        assert resp3.status_code == 200
        assert resp3.json()["ok"] is True

    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(tmp + suffix)
        except OSError:
            pass
