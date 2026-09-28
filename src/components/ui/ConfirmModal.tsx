import { useId } from "react";
import { X } from "@phosphor-icons/react";

import { Button } from "./Button";
import { iconSize, iconWeight } from "./iconTokens";
import { Modal } from "./Modal";

export type ConfirmModalProps = {
  open: boolean;
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  onConfirm: () => void;
  onCancel: () => void;
  /** Confirm button uses danger styling (destructive actions) */
  danger?: boolean;
};

export function ConfirmModal({
  open,
  title,
  message,
  confirmLabel = "Xác nhận",
  cancelLabel = "Hủy",
  onConfirm,
  onCancel,
  danger = false,
}: ConfirmModalProps) {
  const titleId = useId();

  return (
    <Modal open={open} onClose={onCancel} panelClassName="confirm-modal-panel" ariaLabelledBy={titleId}>
      <div className="modal-header">
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="close-btn modal-close" onClick={onCancel} aria-label="Đóng">
          <X size={iconSize.md} weight={iconWeight.regular} />
        </button>
      </div>
      <div className="modal-body">
        <p className="confirm-modal-message">{message}</p>
      </div>
      <div className="modal-footer">
        <Button variant="ghost" onClick={onCancel}>
          {cancelLabel}
        </Button>
        <Button variant={danger ? "danger" : "primary"} onClick={onConfirm}>
          {confirmLabel}
        </Button>
      </div>
    </Modal>
  );
}
