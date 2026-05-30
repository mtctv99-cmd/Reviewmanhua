import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, DotsThree, Plus, Trash, Warning, X } from "@phosphor-icons/react";

import { fetchJson, NO_TIMEOUT, openExternalUrl, requireDesktopBridge } from "../../api/client";
import { fetchJsonCached, requestDeduplicator } from "../../utils/requestCache";
import { Button, ConfirmModal, Modal, Skeleton, TextArea, iconSize, iconWeight, showToast } from "../../components/ui";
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
  /** `standalone` = cửa sổ Electron riêng, không phủ overlay trên app chính. */
  presentation?: "modal" | "standalone";
};

const PHASE_FORM = "form";
const PHASE_AFTER = "after_download";

const HAPPYMH_COOKIE_STORAGE_KEY = "mkStudioDownloadHappymhCookie";

const HISTORY_TIMESTAMP_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  dateStyle: "short",
  timeStyle: "short",
});

/** Lỗi trùng lịch sử chap: hiển thị banner cảnh báo (không ẩn) để người dùng luôn thấy phản hồi khi bấm Tải tiếp. */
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

function formatHistorySessionLabel(sessionValue: string | null | undefined): string {
  const normalized = (sessionValue || "").trim();
  if (!normalized) {
    return "Phiên tạm";
  }
  return `Phiên ${normalized.slice(-8)}`;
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
  const [liveDownloadProgress, setLiveDownloadProgress] = useState<DownloadCropDownloadProgress | null>(
    null,
  );
  const [seriesList, setSeriesList] = useState<DownloadSeries[]>([]);
  const [selectedSeriesId, setSelectedSeriesId] = useState("");
  const [selectedSeries, setSelectedSeries] = useState<DownloadSeries | null>(null);
  const [selectedSeriesChapters, setSelectedSeriesChapters] = useState<DownloadSeriesChapter[]>([]);
  const [seriesBusyState, setSeriesBusyState] = useState<
    "idle" | "loading" | "creating" | "updating" | "deleting"
  >("idle");
  const [showCreateSeries, setShowCreateSeries] = useState(false);
  const [showSeriesPicker, setShowSeriesPicker] = useState(false);
  const [newSeriesName, setNewSeriesName] = useState("");
  const [linkEditMode, setLinkEditMode] = useState(false);
  const [seriesLoadError, setSeriesLoadError] = useState("");
  const [confirmDeleteSeries, setConfirmDeleteSeries] = useState<DownloadSeries | null>(null);
  const [happymhCookieHeader, setHappymhCookieHeader] = useState("");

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

      // Save to SessionManager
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
          setSelectedSeries(null);
          setSelectedSeriesChapters([]);
        }
      } catch (reason) {
        setSeriesLoadError(reason instanceof Error ? reason.message : "Không tải được danh sách truyện.");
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
            { cacheTtl: 20000 }
          ),
          fetchJsonCached<ApiResponse<DownloadSeriesChapter[]>>(
            `/workflows/download-crop/series/${seriesId}/chapters`,
            { cacheTtl: 20000 }
          ),
        ]);
        setSelectedSeries(seriesResponse.data);
        setSelectedSeriesChapters(chaptersResponse.data ?? []);
        return seriesResponse.data;
      } catch (reason) {
        setSeriesLoadError(reason instanceof Error ? reason.message : "Không tải được chi tiết truyện.");
        return null;
      } finally {
        setSeriesBusyState("idle");
      }
    });
  }, []);

  useEffect(() => {
    void refreshSeriesList();
  }, [refreshSeriesList]);

  useEffect(() => {
    if (!selectedSeriesId) {
      setSelectedSeries(null);
      setSelectedSeriesChapters([]);
      return;
    }
    void refreshSelectedSeries(selectedSeriesId);
  }, [selectedSeriesId, refreshSelectedSeries]);

  useEffect(() => {
    if (!seriesList.length) {
      setShowCreateSeries(true);
      setShowSeriesPicker(false);
    }
  }, [seriesList.length]);

  useEffect(() => {
    if (showCreateSeries || linkEditMode) {
      return;
    }
    if (!selectedSeries) {
      return;
    }
    setSourceUrl(selectedSeries.next_url || selectedSeries.seed_url || "");
  }, [selectedSeries, showCreateSeries, linkEditMode]);

  useEffect(() => {
    if (busyState !== "download" || !session?.session_id) {
      return;
    }
    const sid = session.session_id;
    let cancelled = false;
    const tick = async () => {
      if (cancelled) {
        return;
      }
      try {
        const r = await fetchJson<ApiResponse<DownloadCropSession>>(`/workflows/download-crop/${sid}`);
        if (!cancelled) {
          applySessionSnapshot(r.data);
          if (r.data.status !== "downloading" && r.data.series_id) {
            // ✅ Skip redundant refreshes if series hasn't changed
            if (r.data.series_id !== lastRefreshedSeriesIdRef.current) {
              lastRefreshedSeriesIdRef.current = r.data.series_id;
              void refreshSeriesList(r.data.series_id);
              void refreshSelectedSeries(r.data.series_id);
            }
          }
        }
      } catch {
        /* bỏ qua lỗi poll */
      }
    };
    void tick();
    const id = window.setInterval(() => void tick(), 2000); // ✅ Reduced from 450ms → 2s (4.4x fewer polls)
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
        body: JSON.stringify({
          name,
          source_url: link,
        }),
      });
      const created = response.data;
      setShowCreateSeries(false);
      setLinkEditMode(false);
      setNewSeriesName("");
      setSelectedSeriesId(created.id);
      await refreshSeriesList(created.id);
      await refreshSelectedSeries(created.id);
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
          body: JSON.stringify({
            source_url: sourceUrl.trim(),
          }),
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
      setError("Chọn truyện ở danh sách bên dưới hoặc thêm truyện mới.");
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
      applySessionSnapshot(response.data);
      showToast.success(
        `Đã tải xong ${response.data.downloaded_count ?? 0} chap. Chọn bước tiếp theo để cắt hoặc lưu ảnh gốc.`,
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
      const desktop = requireDesktopBridge("Chọn thư mục lưu");
      const result = await desktop.browseDirectory();
      if (!result.ok || !result.path) {
        return;
      }
      setBusyState("finalize");
      setError("");
      await fetchJson<ApiResponse<{ saved_dir?: string }>>(
        `/workflows/download-crop/${session.session_id}/finalize`,
        {
          method: "POST",
          body: JSON.stringify({
            target_mode: "save_downloads_only",
            save_dir: result.path,
            project_name: null,
            project_path: null,
          }),
          timeout: 10 * 60 * 1000,
        },
      );
      showToast.success(`Đã lưu ảnh gốc vào thư mục: ${formatPath(result.path)}`);
      onSavedDownloadsOnly?.();
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không lưu được ảnh.");
    } finally {
      setBusyState("idle");
    }
  }

  const originLabel = launchOrigin === "editor" ? "Trình soạn" : "Màn chính";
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
  const selectedSeriesStatusLabel = !selectedSeries
    ? "Chưa chọn"
    : selectedSeries.status === "ready"
      ? "Sẵn sàng tải tiếp"
      : selectedSeries.status === "needs_link_update"
        ? "Cần cập nhật link"
        : "Đang lỗi";
  const selectedSeriesStatusTone = !selectedSeries
    ? "idle"
    : selectedSeries.status === "ready"
      ? "ready"
      : "warning";
  const detailTitle = showCreateSeries
    ? "Tạo truyện mới"
    : selectedSeries?.name || "Chọn truyện để tải tiếp";
  const detailDescription = showCreateSeries
    ? "Lưu truyện một lần rồi những lần sau chỉ cần chọn truyện và tải tiếp."
    : selectedSeries
      ? "Tool sẽ tự dùng link kế tiếp đã lưu và nhắc bạn khi cần cập nhật link."
      : "Chọn một truyện ở cột bên trái hoặc tạo truyện mới để bắt đầu.";
  const historyDescription = showCreateSeries
    ? "Lịch sử chap sẽ xuất hiện sau khi bạn lưu truyện và tải lần đầu."
    : selectedSeries
      ? "Danh sách chap đã tải của truyện này."
      : "Chọn một truyện để xem lịch sử chap và link nguồn.";
  const selectedSeriesMeta = selectedSeries
    ? `${selectedSeries.chapter_count} chap • ${selectedSeriesStatusLabel}`
    : seriesList.length
      ? "Chưa chọn truyện cũ"
      : "Chưa có truyện đã lưu";
  const isHappymhUrl =
    sourceUrl.toLowerCase().includes("happymh") ||
    (selectedSeries?.next_url || "").toLowerCase().includes("happymh") ||
    (selectedSeries?.seed_url || "").toLowerCase().includes("happymh");

  function activateCreateSeries() {
    setShowCreateSeries(true);
    setShowSeriesPicker(false);
    setSelectedSeriesId("");
    setSelectedSeries(null);
    setSelectedSeriesChapters([]);
    setConfirmDeleteSeries(null);
    setLinkEditMode(false);
    setSourceUrl("");
    setNewSeriesName("");
    setError("");
  }

  function activateSeries(seriesId: string) {
    setShowCreateSeries(false);
    setShowSeriesPicker(false);
    setConfirmDeleteSeries(null);
    setLinkEditMode(false);
    setSelectedSeriesId(seriesId);
    // Bump MRU server-side, fire-and-forget
    fetchJson(`/workflows/download-crop/series/${seriesId}/touch`, { method: "POST" }).catch(() => {});
  }

  // Top 4 series MRU cho widget "Truyện đang theo dõi"
  const recentSeries = seriesList.slice(0, 4);

  // ========== RENDER JSX v3 ==========

  // ========== RENDER JSX v3 ==========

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
        className={`modal-panel modal-content modern-popup download-crop-modal download-crop-modal--tool${
          isStandalone ? " download-crop-modal--standalone-window" : ""
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="download-crop-shell download-crop-shell--dense">
          {/* Header */}
          <div className="download-crop-header download-crop-header--toolbar download-tool-header download-tool-header--minimal">
            <h2 id="download-modal-title" className="download-crop-sr-only">
              Tải ảnh chương
            </h2>
            {isStandalone ? null : (
              <button
                type="button"
                className="close-btn close-btn--compact modal-close"
                onClick={requestClose}
                aria-label="Đóng"
              >
                <X size={iconSize.md} weight={iconWeight.regular} />
              </button>
            )}
          </div>

          {/* Error banners */}
          {error ? <div className={getDownloadErrorBannerClassName(error)}>{error}</div> : null}
          {seriesLoadError && session ? (
            <div className="download-crop-banner error">{seriesLoadError}</div>
          ) : null}

          {!session && busyState === "session" ? (
            <div className="download-crop-banner">Đang khởi tạo phiên…</div>
          ) : null}

          {/* Main content */}
          {phase === PHASE_FORM && session ? (
            <>
              {recentSeries.length > 0 || seriesList.length === 0 ? (
                <div className="download-mru-widget">
                  <div className="download-mru-header">
                    <span className="download-mru-title">
                      <BookOpen size={iconSize.md} weight={iconWeight.regular} aria-hidden />
                      Truyện đang theo dõi
                    </span>
                    <span className="download-mru-hint">{recentSeries.length > 0 ? "Click để tải tiếp" : "Chưa có truyện nào. Bấm + để thêm"}</span>
                  </div>
                  <div className="download-mru-grid">
                    {recentSeries.map((series) => {
                      const isActive = series.id === selectedSeriesId && !showCreateSeries;
                      const needsAttention = series.status !== "ready";
                      const lastChap = series.last_chapter_label
                        ? `Chap ${series.last_chapter_label}`
                        : "Chưa tải chap nào";
                      return (
                        <button
                          key={series.id}
                          type="button"
                          className={`download-mru-card ${isActive ? "is-active" : ""} ${needsAttention ? "needs-attention" : ""}`}
                          onClick={() => activateSeries(series.id)}
                          disabled={controlsDisabled}
                          title={series.last_error || "Tải chap tiếp theo"}
                        >
                          <div className="download-mru-card-name">{series.name}</div>
                          <div className="download-mru-card-meta">
                            <span>{lastChap}</span>
                            {needsAttention ? (
                              <span className="download-mru-card-warn">
                                <Warning size={iconSize.xs} weight={iconWeight.regular} aria-hidden />
                                cần sửa link
                              </span>
                            ) : null}
                          </div>
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      className={`download-mru-card download-mru-add ${showCreateSeries ? "is-active" : ""}`}
                      onClick={activateCreateSeries}
                      disabled={controlsDisabled}
                      title="Thêm truyện mới"
                    >
                      <div className="download-mru-add-icon">
                        <Plus size={iconSize.lg} weight={iconWeight.regular} aria-hidden />
                      </div>
                      <div className="download-mru-add-label">Thêm truyện mới</div>
                    </button>
                    {seriesList.length > recentSeries.length ? (
                      <button
                        type="button"
                        className="download-mru-card download-mru-more"
                        onClick={() => setShowSeriesPicker(true)}
                        disabled={controlsDisabled}
                        title="Xem tất cả truyện đã lưu"
                      >
                        <div className="download-mru-add-icon">
                          <DotsThree size={iconSize.lg} weight={iconWeight.regular} aria-hidden />
                        </div>
                        <div className="download-mru-add-label">Xem tất cả ({seriesList.length})</div>
                      </button>
                    ) : null}
                  </div>
                </div>
              ) : null}

              <div className="download-series-toolbar" style={{ display: 'none' }}>
                <div className="download-series-toolbar-actions">
                  <Button
                    type="button"
                    variant={showCreateSeries ? "primary" : "secondary"}
                    onClick={activateCreateSeries}
                    disabled={controlsDisabled}
                  >
                    Truyện mới
                  </Button>
                  <Button
                    type="button"
                    variant={!showCreateSeries && selectedSeries ? "primary" : "ghost"}
                    onClick={() => setShowSeriesPicker(true)}
                    disabled={controlsDisabled || seriesList.length === 0}
                  >
                    Chọn truyện cũ
                  </Button>
                </div>
                <div className={`download-series-current ${showCreateSeries ? "is-create" : ""}`}>
                  <span className="download-series-current-label">
                    {showCreateSeries ? "Đang tạo mới" : "Truyện đang chọn"}
                  </span>
                  <strong className="download-series-current-title">
                    {showCreateSeries ? "Tạo truyện mới" : selectedSeries?.name || "Chưa chọn truyện cũ"}
                  </strong>
                  <span className="download-series-current-meta">{showCreateSeries ? "Lưu một lần để dùng lại về sau." : selectedSeriesMeta}</span>
                </div>
              </div>

              {/* Form Stack (NEW) */}
              <div className="download-form-container">
                <div className="download-form-stack">
                  {/* Form Section */}
                  <section className="download-form-section">
                    {/* Header */}
                    <div className="download-form-section-header">
                      <div className="download-form-section-title">
                        <h3>
                          {showCreateSeries
                            ? "Tạo truyện mới"
                            : selectedSeries?.name || "Chọn truyện để tải tiếp"}
                        </h3>
                        <p>
                          {showCreateSeries
                            ? "Lưu truyện một lần rồi những lần sau chỉ cần chọn truyện và tải tiếp."
                            : selectedSeries
                              ? "Tool sẽ tự dùng link kế tiếp đã lưu."
                              : "Chọn một truyện ở trên hoặc tạo mới."}
                        </p>
                      </div>
                      {!showCreateSeries && selectedSeries ? (
                        <span
                          className={`download-form-section-badge ${selectedSeries.status === "ready" ? "ready" : "warning"}`}
                        >
                          {selectedSeries.status === "ready" ? "Sẵn sàng" : "Cần sửa"}
                        </span>
                      ) : null}
                    </div>

                    {/* Form Fields */}
                    <div className="download-form-fields">
                      {showCreateSeries ? (
                        <div className="input-group-modern">
                          <label htmlFor="download-series-name">Tên truyện mới</label>
                          <input
                            id="download-series-name"
                            type="text"
                            value={newSeriesName}
                            onChange={(event) => setNewSeriesName(event.target.value)}
                            placeholder="Ví dụ: Solo Leveling"
                            autoComplete="off"
                          />
                        </div>
                      ) : null}

                      <div className="input-group-modern">
                        <label htmlFor="download-modal-url">
                          {showCreateSeries
                            ? "Link chap đầu / hiện tại"
                            : linkEditMode || selectedSeriesNeedsAttention
                              ? "Cập nhật link chap"
                              : "Link chap sẽ tải"}
                        </label>
                        <input
                          id="download-modal-url"
                          type="text"
                          placeholder="https://…"
                          value={sourceUrl}
                          onChange={(event) => setSourceUrl(event.target.value)}
                          autoComplete="off"
                          readOnly={sourceUrlReadOnly || missingSeriesSelection}
                        />
                        <p className="download-form-hint">
                          {showCreateSeries
                            ? "Link này sẽ được lưu để các lần sau tool tự tải chap tiếp theo."
                            : selectedSeriesNeedsAttention
                              ? "Tool không suy ra được chap tiếp theo. Hãy cập nhật link."
                              : "Tool sẽ tự dùng link kế tiếp đã lưu."}
                        </p>
                        {isHappymhUrl ? (
                          <div className="download-crop-banner warning" role="status">
                            <strong>HappyMH:</strong> Tool sẽ dùng DrissionPage để bắt ảnh từ network.
                            Nếu vẫn bị Cloudflare, hãy tắt headless và dùng profile/cookie đã xác minh.
                          </div>
                        ) : null}
                      </div>

                      <div className="download-form-actions-split">
                        <div className="download-form-row">
                          <label htmlFor="download-modal-chapter-count" style={{ display: 'inline-block', marginRight: '8px' }}>Tải thêm</label>
                          <input
                            id="download-modal-chapter-count"
                            type="number"
                            min={1}
                            max={50}
                            value={chapterCount}
                            onChange={(event) => {
                              const nextValue = Number(event.target.value || 1);
                              setChapterCount(Math.min(50, Math.max(1, nextValue)));
                            }}
                            disabled={missingSeriesSelection}
                            title="1–50 chap"
                            style={{ width: "80px" }}
                          />
                          <span className="download-form-hint" aria-hidden="true" style={{ marginLeft: '8px' }}>
                            / 50 chap tối đa
                          </span>
                        </div>

                        <div className="download-form-actions-left" style={{ display: 'flex', gap: '8px' }}>
                          {!showCreateSeries && selectedSeries ? (
                            <>
                              <Button
                                type="button"
                                variant="ghost"
                                onClick={() => setLinkEditMode((v) => !v)}
                                disabled={controlsDisabled}
                              >
                                {linkEditMode ? "Hủy cập nhật" : "Cập nhật link"}
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                onClick={() => setConfirmDeleteSeries(selectedSeries)}
                                disabled={controlsDisabled}
                              >
                                Xóa
                              </Button>
                            </>
                          ) : null}
                        </div>
                      </div>
                    </div>

                    {/* Advanced Options */}
                    <details className="download-advanced" style={{ marginTop: '16px' }}>
                      <summary className="download-advanced-summary" style={{ cursor: 'pointer', padding: '8px 0', borderTop: '1px solid var(--border-subtle)' }}>Tùy chọn nâng cao</summary>
                      <div className="download-advanced-body" style={{ padding: '8px 0', display: 'flex', flexDirection: 'column', gap: '12px' }}>
                        <label className="download-crop-toggle" style={{ display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer' }}>
                          <input
                            type="checkbox"
                            checked={headless}
                            onChange={(event) => setHeadless(event.target.checked)}
                          />
                          <span>Trình duyệt headless</span>
                        </label>

                        <label className="download-crop-toggle" style={{ display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer' }}>
                          <input
                            type="checkbox"
                            checked={allowUrlIncrement}
                            onChange={(event) => setAllowUrlIncrement(event.target.checked)}
                          />
                          <span>Tự tăng số chương trong URL</span>
                        </label>

                        <div className="input-group-modern" style={{ marginTop: '8px' }}>
                          <label htmlFor="download-happymh-cookie">
                            Cookie HappyMH (tùy chọn)
                          </label>
                          <TextArea
                            id="download-happymh-cookie"
                            value={happymhCookieHeader}
                            onChange={(event) => {
                              const next = event.target.value;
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
                          <p className="download-form-hint">
                            Dùng khi DrissionPage/profile vẫn bị chặn; sao chép cookie từ Chrome đã vào được HappyMH.
                          </p>
                        </div>
                      </div>
                    </details>

                    {/* Primary Actions */}
                    <div className="download-form-actions" style={{ display: 'flex', gap: '12px', marginTop: '24px' }}>
                      <Button
                        type="button"
                        variant="primary"
                        onClick={() => void handleStartDownload()}
                        disabled={startDisabled}
                        loading={busyState === "download"}
                      >
                        {showCreateSeries ? "Lưu truyện & tải" : "Tải tiếp"}
                      </Button>
                      <Button type="button" variant="secondary" onClick={requestClose}>
                        Hủy
                      </Button>
                    </div>

                    {/* Session Info */}
                    <div className="download-session-strip" aria-label="Chi tiết phiên" style={{ marginTop: '16px', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', display: 'flex', gap: '16px' }}>
                      <span>
                        <strong>Phiên:</strong> <code>{session.session_id}</code>
                      </span>
                      <span>
                        <strong>Mở qua:</strong> {originLabel}
                      </span>
                    </div>

                    {/* Download Progress */}
                    {busyState === "download" && liveDownloadProgress ? (
                      <div className="download-progress-container" role="status" aria-live="polite" style={{ marginTop: '24px' }}>
                        <div className="download-progress-label" style={{ marginBottom: '8px' }}>{liveDownloadProgress.message}</div>
                        <div
                          className="download-progress-track"
                          role="progressbar"
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={Math.max(0, Math.min(100, liveDownloadProgress.percent ?? 0))}
                          style={{ height: '8px', background: 'var(--bg-surface)', borderRadius: '4px', overflow: 'hidden' }}
                        >
                          <div
                            className="download-progress-fill"
                            style={{
                              height: '100%',
                              background: 'var(--accent-primary)',
                              transition: 'width 0.3s ease',
                              width: `${Math.max(0, Math.min(100, liveDownloadProgress.percent ?? 0))}%`,
                            }}
                          />
                        </div>
                        <p className="download-form-hint" style={{ marginTop: '8px' }}>Trình duyệt nền đang chạy.</p>
                      </div>
                    ) : null}

                    {/* History */}
                    {!showCreateSeries && selectedSeries && selectedSeriesChapters.length > 0 ? (
                      <div className="download-history-container" style={{ marginTop: '32px', borderTop: '1px solid var(--border-subtle)', paddingTop: '16px' }}>
                        <div className="download-history-header" style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '16px' }}>
                          <h4 style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--text-primary)' }}>Lịch sử tải chap</h4>
                          <span className="download-history-count" style={{ fontSize: 'var(--text-xs)', background: 'var(--bg-surface)', padding: '2px 8px', borderRadius: '12px' }}>
                            {selectedSeriesChapters.length}
                          </span>
                        </div>
                        <div className="download-history-list" style={{ display: 'flex', flexDirection: 'column', gap: '8px', maxHeight: '200px', overflowY: 'auto' }}>
                          {selectedSeriesChapters.map((chapter, idx) => (
                            <div key={idx} className="download-history-row" style={{ display: 'flex', justifyContent: 'space-between', padding: '8px', background: 'var(--bg-surface)', borderRadius: 'var(--radius-sm)' }}>
                              <div className="download-history-row-main" style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                                <span className="download-history-row-title" style={{ fontSize: 'var(--text-sm)', fontWeight: 500 }}>
                                  {chapter.chapter_label}
                                </span>
                                <div className="download-history-row-meta" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', display: 'flex', gap: '8px' }}>
                                  <span>{formatChapterStatusLabel(chapter.status)}</span>
                                  <span>{formatHistoryTimestamp(chapter.created_at)}</span>
                                </div>
                              </div>
                              {chapter.source_url ? (
                                <button
                                  type="button"
                                  className="download-history-row-link"
                                  onClick={() => openExternalUrl(chapter.source_url!)}
                                  title="Mở link chương"
                                  style={{ background: 'transparent', border: 'none', color: 'var(--accent-primary)', cursor: 'pointer' }}
                                >
                                  Mở
                                </button>
                              ) : null}
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </section>
                </div>
              </div>
            </>
          ) : phase === PHASE_AFTER && session ? (
            <div className="download-after-container" style={{ padding: '32px', textAlign: 'center' }}>
              <h3 style={{ fontSize: 'var(--text-xl)', marginBottom: '24px' }}>Tải xong!</h3>
              <div className="download-after-stats" style={{ display: 'flex', justifyContent: 'center', gap: '32px', marginBottom: '32px' }}>
                <div className="download-after-stat" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                  <strong style={{ fontSize: '2rem', color: 'var(--accent-primary)' }}>{session.downloaded_count}</strong>
                  <span style={{ color: 'var(--text-secondary)' }}>Chap tải được</span>
                </div>
                <div className="download-after-stat" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                  <strong style={{ fontSize: '2rem', color: 'var(--accent-primary)' }}>
                    {typeof session.file_size_bytes === "number"
                      ? (session.file_size_bytes / 1024 / 1024).toFixed(1)
                      : "0.0"}
                  </strong>
                  <span style={{ color: 'var(--text-secondary)' }}>MB</span>
                </div>
              </div>
              <p className="download-after-lead" style={{ marginBottom: '16px', color: 'var(--text-primary)' }}>Bạn muốn làm gì tiếp theo?</p>
              <div className="download-after-actions" style={{ display: 'flex', justifyContent: 'center', gap: '16px' }}>
                <Button
                  type="button"
                  variant="primary"
                  onClick={() => onChooseCrop(session.session_id)}
                >
                  Bắt đầu Crop ảnh ghép
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => void handleSaveDownloadsOnly()}
                >
                  Lưu ảnh thô ra máy
                </Button>
                <Button type="button" variant="secondary" onClick={requestClose}>
                  Đóng
                </Button>
              </div>
            </div>
          ) : null}
        </div>

        {/* Confirm Delete Modal */}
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

        {showSeriesPicker ? (
          <Modal
            open
            onClose={() => setShowSeriesPicker(false)}
            panelClassName="download-series-picker-modal"
            ariaLabelledBy="download-series-picker-title"
          >
            <div className="modal-header">
              <h2 id="download-series-picker-title">Chọn truyện cũ</h2>
              <button
                type="button"
                className="close-btn close-btn--compact modal-close"
                onClick={() => setShowSeriesPicker(false)}
                aria-label="Đóng"
              >
                <X size={iconSize.md} weight={iconWeight.regular} />
              </button>
            </div>
            <div className="modal-body download-series-picker-body">
              <p className="download-series-picker-lead">
                Chọn truyện đã lưu để tải tiếp hoặc cập nhật link khi cần.
              </p>
              <div className="download-series-picker-list" role="list" aria-label="Danh sách truyện đã lưu">
                {seriesBusyState === "loading" && seriesList.length === 0 ? (
                  <>
                    <Skeleton height={72} />
                    <Skeleton height={72} />
                    <Skeleton height={72} />
                  </>
                ) : (
                  seriesList.map((series) => {
                  const isActive = !showCreateSeries && selectedSeriesId === series.id;
                  return (
                    <div
                      key={series.id}
                      className={`download-series-picker-item${isActive ? " active" : ""}`}
                      role="listitem"
                    >
                      <button
                        type="button"
                        className="download-series-picker-select"
                        onClick={() => activateSeries(series.id)}
                        disabled={controlsDisabled}
                      >
                        <span className="download-series-picker-title">{series.name}</span>
                        <span className="download-series-picker-meta">
                          {series.chapter_count} chap • {series.status === "ready" ? "Sẵn sàng" : "Cần sửa"}
                        </span>
                        <span className="download-series-picker-meta">
                          {series.next_url?.trim() || series.seed_url?.trim() || "Chưa có link chap"}
                        </span>
                      </button>
                      <button
                        type="button"
                        className="download-series-picker-delete"
                        aria-label={`Xóa truyện ${series.name}`}
                        title="Xóa truyện"
                        onClick={() => {
                          setShowSeriesPicker(false);
                          setConfirmDeleteSeries(series);
                        }}
                        disabled={controlsDisabled}
                      >
                        <Trash size={iconSize.md} weight={iconWeight.regular} />
                      </button>
                    </div>
                  );
                })
                )}
              </div>
            </div>
            <div className="modal-footer">
              <Button type="button" variant="ghost" onClick={() => setShowSeriesPicker(false)}>
                Đóng
              </Button>
            </div>
          </Modal>
        ) : null}
      </div>
    </div>
  );
}
