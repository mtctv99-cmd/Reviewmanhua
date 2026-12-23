import {
  type MouseEvent,
  type TouchEvent,
  memo,
  useCallback,
  useDeferredValue,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {

  ArrowCounterClockwise,

  ArrowClockwise,

  Scissors,
  Sparkle,
  X,
  XCircle,
  PlusCircle,
  Plus,

  Minus,

  Check,

  FolderOpen,
  SlidersHorizontal,
  Crosshair,



} from "@phosphor-icons/react";



import { fetchJson, getBackendUrl, maximizeDesktopWindow, requireDesktopBridge, NO_TIMEOUT } from "../../api/client";

import { getLocalApiToken, localApiTokenQuery } from "../../api/localApiAuth";

import { iconSize, iconWeight, showToast, Spinner, Button, Modal } from "../../components/ui";
import { APP_VERSION } from "../../lib/appVersion";

import { tauriApi } from "../../api/tauriClient";

import { useDialogA11y } from "../../hooks/useDialogA11y";

import { SessionManager } from "../../services/SessionManager";

import { useUndoHistory } from "./useUndoHistory";
import {
  AUTO_SCROLL_SPEED_MAX,
  AUTO_SCROLL_SPEED_MIN,
  AUTO_SCROLL_SPEED_STEP,
  useCropAutoScroll,
} from "./useCropAutoScroll";

import { CropSectionSidebar } from "./CropSectionSidebar";

import "./CropSectionSidebar.css";





import {

  CROP_PREVIEW_FIT_WIDTH,

  DEFAULT_BLUR_RADIUS,

  type DownloadCropDraft,

  type DownloadCropLaunchOrigin,

  type DownloadCropSession,

  type FinalizeMode,

  contentBandAtStitchedY,

  formatPath,

  normalizeCuts,

  autoExcludeShortSections,

  removeCutsInsideExcludedRanges,

  splitHorizontalBandsForYRange,

  computeSectionExportMap,

} from "../downloadCrop/downloadCropShared";

import type { WatermarkBoxMark } from "../downloadCrop/downloadCropShared";
import { CropImportFolderModal } from "./CropImportFolderModal";

import { workflowAssetUrl, workflowAssetPreviewUrl } from "../downloadCrop/workflowAsset";

import type { ApiResponse } from "../../api/types";



type CropStep = "crop" | "finish";
type WatermarkSession = DownloadCropSession & { input_revision?: string };
type WatermarkReviewSnapshot = Pick<WatermarkSession,
  "input_revision" | "watermark_scanned_files" | "watermarks_scanned" | "watermarks_cleaned"
> & { boxes?: WatermarkBoxMark[]; count?: number };

function sameWatermarkInputs(left: WatermarkSession, right: WatermarkSession): boolean {
  if (left.session_id !== right.session_id) return false;
  if (left.input_revision && right.input_revision) return left.input_revision === right.input_revision;
  return left.downloaded_files.length === right.downloaded_files.length
    && left.downloaded_files.every((file, index) => {
      const other = right.downloaded_files[index];
      return file.path === other.path && file.width === other.width && file.height === other.height;
    });
}



/** Hệ số nhân trên scale “vừa khung ngang”; mặc định nhỏ để xem toàn chiều cao webtoon. */

const PREVIEW_ZOOM_MIN = 0.1;

const PREVIEW_ZOOM_MAX = 2.5;

const PREVIEW_ZOOM_STEP = 0.06;

const PREVIEW_ZOOM_DEFAULT = 0.20;

const PREVIEW_SCALE_MIN = 0.04;

const PREVIEW_SCALE_MAX = 2.8;



function clampPreviewZoom(value: number) {

  return Math.min(PREVIEW_ZOOM_MAX, Math.max(PREVIEW_ZOOM_MIN, value));

}

function clampAutoScrollSpeed(value: number) {
  return Math.min(AUTO_SCROLL_SPEED_MAX, Math.max(AUTO_SCROLL_SPEED_MIN, value));
}

/** Binary search tìm phạm vi index [start, end] các phần tử giao nhau với [minVal, maxVal]. */
function binarySearchVisibleRange<T>(
  items: T[],
  getStart: (item: T) => number,
  getEnd: (item: T) => number,
  minVal: number,
  maxVal: number,
): { start: number; end: number } {
  const len = items.length;
  if (len === 0) return { start: 0, end: -1 };
  let l = 0,
    r = len - 1,
    first = len;
  while (l <= r) {
    const mid = (l + r) >>> 1;
    if (getEnd(items[mid]) >= minVal) {
      first = mid;
      r = mid - 1;
    } else {
      l = mid + 1;
    }
  }
  if (first >= len) return { start: 0, end: -1 };
  l = first;
  r = len - 1;
  let last = first;
  while (l <= r) {
    const mid = (l + r) >>> 1;
    if (getStart(items[mid]) <= maxVal) {
      last = mid;
      l = mid + 1;
    } else {
      r = mid - 1;
    }
  }
  return { start: first, end: last };
}

/** Binary search kiểm tra toạ độ Y có lọt vào range nào không (dung sai 5px). */
function isPointInRanges(y: number, ranges: { start: number; end: number }[]): boolean {
  let l = 0,
    r = ranges.length - 1;
  while (l <= r) {
    const mid = (l + r) >>> 1;
    const range = ranges[mid];
    if (y < range.start + 5) {
      r = mid - 1;
    } else if (y > range.end - 5) {
      l = mid + 1;
    } else {
      return true;
    }
  }
  return false;
}



/** Memoized preview image component to prevent unnecessary re-renders during zoom. */
type CropPreviewMark = {
  box: [number, number, number, number];
  polygon?: [number, number][];
  skipped: boolean;
  autoSkipped?: boolean;
  onToggle: () => void;
};

const EMPTY_PREVIEW_MARKS: CropPreviewMark[] = [];
const EMPTY_AI_REASONS: string[] = [];
const EMPTY_AI_INDICES: number[] = [];

const CropPreviewImage = memo(function CropPreviewImage({
  assetUrl,
  name,
  index,
  top,
  width,
  height,
  scale,
  canvasW,
  cacheBust,
  isVisible = true,
  marks = [],
}: {
  assetUrl: string;
  name: string;
  index: number;
  top: number;
  width: number;
  height: number;
  scale: number;
  canvasW: number;
  cacheBust?: number;
  isVisible?: boolean;
  marks?: CropPreviewMark[];
}) {
  void name;
  void index;
  const leftPx = Math.max(0, ((canvasW - width) / 2) * scale);
  const topPx = top * scale;
  const widthPx = width * scale;
  const heightPx = height * scale;

  if (!isVisible) {
    return (
      <div
        className="download-crop-preview-image download-crop-preview-image--placeholder"
        style={{
          position: "absolute",
          top: `${topPx}px`,
          left: `${leftPx}px`,
          width: `${widthPx}px`,
          height: `${heightPx}px`,
        }}
      />
    );
  }

  const basePreviewUrl = workflowAssetPreviewUrl(assetUrl, 400);
  const finalUrl = cacheBust ? `${basePreviewUrl}&_t=${cacheBust}` : basePreviewUrl;

  return (
    <>
      <img
        src={finalUrl}
        alt=""
        className="download-crop-preview-image"
        loading="lazy"
        decoding="async"
        style={{
          position: "absolute",
          top: `${topPx}px`,
          left: `${leftPx}px`,
          width: `${widthPx}px`,
          height: `${heightPx}px`,
        }}
      />
      {marks.length > 0 ? (
        <div
          style={{
            position: "absolute",
            top: `${topPx}px`,
            left: `${leftPx}px`,
            width: `${widthPx}px`,
            height: `${heightPx}px`,
            pointerEvents: "none",
          }}
        >
          {marks.map((mark, i) => {
            const [ymin, xmin, ymax, xmax] = mark.box;
            const inactive = mark.skipped || mark.autoSkipped;
            const stroke = inactive ? "rgba(148,163,184,0.9)" : "rgba(37,99,235,0.95)";
            const fill = inactive ? "transparent" : "rgba(37,99,235,0.12)";
            const hasPolygon = (mark.polygon?.length ?? 0) >= 3;
            return (
              <div
                key={`wm-${i}-${ymin}-${xmin}`}
                style={{
                  position: "absolute",
                  top: `${(ymin / 1000) * 100}%`,
                  left: `${(xmin / 1000) * 100}%`,
                  width: `${((xmax - xmin) / 1000) * 100}%`,
                  height: `${((ymax - ymin) / 1000) * 100}%`,
                  border: hasPolygon
                    ? "none"
                    : inactive
                      ? "1px dashed rgba(148,163,184,0.9)"
                      : "2px solid rgba(37,99,235,0.95)",
                  background: hasPolygon ? "transparent" : fill,
                  pointerEvents: "none",
                }}
              >
                {hasPolygon ? (
                  <svg
                    viewBox="0 0 10000 10000"
                    preserveAspectRatio="none"
                    style={{
                      position: "absolute",
                      top: `${(-ymin / (ymax - ymin || 1)) * 100}%`,
                      left: `${(-xmin / (xmax - xmin || 1)) * 100}%`,
                      width: `${(1000 / (xmax - xmin || 1)) * 100}%`,
                      height: `${(1000 / (ymax - ymin || 1)) * 100}%`,
                      overflow: "visible",
                    }}
                  >
                    <polygon
                      points={mark.polygon!.map(([x, y]) => `${x},${y}`).join(" ")}
                      fill={fill}
                      stroke={stroke}
                      strokeWidth={2}
                      vectorEffect="non-scaling-stroke"
                    />
                  </svg>
                ) : null}
                <button
                  type="button"
                  title={
                    mark.autoSkipped
                      ? "Vùng nằm trong khúc loại, sẽ không xoá"
                      : mark.skipped
                        ? "Bật lại vùng này"
                        : "Bỏ qua, không xoá vùng này"
                  }
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    mark.onToggle();
                  }}
                  style={{
                    position: "absolute",
                    top: -10,
                    right: -10,
                    width: 18,
                    height: 18,
                    lineHeight: "16px",
                    fontSize: 12,
                    borderRadius: "50%",
                    border: "1px solid #fff",
                    background: inactive ? "#64748b" : "#dc2626",
                    color: "#fff",
                    cursor: "pointer",
                    pointerEvents: "auto",
                    padding: 0,
                  }}
                >
                  {mark.skipped ? "+" : "×"}
                </button>
              </div>
            );
          })}
        </div>
      ) : null}
    </>
  );
});

type CropModalProps = {

  sessionId: string | null;

  launchOrigin: DownloadCropLaunchOrigin;

  onClose: () => void;

  onOpenEditor: () => void;

  onProjectChanged: () => void;

  onWorkflowFinished?: () => void;

  /** Sau khi tạo phiên từ thư mục (mở Cắt không qua Tải ảnh). */

  onSessionRegistered?: (sessionId: string) => void;

  /** `standalone` = cửa sổ Electron riêng (khung hệ thống), không phủ overlay trên app chính. */

  presentation?: "modal" | "standalone";
  /** `true` khi mở từ link Cloudflare Tunnel trên trình duyệt từ xa. */
  remoteWeb?: boolean;

};



