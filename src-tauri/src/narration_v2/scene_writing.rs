use anyhow::{anyhow, ensure, Result};
use reqwest::Client;
use std::time::Duration;

use super::{
    ai_call::ChatMessage,
    context_pack::ContextPack,
    json_parse::parse_json_object,
    router::chat_complete_tiered_with_validator,
    scene_types::{AlignedSegment, ReviewResult, SceneDraft, ScenePlan, StageRequest},
    types::{FrameEvidence, FrameRef},
};

pub struct SceneWriter {
    client: Client,
    timeout_secs: u64,
}

impl SceneWriter {
    pub fn new(client: Client, timeout_secs: u64) -> Self {
        Self {
            client,
            timeout_secs,
        }
    }

    pub async fn draft(
        &self,
        req: &StageRequest<'_>,
        plan: &ScenePlan,
        evidence: &[FrameEvidence],
    ) -> Result<SceneDraft> {
        validate_scene(plan, evidence)?;
        let prompt = format!("Viết lời kể văn xuôi tiếng Việt liền mạch cho một cảnh, không phải chú thích từng ảnh. Chỉ dùng bằng chứng và continuity bên dưới; giữ nguyên nghĩa, số lần và thứ tự của mọi câu thoại/suy nghĩ OCR. Không đoán danh tính chưa xác định. Trả JSON {{\"script\":\"...\"}}.\n{}", evidence_text(plan, evidence, req.context));
        let (raw, tier) = self.call(req, "scene-draft", vec![ChatMessage::system("SCENE_DRAFT: Bạn là biên kịch truyện tranh. Không thêm dữ kiện ngoài nguồn."), ChatMessage::user_text(prompt)],plan,evidence,None).await?;
        let data =
            parse_json_object(&raw).ok_or_else(|| anyhow!("Scene writer không trả JSON hợp lệ"))?;
        let draft = SceneDraft {
            script: data["script"].as_str().unwrap_or_default().to_owned(),
            provider: req
                .targets
                .iter()
                .find(|t| t.label == tier)
                .map(|t| t.provider_id.clone())
                .unwrap_or_default(),
            model: req
                .targets
                .iter()
                .find(|t| t.label == tier)
                .map(|t| t.model.clone())
                .unwrap_or_default(),
        };
        validate_draft(plan, evidence, &draft)?;
        Ok(draft)
    }

    pub async fn review(
        &self,
        req: &StageRequest<'_>,
        plan: &ScenePlan,
        evidence: &[FrameEvidence],
        frames: &[FrameRef],
        draft: &SceneDraft,
    ) -> Result<ReviewResult> {
        validate_scene(plan, evidence)?;
        validate_draft(plan, evidence, draft)?;
        let images = encode_frames(plan, frames).await?;
        let prompt = format!("Kiểm tra độc lập nội dung dự thảo với ảnh nguồn, OCR, bằng chứng và Story Art. Từ chối thiếu/sai câu OCR bắt buộc, sai vai trò/danh tính, đổi nghĩa, lặp ý, bịa dữ kiện hoặc lời kể rỗng. Nếu không thể xác nhận, từ chối. Trả JSON {{\"passed\":boolean,\"issues\":[...]}}.\n{}\nDỰ THẢO:\n{}", evidence_text(plan, evidence, req.context), draft.script);
        let raw = self.call(req, "scene-review", vec![ChatMessage::system("SCENE_REVIEW: Bạn là biên tập viên kiểm chứng nguồn; verdict phải dựa trên ảnh được gửi."), ChatMessage::user_multimodal(prompt, images)],plan,evidence,Some(draft)).await?.0;
        parse_review(&raw)
    }

