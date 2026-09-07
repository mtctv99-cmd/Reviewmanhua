import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, DotsThree, MagnifyingGlass, Plus, Trash, Warning, X } from "@phosphor-icons/react";
import { fetchJson, NO_TIMEOUT, openExternalUrl, requireDesktopBridge } from "../../api/client";
import { apiCache, fetchJsonCached, requestDeduplicator } from "../../utils/requestCache";
import { Button, ConfirmModal, Modal, Skeleton, Spinner, TextArea, iconSize, iconWeight, showToast } from "../../components/ui";
import { useDialogA11y } from "../../hooks/useDialogA11y";
import { SessionManager } from "../../services/SessionManager";
import "./DownloadModal.css";
import type {
  DownloadCropDownloadProgress,
  DownloadCropLaunchOrigin,
  DownloadCropSession,
  DownloadSeries,
  DownloadSeriesChapter,
} from "./downloadCropShared";
import { formatPath } from "./downloadCropShared";
import type { ApiResponse } from "../../api/types";
type DownloadModalProps = {
  sessionId?: string | null;
  launchOrigin: DownloadCropLaunchOrigin;
  onClose: () => void;
  onSessionRegistered?: (sessionId: string) => void;
  onDownloadComplete: (sessionId: string) => void;
  onChooseCrop: (sessionId: string) => void;
  onSavedDownloadsOnly?: () => void;
  presentation?: "modal" | "standalone";
};
const PHASE_FORM = "form";
const HAPPYMH_COOKIE_STORAGE_KEY = "mkStudioDownloadHappymhCookie";
const HISTORY_TIMESTAMP_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  dateStyle: "short",
  timeStyle: "short",
});
function getDownloadErrorBannerClassName(message: string): string {
  const normalized = message.trim();
  if (
    normalized.includes("Chap tiếp theo đã có trong lịch sử tải") ||
    normalized.includes("Chương/link này đã có trong lịch sử tải")
  ) {
    return "download-crop-banner warning";
  }
  return "download-crop-banner error";
}
function formatHistoryTimestamp(value: string | null | undefined): string {
  if (!value) {
    return "Vừa tải xong";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Vừa tải xong";
  }
  return HISTORY_TIMESTAMP_FORMATTER.format(date);
}
function formatChapterStatusLabel(status: string): string {
  if (status === "downloaded") {
    return "Đã tải";
  }
  if (status === "empty") {
    return "Không có ảnh";
  }
  return status || "Không rõ";
}
export function DownloadModal({
  sessionId = null,
  launchOrigin,
  onClose,
  onSessionRegistered,
  onDownloadComplete,
  onChooseCrop,
  onSavedDownloadsOnly,
  presentation = "modal",
}: DownloadModalProps) {
  const [session, setSession] = useState<DownloadCropSession | null>(null);
  const [busyState, setBusyState] = useState<"idle" | "session" | "download" | "finalize">("session");
  const [error, setError] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [chapterCount, setChapterCount] = useState(1);
  // headless đã bỏ — backend không bao giờ đọc field này
  const [allowUrlIncrement, setAllowUrlIncrement] = useState(true);
  const [liveDownloadProgress, setLiveDownloadProgress] = useState<DownloadCropDownloadProgress | null>(null);
  const [seriesList, setSeriesList] = useState<DownloadSeries[]>([]);
  const [selectedSeriesId, setSelectedSeriesId] = useState("");
  const [selectedSeries, setSelectedSeries] = useState<DownloadSeries | null>(null);
  const [selectedSeriesChapters, setSelectedSeriesChapters] = useState<DownloadSeriesChapter[]>([]);
  const [seriesBusyState, setSeriesBusyState] = useState<
    "idle" | "loading" | "creating" | "updating" | "deleting"
  >("idle");
  const [showCreateSeries, setShowCreateSeries] = useState(false);
  const [newSeriesName, setNewSeriesName] = useState("");
  const [newSeriesSaveDir, setNewSeriesSaveDir] = useState("");
  const [linkEditMode, setLinkEditMode] = useState(false);
  const [seriesLoadError, setSeriesLoadError] = useState("");
  const [confirmDeleteSeries, setConfirmDeleteSeries] = useState<DownloadSeries | null>(null);
  const [happymhCookieHeader, setHappymhCookieHeader] = useState("");
  const [seriesSearch, setSeriesSearch] = useState("");
  const dialogPanelRef = useRef<HTMLDivElement>(null);
  const completedDownloadSessionRef = useRef<string | null>(null);
  const lastRefreshedSeriesIdRef = useRef<string | null>(null);
  const isStandalone = presentation === "standalone";
  const requestClose = useCallback(() => {
    if (busyState === "idle") {
      onClose();
    }
  }, [busyState, onClose]);
  const canCloseViaEscape = useCallback(
    () => busyState === "idle" && confirmDeleteSeries === null,
    [busyState, confirmDeleteSeries],
  );
  const notifyDownloadCompleted = useCallback(
    (activeSessionId: string) => {
      if (completedDownloadSessionRef.current === activeSessionId) {
        return;
      }
      completedDownloadSessionRef.current = activeSessionId;
      onDownloadComplete(activeSessionId);
    },
    [onDownloadComplete],
  );
  const applySessionSnapshot = useCallback(
    (nextSession: DownloadCropSession, options?: { overrideError?: string }) => {
      setSession(nextSession);
      setSelectedSeriesId((current) => nextSession.series_id?.trim() || current);
      setBusyState(nextSession.status === "downloading" ? "download" : "idle");
      setLiveDownloadProgress(
        nextSession.status === "downloading" ? nextSession.download_progress ?? null : null,
      );
      setError(
        options?.overrideError ??
          (nextSession.status === "failed" ? nextSession.error || "Tải xuống thất bại." : ""),
      );
      onSessionRegistered?.(nextSession.session_id);
      if (nextSession.status === "downloaded" && nextSession.downloaded_count > 0) {
        notifyDownloadCompleted(nextSession.session_id);
      }
      SessionManager.saveSession(nextSession);
    },
    [notifyDownloadCompleted, onSessionRegistered],
  );
  useDialogA11y({
    open: true,
    onClose: requestClose,
    containerRef: dialogPanelRef,
    canClose: canCloseViaEscape,
  });
  useEffect(() => {
    let disposed = false;
    async function createFreshSession() {
      const response = await fetchJson<ApiResponse<DownloadCropSession>>("/workflows/download-crop/session", {
        method: "POST",
        body: JSON.stringify({ launch_origin: launchOrigin }),
      });
      return response.data;
    }
    async function bootstrapSession() {
      try {
        const data = sessionId
          ? (
              await fetchJson<ApiResponse<DownloadCropSession>>(
                `/workflows/download-crop/${sessionId}`,
              )
            ).data
          : await createFreshSession();
        if (disposed) {
          return;
        }
        applySessionSnapshot(data);
      } catch (reason) {
        if (sessionId) {
          try {
            const fallbackSession = await createFreshSession();
            if (disposed) {
              return;
            }
            const restoreMessage =
              reason instanceof Error ? reason.message : "Không khôi phục được phiên trước.";
            applySessionSnapshot(fallbackSession, {
              overrideError: `Không khôi phục được phiên trước, đã tạo phiên mới. ${restoreMessage}`,
            });
            return;
          } catch (fallbackReason) {
            if (disposed) {
              return;
            }
            setError(
              fallbackReason instanceof Error
                ? fallbackReason.message
                : "Không khởi tạo được phiên tải ảnh.",
            );
            setBusyState("idle");
            return;
          }
        }
        if (disposed) {
          return;
        }
        setError(reason instanceof Error ? reason.message : "Không khởi tạo được phiên tải ảnh.");
        setBusyState("idle");
      }
    }
    void bootstrapSession();
    return () => {
      disposed = true;
    };
  }, [applySessionSnapshot, launchOrigin, sessionId]);
  useEffect(() => {
    try {
      const saved = localStorage.getItem(HAPPYMH_COOKIE_STORAGE_KEY);
      if (saved) {
        setHappymhCookieHeader(saved);
      }
    } catch {
      /* ignore */
    }
  }, []);
  const refreshSeriesList = useCallback(async (preferredSeriesId?: string) => {
    return requestDeduplicator.dedupe("series-list", async () => {
      try {
        setSeriesBusyState("loading");
        setSeriesLoadError("");
        const response = await fetchJsonCached<ApiResponse<DownloadSeries[]>>(
          "/workflows/download-crop/series",
          { cacheTtl: 15000 }
        );
        const seriesItems = response.data ?? [];
        setSeriesList(seriesItems);
        setSelectedSeriesId((current) => {
          if (preferredSeriesId && seriesItems.some((item) => item.id === preferredSeriesId)) {
            return preferredSeriesId;
          }
          if (current && seriesItems.some((item) => item.id === current)) {
            return current;
          }
          return seriesItems[0]?.id ?? "";
        });
        if (!seriesItems.length) {
          setShowCreateSeries(true);
        }
      } catch (reason) {
        setSeriesLoadError(
          reason instanceof Error ? reason.message : "Không tải được danh sách truyện.",
        );
      } finally {
        setSeriesBusyState("idle");
      }
    });
  }, []);
  const refreshSelectedSeries = useCallback(async (seriesId: string) => {
    return requestDeduplicator.dedupe(`series-detail-${seriesId}`, async () => {
      try {
        setSeriesBusyState("loading");
        setSeriesLoadError("");
        const [seriesResponse, chaptersResponse] = await Promise.all([
          fetchJsonCached<ApiResponse<DownloadSeries>>(
            `/workflows/download-crop/series/${seriesId}`,
            { cacheTtl: 10000 },
          ),
          fetchJsonCached<ApiResponse<DownloadSeriesChapter[]>>(
            `/workflows/download-crop/series/${seriesId}/chapters`,
            { cacheTtl: 10000 },
          ),
        ]);
        setSelectedSeries(seriesResponse.data);
        setSelectedSeriesChapters(chaptersResponse.data ?? []);
        return seriesResponse.data;
      } catch (reason) {
        setSeriesLoadError(
          reason instanceof Error ? reason.message : "Không tải được chi tiết truyện.",
        );
        return null;
      } finally {
        setSeriesBusyState("idle");
      }
    });
  }, []);
  useEffect(() => {
    if (!seriesList.length) {
      void refreshSeriesList();
    }
  }, [seriesList.length]);
  useEffect(() => {
    if (selectedSeriesId && !showCreateSeries) {
      void refreshSelectedSeries(selectedSeriesId);
    }
  }, [selectedSeriesId, showCreateSeries, refreshSelectedSeries]);
  useEffect(() => {
    if (selectedSeries && !showCreateSeries && !linkEditMode) {
      const nextUrl = selectedSeries.next_url?.trim() || selectedSeries.seed_url?.trim() || "";
      setSourceUrl(nextUrl);
    }
  }, [selectedSeries, showCreateSeries, linkEditMode]);
  useEffect(() => {
    if (busyState !== "download" || !session?.session_id) {
      return;
    }
    let cancelled = false;
    async function tick() {
      if (cancelled || !session?.session_id) {
        return;
      }
      try {
        const r = await fetchJson<ApiResponse<DownloadCropSession>>(
          `/workflows/download-crop/${session.session_id}`,
        );
        if (cancelled) {
          return;
        }
        if (r.data.status === "downloading") {
          setLiveDownloadProgress(r.data.download_progress ?? null);
        } else {
          applySessionSnapshot(r.data);
          if (r.data.status !== "downloading" && r.data.series_id) {
            if (r.data.series_id !== lastRefreshedSeriesIdRef.current) {
              lastRefreshedSeriesIdRef.current = r.data.series_id;
              void refreshSeriesList(r.data.series_id);
              void refreshSelectedSeries(r.data.series_id);
            }
          }
        }
      } catch {
        /* ignore poll errors */
      }
    }
    const id = window.setInterval(() => void tick(), 2000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [applySessionSnapshot, busyState, refreshSelectedSeries, refreshSeriesList, session?.session_id]);
  async function handleCreateSeries() {
    const name = newSeriesName.trim();
    const link = sourceUrl.trim();
    if (!name) {
      setError("Nhập tên truyện mới.");
      return null;
    }
    if (!link) {
      setError("Nhập link chương đầu hoặc link hiện tại của truyện.");
      return null;
    }
    try {
      setSeriesBusyState("creating");
      setError("");
      const response = await fetchJson<ApiResponse<DownloadSeries>>("/workflows/download-crop/series", {
        method: "POST",
        body: JSON.stringify({ name, source_url: link }),
      });
      const created = response.data;
      apiCache.clear("/workflows/download-crop/series");
      setShowCreateSeries(false);
      setLinkEditMode(false);
      setNewSeriesName("");
      setSelectedSeriesId(created.id);
      await refreshSeriesList(created.id);
      await refreshSelectedSeries(created.id);
      // newSeriesSaveDir cố tình không reset ở đây — handleStartDownload còn dùng để lock save_dir.
      return created;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không tạo được truyện mới.");
      return null;
    } finally {
      setSeriesBusyState("idle");
    }
  }
  async function handleUpdateSelectedSeriesLink() {
    if (!selectedSeriesId) {
      setError("Chưa chọn truyện để cập nhật link.");
      return null;
    }
    if (!sourceUrl.trim()) {
      setError("Nhập link chương để cập nhật.");
      return null;
    }
    try {
      setSeriesBusyState("updating");
      setError("");
      const response = await fetchJson<ApiResponse<DownloadSeries>>(
        `/workflows/download-crop/series/${selectedSeriesId}/link`,
        {
          method: "POST",
          body: JSON.stringify({ source_url: sourceUrl.trim() }),
        },
      );
      const updated = response.data;
      apiCache.clear("/workflows/download-crop/series");
      apiCache.clear(`/workflows/download-crop/series/${selectedSeriesId}`);
      setLinkEditMode(false);
      await refreshSeriesList(updated.id);
      await refreshSelectedSeries(updated.id);
      return updated;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không cập nhật được link truyện.");
      return null;
    } finally {
      setSeriesBusyState("idle");
    }
  }
  async function handleDeleteSeries(series: DownloadSeries) {
    try {
      setSeriesBusyState("deleting");
      setError("");
      await fetchJson<ApiResponse<DownloadSeries>>(`/workflows/download-crop/series/${series.id}`, {
        method: "DELETE",
      });
      apiCache.clear("/workflows/download-crop/series");
      apiCache.clear(`/workflows/download-crop/series/${series.id}`);
      apiCache.clear(`/workflows/download-crop/series/${series.id}/chapters`);
      setConfirmDeleteSeries(null);
      const remainingSeries = seriesList.filter((item) => item.id !== series.id);
      setSeriesList(remainingSeries);
      const shouldRemoveCurrentSelection = selectedSeriesId === series.id;
      const preservedSeriesId =
        !shouldRemoveCurrentSelection &&
        selectedSeriesId &&
        remainingSeries.some((item) => item.id === selectedSeriesId)
          ? selectedSeriesId
          : "";
      const nextSeriesId = preservedSeriesId || remainingSeries[0]?.id || "";
      if (nextSeriesId) {
        activateSeries(nextSeriesId);
      } else {
        activateCreateSeries();
      }
      await refreshSeriesList(nextSeriesId || undefined);
      if (nextSeriesId) {
        await refreshSelectedSeries(nextSeriesId);
      } else {
        setSelectedSeries(null);
        setSelectedSeriesChapters([]);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không xóa được truyện.");
    } finally {
      setSeriesBusyState("idle");
    }
  }
  async function handleStartDownload() {
    if (!session) {
      return;
    }
    let activeSeries =
      selectedSeries ||
      (!showCreateSeries && selectedSeriesId
        ? seriesList.find((item) => item.id === selectedSeriesId) || null
        : null);
    if (showCreateSeries) {
      activeSeries = await handleCreateSeries();
      if (!activeSeries) {
        return;
      }
    } else if (!activeSeries) {
      setError("Chọn truyện ở danh sách bên trái hoặc thêm truyện mới.");
      return;
    } else if (linkEditMode || activeSeries.status === "needs_link_update") {
      activeSeries = await handleUpdateSelectedSeriesLink();
      if (!activeSeries) {
        return;
      }
    }
    const resolvedSourceUrl = sourceUrl.trim() || activeSeries?.next_url?.trim() || "";
    if (!resolvedSourceUrl) {
      setError("Chưa có link chương hợp lệ để bắt đầu tải.");
      return;
    }
    try {
      completedDownloadSessionRef.current = null;
      setLiveDownloadProgress({
        phase: "downloading",
        message: "Đang bắt đầu tải truyện...",
        percent: 5,
      });
      setBusyState("download");
      setError("");
      const response = await fetchJson<ApiResponse<DownloadCropSession>>(
        `/workflows/download-crop/${session.session_id}/download`,
        {
          method: "POST",
          body: JSON.stringify({
            save_dir: newSeriesSaveDir.trim() || null,
            source_url: resolvedSourceUrl,
            series_id: activeSeries?.id ?? null,
            auto_next: Math.max(0, chapterCount - 1),
            allow_url_increment: allowUrlIncrement,
            browser_cookie_header: happymhCookieHeader.trim() ? happymhCookieHeader.trim() : null,
          }),
          timeout: NO_TIMEOUT,
        },
      );
      const pendingSaveDir = newSeriesSaveDir.trim();
      let snapshot = response.data;
      if (pendingSaveDir && snapshot.status === "downloaded" && snapshot.downloaded_count > 0) {
        try {
          const lockResponse = await fetchJson<ApiResponse<DownloadCropSession>>(
            `/workflows/download-crop/${session.session_id}/crop/save-dir`,
            {
              method: "POST",
              body: JSON.stringify({ save_dir: pendingSaveDir }),
            },
          );
          snapshot = lockResponse.data;
        } catch {
          /* save-dir lock is best-effort; user can still pick later */
        }
        setNewSeriesSaveDir("");
      }
      applySessionSnapshot(snapshot);
      showToast.success(
        `Đã tải xong ${snapshot.downloaded_count ?? 0} chap.`,
      );
      if (activeSeries?.id) {
        await refreshSeriesList(activeSeries.id);
        await refreshSelectedSeries(activeSeries.id);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Tải xuống thất bại.");
    } finally {
      setLiveDownloadProgress(null);
      setBusyState("idle");
    }
  }
  async function handleSaveDownloadsOnly() {
    if (!session) {
      return;
    }
    try {
      let targetDir = session.crop_draft?.save_dir?.trim() || "";
      if (!targetDir) {
        const desktop = requireDesktopBridge("Chọn thư mục lưu");
        const result = await desktop.browseDirectory();
        if (!result.ok || !result.path) {
          return;
        }
        targetDir = result.path;
      }
      setBusyState("finalize");
      setError("");
      await fetchJson<ApiResponse<{ saved_dir?: string }>>(
        `/workflows/download-crop/${session.session_id}/finalize`,
        {
          method: "POST",
          body: JSON.stringify({
            target_mode: "save_downloads_only",
            save_dir: targetDir,
            project_name: null,
            project_path: null,
          }),
          timeout: 10 * 60 * 1000,
        },
      );
      showToast.success(`Đã lưu ảnh gốc vào thư mục: ${formatPath(targetDir)}`);
      onSavedDownloadsOnly?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không lưu được ảnh.");
    } finally {
      setBusyState("idle");
    }
  }
  const sourceUrlReadOnly =
    Boolean(selectedSeries) &&
    !showCreateSeries &&
    !linkEditMode &&
    selectedSeries?.status !== "needs_link_update";
  const selectedSeriesNeedsAttention =
    selectedSeries?.status === "needs_link_update" || selectedSeries?.status === "error";
  const controlsDisabled =
    busyState !== "idle" ||
    seriesBusyState === "creating" ||
    seriesBusyState === "updating" ||
    seriesBusyState === "deleting";
  const missingSeriesSelection = !showCreateSeries && !selectedSeriesId;
  const startDisabled = controlsDisabled || missingSeriesSelection;
  const isHappymhUrl =
    sourceUrl.toLowerCase().includes("happymh") ||
    (selectedSeries?.next_url || "").toLowerCase().includes("happymh") ||
    (selectedSeries?.seed_url || "").toLowerCase().includes("happymh");
  function activateCreateSeries() {
    setShowCreateSeries(true);
    setSelectedSeriesId("");
    setSelectedSeries(null);
    setSelectedSeriesChapters([]);
    setConfirmDeleteSeries(null);
    setLinkEditMode(false);
    setSourceUrl("");
    setNewSeriesName("");
    setNewSeriesSaveDir("");
    setChapterCount(1);
    setError("");
  }
  function activateSeries(seriesId: string) {
    setShowCreateSeries(false);
    setConfirmDeleteSeries(null);
    setLinkEditMode(false);
    setSelectedSeriesId(seriesId);
    fetchJson(`/workflows/download-crop/series/${seriesId}/touch`, { method: "POST" }).catch(() => {});
  }
  const filteredSeriesList = seriesSearch.trim()
    ? seriesList.filter((s) => s.name.toLowerCase().includes(seriesSearch.toLowerCase()))
    : seriesList;
  return (
    <div
      className={isStandalone ? "download-tool-standalone-root" : "modal-shell modal-overlay"}
      role={isStandalone ? undefined : "presentation"}
      onClick={isStandalone || confirmDeleteSeries ? undefined : requestClose}
    >
      <div
        ref={dialogPanelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="download-modal-title"
        className={`modal-panel modal-content modern-popup download-crop-modal download-crop-modal--tool download-tool-v2${
          isStandalone ? " download-crop-modal--standalone-window" : ""
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        {/* ===== Window Title Bar ===== */}
        <div className="download-window-titlebar">
          <div className="download-window-title-left">
            <BookOpen size={16} weight="regular" aria-hidden />
            <span id="download-modal-title" className="download-window-title-text">
              Tải ảnh chương {selectedSeries && !showCreateSeries ? `· ${selectedSeries.name}` : ""}
            </span>
          </div>
          {!isStandalone ? (
            <button
              type="button"
              className="download-window-close-btn"
              onClick={requestClose}
              aria-label="Đóng"
            >
              <X size={16} weight="bold" />
            </button>
          ) : null}
        </div>
        {/* ===== Banners (chỉ pin khi cần action) ===== */}
        {error ? (
          <div className={`${getDownloadErrorBannerClassName(error)} download-tool-v2-banner`}>
            {error}
          </div>
        ) : null}
        {seriesLoadError && session ? (
          <div className="download-crop-banner error download-tool-v2-banner">{seriesLoadError}</div>
        ) : null}
        {/* ===== Body 2 cột ===== */}
        {!session && busyState === "session" ? (
          <div className="download-tool-v2-loading">
            <Spinner size={20} />
            <span>Đang khởi tạo phiên…</span>
          </div>
        ) : (
          <div className="download-tool-v2-body">
            {/* ----- Cột trái: Library ----- */}
            <aside className="download-tool-v2-library" aria-label="Danh sách truyện">

              <button
                type="button"
                className={`download-tool-v2-library-add${showCreateSeries ? " is-active" : ""}`}
                onClick={() => activateCreateSeries()}
                disabled={controlsDisabled}
              >
                <Plus size={iconSize.sm} weight={iconWeight.regular} aria-hidden />
                <span>Thêm truyện mới</span>
              </button>
              <div className="download-tool-v2-library-list" role="list">
                {seriesBusyState === "loading" && seriesList.length === 0 ? (
                  <>
                    <Skeleton height={48} />
                    <Skeleton height={48} />
                    <Skeleton height={48} />
                  </>
                ) : filteredSeriesList.length === 0 ? (
                  <div className="download-tool-v2-library-empty">
                    {seriesSearch.trim()
                      ? "Không tìm thấy truyện khớp tên."
                      : "Chưa có truyện nào. Bấm \"Thêm truyện mới\" để bắt đầu."}
                  </div>
                ) : (
                  filteredSeriesList.map((series) => {
                    const isActive = !showCreateSeries && selectedSeriesId === series.id;
                    const needsAttention = series.status !== "ready";
                    const lastChap = series.last_chapter_label
                      ? `Chap ${series.last_chapter_label}`
                      : "Chưa tải";
                    return (
                      <div
                        key={series.id}
                        role="listitem"
                        className={`download-tool-v2-library-item${isActive ? " is-active" : ""}${
                          needsAttention ? " needs-attention" : ""
                        }`}
                      >
                        <button
                          type="button"
                          className="download-tool-v2-library-item-main"
                          onClick={() => activateSeries(series.id)}
                          disabled={controlsDisabled}
                          title={series.last_error || series.name}
                        >
                          <span
                            className={`download-tool-v2-library-dot dot-${needsAttention ? "warn" : "ready"}`}
                            aria-hidden
                          />
                          <span className="download-tool-v2-library-item-text">
                            <span className="download-tool-v2-library-item-name">{series.name}</span>
                            <span className="download-tool-v2-library-item-meta">
                              {lastChap} · {series.chapter_count} chap
                            </span>
                          </span>
                          {needsAttention ? (
                            <Warning size={iconSize.sm} weight={iconWeight.fill} aria-hidden />
                          ) : null}
                        </button>
                        <button
                          type="button"
                          className="download-tool-v2-library-item-delete"
                          onClick={(e) => {
                            e.stopPropagation();
                            setConfirmDeleteSeries(series);
                          }}
                          disabled={controlsDisabled}
                          aria-label={`Xóa truyện ${series.name}`}
                          title="Xóa truyện"
                        >
                          <Trash size={iconSize.sm} weight={iconWeight.regular} aria-hidden />
                        </button>
                      </div>
                    );
                  })
                )}
              </div>
              <div className="download-tool-v2-library-footer">
                {seriesList.length} truyện
              </div>
            </aside>
            {/* ----- Cột phải: Detail ----- */}
            <section className="download-tool-v2-detail" aria-label="Chi tiết truyện">
              {showCreateSeries ? (
                <div className="download-tool-v2-detail-pane">
                  <div className="download-tool-v2-compact-fields">
                    <div className="input-group-modern">
                      <label htmlFor="download-series-name">Tên truyện</label>
                      <input
                        id="download-series-name"
                        type="text"
                        value={newSeriesName}
                        onChange={(e) => setNewSeriesName(e.target.value)}
                        placeholder="Ví dụ: Solo Leveling"
                        autoComplete="off"
                      />
                    </div>
                    <div className="input-group-modern">
                      <label htmlFor="download-modal-url">Link chap bắt đầu & Số chap</label>
                      <div className="download-link-count-row">
                        <input
                          id="download-modal-url"
                          type="text"
                          placeholder="https://…"
                          value={sourceUrl}
                          onChange={(e) => setSourceUrl(e.target.value)}
                          autoComplete="off"
                          className="download-link-flex-input"
                        />
                        <div className="download-count-chip-wrap">
                          <span className="download-count-chip-label">Tải</span>
                          <input
                            id="download-modal-chapter-count-new"
                            type="text"
                            inputMode="numeric"
                            value={chapterCount === 0 ? "" : chapterCount}
                            onFocus={(e) => e.target.select()}
                            onChange={(e) => {
                              const val = e.target.value;
                              if (val === "") {
                                setChapterCount(0);
                              } else {
                                const num = parseInt(val, 10);
                                if (!isNaN(num)) {
                                  setChapterCount(Math.min(50, Math.max(1, num)));
                                }
                              }
                            }}
                            onBlur={() => {
                              if (chapterCount < 1) setChapterCount(1);
                            }}
                            className="download-count-clean-input"
                          />
                          <span className="download-count-chip-label">chap</span>
                        </div>
                      </div>
                    </div>
                    <div className="input-group-modern">
                      <label htmlFor="download-series-save-dir">Vị trí lưu ảnh</label>
                      <div className="download-tool-v2-browse-row">
                        <input
                          id="download-series-save-dir"
                          type="text"
                          placeholder="Chọn thư mục lưu…"
                          value={newSeriesSaveDir}
                          readOnly
                        />
                        <Button
                          type="button"
                          variant="ghost"
                          onClick={async () => {
                            try {
                              const desktop = requireDesktopBridge("Chọn thư mục lưu");
                              const result = await desktop.browseDirectory();
                              if (result.ok && result.path) {
                                setNewSeriesSaveDir(result.path);
                              }
                            } catch { /* ignore */ }
                          }}
                          disabled={controlsDisabled}
                        >
                          Chọn…
                        </Button>
                      </div>
                    </div>
                  </div>
                </div>
              ) : selectedSeries ? (
                <div className="download-tool-v2-detail-pane">
                  <div className="download-tool-v2-compact-fields">
                    <div className="input-group-modern">
                      <div className="download-tool-v2-link-label-row">
                        <label htmlFor="download-modal-url">
                          {linkEditMode ? "Cập nhật link chap" : "Link chap sẽ tải & Số chap"}
                        </label>
                        <div className="download-tool-v2-link-actions">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => setLinkEditMode((v) => !v)}
                            disabled={controlsDisabled}
                          >
                            {linkEditMode ? "Hủy" : "Sửa link"}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => setConfirmDeleteSeries(selectedSeries)}
                            disabled={controlsDisabled}
                          >
                            Xóa
                          </Button>
                        </div>
                      </div>
                      <div className="download-link-count-row">
                        <input
                          id="download-modal-url"
                          type="text"
                          placeholder="https://…"
                          value={sourceUrl}
                          onChange={(e) => setSourceUrl(e.target.value)}
                          readOnly={sourceUrlReadOnly}
                          autoComplete="off"
                          className="download-link-flex-input"
                        />
                        <div className="download-count-chip-wrap">
                          <span className="download-count-chip-label">Tải</span>
                          <input
                            id="download-modal-chapter-count"
                            type="text"
                            inputMode="numeric"
                            value={chapterCount === 0 ? "" : chapterCount}
                            onFocus={(e) => e.target.select()}
                            onChange={(e) => {
                              const val = e.target.value;
                              if (val === "") {
                                setChapterCount(0);
                              } else {
                                const num = parseInt(val, 10);
                                if (!isNaN(num)) {
                                  setChapterCount(Math.min(50, Math.max(1, num)));
                                }
                              }
                            }}
                            onBlur={() => {
                              if (chapterCount < 1) setChapterCount(1);
                            }}
                            className="download-count-clean-input"
                          />
                          <span className="download-count-chip-label">chap</span>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* History */}
                  {selectedSeriesChapters.length > 0 ? (
                    <div className="download-tool-v2-history">
                      <div className="download-tool-v2-history-head">
                        <h4>Lịch sử tải ({selectedSeriesChapters.length} chap)</h4>
                      </div>
                      <div className="download-tool-v2-history-list">
                        {selectedSeriesChapters.map((chapter) => (
                          <div key={chapter.id} className="download-tool-v2-history-row">
                            <span className="download-tool-v2-history-row-title">
                              {chapter.chapter_label || "Không rõ chap"}
                            </span>
                            <span className="download-tool-v2-history-row-meta">
                              {chapter.image_count} ảnh · {formatChapterStatusLabel(chapter.status)} ·{" "}
                              {formatHistoryTimestamp(chapter.created_at)}
                            </span>
                            {chapter.source_url ? (
                              <button
                                type="button"
                                className="download-tool-v2-history-row-link"
                                onClick={() => openExternalUrl(chapter.source_url!)}
                                title="Mở link"
                              >
                                Mở
                              </button>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              ) : (
                <div className="download-tool-v2-detail-empty">
                  <BookOpen size={iconSize.xl} weight={iconWeight.regular} aria-hidden />
                  <p>Chọn một truyện ở cột bên trái để bắt đầu tải.</p>
                </div>
              )}

              {/* Cookie cho site cần đăng nhập (happymh) — state đã có từ trước
                  nhưng không bao giờ có UI nhập nên tính năng chết hoàn toàn */}
              {isHappymhUrl ? (
                <div className="input-group-modern download-tool-v2-cookie-field">
                  <label htmlFor="download-happymh-cookie">
                    Cookie happymh (nếu trang chặn tải)
                  </label>
                  <TextArea
                    id="download-happymh-cookie"
                    value={happymhCookieHeader}
                    onChange={(e) => {
                      const next = e.target.value;
                      setHappymhCookieHeader(next);
                      try {
                        if (next.trim()) {
                          localStorage.setItem(HAPPYMH_COOKIE_STORAGE_KEY, next);
                        } else {
                          localStorage.removeItem(HAPPYMH_COOKIE_STORAGE_KEY);
                        }
                      } catch {
                        /* ignore quota / private mode */
                      }
                    }}
                    placeholder="Dán cookie từ trình duyệt (F12 → Network → Request Headers → Cookie)"
                    rows={2}
                  />
                </div>
              ) : null}

              {/* Sticky CTA */}
              <div className="download-tool-v2-cta">
                {busyState === "download" && liveDownloadProgress ? (
                  <div className="download-tool-v2-progress" role="status" aria-live="polite">
                    <div className="download-tool-v2-progress-label">
                      <Spinner size={14} />
                      <span>{liveDownloadProgress.message || "Đang tải…"}</span>
                    </div>
                    <div
                      className="download-tool-v2-progress-track"
                      role="progressbar"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={Math.max(0, Math.min(100, liveDownloadProgress.percent ?? 0))}
                    >
                      <div
                        className="download-tool-v2-progress-fill"
                        style={{
                          width: `${Math.max(0, Math.min(100, liveDownloadProgress.percent ?? 0))}%`,
                        }}
                      />
                    </div>
                  </div>
                ) : null}
                <div className="download-tool-v2-cta-row">
                  <Button type="button" variant="ghost" onClick={requestClose}>
                    Hủy
                  </Button>
                  {/* Handoff sang tool cắt — trước đây DownloadAfterPanel là dead code,
                      sau khi tải xong không có đường vào Cắt ảnh ghép */}
                  {!showCreateSeries &&
                  session?.status === "downloaded" &&
                  (session.downloaded_count ?? 0) > 0 ? (
                    <>
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() => void handleSaveDownloadsOnly()}
                        disabled={controlsDisabled}
                        title="Copy ảnh gốc (chưa cắt) ra thư mục khác"
                      >
                        Lưu ảnh thô
                      </Button>
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => onChooseCrop(session.session_id)}
                        disabled={controlsDisabled}
                        title="Mở công cụ cắt ảnh ghép cho phiên này"
                      >
                        Cắt ảnh ghép
                      </Button>
                    </>
                  ) : null}
                  <Button
                    type="button"
                    variant="primary"
                    onClick={() => void handleStartDownload()}
                    disabled={startDisabled}
                    loading={busyState === "download"}
                  >
                    {showCreateSeries ? "Bắt đầu tải" : "Tải tiếp"}
                  </Button>
                </div>
              </div>
            </section>
          </div>
        )}

        {confirmDeleteSeries ? (
          <ConfirmModal
            title={`Xóa "${confirmDeleteSeries.name}"?`}
            message="Sau khi xóa, bạn không thể khôi phục được. Lịch sử tải chap của truyện cũng sẽ bị xóa. Ảnh đã tải sẽ KHÔNG bị mất."
            open
            confirmLabel="Xóa"
            cancelLabel="Hủy"
            onConfirm={() => void handleDeleteSeries(confirmDeleteSeries)}
            onCancel={() => setConfirmDeleteSeries(null)}
            danger
          />
        ) : null}
      </div>
    </div>
  );
}

