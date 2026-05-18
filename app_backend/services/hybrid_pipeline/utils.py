from __future__ import annotations

import hashlib
import re
from typing import Any


def compute_image_hash(image_path: str) -> str:
    """Compute hash for image caching."""
    try:
        with open(image_path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:16]
    except Exception:
        return ""


def normalize_text(text: str) -> str:
    """Normalize text for comparison."""
    text = re.sub(r"\s+", " ", text)
    text = text.strip()
    return text


def extract_ocr_quotes(evidence: dict[str, Any]) -> list[str]:
    """Extract OCR quotes from evidence packet."""
    quotes = []
    if isinstance(evidence.get("ocr_text"), str):
        ocr = evidence["ocr_text"].strip()
        if ocr and len(ocr) > 3:
            quotes.append(ocr)
    return quotes


def detect_repetition(text: str, previous_texts: list[str], threshold: float = 0.7) -> bool:
    """Detect if text is too similar to previous texts."""
    if not previous_texts:
        return False
    
    text_lower = text.lower()
    words = set(text_lower.split())
    
    if len(words) < 5:
        return False
    
    for prev in previous_texts[-3:]:
        prev_words = set(prev.lower().split())
        if len(prev_words) < 5:
            continue
        
        overlap = len(words & prev_words)
        similarity = overlap / len(words)
        
        if similarity > threshold:
            return True
    
    return False


def detect_repeated_opener(text: str, previous_texts: list[str]) -> str | None:
    """Detect if text starts with same pattern as previous texts."""
    if not previous_texts:
        return None
    
    opener_pattern = r"^([^,\.!?]{3,20})[,\.]?"
    match = re.match(opener_pattern, text)
    if not match:
        return None
    
    current_opener = match.group(1).strip().lower()
    
    for prev in previous_texts[-3:]:
        prev_match = re.match(opener_pattern, prev)
        if prev_match:
            prev_opener = prev_match.group(1).strip().lower()
            if current_opener == prev_opener:
                return current_opener
    
    return None


def estimate_target_length(evidence: dict[str, Any], tempo: str = "medium") -> tuple[int, int]:
    """Estimate target text length based on evidence and tempo."""
    base_lengths = {
        "short": (30, 80),
        "medium": (50, 150),
        "emphasis": (80, 200),
    }
    
    min_len, max_len = base_lengths.get(tempo, (50, 150))
    
    # Adjust based on OCR presence
    if evidence.get("ocr_text"):
        min_len += 20
        max_len += 30
    
    # Adjust based on character count
    char_count = len(evidence.get("characters", []))
    if char_count > 2:
        min_len += 20
        max_len += 40
    
    return (min_len, max_len)


def split_into_batches(items: list[Any], batch_size: int) -> list[list[Any]]:
    """Split list into batches."""
    batches = []
    for i in range(0, len(items), batch_size):
        batches.append(items[i:i + batch_size])
    return batches


def merge_character_names(names: list[str]) -> list[str]:
    """Merge similar character names."""
    if not names:
        return []
    
    unique = []
    for name in names:
        name_lower = name.lower()
        is_duplicate = False
        
        for existing in unique:
            if name_lower == existing.lower():
                is_duplicate = True
                break
            # Check if one is substring of another
            if name_lower in existing.lower() or existing.lower() in name_lower:
                is_duplicate = True
                break
        
        if not is_duplicate:
            unique.append(name)
    
    return unique
