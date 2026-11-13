//! Writer cho luồng beat: model chỉ viết prose ngắn và chọn index quote,
//! renderer tất định (`beats::render`) chèn nguyên văn OCR.

use serde_json::Value;

use crate::narration_v2::beats::FrameBeats;
use crate::narration_v2::context_pack::cap_text;
use crate::narration_v2::json_parse::parse_json_object;
use crate::narration_v2::speaker_lock;
use crate::narration_v2::types::{OcrItem, SpeakerNote};

/// Giới hạn ngữ cảnh trong user prompt.
const SUMMARY_CAP: usize = 800;
const BIBLE_CAP: usize = 1500;

pub const SYSTEM_PROMPT: &str = r#"Bạn là người kể chuyện video truyện tranh; viết lời kể để TTS đọc, tự nhiên, liền mạch như recap.
- Bạn KHÔNG được chép lại lời thoại. Mỗi câu thoại/hộp dẫn được tham chiếu bằng index; hệ thống tự chèn nguyên văn.
- Output JSON thuần: {"frames":[{"frame_index":N,"beats":[...]}]}. Beat prose: {"k":"p","t":"..."}; beat quote: {"k":"q","i":<index>,"cue":"..."}.
- Mỗi frame phải dùng ĐÚNG MỘT LẦN mọi index có kind dialogue/inner_thought/narration/system, theo thứ tự index tăng dần. narration/system đặt "cue":"".
- Prose: 0–2 beat mỗi frame, mỗi beat ≤ 45 ký tự, chỉ tả hành động/không khí MỚI so với frame trước; nếu không có gì mới thì bỏ prose và chỉ đặt quote.
- Cấm trong prose: dấu ngoặc kép, chữ số, "cận cảnh/khung hình/góc máy/bức ảnh", màu da-màu tóc-trang phục, "nhân vật thứ nhất/người đối diện/người ta".
- Cue chỉ 1–3 từ, mở đầu bằng một trong: nói, hỏi, đáp, lên tiếng, quát, hô, gọi, thầm nghĩ, thầm nhủ, cười, khẽ nói, trầm giọng. Cấm tên riêng và ngoại hình trong cue.
- Chỉ gọi tên nhân vật khi frame ghi [XÁC NHẬN]; nếu ghi [CHƯA RÕ] thì viết prose trung tính, không đoán, và ĐỂ "cue":"" (không viết "hỏi:"/"đáp:" trơ).
- Prose phải là câu hoàn chỉnh, có chủ ngữ hoặc nối rõ với câu trước; không viết cụm cụt kiểu "Đám người trên trời vẫn.".
- Không tham chiếu index mà nội dung chỉ là dấu câu, thán từ rời hay tiếng động.
- Tổng ký tự (không tính khoảng trắng) mỗi frame ≤ {max_chars}; ưu tiên cắt prose, không bao giờ bỏ quote index.
- Nối mạch với các lời kể gần nhất, không mở đầu lại bằng "Nhìn/Thấy/Trong khi/Giữa"."#;

pub fn system_prompt(max_chars: usize) -> String {
    SYSTEM_PROMPT.replace("{max_chars}", &max_chars.to_string())
}

pub struct WriterFrame<'a> {
    pub index: usize,
    pub visual_event: &'a str,
    pub location: &'a str,
    pub emotion: &'a str,
    pub ocr: &'a [OcrItem],
    pub speaker_meta: &'a [SpeakerNote],
}

fn or_dash(text: &str) -> &str {
    let t = text.trim();
    if t.is_empty() {
        "—"
    } else {
        t
    }
}

/// Nhãn người nói in trong prompt. `None` = mục không phải thoại.
pub fn speaker_label(ocr: &OcrItem, index: usize, meta: &[SpeakerNote]) -> Option<String> {
    if !matches!(ocr.kind.as_str(), "dialogue" | "inner_thought") {
        return None;
    }
    if let Some(note) = meta.iter().find(|n| n.index == index) {
        let name = note.name.trim();
        // Chỉ status "confirmed" mới được nêu tên; mọi trạng thái khác = không rõ.
        return Some(if note.status.trim().eq_ignore_ascii_case("confirmed") && !name.is_empty() {
            format!("{name} [XÁC NHẬN]")
        } else {
            "[CHƯA RÕ]".to_string()
        });
    }
    let sid = ocr.speaker_id.trim();
    // Không có speaker_meta: chỉ tin speaker_id khi không phải ID thô / tên ngoại hình.
    // Renderer (`beats::speaker_for`) cũng dùng đúng tập kiểm tra này nên nhãn khớp output.
    if !sid.is_empty()
        && !speaker_lock::is_unknown(sid)
        && !speaker_lock::looks_like_raw_id(sid)
        && !speaker_lock::is_appearance_name(sid)
    {
        Some(format!("{sid} [XÁC NHẬN]"))
    } else {
        Some("[CHƯA RÕ]".to_string())
    }
}

