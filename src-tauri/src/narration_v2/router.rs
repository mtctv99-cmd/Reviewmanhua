use anyhow::{anyhow, Result};
use log::{info, warn};
use reqwest::Client;
use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::models::{AiProvider, NarrationTier};

fn is_hub_target(target: &TierTarget) -> bool {
    let parsed=reqwest::Url::parse(&target.base_url).ok();
    target.provider_id.starts_with("server_hub") || target.provider_id.starts_with("9router") || parsed.as_ref().is_some_and(|url|
        url.host_str()==Some("hub.maika.sbs") || (url.host_str()==Some("192.168.1.117") && matches!(url.port_or_known_default(), Some(18080) | Some(20128))))
}

const RETRY_DELAY_SECS: u64 = 3;
const MAX_TIER_RETRIES: u32 = 3;
const MAX_STAGE_BUDGET_SECS: u64 = 480;
pub const HUB_SINGLE_CALL_TIMEOUT_CAP_SECS: u64 = 35;

/// Một tier không được giữ batch lâu hơn timeout cấu hình (sàn 30s cho test/ngắn).
fn cap_tier_budget(calculated: Duration, timeout: Duration) -> Duration {
    calculated.min(timeout.max(Duration::from_secs(30)))
}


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
    unavailable_until: Arc<Mutex<HashMap<String, Instant>>>,
    session_failures: Arc<Mutex<HashMap<String, u32>>>,
    story_sessions: Option<(Arc<crate::story_db::StoryDb>, String, Vec<AiProvider>)>,
}

impl TierHealthTracker {
    pub fn new() -> Self {
        Self {
            role: String::new(),
            failed_at: Arc::new(Mutex::new(HashMap::new())),
            unavailable_until: Arc::new(Mutex::new(HashMap::new())),
            session_failures: Arc::new(Mutex::new(HashMap::new())),
            story_sessions: None,
        }
    }

    pub fn with_story_sessions(mut self, db: Arc<crate::story_db::StoryDb>, story_id: String, providers: Vec<AiProvider>) -> Self {
        self.story_sessions = Some((db, story_id, providers));
        self
    }

