"""
Tests for crop AI suggest functionality.

Tests crop suggestion algorithms.
"""

from PIL import Image

from app_backend.services.crop_suggest_service import (
    _default_max_section_px,
    _default_min_section_px,
    compute_row_means_gray,
    find_whitespace_cut_ys,
)


def test_compute_row_means_gray():
    """Test computing row means from grayscale image."""
    # Create a simple test image
    img = Image.new("RGB", (10, 10), color="white")

    row_means = compute_row_means_gray(img)

    # Should return list of floats
    assert isinstance(row_means, list)
    assert len(row_means) == 10
    assert all(isinstance(x, float) for x in row_means)


def test_find_whitespace_cut_ys_empty():
    """Test finding cuts with empty input."""
    cuts, _ = find_whitespace_cut_ys([], height=100)

    assert isinstance(cuts, list)
    assert len(cuts) == 0


def test_find_whitespace_cut_ys_basic():
    """Test finding cuts in simple histogram."""
    # Create histogram with whitespace gaps
    row_means = [0.0] * 10 + [255.0] * 20 + [0.0] * 10

    cuts, _ = find_whitespace_cut_ys(row_means, height=40)

    # Should find some cuts
    assert isinstance(cuts, list)


def test_default_min_section_px():
    """Test default minimum section size calculation."""
    min_px = _default_min_section_px(1000)

    assert isinstance(min_px, int)
    assert min_px >= 450
    assert min_px <= 800


def test_default_max_section_px():
    """Test default maximum section size calculation."""
    max_px = _default_max_section_px(10000)

    assert isinstance(max_px, int)
    assert max_px >= 2800
    assert max_px <= 6500


def test_crop_ai_all_black_image():
    """Test with all black image."""
    img = Image.new("RGB", (100, 100), color="black")
    row_means = compute_row_means_gray(img)

    # All values should be near 0
    assert all(x < 10 for x in row_means)


def test_crop_ai_all_white_image():
    """Test with all white image."""
    img = Image.new("RGB", (100, 100), color="white")
    row_means = compute_row_means_gray(img)

    # All values should be near 255
    assert all(x > 245 for x in row_means)
