"""CLI: polish narration + collapse character registry on a `.mk` project.

Usage:
    python -m scripts.polish_project_mk "<path-to-project-dir>" [--dry-run]

What it does, in order:

1.  Loads the ``.mk`` JSON document and ``streaming_context/permanent.json``.
2.  Backs up both files (``*.bak.<timestamp>``) unless ``--dry-run``.
3.  Applies ``polish_narration`` to ``caption`` and ``narration_text``
    fields of every frame, using the long registry locks as the dedupe
    label pool.
4.  Reports a summary: how many frames had each transform fire, before /
    after stats for the four common pathologies (``Khung này``, leading
    comma/colon, long ellipsis, repeated long label).

The script is read-only when ``--dry-run`` is passed; without that flag it
overwrites the ``.mk`` file in place after taking a timestamped backup.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from app_backend.streaming_pipeline.postproc.appearance_embedding import (
    build_embedding_merges,
    cluster_by_appearance_embedding,
    collect_appearance_profiles,
)
from app_backend.streaming_pipeline.postproc.character_miner import (
    build_alias_lookup,
    mine_canonical_names,
)
from app_backend.streaming_pipeline.postproc.frame_cluster import (
    cluster_project_frames,
    merge_character_ids_via_clusters,
)
from app_backend.streaming_pipeline.postproc.narration_polish import (
    PolishStats,
    polish_narration,
)


def _load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _save_json(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _build_label_pool(permanent: dict[str, Any]) -> list[str]:
    """Long character-reference locks become the dedupe pool."""
    reg = permanent.get("character_registry") or {}
    pool: list[str] = []
    seen: set[str] = set()
    for entry in reg.values():
        if not isinstance(entry, dict):
            continue
        lock = str(entry.get("character_reference_lock") or "").strip()
        if not lock:
            continue
        if len(lock.split()) < 3:
            continue
        key = lock.lower()
        if key in seen:
            continue
        seen.add(key)
        pool.append(lock)
    # Sort by length desc so longer locks match first ("thanh niên áo
    # đỏ viền vàng" before "thanh niên áo đỏ").
    pool.sort(key=lambda x: -len(x))
    return pool


def _build_canonical_name_lookup(permanent: dict[str, Any]) -> dict[str, str]:
    """Map char_id -> display_name (only can_name entries get returned)."""
    reg = permanent.get("character_registry") or {}
    out: dict[str, str] = {}
    for cid, entry in reg.items():
        if not isinstance(entry, dict):
            continue
        if entry.get("usage_rule") != "can_name":
            continue
        name = str(entry.get("display_name") or entry.get("character_reference_lock") or "").strip()
        if name:
            out[cid] = name
    return out


def _resolve_focus_name(frame: dict[str, Any], canonical: dict[str, str]) -> str:
    """Pick a display_name to substitute the first generic label, if any.

    We *only* substitute when the frame focuses on a single can_name
    character; otherwise we'd be guessing names against describe_only
    entries which is exactly what the Macbook app's
    ``replaceCharacterNameMentions`` avoids.
    """
    cu = frame.get("character_updates") or []
    if not isinstance(cu, list):
        return ""
    candidate_ids = {
        str(item.get("id") or "").strip()
        for item in cu
        if isinstance(item, dict)
    }
    candidate_ids.discard("")
    name_hits = {cid: canonical[cid] for cid in candidate_ids if cid in canonical}
    if len(name_hits) == 1:
        return next(iter(name_hits.values()))
    return ""


_KHUNG_RE = re.compile(r"\bKhung này\b", re.IGNORECASE)
_ELLIPSIS_RE = re.compile(r"\.{4,}|…{2,}")
_LEADING_PUNCT_RE = re.compile(r"^\s*[,:;\-]")


def _diagnostic_counts(frames: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = Counter()
    for f in frames.values():
        for field in ("caption", "narration_text"):
            text = str(f.get(field) or "")
            if not text:
                continue
            if _KHUNG_RE.search(text):
                out[f"{field}.khung_nay"] += 1
            if _ELLIPSIS_RE.search(text):
                out[f"{field}.long_ellipsis"] += 1
            if _LEADING_PUNCT_RE.search(text):
                out[f"{field}.leading_punct"] += 1
    return dict(out)


def _run_embedding_merge(
    frames: dict[str, Any],
    threshold: float,
) -> dict[str, str]:
    """Merge character ids by local appearance-text embedding similarity.

    Loads the project's local fastembed model lazily so the import cost is
    only paid when ``--embed-merge`` is requested. Returns
    ``{alias_id: canonical_id}``.
    """
    from app_backend.adapters.ai.embedding_factory import (
        DEFAULT_LOCAL_EMBEDDING_MODEL,
        FastEmbedLocalEmbeddingAdapter,
    )

    profiles = collect_appearance_profiles(frames)
    if not profiles:
        return {}
    embedder = FastEmbedLocalEmbeddingAdapter(DEFAULT_LOCAL_EMBEDDING_MODEL)
    clusters = cluster_by_appearance_embedding(
        profiles, embedder, threshold=threshold, min_samples=1
    )
    return build_embedding_merges(clusters)


def polish_project(
    project_dir: Path,
    *,
    dry_run: bool = False,
    enable_cluster: bool = False,
    cluster_threshold: float = 70.0,
    enable_embed_merge: bool = False,
    embed_threshold: float = 0.86,
) -> dict[str, Any]:
    mk_files = sorted(project_dir.glob("*.mk"))
    if not mk_files:
        raise SystemExit(f"No .mk file found in {project_dir}")
    if len(mk_files) > 1:
        raise SystemExit(f"Multiple .mk files found, refuse to guess: {mk_files}")
    mk_path = mk_files[0]

    permanent_path = project_dir / "streaming_context" / "permanent.json"
    if not permanent_path.exists():
        # Permanent context is optional; the polish still runs without it.
        permanent: dict[str, Any] = {}
    else:
        permanent = _load_json(permanent_path) or {}

    project = _load_json(mk_path)

    pipeline = ((project.get("settings") or {}).get("pipeline") or {})
    frames = pipeline.get("frames") or {}
    if not isinstance(frames, dict):
        raise SystemExit("settings.pipeline.frames is not a dict")

    label_pool = _build_label_pool(permanent)
    canonical = _build_canonical_name_lookup(permanent)

    # Mine canonical names + alias lookup directly from per-frame
    # ``character_updates`` since the registry IDs and frame IDs often
    # diverge in legacy projects (registry was seeded from a different
    # story arc). This is exactly what the Macbook app's
    # ``replaceCharacterNameMentions`` does at runtime.
    mined_names = mine_canonical_names(frames)
    alias_lookup = build_alias_lookup(frames)

    # Optional cross-frame character id merging. Two independent signals:
    #   - image fingerprint clusters (pHash + colour) → same scene/actor
    #   - appearance-text embedding (fastembed) → same description
    # Both only propose merges; we use them to copy a canonical mined
    # name onto alias ids so the alias_lookup can substitute it later.
    cluster_report = None
    cluster_merges: dict[str, str] = {}
    embed_merges: dict[str, str] = {}

    if enable_cluster:
        cluster_report = cluster_project_frames(project, threshold=cluster_threshold)
        cluster_merges = merge_character_ids_via_clusters(
            project, cluster_report.frame_to_cluster
        )

    if enable_embed_merge:
        embed_merges = _run_embedding_merge(frames, embed_threshold)

    for alias_id, canonical_id in {**cluster_merges, **embed_merges}.items():
        if canonical_id in mined_names and alias_id not in mined_names:
            mined_names[alias_id] = mined_names[canonical_id]

    before = _diagnostic_counts(frames)

    cumulative = PolishStats()
    flag_counts: Counter[str] = Counter()
    frames_changed = 0

    for k in sorted(frames, key=lambda x: int(x) if str(x).isdigit() else x):
        frame = frames[k]
        if not isinstance(frame, dict):
            continue
        focus_name = _resolve_focus_name(frame, canonical)
        changed_this_frame = False
        for field in ("caption", "narration_text", "text_tts", "text_final"):
            raw = frame.get(field)
            if not isinstance(raw, str) or not raw.strip():
                continue
            polished, stats = polish_narration(
                raw,
                focus_display_name=focus_name,
                label_pool=label_pool,
                alias_lookup=alias_lookup,
            )
            cumulative.add(stats)
            for flag in stats.flags:
                flag_counts[flag] += 1
            if polished != raw:
                changed_this_frame = True
                frame[field] = polished
        if changed_this_frame:
            frames_changed += 1

    after = _diagnostic_counts(frames)

    summary: dict[str, Any] = {
        "mk_path": str(mk_path),
        "frames_total": len(frames),
        "frames_changed": frames_changed,
        "label_pool_size": len(label_pool),
        "canonical_name_count": len(canonical),
        "mined_canonical_names": mined_names,
        "alias_lookup_size": len(alias_lookup),
        "cluster_enabled": enable_cluster,
        "cluster_count": cluster_report.cluster_count if cluster_report else 0,
        "cluster_largest": cluster_report.largest_cluster_size if cluster_report else 0,
        "cluster_elapsed": cluster_report.elapsed_seconds if cluster_report else 0.0,
        "cluster_merges": cluster_merges,
        "embed_merge_enabled": enable_embed_merge,
        "embed_merges": embed_merges,
        "before": before,
        "after": after,
        "flag_counts": dict(flag_counts),
        "cumulative": {
            "template_prefix_stripped": cumulative.template_prefix_stripped,
            "ellipsis_normalized": cumulative.ellipsis_normalized,
            "name_substituted": cumulative.name_substituted,
            "label_deduped": cumulative.label_deduped,
            "leading_punct_stripped": cumulative.leading_punct_stripped,
        },
        "dry_run": dry_run,
    }

    if dry_run:
        return summary

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    backup = mk_path.with_suffix(mk_path.suffix + f".bak.{timestamp}")
    shutil.copy2(mk_path, backup)
    summary["backup_path"] = str(backup)
    _save_json(mk_path, project)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--cluster",
        action="store_true",
        help="Image-fingerprint cluster frames (~10-30s/500 frames).",
    )
    parser.add_argument("--cluster-threshold", type=float, default=70.0)
    parser.add_argument(
        "--embed-merge",
        action="store_true",
        help="Merge ids via local appearance-text embedding (fastembed).",
    )
    parser.add_argument("--embed-threshold", type=float, default=0.86)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    summary = polish_project(
        Path(args.project_dir),
        dry_run=args.dry_run,
        enable_cluster=args.cluster,
        cluster_threshold=args.cluster_threshold,
        enable_embed_merge=args.embed_merge,
        embed_threshold=args.embed_threshold,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
