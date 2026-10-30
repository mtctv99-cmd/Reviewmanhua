//! QC cuối theo cửa sổ 10 frame: 1 call AI soát lỗi chặn. Frame lỗi được Writer
//! viết lại, gate tất định kiểm lại, rồi QC soát lại; chỉ khi đạt mới ghi kết quả
//! và chuyển sang TTS. Quá 2 vòng sửa mà vẫn lỗi thì dừng run.

use anyhow::{anyhow, Result};
use reqwest::Client;

use std::collections::{HashMap, HashSet};
use std::time::Duration;

use super::ai_call::ChatMessage;
use super::context_pack::{cap_text, cap_text_marked, ContextPack};
use super::json_parse::parse_json_object;
use super::router::{chat_complete_tiered_with_validator, TierTarget};
use super::types::{is_pure_interjection_or_punctuation, FrameEvidence, FrameResult};

/// Cứ đủ 10 frame đã viết thì chạy QC một lần (phần dư cuối run cũng chạy).
pub const QC_EVERY_FRAMES: usize = 10;
/// Số vòng Writer sửa tối đa cho một cửa sổ QC trước khi dừng run.
pub const QC_MAX_REPAIR_ROUNDS: usize = 2;

impl From<&FrameResult> for FrameEvidence {
    fn from(result: &FrameResult) -> Self {
        FrameEvidence {
            frame_index: result.frame_index,
            frame_type: result.scene_purpose.clone(),
            visual_event: result.visual_event.clone(),
            location: result.location.clone(),
            emotion: result.emotion.clone(),
            scene_transition: result.scene_transition.clone(),
            importance: result.importance_score,
            confidence: result.vision_confidence,
            ocr_typed: result.ocr_typed.clone(),
            characters_visible: result.characters_visible.clone(),
            characters: result.characters.clone(),
            speaker_meta: result.speaker_meta.clone(),
            ..Default::default()
        }
    }
}

pub const QC_SYSTEM_PROMPT: &str = r#"Bạn là người soát cuối (QC) cho lời kể video truyện tranh tiếng Việt. Bạn nhận ngữ cảnh bộ truyện (Story Art, Character Bible, tóm tắt, giọng văn, lore, batch), dữ kiện Vision của từng frame và script hiện tại, rồi quyết định ĐẠT hay KHÔNG ĐẠT và chỉ ra frame nào có lỗi chặn.

NGỮ CẢNH: Story Art/Character Bible/tóm tắt/lore là canon để xác định tên, xưng hô, quan hệ và người nói; dùng đúng, không suy rộng. Không dùng ngữ cảnh để thêm sự kiện, hành động, biểu cảm không có trong frame. Khi ngữ cảnh mâu thuẫn evidence của frame, evidence frame thắng.

LỖI CHẶN (passed=false, nêu rõ frame + problems):
1. Thiếu, lặp sai số lần, đảo thứ tự hoặc sửa chữ của dòng thoại trong "DANH SÁCH BẮT BUỘC". Với "narration - phải kể lại ý", đối chiếu nội dung truyện, luật thế giới, quan hệ, nguyên nhân và số liệu; thiếu thông tin mới quan trọng là lỗi chặn dù frame có hình minh họa. Được diễn đạt lại, gộp ý trùng đã kể; không bắt buộc nguyên văn. Không báo lỗi vì lược system, sound_effect hay thán từ cụt nằm ở "OCR THAM KHẢO". Không báo lỗi khác biệt dấu câu cuối quote nếu chữ giữ nguyên.
2. Bịa dữ kiện: thêm hành động, biểu cảm, màu sắc, vật thể, quan hệ, động cơ, thời lượng không có trong visual_event/OCR của chính frame.
3. Sai người nói: người nói KHÔNG RÕ mà câu kể gán tên/hành động của họ ngay sát quote như thể họ nói; biến tên được gọi trong quote thành người nói. Người nói đã xác minh trong Speaker Meta phải khớp đúng người đó. Câu mô tả người NGHE phản ứng rồi trích quote của người khác là hợp lệ, không tính lỗi.
4. Script rỗng hoặc lộ ID kỹ thuật (char_..., entity_..., unknown_speaker).
5. Vượt {max_chars} ký tự lời dẫn viết thêm (quote bắt buộc không tính).

