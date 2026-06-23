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
    """Quy trình gợi ý tối ưu: chạy local logic trước, chỉ gọi AI cho các khúc quá dài (> 1500px)."""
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
    
    # Tìm các phân đoạn có chiều cao quá dài (> 1500px)
    points = [0] + sorted(cuts) + [stitched_height]
    oversized_sections = []
    for i in range(len(points) - 1):
        y0, y1 = points[i], points[i + 1]
        height = y1 - y0
        if height > 1500:
            oversized_sections.append((i, y0, y1))
            
    # Gọi AI Vision chọn lọc
    runtime = Settings.resolve_ai_runtime()
    api_key = str(runtime.get("api_key") or "").strip()
    models = runtime.get("models") or {}
    model = str(models.get("crop_agent") or models.get("main_model") or "").strip()
    
    suggested_splits = []
    source = "cv"
    notes = "Chạy Heuristic thông minh."
    
    if api_key and model and oversized_sections:
        try:
            client = _build_client(runtime)
            suggested_splits = suggest_splits_via_vision(
                client=client,
                model=model,
                stitched=stitched,
                oversized_sections=oversized_sections,
                use_cache=True,
            )
            if suggested_splits:
                cuts = _apply_suggested_splits(cuts, suggested_splits, stitched_height)
                source = "cv+vision_selective"
                notes = f"AI Vision đã chia nhỏ {len(suggested_splits)} điểm cắt từ {len(oversized_sections)} khúc quá dài."
        except Exception as e:
            logger.exception("AI split failed: %s", e)
            notes += f" | AI lỗi: {e}"
            
    section_count = len([c for c in cuts if 0 < c < stitched_height]) + 1
    
    return {
        "cuts": cuts,
        "excluded_sections": [],
        "confidence_scores": [],
        "reasons": [],
        "unsure_indices": [],
        "source": source,
        "notes": notes,
        "stitched_height": stitched_height,
        "meta": {
            **constraint_meta,
            "section_count": section_count,
            "tier": tier,
            "oversized_count": len(oversized_sections),
        },
    }
