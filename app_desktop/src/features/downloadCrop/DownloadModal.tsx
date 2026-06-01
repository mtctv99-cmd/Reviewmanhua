import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, DotsThree, MagnifyingGlass, Plus, Trash, Warning, X } from "@phosphor-icons/react";

import { fetchJson, NO_TIMEOUT, openExternalUrl, requireDesktopBridge } from "../../api/client";
import { fetchJsonCached, requestDeduplicator } from "../../utils/requestCache";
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

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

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
const PHASE_AFTER = "after_download";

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
  const [phase, setPhase] = useState<typeof PHASE_FORM | typeof PHASE_AFTER>(PHASE_FORM);
  const [busyState, setBusyState] = useState<"idle" | "session" | "download" | "finalize">("session");
  const [error, setError] = useState("");

  const [sourceUrl, setSourceUrl] = useState("");
  const [chapterCount, setChapterCount] = useState(1);
  const [headless, setHeadless] = useState(false);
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
      setPhase(
        nextSession.status === "downloaded" && nextSession.downloaded_count > 0
          ? PHASE_AFTER
          : PHASE_FORM,
      );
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
      setConfirmDeleteSeries(null);

      const remainingSeries = seriesList.filter((item) => item.id !== series.id);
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
      setLiveDownloadProgress(null);
      setBusyState("download");
      setError("");
      const response = await fetchJson<ApiResponse<DownloadCropSession>>(
        `/workflows/download-crop/${session.session_id}/download`,
        {
          method: "POST",
          body: JSON.stringify({
            source_url: resolvedSourceUrl,
            series_id: activeSeries?.id ?? null,
            auto_next: Math.max(0, chapterCount - 1),
            headless,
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
      onClose();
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
        {/* ===== Header ===== */}
        <div className="download-tool-v2-header">
          <div className="download-tool-v2-header-left">
            <BookOpen size={iconSize.lg} weight={iconWeight.regular} aria-hidden />
            <div>
              <h2 id="download-modal-title" className="download-tool-v2-title">
                Tải truyện
              </h2>
              {selectedSeries && !showCreateSeries ? (
                <p className="download-tool-v2-subtitle">{selectedSeries.name}</p>
              ) : showCreateSeries ? (
                <p className="download-tool-v2-subtitle">Thêm truyện mới</p>
              ) : (
                <p className="download-tool-v2-subtitle download-tool-v2-subtitle--muted">
                  Chọn truyện ở cột bên trái
                </p>
              )}
            </div>
          </div>
          {!isStandalone ? (
            <button
              type="button"
              className="close-btn close-btn--compact modal-close"
              onClick={requestClose}
              aria-label="Đóng"
            >
              <X size={iconSize.md} weight={iconWeight.regular} />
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
              <div className="download-tool-v2-library-search">
                <MagnifyingGlass size={iconSize.sm} weight={iconWeight.regular} aria-hidden />
                <input
                  type="text"
                  placeholder="Tìm truyện…"
                  value={seriesSearch}
                  onChange={(e) => setSeriesSearch(e.target.value)}
                  aria-label="Tìm truyện"
                />
              </div>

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
              {phase === PHASE_AFTER && session ? (
                <DownloadAfterPanel
                  session={session}
                  seriesName={selectedSeries?.name}
                  onCrop={() => onChooseCrop(session.session_id)}
                  onSave={() => void handleSaveDownloadsOnly()}
                  onContinue={() => setPhase(PHASE_FORM)}
                  busy={busyState === "finalize"}
                />
              ) : showCreateSeries ? (
                <div className="download-tool-v2-detail-pane">
                  <h3 className="download-tool-v2-detail-title">Tạo truyện mới</h3>
                  <p className="download-tool-v2-detail-lead">
                    Lưu một lần, lần sau chỉ cần chọn rồi tải tiếp.
                  </p>
                  <div className="download-tool-v2-fields">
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
                      <label htmlFor="download-modal-url">Link chap đầu hoặc chap hiện tại</label>
                      <input
                        id="download-modal-url"
                        type="text"
                        placeholder="https://…"
                        value={sourceUrl}
                        onChange={(e) => setSourceUrl(e.target.value)}
                        autoComplete="off"
                      />
                    </div>
                    <div className="download-tool-v2-counter-row">
                      <label htmlFor="download-modal-chapter-count-new">Tải</label>
                      <input
                        id="download-modal-chapter-count-new"
                        type="number"
                        min={1}
                        max={50}
                        value={chapterCount}
                        onChange={(e) => {
                          const next = Number(e.target.value || 1);
                          setChapterCount(Math.min(50, Math.max(1, next)));
                        }}
                      />
                      <span className="download-form-hint">chap (tối đa 50)</span>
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
                  <header className="download-tool-v2-detail-head">
                    <div>
                      <h3 className="download-tool-v2-detail-title">{selectedSeries.name}</h3>
                      <p className="download-tool-v2-detail-lead">
                        {selectedSeries.status === "ready"
                          ? "Tool sẽ tự dùng link chap kế tiếp đã lưu."
                          : "Tool không suy ra được chap tiếp theo. Hãy cập nhật link."}
                      </p>
                    </div>
                    <span
                      className={`download-tool-v2-status-pill ${
                        selectedSeries.status === "ready" ? "ready" : "warning"
                      }`}
                    >
                      {selectedSeries.status === "ready" ? "Sẵn sàng" : "Cần sửa"}
                    </span>
                  </header>

                  <div className="download-tool-v2-fields">
                    <div className="input-group-modern">
                      <label htmlFor="download-modal-url">
                        {linkEditMode || selectedSeriesNeedsAttention
                          ? "Cập nhật link chap"
                          : "Link chap sẽ tải"}
                      </label>
                      <input
                        id="download-modal-url"
                        type="text"
                        placeholder="https://…"
                        value={sourceUrl}
                        onChange={(e) => setSourceUrl(e.target.value)}
                        readOnly={sourceUrlReadOnly}
                        autoComplete="off"
                      />
                      {isHappymhUrl ? (
                        <p className="download-form-hint">
                          HappyMH: nếu bị Cloudflare, tắt headless hoặc dán cookie ở "Nâng cao".
                        </p>
                      ) : null}
                    </div>

                    <div className="download-tool-v2-counter-row">
                      <label htmlFor="download-modal-chapter-count">Tải</label>
                      <input
                        id="download-modal-chapter-count"
                        type="number"
                        min={1}
                        max={50}
                        value={chapterCount}
                        onChange={(e) => {
                          const next = Number(e.target.value || 1);
                          setChapterCount(Math.min(50, Math.max(1, next)));
                        }}
                      />
                      <span className="download-form-hint">chap (tối đa 50)</span>
                      <div className="download-tool-v2-counter-spacer" />
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() => setLinkEditMode((v) => !v)}
                        disabled={controlsDisabled}
                      >
                        {linkEditMode ? "Hủy sửa link" : "Sửa link"}
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() => setConfirmDeleteSeries(selectedSeries)}
                        disabled={controlsDisabled}
                      >
                        Xóa
                      </Button>
                    </div>
                  </div>

                  <details className="download-advanced">
                    <summary className="download-advanced-summary">Tùy chọn nâng cao</summary>
                    <div className="download-advanced-body">
                      <label className="download-crop-toggle">
                        <input
                          type="checkbox"
                          checked={headless}
                          onChange={(e) => setHeadless(e.target.checked)}
                        />
                        <span>Trình duyệt headless</span>
                      </label>
                      <label className="download-crop-toggle">
                        <input
                          type="checkbox"
                          checked={allowUrlIncrement}
                          onChange={(e) => setAllowUrlIncrement(e.target.checked)}
                        />
                        <span>Tự tăng số chương trong URL</span>
                      </label>
                      <div className="input-group-modern">
                        <label htmlFor="download-happymh-cookie">Cookie HappyMH (tùy chọn)</label>
                        <TextArea
                          id="download-happymh-cookie"
                          value={happymhCookieHeader}
                          onChange={(e) => {
                            const next = e.target.value;
                            setHappymhCookieHeader(next);
                            try {
                              localStorage.setItem(HAPPYMH_COOKIE_STORAGE_KEY, next);
                            } catch {
                              /* ignore */
                            }
                          }}
                          placeholder="tên=giá_trị; tên2=giá_trị2"
                          rows={2}
                          autoComplete="off"
                        />
                      </div>
                    </div>
                  </details>

                  {/* History */}
                  {selectedSeriesChapters.length > 0 ? (
                    <div className="download-tool-v2-history">
                      <div className="download-tool-v2-history-head">
                        <h4>Lịch sử tải</h4>
                        <span>{selectedSeriesChapters.length} chap</span>
                      </div>
                      <div className="download-tool-v2-history-list">
                        {selectedSeriesChapters.slice(0, 6).map((chapter) => (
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

              {/* Sticky CTA */}
              {phase !== PHASE_AFTER ? (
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
                    <Button
                      type="button"
                      variant="primary"
                      onClick={() => void handleStartDownload()}
                      disabled={startDisabled}
                      loading={busyState === "download"}
                    >
                      {showCreateSeries ? "Lưu & Tải" : "Tải tiếp"}
                    </Button>
                  </div>
                </div>
              ) : null}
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

type DownloadAfterPanelProps = {
  session: DownloadCropSession;
  seriesName?: string;
  onCrop: () => void;
  onSave: () => void;
  onContinue: () => void;
  busy: boolean;
};

function DownloadAfterPanel({ session, seriesName, onCrop, onSave, onContinue, busy }: DownloadAfterPanelProps) {
  const sizeMb =
    typeof session.file_size_bytes === "number"
      ? (session.file_size_bytes / 1024 / 1024).toFixed(1)
      : "0.0";
  return (
    <div className="download-tool-v2-after">
      <div className="download-tool-v2-after-head">
        <h3>Tải xong{seriesName ? ` · ${seriesName}` : ""}</h3>
        <p>Bạn muốn làm gì tiếp theo?</p>
      </div>
      <div className="download-tool-v2-after-stats">
        <div>
          <strong>{session.downloaded_count}</strong>
          <span>chap đã tải</span>
        </div>
        <div>
          <strong>{sizeMb}</strong>
          <span>MB</span>
        </div>
      </div>
      <div className="download-tool-v2-after-actions">
        <Button type="button" variant="primary" onClick={onCrop} disabled={busy}>
          Cắt ảnh ghép
        </Button>
        <Button type="button" variant="secondary" onClick={onSave} loading={busy}>
          Lưu ảnh thô
        </Button>
        <Button type="button" variant="ghost" onClick={onContinue} disabled={busy}>
          Tải tiếp
        </Button>
      </div>
    </div>
  );
}
