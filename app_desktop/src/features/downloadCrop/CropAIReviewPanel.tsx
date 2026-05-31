import { type JSX } from "react";
import { Warning, X } from "@phosphor-icons/react";

import type { CropSuggestionResult } from "./downloadCropShared";

type CropAIReviewPanelProps = {
  suggestion: CropSuggestionResult | null;
  loading: boolean;
  onApply: (suggestion: CropSuggestionResult) => void;
  onDismiss: () => void;
  onTierChange: (tier: "fast" | "balanced" | "best") => void;
  currentTier: "fast" | "balanced" | "best";
};

export function CropAIReviewPanel({
  suggestion,
  loading,
  onApply,
  onDismiss,
  onTierChange,
  currentTier,
}: CropAIReviewPanelProps): JSX.Element | null {
  if (!suggestion && !loading) {
    return null;
  }

  const getConfidenceTier = (confidence: number): "high" | "medium" | "low" => {
    if (confidence >= 0.8) return "high";
    if (confidence >= 0.6) return "medium";
    return "low";
  };

  const getConfidenceLabel = (confidence: number) => {
    if (confidence >= 0.8) return "Cao";
    if (confidence >= 0.6) return "Trung bình";
    return "Thấp";
  };

  return (
    <>
      <div
        className="crop-ai-review-drawer-overlay"
        role="presentation"
        onClick={onDismiss}
      />
      <div
        className="crop-ai-review-drawer"
        role="dialog"
        aria-modal="false"
        aria-label="Gợi ý cắt AI"
      >
        <button
          type="button"
          className="crop-ai-review-drawer-close"
          onClick={onDismiss}
          aria-label="Đóng bảng gợi ý"
        >
          <X size={16} weight="regular" />
        </button>
        <div className="crop-ai-review-panel">
      <div className="crop-ai-review-header">
        <h3 className="crop-ai-review-title">Gợi ý AI</h3>
        <div className="crop-ai-review-tiers">
          <button
            type="button"
            className={`crop-ai-tier-btn ${currentTier === "fast" ? "active" : ""}`}
            onClick={() => onTierChange("fast")}
            disabled={loading}
          >
            <span className="crop-ai-tier-label">Nhanh</span>
            <span className="crop-ai-tier-desc">Chỉ heuristic</span>
          </button>
          <button
            type="button"
            className={`crop-ai-tier-btn ${currentTier === "balanced" ? "active" : ""}`}
            onClick={() => onTierChange("balanced")}
            disabled={loading}
          >
            <span className="crop-ai-tier-label">Cân bằng</span>
            <span className="crop-ai-tier-desc">Heuristic + vision có chọn lọc</span>
          </button>
          <button
            type="button"
            className={`crop-ai-tier-btn ${currentTier === "best" ? "active" : ""}`}
            onClick={() => onTierChange("best")}
            disabled={loading}
          >
            <span className="crop-ai-tier-label">Tốt nhất</span>
            <span className="crop-ai-tier-desc">Vision đầy đủ</span>
          </button>
        </div>
      </div>

      {loading && (
        <div className="crop-ai-review-loading">
          <div className="crop-ai-spinner" />
          <p>Đang phân tích ảnh…</p>
        </div>
      )}

      {suggestion && !loading && (
        <div className="crop-ai-review-content">
          <div className="crop-ai-review-summary">
            <div className="crop-ai-review-stat">
              <span className="crop-ai-review-stat-label">Nguồn:</span>
              <span className="crop-ai-review-stat-value">{suggestion.source}</span>
            </div>
            <div className="crop-ai-review-stat">
              <span className="crop-ai-review-stat-label">Khúc:</span>
              <span className="crop-ai-review-stat-value">{suggestion.meta?.section_count ?? "·"}</span>
            </div>
            <div className="crop-ai-review-stat">
              <span className="crop-ai-review-stat-label">Đã loại:</span>
              <span className="crop-ai-review-stat-value">{suggestion.excluded_sections.length}</span>
            </div>
            {suggestion.meta.suspicious_count !== undefined && (
              <div className="crop-ai-review-stat">
                <span className="crop-ai-review-stat-label">Đáng ngờ:</span>
                <span className="crop-ai-review-stat-value">
                  {suggestion.meta.suspicious_count}
                </span>
              </div>
            )}
          </div>

          {suggestion.notes && (
            <div className="crop-ai-review-notes">{suggestion.notes}</div>
          )}

          {suggestion.excluded_sections.length > 0 && (
            <div className="crop-ai-review-excluded">
              <h4>Khúc gợi ý loại bỏ</h4>
              <div className="crop-ai-review-excluded-list">
                {suggestion.excluded_sections.map((idx, i) => {
                  const confidence = suggestion.confidence_scores[i] || 0.5;
                  const reason = suggestion.reasons[i] || "không rõ";
                  const isUnsure = suggestion.unsure_indices.includes(idx);

                  return (
                    <div
                      key={idx}
                      className={`crop-ai-review-excluded-item ${isUnsure ? "unsure" : ""}`}
                    >
                      <div className="crop-ai-review-excluded-idx">#{idx}</div>
                      <div className="crop-ai-review-excluded-reason">{reason}</div>
                      <div
                        className={`crop-ai-review-excluded-confidence is-${getConfidenceTier(confidence)}`}
                      >
                        {getConfidenceLabel(confidence)} ({Math.round(confidence * 100)}%)
                      </div>
                      {isUnsure && (
                        <div className="crop-ai-review-excluded-badge">
                          <Warning size={12} weight="regular" aria-hidden />
                          Chưa chắc
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {suggestion.unsure_indices.length > 0 && (
            <div className="crop-ai-review-unsure">
              <h4>Khúc cần kiểm tra</h4>
              <p className="crop-ai-review-unsure-text">
                Các khúc #{suggestion.unsure_indices.join(", #")} có thể cần xem lại thủ công.
              </p>
            </div>
          )}

          <div className="crop-ai-review-actions">
            <button
              type="button"
              className="crop-ai-review-btn crop-ai-review-btn--primary"
              onClick={() => onApply(suggestion)}
            >
              Áp dụng gợi ý
            </button>
            <button
              type="button"
              className="crop-ai-review-btn crop-ai-review-btn--secondary"
              onClick={onDismiss}
            >
              Bỏ qua
            </button>
          </div>
        </div>
      )}
        </div>
      </div>
    </>
  );
}
