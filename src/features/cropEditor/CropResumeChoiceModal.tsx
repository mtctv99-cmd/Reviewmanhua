import { ArrowRight, FolderOpen, X } from "@phosphor-icons/react";

import { Button, Modal, iconSize, iconWeight } from "../../components/ui";
import type { CropSessionSummary } from "../downloadCrop/downloadCropShared";

type CropResumeChoiceModalProps = {
  sessions: CropSessionSummary[];
  loading: boolean;
  busy: boolean;
  errorMessage: string;
  onResume: (sessionId: string) => void;
  onNewSession: () => void;
  onRetry: () => void;
  onCancel: () => void;
};

export function CropResumeChoiceModal({
  sessions,
  loading,
  busy,
  errorMessage,
  onResume,
  onNewSession,
  onRetry,
  onCancel,
}: CropResumeChoiceModalProps) {
  return (
    <Modal
      open
      onClose={onCancel}
      panelClassName="crop-resume-choice-modal"
      ariaLabelledBy="crop-resume-choice-title"
      canClose={() => !busy}
    >
      <div className="modal-header">
        <div>
          <h2 id="crop-resume-choice-title">Cắt ảnh truyện</h2>
          <p className="crop-resume-choice-lead">Chọn phiên gần đây để tiếp tục cắt.</p>
        </div>
        <button type="button" className="close-btn close-btn--compact modal-close" onClick={onCancel} aria-label="Đóng" disabled={busy}>
          <X size={iconSize.md} weight={iconWeight.regular} />
        </button>
      </div>

      <div className="crop-recent-list" aria-label="Các phiên cắt gần đây">
        {loading ? <p className="crop-recent-state" role="status">Đang tải các phiên gần đây...</p> : null}
        {!loading && errorMessage ? (
          <div className="crop-recent-state" role="alert">
            <p>{errorMessage}</p>
            <Button type="button" variant="secondary" size="sm" onClick={onRetry}>Thử lại</Button>
          </div>
        ) : null}
        {!loading && !errorMessage && sessions.length === 0 ? (
          <p className="crop-recent-state">Chưa có phiên cắt nào. Tạo phiên mới để chọn thư mục ảnh.</p>
        ) : null}
        {!loading && !errorMessage && sessions.map((session) => (
          <button
            key={session.session_id}
            type="button"
            className="crop-recent-item"
            onClick={() => onResume(session.session_id)}
            disabled={busy || session.missing}
            title={session.source_dir}
          >
            <FolderOpen size={22} weight={iconWeight.regular} aria-hidden="true" />
            <span className="crop-recent-item-content">
              <strong>{session.name}</strong>
              <span className="crop-recent-path">{session.source_dir}</span>
              <small>
                {session.missing ? "Không tìm thấy ảnh gốc" : `${session.downloaded_count} ảnh gốc · ${session.cropped_count} ảnh đã cắt`}
                {session.updated_at > 0 ? ` · ${new Date(session.updated_at * 1000).toLocaleString("vi-VN")}` : ""}
              </small>
            </span>
            {!session.missing ? <ArrowRight size={18} weight={iconWeight.regular} aria-hidden="true" /> : null}
          </button>
        ))}
      </div>

      <div className="crop-resume-choice-actions">
        <Button type="button" variant="primary" onClick={onNewSession} disabled={busy}>
          + Phiên mới
        </Button>
      </div>
    </Modal>
  );
}
