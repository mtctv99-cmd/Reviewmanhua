//! Writer cho luồng beat: model chỉ viết prose ngắn và chọn index quote,
//! renderer tất định (`beats::render`) chèn nguyên văn OCR.

use serde_json::Value;

use crate::narration_v2::beats::FrameBeats;
use crate::narration_v2::context_pack::{cap_text, cap_text_marked};
use crate::narration_v2::json_parse::parse_json_object;
use crate::narration_v2::speaker_lock;
use crate::narration_v2::types::{OcrItem, SpeakerNote};

/// Giới hạn ngữ cảnh trong user prompt. Chất lượng ưu tiên hơn token: giữ đủ
/// bible/tóm tắt như đường tune cũ.
const SUMMARY_CAP: usize = 4000;
const BIBLE_CAP: usize = 8000;
const TONE_CAP: usize = 1200;
const LORE_CAP: usize = 2400;
// Canon thực tế ~14k; cắt xuống 6k làm mất toàn bộ trạng thái cảnh,
// tri thức có nguồn, tóm tắt chương và diễn biến gần nhất.
const STORY_ART_CAP: usize = 16000;
const ROLLING_CAP: usize = 1600;

/// Ngữ cảnh truyện truyền vào prompt. Field rỗng thì bỏ khối.
#[derive(Debug, Clone, Default)]
pub struct StoryContext {
    pub summary: String,
    pub bible: String,
    pub tone_style: String,
    pub lore: String,
    /// Story Art canon (facts/threads/glossary) tại vị trí frame hiện tại.
    pub story_art: String,
    /// Tóm tắt tích luỹ diễn biến của run hiện tại (do model tóm tắt nhanh cập nhật).
    pub rolling: String,
}

