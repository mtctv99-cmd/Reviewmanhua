use std::collections::hash_map::DefaultHasher;
use std::hash::{Hash, Hasher};
use std::path::Path;

use crate::models::RenderProfile;

pub struct FrameSync;

impl FrameSync {
    pub fn text_hash(text: &str) -> String {
        let preprocessed = text.trim().to_lowercase();
        let mut hasher = DefaultHasher::new();
        preprocessed.hash(&mut hasher);
        format!("{:x}", hasher.finish())
    }

    pub fn media_hash(path: &Path) -> String {
        let mut hasher = DefaultHasher::new();
        if let Ok(meta) = std::fs::metadata(path) {
            if let Ok(modified) = meta.modified() {
                modified.hash(&mut hasher);
            }
            meta.len().hash(&mut hasher);
        }
        format!("{:x}", hasher.finish())
    }

    pub fn zoom_hash(cx: f32, cy: f32, base_zoom: f32) -> String {
        let mut hasher = DefaultHasher::new();
        ((cx * 10000.0) as u32).hash(&mut hasher);
        ((cy * 10000.0) as u32).hash(&mut hasher);
        ((base_zoom * 10000.0) as u32).hash(&mut hasher);
        format!("{:x}", hasher.finish())
    }

    pub fn render_settings_hash(
        silence_sec: f32,
        auto_zoom: bool,
        fps: u32,
        blur_luma: u32,
        blur_chroma: u32,
        zoom_delta_max: f32,
        zoom_speed: f32,
        aspect_ratio: &str,
        draft_mode: bool,
    ) -> String {
        let mut hasher = DefaultHasher::new();
        ((silence_sec * 1000.0) as u32).hash(&mut hasher);
        auto_zoom.hash(&mut hasher);
        fps.hash(&mut hasher);
        blur_luma.hash(&mut hasher);
        blur_chroma.hash(&mut hasher);
        ((zoom_delta_max * 10000.0) as u32).hash(&mut hasher);
        ((zoom_speed * 1000.0) as u32).hash(&mut hasher);
        aspect_ratio.hash(&mut hasher);
        draft_mode.hash(&mut hasher);
        format!("{:x}", hasher.finish())
    }

    pub fn render_profile_hash(profile: &RenderProfile) -> String {
        let mut hasher = DefaultHasher::new();
        "v5_chunk_aac_editlist".hash(&mut hasher);
        serde_json::to_string(profile)
            .unwrap_or_default()
            .hash(&mut hasher);
        format!("{:x}", hasher.finish())
    }

    pub fn frame_sync_hash(
        text: &str,
        media_path: &Path,
        cx: f32,
        cy: f32,
        base_zoom: f32,
        duration_sec: f32,
        render_hash: &str,
    ) -> String {
        let mut hasher = DefaultHasher::new();
        // Version tag để tự động vô hiệu hoá cache segment cũ khi nâng cấp engine subpixel
        "v2_subpixel_bicubic_engine_v3".hash(&mut hasher);
        text.trim().to_lowercase().hash(&mut hasher);
        Self::media_hash(media_path).hash(&mut hasher);
        Self::zoom_hash(cx, cy, base_zoom).hash(&mut hasher);
        // Độ dài audio quyết định độ dài segment — nếu audio đổi (đổi giọng/engine)
        // thì segment cũ (nén độ dài cũ) phải bị vô hiệu hoá, không tái dùng.
        ((duration_sec.max(0.0) * 1000.0).round() as u64).hash(&mut hasher);
        render_hash.hash(&mut hasher);
        format!("{:x}", hasher.finish())
    }

    pub fn chunk_sync_hash(
        frame_hashes: &[String],
        render_hash: &str,
    ) -> String {
        let mut hasher = DefaultHasher::new();
        "v5_single_pass_chunk_aac_editlist".hash(&mut hasher);
        for h in frame_hashes {
            h.hash(&mut hasher);
        }
        render_hash.hash(&mut hasher);
        format!("{:x}", hasher.finish())
    }

    pub fn is_segment_valid(
        segment_path: &Path,
        expected_hash: &str,
        manifest_path: &Path,
    ) -> bool {
        if !segment_path.exists() || segment_path.metadata().map(|m| m.len()).unwrap_or(0) == 0 {
            return false;
        }
        if let Ok(content) = std::fs::read_to_string(manifest_path) {
            content.trim() == expected_hash
        } else {
            false
        }
    }

    pub fn is_chunk_valid(
        chunk_path: &Path,
        expected_hash: &str,
        manifest_path: &Path,
    ) -> bool {
        if !chunk_path.exists() || chunk_path.metadata().map(|m| m.len()).unwrap_or(0) == 0 {
            return false;
        }
        // Chunk chỉ hợp lệ khi manifest khớp CHÍNH XÁC hash hiện tại.
        // Nới lỏng (chấp nhận manifest bất kỳ) sẽ tái dùng chunk cũ render từ
        // bản engine trước đó (chưa có hiệu ứng single-pass) khiến video mới
        // mất toàn bộ hiệu ứng anti-copyright dù profile đã bật.
        if let Ok(content) = std::fs::read_to_string(manifest_path) {
            content.trim() == expected_hash
        } else {
            false
        }
    }

    pub fn save_segment_manifest(manifest_path: &Path, hash: &str) {
        let _ = std::fs::write(manifest_path, hash);
    }

    pub fn save_chunk_manifest(manifest_path: &Path, hash: &str) {
        let _ = std::fs::write(manifest_path, hash);
    }
}
