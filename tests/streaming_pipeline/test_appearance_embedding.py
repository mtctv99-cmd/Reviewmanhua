"""Unit tests for appearance_embedding (uses a fake embedder, no model load)."""

from __future__ import annotations

from app_backend.streaming_pipeline.postproc.appearance_embedding import (
    AppearanceProfile,
    build_embedding_merges,
    cluster_by_appearance_embedding,
    collect_appearance_profiles,
    cosine_similarity,
)


class FakeEmbedder:
    """Maps known phrases to fixed vectors so tests are deterministic."""

    def __init__(self, table: dict[str, list[float]]) -> None:
        self._table = table

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            # Pick the vector of the first table key that is a substring.
            vec = None
            for key, v in self._table.items():
                if key in t:
                    vec = v
                    break
            out.append(vec or [0.0, 0.0, 1.0])
        return out


def test_cosine_similarity_basic() -> None:
    assert cosine_similarity([1, 0], [1, 0]) == 1.0
    assert cosine_similarity([1, 0], [0, 1]) == 0.0
    assert abs(cosine_similarity([1, 1], [1, 0]) - 0.7071) < 1e-3


def test_cosine_handles_empty() -> None:
    assert cosine_similarity([], [1, 2]) == 0.0
    assert cosine_similarity([0, 0], [0, 0]) == 0.0


def test_collect_profiles_aggregates_per_id() -> None:
    frames = {
        "0": {
            "character_updates": [{"id": "fat_man", "name": "Lưu Hồng Viễn"}],
            "visual_entities": [{"appearance": "áo đỏ tóc búi"}],
        },
        "1": {
            "character_updates": [{"id": "fat_man", "name": "Lưu Hồng Viễn"}],
            "visual_entities": [{"appearance": "áo đỏ viền vàng"}],
        },
    }
    profiles = collect_appearance_profiles(frames)
    assert "fat_man" in profiles
    p = profiles["fat_man"]
    assert p.sample_count == 2
    assert "áo đỏ" in p.appearance_text


def test_collect_profiles_skips_multi_entity_frames() -> None:
    # When a frame has 2 entities + 2 updates, we must not attach the
    # entity appearance to a specific id (ambiguous).
    frames = {
        "0": {
            "character_updates": [
                {"id": "a", "name": "người áo đỏ"},
                {"id": "b", "name": "người áo xanh"},
            ],
            "visual_entities": [
                {"appearance": "áo đỏ"},
                {"appearance": "áo xanh"},
            ],
        }
    }
    profiles = collect_appearance_profiles(frames)
    # Only the names survive as descriptors, no entity appearance attached.
    assert profiles["a"].appearance_text == "người áo đỏ"
    assert profiles["b"].appearance_text == "người áo xanh"


def test_cluster_merges_similar_appearance() -> None:
    profiles = {
        "fat_man": AppearanceProfile("fat_man", "áo đỏ tóc búi", "Lưu Hồng Viễn", 5),
        "main_bh": AppearanceProfile("main_bh", "áo đỏ tóc đen búi", "Lưu Hồng Viễn", 2),
        "kim": AppearanceProfile("kim", "cô gái áo trắng", "Kim Thịnh Mỹ", 4),
    }
    embedder = FakeEmbedder({
        "áo đỏ": [1.0, 0.0, 0.0],
        "cô gái": [0.0, 1.0, 0.0],
    })
    clusters = cluster_by_appearance_embedding(profiles, embedder, threshold=0.9)
    merges = build_embedding_merges(clusters)
    # fat_man (5 samples) is canonical; main_bh merges into it.
    assert merges.get("main_bh") == "fat_man"
    # kim is a different vector → stays separate
    assert "kim" not in merges


def test_cluster_respects_threshold() -> None:
    profiles = {
        "a": AppearanceProfile("a", "áo đỏ", "", 3),
        "b": AppearanceProfile("b", "cô gái", "", 2),
    }
    embedder = FakeEmbedder({"áo đỏ": [1.0, 0.0], "cô gái": [0.0, 1.0]})
    clusters = cluster_by_appearance_embedding(profiles, embedder, threshold=0.9)
    # Orthogonal vectors → two clusters, no merges
    assert len(clusters) == 2
    assert build_embedding_merges(clusters) == {}


def test_cluster_skips_below_min_samples() -> None:
    profiles = {
        "a": AppearanceProfile("a", "áo đỏ", "", 1),
    }
    embedder = FakeEmbedder({"áo đỏ": [1.0, 0.0]})
    clusters = cluster_by_appearance_embedding(profiles, embedder, threshold=0.9, min_samples=2)
    assert clusters == []


def test_cluster_handles_empty_profiles() -> None:
    embedder = FakeEmbedder({})
    assert cluster_by_appearance_embedding({}, embedder) == []
