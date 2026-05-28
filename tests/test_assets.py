"""
Tests for assets API — chỉ phục vụ file trong workspace hoặc thư mục project.
"""

import inspect
import os
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

from app_backend.api.routes.assets import _allowed_roots_cache, get_preview_image
from app_backend.bootstrap import CONFIG
from app_backend.services.service_container import ServiceContainer
from app_backend.utils.media_path_resolver import clear_media_path_resolver_cache


@pytest.fixture
def workspace_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(CONFIG, "workspace_root", tmp_path)
    return tmp_path


def test_get_asset_serves_file_under_workspace(client, workspace_tmp):
    f = workspace_tmp / "sub" / "x.jpg"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x")
    p = f.resolve().as_posix()
    response = client.get(f"/assets/{quote(p, safe='/:')}")
    assert response.status_code == 200


def test_preview_route_is_sync_so_image_resize_does_not_block_event_loop():
    assert not inspect.iscoroutinefunction(get_preview_image)


def test_get_asset_rejects_path_outside_workspace(client, workspace_tmp):
    if sys.platform == "win32":
        windir = os.environ.get("WINDIR", "C:\\Windows")
        outside = Path(windir) / "System32" / "drivers" / "etc" / "hosts"
    else:
        outside = Path("/etc/hosts")
    if not outside.is_file():
        pytest.skip("no standard hosts file")
    p = outside.resolve().as_posix()
    response = client.get(f"/assets/{quote(p, safe='/:')}")
    assert response.status_code == 404


def test_get_asset_not_found_missing_file(client, workspace_tmp):
    missing = workspace_tmp / "nope.jpg"
    p = missing.resolve().as_posix()
    response = client.get(f"/assets/{quote(p, safe='/:')}")
    assert response.status_code == 404


def test_get_asset_relocates_onedrive_image_when_project_moves(client, workspace_tmp, tmp_path):
    story_root = tmp_path / "OneDrive - MSFT" / "1. Manhwa" / "Story"
    project_dir = story_root / "project" / "1-50part2"
    project_dir.mkdir(parents=True)
    project_file = project_dir / "part2.mk"
    project_file.write_text("{}", encoding="utf-8")

    actual = story_root / "image" / "2. 51-100" / "frame001.jpg"
    actual.parent.mkdir(parents=True)
    actual.write_bytes(b"real-image")

    old_path = r"C:\Users\PC\OneDrive - MSFT\1. Manhwa\Story\image\2. 51-100\frame001.jpg"
    container = ServiceContainer.get_instance()
    manager = container.project_service.manager
    manager.new_project()
    manager.file_path = str(project_file)
    manager.set_project_data(
        [(old_path, None, "", "", None)],
        mark_modified=False,
        record_history=False,
        emit_change=False,
    )
    _allowed_roots_cache.clear()
    clear_media_path_resolver_cache()
    try:
        response = client.get(f"/assets/{quote(old_path, safe='/:')}")
        assert response.status_code == 200
        assert response.content == b"real-image"
    finally:
        manager.new_project()
        _allowed_roots_cache.clear()
        clear_media_path_resolver_cache()


def test_list_assets_root_no_match(client):
    """Route yêu cầu path segment — /assets không khớp router."""
    response = client.get("/assets")
    assert response.status_code == 404
