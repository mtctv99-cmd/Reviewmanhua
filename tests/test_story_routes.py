"""API story arc (danh sách + tạo)."""

import pytest

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.story_context_service import StoryContextService


def test_story_stories_empty_when_db_fresh(client, tmp_path, monkeypatch):
    """Logic mới: DB trống → trả mảng rỗng (không auto-tạo default).

    Hành vi cũ tự đẻ "Story arc mặc định" làm dropdown lúc nào cũng có
    entry rác user không yêu cầu. Đã bỏ.
    """
    db_path = tmp_path / "story_context.db"
    monkeypatch.setattr(
        StoryContextService,
        "_instance",
        StoryContextService(StoryContextSQLiteAdapter(str(db_path))),
    )

    r = client.get("/story/stories")
    assert r.status_code == 200
    body = r.json()
    assert body.get("ok") is True
    data = body.get("data")
    assert isinstance(data, list)
    assert data == []


def test_story_create_and_list(client, tmp_path, monkeypatch):
    db_path = tmp_path / "story_context.db"
    monkeypatch.setattr(
        StoryContextService,
        "_instance",
        StoryContextService(StoryContextSQLiteAdapter(str(db_path))),
    )

    name = "Test Arc API"
    r = client.post("/story/stories", json={"name": name})
    assert r.status_code == 200
    body = r.json()
    assert body.get("ok") is True
    created = body.get("data") or {}
    assert created.get("name") == name
    rid = created.get("id")
    assert rid

    r2 = client.get("/story/stories")
    assert r2.status_code == 200
    items = r2.json().get("data") or []
    ids = [x["id"] for x in items]
    assert rid in ids


def test_update_current_project_story_context(client, tmp_path, monkeypatch):
    db_path = tmp_path / "story_context.db"
    monkeypatch.setattr(
        StoryContextService,
        "_instance",
        StoryContextService(StoryContextSQLiteAdapter(str(db_path))),
    )

    story_res = client.post("/story/stories", json={"name": "Context Switch Arc"})
    assert story_res.status_code == 200
    story_id = story_res.json()["data"]["id"]

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    create_res = client.post(
        "/projects/create",
        json={"name": "Project Switch", "path": str(project_dir)},
    )
    assert create_res.status_code == 200

    update_res = client.patch(
        "/projects/current/story-context",
        json={"story_id": story_id},
    )
    assert update_res.status_code == 200
    body = update_res.json()
    assert body["ok"] is True
    assert body["data"]["story"]["story_id"] == story_id
    assert body["data"]["story"]["story_name"] == "Context Switch Arc"


def test_story_delete_rejected_when_bound(client, tmp_path, monkeypatch):
    db_path = tmp_path / "story_context.db"
    monkeypatch.setattr(
        StoryContextService,
        "_instance",
        StoryContextService(StoryContextSQLiteAdapter(str(db_path))),
    )

    story_res = client.post("/story/stories", json={"name": "Bound Arc"})
    assert story_res.status_code == 200
    story_id = story_res.json()["data"]["id"]

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    create_res = client.post(
        "/projects/create",
        json={"name": "Bound Project", "path": str(project_dir), "story_id": story_id},
    )
    assert create_res.status_code == 200

    delete_res = client.delete(f"/story/stories/{story_id}")
    assert delete_res.status_code == 400
    assert "đang được dùng" in delete_res.json()["error"]


def test_story_delete_succeeds_when_unbound(client, tmp_path, monkeypatch):
    db_path = tmp_path / "story_context.db"
    monkeypatch.setattr(
        StoryContextService,
        "_instance",
        StoryContextService(StoryContextSQLiteAdapter(str(db_path))),
    )

    story_res = client.post("/story/stories", json={"name": "Loose Arc"})
    assert story_res.status_code == 200
    story_id = story_res.json()["data"]["id"]

    delete_res = client.delete(f"/story/stories/{story_id}")
    assert delete_res.status_code == 200
    body = delete_res.json()
    assert body["ok"] is True
    assert body["data"]["deleted"] is True

    remaining = client.get("/story/stories")
    assert remaining.status_code == 200
    ids = [item["id"] for item in (remaining.json()["data"] or [])]
    assert story_id not in ids
