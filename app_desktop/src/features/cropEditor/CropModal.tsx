import {

  type MouseEvent,

  memo,

  useCallback,

  useEffect,

  useLayoutEffect,

  useMemo,

  useRef,

  useState,

} from "react";

import {

  MagnifyingGlass,

  ArrowCounterClockwise,

  ArrowClockwise,

  Scissors,

  Sparkle,

  X,

  Plus,

  Minus,

  Check,



} from "@phosphor-icons/react";



import { fetchJson, maximizeDesktopWindow, requireDesktopBridge, NO_TIMEOUT } from "../../api/client";

import { iconSize, iconWeight, showToast, Spinner } from "../../components/ui";

import { useDialogA11y } from "../../hooks/useDialogA11y";

import { SessionManager } from "../../services/SessionManager";

import { useUndoHistory } from "./useUndoHistory";

import { CropSectionSidebar } from "./CropSectionSidebar";

import "./CropSectionSidebar.css";





import {

  CROP_PREVIEW_FIT_WIDTH,

  type CropSuggestionResult,

  type CropSuggestionTier,

  type DownloadCropDraft,

  type DownloadCropLaunchOrigin,

  type DownloadCropSession,

  type FinalizeMode,

  contentBandAtStitchedY,

  formatPath,

  normalizeCuts,

  splitHorizontalBandsForYRange,

} from "../downloadCrop/downloadCropShared";

import { CropImportFolderModal } from "./CropImportFolderModal";

import { workflowAssetUrl, workflowAssetPreviewUrl } from "../downloadCrop/workflowAsset";

import type { ApiResponse } from "../../api/types";



type CropStep = "crop" | "finish";



/** Hệ số nhân trên scale “vừa khung ngang”; mặc định nhỏ để xem toàn chiều cao webtoon. */

const PREVIEW_ZOOM_MIN = 0.1;

const PREVIEW_ZOOM_MAX = 2.5;

const PREVIEW_ZOOM_STEP = 0.06;

const PREVIEW_ZOOM_DEFAULT = 0.55;

const AUTO_SCROLL_SPEED_MIN = 20;
const AUTO_SCROLL_SPEED_MAX = 600;
const AUTO_SCROLL_SPEED_STEP = 20;
const AUTO_SCROLL_SPEED_DEFAULT = 120;

const PREVIEW_SCALE_MIN = 0.04;

const PREVIEW_SCALE_MAX = 2.8;



function clampPreviewZoom(value: number) {

  return Math.min(PREVIEW_ZOOM_MAX, Math.max(PREVIEW_ZOOM_MIN, value));

}

function clampAutoScrollSpeed(value: number) {
  return Math.min(AUTO_SCROLL_SPEED_MAX, Math.max(AUTO_SCROLL_SPEED_MIN, value));
}



/** Memoized preview image component to prevent unnecessary re-renders during zoom. */

