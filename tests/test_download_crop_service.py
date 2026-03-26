"""
Tests for download crop service functionality.

Tests session management and crop operations.
"""
import pytest
import json
from pathlib import Path


def test_download_crop_service_init(client):
    """Test download crop service initialization."""
    # Service should be initialized via dependency injection
    from app_backend.services.service_container import ServiceContainer

    container = ServiceContainer.get_instance()
    assert container.download_crop_service is not None


def test_create_download_crop_session(client):
    """Test creating download crop session."""
    response = client.post(
        "/workflows/download-crop/session",
        json={"launch_origin": "start_screen"}
    )

    # Accept multiple status codes
    assert response.status_code in [200, 201]

    if response.status_code in [200, 201]:
        data = response.json()
        assert data["ok"] is True
        assert "data" in data
        assert "session_id" in data["data"]


def test_get_download_crop_session(client):
    """Test getting download crop session."""
    # First create a session
    create_response = client.post(
        "/workflows/download-crop/session",
        json={"launch_origin": "start_screen"}
    )

    if create_response.status_code not in [200, 201]:
        pytest.skip("Session creation not available")

    session_id = create_response.json()["data"]["session_id"]

    # Get the session
    response = client.get(f"/workflows/download-crop/{session_id}")

    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["data"]["session_id"] == session_id


def test_guess_slug_and_chapter():
    """Test URL parsing for slug and chapter."""
    from app_backend.services.download_crop_service import guess_slug_and_chapter

    # Test with chapter URL
    slug, chapter = guess_slug_and_chapter("https://example.com/manga/test-manga/chap-123")
    assert slug == "test-manga"
    assert chapter == 123

    # Test without chapter
    slug, chapter = guess_slug_and_chapter("https://example.com/manga/test-manga")
    assert slug == "test-manga"
    assert chapter is None


def test_increment_chapter_url():
    """Test incrementing chapter number in URL."""
    from app_backend.services.download_crop_service import increment_chapter_url

    # Test increment
    url = "https://example.com/manga/test/chap-10"
    next_url = increment_chapter_url(url, step=1)
    assert next_url == "https://example.com/manga/test/chap-11"

    # Test with no chapter
    url = "https://example.com/manga/test"
    next_url = increment_chapter_url(url, step=1)
    assert next_url is None


def test_natural_sort_key():
    """Test natural sorting key function."""
    from app_backend.services.download_crop_service import natural_sort_key

    # Test with numbers
    key1 = natural_sort_key("file10.jpg")
    key2 = natural_sort_key("file2.jpg")

    # file2 should come before file10
    assert key2 < key1


def test_utc_now():
    """Test UTC timestamp generation."""
    from app_backend.services.download_crop_service import utc_now

    timestamp = utc_now()
    assert isinstance(timestamp, str)
    assert "T" in timestamp  # ISO format
    assert "Z" in timestamp or "+" in timestamp  # Timezone info
