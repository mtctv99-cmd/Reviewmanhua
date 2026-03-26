export type DownloadCropLaunchOrigin = "start_screen" | "editor";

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
  save_dir: string;
  project_name: string;
  project_path: string;
  updated_at?: string;
};

export type DownloadCropSession = {
  session_id: string;
  status: string;
  launch_origin: DownloadCropLaunchOrigin;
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

/** Căn ngang giống preview: band nội dung tại Y trong không gian ghép (pixel logic). */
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
  for (const row of rows) {
    const bottom = row.top + row.height;
    if (y >= row.top && y < bottom) {
      return bandForRow(row);
    }
  }
  const last = rows[rows.length - 1];
  if (y >= last.top && y <= last.top + last.height) {
    return bandForRow(last);
  }
  /* Khe Y giữa các dải / làm tròn: không trả full stitchedWidth (tránh thanh cam tràn hai bên). */
  let best = rows[0]!;
  let bestDist = Infinity;
  for (const row of rows) {
    const mid = row.top + row.height / 2;
    const d = Math.abs(y - mid);
    if (d < bestDist) {
      bestDist = d;
      best = row;
    }
  }
  return bandForRow(best);
}

/** Chia [startY, endY) thành các hình chữ nhật theo đúng width/left từng dải ảnh (vùng loại). */
export function splitHorizontalBandsForYRange(
  startY: number,
  endY: number,
  rows: CropStitchedRow[],
  stitchedWidth: number,
): Array<{ top: number; height: number; left: number; width: number }> {
  if (endY <= startY || rows.length === 0) {
    return [];
  }
  const bands: Array<{ top: number; height: number; left: number; width: number }> = [];
  for (const row of rows) {
    const bottom = row.top + row.height;
    const segLo = Math.max(startY, row.top);
    const segHi = Math.min(endY, bottom);
    if (segHi <= segLo) {
      continue;
    }
    bands.push({
      top: segLo,
      height: segHi - segLo,
      left: (stitchedWidth - row.width) / 2,
      width: row.width,
    });
  }
  return bands;
}

export function formatPath(path: string | null) {
  if (!path) {
    return "";
  }
  if (path.length <= 72) {
    return path;
  }
  return `${path.slice(0, 28)}...${path.slice(-36)}`;
}