LỖI TƯ VẤN (KHÔNG chặn, passed vẫn true, ghi vào issues): sắc thái từ ngữ chưa hay, nhịp câu chưa mượt, ngữ pháp/đại từ/cách xưng hô (kể cả "gã", "hắn ta"), câu hơi cụt, tone chưa đậm. Tuyệt đối không dùng các lỗi này để đặt passed=false.

Chỉ liệt kê frame có lỗi CHẶN; KHÔNG viết lại lời kể, KHÔNG trả fixed_text.
Trả JSON duy nhất:
{"passed":true|false,"issues":["..."],"frames":[{"frame_index":<int>,"problems":["lỗi cụ thể trong frame"]}]}
Không có lỗi chặn: {"passed":true,"issues":[],"frames":[]}."#;

pub const QC_REPAIR_SYSTEM_PROMPT: &str = r#"Bạn là Writer sửa lỗi cho lời kể video truyện tranh tiếng Việt. Bạn nhận ngữ cảnh bộ truyện, các frame bị QC đánh lỗi, dữ kiện Vision và lỗi cụ thể, rồi viết lại đúng các frame đó.

NGỮ CẢNH: Story Art/Character Bible/tóm tắt/lore/giọng văn là canon để giữ đúng tên, xưng hô, quan hệ và tone. Chỉ evidence (Sự kiện/OCR/Speaker Meta) của chính frame là nguồn sự kiện; không thêm gì từ ngữ cảnh.

QUY TẮC:
1. Chỉ trả các frame được yêu cầu, mỗi frame đúng một lần.
2. Giữ nguyên văn, đủ số lần, đúng thứ tự thoại trong "DANH SÁCH BẮT BUỘC"; đặt trong quote. Với narration, kể lại đầy đủ ý quan trọng theo đúng evidence, không bắt buộc nguyên văn. Không cần chèn system/thán từ cụt nếu không có trong danh sách bắt buộc.
3. Không bịa thêm hành động, biểu cảm, màu sắc, vật thể, quan hệ, động cơ không có trong Sự kiện/OCR của chính frame.
4. Sửa đúng lỗi QC nêu; không đổi frame không có lỗi, không đổi ý ngoài lỗi.
5. Không gán speaker cho người nói KHÔNG RÕ. Không biến tên được gọi trong quote thành người nói. Nếu Speaker Meta đã xác minh người nói, phải giữ đúng người đó.
6. Không dùng ID kỹ thuật (char_..., entity_...), không dùng "gã", không dùng speech verb cho lời dẫn truyện.
7. Lời dẫn viết thêm tối đa {max_chars} ký tự (quote bắt buộc không tính).
8. Trả JSON duy nhất: {"scripts":[{"frame_index":<int>,"text":"..."}]}"#;

#[derive(Debug, Default)]
pub struct QcOutcome {
    pub passed: bool,
    pub issues: Vec<String>,
    /// frame_index -> danh sách lỗi chặn cần Writer viết lại.
    pub failing: Vec<(usize, Vec<String>)>,
}

pub struct QcReviewer {
    client: Client,
    timeout: Duration,
}