    pub async fn edit(
        &self,
        req: &StageRequest<'_>,
        plan: &ScenePlan,
        evidence: &[FrameEvidence],
        draft: &SceneDraft,
        issues: &[String],
    ) -> Result<SceneDraft> {
        validate_scene(plan, evidence)?;
        let prompt = format!("Sửa lời kể theo các lỗi reviewer và continuity đã cho. Chỉ dùng dữ kiện nguồn; không bịa context. Giữ nguyên số lần/thứ tự câu thoại, suy nghĩ OCR. Trả JSON {{\"script\":\"...\"}}.\n{}\nBẢN NHÁP:\n{}\nLỖI:\n{}", evidence_text(plan, evidence, req.context), draft.script, issues.join("\n"));
        let (raw, tier) = self
            .call(
                req,
                "scene-edit",
                vec![
                    ChatMessage::system("SCENE_EDIT: Bạn sửa lời kể tiếng Việt theo bằng chứng."),
                    ChatMessage::user_text(prompt),
                ],
                plan,
                evidence,
                None,
            )
            .await?;
        let data =
            parse_json_object(&raw).ok_or_else(|| anyhow!("Scene editor không trả JSON hợp lệ"))?;
        let out = SceneDraft {
            script: data["script"].as_str().unwrap_or_default().to_owned(),
            provider: req
                .targets
                .iter()
                .find(|t| t.label == tier)
                .map(|t| t.provider_id.clone())
                .unwrap_or_default(),
            model: req
                .targets
                .iter()
                .find(|t| t.label == tier)
                .map(|t| t.model.clone())
                .unwrap_or_default(),
        };
        validate_draft(plan, evidence, &out)?;
        Ok(out)
    }

    pub async fn align(
        &self,
        req: &StageRequest<'_>,
        plan: &ScenePlan,
        evidence: &[FrameEvidence],
        draft: &SceneDraft,
    ) -> Result<Vec<AlignedSegment>> {
        validate_draft(plan, evidence, draft)?;
        let prompt = format!("Chia lời kể thành các đoạn liên tiếp theo nguồn ảnh. Mỗi frame thuộc đúng một đoạn, các index liền kề theo thứ tự và phủ hết scene. Có thể một câu đi qua nhiều ảnh. Không sửa chữ: ghép text các đoạn theo thứ tự phải đúng nguyên văn dự thảo (chỉ chuẩn hóa whitespace). Mỗi câu thoại/suy nghĩ OCR phải nằm trong đoạn chứa frame nguồn. Trả JSON {{\"segments\":[{{\"frame_indices\":[...],\"text\":\"...\"}}]}}.\n{}\nDỰ THẢO:\n{}", evidence_text(plan, evidence, req.context), draft.script);
        let raw = self.call(req, "scene-align", vec![ChatMessage::system("SCENE_ALIGN: Bạn căn chỉnh văn bản đã duyệt, tuyệt đối không biên tập lại."), ChatMessage::user_text(prompt)],plan,evidence,Some(draft)).await?.0;
        let data =
            parse_json_object(&raw).ok_or_else(|| anyhow!("Alignment không trả JSON hợp lệ"))?;
        let segments: Vec<AlignedSegment> = serde_json::from_value(data["segments"].clone())
            .map_err(|e| anyhow!("Alignment sai schema: {e}"))?;
        validate_alignment(plan, evidence, draft, &segments)?;
        Ok(segments)
    }

    async fn call(
        &self,
        req: &StageRequest<'_>,
        stage: &str,
        messages: Vec<ChatMessage>,
        plan: &ScenePlan,
        evidence: &[FrameEvidence],
        draft: Option<&SceneDraft>,
    ) -> Result<(String, String)> {
        chat_complete_tiered_with_validator(
            &self.client,
            req.targets,
            req.tracker,
            Duration::from_secs(60),
            &messages,
            None,
            self.timeout_secs.max(1),
            Some((evidence.len() * 1000).clamp(6000, 16000) as u32),
            |raw| {
                let data =
                    parse_json_object(raw).ok_or_else(|| anyhow!("Stage không trả JSON hợp lệ"))?;
                match stage {
                    "scene-review" => {
                        parse_review(raw)?;
                    }
                    "scene-align" => {
                        let segments: Vec<AlignedSegment> =
                            serde_json::from_value(data["segments"].clone())?;
                        validate_alignment(
                            plan,
                            evidence,
                            draft.ok_or_else(|| anyhow!("Thiếu bản đã duyệt"))?,
                            &segments,
                        )?;
                    }
                    _ => {
                        let candidate = SceneDraft {
                            script: data["script"].as_str().unwrap_or_default().into(),
                            ..Default::default()
                        };
                        validate_draft(plan, evidence, &candidate)?;
                    }
                }
                Ok(())
            },
            req.on_fallback,
            Some(req.correlation_id),
        )
        .await
    }
}

