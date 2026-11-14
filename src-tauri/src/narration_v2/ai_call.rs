use anyhow::{anyhow, Result};
use base64::Engine;
use image::codecs::jpeg::JpegEncoder;
use image::imageops::FilterType;
use image::GenericImageView;
use reqwest::Client;
use std::path::Path;
use std::time::Duration;

const MAX_IMAGE_LONG_SIDE: u32 = 960;

/// Preserve HTTP status and Retry-After for the router, including nested upstream errors.
#[derive(Debug)]
pub struct ApiFailure {
    pub status: u16,
    pub retry_after: Option<Duration>,
    pub detail: String,
}
impl std::fmt::Display for ApiFailure {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "API error {}: {}", self.status, self.detail)
    }
}
impl std::error::Error for ApiFailure {}
fn api_failure(response: &reqwest::Response, detail: &str) -> ApiFailure {
    ApiFailure {
        status: response.status().as_u16(),
        retry_after: response.headers().get("retry-after").and_then(|v| v.to_str().ok())
            .and_then(|v| v.parse::<u64>().ok()).map(Duration::from_secs),
        detail: truncate_err(detail),
    }
}


/// Chat message for API calls
#[derive(Debug, Clone)]
pub struct ChatMessage {
    pub role: String,
    pub content: MessageContent,
}

#[derive(Debug, Clone)]
pub enum MessageContent {
    Text(String),
    Parts(Vec<ContentPart>),
}

#[derive(Debug, Clone)]
pub enum ContentPart {
    Text(String),
    ImageBase64(String, String), // (mime_type, base64_data)
}

impl ChatMessage {
    pub fn system(text: impl Into<String>) -> Self {
        Self {
            role: "system".to_string(),
            content: MessageContent::Text(text.into()),
        }
    }

    pub fn user_text(text: impl Into<String>) -> Self {
        Self {
            role: "user".to_string(),
            content: MessageContent::Text(text.into()),
        }
    }

    pub fn user_multimodal(text: String, images: Vec<(String, String)>) -> Self {
        let mut parts = vec![ContentPart::Text(text)];
        for (mime, data) in images {
            parts.push(ContentPart::ImageBase64(mime, data));
        }
        Self {
            role: "user".to_string(),
            content: MessageContent::Parts(parts),
        }
    }

    fn to_json(&self) -> serde_json::Value {
        match &self.content {
            MessageContent::Text(text) => {
                serde_json::json!({
                    "role": self.role,
                    "content": text
                })
            }
            MessageContent::Parts(parts) => {
                let json_parts: Vec<serde_json::Value> = parts
                    .iter()
                    .map(|p| match p {
                        ContentPart::Text(text) => {
                            serde_json::json!({"type": "text", "text": text})
                        }
                        ContentPart::ImageBase64(mime, data) => {
                            serde_json::json!({
                                "type": "image_url",
                                "image_url": {
                                    "url": format!("data:{};base64,{}", mime, data)
                                }
                            })
                        }
                    })
                    .collect();
                serde_json::json!({
                    "role": self.role,
                    "content": json_parts
                })
            }
        }
    }
}

/// Resize ảnh về cạnh dài tối đa 960px trước khi encode JPEG chất lượng 75 Base64.
/// Giúp tránh lỗi "400 Bad Request: http: request body too large" khi gửi batch nhiều ảnh.
pub fn encode_image_base64(path: &str) -> Option<(String, String)> {
    let p = Path::new(path);
    if !p.exists() {
        return None;
    }

    // Mở ảnh và kiểm tra kích thước
    let img = match image::open(p) {
        Ok(i) => i,
        Err(e) => {
            log::warn!("encode_image_base64 không thể mở ảnh {:?}: {}", p, e);
            return None;
        }
    };

    let (w, h) = img.dimensions();
    let resized = if w > MAX_IMAGE_LONG_SIDE || h > MAX_IMAGE_LONG_SIDE {
        if w >= h {
            let nw = MAX_IMAGE_LONG_SIDE;
            let nh = ((h as f32 * nw as f32 / w as f32).round() as u32).max(1);
            img.resize_exact(nw, nh, FilterType::Triangle)
        } else {
            let nh = MAX_IMAGE_LONG_SIDE;
            let nw = ((w as f32 * nh as f32 / h as f32).round() as u32).max(1);
            img.resize_exact(nw, nh, FilterType::Triangle)
        }
    } else {
        img
    };

    let rgb = resized.to_rgb8();
    let mut buf = Vec::new();
    let mut encoder = JpegEncoder::new_with_quality(&mut buf, 75);
    if let Err(e) = encoder.encode(
        rgb.as_raw(),
        rgb.width(),
        rgb.height(),
        image::ExtendedColorType::Rgb8,
    ) {
        log::warn!("encode_image_base64 encode JPEG thất bại cho {:?}: {}", p, e);
        return None;
    }
    let encoded = base64::engine::general_purpose::STANDARD.encode(&buf);
    Some(("image/jpeg".to_string(), encoded))
}