pub const SYSTEM_PROMPT: &str = r#"Bạn là người kể chuyện video truyện tranh; viết lời kể để TTS đọc, tự nhiên, liền mạch như recap.
- Bạn KHÔNG được chép lại lời thoại. Mỗi câu thoại/hộp dẫn được tham chiếu bằng index; hệ thống tự chèn nguyên văn.
- Output JSON thuần: {"frames":[{"frame_index":N,"beats":[...]}]}. Beat prose: {"k":"p","t":"..."}; beat quote: {"k":"q","i":<index>,"cue":"..."}.
- Mỗi frame phải dùng ĐÚNG MỘT LẦN mọi index có kind dialogue/inner_thought/narration/system, theo thứ tự index tăng dần. narration/system đặt "cue":"".
- Prose: 0–2 beat mỗi frame, mỗi beat ≤ 45 ký tự, chỉ tả hành động/không khí MỚI so với frame trước; nếu không có gì mới thì bỏ prose và chỉ đặt quote.
- Cấm câu dẫn chung chung kiểu "đứng trò chuyện", "nói chuyện với nhau", "đứng im", "im lặng" — không có hành động mới thì đừng viết prose.
- Frame có thoại của NHIỀU người: mỗi câu thoại phải có cue nêu người nói (tên khi [XÁC NHẬN], hoặc hắn/nàng/ông lão/cô gái theo evidence); chỉ để "cue":"" khi vẫn là người vừa nói.
- Cấm trong prose: dấu ngoặc kép, chữ số, "cận cảnh/khung hình/góc máy/bức ảnh", "nhân vật thứ nhất/người đối diện/người ta". Cấm tả ngoại hình/trang phục (tóc, áo, váy, màu da, màu mắt) dù nhân vật có tên hay chưa.
- Cue chỉ 1–3 từ, mở đầu bằng một trong: nói, hỏi, đáp, lên tiếng, quát, hô, gọi, thầm nghĩ, thầm nhủ, cười, khẽ nói, trầm giọng. Cấm tên riêng và ngoại hình trong cue.
- Thứ tự gọi tên: (1) tên canon khi frame ghi [XÁC NHẬN]; (2) vai/mô tả ngắn khi chưa có tên: thanh niên, cô gái, ông lão, bà lão, người đàn ông, kẻ lạ; (3) đại từ khi người đó đã được giới thiệu trong cùng đoạn: hắn, nàng, ông ta, cô ta, y.
- Khi chưa rõ danh tính: gọi bằng vai chung hợp ngữ cảnh để người nghe tự hình dung — thanh niên, cô gái, ông lão, bà lão, người đàn ông, kẻ lạ — rồi các câu sau dùng đại từ (hắn/nàng/ông ta/cô ta/y). TUYỆT ĐỐI không mô tả tóc/áo/váy/màu sắc để phân biệt ("cô gái tóc vàng", "thanh niên áo đen"): người nghe không thấy ảnh nên chi tiết đó làm lệch hình dung.
- Prose phải là câu hoàn chỉnh, có chủ ngữ hoặc nối rõ với câu trước; không viết cụm cụt kiểu "Đám người trên trời vẫn.".
- Mỗi frame chọn MỘT trọng tâm: thay đổi, phản ứng, quote, hoặc tiếp diễn. Không ép đủ action + reaction + quote; quote đã đủ nghĩa thì không thêm lời dẫn.
- CẤM dùng "gã", "kẻ đó", "tên đó", "người đó" làm nhãn chủ thể. Khi đã giới thiệu một người, các câu sau dùng đại từ (hắn/nàng/ông ta/cô ta/y) chứ không lặp lại tên hoặc mô tả dài.
- Không bịa số, thời gian, địa danh, quan hệ, động cơ. Không đổi thoại thành suy nghĩ hoặc ngược lại.
- Hộp dẫn (narration) phải giữ thông tin mới; không tóm tắt làm mất ý.
- Không tham chiếu index mà nội dung chỉ là dấu câu, thán từ rời hay tiếng động.
- {max_chars} là TRẦN KỸ THUẬT, không phải mục tiêu. Chất lượng quan trọng hơn độ dài: thà giữ một câu kể rõ nghĩa còn hơn nhồi nhiều câu ngắn vô nghĩa. Không bao giờ bỏ quote index.
- Lời kể là MỘT MẠCH liên tục cho TTS đọc nối các frame, không phải từng đoạn rời. Frame này phải nối tiếp câu kể ngay trước: cùng người thì dùng đại từ hoặc lược chủ ngữ; đổi cảnh/người thì mở bằng hành động mới, không mở lại đúng chủ thể vừa dùng. Có thể dùng từ nối ngắn đúng diễn biến ("Nói xong", "Nghe vậy", "Thấy vậy", "Chưa dứt lời") nhưng không bịa hành động.
- Không mở đầu lại bằng "Nhìn/Thấy/Trong khi/Giữa", không lặp cùng một chủ thể ở hai câu liền nhau. Không dùng cùng một từ nối ("Nghe vậy", "Nói xong", "Thấy vậy") quá một lần trong 8 frame gần nhất. Nếu frame này vẫn là CÙNG người đó thì viết tiếp bằng đại từ thay vì mở lại "Cô gái…/Ông lão…"; nếu là cảnh/người khác thì cứ tả bình thường, không được bỏ prose."#;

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

