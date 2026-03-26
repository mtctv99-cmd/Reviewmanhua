import { useCallback, useRef } from "react";

import { useDialogA11y } from "../../hooks/useDialogA11y";

type CropResumeChoiceModalProps = {
  /** Mở CropModal với session đã lưu. */
  onResume: () => void;
  /** Phiên mới: xóa session cũ trong app và mở CropModal không có session (chọn thư mục). */
  onNewSession: () => void;
  onCancel: () => void;
};

export function CropResumeChoiceModal({ onResume, onNewSession, onCancel }: CropResumeChoiceModalProps) {
  const dialogPanelRef = useRef<HTMLDivElement>(null);

  const requestClose = useCallback(() => {
    onCancel();
  }, [onCancel]);

  useDialogA11y({
    open: true,
    onClose: requestClose,
    containerRef: dialogPanelRef,
    canClose: () => true,
  });

  return (
    <div className="modal-overlay" role="presentation" onClick={requestClose}>
      <div
        ref={dialogPanelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="crop-resume-choice-title"
        className="modal-content modern-popup crop-resume-choice-modal"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="modal-header">
          <h2 id="crop-resume-choice-title">Mở công cụ cắt</h2>
          <button type="button" className="close-btn close-btn--compact" onClick={requestClose} aria-label="Đóng">
            ×
          </button>
        </div>
        <p className="crop-resume-choice-lead">
          Có phiên tải ảnh trước đó. Bạn muốn tiếp tục chỉnh trên phiên đó hay bắt đầu phiên mới (chọn thư mục ảnh
          khác)?
        </p>
        <div className="crop-resume-choice-actions">
          <button type="button" className="btn-primary-gradient" onClick={onResume}>
            Tiếp phiên cũ
          </button>
          <button type="button" className="download-crop-secondary" onClick={onNewSession}>
            Phiên mới
          </button>
          <button type="button" className="btn-cancel" onClick={requestClose}>
            Hủy
          </button>
        </div>
      </div>
    </div>
  );
}
