use anyhow::{anyhow, ensure, Result};
use base64::Engine;
use image::{codecs::jpeg::JpegEncoder, imageops::FilterType, GenericImageView};
use reqwest::Client;
use std::{path::Path, time::Duration};

use super::{
    ai_call::ChatMessage,
    json_parse::parse_json_object,
    router::chat_complete_tiered_with_validator,
    scene_types::{ScenePlan, StageRequest},
    types::{has_foreign_script, FrameEvidence, FrameRef},
};

const IMAGE_LONG_SIDE: u32 = 2048;

pub struct SceneReader {
    client: Client,
    timeout: Duration,
}

impl SceneReader {
    pub fn new(client: Client, timeout_secs: u64) -> Self {
        Self {
            client,
            timeout: Duration::from_secs(timeout_secs),
        }
    }

    pub async fn read(
        &self,
        request: &StageRequest<'_>,
        frames: &[FrameRef],
        prior: &[FrameEvidence],
    ) -> Result<Vec<FrameEvidence>> {
        ensure!(!frames.is_empty(), "Không có frame nguồn để đọc");
        validate_prior(frames, prior)?;
        let paths: Vec<_> = frames.iter().map(|f| f.image_path.clone()).collect();
        let images = tokio::task::spawn_blocking(move || {
            paths
                .iter()
                .map(|p| encode_source_image(p))
                .collect::<Result<Vec<_>>>()
        })
        .await??;
        let indices = frames
            .iter()
            .map(|f| f.index.to_string())
            .collect::<Vec<_>>()
            .join(", ");
        let text = format!("Đọc bằng chứng trực tiếp từ toàn bộ ảnh, theo đúng thứ tự. Chỉ trả JSON {{\"frames\":[...]}} với đúng một FrameEvidence cho mỗi frame, frame_index chính xác. Giữ đầy đủ OCR theo thứ tự và từng lần xuất hiện, ghi text nguyên văn, translated_vi trung thực; nhân vật chỉ gắn khi có bằng chứng rõ, người nói mơ hồ để unknown_speaker. Không viết lời kể, không tạo tts_script. scene_transition chỉ dùng scene_break/time_skip khi ảnh chứng minh.\n\nFRAME INDEX THEO THỨ TỰ: {indices}\n\nBỐI CẢNH THAM KHẢO, KHÔNG PHẢI BẰNG CHỨNG ẢNH:\nStory Art: {}\nTóm tắt truyện: {}\nBible: {}\nTone/style: {}\nGhi chú thế giới/lore: {}\nEvidence quan sát trước đó: {}\nTóm tắt cũ: {}\nCảnh trước: {}\nĐịa điểm/cảm xúc gần nhất: {}",
            request.context.live_memory, request.context.story_summary, request.context.bible_digest,
            [request.context.tone.as_str(), request.context.style_guide.as_str()].join(" / "),
            [request.context.world_notes.as_str(), request.context.lore_digest.as_str()].join("\n"),
            serde_json::to_string(prior)?, request.context.summary_text, request.context.previous_scene_brief,
            [request.context.last_location.as_str(), request.context.last_emotion.as_str()].join(" / "));
        let messages = [ChatMessage::system("SCENE_READ\nBạn là bộ đọc ảnh truyện tranh. Chỉ ghi điều nhìn/ngữ liệu thấy; không sáng tác lời kể. Trả JSON thuần đúng định dạng: {\"frames\":[{\"frame_index\":0,\"frame_type\":\"\",\"visual_event\":\"\",\"location\":\"\",\"emotion\":\"\",\"camera_focus\":\"\",\"scene_transition\":\"\",\"importance\":0,\"scene_tension\":0,\"confidence\":0,\"characters_visible\":[],\"characters\":[],\"ocr_typed\":[{\"text\":\"\",\"translated_vi\":\"\",\"type\":\"dialogue|inner_thought|narration|system|sound_effect|irrelevant\",\"speaker_id\":\"unknown_speaker\"}]}]}"), ChatMessage::user_multimodal(text, images)];
        let indices: Vec<usize> = frames.iter().map(|f| f.index).collect();
        let validate_indices = indices.clone();
        let (raw, _) = chat_complete_tiered_with_validator(
            &self.client,
            request.targets,
            request.tracker,
            Duration::from_secs(super::router::DEFAULT_TIER_COOLDOWN_SECS),
            &messages,
            None,
            self.timeout.as_secs().max(1),
            Some((frames.len() * 1400).clamp(5000, 16000) as u32),
            move |raw| {
                let result = parse_evidence(raw, &validate_indices)?;
                validate_evidence(&validate_indices, &result)
            },
            request.on_fallback,
            Some(request.correlation_id),
        )
        .await?;
        let result = parse_evidence(&raw, &indices)?;
        validate_evidence(&indices, &result)?;
        Ok(result)
    }

