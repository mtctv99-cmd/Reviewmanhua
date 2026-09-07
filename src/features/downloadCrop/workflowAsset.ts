import { getBackendUrl } from "../../api/client";
import { withLocalApiToken } from "../../api/localApiAuth";

/** URL đầy đủ cho ảnh workflow (`/assets/...` từ API). */
export function workflowAssetUrl(assetPath: string): string {
  if (!assetPath) {
    return "";
  }
  if (assetPath.startsWith("http://") || assetPath.startsWith("https://")) {
    return assetPath;
  }
  const base = getBackendUrl().replace(/\/$/, "");
  let path = assetPath.trim();
  if (!path.startsWith("/")) {
    path = `/${path}`;
  }
  return withLocalApiToken(`${base}${path}`);
}

/** URL preview cho crop modal. */
export function workflowAssetPreviewUrl(assetPath: string, width: number = 400): string {
  if (!assetPath) {
    return "";
  }
  if (assetPath.startsWith("http://") || assetPath.startsWith("https://")) {
    return assetPath;
  }
  const base = getBackendUrl().replace(/\/$/, "");
  let path = assetPath.trim();
  if (path.startsWith("/assets/")) {
    path = path.slice(8);
  } else if (path.startsWith("assets/")) {
    path = path.slice(7);
  } else if (path.startsWith("/")) {
    path = path.slice(1);
  }
  return withLocalApiToken(`${base}/assets/preview/${path}?width=${width}`);
}