fn validate_scene(plan: &ScenePlan, evidence: &[FrameEvidence]) -> Result<()> {
    ensure!(!plan.frame_indices.is_empty(), "Scene không có frame");
    ensure!(
        plan.frame_indices.windows(2).all(|w| w[1] == w[0] + 1),
        "Scene frame phải liên tiếp"
    );
    ensure!(
        evidence.iter().map(|e| e.frame_index).collect::<Vec<_>>() == plan.frame_indices,
        "Evidence không khớp scene/order"
    );
    ensure!(
        evidence.iter().all(|e| !e.extraction_failed),
        "Evidence scene thiếu/không đọc được"
    );
    Ok(())
}

fn validate_draft(plan: &ScenePlan, evidence: &[FrameEvidence], draft: &SceneDraft) -> Result<()> {
    validate_scene(plan, evidence)?;
    ensure!(!normalize(&draft.script).is_empty(), "Lời kể cảnh rỗng");
    validate_scene_claims(evidence, &draft.script)?;
    validate_quotes(evidence, &draft.script)
}

fn validate_quotes(evidence: &[FrameEvidence], text: &str) -> Result<()> {
    let normalized = normalize(text);
    let quotes = mandatory_quotes(evidence);
    let mut at = 0;
    for quote in &quotes {
        let pos = find_from(&normalized, quote, at)
            .ok_or_else(|| anyhow!("Missing or reordered mandatory OCR: {quote}"))?;
        at = pos + quote.len();
    }
    for quote in &quotes {
        ensure!(
            occurrences(&normalized, quote) == quotes.iter().filter(|q| *q == quote).count(),
            "Wrong mandatory OCR count: {quote}"
        );
    }
    Ok(())
}

pub(super) fn validate_scene_script(evidence: &[FrameEvidence], script: &str) -> Result<()> {
    let plan = ScenePlan {
        frame_indices: evidence.iter().map(|e| e.frame_index).collect(),
        ..Default::default()
    };
    validate_draft(
        &plan,
        evidence,
        &SceneDraft {
            script: script.to_owned(),
            ..Default::default()
        },
    )
}

fn validate_alignment_inner(
    plan: &ScenePlan,
    evidence: &[FrameEvidence],
    draft: &SceneDraft,
    segments: &[AlignedSegment],
) -> Result<()> {
    validate_draft(plan, evidence, draft)?;
    ensure!(!segments.is_empty(), "Empty alignment");
    ensure!(
        segments
            .iter()
            .all(|s| !s.frame_indices.is_empty() && !s.text.trim().is_empty()),
        "Empty alignment segment"
    );
    let mapped: Vec<usize> = segments
        .iter()
        .flat_map(|s| s.frame_indices.iter().copied())
        .collect();
    ensure!(
        mapped == plan.frame_indices,
        "Alignment must cover every frame once in order"
    );
    let combined = normalize(
        &segments
            .iter()
            .map(|s| s.text.as_str())
            .collect::<Vec<_>>()
            .join(" "),
    );
    ensure!(
        combined == normalize(&draft.script),
        "Alignment changed approved prose"
    );
    for segment in segments {
        let source = evidence
            .iter()
            .filter(|ev| segment.frame_indices.contains(&ev.frame_index))
            .cloned()
            .collect::<Vec<_>>();
        validate_quotes(&source, &segment.text)?;
    }
    Ok(())
}

pub(super) fn validate_alignment(
    plan: &ScenePlan,
    evidence: &[FrameEvidence],
    draft: &SceneDraft,
    segments: &[AlignedSegment],
) -> Result<()> {
    validate_alignment_inner(plan, evidence, draft, segments)
}