/// Gọi MỘT đích AI duy nhất (không retry) — tầng fallback do `router` lo.
#[allow(clippy::too_many_arguments)]
fn transport_error(phase: &str, error: reqwest::Error) -> anyhow::Error {
    let mut causes=vec![error.to_string()];
    let mut source=std::error::Error::source(&error);
    while let Some(cause)=source {causes.push(cause.to_string());source=cause.source();}
    let detail=format!("request transport phase={} timeout={} connect={} body={} request={}; cause={:#}",phase,error.is_timeout(),error.is_connect(),error.is_body(),error.is_request(),causes.join(" -> "));
    anyhow::Error::new(error).context(detail)
}

pub async fn chat_single(
    client: &Client,
    base_url: &str,
    api_key: &str,
    model: &str,
    messages: &[ChatMessage],
    session_id: Option<&str>,
    timeout: Duration,
    max_tokens: Option<u32>,
) -> Result<String> {
    let clean_base = if base_url.is_empty()
        || base_url.contains("gemini.maika.sbs")
        || (base_url.contains("api.openai.com") && api_key.trim().is_empty())
    {
        "http://192.168.1.117:18080/v1"
    } else {
        base_url.trim()
    };

    let url = if clean_base.ends_with("/chat/completions") {
        clean_base.to_string()
    } else {
        format!("{}/chat/completions", clean_base.trim_end_matches('/'))
    };

    let effective_key = if api_key.trim().is_empty() && (url.contains("hub.maika.sbs") || url.contains("192.168.1.117:18080")) {
        "sk-sp-unlimited-master-key"
    } else {
        api_key.trim()
    };

    // Provider aliases/combinations (for example 9router AGY) must reach that
    // provider unchanged. Rewriting an explicit model can bypass its routing.
    let model_name = if model.trim().is_empty() {
        "gemini-3.8-flash"
    } else {
        model.trim()
    };

    let mut body = serde_json::json!({
        "model": model_name,
        "messages": messages.iter().map(|m| m.to_json()).collect::<Vec<_>>(),
        "temperature": 0.7,
        "stream": false,
        "response_format": { "type": "json_object" },
        // Kể chuyện cần nhất quán, không cần suy luận sâu: ép mức effort thấp
        // nhất. Hub từ chối reasoning_effort nên dùng dạng object.
        "reasoning": { "effort": "low" },
    });

    if let Some(tokens) = max_tokens {
        body["max_tokens"] = serde_json::json!(tokens);
    }

    let make_req = |b: &serde_json::Value, target_url: &str| {
        let mut req = client.post(target_url)
            .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            .timeout(timeout)
            .json(b);
        if !effective_key.is_empty() {
            req = req.header("Authorization", format!("Bearer {}", effective_key));
        }
        if let Some(session_id) = session_id.filter(|id| !id.is_empty()) {
            req = req.header("X-Session-ID", session_id);
        }
        req
    };

    let mut resp = make_req(&body, &url).send().await.map_err(|e| transport_error("send", e))?;

    let mut status = resp.status();
    if !status.is_success() {
        let mut failure = api_failure(&resp, "");
        let err_text = resp.text().await.unwrap_or_default();
        failure.detail = api_error_detail(&err_text);
        if failure.retry_after.is_none() { failure.retry_after = reset_delay(&err_text); }
        // Provider không hỗ trợ tham số reasoning: bỏ rồi gửi lại.
        if err_text.contains("reasoning") {
            if let Some(map) = body.as_object_mut() {
                map.remove("reasoning");
            }
            resp = make_req(&body, &url).send().await.map_err(|e| transport_error("send", e))?;
            status = resp.status();
        }
        // Fallback nếu provider cũ không hỗ trợ tham số response_format
        if !status.is_success() && (err_text.contains("response_format") || err_text.contains("json_object")) {
            if let Some(map) = body.as_object_mut() {
                map.remove("response_format");
            }
            resp = make_req(&body, &url).send().await.map_err(|e| transport_error("send", e))?;
            status = resp.status();
            if !status.is_success() {
                let mut failure = api_failure(&resp, "");
                let detail=resp.text().await.unwrap_or_default();
                failure.detail = api_error_detail(&detail);
                if failure.retry_after.is_none() {failure.retry_after=reset_delay(&detail);}
                return Err(failure.into());
            }
        } else {
            return Err(failure.into());
        }
    }

    let resp_bytes = resp
        .bytes()
        .await
        .map_err(|e| transport_error("body", e))?;

    let raw_text = String::from_utf8_lossy(&resp_bytes);

    // 1. Nếu phản hồi có dạng SSE stream (`data: {...}\n\n...`), parse gom các chunk lại
    if looks_like_openai_sse(&raw_text) {
        if let Some(streamed_content) = parse_sse_openai_chat_completion(&raw_text) {
            if !streamed_content.trim().is_empty() {
                return Ok(streamed_content);
            }
        }
    }

    // 2. Thử parse JSON đơn khối chuẩn
    let res_json: serde_json::Value = match serde_json::from_slice(&resp_bytes) {
        Ok(v) => v,
        Err(e) => {
            // Fallback lần 2: thử parse SSE một lần nữa nếu JSON chuẩn lỗi
            if let Some(streamed_content) = parse_sse_openai_chat_completion(&raw_text) {
                if !streamed_content.trim().is_empty() {
                    return Ok(streamed_content);
                }
            }
            return Err(anyhow!("JSON parse thất bại: {} | Nội dung nhận được: {}", e, truncate_err(&raw_text)));
        }
    };

    // Một số provider (Gemini/OpenAI-compat) trả `content` dưới dạng mảng các phần
    // thay vì chuỗi. Xử lý cả hai để không fail khi đổi provider.
    let content_value = &res_json["choices"][0]["message"]["content"];
    let mut text = match content_value {
        serde_json::Value::String(s) => s.clone(),
        serde_json::Value::Array(parts) => {
            let mut sb = String::new();
            for p in parts {
                if let Some(t) = p.get("text").and_then(|v| v.as_str()) {
                    sb.push_str(t);
                }
            }
            sb
        }
        _ => String::new(),
    };

    if text.trim().is_empty() {
        if let Some(t) = res_json["choices"][0]["text"].as_str() {
            text = t.to_string();
        } else {
            return Err(anyhow!("empty upstream response: model={} finish_reason={} prompt_tokens={} completion_tokens={}",res_json["model"],res_json["choices"][0]["finish_reason"],res_json["usage"]["prompt_tokens"],res_json["usage"]["completion_tokens"]));
        }
    }

    Ok(text)
}