    pub async fn plan(
        &self,
        request: &StageRequest<'_>,
        evidence: &[FrameEvidence],
    ) -> Result<Vec<ScenePlan>> {
        ensure!(!evidence.is_empty(), "Không có evidence để lập cảnh");
        validate_indices_only(evidence)?;
        let facts = serde_json::to_string(evidence)?;
        let text = format!("Chia evidence thành các cảnh liên tục. Chỉ tách tại scene_transition scene_break/time_skip; mỗi frame xuất hiện đúng một lần, đúng thứ tự; không tạo chỉ số. Mỗi scene tối đa 16 frame; cảnh dài chia tiếp thành các phần tiếp diễn liền nhau, summary/transition nói rõ tiếp diễn. Không vượt khoảng trống chỉ số. Trả JSON {{\"scenes\":[{{\"frame_indices\":[...],\"summary\":\"...\",\"transition\":\"...\"}}]}}.\nEvidence: {facts}\nStory Art: {}\nStory summary: {}\nPrevious scene: {}\nChapter: {}",
            request.context.live_memory, request.context.story_summary, request.context.previous_scene_brief, request.context.chapter_index);
        let expected: Vec<usize> = evidence.iter().map(|f| f.frame_index).collect();
        let validation_expected = expected.clone();
        let validation_evidence = evidence.to_vec();
        let messages = [ChatMessage::system("SCENE_MAP\nLập bản đồ cảnh từ evidence đã khóa. Không thêm sự kiện hay lời thoại. Trả JSON thuần đúng định dạng: {\"scenes\":[{\"frame_indices\":[0,1],\"summary\":\"...\",\"transition\":\"...\"}]}"), ChatMessage::user_text(text)];
        let (raw, _) = chat_complete_tiered_with_validator(
            &self.client,
            request.targets,
            request.tracker,
            Duration::from_secs(super::router::DEFAULT_TIER_COOLDOWN_SECS),
            &messages,
            None,
            self.timeout.as_secs().max(1),
            Some((evidence.len() * 180).clamp(2000, 8000) as u32),
            move |raw| {
                let plans = parse_plans(raw)?;
                validate_plans(&validation_expected, &plans)?;
                validate_boundaries(&validation_evidence, &plans)
            },
            request.on_fallback,
            Some(request.correlation_id),
        )
        .await?;
        let plans = parse_plans(&raw)?;
        validate_plans(&expected, &plans)?;
        validate_boundaries(evidence, &plans)?;
        Ok(plans)
    }
}

pub(super) fn encode_source_image(path: &str) -> Result<(String, String)> {
    let img = image::open(Path::new(path))
        .map_err(|e| anyhow!("Không đọc được ảnh nguồn {path}: {e}"))?;
    let (w, h) = img.dimensions();
    let resized = if w > IMAGE_LONG_SIDE || h > IMAGE_LONG_SIDE {
        img.resize(IMAGE_LONG_SIDE, IMAGE_LONG_SIDE, FilterType::Lanczos3)
    } else {
        img
    };
    let rgb = resized.to_rgb8();
    let mut bytes = Vec::new();
    JpegEncoder::new_with_quality(&mut bytes, 90).encode(
        rgb.as_raw(),
        rgb.width(),
        rgb.height(),
        image::ExtendedColorType::Rgb8,
    )?;
    Ok((
        "image/jpeg".into(),
        base64::engine::general_purpose::STANDARD.encode(bytes),
    ))
}

