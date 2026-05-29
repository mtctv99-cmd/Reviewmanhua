"""Suggest crop service — heuristic + vision tiers (fast/balanced/best)."""

from __future__ import annotations

import logging
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.core.settings import Settings
from app_backend.services.crop_ai_suggest import (
    compute_row_means_gray,
    detect_suspicious_sections,
    enforce_section_constraints,
    find_whitespace_cut_ys,
    get_adaptive_batch_size,
    suggest_excluded_via_vision,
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


def _empty_result(
    cuts: list[int],
    constraint_meta: dict,
    section_count: int,
    stitched_height: int,
    notes: str,
    tier: str,
    *,
    source: str = "cv",
    extra_meta: dict | None = None,
) -> dict:
    meta = {**constraint_meta, "section_count": section_count, "tier": tier}
    if extra_meta:
        meta.update(extra_meta)
    return {
        "cuts": cuts,
        "excluded_sections": [],
        "confidence_scores": [],
        "reasons": [],
        "unsure_indices": [],
        "source": source,
        "notes": notes,
        "stitched_height": stitched_height,
        "meta": meta,
    }


def suggest_crop(
    *,
    session_id: str,
    downloaded_files: list[dict],
    tier: str = "balanced",
    stitched_cache: dict[str, Any],
) -> dict:
    """Gợi ý đường cắt — heuristic + tùy chọn vision theo tier.

    tier: "fast" (heuristic), "balanced" (heuristic + vision selective),
          "best" (heuristic + vision full).
    """
    if not downloaded_files:
        raise ValueError("Chưa có ảnh trong phiên.")

    stitched = get_or_build_stitched(session_id, downloaded_files, cache=stitched_cache)
    stitched_height = stitched.height
    # LazyStitchedImage có method riêng, tránh load toàn bộ vào RAM
    if isinstance(stitched, LazyStitchedImage):
        row_means = stitched.compute_row_means_gray()
    else:
        row_means = compute_row_means_gray(stitched)
    cuts = find_whitespace_cut_ys(row_means, height=stitched_height)
    cuts, constraint_meta = enforce_section_constraints(cuts, stitched_height, row_means)
    section_count = len([c for c in cuts if 0 < c < stitched_height]) + 1

    runtime = Settings.resolve_ai_runtime()
    api_key = str(runtime.get("api_key") or "").strip()
    models = runtime.get("models") or {}
    model = str(models.get("crop_agent") or models.get("main_model") or "").strip()

    if tier == "fast":
        return _empty_result(
            cuts,
            constraint_meta,
            section_count,
            stitched_height,
            notes="Chế độ nhanh: chỉ dùng heuristic, không gọi AI.",
            tier=tier,
        )

    if tier == "balanced":
        return _suggest_balanced(
            cuts=cuts,
            row_means=row_means,
            stitched=stitched,
            stitched_height=stitched_height,
            constraint_meta=constraint_meta,
            section_count=section_count,
            session_id=session_id,
            tier=tier,
            runtime=runtime,
            api_key=api_key,
            model=model,
        )

    return _suggest_best(
        cuts=cuts,
        stitched=stitched,
        stitched_height=stitched_height,
        constraint_meta=constraint_meta,
        section_count=section_count,
        session_id=session_id,
        tier=tier,
        runtime=runtime,
        api_key=api_key,
        model=model,
    )


def _suggest_balanced(
    *,
    cuts: list[int],
    row_means,
    stitched,
    stitched_height: int,
    constraint_meta: dict,
    section_count: int,
    session_id: str,
    tier: str,
    runtime: dict,
    api_key: str,
    model: str,
) -> dict:
    notes_parts: list[str] = []
    excluded: list[int] = []
    confidence_scores: list[float] = []
    reasons: list[str] = []
    unsure_indices: list[int] = []
    source = "cv"
    points = (
        [0] + sorted({int(c) for c in cuts if 0 < c < stitched_height}) + [stitched_height]
    )
    suspicious = detect_suspicious_sections(points, row_means)

    if api_key and model and suspicious:
        try:
            client = _build_client(runtime)
            vision_result = suggest_excluded_via_vision(
                client,
                model,
                stitched,
                cuts,
                stitched_height,
                session_id=session_id,
                use_cache=True,
            )
            excluded = vision_result["excluded_indices"]
            confidence_scores = vision_result["confidence_scores"]
            reasons = vision_result["reasons"]
            unsure_indices = vision_result["unsure_indices"]
            from_cache = vision_result.get("from_cache", False)
            if vision_result["notes"]:
                notes_parts.append(vision_result["notes"])
            cache_status = "(từ cache)" if from_cache else ""
            notes_parts.append(
                f"Vision selective: {len(suspicious)} section nghi ngờ {cache_status}."
            )
            source = "cv+vision_selective"
        except Exception as exc:
            logger.exception("suggest_crop:vision_failed session=%s", session_id)
            notes_parts.append(f"Vision lỗi — chỉ dùng đường cắt heuristic: {exc}")
    else:
        notes_parts.append(
            "Chế độ cân bằng: không có section nghi ngờ hoặc chưa cấu hình AI — chỉ dùng heuristic."
        )
    return {
        "cuts": cuts,
        "excluded_sections": excluded,
        "confidence_scores": confidence_scores,
        "reasons": reasons,
        "unsure_indices": unsure_indices,
        "source": source,
        "notes": " ".join(notes_parts).strip(),
        "stitched_height": stitched_height,
        "meta": {
            **constraint_meta,
            "section_count": section_count,
            "tier": tier,
            "suspicious_count": len(suspicious) if suspicious else 0,
        },
    }


def _suggest_best(
    *,
    cuts: list[int],
    stitched,
    stitched_height: int,
    constraint_meta: dict,
    section_count: int,
    session_id: str,
    tier: str,
    runtime: dict,
    api_key: str,
    model: str,
) -> dict:
    notes_parts: list[str] = []
    excluded: list[int] = []
    confidence_scores: list[float] = []
    reasons: list[str] = []
    unsure_indices: list[int] = []
    source = "cv"
    if api_key and model:
        try:
            client = _build_client(runtime)
            vision_result = suggest_excluded_via_vision(
                client,
                model,
                stitched,
                cuts,
                stitched_height,
                session_id=session_id,
                use_cache=True,
            )
            excluded = vision_result["excluded_indices"]
            confidence_scores = vision_result["confidence_scores"]
            reasons = vision_result["reasons"]
            unsure_indices = vision_result["unsure_indices"]
            from_cache = vision_result.get("from_cache", False)
            if vision_result["notes"]:
                notes_parts.append(vision_result["notes"])

            points = (
                [0]
                + sorted({int(c) for c in cuts if 0 < c < stitched_height})
                + [stitched_height]
            )
            section_heights = [points[i + 1] - points[i] for i in range(len(points) - 1)]
            batch_size = get_adaptive_batch_size(section_heights) if section_heights else 8
            batches = max(1, (section_count + batch_size - 1) // batch_size)

            cache_status = "(từ cache)" if from_cache else ""
            notes_parts.append(
                f"Vision full: {batches} lô × adaptive {batch_size} khúc/lô {cache_status}."
            )
            source = "cv+vision"
        except Exception as exc:
            logger.exception("suggest_crop:vision_failed session=%s", session_id)
            notes_parts.append(f"Vision lỗi — chỉ dùng đường cắt heuristic: {exc}")
    else:
        notes_parts.append(
            "Chưa cấu hình API key hoặc model crop — chỉ gợi ý đường cắt từ khoảng trắng."
        )
    return {
        "cuts": cuts,
        "excluded_sections": excluded,
        "confidence_scores": confidence_scores,
        "reasons": reasons,
        "unsure_indices": unsure_indices,
        "source": source,
        "notes": " ".join(notes_parts).strip(),
        "stitched_height": stitched_height,
        "meta": {
            **constraint_meta,
            "section_count": section_count,
            "tier": tier,
        },
    }
