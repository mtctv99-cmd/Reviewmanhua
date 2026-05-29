"""Cluster project frames by visual fingerprint, surface character continuity.

The streaming pipeline does not currently crop characters out of each
panel, so we cannot fingerprint individual characters the way the
Macbook app does. The next-best signal is whole-frame fingerprint: two
frames whose composition is highly similar are usually the same scene
with the same actors.

This module wires :mod:`image_fingerprint.cluster_images` to a project
``.mk`` document and records the resulting ``frame_index → cluster_id``
mapping inside the pipeline so downstream consumers (post-pass,
character_miner) can decide that two frames probably share a focus
character even when Vision gave them different IDs.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app_backend.streaming_pipeline.postproc.image_fingerprint import (
    Cluster,
    cluster_images,
)


@dataclass
class ProjectClusterReport:
    """Summary returned by :func:`cluster_project_frames`."""

    total_frames: int
    fingerprinted_frames: int
    cluster_count: int
    largest_cluster_size: int
    elapsed_seconds: float
    frame_to_cluster: dict[int, int]
    cluster_summaries: list[dict[str, Any]]


def _frame_image_paths(project: dict[str, Any]) -> list[tuple[int, str]]:
    """Return ``(frame_index, absolute_image_path)`` pairs."""
    rows = project.get("data") or []
    out: list[tuple[int, str]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, list) or not row:
            continue
        path = str(row[0] or "").strip()
        if not path:
            continue
        if not Path(path).exists():
            continue
        out.append((idx, path))
    return out


def _summarise_clusters(
    clusters: list[Cluster],
    path_to_index: dict[str, int],
) -> list[dict[str, Any]]:
    """Return a JSON-friendly summary list, sorted largest cluster first."""
    rows: list[dict[str, Any]] = []
    for cluster_id, cluster in enumerate(clusters):
        frame_indices = sorted(
            path_to_index[p] for p in cluster.images if p in path_to_index
        )
        rows.append(
            {
                "cluster_id": cluster_id,
                "size": len(cluster.images),
                "representative": cluster.representative,
                "frame_indices": frame_indices,
                "frame_indices_preview": frame_indices[:10],
            }
        )
    rows.sort(key=lambda r: -r["size"])
    return rows


def cluster_project_frames(
    project: dict[str, Any],
    *,
    threshold: float = 70.0,
) -> ProjectClusterReport:
    """Cluster every frame image in ``project`` and return a report.

    The caller decides whether to persist anything; this function is
    pure (it never mutates the project document).
    """
    started = time.time()
    pairs = _frame_image_paths(project)
    paths = [p for _idx, p in pairs]
    path_to_index = {path: idx for idx, path in pairs}

    clusters = cluster_images(paths, threshold=threshold) if paths else []
    summaries = _summarise_clusters(clusters, path_to_index)

    frame_to_cluster: dict[int, int] = {}
    for cluster_id, cluster in enumerate(clusters):
        for image_path in cluster.images:
            frame_idx = path_to_index.get(image_path)
            if frame_idx is not None:
                frame_to_cluster[frame_idx] = cluster_id

    largest = max((len(c.images) for c in clusters), default=0)

    return ProjectClusterReport(
        total_frames=len(project.get("data") or []),
        fingerprinted_frames=len(paths),
        cluster_count=len(clusters),
        largest_cluster_size=largest,
        elapsed_seconds=round(time.time() - started, 3),
        frame_to_cluster=frame_to_cluster,
        cluster_summaries=summaries,
    )


def merge_character_ids_via_clusters(
    project: dict[str, Any],
    frame_to_cluster: dict[int, int],
) -> dict[str, str]:
    """Suggest ``alias_char_id → canonical_char_id`` merges using clusters.

    Heuristic: inside one cluster, if two frames record different
    character_ids that share the *same focus role* (the only id with
    name=='hắn' / matching display name), we propose merging them.

    We are conservative: we only emit a merge when (a) both ids appear
    multiple times across the project and (b) at least one cluster
    co-mentions them. This avoids collapsing legitimately different
    characters that happen to appear in adjacent panels.
    """
    frames = ((project.get("settings") or {}).get("pipeline") or {}).get("frames") or {}
    if not frames or not frame_to_cluster:
        return {}

    # Count global appearances per id and pick the best display name:
    # prefer a proper-noun mention even if it appears later than a
    # generic description in the timeline.
    from app_backend.streaming_pipeline.postproc.character_miner import (
        looks_like_proper_noun as _is_proper_noun,
    )
    id_counts: Counter[str] = Counter()
    id_first_name: dict[str, str] = {}
    for frame in frames.values():
        for item in frame.get("character_updates") or []:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            if not cid:
                continue
            id_counts[cid] += 1
            if not name:
                continue
            current = id_first_name.get(cid, "")
            if not current:
                id_first_name[cid] = name
            elif not _is_proper_noun(current) and _is_proper_noun(name):
                id_first_name[cid] = name

    # For each cluster, collect ids that appear in its frames.
    cluster_to_ids: dict[int, Counter[str]] = {}
    for frame_key, frame in frames.items():
        try:
            frame_idx = int(frame_key)
        except (TypeError, ValueError):
            continue
        cid_for_cluster = frame_to_cluster.get(frame_idx)
        if cid_for_cluster is None:
            continue
        bucket = cluster_to_ids.setdefault(cid_for_cluster, Counter())
        for item in frame.get("character_updates") or []:
            if isinstance(item, dict):
                cid = str(item.get("id") or "").strip()
                if cid:
                    bucket[cid] += 1

    # Within a cluster, prefer the id whose name looks like a proper noun
    # (Title-Case multi-word) over generic descriptions. Fall back to most
    # frequent only when no proper-noun candidate is present. Merge only
    # ids that share at least one name token to stay conservative.
    from app_backend.streaming_pipeline.postproc.character_miner import (
        _looks_like_proper_noun,
    )

    merges: dict[str, str] = {}
    for ids in cluster_to_ids.values():
        if len(ids) < 2:
            continue
        sorted_ids = sorted(ids.items(), key=lambda kv: (-kv[1], kv[0]))
        proper_ids = [
            cid for cid, _ in sorted_ids
            if _looks_like_proper_noun(id_first_name.get(cid, ""))
        ]
        # Only emit merges when at least one cluster member has a real
        # proper noun. Without a proper-noun anchor we'd be collapsing
        # generic descriptions into each other, which is exactly what we
        # want to avoid (char_mid_01 "người đàn ông đứng giữa bàn" should
        # NOT absorb fat_man "người đàn ông mập").
        if not proper_ids:
            continue
        canonical_id = proper_ids[0]
        canonical_name = id_first_name.get(canonical_id, "").strip()
        if not canonical_name:
            continue
        canonical_tokens = {
            t.lower() for t in canonical_name.split() if len(t) >= 2
        }
        for cid, _ in sorted_ids:
            if cid == canonical_id or cid in merges:
                continue
            cand_name = id_first_name.get(cid, "")
            cand_tokens = {t.lower() for t in cand_name.split() if len(t) >= 2}
            shared = canonical_tokens & cand_tokens
            if shared:
                merges[cid] = canonical_id
    return merges


__all__ = [
    "ProjectClusterReport",
    "cluster_project_frames",
    "merge_character_ids_via_clusters",
]