/// Kiểm tra xem text có phải phản hồi dạng SSE stream (`data: ...`) hay không
pub fn looks_like_openai_sse(text: &str) -> bool {
    let t = text.trim_start();
    if t.starts_with("data:") {
        return true;
    }
    if let Some(first_line) = text.lines().next() {
        return first_line.trim().starts_with("data:");
    }
    false
}

/// Gộp các chunk SSE OpenAI-style (choices[].delta.content) thành chuỗi text hoàn chỉnh.
/// Port từ adapter v1 để hỗ trợ các proxy tự động trả về stream.
pub fn parse_sse_openai_chat_completion(body: &str) -> Option<String> {
    let content_text = |value: &serde_json::Value| -> Option<String> {
        if let Some(text) = value.as_str() { return Some(text.to_string()); }
        value.as_array().map(|parts| parts.iter()
            .filter_map(|part| part.get("text").and_then(|v| v.as_str()))
            .collect::<String>())
    };
    let mut output = String::new();
    for line in body.lines() {
        let Some(payload) = line.trim().strip_prefix("data:") else { continue; };
        let Ok(chunk) = serde_json::from_str::<serde_json::Value>(payload.trim()) else { continue; };
        let Some(choice) = chunk.get("choices").and_then(|v| v.as_array()).and_then(|a| a.first()) else { continue; };
        // message is a complete snapshot; appending it to deltas duplicates the JSON.
        if let Some(text) = choice.get("message").and_then(|v| v.get("content")).and_then(&content_text) {
            if !text.is_empty() { output = text; }
        } else if let Some(text) = choice.get("delta").and_then(|v| v.get("content")).and_then(&content_text) {
            output.push_str(&text);
        } else if let Some(text) = choice.get("text").and_then(|v| v.as_str()) {
            output.push_str(text);
        }
    }
    (!output.is_empty()).then_some(output)
}

fn reset_delay(detail: &str) -> Option<Duration> {
    // Routers can wrap Google's RetryInfo inside an escaped error.message.
    // Prefer the upstream delay over the shorter router cooldown.
    let decoded = serde_json::from_str::<serde_json::Value>(detail).ok().and_then(|v| v.pointer("/error/message").and_then(|v|v.as_str()).map(str::to_owned)).unwrap_or_else(||detail.to_owned());
    let normalized = decoded.replace("\\\"", "\"");
    if let Some(seconds) = regex::Regex::new(r#""retryDelay"\s*:\s*"(\d+)(?:\.\d+)?s""#).ok().and_then(|p|p.captures(&normalized)).and_then(|c|c[1].parse::<u64>().ok()) {
        return Some(Duration::from_secs(seconds.min(86400)));
    }
    let pattern=regex::Regex::new(r"reset after\s+(?:(\d+)m\s*)?(\d+)s").ok()?;
    let captures=pattern.captures(detail)?;
    let minutes=captures.get(1).and_then(|v|v.as_str().parse::<u64>().ok()).unwrap_or(0);
    let seconds=captures[2].parse::<u64>().ok()?;
    Some(Duration::from_secs(minutes.saturating_mul(60).saturating_add(seconds).min(86400)))
}

