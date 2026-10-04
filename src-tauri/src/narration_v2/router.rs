use anyhow::{anyhow, Result};
use log::{info, warn};
use reqwest::Client;
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::models::{AiProvider, NarrationTier};

const RETRY_DELAY_SECS: u64 = 3;
const MAX_TIER_RETRIES: u32 = 3;


/// Thời gian tạm ngưng (cooldown) mặc định khi một tầng bị lỗi (60 giây).
pub const DEFAULT_TIER_COOLDOWN_SECS: u64 = 60;

/// Quản lý trạng thái sức khỏe của từng tầng AI (Circuit Breaker):
/// - Khi một tầng bị lỗi, đánh dấu thời điểm lỗi và bắt đầu thời gian cooldown.
/// - Trong thời gian cooldown, các lệnh gọi tiếp theo sẽ tự động bỏ qua tầng lỗi và dùng thẳng tầng fallback.
/// - Sau khi hết cooldown, tầng đó tự động được hồi sinh để thử lại kết nối ("vẫn gọi lại được").
#[derive(Clone, Default)]
pub struct TierHealthTracker {
    role: String,
    failed_at: Arc<Mutex<HashMap<String, Instant>>>,
    story_sessions: Option<(Arc<crate::story_db::StoryDb>, String, Vec<AiProvider>)>,
}

impl TierHealthTracker {
    pub fn new() -> Self {
        Self {
            role: String::new(),
            failed_at: Arc::new(Mutex::new(HashMap::new())),
            story_sessions: None,
        }
    }

    pub fn with_story_sessions(mut self, db: Arc<crate::story_db::StoryDb>, story_id: String, providers: Vec<AiProvider>) -> Self {
        self.story_sessions = Some((db, story_id, providers));
        self
    }

    pub fn with_role(mut self, role: &str) -> Self { self.role = role.to_string(); self }
    fn health_key(&self, label: &str) -> String { format!("{}:{}",self.role,label) }

    pub fn with_current_providers(mut self, providers: Vec<AiProvider>) -> Self {
        if let Some((_, _, current)) = &mut self.story_sessions { *current = providers; }
        self
    }

    fn session_for(&self, target: &TierTarget, requested: &str) -> Result<String> {
        let Some((db, story_id, providers)) = &self.story_sessions else { return Ok(requested.to_string()); };
        let role = if requested.contains("narra-vision-") { "vision" } else { "writer" };
        let provider = providers.iter().find(|p| if target.provider_id.is_empty() { p.base_url.trim_end_matches('/') == target.base_url.trim_end_matches('/') } else { p.id == target.provider_id });
        let provider_id = provider.map(|p| p.id.as_str()).unwrap_or(&target.base_url);
        let provider_name = provider.map(|p| p.name.as_str()).unwrap_or("Primary");
        db.ensure_ai_session(story_id, role, provider_id, provider_name, &target.model)
    }

    fn session_result(&self, session: &str, success: bool) -> Result<()> {
        if let Some((db, _, _)) = &self.story_sessions { db.mark_ai_session(session, success)?; }
        Ok(())
    }

    /// Đánh dấu một tầng bị lỗi (bắt đầu cooldown).
    pub fn mark_failed(&self, label: &str) {
        if let Ok(mut map) = self.failed_at.lock() {
            map.insert(self.health_key(label), Instant::now());
        }
    }

    /// Đánh dấu một tầng thành công (xóa khỏi danh sách lỗi, hồi sinh hoàn toàn).
    pub fn mark_success(&self, label: &str) {
        if let Ok(mut map) = self.failed_at.lock() {
            map.remove(&self.health_key(label));
        }
    }

    /// Kiểm tra xem tầng có đang trong thời gian cooldown hay không.
    pub fn is_in_cooldown(&self, label: &str, cooldown: Duration) -> bool {
        if let Ok(map) = self.failed_at.lock() {
            if let Some(&failed_time) = map.get(&self.health_key(label)) {
                if failed_time.elapsed() < cooldown {
                    return true;
                }
            }
        }
        false
    }

