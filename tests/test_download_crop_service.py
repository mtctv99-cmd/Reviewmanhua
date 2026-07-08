"""
Tests for download crop service functionality.

Tests session management and crop operations.
"""

import pytest


def test_download_crop_service_init(client):
    """Test download crop service initialization."""
    # Service should be initialized via dependency injection
    from app_backend.services.service_container import ServiceContainer

    container = ServiceContainer.get_instance()
    assert container.download_crop_service is not None


def test_create_download_crop_session(client):
    """Test creating download crop session."""
    response = client.post(
        "/workflows/download-crop/session", json={"launch_origin": "start_screen"}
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
        "/workflows/download-crop/session", json={"launch_origin": "start_screen"}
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
    from app_backend.services.image_workflow.url_utils import guess_slug_and_chapter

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
    from app_backend.services.image_workflow.url_utils import increment_chapter_url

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
    from app_backend.services.image_workflow.url_utils import natural_sort_key

    # Test with numbers
    key1 = natural_sort_key("file10.jpg")
    key2 = natural_sort_key("file2.jpg")

    # file2 should come before file10
    assert key2 < key1


def test_utc_now():
    """Test UTC timestamp generation."""
    from app_backend.services.image_workflow.url_utils import utc_now

    timestamp = utc_now()
    assert isinstance(timestamp, str)
    assert "T" in timestamp  # ISO format
    assert "Z" in timestamp or "+" in timestamp  # Timezone info


def test_fetch_image_bytes_falls_back_to_navigation():
    from app_backend.services.image_workflow.service import DownloadCropService

    class FakeResponse:
        ok = True
        headers = {"content-type": "text/html"}

        def body(self):
            return b"<html>blocked</html>"

    class FakeRequest:
        def get(self, *_args, **_kwargs):
            return FakeResponse()

    from io import BytesIO

    from PIL import Image

    image_buffer = BytesIO()
    image = Image.new("RGB", (320, 120))
    for x in range(image.width):
        for y in range(image.height):
            value = (x * 1315423911 + y * 2654435761 + x * y * 97) & 0xFFFFFF
            image.putpixel(
                (x, y),
                ((value >> 16) & 255, (value >> 8) & 255, value & 255),
            )
    image.save(image_buffer, format="PNG")
    image_bytes = image_buffer.getvalue()

    class FakeNavigation:
        ok = True

        def body(self):
            return image_bytes

    class FakeImagePage:
        closed = False

        def goto(self, *_args, **_kwargs):
            return FakeNavigation()

        def close(self):
            self.closed = True

    class FakeContext:
        request = FakeRequest()

        def __init__(self):
            self.image_page = FakeImagePage()

        def new_page(self):
            return self.image_page

    class FakePage:
        def __init__(self):
            self.context = FakeContext()

    page = FakePage()
    service = DownloadCropService.__new__(DownloadCropService)
    service._logger = type(
        "Logger", (), {"debug": lambda *a, **k: None, "info": lambda *a, **k: None}
    )()
    service._fetch_image_bytes_via_js = lambda *_args, **_kwargs: None

    body = service._fetch_image_bytes(
        page,
        "https://cdn.example.com/page-1.jpg",
        "https://m.happymh.com/mangaread/foo/1",
        user_agent="UA",
    )

    assert body == image_bytes
    assert page.context.image_page.closed is True


def test_fetch_image_bytes_rejects_non_image_navigation_body():
    from app_backend.services.image_workflow.service import DownloadCropService

    class FakeResponse:
        ok = True
        headers = {"content-type": "text/html"}

        def body(self):
            return b"<html>blocked</html>"

    class FakeRequest:
        def get(self, *_args, **_kwargs):
            return FakeResponse()

    class FakeNavigation:
        ok = True

        def body(self):
            return b"not an image"

    class FakeImagePage:
        closed = False

        def goto(self, *_args, **_kwargs):
            return FakeNavigation()

        def close(self):
            self.closed = True

    class FakeContext:
        request = FakeRequest()

        def __init__(self):
            self.image_page = FakeImagePage()

        def new_page(self):
            return self.image_page

    class FakePage:
        def __init__(self):
            self.context = FakeContext()

    page = FakePage()
    service = DownloadCropService.__new__(DownloadCropService)
    service._logger = type(
        "Logger", (), {"debug": lambda *a, **k: None, "info": lambda *a, **k: None}
    )()
    service._fetch_image_bytes_via_js = lambda *_args, **_kwargs: None

    body = service._fetch_image_bytes(
        page,
        "https://cdn.example.com/page-1.jpg",
        "https://m.happymh.com/mangaread/foo/1",
        user_agent="UA",
    )

    assert body is None
    assert page.context.image_page.closed is True


def test_prefer_drission_for_happymh_only():
    from app_backend.services.image_workflow.service import DownloadCropService

    assert DownloadCropService._prefer_drission_for_url(
        "https://m.happymh.com/mangaread/wanjieshoumenren/5187375"
    )
    assert not DownloadCropService._prefer_drission_for_url(
        "https://example.com/manga/test/chap-10"
    )


def test_ordered_happymh_packet_urls_preserves_scan_order_then_packets():
    from app_backend.services.image_workflow.service import DownloadCropService

    ordered = DownloadCropService._ordered_happymh_packet_urls(
        ["https://ruicdn.happymh.com/3.jpg", "https://ruicdn.happymh.com/1.jpg"],
        ["https://ruicdn.happymh.com/1.jpg", "https://ruicdn.happymh.com/2.jpg"],
    )

    assert ordered == [
        "https://ruicdn.happymh.com/1.jpg",
        "https://ruicdn.happymh.com/3.jpg",
    ]


def test_drission_missing_dependency_has_clear_message(monkeypatch):
    import app_backend.services.image_workflow_service as module
    from app_backend.services.image_workflow.service import DownloadCropService

    monkeypatch.setattr(module, "DRISSION_AVAILABLE", False)
    service = DownloadCropService.__new__(DownloadCropService)

    try:
        service._build_drission_page(
            source_url="https://m.happymh.com/mangaread/wanjieshoumenren/5187375",
            headless=False,
            browser_cookie_header=None,
        )
    except ValueError as exc:
        assert "DrissionPage" in str(exc)
        assert "pip install DrissionPage" in str(exc)
    else:
        raise AssertionError("Expected missing DrissionPage error")