fn api_error_detail(raw: &str) -> String {
    // Keep classification evidence even when the display prefix is truncated.
    let mut detail = truncate_err(raw);
    let lower = raw.to_lowercase();
    for marker in ["generaterequestsperdayperprojectpermodel", "insufficient_quota", "monthly usage limit", "quota exhausted", "reached the free usage limit"] {
        if lower.contains(marker) && !detail.to_lowercase().contains(marker) {
            detail.push_str(&format!(" [upstream: {marker}]"));
        }
    }
    detail
}

fn truncate_err(s: &str) -> String {
    if s.chars().count() > 300 {
        format!("{}...", s.chars().take(300).collect::<String>())
    } else {
        s.to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn configured_provider_alias_and_session_reach_http_unchanged() {
        use axum::{routing::post, Json, Router};
        let app = Router::new().route("/chat/completions", post(|headers: axum::http::HeaderMap, Json(body): Json<serde_json::Value>| async move {
            assert_eq!(headers.get("X-Session-ID").unwrap(), "diagnostic-session");
            let model = body["model"].as_str().unwrap();
            assert!(["AGY", "gpt-5.4", "gemini-3.6-flash"].contains(&model));
            Json(serde_json::json!({"choices":[{"message":{"content":model}}]}))
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/v1", listener.local_addr().unwrap()).replace("/v1", "");
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap(); });
        for model in ["AGY", "gpt-5.4", "gemini-3.6-flash"] {
            assert_eq!(chat_single(&Client::new(), &url, "", model, &[ChatMessage::user_text("test")], Some("diagnostic-session"), Duration::from_secs(2), None).await.unwrap(), model);
        }
        server.abort();
    }

    #[test]
    fn nested_daily_quota_and_upstream_delay_survive_display_truncation() {
        let upstream = format!("{} {{\"quotaId\":\"GenerateRequestsPerDayPerProjectPerModel-FreeTier\",\"retryDelay\":\"39907s\"}} (reset after 4m 59s)", "x".repeat(500));
        let raw = serde_json::json!({"error":{"message":upstream}}).to_string();
        assert_eq!(reset_delay(&raw), Some(Duration::from_secs(39907)));
        assert!(api_error_detail(&raw).contains("generaterequestsperdayperprojectpermodel"));
    }

    #[test]
    fn reset_delay_is_retained_before_error_display_truncation() {
        let detail=format!("{} (reset after 4m 16s)","x".repeat(500));
        assert_eq!(reset_delay(&detail),Some(Duration::from_secs(256)));
        assert!(!truncate_err(&detail).contains("reset after"));
    }

    #[test]
    fn test_looks_like_openai_sse() {
        assert!(looks_like_openai_sse("data: {\"choices\":[]}\n\n"));
        assert!(looks_like_openai_sse("  data: {\"choices\":[]}"));
        assert!(!looks_like_openai_sse("{\"choices\":[]}"));
    }

    #[test]
    fn test_parse_sse_openai_chat_completion_delta() {
        let sse_body = r#"
data: {"id":"1","choices":[{"index":0,"delta":{"role":"assistant"},"finish_reason":null}]}
data: {"id":"1","choices":[{"index":0,"delta":{"content":"Chào "},"finish_reason":null}]}
data: {"id":"1","choices":[{"index":0,"delta":{"content":"bạn!"},"finish_reason":null}]}
data: [DONE]
"#;
        let res = parse_sse_openai_chat_completion(sse_body);
        assert_eq!(res, Some("Chào bạn!".to_string()));
    }

    #[test]
    fn test_parse_sse_openai_chat_completion_empty() {
        let sse_body = "data: [DONE]\n\n";
        assert_eq!(parse_sse_openai_chat_completion(sse_body), None);
    }

    #[test]
    fn sse_final_message_replaces_partial_deltas() {
        let body = "data: {\"choices\":[{\"delta\":{\"content\":\"partial\"}}]}\ndata: {\"choices\":[{\"message\":{\"content\":\"complete JSON\"}}]}\ndata: [DONE]";
        assert_eq!(parse_sse_openai_chat_completion(body).as_deref(), Some("complete JSON"));
    }
}