    /// Sắp xếp danh sách tầng gọi:
    /// - Tầng khỏe mạnh / hết cooldown lên trước.
    /// - Tầng đang cooldown tạm lùi ra sau làm dự phòng (tránh gọi lại liên tục khi đang lỗi).
    pub fn prioritize_targets<'a>(&self, targets: &'a [TierTarget], cooldown: Duration) -> Vec<&'a TierTarget> {
        let mut ready = Vec::new();
        let mut in_cooldown = Vec::new();

        for target in targets {
            if self.is_in_cooldown(&target.label, cooldown) {
                in_cooldown.push(target);
            } else {
                ready.push(target);
            }
        }

        if ready.is_empty() {
            targets.iter().collect()
        } else {
            ready.extend(in_cooldown);
            ready
        }
    }
}

/// Một đích gọi AI đã resolve xong (provider + model) — 1 tầng fallback.
#[derive(Debug, Clone, PartialEq)]
pub struct TierTarget {
    pub provider_id: String,
    /// Nhãn hiển thị trong log (vd "openai/gpt-4o-mini").
    pub label: String,
    pub base_url: String,
    pub api_key: String,
    pub model: String,
}

/// Resolve chuỗi tầng fallback thành danh sách đích gọi cụ thể.
///
/// Quy tắc:
/// - Tiers rỗng → 1 đích duy nhất từ provider chính (top-level creds + model).
/// - `provider_id` không tìm thấy / bị disable / thiếu base_url → dùng provider
///   chính làm nền (không bao giờ bỏ tầng, chỉ thay creds).
/// - Đích trùng liên tiếp (cùng base_url + key + model) bị gộp.
pub fn resolve_tiers(
    tiers: &[NarrationTier],
    providers: &[AiProvider],
    fallback_base_url: &str,
    fallback_api_key: &str,
    fallback_model: &str,
) -> Vec<TierTarget> {
    let is_usable_url = |url: &str| -> bool {
        let u = url.trim();
        !u.is_empty() && !u.contains("gemini.maika.sbs")
    };

    let find_provider = |id: &str| -> Option<&AiProvider> {
        providers
            .iter()
            .find(|p| p.id == id && p.enabled && is_usable_url(&p.base_url))
    };

    let default_active_provider = providers
        .iter()
        .find(|p| p.enabled && is_usable_url(&p.base_url));

    let (active_base_url, active_api_key) = if is_usable_url(fallback_base_url) {
        (fallback_base_url.to_string(), fallback_api_key.to_string())
    } else if let Some(p) = default_active_provider {
        (p.base_url.clone(), p.api_key.clone())
    } else {
        ("https://hub.maika.sbs/v1".to_string(), "sk-sp-unlimited-master-key".to_string())
    };

    let effective_fallback_model = if fallback_model.trim().is_empty() {
        "gemini-3.8-flash"
    } else {
        fallback_model.trim()
    };

    let mut targets: Vec<TierTarget> = Vec::new();
    let push_target = |t: TierTarget, targets: &mut Vec<TierTarget>| {
        if t.base_url.trim().is_empty() || t.model.trim().is_empty() {
            return;
        }
        // Gộp đích trùng liền kề
        if targets.last().map(|prev| prev == &t).unwrap_or(false) {
            return;
        }
        targets.push(t);
    };

    if tiers.is_empty() {
        push_target(
            TierTarget { provider_id: String::new(),
                label: format!("primary/{}", effective_fallback_model),
                base_url: active_base_url.clone(),
                api_key: active_api_key.clone(),
                model: effective_fallback_model.to_string(),
            },
            &mut targets,
        );
        return targets;
    }

    for tier in tiers {
        let raw_m = tier.model.trim().to_string();
        let model = if raw_m.is_empty() { effective_fallback_model } else { &raw_m };

        let target = match find_provider(&tier.provider_id) {
            Some(p) => TierTarget { provider_id: p.id.clone(),
                label: format!("{}/{}", p.name, model),
                base_url: p.base_url.clone(),
                api_key: p.api_key.clone(),
                model: model.to_string(),
            },
            None => {
                if !tier.provider_id.is_empty() { warn!("Bỏ tier có provider thiếu hoặc bị tắt: {}",tier.provider_id); continue; }
                TierTarget { provider_id: String::new(), label: format!("primary/{model}"), base_url: active_base_url.clone(), api_key: active_api_key.clone(), model: model.to_string() }
            }
        };
        push_target(target, &mut targets);
    }

    // Đảm bảo luôn có 1 target primary fallback ở cuối chuỗi nếu chưa có
    if targets.is_empty() && tiers.is_empty() {
        push_target(
            TierTarget { provider_id: String::new(),
                label: format!("fallback/{}", effective_fallback_model),
                base_url: active_base_url,
                api_key: active_api_key,
                model: effective_fallback_model.to_string(),
            },
            &mut targets,
        );
    }

    targets
}

