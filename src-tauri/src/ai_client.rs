use anyhow::{anyhow, Result};
use reqwest::Client;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScriptGenerationRequest {
    pub prompt: String,
    pub provider: String,
    pub model: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GeneratedScene {
    pub narration_text: String,
    pub image_prompt: String,
    pub suggested_zoom: [f32; 2],
}

/// Client sinh kịch bản standalone (generate_script).
/// Batch narration dùng `narration_v2::TwoCallNarrationEngine`.
pub struct AiClientService {
    client: Client,
}

impl AiClientService {
    pub fn new() -> Self {
        let client = Client::builder()
            .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
            .build()
            .unwrap_or_else(|_| Client::new());
        Self { client }
    }

    pub async fn generate_script(
        &self,
        api_key: &str,
        base_url: &str,
        req: &ScriptGenerationRequest,
    ) -> Result<Vec<GeneratedScene>> {
        // Cho phép API key rỗng cho local proxy

        match req.provider.to_lowercase().as_str() {
            "openai" | "openai_compatible" => {
                self.generate_openai(api_key, base_url, req).await
            }
            "gemini" => self.generate_gemini(api_key, req).await,
            _ => Err(anyhow!("Provider không hợp lệ: {}", req.provider)),
        }
    }

    async fn generate_openai(
        &self,
        api_key: &str,
        base_url: &str,
        req: &ScriptGenerationRequest,
    ) -> Result<Vec<GeneratedScene>> {
        let url = if base_url.is_empty() {
            "https://api.openai.com/v1/chat/completions".to_string()
        } else {
            format!("{}/chat/completions", base_url.trim_end_matches('/'))
        };

        let system_prompt = "Bạn là biên kịch video truyện tranh chuyên nghiệp. \
            Trả về JSON array danh sách các scene gồm narration_text, image_prompt, \
            suggested_zoom [x, y].";

        let body = serde_json::json!({
            "model": model_name_or_default(&req.model, "gpt-4o-mini"),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": &req.prompt}
            ],
            "temperature": 0.7
        });

        // Chi gui Authorization khi co key — giu provider local (Ollama/LM Studio) chay no-key
        let mut req_builder = self.client.post(&url).json(&body);
        if !api_key.trim().is_empty() {
            req_builder = req_builder.header("Authorization", format!("Bearer {}", api_key.trim()));
        }
        let resp = req_builder.send().await?;

        if !resp.status().is_success() {
            let status = resp.status();
            let err_text = resp.text().await.unwrap_or_default();
            return Err(anyhow!("OpenAI API error {}: {}", status, err_text));
        }

        let res_json: serde_json::Value = resp.json().await?;
        let content = res_json["choices"][0]["message"]["content"]
            .as_str()
            .unwrap_or("[]");

        let scenes: Vec<GeneratedScene> = serde_json::from_str(content).unwrap_or_else(|_| {
            vec![GeneratedScene {
                narration_text: content.to_string(),
                image_prompt: req.prompt.clone(),
                suggested_zoom: [0.5, 0.5],
            }]
        });

        Ok(scenes)
    }

    async fn generate_gemini(
        &self,
        api_key: &str,
        req: &ScriptGenerationRequest,
    ) -> Result<Vec<GeneratedScene>> {
        let model_name = model_name_or_default(&req.model, "gemini-1.5-flash");
        let url = format!(
            "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent?key={}",
            model_name, api_key
        );

        let body = serde_json::json!({
            "contents": [{
                "parts": [{"text": &req.prompt}]
            }]
        });

        let resp = self.client.post(&url).json(&body).send().await?;
        if !resp.status().is_success() {
            return Err(anyhow!("Gemini API error {}", resp.status()));
        }

        let res_json: serde_json::Value = resp.json().await?;
        let text = res_json["candidates"][0]["content"]["parts"][0]["text"]
            .as_str()
            .unwrap_or("");

        Ok(vec![GeneratedScene {
            narration_text: text.to_string(),
            image_prompt: req.prompt.clone(),
            suggested_zoom: [0.5, 0.5],
        }])
    }
}

fn model_name_or_default(model: &str, default: &str) -> String {
    if model.trim().is_empty() {
        default.to_string()
    } else {
        model.to_string()
    }
}
