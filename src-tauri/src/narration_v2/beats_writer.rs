//! Writer cho luồng beat: model chỉ viết prose ngắn và chọn index quote,
//! renderer tất định (`beats::render`) chèn nguyên văn OCR.

use serde_json::Value;

use crate::narration_v2::beats::{dialogue_type, FrameBeats};
use crate::narration_v2::context_pack::{cap_text, cap_text_marked};
use crate::narration_v2::json_parse::parse_json_object;
use crate::narration_v2::speaker_lock;
use crate::narration_v2::types::{OcrItem, SpeakerNote};

/// Giới hạn ngữ cảnh trong user prompt. Chất lượng ưu tiên hơn token: giữ đủ
/// bible/tóm tắt như đường tune cũ.
const SUMMARY_CAP: usize = 4000;
const BIBLE_CAP: usize = 20000;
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
- Mỗi frame phải dùng ĐÚNG MỘT LẦN mọi index có kind dialogue/inner_thought/narration/system, theo thứ tự index tăng dần. narration/system đặt "cue":"". KHÔNG bỏ dòng nào dù thoại dài: mỗi dòng thoại là một beat q riêng.
- Prose: 0–2 beat mỗi frame, mỗi beat ≤ 45 ký tự, chỉ tả hành động/không khí MỚI so với frame trước; nếu không có gì mới thì bỏ prose và chỉ đặt quote.
- Cấm câu dẫn chung chung kiểu "đứng trò chuyện", "nói chuyện với nhau", "đứng im", "im lặng" — không có hành động mới thì đừng viết prose.
- Cue chỉ để ĐÁNH DẤU khi người nói ĐỔI so với câu thoại ngay trước. Cùng một người nói tiếp thì "cue":"" (hệ thống tự nối). Khi đổi người: nếu đã [XÁC NHẬN] thì dùng tên; nếu chưa rõ tên vẫn PHẢI ghi vai/đại từ ngắn để phân biệt — "Cô gái hỏi", "Hắn đáp", "Ông lão nói" — tuyệt đối không để hai câu thoại liền nhau đều trần. Chọn động từ tự nhiên (hỏi/đáp/khẽ nói/trầm giọng/hô), không lặp cùng một động từ dẫn quá 1 lần trong 3 frame liền nhau.
- Cấm trong prose: dấu ngoặc kép, chữ số, "cận cảnh/khung hình/góc máy/bức ảnh", "nhân vật thứ nhất/người đối diện/người ta". Cấm tả ngoại hình/trang phục (tóc, áo, váy, màu da, màu mắt) dù nhân vật có tên hay chưa.
- Cue chỉ 1–3 từ, mở đầu bằng một trong: nói, hỏi, đáp, lên tiếng, quát, hô, gọi, thầm nghĩ, thầm nhủ, cười, khẽ nói, trầm giọng. Cấm tên riêng và ngoại hình trong cue.
- Thứ tự gọi tên: (1) tên canon chỉ khi frame ghi [XÁC NHẬN] (Vision confidence ≥80%); (2) khi chưa chắc: nam trẻ → thanh niên/hắn; nữ trẻ → cô gái/cô nàng/cô ta/nàng; lớn tuổi → ông ta/ông lão/bà ta/bà lão; (3) đại từ khi người đó đã được giới thiệu trong cùng đoạn. Không mô tả ngoại hình, TRỪ lần đầu nhân vật xuất hiện trong run (một cụm ngắn, đúng ảnh).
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
    if !matches!(
        dialogue_type(&ocr.kind),
        "speech" | "inner_thought" | "offscreen_speech"
    ) {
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

// ───────────── Writer V2: kể theo Story Director plan ─────────────

/// Prompt Writer V2: nhận `frame_role` + `core_message` + `narrative_plan` của
/// từng frame và kể theo SỰ KIỆN thay vì caption từng ảnh. Output giữ NGUYÊN
/// schema beat của `SYSTEM_PROMPT` để `parse_response` + `beats::render` dùng lại.
pub const SYSTEM_PROMPT_V2: &str = r#"Bạn là người kể chuyện video truyện tranh; viết lời kể để TTS đọc, tự nhiên, liền mạch như recap.
- Mỗi frame đã có VAI (frame_role), Ý NGHĨA (core_message), NHỊP/CẢM XÚC, NỐI MẠCH và TRÁNH do Story Director chốt. Bạn kể theo SỰ KIỆN + VAI, không caption lại từng ảnh.
- Output JSON thuần: {"frames":[{"frame_index":N,"beats":[...]}]}. Beat prose: {"k":"p","t":"..."}; beat quote: {"k":"q","i":<index>,"cue":"..."}.
- Mỗi frame phải dùng ĐÚNG MỘT LẦN mọi index có kind dialogue/inner_thought/narration/system, theo thứ tự index tăng dần. narration/system đặt "cue":"". KHÔNG bỏ dòng nào dù thoại dài: mỗi lần chữ xuất hiện là một beat q riêng.
- LUẬT KỂ: câu prose phải nêu Ý NGHĨA/diễn biến, hoặc NỐI MẠCH với câu trước. Ưu tiên câu kể BIỂU CẢM HÀNH ĐỘNG gắn đúng nhân vật và lượt thoại: "Tô Tiểu Mạt lạnh giọng đáp", "Hắn bước tới, giọng trầm xuống", "Cô siết chặt tay, khẽ hỏi" — thay cho câu tóm tắt trạng thái kiểu báo cáo. CẤM liệt kê từng bước chân/chân trái/chân phải/tư thế/hướng nhìn rời rạc hay mô tả lại bức ảnh; một hành động/biểu cảm có ý nghĩa (thái độ, quan hệ, cao trào) thì nên có. Không có gì mới để nói thì để 0 prose.
- Số câu kể mỗi frame theo dòng "SỐ CÂU KỂ" của frame đó. CHỈ SILENT được phép 0 prose. CONTINUATION có thông tin mới (Ý NGHĨA khác rỗng) PHẢI có câu kể; chỉ được bỏ khi frame không có diễn biến mới.
- CẤM mở câu kể bằng tóm tắt kiểu báo cáo: "X giải thích/nhấn mạnh/khẳng định/thú nhận/kể lại/tiếp tục giãi bày…" — thay bằng hành động/biểu cảm CỤ THỂ của X có trong evidence (ánh mắt, giọng, bàn tay, bước tiến/lùi có ý nghĩa) rồi mới vào thoại.
- NHỊP THOẠI: với mỗi lượt thoại quan trọng, đặt hành động/biểu cảm của ĐÚNG NGƯỜI NÓI ngay trước quote đó và để "cue":"" nếu prose ngay trước đã nêu rõ người nói. KHÔNG viết một câu tóm tắt cả hai người rồi mới đến loạt quote (sẽ sinh "Thủy Vân nói:" ngay sau câu đã nhắc Thủy Vân — rất khựng).
- CHẾ ĐỘ KỂ NONE/DIALOGUE_ONLY chỉ hợp lệ khi toàn bộ Ý NGHĨA đã nằm trong thoại/nhãn. Nếu còn diễn biến chưa được truyền tải thì phải kể 1 câu thay vì im lặng.
- CẤM suy diễn động cơ: không dùng "để/nhằm/hòng/vì muốn/toan" khi frame KHÔNG có dòng "Ý ĐỊNH (có bằng chứng)". Chỉ tả điều nhìn thấy hoặc điều thoại đã nói.
- CẤM lặp câu mở đầu: không mở hai frame liền nhau bằng cùng một cụm (Nhìn/Thấy/Trong khi/Giữa/Ngay lúc…). Đổi cách vào câu theo diễn biến thật.
- KHÔNG lạm dụng đại từ: chỉ dùng hắn/nàng/ông ta/cô ta/y khi chủ thể duy nhất đã rõ ở câu ngay trước; cảnh có từ 2 người trở lên thì gọi bằng tên hoặc vai, không để đại từ mơ hồ.
- KHÔNG đổi người nói đã resolve trong OCR: giữ đúng [XÁC NHẬN]/vai đã ghi, không gán lời của người này cho người khác.
- Cấm câu dẫn chung chung kiểu "đứng trò chuyện", "nói chuyện với nhau", "đứng im", "im lặng".
- KHÔNG lặp lại câu/ý đã kể trong LỜI KỂ GẦN NHẤT. Luật này CHỈ áp cho prose, KHÔNG áp cho quote: thoại mà tác giả cố ý lặp lại vẫn phải giữ đủ từng beat q, không gộp, không bỏ.
- Ý ĐỊNH chỉ dùng khi frame có dòng "Ý ĐỊNH (có bằng chứng)"; không có thì không suy ra động cơ, không gán ý nghĩa sâu.
- Cue chỉ để ĐÁNH DẤU khi người nói ĐỔI so với câu thoại ngay trước; cùng một người nói tiếp thì "cue":"". Khi đổi người: đã ghi [XÁC NHẬN] thì dùng đúng tên đó; hai câu thoại liền nhau khác người nói mà đều [CHƯA RÕ] thì PHẢI có cue phân biệt theo đúng vai ghi trong ngoặc, tuyệt đối không để hai câu trần. Người nói ghi "(ngoài khung)" thì mở bằng "tiếng … vọng ra".
- Cue 1–4 từ: động từ dẫn (nói, hỏi, đáp, quát, hô, cười, thầm nghĩ) hoặc CỤM BIỂU CẢM/HÀNH ĐỘNG + động từ — "lạnh giọng đáp", "bước tới nói", "khẽ cười hỏi", "trầm giọng nói", "siết tay đáp". Cấm tên riêng và ngoại hình trong cue. Không lặp cùng một động từ dẫn quá 1 lần trong 3 frame liền nhau.
- TÊN: chỉ dùng display_name đã cấp ở dòng NHÂN VẬT. Không tự bịa tên, không rút gọn tên dài thành alias ngắn, không đổi tên thành nhãn máy móc. TUYỆT ĐỐI không viết entity_id (dạng char_/entity_) hay unknown_speaker ra lời kể.
- Chưa có tên trong NHÂN VẬT: gọi bằng vai chung hợp ngữ cảnh (thanh niên, cô gái, ông lão, bà lão, người đàn ông, kẻ lạ) rồi các câu sau dùng đại từ (hắn/nàng/ông ta/cô ta/y). Không mô tả tóc/áo/váy/màu sắc để phân biệt người.
- Cấm trong prose: dấu ngoặc kép, chữ số, "cận cảnh/khung hình/góc máy/bức ảnh", "nhân vật thứ nhất/người đối diện/người ta", tả ngoại hình/trang phục (tóc, áo, váy, màu da, màu mắt).
- Prose là câu hoàn chỉnh, có chủ ngữ hoặc nối rõ với câu trước; không viết cụm cụt.
- Không bịa số, thời gian, địa danh, quan hệ, động cơ. Không đổi thoại thành suy nghĩ hoặc ngược lại.
- Lời kể là MỘT MẠCH liên tục: frame này nối câu kể ngay trước; cùng người thì dùng đại từ hoặc lược chủ ngữ; đổi cảnh/người thì mở bằng hành động mới, không mở lại đúng chủ thể vừa dùng và không lặp cùng một từ nối quá một lần trong 8 frame gần nhất.
- {max_chars} là TRẦN KỸ THUẬT, không phải mục tiêu. Chất lượng quan trọng hơn độ dài. Không bao giờ bỏ quote index."#;

pub fn system_prompt_v2(max_chars: usize) -> String {
    SYSTEM_PROMPT_V2.replace("{max_chars}", &max_chars.to_string())
}

/// Plan của MỘT frame do Story Director chốt (Call 2). Mọi trường đều có thể
/// rỗng; rỗng thì prompt bỏ dòng hoặc in "—".
#[derive(Debug, Clone, Default)]
pub struct FramePlanView<'a> {
    pub frame_index: usize,
    /// ESTABLISHING | DIALOGUE | ACTION | REACTION | TRANSITION | REVEAL |
    /// CLIMAX | COMEDY | CONTINUATION | SILENT.
    pub frame_role: &'a str,
    pub core_message: &'a str,
    /// Chỉ in khi có bằng chứng (Intent Resolver).
    pub intent: &'a str,
    /// narrative_plan.mode
    pub mode: &'a str,
    /// narrative_plan.focus
    pub focus: &'a str,
    pub tempo: &'a str,
    pub emotion: &'a str,
    pub continuity: &'a str,
    pub must_avoid: &'a [String],
    /// (display_name, presence, role_in_frame);
    /// presence: in_frame | partial | offscreen | mentioned.
    pub characters: &'a [(String, String, String)],
    /// display_name người nói theo index OCR; rỗng = chưa rõ.
    pub speaker_handles: &'a [String],
    /// in_frame | partial | offscreen | unknown theo index OCR.
    pub speaker_presences: &'a [String],
    /// display_name người nghe theo index OCR; rỗng = chưa rõ.
    pub listener_handles: &'a [String],
}

