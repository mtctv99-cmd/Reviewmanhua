"""Image fingerprinting + similarity ported from Macbook ``vision-semantic.js``.

Pure-Python (Pillow only) implementation of:

- ``compute_perceptual_hash``: 8×8 average-hash → 16-char hex pHash.
- ``compute_color_histogram``: 32×32 thumbnail → 64-bin (4×4×4 RGB) normalized
  histogram + top-5 dominant colour swatches.
- ``hamming_distance_hex`` / ``compare_phash`` / ``compare_color_histogram``:
  pairwise similarity scores in [0, 100].
- :class:`ImageFingerprint` dataclass + :func:`compare_fingerprints` that
  combines pHash + colour histogram into a final score (0.67 / 0.33 split
  when no semantic signal is available — same fallback as Macbook).
- :func:`cluster_images`: greedy first-match clustering at a configurable
  similarity threshold.

The aim is to give MK Studio the same "two crops of the same character on
different panels merge into one cluster" capability that the Macbook app
has, without needing a sharp/Node toolchain.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from PIL import Image


@dataclass(frozen=True)
class ImageFingerprint:
    """Perceptual fingerprint of a single image."""

    image_path: str
    phash: str
    color_histogram: tuple[float, ...]
    dominant_colors: tuple[str, ...] = ()


@dataclass
class ComparisonResult:
    """Pairwise similarity outcome between two fingerprints."""

    image_a: str
    image_b: str
    phash_score: float
    color_score: float
    final_score: float
    match_type: str


@dataclass
class Cluster:
    """A group of images judged similar by :func:`cluster_images`."""

    representative: str
    images: list[str] = field(default_factory=list)
    matches: list[ComparisonResult] = field(default_factory=list)


def compute_perceptual_hash(image_path: str | Path) -> str:
    """Average-hash 8×8 → 16-char hex (mirrors ``vision-semantic.js``)."""
    with Image.open(image_path) as img:
        img = img.convert("L").resize((8, 8), Image.BILINEAR)
        pixels = list(img.tobytes())
    if not pixels:
        return "0" * 16
    avg = sum(pixels) / len(pixels)
    bits = "".join("1" if p >= avg else "0" for p in pixels)
    hex_chars: list[str] = []
    for i in range(0, len(bits), 4):
        nibble = bits[i : i + 4]
        hex_chars.append(format(int(nibble, 2), "x"))
    return ("".join(hex_chars)).ljust(16, "0")[:16]


def compute_color_histogram(
    image_path: str | Path,
) -> tuple[tuple[float, ...], tuple[str, ...]]:
    """32×32 thumbnail → 4×4×4 RGB histogram + top-5 dominant swatches."""
    with Image.open(image_path) as img:
        img = img.convert("RGB").resize((32, 32), Image.BILINEAR)
        raw = img.tobytes()
    # Walk RGB bytes 3 at a time → list[(r,g,b)] without using getdata().
    pixels = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
    if not pixels:
        return (tuple([0.0] * 64), ())

    bins: Counter[int] = Counter()
    for r, g, b in pixels:
        rb = min(3, r // 64)
        gb = min(3, g // 64)
        bb = min(3, b // 64)
        idx = rb * 16 + gb * 4 + bb
        bins[idx] += 1

    total = max(1, len(pixels))
    histogram = tuple(round(bins.get(i, 0) / total, 6) for i in range(64))

    top = sorted(bins.items(), key=lambda kv: (-kv[1], kv[0]))[:5]

    def _hex(channel_bin: int) -> str:
        return format(min(255, channel_bin * 64 + 32), "02x")

    swatches = tuple(
        f"#{_hex(idx // 16)}{_hex((idx % 16) // 4)}{_hex(idx % 4)}"
        for idx, _count in top
    )
    return histogram, swatches


def fingerprint_image(image_path: str | Path) -> ImageFingerprint:
    """Build a complete :class:`ImageFingerprint` for ``image_path``."""
    p = str(image_path)
    phash = compute_perceptual_hash(p)
    histogram, swatches = compute_color_histogram(p)
    return ImageFingerprint(
        image_path=p,
        phash=phash,
        color_histogram=histogram,
        dominant_colors=swatches,
    )


def hamming_distance_hex(left: str, right: str) -> int | None:
    """Bit-level Hamming distance between two hex strings, or ``None``."""
    a = (left or "").lower().lstrip()
    b = (right or "").lower().lstrip()
    if a.startswith("phash:"):
        a = a[6:]
    if b.startswith("phash:"):
        b = b[6:]
    size = min(len(a), len(b))
    if size == 0:
        return None
    distance = 0
    for i in range(size):
        try:
            ax = int(a[i], 16)
            bx = int(b[i], 16)
        except ValueError:
            continue
        x = ax ^ bx
        while x:
            distance += x & 1
            x >>= 1
    return distance


def compare_phash(left: str, right: str) -> float | None:
    """Convert pHash Hamming distance into a [0, 100] similarity score."""
    distance = hamming_distance_hex(left, right)
    if distance is None:
        return None
    bit_count = max(1, min(len(left or ""), len(right or "")) * 4)
    score = (1 - distance / bit_count) * 100
    return max(0.0, min(100.0, score))


def compare_color_histogram(
    left: Iterable[float],
    right: Iterable[float],
) -> float | None:
    """Histogram intersection score in [0, 100]."""
    left_list = list(left or [])
    right_list = list(right or [])
    if not left_list or not right_list:
        return None
    size = min(len(left_list), len(right_list))
    intersection = 0.0
    for i in range(size):
        intersection += min(float(left_list[i] or 0.0), float(right_list[i] or 0.0))
    return max(0.0, min(100.0, intersection * 100))


def compare_fingerprints(
    left: ImageFingerprint,
    right: ImageFingerprint,
) -> ComparisonResult:
    """Combine pHash + colour scores using Macbook's no-semantic fallback weights."""
    phash_score = compare_phash(left.phash, right.phash)
    color_score = compare_color_histogram(left.color_histogram, right.color_histogram)
    parts: list[tuple[float, float]] = []
    if phash_score is not None:
        parts.append((phash_score, 0.67))
    if color_score is not None:
        parts.append((color_score, 0.33))
    weight_sum = sum(weight for _score, weight in parts) or 0.0001
    final = sum(score * weight for score, weight in parts) / weight_sum
    final = round(max(0.0, min(100.0, final)), 2)
    if final >= 85:
        match_type = "same_character_or_same_scene"
    elif final >= 70:
        match_type = "possible_match"
    else:
        match_type = "different"
    return ComparisonResult(
        image_a=left.image_path,
        image_b=right.image_path,
        phash_score=round(phash_score or 0.0, 2),
        color_score=round(color_score or 0.0, 2),
        final_score=final,
        match_type=match_type,
    )


def cluster_images(
    image_paths: Iterable[str | Path],
    *,
    threshold: float = 70.0,
) -> list[Cluster]:
    """Greedy first-match cluster (mirrors Macbook ``clusterCharacters``)."""
    clusters: list[Cluster] = []
    fingerprints: dict[str, ImageFingerprint] = {}

    for raw in image_paths or []:
        path = str(raw)
        if path not in fingerprints:
            fingerprints[path] = fingerprint_image(path)
        fp = fingerprints[path]

        placed = False
        for cluster in clusters:
            rep_fp = fingerprints[cluster.representative]
            comparison = compare_fingerprints(fp, rep_fp)
            if comparison.final_score >= threshold:
                cluster.images.append(path)
                cluster.matches.append(comparison)
                placed = True
                break
        if not placed:
            clusters.append(Cluster(representative=path, images=[path]))
    return clusters


__all__ = [
    "Cluster",
    "ComparisonResult",
    "ImageFingerprint",
    "cluster_images",
    "compare_color_histogram",
    "compare_fingerprints",
    "compare_phash",
    "compute_color_histogram",
    "compute_perceptual_hash",
    "fingerprint_image",
    "hamming_distance_hex",
]
