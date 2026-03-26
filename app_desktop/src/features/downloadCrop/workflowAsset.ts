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
