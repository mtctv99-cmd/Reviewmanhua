import { getBackendUrl } from "../../api/client";
import { withLocalApiToken } from "../../api/localApiAuth";

/** URL phát file TTS trong project (đường dẫn tương đối từ API). */
export function ttsAssetUrl(relativePath: string): string {
  return withLocalApiToken(
    `${getBackendUrl()}/assets/${encodeURIComponent(relativePath)}`,
  );
}
