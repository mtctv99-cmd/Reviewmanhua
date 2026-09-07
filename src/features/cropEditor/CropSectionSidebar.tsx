import { memo, type JSX, useCallback, useState } from "react";
import { Circle, X, Funnel, CircleNotch } from "@phosphor-icons/react";

import { iconSize, iconWeight } from "../../components/ui";

type SectionInfo = {
  index: number;
  start: number;
  end: number;
  height: number;
};

type CropSectionSidebarProps = {
  sections: SectionInfo[];
  excludedSections: number[];
  /** AI reasons per excluded index (sparse — may not cover all). */
  aiReasons?: string[];
  /** AI excluded indices (original from suggest). */
  aiExcludedIndices?: number[];
  onToggleExclude: (index: number) => void;
  onScrollToSection: (sectionStart: number, sectionEnd: number) => void;
  previewScale: number;
  isLoadingHeuristic?: boolean;
  autoRemoveWatermark?: boolean;
  onToggleAutoRemoveWatermark?: (val: boolean) => void;
};

export const CropSectionSidebar = memo(function CropSectionSidebar({
  sections,
  excludedSections,
  aiReasons,
  aiExcludedIndices,
  onToggleExclude,
  onScrollToSection,
  previewScale,
  isLoadingHeuristic,
  autoRemoveWatermark = false,
  onToggleAutoRemoveWatermark,
}: CropSectionSidebarProps): JSX.Element {
  const [oversizedOnly, setOversizedOnly] = useState(true);
  const [minHeightThreshold, setMinHeightThreshold] = useState(1500);
  const [showAllSections, setShowAllSections] = useState(false);
  const MAX_VISIBLE = 100;

  const getAiReason = useCallback(
    (sectionIndex: number): string | null => {
      if (!aiExcludedIndices || !aiReasons) return null;
      const pos = aiExcludedIndices.indexOf(sectionIndex);
      if (pos === -1) return null;
      return aiReasons[pos] || null;
    },
    [aiExcludedIndices, aiReasons],
  );

  const displaySections = oversizedOnly
    ? sections.filter((s) => s.height > minHeightThreshold)
    : sections;

  const visibleSections = showAllSections
    ? displaySections
    : displaySections.slice(0, MAX_VISIBLE);
  const hasMore = displaySections.length > MAX_VISIBLE && !showAllSections;

  return (
    <div className="crop-section-sidebar">
      <div className="crop-section-sidebar-header">
        <div style={{ display: "flex", flexDirection: "column", gap: "6px", width: "100%" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <span className="crop-section-sidebar-title">Khúc dài</span>
            <span className="crop-section-sidebar-count">{showAllSections ? displaySections.length : Math.min(displaySections.length, MAX_VISIBLE)}{displaySections.length > MAX_VISIBLE ? "+" : ""}</span>
          </div>
          <label style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "12px", cursor: "pointer", color: "var(--text-tertiary)" }}>
            <input 
              type="checkbox" 
              checked={oversizedOnly} 
              onChange={(e) => setOversizedOnly(e.target.checked)}
              style={{ margin: 0 }}
            />
            Chỉ hiện khúc dài hơn:
          </label>
          {oversizedOnly && (
            <div style={{ display: "flex", alignItems: "center", gap: "4px", paddingLeft: "20px" }}>
              <input
                type="number"
                value={minHeightThreshold}
                onChange={(e) => setMinHeightThreshold(Number(e.target.value) || 0)}
                step="100"
                style={{ width: "70px", padding: "2px 4px", fontSize: "12px", borderRadius: "4px", border: "1px solid var(--color-border)" }}
              />
              <span style={{ fontSize: "12px", color: "var(--text-tertiary)" }}>px</span>
            </div>
          )}

          <div style={{ borderTop: "1px solid var(--color-border)", margin: "4px 0" }} />

          <label style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "12px", cursor: "pointer", color: autoRemoveWatermark ? "var(--accent-primary)" : "var(--text-tertiary)" }}>
            <input 
              type="checkbox" 
              checked={autoRemoveWatermark} 
              onChange={(e) => onToggleAutoRemoveWatermark?.(e.target.checked)}
              style={{ margin: 0 }}
            />
            <span>Xóa logo tự động (AI)</span>
          </label>
        </div>
      </div>
      <div className="crop-section-sidebar-list">
        {visibleSections.map((section) => {
          const isExcluded = excludedSections.includes(section.index);
          const reason = getAiReason(section.index);
          return (
            <div
              key={section.start}
              className={`crop-section-sidebar-item${isExcluded ? " excluded" : ""}`}
              role="button"
              tabIndex={0}
              onClick={() => onScrollToSection(section.start, section.end)}
              onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onScrollToSection(section.start, section.end); } }}
              title={`Nhấn để cuộn tới khúc #${section.index}`}
            >
              <div className="crop-section-sidebar-item-main">
                <span className="crop-section-sidebar-idx">#{section.index}</span>
                <span className="crop-section-sidebar-height" style={{ color: section.height > 1500 ? "var(--color-danger)" : "inherit" }}>{section.height}px</span>
                <button
                  type="button"
                  className={`crop-section-sidebar-toggle${isExcluded ? " active" : ""}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleExclude(section.index);
                  }}
                  title={isExcluded ? "Bỏ loại khúc này" : "Loại khúc này"}
                  aria-label={isExcluded ? "Bỏ loại" : "Loại"}
                >
                  {isExcluded ? (
                    <X size={iconSize.sm} weight={iconWeight.regular} />
                  ) : (
                    <Circle size={iconSize.sm} weight={iconWeight.regular} />
                  )}
                </button>
              </div>
              {reason && (
                <span className="crop-section-sidebar-reason">{reason}</span>
              )}
            </div>
          );
        })}
        {hasMore && (
          <button
            type="button"
            onClick={() => setShowAllSections(true)}
            style={{
              width: "100%", padding: "8px", fontSize: "12px", cursor: "pointer",
              border: "1px dashed var(--color-border)", borderRadius: "4px",
              background: "transparent", color: "var(--color-primary)",
            }}
          >
            Hiện tất cả ({displaySections.length} khúc)
          </button>
        )}
        {showAllSections && displaySections.length > MAX_VISIBLE && (
          <button
            type="button"
            onClick={() => setShowAllSections(false)}
            style={{
              width: "100%", padding: "8px", fontSize: "12px", cursor: "pointer",
              border: "1px dashed var(--color-border)", borderRadius: "4px",
              background: "transparent", color: "var(--text-tertiary)",
            }}
          >
            Thu gọn (hiện {MAX_VISIBLE} khúc)
          </button>
        )}
        {isLoadingHeuristic && (
          <div style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: "16px 0", gap: "8px", color: "var(--color-primary)" }}>
            <CircleNotch size={18} weight="bold" className="spin" />
            <span style={{ fontSize: "12px", fontWeight: "bold" }}>Đang quét vùng sáng...</span>
          </div>
        )}
      </div>
    </div>
  );});

