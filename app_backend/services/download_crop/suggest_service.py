"""Suggest crop service — Tối ưu hóa: heuristic trước, chỉ dùng AI Vision cho các khúc quá dài."""

from __future__ import annotations

import logging
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.core.settings import Settings
from app_backend.services.crop_ai_suggest import (
    compute_row_means_gray,
    detect_background_color_type,
    enforce_section_constraints,
    find_whitespace_cut_ys,
    suggest_splits_via_vision,
)
from app_backend.services.download_crop.image_pipeline import (
    LazyStitchedImage,
    get_or_build_stitched,
)

logger = logging.getLogger("MKStudio.DownloadCrop.Suggest")


def _build_client(runtime: dict) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(
        base_url=str(runtime.get("base_url") or "https://api.openai.com/v1"),
        api_key=str(runtime.get("api_key") or "").strip(),
        transport_profile=(
            str(runtime.get("transport_override") or "").strip() or "auto"
        ),
        timeout_sec=120,
        max_retries=2,
    )


def _apply_suggested_splits(cuts: list[int], suggested_splits: list[dict], stitched_height: int) -> list[int]:
    """Tính toán tọa độ pixel từ tỷ lệ % AI gợi ý và thêm vào cuts."""
    if not suggested_splits:
        return cuts
    points = [0] + sorted({int(c) for c in cuts if 0 < c < stitched_height}) + [stitched_height]
    new_cuts = set(cuts)
    for split in suggested_splits:
        s_idx = split.get("section_index")
        s_pct = split.get("split_percent")
        if s_idx is None or s_pct is None:
            continue
        if 0 <= s_idx < len(points) - 1:
            y0 = points[s_idx]
            y1 = points[s_idx + 1]
            split_y = y0 + int((y1 - y0) * s_pct / 100)
            if 0 < split_y < stitched_height:
                new_cuts.add(split_y)
    return sorted(new_cuts)


def suggest_crop(
    *,
    session_id: str,
    downloaded_files: list[dict],
    tier: str = "balanced",
    stitched_cache: dict[str, Any],
) -> dict:
    """Trả về ngay lập tức các đường cắt từ local Heuristic trong < 0.1 giây."""
    if not downloaded_files:
        raise ValueError("Chưa có ảnh trong phiên.")

    stitched = get_or_build_stitched(session_id, downloaded_files, cache=stitched_cache)
    stitched_height = stitched.height
    
    if isinstance(stitched, LazyStitchedImage):
        row_means = stitched.compute_row_means_gray()
    else:
        row_means = compute_row_means_gray(stitched)
        
    # Tìm khoảng trắng với gap_threshold = 253.0 và min_gap_rows = 24px để tách sát frame
    cuts = find_whitespace_cut_ys(row_means, height=stitched_height, gap_threshold=253.0, min_gap_rows=24)
    cuts, constraint_meta = enforce_section_constraints(cuts, stitched_height, row_means)
            
    section_count = len([c for c in cuts if 0 < c < stitched_height]) + 1
    
    return {
        "cuts": cuts,
        "excluded_sections": [],
        "confidence_scores": [],
        "reasons": [],
        "unsure_indices": [],
        "source": "cv",
        "notes": "Chạy Heuristic thông minh.",
        "stitched_height": stitched_height,
        "meta": {
            **constraint_meta,
            "section_count": section_count,
            "tier": tier,
        },
    }


def suggest_section(
    *,
    session_id: str,
    downloaded_files: list[dict],
    index: int,
    y0: int,
    y1: int,
    stitched_cache: dict[str, Any],
) -> dict:
    """Gọi AI Vision chỉ để phân tích và đề xuất điểm cắt cho 1 khúc dài duy nhất."""
    stitched = get_or_build_stitched(session_id, downloaded_files, cache=stitched_cache)
    
    runtime = Settings.resolve_ai_runtime()
    api_key = str(runtime.get("api_key") or "").strip()
    models = runtime.get("models") or {}
    model = str(models.get("crop_agent") or models.get("main_model") or "").strip()
    
    suggested_splits = []
    
    if api_key and model:
        try:
            client = _build_client(runtime)
            suggested_splits = suggest_splits_via_vision(
                client=client,
                model=model,
                stitched=stitched,
                oversized_sections=[(index, y0, y1)],
                use_cache=True,
            )
        except Exception as e:
            logger.exception("AI suggest section failed: %s", e)
            
    return {
        "suggested_splits": suggested_splits,
        "index": index,
        "y0": y0,
        "y1": y1,
    }