impl QcReviewer {
    pub fn new(client: Client, timeout_secs: u64) -> Self {
        Self {
            client,
            timeout: Duration::from_secs(timeout_secs),
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn review(
        &self,
        targets: &[TierTarget],
        tracker: Option<&super::router::TierHealthTracker>,
        results: &[FrameResult],
        pack: &ContextPack,
        prev_script: &str,
        feedback: Option<&str>,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: Option<&str>,
    ) -> Result<QcOutcome> {
        if results.is_empty() {
            return Ok(QcOutcome { passed: true, ..Default::default() });
        }
        let messages = build_messages(results, pack, prev_script, feedback);
        let expected: std::collections::HashSet<usize> = results.iter().map(|r| r.frame_index).collect();
        let (raw, tier) = chat_complete_tiered_with_validator(
            &self.client,
            targets,
            tracker,
            Duration::from_secs(super::router::DEFAULT_TIER_COOLDOWN_SECS),
            &messages,
            None,
            self.timeout.as_secs(),
            Some((results.len() * 400).max(2000).min(8000) as u32),
            |raw| {
                let data = parse_json_object(raw).ok_or_else(|| anyhow!("QC không trả JSON hợp lệ hoặc bị cụt"))?;
                let passed = data.get("passed").and_then(|v| v.as_bool()).ok_or_else(|| anyhow!("QC thiếu trường passed"))?;
                if let Some(frames) = data.get("frames").and_then(|v| v.as_array()) {
                    for item in frames {
                        let index = item.get("frame_index").and_then(|v| v.as_u64()).map(|v| v as usize)
                            .ok_or_else(|| anyhow!("QC frame thiếu frame_index"))?;
                        anyhow::ensure!(expected.contains(&index), "QC trả frame ngoài cửa sổ: {index}");
                        if !passed {
                            let has_problem = item
                                .get("problems")
                                .and_then(|v| v.as_array())
                                .is_some_and(|arr| arr.iter().any(|v| v.as_str().is_some_and(|s| !s.trim().is_empty())))
                                || item.get("fixed_text").and_then(|v| v.as_str()).is_some_and(|s| !s.trim().is_empty());
                            anyhow::ensure!(has_problem, "QC báo lỗi frame {index} nhưng không nêu problems");
                        }
                    }
                }
                Ok(())
            },
            on_fallback,
            correlation_id,
        )
        .await?;
        log::info!(
            "v2.qc.completed correlation_id={} frames={} tier={}",
            correlation_id.unwrap_or("-"),
            results.len(),
            tier
        );
        Ok(parse_outcome(&raw))
    }

    /// Viết lại đúng các frame bị QC đánh lỗi. Trả về map frame_index -> text mới.
    #[allow(clippy::too_many_arguments)]
    pub async fn repair(
        &self,
        targets: &[TierTarget],
        tracker: Option<&super::router::TierHealthTracker>,
        results: &[FrameResult],
        failing: &[(usize, Vec<String>)],
        pack: &ContextPack,
        prev_script: &str,
        max_chars: usize,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: Option<&str>,
    ) -> Result<HashMap<usize, String>> {
        let flagged: Vec<(&FrameResult, &[String])> = results
            .iter()
            .filter_map(|result| {
                failing
                    .iter()
                    .find(|(index, _)| *index == result.frame_index)
                    .map(|(_, problems)| (result, problems.as_slice()))
            })
            .collect();
        if flagged.is_empty() {
            return Ok(HashMap::new());
        }
        let messages = build_repair_messages(&flagged, pack, prev_script, max_chars);
        let (raw, tier) = chat_complete_tiered_with_validator(
            &self.client,
            targets,
            tracker,
            Duration::from_secs(super::router::DEFAULT_TIER_COOLDOWN_SECS),
            &messages,
            None,
            self.timeout.as_secs(),
            Some((flagged.len() * 900).max(2500).min(10000) as u32),
            |raw| parse_repair_output(raw, &flagged).map(|_| ()),
            on_fallback,
            correlation_id,
        )
        .await?;

        let mut scripts = parse_repair_output(&raw, &flagged)?;
        for text in scripts.values_mut() {
            *text = super::narrator::replace_aliases_everywhere(text, &pack.name_aliases);
        }
        log::info!(
            "v2.qc.repair correlation_id={} frames={} tier={}",
            correlation_id.unwrap_or("-"),
            scripts.len(),
            tier
        );
        Ok(scripts)
    }
}

fn push_frame_evidence(user: &mut String, result: &FrameResult) {
    let ev = FrameEvidence::from(result);
    user.push_str(&format!("--- FRAME {} ---\n", result.frame_index));
    if !ev.frame_type.trim().is_empty() {
        user.push_str(&format!("Loại cảnh: {}\n", ev.frame_type));
    }
    if !ev.visual_event.is_empty() {
        user.push_str(&format!("Sự kiện: {}\n", ev.visual_event));
    }
    if !ev.location.is_empty() {
        user.push_str(&format!("Bối cảnh: {}\n", ev.location));
    }
    if !ev.emotion.is_empty() {
        user.push_str(&format!("Cảm xúc: {}\n", ev.emotion));
    }
    if !ev.characters_visible.is_empty() {
        user.push_str(&format!("Nhân vật thấy trong khung: {}\n", ev.characters_visible.join(", ")));
    }
    let required = ev.must_include_lines();
    user.push_str("DANH SÁCH BẮT BUỘC (chỉ kiểm các dòng này):\n");
    if required.is_empty() {
        user.push_str("  (không có)\n");
    } else {
        for line in &required {
            let speaker = if line.speaker.trim().is_empty() {
                String::new()
            } else {
                format!(" ({})", line.speaker.trim())
            };
            user.push_str(&format!("- [{}]{}: \"{}\"\n", line.kind, speaker, line.text));
        }
    }
    {
        for item in ev.ocr_typed.iter().filter(|o| o.kind == "narration") {
            let text = item.preferred_text().trim();
            if text.is_empty() {
                continue;
            }
            user.push_str(&format!(
                "- [narration - phải kể lại ý, không cần nguyên văn]: \"{text}\"\n"
            ));
        }
    }
    user.push_str("OCR THAM KHẢO (KHÔNG bắt buộc, không báo lỗi thiếu/sửa):\n");
    for item in &ev.ocr_typed {
        if item.kind == "irrelevant" || item.kind == "sound_effect" {
            continue;
        }
        let text = item.preferred_text().trim();
        if text.is_empty() {
            continue;
        }
        let optional_interjection =
            item.is_must_include() && is_pure_interjection_or_punctuation(&super::types::canonical_ocr_quote(text));
        if item.is_must_include() && !optional_interjection {
            continue;
        }
        if item.kind == "narration" {
            continue;
        }
        let raw_speaker = item.speaker_id.trim();
        let speaker = if raw_speaker.is_empty()
            || (super::speaker_lock::is_identity_label(raw_speaker)
                && !super::speaker_lock::is_generic_handle(raw_speaker))
        {
            "KHÔNG RÕ"
        } else {
            raw_speaker
        };
        let tag = if optional_interjection { "thán từ, không bắt buộc" } else { item.kind.as_str() };
        user.push_str(&format!("- OCR [{}] ({}): \"{}\"\n", tag, speaker, text));
    }
    for note in &ev.speaker_meta {
        if note.name.trim().is_empty() {
            continue;
        }
        let name = note.name.trim();
        let name = if super::speaker_lock::is_identity_label(name)
            && !super::speaker_lock::is_generic_handle(name)
        {
            "KHÔNG RÕ"
        } else {
            name
        };
        user.push_str(&format!(
            "Speaker Meta OCR[#{}]: {} ({})\n",
            note.index,
            name,
            if note.status.trim().is_empty() { "chưa rõ" } else { note.status.trim() }
        ));
    }
}

fn push_pack_context(user: &mut String, pack: &ContextPack) {
    if !pack.live_memory.trim().is_empty() {
        let memory = cap_text_marked(&pack.live_memory, 8000);
        user.push_str(&format!("=== STORY ART ĐANG HOẠT ĐỘNG (canon) ===\n{memory}\n\n"));
    }
    let summary = pack.render_story_summary();
    if !summary.is_empty() {
        user.push_str(&format!("=== TÓM TẮT TRUYỆN ===\n{}\n\n", cap_text_marked(&summary, 1200)));
    }
    let tone_style = pack.render_tone_style();
    if !tone_style.is_empty() {
        user.push_str(&format!("=== GIỌNG VĂN BỘ TRUYỆN ===\n{tone_style}\n\n"));
    }
    let world = pack.render_world_notes();
    if !world.is_empty() {
        user.push_str(&format!("=== THẾ GIỚI QUAN ===\n{}\n\n", cap_text_marked(&world, 800)));
    }
    let lore = pack.render_lore();
    if !lore.is_empty() {
        user.push_str(&format!("=== LORE BỔ SUNG ===\n{}\n\n", cap_text_marked(&lore, 1500)));
    }
    let bible = pack.render_bible();
    if !bible.trim().is_empty() {
        user.push_str(&format!("=== CHARACTER BIBLE (quy tắc tên/xưng hô) ===\n{}\n\n", cap_text_marked(&bible, 2000)));
    }
    let aliases = pack.render_name_aliases();
    if !aliases.is_empty() {
        user.push_str(&format!("=== ALIAS TÊN RIÊNG ĐÃ XÁC NHẬN (khớp chính xác) ===\n{aliases}\n\n"));
    }
    let history = pack.render_summary_tail_marked(1500);
    if !history.is_empty() {
        user.push_str(&format!("=== DIỄN BIẾN TRƯỚC ĐÓ ===\n{history}\n\n"));
    }
    let scene_brief = pack.render_scene_brief();
    if !scene_brief.is_empty() {
        user.push_str(&format!("=== TÓM TẮT BATCH (Analyst; nối mạch, không phải evidence mới) ===\n{scene_brief}\n\n"));
    }
}

fn build_messages(
    results: &[FrameResult],
    pack: &ContextPack,
    prev_script: &str,
    feedback: Option<&str>,
) -> Vec<ChatMessage> {
    let mut user = String::new();
    push_pack_context(&mut user, pack);
    if !prev_script.trim().is_empty() {
        user.push_str(&format!("=== CÂU KỂ NGAY TRƯỚC CỬA SỔ (chỉ để nối mạch) ===\n{}\n\n", cap_text(prev_script, 400)));
    }
    if let Some(feedback) = feedback.filter(|f| !f.trim().is_empty()) {
        user.push_str(&format!("=== BẢN SỬA TRƯỚC CHƯA ĐẠT ===\n{}\n\n", cap_text(feedback, 400)));
    }
    user.push_str("=== CỬA SỔ CẦN SOÁT ===\n");
    for result in results {
        push_frame_evidence(&mut user, result);
        user.push_str(&format!("SCRIPT HIỆN TẠI: \"{}\"\n", result.narration_text));
    }
    user.push_str("\nTrả JSON đúng mẫu. Chỉ sửa frame vi phạm.");
    vec![
        ChatMessage::system(
            QC_SYSTEM_PROMPT.replace("{max_chars}", &pack.max_script_chars.to_string()),
        ),
        ChatMessage::user_text(user),
    ]
}

fn build_repair_messages(
    flagged: &[(&FrameResult, &[String])],
    pack: &ContextPack,
    prev_script: &str,
    max_chars: usize,
) -> Vec<ChatMessage> {
    let mut user = String::new();
    push_pack_context(&mut user, pack);
    if !prev_script.trim().is_empty() {
        user.push_str(&format!("=== CÂU KỂ NGAY TRƯỚC (chỉ để nối mạch) ===\n{}\n\n", cap_text(prev_script, 400)));
    }
    user.push_str("=== FRAME CẦN SỬA ===\n");
    for (result, problems) in flagged {
        push_frame_evidence(&mut user, result);
        user.push_str(&format!("SCRIPT HIỆN TẠI: \"{}\"\n", result.narration_text));
        user.push_str(&format!("LỖI QC: {}\n", problems.join("; ")));
    }
    user.push_str("\nChỉ trả JSON scripts cho đúng các frame trên.");
    vec![
        ChatMessage::system(QC_REPAIR_SYSTEM_PROMPT.replace("{max_chars}", &max_chars.to_string())),
        ChatMessage::user_text(user),
    ]
}

fn parse_repair_output(
    raw: &str,
    flagged: &[(&FrameResult, &[String])],
) -> Result<HashMap<usize, String>> {
    let scripts = super::narrator::parse_scripts(raw);
    anyhow::ensure!(!scripts.is_empty(), "Writer sửa QC không trả scripts");
    let expected: HashSet<usize> = flagged.iter().map(|(result, _)| result.frame_index).collect();
    for (result, _) in flagged {
        anyhow::ensure!(
            scripts.contains_key(&result.frame_index),
            "Writer sửa QC thiếu frame {}",
            result.frame_index
        );
    }
    for (index, text) in &scripts {
        anyhow::ensure!(expected.contains(index), "Writer sửa QC trả frame ngoài danh sách: {index}");
        anyhow::ensure!(!text.trim().is_empty(), "Writer sửa QC trả text rỗng ở frame {index}");
        let (result, _) = flagged
            .iter()
            .find(|(result, _)| result.frame_index == *index)
            .expect("frame đã lọc theo expected");
        anyhow::ensure!(
            super::gate::validate_ocr_sequence(text, &FrameEvidence::from(*result)),
            "Writer sửa QC làm mất hoặc đổi thứ tự thoại bắt buộc ở frame {index}"
        );
    }
    Ok(scripts
        .into_iter()
        .filter(|(index, text)| expected.contains(index) && !text.trim().is_empty())
        .collect())
}

fn parse_outcome(raw: &str) -> QcOutcome {
    let Some(data) = parse_json_object(raw) else {
        return QcOutcome { passed: false, issues: vec!["QC trả JSON hỏng".into()], failing: Vec::new() };
    };
    let passed = data.get("passed").and_then(|v| v.as_bool()).unwrap_or(false);
    let issues = data
        .get("issues")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(|v| v.as_str()).map(str::to_string).collect())
        .unwrap_or_default();
    let mut failing = Vec::new();
    if !passed {
        for item in data.get("frames").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
            let Some(index) = item.get("frame_index").and_then(|v| v.as_u64()).map(|v| v as usize) else { continue; };
            let mut problems: Vec<String> = item
                .get("problems")
                .and_then(|v| v.as_array())
                .map(|arr| arr.iter().filter_map(|v| v.as_str()).map(str::to_string).collect())
                .unwrap_or_default();
            if problems.is_empty() {
                if let Some(text) = item.get("fixed_text").and_then(|v| v.as_str()) {
                    problems.push(format!("cần viết lại: {}", text.trim()));
                }
            }
            if !problems.is_empty() {
                failing.push((index, problems));
            }
        }
    }
    QcOutcome { passed, issues, failing }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::ai_call::MessageContent;
    use crate::narration_v2::types::{OcrItem, SpeakerNote};

