"""Constants for streaming pipeline post-processing."""

from __future__ import annotations

# Whitelist of opener phrases the Writer/Pool_S can pick when
# continuity_type is not "none". Pool_S may emit a bare phrase or use one
# of these — anything not in this list still works but the Critic prefers
# these for diversity bookkeeping.
ALLOWED_CONTINUITY_PHRASES: list[str] = [
    "Vừa nghe tới đây,",
    "Sau lời ấy,",
    "Còn ở phía bên kia,",
    "Trái ngược hẳn với đối thủ,",
    "Lúc bầu không khí vừa chùng xuống,",
    "Căng thẳng chưa kịp tan,",
    "Giữa lúc mọi ánh mắt còn dồn lại,",
    "Trong khi hắn còn do dự,",
    "Đúng lúc ấy,",
    "Lúc này,",
    "Sau cơn đau ấy,",
    "Trái với vẻ im ắng ban nãy,",
]

# Maximum words allowed in a final narration. Pool_W enforces this via
# apply_anti_repeat_guard; the Critic also flags overflow.
MAX_WORDS: int = 32

# Similarity threshold above which two adjacent narration segments are
# considered duplicates and one is dropped.
SIMILARITY_THRESHOLD: float = 0.86

# Minimum similarity for find_closest_known_name to accept a fuzzy match.
LEVENSHTEIN_SIMILARITY_THRESHOLD: float = 0.72

# Window (in narration history) within which we don't reuse the same opener.
MAX_SAME_OPENING_WINDOW: int = 3
