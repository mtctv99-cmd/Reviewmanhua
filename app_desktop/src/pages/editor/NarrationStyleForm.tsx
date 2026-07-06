import { useState, useEffect, useMemo } from "react";
import { fetchJson } from "../../api/client";
import type { ApiResponse } from "../editor/editorTypes";

type NarrationStyleResponse = {
  narrator_style: string;
  genre: string;
  narration_mode: string;
  critic_enabled: boolean;
  allowed_narrator_styles: string[];
  allowed_genres: string[];
};

const STYLE_LABELS: Record<string, { label: string; sample: string }> = {
  "": { label: "Mặc định (theo prompt gốc)", sample: "Hắn dừng lại trước cánh cửa, ánh đèn vàng vọt phủ lên bóng người đứng ngoài." },
  cinematic_dark: { label: "Cinematic Dark · phim noir lạnh", sample: "Bóng hắn đổ dài trên hành lang vắng, chỉ còn tiếng giày khô khốc." },
  dramatic_recap: { label: "Dramatic Recap · kênh review YouTube", sample: "Đỉnh điểm, hắn vung kiếm, cả tòa tháp chao đảo theo từng nhịp." },
  cold_observer: { label: "Cold Observer · quan sát lạnh, ngắn gọn", sample: "Hắn dừng lại ở cửa. Ánh đèn neon vẫn nhấp nháy đều." },
  epic_battle: { label: "Epic Battle · chiến đấu hoành tráng", sample: "Hắn lao thẳng, kiếm bùng lửa lam, xé toạc cả tầng không." },
};

const GENRE_LABELS: Record<string, string> = {
  "": "Không cố định (model tự đoán)",
  action: "Action · tốc độ, va chạm",
  drama: "Drama · cảm xúc, nội tâm",
  comedy: "Comedy · nhịp lỏng, hài",
  horror: "Horror · ám ảnh, im lặng",
  slice_of_life: "Slice of life · đời thường",
  battle: "Battle · chiến đấu liên tục",
  psychological: "Psychological · tâm lý, suy tư",
};

export function NarrationStyleForm({ onClose }: { onClose: () => void }) {
  const [styleState, setStyleState] = useState<NarrationStyleResponse | null>(null);
  const [styleLoading, setStyleLoading] = useState(false);
  const [styleSaving, setStyleSaving] = useState(false);
  const [styleError, setStyleError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setStyleLoading(true);
    setStyleError(null);
    fetchJson<ApiResponse<NarrationStyleResponse>>("/settings/narration-style")
      .then((resp) => { if (!cancelled && resp.ok) setStyleState(resp.data); else if (!cancelled) setStyleError(resp.error || "Lỗi"); })
      .catch((err) => { if (!cancelled) setStyleError(err instanceof Error ? err.message : String(err)); })
      .finally(() => { if (!cancelled) setStyleLoading(false); });
    return () => { cancelled = true; };
  }, []);

  if (styleLoading) return <div>Đang tải...</div>;
  if (!styleState) return <div className="error">Không tải được phong cách: {styleError}</div>;

  return (
    <div className="settings-section">
      <label>Phong cách dẫn truyện</label>
      <select value={styleState.narrator_style}
        onChange={(e) => setStyleState({ ...styleState, narrator_style: e.target.value })}>
        {styleState.allowed_narrator_styles.map((s) => (
          <option key={s} value={s}>{STYLE_LABELS[s]?.label ?? s}</option>
        ))}
      </select>
      <p className="hint">{STYLE_LABELS[styleState.narrator_style]?.sample}</p>

      <label>Thể loại</label>
      <select value={styleState.genre}
        onChange={(e) => setStyleState({ ...styleState, genre: e.target.value })}>
        {styleState.allowed_genres.map((g) => (
          <option key={g} value={g}>{GENRE_LABELS[g] ?? g}</option>
        ))}
      </select>

      <label>Chế độ narration</label>
      <select value={styleState.narration_mode}
        onChange={(e) => setStyleState({ ...styleState, narration_mode: e.target.value })}>
        <option value="scene_beat">Scene Beat (theo từng khung cảnh)</option>
        <option value="per_frame">Per Frame (từng khung hình)</option>
      </select>

      <label>
        <input type="checkbox" checked={styleState.critic_enabled}
          onChange={(e) => setStyleState({ ...styleState, critic_enabled: e.target.checked })} />
        Bật Critic agent (kiểm duyệt)
      </label>
    </div>
  );
}
