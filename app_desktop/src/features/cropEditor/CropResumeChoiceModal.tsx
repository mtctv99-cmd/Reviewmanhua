import { useCallback } from "react";
import { X } from "@phosphor-icons/react";

import { Button, Modal, iconSize, iconWeight } from "../../components/ui";

type CropResumeChoiceModalProps = {
  /** Mở CropModal với session đã lưu. */
  onResume: () => void;
  /** Phiên mới: xóa session cũ trong app và mở CropModal không có session (chọn thư mục). */
  onNewSession: () => void;
  onCancel: () => void;
};

export function CropResumeChoiceModal({ onResume, onNewSession, onCancel }: CropResumeChoiceModalProps) {
  const requestClose = useCallback(() => {
    onCancel();
  }, [onCancel]);

  return (
    <Modal open onClose={requestClose} panelClassName="crop-resume-choice-modal" ariaLabelledBy="crop-resume-choice-title">
      <div className="modal-header">
        <h2 id="crop-resume-choice-title">Công cụ cắt ảnh</h2>
        <button type="button" className="close-btn close-btn--compact modal-close" onClick={requestClose} aria-label="Đóng">
          <X size={iconSize.md} weight={iconWeight.regular} />
        </button>
      </div>
      <p className="crop-resume-choice-lead">
        Đã có phiên tải ảnh trước đó. Tiếp tục phiên đó hay bắt đầu mới và chọn thư mục ảnh khác?
      </p>
      <div className="crop-resume-choice-actions">
        <Button type="button" variant="primary" onClick={onResume}>
          Tiếp tục phiên
        </Button>
        <Button type="button" variant="secondary" onClick={onNewSession}>
          Phiên mới
        </Button>
        <Button type="button" variant="ghost" onClick={requestClose}>
          Hủy
        </Button>
      </div>
    </Modal>
  );
}
