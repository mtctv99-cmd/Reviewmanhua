import { memo, type JSX, useCallback, useState, useEffect, useMemo } from "react";
import { Circle, X, CircleNotch } from "@phosphor-icons/react";

import { iconSize, iconWeight } from "../../components/ui";
import { computeSectionExportMap } from "../downloadCrop/downloadCropShared";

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
  /** Toggle cả nhóm khúc loại kề nhau trong 1 lần (1 history entry). */
  onToggleExcludeGroup?: (indices: number[]) => void;
  onScrollToSection: (sectionStart: number, sectionEnd: number) => void;
  previewScale: number;
  isLoadingHeuristic?: boolean;
  autoRemoveWatermark?: boolean;
  onToggleAutoRemoveWatermark?: (val: boolean) => void;
  shortSectionThreshold?: number;
  onChangeShortSectionThreshold?: (val: number) => void;
  onApplyShortSectionThreshold?: (val: number) => void;
};

export const CropSectionSidebar = memo(function CropSectionSidebar({
  sections,
  excludedSections,
  aiReasons,
  aiExcludedIndices,
  onToggleExclude,
  onToggleExcludeGroup,
  onScrollToSection,
  previewScale,
  isLoadingHeuristic,
  autoRemoveWatermark = false,
  onToggleAutoRemoveWatermark,
  shortSectionThreshold = 200,
  onChangeShortSectionThreshold,
  onApplyShortSectionThreshold,
}: CropSectionSidebarProps): JSX.Element {
  const [oversizedOnly, setOversizedOnly] = useState(false);
  const [minHeightThreshold, setMinHeightThreshold] = useState(1800);
  const [showAllSections, setShowAllSections] = useState(false);
  const [localThreshold, setLocalThreshold] = useState(String(shortSectionThreshold));
  const MAX_VISIBLE = 100;

  useEffect(() => {
    setLocalThreshold(String(shortSectionThreshold));
  }, [shortSectionThreshold]);

  const commitThreshold = () => {
    const val = Number(localThreshold);
    const clamped = Math.max(0, Math.min(3000, Number.isNaN(val) ? 200 : Math.round(val)));
    setLocalThreshold(String(clamped));
    onChangeShortSectionThreshold?.(clamped);
    onApplyShortSectionThreshold?.(clamped);
  };

  const getAiReason = useCallback(
    (sectionIndex: number): string | null => {
      if (!aiExcludedIndices || !aiReasons) return null;
      const pos = aiExcludedIndices.indexOf(sectionIndex);
      if (pos === -1) return null;
      return aiReasons[pos] || null;
    },
    [aiExcludedIndices, aiReasons],
  );

  const safeSections = Array.isArray(sections) ? sections : [];
  const safeExcluded = Array.isArray(excludedSections) ? excludedSections : [];

  const exportMap = useMemo(() => {
    return computeSectionExportMap(safeSections, safeExcluded);
  }, [safeSections, safeExcluded]);
  const totalKept = exportMap.size;

  // Gộp các khúc LOẠI kề nhau thành 1 hàng duy nhất.
  // VD: #5, #6, #7 cùng bị loại và kề nhau -> 1 hàng "#5–7 (gộp 3 khúc)".
  type DisplayItem =
    | { kind: "single"; section: SectionInfo }
    | { kind: "group"; indices: number[]; start: number; end: number; height: number };
  const groupedItems: DisplayItem[] = (() => {
    const items: DisplayItem[] = [];
    let i = 0;
    while (i < safeSections.length) {
      const cur = safeSections[i];
      const curExcluded = safeExcluded.includes(cur.index);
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
        if (!safeExcluded.includes(nxt.index)) break;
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
  })();

  const displayItems = oversizedOnly
    ? groupedItems.filter((it) =>
        it.kind === "single" ? it.section.height > minHeightThreshold : it.height > minHeightThreshold,
      )
    : groupedItems;

  const visibleItems = showAllSections
    ? displayItems
    : displayItems.slice(0, MAX_VISIBLE);
  const hasMore = displayItems.length > MAX_VISIBLE && !showAllSections;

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

          <div style={{ borderTop: "1px solid var(--color-border)", margin: "4px 0" }} />

          {/* Cấu hình tự động loại bỏ khúc ngắn */}
          <div style={{ display: "flex", flexDirection: "column", gap: "4px", padding: "6px 8px", background: "rgba(0,0,0,0.18)", borderRadius: "6px", border: "1px solid var(--color-border)" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "4px" }}>
              <span style={{ fontSize: "11px", fontWeight: "600", color: "var(--text-secondary)" }} title="Tự động loại bỏ các khúc có chiều cao nhỏ hơn giá trị này (nhập 0 để tắt)">
                Tự loại khúc ngắn:
              </span>
              <div style={{ display: "flex", alignItems: "center", gap: "3px" }}>
                <span style={{ fontSize: "11px", color: "var(--text-tertiary)" }}>&lt;</span>
                <input
                  type="number"
                  value={localThreshold}
                  onChange={(e) => {
                    const next = e.target.value;
                    setLocalThreshold(next);
                    const n = Number(next);
                    if (!Number.isNaN(n) && n >= 0 && n <= 3000) {
                      onChangeShortSectionThreshold?.(Math.round(n));
                    }
                  }}
                  onBlur={commitThreshold}
                  onKeyDown={(e) => { if (e.key === "Enter") commitThreshold(); }}
                  min="0"
                  max="3000"
                  step="50"
                  style={{
                    width: "50px",
                    padding: "2px 3px",
                    fontSize: "11px",
                    textAlign: "center",
                    borderRadius: "4px",
                    border: "1px solid var(--color-border)",
                    background: "var(--bg-input, #1e1e24)",
                    color: "var(--text-primary)",
                  }}
                  title="Nhập số px tối thiểu (mặc định 200px). Nhập 0 nếu không muốn tự động loại."
                />
                <span style={{ fontSize: "11px", color: "var(--text-tertiary)" }}>px</span>
                <button
                  type="button"
                  onClick={commitThreshold}
                  title="Áp dụng bộ lọc theo ngưỡng px này"
                  style={{
                    padding: "2px 6px",
                    fontSize: "10px",
                    fontWeight: "600",
                    borderRadius: "4px",
                    border: "1px solid var(--color-border)",
                    background: "var(--bg-card)",
                    color: "var(--accent, #f97316)",
                    cursor: "pointer",
                  }}
                >
                  Lọc
                </button>
              </div>
            </div>
            <span style={{ fontSize: "10px", color: "var(--text-muted)", lineHeight: "1.2" }}>
              * Chuột phải vào ảnh để bật/tắt thủ công từng khúc
            </span>
          </div>

          <div style={{ borderTop: "1px solid var(--color-border)", margin: "4px 0" }} />

          <label style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "12px", cursor: "pointer", color: autoRemoveWatermark ? "var(--accent-primary)" : "var(--text-tertiary)" }}>
            <input 
              type="checkbox" 
              checked={autoRemoveWatermark} 
              onChange={(e) => onToggleAutoRemoveWatermark?.(e.target.checked)}
              style={{ margin: 0 }}
            />
            <span>Tự quét và xóa chữ quảng cáo/logo</span>
          </label>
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
          const isExcluded = safeExcluded.includes(section.index);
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
          <button
            type="button"
            onClick={() => setShowAllSections(true)}
            style={{
              width: "100%", padding: "8px", fontSize: "12px", cursor: "pointer",
              border: "1px dashed var(--color-border)", borderRadius: "4px",
              background: "transparent", color: "var(--color-primary)",
            }}
          >
            Hiện tất cả ({displayItems.length} khúc)
          </button>
        )}
        {showAllSections && displayItems.length > MAX_VISIBLE && (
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

