import {
  MagnifyingGlass, ArrowCounterClockwise, ArrowClockwise,
  Scissors, Sparkle, Check, Plus, Minus,
} from "@phosphor-icons/react";
import { iconSize, iconWeight, Spinner } from "../../components/ui";

type CropToolbarProps = {
  previewZoom: number;
  zoomIn: () => void;
  zoomOut: () => void;
  handleUndo: () => void;
  handleRedo: () => void;
  canUndo: () => boolean;
  canRedo: () => boolean;
  busyState: string;
  handleSaveCrop: () => void;
  handleSuggestHeuristic: () => void;
  saveToHistory: () => void;
  setCuts: React.Dispatch<React.SetStateAction<number[]>>;
};

export function CropToolbar({
  previewZoom, zoomIn, zoomOut, handleUndo, handleRedo,
  canUndo, canRedo, busyState, handleSaveCrop, handleSuggestHeuristic,
  saveToHistory, setCuts,
}: CropToolbarProps) {
  return (
    <aside className="crop-left-toolbar">
      <button type="button" className="crop-left-toolbar-btn" onClick={zoomIn}
        title="Phóng to (Ctrl+cuộn)" aria-label="Phóng to">
        <Plus size={18} weight={iconWeight.regular} />
      </button>
      <span className="crop-left-toolbar-readout" style={{ fontSize: '10px', color: 'var(--text-muted)', fontWeight: 'bold' }}>
        {Math.round(previewZoom * 100)}%
      </span>
      <button type="button" className="crop-left-toolbar-btn" onClick={zoomOut}
        title="Thu nhỏ (Ctrl+cuộn)" aria-label="Thu nhỏ">
        <Minus size={18} weight={iconWeight.regular} />
      </button>
      <div className="crop-left-toolbar-divider" />
      <button type="button" className="crop-left-toolbar-btn" onClick={handleUndo}
        disabled={!canUndo()} title="Hoàn tác (Ctrl+Z)" aria-label="Hoàn tác">
        <ArrowCounterClockwise weight={iconWeight.regular} size={18} />
      </button>
      <button type="button" className="crop-left-toolbar-btn" onClick={handleRedo}
        disabled={!canRedo()} title="Làm lại (Ctrl+Y)" aria-label="Làm lại">
        <ArrowClockwise weight={iconWeight.regular} size={18} />
      </button>
      <div className="crop-left-toolbar-divider" />
      <button type="button" className="crop-left-toolbar-btn"
        onClick={() => { saveToHistory(); setCuts([]); }}
        title="Xóa hết đường cắt" aria-label="Bỏ cắt">
        <Scissors weight={iconWeight.regular} size={18} />
      </button>
      <button type="button" className="crop-left-toolbar-btn"
        onClick={() => void handleSuggestHeuristic()} disabled={busyState !== 'idle'}
        title="Gợi ý cắt nhanh (Heuristic)" aria-label="Gợi ý Heuristic">
        {busyState === 'suggest' ? <span className="crop-ai-spinner crop-ai-inline-spinner" /> : <Sparkle weight={iconWeight.regular} size={18} />}
      </button>
      <button type="button" className="crop-left-toolbar-btn btn-export"
        onClick={() => void handleSaveCrop()} disabled={busyState !== 'idle'}
        title="Lưu & xuất [Ctrl+S]" aria-busy={busyState === 'crop' || undefined}>
        {busyState === 'crop' ? <Spinner size={16} /> : <Check weight={iconWeight.regular} size={18} />}
      </button>
    </aside>
  );
}
