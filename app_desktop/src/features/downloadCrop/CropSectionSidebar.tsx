import { type JSX, useCallback } from "react";
import { Circle, X } from "@phosphor-icons/react";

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
  onScrollToSection: (sectionStart: number) => void;
  previewScale: number;
};

export function CropSectionSidebar({
  sections,
  excludedSections,
  aiReasons,
  aiExcludedIndices,
  onToggleExclude,
  onScrollToSection,
  previewScale,
}: CropSectionSidebarProps): JSX.Element {
  const getAiReason = useCallback(
    (sectionIndex: number): string | null => {
      if (!aiExcludedIndices || !aiReasons) return null;
      const pos = aiExcludedIndices.indexOf(sectionIndex);
      if (pos === -1) return null;
      return aiReasons[pos] || null;
    },
    [aiExcludedIndices, aiReasons],
  );

  return (
    <div className="crop-section-sidebar">
      <div className="crop-section-sidebar-header">
        <span className="crop-section-sidebar-title">Khúc</span>
        <span className="crop-section-sidebar-count">{sections.length}</span>
      </div>
      <div className="crop-section-sidebar-list">
        {sections.map((section) => {
          const isExcluded = excludedSections.includes(section.index);
          const reason = getAiReason(section.index);
          return (
            <div
              key={section.index}
              className={`crop-section-sidebar-item${isExcluded ? " excluded" : ""}`}
              role="button"
              tabIndex={0}
              onClick={() => onScrollToSection(section.start)}
              onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onScrollToSection(section.start); } }}
              title={`Nhấn để cuộn tới khúc #${section.index}`}
            >
              <div className="crop-section-sidebar-item-main">
                <span className="crop-section-sidebar-idx">#{section.index}</span>
                <span className="crop-section-sidebar-height">{section.height}px</span>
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
      </div>
    </div>
  );
}
