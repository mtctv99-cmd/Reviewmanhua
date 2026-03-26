import { useCallback, useRef } from "react";

import { useDialogA11y } from "../../hooks/useDialogA11y";

type CropImportFolderModalProps = {
  onPickFolder: () => void;
  onCancel: () => void;
  /** Đang tạo phiên / nhập ảnh sau khi chọn thư mục */
  busy?: boolean;
  errorMessage?: string | null;
};

export function CropImportFolderModal({
  onPickFolder,
  onCancel,
  busy = false,
  errorMessage = null,
}: CropImportFolderModalProps) {
  const dialogPanelRef = useRef<HTMLDivElement>(null);

  const requestClose = useCallback(() => {
    if (busy) {
      return;
    }
    onCancel();
  }, [busy, onCancel]);

  useDialogA11y({
    open: true,
    onClose: requestClose,
    containerRef: dialogPanelRef,
    canClose: () => !busy,
  });

  return (
    <div
      className="modal-overlay crop-import-folder-overlay"
      role="presentation"
      onClick={busy ? undefined : requestClose}
    >
      <div
        ref={dialogPanelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="crop-import-folder-title"
        className="modal-content modern-popup crop-import-folder-modal"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="modal-header">
          <h2 id="crop-import-folder-title">Nhập ảnh để cắt</h2>
          <button
            type="button"
            className="close-btn close-btn--compact"
            onClick={requestClose}
            aria-label="Đóng"
            disabled={busy}
          >
            ×
          </button>
        </div>
        {errorMessage ? <div className="download-crop-banner error crop-import-folder-error">{errorMessage}</div> : null}
        <p className="crop-import-folder-lead">
          Chọn thư mục chứa ảnh — các file được sắp theo tên (1, 2, 10…) rồi ghép dọc theo đúng thứ tự để cắt.
        </p>
        <div className="crop-import-folder-actions">
          <button type="button" className="btn-primary-gradient" onClick={onPickFolder} disabled={busy}>
            {busy ? "Đang nhập ảnh…" : "Chọn thư mục ảnh"}
          </button>
          <button type="button" className="btn-cancel" onClick={requestClose} disabled={busy}>
            Hủy
          </button>
        </div>
      </div>
    </div>
  );
}
