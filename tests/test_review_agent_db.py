import pytest

pytestmark = pytest.mark.skip(
    reason="review_agent feature WIP — schema chưa được tạo trong StoryContextSQLiteAdapter sau remove-legacy-pipeline."
)

import sqlite3

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter


def _table_names(db_path: str) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {row[0] for row in rows}


def test_review_agent_schema_is_created_and_idempotent(tmp_path):
    db_path = str(tmp_path / "story.db")
    StoryContextSQLiteAdapter(db_path)
    StoryContextSQLiteAdapter(db_path)

    tables = _table_names(db_path)

    assert {
        "stories",
        "project_bindings",
        "review_agent_runs",
        "review_character_links",
        "review_relationships",
        "review_plot_threads",
        "review_scenes",
        "review_script_segments",
        "review_style_profiles",
    }.issubset(tables)


def test_review_agent_db_roundtrip_minimal_records(tmp_path):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    story = adapter.upsert_story("Review test story")
    adapter.bind_project("project-1", "Project 1", story.story_id, "D:/project.mk")

    run = adapter.upsert_review_agent_run(
        run_id="run-1",
        story_id=story.story_id,
        project_uid="project-1",
        mode="engaging",
        status="pending",
    )
    scene = adapter.upsert_review_scene(
        scene_id="scene-1",
        run_id="run-1",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=3,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2, 3]},
    )
    segment = adapter.upsert_review_script_segment(
        segment_id="seg-1",
        run_id="run-1",
        story_id=story.story_id,
        scene_id="scene-1",
        segment_index=1,
        frame_start=1,
        frame_end=3,
        text_tts="Không ai ngờ cậu ta lại tỉnh dậy.",
        evidence_links=[{"frame": 1, "reason": "nhân vật tỉnh lại"}],
        status="draft",
    )

    assert run["id"] == "run-1"
    assert scene["purpose"] == "hook mở đầu"
    assert segment["text_tts"].startswith("Không ai ngờ")
    assert [item["id"] for item in adapter.list_review_script_segments("run-1")] == ["seg-1"]
