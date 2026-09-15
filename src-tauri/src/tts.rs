use crate::process_util;
use crate::models::GlobalSettings;
use anyhow::{anyhow, Result};
use log::warn;
use std::collections::hash_map::DefaultHasher;
use std::fs;
use std::hash::{Hash, Hasher};
use std::path::Path;
use tokio::fs::File;
use tokio::io::AsyncWriteExt;

pub struct TtsService {
    client: reqwest::Client,
}

impl TtsService {
    pub fn new() -> Self {
        Self {
            client: reqwest::Client::builder()
                .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
                .timeout(std::time::Duration::from_secs(90))
                .build()
                .unwrap_or_else(|_| reqwest::Client::new()),
        }
    }

    pub fn calculate_hash(text: &str, engine: &str, voice_id: &str) -> String {
        let mut hasher = DefaultHasher::new();
        text.hash(&mut hasher);
        engine.hash(&mut hasher);
        voice_id.hash(&mut hasher);
        format!("{:x}", hasher.finish())
    }

    pub fn is_cache_valid(audio_path: &Path, meta_path: &Path, expected_hash: &str) -> bool {
        if !audio_path.exists() || !meta_path.exists() {
            return false;
        }
        // File audio phải lớn hơn 256 bytes (tránh file lỗi HTML / error 502 lưu nhầm)
        let file_size = fs::metadata(audio_path).map(|m| m.len()).unwrap_or(0);
        if file_size < 256 {
            let _ = fs::remove_file(audio_path);
            let _ = fs::remove_file(meta_path);
            return false;
        }
        if let Ok(meta) = fs::read_to_string(meta_path) {
            meta.trim() == expected_hash
        } else {
            false
        }
    }

    pub async fn synthesize(
        &self,
        text: &str,
        output_path: &Path,
        settings: &GlobalSettings,
        force: bool,
    ) -> Result<()> {
        let cleaned = Self::preprocess_text_for_tts(text);
        if cleaned.is_empty() {
            return Err(anyhow!("Text rỗng không thể tạo TTS"));
        }

        let engine = &settings.render_profile.tts.engine;
        let voice_id = &settings.render_profile.tts.voice_id;
        let hash = Self::calculate_hash(&cleaned, engine, voice_id);
        let meta_path = output_path.with_extension("meta");

        // `force` (force_tts) bỏ qua cache để tạo lại giọng đọc.
        if !force && Self::is_cache_valid(output_path, &meta_path, &hash) {
            return Ok(());
        }

        if let Some(parent) = output_path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }

        let result = match engine.as_str() {
            "vbee" | "omnivoice" => self.synthesize_vbee_retry(&cleaned, output_path, settings).await,
            "edge" => self.synthesize_edge_retry(&cleaned, output_path, voice_id).await,
            _ => Err(anyhow!("Engine TTS '{}' không được hỗ trợ", engine)),
        };

        if let Err(e) = result {
            let _ = fs::remove_file(output_path);
            let _ = fs::remove_file(&meta_path);
            return Err(e);
        }