fn validate_scene_claims(evidence: &[FrameEvidence], text: &str) -> Result<()> {
    let mut pooled = FrameEvidence {
        frame_index: evidence[0].frame_index,
        visual_event: evidence
            .iter()
            .map(|e| e.visual_event.as_str())
            .collect::<Vec<_>>()
            .join(" "),
        location: evidence
            .iter()
            .map(|e| e.location.as_str())
            .collect::<Vec<_>>()
            .join(" "),
        emotion: evidence
            .iter()
            .map(|e| e.emotion.as_str())
            .collect::<Vec<_>>()
            .join(" "),
        scene_transition: evidence[0].scene_transition.clone(),
        ocr_typed: evidence.iter().flat_map(|e| e.ocr_typed.clone()).collect(),
        ..Default::default()
    };
    let spoken = pooled
        .must_include_lines()
        .iter()
        .map(|l| l.text.clone())
        .collect::<Vec<_>>();
    pooled.ocr_typed.retain(|o| {
        o.kind != "sound_effect"
            || !spoken.contains(&super::types::canonical_ocr_quote(o.preferred_text()))
    });
    let normalized = normalize(text);
    super::narrator::validate_evidence_claims(&pooled, &normalized)?;
    let prose = super::gate::prose_without_evidenced_ocr(&normalized, &pooled).to_lowercase();
    for phrase in [
        "cận cảnh",
        "góc máy",
        "góc nhìn tập trung",
        "khung hình cho thấy",
        "nam tử",
        "nữ tử",
    ] {
        ensure!(
            !prose.contains(phrase),
            "Forbidden narration phrase: {phrase}"
        );
    }
    static TECH_IDS: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let ids = TECH_IDS.get_or_init(|| regex::Regex::new(r"(?i)\b(?:character_\d+|char_\d+|entity_\d+|unknown_speaker|unknown_character|person_[a-z])\b").unwrap());
    ensure!(
        !ids.is_match(&prose),
        "Technical identity leaked into narration"
    );
    for sfx in pooled.ocr_typed.iter().filter(|o| o.kind == "sound_effect") {
        let quote = format!(
            "\"{}\"",
            super::types::canonical_ocr_quote(sfx.preferred_text())
        );
        ensure!(
            !normalized.contains(&quote),
            "Sound effect cannot become spoken quote"
        );
    }
    Ok(())
}

fn mandatory_quotes(evidence: &[FrameEvidence]) -> Vec<String> {
    evidence
        .iter()
        .flat_map(|e| e.must_include_lines())
        .map(|line| format!("\"{}\"", normalize(&line.text)))
        .collect()
}
fn normalize(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}
fn find_from(haystack: &str, needle: &str, from: usize) -> Option<usize> {
    haystack.get(from..)?.find(needle).map(|i| from + i)
}
fn occurrences(text: &str, needle: &str) -> usize {
    if needle.is_empty() {
        0
    } else {
        text.match_indices(needle).count()
    }
}

fn evidence_text(plan: &ScenePlan, evidence: &[FrameEvidence], context: &ContextPack) -> String {
    format!("MỘT CẢNH LIÊN TỤC, KHÔNG VIẾT CHÚ THÍCH RIÊNG CHO MỖI FRAME.\nNgười nghe nghe một mạch, chỉ giới thiệu lại chủ thể/bối cảnh khi cần. Một câu có thể đi qua nhiều ảnh. Không ép mỗi frame phải có lời dẫn; không bắt mọi quote phải có cử chỉ hoặc động từ nói. Giữ các thoại/suy nghĩ bắt buộc trong ngoặc kép \"...\", đúng số lần và thứ tự. Hộp dẫn tác giả kể đủ ý đúng một lần; không đọc nhãn hộp dẫn, lời dẫn cất lên. Không thêm sự kiện/động cơ/nhân quả không có nguồn. Người xuất hiện, người nói và người được gọi là các vai khác nhau; có thể có người nói ngoài ảnh. Danh tính chưa chắc thì giữ trung tính, không gán tên từ tóc/trang phục hoặc tên gần nhất. Giữ rõ chủ thể và đối tượng; không biến X ngồi đối diện Y thành X đối diện chính X. Không bịa cử chỉ để nối câu. Không đọc ID kỹ thuật. Từ kỹ thuật trong nguồn thoại phải được giữ, prose tránh nam tử/nữ tử và mô tả góc máy.\nSCENE: {}\nBIBLE: {}\nALIAS: {}\nSTORY ART: {}\nGIỌNG/STYLE: {}\nWORLD/LORE: {}\nLỜI CUỐI ĐÃ CHỐT: {}\nROLLING: {}\nĐỊNH HƯỚNG CẢNH: {}\nOCR BẮT BUỘC (quote đã chuẩn hóa theo frame; giữ đúng số lần và thứ tự): {}\nEVIDENCE KHÓA (không tự đổi OCR, speaker, vai trò): {}",
        serde_json::to_string(plan).unwrap(),context.bible_digest,context.render_name_aliases(),context.live_memory,context.render_tone_style(),context.render_world_notes()+"\n"+&context.render_lore(),context.render_recent_narrations(context.session_window_size.clamp(1,20)),context.summary_text,context.scene_brief,serde_json::to_string(&evidence.iter().map(|e| serde_json::json!({"frame_index":e.frame_index,"quotes":mandatory_quotes(std::slice::from_ref(e))})).collect::<Vec<_>>()).unwrap(),serde_json::to_string(evidence).unwrap())
}

