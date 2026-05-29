"""Unit tests for image_fingerprint."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app_backend.streaming_pipeline.postproc.image_fingerprint import (
    ImageFingerprint,
    cluster_images,
    compare_color_histogram,
    compare_fingerprints,
    compare_phash,
    compute_color_histogram,
    compute_perceptual_hash,
    fingerprint_image,
    hamming_distance_hex,
)


@pytest.fixture
def red_square(tmp_path: Path) -> Path:
    p = tmp_path / "red.png"
    Image.new("RGB", (64, 64), (220, 30, 30)).save(p)
    return p


@pytest.fixture
def red_square_noisy(tmp_path: Path) -> Path:
    p = tmp_path / "red_noisy.png"
    img = Image.new("RGB", (64, 64), (210, 40, 40))
    ImageDraw.Draw(img).rectangle([10, 10, 30, 30], fill=(180, 50, 50))
    img.save(p)
    return p


@pytest.fixture
def blue_square(tmp_path: Path) -> Path:
    p = tmp_path / "blue.png"
    Image.new("RGB", (64, 64), (30, 30, 220)).save(p)
    return p


def test_phash_is_16_chars(red_square: Path) -> None:
    h = compute_perceptual_hash(red_square)
    assert len(h) == 16
    assert set(h) <= set("0123456789abcdef")


def test_phash_identical_for_identical_images(red_square: Path) -> None:
    assert compute_perceptual_hash(red_square) == compute_perceptual_hash(red_square)


def test_color_histogram_sums_to_one(red_square: Path) -> None:
    hist, swatches = compute_color_histogram(red_square)
    assert len(hist) == 64
    assert abs(sum(hist) - 1.0) < 1e-3
    assert len(swatches) <= 5


def test_compare_phash_returns_100_for_same_hash() -> None:
    assert compare_phash("abcd1234abcd1234", "abcd1234abcd1234") == 100.0


def test_compare_phash_drops_for_different_hashes() -> None:
    assert compare_phash("0000000000000000", "ffffffffffffffff") == 0.0


def test_hamming_distance_handles_phash_prefix() -> None:
    assert hamming_distance_hex("phash:0000", "0001") == 1


def test_hamming_distance_returns_none_when_empty() -> None:
    assert hamming_distance_hex("", "abc") is None


def test_compare_color_histogram_intersection() -> None:
    left = [0.5, 0.5] + [0.0] * 62
    right = [0.5, 0.5] + [0.0] * 62
    score = compare_color_histogram(left, right)
    assert score is not None
    assert score == pytest.approx(100.0, abs=0.5)


def test_fingerprint_image_returns_dataclass(red_square: Path) -> None:
    fp = fingerprint_image(red_square)
    assert isinstance(fp, ImageFingerprint)
    assert fp.image_path == str(red_square)
    assert len(fp.phash) == 16
    assert len(fp.color_histogram) == 64


def test_compare_fingerprints_same_image_high_score(red_square: Path) -> None:
    fp = fingerprint_image(red_square)
    res = compare_fingerprints(fp, fp)
    assert res.final_score >= 99.0
    assert res.match_type == "same_character_or_same_scene"


def test_compare_fingerprints_different_color(red_square: Path, blue_square: Path) -> None:
    a = fingerprint_image(red_square)
    b = fingerprint_image(blue_square)
    res = compare_fingerprints(a, b)
    assert res.final_score < 85
    assert res.color_score < 50


def test_cluster_images_groups_similar(
    red_square: Path, red_square_noisy: Path, blue_square: Path
) -> None:
    clusters = cluster_images([red_square, red_square_noisy, blue_square], threshold=70.0)
    assert any(
        str(red_square) in c.images and str(red_square_noisy) in c.images
        for c in clusters
    )
    assert any(c.images == [str(blue_square)] for c in clusters)


def test_cluster_images_handles_empty() -> None:
    assert cluster_images([]) == []