    pub fn with_role(mut self, role: &str) -> Self { self.role = role.to_string(); self }
    fn health_key(&self, target: &TierTarget) -> String { format!("{}:{}",self.role,target.health_key()) }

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
        if target.model.starts_with("gemini-") && is_hub_target(target) {
            db.ensure_shared_gemini_session(story_id, role, provider_id, provider_name, &target.model)
        } else {
            db.ensure_ai_session(story_id, role, provider_id, provider_name, &target.model)
        }
    }

    fn retire_failed_hub_session(&self, target: &TierTarget, requested: &str, failed_session: &str, reason: &str) -> Result<bool> {
        let Some((db,story,providers))=&self.story_sessions else {return Ok(false);};
        if !is_hub_target(target) {return Ok(false);}
        let role=if requested.contains("narra-vision-"){"vision"}else{"writer"};
        let provider=providers.iter().find(|p|if target.provider_id.is_empty(){p.base_url.trim_end_matches('/')==target.base_url.trim_end_matches('/')}else{p.id==target.provider_id});
        db.rotate_ai_session(story,role,provider.map(|p|p.id.as_str()).unwrap_or(&target.base_url),failed_session,reason)
    }

    fn record_session_attempt(&self, session: &str, success: bool) -> Result<u32> {
        if let Some((db,_,_))=&self.story_sessions { return db.record_session_attempt(session,success); }
        let mut counts=self.session_failures.lock().unwrap();
        let count=counts.entry(session.to_string()).or_default();
        if success {*count=0;} else {*count+=1;}
        Ok(*count)
    }

    fn session_result(&self, session: &str, success: bool) -> Result<()> {
        if let Some((db, _, _)) = &self.story_sessions { db.mark_ai_session(session, success)?; }
        Ok(())
    }

    /// Đánh dấu một tầng bị lỗi (bắt đầu cooldown).
    pub fn mark_failed(&self, target: &TierTarget) {
        if let Ok(mut map) = self.failed_at.lock() {
            map.insert(self.health_key(target), Instant::now());
        }
    }

    fn mark_unavailable(&self, target: &TierTarget, delay: Duration) {
        if let Ok(mut map) = self.unavailable_until.lock() {
            map.insert(self.health_key(target), Instant::now() + delay);
        }
    }

    /// Đánh dấu một tầng thành công (xóa khỏi danh sách lỗi, hồi sinh hoàn toàn).
    pub fn mark_success(&self, target: &TierTarget) {
        if let Ok(mut map) = self.unavailable_until.lock() { map.remove(&self.health_key(target)); }
        if let Ok(mut map) = self.failed_at.lock() {
            map.remove(&self.health_key(target));
        }
    }

    /// Kiểm tra xem tầng có đang trong thời gian cooldown hay không.
    pub fn is_in_cooldown(&self, target: &TierTarget, cooldown: Duration) -> bool {
        if let Ok(map) = self.failed_at.lock() {
            if let Some(&failed_time) = map.get(&self.health_key(target)) {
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
            if self.unavailable_until.lock().ok().and_then(|m| m.get(&self.health_key(target)).copied()).is_some_and(|until| until > Instant::now()) { continue; }
            if self.is_in_cooldown(target, cooldown) {
                in_cooldown.push(target);
            } else {
                ready.push(target);
            }
        }

        if ready.is_empty() {
            in_cooldown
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

impl TierTarget {
    /// Khoá circuit breaker: provider_id + model. `label` do người dùng đặt tên nên
    /// hai provider khác nhau có thể trùng label; dùng label sẽ chung cooldown.
    fn health_key(&self) -> String {
        let provider = if self.provider_id.trim().is_empty() {
            self.base_url.trim_end_matches('/')
        } else {
            self.provider_id.as_str()
        };
        format!("{provider}:{}", self.model)
    }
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
        // Không nhúng key vào mã nguồn: hub nội bộ cấu hình qua biến môi trường.
        let url = std::env::var("MK_STUDIO_HUB_URL")
            .unwrap_or_else(|_| "https://hub.maika.sbs/v1".to_string());
        let key = std::env::var("MK_STUDIO_HUB_KEY").unwrap_or_default();
        if key.is_empty() {
            log::warn!("v2.router: không có provider AI hợp lệ và thiếu MK_STUDIO_HUB_KEY; request sẽ không xác thực được");
        }
        (url, key)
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

    // Đảm bảo luôn có 1 target primary fallback khi không resolve được tầng nào
    // (mọi tier trỏ tới provider thiếu/bị tắt) — không để narration chết vì
    // "Không có tầng AI nào được cấu hình" trong khi vẫn còn provider chính.
    if targets.is_empty() {
        warn!(
            "Không resolve được tier nào từ cấu hình; dùng provider chính làm fallback ({})",
            effective_fallback_model
        );
        push_target(
            TierTarget { provider_id: String::new(),
                label: format!("primary/{}", effective_fallback_model),
                base_url: active_base_url,
                api_key: active_api_key,
                model: effective_fallback_model.to_string(),
            },
            &mut targets,
        );
    }

    targets
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum FailureKind { Quota, Permanent, Request, RateLimit, Transport, Transient, Output }
fn failure_kind(error: &anyhow::Error) -> FailureKind {
    let detail = error.to_string().to_lowercase();
    if detail.contains("monthly usage limit") || detail.contains("insufficient_quota") || detail.contains("usage credits") || detail.contains("reached the free usage limit") || detail.contains("quota exhausted") || detail.contains("generaterequestsperdayperprojectpermodel") { return FailureKind::Quota; }
    if let Some(api) = error.downcast_ref::<super::ai_call::ApiFailure>() {
        if api.status == 429 || detail.contains("[429]") { return FailureKind::RateLimit; }
        // 400/422 = request của lần gọi này hỏng (batch quá lớn, ảnh lỗi, content
        // filter): không retry tầng này nhưng provider vẫn khoẻ.
        if matches!(api.status, 400 | 422) { return FailureKind::Request; }
        return if matches!(api.status, 401 | 403 | 404) { FailureKind::Permanent } else { FailureKind::Transient };
    }
    if detail.starts_with("empty upstream response") { return FailureKind::Transient; }
    if error.downcast_ref::<reqwest::Error>().is_some() || detail.contains("lỗi đọc dữ liệu") || detail.contains("request timeout") || detail.contains("request transport") { FailureKind::Transport } else { FailureKind::Output }
}
fn failure_delay(error: &anyhow::Error, attempt: u32) -> Duration {
    if let Some(delay) = error.downcast_ref::<super::ai_call::ApiFailure>().and_then(|e| e.retry_after) { return delay; }
    let detail = error.to_string();
    if let Ok(pattern) = regex::Regex::new(r"reset after\s+(?:(\d+)m\s*)?(\d+)s") {
        if let Some(c) = pattern.captures(&detail) {
            let minutes = c.get(1).and_then(|v| v.as_str().parse::<u64>().ok()).unwrap_or(0);
            let seconds = c[2].parse::<u64>().unwrap_or(0);
            return Duration::from_secs(minutes.saturating_mul(60).saturating_add(seconds));
        }
    }
    Duration::from_secs(RETRY_DELAY_SECS * (1 << attempt.min(3)))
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
    chat_complete_tiered_with_validator(client, targets, None, Duration::from_secs(DEFAULT_TIER_COOLDOWN_SECS), messages, None, timeout_secs, max_tokens, |_| Ok(()), None, None).await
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
    correlation_id: Option<&str>,
) -> Result<(String, String)>
where
    V: Fn(&str) -> Result<()>,
{
    anyhow::ensure!(!targets.is_empty(), "Không có tầng AI nào được cấu hình");

    let timeout = Duration::from_secs(timeout_secs);
    // Bound the whole stage, including all tiers, retries, cooldowns, and session recovery.
    let stage_budget = Duration::from_secs(
        timeout_secs
            .saturating_mul(4)
            .saturating_add(RETRY_DELAY_SECS)
            .clamp(1, MAX_STAGE_BUDGET_SECS),
    );
    let stage_deadline = tokio::time::Instant::now() + stage_budget;
    let mut last_err = String::new();
    let mut history = Vec::new();
    let mut excluded = HashSet::new();
    let mut recoverable = HashSet::new();

    let mut not_before = HashMap::<String, tokio::time::Instant>::new();
    let ordered_targets: Vec<&TierTarget> = match tracker {
        Some(t) => t.prioritize_targets(targets, cooldown),
        None => targets.iter().collect(),
    };

    for recovery_round in 0..2 {
    if tokio::time::Instant::now() >= stage_deadline {
        break;
    }
    if recovery_round == 1 {
        if recoverable.is_empty() { break; }
        info!("v2.router correlation_id={} chờ provider hồi phục trước vòng thử cuối", correlation_id.unwrap_or("-"));
        if let (Some(cb), Some(target)) = (on_fallback, ordered_targets.first()) {
            cb(&target.label, &target.label, "Provider tạm thời chưa phản hồi; chờ 15 giây rồi thử hồi phục, giữ batch hiện tại.");
        }
        let now = tokio::time::Instant::now();
        let earliest = ordered_targets.iter().filter(|t| recoverable.contains(&t.health_key()) && !excluded.contains(&t.health_key()))
            .map(|t| not_before.get(&t.health_key()).copied().unwrap_or(now + Duration::from_secs(15))).min().unwrap_or(now);
        // Retain enough of the remaining stage budget for at least one actual
        // recovery call. Short stages cannot afford the full 15-second wait.
        let recovery_deadline = earliest.max(now + Duration::from_secs(15))
            .min(now + stage_deadline.saturating_duration_since(now) / 2);
        tokio::time::sleep_until(recovery_deadline).await;
        if tokio::time::Instant::now() >= stage_deadline {
            break;
        }
    }
    let round_targets: Vec<_> = ordered_targets.iter().copied().filter(|t| !excluded.contains(&t.health_key()) && (recovery_round == 0 || recoverable.contains(&t.health_key()))).collect();
    let round_remaining = stage_deadline.saturating_duration_since(tokio::time::Instant::now());
    // The initial pass cannot consume the entire stage: a stalled last tier
    // must leave time for an earlier, transiently failed provider to recover.
    let round_budget = if recovery_round == 0 {
        round_remaining - round_remaining / 4
    } else {
        round_remaining
    };
    let round_deadline = tokio::time::Instant::now() + round_budget;
    for (idx, target) in round_targets.iter().enumerate() {
        let tier_remaining = round_deadline.saturating_duration_since(tokio::time::Instant::now());
        let calculated = tier_remaining / (round_targets.len() - idx) as u32;
        // Fair shares prevent later providers starving, but a tier must never run
        // longer than one configured request timeout (197-360s slices were possible).
        let tier_budget = cap_tier_budget(calculated, timeout);
        let tier_deadline = tokio::time::Instant::now() + tier_budget;
        let mut feedback = None;
        for attempt in 0..=MAX_TIER_RETRIES {
            if tokio::time::Instant::now() >= tier_deadline {
                break;
            }
            if let Some(until) = not_before.get(&target.health_key()) {
                if *until >= tier_deadline {
                    history.push(format!("vòng {} / {} / bỏ qua retry: cooldown={}ms vượt thời gian tầng còn={}ms; bước còn={}ms",recovery_round+1,target.label,until.saturating_duration_since(tokio::time::Instant::now()).as_millis(),tier_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis(),stage_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis()));
                    break;
                }
                tokio::time::sleep_until((*until).min(tier_deadline)).await;
                if tokio::time::Instant::now() >= tier_deadline {
                    break;
                }
            }
            if attempt > 0 {
                tokio::time::sleep_until(tier_deadline.min(
                    tokio::time::Instant::now() + Duration::from_secs(RETRY_DELAY_SECS)
                )).await;
            }
            let remaining = tier_deadline.saturating_duration_since(tokio::time::Instant::now());
            if remaining.is_zero() {
                history.push(format!("vòng {} / {} / bỏ qua retry lần {}: tầng còn=0ms; bước còn={}ms",recovery_round+1,target.label,attempt+1,stage_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis()));
                break;
            }
            let effective_session = match session_id.filter(|s| !s.is_empty()) {
                Some(requested) => Some(match tracker { Some(t) => t.session_for(target, requested)?, None => requested.to_string() }),
                None => None,
            };
            let mut retry_messages = messages.to_vec();
            if let Some(ref detail) = feedback {
                retry_messages.push(super::ai_call::ChatMessage::user_text(format!("Phản hồi trước không đạt kiểm tra: {detail}. Trả lại JSON đầy đủ cho đúng batch và ID gốc, giữ đủ OCR. Không đổi dữ kiện, không giải thích ngoài JSON.")));
            }
            // Reserve time for one stateless recovery even if the session request stalls,
            // but keep at least 30s floor when remaining permits so multimodal calls don't starve.
            let effective_timeout = if is_hub_target(target) {
                timeout.min(Duration::from_secs(HUB_SINGLE_CALL_TIMEOUT_CAP_SECS))
            } else {
                timeout
            };
            let call_budget = if is_hub_target(target) && effective_session.is_some() {
                if remaining >= Duration::from_secs(60) {
                    effective_timeout.min(remaining / 2)
                } else if remaining >= Duration::from_secs(30) {
                    effective_timeout.min(Duration::from_secs(30))
                } else {
                    effective_timeout.min(remaining)
                }
            } else { effective_timeout.min(remaining) };
            history.push(format!("correlation_id={} / vòng {} / {} / lần {} / budget: tầng còn={}ms; session có={}; request tối đa={}ms; dự phòng không session={}ms; bước còn={}ms",correlation_id.unwrap_or("-"),recovery_round+1,target.label,attempt+1,remaining.as_millis(),effective_session.is_some(),call_budget.as_millis(),if is_hub_target(target)&&effective_session.is_some(){remaining.saturating_sub(call_budget).as_millis()}else{0},stage_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis()));
            let call_started = Instant::now();
            // Also bound response-format negotiation and body reads, not just each HTTP send.
            let mut result = match tokio::time::timeout_at(tier_deadline, super::ai_call::chat_single(
                client, &target.base_url, &target.api_key, &target.model,
                &retry_messages, effective_session.as_deref(), call_budget, max_tokens,
            )).await {
                Ok(result) => result,
                Err(_) => Err(anyhow!("request timeout: tầng {} đã dùng hết phần thời gian được cấp", target.label)),
            }.and_then(|content| {
                validator(&content)?;
                Ok(content)
            });
            let session_succeeded = result.is_ok();
            if is_hub_target(target) {
                if let Some(session)=effective_session.as_deref() {
                    let failures=match tracker {Some(t)=>t.record_session_attempt(session,session_succeeded)?,None=>0};
                    if !session_succeeded {
                        let session_error=format!("{:#}",result.as_ref().err().unwrap());
                        history.push(format!("vòng {} / {} / lần {} / session / {}ms / {}",recovery_round+1,target.label,attempt+1,call_started.elapsed().as_millis(),session_error));
                        let remaining=tier_deadline.saturating_duration_since(tokio::time::Instant::now());
                        if !remaining.is_zero() {
                            let stateless_started=Instant::now();
                            result=match tokio::time::timeout(remaining,super::ai_call::chat_single(client,&target.base_url,&target.api_key,&target.model,&retry_messages,None,timeout.min(remaining),max_tokens)).await {
                                Ok(result)=>result,
                                Err(_)=>Err(anyhow!("request timeout: stateless recovery exhausted tier budget")),
                            }.and_then(|content| {validator(&content)?;Ok(content)});
                            history.push(format!("vòng {} / {} / lần {} / không session / {}ms / {}",recovery_round+1,target.label,attempt+1,stateless_started.elapsed().as_millis(),match &result {Ok(_)=>"ok".to_string(),Err(e)=>format!("{e:#}")}));
                            info!("v2.router stateless_recovery correlation_id={} tier={} success={} elapsed_ms={}",correlation_id.unwrap_or("-"),target.label,result.is_ok(),stateless_started.elapsed().as_millis());
                            if result.is_ok() {
                                if let (Some(t), Some(requested)) = (tracker, session_id) {
                                    let _ = t.retire_failed_hub_session(target, requested, session, "stateless recovery succeeded while session failed");
                                }
                            }
                        }
                        if remaining.is_zero() {
                            history.push(format!("{} / bỏ qua không session: tầng còn=0ms; bước còn={}ms",target.label,stage_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis()));
                        }
                        if failures >= 2 {
                            if let (Some(t), Some(requested)) = (tracker, session_id) {
                                let rotated = t.retire_failed_hub_session(target, requested, session, &session_error)?;
                                if rotated {
                                    history.push(format!("vòng {} / {} / lần {} / xoay phiên mới sau 2 lần lỗi", recovery_round+1, target.label, attempt+1));
                                    info!("v2.router session_rotated correlation_id={} tier={} old_session={} reason='2 consecutive failures'", correlation_id.unwrap_or("-"), target.label, session);
                                }
                            }
                        }
                    }
                }
            }
            if let (Some(t), Some(session)) = (tracker, effective_session.as_deref()) {
                t.session_result(session, session_succeeded)?;
                // Every request carries the current authoritative snapshot. This
                // also bootstraps a fallback/new/expired upstream conversation.
                if session_succeeded {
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
                    if let Some(t) = tracker { t.mark_success(target); }
                    info!("v2.router ok correlation_id={} tier={}/{} ({}) attempt={}/{} elapsed_ms={}",
                        correlation_id.unwrap_or("-"), idx + 1, ordered_targets.len(), target.label,
                        attempt + 1, MAX_TIER_RETRIES + 1, call_started.elapsed().as_millis());
                    return Ok((content, target.label.clone()));
                }
                Err(error) => {
                    last_err = format!("{error:#}");
                    let kind = failure_kind(&error);
                    history.push(format!("vòng {} / {} / lần {} / {}ms / {:?}: {}", recovery_round + 1, target.label, attempt + 1, call_started.elapsed().as_millis(), kind, last_err));
                    match kind {
                        FailureKind::Quota | FailureKind::Permanent => {
                            excluded.insert(target.health_key());
                            let delay = error.downcast_ref::<super::ai_call::ApiFailure>().and_then(|failure| failure.retry_after).unwrap_or(Duration::from_secs(3600));
                            history.push(format!("{} / tạm ngưng {:?}: chờ={}ms; bước còn={}ms", target.label, kind, delay.as_millis(), stage_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis()));
                            if let Some(t) = tracker { t.mark_unavailable(target, delay); }
                        }
                        FailureKind::Request => {
                            // Request hỏng (400/422: batch quá lớn, ảnh lỗi, content
                            // filter) là lỗi của lần gọi này, không phải provider chết:
                            // bỏ retry tầng hiện tại, không đưa vào unavailable_until.
                            history.push(format!("{} / bỏ tầng: lỗi request không retry; bước còn={}ms", target.label, stage_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis()));
                        }
                        FailureKind::RateLimit => {
                            let delay = failure_delay(&error, attempt);
                            not_before.insert(target.health_key(), tokio::time::Instant::now() + delay);
                            recoverable.insert(target.health_key());
                            if let Some(t) = tracker { t.mark_unavailable(target, delay); }
                        }
                        FailureKind::Transport | FailureKind::Transient => { recoverable.insert(target.health_key()); }
                        FailureKind::Output => { feedback = Some(last_err.chars().take(400).collect::<String>()); }
                    }
                    warn!("v2.router fail correlation_id={} tier={}/{} ({}) attempt={}/{} elapsed_ms={} err={}",
                        correlation_id.unwrap_or("-"), idx + 1, ordered_targets.len(), target.label,
                        attempt + 1, MAX_TIER_RETRIES + 1, call_started.elapsed().as_millis(), last_err);
                    if matches!(kind, FailureKind::Quota | FailureKind::Permanent | FailureKind::Request) {
                        history.push(format!("{} / bỏ qua retry: {:?}; tầng còn={}ms; bước còn={}ms",target.label,kind,tier_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis(),stage_deadline.saturating_duration_since(tokio::time::Instant::now()).as_millis()));
                        break;
                    }
                }
            }
        }
        if let Some(t) = tracker { t.mark_failed(target); }
        if let Some(next) = round_targets.get(idx + 1) {
            if let Some(cb) = on_fallback { cb(&target.label, &next.label, &last_err); }
        }
    }
    }
    Err(anyhow!("AI chưa khả dụng sau fallback và hồi phục có giới hạn (ngân sách tối đa {} giây; tối đa 3 retry/tầng/vòng). Giữ kết quả đã hoàn thành để tiếp tục. {} tầng cấu hình. {}\nChi tiết từng lần gọi:\n{}",
        stage_budget.as_secs(), targets.len(), if stage_deadline <= tokio::time::Instant::now() { "Đã hết thời gian chờ toàn bước." } else { "" },
        if history.is_empty() { "Các tầng đang tạm ngưng do quota hoặc giới hạn tốc độ.".into() } else { history.join("\n") }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolve_tiers_keeps_primary_fallback_when_all_tiers_invalid() {
        // Provider bị tắt + tier trỏ provider không tồn tại => targets rỗng trước đây.
        let mut disabled = provider("disabled", "http://disabled.test/v1");
        disabled.enabled = false;
        let providers = vec![disabled];
        let tiers = vec![
            NarrationTier { provider_id: "missing".into(), model: "some-model".into() },
            NarrationTier { provider_id: "disabled".into(), model: "some-model".into() },
        ];
        let targets = resolve_tiers(
            &tiers,
            &providers,
            "http://primary.test/v1",
            "primary-key",
            "primary-model",
        );
        assert_eq!(targets.len(), 1, "phải còn provider chính làm fallback");
        assert_eq!(targets[0].base_url, "http://primary.test/v1");
        assert_eq!(targets[0].api_key, "primary-key");
        assert_eq!(targets[0].model, "primary-model");
        assert_eq!(targets[0].label, "primary/primary-model");

        // Tier hợp lệ vẫn giữ nguyên thứ tự, không bị chèn primary.
        let providers = vec![provider("ok", "http://ok.test/v1")];
        let tiers = vec![NarrationTier { provider_id: "ok".into(), model: "m1".into() }];
        let targets = resolve_tiers(&tiers, &providers, "http://primary.test/v1", "k", "primary-model");
        assert_eq!(targets.len(), 1);
        assert_eq!(targets[0].base_url, "http://ok.test/v1");
    }

    #[test]
    fn tier_slice_never_exceeds_configured_timeout() {
        let t = Duration::from_secs;
        assert_eq!(cap_tier_budget(t(197), t(120)), t(120));
        assert_eq!(cap_tier_budget(t(360), t(180)), t(180));
        assert_eq!(cap_tier_budget(t(5), t(1)), t(5));
    }

    #[test]
    fn whole_stage_budget_is_capped() {
        let budget = |timeout_secs: u64| {
            Duration::from_secs(
                timeout_secs
                    .saturating_mul(4)
                    .saturating_add(RETRY_DELAY_SECS)
                    .clamp(1, MAX_STAGE_BUDGET_SECS),
            )
        };
        assert_eq!(budget(180), Duration::from_secs(480));
        assert_eq!(budget(120), Duration::from_secs(480));
        assert_eq!(budget(1), Duration::from_secs(7));
    }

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
            None, 1, None, |_| Ok(()), None, Some("stalled-test"),
        ).await;
        server.abort();
        assert!(result.unwrap_err().to_string().contains("thời gian chờ toàn bước"));
        assert!(started.elapsed() < Duration::from_secs(10));
        assert_eq!(started.elapsed().as_secs(), 7);
    }

    #[tokio::test]
    async fn stalled_fallback_keeps_time_for_recovered_primary() {
        use axum::{routing::post, Router, Json};
        let started = Instant::now();
        let primary_calls = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let observed = primary_calls.clone();
        let app = Router::new().route("/chat/completions", post(move |Json(body): Json<serde_json::Value>| {
            let observed = observed.clone();
            async move {
                if body["model"] == "fallback-stall" {
                    tokio::time::sleep(Duration::from_secs(15)).await;
                }
                if body["model"] == "recover-primary" {
                    observed.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                    if started.elapsed() < Duration::from_secs(5) {
                        return (axum::http::StatusCode::SERVICE_UNAVAILABLE,
                            Json(serde_json::json!({"error":"temporary upstream unavailable"})));
                    }
                }
                (axum::http::StatusCode::OK,
                    Json(serde_json::json!({"choices":[{"message":{"content":"recovered"}}]})))
            }
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap(); });
        let targets: Vec<_> = ["recover-primary", "fallback-stall"].iter().map(|model| TierTarget {
            provider_id: String::new(), label: (*model).into(), base_url: base.clone(),
            api_key: String::new(), model: (*model).into(),
        }).collect();
        let outcome = chat_complete_tiered_with_validator(
            &Client::new(), &targets, None, Duration::ZERO,
            &[super::super::ai_call::ChatMessage::user_text("same batch")],
            None, 1, None, |text| { anyhow::ensure!(text == "recovered"); Ok(()) }, None, None,
        ).await;
        server.abort();
        assert_eq!(outcome.unwrap().1, "recover-primary");
        assert!(primary_calls.load(std::sync::atomic::Ordering::SeqCst) >= 2);
        assert!(started.elapsed() < Duration::from_secs(8));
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
            Some("mk-studio-narra-writer-test"), 30, None, |_| Ok(()), Some(&cb), None,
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
    fn hub_gemini_switch_keeps_session_and_separates_roles() {
        let db = Arc::new(crate::story_db::StoryDb::new(std::path::Path::new(":memory:")).unwrap());
        let story = db.create_story("Hub").unwrap();
        let tracker = TierHealthTracker::new().with_story_sessions(db, story.id, vec![provider("hub", "http://192.168.1.117:18080/v1")]);
        let target = |model: &str| TierTarget { provider_id: "hub".into(), label: model.into(), base_url: "http://192.168.1.117:18080/v1".into(), api_key: String::new(), model: model.into() };
        let pro = tracker.session_for(&target("gemini-3.1-pro"), "narra-writer-test").unwrap();
        let flash = tracker.session_for(&target("gemini-3.8-flash"), "narra-writer-test").unwrap();
        assert_eq!(pro, flash);
        assert_eq!(pro, tracker.session_for(&target("gemini-3.1-pro"), "narra-writer-test").unwrap());
        assert_ne!(pro, tracker.session_for(&target("gemini-3.8-flash"), "narra-vision-test").unwrap());
    }

    #[test]
    fn session_failure_streak_resets_and_rotates_non_gemini_hub_only() {
        let db=Arc::new(crate::story_db::StoryDb::new(std::path::Path::new(":memory:")).unwrap());
        let story=db.create_story("Session recovery").unwrap();
        let base="http://192.168.1.117:18080/v1";
        let tracker=TierHealthTracker::new().with_story_sessions(db.clone(),story.id.clone(),vec![provider("server_hub_cloud",base)]);
        let target=TierTarget{provider_id:"server_hub_cloud".into(),label:"Hub/Deepseek".into(),base_url:base.into(),api_key:String::new(),model:"deepseek".into()};
        let session=tracker.session_for(&target,"mk-studio-narra-writer-test").unwrap();
        assert_eq!(tracker.record_session_attempt(&session,false).unwrap(),1);
        assert_eq!(tracker.record_session_attempt(&session,true).unwrap(),0);
        for count in 1..=3 {assert_eq!(tracker.record_session_attempt(&session,false).unwrap(),count);}
        assert!(tracker.retire_failed_hub_session(&target,"mk-studio-narra-writer-test",&session,"three failures").unwrap());
        let new=tracker.session_for(&target,"mk-studio-narra-writer-test").unwrap();assert_ne!(new,session);
        assert_eq!(db.get_story_profile(&story.id).unwrap().sessions[0].session_id,new);
        let router=TierTarget{provider_id:"9router".into(),base_url:"http://192.168.1.117:20128/v1".into(),..target};
        assert!(is_hub_target(&router));
    }

    #[tokio::test]
    async fn hung_session_keeps_budget_for_stateless_recovery() {
        use axum::{routing::post, Router, Json};
        let modes=Arc::new(Mutex::new(Vec::<bool>::new()));let captured=modes.clone();
        let app=Router::new().route("/chat/completions",post(move |headers:axum::http::HeaderMap|{let captured=captured.clone();async move{
            let session=headers.contains_key("X-Session-ID");captured.lock().unwrap().push(session);
            if session {tokio::time::sleep(Duration::from_secs(3)).await;}
            Json(serde_json::json!({"choices":[{"message":{"content":"valid"}}]}))
        }}));
        let listener=tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();let base=format!("http://{}",listener.local_addr().unwrap());
        let server=tokio::spawn(async move{axum::serve(listener,app).await.unwrap();});
        let target=TierTarget{provider_id:"server_hub_cloud".into(),label:"Hub".into(),base_url:base,api_key:String::new(),model:"model".into()};
        let started=Instant::now();let out=chat_complete_tiered_with_validator(&Client::new(),&[target],None,Duration::ZERO,&[super::super::ai_call::ChatMessage::user_text("batch")],Some("session"),1,None,|text|{anyhow::ensure!(text=="valid");Ok(())},None,None).await.unwrap();
        assert_eq!(out.0,"valid");assert_eq!(*modes.lock().unwrap(),vec![true,false]);assert!(started.elapsed()<Duration::from_secs(3));server.abort();
    }

    #[test]
    fn monthly_quota_is_not_a_transient_503() {
        let daily: anyhow::Error = super::super::ai_call::ApiFailure { status: 503, retry_after: Some(Duration::from_secs(39907)), detail: "[429] [upstream: generaterequestsperdayperprojectpermodel]".into() }.into();
        assert_eq!(failure_kind(&daily), FailureKind::Quota);
        let error: anyhow::Error = super::super::ai_call::ApiFailure { status: 503, retry_after: None, detail: "[429] reached your monthly usage limit".into() }.into();
        assert_eq!(failure_kind(&error), FailureKind::Quota);
        let error: anyhow::Error = super::super::ai_call::ApiFailure { status: 429, retry_after: Some(Duration::from_secs(120)), detail: "busy".into() }.into();
        assert_eq!(failure_kind(&error), FailureKind::RateLimit);
        assert_eq!(failure_delay(&error, 0), Duration::from_secs(120));
    }

    #[tokio::test]
    async fn quota_skips_retry_and_output_retry_receives_feedback() {
        use axum::{routing::post, Router, Json};
        let calls = Arc::new(Mutex::new(Vec::<serde_json::Value>::new()));
        let observed = calls.clone();
        let app = Router::new().route("/chat/completions", post(move |Json(body): Json<serde_json::Value>| {
            let observed = observed.clone();
            async move {
                let model = body["model"].as_str().unwrap();
                let feedback = body["messages"].as_array().unwrap().len() > 1;
                observed.lock().unwrap().push(body.clone());
                if model == "quota" { (axum::http::StatusCode::SERVICE_UNAVAILABLE, Json(serde_json::json!({"error":"reached your monthly usage limit"}))) }
                else { (axum::http::StatusCode::OK, Json(serde_json::json!({"choices":[{"message":{"content":if feedback {"valid"} else {"invalid"}}}]}))) }
            }
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap(); });
        let targets: Vec<_> = ["quota", "fallback"].iter().map(|m| TierTarget {provider_id:String::new(), label:(*m).into(),base_url:base.clone(),api_key:String::new(),model:(*m).into()}).collect();
        let tracker=TierHealthTracker::new();
        let result=chat_complete_tiered_with_validator(&Client::new(),&targets,Some(&tracker),Duration::ZERO,&[super::super::ai_call::ChatMessage::user_text("facts")],None,30,None,|text| {anyhow::ensure!(text=="valid","missing frame ID");Ok(())},None,None).await.unwrap();
        server.abort();
        assert_eq!(result.1,"fallback");
        let calls=calls.lock().unwrap();assert_eq!(calls.len(),3);
        assert!(calls[2]["messages"][1]["content"].as_str().unwrap().contains("missing frame ID"));
        assert!(!tracker.prioritize_targets(&targets,Duration::ZERO).iter().any(|t|t.label=="quota"));
    }

    #[test]
    fn bad_request_is_request_failure_not_permanent() {
        let bad = |status: u16| -> anyhow::Error {
            super::super::ai_call::ApiFailure { status, retry_after: None, detail: "batch too large".into() }.into()
        };
        assert_eq!(failure_kind(&bad(400)), FailureKind::Request);
        assert_eq!(failure_kind(&bad(422)), FailureKind::Request);
        assert_eq!(failure_kind(&bad(401)), FailureKind::Permanent);
    }

    #[tokio::test]
    async fn bad_request_skips_retry_without_excluding_provider() {
        use axum::{routing::post, Router, Json};
        let calls = Arc::new(Mutex::new(Vec::<String>::new()));
        let observed = calls.clone();
        let app = Router::new().route("/chat/completions", post(move |Json(body): Json<serde_json::Value>| {
            let observed = observed.clone();
            async move {
                let model = body["model"].as_str().unwrap().to_string();
                observed.lock().unwrap().push(model.clone());
                if model == "reject" {
                    (axum::http::StatusCode::BAD_REQUEST, Json(serde_json::json!({"error":"batch too large"})))
                } else {
                    (axum::http::StatusCode::OK, Json(serde_json::json!({"choices":[{"message":{"content":"valid"}}]})))
                }
            }
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap(); });
        let targets: Vec<_> = ["reject", "fallback"].iter().map(|m| TierTarget {
            provider_id: String::new(), label: (*m).into(), base_url: base.clone(),
            api_key: String::new(), model: (*m).into(),
        }).collect();
        let tracker = TierHealthTracker::new();
        let result = chat_complete_tiered_with_validator(
            &Client::new(), &targets, Some(&tracker), Duration::ZERO,
            &[super::super::ai_call::ChatMessage::user_text("batch")],
            None, 30, None, |_| Ok(()), None, None,
        ).await.unwrap();
        server.abort();
        assert_eq!(result.1, "fallback");
        assert_eq!(*calls.lock().unwrap(), vec!["reject".to_string(), "fallback".to_string()], "400 không được retry");
        assert!(
            tracker.prioritize_targets(&targets, Duration::from_secs(60)).iter().any(|t| t.label == "reject"),
            "provider không được vào unavailable_until"
        );
    }


    #[tokio::test]
    async fn slow_primary_leaves_time_for_fallback() {
        use axum::{routing::post, Router, Json};
        let app = Router::new().route("/chat/completions", post(|Json(body): Json<serde_json::Value>| async move {
            if body["model"]=="slow" {tokio::time::sleep(Duration::from_secs(10)).await;}
            Json(serde_json::json!({"choices":[{"message":{"content":"valid"}}]}))
        }));
        let listener=tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();let base=format!("http://{}",listener.local_addr().unwrap());
        let server=tokio::spawn(async move{axum::serve(listener,app).await.unwrap();});
        let targets:Vec<_>=["slow","fast"].iter().map(|m|TierTarget{provider_id:String::new(),label:(*m).into(),base_url:base.clone(),api_key:String::new(),model:(*m).into()}).collect();
        let result=chat_complete_tiered_with_validator(&Client::new(),&targets,None,Duration::ZERO,&[super::super::ai_call::ChatMessage::user_text("facts")],None,1,None,|_|Ok(()),None,None).await.unwrap();server.abort();assert_eq!(result.1,"fast");
    }

    #[tokio::test]
    async fn transient_outage_recovers_without_losing_current_batch() {
        use axum::{routing::post, Router, Json};
        let calls=Arc::new(std::sync::atomic::AtomicUsize::new(0));let seen=calls.clone();
        let app=Router::new().route("/chat/completions",post(move |Json(body):Json<serde_json::Value>| {let seen=seen.clone();async move {
            assert_eq!(body["messages"][0]["content"],"current batch");
            if seen.fetch_add(1,std::sync::atomic::Ordering::SeqCst)<4 {(axum::http::StatusCode::SERVICE_UNAVAILABLE,Json(serde_json::json!({"error":"temporary upstream unavailable"})))}
            else {(axum::http::StatusCode::OK,Json(serde_json::json!({"choices":[{"message":{"content":"recovered"}}]})))}
        }}));
        let listener=tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();let base=format!("http://{}",listener.local_addr().unwrap());let server=tokio::spawn(async move{axum::serve(listener,app).await.unwrap();});
        let target=TierTarget{provider_id:String::new(),label:"hub".into(),base_url:base,api_key:String::new(),model:"pro".into()};
        let result=chat_complete_tiered_with_validator(&Client::new(),&[target],None,Duration::ZERO,&[super::super::ai_call::ChatMessage::user_text("current batch")],Some("same-session"),30,None,|_|Ok(()),None,None).await.unwrap();server.abort();
        assert_eq!(result.0,"recovered");assert_eq!(calls.load(std::sync::atomic::Ordering::SeqCst),5);
    }

    #[tokio::test]
    async fn repeated_wrong_batch_rehydrates_a_new_hub_session_once() {
        use axum::{routing::post,Router,Json};
        let seen=Arc::new(Mutex::new(Vec::<String>::new()));let captured=seen.clone();
        let app=Router::new().route("/chat/completions",post(move |headers:axum::http::HeaderMap|{let captured=captured.clone();async move{
            let session=headers.get("X-Session-ID").map(|h|h.to_str().unwrap().to_string()).unwrap_or_default();
            let mut calls=captured.lock().unwrap();let valid=session.is_empty() || calls.first().is_some_and(|old|old!=&session);calls.push(session);
            Json(serde_json::json!({"choices":[{"message":{"content":if valid{"valid"}else{"wrong batch"}}}]}))
        }}));
        let listener=tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();let address=listener.local_addr().unwrap();
        let base=format!("http://hub.maika.sbs:{}",address.port());let server=tokio::spawn(async move{axum::serve(listener,app).await.unwrap();});
        let client=Client::builder().no_proxy().resolve("hub.maika.sbs",address).build().unwrap();
        let db=Arc::new(crate::story_db::StoryDb::new(std::path::Path::new(":memory:")).unwrap());let story=db.create_story("Recovery").unwrap();
        let tracker=TierHealthTracker::new().with_story_sessions(db.clone(),story.id.clone(),vec![provider("hub",&base)]);
        let target=TierTarget{provider_id:"hub".into(),label:"Hub/Pro".into(),base_url:base,api_key:String::new(),model:"gemini-3.1-pro".into()};
        let mut result=None;
        for _ in 0..4 { result=Some(chat_complete_tiered_with_validator(&client,&[target.clone()],Some(&tracker),Duration::ZERO,&[super::super::ai_call::ChatMessage::user_text("authoritative current batch [4743,4744,4745]")],Some("narra-writer-test"),30,None,|text|{anyhow::ensure!(text=="valid","Writer trả thừa/thiếu script: cần ID [4743,4744,4745]");Ok(())},None,None).await.unwrap()); } server.abort();
        assert_eq!(result.unwrap().0,"valid");let calls=seen.lock().unwrap();assert_eq!(calls.len(),5);assert!(calls[1].is_empty());assert_ne!(calls[0],calls[2]);assert_eq!(calls[2],calls[3]);assert_eq!(calls[3],calls[4]);
        assert_eq!(db.get_story_profile(&story.id).unwrap().sessions.len(),1);
    }

    #[test]
    fn test_empty_tiers_falls_back_to_primary() {
        let out = resolve_tiers(&[], &[], "http://a", "k1", "gpt-x");
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].base_url, "http://a");
        assert_eq!(out[0].model, "gpt-x");
    }

    #[test]
    fn test_missing_provider_falls_back_to_primary_target() {
        // Tier trỏ provider không tồn tại bị bỏ, nhưng KHÔNG được để narration chết:
        // luôn còn target provider chính làm fallback.
        let tiers = vec![NarrationTier { provider_id: "ghost".into(), model: "m1".into() }];
        let out = resolve_tiers(&tiers, &[], "http://a", "k1", "gpt-main");
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].base_url, "http://a");
        assert_eq!(out[0].api_key, "k1");
        assert_eq!(out[0].model, "gpt-main");
    }

    #[test]
    fn test_disabled_provider_falls_back_to_primary_target() {
        let mut p = provider("b", "http://b");
        p.enabled = false;
        let tiers = vec![NarrationTier { provider_id: "b".into(), model: String::new() }];
        let out = resolve_tiers(&tiers, &[p], "http://a", "k1", "gpt-main");
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].base_url, "http://a");
        assert_eq!(out[0].api_key, "k1");
        assert_eq!(out[0].model, "gpt-main");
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
        tracker.mark_failed(&targets[0]);
        assert!(tracker.is_in_cooldown(&targets[0], Duration::from_secs(60)));

        // 3. Trong cooldown: tier2 tự động lên đầu, tránh gọi lại tier1
        let ordered2 = tracker.prioritize_targets(&targets, Duration::from_secs(60));
        assert_eq!(ordered2[0].label, "tier2");
        assert_eq!(ordered2[1].label, "tier1");

        // 4. Khi hết cooldown: tier1 tự động hồi sinh lên đầu lại ("vẫn gọi lại được")
        let ordered3 = tracker.prioritize_targets(&targets, Duration::from_secs(0));
        assert_eq!(ordered3[0].label, "tier1");

        // 5. Sau khi tier1 thành công -> xoá lỗi, hồi sinh hoàn toàn
        tracker.mark_success(&targets[0]);
        assert!(!tracker.is_in_cooldown(&targets[0], Duration::from_secs(60)));
    }

    #[test]
    fn circuit_breaker_keys_by_provider_identity_not_display_label() {
        // Hai provider khác nhau nhưng label trùng (tên user đặt) không được chung cooldown.
        let a = TierTarget { provider_id: "a".into(), label: "Hub/pro".into(), base_url: "http://a".into(), api_key: String::new(), model: "pro".into() };
        let b = TierTarget { provider_id: "b".into(), label: "Hub/pro".into(), base_url: "http://b".into(), api_key: String::new(), model: "pro".into() };
        let tracker = TierHealthTracker::new();
        tracker.mark_unavailable(&a, Duration::from_secs(3600));
        let both = vec![a.clone(), b.clone()];
        let ordered = tracker.prioritize_targets(&both, Duration::ZERO);
        assert_eq!(ordered.len(), 1, "provider khoẻ không bị loại theo label trùng");
        assert_eq!(ordered[0].provider_id, "b");
        tracker.mark_success(&b);
        assert!(!tracker.is_in_cooldown(&b, Duration::from_secs(60)));
        let only_b = vec![b];
        assert_eq!(tracker.prioritize_targets(&only_b, Duration::ZERO).len(), 1);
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

    #[tokio::test]
    async fn hub_session_two_failures_rotates_to_new_session_before_fallback() {
        use axum::{routing::post, Router, Json};
        let headers_seen = Arc::new(Mutex::new(Vec::<String>::new()));
        let captured = headers_seen.clone();
        let app = Router::new().route("/chat/completions", post(move |headers: axum::http::HeaderMap, Json(_body): Json<serde_json::Value>| {
            let captured = captured.clone();
            async move {
                let sid = headers.get("X-Session-ID").map(|h| h.to_str().unwrap().to_string()).unwrap_or_default();
                captured.lock().unwrap().push(sid.clone());
                let calls = captured.lock().unwrap();
                let initial_sid = calls.first().cloned().unwrap_or_default();
                let is_fresh_session = !sid.is_empty() && sid != initial_sid;
                if is_fresh_session {
                    (axum::http::StatusCode::OK,
                     Json(serde_json::json!({"choices":[{"message":{"content":"valid"}}]})))
                } else {
                    (axum::http::StatusCode::SERVICE_UNAVAILABLE,
                     Json(serde_json::json!({"error":{"code":"upstream_overloaded"}})))
                }
            }
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap(); });
        let targets = vec![TierTarget {
            provider_id: "server_hub_cloud".into(),
            label: "Hub/Primary".into(),
            base_url: base.clone(),
            api_key: String::new(),
            model: "gemini-3.8-flash".into(),
        }];
        let db = Arc::new(crate::story_db::StoryDb::new(std::path::Path::new(":memory:")).unwrap());
        let story = db.create_story("Hub rotate test").unwrap();
        let tracker = TierHealthTracker::new().with_story_sessions(db.clone(), story.id.clone(), vec![provider("server_hub_cloud", &base)]);
        let result = chat_complete_tiered_with_validator(
            &Client::new(), &targets, Some(&tracker), Duration::ZERO,
            &[super::super::ai_call::ChatMessage::user_text("test")],
            Some("mk-studio-narra-writer-test"), 30, None, |_| Ok(()), None, None,
        ).await.unwrap();
        server.abort();
        assert_eq!(result.0, "valid");
        let seen = headers_seen.lock().unwrap();
        // Lần 1: Session A
        // Lần 2 (stateless fallback cùng lượt attempt 0): rỗng ("")
        // Lần 3 (attempt 1 - retry trong Session A): Session A
        // Sau 2 lần session A fail -> xoay sang Session B (Phiên Mới)
        // Lần tiếp theo phải mang Session B (Phiên mới != Session A)
        assert!(!seen[0].is_empty());
        assert_eq!(seen[1], "");
        assert_eq!(seen[2], seen[0]);
        let rotated = seen.iter().skip(3).find(|s| !s.is_empty() && s.as_str() != seen[0]);
        assert!(rotated.is_some(), "Phải có call mang Phiên Mới sau khi xoay session: {:?}", seen);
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
