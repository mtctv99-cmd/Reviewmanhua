use crate::models::GlobalSettings;
use crate::process_util;
use anyhow::{anyhow, Result};
use base64::Engine;
use log::warn;
use serde::Deserialize;
use std::collections::hash_map::DefaultHasher;
use std::fs;
use std::hash::{Hash, Hasher};
use std::path::Path;
use std::time::Duration;
use tokio::fs::File;
use tokio::io::AsyncWriteExt;

#[derive(Debug, Deserialize)]
pub struct BatchTtsItemResult {
    pub index: usize,
    pub status: String,
    #[serde(default)]
    pub audio_base64: Option<String>,
    #[serde(default)]
    pub mime: Option<String>,
    #[serde(default)]
    pub latency_ms: Option<u64>,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct BatchTtsResponse {
    pub results: Vec<BatchTtsItemResult>,
    #[serde(default)]
    pub total_items: Option<usize>,
    #[serde(default)]
    pub batch_latency_ms: Option<u64>,
}

pub struct TtsService {
    client: reqwest::Client,
}

fn direct_v1_tts_url(base_url: &str) -> String {
    let base = base_url.trim_end_matches('/');
    if base.ends_with("/v1") {
        format!("{base}/tts")
    } else {
        format!("{base}/v1/tts")
    }
}

fn has_speakable_tts_content(text: &str) -> bool {
    text.chars().any(char::is_alphanumeric)
}

fn silent_wav_bytes() -> Vec<u8> {
    const SAMPLE_RATE: u32 = 22_050;
    const DURATION_MS: u32 = 200;
    let data_len = SAMPLE_RATE * 2 * DURATION_MS / 1_000;
    let mut wav = Vec::with_capacity(44 + data_len as usize);
    wav.extend_from_slice(b"RIFF");
    wav.extend_from_slice(&(36 + data_len).to_le_bytes());
    wav.extend_from_slice(b"WAVEfmt ");
    wav.extend_from_slice(&16u32.to_le_bytes());
    wav.extend_from_slice(&1u16.to_le_bytes()); // PCM
    wav.extend_from_slice(&1u16.to_le_bytes()); // mono
    wav.extend_from_slice(&SAMPLE_RATE.to_le_bytes());
    wav.extend_from_slice(&(SAMPLE_RATE * 2).to_le_bytes());
    wav.extend_from_slice(&2u16.to_le_bytes()); // block align
    wav.extend_from_slice(&16u16.to_le_bytes());
    wav.extend_from_slice(b"data");
    wav.extend_from_slice(&data_len.to_le_bytes());
    wav.resize(44 + data_len as usize, 0);
    wav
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

    pub fn calculate_hash(text: &str, settings: &GlobalSettings) -> String {
        let mut hasher = DefaultHasher::new();
        "tts-settings-v2".hash(&mut hasher);
        text.hash(&mut hasher);
        let profile = &settings.render_profile.tts;
        serde_json::to_string(profile).unwrap_or_default().hash(&mut hasher);
        settings.vbee_tts.url.hash(&mut hasher);
        if !profile.ref_audio_path.is_empty() {
            crate::frame_sync::FrameSync::media_hash(Path::new(&profile.ref_audio_path)).hash(&mut hasher);
        }
        format!("{:x}", hasher.finish())
    }

    pub fn resolve_hub_tts_model(voice_id: &str) -> &str {
        match voice_id {
            "piper:ngochuyennew" | "ngochuyennew" | "ngoc_huyen" => "piper:ngochuyennew",
            "tiktok:vi_male" | "vi_male" | "thai" => "tiktok:vi_male",
            "tiktok:BV074_streaming" | "BV074_streaming" => "tiktok:BV074_streaming",
            "tiktok:BV075_streaming" | "BV075_streaming" => "tiktok:BV075_streaming",
            "edge" | "edge-tts" | "edgetts" => "vi-VN-HoaiMyNeural",
            other => {
                if other.starts_with("vi-VN-") {
                    other
                } else if other.starts_with("edge:") {
                    &other[5..]
                } else if other.starts_with("piper:") || other.starts_with("tiktok:") {
                    other
                } else {
                    "piper:ngochuyennew"
                }
            }
        }
    }

    /// Batch TTS API: POST https://hub.maika.sbs/v1/audio/speech/batch
    /// Tối đa 100 câu / mẻ. Tự động chia chunks 100 câu.
    pub async fn synthesize_batch(
        &self,
        items: &[(&str, &Path)],
        settings: &GlobalSettings,
    ) -> Result<()> {
        let mut items_with_speech = Vec::with_capacity(items.len());
        for (text, path) in items {
            let cleaned = Self::preprocess_text_for_tts(text);
            if has_speakable_tts_content(&cleaned) {
                items_with_speech.push((*text, *path));
            } else {
                // Punctuation-only scripts have no phonemes for Piper. Keep
                // their frame timeline valid without sending a doomed request.
                self.synthesize(text, path, settings, true).await?;
            }
        }
        self.synthesize_batch_files(&items_with_speech, settings)
            .await?;
        // Validate for every caller, including the Tauri command.
        for (index, (text, path)) in items.iter().enumerate() {
            self.get_audio_duration(&settings.system.hardware.ffprobe_bin, path)
                .await
                .map_err(|e| anyhow!("Batch TTS mục {} không có audio hợp lệ: {}", index + 1, e))?;
            let hash = Self::calculate_hash(
                &Self::preprocess_text_for_tts(text),
                settings,
            );
            fs::write(path.with_extension("meta"), hash)?;
        }
        Ok(())
    }

    async fn synthesize_batch_files(
        &self,
        items: &[(&str, &Path)],
        settings: &GlobalSettings,
    ) -> Result<()> {
        if items.is_empty() {
            return Ok(());
        }

        let raw_url = settings.vbee_tts.url.trim().trim_end_matches('/');
        let base_url = if raw_url.is_empty()
            || raw_url.contains("tts.maika.sbs")
            || raw_url.contains("gemini.maika.sbs")
            || raw_url.contains("20128")
        {
            "https://hub.maika.sbs/v1"
        } else {
            raw_url
        };

        let is_edge = settings.render_profile.tts.engine == "edge"
            || settings.render_profile.tts.voice_id.starts_with("vi-VN-");
        if is_edge {
            for (t, out_p) in items {
                self.synthesize(t, out_p, settings, true).await?;
            }
            return Ok(());
        }

        if base_url.contains("hub.maika.sbs") || base_url.contains(":18080") {
            let batch_url = format!("{}/audio/speech/batch", base_url);
            let raw_key = settings.vbee_tts.api_key.trim();
            let api_key = if raw_key.is_empty() || raw_key == "omni-secret-key-123" {
                "sk-sp-unlimited-master-key"
            } else {
                raw_key
            };

            let engine = settings.render_profile.tts.engine.as_str();
            let raw_voice = settings.render_profile.tts.voice_id.as_str();
            let voice_id = if !raw_voice.is_empty() {
                raw_voice
            } else if engine == "edge" {
                "vi-VN-HoaiMyNeural"
            } else {
                "piper:ngochuyennew"
            };

            let model = Self::resolve_hub_tts_model(voice_id);

            // Dung lượng tối đa 1 mẻ: 100 câu
            for chunk in items.chunks(100) {
                let cleaned_inputs: Vec<String> = chunk
                    .iter()
                    .map(|(t, _)| Self::preprocess_text_for_tts(t))
                    .collect();

                let req_body = serde_json::json!({
                    "model": model,
                    "inputs": cleaned_inputs
                });

                let mut req = self
                    .client
                    .post(&batch_url)
                    .header(
                        "User-Agent",
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    )
                    .timeout(Duration::from_secs(60 + (chunk.len() as u64) * 2))
                    .json(&req_body);

                if !api_key.is_empty() {
                    req = req.header("Authorization", format!("Bearer {}", api_key));
                }

                let mut handled = std::collections::HashSet::new();
                let send_res = req.send().await;

                if let Ok(resp) = send_res {
                    if resp.status().is_success() {
                        if let Ok(batch_resp) = resp.json::<BatchTtsResponse>().await {
                            for res_item in batch_resp.results {
                                if res_item.index < chunk.len()
                                    && (res_item.status == "ok" || res_item.status == "success")
                                {
                                    if let Some(ref b64) = res_item.audio_base64 {
                                        if let Ok(bytes) = base64::engine::general_purpose::STANDARD
                                            .decode(b64.trim())
                                        {
                                            if bytes.len() >= 128 {
                                                let (_, out_p) = chunk[res_item.index];
                                                if let Some(parent) = out_p.parent() {
                                                    let _ = tokio::fs::create_dir_all(parent).await;
                                                }
                                                if tokio::fs::write(out_p, &bytes).await.is_ok() {
                                                    handled.insert(res_item.index);
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    } else {
                        warn!("Batch TTS HTTP {}: fallback lẻ...", resp.status());
                    }
                }

                // Fallback cho bất kỳ item nào chưa tạo thành công qua batch hoặc file rỗng
                for (idx, (t, out_p)) in chunk.iter().enumerate() {
                    let valid =
                        out_p.exists() && out_p.metadata().map(|m| m.len() > 256).unwrap_or(false);
                    if !valid || !handled.contains(&idx) {
                        let _ = std::fs::remove_file(out_p);
                        let _ = self.synthesize(t, out_p, settings, true).await;
                    }
                }
            }

            return Ok(());
        }

        // Provider khác: fallback chạy tuần tự bằng synthesize
        for (t, out_p) in items {
            self.synthesize(t, out_p, settings, false).await?;
        }

        Ok(())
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
        let hash = Self::calculate_hash(&cleaned, settings);
        let meta_path = output_path.with_extension("meta");

        // `force` (force_tts) bỏ qua cache để tạo lại giọng đọc.
        if !force && Self::is_cache_valid(output_path, &meta_path, &hash) {
            return Ok(());
        }

        if let Some(parent) = output_path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }

        if !has_speakable_tts_content(&cleaned) {
            tokio::fs::write(output_path, silent_wav_bytes()).await?;
            fs::write(meta_path, hash)?;
            return Ok(());
        }

        let result = match engine.as_str() {
            "edge" => {
                match self
                    .synthesize_edge_retry(&cleaned, output_path, voice_id)
                    .await
                {
                    Ok(_) => Ok(()),
                    Err(e) => {
                        warn!("Edge TTS lỗi ({:?}), tự động chuyển sang Server Hub...", e);
                        self.synthesize_vbee_retry(&cleaned, output_path, settings)
                            .await
                    }
                }
            }
            _ if voice_id.starts_with("vi-VN-") => {
                match self
                    .synthesize_edge_retry(&cleaned, output_path, voice_id)
                    .await
                {
                    Ok(_) => Ok(()),
                    Err(e) => {
                        warn!("Edge TTS voice lỗi ({:?}), fallback sang Server Hub...", e);
                        self.synthesize_vbee_retry(&cleaned, output_path, settings)
                            .await
                    }
                }
            }
            "vbee" | "omnivoice" | "server_hub" | "openai" | "piper" | "tiktok" => {
                self.synthesize_vbee_retry(&cleaned, output_path, settings)
                    .await
            }
            _ => {
                self.synthesize_vbee_retry(&cleaned, output_path, settings)
                    .await
            }
        };

        if let Err(e) = result {
            let _ = fs::remove_file(output_path);
            let _ = fs::remove_file(&meta_path);
            return Err(e);
        }

        fs::write(meta_path, hash)?;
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
                    warn!(
                        "Vbee/OmniVoice TTS attempt {} thất bại: {:?}",
                        attempt + 1,
                        e
                    );
                    last_err = e.to_string();
                    if attempt < max_retries - 1 {
                        let delay = 2000 * (attempt as u64 + 1);
                        tokio::time::sleep(std::time::Duration::from_millis(delay)).await;
                    }
                }
            }
        }
        Err(anyhow!(
            "Vbee TTS thất bại sau {} lần thử: {}",
            max_retries,
            last_err
        ))
    }

    async fn synthesize_edge_retry(
        &self,
        text: &str,
        output_path: &Path,
        voice_id: &str,
    ) -> Result<()> {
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
        Err(anyhow!(
            "Edge TTS thất bại sau {} lần thử: {}",
            max_retries,
            last_err
        ))
    }

    /// Khớp chuẩn API OmniVoice / Vbee / Server Hub OpenAI audio speech
    async fn synthesize_vbee(
        &self,
        text: &str,
        output_path: &Path,
        settings: &GlobalSettings,
    ) -> Result<()> {
        let raw_url = settings.vbee_tts.url.trim().trim_end_matches('/');
        let base_url = if raw_url.is_empty()
            || raw_url.contains("tts.maika.sbs")
            || raw_url.contains("gemini.maika.sbs")
            || raw_url.contains("20128")
        {
            "https://hub.maika.sbs/v1"
        } else {
            raw_url
        };

        let raw_key = settings.vbee_tts.api_key.trim();
        let api_key = if raw_key.is_empty() || raw_key == "omni-secret-key-123" {
            "sk-sp-unlimited-master-key"
        } else {
            raw_key
        };

        let engine = settings.render_profile.tts.engine.as_str();
        let raw_voice = settings.render_profile.tts.voice_id.as_str();
        let voice_id = if !raw_voice.is_empty() {
            raw_voice
        } else if engine == "edge" {
            "vi-VN-HoaiMyNeural"
        } else {
            "piper:ngochuyennew"
        };

        // 0. Chuẩn Server Hub / OpenAI /v1/audio/speech/batch hoặc /audio/speech
        if base_url.contains("hub.maika.sbs") || base_url.contains(":18080") {
            let model = Self::resolve_hub_tts_model(voice_id);

            // Thử batch endpoint trước (spec: POST /audio/speech/batch)
            let batch_url = format!("{}/audio/speech/batch", base_url);
            let batch_body = serde_json::json!({
                "model": model,
                "inputs": [text]
            });
            let mut batch_req = self
                .client
                .post(&batch_url)
                .header(
                    "User-Agent",
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                )
                .timeout(Duration::from_secs(30))
                .json(&batch_body);
            if !api_key.is_empty() {
                batch_req = batch_req.header("Authorization", format!("Bearer {}", api_key));
            }

            if let Ok(resp) = batch_req.send().await {
                if resp.status().is_success() {
                    if let Ok(batch_resp) = resp.json::<BatchTtsResponse>().await {
                        if let Some(item_res) = batch_resp
                            .results
                            .into_iter()
                            .find(|r| r.index == 0 && r.status == "ok")
                        {
                            if let Some(ref b64) = item_res.audio_base64 {
                                if let Ok(bytes) =
                                    base64::engine::general_purpose::STANDARD.decode(b64.trim())
                                {
                                    if bytes.len() >= 128 {
                                        if let Some(parent) = output_path.parent() {
                                            let _ = tokio::fs::create_dir_all(parent).await;
                                        }
                                        let mut file = File::create(output_path).await?;
                                        file.write_all(&bytes).await?;
                                        return Ok(());
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // Fallback sang endpoint đơn /audio/speech
            let speech_url = format!("{}/audio/speech", base_url);
            let single_body = serde_json::json!({
                "model": model,
                "voice": model,
                "input": text
            });

            let mut req = self
                .client
                .post(&speech_url)
                .header(
                    "User-Agent",
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                )
                .json(&single_body);
            if !api_key.is_empty() {
                req = req.header("Authorization", format!("Bearer {}", api_key));
            }

            match req.send().await {
                Ok(resp) if resp.status().is_success() => {
                    let bytes = resp.bytes().await?;
                    if bytes.len() >= 128 {
                        if let Some(parent) = output_path.parent() {
                            let _ = tokio::fs::create_dir_all(parent).await;
                        }
                        let mut file = File::create(output_path).await?;
                        file.write_all(&bytes).await?;
                        return Ok(());
                    }
                }
                Ok(resp) => {
                    warn!("Server Hub single speech HTTP {}", resp.status());
                }
                Err(e) => {
                    warn!("Server Hub single speech thất bại: {:?}", e);
                }
            }
        }

        // 1. Thử gọi API tạo Job (Async generate API - chuẩn OmniVoice v1)
        let gen_url = format!("{}/api/tts/generate", base_url);
        let body = serde_json::json!({
            "text": text,
            "voice_id": voice_id,
            "quality": "standard"
        });

        let mut req = self.client.post(&gen_url).json(&body);
        if !api_key.is_empty() {
            req = req
                .header("X-API-Key", api_key)
                .header("Authorization", format!("Bearer {}", api_key));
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
                                poll_req = poll_req
                                    .header("X-API-Key", api_key)
                                    .header("Authorization", format!("Bearer {}", api_key));
                            }
                            if let Ok(poll_resp) = poll_req.send().await {
                                if let Ok(poll_json) = poll_resp.json::<serde_json::Value>().await {
                                    let status = poll_json
                                        .get("status")
                                        .and_then(|s| s.as_str())
                                        .unwrap_or("")
                                        .to_uppercase();
                                    if status == "COMPLETED" {
                                        let mut dl_req = self.client.get(&audio_url);
                                        if !api_key.is_empty() {
                                            dl_req = dl_req.header("X-API-Key", api_key).header(
                                                "Authorization",
                                                format!("Bearer {}", api_key),
                                            );
                                        }
                                        let dl_resp = dl_req.send().await?;
                                        if !dl_resp.status().is_success() {
                                            return Err(anyhow!(
                                                "Tải audio TTS thất bại: HTTP {}",
                                                dl_resp.status()
                                            ));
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
        let direct_url = direct_v1_tts_url(base_url);
        let direct_body = serde_json::json!({
            "text": text,
            "voice": voice_id,
            "voice_id": voice_id,
            "input_type": "text"
        });

        let mut d_req = self.client.post(&direct_url).json(&direct_body);
        if !api_key.is_empty() {
            d_req = d_req
                .header("Authorization", format!("Bearer {}", api_key))
                .header("x-api-key", api_key);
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
        let voice = if !voice_id.is_empty() {
            voice_id
        } else {
            "vi-VN-HoaiMyNeural"
        };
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
        if !audio_path.is_file() {
            return Err(anyhow!("Không tìm thấy audio: {}", audio_path.display()));
        }
        let probe = if Path::new(ffprobe_bin).is_file() {
            ffprobe_bin.to_string()
        } else {
            crate::ffmpeg_locator::FfmpegLocator::locate_ffprobe()
        };
        let output = tokio::time::timeout(
            std::time::Duration::from_secs(20),
            process_util::tokio_cmd(&probe)
                .kill_on_drop(true)
                .args([
                    "-v",
                    "error",
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=codec_type:format=duration",
                    "-of",
                    "json",
                ])
                .arg(audio_path)
                .output(),
        )
        .await??;
        if output.status.success() {
            let data: serde_json::Value = serde_json::from_slice(&output.stdout)?;
            let has_audio = data["streams"]
                .as_array()
                .is_some_and(|streams| streams.iter().any(|s| s["codec_type"] == "audio"));
            let duration = data["format"]["duration"]
                .as_str()
                .and_then(|s| s.parse::<f32>().ok());
            if let Some(dur) = duration.filter(|d| has_audio && d.is_finite() && *d > 0.1) {
                return Ok(dur);
            }
        }
        Err(anyhow!(
            "Audio TTS không có luồng âm thanh hoặc thời lượng hợp lệ: {}",
            audio_path.display()
        ))
    }

    pub fn add_silence_padding(
        audio_path: &Path,
        silence_sec: f32,
        ffmpeg_bin: &str,
        output_path: &Path,
    ) -> Result<()> {
        if silence_sec <= 0.0 {
            std::fs::copy(audio_path, output_path)?;
            return Ok(());
        }

        let status = process_util::std_cmd(ffmpeg_bin)
            .args([
                "-y",
                "-i",
                audio_path.to_str().unwrap(),
                "-af",
                &format!("apad=pad_dur={}", silence_sec),
                "-t",
                "120",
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
                if t.chars().all(|c| {
                    matches!(
                        c,
                        '"' | '`'
                            | '\''
                            | '“'
                            | '”'
                            | '‘'
                            | '’'
                            | '*'
                            | '#'
                            | '~'
                            | '_'
                            | '>'
                            | '<'
                    )
                }) {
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
    fn direct_tts_url_does_not_duplicate_v1_prefix() {
        assert_eq!(
            direct_v1_tts_url("https://hub.maika.sbs/v1"),
            "https://hub.maika.sbs/v1/tts"
        );
        assert_eq!(
            direct_v1_tts_url("https://hub.maika.sbs/v1/"),
            "https://hub.maika.sbs/v1/tts"
        );
        assert_eq!(
            direct_v1_tts_url("https://hub.maika.sbs"),
            "https://hub.maika.sbs/v1/tts"
        );
    }

    #[tokio::test]
    async fn punctuation_only_tts_writes_valid_silence_without_hub_request() {
        let dir = std::env::temp_dir().join(format!("tts-punctuation-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let output = dir.join("punctuation.mp3");
        let mut settings = GlobalSettings::default();
        settings.vbee_tts.url = "http://127.0.0.1:1/v1".into();
        let service = TtsService::new();

        service
            .synthesize_batch(&[(".....", output.as_path())], &settings)
            .await
            .unwrap();

        let probe = crate::ffmpeg_locator::FfmpegLocator::locate_ffprobe();
        let duration = service.get_audio_duration(&probe, &output).await.unwrap();
        assert!((duration - 0.2).abs() < 0.01);
        assert!(output.with_extension("meta").is_file());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[tokio::test]
    async fn audio_probe_accepts_pcm_and_rejects_corrupt_file() {
        let dir = std::env::temp_dir().join(format!("tts-probe-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let valid = dir.join("valid.mp3"); // Hub returns WAV bytes even with an mp3 filename.
        let data_len = 8820u32;
        let mut wav = Vec::new();
        wav.extend(b"RIFF");
        wav.extend((36 + data_len).to_le_bytes());
        wav.extend(b"WAVEfmt ");
        wav.extend(16u32.to_le_bytes());
        wav.extend(1u16.to_le_bytes());
        wav.extend(1u16.to_le_bytes());
        wav.extend(22050u32.to_le_bytes());
        wav.extend(44100u32.to_le_bytes());
        wav.extend(2u16.to_le_bytes());
        wav.extend(16u16.to_le_bytes());
        wav.extend(b"data");
        wav.extend(data_len.to_le_bytes());
        wav.resize(44 + data_len as usize, 0);
        std::fs::write(&valid, wav).unwrap();
        let corrupt = dir.join("corrupt.mp3");
        std::fs::write(&corrupt, vec![42u8; 2048]).unwrap();
        let probe = crate::ffmpeg_locator::FfmpegLocator::locate_ffprobe();
        let service = TtsService::new();
        let duration = service.get_audio_duration(&probe, &valid).await.unwrap();
        assert!((duration - 0.2).abs() < 0.01);
        assert!(service.get_audio_duration(&probe, &corrupt).await.is_err());
        assert!(service
            .get_audio_duration(&probe, &dir.join("missing.mp3"))
            .await
            .is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn test_batch_tts_response_deserialization() {
        let json_str = r#"{
            "results": [
                {"index": 0, "status": "ok", "audio_base64": "UklGRg==", "mime": "audio/wav", "latency_ms": 180},
                {"index": 1, "status": "ok", "audio_base64": "UklGRg==", "mime": "audio/wav", "latency_ms": 195}
            ],
            "total_items": 2,
            "batch_latency_ms": 230
        }"#;
        let resp: BatchTtsResponse = serde_json::from_str(json_str).unwrap();
        assert_eq!(resp.results.len(), 2);
        assert_eq!(resp.total_items, Some(2));
        assert_eq!(resp.results[0].status, "ok");
    }

    #[test]
    fn test_preprocess_text_for_tts() {
        let input = "**Lời dẫn:** Hắn bước vào ... và nói: \"Đi thôi!\"";
        let cleaned = TtsService::preprocess_text_for_tts(input);
        assert!(!cleaned.contains("**"));
        assert!(!cleaned.contains("..."));
        assert!(cleaned.contains(","));
    }

    #[test]
    fn test_resolve_hub_tts_model_edge_and_vietnamese() {
        assert_eq!(
            TtsService::resolve_hub_tts_model("vi-VN-HoaiMyNeural"),
            "vi-VN-HoaiMyNeural"
        );
        assert_eq!(
            TtsService::resolve_hub_tts_model("vi-VN-NamMinhNeural"),
            "vi-VN-NamMinhNeural"
        );
        assert_eq!(
            TtsService::resolve_hub_tts_model("edge"),
            "vi-VN-HoaiMyNeural"
        );
        assert_eq!(
            TtsService::resolve_hub_tts_model("edge:vi-VN-HoaiMyNeural"),
            "vi-VN-HoaiMyNeural"
        );
        assert_eq!(
            TtsService::resolve_hub_tts_model("piper:ngochuyennew"),
            "piper:ngochuyennew"
        );
        assert_eq!(
            TtsService::resolve_hub_tts_model("tiktok:vi_male"),
            "tiktok:vi_male"
        );
    }
}
