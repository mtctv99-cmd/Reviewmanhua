//! Pipeline beats cho một batch: Writer (index quote) → renderer tất định →
//! Reviewer có điều kiện → recap tích luỹ. Không giữ biến toàn cục; toàn bộ
//! trạng thái nằm trong `BeatsState` để journal/resume dùng lại.

use std::future::Future;
use std::pin::Pin;
use std::time::Instant;

use anyhow::Result;
use serde::{Deserialize, Serialize};

use crate::narration_v2::ai_call::ChatMessage;
use crate::narration_v2::beats::{self, Beat, FrameBeats, RenderConfig, RenderOptions};
use crate::narration_v2::beats_review;
use crate::narration_v2::beats_writer::{self, WriterFrame};
use crate::narration_v2::types::FrameEvidence;

pub const RENDERER_VERSION: &str = "beats-2.0";
/// Tối đa patch Reviewer áp cho một batch.
pub const MAX_REVIEW_PATCHES: usize = 4;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LlmRole {
    Writer,
    Reviewer,
    Recap,
}

pub type LlmFuture<'a> = Pin<Box<dyn Future<Output = Result<(String, String)>> + Send + 'a>>;

/// Một điểm gọi model duy nhất; production bọc router + session, test phát lại.
pub trait LlmClient: Send + Sync {
    fn complete<'a>(
        &'a self,
        role: LlmRole,
        messages: &'a [ChatMessage],
        timeout_secs: u64,
        max_tokens: Option<u32>,
    ) -> LlmFuture<'a>;
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct ModelVersions {
    pub writer: String,
    pub reviewer: String,
    pub recap: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct BeatsState {
    pub cursor: Option<usize>,
    pub rolling: String,
    pub recent: Vec<String>,
    pub renderer_version: String,
    pub static_blocks_hash: String,
    pub model_versions: ModelVersions,
    pub render_options: RenderOptions,
    /// Tên nhân vật đã xuất hiện trong run (để cho phép mô tả ngoại hình lần đầu).
    pub introduced: Vec<String>,
}

impl Default for BeatsState {
    fn default() -> Self {
        Self {
            cursor: None,
            rolling: String::new(),
            recent: Vec::new(),
            renderer_version: RENDERER_VERSION.to_string(),
            static_blocks_hash: String::new(),
            model_versions: ModelVersions::default(),
            render_options: RenderOptions::default(),
            introduced: Vec::new(),
        }
    }
}

/// Ngữ cảnh cố định của run + phần động đã dựng cho batch.
pub struct BatchCtx<'a> {
    pub system: String,
    pub static_prompt: String,
    pub story_art: &'a str,
    /// Tên hợp lệ để recap không bịa người (canon + evidence của batch).
    pub valid_names: Vec<String>,
    pub max_chars: usize,
    pub budget_chars: Option<usize>,
    /// Ngân sách riêng từng frame (song song với `frames`); rỗng = dùng budget_chars.
    pub frame_budgets: Vec<Option<usize>>,
    pub chars_per_sec: f32,
    pub review: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct BeatTimings {
    pub build_prompt_ms: u64,
    pub writer_ms: u64,
    pub retry_ms: u64,
    pub render_ms: u64,
    pub review_ms: u64,
    pub recap_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FrameOutcome {
    pub frame_index: usize,
    pub text: String,
    pub beats: Vec<Beat>,
    pub warnings: Vec<String>,
    pub problems: Vec<String>,
    /// writer | retry | fallback
    pub source: String,
    /// reviewed | skipped_by_rule | skipped_on_error | patch_reverted
    pub review_status: String,
    pub patch_types: Vec<String>,
    pub duration_status: String,
    pub est_ms: u64,
}

pub struct BatchOutcome {
    pub frames: Vec<FrameOutcome>,
    pub timings: BeatTimings,
    pub fallback_frames: usize,
    pub review_patched: usize,
    pub overflow_frames: usize,
    pub recap_status: String,
}

/// Chạy một batch beats: Writer một lần, retry frame thiếu một lần, render,
/// reviewer có điều kiện, cập nhật recent + recap.
pub async fn run_batch(
    ctx: &BatchCtx<'_>,
    state: &mut BeatsState,
    frames: &[FrameEvidence],
    llm: &dyn LlmClient,
) -> Result<BatchOutcome> {
    let mut timings = BeatTimings::default();
    let mut fallback_frames = 0usize;
    let mut review_patched = 0usize;
    let mut overflow_frames = 0usize;

    let build_started = Instant::now();
    let writer_frames: Vec<WriterFrame<'_>> = frames
        .iter()
        .map(|ev| WriterFrame {
            index: ev.frame_index,
            visual_event: &ev.visual_event,
            location: &ev.location,
            emotion: &ev.emotion,
            ocr: &ev.ocr_typed,
            speaker_meta: &ev.speaker_meta,
        })
        .collect();
    let dynamic = beats_writer::build_dynamic_prompt(
        &writer_frames,
        ctx.story_art,
        &state.rolling,
        &state.recent,
    );
    let prompt = format!("{}{dynamic}", ctx.static_prompt);
    timings.build_prompt_ms = build_started.elapsed().as_millis() as u64;

    let messages = [
        ChatMessage::system(ctx.system.clone()),
        ChatMessage::user_text(prompt.clone()),
    ];
    let writer_started = Instant::now();
    let (content, writer_tier) = llm.complete(LlmRole::Writer, &messages, 180, Some(4000)).await?;
    timings.writer_ms = writer_started.elapsed().as_millis() as u64;
    state.model_versions.writer = writer_tier;
    let mut parsed = beats_writer::parse_response(&content);
    parsed.retain(|fb| frames.iter().any(|ev| ev.frame_index == fb.frame_index));
    let mut sources: Vec<&str> = frames.iter().map(|_| "writer").collect();

    // Retry chỉ frame thiếu; prompt giữ nguyên khối tĩnh để vẫn trúng cache.
    let missing: Vec<usize> = frames
        .iter()
        .map(|ev| ev.frame_index)
        .filter(|idx| {
            !parsed
                .iter()
                .any(|fb| fb.frame_index == *idx && !fb.beats.is_empty())
        })
        .collect();
    if !missing.is_empty() {
        let retry_started = Instant::now();
        let listed = missing
            .iter()
            .map(|i| i.to_string())
            .collect::<Vec<_>>()
            .join(", ");
        let retry_prompt = format!(
            "{prompt}\n\nTHIẾU: các frame {listed} chưa có beats. Chỉ trả JSON cho đúng các frame này, mỗi frame dùng đủ mọi index OCR theo thứ tự tăng dần."
        );
        let retry_messages = [
            ChatMessage::system(ctx.system.clone()),
            ChatMessage::user_text(retry_prompt),
        ];
        if let Ok((retry_content, tier)) = llm
            .complete(LlmRole::Writer, &retry_messages, 180, Some(4000))
            .await
        {
            state.model_versions.writer = tier;
            for fb in beats_writer::parse_response(&retry_content) {
                if missing.contains(&fb.frame_index) && !fb.beats.is_empty() {
                    parsed.retain(|old| old.frame_index != fb.frame_index);
                    parsed.push(fb);
                }
            }
            for (pos, ev) in frames.iter().enumerate() {
                if parsed.iter().any(|fb| fb.frame_index == ev.frame_index) {
                    sources[pos] = "retry";
                }
            }
        }
        timings.retry_ms = retry_started.elapsed().as_millis() as u64;
    }

    let render_cfg = RenderConfig {
        max_chars: ctx.max_chars,
        options: state.render_options.clone(),
        budget_chars: ctx.budget_chars,
        chars_per_sec: ctx.chars_per_sec,
        allow_appearance: false,
    };
    let mut outcomes: Vec<FrameOutcome> = Vec::with_capacity(frames.len());
    let mut rendered_texts: Vec<String> = Vec::with_capacity(frames.len());
    let mut batch_beats: Vec<FrameBeats> = Vec::with_capacity(frames.len());

    for (pos, ev) in frames.iter().enumerate() {
        let mut warnings: Vec<String> = Vec::new();
        let mut source = sources[pos].to_string();
        let fb = match parsed.iter().find(|fb| fb.frame_index == ev.frame_index) {
            Some(fb) => fb.clone(),
            None => {
                fallback_frames += 1;
                source = "fallback".to_string();
                warnings.push(format!("AI không trả beat cho frame {}", ev.frame_index));
                baseline_beats(ev)
            }
        };
        let mut frame_cfg = RenderConfig { ..render_cfg.clone() };
        if let Some(budget) = ctx.frame_budgets.get(pos).copied().flatten() {
            frame_cfg.budget_chars = Some(budget);
        }
        // Lần đầu xuất hiện một nhân vật đã xác nhận: cho phép 1 mô tả ngoại hình.
        let new_names: Vec<String> = ev
            .speaker_meta
            .iter()
            .filter(|n| n.status == "confirmed" && !n.name.trim().is_empty())
            .map(|n| n.name.trim().to_string())
            .filter(|n| !state.introduced.iter().any(|x| x == n))
            .collect();
        frame_cfg.allow_appearance = !new_names.is_empty();
        let render_started = Instant::now();
        let rendered = beats::render(ev, &fb, &frame_cfg);
        timings.render_ms += render_started.elapsed().as_millis() as u64;
        let problems = beats::validate(ev, &fb);
        warnings.extend(rendered.warnings.iter().cloned());
        if rendered.duration_status == "overflow" {
            overflow_frames += 1;
        }
        for n in new_names {
            if !state.introduced.iter().any(|x| x == &n) {
                state.introduced.push(n);
            }
        }
        rendered_texts.push(rendered.text.clone());
        batch_beats.push(fb.clone());
        outcomes.push(FrameOutcome {
            frame_index: ev.frame_index,
            text: rendered.text,
            beats: fb.beats,
            warnings,
            problems,
            source,
            review_status: "skipped_by_rule".to_string(),
            patch_types: Vec::new(),
            duration_status: rendered.duration_status.clone(),
            est_ms: rendered.est_ms,
        });
    }

    // Reviewer có điều kiện: tín hiệu cần, cộng mẫu 20% xác định.
    if ctx.review {
        let needed = outcomes.iter().any(|o| {
            !o.problems.is_empty()
                || o.source == "fallback"
                || echo_with_quote(&o.text)
                || sample_20(state.cursor.unwrap_or(0), o.frame_index)
        });
        if needed {
            let review_started = Instant::now();
            let review_prompt = beats_review::build_user_prompt(frames, &batch_beats, &rendered_texts);
            let review_messages = [
                ChatMessage::system(beats_review::system_prompt(ctx.max_chars)),
                ChatMessage::user_text(review_prompt),
            ];
            match llm
                .complete(LlmRole::Reviewer, &review_messages, 180, Some(2000))
                .await
            {
                Ok((content, tier)) => {
                    state.model_versions.reviewer = tier;
                    let patches = beats_review::parse_response(&content);
                    let mut applied = 0usize;
                    for (pos, ev) in frames.iter().enumerate() {
                        if applied >= MAX_REVIEW_PATCHES {
                            break;
                        }
                        let Some(op) = patches.iter().find(|op| op.frame_index == ev.frame_index)
                        else {
                            continue;
                        };
                        let (new_fb, mut warns) = beats_review::apply_patches(
                            &batch_beats[pos],
                            op,
                            beats_review::MAX_PROSE_CHARS,
                        );
                        if new_fb.beats == batch_beats[pos].beats {
                            continue;
                        }
                        let mut frame_cfg = RenderConfig { ..render_cfg.clone() };
                        if let Some(budget) = ctx.frame_budgets.get(pos).copied().flatten() {
                            frame_cfg.budget_chars = Some(budget);
                        }
                        let after = beats::render(ev, &new_fb, &frame_cfg);
                        let new_problems = beats::validate(ev, &new_fb);
                        if new_problems.len() > outcomes[pos].problems.len() {
                            outcomes[pos].review_status = "patch_reverted".to_string();
                            warns.push("patch làm phát sinh lỗi, đã hoàn tác".to_string());
                            outcomes[pos].warnings.extend(warns);
                            continue;
                        }
                        let patch_types = patch_types(op);
                        applied += 1;
                        review_patched += 1;
                        outcomes[pos].text = after.text;
                        outcomes[pos].beats = new_fb.beats.clone();
                        outcomes[pos].problems = new_problems;
                        outcomes[pos].review_status = "reviewed".to_string();
                        outcomes[pos].patch_types = patch_types;
                        outcomes[pos].duration_status = after.duration_status;
                        outcomes[pos].est_ms = after.est_ms;
                        warns.extend(after.warnings.iter().cloned());
                        outcomes[pos].warnings.extend(warns);
                        batch_beats[pos] = new_fb;
                        rendered_texts[pos] = outcomes[pos].text.clone();
                    }
                }
                Err(_) => {
                    for outcome in outcomes.iter_mut() {
                        outcome.review_status = "skipped_on_error".to_string();
                    }
                }
            }
            timings.review_ms = review_started.elapsed().as_millis() as u64;
        }
    }

    // Nối mạch giữa các frame: frame sau không mở lại đúng chủ thể frame trước.
    let mut prev_text = state.recent.last().cloned().unwrap_or_default();
    for outcome in outcomes.iter_mut() {
        let (smoothed, changed) = beats::smooth_cross_frame(&prev_text, &outcome.text);
        if changed {
            outcome.warnings.push("nối mạch: đổi chủ thể lặp thành đại từ/lược".to_string());
            outcome.text = smoothed;
        }
        prev_text = outcome.text.clone();
    }

    // Chốt batch: cập nhật trạng thái nối mạch, rồi recap tích luỹ.
    state.cursor = frames.last().map(|f| f.frame_index);
    for outcome in &outcomes {
        state.recent.push(outcome.text.clone());
    }
    while state.recent.len() > 8 {
        state.recent.remove(0);
    }
    let mut recap_status = "skipped".to_string();
    if !outcomes.is_empty() && !ctx.valid_names.is_empty() {
        let recap_started = Instant::now();
        let new_texts: Vec<String> = outcomes.iter().map(|o| o.text.clone()).collect();
        let prompt = recap_prompt(&state.rolling, &new_texts, &ctx.valid_names);
        let messages = [
            ChatMessage::system(beats_writer::RECAP_PROMPT.to_string()),
            ChatMessage::user_text(prompt),
        ];
        match llm.complete(LlmRole::Recap, &messages, 60, Some(800)).await {
            Ok((content, tier)) => {
                state.model_versions.recap = tier;
                let recap = beats_writer::clean_recap(&content);
                if recap.is_empty() {
                    recap_status = "empty".to_string();
                } else if let Some(name) = recap_unknown_name(&recap, &ctx.valid_names) {
                    recap_status = format!("rejected:{name}");
                } else {
                    state.rolling = recap;
                    recap_status = "ok".to_string();
                }
            }
            Err(_) => recap_status = "skipped_on_error".to_string(),
        }
        timings.recap_ms = recap_started.elapsed().as_millis() as u64;
    }

    Ok(BatchOutcome {
        frames: outcomes,
        timings,
        fallback_frames,
        review_patched,
        overflow_frames,
        recap_status,
    })
}

fn patch_types(op: &beats_review::PatchOp) -> Vec<String> {
    let mut out = Vec::new();
    if !op.replace.is_empty() {
        out.push("replace".to_string());
    }
    if !op.drop.is_empty() {
        out.push("drop".to_string());
    }
    if !op.insert.is_empty() {
        out.push("insert".to_string());
    }
    if !op.cue.is_empty() {
        out.push("cue".to_string());
    }
    out
}

/// Tín hiệu prose đang lặp ý thoại: ít nhất 2 cặp token liên tiếp cùng xuất hiện.
fn echo_with_quote(text: &str) -> bool {
    let Some((prose, quote)) = text.split_once(": \"") else {
        return false;
    };
    let prose: Vec<String> = prose
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| w.chars().count() > 2)
        .map(str::to_string)
        .collect();
    let quote_lower = quote.to_lowercase();
    prose
        .windows(2)
        .filter(|pair| quote_lower.contains(&pair[0]) && quote_lower.contains(&pair[1]))
        .count()
        >= 2
}

/// Lấy mẫu 20% xác định theo (cursor, frame) để lặp lại được giữa các run.
fn sample_20(cursor: usize, frame: usize) -> bool {
    let mut hash = (cursor as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15);
    hash ^= (frame as u64).wrapping_mul(0xc2b2_ae3d_27d4_eb4f);
    hash % 5 == 0
}

fn recap_prompt(prev: &str, texts: &[String], valid_names: &[String]) -> String {
    let mut out = String::new();
    out.push_str("TÓM TẮT CŨ:\n");
    out.push_str(if prev.trim().is_empty() {
        "(chưa có)"
    } else {
        prev.trim()
    });
    out.push_str("\n\nLỜI KỂ MỚI:\n");
    for text in texts {
        out.push_str(&format!(
            "- {}\n",
            text.split_whitespace().collect::<Vec<_>>().join(" ")
        ));
    }
    out.push_str("\nTÊN NHÂN VẬT HỢP LỆ (không dùng tên ngoài danh sách):\n");
    for name in valid_names {
        out.push_str(&format!("- {name}\n"));
    }
    out
}

/// Tên riêng viết hoa trong recap không nằm trong danh sách hợp lệ.
fn recap_unknown_name(recap: &str, valid: &[String]) -> Option<String> {
    let valid_lower: Vec<String> = valid.iter().map(|v| v.to_lowercase()).collect();
    for word in recap.split_whitespace() {
        let clean: String = word.trim_matches(|c: char| !c.is_alphanumeric()).to_string();
        if clean.chars().count() < 2 {
            continue;
        }
        let first = clean.chars().next()?;
        if !first.is_uppercase() {
            continue;
        }
        let lower = clean.to_lowercase();
        if !valid_lower
            .iter()
            .any(|v| v.contains(&lower) || lower.contains(v))
        {
            return Some(clean);
        }
    }
    None
}

fn baseline_beats(ev: &FrameEvidence) -> FrameBeats {
    let mut out = Vec::new();
    if !ev.visual_event.trim().is_empty() {
        out.push(Beat::Prose {
            t: ev.visual_event.trim().to_string(),
        });
    }
    for (i, item) in ev.ocr_typed.iter().enumerate() {
        if matches!(
            item.kind.as_str(),
            "dialogue" | "inner_thought" | "narration" | "system"
        ) {
            out.push(Beat::Quote {
                i,
                cue: String::new(),
            });
        }
    }
    FrameBeats {
        frame_index: ev.frame_index,
        beats: out,
    }
}

/// Kiểm bất biến sau render: OCR bắt buộc đủ/đúng thứ tự. Lỗi thì engine dừng run.
pub fn validate_output(frame: &FrameEvidence, text: &str) -> Result<()> {
    anyhow::ensure!(
        crate::narration_v2::gate::validate_ocr_sequence(text, frame),
        "frame {}: lời kể không bảo toàn OCR bắt buộc",
        frame.frame_index
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::OcrItem;

    fn frame(index: usize, text: &str) -> FrameEvidence {
        FrameEvidence {
            frame_index: index,
            ocr_typed: vec![OcrItem {
                text: text.to_string(),
                kind: "dialogue".to_string(),
                ..Default::default()
            }],
            ..Default::default()
        }
    }

    struct Replay(Vec<String>);

    impl LlmClient for Replay {
        fn complete<'a>(
            &'a self,
            role: LlmRole,
            _messages: &'a [ChatMessage],
            _timeout_secs: u64,
            _max_tokens: Option<u32>,
        ) -> LlmFuture<'a> {
            Box::pin(async move {
                let idx = match role {
                    LlmRole::Writer => 0,
                    LlmRole::Reviewer => 1,
                    LlmRole::Recap => 2,
                };
                Ok((
                    self.0.get(idx).cloned().unwrap_or_default(),
                    "replay/model".to_string(),
                ))
            })
        }
    }

    fn ctx() -> BatchCtx<'static> {
        BatchCtx {
            system: beats_writer::system_prompt(180),
            static_prompt: "TÓM TẮT TRUYỆN: cũ.\n".to_string(),
            story_art: "",
            valid_names: vec!["Cố Trường Ca".to_string()],
            max_chars: 180,
            budget_chars: None,
            frame_budgets: Vec::new(),
            chars_per_sec: 0.0,
            review: false,
        }
    }

    #[tokio::test]
    async fn writes_render_and_recap_in_one_batch() {
        let llm = Replay(vec![
            r#"{"frames":[{"frame_index":1,"beats":[{"k":"p","t":"Hắn bước tới."},{"k":"q","i":0,"cue":"nói"}]}]}"#.to_string(),
            String::new(),
            "Cố Trường Ca bước tới và nói.".to_string(),
        ]);
        let mut state = BeatsState::default();
        let frames = vec![frame(1, "Đứng lại.")];
        let out = run_batch(&ctx(), &mut state, &frames, &llm).await.unwrap();
        assert_eq!(out.frames.len(), 1);
        assert_eq!(out.frames[0].text, "Hắn bước tới. \"Đứng lại.\"");
        assert_eq!(out.frames[0].source, "writer");
        assert_eq!(state.cursor, Some(1));
        assert_eq!(state.rolling, "Cố Trường Ca bước tới và nói.");
    }

    #[tokio::test]
    async fn missing_frame_is_retried_then_falls_back() {
        let llm = Replay(vec![
            r#"{"frames":[{"frame_index":1,"beats":[{"k":"q","i":0}]}]}"#.to_string(),
            String::new(),
            "Tóm tắt.".to_string(),
        ]);
        let mut state = BeatsState::default();
        let frames = vec![frame(1, "Một."), frame(2, "Hai.")];
        let out = run_batch(&ctx(), &mut state, &frames, &llm).await.unwrap();
        assert_eq!(out.frames[1].source, "fallback");
        assert_eq!(out.fallback_frames, 1);
        assert!(out.frames[1].text.contains("Hai."));
    }

    #[tokio::test]
    async fn recap_with_unknown_name_is_rejected() {
        let llm = Replay(vec![
            r#"{"frames":[{"frame_index":1,"beats":[{"k":"q","i":0}]}]}"#.to_string(),
            String::new(),
            "Nguyệt Vương xuất hiện.".to_string(),
        ]);
        let mut state = BeatsState::default();
        let frames = vec![frame(1, "Một.")];
        let out = run_batch(&ctx(), &mut state, &frames, &llm).await.unwrap();
        assert!(out.recap_status.starts_with("rejected"));
        assert!(state.rolling.is_empty());
    }
}