    fn flagged_frame() -> FrameResult {
        FrameResult {
            frame_index: 7,
            narration_text: "Cũ".into(),
            ocr_typed: vec![
                OcrItem { text: "Đi thôi".into(), kind: "dialogue".into(), speaker_id: String::new(), translated_vi: String::new(), bbox_2d: None },
                OcrItem { text: "Đợi đã".into(), kind: "dialogue".into(), speaker_id: String::new(), translated_vi: String::new(), bbox_2d: None },
            ],
            ..Default::default()
        }
    }

    #[test]
    fn qc_checks_caption_meaning_even_when_visual_event_exists() {
        let mut frame = flagged_frame();
        frame.visual_event = "Chiến binh tấn công".into();
        frame.ocr_typed.push(OcrItem {
            text: "击杀怪物获得经验".into(), translated_vi: "Tiêu diệt quái vật để nhận kinh nghiệm".into(),
            kind: "narration".into(), speaker_id: String::new(), bbox_2d: None,
        });
        let mut rendered = String::new();
        push_frame_evidence(&mut rendered, &frame);
        assert!(rendered.contains("[narration - phải kể lại ý, không cần nguyên văn]"));
        assert!(rendered.contains("Tiêu diệt quái vật để nhận kinh nghiệm"));
    }

    #[test]
    fn repair_output_keeps_required_dialogue_order() {
        let frame = flagged_frame();
        let problems = vec!["sai người nói".to_string()];
        let flagged = vec![(&frame, problems.as_slice())];
        let scripts = parse_repair_output(
            r#"{"scripts":[{"frame_index":7,"text":"Hắn gọi: \"Đi thôi\", rồi cảnh báo: \"Đợi đã\"."}]}"#,
            &flagged,
        )
        .unwrap();
        assert_eq!(scripts.get(&7).map(String::as_str), Some("Hắn gọi: \"Đi thôi\", rồi cảnh báo: \"Đợi đã\"."));
    }

