import { memo, type JSX, useCallback, useState, useEffect, useMemo } from "react";
import { Circle, X, CircleNotch } from "@phosphor-icons/react";

import { iconSize, iconWeight } from "../../components/ui";
import { computeSectionExportMap, type SectionExportInfo } from "../downloadCrop/downloadCropShared";

type SectionInfo = {
  index: number;
  start: number;
  end: number;
  height: number;
};

type CropSectionSidebarProps = {
  sections: SectionInfo[];
  excludedSections: number[];
  exportMap?: Map<number, SectionExportInfo>;
  /** AI reasons per excluded index (sparse — may not cover all). */
  aiReasons?: string[];
  /** AI excluded indices (original from suggest). */
  aiExcludedIndices?: number[];
  onToggleExclude: (index: number) => void;
  /** Toggle cả nhóm khúc loại kề nhau trong 1 lần (1 history entry). */
  onToggleExcludeGroup?: (indices: number[]) => void;
  onScrollToSection: (sectionStart: number, sectionEnd: number) => void;
  previewScale?: number;
  isLoadingHeuristic?: boolean;
  shortSectionThreshold?: number;
  remoteWeb?: boolean;
};

export const CropSectionSidebar = memo(function CropSectionSidebar({
  sections,
  excludedSections,
  exportMap: providedExportMap,
  aiReasons,
  aiExcludedIndices,
  onToggleExclude,
  onToggleExcludeGroup,
  onScrollToSection,
  isLoadingHeuristic,
  shortSectionThreshold = 200,
  remoteWeb = false,
}: CropSectionSidebarProps): JSX.Element {
  const [oversizedOnly, setOversizedOnly] = useState(false);
  const [minHeightThreshold, setMinHeightThreshold] = useState(1800);
  const [visibleLimit, setVisibleLimit] = useState(100);

  const aiReasonMap = useMemo(() => {
    const map = new Map<number, string>();
    if (!aiExcludedIndices || !aiReasons) return map;
    const len = Math.min(aiExcludedIndices.length, aiReasons.length);
    for (let i = 0; i < len; i++) {
      map.set(aiExcludedIndices[i], aiReasons[i]);
    }
    return map;
  }, [aiExcludedIndices, aiReasons]);

  const getAiReason = useCallback(
    (sectionIndex: number): string | null => {
      return aiReasonMap.get(sectionIndex) || null;
    },
    [aiReasonMap],
  );

  const safeSections = Array.isArray(sections) ? sections : [];
  const safeExcluded = Array.isArray(excludedSections) ? excludedSections : [];

  const safeExcludedSet = useMemo(() => new Set(safeExcluded), [safeExcluded]);

  const exportMap = useMemo(() => {
    if (providedExportMap) return providedExportMap;
    return computeSectionExportMap(safeSections, safeExcluded);
  }, [providedExportMap, safeSections, safeExcluded]);
  const totalKept = exportMap.size;

  // Gộp các khúc LOẠI kề nhau thành 1 hàng duy nhất.
  // VD: #5, #6, #7 cùng bị loại và kề nhau -> 1 hàng "#5–7 (gộp 3 khúc)".
  type DisplayItem =
    | { kind: "single"; section: SectionInfo }
    | { kind: "group"; indices: number[]; start: number; end: number; height: number };
  const groupedItems: DisplayItem[] = useMemo(() => {
    const items: DisplayItem[] = [];
    let i = 0;
    while (i < safeSections.length) {
      const cur = safeSections[i];
      if (!cur) { i += 1; continue; }
      const curExcluded = safeExcludedSet.has(cur.index);
      if (!curExcluded) {
        items.push({ kind: "single", section: cur });
        i += 1;
        continue;
      }
      // Gom chuỗi khúc loại liên tiếp (index liên tục + Y kề nhau <= 5px)
      const indices = [cur.index];
      let start = cur.start;
      let end = cur.end;
      let j = i + 1;
      while (j < safeSections.length) {
        const nxt = safeSections[j];
        if (!nxt || !safeExcludedSet.has(nxt.index)) break;
        if (nxt.index !== indices[indices.length - 1] + 1) break;
        if (nxt.start > end + 5) break;
        indices.push(nxt.index);
        end = nxt.end;
        j += 1;
      }
      if (indices.length > 1) {
        items.push({ kind: "group", indices, start, end, height: end - start });
      } else {
        items.push({ kind: "single", section: cur });
      }
      i = j;
    }
    return items;
  }, [safeSections, safeExcludedSet]);

  const displayItems = oversizedOnly
    ? groupedItems.filter((it) =>
        it.kind === "single" ? it.section.height > minHeightThreshold : it.height > minHeightThreshold,
      )
    : groupedItems;

  const visibleItems = displayItems.slice(0, visibleLimit);
  const hasMore = displayItems.length > visibleLimit;

  const handleToggleItem = (item: DisplayItem) => {
    if (item.kind === "single") {
      onToggleExclude(item.section.index);
    } else if (onToggleExcludeGroup) {
      onToggleExcludeGroup(item.indices);
    } else {
      item.indices.forEach((idx) => onToggleExclude(idx));
    }
  };

  return (
    <div className="crop-section-sidebar">
      <div className="crop-section-sidebar-header">
        <div style={{ display: "flex", flexDirection: "column", gap: "6px", width: "100%" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "6px" }}>
            <span className="crop-section-sidebar-title">{oversizedOnly ? "Khúc dài" : "Danh sách khúc"}</span>
            <span
              className="crop-section-sidebar-count"
              title={`Tổng ${safeSections.length} khúc: ${totalKept} khúc lấy (${totalKept > 0 ? `frame_0001.jpg → frame_${String(totalKept).padStart(4, "0")}.jpg` : "0 file"}), ${safeExcluded.length} khúc loại`}
            >
              Lấy: {totalKept}/{safeSections.length}
            </span>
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
          <span style={{ fontSize: "10px", color: "var(--text-muted)", lineHeight: "1.2", marginTop: "2px" }}>
            {remoteWeb
              ? "* Chạm/click 1 lần đặt dao; đúp chuột (hoặc chuột phải) để bật/tắt vùng bỏ"
              : "* Chuột phải vào ảnh để bật/tắt thủ công từng khúc"}
          </span>
        </div>
      </div>
      <div className="crop-section-sidebar-list">
        {visibleItems.map((item) => {
          if (item.kind === "group") {
            const first = item.indices[0];
            const last = item.indices[item.indices.length - 1];
            return (
              <div
                key={`group-${first}-${last}`}
                className="crop-section-sidebar-item excluded crop-section-sidebar-item--grouped"
                role="button"
                tabIndex={0}
                onClick={() => onScrollToSection(item.start, item.end)}
                onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onScrollToSection(item.start, item.end); } }}
                title={`Nhấn để cuộn tới khúc loại gộp #${first}–#${last}`}
              >
                <div className="crop-section-sidebar-item-main">
                  <span className="crop-section-sidebar-idx">#{first}–#{last}</span>
                  <span
                    className="crop-section-sidebar-height"
                    style={{ textDecoration: "line-through" }}
                  >
                    {item.height}px
                  </span>
                  <button
                    type="button"
                    className="crop-section-sidebar-toggle active"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleToggleItem(item);
                    }}
                    title={`Bỏ loại cả cụm ${item.indices.length} khúc này`}
                    aria-label="Bỏ loại cả cụm"
                  >
                    <X size={iconSize.sm} weight={iconWeight.regular} />
                  </button>
                </div>
                <span className="crop-section-sidebar-reason">
                  {`Đã gộp ${item.indices.length} khúc loại kề nhau → 1 khúc loại`}
                </span>
              </div>
            );
          }
          const section = item.section;
          const isExcluded = safeExcludedSet.has(section.index);
          const exportInfo = exportMap.get(section.index);
          const reason = getAiReason(section.index);
          const isShort = shortSectionThreshold > 0 && section.height < shortSectionThreshold;
          const displayReason = isExcluded
            ? (isShort ? `Tự động loại (< ${shortSectionThreshold}px)` : (reason || "Đã loại bỏ"))
            : (isShort ? `Khúc ngắn (< ${shortSectionThreshold}px)` : null);
          return (
            <div
              key={section.start}
              className={`crop-section-sidebar-item${isExcluded ? " excluded" : ""}`}
              role="button"
              tabIndex={0}
              onClick={() => onScrollToSection(section.start, section.end)}
              onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onScrollToSection(section.start, section.end); } }}
              title={
                exportInfo
                  ? `Khúc lấy #${exportInfo.exportIndex} (File xuất: ${exportInfo.filename}) · Cao ${section.height}px`
                  : `Nhấn để cuộn tới khúc #${section.index}${isShort ? ` (Khúc ngắn < ${shortSectionThreshold}px)` : ""}`
              }
            >
              <div className="crop-section-sidebar-item-main">
                {exportInfo ? (
                  <span className="crop-section-sidebar-export-tag" title={`Khúc lấy #${exportInfo.exportIndex} — Tên file xuất: ${exportInfo.filename}`}>
                    <strong className="crop-section-sidebar-export-order">#{exportInfo.exportIndex}</strong>
                    <span>{exportInfo.filename}</span>
                  </span>
                ) : (
                  <span className="crop-section-sidebar-idx">#{section.index}</span>
                )}
                <span
                  className="crop-section-sidebar-height"
                  style={{
                    color: section.height > 1800
                      ? "var(--color-danger, #ef4444)"
                      : isShort
                      ? "var(--text-muted, #71717a)"
                      : "inherit",
                    textDecoration: isExcluded ? "line-through" : "none",
                  }}
                >
                  {section.height}px
                </span>
                <button
                  type="button"
                  className={`crop-section-sidebar-toggle${isExcluded ? " active" : ""}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    handleToggleItem(item);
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
              {displayReason && (
                <span className="crop-section-sidebar-reason">{displayReason}</span>
              )}
            </div>
          );
        })}
        {hasMore && (
          <div style={{ display: "flex", gap: "6px", width: "100%", marginTop: "6px" }}>
            <button
              type="button"
              onClick={() => setVisibleLimit((prev) => Math.min(prev + 100, displayItems.length))}
              style={{
                flex: 1, padding: "8px", fontSize: "12px", cursor: "pointer",
                border: "1px dashed var(--color-border)", borderRadius: "4px",
                background: "transparent", color: "var(--color-primary)",
              }}
            >
              Hiện thêm +100 khúc ({visibleItems.length}/{displayItems.length})
            </button>
            {displayItems.length > 200 && visibleLimit < 500 && (
              <button
                type="button"
                onClick={() => setVisibleLimit(Math.min(500, displayItems.length))}
                style={{
                  padding: "8px", fontSize: "12px", cursor: "pointer",
                  border: "1px dashed var(--color-border)", borderRadius: "4px",
                  background: "transparent", color: "var(--color-primary)",
                }}
                title="Hiển thị tối đa 500 khúc trong sidebar để tránh đơ giao diện"
              >
                Tối đa 500
              </button>
            )}
          </div>
        )}
        {visibleLimit > 100 && (
          <button
            type="button"
            onClick={() => setVisibleLimit(100)}
            style={{
              width: "100%", padding: "8px", fontSize: "12px", cursor: "pointer",
              border: "1px dashed var(--color-border)", borderRadius: "4px",
              background: "transparent", color: "var(--text-tertiary)", marginTop: "4px",
            }}
          >
            Thu gọn (hiện 100 khúc)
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