/// Khối tĩnh: giống nhau từng byte giữa các batch để provider cache tiền tố.
pub fn build_static_prompt(ctx: &StoryContext) -> String {
    let mut out = String::new();
    if !ctx.tone_style.trim().is_empty() {
        out.push_str(&format!(
            "GIỌNG VĂN BỘ TRUYỆN: {}
",
            cap_text(&ctx.tone_style, TONE_CAP)
        ));
    }
    if !ctx.lore.trim().is_empty() {
        out.push_str(&format!("LORE: {}
", cap_text(&ctx.lore, LORE_CAP)));
    }
    out.push_str(&format!(
        "TÓM TẮT TRUYỆN: {}
",
        or_dash(&cap_text(&ctx.summary, SUMMARY_CAP))
    ));
    out.push_str(&format!(
        "CHARACTER BIBLE: {}
",
        or_dash(&cap_text(&ctx.bible, BIBLE_CAP))
    ));
    out
}

/// Hash khối tĩnh để phát hiện resume với cấu hình/prompt khác.
pub fn static_blocks_hash(static_prompt: &str) -> String {
    let mut hash: u64 = 0xcbf29ce484222325;
    for byte in static_prompt.as_bytes() {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x100000001b3);
    }
    format!("{hash:016x}")
}

/// Khối động: canon tại batch, recap tích luỹ, 8 lời kể gần, rồi các frame.
pub fn build_dynamic_prompt(
    frames: &[WriterFrame<'_>],
    story_art: &str,
    rolling: &str,
    recent: &[String],
) -> String {
    let mut out = String::new();
    if !story_art.trim().is_empty() {
        out.push_str(&format!(
            "STORY ART (canon đã chốt; dùng để gọi đúng tên/quan hệ, nhưng hành động trong frame hiện tại thắng nếu khác):
{}
",
            cap_text_marked(story_art, STORY_ART_CAP)
        ));
    }
    if !rolling.trim().is_empty() {
        out.push_str(&format!(
            "DIỄN BIẾN ĐÃ KỂ (tóm tắt tích luỹ của run này, không phải lời kể mới):
{}
",
            cap_text_marked(rolling, ROLLING_CAP)
        ));
    }
    if let Some(last) = recent.last().filter(|t| !t.trim().is_empty()) {
        out.push_str(&format!(
            "CÂU KỂ NGAY TRƯỚC (phải nối tiếp, không mở lại đúng chủ thể này):
- {}
",
            last.split_whitespace().collect::<Vec<_>>().join(" ")
        ));
    }
    out.push_str("LỜI KỂ 8 FRAME GẦN NHẤT:
");
    if recent.is_empty() {
        out.push_str("(chưa có)
");
    } else {
        for text in recent {
            out.push_str(&format!("- {}
", text.split_whitespace().collect::<Vec<_>>().join(" ")));
        }
    }

    for frame in frames {
        out.push_str(&format!(
            "
### FRAME {}
Bối cảnh: {} | Cảm xúc: {}
Hành động: {}
OCR:
",
            frame.index,
            or_dash(frame.location),
            or_dash(frame.emotion),
            or_dash(frame.visual_event)
        ));
        if frame.ocr.is_empty() {
            out.push_str(" (không có)
");
            continue;
        }
        for (i, item) in frame.ocr.iter().enumerate() {
            let speaker = speaker_label(item, i, frame.speaker_meta)
                .map(|label| format!("người nói: {label}"))
                .unwrap_or_else(|| "—".to_string());
            out.push_str(&format!(
                " [{}] {} | {} | {}
",
                i,
                item.kind,
                speaker,
                item.preferred_text().trim()
            ));
        }
    }
    out
}

/// Ghép tĩnh + động (giữ cho test và caller cũ).
pub fn build_user_prompt(
    frames: &[WriterFrame<'_>],
    ctx: &StoryContext,
    recent: &[String],
) -> String {
    let mut out = build_static_prompt(ctx);
    out.push_str(&build_dynamic_prompt(frames, &ctx.story_art, &ctx.rolling, recent));
    out
}

/// Prompt cập nhật tóm tắt tích luỹ (model rẻ/nhanh như gemma-4-colab).
pub const RECAP_PROMPT: &str = r#"Bạn là bộ nhớ tóm tắt của người kể chuyện. Nhiệm vụ: gộp tóm tắt cũ với các lời kể mới thành MỘT đoạn tóm tắt diễn biến, 80–140 từ, tiếng Việt.
- Giữ tên nhân vật, quan hệ, địa điểm, mục tiêu, mâu thuẫn đang mở; bỏ chi tiết vụn.
- Không bịa, không thêm suy đoán, không chép nguyên lời thoại.
- Không mở đầu bằng "Dưới đây", "Tóm tắt", không markdown, không gạch đầu dòng."#;

/// Bỏ phần dẫn nhập model hay thêm vào, gộp thành một đoạn.
pub fn clean_recap(text: &str) -> String {
    let mut parts: Vec<String> = Vec::new();
    for line in text.lines() {
        let line = line.trim().trim_start_matches(['-', '#', ' ']).replace("**", "");
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let lower = line.to_lowercase();
        if lower.starts_with("dưới đây") || lower.starts_with("tóm tắt:") {
            continue;
        }
        parts.push(line.to_string());
    }
    parts.join(" ")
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
    fn clean_recap_drops_preamble_and_joins_lines() {
        let raw = "Dưới đây là tóm tắt:
- Ông lão báo tin luân hồi.
**Cố Trường Ca** đối mặt kẻ lạ.
";
        assert_eq!(clean_recap(raw), "Ông lão báo tin luân hồi. Cố Trường Ca đối mặt kẻ lạ.");
    }

    #[test]
    fn static_prompt_is_batch_independent_and_hashed() {
        let ctx = StoryContext {
            summary: "Tóm tắt.".into(),
            bible: "Bible.".into(),
            tone_style: "Giọng.".into(),
            lore: "Lore.".into(),
            story_art: "CANON ĐỘNG".into(),
            rolling: "RECAP ĐỘNG".into(),
        };
        let first = build_static_prompt(&ctx);
        let second = build_static_prompt(&ctx);
        assert_eq!(static_blocks_hash(&first), static_blocks_hash(&second));
        assert!(!first.contains("CANON ĐỘNG"));
        assert!(!first.contains("RECAP ĐỘNG"));
        assert!(first.contains("TÓM TẮT TRUYỆN"));
        assert!(first.contains("CHARACTER BIBLE"));
    }

    #[test]
    fn dynamic_prompt_carries_batch_blocks_only() {
        let ocr = vec![item("Đi.", "dialogue", "")];
        let frames = vec![WriterFrame { index: 9, visual_event: "Chạy.", location: "Sân", emotion: "căng", ocr: &ocr, speaker_meta: &[] }];
        let out = build_dynamic_prompt(&frames, "canon", "recap", &["câu trước".to_string()]);
        assert!(out.contains("STORY ART"));
        assert!(out.contains("canon"));
        assert!(out.contains("DIỄN BIẾN ĐÃ KỂ"));
        assert!(out.contains("### FRAME 9"));
        assert!(!out.contains("CHARACTER BIBLE"));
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
        let long_summary = "x".repeat(6000);
        let ocr = vec![item("Ngươi đứng lại!", "dialogue", ""), item("Ba năm sau.", "narration", "")];
        let meta = vec![SpeakerNote { index: 0, name: "Quân".into(), status: "confirmed".into(), ..Default::default() }];
        let frames = vec![WriterFrame { index: 5, visual_event: "Hai người đối mặt", location: "Sơn cốc", emotion: "căng", ocr: &ocr, speaker_meta: &meta }];
        let ctx = StoryContext {
            summary: long_summary.clone(),
            ..Default::default()
        };
        let prompt = build_user_prompt(&frames, &ctx, &["Kể trước đó.".to_string()]);
        assert!(!prompt.contains(&long_summary), "tóm tắt phải bị cap");
        assert!(prompt.contains("### FRAME 5"));
        assert!(prompt.contains(" [0] dialogue | người nói: Quân [XÁC NHẬN] | Ngươi đứng lại!"));
        assert!(prompt.contains(" [1] narration | — | Ba năm sau."));
        assert!(prompt.contains("- Kể trước đó."));
    }
}
