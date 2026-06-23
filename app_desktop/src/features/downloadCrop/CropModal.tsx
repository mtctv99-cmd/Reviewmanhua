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

import { fetchJson, maximizeDesktopWindow, requireDesktopBridge } from "../../api/client";
import { iconSize, iconWeight, showToast, Spinner } from "../../components/ui";
import { useDialogA11y } from "../../hooks/useDialogA11y";
import { SessionManager } from "../../services/SessionManager";
import { useUndoHistory } from "./useUndoHistory";
import { CropSectionSidebar } from "./CropSectionSidebar";
import "./CropSectionSidebar.css";
import { CropAIReviewPanel } from "./CropAIReviewPanel";
import "./CropAIReviewPanel.css";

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
} from "./downloadCropShared";
import { CropImportFolderModal } from "./CropImportFolderModal";
import { workflowAssetUrl, workflowAssetPreviewUrl } from "./workflowAsset";
import type { ApiResponse } from "../../api/types";

type CropStep = "crop" | "finish";

/** Hệ số nhân trên scale “vừa khung ngang”; mặc định nhỏ để xem toàn chiều cao webtoon. */
const PREVIEW_ZOOM_MIN = 0.1;
const PREVIEW_ZOOM_MAX = 2.5;
const PREVIEW_ZOOM_STEP = 0.06;
const PREVIEW_ZOOM_DEFAULT = 0.28;
const PREVIEW_SCALE_MIN = 0.04;
const PREVIEW_SCALE_MAX = 2.8;

