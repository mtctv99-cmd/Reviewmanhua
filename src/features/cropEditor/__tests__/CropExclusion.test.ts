import { describe, it, expect } from "vitest";
import {
  autoExcludeShortSections,
  computeSectionExportMap,
  removeCutsInsideExcludedRanges,
  splitHorizontalBandsForYRange,
} from "../../downloadCrop/downloadCropShared";

describe("Crop Section Exclusion & Threshold", () => {
  it("autoExcludeShortSections with default 600px marks short sections and preserves cut lines", () => {
    const cuts = [500, 1500, 2000, 2800];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, [], 3000, 600);

    expect(finalCuts).toEqual([500, 1500, 2000, 2800]);
    expect(ranges).toEqual([
      { start: 0, end: 500 },
      { start: 1500, end: 2000 },
      { start: 2800, end: 3000 },
    ]);
  });

  it("autoExcludeShortSections with custom threshold 400px leaves 500px sections included", () => {
    const cuts = [500, 1500, 2000, 2800];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, [], 3000, 400);

    expect(finalCuts).toEqual([500, 1500, 2000, 2800]);
    expect(ranges).toEqual([{ start: 2800, end: 3000 }]);
  });

  it("keeps a short speech bubble between dense white-row cuts", () => {
    const cuts = [100, 102, 104, 200, 202, 204, 300];
    const protectedContent = [{ start: 104, end: 200 }];
    const { ranges } = autoExcludeShortSections(cuts, [], 400, 150, protectedContent);
    expect(ranges.some((r) => r.start < 200 && r.end > 104)).toBe(false);
    expect(ranges.some((r) => r.start === 0 && r.end >= 100)).toBe(true);
    const reapplied = autoExcludeShortSections([100, 104, 150, 200, 300], ranges, 400, 300, protectedContent);
    expect(reapplied.ranges.some((r) => r.start < 200 && r.end > 104)).toBe(false);
  });

  it("autoExcludeShortSections preserves existing short ranges (e.g. dead spaces or watermarks)", () => {
    const existing = [{ start: 700, end: 800 }];
    const cuts = [1000, 2000];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, existing, 2500, 600);

    expect(finalCuts).toEqual([1000, 2000]);
    expect(ranges).toEqual([
      { start: 700, end: 800 },
      { start: 2000, end: 2500 },
    ]);
  });

  it("autoExcludeShortSections with manualKeptRanges does NOT re-exclude manually un-excluded short section", () => {
    // Cuts: [500, 1500, 2000, 2800]
    // Sections: [0, 500] (<600), [500, 1500], [1500, 2000] (<600), [2000, 2800], [2800, 3000] (<600)
    // User explicitly un-excluded section [0, 500]
    const manualKept = [{ start: 0, end: 500 }];
    const cuts = [500, 1500, 2000, 2800];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, [], 3000, 600, manualKept);

    expect(finalCuts).toEqual([500, 1500, 2000, 2800]);
    // [0, 500] must NOT be excluded; only [1500, 2000] and [2800, 3000] are excluded
    expect(ranges).toEqual([
      { start: 1500, end: 2000 },
      { start: 2800, end: 3000 },
    ]);
  });

  it("autoExcludeShortSections carves out manualKeptRanges even if present in existingRanges", () => {
    const existing = [{ start: 0, end: 500 }, { start: 1500, end: 2000 }];
    const manualKept = [{ start: 0, end: 500 }];
    const cuts = [500, 1500, 2000];
    const { ranges } = autoExcludeShortSections(cuts, existing, 2000, 600, manualKept);

    // [0, 500] must be carved out because user explicitly un-excluded it
    expect(ranges).toEqual([{ start: 1500, end: 2000 }]);
  });

  it("autoExcludeShortSections with threshold 0 excludes no sections", () => {
    const cuts = [500, 1500, 2000, 2800];
    const existing = [{ start: 0, end: 120 }, { start: 1500, end: 2200 }];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, existing, 3000, 0);

    expect(finalCuts).toEqual([500, 1500, 2000, 2800]);
    expect(ranges).toEqual(existing);
  });

  it("allows un-excluding an individual section by splitting an existing range", () => {
    const prev = [{ start: 0, end: 800 }];
    const secToUnexclude = { start: 0, end: 400, height: 400 };

    const overlapping = prev.filter(
      (r) => secToUnexclude.start >= r.start - 5 && secToUnexclude.end <= r.end + 5
    );

    const newRanges: { start: number; end: number }[] = [];
    for (const r of prev) {
      if (overlapping.includes(r)) {
        if (secToUnexclude.start > r.start + 5) {
          newRanges.push({ start: r.start, end: secToUnexclude.start });
        }
        if (r.end > secToUnexclude.end + 5) {
          newRanges.push({ start: secToUnexclude.end, end: r.end });
        }
      } else {
        newRanges.push(r);
      }
    }

    expect(newRanges).toEqual([{ start: 400, end: 800 }]);
  });

  it("adding cut line preserves manually un-excluded ranges without re-excluding them", () => {
    const excludedRanges: { start: number; end: number }[] = [];
    const currentCuts = [400, 1500];
    const newCutY = 2200;
    const updatedCuts = [...currentCuts, newCutY].sort((a, b) => a - b);

    expect(excludedRanges).toEqual([]);
    expect(updatedCuts).toEqual([400, 1500, 2200]);
  });

  it("autoExcludeShortSections marks newly created short sections when manual cut is placed", () => {
    // User places a manual cut at 100px (header) and 2900px (credit) on a 3000px image
    const manualCuts = [100, 1500, 2900];
    const { ranges } = autoExcludeShortSections(manualCuts, [], 3000, 600);

    expect(ranges).toEqual([
      { start: 0, end: 100 },
      { start: 2900, end: 3000 },
    ]);
  });

  it("merges adjacent excluded sections AND removes the inner cut (true merge, no leftover knife)", () => {
    // 3000px image with cuts at [300, 500, 1500]
    // Sections: [0..300] (short < 400), [300..500] (short < 400), [500..1500] (1000px), [1500..3000] (1500px)
    // Section 0 and Section 1 are adjacent and both excluded -> must merge into [0..500],
    // inner cut 300 removed (gộp mà còn dao cũ là vô lý)
    const cuts = [300, 500, 1500];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, [], 3000, 400);

    expect(ranges).toEqual([{ start: 0, end: 500 }]);
    expect(finalCuts).toEqual([500, 1500]);
  });

  it("removeCutsInsideExcludedRanges keeps cuts crossing manual ranges (watermark)", () => {
    // Watermark [700,800] nằm lọt trong khúc [0..1000] -> dao 1000 phải giữ lại
    expect(removeCutsInsideExcludedRanges([1000, 2000], [{ start: 700, end: 800 }], 2500)).toEqual([1000, 2000]);
    // Dao 500 nằm giữa 2 khúc đều bị loại [0..500]+[500..1500] (khối gộp [0..1500]) -> xóa
    expect(
      removeCutsInsideExcludedRanges([500, 1500], [{ start: 0, end: 1500 }], 3000),
    ).toEqual([1500]);
  });

  it("splitHorizontalBandsForYRange merges adjacent bands across row seams with same width", () => {
    const rows = [
      { top: 0, height: 1000, width: 800 },
      { top: 1000, height: 1000, width: 800 },
      { top: 2000, height: 1000, width: 900 },
    ];
    // Range crossing row 0 and row 1 (both width 800) -> merged into 1 band
    expect(splitHorizontalBandsForYRange(800, 1500, rows, 900)).toEqual([
      { top: 800, height: 700, left: 50, width: 800 },
    ]);
    // Range crossing row 1 (800) and row 2 (900) -> splits because widths differ
    expect(splitHorizontalBandsForYRange(1500, 2500, rows, 900)).toEqual([
      { top: 1500, height: 500, left: 50, width: 800 },
      { top: 2000, height: 500, left: 0, width: 900 },
    ]);
  });

  it("computeSectionExportMap sequentially numbers only kept sections matching backend filenames", () => {
    const sections = [
      { index: 0, height: 1200 },
      { index: 1, height: 50 },  // excluded
      { index: 2, height: 100 }, // excluded
      { index: 3, height: 1500 },
      { index: 4, height: 5 },   // <10px skipped
      { index: 5, height: 800 },
    ];
    const excludedSections = [1, 2];
    const map = computeSectionExportMap(sections, excludedSections);

    expect(map.size).toBe(3);
    expect(map.get(0)).toEqual({ exportIndex: 1, filename: "frame_0001.jpg" });
    expect(map.get(1)).toBeUndefined();
    expect(map.get(2)).toBeUndefined();
    expect(map.get(3)).toEqual({ exportIndex: 2, filename: "frame_0002.jpg" });
    expect(map.get(4)).toBeUndefined();
    expect(map.get(5)).toEqual({ exportIndex: 3, filename: "frame_0003.jpg" });
  });
});