impl<'a> FramePlanView<'a> {
    pub fn new(frame_index: usize, frame_role: &'a str) -> Self {
        Self {
            frame_index,
            frame_role,
            ..Default::default()
        }
    }
}

/// Trần số beat prose theo `frame_role`. PHẢI khớp `beats::prose_budget` (C5);
/// role rỗng (không có plan) giữ trần cũ 0–2 của `SYSTEM_PROMPT`.
pub fn prose_budget_for_role(frame_role: &str) -> usize {
    match frame_role.trim().to_uppercase().as_str() {
        "SILENT" => 0,
        "COMEDY" | "REVEAL" | "CLIMAX" => 2,
        "" => 2,
        _ => 1,
    }
}

fn presence_vi(presence: &str) -> &'static str {
    match presence.trim().to_lowercase().as_str() {
        "in_frame" => "trong khung",
        "partial" => "một phần cơ thể",
        "offscreen" => "ngoài khung",
        "mentioned" => "chỉ được nhắc",
        _ => "chưa rõ",
    }
}

/// Nhãn người nói từ plan. Chỉ nêu tên khi plan xác nhận và tên không phải ID kỹ
/// thuật/nhãn ngoại hình; còn lại hạ về [CHƯA RÕ] + vai để Writer vẫn phân biệt
/// được lượt thoại mà không tự bịa tên.
fn plan_speaker_label(handle: &str, presence: &str) -> String {
    let handle = handle.trim();
    let presence = presence.trim().to_lowercase();
    if handle.is_empty() || speaker_lock::looks_like_raw_id(handle) {
        return "[CHƯA RÕ]".to_string();
    }
    let unconfirmed = speaker_lock::is_unknown(handle)
        || speaker_lock::is_generic_handle(handle)
        || speaker_lock::is_identity_label(handle)
        || presence == "unknown";
    let mut label = if unconfirmed {
        format!("[CHƯA RÕ] (vai: {handle})")
    } else {
        format!("{handle} [XÁC NHẬN]")
    };
    if presence == "offscreen" {
        label.push_str(" (ngoài khung)");
    }
    label
}

