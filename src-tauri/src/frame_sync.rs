use std::collections::hash_map::DefaultHasher;
use std::fs::File;
use std::hash::{Hash, Hasher};
use std::io;
use std::path::Path;

use sha2::{Digest, Sha256};

use crate::models::{RenderProfile, Scene};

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

    fn content_digest(path: &Path) -> io::Result<String> {
        let mut hasher = Sha256::new();
        let bytes = io::copy(&mut File::open(path)?, &mut hasher)?;
        if bytes == 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Empty media file",
            ));
        }
        Ok(format!("{:x}", hasher.finalize()))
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

    fn frame_sync_hash(
        text: &str,
        media_path: &Path,
        audio_path: Option<&Path>,
        cx: f32,
        cy: f32,
        base_zoom: f32,
        duration_sec: f32,
        render_hash: &str,
    ) -> io::Result<String> {
        let mut hasher = DefaultHasher::new();
        // Version tag để tự động vô hiệu hoá cache segment cũ khi nâng cấp engine subpixel
        "v2_subpixel_bicubic_engine_v3".hash(&mut hasher);
        text.trim().to_lowercase().hash(&mut hasher);
        Self::content_digest(media_path)?.hash(&mut hasher);
        audio_path
            .map(Self::content_digest)
            .transpose()?
            .hash(&mut hasher);
        Self::zoom_hash(cx, cy, base_zoom).hash(&mut hasher);
        // Độ dài audio quyết định độ dài segment — nếu audio đổi (đổi giọng/engine)
        // thì segment cũ (nén độ dài cũ) phải bị vô hiệu hoá, không tái dùng.
        ((duration_sec.max(0.0) * 1000.0).round() as u64).hash(&mut hasher);
        render_hash.hash(&mut hasher);
        Ok(format!("{:x}", hasher.finish()))
    }

    pub fn render_chunk_hash(scenes: &[Scene], render_hash: &str) -> io::Result<String> {
        let mut hasher = DefaultHasher::new();
        "v6_single_pass_chunk_content_sha256".hash(&mut hasher);
        for scene in scenes {
            Self::frame_sync_hash(
                &scene.narration_text,
                Path::new(&scene.image_path),
                scene.audio_path.as_deref().map(Path::new),
                scene.zoom_center[0],
                scene.zoom_center[1],
                scene.base_zoom,
                scene.duration_sec,
                render_hash,
            )?
            .hash(&mut hasher);
        }
        render_hash.hash(&mut hasher);
        Ok(format!("{:x}", hasher.finish()))
    }

    pub fn is_segment_valid(
        segment_path: &Path,
        expected_hash: &str,
        manifest_path: &Path,
    ) -> bool {
        if !segment_path.exists() || segment_path.metadata().map(|m| m.len()).unwrap_or(0) == 0 {
            return false;
        }
        std::fs::read_to_string(manifest_path).is_ok_and(|content| content.trim() == expected_hash)
    }

    pub fn is_chunk_valid(chunk_path: &Path, expected_hash: &str, manifest_path: &Path) -> bool {
        if !chunk_path.exists() || chunk_path.metadata().map(|m| m.len()).unwrap_or(0) == 0 {
            return false;
        }
        // Chunk chỉ hợp lệ khi manifest khớp CHÍNH XÁC hash hiện tại.
        // Nới lỏng (chấp nhận manifest bất kỳ) sẽ tái dùng chunk cũ render từ
        // bản engine trước đó (chưa có hiệu ứng single-pass) khiến video mới
        // mất toàn bộ hiệu ứng anti-copyright dù profile đã bật.
        let Ok(content) = std::fs::read_to_string(manifest_path) else {
            return false;
        };
        let Some((key, digest)) = content.trim().split_once('\n') else {
            return false;
        };
        key == expected_hash
            && Self::content_digest(chunk_path).is_ok_and(|actual| actual == digest)
    }

    pub fn save_segment_manifest(manifest_path: &Path, hash: &str) {
        let _ = std::fs::write(manifest_path, hash);
    }

    pub fn save_chunk_manifest(
        chunk_path: &Path,
        manifest_path: &Path,
        hash: &str,
    ) -> io::Result<()> {
        let digest = Self::content_digest(chunk_path)?;
        std::fs::write(manifest_path, format!("{hash}\n{digest}"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::{self, FileTimes, OpenOptions};
    use std::time::{Duration, UNIX_EPOCH};

    fn write_with_fixed_mtime(path: &Path, bytes: &[u8]) {
        fs::write(path, bytes).unwrap();
        let fixed = UNIX_EPOCH + Duration::from_secs(1_700_000_000);
        OpenOptions::new()
            .write(true)
            .open(path)
            .unwrap()
            .set_times(FileTimes::new().set_modified(fixed))
            .unwrap();
    }

    fn wav(sample: [u8; 2]) -> Vec<u8> {
        let mut bytes = b"RIFF\x26\0\0\0WAVEfmt \x10\0\0\0\x01\0\x01\0".to_vec();
        bytes.extend_from_slice(b"\x40\x1f\0\0\x80\x3e\0\0\x02\0\x10\0data\x02\0\0\0");
        bytes.extend_from_slice(&sample);
        bytes
    }

    #[test]
    fn render_cache_rejects_changed_image_audio_and_chunk_bytes_with_equal_metadata() {
        let root = std::env::temp_dir().join(format!("mk-cache-{}", uuid::Uuid::new_v4()));
        fs::create_dir(&root).unwrap();
        let image = root.join("frame.ppm");
        let audio = root.join("narration.wav");
        let chunk = root.join("chunk.mp4");
        let manifest = root.join("chunk.manifest");
        let original_image = b"P6\n1 1\n255\n\xff\x00\x00";
        let original_audio = wav([0, 0]);
        write_with_fixed_mtime(&image, original_image);
        write_with_fixed_mtime(&audio, &original_audio);

        let scene = Scene {
            image_path: image.to_string_lossy().into_owned(),
            narration_text: "Lời kể thủ công".into(),
            audio_path: Some(audio.to_string_lossy().into_owned()),
            ..Scene::default()
        };
        let key = || FrameSync::render_chunk_hash(std::slice::from_ref(&scene), "profile");
        let original_key = key().unwrap();
        fs::write(&chunk, b"original cached chunk").unwrap();
        FrameSync::save_chunk_manifest(&chunk, &manifest, &original_key).unwrap();
        assert!(FrameSync::is_chunk_valid(
            &chunk,
            &key().unwrap(),
            &manifest
        ));

        let image_metadata_key = FrameSync::media_hash(&image);
        write_with_fixed_mtime(&image, b"P6\n1 1\n255\n\x00\xff\x00");
        assert_eq!(FrameSync::media_hash(&image), image_metadata_key);
        assert!(!FrameSync::is_chunk_valid(
            &chunk,
            &key().unwrap(),
            &manifest
        ));
        write_with_fixed_mtime(&image, original_image);

        let audio_metadata_key = FrameSync::media_hash(&audio);
        write_with_fixed_mtime(&audio, &wav([0x80, 0x10]));
        assert_eq!(FrameSync::media_hash(&audio), audio_metadata_key);
        assert!(!FrameSync::is_chunk_valid(
            &chunk,
            &key().unwrap(),
            &manifest
        ));
        write_with_fixed_mtime(&audio, &original_audio);
        assert!(FrameSync::is_chunk_valid(
            &chunk,
            &key().unwrap(),
            &manifest
        ));

        fs::write(&chunk, b"x").unwrap();
        assert!(!FrameSync::is_chunk_valid(&chunk, &original_key, &manifest));
        fs::remove_file(&audio).unwrap();
        assert!(key().is_err());

        for file in [image, chunk, manifest] {
            fs::remove_file(file).unwrap();
        }
        fs::remove_dir(root).unwrap();
    }
}