pub fn build_user_prompt(
    frames: &[WriterFrame<'_>],
    story_summary: &str,
    bible: &str,
    recent: &[String],
) -> String {
    let mut out = String::new();
    out.push_str(&format!(
        "TÓM TẮT TRUYỆN: {}\n",
        or_dash(&cap_text(story_summary, SUMMARY_CAP))
    ));
    out.push_str(&format!(
        "CHARACTER BIBLE: {}\n",
        or_dash(&cap_text(bible, BIBLE_CAP))
    ));
    out.push_str("LỜI KỂ 4 FRAME GẦN NHẤT:\n");
    if recent.is_empty() {
        out.push_str("(chưa có)\n");
    } else {
        for text in recent {
            out.push_str(&format!("- {}\n", text.split_whitespace().collect::<Vec<_>>().join(" ")));
        }
    }

    for frame in frames {
        out.push_str(&format!(
            "\n### FRAME {}\nBối cảnh: {} | Cảm xúc: {}\nHành động: {}\nOCR:\n",
            frame.index,
            or_dash(frame.location),
            or_dash(frame.emotion),
            or_dash(frame.visual_event)
        ));
        if frame.ocr.is_empty() {
            out.push_str(" (không có)\n");
            continue;
        }
        for (i, item) in frame.ocr.iter().enumerate() {
            let speaker = speaker_label(item, i, frame.speaker_meta)
                .map(|label| format!("người nói: {label}"))
                .unwrap_or_else(|| "—".to_string());
            out.push_str(&format!(
                " [{}] {} | {} | {}\n",
                i,
                item.kind,
                speaker,
                item.preferred_text().trim()
            ));
        }
    }
    out
}

/// Nhận `{"frames":[…]}` hoặc `[…]`; frame hỏng bị bỏ, không làm fail cả batch.
pub fn parse_response(text: &str) -> Vec<FrameBeats> {
    let Some(value) = parse_json_object(text) else {
        return Vec::new();
    };
    let items = match &value {
        Value::Object(_) => value
            .get("frames")
            .and_then(|f| f.as_array())
            .cloned()
            .unwrap_or_default(),
        Value::Array(items) => items.clone(),
        _ => Vec::new(),
    };
    items
        .into_iter()
        .filter_map(|item| serde_json::from_value::<FrameBeats>(item).ok())
        .filter(|fb| !fb.beats.is_empty())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::beats::Beat;

    fn item(text: &str, kind: &str, speaker: &str) -> OcrItem {
        OcrItem {
            text: text.to_string(),
            kind: kind.to_string(),
            speaker_id: speaker.to_string(),
            ..Default::default()
        }
    }

    #[test]
    fn parses_wrapped_and_bare_arrays_skipping_bad_frames() {
        let wrapped = r#"{"frames":[{"frame_index":1,"beats":[{"k":"p","t":"Mưa."}]},{"frame_index":2,"beats":[]},{"frame_index":3}]}"#;
        let out = parse_response(wrapped);
        assert_eq!(out.len(), 1, "frame rỗng/hỏng phải bị bỏ: {out:?}");
        assert_eq!(out[0].frame_index, 1);

        let bare = r#"[{"frame_index":7,"beats":[{"k":"q","i":0,"cue":"nói"}]}]"#;
        let out = parse_response(bare);
        assert_eq!(out[0].beats, vec![Beat::Quote { i: 0, cue: "nói".into() }]);
    }

    #[test]
    fn speaker_label_respects_lock_status() {
        let confirmed = vec![SpeakerNote { index: 0, name: "Cố Trường Ca".into(), status: "confirmed".into(), ..Default::default() }];
        let unclear = vec![SpeakerNote { index: 0, name: "Ai đó".into(), status: "probable".into(), ..Default::default() }];
        assert_eq!(
            speaker_label(&item("Đi.", "dialogue", ""), 0, &confirmed).unwrap(),
            "Cố Trường Ca [XÁC NHẬN]"
        );
        assert_eq!(
            speaker_label(&item("Đi.", "dialogue", ""), 0, &unclear).unwrap(),
            "[CHƯA RÕ]"
        );
        assert_eq!(
            speaker_label(&item("Đi.", "dialogue", "char_abc"), 0, &[]).unwrap(),
            "[CHƯA RÕ]"
        );
        assert!(speaker_label(&item("Ba năm sau.", "narration", ""), 0, &[]).is_none());
    }

    #[test]
    fn prompt_caps_context_and_lists_ocr_with_index() {
        let long_summary = "x".repeat(2000);
        let ocr = vec![item("Ngươi đứng lại!", "dialogue", ""), item("Ba năm sau.", "narration", "")];
        let meta = vec![SpeakerNote { index: 0, name: "Quân".into(), status: "confirmed".into(), ..Default::default() }];
        let frames = vec![WriterFrame { index: 5, visual_event: "Hai người đối mặt", location: "Sơn cốc", emotion: "căng", ocr: &ocr, speaker_meta: &meta }];
        let prompt = build_user_prompt(&frames, &long_summary, "", &["Kể trước đó.".to_string()]);
        assert!(!prompt.contains(&long_summary), "tóm tắt phải bị cap");
        assert!(prompt.contains("### FRAME 5"));
        assert!(prompt.contains(" [0] dialogue | người nói: Quân [XÁC NHẬN] | Ngươi đứng lại!"));
        assert!(prompt.contains(" [1] narration | — | Ba năm sau."));
        assert!(prompt.contains("- Kể trước đó."));
    }
}