    #[test]
    fn repair_output_rejects_altered_or_missing_dialogue() {
        let frame = flagged_frame();
        let problems = vec!["sai người nói".to_string()];
        let flagged = vec![(&frame, problems.as_slice())];
        assert!(parse_repair_output(
            r#"{"scripts":[{"frame_index":7,"text":"\"Đợi đã\" rồi \"Đi thôi\"."}]}"#,
            &flagged,
        )
        .is_err());
        assert!(parse_repair_output(
            r#"{"scripts":[{"frame_index":7,"text":"Hắn gọi: \"Đi thôi\"."}]}"#,
            &flagged,
        )
        .is_err());
    }

    #[test]
    fn repair_output_rejects_frames_outside_window() {
        let frame = flagged_frame();
        let problems = vec!["sai người nói".to_string()];
        let flagged = vec![(&frame, problems.as_slice())];
        assert!(parse_repair_output(
            r#"{"scripts":[{"frame_index":9,"text":"Hắn bước vào."}]}"#,
            &flagged,
        )
        .is_err());
    }

    #[test]
    fn qc_and_repair_prompts_carry_story_context_and_speaker_meta() {
        let pack = ContextPack {
            live_memory: "Sở Lão Ma là ma đầu bị truy sát.".into(),
            story_summary: "Truyện kiếm hiệp.".into(),
            tone: "cổ trang".into(),
            style_guide: "câu ngắn".into(),
            world_notes: "Thánh Địa ở phía bắc.".into(),
            lore_digest: "Bí cảnh mở mỗi trăm năm.".into(),
            bible_digest: "- Nhân vật: Sở Lão Ma".into(),
            name_aliases: vec![("Sở Lão Ma".into(), "Sở Lão Ma".into())],
            summary_text: "F6: hắn xuất hiện.".into(),
            scene_brief: "Đối chất dưới đêm.".into(),
            ..Default::default()
        };
        let frame = FrameResult {
            frame_index: 7,
            narration_text: "Hắn hỏi.".into(),
            speaker_meta: vec![SpeakerNote {
                index: 0,
                name: "Sở Lão Ma".into(),
                status: "confirmed".into(),
                ..Default::default()
            }],
            ..Default::default()
        };

        let messages = build_messages(std::slice::from_ref(&frame), &pack, "Câu trước.", None);
        let MessageContent::Text(user) = &messages[1].content else { panic!("user text") };
        for needle in ["Sở Lão Ma là ma đầu", "Giọng văn", "Thánh Địa", "Bí cảnh", "Câu trước", "Speaker Meta OCR[#0]: Sở Lão Ma (confirmed)"] {
            assert!(user.contains(needle), "thiếu ngữ cảnh: {needle}\n{user}");
        }

        let problems = vec!["sai người nói".to_string()];
        let flagged = vec![(&frame, problems.as_slice())];
        let repair = build_repair_messages(&flagged, &pack, "Câu trước.", 180);
        let MessageContent::Text(repair_user) = &repair[1].content else { panic!("user text") };
        for needle in ["Sở Lão Ma là ma đầu", "Giọng văn", "Thánh Địa", "Speaker Meta OCR[#0]", "sai người nói"] {
            assert!(repair_user.contains(needle), "thiếu ngữ cảnh sửa: {needle}\n{repair_user}");
        }
    }

    #[test]
    fn parse_failing_frames_with_problems() {
        let outcome = parse_outcome(r#"{"passed":false,"issues":["sai người nói"],"frames":[{"frame_index":4,"problems":["quote bị gán cho người nghe"]}]}"#);
        assert!(!outcome.passed);
        assert_eq!(outcome.failing.len(), 1);
        assert_eq!(outcome.failing[0].0, 4);
        assert!(outcome.failing[0].1[0].contains("người nghe"));
    }

    #[test]
    fn qc_payload_without_passed_is_rejected() {
        assert!(!parse_outcome("{\"frames\":[]}").passed);
    }
}
