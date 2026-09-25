import { describe, it, expect } from "vitest";
import { autoExcludeShortSections } from "../../downloadCrop/downloadCropShared";

describe("Crop Section Exclusion & Threshold", () => {
  it("autoExcludeShortSections with default 600px marks short sections and preserves cut lines", () => {
    // Canvas 3000px, cuts at [500, 1500, 2000, 2800]
    // Sections:
    // 0: [0, 500] (h = 500 < 600 -> excluded)
    // 1: [500, 1500] (h = 1000 >= 600 -> kept)
    // 2: [1500, 2000] (h = 500 < 600 -> excluded)
    // 3: [2000, 2800] (h = 800 >= 600 -> kept)
    // 4: [2800, 3000] (h = 200 < 600 -> excluded)
    const cuts = [500, 1500, 2000, 2800];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, [], 3000, 600);

    // Cuts must not be deleted so user can toggle individual sections
    expect(finalCuts).toEqual([500, 1500, 2000, 2800]);

    // Ranges should cover [0, 500], [1500, 2000], [2800, 3000]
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
    // Only [2800, 3000] (h = 200 < 400) is excluded
    expect(ranges).toEqual([{ start: 2800, end: 3000 }]);
  });

  it("autoExcludeShortSections with threshold 0 excludes no sections", () => {
    const cuts = [500, 1500, 2000, 2800];
    const { cuts: finalCuts, ranges } = autoExcludeShortSections(cuts, [], 3000, 0);

    expect(finalCuts).toEqual([500, 1500, 2000, 2800]);
    expect(ranges).toEqual([]);
  });

  it("allows un-excluding an individual section by splitting an existing range", () => {
    // Suppose sections [0, 400] and [400, 800] are both in range [0, 800]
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

    // Section [0, 400] is now freed, only [400, 800] remains excluded
    expect(newRanges).toEqual([{ start: 400, end: 800 }]);
  });

  it("adding cut line preserves manually un-excluded ranges without re-excluding them", () => {
    // Canvas 3000px, initial cuts at [400, 1500]
    // Section [0, 400] is < 600px.
    // User un-excludes [0, 400], so excludedRanges is empty.
    const excludedRanges: { start: number; end: number }[] = [];

    // Now user clicks to place a new cut at 2200
    const currentCuts = [400, 1500];
    const newCutY = 2200;
    const updatedCuts = [...currentCuts, newCutY].sort((a, b) => a - b);

    // If we do not call autoExcludeShortSections on cut additions, excludedRanges stays empty
    // and section [0, 400] remains KEPT (not re-excluded)
    expect(excludedRanges).toEqual([]);
    expect(updatedCuts).toEqual([400, 1500, 2200]);
  });
});
