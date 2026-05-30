import { useCallback } from "react";
import { X } from "@phosphor-icons/react";

import { Button, EmptyState, Modal, iconSize, iconWeight } from "../../components/ui";

import type { CropSessionSummary } from "./downloadCropShared";
import "./CropProjectSessionPickerModal.css";

type CropProjectSessionPickerModalProps = {
  hasProject?: boolean;
  projectPath: string | null;
  sessions: CropSessionSummary[];
  loading: boolean;
  errorMessage: string | null;
  leadText?: string;
  emptyDescription?: string;
  createLabel?: string;
  createDisabled?: boolean;
  onOpenSession: (session: CropSessionSummary) => void;
  onCreateNew: () => void;
  onCancel: () => void;
};

function formatStamp(value?: string | null): string {
  if (!value) {
    return "Chưa có cập nhật";
  }
  const stamp = new Date(value);
  if (Number.isNaN(stamp.getTime())) {
    return value;
  }
  return stamp.toLocaleString("vi-VN");
}

export function CropProjectSessionPickerModal({
  hasProject = true,
  projectPath,
  sessions,
  loading,
  errorMessage,
  leadText,
  emptyDescription,
  createLabel = "Tạo mới",
  createDisabled = false,
  onOpenSession,
  onCreateNew,
  onCancel,
}: CropProjectSessionPickerModalProps) {
  const requestClose = useCallback(() => {
    onCancel();
  }, [onCancel]);

  return (
    <Modal
      open
      onClose={requestClose}
      panelClassName="crop-pixel-modal crop-project-session-modal"
      ariaLabelledBy="crop-project-session-title"
    >
      <div className="modal-header crop-pixel-modal__header">
        <h2 id="crop-project-session-title">Công cụ cắt ảnh</h2>
        <button
          type="button"
          className="close-btn close-btn--compact modal-close crop-pixel-modal__close"
          onClick={requestClose}
          aria-label="Đóng"
        >
          <X size={iconSize.md} weight={iconWeight.regular} />
        </button>
      </div>

      <div className="modal-body crop-project-session-content">
        <p className="crop-project-session-lead">
          {leadText ??
            (hasProject
              ? "Chọn một session crop đã gắn với project hiện tại hoặc tạo session mới."
              : "Chưa có project đang mở nên chưa thể tạo danh sách session crop theo project.")}
        </p>

        {projectPath ? <p className="crop-project-session-path">{projectPath}</p> : null}
        {errorMessage ? (
          <div className="crop-project-session-error">{errorMessage}</div>
        ) : null}

        <div className="crop-project-session-body">
          {loading ? (
            <div className="crop-project-session-loading">Đang tải danh sách session…</div>
          ) : sessions.length > 0 ? (
            <div
              className="crop-project-session-list"
              role="list"
              aria-label="Danh sách session crop"
            >
              {sessions.map((session) => {
                const displayPath =
                  session.save_dir || session.source_dir || "Chưa chọn thư mục";
                return (
                  <button
                    key={session.session_id}
                    type="button"
                    role="listitem"
                    className={`crop-project-session-item ${
                      session.missing ? "is-missing" : ""
                    }`.trim()}
                    onClick={() => onOpenSession(session)}
                    disabled={session.missing}
                  >
                    <div className="crop-project-session-item-main">
                      <span
                        className="crop-project-session-item-title"
                        title={displayPath}
                      >
                        {displayPath}
                      </span>
                      <span className="crop-project-session-item-meta">
                        {session.downloaded_count} ảnh gốc • {session.cropped_count} ảnh cắt
                      </span>
                      {session.missing ? (
                        <span className="crop-project-session-item-warning">
                          Session runtime đã mất.
                        </span>
                      ) : null}
                    </div>
                    <span className="crop-project-session-item-stamp">
                      {formatStamp(session.updated_at)}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : (
            <EmptyState
              title="Chưa có session crop"
              description={
                emptyDescription ??
                "Tạo session mới bằng cách chọn thư mục ảnh nguồn, rồi chọn luôn thư mục lưu ảnh cắt."
              }
            />
          )}
        </div>
      </div>

      <div className="modal-footer crop-project-session-actions">
        <Button type="button" variant="primary" onClick={onCreateNew} disabled={loading || createDisabled}>
          {createLabel}
        </Button>
        <Button type="button" variant="ghost" onClick={requestClose} disabled={loading}>
          Hủy
        </Button>
      </div>
    </Modal>
  );
}
