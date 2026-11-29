export type DownloadCropLaunchOrigin = "start_screen" | "editor";

export type CropSuggestionTier = "fast" | "balanced" | "best";

export type CropSuggestionResult = {
  cuts: number[];
  excluded_sections: number[];
  confidence_scores: number[];
  reasons: string[];
  unsure_indices: number[];
  source: string;
  notes: string;
  stitched_height: number;
  meta: {
    min_section_px: number;
    max_section_px: number;
    section_count: number;
    tier: CropSuggestionTier;
    suspicious_count?: number;
  };
};

export type DownloadCropFile = {
  index: number;
  name: string;
  path: string;
  asset_url: string;
  width: number;
  height: number;
};

export type DownloadCropBlurArea = {
  x: number;
  y: number;
  radius: number;
};

/** Một slot nháp UI cắt (lưu trong session.json, không phải nhiều project). */
export type DownloadCropDraft = {
  cuts: number[];
  excluded_sections: number[];
  manual_kept_ranges?: { start: number; end: number }[];
  blur_areas: DownloadCropBlurArea[];
  blur_radius: number;
  preview_zoom: number;
  step: "crop" | "finish";
  finalize_mode:
    | "append_current_project"
    | "save_only"
    | "create_project"
    | "open_existing_project"
    | null;
  save_dir: string | null;
  project_name: string | null;
  project_path: string | null;
  last_edited_y?: number | null;
  scroll_top?: number | null;
  updated_at?: string;
};

/** Tiến độ tải ảnh (đồng bộ session.json + poll GET khi đang tải). */
export type DownloadCropDownloadProgress = {
  phase?: string;
  chapter_current?: number;
  chapter_total?: number;
  image_current?: number;
  image_total?: number;
  message?: string;
  /** null / bỏ trống = chưa ước lượng được % (đang mở trang…) */
  percent?: number | null;
};

export type DownloadCropSession = {
  session_id: string;
  status: string;
  launch_origin: DownloadCropLaunchOrigin;
  series_id?: string | null;
  has_open_project: boolean;
  project_path: string | null;
  download_dir: string;
  cropped_dir: string;
  downloaded_files: DownloadCropFile[];
  cropped_files: DownloadCropFile[];
  downloaded_count: number;
  cropped_count: number;
  stitched_width: number;
  stitched_height: number;
  error: string | null;
  crop_draft?: DownloadCropDraft | null;
  download_progress?: DownloadCropDownloadProgress | null;
  file_size_bytes?: number | null;
  source_dir?: string;
  session_label?: string;
  save_dir_locked?: boolean;
  linked_project_path?: string | null;
  watermarks_cleaned?: boolean;
  /** Đã quét xong watermark cho toàn bộ file hiện tại (kể cả khi không có vùng nào). */
  watermarks_scanned?: boolean;
  /** File đã OCR xong trong lần quét watermark — dùng để quét tiếp khi bị gián đoạn. */
  watermark_scanned_files?: string[];
  disk_file_count?: number | null;
  files_stale?: boolean;
  watermark_boxes?: WatermarkBoxMark[];
};

/** Vùng watermark/credit chờ duyệt trước khi xoá lúc lưu/xuất. */
export type WatermarkBoxMark = {
  file: string;
  box_2d: [number, number, number, number]; // [ymin,xmin,ymax,xmax] 0..1000
  /** Box từng đoạn chữ để inpaint bám viền chữ; rỗng = xoá nguyên box_2d. */
  mask_boxes?: [number, number, number, number][];
  /** Đường viền bám chữ (0..10000) để vẽ khung preview. */
  polygon?: [number, number][];
  skipped?: boolean;
};

export type CropSessionSummary = {
  session_id: string;
  name: string;
  source_dir: string;
  status: string;
  downloaded_count: number;
  cropped_count: number;
  updated_at: number;
  missing: boolean;
  has_crop_draft: boolean;
};

