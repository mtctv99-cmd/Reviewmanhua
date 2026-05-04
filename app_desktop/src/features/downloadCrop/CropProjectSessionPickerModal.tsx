import { useCallback } from "react";

import { Button, EmptyState, Modal } from "../../components/ui";

import type { CropSessionSummary } from "./downloadCropShared";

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
  createLabel = "New",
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
      panelClassName="crop-project-session-modal"
      ariaLabelledBy="crop-project-session-title"
    >
      <div className="modal-header">
        <h2 id="crop-project-session-title">Công cụ cắt ảnh</h2>
        <button
          type="button"
          className="close-btn close-btn--compact modal-close"
          onClick={requestClose}
          aria-label="Đóng"
        >
          ×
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
          <div className="download-crop-banner error crop-project-session-error">{errorMessage}</div>
        ) : null}

        <div className="crop-project-session-body">
          {loading ? (
            <div className="download-crop-banner">Đang tải danh sách session…</div>
          ) : sessions.length > 0 ? (
            <div className="crop-project-session-list" role="list" aria-label="Danh sách session crop" style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
              {sessions.map((session) => {
                const getDisplayPath = () => {
                  if (session.save_dir) return session.save_dir;
                  if (session.source_dir) return session.source_dir;
                  return "Chưa chọn thư mục";
                };
                return (
                <button
                  key={session.session_id}
                  type="button"
                  className={`crop-project-session-item ${session.missing ? "is-missing" : ""}`.trim()}
                  onClick={() => onOpenSession(session)}
                  disabled={session.missing}
                  style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '12px 16px', background: 'var(--surface-sunken)', border: '1px solid var(--border-default)', borderRadius: '8px', textAlign: 'left', width: '100%', gap: '16px', cursor: session.missing ? 'not-allowed' : 'pointer', opacity: session.missing ? 0.6 : 1 }}
                >
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', overflow: 'hidden', flex: 1 }}>
                    <span className="crop-project-session-item-title" style={{ fontSize: '14px', fontWeight: 600, color: 'var(--text-default)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={getDisplayPath()}>
                      {getDisplayPath()}
                    </span>
                    <span className="crop-project-session-item-meta" style={{ fontSize: '13px', color: 'var(--text-muted)' }}>
                      {session.downloaded_count} ảnh gốc • {session.cropped_count} ảnh cắt
                    </span>
                    {session.missing && (
                      <span className="crop-project-session-item-warning" style={{ fontSize: '12px', color: 'var(--danger-default)', marginTop: '2px' }}>
                        Session runtime đã mất.
                      </span>
                    )}
                  </div>
                  <div style={{ flexShrink: 0, textAlign: 'right' }}>
                    <span className="crop-project-session-item-meta" style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                      {formatStamp(session.updated_at)}
                    </span>
                  </div>
                </button>
              )})}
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