fn parse_evidence(raw: &str, expected: &[usize]) -> Result<Vec<FrameEvidence>> {
    let value = parse_json_object(raw).ok_or_else(|| anyhow!("Vision trả JSON không hợp lệ"))?;
    let rows = value
        .get("frames")
        .and_then(|v| v.as_array())
        .ok_or_else(|| anyhow!("Thiếu frames"))?;
    let parsed: Vec<FrameEvidence> = rows
        .iter()
        .map(|v| serde_json::from_value(v.clone()).map_err(Into::into))
        .collect::<Result<_>>()?;
    validate_evidence(expected, &parsed)?;
    Ok(parsed)
}
fn validate_evidence(expected: &[usize], facts: &[FrameEvidence]) -> Result<()> {
    ensure!(
        facts.len() == expected.len(),
        "Vision thiếu hoặc thừa frame evidence"
    );
    for (i, (id, f)) in expected.iter().zip(facts).enumerate() {
        ensure!(f.frame_index == *id, "Frame ID sai thứ tự tại vị trí {i}");
        ensure!(
            !f.extraction_failed,
            "Vision extraction failed at frame {id}"
        );
        ensure!(
            !f.visual_event.trim().is_empty() || !f.ocr_typed.is_empty(),
            "Vision returned empty evidence at frame {id}"
        );
        ensure!(
            matches!(
                f.scene_transition.as_str(),
                "" | "scene_break" | "time_skip"
            ),
            "Unknown transition at frame {id}"
        );
        for item in &f.ocr_typed {
            ensure!(
                matches!(
                    item.kind.as_str(),
                    "dialogue"
                        | "inner_thought"
                        | "narration"
                        | "system"
                        | "sound_effect"
                        | "irrelevant"
                ),
                "Unknown OCR type at frame {id}"
            );
            ensure!(
                !item.text.trim().is_empty(),
                "Empty source OCR at frame {id}"
            );
            if matches!(
                item.kind.as_str(),
                "dialogue" | "inner_thought" | "narration" | "system"
            ) {
                ensure!(
                    !item.preferred_text().trim().is_empty()
                        && !has_foreign_script(item.preferred_text()),
                    "OCR requires a faithful Vietnamese translation at frame {id}"
                );
            }
        }
    }
    Ok(())
}
fn validate_prior(frames: &[FrameRef], prior: &[FrameEvidence]) -> Result<()> {
    let requested: std::collections::HashSet<_> = frames.iter().map(|f| f.index).collect();
    ensure!(requested.len() == frames.len(), "Frame nguồn bị trùng ID");
    ensure!(
        prior.iter().all(|f| !requested.contains(&f.frame_index)),
        "Prior evidence trùng frame đang đọc"
    );
    Ok(())
}
fn validate_indices_only(facts: &[FrameEvidence]) -> Result<()> {
    let ids: Vec<_> = facts.iter().map(|f| f.frame_index).collect();
    ensure!(
        ids.windows(2).all(|w| w[1] == w[0] + 1),
        "Evidence có khoảng trống hoặc sai thứ tự"
    );
    Ok(())
}
fn parse_plans(raw: &str) -> Result<Vec<ScenePlan>> {
    let v = parse_json_object(raw).ok_or_else(|| anyhow!("Scene map JSON không hợp lệ"))?;
    serde_json::from_value(
        v.get("scenes")
            .cloned()
            .ok_or_else(|| anyhow!("Thiếu scenes"))?,
    )
    .map_err(Into::into)
}
fn validate_plans(expected: &[usize], plans: &[ScenePlan]) -> Result<()> {
    ensure!(!plans.is_empty(), "Scene map rỗng");
    let actual: Vec<_> = plans
        .iter()
        .flat_map(|p| p.frame_indices.iter().copied())
        .collect();
    ensure!(
        actual == expected,
        "Scene map phải phủ frame chính xác một lần theo thứ tự"
    );
    ensure!(
        plans
            .iter()
            .all(|p| !p.frame_indices.is_empty() && p.frame_indices.len() <= 16),
        "Scene vượt quá giới hạn 16 frame hoặc rỗng"
    );
    for p in plans {
        ensure!(
            p.frame_indices.windows(2).all(|w| w[1] == w[0] + 1),
            "Không được ghép qua khoảng trống nguồn"
        );
    }
    Ok(())
}