export type FinalizeMode =
  | "append_current_project"
  | "save_only"
  | "save_downloads_only"
  | "create_project"
  | "open_existing_project";

export const PREVIEW_WIDTH = 760;
export const CROP_PREVIEW_FIT_WIDTH = 1080;
export const DEFAULT_BLUR_RADIUS = 80;

export function normalizeCuts(values: number[], maxHeight: number) {
  return Array.from(
    new Set(
      values
        .map((value) => Math.round(value))
        .filter((value) => value > 0 && value < maxHeight),
    ),
  ).sort((left, right) => left - right);
}

/** Một dải ảnh xếp dọc trong canvas ghép (tọa độ Y + kích thước). */
export type CropStitchedRow = {
  top: number;
  height: number;
  width: number;
};

/** Binary search: tìm index của CropStitchedRow chứa Y (rows sorted by top). Returns -1 nếu không tìm thấy. */
function findRowIndex(y: number, rows: CropStitchedRow[]): number {
  let lo = 0, hi = rows.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    const r = rows[mid];
    if (y < r.top) { hi = mid - 1; continue; }
    const bottom = r.top + r.height;
    if (y >= bottom) { lo = mid + 1; continue; }
    return mid;
  }
  return -1;
}

/** Căn ngang giống preview: band nội dung tại Y trong không gian ghép (pixel logic). O(log N) dùng binary search. */
export function contentBandAtStitchedY(
  y: number,
  rows: CropStitchedRow[],
  stitchedWidth: number,
): { left: number; width: number } {
  const safe = Math.max(1, stitchedWidth);
  if (rows.length === 0) {
    return { left: 0, width: safe };
  }
  const bandForRow = (row: CropStitchedRow): { left: number; width: number } => {
    const rw = Math.max(1, row.width);
    return { left: (safe - rw) / 2, width: rw };
  };
  const idx = findRowIndex(y, rows);
  if (idx !== -1) return bandForRow(rows[idx]);
  // Fallback O(1): kẹp về row đầu hoặc cuối thay vì quét tuyến tính N phần tử
  if (y <= rows[0].top) return bandForRow(rows[0]);
  if (y >= rows[rows.length - 1].top) return bandForRow(rows[rows.length - 1]);
  return bandForRow(rows[0]);
}

/** Chia [startY, endY) thành các hình chữ nhật theo đúng width/left từng dải ảnh (vùng loại). Binary search + O(span) thay vì O(N). */
export function splitHorizontalBandsForYRange(
  startY: number,
  endY: number,
  rows: CropStitchedRow[],
  stitchedWidth: number,
): Array<{ top: number; height: number; left: number; width: number }> {
  if (endY <= startY || rows.length === 0) {
    return [];
  }
  // Tìm first row bằng binary search
  let lo = 0, hi = rows.length - 1, first = rows.length;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    const bottom = rows[mid].top + rows[mid].height;
    if (bottom > startY) { first = mid; hi = mid - 1; }
    else { lo = mid + 1; }
  }
  if (first >= rows.length) return [];
  
  const bands: Array<{ top: number; height: number; left: number; width: number }> = [];
  for (let idx = first; idx < rows.length; idx++) {
    const row = rows[idx];
    if (row.top >= endY) break;
    const bottom = row.top + row.height;
    const segLo = Math.max(startY, row.top);
    const segHi = Math.min(endY, bottom);
    if (segHi > segLo) {
      const top = segLo;
      const height = segHi - segLo;
      const left = (stitchedWidth - row.width) / 2;
      const width = row.width;

      const last = bands[bands.length - 1];
      if (
        last &&
        Math.abs(last.left - left) <= 0.5 &&
        Math.abs(last.width - width) <= 0.5 &&
        Math.abs(last.top + last.height - top) <= 1
      ) {
        last.height = top + height - last.top;
      } else {
        bands.push({ top, height, left, width });
      }
    }
  }
  return bands;
}

export function formatPath(path?: string | null) {
  if (!path || typeof path !== "string") {
    return "";
  }
  if (path.length <= 72) {
    return path;
  }
  return `${path.slice(0, 28)}...${path.slice(-36)}`;
}