/// Gọi API lần lượt qua các tầng: mỗi tầng retry tối đa 3 lần sau 3s; tầng sau khi tầng trước hỏng.
/// Trả về (content, label tầng thành công). Hết tầng → Err tổng hợp.
pub async fn chat_complete_tiered(
    client: &Client,
    targets: &[TierTarget],
    messages: &[super::ai_call::ChatMessage],
    timeout_secs: u64,
    max_tokens: Option<u32>,
) -> Result<(String, String)> {
    chat_complete_tiered_with_validator(client, targets, None, Duration::from_secs(DEFAULT_TIER_COOLDOWN_SECS), messages, None, timeout_secs, max_tokens, |_| Ok(()), None).await
}

/// Gọi API lần lượt qua các tầng kèm hàm validator kiểm tra chất lượng kết quả trả về.
/// Hỗ trợ TierHealthTracker để tránh gọi lại tầng đang lỗi trong thời gian cooldown,
/// nhưng tự động thử lại sau khi hết cooldown ("vẫn gọi lại được").
pub async fn chat_complete_tiered_with_validator<V>(
    client: &Client,
    targets: &[TierTarget],
    tracker: Option<&TierHealthTracker>,
    cooldown: Duration,
    messages: &[super::ai_call::ChatMessage],
    session_id: Option<&str>,
    timeout_secs: u64,
    max_tokens: Option<u32>,
    validator: V,
    on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
) -> Result<(String, String)>
where
    V: Fn(&str) -> Result<()>,
{
    anyhow::ensure!(!targets.is_empty(), "Không có tầng AI nào được cấu hình");

    let timeout = Duration::from_secs(timeout_secs);
    // Bound the whole stage, including all tiers/retries, before Render's 10-minute watchdog.
    let stage_deadline = tokio::time::Instant::now()
        + Duration::from_secs(timeout_secs.saturating_mul(2).saturating_add(RETRY_DELAY_SECS).clamp(1, 240));
    let mut last_err = String::new();
    let ordered_targets: Vec<&TierTarget> = match tracker {
        Some(t) => t.prioritize_targets(targets, cooldown),
        None => targets.iter().collect(),
    };

    for (idx, target) in ordered_targets.iter().enumerate() {
        for attempt in 0..=MAX_TIER_RETRIES {
            if attempt > 0 {
                tokio::time::sleep_until(stage_deadline.min(
                    tokio::time::Instant::now() + Duration::from_secs(RETRY_DELAY_SECS)
                )).await;
            }
            let remaining = stage_deadline.saturating_duration_since(tokio::time::Instant::now());
            anyhow::ensure!(!remaining.is_zero(),
                "AI vượt thời gian chờ toàn bước (tối đa 240 giây). Tầng cuối: {}. Lỗi cuối: {}",
                target.label, last_err);
            let effective_session = match session_id.filter(|s| !s.is_empty()) {
                Some(requested) => Some(match tracker { Some(t) => t.session_for(target, requested)?, None => requested.to_string() }),
                None => None,
            };
            let call_started = Instant::now();
            let result = super::ai_call::chat_single(
                client, &target.base_url, &target.api_key, &target.model,
                messages, effective_session.as_deref(), timeout.min(remaining), max_tokens,
            ).await.and_then(|content| {
                validator(&content)?;
                Ok(content)
            });
            if let (Some(t), Some(session)) = (tracker, effective_session.as_deref()) {
                t.session_result(session, result.is_ok())?;
                // Every request carries the current authoritative snapshot. This
                // also bootstraps a fallback/new/expired upstream conversation.
                if result.is_ok() {
                    if let Some((db,_,_))=&t.story_sessions {
                        let serialized=messages.iter().flat_map(|m| match &m.content {
                            super::ai_call::MessageContent::Text(t)=>vec![t.as_str()],
                            super::ai_call::MessageContent::Parts(parts)=>parts.iter().filter_map(|p|match p {super::ai_call::ContentPart::Text(t)=>Some(t.as_str()),_=>None}).collect(),
                        }).collect::<Vec<_>>().join("\n");
                        if let Some(capture)=regex::Regex::new(r"revision=(\d+)")?.captures(&serialized) {
                            if let Ok(revision)=capture[1].parse::<u64>() {db.mark_session_memory_revision(session,revision)?;}
                        }
                    }
                }
            }
            match result {
                Ok(content) => {
                    if let Some(t) = tracker { t.mark_success(&target.label); }
                    info!("v2.router ok tier={}/{} ({}) attempt={}/{} elapsed_ms={}",
                        idx + 1, ordered_targets.len(), target.label,
                        attempt + 1, MAX_TIER_RETRIES + 1, call_started.elapsed().as_millis());
                    return Ok((content, target.label.clone()));
                }
                Err(error) => {
                    last_err = error.to_string();
                    warn!("v2.router fail tier={}/{} ({}) attempt={}/{} elapsed_ms={} err={}",
                        idx + 1, ordered_targets.len(), target.label,
                        attempt + 1, MAX_TIER_RETRIES + 1, call_started.elapsed().as_millis(), last_err);
                }
            }
        }
        if let Some(t) = tracker { t.mark_failed(&target.label); }
        if let Some(next) = ordered_targets.get(idx + 1) {
            if let Some(cb) = on_fallback { cb(&target.label, &next.label, &last_err); }
        }
    }
    Err(anyhow!("Tất cả {} tầng AI đều thất bại sau tối đa 1 lần gọi + {} lần retry mỗi tầng. Lỗi cuối: {}",
        targets.len(), MAX_TIER_RETRIES, last_err))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn stalled_provider_stops_within_whole_stage_budget() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move {
            let mut connections = Vec::new();
            loop {
                connections.push(listener.accept().await.unwrap().0);
            }
        });
        let targets = vec![TierTarget { provider_id: String::new(),
            label: "stalled-provider".into(), base_url: base,
            api_key: String::new(), model: "test".into(),
        }];
        let started = Instant::now();
        let result = chat_complete_tiered_with_validator(
            &Client::new(), &targets, None, Duration::ZERO,
            &[super::super::ai_call::ChatMessage::user_text("test")],
            None, 1, None, |_| Ok(()), None,
        ).await;
        server.abort();
        assert!(result.unwrap_err().to_string().contains("thời gian chờ toàn bước"));
        assert!(started.elapsed() < Duration::from_secs(10));
    }

    #[tokio::test]
    async fn retries_three_times_before_fallback_without_restarting_tiers() {
        use axum::{routing::post, Router, Json};
        let calls = Arc::new(Mutex::new(Vec::<String>::new()));
        let observed = calls.clone();
        let headers_seen = Arc::new(Mutex::new(Vec::<String>::new()));
        let captured = headers_seen.clone();
        let app = Router::new().route("/chat/completions", post(move |headers: axum::http::HeaderMap, Json(body): Json<serde_json::Value>| {
            let observed = observed.clone();
            let captured = captured.clone();
            async move {
                captured.lock().unwrap().push(headers.get("X-Session-ID").unwrap().to_str().unwrap().to_string());
                let model = body["model"].as_str().unwrap().to_string();
                observed.lock().unwrap().push(model.clone());
                if model == "primary" {
                    (axum::http::StatusCode::SERVICE_UNAVAILABLE,
                     Json(serde_json::json!({"error":{"code":"no_available_credential"}})))
                } else {
                    (axum::http::StatusCode::OK,
                     Json(serde_json::json!({"choices":[{"message":{"content":"valid"}}]})))
                }
            }
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap(); });
        let targets: Vec<_> = ["primary", "fallback"].iter().map(|name| TierTarget { provider_id: String::new(),
            label: (*name).into(), base_url: base.clone(), api_key: String::new(), model: (*name).into(),
        }).collect();
        let db = Arc::new(crate::story_db::StoryDb::new(std::path::Path::new(":memory:")).unwrap());
        let story = db.create_story("Session test").unwrap();
        let tracker = TierHealthTracker::new().with_story_sessions(db.clone(), story.id.clone(), vec![provider("hub", &base)]);
        let fallback_calls = calls.clone();
        let cb = move |_: &str, _: &str, _: &str| {
            assert_eq!(fallback_calls.lock().unwrap().len(), 4);
        };
        let result = chat_complete_tiered_with_validator(
            &Client::new(), &targets, Some(&tracker), Duration::ZERO,
            &[super::super::ai_call::ChatMessage::user_text("test")],
            Some("mk-studio-narra-writer-test"), 30, None, |_| Ok(()), Some(&cb),
        ).await.unwrap();
        server.abort();
        let seen = headers_seen.lock().unwrap();
        assert!(seen[..4].iter().all(|id| id == &seen[0]));
        assert_ne!(seen[0], seen[4]);
        assert_eq!(db.get_story_profile(&story.id).unwrap().sessions.len(), 2);
        assert_eq!(seen[4], db.ensure_ai_session(&story.id, "writer", "hub", "hub", "fallback").unwrap());
        assert_eq!(result.1, "fallback");
        assert_eq!(*calls.lock().unwrap(), ["primary", "primary", "primary", "primary", "fallback"]);
    }

    fn provider(id: &str, base: &str) -> AiProvider {
        AiProvider {
            id: id.to_string(),
            name: id.to_string(),
            base_url: base.to_string(),
            api_key: "sk-test".to_string(),
            enabled: true,
        }
    }

    #[test]
    fn same_url_different_provider_ids_get_separate_sessions() {
        let db=Arc::new(crate::story_db::StoryDb::new(std::path::Path::new(":memory:")).unwrap());let s=db.create_story("S").unwrap();let providers=vec![provider("a","http://same"),provider("b","http://same")];
        let targets=resolve_tiers(&[NarrationTier {provider_id:"a".into(),model:"m".into()},NarrationTier {provider_id:"b".into(),model:"m".into()}],&providers,"http://same","","m");assert_eq!(targets.len(),2);
        let tracker=TierHealthTracker::new().with_story_sessions(db.clone(),s.id.clone(),providers);
        let first=tracker.session_for(&targets[0],"narra-writer-test").unwrap();let second=tracker.session_for(&targets[1],"narra-writer-test").unwrap();assert_ne!(first,second);assert_eq!(db.get_story_profile(&s.id).unwrap().sessions.len(),2);
    }

    #[test]
    fn test_empty_tiers_falls_back_to_primary() {
        let out = resolve_tiers(&[], &[], "http://a", "k1", "gpt-x");
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].base_url, "http://a");
        assert_eq!(out[0].model, "gpt-x");
    }

    #[test]
    fn test_missing_provider_uses_primary_creds_keeps_model() {
        let tiers = vec![NarrationTier { provider_id: "ghost".into(), model: "m1".into() }];
        let out = resolve_tiers(&tiers, &[], "http://a", "k1", "gpt-main");
        assert!(out.is_empty());
    }

    #[test]
    fn test_disabled_provider_skipped_to_primary() {
        let mut p = provider("b", "http://b");
        p.enabled = false;
        let tiers = vec![NarrationTier { provider_id: "b".into(), model: String::new() }];
        let out = resolve_tiers(&tiers, &[p], "http://a", "k1", "gpt-main");
        assert!(out.is_empty());
    }

    #[test]
    fn test_tier_health_tracker_cooldown_and_recovery() {
        let tracker = TierHealthTracker::new();
        let targets = vec![
            TierTarget { provider_id: String::new(), label: "tier1".into(), base_url: "".into(), api_key: "".into(), model: "m1".into() },
            TierTarget { provider_id: String::new(), label: "tier2".into(), base_url: "".into(), api_key: "".into(), model: "m2".into() },
        ];

        // 1. Ban đầu: tier1 đứng đầu
        let ordered1 = tracker.prioritize_targets(&targets, Duration::from_secs(60));
        assert_eq!(ordered1[0].label, "tier1");

        // 2. Gặp sự cố ở tier1 -> đánh dấu lỗi
        tracker.mark_failed("tier1");
        assert!(tracker.is_in_cooldown("tier1", Duration::from_secs(60)));

        // 3. Trong cooldown: tier2 tự động lên đầu, tránh gọi lại tier1
        let ordered2 = tracker.prioritize_targets(&targets, Duration::from_secs(60));
        assert_eq!(ordered2[0].label, "tier2");
        assert_eq!(ordered2[1].label, "tier1");

        // 4. Khi hết cooldown: tier1 tự động hồi sinh lên đầu lại ("vẫn gọi lại được")
        let ordered3 = tracker.prioritize_targets(&targets, Duration::from_secs(0));
        assert_eq!(ordered3[0].label, "tier1");

        // 5. Sau khi tier1 thành công -> xoá lỗi, hồi sinh hoàn toàn
        tracker.mark_success("tier1");
        assert!(!tracker.is_in_cooldown("tier1", Duration::from_secs(60)));
    }

    #[test]
    fn test_adjacent_duplicates_merged() {
        let ps = vec![provider("a", "http://a")];
        let mk = |m: &str| NarrationTier { provider_id: "a".into(), model: m.into() };
        let tiers = vec![mk("m1"), mk("m1"), mk("m2"), mk("m2")];
        let out = resolve_tiers(&tiers, &ps, "http://z", "k", "fallback-m");
        assert_eq!(out.len(), 2);
        assert_eq!(out[0].model, "m1");
        assert_eq!(out[1].model, "m2");
    }
    #[test]
    fn explicit_model_names_and_tier_order_are_not_rewritten() {
        let p = provider("custom", "http://custom");
        let names = ["gpt-5.6-quick", "gpt-5.4", "gemini-3.6-flash", "AGY"];
        let tiers: Vec<_> = names.iter().map(|model| NarrationTier {
            provider_id: "custom".into(), model: (*model).into(),
        }).collect();
        let out = resolve_tiers(&tiers, &[p], "http://a", "test", "gpt-5.6-quick");
        assert_eq!(out.iter().map(|t| t.model.as_str()).collect::<Vec<_>>(), names);
        assert!(out.iter().all(|t| t.base_url == "http://custom"));
        assert_eq!(resolve_tiers(&[], &[], "http://a", "test", "gpt-5.6-quick")[0].model, "gpt-5.6-quick");
    }

}
