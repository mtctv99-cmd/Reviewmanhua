import { getBackendUrl } from "../../api/client";

/** URL phát file TTS trong project (đường dẫn tương đối từ API). */
export function ttsAssetUrl(relativePath: string): string {
  return `${getBackendUrl()}/assets/${encodeURIComponent(relativePath)}`;
}