const CropPreviewImage = memo(function CropPreviewImage({

  assetUrl,

  name,

  index,

  top,

  width,

  height,

  scale,

  canvasW,

}: {

  assetUrl: string;

  name: string;

  index: number;

  top: number;

  width: number;

  height: number;

  scale: number;

  canvasW: number;

}) {

  const leftPx = Math.max(0, ((canvasW - width) / 2) * scale);

  return (

    <img

      src={workflowAssetPreviewUrl(assetUrl, 400)}

      alt=""

      className="download-crop-preview-image"

      loading="eager"

      decoding="async"

      style={{

        position: "absolute",

        top: `${top * scale}px`,

        left: `${leftPx}px`,

        width: `${width * scale}px`,

        height: `${height * scale}px`,

      }}

    />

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

}: CropModalProps) {

  const [session, setSession] = useState<DownloadCropSession | null>(null);

  const [loadError, setLoadError] = useState("");

  const [step, setStep] = useState<CropStep>("crop");

  const [busyState, setBusyState] = useState<"idle" | "session" | "crop" | "finalize" | "suggest">(

    "idle",

  );



  const [error, setError] = useState("");

  const [successMessage, setSuccessMessage] = useState("");



  const [cuts, setCuts] = useState<number[]>([]);

  const [excludedRanges, setExcludedRanges] = useState<{ start: number; end: number }[]>([]);

  const [previewZoom, setPreviewZoom] = useState(PREVIEW_ZOOM_DEFAULT);

  const [autoScrollEnabled, setAutoScrollEnabled] = useState(false);

  const [autoScrollSpeed, setAutoScrollSpeed] = useState(AUTO_SCROLL_SPEED_DEFAULT);



  // AI suggest metadata (for section sidebar)





  // AI review panel state

  const [suggestTier, setSuggestTier] = useState<CropSuggestionTier>("balanced");

  const [suggestionResult, setSuggestionResult] = useState<CropSuggestionResult | null>(null);

  const [suggestProgress, setSuggestProgress] = useState<{ current: number; total: number; message: string } | null>(null);



  const [finalizeMode, setFinalizeMode] = useState<Exclude<FinalizeMode, "save_downloads_only">>(

    "save_only",

  );

  const [saveDir, setSaveDir] = useState("");

  const [projectName, setProjectName] = useState("");

  const [projectPath, setProjectPath] = useState("");

  const [finalizeResultPath, setFinalizeResultPath] = useState("");



  const dialogPanelRef = useRef<HTMLDivElement>(null);

  const previewScrollRef = useRef<HTMLDivElement>(null);

  const draftSaveRequestIdRef = useRef(0);

  const suggestRequestIdRef = useRef(0);

  const saveCropRequestIdRef = useRef(0);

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



  const saveToHistory = useCallback(() => {

    // Compute excludedSections from cuts + excludedRanges to avoid tracking derived state

    const h = session?.stitched_height || 0;

    const pts = [0, ...normalizeCuts(cutsRef.current, h), h];

    const ranges = excludedRangesRef.current;

    const idxs: number[] = [];

    for (let i = 0; i < pts.length - 1; i++) {

      if (ranges.some((r) => pts[i] >= r.start - 5 && pts[i + 1] <= r.end + 5)) {

        idxs.push(i);

      }

    }

    pushSnapshot({ cuts: cutsRef.current, excludedSections: idxs, blurAreas: [] });

  }, [pushSnapshot, session?.stitched_height]);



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

        const response = await fetchJson<ApiResponse<DownloadCropSession>>(

          `/workflows/download-crop/${sessionId}`,

        );

        if (disposed) {

          return;

        }

        const data = response.data;

        if (!data.downloaded_files?.length) {

          setLoadError("Phiên không có ảnh đã tải. Hãy dùng «Tải ảnh» trước hoặc «Chọn thư mục ảnh».");

          setSession(null);

        } else {

          setSession(data);

          // Save to SessionManager

          SessionManager.saveSession(data);

        }

        setBusyState("idle");

      } catch (reason) {

        if (disposed) {

          return;

        }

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

      if (Array.isArray(draft.cuts)) {

        setCuts(normalizeCuts(draft.cuts, h));

      } else {

        setCuts([]);

      }

        const draftEx = Array.isArray(draft.excluded_sections) ? draft.excluded_sections.map((x) => Number(x)) : [];

      // excludedSections is derived from excludedRanges

      const points = [0, ...normalizeCuts(draft.cuts || [], h), h];

      const ranges = draftEx.map((idx) => ({

        start: points[idx],

        end: points[idx + 1],

      })).filter(r => r.start !== undefined && r.end !== undefined);

      setExcludedRanges(ranges);

      const pz =

        typeof draft.preview_zoom === "number" && Number.isFinite(draft.preview_zoom)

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

      setCuts([]);

      setExcludedRanges([]);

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



  // Derive excludedSections from excludedRanges (eliminates sync effect + extra render)

  const excludedSections = useMemo(() => {

    if (!session?.stitched_height) return [];

    const points = [0, ...normalizedCuts, session.stitched_height];

    const result: number[] = [];

    for (let i = 0; i < points.length - 1; i++) {

      const y0 = points[i];

      const y1 = points[i + 1];

      if (excludedRanges.some((r) => y0 >= r.start - 5 && y1 <= r.end + 5)) {

        result.push(i);

      }

    }

    return result;

  }, [cuts, excludedRanges, session?.stitched_height]);



  const previewZoomRef = useRef(previewZoom);

  useEffect(() => {

    previewZoomRef.current = previewZoom;

  }, [previewZoom]);

  const autoScrollSpeedRef = useRef(autoScrollSpeed);

  useEffect(() => { autoScrollSpeedRef.current = autoScrollSpeed; }, [autoScrollSpeed]);

  const autoScrollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const lastWheelTimeRef = useRef(0);



  useEffect(() => {



    

    const handleSuggestProgress = (e: Event) => {

      const detail = (e as CustomEvent<any>).detail;

      if (!detail || detail.session_id !== session?.session_id) return;

      setSuggestProgress({ current: detail.current, total: detail.total, message: detail.message });

    };

    window.addEventListener("mkstudio.crop.suggest_progress", handleSuggestProgress);

    

    const handleHeuristicSuggested = (e: Event) => {

      const detail = (e as CustomEvent<any>).detail;

      if (!detail || detail.session_id !== session?.session_id) return;

      

      setSuggestProgress({ current: detail.current, total: detail.total, message: detail.message });

      

      if (detail.cuts?.length) {

        setCuts((prev) => [...new Set([...prev, ...detail.cuts])].sort((a, b) => a - b));

      }

      if (detail.excluded_ranges?.length) {

        setExcludedRanges((prev) => {

          const set = new Set(prev.map((r) => `${r.start}-${r.end}`));

          return [...prev, ...detail.excluded_ranges.filter((r: any) => !set.has(`${r.start}-${r.end}`))];

        });

      }

    };

    window.addEventListener("mkstudio.crop.heuristic_suggested", handleHeuristicSuggested);

    

    return () => {

      window.removeEventListener("mkstudio.crop.suggest_progress", handleSuggestProgress);

      window.removeEventListener("mkstudio.crop.heuristic_suggested", handleHeuristicSuggested);

    };

  }, [session?.session_id, session?.stitched_height]);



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



    const handle = window.setTimeout(() => {

      const requestId = draftSaveRequestIdRef.current + 1;

      draftSaveRequestIdRef.current = requestId;

      const draftPayload = {

        cuts: normalizedCuts,

        excluded_sections: excludedSections,

        blur_areas: [],

        blur_radius: 80,

        preview_zoom: previewZoomRef.current,

        step: stepRef.current,

        finalize_mode: finalizeModeRef.current,

        save_dir: saveDirRef.current || null,

        project_name: (projectNameRef.current || "").trim() || null,

        project_path: projectPathRef.current || null,

      };

      void (async () => {

        try {

          await fetchJson<ApiResponse<DownloadCropSession>>(

            `/workflows/download-crop/${sid}/crop/draft`,

            {

              method: "POST",

              body: JSON.stringify(draftPayload),

            },

          );



          if (draftSaveRequestIdRef.current !== requestId) {

            return;

          }



          SessionManager.updateSessionDraft(sid, draftPayload);

        } catch {

          /* không chặn UI */

        }

      })();

    }, 700);



    return () => window.clearTimeout(handle);

  }, [

    sessionId,

    session?.session_id,

    session?.stitched_height,

    session?.downloaded_files?.length,

    busyState,

    cuts,

    excludedSections,

  ]);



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



  /** Chiều ngang canvas ghép — trùng cách căn ảnh (không lẫn previewFitWidth vs file.width). */

  const layoutCanvasW = useMemo(() => {

    if (!session) {

      return previewFitWidth;

    }

    if (session.stitched_width) {

      return session.stitched_width;

    }

    if (fileLayouts.length > 0) {

      return Math.max(...fileLayouts.map((f) => f.width));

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

    const raw = (previewFitWidth / baseW) * previewZoom;

    return Math.max(PREVIEW_SCALE_MIN, Math.min(raw, PREVIEW_SCALE_MAX));

  }, [previewZoom, session, layoutCanvasW, previewFitWidth]);



  // Memoized cut bands (avoid recomputing contentBandAtStitchedY on every render)

  const cutBands = useMemo(() => {

    if (!session?.stitched_height) return [];

    return normalizedCuts.map((cut) => {

      const band = contentBandAtStitchedY(cut, fileLayouts, layoutCanvasW);

      return { cut, left: band.left, width: band.width };

    });

  }, [cuts, fileLayouts, layoutCanvasW, session?.stitched_height]);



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

      setPreviewZoom((current) => clampPreviewZoom(current + dir * step));

    };

    el.addEventListener("wheel", onWheel, { passive: false });

    return () => el.removeEventListener("wheel", onWheel);

  }, [session?.session_id]);

  useEffect(() => {
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key === "Control" && Date.now() - lastWheelTimeRef.current > 500) {
        setAutoScrollEnabled((enabled) => !enabled);
      }
    };

    window.addEventListener("keyup", onKeyUp);
    return () => window.removeEventListener("keyup", onKeyUp);
  }, []);

  useEffect(() => {
    if (!autoScrollEnabled) {
      if (autoScrollTimerRef.current) {
        clearInterval(autoScrollTimerRef.current);
        autoScrollTimerRef.current = null;
      }
      return;
    }

    autoScrollTimerRef.current = setInterval(() => {
      const el = previewScrollRef.current;
      if (!el) {
        return;
      }
      el.scrollTop += Math.round(autoScrollSpeedRef.current * 0.1);
    }, 100);

    return () => {
      if (autoScrollTimerRef.current) {
        clearInterval(autoScrollTimerRef.current);
        autoScrollTimerRef.current = null;
      }
    };
  }, [autoScrollEnabled]);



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



  // Memoized excluded overlays (avoid splitHorizontalBandsForYRange on every render)

  const excludedOverlays = useMemo(() => {

    return sections

      .filter((section) => excludedSections.includes(section.index))

      .flatMap((section) =>

        splitHorizontalBandsForYRange(section.start, section.end, fileLayouts, layoutCanvasW)

          .map((band, bandIndex) => ({ sectionIndex: section.index, sectionStart: section.start, bandIndex, ...band }))

      );

  }, [sections, excludedSections, fileLayouts, layoutCanvasW]);



  const aiExcludedIndices = useMemo(() => {

    return [] as number[];

  }, [sections]);



  const aiReasons = useMemo(() => {

    return [] as string[];

  }, [sections]);



  async function handleImportFromFolder() {

    try {

      const pick = await requireDesktopBridge("Nhập ảnh từ thư mục").browseDirectory();

      if (!pick.ok || !pick.path) {

        return;

      }

      setBusyState("session");

      setLoadError("");

      setError("");

      const created = await fetchJson<ApiResponse<DownloadCropSession>>("/workflows/download-crop/session", {

        method: "POST",

        body: JSON.stringify({ launch_origin: launchOrigin }),

      });

      const loaded = await fetchJson<ApiResponse<DownloadCropSession>>(

        `/workflows/download-crop/${created.data.session_id}/load-from-dir`,

        {

          method: "POST",

          body: JSON.stringify({ source_dir: pick.path }),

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

      setBusyState("idle");

    } catch (reason) {

      setLoadError(reason instanceof Error ? reason.message : "Không nhập được ảnh từ thư mục.");

      setSession(null);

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

  ) {

    if (!activeSession) {

      return;

    }

    try {

      setBusyState("finalize");

      setError("");

      setSuccessMessage("");

      const response = await fetchJson<ApiResponse<{ saved_dir?: string }>>(

        `/workflows/download-crop/${activeSession.session_id}/finalize`,

        {

          method: "POST",

          body: JSON.stringify({

            target_mode: targetMode,

            save_dir: saveDir || null,

            project_name: projectName.trim() || null,

            project_path: projectPath || null,

          }),

          timeout: NO_TIMEOUT,

        },

      );



      if (targetMode === "append_current_project") {

        showToast.success("Đã thêm ảnh đã cắt vào project hiện tại.");

        onProjectChanged();

        onWorkflowFinished?.();

        onClose();

        return;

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

    if (!session) {

      return;

    }

    

    saveToHistory();

    setCuts([]);

    setExcludedRanges([]);

    setBusyState("suggest");

    setSuggestProgress({ current: 0, total: 0, message: "Đang phân tích Heuristic..." });

    setError("");

    setSuccessMessage("");

    

    try {

      const response = await fetchJson<ApiResponse<any>>(

        `/workflows/download-crop/${session.session_id}/suggest`,

        { method: "POST", timeout: 0 }

      );

      

      const localResult = response.data;

      saveToHistory();



      // Set cuts tu response (fallback neu SSE khong gui duoc)

      if (localResult.cuts?.length) {

        setCuts(localResult.cuts);

      }

      // Auto-scroll ve dau anh sau khi co cuts

      if (previewScrollRef.current) {

        previewScrollRef.current.scrollTo({ top: 0, behavior: "smooth" });

      }

      // Cap nhat excluded_ranges tu ket qua cuoi (authoritative)

      if (localResult.excluded_ranges?.length) {

        setExcludedRanges(localResult.excluded_ranges);

      }

      

      setBusyState("idle");

      setSuggestProgress(null);

      showToast.success("Đã hoàn tất phân tích Heuristic!");

      

    } catch (reason) {

      setError(reason instanceof Error ? reason.message : "Gợi ý cắt thất bại.");

      setBusyState("idle");

      setSuggestProgress(null);

    }

  }



  /* AI Vision removed */



  async function handleSaveCrop() {

    if (!session) {

      return;

    }

    const requestId = saveCropRequestIdRef.current + 1;

    saveCropRequestIdRef.current = requestId;

    const currentSessionId = session.session_id;

    const currentCuts = cuts;

    const currentExcludedSections = excludedSections;

    const currentStitchedHeight = session.stitched_height;



    try {

      setBusyState("crop");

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



      if (launchOrigin === "editor" && nextSession.has_open_project) {

        await handleFinalize("append_current_project", nextSession);

        return;

      }



      setFinalizeMode("save_only");

      setStep("finish");

    } catch (reason) {

      if (saveCropRequestIdRef.current !== requestId) {

        return;

      }

      setError(reason instanceof Error ? reason.message : "Lưu crop thất bại.");

    } finally {

      if (saveCropRequestIdRef.current === requestId) {

        setBusyState("idle");

      }

    }

  }



  function handlePreviewClick(event: MouseEvent<HTMLDivElement>) {

    if (!session || event.button !== 0) {

      return;

    }

    saveToHistory();

    const rect = event.currentTarget.getBoundingClientRect();

    const y = (event.clientY - rect.top) / previewScale;

    setCuts((current) => normalizeCuts([...current, y], session.stitched_height));

  }



  function removeCutByNormalizedValue(cut: number) {

    saveToHistory();

    setCuts((prev) => prev.filter((value) => Math.round(value) !== cut));

  }



  const toggleExcludedSection = useCallback((index: number) => {

    saveToHistory();

    const sec = sections[index];

    if (!sec) return;

    

    setExcludedRanges((prev) => {

      const isExcluded = prev.some((r) => sec.start >= r.start - 5 && sec.end <= r.end + 5);

      if (isExcluded) {

        return prev.filter((r) => !(sec.start >= r.start - 5 && sec.end <= r.end + 5));

      } else {

        return [...prev, { start: sec.start, end: sec.end }];

      }

    });

  }, [sections, saveToHistory]);



  const handleToggleExclude = useCallback((index: number) => {

    toggleExcludedSection(index);

  }, [toggleExcludedSection]);



  const handleScrollToSection = useCallback((sectionStart: number) => {

    const el = previewScrollRef.current;

    if (el) {

      el.scrollTo({ top: sectionStart * previewScale, behavior: 'smooth' });

    }

  }, [previewScale]);



  /** Chuột phải một lần trên ảnh (chế độ Cắt): bật/tắt loại khúc chứa điểm bấm — giống app cũ, không cần kéo. */

  const handlePreviewContextMenu = useCallback(

    (event: MouseEvent<HTMLDivElement>) => {

      if (!session) {

        return;

      }

      const target = event.target as HTMLElement;

      if (target.closest(".download-crop-cut-line")) {

        return;

      }

      event.preventDefault();

      event.stopPropagation();

      const rect = event.currentTarget.getBoundingClientRect();

      const y = Math.max(0, Math.min(session.stitched_height, (event.clientY - rect.top) / previewScale));

      let hit = sections.find((section) => y >= section.start && y < section.end);

      if (!hit && sections.length > 0) {

        const last = sections[sections.length - 1];

        if (y >= last.start && y <= last.end) {

          hit = last;

        }

      }

      if (hit) {

        toggleExcludedSection(hit.index);

      }

    },

    [session, previewScale, sections, toggleExcludedSection],

  );



  const canFinalize =

    finalizeMode === "save_only"

      ? Boolean(saveDir.trim())

      : finalizeMode === "create_project"

        ? Boolean(saveDir.trim() && projectName.trim())

        : Boolean(projectPath.trim());



  const showSpinner = busyState === "session" && !session;

  const spinnerLabel = sessionId ? "Đang tải phiên..." : "Đang nhập ảnh từ thư mục...";

  const showImportGate = !session && !sessionId && busyState === "idle";

  const isStandalone = presentation === "standalone";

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

        <div className="download-crop-shell download-crop-shell--crop download-crop-shell--dense">

          <div className="download-crop-header download-crop-header--toolbar">

              <h2 id="crop-modal-title">Cắt ảnh</h2>

              <button

                type="button"

                className="close-btn close-btn--compact"

                onClick={requestClose}

                aria-label="Đóng cửa sổ"

              >

                <X size={iconSize.md} weight={iconWeight.regular} />

              </button>

            </div>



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



          {loadError && !session ? <div className="download-crop-banner error">{loadError}</div> : null}



          {showSpinner ? <div className="download-crop-banner">{spinnerLabel}</div> : null}



          {showImportGate && isStandalone ? (

            <div className="download-crop-banner download-crop-standalone-no-session">

              <p className="download-crop-standalone-no-session-text">

                Chưa có phiên làm việc. Hãy chọn thư mục ảnh để bắt đầu cắt ngay trong cửa sổ này.

              </p>

              <div className="download-crop-standalone-actions">

                <button type="button" className="download-crop-primary" onClick={() => void handleImportFromFolder()}>

                  Chọn thư mục ảnh

                </button>

                <button type="button" className="download-crop-ghost" onClick={() => window.close()}>

                  Đóng cửa sổ

                </button>

              </div>

            </div>

          ) : null}



          {step === "crop" && session ? (

            <div className="download-crop-content download-crop-content--crop download-crop-content--fill">

              {/* Toolbar dọc bên trái mới */}

              <aside className="crop-left-toolbar">

                <button

                  type="button"

                  className="crop-left-toolbar-btn"

                  onClick={() => setPreviewZoom((z) => clampPreviewZoom(z + PREVIEW_ZOOM_STEP))}

                  title="Phóng to (Ctrl+cuộn)"

                  aria-label="Phóng to"

                >

                  <Plus size={18} weight={iconWeight.regular} />

                </button>

                <span className="crop-left-toolbar-readout" style={{ fontSize: '10px', color: 'var(--text-muted)', fontWeight: 'bold' }}>

                  {Math.round(previewZoom * 100)}%

                </span>

                <button

                  type="button"

                  className="crop-left-toolbar-btn"

                  onClick={() => setPreviewZoom((z) => clampPreviewZoom(z - PREVIEW_ZOOM_STEP))}

                  title="Thu nhỏ (Ctrl+cuộn)"

                  aria-label="Thu nhỏ"

                >

                  <Minus size={18} weight={iconWeight.regular} />

                </button>

                

                <button
                  type="button"
                  className={`crop-left-toolbar-btn ${autoScrollEnabled ? "is-active" : ""}`}
                  onClick={() => setAutoScrollEnabled((enabled) => !enabled)}
                  title="Tự cuộn (nhấn Ctrl để bật/tắt)"
                  aria-label="Tự cuộn"
                >
                  ⇣
                </button>

                <button
                  type="button"
                  className="crop-left-toolbar-btn"
                  onClick={() => setAutoScrollSpeed((s) => clampAutoScrollSpeed(s + AUTO_SCROLL_SPEED_STEP))}
                  title="Tăng tốc cuộn"
                  aria-label="Tăng tốc cuộn"
                >
                  +
                </button>

                <input
                  className="crop-left-toolbar-number"
                  type="number"
                  min={AUTO_SCROLL_SPEED_MIN}
                  max={AUTO_SCROLL_SPEED_MAX}
                  step={AUTO_SCROLL_SPEED_STEP}
                  value={autoScrollSpeed}
                  onChange={(event) => setAutoScrollSpeed(clampAutoScrollSpeed(Number(event.currentTarget.value)))}
                  title="Nhập tốc độ cuộn"
                  aria-label="Nhập tốc độ cuộn"
                />

                <button
                  type="button"
                  className="crop-left-toolbar-btn"
                  onClick={() => setAutoScrollSpeed((s) => clampAutoScrollSpeed(s - AUTO_SCROLL_SPEED_STEP))}
                  title="Giảm tốc cuộn"
                  aria-label="Giảm tốc cuộn"
                >
                  –
                </button>

                <span className="crop-left-toolbar-readout" style={{ fontSize: '10px', color: 'var(--text-muted)', fontWeight: 'bold' }}>px/s</span>

                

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

                  title="Gợi ý cắt nhanh (Heuristic)"

                  aria-label="Gợi ý Heuristic"

                >

                  {busyState === 'suggest' ? <span className="crop-ai-spinner crop-ai-inline-spinner" /> : <Sparkle weight={iconWeight.regular} size={18} />}

                </button>



                

                <button

                  type="button"

                  className="crop-left-toolbar-btn btn-export"

                  onClick={() => void handleSaveCrop()}

                  disabled={busyState !== 'idle'}

                  title="Lưu & xuất [Ctrl+S]"

                  aria-busy={busyState === 'crop' || undefined}

                >

                  {busyState === 'crop' ? <Spinner size={16} /> : <Check weight={iconWeight.regular} size={18} />}

                </button>

              </aside>



              <div className="download-crop-canvas-panel download-crop-crop-focus download-crop-canvas-panel--flush" style={{ position: 'relative' }}>



                <div

                  ref={previewScrollRef}

                  className="download-crop-preview-scroll download-crop-preview--crop"

                  title="Ctrl + cuộn: thu phóng."

                >

                  <div

                    className="download-crop-preview"

                    style={{

                      width: `${layoutCanvasW * previewScale}px`,

                      height: `${session.stitched_height * previewScale}px`,

                      pointerEvents: busyState === "suggest" ? "none" : "auto",

                    }}

                    onClick={handlePreviewClick}



                    onContextMenu={handlePreviewContextMenu}

                    role="application"

                    aria-label="Ảnh ghép: trái thêm đường cắt; phải trên đường cam xóa đường; phải trên ảnh loại khúc"

                  >

                    {/* Layer 1: Preview Images */}

                    <div style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}>

                      {fileLayouts.map((file) => (

                        <CropPreviewImage

                          key={`${file.index}-${file.name}`}

                          assetUrl={file.asset_url}

                          name={file.name}

                          index={file.index}

                          top={file.top}

                          width={file.width}

                          height={file.height}

                          scale={previewScale}

                          canvasW={layoutCanvasW}

                        />

                      ))}

                    </div>



                    {/* Layer 2: Cut Lines */}

                    <div style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}>

                      {cutBands.map(({ cut, left, width }) => {

                        const hitTop = cut * previewScale - 14;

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

                            aria-label={`Đường cắt ${cut}px. Chuột phải để xóa.`}

                            title="Chuột phải: xóa đường cắt này"

                            onClick={(event) => event.stopPropagation()}

                            onContextMenu={(event) => {

                              event.preventDefault();

                              event.stopPropagation();

                              removeCutByNormalizedValue(cut);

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
                              style={{
                                position: "absolute",
                                right: "4px",
                                top: "50%",
                                transform: "translateY(-50%)",
                              }}
                            >
                              <X weight={iconWeight.regular} size={14} />
                            </button>

                          </div>

                        );

                      })}

                    </div>



                    {/* Layer 3: Excluded Overlays */}

                    <div style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", pointerEvents: "none" }}>

                      {excludedOverlays.map((band) => (

                        <div

                          key={`excluded-${band.sectionStart}-${band.bandIndex}`}

                          className="download-crop-excluded-overlay"

                          style={{

                            top: `${band.top * previewScale}px`,

                            left: `${band.left * previewScale}px`,

                            width: `${band.width * previewScale}px`,

                            height: `${band.height * previewScale}px`,

                            right: "auto",

                          }}

                          aria-hidden="true"

                        />

                      ))}

                    </div>





                  </div>

                </div>

              </div>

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

                  sections={sections}

                  excludedSections={excludedSections}

                  aiReasons={aiReasons}

                  aiExcludedIndices={aiExcludedIndices}

                  isLoadingHeuristic={busyState === "suggest"}

                  onToggleExclude={handleToggleExclude}

                  onScrollToSection={handleScrollToSection}

                  previewScale={previewScale}

                />





              </aside>

            </div>

          ) : null}



          {step === "finish" && session ? (

            <div className="download-crop-content download-crop-content--finish-wrap">

              <div className="download-crop-form download-crop-form--compact">

                <div className="input-group-modern">

                  <label>Hoàn tất</label>

                  <div className="download-crop-option-grid">

                    {[

                      { id: "save_only" as const, title: "Lưu ra thư mục", copy: "Xuất ảnh đã cắt." },

                      { id: "create_project" as const, title: "Tạo dự án mới", copy: "Tạo dự án và nhập batch." },

                      {

                        id: "open_existing_project" as const,

                        title: "Nhập vào dự án có sẵn",

                        copy: "Mở file dự án rồi nối vào cuối.",

                      },

                    ].map((option) => (

                      <button

                        key={option.id}

                        type="button"

                        className={`download-crop-option-card ${finalizeMode === option.id ? "active" : ""}`}

                        onClick={() => setFinalizeMode(option.id)}

                      >

                        <strong>{option.title}</strong>

                        <span>{option.copy}</span>

                      </button>

                    ))}

                  </div>

                </div>



                {finalizeMode === "save_only" || finalizeMode === "create_project" ? (

                  <div className="input-group-modern">

                    <label htmlFor="crop-modal-save-dir">Thư mục đích</label>

                    <div className="download-crop-inline">

                      <input

                        id="crop-modal-save-dir"

                        type="text"

                        placeholder="Chọn thư mục lưu"

                        value={saveDir}

                        onChange={(event) => setSaveDir(event.target.value)}

                      />

                      <button

                        type="button"

                        className="download-crop-ghost"

                        onClick={() => void handleBrowseDirectory("save")}

                      >

                        Duyệt

                      </button>

                    </div>

                  </div>

                ) : null}



                {finalizeMode === "create_project" ? (

                  <div className="input-group-modern">

                    <label htmlFor="crop-modal-project-name">Tên dự án mới</label>

                    <input

                      id="crop-modal-project-name"

                      type="text"

                      placeholder="Tên dự án"

                      value={projectName}

                      onChange={(event) => setProjectName(event.target.value)}

                    />

                  </div>

                ) : null}



                {finalizeMode === "open_existing_project" ? (

                  <div className="input-group-modern">

                    <label htmlFor="crop-modal-project-path">Dự án có sẵn</label>

                    <div className="download-crop-inline">

                      <input

                        id="crop-modal-project-path"

                        type="text"

                        placeholder="Chọn file dự án"

                        value={projectPath}

                        onChange={(event) => setProjectPath(event.target.value)}

                      />

                      <button

                        type="button"

                        className="download-crop-ghost"

                        onClick={() => void handleBrowseProject()}

                      >

                        Duyệt

                      </button>

                    </div>

                  </div>

                ) : null}



                <div className="download-crop-actions">

                  <button

                    type="button"

                    className="download-crop-primary download-crop-btn--with-spinner"

                    onClick={() => void handleFinalize()}

                    disabled={busyState !== "idle" || !canFinalize}

                    aria-busy={busyState === "finalize" || undefined}

                  >

                    {busyState === "finalize" ? (

                      <>

                        <Spinner size={14} />

                        <span>Đang hoàn tất…</span>

                      </>

                    ) : (

                      "Hoàn tất"

                    )}

                  </button>

                  <button

                    type="button"

                    className="download-crop-secondary"

                    onClick={() => setStep("crop")}

                  >

                    Quay lại cắt

                  </button>

                </div>

              </div>



              <div className="download-crop-sidecard">

                <span className="download-crop-side-title">Kết quả</span>

                <strong>{session.cropped_count} ảnh đã cắt</strong>

                <div className="download-crop-side-row">

                  <span>Thư mục đã cắt</span>

                  <span>{formatPath(session.cropped_dir)}</span>

                </div>

                {session.cropped_files.length > 0 ? (

                  <div className="download-crop-thumb-list">

                    {session.cropped_files.slice(0, 3).map((file) => (

                      <img

                        key={file.path}

                        src={workflowAssetUrl(file.asset_url)}

                        alt=""

                      />

                    ))}

                  </div>

                ) : null}

              </div>

            </div>

          ) : null}

        </div>

      </div>

    </div>

    {showImportFolderPopup ? (

      <CropImportFolderModal onPickFolder={() => void handleImportFromFolder()} onCancel={requestClose} />

    ) : null}

    </>

  );

}







