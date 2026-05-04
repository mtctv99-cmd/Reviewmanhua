import { type ReactNode, useRef } from "react";

import { useDialogA11y } from "../../hooks/useDialogA11y";

import "./Modal.css";

export type ModalProps = {
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  /** class trên lớp phủ (ví dụ crop-import-folder-overlay) */
  shellClassName?: string;
  /** class trên panel — thường kèm modifier (download-crop-modal, ai-settings-popup, …) */
  panelClassName?: string;
  /** id phần tử tiêu đề cho aria-labelledby */
  ariaLabelledBy?: string;
  ariaDescribedBy?: string;
  /** Escape / logic đóng tùy chỉnh */
  canClose?: () => boolean;
  /** Click nền đóng (mặc định true) */
  closeOnBackdropClick?: boolean;
};

/**
 * Overlay + panel + useDialogA11y. Dùng class: modal-shell, modal-panel; nút đóng: close-btn hoặc modal-close.
 */
export function Modal({
  open,
  onClose,
  children,
  shellClassName = "",
  panelClassName = "",
  ariaLabelledBy,
  ariaDescribedBy,
  canClose,
  closeOnBackdropClick = true,
}: ModalProps) {
  const panelRef = useRef<HTMLDivElement>(null);

  useDialogA11y({
    open,
    onClose,
    containerRef: panelRef,
    canClose,
  });

  if (!open) {
    return null;
  }

  function handleBackdrop() {
    if (!closeOnBackdropClick) {
      return;
    }
    if (canClose && !canClose()) {
      return;
    }
    onClose();
  }

  return (
    <div
      className={`modal-shell modal-overlay ${shellClassName}`.trim()}
      role="presentation"
      onClick={closeOnBackdropClick ? handleBackdrop : undefined}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        className={`modal-panel modal-content modern-popup ${panelClassName}`.trim()}
        onClick={(event) => event.stopPropagation()}
      >
        {children}
      </div>
    </div>
  );
}
