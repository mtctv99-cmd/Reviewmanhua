"""Unit tests cho vision cache — hit, miss, signature, clear."""

from app_backend.services.story_agent._cache import CacheMixin


class DummyCache(CacheMixin):
    def __init__(self):
        self._vision_cache_store = {}
        self.logger = __import__("logging").getLogger("test")


def test_cache_miss_returns_none():
    cache = DummyCache()
    result = cache._get_vision_cache("nonexistent")
    assert result is None


def test_cache_hit_returns_stored():
    cache = DummyCache()
    cache._set_vision_cache("sig123", {"data": "test"})
    result = cache._get_vision_cache("sig123")
    assert result == {"data": "test"}


def test_cache_overwrite():
    cache = DummyCache()
    cache._set_vision_cache("sig1", {"data": "old"})
    cache._set_vision_cache("sig1", {"data": "new"})
    assert cache._get_vision_cache("sig1") == {"data": "new"}


def test_cache_clear():
    cache = DummyCache()
    cache._set_vision_cache("sig1", {"data": "a"})
    cache._set_vision_cache("sig2", {"data": "b"})
    cache._clear_vision_cache()
    assert cache._get_vision_cache("sig1") is None
    assert cache._get_vision_cache("sig2") is None


def test_image_signature_consistency():
    cache = DummyCache()
    sig1 = cache._image_signature(__file__)
    sig2 = cache._image_signature(__file__)
    assert sig1 == sig2
    assert len(sig1) == 64  # SHA256 hex


def test_image_signature_different_files():
    cache = DummyCache()
    # Just test that signature is non-empty for existing file
    sig = cache._image_signature(__file__)
    assert sig
    assert len(sig) == 64


def test_cache_independent_per_instance():
    cache1 = DummyCache()
    cache2 = DummyCache()
    cache1._set_vision_cache("key", {"val": 1})
    assert cache2._get_vision_cache("key") is None
