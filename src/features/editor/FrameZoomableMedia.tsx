import { localApiTokenQuery } from "../../api/localApiAuth";
import { useRef, useState, type MouseEvent, type SyntheticEvent } from "react";

import { getImageObjectFitContainRect } from "./imageFitRect";
import { RenderZoomIndicator } from "./RenderZoomIndicator";

type FrameLike = {
  index: number;
  image: string | null;
  video_reup: string | null;
  pipeline_state?: {
    render_zoom?: { center_x: number; center_y: number } | null;
  };
};

type Props = {
  frame: FrameLike;
  backendBase: string;
  assetPath: string;
  loading?: "eager" | "lazy";
  onImageLoad: (frameIndex: number, e: SyntheticEvent<HTMLImageElement>) => void;
  onSetRenderZoom: (frameIndex: number, centerX: number, centerY: number) => void;
  onClearRenderZoom: (frameIndex: number) => void;
};

export function FrameZoomableMedia({
  frame,
  backendBase,
  assetPath,
  loading = "lazy",
  onImageLoad,
  onSetRenderZoom,
  onClearRenderZoom,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [imageLoaded, setImageLoaded] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);
  const rz = frame.pipeline_state?.render_zoom;

  function handleImageClick(e: MouseEvent<HTMLImageElement>) {
    e.stopPropagation();
    const img = e.currentTarget;
    if (!img) return;
    const rect = getImageObjectFitContainRect(img);
    if (!rect || rect.width <= 0 || rect.height <= 0) {
      return;
    }
    const nx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const ny = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    onSetRenderZoom(frame.index, nx, ny);
  }

  const encodedAssetPath = encodeURIComponent(assetPath);
  // MẶC ĐỊNH tải bản PREVIEW thu nhỏ (width=480) thay vì ảnh gốc full-res.
  // Lý do: mỗi panel webtoon dài (vd 800x20000px) khi decode RGB chiếm ~48MB;
  // tải toàn bộ ảnh gốc trong danh sách 3000+ frame làm renderer hết bộ nhớ
  // (lỗi "Sự cố bộ nhớ / Renderer Crash"). Ảnh gốc full-res chỉ tải khi user
  // bấm xem chi tiết qua FallbackPreview (giữ cơ chế cũ).
  const previewSrc = `${backendBase}/assets/preview/${encodedAssetPath}?width=480&v=1${localApiTokenQuery("&")}`;
  const primarySrc = previewSrc;
  const fallbackSrc = `${backendBase}/assets/${encodedAssetPath}?v=1${localApiTokenQuery("&")}`;

  return (
    <div
      className="media-container media-container--zoomable"
      ref={containerRef}
      title="Video: ảnh contain như khung này. Chấm đỏ: điểm neo Ken Burns (zoom mượt khi render). Không chấm: ảnh tĩnh."
    >
      {frame.image || frame.video_reup ? (
        <>
          {!imageLoaded && !imageFailed && (
            <div className="frame-media-skeleton" aria-hidden />
          )}
          <img
            ref={imgRef}
            className="preview-image-real"
            loading={loading}
            decoding="async"
            fetchPriority={loading === "eager" ? "high" : "auto"}
            src={primarySrc}
            alt={`Xem trước khung ${frame.index + 1}`}
            onLoad={(e) => {
              setImageLoaded(true);
              setImageFailed(false);
              onImageLoad(frame.index, e);
            }}
            onClick={handleImageClick}
            onError={(e) => {
              const target = e.currentTarget;
              if (target.src === fallbackSrc) {
                target.src = "";
                target.alt = "Không tải được ảnh";
                setImageFailed(true);
                setImageLoaded(true);
              } else {
                target.src = fallbackSrc;
              }
            }}
          />
          <RenderZoomIndicator center={rz ?? null} containerRef={containerRef} imgRef={imgRef} />
          {rz ? (
            <button
              type="button"
              className="render-zoom-clear-btn"
              title="Xóa điểm đánh dấu trên ảnh"
              onClick={(e) => {
                e.stopPropagation();
                onClearRenderZoom(frame.index);
              }}
            >
              Bỏ zoom
            </button>
          ) : null}
        </>
      ) : (
        <div className="preview-placeholder">Chưa có media</div>
      )}
    </div>
  );
}
