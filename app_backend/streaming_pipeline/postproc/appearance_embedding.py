"""Appearance-text embedding for cross-frame character grouping.

Vision already writes a short Vietnamese appearance description for each
character per frame (e.g. "tóc đen búi cao với trâm, áo ngoài màu sáng
viền vàng"). This is the only per-character signal available without
bounding boxes, so we embed it with the local multilingual model
(``fastembed``) and group character ids whose appearance vectors are
close.

This mirrors the Macbook app's ``buildCharacterReferenceEmbeddingText`` +
``cosineSimilarity`` flow, but uses semantic embeddings (synonym-aware:
"áo đỏ" ≈ "y phục cam") instead of token overlap.

Everything runs offline: the model is the same ONNX
``paraphrase-multilingual-MiniLM-L12-v2`` already configured for the
project's local embedding mode.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class _EmbedderLike(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        ...


@dataclass
class AppearanceProfile:
    """Aggregated appearance text + sample count for one character id."""

    character_id: str
    appearance_text: str
    display_name: str = ""
    sample_count: int = 0


@dataclass
class AppearanceCluster:
    """Group of character ids whose appearance embeddings are close."""

    canonical_id: str
    member_ids: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split()).strip()


def cosine_similarity(left: list[float], right: list[float]) -> float:
    """Cosine similarity in [-1, 1]; 0.0 when either vector is empty/zero."""
    if not left or not right:
        return 0.0
    size = min(len(left), len(right))
    dot = 0.0
    norm_l = 0.0
    norm_r = 0.0
    for i in range(size):
        a = left[i]
        b = right[i]
        dot += a * b
        norm_l += a * a
        norm_r += b * b
    if norm_l <= 0.0 or norm_r <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_l) * math.sqrt(norm_r))


def collect_appearance_profiles(frames: dict[str, Any]) -> dict[str, AppearanceProfile]:
    """Aggregate per-character appearance text across all frames.

    Pulls appearance from two sources, in priority order:
    1. ``visual_entities[*].appearance`` joined with the entity label.
    2. ``character_updates[*].name`` as a weak fallback descriptor.

    Returns ``{character_id: AppearanceProfile}``. Character ids come from
    ``character_updates`` (the same ids used elsewhere in the pipeline);
    visual_entities are matched in only when a frame has a single
    character so we don't cross-wire descriptions.
    """
    texts: dict[str, list[str]] = defaultdict(list)
    names: dict[str, str] = {}
    counts: dict[str, int] = defaultdict(int)

    for frame in frames.values():
        if not isinstance(frame, dict):
            continue
        updates = frame.get("character_updates") or []
        if not isinstance(updates, list):
            continue

        # Per-frame appearance descriptors from visual_entities.
        entity_appearances: list[str] = []
        ve = frame.get("visual_entities") or []
        if isinstance(ve, list):
            for entity in ve:
                if isinstance(entity, dict):
                    appearance = _clean(entity.get("appearance"))
                    if appearance:
                        entity_appearances.append(appearance)

        single_entity_text = (
            entity_appearances[0] if len(entity_appearances) == 1 else ""
        )

        for item in updates:
            if not isinstance(item, dict):
                continue
            cid = _clean(item.get("id"))
            if not cid:
                continue
            counts[cid] += 1
            name = _clean(item.get("name"))
            if name and cid not in names:
                names[cid] = name
            descriptor_parts: list[str] = []
            if name:
                descriptor_parts.append(name)
            # Only attach the entity appearance when the frame has exactly
            # one entity AND one character update — otherwise ambiguous.
            if single_entity_text and len(updates) == 1:
                descriptor_parts.append(single_entity_text)
            descriptor = _clean(" ".join(descriptor_parts))
            if descriptor:
                texts[cid].append(descriptor)

    profiles: dict[str, AppearanceProfile] = {}
    for cid, parts in texts.items():
        # Deduplicate while preserving order so repeated descriptions don't
        # dominate the embedding text.
        seen: set[str] = set()
        unique_parts: list[str] = []
        for part in parts:
            low = part.lower()
            if low in seen:
                continue
            seen.add(low)
            unique_parts.append(part)
        profiles[cid] = AppearanceProfile(
            character_id=cid,
            appearance_text="; ".join(unique_parts),
            display_name=names.get(cid, ""),
            sample_count=counts[cid],
        )
    return profiles


def cluster_by_appearance_embedding(
    profiles: dict[str, AppearanceProfile],
    embedder: _EmbedderLike,
    *,
    threshold: float = 0.82,
    min_samples: int = 1,
) -> list[AppearanceCluster]:
    """Greedy cluster character ids by appearance-text cosine similarity.

    Args:
        profiles: ``character_id -> AppearanceProfile``.
        embedder: Anything with ``embed_texts(list[str]) -> list[vec]``;
            in production this is the project's local fastembed adapter.
        threshold: Minimum cosine to merge into an existing cluster.
        min_samples: Skip ids appearing fewer than this many times.

    Returns:
        List of :class:`AppearanceCluster`. Each id appears in exactly one
        cluster; ids below ``min_samples`` or with empty text are dropped.
    """
    eligible = [
        p
        for p in profiles.values()
        if p.appearance_text and p.sample_count >= min_samples
    ]
    if not eligible:
        return []

    # Deterministic order: most-sampled first, then id, so the canonical
    # representative of a cluster is the best-evidenced character.
    eligible.sort(key=lambda p: (-p.sample_count, p.character_id))

    vectors = embedder.embed_texts([p.appearance_text for p in eligible])
    if len(vectors) != len(eligible):
        raise RuntimeError(
            f"embedder returned {len(vectors)} vectors for {len(eligible)} texts"
        )

    clusters: list[AppearanceCluster] = []
    cluster_vectors: list[list[float]] = []
    for profile, vec in zip(eligible, vectors):
        best_idx = -1
        best_score = 0.0
        for idx, rep_vec in enumerate(cluster_vectors):
            score = cosine_similarity(vec, rep_vec)
            if score >= threshold and score > best_score:
                best_score = score
                best_idx = idx
        if best_idx >= 0:
            cluster = clusters[best_idx]
            cluster.member_ids.append(profile.character_id)
            cluster.scores[profile.character_id] = round(best_score, 4)
        else:
            clusters.append(
                AppearanceCluster(
                    canonical_id=profile.character_id,
                    member_ids=[profile.character_id],
                    scores={profile.character_id: 1.0},
                )
            )
            cluster_vectors.append(vec)
    return clusters


def build_embedding_merges(
    clusters: list[AppearanceCluster],
) -> dict[str, str]:
    """Flatten clusters into ``{alias_id: canonical_id}`` (canonical excluded)."""
    merges: dict[str, str] = {}
    for cluster in clusters:
        for member in cluster.member_ids:
            if member != cluster.canonical_id:
                merges[member] = cluster.canonical_id
    return merges


__all__ = [
    "AppearanceCluster",
    "AppearanceProfile",
    "build_embedding_merges",
    "cluster_by_appearance_embedding",
    "collect_appearance_profiles",
    "cosine_similarity",
]