fn validate_boundaries(evidence: &[FrameEvidence], plans: &[ScenePlan]) -> Result<()> {
    for plan in plans {
        ensure!(
            plan.frame_indices.iter().skip(1).all(|id| evidence
                .iter()
                .find(|f| f.frame_index == *id)
                .is_some_and(|f| f.scene_transition.is_empty())),
            "Scene map crossed a source scene break"
        );
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn map_requires_exact_order_once_and_no_gaps() {
        let good = vec![
            ScenePlan {
                frame_indices: vec![4, 5],
                ..Default::default()
            },
            ScenePlan {
                frame_indices: vec![6],
                ..Default::default()
            },
        ];
        assert!(validate_plans(&[4, 5, 6], &good).is_ok());
        assert!(validate_plans(
            &[4, 5, 6],
            &[
                ScenePlan {
                    frame_indices: vec![4, 6],
                    ..Default::default()
                },
                ScenePlan {
                    frame_indices: vec![5],
                    ..Default::default()
                }
            ]
        )
        .is_err());
        assert!(validate_plans(
            &[4, 5, 6],
            &[ScenePlan {
                frame_indices: vec![4, 5, 5, 6],
                ..Default::default()
            }]
        )
        .is_err());
    }
    #[test]
    fn evidence_requires_every_exact_id_and_translated_mandatory_ocr() {
        let ids = [2, 3];
        let facts = ids.map(|frame_index| FrameEvidence {
            frame_index,
            visual_event: "Source observation".into(),
            ..Default::default()
        });
        assert!(validate_evidence(&ids, &facts).is_ok());
        assert!(validate_evidence(&ids, &facts[..1]).is_err());
        let mut bad = facts;
        bad[0].ocr_typed.push(super::super::types::OcrItem {
            text: "你好".into(),
            translated_vi: String::new(),
            kind: "dialogue".into(),
            ..Default::default()
        });
        assert!(validate_evidence(&ids, &bad).is_err());
    }
    #[test]
    fn long_scene_cap_is_enforced() {
        let ids = (0..17).collect::<Vec<_>>();
        assert!(validate_plans(
            &ids,
            &[ScenePlan {
                frame_indices: ids.clone(),
                ..Default::default()
            }]
        )
        .is_err());
    }
    #[test]
    fn rejects_empty_evidence_and_unknown_ocr_types() {
        let empty = FrameEvidence {
            frame_index: 0,
            ..Default::default()
        };
        assert!(validate_evidence(&[0], &[empty.clone()]).is_err());
        let mut fact = empty;
        fact.visual_event = "A person waits".into();
        fact.ocr_typed.push(super::super::types::OcrItem {
            text: "A line".into(),
            kind: "dialouge".into(),
            ..Default::default()
        });
        assert!(validate_evidence(&[0], &[fact]).is_err());
    }

    #[test]
    fn scene_map_cannot_merge_an_explicit_source_break() {
        let evidence = vec![
            FrameEvidence {
                frame_index: 0,
                ..Default::default()
            },
            FrameEvidence {
                frame_index: 1,
                scene_transition: "time_skip".into(),
                ..Default::default()
            },
        ];
        assert!(validate_boundaries(
            &evidence,
            &[ScenePlan {
                frame_indices: vec![0, 1],
                ..Default::default()
            }]
        )
        .is_err());
        assert!(validate_boundaries(
            &evidence,
            &[
                ScenePlan {
                    frame_indices: vec![0],
                    ..Default::default()
                },
                ScenePlan {
                    frame_indices: vec![1],
                    ..Default::default()
                }
            ]
        )
        .is_ok());
    }
}