function clampPreviewZoom(value: number) {
  return Math.min(PREVIEW_ZOOM_MAX, Math.max(PREVIEW_ZOOM_MIN, value));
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
      key={`${index}-${name}`}
      src={workflowAssetPreviewUrl(assetUrl, 400)}
      alt=""
      className="download-crop-preview-image"
      loading="lazy"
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
  const [excludedSections, setExcludedSections] = useState<number[]>([]);
  const [previewZoom, setPreviewZoom] = useState(PREVIEW_ZOOM_DEFAULT);

  // AI suggest metadata (for section sidebar)
  const [aiExcludedIndices, setAiExcludedIndices] = useState<number[]>([]);
  const [aiReasons, setAiReasons] = useState<string[]>([]);
  // AI review panel state
  const [suggestTier, setSuggestTier] = useState<CropSuggestionTier>("balanced");
  const [suggestionResult, setSuggestionResult] = useState<CropSuggestionResult | null>(null);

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

  // --- Undo/Redo ---
  const { pushSnapshot, initSnapshot, undo, redo, canUndo, canRedo } = useUndoHistory();

  /** Push current state to history before mutating. */
  const saveToHistory = useCallback(() => {
    pushSnapshot({ cuts, excludedSections, blurAreas: [] });
  }, [pushSnapshot, cuts, excludedSections]);

  const handleUndo = useCallback(() => {
    const snapshot = undo();
    if (snapshot) {
      setCuts(snapshot.cuts);
      setExcludedSections(snapshot.excludedSections);
    }
  }, [undo]);

  const handleRedo = useCallback(() => {
    const snapshot = redo();
    if (snapshot) {
      setCuts(snapshot.cuts);
      setExcludedSections(snapshot.excludedSections);
    }
  }, [redo]);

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
      if (Array.isArray(draft.excluded_sections)) {
        setExcludedSections(draft.excluded_sections.map((x) => Number(x)));
      } else {
        setExcludedSections([]);
      }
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
      setExcludedSections([]);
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

  const previewZoomRef = useRef(previewZoom);
  useEffect(() => {
    previewZoomRef.current = previewZoom;
  }, [previewZoom]);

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
        cuts: normalizeCuts(cuts, session.stitched_height),
        excluded_sections: excludedSections,
        blur_areas: [],
        blur_radius: 80,
        preview_zoom: previewZoomRef.current,
        step,
        finalize_mode: finalizeMode,
        save_dir: saveDir || null,
        project_name: projectName.trim() || null,
        project_path: projectPath || null,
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
    step,
    finalizeMode,
    saveDir,
    projectName,
    projectPath,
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
      const dir = event.deltaY > 0 ? -1 : 1;
      const step = PREVIEW_ZOOM_STEP * (event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 1.25 : 1);
      setPreviewZoom((current) => clampPreviewZoom(current + dir * step));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [session?.session_id]);

  const sections = useMemo(() => {
    if (!session?.stitched_height) {
      return [];
    }
    const points = [0, ...normalizeCuts(cuts, session.stitched_height), session.stitched_height];
    return points.slice(0, -1).map((start, index) => ({
      index,
      start,
      end: points[index + 1],
      height: points[index + 1] - start,
    }));
  }, [cuts, session?.stitched_height]);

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
      setExcludedSections([]);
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

  async function handleSuggestCrop() {
    if (!session) {
      return;
    }
    const requestId = suggestRequestIdRef.current + 1;
    suggestRequestIdRef.current = requestId;
    const currentSessionId = session.session_id;

    try {
      setBusyState("suggest");
      setError("");
      setSuccessMessage("");
      const response = await fetchJson<ApiResponse<CropSuggestionResult>>(
        `/workflows/download-crop/${currentSessionId}/suggest?tier=${suggestTier}`,
        { method: "POST" },
      );

      if (suggestRequestIdRef.current !== requestId) {
        return;
      }

      const data = response.data;
      if (session.session_id !== currentSessionId) {
        return;
      }
      // Store full suggestion for AI review panel
      setSuggestionResult(data);
      saveToHistory();
      setCuts(normalizeCuts(data.cuts, session.stitched_height));
      setExcludedSections(
        [...new Set(data.excluded_sections.map((n: number) => Number(n)))].sort((a: number, b: number) => a - b),
      );
      // Store AI metadata for section sidebar
      setAiExcludedIndices(data.excluded_sections.map((n: number) => Number(n)));
      setAiReasons(Array.isArray((data as any).reasons) ? (data as any).reasons : []);
      const prefix =
        data.source === "cv+vision"
          ? "Đã áp gợi ý (khe trắng + AI phân tích ảnh)."
          : "Đã áp gợi ý (chỉ khe trắng).";
      const metaHint =
        data.meta != null
          ? ` (${data.meta.section_count} khúc; chuẩn độ dài ~${data.meta.min_section_px}–${data.meta.max_section_px}px)`
          : "";
      setSuccessMessage(
        data.notes ? `${prefix}${metaHint} ${data.notes}` : `${prefix}${metaHint}`,
      );
    } catch (reason) {
      if (suggestRequestIdRef.current !== requestId) {
        return;
      }
      setError(reason instanceof Error ? reason.message : "Gợi ý cắt thất bại.");
    } finally {
      if (suggestRequestIdRef.current === requestId) {
        setBusyState("idle");
      }
    }
  }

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
    setExcludedSections((current) =>
      current.includes(index)
        ? current.filter((value) => value !== index)
        : [...current, index].sort((left, right) => left - right),
    );
  }, [saveToHistory]);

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
          {isStandalone ? (
            <h2 id="crop-modal-title" className="download-crop-sr-only">
              Cắt ảnh
            </h2>
          ) : (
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
                  onClick={() => void handleSuggestCrop()}
                  disabled={busyState !== 'idle'}
                  title="Gợi ý cắt tự động"
                  aria-label="Gợi ý cắt"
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

              <div className="download-crop-canvas-panel download-crop-crop-focus download-crop-canvas-panel--flush">
                {/* Inline AI progress bar */}
                {/* AI Review Panel — drawer trượt từ phải khi có suggestion hoặc đang loading */}
                {(suggestionResult || busyState === "suggest") && (
                  <CropAIReviewPanel
                    suggestion={suggestionResult}
                    loading={busyState === "suggest"}
                    onApply={(suggestion) => {
                      saveToHistory();
                      setCuts(normalizeCuts(suggestion.cuts, session?.stitched_height ?? 0));
                      setExcludedSections(
                        [...new Set(suggestion.excluded_sections.map((n) => Number(n)))].sort((a, b) => a - b),
                      );
                      setAiExcludedIndices(suggestion.excluded_sections.map((n) => Number(n)));
                      setAiReasons(suggestion.reasons || []);
                      setSuggestionResult(null);
                      showToast.success("Đã áp dụng gợi ý AI.");
                    }}
                    onDismiss={() => setSuggestionResult(null)}
                  />
                )}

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
                    }}
                    onClick={handlePreviewClick}

                    onContextMenu={handlePreviewContextMenu}
                    role="application"
                    aria-label="Ảnh ghép: trái thêm đường cắt; phải trên đường cam xóa đường; phải trên ảnh loại khúc"
                  >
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

                    {normalizeCuts(cuts, session.stitched_height).map((cut) => {
                      const band = contentBandAtStitchedY(cut, fileLayouts, layoutCanvasW);
                      const leftPx = band.left * previewScale;
                      const widthPx = band.width * previewScale;
                      const hitTop = cut * previewScale - 14;
                      return (
                        <div
                          key={`cut-${cut}`}
                          className="download-crop-cut-line"
                          style={{
                            top: `${hitTop}px`,
                            left: `${leftPx}px`,
                            width: `${widthPx}px`,
                            right: "auto",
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
                        </div>
                      );
                    })}

                    {sections
                      .filter((section) => excludedSections.includes(section.index))
                      .flatMap((section) => {
                        return splitHorizontalBandsForYRange(
                          section.start,
                          section.end,
                          fileLayouts,
                          layoutCanvasW,
                        ).map((band, bandIndex) => (
                          <div
                            key={`excluded-${section.index}-${bandIndex}`}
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
                        ));
                      })}


                  </div>
                </div>
              </div>
              <aside className="crop-right-panel">
                <CropSectionSidebar
                  sections={sections}
                  excludedSections={excludedSections}
                  aiReasons={aiReasons}
                  aiExcludedIndices={aiExcludedIndices}
                  onToggleExclude={(index) => { saveToHistory(); toggleExcludedSection(index); }}
                  onScrollToSection={(sectionStart) => {
                    const el = previewScrollRef.current;
                    if (el) {
                      el.scrollTop = sectionStart * previewScale;
                    }
                  }}
                  previewScale={previewScale}
                />

                <div className="crop-right-controls">
                  <div className="crop-right-controls__row">
                    <button
                      type="button"
                      className="download-crop-zoom-btn"
                      onClick={() => setPreviewZoom((z) => clampPreviewZoom(z - PREVIEW_ZOOM_STEP))}
                      title="Thu nhỏ (Ctrl+cuộn)"
                      aria-label="Thu nhỏ"
                    ><Minus size={iconSize.sm} weight={iconWeight.regular} /></button>
                    <span
                      className="crop-toolbar-readout"
                      title={`Zoom: ${Math.round(previewZoom * 100)}%`}
                      aria-live="polite"
                    >
                      <MagnifyingGlass weight={iconWeight.regular} size={iconSize.xs} />
                      {Math.round(previewZoom * 100)}%
                    </span>
                    <button
                      type="button"
                      className="download-crop-zoom-btn"
                      onClick={() => setPreviewZoom((z) => clampPreviewZoom(z + PREVIEW_ZOOM_STEP))}
                      title="Phóng to (Ctrl+cuộn)"
                      aria-label="Phóng to"
                    ><Plus size={iconSize.sm} weight={iconWeight.regular} /></button>
                    <span className="crop-toolbar-divider" aria-hidden="true" />
                    <button
                      type="button"
                      className="download-crop-zoom-btn"
                      onClick={handleUndo}
                      disabled={!canUndo()}
                      title="Hoàn tác (Ctrl+Z)"
                      aria-label="Hoàn tác"
                      aria-keyshortcuts="Control+Z"
                    ><ArrowCounterClockwise weight={iconWeight.regular} size={iconSize.sm} /></button>
                    <button
                      type="button"
                      className="download-crop-zoom-btn"
                      onClick={handleRedo}
                      disabled={!canRedo()}
                      title="Làm lại (Ctrl+Y)"
                      aria-label="Làm lại"
                      aria-keyshortcuts="Control+Y"
                    ><ArrowClockwise weight={iconWeight.regular} size={iconSize.sm} /></button>
                    <span className="crop-toolbar-divider" aria-hidden="true" />
                    <button
                      type="button"
                      className="download-crop-zoom-btn"
                      onClick={() => { saveToHistory(); setCuts([]); }}
                      title="Xóa hết đường cắt"
                      aria-label="Bỏ cắt"
                    ><Scissors weight={iconWeight.regular} size={iconSize.sm} /></button>
                    <button
                      type="button"
                      className="download-crop-zoom-btn"
                      onClick={() => void handleSuggestCrop()}
                      disabled={busyState !== 'idle'}
                      title="Gợi ý cắt tự động"
                      aria-label="Gợi ý cắt"
                    >{busyState === 'suggest' ? <span className="crop-ai-spinner crop-ai-inline-spinner" /> : <Sparkle weight={iconWeight.regular} size={iconSize.sm} />}</button>
                  </div>
                  <button
                    type="button"
                    className="download-crop-primary crop-toolbar-action crop-toolbar-action--export crop-right-controls__export"
                    onClick={() => void handleSaveCrop()}
                    disabled={busyState !== 'idle'}
                    title="Lưu & xuất [Ctrl+S]"
                    aria-keyshortcuts="Control+S"
                    aria-busy={busyState === 'crop' || undefined}
                  >
                    {busyState === 'crop' ? (
                      <>
                        <Spinner size={12} />
                        <span>Đang xuất…</span>
                      </>
                    ) : (
                      'Export'
                    )}
                  </button>
                </div>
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
