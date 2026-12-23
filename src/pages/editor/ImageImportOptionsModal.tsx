import { useId, useState } from "react";
import { Button, Modal } from "../../components/ui";
import type { ImageImportOrder, ImageImportSource } from "./editorImport";

export type ImageImportOptions = { order: ImageImportOrder; sourceMode: ImageImportSource };

type ImageImportOptionsModalProps = {
  open: boolean;
  selectedCount: number;
  onCancel: () => void;
  onImport: (options: ImageImportOptions) => void;
};

export function ImageImportOptionsModal({ open, selectedCount, onCancel, onImport }: ImageImportOptionsModalProps) {
  const titleId = useId();
  const [order, setOrder] = useState<ImageImportOrder>("natural");
  const [sourceMode, setSourceMode] = useState<ImageImportSource>("copy");

  return (
    <Modal open={open} onClose={onCancel} panelClassName="image-import-modal" ariaLabelledBy={titleId} closeOnBackdropClick>
      <div className="modal-header"><h2 id={titleId}>Tùy chọn nhập ảnh</h2></div>
      <div className="modal-body image-import-modal__body">
        <p>Đã chọn {selectedCount} ảnh. Chọn thứ tự và cách lưu ảnh trong dự án.</p>
        <fieldset className="image-import-modal__group">
          <legend>Thứ tự ảnh</legend>
          <label><input type="radio" name="image-import-order" value="natural" checked={order === "natural"} onChange={() => setOrder("natural")} /> Theo tên (2 trước 10)</label>
          <label><input type="radio" name="image-import-order" value="keep_selected" checked={order === "keep_selected"} onChange={() => setOrder("keep_selected")} /> Giữ thứ tự đã chọn</label>
        </fieldset>
        <fieldset className="image-import-modal__group">
          <legend>Lưu ảnh</legend>
          <label><input type="radio" name="image-import-source" value="copy" checked={sourceMode === "copy"} onChange={() => setSourceMode("copy")} /> Sao chép vào dự án</label>
          <label><input type="radio" name="image-import-source" value="link" checked={sourceMode === "link"} onChange={() => setSourceMode("link")} /> Liên kết ảnh gốc</label>
        </fieldset>
      </div>
      <div className="modal-footer">
        <Button variant="ghost" onClick={onCancel}>Hủy</Button>
        <Button onClick={() => onImport({ order, sourceMode })}>Nhập ảnh</Button>
      </div>
    </Modal>
  );
}

type DuplicateChoiceModalProps = {
  open: boolean;
  duplicateCount: number;
  onCancel: () => void;
  onChoose: (choice: "skip" | "keep") => void;
};

export function DuplicateChoiceModal({ open, duplicateCount, onCancel, onChoose }: DuplicateChoiceModalProps) {
  const titleId = useId();
  return (
    <Modal open={open} onClose={onCancel} panelClassName="image-import-modal" ariaLabelledBy={titleId} closeOnBackdropClick>
      <div className="modal-header"><h2 id={titleId}>Ảnh trùng lặp</h2></div>
      <div className="modal-body"><p>Phát hiện {duplicateCount} ảnh trùng. Bạn muốn xử lý thế nào?</p></div>
      <div className="modal-footer image-import-modal__duplicate-actions">
        <Button variant="ghost" onClick={onCancel}>Hủy</Button>
        <Button variant="secondary" onClick={() => onChoose("skip")}>Bỏ qua ảnh trùng</Button>
        <Button onClick={() => onChoose("keep")}>Vẫn nhập</Button>
      </div>
    </Modal>
  );
}
