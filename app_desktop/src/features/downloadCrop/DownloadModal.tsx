import { useCallback, useEffect, useRef, useState } from "react";

import { fetchJson } from "../../api/client";
import { useDialogA11y } from "../../hooks/useDialogA11y";

import type { DownloadCropSession, DownloadCropLaunchOrigin } from "./downloadCropShared";
import { formatPath } from "./downloadCropShared";

type ApiResponse<T> = {
  ok: boolean;
  data: T;
  error: string | null;
};

type DownloadModalProps = {
  launchOrigin: DownloadCropLaunchOrigin;
  onClose: () => void;
  /** Gọi sau khi tải xong (để lưu session cho tool Cắt). */
  onDownloadComplete: (sessionId: string) => void;
  /** Mở tool cắt với session đã tải. */
  onChooseCrop: (sessionId: string) => void;
  /** Sau khi lưu ảnh gốc ra thư mục xong. */
  onSavedDownloadsOnly?: () => void;
};

const PHASE_FORM = "form";
const PHASE_AFTER = "after_download";

export function DownloadModal({
  launchOrigin,
  onClose,
  onDownloadComplete,
  onChooseCrop,
  onSavedDownloadsOnly,
}: DownloadModalProps) {
  const [session, setSession] = useState<DownloadCropSession | null>(null);
  const [phase, setPhase] = useState<typeof PHASE_FORM | typeof PHASE_AFTER>(PHASE_FORM);
  const [busyState, setBusyState] = useState<"idle" | "session" | "download" | "finalize">("session");
  const [error, setError] = useState("");

  const [sourceUrl, setSourceUrl] = useState("");
  const [autoNext, setAutoNext] = useState(0);
  const [headless, setHeadless] = useState(false);
  const [allowUrlIncrement, setAllowUrlIncrement] = useState(true);
  const [advancedMode, setAdvancedMode] = useState(false);

  const dialogPanelRef = useRef<HTMLDivElement>(null);

  const requestClose = useCallback(() => {
    if (busyState === "idle") {
      onClose();
    }
  }, [busyState, onClose]);

  const canCloseViaEscape = useCallback(() => busyState === "idle", [busyState]);

  useDialogA11y({
    open: true,
    onClose: requestClose,
    containerRef: dialogPanelRef,
    canClose: canCloseViaEscape,
  });

  useEffect(() => {
    let disposed = false;

    async function bootstrapSession() {
      try {
        const response = await fetchJson<ApiResponse<DownloadCropSession>>(
          "/workflows/download-crop/session",
          {
            method: "POST",
            body: JSON.stringify({ launch_origin: launchOrigin }),
          },
        );
        if (disposed) {
          return;
        }
        setSession(response.data);
        setBusyState("idle");
      } catch (reason) {
        if (disposed) {
          return;
        }
        setError(reason instanceof Error ? reason.message : "Không tạo được phiên tải ảnh.");
        setBusyState("idle");
      }
    }

    void bootstrapSession();
    return () => {
      disposed = true;
    };
  }, [launchOrigin]);

  async function handleStartDownload() {
    if (!session) {
      return;
    }
    if (!sourceUrl.trim()) {
      setError("Hãy nhập URL chapter hoặc comic.");
      return;
    }
    try {
      setBusyState("download");
      setError("");
      const response = await fetchJson<ApiResponse<DownloadCropSession>>(
        `/workflows/download-crop/${session.session_id}/download`,
        {
          method: "POST",
          body: JSON.stringify({
            source_url: sourceUrl.trim(),
            auto_next: autoNext,
            headless,
            allow_url_increment: allowUrlIncrement,
            advanced_mode: advancedMode,
          }),
        },
      );
      setSession(response.data);
      onDownloadComplete(response.data.session_id);
      setPhase(PHASE_AFTER);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Tải ảnh thất bại.");
    } finally {
      setBusyState("idle");
    }
  }

  async function handleSaveDownloadsOnly() {
    if (!session) {
      return;
    }
    try {
      const result = await window.mkStudioDesktop.browseDirectory();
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
        },
      );
      onSavedDownloadsOnly?.();
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Lưu ảnh thất bại.");
    } finally {
      setBusyState("idle");
    }
  }

  return (
    <div className="modal-overlay" role="presentation" onClick={requestClose}>
      <div
        ref={dialogPanelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="download-modal-title"
        className="modal-content modern-popup download-crop-modal download-crop-modal--tool"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="download-crop-shell download-crop-shell--dense">
          <div className="download-crop-header download-crop-header--toolbar">
            <h2 id="download-modal-title">Tải ảnh</h2>
            <button
              type="button"
              className="close-btn close-btn--compact"
              onClick={requestClose}
              aria-label="Đóng cửa sổ"
            >
              ×
            </button>
          </div>

          {error ? <div className="download-crop-banner error">{error}</div> : null}

          {!session ? <div className="download-crop-banner">Đang khởi tạo phiên...</div> : null}

          {phase === PHASE_FORM && session ? (
            <div className="download-crop-content download-crop-content--tool-grid">
              <div className="download-crop-form">
                <div className="input-group-modern">
                  <label htmlFor="download-modal-url">URL nguồn</label>
                  <input
                    id="download-modal-url"
                    type="text"
                    placeholder="https://..."
                    value={sourceUrl}
                    onChange={(event) => setSourceUrl(event.target.value)}
                  />
                </div>

                <div className="download-crop-grid">
                  <div className="input-group-modern">
                    <label htmlFor="download-modal-auto-next">Tự chuyển trang sau</label>
                    <input
                      id="download-modal-auto-next"
                      type="number"
                      min={0}
                      max={50}
                      value={autoNext}
                      onChange={(event) => setAutoNext(Number(event.target.value || 0))}
                    />
                  </div>

                  <label className="download-crop-toggle">
                    <input
                      type="checkbox"
                      checked={headless}
                      onChange={(event) => setHeadless(event.target.checked)}
                    />
                    <span>Trình duyệt ẩn (headless)</span>
                  </label>

                  <label className="download-crop-toggle">
                    <input
                      type="checkbox"
                      checked={allowUrlIncrement}
                      onChange={(event) => setAllowUrlIncrement(event.target.checked)}
                    />
                    <span>Tự tăng chapter từ URL</span>
                  </label>

                  <label className="download-crop-toggle">
                    <input
                      type="checkbox"
                      checked={advancedMode}
                      onChange={(event) => setAdvancedMode(event.target.checked)}
                    />
                    <span>Chế độ nâng cao</span>
                  </label>
                </div>

                <div className="download-crop-actions">
                  <button
                    type="button"
                    className="download-crop-primary"
                    onClick={() => void handleStartDownload()}
                    disabled={busyState !== "idle"}
                  >
                    {busyState === "download" ? "Đang tải..." : "Bắt đầu tải"}
                  </button>
                  <button type="button" className="download-crop-secondary" onClick={requestClose}>
                    Hủy
                  </button>
                </div>

                <div className="download-crop-feature-list">
                  <span className="download-crop-feature-pill">Chapter kế tiếp tự động</span>
                  <span className="download-crop-feature-pill">Trình duyệt ẩn</span>
                  <span className="download-crop-feature-pill">Vượt chặn nâng cao</span>
                  <span className="download-crop-feature-pill">Phiên tạm riêng</span>
                </div>
              </div>

              <div className="download-crop-sidecard">
                <span className="download-crop-side-title">Phiên làm việc</span>
                <strong>{session.session_id}</strong>
                <div className="download-crop-side-row">
                  <span>Mở từ</span>
                  <span>{launchOrigin === "editor" ? "Trình chỉnh sửa" : "Màn hình chính"}</span>
                </div>
                <div className="download-crop-side-row">
                  <span>Dự án đang mở</span>
                  <span>{session.has_open_project ? "Có" : "Chưa có"}</span>
                </div>
                <div className="download-crop-side-row">
                  <span>Thư mục tải</span>
                  <span>{formatPath(session.download_dir)}</span>
                </div>
              </div>
            </div>
          ) : null}

          {phase === PHASE_AFTER && session ? (
            <div className="download-crop-content download-crop-content--single download-crop-content--after-pad">
              <div className="download-crop-after-download">
                <p className="download-crop-after-lead">
                  Đã tải <strong>{session.downloaded_count}</strong> ảnh ({session.stitched_width}×
                  {session.stitched_height}). Bạn muốn làm gì tiếp?
                </p>
                <div className="download-crop-after-actions">
                  <button
                    type="button"
                    className="download-crop-primary"
                    onClick={() => void handleSaveDownloadsOnly()}
                    disabled={busyState !== "idle"}
                  >
                    {busyState === "finalize" ? "Đang lưu..." : "Lưu vào thư mục..."}
                  </button>
                  <button
                    type="button"
                    className="download-crop-secondary"
                    onClick={() => {
                      if (!session) {
                        return;
                      }
                      onChooseCrop(session.session_id);
                    }}
                    disabled={busyState !== "idle"}
                  >
                    Cắt ảnh
                  </button>
                  <button type="button" className="download-crop-ghost" onClick={requestClose}>
                    Đóng
                  </button>
                </div>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
