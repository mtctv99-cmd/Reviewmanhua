use anyhow::{anyhow, Result};
use log::{info, warn};
use reqwest::Client;
use std::time::Duration;

use crate::models::{AiProvider, NarrationTier};

const RETRY_DELAY_SECS: u64 = 3;

/// Một đích gọi AI đã resolve xong (provider + model) — 1 tầng fallback.
#[derive(Debug, Clone, PartialEq)]
pub struct TierTarget {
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
    let find_provider = |id: &str| -> Option<&AiProvider> {
        providers
            .iter()
            .find(|p| p.id == id && p.enabled && !p.base_url.trim().is_empty())
    };

    // Tự động tìm provider khả dụng làm fallback mặc định nếu top-level fallback_base_url rỗng
    let default_active_provider = providers
        .iter()
        .find(|p| p.enabled && !p.base_url.trim().is_empty());

    let (active_base_url, active_api_key) = if !fallback_base_url.trim().is_empty() {
        (fallback_base_url.to_string(), fallback_api_key.to_string())
    } else if let Some(p) = default_active_provider {
        (p.base_url.clone(), p.api_key.clone())
    } else {
        (fallback_base_url.to_string(), fallback_api_key.to_string())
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
            TierTarget {
                label: format!("primary/{}", fallback_model),
                base_url: active_base_url.clone(),
                api_key: active_api_key.clone(),
                model: fallback_model.to_string(),
            },
            &mut targets,
        );
        return targets;
    }

    for tier in tiers {
        let model = tier.model.trim().to_string();
        let model = if model.is_empty() { fallback_model } else { &model };
        let target = match find_provider(&tier.provider_id) {
            Some(p) => TierTarget {
                label: format!("{}/{}", p.name, model),
                base_url: p.base_url.clone(),
                api_key: p.api_key.clone(),
                model: model.to_string(),
            },
            None => {
                if !tier.provider_id.is_empty() {
                    warn!(
                        "v2.router tier provider_id='{}' không có/khả dụng → dùng provider chính",
                        tier.provider_id
                    );
                }
                TierTarget {
                    label: format!("primary/{model}"),
                    base_url: active_base_url.clone(),
                    api_key: active_api_key.clone(),
                    model: model.to_string(),
                }
            }
        };
        push_target(target, &mut targets);
    }

    // Đảm bảo luôn có 1 target primary fallback ở cuối chuỗi nếu chưa có
    push_target(
        TierTarget {
            label: format!("fallback/{}", fallback_model),
            base_url: active_base_url,
            api_key: active_api_key,
            model: fallback_model.to_string(),
        },
        &mut targets,
    );

    targets
}

/// Gọi API lần lượt qua các tầng: mỗi tầng retry 1 lần sau 3s; tầng sau khi tầng trước hỏng.
/// Trả về (content, label tầng thành công). Hết tầng → Err tổng hợp.
pub async fn chat_complete_tiered(
    client: &Client,
    targets: &[TierTarget],
    messages: &[super::ai_call::ChatMessage],
    timeout_secs: u64,
    max_tokens: Option<u32>,
) -> Result<(String, String)> {
    chat_complete_tiered_with_validator(client, targets, messages, timeout_secs, max_tokens, |_| Ok(())).await
}

/// Gọi API lần lượt qua các tầng kèm hàm validator kiểm tra chất lượng kết quả trả về.
/// Nếu validator báo lỗi (ví dụ: JSON bị cụt/hỏng), xem như tầng đó thất bại để retry hoặc chuyển sang tầng kế tiếp.
pub async fn chat_complete_tiered_with_validator<V>(
    client: &Client,
    targets: &[TierTarget],
    messages: &[super::ai_call::ChatMessage],
    timeout_secs: u64,
    max_tokens: Option<u32>,
    validator: V,
) -> Result<(String, String)>
where
    V: Fn(&str) -> Result<()>,
{
    anyhow::ensure!(!targets.is_empty(), "Không có tầng AI nào được cấu hình");

    let timeout = Duration::from_secs(timeout_secs);
    let mut last_err = String::new();

    for (idx, target) in targets.iter().enumerate() {
        for attempt in 0..=1u32 {
            if attempt > 0 {
                tokio::time::sleep(Duration::from_secs(RETRY_DELAY_SECS)).await;
            }

            match super::ai_call::chat_single(
                client,
                &target.base_url,
                &target.api_key,
                &target.model,
                messages,
                timeout,
                max_tokens,
            )
            .await
            {
                Ok(content) => {
                    match validator(&content) {
                        Ok(()) => {
                            info!("v2.router ok tier={}/{} ({})", idx + 1, targets.len(), target.label);
                            return Ok((content, target.label.clone()));
                        }
                        Err(val_err) => {
                            warn!(
                                "v2.router validation_fail tier={}/{} ({}) attempt={} err={}",
                                idx + 1,
                                targets.len(),
                                target.label,
                                attempt + 1,
                                val_err
                            );
                            last_err = format!("Validation fail: {val_err}");
                        }
                    }
                }
                Err(e) => {
                    warn!(
                        "v2.router fail tier={}/{} ({}) attempt={} err={}",
                        idx + 1,
                        targets.len(),
                        target.label,
                        attempt + 1,
                        e
                    );
                    last_err = e.to_string();
                }
            }
        }
    }

    Err(anyhow!(
        "Tất cả {} tầng AI đều thất bại. Lỗi cuối: {}",
        targets.len(),
        last_err
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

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
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].model, "m1"); // giữ model của tầng
        assert_eq!(out[0].api_key, "k1");
        assert_eq!(out[0].base_url, "http://a");
    }

    #[test]
    fn test_disabled_provider_skipped_to_primary() {
        let mut p = provider("b", "http://b");
        p.enabled = false;
        let tiers = vec![NarrationTier { provider_id: "b".into(), model: String::new() }];
        let out = resolve_tiers(&tiers, &[p], "http://a", "k1", "gpt-main");
        assert_eq!(out[0].base_url, "http://a");
        assert_eq!(out[0].model, "gpt-main"); // model rỗng → model chính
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
}
