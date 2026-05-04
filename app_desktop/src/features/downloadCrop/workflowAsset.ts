import { getBackendUrl } from "../../api/client";

/** URL đầy đủ cho ảnh workflow (`/assets/...` từ API). */
export function workflowAssetUrl(assetPath: string): string {
  if (!assetPath) {
    return "";
  }
  if (assetPath.startsWith("http://") || assetPath.startsWith("https://")) {
    return assetPath;
  }
  const base = getBackendUrl().replace(/\/$/, "");
  const path = assetPath.startsWith("/") ? assetPath : `/${assetPath}`;
  return `${base}${path}`;
}

/** URL preview đã optimize (resize + WebP) cho crop modal. */
export function workflowAssetPreviewUrl(assetPath: string, width: number = 400): string {
  if (!assetPath) {
    return "";
  }
  if (assetPath.startsWith("http://") || assetPath.startsWith("https://")) {
    return assetPath;
  }
  const base = getBackendUrl().replace(/\/$/, "");
  let path = assetPath.startsWith("/") ? assetPath : `/${assetPath}`;
  if (path.startsWith("/assets/")) {
    path = path.substring(7); // Đổi từ /assets/D:/... thành /D:/...
  }
  return `${base}/assets/preview${path}?width=${width}`;
}
