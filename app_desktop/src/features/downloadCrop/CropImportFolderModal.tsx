import { useCallback } from "react";
import { X } from "@phosphor-icons/react";

import { Button, Modal, iconSize, iconWeight } from "../../components/ui";

type CropImportFolderModalProps = {
  onPickFolder: () => void;
  onCancel: () => void;
  /** True while creating session / importing after folder pick */
  busy?: boolean;
  errorMessage?: string | null;
};

export function CropImportFolderModal({
  onPickFolder,
  onCancel,
  busy = false,
  errorMessage = null,
}: CropImportFolderModalProps) {
  const requestClose = useCallback(() => {
    if (busy) {
      return;
    }
    onCancel();
  }, [busy, onCancel]);

  return (
    <Modal
      open
      onClose={requestClose}
      shellClassName="crop-import-folder-overlay"
      panelClassName="crop-import-folder-modal"
      ariaLabelledBy="crop-import-folder-title"
      canClose={() => !busy}
      closeOnBackdropClick={!busy}
    >
      <div className="modal-header">
        <h2 id="crop-import-folder-title">Nhập ảnh để cắt</h2>
        <button
          type="button"
          className="close-btn close-btn--compact modal-close"
          onClick={requestClose}
          aria-label="Đóng"
          disabled={busy}
        >
          <X size={iconSize.md} weight={iconWeight.regular} />
        </button>
      </div>
      {errorMessage ? <div className="download-crop-banner error crop-import-folder-error">{errorMessage}</div> : null}
      <p className="crop-import-folder-lead">
        Chọn thư mục chứa ảnh. File được sắp theo tên (1, 2, 10…) và ghép dọc để cắt.
      </p>
      <div className="crop-import-folder-actions">
        <Button type="button" variant="primary" onClick={onPickFolder} disabled={busy}>
          {busy ? "Đang nhập…" : "Chọn thư mục ảnh"}
        </Button>
        <Button type="button" variant="ghost" onClick={requestClose} disabled={busy}>
          Hủy
        </Button>
      </div>
    </Modal>
  );
}