export function CropModal({

  sessionId,

  launchOrigin,

  onClose,

  onOpenEditor,

  onProjectChanged,

  onWorkflowFinished,

  onSessionRegistered,

  presentation = "modal",
  remoteWeb = false,

}: CropModalProps) {

  const [session, setSession] = useState<WatermarkSession | null>(null);

  const [loadError, setLoadError] = useState("");

  const [step, setStep] = useState<CropStep>("crop");

  const [autoRemoveWatermark, setAutoRemoveWatermark] = useState<boolean>(() => {
    try {
      const migrationKey = "mk_crop_auto_clean_watermark_v2";
      if (localStorage.getItem(migrationKey) !== "1") {
        localStorage.setItem(migrationKey, "1");
        localStorage.setItem("mk_crop_auto_clean_watermark", "false");
        return false;
      }
      return localStorage.getItem("mk_crop_auto_clean_watermark") === "true";
    } catch {
      return false;
    }
  });

  const updateAutoRemoveWatermark = (enabled: boolean) => {
    setAutoRemoveWatermark(enabled);
    try {
      localStorage.setItem("mk_crop_auto_clean_watermark", String(enabled));
    } catch {}
  };

  const [aiVerifyWatermark, setAiVerifyWatermark] = useState<boolean>(() => {
    try {
      const stored = localStorage.getItem("mk_crop_ai_verify_watermark");
      return stored === null ? true : stored === "true";
    } catch {
      return true;
    }
  });

  const updateAiVerifyWatermark = (enabled: boolean) => {
    setAiVerifyWatermark(enabled);
    try {
      localStorage.setItem("mk_crop_ai_verify_watermark", String(enabled));
    } catch {}
  };

  const cleanWatermarkBusyRef = useRef(false);
  const cleanWatermarkPromiseRef = useRef<Promise<void> | null>(null);
  const watermarkReviewQueueRef = useRef<Promise<void>>(Promise.resolve());
  const watermarkReviewVersionRef = useRef(0);
  const autoCleanStartedForSessionRef = useRef<string | null>(null);

  const [loadProgress, setLoadProgress] = useState<{
    current: number;
    total: number;
    percent: number;
    message: string;
  } | null>(null);

  const [watermarkProgress, setWatermarkProgress] = useState<{
    completed: number;
    total: number;
    percent: number;
  } | null>(null);

  const [sliceProgress, setSliceProgress] = useState<{
    current: number;
    total: number;
    percent: number;
    message?: string;
  } | null>(null);

  const [exportSuccess, setExportSuccess] = useState<{
    open: boolean;
    dir: string;
    count: number;
  } | null>(null);

  const [busyState, setBusyState] = useState<"idle" | "session" | "crop" | "finalize" | "suggest">(

    "idle",

  );



  const [error, setError] = useState("");

  const [successMessage, setSuccessMessage] = useState("");



  const [cuts, setCuts] = useState<number[]>([]);

  const [excludedRanges, setExcludedRanges] = useState<{ start: number; end: number }[]>([]);
  // ponytail: track user-unexcluded sections so autoExclude never re-excludes them
  const [manualKeptRanges, setManualKeptRanges] = useState<{ start: number; end: number }[]>([]);
  const manualKeptRangesRef = useRef(manualKeptRanges);
  useEffect(() => {
    manualKeptRangesRef.current = manualKeptRanges;
  }, [manualKeptRanges]);

  const [shortSectionThreshold, setShortSectionThreshold] = useState<number>(() => {
    try {
      const saved = localStorage.getItem("mk_crop_short_threshold_v2");
      if (saved !== null) {
        const val = Number(saved);
        if (!Number.isNaN(val) && val >= 0) return Math.min(3000, val);
      }
    } catch {}
    return 0;
  });

  const shortSectionThresholdRef = useRef(shortSectionThreshold);
  useEffect(() => {
    shortSectionThresholdRef.current = shortSectionThreshold;
  }, [shortSectionThreshold]);

  const handleApplyThresholdRef = useRef<(val: number) => void>(() => {});

  const updateShortSectionThreshold = useCallback((val: number) => {
    const clamped = Math.max(0, Math.min(3000, Math.round(val)));
    setShortSectionThreshold(clamped);
    shortSectionThresholdRef.current = clamped;
    try {
      localStorage.setItem('mk_crop_short_threshold_v2', String(clamped));
    } catch {}
    handleApplyThresholdRef.current(clamped);
  }, []);

  const [previewZoom, setPreviewZoom] = useState(PREVIEW_ZOOM_DEFAULT);
  const [remoteToolsOpen, setRemoteToolsOpen] = useState(false);
  const [remoteContainerW, setRemoteContainerW] = useState(() =>
    typeof window !== "undefined" ? Math.max(240, window.innerWidth - 52) : 350,
  );

  // AI suggest metadata (for section sidebar)





  const [suggestProgress, setSuggestProgress] = useState<{ current: number; total: number; message: string } | null>(null);



  const [finalizeMode, setFinalizeMode] = useState<Exclude<FinalizeMode, "save_downloads_only">>(

    "save_only",

  );

  const [saveDir, setSaveDir] = useState("");

  const [projectName, setProjectName] = useState("");

  const [projectPath, setProjectPath] = useState("");

  const [finalizeResultPath, setFinalizeResultPath] = useState("");

  const [cleanWatermarkBusy, setCleanWatermarkBusy] = useState(false);
  const [cacheBustKey, setCacheBustKey] = useState<number>(Date.now());



  const dialogPanelRef = useRef<HTMLDivElement>(null);

  const previewScrollRef = useRef<HTMLDivElement>(null);
  const {
    autoScrollEnabled,
    setAutoScrollEnabled,
    autoScrollSpeed,
    setAutoScrollSpeed,
  } = useCropAutoScroll({ scrollContainerRef: previewScrollRef });
  const [scrollViewport, setScrollViewport] = useState<{ top: number; bottom: number }>({ top: 0, bottom: 4000 });
  const lastScrollTopRef = useRef(0);
  const scrollRafRef = useRef<number | null>(null);

  const handlePreviewScroll = useCallback(() => {
    const el = previewScrollRef.current;
    if (!el) return;
    const top = el.scrollTop;
    if (Math.abs(top - lastScrollTopRef.current) < 150) return;
    if (scrollRafRef.current !== null) return;
    scrollRafRef.current = requestAnimationFrame(() => {
      scrollRafRef.current = null;
      const curEl = previewScrollRef.current;
      if (!curEl) return;
      const curTop = curEl.scrollTop;
      lastScrollTopRef.current = curTop;
      const height = curEl.clientHeight || 1000;
      setScrollViewport({
        top: Math.max(0, curTop - 3500),
        bottom: curTop + height + 3500,
      });
    });
  }, []);

  const draftSaveRequestIdRef = useRef(0);

  const suggestRequestIdRef = useRef(0);

  const saveCropRequestIdRef = useRef(0);

  const lastEditedYRef = useRef<number | null>(null);
  const [hasLastEditedY, setHasLastEditedY] = useState(false);
  const recordLastEditedY = useCallback((y: number | null | undefined) => {
    const valid = typeof y === "number" && Number.isFinite(y) && y > 0 ? y : null;
    lastEditedYRef.current = valid;
    setHasLastEditedY(valid !== null);
  }, []);

  const initialResumePendingRef = useRef<boolean>(false);

  const stepRef = useRef(step);

  useEffect(() => { stepRef.current = step; }, [step]);

  const finalizeModeRef = useRef(finalizeMode);

  useEffect(() => { finalizeModeRef.current = finalizeMode; }, [finalizeMode]);

  const saveDirRef = useRef(saveDir);

  useEffect(() => { saveDirRef.current = saveDir; }, [saveDir]);

  const projectNameRef = useRef(projectName);

  useEffect(() => { projectNameRef.current = projectName; }, [projectName]);

  const projectPathRef = useRef(projectPath);

  useEffect(() => { projectPathRef.current = projectPath; }, [projectPath]);



  // --- Undo/Redo ---

  const { pushSnapshot, initSnapshot, undo, redo, canUndo, canRedo } = useUndoHistory();



  // Refs to avoid recreating saveToHistory on every cuts/excludedSections change

  const cutsRef = useRef(cuts);

  cutsRef.current = cuts;



  /** Push current state to history before mutating. */

  const excludedRangesRef = useRef(excludedRanges);

  useEffect(() => { excludedRangesRef.current = excludedRanges; }, [excludedRanges]);

  const excludedSectionsRef = useRef<number[]>([]);

  const saveToHistory = useCallback(() => {

    pushSnapshot({ cuts: cutsRef.current, excludedSections: excludedSectionsRef.current, blurAreas: [] });

  }, [pushSnapshot]);



  // Refs to avoid recreating saveToHistory on every cuts/excludedSections change



  const handleUndo = useCallback(() => {

    const snapshot = undo();

    if (snapshot) {

      setCuts(snapshot.cuts);

      const h = session?.stitched_height || 0;

      const points = [0, ...normalizeCuts(snapshot.cuts, h), h];

      const ranges = snapshot.excludedSections.map((idx) => ({

        start: points[idx],

        end: points[idx + 1],

      })).filter(r => r.start !== undefined && r.end !== undefined);

      setExcludedRanges(ranges);

    }

  }, [undo, session?.stitched_height]);



  const handleRedo = useCallback(() => {

    const snapshot = redo();

    if (snapshot) {

      setCuts(snapshot.cuts);

      const h = session?.stitched_height || 0;

      const points = [0, ...normalizeCuts(snapshot.cuts, h), h];

      const ranges = snapshot.excludedSections.map((idx) => ({

        start: points[idx],

        end: points[idx + 1],

      })).filter(r => r.start !== undefined && r.end !== undefined);

      setExcludedRanges(ranges);

    }

  }, [redo, session?.stitched_height]);



  // Keyboard shortcuts: Ctrl+Z / Ctrl+Y

  useEffect(() => {

    const onKeyDown = (e: KeyboardEvent) => {

      if (!(e.ctrlKey || e.metaKey)) return;

      if (e.key === "z" && !e.shiftKey) {

        e.preventDefault();

        handleUndo();

      } else if (e.key === "y" || (e.key === "z" && e.shiftKey)) {

        e.preventDefault();

        handleRedo();

      }

    };

    window.addEventListener("keydown", onKeyDown);

    return () => window.removeEventListener("keydown", onKeyDown);

  }, [handleUndo, handleRedo]);



  const requestClose = useCallback(() => {

    if (busyState === "idle") {

      onClose();

    }

  }, [busyState, onClose]);



  const canCloseViaEscape = useCallback(() => busyState === "idle", [busyState]);



  useEffect(() => {

    if (!sessionId) {

      return;

    }



    let disposed = false;

    setBusyState("session");

    setLoadError("");



    async function load() {
      try {
        let attempts = 0;
        let data: DownloadCropSession | null = null;

        // Nếu session mới tạo và backend đang nạp ảnh từ thư mục, poll định kỳ (tối đa 300 lần = 150s cho thư mục lớn)
        while (!disposed && attempts < 300) {
          const response = await fetchJson<ApiResponse<DownloadCropSession>>(
            `/workflows/download-crop/${sessionId}`,
          );
          if (disposed) return;
          data = response.data;
          if (data && data.downloaded_files && data.downloaded_files.length > 0) {
            break;
          }
          // Đợi 500ms rồi kiểm tra lại
          await new Promise((r) => setTimeout(r, 500));
          attempts++;
        }

        if (disposed) return;

        if (data && data.downloaded_files && data.downloaded_files.length > 0) {
          const localSession = SessionManager.loadSession(data.session_id);
          if (!data.crop_draft && localSession?.crop_draft) {
            data.crop_draft = localSession.crop_draft;
          }
          setSession(data);
          SessionManager.saveSession(data);
          setLoadError("");
          setLoadProgress(null);
        } else {
          setLoadError("Phiên chưa có ảnh. Hãy chọn thư mục ảnh để bắt đầu cắt.");
          setSession(null);
        }

        setBusyState("idle");
      } catch (reason) {
        if (disposed) return;
        setLoadError(reason instanceof Error ? reason.message : "Không tải được phiên cắt.");
        setSession(null);
        setBusyState("idle");
      }
    }



    void load();

    return () => {

      disposed = true;

    };

  }, [sessionId]);



  const draftHydratedForSessionRef = useRef<string | null>(null);



  useEffect(() => {
    draftHydratedForSessionRef.current = null;
    autoCleanStartedForSessionRef.current = null;
    suggestRequestIdRef.current += 1;
  }, [sessionId]);



  useLayoutEffect(() => {

    const sid = session?.session_id;

    if (!sid || !session?.stitched_height || !session.downloaded_files?.length) {

      return;

    }

    const canHydrate = sessionId == null || sid === sessionId;

    if (!canHydrate) {

      return;

    }

    if (draftHydratedForSessionRef.current === sid) {

      return;

    }

    draftHydratedForSessionRef.current = sid;



    const draft = session.crop_draft as DownloadCropDraft | null | undefined;

    const h = session.stitched_height;



    if (draft && typeof draft === "object") {

      if (typeof draft.last_edited_y === "number" && Number.isFinite(draft.last_edited_y) && draft.last_edited_y > 0) {

        recordLastEditedY(draft.last_edited_y);

      } else {

        recordLastEditedY(null);

      }

      if (

        (typeof draft.last_edited_y === "number" && draft.last_edited_y > 0) ||

        (typeof draft.scroll_top === "number" && draft.scroll_top > 0)

      ) {

        initialResumePendingRef.current = true;

      }

      if (Array.isArray(draft.cuts)) {

        setCuts(normalizeCuts(draft.cuts, h));

      } else {

        setCuts([]);

      }

      const draftEx = Array.isArray(draft.excluded_sections) ? draft.excluded_sections.map((x) => Number(x)) : [];

      // excludedSections is derived from excludedRanges
      const points = [0, ...normalizeCuts(draft.cuts || [], h), h];
      let ranges = draftEx.map((idx) => ({
        start: points[idx],
        end: points[idx + 1],
      })).filter(r => r.start !== undefined && r.end !== undefined);

      const initialKept = (draft.manual_kept_ranges || []).filter((r) =>
        Number.isFinite(r.start) && Number.isFinite(r.end) && r.start >= 0 && r.end <= h && r.end > r.start);
      manualKeptRangesRef.current = initialKept;
      setManualKeptRanges(initialKept);

      if (shortSectionThresholdRef.current > 0 && h > 0) {
        if (!Array.isArray(draft.excluded_sections)) {
          const filtered = autoExcludeShortSections(draft.cuts || [], ranges, h, shortSectionThresholdRef.current, initialKept);
          ranges = filtered.ranges;
        }
      }
      setExcludedRanges(ranges);

      const pz =
        typeof draft.preview_zoom === "number" && Number.isFinite(draft.preview_zoom) && Math.abs(draft.preview_zoom - 0.55) > 0.01
          ? clampPreviewZoom(draft.preview_zoom)
          : PREVIEW_ZOOM_DEFAULT;

      setPreviewZoom(pz);

      setStep(draft.step === "finish" ? "finish" : "crop");

      const fm = draft.finalize_mode;

      if (

        fm === "append_current_project" ||

        fm === "save_only" ||

        fm === "create_project" ||

        fm === "open_existing_project"

      ) {

        setFinalizeMode(fm);

      }

      if (typeof draft.save_dir === "string") {

        setSaveDir(draft.save_dir);

      }

      if (typeof draft.project_name === "string") {

        setProjectName(draft.project_name);

      }

      if (typeof draft.project_path === "string") {

        setProjectPath(draft.project_path);

      }

      // Init undo history with hydrated state

      initSnapshot({

        cuts: Array.isArray(draft.cuts) ? normalizeCuts(draft.cuts, h) : [],

        excludedSections: Array.isArray(draft.excluded_sections) ? draft.excluded_sections.map((x) => Number(x)) : [],

        blurAreas: [],

      });

    } else {
      recordLastEditedY(null);

      setCuts([]);

      setExcludedRanges([]);
      manualKeptRangesRef.current = [];
      setManualKeptRanges([]);

        setPreviewZoom(PREVIEW_ZOOM_DEFAULT);

      setStep("crop");

      setFinalizeMode("save_only");

      setSaveDir("");

      setProjectName("");

      setProjectPath("");

      setFinalizeResultPath("");

      // Init undo history empty

      initSnapshot({ cuts: [], excludedSections: [], blurAreas: [] });

    }

  }, [sessionId, session]);



  // Memoized normalized cuts — tránh normalizeCuts 6 lần mỗi interaction

  const normalizedCuts = useMemo(() => {

    if (!session?.stitched_height) return [];

    return normalizeCuts(cuts, session.stitched_height);

  }, [cuts, session?.stitched_height]);



  // Derive excludedSections from excludedRanges (Single Source of Truth) - O(N + M) two-pointer sweep
  const excludedSections = useMemo(() => {
    if (!session?.stitched_height) return [];
    const points = [0, ...normalizedCuts, session.stitched_height];
    const result: number[] = [];
    const numRanges = excludedRanges.length;
    let rIdx = 0;
    for (let i = 0; i < points.length - 1; i++) {
      const y0 = points[i];
      const y1 = points[i + 1];
      const h = y1 - y0;
      if (h <= 1) continue;

      while (rIdx < numRanges && excludedRanges[rIdx].end <= y0 - 5) {
        rIdx++;
      }

      let isExcluded = false;
      for (let k = rIdx; k < numRanges; k++) {
        const r = excludedRanges[k];
        if (r.start >= y1 + 5) break;
        const overlapStart = Math.max(y0, r.start);
        const overlapEnd = Math.min(y1, r.end);
        const overlapH = Math.max(0, overlapEnd - overlapStart);
        if (overlapH >= h * 0.5 || (y0 >= r.start - 5 && y1 <= r.end + 5)) {
          isExcluded = true;
          break;
        }
      }

      if (isExcluded) {
        result.push(i);
      }
    }
    return result;
  }, [normalizedCuts, excludedRanges, session?.stitched_height]);

  useEffect(() => {
    excludedSectionsRef.current = excludedSections;
  }, [excludedSections]);

  const excludedSectionsSet = useMemo(() => new Set(excludedSections), [excludedSections]);
  const excludedSectionsSetRef = useRef(excludedSectionsSet);
  useEffect(() => {
    excludedSectionsSetRef.current = excludedSectionsSet;
  }, [excludedSectionsSet]);



  const previewZoomRef = useRef(previewZoom);
  const previewScaleRef = useRef(1);
  const pendingZoomAnchorRef = useRef<{ yCanvas: number; yViewport: number } | null>(null);

  useEffect(() => {
    previewZoomRef.current = previewZoom;
  }, [previewZoom]);

  const lastWheelTimeRef = useRef(0);



  useEffect(() => {



    

    const handleSuggestProgress = (e: Event) => {

      const detail = (e as CustomEvent<any>).detail;

      if (!detail || detail.session_id !== session?.session_id) return;

      setSuggestProgress({ current: detail.current, total: detail.total, message: detail.message });
    };

    const handleWatermarkProgress = (e: Event) => {
      const detail = (e as CustomEvent<any>).detail;
      if (detail) {
        setWatermarkProgress({
          completed: detail.completed,
          total: detail.total,
          percent: detail.percent,
        });
      }
    };

    const reloadSessionData = async (targetSid?: string) => {
      const activeSid = targetSid || session?.session_id || sessionId;
      if (!activeSid) return;
      try {
        const res = await fetchJson<ApiResponse<DownloadCropSession>>(`/workflows/download-crop/${activeSid}`);
        if (res.data && res.data.downloaded_files && res.data.downloaded_files.length > 0) {
          const localSession = SessionManager.loadSession(res.data.session_id);
          if (!res.data.crop_draft && localSession?.crop_draft) {
            res.data.crop_draft = localSession.crop_draft;
          }
          setSession(res.data);
          SessionManager.saveSession(res.data);
          setLoadError("");
          setLoadProgress(null);
          setBusyState("idle");
        }
      } catch (err) {
        console.warn("Reload session data failed", err);
      }
    };

    const handleLoadCompleted = (e: Event) => {
      const detail = (e as CustomEvent<any>).detail;
      if (detail && (!session?.session_id || detail.session_id === session?.session_id || detail.session_id === sessionId)) {
        setLoadProgress(null);
        void reloadSessionData(detail.session_id);
      }
    };

    const handleLoadProgress = (e: Event) => {
      const detail = (e as CustomEvent<any>).detail;
      if (detail && (!session?.session_id || detail.session_id === session?.session_id || detail.session_id === sessionId)) {
        setLoadProgress({
          current: detail.current,
          total: detail.total,
          percent: detail.percent,
          message: detail.message || "Đang nạp ảnh...",
        });
        // Nếu đã quét xong 100% mà session chưa có ảnh, tự động nạp lại session
        if (detail.percent >= 100 || (detail.total > 0 && detail.current >= detail.total)) {
          if (!session || !session.downloaded_files || session.downloaded_files.length === 0) {
            void reloadSessionData(detail.session_id);
          }
        }
      }
    };

    let lastSliceUpdate = 0;
    const handleSliceProgress = (e: Event) => {
      const detail = (e as CustomEvent<any>).detail;
      if (detail && (!session?.session_id || detail.session_id === session?.session_id || detail.session_id === sessionId)) {
        const now = Date.now();
        if (now - lastSliceUpdate < 100 && detail.current < detail.total && detail.percent < 100) {
          return;
        }
        lastSliceUpdate = now;
        setSliceProgress({
          current: detail.current,
          total: detail.total,
          percent: detail.percent,
          message: detail.message,
        });
      }
    };

    const handleWatermarksCleaned = (e: Event) => {
      const detail = (e as CustomEvent<any>).detail;
      if (detail && (!session?.session_id || detail.session_id === session?.session_id || detail.session_id === sessionId)) {
        const cleaned = typeof detail.watermarks_cleaned === "boolean" ? detail.watermarks_cleaned : true;
        const scanned = typeof detail.watermarks_scanned === "boolean" ? detail.watermarks_scanned : true;
        setSession((prev) => (prev ? { ...prev, watermarks_cleaned: cleaned, watermarks_scanned: scanned } : prev));
        setCacheBustKey(Date.now());
        setCleanWatermarkBusy(false);
        setWatermarkProgress(null);
      }
    };

    window.addEventListener("mkstudio.crop.suggest_progress", handleSuggestProgress);
    window.addEventListener("mkstudio.crop.watermark_progress", handleWatermarkProgress);
    window.addEventListener("mkstudio.crop.watermarks_cleaned", handleWatermarksCleaned);
    window.addEventListener("mkstudio.crop.load_progress", handleLoadProgress);
    window.addEventListener("mkstudio.crop.load_completed", handleLoadCompleted);
    window.addEventListener("mkstudio.crop.slice_progress", handleSliceProgress);

    return () => {
      window.removeEventListener("mkstudio.crop.suggest_progress", handleSuggestProgress);
      window.removeEventListener("mkstudio.crop.watermark_progress", handleWatermarkProgress);
      window.removeEventListener("mkstudio.crop.watermarks_cleaned", handleWatermarksCleaned);
      window.removeEventListener("mkstudio.crop.load_progress", handleLoadProgress);
      window.removeEventListener("mkstudio.crop.load_completed", handleLoadCompleted);
      window.removeEventListener("mkstudio.crop.slice_progress", handleSliceProgress);
    };

  }, [session?.session_id, session?.stitched_height, sessionId]);



  useEffect(() => {

    const sid = session?.session_id;

    if (!sid || !session?.stitched_height || !session.downloaded_files?.length) {

      return;

    }

    if (sessionId != null && sid !== sessionId) {

      return;

    }

    if (draftHydratedForSessionRef.current !== sid) {

      return;

    }

    if (busyState !== "idle") {

      return;

    }



    const draftPayload = {
      cuts: normalizedCuts,
      excluded_sections: excludedSections,
      manual_kept_ranges: manualKeptRanges,
      blur_areas: [],
      blur_radius: DEFAULT_BLUR_RADIUS,
      preview_zoom: previewZoomRef.current,
      step: stepRef.current,
      finalize_mode: finalizeModeRef.current,
      save_dir: saveDirRef.current || null,
      project_name: (projectNameRef.current || "").trim() || null,
      project_path: projectPathRef.current || null,
      last_edited_y: lastEditedYRef.current,
      scroll_top: previewScrollRef.current ? previewScrollRef.current.scrollTop : null,
    };

    const handle = window.setTimeout(() => {
      // Debounce lưu local storage và backend cùng lúc, không block click
      SessionManager.updateSessionDraft(sid, draftPayload);
      const requestId = draftSaveRequestIdRef.current + 1;
      draftSaveRequestIdRef.current = requestId;

      void (async () => {
        try {
          await fetchJson<ApiResponse<DownloadCropSession>>(
            `/workflows/download-crop/${sid}/crop/draft`,
            {
              method: "POST",
              body: JSON.stringify(draftPayload),
            },
          );
        } catch {
          /* không chặn UI */
        }
      })();
    }, 300);

    return () => window.clearTimeout(handle);

  }, [

    sessionId,

    session?.session_id,

    session?.stitched_height,

    session?.downloaded_files?.length,

    busyState,

    cuts,

    excludedSections,
    manualKeptRanges,

    // Trước đây các field dưới đây KHÔNG nằm trong deps nên đổi finalize mode /
    // save dir / tên dự án… không bao giờ được autosave ra draft.

    step,

    finalizeMode,

    saveDir,

    projectName,

    projectPath,

  ]);

  // Flush draft lần cuối khi component unmount (đóng cửa sổ/modal) — debounce 700ms
  // trước đây làm mất edit cuối nếu user đóng ngay sau khi sửa.
  const sessionRef = useRef(session);
  useEffect(() => { sessionRef.current = session; }, [session]);

  useEffect(() => {
    return () => {
      const sid = sessionRef.current?.session_id;
      const h = sessionRef.current?.stitched_height || 0;
      if (!sid || !h || draftHydratedForSessionRef.current !== sid) {
        return;
      }
      const draftPayload = {
        cuts: normalizeCuts(cutsRef.current, h),
        excluded_sections: excludedSectionsRef.current,
        manual_kept_ranges: manualKeptRangesRef.current,
        blur_areas: [],
        blur_radius: DEFAULT_BLUR_RADIUS,
        preview_zoom: previewZoomRef.current,
        step: stepRef.current,
        finalize_mode: finalizeModeRef.current,
        save_dir: saveDirRef.current || null,
        project_name: (projectNameRef.current || "").trim() || null,
        project_path: projectPathRef.current || null,
        last_edited_y: lastEditedYRef.current,
        scroll_top: previewScrollRef.current ? previewScrollRef.current.scrollTop : null,
      };
      // Raw fetch + keepalive để request sống sót qua window.close()
      // (fetchJson không hỗ trợ keepalive)
      const base = getBackendUrl().replace(/\/$/, "");
      const tokenQuery = localApiTokenQuery();
      void fetch(`${base}/workflows/download-crop/${sid}/crop/draft${tokenQuery}`, {
        method: "POST",
        keepalive: true,
        headers: {
          "Content-Type": "application/json",
          ...(getLocalApiToken() ? { "X-MK-Token": getLocalApiToken() as string } : {}),
        },
        body: JSON.stringify(draftPayload),
      }).catch(() => undefined);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);



  const previewFitWidth = CROP_PREVIEW_FIT_WIDTH;



  const fileLayouts = useMemo(() => {

    const files = session?.downloaded_files ?? [];

    let currentTop = 0;

    return files.map((file) => {

      const layout = { ...file, top: currentTop };

      currentTop += file.height;

      return layout;

    });

  }, [session?.downloaded_files]);

  /** Map O(1) tra cứu layout theo đường dẫn file thay vì array.find() trên 19k phần tử */
  const fileLayoutMap = useMemo(() => {
    const map = new Map<string, (typeof fileLayouts)[0]>();
    for (const f of fileLayouts) {
      map.set(f.path, f);
    }
    return map;
  }, [fileLayouts]);

  /** Chiều ngang canvas ghép — trùng cách căn ảnh (không lẫn previewFitWidth vs file.width). */
  const layoutCanvasW = useMemo(() => {
    if (!session) {
      return previewFitWidth;
    }
    if (session.stitched_width) {
      return session.stitched_width;
    }
    if (fileLayouts.length > 0) {
      let maxW = 0;
      for (const f of fileLayouts) {
        if (f.width > maxW) maxW = f.width;
      }
      return maxW;
    }
    return previewFitWidth;
  }, [session, fileLayouts, previewFitWidth]);



  const previewScale = useMemo(() => {

    if (!session) {

      return 1;

    }

    const baseW = layoutCanvasW;

    if (!baseW) {

      return 1;

    }

    const raw = remoteWeb
      ? (remoteContainerW / baseW) * (previewZoom / PREVIEW_ZOOM_DEFAULT)
      : (previewFitWidth / baseW) * previewZoom;

    return Math.max(PREVIEW_SCALE_MIN, Math.min(raw, PREVIEW_SCALE_MAX));

  }, [previewZoom, session, layoutCanvasW, previewFitWidth, remoteWeb, remoteContainerW]);

  // Giữ nguyên vị trí đang nhìn khi thu/phóng (Anchor Zoom around viewport / mouse cursor)
  useLayoutEffect(() => {
    previewScaleRef.current = previewScale;
    if (pendingZoomAnchorRef.current && previewScrollRef.current) {
      const { yCanvas, yViewport } = pendingZoomAnchorRef.current;
      pendingZoomAnchorRef.current = null;
      const targetScrollTop = Math.max(0, yCanvas * previewScale - yViewport);
      previewScrollRef.current.scrollTop = targetScrollTop;
    }
  }, [previewScale]);

  const applyZoomWithAnchor = useCallback(
    (targetZoom: number | ((prev: number) => number), clientY?: number) => {
      const el = previewScrollRef.current;
      const curScale = previewScaleRef.current || 1;
      const curZoom = previewZoomRef.current;

      const nextZoom = clampPreviewZoom(
        typeof targetZoom === "function" ? targetZoom(curZoom) : targetZoom,
      );
      if (nextZoom === curZoom) return;

      if (el) {
        const rect = el.getBoundingClientRect();
        const yViewport =
          typeof clientY === "number"
            ? Math.max(0, Math.min(el.clientHeight, clientY - rect.top))
            : el.clientHeight / 2;
        const yCanvas = (el.scrollTop + yViewport) / curScale;
        pendingZoomAnchorRef.current = { yCanvas, yViewport };
      }

      setPreviewZoom(nextZoom);
    },
    [],
  );



  // Chỉ render các ảnh preview nằm trong Viewport (buffer 1200px) bằng Binary Search
  const visibleFileLayouts = useMemo(() => {
    const total = fileLayouts.length;
    if (total === 0 || !session?.stitched_height) return fileLayouts;
    const viewMinY = Math.max(0, (scrollViewport.top - 1200) / previewScale);
    const viewMaxY = Math.min(session.stitched_height, (scrollViewport.bottom + 1200) / previewScale);
    const { start, end } = binarySearchVisibleRange(
      fileLayouts,
      (f) => f.top,
      (f) => f.top + f.height,
      viewMinY,
      viewMaxY,
    );
    if (start > end) return [];
    const padStart = Math.max(0, start - 6);
    const padEnd = Math.min(total - 1, end + 6);
    return fileLayouts.slice(padStart, padEnd + 1);
  }, [fileLayouts, scrollViewport, previewScale, session?.stitched_height]);

  // Resume: sau khi mo lai session, cuon toi vi tri dang sua do (last_edited_y hoac scroll_top)
  useEffect(() => {
    if (!initialResumePendingRef.current) {
      return;
    }
    if (!session || !previewScale) {
      return;
    }
    const lastY = lastEditedYRef.current;
    const draft = session.crop_draft as DownloadCropDraft | null | undefined;
    const savedScroll = draft && typeof draft === "object" && typeof draft.scroll_top === "number" ? draft.scroll_top : null;
    let targetY: number | null = null;
    if (typeof lastY === "number" && Number.isFinite(lastY) && lastY > 0) {
      targetY = lastY * previewScale;
    } else if (typeof savedScroll === "number" && Number.isFinite(savedScroll) && savedScroll > 0) {
      targetY = savedScroll;
    }
    if (targetY === null) {
      initialResumePendingRef.current = false;
      return;
    }
    const el = previewScrollRef.current;
    if (!el) {
      return;
    }
    const timer = window.setTimeout(() => {
      const scrollEl = previewScrollRef.current;
      if (scrollEl) {
        scrollEl.scrollTo({ top: Math.max(0, targetY - scrollEl.clientHeight / 3), behavior: "auto" });
      }
      initialResumePendingRef.current = false;
    }, 300);
    return () => window.clearTimeout(timer);
  }, [session?.session_id, previewScale, session]);

  const hasSession = Boolean(session);

  useEffect(() => {

    const el = previewScrollRef.current;

    if (!el) {

      return;

    }

    const onWheel = (event: WheelEvent) => {

      if (!event.ctrlKey) {

        return;

      }

      event.preventDefault();

      event.stopPropagation();

      lastWheelTimeRef.current = Date.now();

      const dir = event.deltaY > 0 ? -1 : 1;

      const step = PREVIEW_ZOOM_STEP * (event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 1.25 : 1);

      applyZoomWithAnchor((current) => current + dir * step, event.clientY);

    };

    el.addEventListener("wheel", onWheel, { passive: false });

    return () => el.removeEventListener("wheel", onWheel);

    // Deps phải gồm step + hasSession: element preview unmount khi sang bước Finish,
    // listener cũ bị gỡ khỏi node cũ và không bao giờ gắn lại nếu chỉ phụ thuộc session_id.

  }, [step, hasSession, applyZoomWithAnchor]);

  useEffect(() => {
    // Chỉ bật/tắt tự cuộn khi thả Ctrl NGAY SAU khi đã cuộn-zoom (trong 1.5s)
    // và đang ở bước cắt. Tránh đụng độ với Ctrl+C/V/S và không kích oạt ở bước Finish.
    const onKeyUp = (event: KeyboardEvent) => {
      if (
        event.key === "Control" &&
        stepRef.current === "crop" &&
        Date.now() - lastWheelTimeRef.current <= 1500
      ) {
        lastWheelTimeRef.current = 0;
        setAutoScrollEnabled((enabled) => !enabled);
      }
    };

    window.addEventListener("keyup", onKeyUp);
    return () => window.removeEventListener("keyup", onKeyUp);
  }, []);



  const sections = useMemo(() => {

    if (!session?.stitched_height) {

      return [];

    }

    const points = [0, ...normalizedCuts, session.stitched_height];

    return points.slice(0, -1).map((start, index) => ({

      index,

      start,

      end: points[index + 1],

      height: points[index + 1] - start,

    }));

  }, [cuts, session?.stitched_height]);

  // Hoãn cập nhật Sidebar ở background thread để Click trên canvas không bị block Main Thread
  const deferredSections = useDeferredValue(sections);
  const deferredExcludedSections = useDeferredValue(excludedSections);

  const sectionsRef = useRef(sections);
  useEffect(() => {
    sectionsRef.current = sections;
  }, [sections]);

  // Memoized map thứ tự & tên file xuất (O(N) nhẹ, chỉ tính khi sections/excludedSections đổi)
  const sectionExportMap = useMemo(() => {
    return computeSectionExportMap(sections, excludedSections);
  }, [sections, excludedSections]);

  // Gom các khúc LOẠI liền kề thành từng khối liên tục (kể cả 1 khúc hay nhiều khúc kề nhau)
  // để render đúng 1 khung overlay đỏ duy nhất với 1 dấu X to ở tâm.
  const contiguousExcludedSpans = useMemo(() => {
    if (deferredSections.length === 0 || excludedSectionsSet.size === 0) return [];
    const spans: { indices: number[]; start: number; end: number }[] = [];
    let i = 0;
    while (i < deferredSections.length) {
      const cur = deferredSections[i];
      if (!excludedSectionsSet.has(cur.index)) {
        i += 1;
        continue;
      }
      const indices = [cur.index];
      let start = cur.start;
      let end = cur.end;
      let j = i + 1;
      while (j < deferredSections.length) {
        const nxt = deferredSections[j];
        if (!excludedSectionsSet.has(nxt.index)) break;
        if (nxt.index !== indices[indices.length - 1] + 1) break;
        if (nxt.start > end + 5) break;
        indices.push(nxt.index);
        end = nxt.end;
        j += 1;
      }
      spans.push({ indices, start, end });
      i = j;
    }
    return spans;
  }, [deferredSections, excludedSectionsSet]);

  // Các cụm khúc LOẠI liền kề (>1 khúc kề nhau) -> dùng để ẩn dao nội bộ
  const mergedExcludedSpans = useMemo(() => {
    return contiguousExcludedSpans.filter((s) => s.indices.length > 1);
  }, [contiguousExcludedSpans]);

  // Memoized cut bands: Chỉ tính các đường cắt trong viewport (buffer 600px) bằng Binary Search
  const cutBands = useMemo(() => {
    if (!session?.stitched_height || normalizedCuts.length === 0) return [];
    const viewMinY = Math.max(0, (scrollViewport.top - 600) / previewScale);
    const viewMaxY = Math.min(session.stitched_height, (scrollViewport.bottom + 600) / previewScale);
    const { start, end } = binarySearchVisibleRange(normalizedCuts, (c) => c, (c) => c, viewMinY, viewMaxY);
    if (start > end) return [];
    const bands: { cut: number; left: number; width: number }[] = [];
    for (let i = start; i <= end; i++) {
      const cut = normalizedCuts[i];
      if (isPointInRanges(cut, mergedExcludedSpans)) continue;
      const band = contentBandAtStitchedY(cut, fileLayouts, layoutCanvasW);
      bands.push({ cut, left: band.left, width: band.width });
    }
    return bands;
  }, [normalizedCuts, mergedExcludedSpans, fileLayouts, layoutCanvasW, scrollViewport, previewScale, session?.stitched_height]);

  // Memoized excluded overlays: 1 khối LOẠI duy nhất cho mỗi span đã gộp trong viewport
  const excludedOverlays = useMemo(() => {
    if (!session?.stitched_height || contiguousExcludedSpans.length === 0) return [];
    const viewMinY = Math.max(0, (scrollViewport.top - 600) / previewScale);
    const viewMaxY = Math.min(session.stitched_height, (scrollViewport.bottom + 600) / previewScale);
    const { start, end } = binarySearchVisibleRange(contiguousExcludedSpans, (s) => s.start, (s) => s.end, viewMinY, viewMaxY);
    if (start > end) return [];
    return contiguousExcludedSpans.slice(start, end + 1).flatMap((span) =>
      splitHorizontalBandsForYRange(span.start, span.end, fileLayouts, layoutCanvasW).map(
        (band, bandIndex) => ({
          spanKey: `${span.start}-${span.end}`,
          sectionStart: span.start,
          bandIndex,
          ...band,
        }),
      ),
    );
  }, [contiguousExcludedSpans, fileLayouts, layoutCanvasW, scrollViewport, previewScale, session?.stitched_height]);

  // Memoized danh sách nhãn thứ tự & tên file xuất cho các khúc trong viewport (O(viewport), không tính lại map)
  const keptSectionBadges = useMemo(() => {
    if (!session?.stitched_height || deferredSections.length === 0) return [];
    const viewMinY = Math.max(0, (scrollViewport.top - 300) / previewScale);
    const viewMaxY = Math.min(session.stitched_height, (scrollViewport.bottom + 300) / previewScale);
    const { start, end } = binarySearchVisibleRange(deferredSections, (s) => s.start, (s) => s.end, viewMinY, viewMaxY);
    if (start > end) return [];
    const badges: {
      index: number;
      exportIndex: number;
      filename: string;
      top: number;
      height: number;
    }[] = [];
    for (let i = start; i <= end; i++) {
      const sec = deferredSections[i];
      if (excludedSectionsSet.has(sec.index) || sec.height < 10) continue;
      const info = sectionExportMap.get(sec.index);
      badges.push({
        index: sec.index,
        exportIndex: info?.exportIndex ?? 0,
        filename: info?.filename ?? "",
        top: sec.start,
        height: sec.height,
      });
    }
    return badges;
  }, [deferredSections, excludedSectionsSet, sectionExportMap, scrollViewport, previewScale, session?.stitched_height]);

  const aiExcludedIndices = EMPTY_AI_INDICES;
  const aiReasons = EMPTY_AI_REASONS;

  async function handleImportFromFolder() {

    try {

      const pick = await requireDesktopBridge("Nhập ảnh từ thư mục").browseDirectory();

      if (!pick.ok || !pick.path) {

        return;

      }

      setExportSuccess(null);

      setSession(null);

      setBusyState("session");

      setLoadError("");

      setError("");

      setLoadProgress({ current: 0, total: 0, percent: 0, message: "Đang tạo phiên mới..." });

      const created = await fetchJson<ApiResponse<DownloadCropSession>>("/workflows/download-crop/session", {

        method: "POST",

        body: JSON.stringify({ launch_origin: launchOrigin }),

      });

      const loaded = await fetchJson<ApiResponse<DownloadCropSession>>(

        `/workflows/download-crop/${created.data.session_id}/load-from-dir`,

        {

          method: "POST",

          body: JSON.stringify({ source_dir: pick.path }),

          timeout: NO_TIMEOUT,

        },

      );

      onSessionRegistered?.(loaded.data.session_id);

      setSession(loaded.data);

      setCuts([]);

      setExcludedRanges([]);

      setPreviewZoom(PREVIEW_ZOOM_DEFAULT);

      setStep("crop");

      setFinalizeMode("save_only");

      setSaveDir("");

      setProjectName("");

      setProjectPath("");

      setSuccessMessage("");

      setFinalizeResultPath("");

      setLoadProgress(null);

      setCacheBustKey(Date.now());

      initSnapshot({ cuts: [], excludedSections: [], blurAreas: [] });

      setBusyState("idle");

    } catch (reason) {

      setLoadError(reason instanceof Error ? reason.message : "Không nhập được ảnh từ thư mục.");

      setSession(null);

      setLoadProgress(null);

      setBusyState("idle");

    }

  }



  async function handleBrowseDirectory(target: "save" | "project") {

    try {

      const result = await requireDesktopBridge("Chọn thư mục").browseDirectory();

      if (!result.ok || !result.path) {

        return;

      }

      if (target === "save") {

        setSaveDir(result.path);

      } else {

        setProjectPath(result.path);

      }

    } catch {

      setError("Không mở được hộp thoại chọn thư mục.");

    }

  }



  async function handleBrowseProject() {

    try {

      const result = await requireDesktopBridge("Chọn project").browseFile({

        filters: [{ name: "MK Project", extensions: ["mk", "json"] }],

      });

      if (result.ok && result.path) {

        setProjectPath(result.path);

      }

    } catch {

      setError("Không mở được hộp thoại chọn project.");

    }

  }



  async function handleFinalize(
    targetMode: typeof finalizeMode = finalizeMode,
    activeSession: DownloadCropSession | null = session,
    customSaveDir?: string,
    skipClose?: boolean,
  ) {
    if (!activeSession) {
      return;
    }

    try {
      setBusyState("finalize");
      setError("");
      setSuccessMessage("");

      const effectiveSaveDir = customSaveDir || saveDir || null;

      const response = await fetchJson<ApiResponse<{ saved_dir?: string }>>(
        `/workflows/download-crop/${activeSession.session_id}/finalize`,
        {
          method: "POST",
          body: JSON.stringify({
            target_mode: targetMode,
            save_dir: effectiveSaveDir,
            project_name: projectName.trim() || null,
            project_path: projectPath || null,
          }),
          timeout: NO_TIMEOUT,
        },
      );

      if (targetMode === "append_current_project") {
        showToast.success("Đã thêm ảnh đã cắt vào project hiện tại.");
        onProjectChanged();
        if (!skipClose) {
          onWorkflowFinished?.();
          onClose();
        }
        return response.data;
      }



      if (targetMode === "create_project" || targetMode === "open_existing_project") {

        showToast.success("Đã hoàn tất ảnh cắt và chuyển sang trình soạn thảo.");

        await maximizeDesktopWindow();

        onOpenEditor();

        onProjectChanged();

        onWorkflowFinished?.();

        onClose();

        return;

      }



      setFinalizeResultPath(response.data?.saved_dir ?? saveDir);

      showToast.success(`Đã lưu ảnh đã cắt vào thư mục: ${formatPath(response.data?.saved_dir ?? saveDir)}`);

      setSuccessMessage("");

      onWorkflowFinished?.();

      onClose();

    } catch (reason) {

      setError(reason instanceof Error ? reason.message : "Hoàn tất workflow thất bại.");

    } finally {

      setBusyState("idle");

    }

  }


  async function handleSuggestHeuristic() {
    if (!session) return;
    const requestId = suggestRequestIdRef.current + 1;
    suggestRequestIdRef.current = requestId;
    const sid = session.session_id;

    saveToHistory();
    setBusyState("suggest");
    setSuggestProgress({ current: 0, total: 0, message: "Đang phân tích Heuristic..." });
    setError("");
    setSuccessMessage("");

    try {
      const response = await fetchJson<ApiResponse<any>>(
        `/workflows/download-crop/${sid}/suggest`,
        { method: "POST", timeout: 0 }
      );

      if (suggestRequestIdRef.current !== requestId) return;
      const localResult = response.data;

      let cuts = localResult.cuts || [];
      let ranges = localResult.excluded_ranges || [];

      // Tự động loại bỏ các khúc < shortSectionThreshold theo mặc định
      const h = session.stitched_height || localResult.stitched_height || 0;
      if (h > 0 && shortSectionThresholdRef.current > 0) {
        const filtered = autoExcludeShortSections(cuts, ranges, h, shortSectionThresholdRef.current, manualKeptRangesRef.current);
        cuts = filtered.cuts;
        ranges = filtered.ranges;
      }

      setCuts(cuts);
      setExcludedRanges(ranges);

      if (previewScrollRef.current) {
        previewScrollRef.current.scrollTo({ top: 0, behavior: "smooth" });
      }

      setBusyState("idle");
      setSuggestProgress(null);
      showToast.success(
        `Đã hoàn tất phân tích Heuristic! Tìm được ${cuts.length} đường cắt${shortSectionThreshold > 0 ? ` (tự động loại bỏ khúc < ${shortSectionThreshold}px)` : ""}.`
      );
    } catch (reason) {
      if (suggestRequestIdRef.current !== requestId) return;
      setError(reason instanceof Error ? reason.message : "Gợi ý cắt Heuristic thất bại.");
      setBusyState("idle");
      setSuggestProgress(null);
    }
  }

  const acceptWatermarkSnapshot = useCallback((
    expected: WatermarkSession, snapshot: WatermarkReviewSnapshot, reviewVersion: number,
  ) => {
    setSession((prev) => {
      if (!prev || !sameWatermarkInputs(prev, expected)) return prev;
      let boxes = snapshot.boxes ?? [];
      if (reviewVersion !== watermarkReviewVersionRef.current) {
        // Giữ các click lạc quan còn đang chờ request trước khi nhận snapshot.
        const reviews = new Map((prev.watermark_boxes ?? []).map((mark) => [
          JSON.stringify([mark.file, mark.box_2d]), mark.skipped,
        ]));
        boxes = boxes.map((mark) => {
          const key = JSON.stringify([mark.file, mark.box_2d]);
          return reviews.has(key) ? { ...mark, skipped: reviews.get(key) } : mark;
        });
      }
      const { boxes: _boxes, count: _count, ...scanState } = snapshot;
      const next = { ...prev, ...scanState, watermark_boxes: boxes };
      sessionRef.current = next;
      return next;
    });
  }, []);

  const reloadWatermarkSession = useCallback(async (expected: WatermarkSession) => {
    const reviewVersion = watermarkReviewVersionRef.current;
    const response = await fetchJson<ApiResponse<WatermarkSession>>(
      `/workflows/download-crop/${expected.session_id}`,
    );
    if (response.data && sameWatermarkInputs(response.data, expected)) {
      acceptWatermarkSnapshot(expected, {
        input_revision: response.data.input_revision,
        boxes: response.data.watermark_boxes ?? [],
        watermark_scanned_files: response.data.watermark_scanned_files,
        watermarks_scanned: response.data.watermarks_scanned,
        watermarks_cleaned: response.data.watermarks_cleaned,
      }, reviewVersion);
    }
  }, [acceptWatermarkSnapshot]);

  const runDetectWatermarks = useCallback(
    (silent = false, force = false, keepOld = false): Promise<void> => {
      if (!session || cleanWatermarkBusyRef.current) return Promise.resolve();
      const scannedCount = session.watermark_scanned_files?.length ?? 0;
      const pendingScanCount = Math.max(0, (session.downloaded_files?.length ?? 0) - scannedCount);
      // Còn file chưa quét thì cho phép chạy tiếp kể cả khi đã có box từ đợt trước.
      if ((session.watermark_boxes?.length ?? 0) > 0 && !force && pendingScanCount === 0) return Promise.resolve();
      const sid = session.session_id;

      const run = (async () => {
        cleanWatermarkBusyRef.current = true;
        setCleanWatermarkBusy(true);
        setWatermarkProgress({ completed: 0, total: session.downloaded_files?.length || 1, percent: 0 });
        if (!silent) {
          showToast.info("Đang quét vùng logo/text để duyệt (chưa xoá)...");
        }

        try {
          const resp = await fetchJson<ApiResponse<{ boxes?: WatermarkBoxMark[]; count?: number }>>(
            `/workflows/download-crop/${sid}/detect-watermarks`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ ai_verify: aiVerifyWatermark, force, keep_old: keepOld }),
              timeout: 0,
            }
          );

          await watermarkReviewQueueRef.current;
          await reloadWatermarkSession(session);
          if (!silent) {
            showToast.success(`Phát hiện ${resp.data?.count ?? resp.data?.boxes?.length ?? 0} vùng chờ duyệt. Bấm × trên khung để bỏ vùng không muốn xoá.`);
          }
        } catch (reason) {
          // Backend đã lưu từng đợt; nạp cả box và scanned_files trước khi cho duyệt tiếp.
          await watermarkReviewQueueRef.current;
          try {
            await reloadWatermarkSession(session);
          } catch {
            showToast.error("Không nạp lại được tiến độ quét. Hãy nạp lại phiên trước khi duyệt watermark.");
          }
          if (!silent) {
            showToast.error(reason instanceof Error ? reason.message : "Quét vùng logo thất bại.");
          }
        } finally {
          cleanWatermarkBusyRef.current = false;
          setCleanWatermarkBusy(false);
          setWatermarkProgress(null);
        }
      })();
      cleanWatermarkPromiseRef.current = run;
      return run;
    },
    [session, aiVerifyWatermark, reloadWatermarkSession],
  );

  const toggleWatermarkBox = useCallback((file: string, markIndex: number) => {
    const current = sessionRef.current;
    if (!current) return;
    const target = (current.watermark_boxes ?? []).filter((mark) => mark.file === file)[markIndex];
    if (!target) return;
    const review = { file: target.file, box_2d: target.box_2d, skipped: !target.skipped };
    const reviewVersion = ++watermarkReviewVersionRef.current;
    const next = {
      ...current,
      watermark_boxes: (current.watermark_boxes ?? []).map((mark) => mark === target
        ? { ...mark, skipped: review.skipped } : mark),
    };
    sessionRef.current = next;
    setSession(next);
    // Gửi từng vùng ngoài state updater; tuần tự hoá để click nhanh không đảo thứ tự.
    watermarkReviewQueueRef.current = watermarkReviewQueueRef.current.then(async () => {
      try {
        const response = await fetchJson<ApiResponse<WatermarkReviewSnapshot>>(
          `/workflows/download-crop/${current.session_id}/set-watermark-boxes`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ input_revision: current.input_revision, review }),
            timeout: 0,
          },
        );
        if (response.data) acceptWatermarkSnapshot(current, response.data, reviewVersion);
      } catch (reason) {
        try { await reloadWatermarkSession(current); } catch { /* giữ lỗi cập nhật bên dưới */ }
        showToast.error(reason instanceof Error ? reason.message : "Không lưu được lựa chọn watermark.");
      }
    });
  }, [acceptWatermarkSnapshot, reloadWatermarkSession]);

  /** Box nằm trong khúc bị loại thì không cần xoá (không xuất ra video). */
  const boxInExcludedRange = useCallback(
    (file: string, box: [number, number, number, number]) => {
      const ranges = excludedRanges;
      if (!ranges.length) return false;
      const layout = fileLayoutMap.get(file);
      if (!layout) return false;
      const yMid = layout.top + ((box[0] + box[2]) / 2000) * layout.height;
      return isPointInRanges(yMid, ranges);
    },
    [fileLayoutMap, excludedRanges],
  );

  const applyWatermarkBoxes = useCallback(async (): Promise<number> => {
    if (!session) return 0;
    const snap = sessionRef.current?.session_id === session.session_id ? sessionRef.current : session;
    const allMarks = snap.watermark_boxes ?? [];
    const pending = allMarks.filter(
      (mark) => !mark.skipped && !boxInExcludedRange(mark.file, mark.box_2d),
    );
    // Box bị bỏ qua hết / quét xong không có vùng nào: vẫn gọi backend để chốt cache
    // (xoá boxes + ghi manifest) thay vì trả về sớm khiến lần sau quét lại toàn bộ.
    const needsFinalize = pending.length > 0
      || allMarks.length > 0
      || (Boolean(snap.watermarks_scanned) && !snap.watermarks_cleaned);
    if (!needsFinalize) return 0;
    const hasPending = pending.length > 0;
    if (hasPending) {
      // Hiện popup tiến trình ngay từ bước xoá vùng đã duyệt.
      setBusyState("crop");
      setCleanWatermarkBusy(true);
      setWatermarkProgress({
        completed: 0,
        total: snap.downloaded_files?.length || 1,
        percent: 0,
      });
      setSliceProgress(null);
    }
    try {
      await watermarkReviewQueueRef.current;
      await fetchJson(`/workflows/download-crop/${snap.session_id}/apply-watermarks`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          input_revision: snap.input_revision,
          boxes: pending.map((mark) => ({
            file: mark.file,
            box_2d: mark.box_2d,
            mask_boxes: mark.mask_boxes ?? [],
            polygon: mark.polygon ?? [],
            skipped: false,
          })),
        }),
        timeout: 0,
      });
      // Đọc lại state chuẩn từ backend: partial scan có thể vẫn chưa cleaned/scanned.
      await reloadWatermarkSession(snap);
    } finally {
      if (hasPending) {
        setCleanWatermarkBusy(false);
        setWatermarkProgress(null);
      }
    }
    setCacheBustKey(Date.now());
    return pending.length;
  }, [session, boxInExcludedRange, reloadWatermarkSession]);


  /** Box watermark đã phát hiện, nhóm theo file để vẽ đè lên preview. */
  const watermarkMarksByFile = useMemo(() => {
    const map = new Map<string, CropPreviewMark[]>();
    const seen = new Map<string, number>();
    for (const mark of session?.watermark_boxes ?? []) {
      const markIndex = seen.get(mark.file) ?? 0;
      seen.set(mark.file, markIndex + 1);
      const list = map.get(mark.file) ?? [];
      list.push({
        box: mark.box_2d,
        polygon: mark.polygon,
        skipped: Boolean(mark.skipped),
        autoSkipped: boxInExcludedRange(mark.file, mark.box_2d),
        onToggle: () => toggleWatermarkBox(mark.file, markIndex),
      });
      map.set(mark.file, list);
    }
    return map;
  }, [session?.watermark_boxes, toggleWatermarkBox, boxInExcludedRange]);

  /** Số vùng thực sự sẽ bị xoá (bỏ vùng người dùng bấm X và vùng trong khúc loại). */
  const pendingWatermarkCount = useMemo(
    () =>
      (session?.watermark_boxes ?? []).filter(
        (mark) => !mark.skipped && !boxInExcludedRange(mark.file, mark.box_2d),
      ).length,
    [session?.watermark_boxes, boxInExcludedRange],
  );

  // Tự động chạy ngầm xóa logo khi nạp Preview nếu người dùng bật tùy chọn
  useEffect(() => {
    const sid = session?.session_id;
    if (!sid || step !== "crop" || !session.downloaded_files?.length) {
      return;
    }
    if ((session.watermark_boxes?.length ?? 0) > 0) {
      return;
    }
    if (session.watermarks_cleaned) {
      return;
    }
    if (session.watermarks_scanned) {
      return;
    }
    if (autoCleanStartedForSessionRef.current === sid) {
      return;
    }
    if (!autoRemoveWatermark) {
      return;
    }

    autoCleanStartedForSessionRef.current = sid;
    const p = runDetectWatermarks(true);
    cleanWatermarkPromiseRef.current = p;
  }, [session?.session_id, session?.watermarks_cleaned, session?.watermarks_scanned, session?.watermark_boxes, session?.downloaded_files?.length, step, autoRemoveWatermark, runDetectWatermarks]);

  async function handleSaveCrop(promptForNewDir = true) {
    if (remoteWeb || !session) {
      return;
    }
    if (session.files_stale) {
      setError("Thư mục ảnh đã thay đổi so với phiên (ảnh bị xoá hoặc đổi tên). Hãy nạp lại thư mục trước khi cắt/xuất.");
      return;
    }
    const startGeneration = saveCropRequestIdRef.current;

    // Nếu tiến trình quét/xóa logo ngầm đang chạy -> đợi hoàn tất trước khi cắt
    if (cleanWatermarkBusyRef.current && cleanWatermarkPromiseRef.current) {
      setBusyState("crop");
      setSliceProgress({
        current: 0,
        total: 100,
        percent: 0,
        message: "Đang đợi hoàn tất quét/xóa logo trên các trang truyện...",
      });
      try {
        await cleanWatermarkPromiseRef.current;
      } catch {
        // tiếp tục cắt nếu quét lỗi, trừ khi người dùng đã bấm dừng
      }
      if (saveCropRequestIdRef.current !== startGeneration) {
        return;
      }
      setSliceProgress(null);
    }

    let targetSaveDir = saveDir;

    // Luôn mở hộp thoại chọn thư mục lưu khi người dùng bấm Lưu & xuất
    if (!targetSaveDir || promptForNewDir) {
      try {
        const desktop = requireDesktopBridge("Chọn thư mục lưu ảnh đã cắt");
        const result = await desktop.browseDirectory();
        if (!result.ok || !result.path) {
          return; // Người dùng hủy chọn thư mục -> dừng an toàn, không lưu ngầm
        }
        targetSaveDir = result.path;
        setSaveDir(targetSaveDir);
      } catch {
        setError("Không mở được hộp thoại chọn thư mục lưu.");
        return;
      }
    }

    // Xoá vùng đã duyệt lên ảnh nguồn trước khi cắt; popup tiến trình bật từ đây.
    try {
      await applyWatermarkBoxes();
    } catch (reason) {
      setBusyState("idle");
      setCleanWatermarkBusy(false);
      setWatermarkProgress(null);
      setError(reason instanceof Error ? reason.message : "Xoá vùng đã duyệt thất bại.");
      return;
    }
    if (saveCropRequestIdRef.current !== startGeneration) {
      setSliceProgress(null);
      return;
    }

    const requestId = saveCropRequestIdRef.current + 1;
    saveCropRequestIdRef.current = requestId;
    const currentSessionId = session.session_id;
    const currentStitchedHeight = session.stitched_height;

    // Sử dụng chính xác các đường cắt và các khúc loại trừ hiện tại của người dùng
    const currentCuts = cuts;
    const currentExcludedSections = excludedSections;

    try {
      setBusyState("crop");
      setWatermarkProgress(null);
      setSliceProgress(null);
      setError("");
      setSuccessMessage("");

      const response = await fetchJson<ApiResponse<DownloadCropSession>>(
        `/workflows/download-crop/${currentSessionId}/crop/save`,
        {
          method: "POST",
          body: JSON.stringify({
            cuts: normalizeCuts(currentCuts, currentStitchedHeight),
            excluded_sections: currentExcludedSections,
            blur_areas: [],
            remove_watermarks: false,
            save_dir: targetSaveDir || null,
          }),
          timeout: NO_TIMEOUT,
        },
      );

      if (saveCropRequestIdRef.current !== requestId) {
        return;
      }

      const nextSession = response.data;
      if (session.session_id !== currentSessionId) {
        return;
      }
      setSession(nextSession);

      const isEditorAppend = launchOrigin === "editor" && session.has_open_project;
      if (isEditorAppend) {
        await handleFinalize("append_current_project", nextSession, targetSaveDir, true);
      } else {
        await fetchJson<ApiResponse<{ saved_dir?: string }>>(
          `/workflows/download-crop/${currentSessionId}/finalize`,
          {
            method: "POST",
            body: JSON.stringify({
              target_mode: "save_only",
              save_dir: targetSaveDir || null,
            }),
            timeout: NO_TIMEOUT,
          },
        );
      }

      const finalPath = targetSaveDir;
      const count = nextSession.cropped_count || nextSession.cropped_files?.length || 0;
      showToast.success(`Đã lưu ${count} ảnh đã cắt vào: ${formatPath(finalPath)}`);

      // Hiển thị hộp thoại 3 nút: Mở thư mục / Phiên mới / Tắt tool
      setExportSuccess({
        open: true,
        dir: finalPath,
        count,
      });
    } catch (reason) {
      if (saveCropRequestIdRef.current !== requestId) {
        return;
      }
      setError(reason instanceof Error ? reason.message : "Lưu crop thất bại.");
    } finally {
      if (saveCropRequestIdRef.current === requestId) {
        setBusyState("idle");
        setSliceProgress(null);
      }
    }
  }

  const handleStartNewSession = async () => {
    await handleImportFromFolder();
  };

  async function handleCancelCropOperation() {
    const sid = session?.session_id;
    if (sid) {
      if (!remoteWeb) void fetchJson(`/workflows/download-crop/${sid}/cancel`, { method: "POST" }).catch(() => undefined);
    }
    saveCropRequestIdRef.current += 1;
    suggestRequestIdRef.current += 1;
    setBusyState("idle");
    setWatermarkProgress(null);
    setSuggestProgress(null);
    showToast.custom("Đã dừng thao tác.");
  }

  const webClickTimerRef = useRef<number | null>(null);
  const webLastTapRef = useRef<{ y: number; time: number } | null>(null);
  const webLastToggleRef = useRef(0);
  const webLongPressTimerRef = useRef<number | null>(null);
  const webTouchStartRef = useRef<{ x: number; y: number } | null>(null);
  const webSuppressClickUntilRef = useRef(0);
  const cancelPendingWebClick = useCallback(() => {
    if (webClickTimerRef.current !== null) {
      window.clearTimeout(webClickTimerRef.current);
      webClickTimerRef.current = null;
    }
  }, []);
  const cancelWebLongPress = useCallback(() => {
    if (webLongPressTimerRef.current !== null) {
      window.clearTimeout(webLongPressTimerRef.current);
      webLongPressTimerRef.current = null;
    }
    webTouchStartRef.current = null;
  }, []);
  useEffect(() => () => {
    cancelPendingWebClick();
    cancelWebLongPress();
  }, [cancelPendingWebClick, cancelWebLongPress]);

  const placeCutAtClientY = useCallback((clientY: number, container: HTMLElement) => {
    if (!session) {
      return;
    }

    saveToHistory();

    const rect = container.getBoundingClientRect();
    const y = (clientY - rect.top) / previewScale;
    const h = session.stitched_height;
    const yNorm = Math.round(Math.max(1, Math.min(h - 1, y)));
    recordLastEditedY(yNorm);

    const currentPoints = [0, ...normalizedCuts, h];

    // Binary search tìm section cũ chứa yNorm: [secStart, secEnd] (O(log N))
    let secStart = 0;
    let secEnd = h;
    let l = 0;
    let r = currentPoints.length - 2;
    while (l <= r) {
      const mid = (l + r) >>> 1;
      if (yNorm > currentPoints[mid] && yNorm < currentPoints[mid + 1]) {
        secStart = currentPoints[mid];
        secEnd = currentPoints[mid + 1];
        break;
      }
      if (yNorm <= currentPoints[mid]) {
        r = mid - 1;
      } else {
        l = mid + 1;
      }
    }

    // Binary search tìm vị trí range đầu tiên có thể giao cắt
    const exRanges = excludedRangesRef.current;
    let rangeIdx = 0;
    let rl = 0;
    let rr = exRanges.length - 1;
    while (rl <= rr) {
      const mid = (rl + rr) >>> 1;
      if (exRanges[mid].end >= secStart - 5) {
        rangeIdx = mid;
        rr = mid - 1;
      } else {
        rl = mid + 1;
      }
    }

    let wasExcluded = false;
    const secHeight = secEnd - secStart;
    for (let i = rangeIdx; i < exRanges.length; i++) {
      const range = exRanges[i];
      if (range.start >= secEnd + 5) break;
      const overlapStart = Math.max(secStart, range.start);
      const overlapEnd = Math.min(secEnd, range.end);
      if (
        Math.max(0, overlapEnd - overlapStart) >= secHeight * 0.5 ||
        (secStart >= range.start - 5 && secEnd <= range.end + 5)
      ) {
        wasExcluded = true;
        break;
      }
    }

    const updatedCuts = normalizeCuts([...cutsRef.current, yNorm], h);
    setCuts(updatedCuts);

    if (wasExcluded) {
      // Cắt trong khối LOẠI: dao mới nằm lọt trong khối gộp nên được ẩn đi cho gọn.
      // Muốn giữ lại nửa nào thì chuột phải (hoặc đúp chuột trên web) vào nửa đó để tách.
      showToast.info(
        remoteWeb
          ? "Đã thêm dao trong khúc LOẠI (dao gộp ẩn). Đúp chuột vào nửa muốn giữ để tách."
          : "Đã thêm dao trong khúc LOẠI (dao gộp ẩn). Chuột phải vào nửa muốn giữ để tách."
      );
      return;
    }

    const threshold = shortSectionThresholdRef.current;
    if (threshold > 0) {
      // Tối ưu cục bộ: Chỉ kiểm tra 2 khúc con vừa được sinh ra [secStart, yNorm] và [yNorm, secEnd]
      const hLeft = yNorm - secStart;
      const hRight = secEnd - yNorm;
      const newShortSpans: { start: number; end: number }[] = [];

      const checkAndAdd = (s: number, e: number, hVal: number) => {
        if (hVal < threshold) {
          const isKept = manualKeptRangesRef.current.some((k) => {
            const overlapStart = Math.max(s, k.start);
            const overlapEnd = Math.min(e, k.end);
            const overlapH = Math.max(0, overlapEnd - overlapStart);
            return overlapH >= hVal * 0.5 || (s >= k.start - 5 && e <= k.end + 5);
          });
          if (!isKept) {
            newShortSpans.push({ start: s, end: e });
          }
        }
      };

      checkAndAdd(secStart, yNorm, hLeft);
      checkAndAdd(yNorm, secEnd, hRight);

      if (newShortSpans.length > 0) {
        const combined = [...excludedRangesRef.current, ...newShortSpans];
        combined.sort((a, b) => a.start - b.start);
        const merged: { start: number; end: number }[] = [];
        for (const rg of combined) {
          if (merged.length === 0) {
            merged.push({ ...rg });
          } else {
            const last = merged[merged.length - 1];
            if (rg.start <= last.end + 5) {
              last.end = Math.max(last.end, rg.end);
            } else {
              merged.push({ ...rg });
            }
          }
        }
        setExcludedRanges(merged);
      }
    }
  }, [session, previewScale, normalizedCuts, saveToHistory, remoteWeb]);

  function handlePreviewClick(event: MouseEvent<HTMLDivElement>) {
    if (!session || event.button !== 0) {
      return;
    }
    if (remoteWeb) {
      const now = Date.now();
      if (now < webSuppressClickUntilRef.current) {
        return;
      }
      const clientY = event.clientY;
      const prev = webLastTapRef.current;
      if (event.detail > 1 || (prev && now - prev.time < 280 && Math.abs(clientY - prev.y) < 36)) {
        cancelPendingWebClick();
        webLastTapRef.current = null;
        if (now - webLastToggleRef.current > 180) {
          webLastToggleRef.current = now;
          handlePreviewContextMenu(event);
        }
        return;
      }
      webLastTapRef.current = { y: clientY, time: now };
      const container = event.currentTarget;
      cancelPendingWebClick();
      webClickTimerRef.current = window.setTimeout(() => {
        webClickTimerRef.current = null;
        webLastTapRef.current = null;
        placeCutAtClientY(clientY, container);
      }, 240);
      return;
    }
    placeCutAtClientY(event.clientY, event.currentTarget);
  }

  function removeCutByNormalizedValue(cut: number) {
    saveToHistory();
    recordLastEditedY(cut);
    const h = session?.stitched_height || 0;
    const roundedCut = Math.round(cut);

    const currentPoints = [0, ...normalizedCuts, h];
    let l = 0;
    let r = currentPoints.length - 1;
    let cutIdx = -1;
    while (l <= r) {
      const mid = (l + r) >>> 1;
      if (currentPoints[mid] === roundedCut) {
        cutIdx = mid;
        break;
      }
      if (currentPoints[mid] < roundedCut) {
        l = mid + 1;
      } else {
        r = mid - 1;
      }
    }
    let s = 0;
    let e = h;
    if (cutIdx > 0 && cutIdx < currentPoints.length - 1) {
      s = currentPoints[cutIdx - 1];
      e = currentPoints[cutIdx + 1];
    }

    setCuts((prev) => prev.filter((value) => Math.round(value) !== roundedCut));

    // Nếu khúc gộp mới [s, e] có chiều cao >= threshold:
    // Tự động bỏ loại trừ các khúc ngắn con nằm lọt trong [s, e]
    const threshold = shortSectionThresholdRef.current;
    if (threshold > 0 && (e - s) >= threshold) {
      setExcludedRanges((prev) => {
        const newRanges: { start: number; end: number }[] = [];
        for (const r of prev) {
          const isInsideMerged = r.start >= s - 5 && r.end <= e + 5;
          const isShortRange = (r.end - r.start) < threshold;
          if (isInsideMerged && isShortRange) {
            continue;
          }
          newRanges.push(r);
        }
        return newRanges;
      });
    }
  }



  const toggleExcludedSection = useCallback((index: number) => {
    saveToHistory();
    const sec = sectionsRef.current[index];
    if (!sec) return;

    recordLastEditedY((sec.start + sec.end) / 2);

    const isCurrentlyExcluded = excludedSectionsSetRef.current.has(index);

    if (isCurrentlyExcluded) {
      // Đang bị loại trừ (do khúc ngắn hoặc trong excludedRanges) -> BỎ LOẠI TRỪ (giữ lại khúc này)
      // Ghi nhận vào manualKeptRanges để không bao giờ tự động loại bỏ lại
      setManualKeptRanges((kept) => {
        const exists = kept.some((k) => Math.abs(k.start - sec.start) <= 5 && Math.abs(k.end - sec.end) <= 5);
        if (exists) return kept;
        return [...kept, { start: sec.start, end: sec.end }];
      });
      setExcludedRanges((prev) => {
        const newRanges: { start: number; end: number }[] = [];
        for (const r of prev) {
          const overlapStart = Math.max(sec.start, r.start);
          const overlapEnd = Math.min(sec.end, r.end);
          const overlapH = Math.max(0, overlapEnd - overlapStart);
          const isOverlapping = overlapH >= sec.height * 0.5 || (sec.start >= r.start - 5 && sec.end <= r.end + 5);

          if (isOverlapping) {
            // Phần phía trước khúc cần bỏ loại trừ
            if (sec.start > r.start + 5) {
              newRanges.push({ start: r.start, end: Math.min(r.end, sec.start) });
            }
            // Phần phía sau khúc cần bỏ loại trừ
            if (r.end > sec.end + 5) {
              newRanges.push({ start: Math.max(r.start, sec.end), end: r.end });
            }
          } else {
            newRanges.push(r);
          }
        }
        return newRanges;
      });
    } else {
      // Chưa bị loại trừ -> THÊM LOẠI TRỪ khúc [sec.start, sec.end] và gộp liền kề
      // Xóa/cắt gọt triệt để sec khỏi manualKeptRanges vì người dùng chủ động chọn loại trừ
      setManualKeptRanges((kept) => {
        const newKept: { start: number; end: number }[] = [];
        for (const k of kept) {
          const os = Math.max(k.start, sec.start);
          const oe = Math.min(k.end, sec.end);
          if (oe > os) {
            if (sec.start > k.start + 5) {
              newKept.push({ start: k.start, end: Math.min(k.end, sec.start) });
            }
            if (sec.end < k.end - 5) {
              newKept.push({ start: Math.max(k.start, sec.end), end: k.end });
            }
          } else {
            newKept.push(k);
          }
        }
        return newKept;
      });
      // Gộp thật: tính mergedRanges đồng bộ rồi xóa luôn dao nội bộ trong khối gộp
      const curSecs = sectionsRef.current;
      const h = curSecs.length > 0 ? curSecs[curSecs.length - 1].end : 0;
      const combined = [...excludedRangesRef.current, { start: sec.start, end: sec.end }];
      combined.sort((a, b) => a.start - b.start);
      const mergedRanges: { start: number; end: number }[] = [];
      for (const r of combined) {
        if (mergedRanges.length === 0) {
          mergedRanges.push({ ...r });
        } else {
          const last = mergedRanges[mergedRanges.length - 1];
          if (r.start <= last.end + 5) {
            last.end = Math.max(last.end, r.end);
          } else {
            mergedRanges.push({ ...r });
          }
        }
      }
      setExcludedRanges(mergedRanges);
      if (h > 0) {
        const cleanedCuts = removeCutsInsideExcludedRanges(cutsRef.current, mergedRanges, h);
        if (cleanedCuts.length !== cutsRef.current.length) {
          setCuts(cleanedCuts);
        }
      }
    }
  }, [saveToHistory]);

  // Toggle cả cụm khúc loại kề nhau trong 1 lần (sidebar đã gộp hiển thị).
  // Nếu cả cụm đang bị loại -> bỏ loại cả đoạn [spanStart, spanEnd];
  // ngược lại -> loại cả đoạn và gộp liền kề (1 history entry duy nhất).
  const toggleExcludedGroup = useCallback((indices: number[]) => {
    if (indices.length === 0) return;
    saveToHistory();
    const secs = indices
      .map((idx) => sectionsRef.current[idx])
      .filter((s) => s !== undefined);
    if (secs.length === 0) return;
    const spanStart = secs[0].start;
    const spanEnd = secs[secs.length - 1].end;
    const spanHeight = spanEnd - spanStart;
    recordLastEditedY((spanStart + spanEnd) / 2);

    const allExcluded = indices.every((idx) => excludedSectionsSetRef.current.has(idx));
    if (allExcluded) {
      setManualKeptRanges((kept) => {
        const exists = kept.some((k) => Math.abs(k.start - spanStart) <= 5 && Math.abs(k.end - spanEnd) <= 5);
        if (exists) return kept;
        return [...kept, { start: spanStart, end: spanEnd }];
      });
      setExcludedRanges((prev) => {
        const newRanges: { start: number; end: number }[] = [];
        for (const r of prev) {
          const overlapStart = Math.max(spanStart, r.start);
          const overlapEnd = Math.min(spanEnd, r.end);
          const overlapH = Math.max(0, overlapEnd - overlapStart);
          const isOverlapping = overlapH >= spanHeight * 0.5 || (spanStart >= r.start - 5 && spanEnd <= r.end + 5);
          if (isOverlapping) {
            if (spanStart > r.start + 5) {
              newRanges.push({ start: r.start, end: Math.min(r.end, spanStart) });
            }
            if (r.end > spanEnd + 5) {
              newRanges.push({ start: Math.max(r.start, spanEnd), end: r.end });
            }
          } else {
            newRanges.push(r);
          }
        }
        return newRanges;
      });
    } else {
      setManualKeptRanges((kept) => {
        const newKept: { start: number; end: number }[] = [];
        for (const k of kept) {
          const os = Math.max(k.start, spanStart);
          const oe = Math.min(k.end, spanEnd);
          if (oe > os) {
            if (spanStart > k.start + 5) {
              newKept.push({ start: k.start, end: Math.min(k.end, spanStart) });
            }
            if (spanEnd < k.end - 5) {
              newKept.push({ start: Math.max(k.start, spanEnd), end: k.end });
            }
          } else {
            newKept.push(k);
          }
        }
        return newKept;
      });
      // Gộp thật: xóa luôn dao nội bộ trong khối gộp
      const curSecs = sectionsRef.current;
      const h = curSecs.length > 0 ? curSecs[curSecs.length - 1].end : 0;
      const combined = [...excludedRangesRef.current, { start: spanStart, end: spanEnd }];
      combined.sort((a, b) => a.start - b.start);
      const mergedRanges: { start: number; end: number }[] = [];
      for (const r of combined) {
        if (mergedRanges.length === 0) {
          mergedRanges.push({ ...r });
        } else {
          const last = mergedRanges[mergedRanges.length - 1];
          if (r.start <= last.end + 5) {
            last.end = Math.max(last.end, r.end);
          } else {
            mergedRanges.push({ ...r });
          }
        }
      }
      setExcludedRanges(mergedRanges);
      if (h > 0) {
        const cleanedCuts = removeCutsInsideExcludedRanges(cutsRef.current, mergedRanges, h);
        if (cleanedCuts.length !== cutsRef.current.length) {
          setCuts(cleanedCuts);
        }
      }
    }
  }, [saveToHistory]);

  const handleApplyThresholdToCurrentCuts = useCallback((newThreshold: number) => {
    if (!session?.stitched_height) return;
    saveToHistory();
    const clamped = Math.max(0, Math.min(3000, Math.round(newThreshold)));
    setShortSectionThreshold(clamped);
    shortSectionThresholdRef.current = clamped;
    try {
      localStorage.setItem('mk_crop_short_threshold_v2', String(clamped));
    } catch {}

    const h = session.stitched_height;
    const { cuts: nextCuts, ranges: nextRanges } = autoExcludeShortSections(
      cuts,
      excludedRanges,
      h,
      clamped,
      manualKeptRangesRef.current,
    );
    setCuts(nextCuts);
    setExcludedRanges(nextRanges);

    showToast.info(
      clamped > 0
        ? `Đã lọc: tự động đánh dấu loại bỏ các khúc < ${clamped}px.`
        : "Đã tắt bộ lọc khúc ngắn (chỉ giữ lại các khúc bạn tự loại bỏ bằng tay hoặc AI phát hiện rác)."
    );
  }, [session?.stitched_height, cuts, excludedRanges, saveToHistory]);

  useEffect(() => {
    handleApplyThresholdRef.current = handleApplyThresholdToCurrentCuts;
  }, [handleApplyThresholdToCurrentCuts]);



  const handleToggleExclude = useCallback((index: number) => {

    toggleExcludedSection(index);

  }, [toggleExcludedSection]);



  const [highlightedSection, setHighlightedSection] = useState<{ start: number; end: number; key: number } | null>(null);

  const handleJumpToLastEdit = useCallback(() => {
    const el = previewScrollRef.current;
    const y = lastEditedYRef.current;
    if (!el || y === null || y <= 0) {
      showToast.info("Chưa có vị trí sửa nào trong phiên này.");
      return;
    }
    const targetTop = Math.max(0, y * (previewScaleRef.current || 1) - el.clientHeight / 3);
    el.scrollTo({ top: targetTop, behavior: "smooth" });
  }, []);

  const handleScrollToSection = useCallback((sectionStart: number, sectionEnd: number) => {
    const el = previewScrollRef.current;
    if (el) {
      const scale = previewScaleRef.current || 1;
      el.scrollTo({ top: Math.max(0, sectionStart * scale - 40), behavior: 'smooth' });
    }
    // Kích hoạt hiệu ứng sáng lên (glow pulse)
    setHighlightedSection({ start: sectionStart, end: sectionEnd, key: Date.now() });
  }, []);



  const toggleSectionAtClientY = useCallback(
    (clientY: number, target: HTMLElement) => {
      if (!session) return;
      const container = (target.closest(".download-crop-preview") || target) as HTMLElement;
      const rect = container.getBoundingClientRect();
      const y = Math.max(0, Math.min(session.stitched_height, (clientY - rect.top) / previewScale));
      const curSecs = sectionsRef.current;
      let hit: (typeof curSecs)[0] | undefined;
      let sLo = 0, sHi = curSecs.length - 1;
      while (sLo <= sHi) {
        const mid = (sLo + sHi) >>> 1;
        const sec = curSecs[mid];
        if (y < sec.start) {
          sHi = mid - 1;
        } else if (y >= sec.end) {
          sLo = mid + 1;
        } else {
          hit = sec;
          break;
        }
      }
      if (!hit && curSecs.length > 0) {
        const last = curSecs[curSecs.length - 1];
        if (y >= last.start && y <= last.end) {
          hit = last;
        }
      }
      if (hit) {
        toggleExcludedSection(hit.index);
      }
    },
    [session, previewScale, toggleExcludedSection],
  );

  /** Chuột phải một lần trên ảnh hoặc trên thanh cắt (chế độ Cắt): bật/tắt loại khúc chứa điểm bấm — không xóa dao cắt. */
  const handlePreviewContextMenu = useCallback(
    (event: MouseEvent<HTMLDivElement>) => {
      if (!session) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      toggleSectionAtClientY(event.clientY, event.currentTarget);
    },
    [session, toggleSectionAtClientY],
  );

  const handleWebTouchStart = useCallback(
    (event: TouchEvent<HTMLDivElement>) => {
      if (!remoteWeb || !session || event.touches.length !== 1) {
        cancelWebLongPress();
        return;
      }
      const touch = event.touches[0];
      const target = event.currentTarget;
      const startX = touch.clientX;
      const startY = touch.clientY;
      cancelWebLongPress();
      webTouchStartRef.current = { x: startX, y: startY };
      webLongPressTimerRef.current = window.setTimeout(() => {
        webLongPressTimerRef.current = null;
        webTouchStartRef.current = null;
        cancelPendingWebClick();
        webLastTapRef.current = null;
        const now = Date.now();
        webSuppressClickUntilRef.current = now + 700;
        if (now - webLastToggleRef.current > 180) {
          webLastToggleRef.current = now;
          navigator.vibrate?.(18);
          toggleSectionAtClientY(startY, target);
        }
      }, 450);
    },
    [remoteWeb, session, cancelWebLongPress, cancelPendingWebClick, toggleSectionAtClientY],
  );

  const handleWebTouchMove = useCallback(
    (event: TouchEvent<HTMLDivElement>) => {
      const start = webTouchStartRef.current;
      if (!start || event.touches.length !== 1) {
        cancelWebLongPress();
        return;
      }
      const touch = event.touches[0];
      if (Math.hypot(touch.clientX - start.x, touch.clientY - start.y) > 10) {
        cancelWebLongPress();
      }
    },
    [cancelWebLongPress],
  );

  const handlePreviewDoubleClick = useCallback(
    (event: MouseEvent<HTMLDivElement>) => {
      if (!remoteWeb) return;
      event.preventDefault();
      event.stopPropagation();
      cancelPendingWebClick();
      webLastTapRef.current = null;
      const now = Date.now();
      if (now - webLastToggleRef.current > 180) {
        webLastToggleRef.current = now;
        handlePreviewContextMenu(event);
      }
    },
    [remoteWeb, cancelPendingWebClick, handlePreviewContextMenu],
  );

  const canFinalize =

    finalizeMode === "save_only"

      ? Boolean(saveDir.trim())

      : finalizeMode === "create_project"

        ? Boolean(saveDir.trim() && projectName.trim())

        : Boolean(projectPath.trim());



  const showSpinner = busyState === "session" && (!session || !session.downloaded_files?.length);

  const spinnerLabel = sessionId ? "Đang tải phiên..." : "Đang nhập ảnh từ thư mục...";

  const showImportGate = (!session || !session.downloaded_files?.length) && !sessionId && busyState === "idle";

  const isStandalone = presentation === "standalone";
  const [cropWebLink, setCropWebLink] = useState("");
  const [cropWebBusy, setCropWebBusy] = useState(false);
  const cropWebSessionId = session?.session_id;
  const cropWebRevision = session?.input_revision;

  useEffect(() => {
    if (!remoteWeb) return;
    const update = () => {
      const w = previewScrollRef.current?.clientWidth || window.innerWidth - 44;
      setRemoteContainerW(Math.max(220, w - 8));
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [remoteWeb, session?.session_id]);

  useEffect(() => {
    if (!isStandalone || remoteWeb) return;
    setCropWebLink("");
    return () => { void tauriApi.stopCropWeb().catch(() => undefined); };
  }, [isStandalone, remoteWeb, cropWebSessionId, cropWebRevision]);

  async function toggleCropWeb() {
    if (cropWebBusy) return;
    setCropWebBusy(true);
    try {
      if (cropWebLink) {
        await tauriApi.stopCropWeb();
        setCropWebLink("");
      } else if (cropWebSessionId && cropWebRevision) {
        setCropWebLink(await tauriApi.startCropWeb(cropWebSessionId, cropWebRevision));
      }
    } catch (error) {
      showToast.error(error instanceof Error ? error.message : String(error));
    } finally {
      setCropWebBusy(false);
    }
  }

  /** Popup chọn thư mục chỉ dùng trong modal (trình duyệt / fallback); cửa cắt riêng nhận phiên từ cửa chính trước. */

  const showImportFolderPopup = showImportGate && !isStandalone;



  useDialogA11y({

    open: isStandalone ? true : !showImportGate,

    onClose: requestClose,

    containerRef: dialogPanelRef,

    canClose: canCloseViaEscape,

  });



  return (

    <>

    <div

      className={isStandalone ? "crop-tool-standalone-root" : "modal-overlay"}

      role={isStandalone ? undefined : "presentation"}

      onClick={isStandalone ? undefined : requestClose}

    >

      <div

        ref={dialogPanelRef}

        role="dialog"

        aria-modal="true"

        aria-labelledby="crop-modal-title"

        className={`modal-content modern-popup download-crop-modal download-crop-modal--wide download-crop-modal--image-first${

          isStandalone ? " download-crop-modal--standalone-window" : ""

        }`}

        onClick={(event) => event.stopPropagation()}

      >

        <div className={`download-crop-shell download-crop-shell--crop download-crop-shell--dense${remoteWeb ? " crop-web-mobile" : ""}`}>

          <div className="download-crop-header download-crop-header--toolbar modal-header">
            <h2 id="crop-modal-title">Cắt ảnh · v{APP_VERSION}</h2>
            <button
              type="button"
              className="close-btn modal-close close-btn--compact"
              onClick={requestClose}
              aria-label="Đóng"
            >
              <X size={iconSize.md} weight={iconWeight.regular} />
            </button>
          </div>
          {isStandalone && !remoteWeb && session && (
            <div className="no-drag crop-threshold-row">
              <button
                type="button"
                className="crop-threshold-btn"
                disabled={cropWebBusy || (!cropWebLink && (!cropWebRevision || busyState !== "idle" || !session.downloaded_files.length || session.files_stale))}
                title="Chia sẻ giao diện Crop Tool của phiên này qua Cloudflare trong tối đa 2 giờ. Ai có link đều truy cập được."
                onClick={() => void toggleCropWeb()}
              >
                {cropWebBusy ? "Đang xử lý…" : cropWebLink ? "Tắt web" : "Start Web"}
              </button>
              {cropWebLink && (
                <>
                  <input aria-label="Link xem Crop Tool" value={cropWebLink} readOnly onFocus={(e) => e.currentTarget.select()} />
                  <button type="button" className="crop-threshold-btn" onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(cropWebLink);
                      showToast.success("Đã chép link Crop Tool.");
                    } catch {
                      showToast.info("Chọn ô link rồi nhấn Ctrl+C để chép.");
                    }
                  }}>Chép link</button>
                  <span>Trên web: click 1 lần đặt dao, đúp chuột/chạm = vùng bỏ (tối đa 2 giờ).</span>
                </>
              )}
              <span style={{ marginLeft: "auto", fontSize: "11px", color: "var(--text-tertiary)", fontFamily: "monospace" }}>
                v{APP_VERSION}
              </span>
            </div>
          )}
          {step === "crop" && session && !remoteWeb && (
            <div
              className="no-drag crop-threshold-row"
              title="Tự động loại bỏ các khúc ngắn hơn số px này (nhập 0 để tắt)."
            >
              <span>Loại khúc &lt;</span>
              <input
                type="number"
                className="crop-threshold-input"
                value={shortSectionThreshold}
                onChange={(e) => updateShortSectionThreshold(Number(e.target.value) || 0)}
                onBlur={() => handleApplyThresholdToCurrentCuts(shortSectionThreshold)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleApplyThresholdToCurrentCuts(shortSectionThreshold);
                }}
                min="0"
                max="3000"
                step="50"
              />
              <span>px</span>
              <button
                type="button"
                className="crop-threshold-btn"
                onClick={() => handleApplyThresholdToCurrentCuts(shortSectionThreshold)}
                title="Lọc lại các khúc cắt theo ngưỡng này"
              >
                Lọc
              </button>
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "6px",
                  fontSize: "12px",
                  color: autoRemoveWatermark ? "var(--text-primary)" : "var(--text-muted)",
                  cursor: "pointer",
                  marginLeft: "16px",
                  padding: "2px 8px",
                  borderRadius: "4px",
                  background: autoRemoveWatermark ? "rgba(249, 115, 22, 0.12)" : "rgba(255, 255, 255, 0.04)",
                  border: `1px solid ${autoRemoveWatermark ? "rgba(249, 115, 22, 0.4)" : "var(--border-subtle, rgba(255,255,255,0.08))"}`,
                  userSelect: "none",
                }}
                title="Tự động quét vùng logo/quảng cáo khi nạp ảnh; khung hiện trên preview, chỉ xoá khi Lưu/Xuất"
              >
                <input
                  type="checkbox"
                  checked={autoRemoveWatermark}
                  onChange={(e) => updateAutoRemoveWatermark(e.target.checked)}
                  style={{ cursor: "pointer", accentColor: "var(--accent, #f97316)" }}
                />
                <span style={{ fontWeight: autoRemoveWatermark ? 600 : 400 }}>Đánh dấu logo ngầm</span>
                {cleanWatermarkBusy && (
                  <span style={{ fontSize: "11px", color: "var(--accent, #f97316)", display: "inline-flex", alignItems: "center", gap: "4px" }}>
                    <span className="crop-ai-spinner crop-ai-inline-spinner" style={{ width: "10px", height: "10px" }} />
                    {watermarkProgress ? `${watermarkProgress.percent}%` : "đang chạy"}
                  </span>
                )}
                {pendingWatermarkCount > 0 && !cleanWatermarkBusy && (
                  <span
                    style={{ fontSize: "11px", color: "var(--success, #22c55e)", fontWeight: 500, cursor: "pointer", textDecoration: "underline" }}
                    title="Bấm vào để quét tiếp phần chưa xong; vùng nào không đúng thì bấm × để bỏ qua."
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      runDetectWatermarks(false, false);
                    }}
                  >
                    ✓ {pendingWatermarkCount} vùng chờ xoá (Quét tiếp)
                  </span>
                )}
              </label>
              <button
                type="button"
                className="crop-threshold-btn"
                disabled={cleanWatermarkBusy}
                title="Quét lại toàn bộ thư mục. Kết quả cũ được giữ nguyên cho tới khi quét xong; nếu gián đoạn vẫn quét tiếp được."
                onClick={() => runDetectWatermarks(false, true, false)}
              >
                Quét lại (thay thế)
              </button>
              <button
                type="button"
                className="crop-threshold-btn"
                disabled={cleanWatermarkBusy}
                title="Quét lại toàn bộ nhưng GIỮ các box cũ, chỉ thêm vùng mới. Các vùng đã bấm × vẫn giữ nguyên."
                onClick={() => runDetectWatermarks(false, true, true)}
              >
                Quét & giữ cũ
              </button>
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "6px",
                  fontSize: "12px",
                  color: aiVerifyWatermark ? "var(--text-primary)" : "var(--text-muted)",
                  cursor: "pointer",
                  marginLeft: "12px",
                  padding: "2px 8px",
                  borderRadius: "4px",
                  background: aiVerifyWatermark ? "rgba(59, 130, 246, 0.12)" : "rgba(255, 255, 255, 0.04)",
                  border: `1px solid ${aiVerifyWatermark ? "rgba(59, 130, 246, 0.4)" : "var(--border-subtle, rgba(255,255,255,0.08))"}`,
                  userSelect: "none",
                }}
                title="AI kiểm tra box OCR và quét tìm logo/chữ credit bị OCR bỏ sót khi OCR yếu hoặc chữ xếp dọc. Ảnh chỉ được gửi lên model Vision đã cấu hình; box AI tìm thấy vẫn cần bạn duyệt, chưa tự xóa. Có thể phát sinh thêm thời gian/chi phí API."
              >
                <input
                  type="checkbox"
                  checked={aiVerifyWatermark}
                  onChange={(e) => updateAiVerifyWatermark(e.target.checked)}
                  style={{ cursor: "pointer", accentColor: "#3b82f6" }}
                />
                <span style={{ fontWeight: aiVerifyWatermark ? 600 : 400 }}>AI xác nhận + tìm vùng OCR bỏ sót</span>
              </label>
            </div>
          )}



          {launchOrigin === "editor" ? (

            <div className="download-crop-origin-chip" role="status">

              <span className="download-crop-origin-chip__dot" aria-hidden />

              <span>Phiên cắt thuộc project hiện tại</span>

            </div>

          ) : null}



          {error ? <div className="download-crop-banner error">{error}</div> : null}

          {successMessage ? (

            <div className="download-crop-banner success">

              <strong>{successMessage}</strong>

              {finalizeResultPath ? <span>{formatPath(finalizeResultPath)}</span> : null}

            </div>

          ) : null}



          {/* Loading tiến trình quét nạp ảnh từ thư mục */}
          {loadProgress && (!session || !session.downloaded_files?.length) ? (
            <div className="download-crop-no-session-card" style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", height: "100%", padding: "40px", textAlign: "center", gap: "16px" }}>
              <Spinner size={32} />
              <h3 style={{ margin: 0, fontSize: "16px", color: "var(--text-primary)" }}>{loadProgress.message}</h3>
              <div style={{ width: "320px", height: "8px", background: "rgba(255,255,255,0.1)", borderRadius: "4px", overflow: "hidden" }}>
                <div style={{ width: `${loadProgress.percent}%`, height: "100%", background: "var(--accent, #f97316)", transition: "width 0.2s ease" }} />
              </div>
              <span style={{ fontSize: "12px", color: "var(--text-muted)" }}>{loadProgress.current} / {loadProgress.total} ảnh ({loadProgress.percent}%)</span>
            </div>
          ) : ((!session || !session.downloaded_files?.length) && (loadError || showImportGate)) ? (
            <div className="download-crop-no-session-card" style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", height: "100%", padding: "40px", textAlign: "center", gap: "16px" }}>
              <div style={{ fontSize: "36px" }}>✂️</div>
              <h3 style={{ margin: 0, fontSize: "18px", color: "var(--text-primary)" }}>Bắt đầu phiên cắt ảnh mới</h3>
              <p style={{ margin: 0, fontSize: "13px", color: "var(--text-secondary)", maxWidth: "420px" }}>
                Chọn một thư mục chứa các file ảnh (JPG, PNG, WEBP) trên máy tính để ghép dọc và tạo đường cắt tự động.
              </p>
              {/* Trước đây loadError bị nuốt — user chỉ thấy text generic thay vì lỗi thật */}
              {loadError ? (
                <div className="download-crop-banner error" role="alert" style={{ maxWidth: "480px" }}>{loadError}</div>
              ) : null}
              <Button
                variant="primary"
                onClick={() => void handleImportFromFolder()}
                disabled={busyState !== "idle"}
                style={{ marginTop: "8px", padding: "10px 24px", fontSize: "14px" }}
              >
                {busyState !== "idle" ? "Đang xử lý…" : "Chọn thư mục ảnh…"}
              </Button>
            </div>
          ) : null}



          {showSpinner ? <div className="download-crop-banner">{spinnerLabel}</div> : null}



          {showImportGate && isStandalone ? (

            <div className="download-crop-banner download-crop-standalone-no-session">

              <p className="download-crop-standalone-no-session-text">

                Chưa có phiên làm việc. Hãy chọn thư mục ảnh để bắt đầu cắt ngay trong cửa sổ này.

              </p>

              {loadError ? (
                <div className="download-crop-banner error" role="alert">{loadError}</div>
              ) : null}

              <div className="download-crop-standalone-actions">

                <button type="button" className="download-crop-primary" onClick={() => void handleImportFromFolder()} disabled={busyState !== "idle"}>

                  Chọn thư mục ảnh

                </button>

                <button type="button" className="download-crop-ghost" onClick={() => window.close()}>

                  Đóng cửa sổ

                </button>

              </div>

            </div>

          ) : null}



          {watermarkProgress && session ? (
            <div style={{ padding: "6px 16px", background: "rgba(249, 115, 22, 0.15)", borderBottom: "1px solid rgba(249, 115, 22, 0.4)", display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: "12px", color: "var(--text-primary)" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                <span className="crop-ai-spinner crop-ai-inline-spinner" />
                <span>Đang quét và xóa logo watermark ngầm ({watermarkProgress.completed}/{watermarkProgress.total} ảnh - {watermarkProgress.percent}%)</span>
              </div>
              <span style={{ color: "var(--accent, #f97316)", fontWeight: "bold" }}>Bạn vẫn có thể xem và chỉnh đường cắt bình thường</span>
            </div>
          ) : null}

          {session?.files_stale ? (
            <div className="download-crop-banner error" role="alert" style={{ margin: "8px 12px" }}>
              Thư mục ảnh đã thay đổi: {session.disk_file_count ?? "?"} ảnh trên đĩa nhưng phiên đang giữ {session.downloaded_files.length} ảnh. Ảnh bị xoá/đổi tên sẽ hiện lỗi và cuts không còn đúng. Hãy đóng cửa sổ và nạp lại thư mục trước khi cắt.
            </div>
          ) : null}

          {step === "crop" && session && (session.downloaded_files?.length ?? 0) > 0 ? (

            <div className="download-crop-content download-crop-content--crop download-crop-content--fill">

              {/* Toolbar dọc bên trái mới */}

              <aside className="crop-left-toolbar">
                {remoteWeb && (
                  <>
                    <button
                      type="button"
                      className={`crop-left-toolbar-btn ${remoteToolsOpen ? "is-active" : ""}`}
                      onClick={() => setRemoteToolsOpen((open) => !open)}
                      title="Lọc khúc"
                      aria-label="Lọc khúc"
                      aria-expanded={remoteToolsOpen}
                    >
                      <SlidersHorizontal size={18} weight={iconWeight.regular} />
                    </button>
                    <div className="crop-left-toolbar-divider" />
                  </>
                )}

                <button

                  type="button"

                  className="crop-left-toolbar-btn"

                  onClick={() => applyZoomWithAnchor((z) => z + PREVIEW_ZOOM_STEP)}

                  title="Phóng to (Ctrl+cuộn)"

                  aria-label="Phóng to"

                >

                  <Plus size={18} weight={iconWeight.regular} />

                </button>

                <span className="crop-left-toolbar-readout" style={{ fontSize: '10px', color: 'var(--text-muted)', fontWeight: 'bold' }}>

                  {remoteWeb
                    ? `${Math.round((previewZoom / PREVIEW_ZOOM_DEFAULT) * 100)}%`
                    : `${Math.round(previewZoom * 100)}%`}

                </span>

                <button

                  type="button"

                  className="crop-left-toolbar-btn"

                  onClick={() => applyZoomWithAnchor((z) => z - PREVIEW_ZOOM_STEP)}

                  title="Thu nhỏ (Ctrl+cuộn)"

                  aria-label="Thu nhỏ"

                >

                  <Minus size={18} weight={iconWeight.regular} />

                </button>

                

                <button
                  type="button"
                  className={`crop-left-toolbar-btn ${autoScrollEnabled ? "is-active" : ""}`}
                  onClick={() => setAutoScrollEnabled((enabled) => !enabled)}
                  title={`Tự cuộn [Ctrl]. Đang: ${autoScrollEnabled ? "BẬT" : "TẮT"} (${autoScrollSpeed} px/s)`}
                  aria-label="Tự cuộn"
                >
                  ⇣
                </button>

                <button
                  type="button"
                  className="crop-left-toolbar-btn crop-left-toolbar-speed-btn"
                  onClick={() => {
                    const speeds = [40, 80, 120, 180, 250];
                    const next = speeds.find((s) => s > autoScrollSpeed) ?? speeds[0];
                    setAutoScrollSpeed(next);
                  }}
                  title={`Tốc độ cuộn: ${autoScrollSpeed} px/s (Nhấp để chuyển: 40 → 80 → 120 → 180 → 250)`}
                  aria-label="Tốc độ cuộn"
                >
                  <span style={{ fontSize: '9px', fontWeight: 'bold', fontFamily: 'monospace' }}>{autoScrollSpeed}</span>
                </button>

                <button
                  type="button"
                  className="crop-left-toolbar-btn"
                  onClick={handleJumpToLastEdit}
                  disabled={!hasLastEditedY}
                  title="Chuyển đến vị trí sửa cuối"
                  aria-label="Về chỗ sửa cuối"
                >
                  <Crosshair size={18} weight={iconWeight.regular} />
                </button>

                

                <div className="crop-left-toolbar-divider" />

                

                <button

                  type="button"

                  className="crop-left-toolbar-btn"

                  onClick={handleUndo}

                  disabled={!canUndo()}

                  title="Hoàn tác (Ctrl+Z)"

                  aria-label="Hoàn tác"

                >

                  <ArrowCounterClockwise weight={iconWeight.regular} size={18} />

                </button>

                <button

                  type="button"

                  className="crop-left-toolbar-btn"

                  onClick={handleRedo}

                  disabled={!canRedo()}

                  title="Làm lại (Ctrl+Y)"

                  aria-label="Làm lại"

                >

                  <ArrowClockwise weight={iconWeight.regular} size={18} />

                </button>

                

                <div className="crop-left-toolbar-divider" />

                

                <button

                  type="button"

                  className="crop-left-toolbar-btn"

                  onClick={() => { saveToHistory(); setCuts([]); }}

                  title="Xóa hết đường cắt"

                  aria-label="Bỏ cắt"

                >

                  <Scissors weight={iconWeight.regular} size={18} />

                </button>

                <button
                  type="button"
                  className="crop-left-toolbar-btn"
                  onClick={() => void handleSuggestHeuristic()}
                  disabled={busyState !== 'idle'}
                  title="Tự động phân khung (Thuật toán quét rãnh thông minh)"
                  aria-label="Tự động phân khung"
                >
                  {busyState === 'suggest' ? <span className="crop-ai-spinner crop-ai-inline-spinner" /> : <Sparkle weight={iconWeight.regular} size={18} />}
                </button>

                <div className="crop-left-toolbar-divider" />

                {!remoteWeb && (
                  <button
                    type="button"
                    className="crop-left-toolbar-btn btn-export"

                    onClick={() => void handleSaveCrop()}

                    disabled={busyState !== 'idle' || Boolean(session?.files_stale)}

                    title={session?.files_stale ? "Thư mục ảnh đã thay đổi — nạp lại thư mục trước khi xuất" : "Lưu & xuất [Ctrl+S]"}

                    aria-busy={busyState === 'crop' || undefined}

                  >

                    {busyState === 'crop' ? <Spinner size={16} /> : <Check weight={iconWeight.regular} size={18} />}

                  </button>
                )}

              </aside>



              <div className="download-crop-canvas-panel download-crop-crop-focus download-crop-canvas-panel--flush" style={{ position: 'relative' }}>
                {remoteWeb && remoteToolsOpen && (
                  <div className="crop-web-tools-popover" role="dialog" aria-label="Công cụ lọc khúc">
                    <div className="crop-web-tools-popover__row">
                      <span>Loại khúc &lt;</span>
                      <input
                        type="number"
                        className="crop-threshold-input"
                        value={shortSectionThreshold}
                        onChange={(e) => updateShortSectionThreshold(Number(e.target.value) || 0)}
                        onBlur={() => handleApplyThresholdToCurrentCuts(shortSectionThreshold)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") handleApplyThresholdToCurrentCuts(shortSectionThreshold);
                        }}
                        min="0"
                        max="3000"
                        step="50"
                      />
                      <span>px</span>
                      <button
                        type="button"
                        className="crop-threshold-btn"
                        onClick={() => handleApplyThresholdToCurrentCuts(shortSectionThreshold)}
                      >
                        Lọc
                      </button>
                      <button
                        type="button"
                        className="crop-threshold-btn"
                        onClick={() => setRemoteToolsOpen(false)}
                        aria-label="Đóng"
                        style={{ marginLeft: "auto" }}
                      >
                        <X size={14} weight={iconWeight.regular} />
                      </button>
                    </div>
                    <p className="crop-web-tools-popover__hint">
                      Chạm 1 lần đặt dao · Đúp chạm hoặc nhấn giữ vùng bỏ · Chạm dao để xóa
                    </p>
                  </div>
                )}



                <div
                  ref={previewScrollRef}
                  onScroll={handlePreviewScroll}
                  className="download-crop-preview-scroll download-crop-preview--crop"
                  title="Ctrl + cuộn: thu phóng."
                >
                  <div
                    className="download-crop-preview"
                    style={{
                      width: `${layoutCanvasW * previewScale}px`,
                      height: `${session.stitched_height * previewScale}px`,
                      pointerEvents: busyState === "suggest" ? "none" : "auto",
                      touchAction: remoteWeb ? "manipulation" : undefined,
                    }}
                    onClick={handlePreviewClick}
                    onDoubleClick={handlePreviewDoubleClick}
                    onContextMenu={handlePreviewContextMenu}
                    onTouchStart={remoteWeb ? handleWebTouchStart : undefined}
                    onTouchMove={remoteWeb ? handleWebTouchMove : undefined}
                    onTouchEnd={remoteWeb ? cancelWebLongPress : undefined}
                    onTouchCancel={remoteWeb ? cancelWebLongPress : undefined}
                    role="application"
                    aria-label={
                      remoteWeb
                        ? "Ảnh ghép: click/chạm 1 lần thêm đường cắt; đúp chuột/chạm hoặc chuột phải bật/tắt vùng bỏ"
                        : "Ảnh ghép: trái thêm đường cắt; phải trên đường cam xóa đường; phải trên ảnh loại khúc"
                    }
                  >
                    {/* Layer 1: Preview Images (Virtualization: chỉ decode & fetch các ảnh trong viewport) */}
                    <div style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}>
                      {visibleFileLayouts.map((file) => {
                        return (
                          <CropPreviewImage
                            key={`${file.index}-${file.name}-${cacheBustKey}`}
                            assetUrl={file.asset_url}
                            name={file.name}
                            index={file.index}
                            top={file.top}
                            width={file.width}
                            height={file.height}
                            scale={previewScale}
                            canvasW={layoutCanvasW}
                            cacheBust={cacheBustKey}
                            isVisible={true}
                            marks={watermarkMarksByFile.get(file.path) || EMPTY_PREVIEW_MARKS}
                          />
                        );
                      })}
                    </div>

                    {/* Layer 2: Cut Lines (Virtualization) — ẩn dao nằm lọt trong cụm LOẠI đã gộp */}
                    <div style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}>
                      {cutBands.map(({ cut, left, width }) => {
                        const hitTop = cut * previewScale - 7;
                        const leftPx = left * previewScale;
                        const widthPx = width * previewScale;
                        return (
                          <div
                            key={`cut-${cut}`}
                            className="download-crop-cut-line"
                            style={{
                              top: `${hitTop}px`,
                              left: `${leftPx}px`,
                              width: `${widthPx}px`,
                              right: "auto",
                              pointerEvents: "auto",
                            }}
                            role="separator"
                            aria-label={`Đường cắt ${cut}px. Chuột trái hoặc bấm X để xóa dao. Chuột phải bật/tắt loại khúc.`}
                            title="Chuột trái hoặc bấm nút X bên phải để xóa dao cắt này. Chuột phải để bật/tắt loại khúc."
                            onClick={(event) => {
                              event.stopPropagation();
                              cancelPendingWebClick();
                              if (remoteWeb && Date.now() < webSuppressClickUntilRef.current) return;
                              removeCutByNormalizedValue(cut);
                            }}
                            onDoubleClick={(event) => {
                              if (!remoteWeb) return;
                              handlePreviewDoubleClick(event);
                            }}
                            onTouchStart={remoteWeb ? (e) => { e.stopPropagation(); handleWebTouchStart(e); } : undefined}
                            onTouchMove={remoteWeb ? handleWebTouchMove : undefined}
                            onTouchEnd={remoteWeb ? cancelWebLongPress : undefined}
                            onTouchCancel={remoteWeb ? cancelWebLongPress : undefined}
                            onContextMenu={(event) => {
                              // Chú ý: Chuột phải không xóa dao, mà luôn bật/tắt vùng loại!
                              handlePreviewContextMenu(event);
                            }}
                          >
                            <span className="download-crop-cut-line-bar" aria-hidden />
                            <button
                              type="button"
                              className="download-crop-cut-line-btn-delete"
                              onClick={(e) => {
                                e.stopPropagation();
                                removeCutByNormalizedValue(cut);
                              }}
                              title="Xóa đường cắt này"
                              aria-label="Xóa"
                            >
                              <X weight={iconWeight.regular} size={13} />
                            </button>
                          </div>
                        );
                      })}
                    </div>

                    {/* Layer 2.5: Active Highlight Flash Overlay */}
                    {highlightedSection && (
                      <div
                        key={`highlight-${highlightedSection.key}`}
                        className="download-crop-highlight-flash"
                        style={{
                          position: "absolute",
                          top: `${highlightedSection.start * previewScale}px`,
                          left: 0,
                          width: "100%",
                          height: `${(highlightedSection.end - highlightedSection.start) * previewScale}px`,
                          pointerEvents: "none",
                          zIndex: 5,
                        }}
                      />
                    )}

                    {/* Layer 2.7: Kept Section Badges (Số thứ tự & tên file xuất: #1 · frame_0001.jpg) */}
                    <div style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}>
                      {keptSectionBadges.map((badge) => {
                        const topPx = badge.top * previewScale + 8;
                        const heightPx = badge.height * previewScale;
                        if (topPx < scrollViewport.top - 200 || topPx > scrollViewport.bottom + 200) {
                          return null;
                        }
                        if (heightPx < 22) {
                          return null;
                        }
                        return (
                          <div
                            key={`kept-badge-${badge.index}`}
                            className="download-crop-kept-badge"
                            style={{
                              top: `${topPx}px`,
                            }}
                            title={`Khúc lấy #${badge.exportIndex} — Tên file khi xuất: ${badge.filename}`}
                          >
                            <span className="download-crop-kept-badge-order">#{badge.exportIndex}</span>
                            <span className="download-crop-kept-badge-sep">·</span>
                            <span className="download-crop-kept-badge-name">{badge.filename}</span>
                          </div>
                        );
                      })}
                    </div>

                    {/* Layer 3: Excluded Overlays (Virtualization) — 1 khối LOẠI duy nhất cho mỗi range đã gộp */}
                    <div style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}>
                      {excludedOverlays.map((band) => {
                        const overlayTop = band.top * previewScale;
                        const overlayBottom = overlayTop + band.height * previewScale;
                        const visibleTop = Math.max(overlayTop, scrollViewport.top);
                        const visibleBottom = Math.min(overlayBottom, scrollViewport.bottom);
                        const markSize = Math.min(64, band.width * previewScale * 0.6, visibleBottom - visibleTop - 4);
                        if (overlayBottom < scrollViewport.top - 600 || overlayTop > scrollViewport.bottom + 600) {
                          return null;
                        }
                        return (
                          <div
                            key={`excluded-${band.spanKey}-${band.bandIndex}`}
                            className="download-crop-excluded-overlay"
                            style={{
                              top: `${overlayTop}px`,
                              left: `${band.left * previewScale}px`,
                              width: `${band.width * previewScale}px`,
                              height: `${band.height * previewScale}px`,
                              right: "auto",
                            }}
                            aria-hidden="true"
                          >
                            {markSize > 0 && (
                              <X
                                className="download-crop-excluded-mark"
                                weight="bold"
                                size={markSize}
                                style={{ top: `${(visibleTop + visibleBottom) / 2 - overlayTop}px` }}
                              />
                            )}
                          </div>
                        );
                      })}
                    </div>

                  </div>

                </div>

              </div>

              {!remoteWeb && (
                <aside className="crop-right-panel">
                {suggestProgress && busyState === "suggest" && (
                  <div className="crop-suggest-progress-bar" style={{ padding: "8px 12px", borderBottom: "1px solid var(--color-border)", display: "flex", flexDirection: "column", gap: "6px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: "12px", color: "var(--color-text-dim)" }}>
                      <span>{suggestProgress.message}</span>
                      <span>{suggestProgress.current}/{suggestProgress.total}</span>
                    </div>
                    <div style={{ width: "100%", height: "6px", background: "var(--color-border)", borderRadius: "3px", overflow: "hidden" }}>
                      <div style={{ width: `${(suggestProgress.current / Math.max(1, suggestProgress.total)) * 100}%`, height: "100%", background: "var(--color-primary)", transition: "width 0.2s ease" }} />
                    </div>
                  </div>
                )}

                <CropSectionSidebar
                  sections={deferredSections}
                  excludedSections={deferredExcludedSections}
                  exportMap={sectionExportMap}
                  aiReasons={aiReasons}
                  aiExcludedIndices={aiExcludedIndices}
                  isLoadingHeuristic={busyState === "suggest"}
                  onToggleExclude={handleToggleExclude}
                  onToggleExcludeGroup={toggleExcludedGroup}
                  onScrollToSection={handleScrollToSection}
                  shortSectionThreshold={shortSectionThreshold}
                  remoteWeb={remoteWeb}
                />

                <div className="crop-right-controls">
                  <div style={{ display: "flex", flexDirection: "column", gap: "4px", width: "100%" }}>
                    <span style={{ fontSize: "11px", fontWeight: "600", color: "var(--text-secondary)" }}>
                      {launchOrigin === "editor" && session.has_open_project ? "Thư mục xuất ảnh (đồng bộ vào dự án):" : "Thư mục xuất ảnh:"}
                    </span>
                    <div style={{ display: "flex", alignItems: "center", gap: "4px" }}>
                      <div
                        title={saveDir || "Chưa chọn (sẽ hỏi khi bấm Lưu & xuất)"}
                        style={{
                          flex: 1,
                          fontSize: "11px",
                          padding: "4px 6px",
                          background: "var(--bg-card)",
                          border: "1px solid var(--border-default)",
                          borderRadius: "var(--radius-sm)",
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                          color: saveDir ? "var(--text-primary)" : "var(--text-tertiary)",
                        }}
                      >
                        {saveDir ? formatPath(saveDir) : "Chưa chọn (sẽ hỏi khi bấm Lưu & xuất)"}
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleBrowseDirectory("save")}
                        title="Đổi thư mục xuất ảnh"
                        style={{
                          padding: "4px 8px",
                          fontSize: "11px",
                          background: "var(--bg-card)",
                          border: "1px solid var(--border-default)",
                          borderRadius: "var(--radius-sm)",
                          color: "var(--text-primary)",
                          cursor: "pointer",
                          display: "inline-flex",
                          alignItems: "center",
                          gap: "4px",
                          whiteSpace: "nowrap",
                        }}
                      >
                        <FolderOpen size={14} />
                        Đổi
                      </button>
                    </div>
                  </div>
                </div>





              </aside>
              )}
            </div>
          ) : null}

        </div>
      </div>
    </div>

    {busyState === "crop" || busyState === "suggest" ? (
      <Modal
        open
        onClose={() => void handleCancelCropOperation()}
        closeOnBackdropClick={false}
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="crop-busy-title"
      >
        <div className="modal-header">
          <h2 id="crop-busy-title">
            {busyState === "suggest"
              ? (suggestProgress?.message || "Đang phân tích gợi ý...")
              : cleanWatermarkBusy
                ? "Đang làm sạch logo trên ảnh gốc..."
                : sliceProgress
                  ? `Đang cắt khung tranh: ${sliceProgress.current}/${sliceProgress.total} (${sliceProgress.percent}%)`
                  : "Đang lưu & xuất khung tranh..."}
          </h2>
        </div>
        <div className="modal-body">
          <div className="crop-busy-badge">
            <Spinner size={32} />
          </div>
          <p className="crop-busy-sub">
            {busyState === "suggest"
              ? (suggestProgress?.message || `Đang phân tích khung hình ${suggestProgress?.current || 0}/${suggestProgress?.total || 0}...`)
              : cleanWatermarkBusy
                ? (watermarkProgress ? `Đang xử lý ${watermarkProgress.completed}/${watermarkProgress.total} trang (${watermarkProgress.percent}%)` : "Đang xử lý xóa logo...")
                : sliceProgress
                  ? (sliceProgress.message || `Đang xử lý khung ${sliceProgress.current}/${sliceProgress.total} (${sliceProgress.percent}%)`)
                  : "Hệ thống đang trích xuất các khung ảnh..."}
          </p>

          <div className="crop-busy-track">
            {cleanWatermarkBusy && watermarkProgress ? (
              <div className="crop-busy-fill" style={{ width: `${watermarkProgress.percent}%` }} />
            ) : sliceProgress ? (
              <div className="crop-busy-fill" style={{ width: `${sliceProgress.percent}%` }} />
            ) : (
              <div className="crop-busy-fill is-indeterminate" />
            )}
          </div>
        </div>
        <div className="modal-footer">
          <Button
            type="button"
            variant="danger"
            size="sm"
            onClick={() => void handleCancelCropOperation()}
          >
            <XCircle size={16} weight="bold" /> Hủy / Dừng thao tác
          </Button>
        </div>
      </Modal>
    ) : null}

    {exportSuccess && exportSuccess.open ? (
      <Modal
        open
        onClose={() => {
          setExportSuccess(null);
          onWorkflowFinished?.();
          onClose();
        }}
        panelClassName="confirm-modal-panel"
        ariaLabelledBy="crop-export-success-title"
      >
        <div className="modal-header">
          <h2 id="crop-export-success-title">Xuất ảnh thành công!</h2>
          <button
            type="button"
            className="close-btn modal-close"
            onClick={() => {
              setExportSuccess(null);
              onWorkflowFinished?.();
              onClose();
            }}
            aria-label="Đóng"
          >
            <X size={16} weight="bold" />
          </button>
        </div>
        <div className="modal-body">
          <p className="crop-export-count">
            Đã cắt và lưu {exportSuccess.count} khung ảnh.
          </p>

          <div className="crop-export-path">
            <span className="crop-export-path-label">
              Thư mục lưu:
            </span>
            {exportSuccess.dir}
          </div>
        </div>

        <div className="modal-footer">
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                if (exportSuccess.dir) {
                  void tauriApi.openInExplorer(exportSuccess.dir);
                }
              }}
              title="Mở thư mục chứa ảnh trên File Explorer"
            >
              <FolderOpen size={16} /> Mở thư mục
            </Button>
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setExportSuccess(null);
                void handleStartNewSession();
              }}
              title="Chọn thư mục mới và bắt đầu phiên cắt mới"
            >
              <PlusCircle size={16} /> Phiên mới
            </Button>
            <Button
              type="button"
              variant="primary"
              onClick={() => {
                setExportSuccess(null);
                onWorkflowFinished?.();
                onClose();
              }}
              title="Đóng công cụ cắt ảnh"
            >
              <XCircle size={16} /> Tắt tool
            </Button>
        </div>
      </Modal>
    ) : null}

    {showImportFolderPopup ? (
      <CropImportFolderModal
        busy={busyState !== "idle"}
        errorMessage={loadError || null}
        onPickFolder={() => void handleImportFromFolder()}
        onCancel={requestClose}
      />
    ) : null}
    </>
  );
}








