"""
Simple in-memory cache for progress API to reduce database queries
"""

import time
from typing import Any, Optional


class ProgressCache:
    """Simple TTL cache for progress data"""

    def __init__(self, ttl_seconds: int = 2):
        self._cache: dict[str, tuple[Any, float]] = {}
        self._ttl = ttl_seconds

    def get(self, key: str) -> Optional[Any]:
        """Get cached value if not expired"""
        if key not in self._cache:
            return None

        value, cached_time = self._cache[key]
        now = time.time()

        if now - cached_time > self._ttl:
            # Expired, remove from cache
            del self._cache[key]
            return None

        return value

    def set(self, key: str, value: Any) -> None:
        """Set cache value with current timestamp"""
        self._cache[key] = (value, time.time())

    def clear(self, key: str) -> None:
        """Clear specific cache entry"""
        if key in self._cache:
            del self._cache[key]

    def clear_all(self) -> None:
        """Clear all cache entries"""
        self._cache.clear()


# Global progress cache instance
_progress_cache = ProgressCache(ttl_seconds=2)


def get_cached_progress(project_id: str) -> Optional[Any]:
    """Get cached progress for project"""
    return _progress_cache.get(f"progress:{project_id}")


def set_cached_progress(project_id: str, data: Any) -> None:
    """Cache progress data for project"""
    _progress_cache.set(f"progress:{project_id}", data)


def clear_progress_cache(project_id: str) -> None:
    """Clear progress cache for project"""
    _progress_cache.clear(f"progress:{project_id}")
