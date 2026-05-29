"""Unit tests for frame_cluster."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from app_backend.streaming_pipeline.postproc.frame_cluster import (
    cluster_project_frames,
    merge_character_ids_via_clusters,
)


def _make_image(path: Path, color: tuple[int, int, int]) -> None:
    img = Image.new("RGB", (64, 64), color)
    img.save(path)


@pytest.fixture
def project(tmp_path: Path) -> dict[str, Any]:
    paths = []
    # Two red frames + two blue frames + one green frame
    for i, c in enumerate([(220, 30, 30), (215, 35, 35), (30, 30, 220), (35, 35, 215), (30, 220, 30)]):
        p = tmp_path / f"frame_{i}.png"
        _make_image(p, c)
        paths.append(str(p))
    return {
        "data": [[p, None, "", {}, {}] for p in paths],
        "settings": {
            "pipeline": {
                "frames": {
                    "0": {
                        "character_updates": [
                            {"id": "a", "name": "người áo đỏ"},
                            {"id": "b", "name": "Lưu Hồng Viễn"},
                        ]
                    },
                    "1": {
                        "character_updates": [
                            {"id": "a", "name": "người áo đỏ"},
                        ]
                    },
                    "2": {
                        "character_updates": [
                            {"id": "c", "name": "người áo xanh"},
                        ]
                    },
                    "3": {
                        "character_updates": [
                            {"id": "c", "name": "người áo xanh"},
                        ]
                    },
                    "4": {
                        "character_updates": [
                            {"id": "d", "name": "Lưu Hồng Viễn"},
                        ]
                    },
                }
            }
        },
    }


def test_cluster_groups_similar_frames(project: dict[str, Any]) -> None:
    report = cluster_project_frames(project, threshold=70.0)
    assert report.fingerprinted_frames == 5
    # Red+red, blue+blue, green alone → 3 clusters
    assert report.cluster_count >= 2
    assert report.largest_cluster_size >= 2


def test_cluster_records_frame_to_cluster_mapping(project: dict[str, Any]) -> None:
    report = cluster_project_frames(project, threshold=70.0)
    assert set(report.frame_to_cluster.keys()) == {0, 1, 2, 3, 4}


def test_merge_only_when_proper_noun_present(project: dict[str, Any]) -> None:
    report = cluster_project_frames(project, threshold=70.0)
    merges = merge_character_ids_via_clusters(project, report.frame_to_cluster)
    # Cluster red has both 'a' (no proper noun) and 'b' (Lưu Hồng Viễn)
    # → 'a' should NOT merge into 'b' because they share no token.
    # Cluster blue has only 'c' → no merge possible.
    assert "a" not in merges  # different tokens, no merge
    assert "c" not in merges  # alone in cluster


def test_handles_project_without_data() -> None:
    report = cluster_project_frames({"data": []})
    assert report.cluster_count == 0
    assert report.frame_to_cluster == {}


def test_merge_picks_proper_noun_anchor(tmp_path: Path) -> None:
    # Two frames that fingerprint identically, both record different ids
    # but one of them carries the proper-noun name.
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.png"
    _make_image(p1, (200, 100, 100))
    _make_image(p2, (200, 100, 100))
    project = {
        "data": [
            [str(p1), None, "", {}, {}],
            [str(p2), None, "", {}, {}],
        ],
        "settings": {
            "pipeline": {
                "frames": {
                    # fat_man appears in both frames so it has the higher
                    # count and becomes the canonical anchor; alt_id is
                    # absorbed into it because they share token "Lưu".
                    "0": {"character_updates": [{"id": "fat_man", "name": "Lưu Hồng Viễn"}]},
                    "1": {"character_updates": [
                        {"id": "fat_man", "name": "Lưu Hồng Viễn"},
                        {"id": "alt_id", "name": "Lưu Hạo"},
                    ]},
                }
            }
        },
    }
    report = cluster_project_frames(project, threshold=70.0)
    merges = merge_character_ids_via_clusters(project, report.frame_to_cluster)
    # Both share token "Lưu" → alt_id should merge into fat_man
    assert merges.get("alt_id") == "fat_man"