export type SectionExportInfo = {
  exportIndex: number;
  filename: string;
};

/**
 * Tính số thứ tự và tên file xuất (frame_0001.jpg, frame_0002.jpg...) cho các khúc được giữ lại.
 * Bỏ qua các khúc bị loại trừ (excludedSections) hoặc chiều cao < 10px (trùng logic backend image_workflow).
 */
export function computeSectionExportMap(
  sections: Array<{ index: number; height: number }>,
  excludedSections: number[] = [],
): Map<number, SectionExportInfo> {
  const map = new Map<number, SectionExportInfo>();
  let frameIdx = 1;
  const excludedSet = new Set(excludedSections);
  for (const sec of sections) {
    if (excludedSet.has(sec.index) || sec.height < 10) {
      continue;
    }
    map.set(sec.index, {
      exportIndex: frameIdx,
      filename: `frame_${String(frameIdx).padStart(4, "0")}.jpg`,
    });
    frameIdx += 1;
  }
  return map;
}

/**
 * Xóa dao cắt nằm lọt bên trong khối LOẠI (cả 2 khúc kề dao đều bị loại).
 * Gộp khúc loại là gộp thật: không còn dao cũ nằm trong khối gộp,
 * xóa dao biên cũng không lòi dao cũ ra nữa.
 * Dao cắt ngang vùng loại thủ công (watermark, chỉ phủ 1 phần khúc) được giữ nguyên.
 */