        let _ = fs::write(meta_path, hash);
        Ok(())
    }

    async fn synthesize_vbee_retry(
        &self,
        text: &str,
        output_path: &Path,
        settings: &GlobalSettings,
    ) -> Result<()> {
        let max_retries = 3;
        let mut last_err = String::new();

        for attempt in 0..max_retries {
            match self.synthesize_vbee(text, output_path, settings).await {
                Ok(_) => return Ok(()),
                Err(e) => {
                    warn!("Vbee/OmniVoice TTS attempt {} thất bại: {:?}", attempt + 1, e);
                    last_err = e.to_string();
                    if attempt < max_retries - 1 {
                        let delay = 2000 * (attempt as u64 + 1);
                        tokio::time::sleep(std::time::Duration::from_millis(delay)).await;
                    }
                }
            }
        }
        Err(anyhow!("Vbee TTS thất bại sau {} lần thử: {}", max_retries, last_err))
    }

    async fn synthesize_edge_retry(&self, text: &str, output_path: &Path, voice_id: &str) -> Result<()> {
        let max_retries = 3;
        let mut last_err = String::new();

        for attempt in 0..max_retries {
            match self.synthesize_edge(text, output_path, voice_id).await {
                Ok(_) => return Ok(()),
                Err(e) => {
                    warn!("Edge TTS attempt {} thất bại: {:?}", attempt + 1, e);
                    last_err = e.to_string();
                    if attempt < max_retries - 1 {
                        let delay = 1000 * (attempt as u64 + 1);
                        tokio::time::sleep(std::time::Duration::from_millis(delay)).await;
                    }
                }
            }
        }
        Err(anyhow!("Edge TTS thất bại sau {} lần thử: {}", max_retries, last_err))
    }

    /// Khớp chuẩn API OmniVoice / Vbee server của MK Studio (Async Job API / Synchronous endpoint)
    async fn synthesize_vbee(
        &self,
        text: &str,
        output_path: &Path,
        settings: &GlobalSettings,
    ) -> Result<()> {
        let base_url = settings.vbee_tts.url.trim_end_matches('/');
        let api_key = &settings.vbee_tts.api_key;
        let voice_id = if !settings.render_profile.tts.voice_id.is_empty() {
            &settings.render_profile.tts.voice_id
        } else {
            "ngoc_huyen"
        };

        // 1. Thử gọi API tạo Job (Async generate API - chuẩn OmniVoice v1)
        let gen_url = format!("{}/api/tts/generate", base_url);
        let body = serde_json::json!({
            "text": text,
            "voice_id": voice_id,
            "quality": "standard"
        });

        let mut req = self.client.post(&gen_url).json(&body);
        if !api_key.is_empty() {
            req = req.header("X-API-Key", api_key).header("Authorization", format!("Bearer {}", api_key));
        }

        let resp_res = req.send().await;

        if let Ok(resp) = resp_res {
            if resp.status().is_success() {
                if let Ok(job_data) = resp.json::<serde_json::Value>().await {
                    if let Some(job_id) = job_data.get("job_id").and_then(|v| v.as_str()) {
                        // Poll job status
                        let status_url = format!("{}/api/tts/jobs/{}", base_url, job_id);
                        let audio_url = format!("{}/api/tts/jobs/{}/audio", base_url, job_id);

                        for _ in 0..240 {
                            tokio::time::sleep(std::time::Duration::from_millis(300)).await;
                            let mut poll_req = self.client.get(&status_url);
                            if !api_key.is_empty() {
                                poll_req = poll_req.header("X-API-Key", api_key).header("Authorization", format!("Bearer {}", api_key));
                            }
                            if let Ok(poll_resp) = poll_req.send().await {
                                if let Ok(poll_json) = poll_resp.json::<serde_json::Value>().await {
                                    let status = poll_json.get("status").and_then(|s| s.as_str()).unwrap_or("").to_uppercase();
                                    if status == "COMPLETED" {
                                        let mut dl_req = self.client.get(&audio_url);
                                        if !api_key.is_empty() {
                                            dl_req = dl_req.header("X-API-Key", api_key).header("Authorization", format!("Bearer {}", api_key));
                                        }
                                        let dl_resp = dl_req.send().await?;
                                        if !dl_resp.status().is_success() {
                                            return Err(anyhow!("Tải audio TTS thất bại: HTTP {}", dl_resp.status()));
                                        }
                                        let bytes = dl_resp.bytes().await?;
                                        if bytes.len() < 256 {
                                            return Err(anyhow!(
                                                "Audio TTS tải về không hợp lệ ({} bytes): {}",
                                                bytes.len(),
                                                String::from_utf8_lossy(&bytes)
                                            ));
                                        }
                                        if let Some(parent) = output_path.parent() {
                                            let _ = tokio::fs::create_dir_all(parent).await;
                                        }
                                        let mut file = File::create(output_path).await?;
                                        file.write_all(&bytes).await?;
                                        return Ok(());
                                    } else if status == "FAILED" || status == "ERROR" {
                                        return Err(anyhow!("OmniVoice job {} thất bại", job_id));
                                    }
                                }
                            }
                        }
                        return Err(anyhow!("OmniVoice job {} timeout sau 120s", job_id));
                    }
                }
            } else if resp.status() == reqwest::StatusCode::NOT_FOUND {
                // Chỉ khi endpoint /api/tts/generate không tồn tại mới thử fallback /v1/tts
            } else {
                return Err(anyhow!("OmniVoice API lỗi: HTTP {}", resp.status()));
            }
        } else if let Err(e) = resp_res {
            return Err(anyhow!("Kết nối TTS API thất bại: {:?}", e));
        }

        // 2. Fallback: Direct endpoint /v1/tts hoặc /api/tts
        let direct_url = format!("{}/v1/tts", base_url);
        let direct_body = serde_json::json!({
            "text": text,
            "voice": voice_id,
            "voice_id": voice_id,
            "input_type": "text"
        });

        let mut d_req = self.client.post(&direct_url).json(&direct_body);
        if !api_key.is_empty() {
            d_req = d_req.header("Authorization", format!("Bearer {}", api_key)).header("x-api-key", api_key);
        }

        let d_resp = d_req.send().await?;
        if !d_resp.status().is_success() {
            return Err(anyhow!("TTS API lỗi: HTTP {}", d_resp.status()));
        }

        let bytes = d_resp.bytes().await?;
        if bytes.len() < 256 {
            return Err(anyhow!(
                "Audio TTS tải về quá nhỏ hoặc chứa mã lỗi ({} bytes): {}",
                bytes.len(),
                String::from_utf8_lossy(&bytes)
            ));
        }
        if let Some(parent) = output_path.parent() {
            let _ = tokio::fs::create_dir_all(parent).await;
        }
        let mut file = File::create(output_path).await?;
        file.write_all(&bytes).await?;
        Ok(())
    }

    async fn synthesize_edge(&self, text: &str, output_path: &Path, voice_id: &str) -> Result<()> {
        let voice = if !voice_id.is_empty() { voice_id } else { "vi-VN-HoaiMyNeural" };
        let url = format!(
            "https://tts.maika.sbs/api/tts?text={}&voice={}",
            urlencoding::encode(text),
            voice
        );

        let resp = self.client.get(&url).send().await?;
        if !resp.status().is_success() {
            return Err(anyhow!("Edge TTS API lỗi: HTTP {}", resp.status()));
        }

        let bytes = resp.bytes().await?;
        if bytes.len() < 256 {
            return Err(anyhow!(
                "Edge TTS audio tải về quá nhỏ hoặc chứa mã lỗi ({} bytes): {}",
                bytes.len(),
                String::from_utf8_lossy(&bytes)
            ));
        }
        let mut file = File::create(output_path).await?;
        file.write_all(&bytes).await?;
        Ok(())
    }

    pub async fn get_audio_duration(&self, ffprobe_bin: &str, audio_path: &Path) -> Result<f32> {
        let output = process_util::tokio_cmd(ffprobe_bin)
            .args([
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                audio_path.to_str().unwrap_or_default(),
            ])
            .output()
            .await?;

        if output.status.success() {
            let text = String::from_utf8_lossy(&output.stdout);
            if let Ok(dur) = text.trim().parse::<f32>() {
                if dur > 0.0 {
                    return Ok(dur);
                }
            }
        }
        Err(anyhow!("Không thể xác định thời lượng file audio TTS: {}", audio_path.display()))
    }

    pub fn add_silence_padding(audio_path: &Path, silence_sec: f32, ffmpeg_bin: &str, output_path: &Path) -> Result<()> {
        if silence_sec <= 0.0 {
            std::fs::copy(audio_path, output_path)?;
            return Ok(());
        }

        let status = process_util::std_cmd(ffmpeg_bin)
            .args([
                "-y",
                "-i", audio_path.to_str().unwrap(),
                "-af", &format!("apad=pad_dur={}", silence_sec),
                "-t", "120",
                output_path.to_str().unwrap(),
            ])
            .status()?;

        if !status.success() {
            std::fs::copy(audio_path, output_path)?;
        }
        Ok(())
    }

    pub fn preprocess_text_for_tts(text: &str) -> String {
        let mut result = text.trim().to_string();
        // Bỏ markdown còn sót từ AI
        for pat in ["**", "__", ">>", "<<", "##", "~~"] {
            result = result.replace(pat, "");
        }
        // Chuẩn hoá dấu ba chấm / ellipsis: TTS đọc "chấm chấm chấm" rất dở
        for pat in ["...", "…", "···", ". . ."] {
            result = result.replace(pat, ",");
        }
        // Bỏ quote rác bao quanh, giữ thoại bên trong
        result = result
            .split_whitespace()
            .map(|w| {
                let t = w.trim_matches(|c| matches!(c, '"' | '`' | '\'' | '“' | '”' | '‘' | '’'));
                // Từ chỉ còn dấu câu lẻ -> bỏ
                if t.chars().all(|c| matches!(c, '"' | '`' | '\'' | '“' | '”' | '‘' | '’' | '*' | '#' | '~' | '_' | '>' | '<')) {
                    String::new()
                } else {
                    t.to_string()
                }
            })
            .filter(|w| !w.is_empty())
            .collect::<Vec<_>>()
            .join(" ");
        // Gộp dấu câu lặp: ",," -> ",", ".." -> ".", "!!" -> "!"
        let mut out = String::with_capacity(result.len());
        let mut prev: Option<char> = None;
        for c in result.chars() {
            let norm = match c {
                '“' | '”' => '"',
                '‘' | '’' => '\'',
                _ => c,
            };
            let is_punct = matches!(norm, ',' | '.' | '!' | '?' | ':' | ';' | '"' | '\'' | '-');
            if is_punct && Some(norm) == prev {
                continue;
            }
            out.push(norm);
            prev = Some(norm);
        }
        // Xoá space trước dấu câu: "word ," -> "word,"
        let mut fixed = String::with_capacity(out.len());
        let chars: Vec<char> = out.chars().collect();
        for (i, &c) in chars.iter().enumerate() {
            if c == ' ' {
                if let Some(&next) = chars.get(i + 1) {
                    if matches!(next, ',' | '.' | '!' | '?' | ':' | ';') {
                        continue;
                    }
                }
            }
            fixed.push(c);
        }
        fixed.split_whitespace().collect::<Vec<&str>>().join(" ")
    }

    pub fn get_voices(engine: &str) -> Vec<(String, String)> {
        match engine {
            "vbee" | "omnivoice" => vec![
                ("ngoc_huyen".to_string(), "Ngọc Huyền".to_string()),
                ("thai".to_string(), "Thái".to_string()),
                ("BV074_streaming".to_string(), "TikTok - Nữ VN".to_string()),
                ("BV075_streaming".to_string(), "TikTok - Nam VN".to_string()),
            ],
            "edge" => vec![
                ("vi-VN-HoaiMyNeural".to_string(), "Hoài My".to_string()),
                ("vi-VN-NamMinhNeural".to_string(), "Nam Minh".to_string()),
            ],
            _ => vec![],
        }
    }
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_preprocess_text_for_tts() {
        let input = "**Lời dẫn:** Hắn bước vào ... và nói: \"Đi thôi!\"";
        let cleaned = TtsService::preprocess_text_for_tts(input);
        assert!(!cleaned.contains("**"));
        assert!(!cleaned.contains("..."));
        assert!(cleaned.contains(","));
    }
}