fn plan_listener_label(handle: &str) -> String {
    let handle = handle.trim();
    if handle.is_empty() || speaker_lock::is_unknown(handle) || speaker_lock::looks_like_raw_id(handle) {
        "[CHƯA RÕ]".to_string()
    } else {
        handle.to_string()
    }
}

fn one_line(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Khối động V2: canon, diễn biến tích luỹ, lời kể gần, rồi từng frame kèm plan.
/// `plans` ghép với `frames` theo `frame_index` (fallback theo vị trí).
pub fn build_dynamic_prompt_v2(
    frames: &[WriterFrame<'_>],
    plans: &[FramePlanView<'_>],
    story_art: &str,
    rolling_block: &str,
    recent: &[String],
) -> String {
    let mut out = String::new();
    if !story_art.trim().is_empty() {
        out.push_str(&format!(
            "STORY ART (canon đã chốt; chỉ dùng để gọi đúng tên/quan hệ, dữ kiện trong frame thắng khi khác):
{}
",
            cap_text_marked(story_art, STORY_ART_CAP)
        ));
    }
    if !rolling_block.trim().is_empty() {
        out.push_str(&format!(
            "DIỄN BIẾN ĐÃ KỂ (trạng thái truyện tích luỹ của run này, không phải lời kể mới):
{}
",
            cap_text_marked(rolling_block, ROLLING_CAP)
        ));
    }
    if let Some(last) = recent.last().filter(|t| !t.trim().is_empty()) {
        out.push_str(&format!(
            "CÂU KỂ NGAY TRƯỚC (phải nối tiếp, không mở lại đúng chủ thể này):
- {}
",
            one_line(last)
        ));
    }
    out.push_str("LỜI KỂ 8 FRAME GẦN NHẤT (không lặp lại câu/ý đã dùng; đây KHÔNG phải ràng buộc cho quote):
");
    if recent.is_empty() {
        out.push_str("(chưa có)
");
    } else {
        for text in recent {
            out.push_str(&format!("- {}
", one_line(text)));
        }
    }
    // Chặn lặp câu mở đầu một cách tất định: liệt kê 3 từ đầu của các câu kể gần nhất.
    let mut openings: Vec<String> = Vec::new();
    for text in recent.iter().rev().take(4) {
        let words: Vec<&str> = text.split_whitespace().take(3).collect();
        if words.len() < 2 {
            continue;
        }
        let key = words.join(" ").to_lowercase();
        if !openings.iter().any(|o| o == &key) {
            openings.push(key);
        }
    }
    if !openings.is_empty() {
        out.push_str(&format!(
            "CẤM MỞ ĐẦU BẰNG (đã dùng, không lặp): {}
",
            openings.join(" | ")
        ));
    }

    for (pos, frame) in frames.iter().enumerate() {
        let plan = plans
            .iter()
            .find(|p| p.frame_index == frame.index)
            .or_else(|| plans.get(pos));
        let role = plan.map(|p| p.frame_role.trim()).unwrap_or("");
        let role_upper = role.to_uppercase();
        let role_shown = if role_upper.is_empty() {
            "CHƯA RÕ".to_string()
        } else {
            role_upper.clone()
        };
        out.push_str(&format!(
            "
### FRAME {} | VAI: {}
",
            frame.index, role_shown
        ));
        if let Some(plan) = plan {
            if !plan.mode.trim().is_empty() || !plan.focus.trim().is_empty() {
                out.push_str(&format!(
                    "CHẾ ĐỘ KỂ: {} | TRỌNG TÂM: {}
",
                    or_dash(plan.mode),
                    or_dash(plan.focus)
                ));
            }
            out.push_str(&format!("Ý NGHĨA: {}
", or_dash(plan.core_message)));
            if !plan.intent.trim().is_empty() {
                out.push_str(&format!("Ý ĐỊNH (có bằng chứng): {}
", plan.intent.trim()));
            } else {
                out.push_str(
                    "Ý ĐỊNH: (không có bằng chứng) — KHÔNG suy diễn động cơ.
",
                );
            }
            let mode_upper = plan.mode.trim().to_uppercase();
            if matches!(mode_upper.as_str(), "NONE" | "DIALOGUE_ONLY") {
                out.push_str(
                    "LÝ DO IM LẶNG: bắt buộc — chỉ hợp lệ nếu toàn bộ Ý NGHĨA đã nằm trong thoại/nhãn; còn diễn biến chưa truyền tải thì kể 1 câu.
",
                );
            }
            let emotion = if plan.emotion.trim().is_empty() {
                frame.emotion
            } else {
                plan.emotion
            };
            out.push_str(&format!(
                "NHỊP: {} | CẢM XÚC: {}
",
                or_dash(plan.tempo),
                or_dash(emotion)
            ));
            if !plan.continuity.trim().is_empty() {
                out.push_str(&format!("NỐI MẠCH: {}
", plan.continuity.trim()));
            }
            if !plan.characters.is_empty() {
                let chars: Vec<String> = plan
                    .characters
                    .iter()
                    .map(|(name, presence, role_in_frame)| {
                        let name = name.trim();
                        let presence = presence_vi(presence);
                        if role_in_frame.trim().is_empty() {
                            format!("{name} ({presence})")
                        } else {
                            format!("{name} ({presence}, {})", role_in_frame.trim())
                        }
                    })
                    .collect();
                out.push_str(&format!("NHÂN VẬT: {}
", chars.join("; ")));
                if plan.characters.len() >= 2 {
                    out.push_str(
                        "ĐẠI TỪ: cảnh có ≥2 nhân vật — không dùng hắn/nàng/ông ta/cô ta/y khi chưa chốt được chủ thể duy nhất; gọi bằng tên hoặc vai.
",
                    );
                }
            }
            out.push_str("TRÁNH: ");
            if plan.must_avoid.iter().all(|m| m.trim().is_empty()) {
                out.push_str("không kể lại bước chân/tư thế; không bịa động cơ");
            } else {
                let avoid: Vec<&str> = plan
                    .must_avoid
                    .iter()
                    .map(|m| m.trim())
                    .filter(|m| !m.is_empty())
                    .collect();
                out.push_str(&avoid.join("; "));
            }
            out.push('\n');
        }
        let budget = prose_budget_for_role(role);
        out.push_str(&format!("SỐ CÂU KỂ: {budget}"));
        match role_upper.as_str() {
            "SILENT" => out.push_str(" — được phép không có prose"),
            "CONTINUATION" => {
                let has_new_info = plan
                    .map(|p| !p.core_message.trim().is_empty())
                    .unwrap_or(false);
                if has_new_info {
                    out.push_str(" — PHẢI kể: frame có thông tin mới, không được im lặng");
                } else {
                    out.push_str(" — được phép không có prose nếu không có diễn biến mới");
                }
            }
            _ => {}
        }
        out.push('\n');

        out.push_str("OCR:
");
        if frame.ocr.is_empty() {
            out.push_str(" (không có)
");
            continue;
        }
        for (i, item) in frame.ocr.iter().enumerate() {
            let speech = matches!(
                dialogue_type(&item.kind),
                "speech" | "inner_thought" | "offscreen_speech"
            );
            if !speech {
                out.push_str(&format!(
                    " [{}] {} | — | {}
",
                    i,
                    item.kind,
                    item.preferred_text().trim()
                ));
                continue;
            }
            let plan_handle = plan
                .and_then(|p| p.speaker_handles.get(i))
                .map(|h| h.trim())
                .filter(|h| !h.is_empty());
            let speaker = match plan_handle {
                Some(handle) => {
                    let presence = plan
                        .and_then(|p| p.speaker_presences.get(i))
                        .map(String::as_str)
                        .unwrap_or("");
                    plan_speaker_label(handle, presence)
                }
                None => speaker_label(item, i, frame.speaker_meta)
                    .unwrap_or_else(|| "[CHƯA RÕ]".to_string()),
            };
            let listener = match plan.and_then(|p| p.listener_handles.get(i)) {
                Some(handle) => plan_listener_label(handle),
                None => "[CHƯA RÕ]".to_string(),
            };
            out.push_str(&format!(
                " [{}] {} | người nói: {} | nghe: {} | {}
",
                i,
                item.kind,
                speaker,
                listener,
                item.preferred_text().trim()
            ));
        }
    }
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

/// Báo cáo parse Writer: KHÔNG nuốt lỗi. Frame sai schema được ghi lại thay vì
/// deserialize thành default rồi tiếp tục im lặng (SPEC §18, regression F0–F5).
#[derive(Debug, Clone, Default)]
pub struct WriterParseReport {
    /// Mọi frame parse được, KỂ CẢ frame có beats rỗng (frame rỗng hợp lệ).
    pub frames: Vec<FrameBeats>,
    /// Frame có mặt nhưng `beats` rỗng.
    pub empty_frames: Vec<usize>,
    /// Lỗi serde từng frame — không bị bỏ im lặng.
    pub malformed_frames: Vec<String>,
    /// Không parse được JSON object/array.
    pub parse_failed: bool,
    pub raw_chars: usize,
}

impl WriterParseReport {
    /// Frame trong batch nhưng không có trong output.
    pub fn missing(&self, expected: &[usize]) -> Vec<usize> {
        expected
            .iter()
            .copied()
            .filter(|idx| !self.frames.iter().any(|fb| fb.frame_index == *idx))
            .collect()
    }

    /// Frame cần prose nhưng beats rỗng.
    pub fn empty_expected(&self, expected: &[usize]) -> Vec<usize> {
        expected
            .iter()
            .copied()
            .filter(|idx| {
                self.frames
                    .iter()
                    .any(|fb| fb.frame_index == *idx && fb.beats.is_empty())
            })
            .collect()
    }
}

/// Parse không nuốt lỗi: trả frame (kể cả rỗng) + lỗi từng frame + trạng thái batch.
pub fn parse_response_report(text: &str) -> WriterParseReport {
    let mut report = WriterParseReport {
        raw_chars: text.chars().count(),
        ..Default::default()
    };
    let Some(value) = parse_json_object(text) else {
        report.parse_failed = true;
        return report;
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
    for (pos, item) in items.into_iter().enumerate() {
        match serde_json::from_value::<FrameBeats>(item) {
            Ok(fb) => {
                if fb.beats.is_empty() {
                    report.empty_frames.push(fb.frame_index);
                }
                report.frames.push(fb);
            }
            Err(err) => report
                .malformed_frames
                .push(format!("frame #{pos}: {err}")),
        }
    }
    report
}

/// Kiểm tra tất định output Writer theo SPEC §18 (frame set, frame trùng, frame lạ,
/// frame rỗng). Không sửa dữ liệu; chỉ liệt kê lỗi để caller đánh dấu batch.
pub fn validate_batch(expected: &[usize], report: &WriterParseReport) -> Vec<String> {
    let mut problems = Vec::new();
    if report.parse_failed {
        problems.push("writer_parse_failed: không parse được JSON".to_string());
    }
    for err in &report.malformed_frames {
        problems.push(format!("writer_frame_malformed: {err}"));
    }
    for idx in report.missing(expected) {
        problems.push(format!("writer_frame_missing: F{idx}"));
    }
    for idx in report.empty_expected(expected) {
        problems.push(format!("writer_frame_empty: F{idx}"));
    }
    let mut seen: Vec<usize> = Vec::new();
    for fb in &report.frames {
        if !expected.contains(&fb.frame_index) {
            problems.push(format!("writer_frame_unexpected: F{}", fb.frame_index));
        } else if seen.contains(&fb.frame_index) {
            problems.push(format!("writer_frame_duplicate: F{}", fb.frame_index));
        } else {
            seen.push(fb.frame_index);
        }
    }
    problems
}

/// Nhận `{"frames":[…]}` hoặc `[…]`; frame hỏng bị bỏ, không làm fail cả batch.
/// Giữ hành vi cũ cho caller hiện tại. Muốn thấy frame rỗng/lỗi: `parse_response_report`.
pub fn parse_response(text: &str) -> Vec<FrameBeats> {
    parse_response_report(text)
        .frames
        .into_iter()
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

    #[test]
    fn v2_prompt_uses_plan_roles_meaning_and_display_names() {
        let ocr = vec![
            item("Thủy Vân, xin lỗi.", "dialogue", ""),
            item("ĐỪNG COI THƯỜNG NGƯỜI KHÁC!", "dialogue", ""),
        ];
        let frames = vec![WriterFrame {
            index: 12,
            visual_event: "Hai người đối mặt",
            location: "Sân",
            emotion: "căng",
            ocr: &ocr,
            speaker_meta: &[],
        }];
        let avoid = vec!["không nhắc lại chuyện cũ".to_string()];
        let chars = vec![
            ("Tô Tiểu Mạt".to_string(), "in_frame".to_string(), "người nói".to_string()),
            ("Thủy Vân".to_string(), "partial".to_string(), String::new()),
        ];
        let speakers = vec!["Tô Tiểu Mạt".to_string(), "Thủy Vân".to_string()];
        let presences = vec!["in_frame".to_string(), "in_frame".to_string()];
        let listeners = vec!["Thủy Vân".to_string(), "Tô Tiểu Mạt".to_string()];
        let plan = FramePlanView {
            frame_index: 12,
            frame_role: "DIALOGUE",
            core_message: "Tiểu Mạt nhận lỗi",
            intent: "muốn chuộc lỗi",
            mode: "đối đáp",
            focus: "lời xin lỗi",
            tempo: "chậm",
            emotion: "nặng nề",
            continuity: "nối từ cuộc đối đầu",
            must_avoid: &avoid,
            characters: &chars,
            speaker_handles: &speakers,
            speaker_presences: &presences,
            listener_handles: &listeners,
        };
        let prompt =
            build_dynamic_prompt_v2(&frames, &[plan], "canon", "recap", &["Câu trước.".to_string()]);
        assert!(prompt.contains("VAI: DIALOGUE"), "{prompt}");
        assert!(prompt.contains("Ý NGHĨA: Tiểu Mạt nhận lỗi"), "{prompt}");
        assert!(prompt.contains("Ý ĐỊNH (có bằng chứng): muốn chuộc lỗi"), "{prompt}");
        assert!(prompt.contains("TRÁNH: không nhắc lại chuyện cũ"), "{prompt}");
        assert!(prompt.contains("người nói: Tô Tiểu Mạt [XÁC NHẬN]"), "{prompt}");
        // Người nghe cũng dùng display_name dài.
        assert!(prompt.contains("nghe: Tô Tiểu Mạt"), "{prompt}");
        assert!(
            prompt.contains("NHÂN VẬT: Tô Tiểu Mạt (trong khung, người nói); Thủy Vân (một phần cơ thể)"),
            "{prompt}"
        );
        // Không rút gọn display dài thành alias ngắn, không lộ ID kỹ thuật.
        assert!(!prompt.contains("Tiểu Mạt hô"), "{prompt}");
        assert!(!prompt.contains("char_"), "{prompt}");
        assert!(!prompt.contains("entity_"), "{prompt}");
        assert!(!prompt.contains("unknown_speaker"), "{prompt}");
    }

    #[test]
    fn v2_prompt_marks_unclear_and_offscreen_speakers() {
        let ocr = vec![item("Ai đó?", "dialogue", ""), item("Ta đây.", "dialogue", "")];
        let frames = vec![WriterFrame {
            index: 3,
            visual_event: "",
            location: "",
            emotion: "",
            ocr: &ocr,
            speaker_meta: &[],
        }];
        let speakers = vec!["ông lão".to_string(), "char_9".to_string()];
        let presences = vec!["offscreen".to_string(), "in_frame".to_string()];
        let listeners = vec![String::new(), String::new()];
        let plan = FramePlanView {
            frame_index: 3,
            frame_role: "dialogue",
            speaker_handles: &speakers,
            speaker_presences: &presences,
            listener_handles: &listeners,
            ..Default::default()
        };
        let prompt = build_dynamic_prompt_v2(&frames, &[plan], "", "", &[]);
        // Vai chung + ngoài khung: Writer biết phải mở bằng "tiếng … vọng ra".
        assert!(prompt.contains("[CHƯA RÕ] (vai: ông lão) (ngoài khung)"), "{prompt}");
        assert!(prompt.contains("nghe: [CHƯA RÕ]"), "{prompt}");
        // ID kỹ thuật không bao giờ lộ ra prompt.
        assert!(!prompt.contains("char_9"), "{prompt}");
        assert_eq!(prompt.matches("người nói: [CHƯA RÕ]").count(), 2, "{prompt}");
    }

    #[test]
    fn v2_silent_and_continuation_frames_may_have_no_prose() {
        assert_eq!(prose_budget_for_role("SILENT"), 0);
        assert_eq!(prose_budget_for_role("silent"), 0);
        assert_eq!(prose_budget_for_role("CONTINUATION"), 1);
        assert_eq!(prose_budget_for_role("REACTION"), 1);
        assert_eq!(prose_budget_for_role("ESTABLISHING"), 1);
        assert_eq!(prose_budget_for_role("CLIMAX"), 2);
        assert_eq!(prose_budget_for_role(""), 2);

        let ocr: Vec<OcrItem> = Vec::new();
        let frames = vec![WriterFrame {
            index: 42,
            visual_event: "Kẻ lạ bước chân trái tới.",
            location: "",
            emotion: "",
            ocr: &ocr,
            speaker_meta: &[],
        }];
        let silent = build_dynamic_prompt_v2(&frames, &[FramePlanView::new(42, "SILENT")], "", "", &[]);
        assert!(silent.contains("VAI: SILENT"), "{silent}");
        assert!(silent.contains("SỐ CÂU KỂ: 0 — được phép không có prose"), "{silent}");

        let continuation =
            build_dynamic_prompt_v2(&frames, &[FramePlanView::new(42, "CONTINUATION")], "", "", &[]);
        assert!(
            continuation.contains("SỐ CÂU KỂ: 1 — được phép không có prose"),
            "{continuation}"
        );
    }

    #[test]
    fn v2_system_prompt_teaches_event_narration_not_pose_caption() {
        let p = system_prompt_v2(180);
        assert!(p.contains("180"), "max_chars phải được thay: {p}");
        assert!(!p.contains("{max_chars}"), "{p}");
        assert!(p.contains("BIỂU CẢM HÀNH ĐỘNG"), "{p}");
        assert!(p.contains("CẤM liệt kê"), "{p}");
        for token in ["bước chân", "chân trái", "chân phải", "tư thế", "hướng nhìn"] {
            assert!(p.contains(token), "thiếu `{token}`: {p}");
        }
        assert!(p.contains("CHỈ SILENT được phép 0 prose"), "{p}");
        assert!(p.contains("CONTINUATION có thông tin mới"), "{p}");
        assert!(p.contains("CẤM suy diễn động cơ"), "{p}");
        assert!(p.contains("CẤM lặp câu mở đầu"), "{p}");
        assert!(p.contains("KHÔNG lạm dụng đại từ"), "{p}");
        assert!(p.contains("KHÔNG đổi người nói đã resolve"), "{p}");
        assert!(p.contains("tiếng … vọng ra"), "{p}");
        assert!(p.contains("KHÔNG áp cho quote"), "{p}");
        assert!(p.contains("VAI (frame_role)"), "{p}");
        assert!(p.contains("Ý NGHĨA (core_message)"), "{p}");
    }

    #[test]
    fn v2_prompt_falls_back_to_legacy_labels_without_plan() {
        let ocr = vec![item("Đi.", "dialogue", "")];
        let meta = vec![SpeakerNote {
            index: 0,
            name: "Cố Trường Ca".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let frames = vec![WriterFrame {
            index: 7,
            visual_event: "Rút kiếm.",
            location: "Sân",
            emotion: "căng",
            ocr: &ocr,
            speaker_meta: &meta,
        }];
        let prompt = build_dynamic_prompt_v2(&frames, &[], "", "", &[]);
        assert!(prompt.contains("VAI: CHƯA RÕ"), "{prompt}");
        assert!(prompt.contains("người nói: Cố Trường Ca [XÁC NHẬN]"), "{prompt}");
        assert!(prompt.contains("SỐ CÂU KỂ: 2"), "{prompt}");
    }

    #[test]
    fn v2_continuation_with_new_info_requires_prose() {
        let frames = vec![WriterFrame {
            index: 3,
            visual_event: "",
            location: "",
            emotion: "",
            ocr: &[],
            speaker_meta: &[],
        }];
        let with_info = FramePlanView {
            frame_index: 3,
            frame_role: "CONTINUATION",
            core_message: "Hắn tiết lộ thân phận",
            ..Default::default()
        };
        let prompt = build_dynamic_prompt_v2(&frames, &[with_info], "", "", &[]);
        assert!(
            prompt.contains("SỐ CÂU KỂ: 1 — PHẢI kể: frame có thông tin mới"),
            "{prompt}"
        );
        // Không có thông tin mới: vẫn được phép rỗng nhưng phải nói rõ điều kiện.
        let no_info = FramePlanView {
            frame_index: 3,
            frame_role: "CONTINUATION",
            ..Default::default()
        };
        let prompt = build_dynamic_prompt_v2(&frames, &[no_info], "", "", &[]);
        assert!(
            prompt.contains("SỐ CÂU KỂ: 1 — được phép không có prose nếu không có diễn biến mới"),
            "{prompt}"
        );
    }

    #[test]
    fn v2_none_and_dialogue_only_modes_reason_required() {
        let ocr = vec![item("Đi.", "dialogue", "")];
        let frames = vec![WriterFrame {
            index: 1,
            visual_event: "",
            location: "",
            emotion: "",
            ocr: &ocr,
            speaker_meta: &[],
        }];
        for mode in ["NONE", "DIALOGUE_ONLY"] {
            let plan = FramePlanView {
                frame_index: 1,
                frame_role: "REVEAL",
                mode,
                ..Default::default()
            };
            let prompt = build_dynamic_prompt_v2(&frames, &[plan], "", "", &[]);
            assert!(prompt.contains("LÝ DO IM LẶNG: bắt buộc"), "mode {mode}: {prompt}");
        }
    }

    #[test]
    fn v2_prompt_bans_motive_without_intent_evidence() {
        let frames = vec![WriterFrame {
            index: 2,
            visual_event: "Kẻ lạ lùi lại.",
            location: "",
            emotion: "",
            ocr: &[],
            speaker_meta: &[],
        }];
        let plan = FramePlanView {
            frame_index: 2,
            frame_role: "ACTION",
            core_message: "Kẻ lạ giữ khoảng cách",
            ..Default::default()
        };
        let prompt = build_dynamic_prompt_v2(&frames, &[plan], "", "", &[]);
        assert!(prompt.contains("Ý ĐỊNH: (không có bằng chứng)"), "{prompt}");
        assert!(prompt.contains("KHÔNG suy diễn động cơ"), "{prompt}");
    }

    #[test]
    fn v2_prompt_bans_repeated_openings_from_recent_narration() {
        let frames = vec![WriterFrame {
            index: 5,
            visual_event: "",
            location: "",
            emotion: "",
            ocr: &[],
            speaker_meta: &[],
        }];
        let recent = vec![
            "Hắn bước ra khỏi bóng tối.".to_string(),
            "Hắn bước ra khỏi bóng tối.".to_string(),
        ];
        let prompt = build_dynamic_prompt_v2(&frames, &[], "", "", &recent);
        assert!(prompt.contains("CẤM MỞ ĐẦU BẰNG (đã dùng, không lặp): hắn bước ra"), "{prompt}");
        // Cụm mở đầu trùng chỉ được liệt kê một lần.
        assert_eq!(prompt.matches("hắn bước ra").count(), 1, "{prompt}");
    }

    #[test]
    fn v2_prompt_guards_pronouns_when_scene_has_two_characters() {
        let frames = vec![WriterFrame {
            index: 6,
            visual_event: "",
            location: "",
            emotion: "",
            ocr: &[],
            speaker_meta: &[],
        }];
        let chars = vec![
            ("Tô Tiểu Mạt".to_string(), "in_frame".to_string(), String::new()),
            ("Thủy Vân".to_string(), "in_frame".to_string(), String::new()),
        ];
        let plan = FramePlanView {
            frame_index: 6,
            frame_role: "DIALOGUE",
            characters: &chars,
            ..Default::default()
        };
        let prompt = build_dynamic_prompt_v2(&frames, &[plan], "", "", &[]);
        assert!(prompt.contains("ĐẠI TỪ: cảnh có ≥2 nhân vật"), "{prompt}");
    }

    #[test]
    fn parse_report_keeps_empty_frames_and_records_errors() {
        let raw = r#"{"frames":[
            {"frame_index":1,"beats":[{"k":"p","t":"Mưa."}]},
            {"frame_index":2,"beats":[]},
            {"frame_index":3,"beats":"hỏng"}
        ]}"#;
        let report = parse_response_report(raw);
        assert!(!report.parse_failed);
        assert_eq!(report.frames.len(), 2, "{report:?}");
        assert_eq!(report.empty_frames, vec![2]);
        assert_eq!(report.malformed_frames.len(), 1, "{report:?}");
        assert!(report.malformed_frames[0].starts_with("frame #2"));
        // parse_response giữ hành vi cũ (bỏ frame rỗng) cho caller hiện tại.
        let old = parse_response(raw);
        assert_eq!(old.len(), 1);
        assert_eq!(old[0].frame_index, 1);

        let bad = parse_response_report("không phải json");
        assert!(bad.parse_failed);
        assert!(bad.frames.is_empty());
    }

    #[test]
    fn validate_batch_flags_missing_duplicate_unexpected_and_empty() {
        let raw = r#"{"frames":[
            {"frame_index":1,"beats":[{"k":"p","t":"Mưa."}]},
            {"frame_index":2,"beats":[]},
            {"frame_index":2,"beats":[{"k":"p","t":"Nắng."}]},
            {"frame_index":9,"beats":[{"k":"p","t":"Lạ."}]}
        ]}"#;
        let report = parse_response_report(raw);
        let problems = validate_batch(&[1, 2, 3], &report);
        assert!(problems.iter().any(|p| p.contains("writer_frame_missing: F3")), "{problems:?}");
        assert!(problems.iter().any(|p| p.contains("writer_frame_duplicate: F2")), "{problems:?}");
        assert!(problems.iter().any(|p| p.contains("writer_frame_unexpected: F9")), "{problems:?}");
        assert!(problems.iter().any(|p| p.contains("writer_frame_empty: F2")), "{problems:?}");
    }
}
