import { type RefObject, useEffect, useRef } from "react";

type Options = {
  open: boolean;
  onClose: () => void;
  /** Phần tử chứa focusable controls (role="dialog") */
  containerRef: RefObject<HTMLElement | null>;
  /** Trả về false để không đóng bằng Escape (ví dụ đang xử lý) */
  canClose?: () => boolean;
};

/**
 * Escape đóng dialog, focus phần tử đầu tiên khi mở, khôi phục focus khi đóng.
 * onClose / canClose đọc qua ref để không đăng ký lại listener mỗi render.
 */
export function useDialogA11y({ open, onClose, containerRef, canClose }: Options) {
  const onCloseRef = useRef(onClose);
  const canCloseRef = useRef(canClose);

  onCloseRef.current = onClose;
  canCloseRef.current = canClose;

  useEffect(() => {
    if (!open) {
      return;
    }

    const previous = document.activeElement as HTMLElement | null;

    const focusFirst = () => {
      const root = containerRef.current;
      if (!root) {
        return;
      }
      const focusable = root.querySelector<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      (focusable ?? root).focus();
    };

    window.setTimeout(focusFirst, 0);

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        const allow = canCloseRef.current?.() ?? true;
        if (!allow) {
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
      }
    }

    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      if (previous && document.contains(previous)) {
        previous.focus();
      }
    };
  }, [open, containerRef]);
}