export function removeCutsInsideExcludedRanges(
  cutsList: number[] = [],
  ranges: { start: number; end: number }[] = [],
  stitchedHeight = 0,
): number[] {
  const sortedCuts = normalizeCuts(cutsList || [], stitchedHeight);
  if (sortedCuts.length === 0 || !stitchedHeight || stitchedHeight <= 0) return sortedCuts;
  if (!ranges || ranges.length === 0) return sortedCuts;

  // Gộp các ranges liền kề / đè nhau thành mảng rời rạc tăng dần
  const sortedRanges = [...ranges].sort((a, b) => a.start - b.start);
  const mergedRanges: { start: number; end: number }[] = [];
  for (const r of sortedRanges) {
    if (mergedRanges.length === 0) {
      mergedRanges.push({ start: r.start, end: r.end });
    } else {
      const last = mergedRanges[mergedRanges.length - 1];
      if (r.start <= last.end + 5) {
        last.end = Math.max(last.end, r.end);
      } else {
        mergedRanges.push({ start: r.start, end: r.end });
      }
    }
  }

  // Tra cứu O(log R) xem section [s, e] có lọt hoàn toàn trong vùng loại không
  const isEnclosed = (s: number, e: number): boolean => {
    let lo = 0, hi = mergedRanges.length - 1;
    let candidate = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >>> 1;
      if (mergedRanges[mid].start <= s + 5) {
        candidate = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    if (candidate === -1) return false;
    return mergedRanges[candidate].end >= e - 5;
  };

  const points = [0, ...sortedCuts, stitchedHeight];
  const numSections = points.length - 1;
  const covered = new Uint8Array(numSections);
  for (let i = 0; i < numSections; i++) {
    if (isEnclosed(points[i], points[i + 1])) {
      covered[i] = 1;
    }
  }

  const result: number[] = [];
  for (let i = 0; i < sortedCuts.length; i++) {
    // Dao i ngăn giữa khúc i và khúc i + 1. Cả 2 khúc bị loại -> dao nội bộ, xóa đi
    if (!(covered[i] === 1 && covered[i + 1] === 1)) {
      result.push(sortedCuts[i]);
    }
  }
  return result;
}

/** Tự động loại bỏ các khúc có chiều cao < minHeight (mặc định 200px) và gộp các vùng loại trừ liền kề. */
export function autoExcludeShortSections(
  cutsList: number[] = [],
  existingRanges: { start: number; end: number }[] = [],
  stitchedHeight = 0,
  minHeight = 200,
  manualKeptRanges: { start: number; end: number }[] = [],
): { cuts: number[]; ranges: { start: number; end: number }[] } {
  if (!stitchedHeight || stitchedHeight <= 0) {
    return { cuts: cutsList || [], ranges: existingRanges || [] };
  }

  const sortedCuts = normalizeCuts(cutsList || [], stitchedHeight);
  const points = [0, ...sortedCuts, stitchedHeight];

  // Threshold 0 disables size-based auto exclusion and keeps existing manual/AI exclusions intact.
  const baseRanges = minHeight === 0
    ? (existingRanges || [])
    : (existingRanges || []);
  const newRanges: { start: number; end: number }[] = [...baseRanges];

  if (minHeight > 0) {
    for (let i = 0; i < points.length - 1; i++) {
      const s = points[i];
      const e = points[i + 1];
      const h = e - s;
      if (h < minHeight) {
        // Khúc người dùng đã chủ động tắt bỏ loại trừ -> tuyệt đối KHÔNG tự động bỏ lại
        const isManuallyKept = manualKeptRanges.some((k) => {
          const overlapStart = Math.max(s, k.start);
          const overlapEnd = Math.min(e, k.end);
          const overlapH = Math.max(0, overlapEnd - overlapStart);
          return overlapH >= h * 0.5 || (s >= k.start - 5 && e <= k.end + 5);
        });

        if (isManuallyKept) {
          continue;
        }

        newRanges.push({ start: s, end: e });
      }
    }
  }

  newRanges.sort((a, b) => a.start - b.start);
  const merged: { start: number; end: number }[] = [];
  for (const r of newRanges) {
    if (merged.length === 0) {
      merged.push({ ...r });
    } else {
      const last = merged[merged.length - 1];
      if (r.start <= last.end + 5) {
        last.end = Math.max(last.end, r.end);
      } else {
        merged.push({ ...r });
      }
    }
  }

  // Tách lọc bỏ triệt để các khúc manualKeptRanges nếu trước đó lỡ bị dính trong existingRanges
  const finalRanges = manualKeptRanges.length === 0
    ? merged
    : merged.flatMap((r) => {
        let frags = [r];
        for (const k of manualKeptRanges) {
          frags = frags.flatMap((frag) => {
            const os = Math.max(frag.start, k.start);
            const oe = Math.min(frag.end, k.end);
            if (oe > os) {
              const res: { start: number; end: number }[] = [];
              if (k.start > frag.start + 5) {
                res.push({ start: frag.start, end: k.start });
              }
              if (frag.end > k.end + 5) {
                res.push({ start: k.end, end: frag.end });
              }
              return res;
            }
            return [frag];
          });
        }
        return frags;
      });

  // GỘP CÁC KHÚC LOẠI CẠNH NHAU (gộp thật):
  // Nếu 2 hoặc nhiều khúc bị loại nằm liền kề nhau, finalRanges đã gộp thành 1 khoảng duy nhất
  // và dao nằm lọt bên trong khối gộp bị xóa luôn — gộp mà còn dao cũ là vô lý,
  // xóa dao biên cũng không lòi dao cũ ra nữa.
  const finalCuts = removeCutsInsideExcludedRanges(sortedCuts, finalRanges, stitchedHeight);
  return { cuts: finalCuts, ranges: finalRanges };
}

export type DownloadSeries = {
  id: string;
  name: string;
  seed_url: string;
  next_url: string;
  last_source_url: string;
  last_chapter_label: string;
  last_chapter_number: number | null;
  status: "ready" | "needs_link_update" | "error";
  last_error: string;
  chapter_count: number;
  created_at: string;
  updated_at: string;
};

export type DownloadSeriesChapter = {
  id: string;
  series_id: string;
  chapter_label: string;
  chapter_number: number | null;
  source_url: string;
  session_id: string;
  image_count: number;
  status: string;
  created_at: string;
};
