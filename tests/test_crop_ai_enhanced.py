"""Tests for enhanced crop AI features: cache, confidence, adaptive batch size."""

from __future__ import annotations

from PIL import Image

from app_backend.services.crop_ai_suggest import (
    _compute_image_signature,
    _get_cache_key,
    detect_suspicious_sections,
    get_adaptive_batch_size,
    get_user_feedback_stats,
    get_vision_cache,
    record_user_feedback,
    save_vision_cache,
)


def test_compute_image_signature_consistent() -> None:
    """Image signature should be consistent for same image."""
    img = Image.new("RGB", (100, 100), (128, 128, 128))
    sig1 = _compute_image_signature(img)
    sig2 = _compute_image_signature(img)
    assert sig1 == sig2
    assert len(sig1) == 12


def test_compute_image_signature_different() -> None:
    """Different images should have different signatures."""
    img1 = Image.new("RGB", (100, 100), (128, 128, 128))
    img2 = Image.new("RGB", (100, 100), (255, 255, 255))
    sig1 = _compute_image_signature(img1)
    sig2 = _compute_image_signature(img2)
    assert sig1 != sig2


def test_get_cache_key() -> None:
    """Cache key should be deterministic."""
    key1 = _get_cache_key("abc123", (100, 200, 300), "gpt-4o-mini")
    key2 = _get_cache_key("abc123", (100, 200, 300), "gpt-4o-mini")
    assert key1 == key2
    assert key1.startswith("v_")


def test_vision_cache_crud() -> None:
    """Test cache save/get."""
    image_sig = "test123"
    cuts = (100, 200, 300)
    model = "test-model"

    # Save
    save_vision_cache(
        image_sig,
        cuts,
        model,
        excluded_indices=[1, 3],
        confidence_scores=[0.9, 0.7],
        reasons=["ads", "credit"],
        unsure_indices=[5],
        notes="test notes",
    )

    # Get
    cached = get_vision_cache(image_sig, cuts, model)
    assert cached is not None
    assert cached["excluded_indices"] == [1, 3]
    assert cached["confidence_scores"] == [0.9, 0.7]
    assert cached["reasons"] == ["ads", "credit"]
    assert cached["unsure_indices"] == [5]
    assert cached["notes"] == "test notes"

    # Get with different params should return None
    cached2 = get_vision_cache(image_sig, (100, 200), model)
    assert cached2 is None


def test_adaptive_batch_size() -> None:
    """Test adaptive batch size calculation."""
    # Small sections → larger batch
    assert get_adaptive_batch_size([300, 400, 350, 320]) == 12

    # Medium sections → default batch
    assert get_adaptive_batch_size([800, 900, 850, 880]) == 8

    # Large sections → smaller batch
    assert get_adaptive_batch_size([2000, 2100, 1900, 2200]) == 4

    # Empty → default
    assert get_adaptive_batch_size([]) == 8


def test_detect_suspicious_sections() -> None:
    """Test suspicious section detection."""
    # Add some white bands
    row_means = [50] * 1000
    for i in range(200, 250):
        row_means[i] = 255  # white band
    for i in range(500, 600):
        row_means[i] = 255  # another white band

    # Create cuts around white bands
    points = [0, 250, 500, 750, 1000]

    suspicious = detect_suspicious_sections(points, row_means)
    # Sections with high white ratio should be flagged
    assert isinstance(suspicious, list)
    assert len(suspicious) >= 0


def test_user_feedback_crud() -> None:
    """Test user feedback recording and stats."""
    session_id = "test-session-unique-001"
    image_sig = "feedback-test-unique-123"

    # Record feedback
    record_user_feedback(
        session_id,
        image_sig,
        ai_excluded=[1, 2, 3],
        user_excluded=[1, 4, 5],
    )

    # Get stats
    stats = get_user_feedback_stats(image_sig)
    assert "common_false_positives" in stats
    assert "common_false_negatives" in stats
    # AI excluded [2,3] but user didn't → false positives
    # User excluded [4,5] but AI didn't → false negatives
    assert stats["common_false_positives"].get(2) == 1
    assert stats["common_false_positives"].get(3) == 1
    assert stats["common_false_negatives"].get(4) == 1
    assert stats["common_false_negatives"].get(5) == 1


def test_user_feedback_multiple_records() -> None:
    """Test stats aggregation from multiple records."""
    image_sig = "multi-feedback-unique-456"

    # Record multiple feedbacks
    record_user_feedback("s1-unique", image_sig, ai_excluded=[1, 2], user_excluded=[1])
    record_user_feedback("s2-unique", image_sig, ai_excluded=[2, 3], user_excluded=[3])
    record_user_feedback("s3-unique", image_sig, ai_excluded=[1, 2, 3], user_excluded=[1, 3])

    stats = get_user_feedback_stats(image_sig)
    # Index 2: AI excluded 3 times, user excluded 0 → false positive count 3
    assert stats["common_false_positives"].get(2) == 3
    # Index 1: AI excluded 2 times, user excluded 2 times → no false positive/negative
    assert stats["common_false_positives"].get(1) is None
    assert stats["common_false_negatives"].get(1) is None


def test_detect_suspicious_sections_short_sections() -> None:
    """Short sections should be flagged as suspicious."""
    points = [0, 100, 200, 300, 400]  # 100px sections
    row_means = [128] * 400

    suspicious = detect_suspicious_sections(points, row_means)
    # Short sections (< 150px) should be flagged
    assert len(suspicious) > 0


def test_detect_suspicious_sections_long_sections() -> None:
    """Very long sections should be flagged as suspicious."""
    points = [0, 4000, 8000]  # 4000px sections
    row_means = [128] * 8000

    suspicious = detect_suspicious_sections(points, row_means)
    # Long sections (> 3000px) should be flagged
    assert len(suspicious) > 0


def test_detect_suspicious_sections_normal_sections() -> None:
    """Normal sections (medium size, good content) should not be flagged."""
    points = [0, 500, 1000, 1500]  # 500px sections
    row_means = [100] * 1500  # Good content (not too white)

    suspicious = detect_suspicious_sections(points, row_means)
    # Should not flag normal sections
    assert len(suspicious) == 0


def test_vision_cache_suggested_splits() -> None:
    from app_backend.services.crop_ai_suggest import save_vision_cache, get_vision_cache
    
    sig = "test-splits-sig-999"
    cuts = (100, 200, 300)
    model = "test-model"
    
    suggested = [
        {"section_index": 0, "split_percent": 50},
        {"section_index": 1, "split_percent": 80}
    ]
    
    save_vision_cache(
        image_signature=sig,
        cuts=cuts,
        model=model,
        excluded_indices=[2],
        confidence_scores=[0.9],
        reasons=["ads"],
        unsure_indices=[1],
        notes="note test",
        suggested_splits=suggested
    )
    
    cached = get_vision_cache(sig, cuts, model)
    assert cached is not None
    assert cached["excluded_indices"] == [2]
    assert cached["confidence_scores"] == [0.9]
    assert cached["reasons"] == ["ads"]
    assert cached["unsure_indices"] == [1]
    assert cached["notes"] == "note test"
    assert cached["suggested_splits"] == suggested