fn parse_review(raw: &str) -> Result<ReviewResult> {
    let data = parse_json_object(raw).ok_or_else(|| anyhow!("Reviewer không trả JSON"))?;
    let passed = data["passed"]
        .as_bool()
        .ok_or_else(|| anyhow!("Reviewer thiếu verdict passed"))?;
    let issues = data["issues"]
        .as_array()
        .ok_or_else(|| anyhow!("Reviewer thiếu issues"))?
        .iter()
        .map(|i| {
            i.as_str()
                .filter(|s| !s.trim().is_empty())
                .map(str::to_owned)
                .ok_or_else(|| anyhow!("Issue phải là chuỗi có nội dung"))
        })
        .collect::<Result<Vec<_>>>()?;
    ensure!(
        (passed && issues.is_empty()) || (!passed && !issues.is_empty()),
        "Reviewer verdict mâu thuẫn hoặc thiếu lý do"
    );
    Ok(ReviewResult { passed, issues })
}

async fn encode_frames(plan: &ScenePlan, frames: &[FrameRef]) -> Result<Vec<(String, String)>> {
    let selected: Vec<_> = plan
        .frame_indices
        .iter()
        .map(|i| {
            frames
                .iter()
                .find(|f| f.index == *i)
                .ok_or_else(|| anyhow!("Thiếu ảnh nguồn frame {i}"))
        })
        .collect::<Result<_>>()?;
    let paths: Vec<_> = selected.iter().map(|f| f.image_path.clone()).collect();
    tokio::task::spawn_blocking(move || {
        paths
            .iter()
            .map(|p| super::scene_reading::encode_source_image(p))
            .collect()
    })
    .await
    .map_err(|e| anyhow!("Image encoding task failed: {e}"))?
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::OcrItem;
    fn ev(i: usize, quote: &str) -> FrameEvidence {
        FrameEvidence {
            frame_index: i,
            visual_event: "cảnh tiếp diễn".into(),
            ocr_typed: if quote.is_empty() {
                vec![]
            } else {
                vec![OcrItem {
                    text: quote.into(),
                    kind: "dialogue".into(),
                    ..Default::default()
                }]
            },
            ..Default::default()
        }
    }
    fn setup() -> (ScenePlan, Vec<FrameEvidence>) {
        (
            ScenePlan {
                frame_indices: vec![1, 2],
                ..Default::default()
            },
            vec![ev(1, "F1"), ev(2, "F2")],
        )
    }
    #[test]
    fn continuous_sentence_may_align_across_frames() {
        let (p, e) = setup();
        let d = SceneDraft {
            script: "\"F1\" rồi câu nối \"F2\"".into(),
            ..Default::default()
        };
        let s = vec![AlignedSegment {
            frame_indices: vec![1, 2],
            text: d.script.clone(),
        }];
        assert!(validate_alignment(&p, &e, &d, &s).is_ok());
    }
    #[test]
    fn missing_reordered_and_duplicate_ocr_fail() {
        let (p, e) = setup();
        for script in [
            "\"F1\"",
            "\"F2\" \"F1\"",
            "\"F1\" \"F1\"",
            "\"F1\" \"F2\" \"F1\"",
        ] {
            let d = SceneDraft {
                script: script.into(),
                ..Default::default()
            };
            assert!(validate_draft(&p, &e, &d).is_err(), "{script}");
        }
    }
    #[test]
    fn quote_occurrence_order_and_source_frame_are_required() {
        let (p, e) = setup();
        let d = SceneDraft {
            script: "\"F1\" \"F2\"".into(),
            ..Default::default()
        };
        let bad = vec![
            AlignedSegment {
                frame_indices: vec![1],
                text: "F2".into(),
            },
            AlignedSegment {
                frame_indices: vec![2],
                text: "F1".into(),
            },
        ];
        assert!(validate_alignment(&p, &e, &d, &bad).is_err());
    }
    #[test]
    fn actor_and_object_names_are_not_repaired() {
        let p = ScenePlan {
            frame_indices: vec![0],
            ..Default::default()
        };
        let e = vec![ev(0, "")];
        let d = SceneDraft {
            script: "Bạch Xuyên quỳ trước Nguyệt Vương.".into(),
            ..Default::default()
        };
        assert!(validate_draft(&p, &e, &d).is_ok());
        assert!(d.script.contains("trước Nguyệt Vương"));
    }
    #[test]
    fn mandatory_ocr_must_be_quoted_not_just_mentioned() {
        let (p, e) = setup();
        assert!(validate_draft(
            &p,
            &e,
            &SceneDraft {
                script: "F1 F2".into(),
                ..Default::default()
            }
        )
        .is_err());
    }
    #[test]
    fn invalid_mapping_or_changed_text_fails() {
        let (p, e) = setup();
        let d = SceneDraft {
            script: "\"F1\" \"F2\"".into(),
            ..Default::default()
        };
        assert!(validate_alignment(
            &p,
            &e,
            &d,
            &[AlignedSegment {
                frame_indices: vec![1, 1, 2],
                text: d.script.clone()
            }]
        )
        .is_err());
        assert!(validate_alignment(
            &p,
            &e,
            &d,
            &[AlignedSegment {
                frame_indices: vec![1, 2],
                text: "rewritten F1 F2".into()
            }]
        )
        .is_err());
    }
    #[test]
    fn identical_quotes_cannot_all_move_to_one_source_group() {
        let plan = ScenePlan {
            frame_indices: vec![1, 2],
            ..Default::default()
        };
        let evidence = vec![ev(1, "Same line"), ev(2, "Same line")];
        let draft = SceneDraft {
            script: "\"Same line\" \"Same line\" Then silence.".into(),
            ..Default::default()
        };
        assert!(validate_draft(&plan, &evidence, &draft).is_ok());
        let segments = vec![
            AlignedSegment {
                frame_indices: vec![1],
                text: "\"Same line\" \"Same line\"".into(),
            },
            AlignedSegment {
                frame_indices: vec![2],
                text: "Then silence.".into(),
            },
        ];
        assert!(validate_alignment(&plan, &evidence, &draft, &segments).is_err());
    }
    #[test]
    fn canonical_quotes_allow_whitespace_and_skip_punctuation() {
        let evidence = vec![ev(1, "Read this"), ev(2, "?!")];
        assert!(validate_scene_script(&evidence, "\"Read   this\"").is_ok());
    }
    #[test]
    fn review_requires_an_explicit_consistent_verdict() {
        for raw in [
            r#"{"passed":false,"issues":[]}"#,
            r#"{"passed":true,"issues":["bad"]}"#,
            r#"{"passed":false,"issues":[""]}"#,
            r#"{"issues":[]}"#,
        ] {
            assert!(parse_review(raw).is_err());
        }
        assert!(parse_review(r#"{"passed":false,"issues":["wrong speaker"]}"#).is_ok());
    }
    #[test]
    fn unknown_numeric_claims_and_camera_prose_are_blocked() {
        let evidence = vec![ev(0, "Source line")];
        for script in [
            "300 years later. \"Source line\"",
            "cận cảnh. \"Source line\"",
            "char_01 waits. \"Source line\"",
            "nam tử nói: \"Source line\"",
        ] {
            assert!(
                validate_scene_script(&evidence, script).is_err(),
                "{script}"
            );
        }
        let source = vec![ev(0, "300 năm, nam tử đứng trong cận cảnh")];
        assert!(validate_scene_script(&source, "\"300 năm, nam tử đứng trong cận cảnh\"").is_ok());
    }
    #[test]
    fn sfx_quotes_are_rejected_unless_also_spoken_in_source() {
        let mut evidence = vec![ev(0, "Speak now")];
        evidence[0].ocr_typed.push(OcrItem {
            text: "Bang".into(),
            kind: "sound_effect".into(),
            ..Default::default()
        });
        assert!(validate_scene_script(&evidence, "\"Speak now\" \"Bang\"").is_err());
        evidence[0].ocr_typed.push(OcrItem {
            text: "Bang".into(),
            kind: "dialogue".into(),
            ..Default::default()
        });
        assert!(validate_scene_script(&evidence, "\"Speak now\" \"Bang\"").is_ok());
    }
}
