import { memo } from "react";
import { workflowAssetPreviewUrl } from "../downloadCrop/workflowAsset";

export const CropPreviewImage = memo(function CropPreviewImage({
  assetUrl, name, index, top, width, height, scale, canvasW,
}: {
  assetUrl: string; name: string; index: number; top: number;
  width: number; height: number; scale: number; canvasW: number;
}) {
  const leftPx = Math.max(0, ((canvasW - width) / 2) * scale);
  return (
    <img
      src={workflowAssetPreviewUrl(assetUrl, 400)}
      alt=""
      className="download-crop-preview-image"
      loading="eager"
      decoding="async"
      style={{
        position: "absolute",
        top: `${top * scale}px`,
        left: `${leftPx}px`,
        width: `${width * scale}px`,
        height: `${height * scale}px`,
      }}
    />
  );
});
