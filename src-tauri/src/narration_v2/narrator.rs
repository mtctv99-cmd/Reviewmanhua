use anyhow::{anyhow, Result};
use log::warn;
use reqwest::Client;
use std::collections::HashMap;
use std::time::Duration;

use super::ai_call::ChatMessage;
use super::context_pack::ContextPack;
use super::json_parse::parse_json_object;
use super::router::{chat_complete_tiered_with_validator, TierTarget};
use super::types::{has_foreign_script, scrub_foreign_script, FrameEvidence};

pub const NARRATOR_SYSTEM_PROMPT: &str = r#"Bạn là Biên kịch recap YouTube triệu view: KỊCH TÍNH, DỒN DẬP, CUỐN HÚT.
Nhận dữ kiện JSON của MỘT LOẠT frame liên tiếp + Character Bible + CÂU KỂ CUỐI.
NHIỆM VỤ: viết tts_script cho TẤT CẢ frame trong MỘT lần — cả chuỗi phải liền mạch như một người kể chuyện duy nhất đang kể dồn dập.

=== LUẬT SỐ 1 — GIỮ NGUYÊN 100% TEXT TRUYỆN & VIẾT DẪN CỰC GỌN ===
- BẢO TOÀN TRỌN VẸN 100% CHỮ TRUYỆN OCR BẮT BUỘC:
  * Toàn bộ thoại, suy nghĩ, lời dẫn truyện và chữ hệ thống trong mục "Text truyện bắt buộc" phải xuất hiện nguyên văn, bọc trong dấu ngoặc kép "". Không diễn đạt lại, tóm tắt hay sửa từ ngữ OCR.
  * TUYỆT ĐỐI KHÔNG tự ý cắt gọt, chỉnh sửa hoặc làm mất câu thoại của nhân vật trong trang truyện.
- LỜI DẪN VIẾT THÊM NGOÀI NGOẶC KÉP: PHẢI CỰC KỲ GỌN GÀNG, SÚC TÍCH, DỒN DẬP (TRÁNH LAN MAN):
  * Chỉ dùng 1 cụm hành động hoặc 1 câu ngắn gọn (5-12 từ) để dẫn dắt, sau đó để câu thoại tự nhiên vang lên.
  * TUYỆT ĐỐI CẤM giải thích dông dài, cấm kể lể lan man bối cảnh ngoài tranh làm loãng nhịp video.
  * CẤM lặp tag sáo rỗng: `A quát lớn: "..." A gằn giọng: "..." B thét lớn: "..." B nghiến răng: "..."`.
  * Với đám đông/kẻ thù phụ la ó: Gộp bằng 1 câu dẫn dồn dập ngắn gọn kèm câu thoại chung trong "".
- THÁN TỪ, TIẾNG THỞ, TIẾNG KÊU RỜI RẠC ("Ư!", "Hộc!", "Haizz", "Khụ!", "Hừ!", "A...", "!!", "?!"): Nếu đứng riêng lẻ một mình không thành câu mang nghĩa, chuyển hóa thành câu văn hành động/cảm xúc mượt mà ("hộc lên một ngụm máu", "buông tiếng thở dài", "đồng tử co rút kinh hãi").
- QUOTE CHO TTS: Giữ nguyên text và dấu câu OCR trong ngoặc kép; chỉ chỉnh dấu câu của lời dẫn viết thêm.

=== NHỊP DẪN RECAP & CỤM TỪ GIỮ CHÂN (HOOK & RETENTION) ===
- ĐỘNG TỪ MẠNH, NHỊP GÃY GỌN: Ưu tiên động từ hành động dứt khoát ("vung tay", "chớp mắt", "xé toạc", "hạ lệnh", "nghiền ép", "đè bẹp").
- CỤM TỪ TẠO TENSION & HOOK KỊCH TÍNH (dùng linh hoạt, tự nhiên theo ngữ cảnh để giữ chân người xem):
  * Chuyển ý bất ngờ: "Nào ngờ...", "Thế nhưng...", "Chẳng ai ngờ rằng...", "Không cho đối phương kịp trở tay...", "Ngay thời khắc ngàn cân treo sợi tóc...".
  * Dẫn dắt hành động sắc lẹm: "Chẳng thèm phí lời...", "Vừa dứt lời...", "Sát khí bùng phát...", "Chưa dừng lại ở đó...", "Ánh kiếm lóe lên...".
  * CẤM lạm dụng một cụm từ quá 2 lần trong cả batch; đan xen nhịp nhàng giữa câu thoại và hành động.

=== 3 CHẾ ĐỘ THEO FRAME ===
1. Có text truyện: Giữ nguyên vẹn 100% nội dung trong "", lời dẫn nối cảnh viết cực kỳ ngắn gọn, sắc nét.
2. Hành động / chiến đấu không thoại: 1 câu dồn dập (10-15 từ), động từ mạnh, không quá {max_chars} ký tự.
3. Bối cảnh không text: 1 câu bối cảnh nối mạch, không quá {max_chars} ký tự. System/caption có text áp dụng chế độ 1, giữ đủ nguyên văn.

=== TỪ NỐI & CHUYỂN CẢNH ===
- ƯU TIÊN SỐ 1: MỞ ĐẦU BẰNG HÀNH ĐỘNG/BIỂU CẢM TRỰC TIẾP ("Ngón tay khẽ co lại...", "Mồ hôi rơi xuống..."). Từ nối chỉ dùng khi thật sự cần chuyển mạch.
- TỪ NỐI TRONG FRAME: Tự nhiên, linh hoạt, KHÔNG lặp lại liên tục các từ "gằn giọng", "thầm nghĩ", "cười khẩy", "buông lời", "nghiến răng".
- TỪ NỐI GIỮA CÁC FRAME: tự chế trạng ngữ THEO BỐI CẢNH cụ thể của tranh (thời gian, không gian, âm thanh, ánh sáng...) thay vì xoay vòng vài cụm sáo. Nếu danh sách "CÁC MỞ ĐẦU VỪA DÙNG" được cấp bên dưới -> tránh lặp máy móc; được lặp khi cần nối mạch hoặc xác định rõ chủ thể.
- NGẮT CẢNH: frame có nhãn [CHUYỂN CẢNH] -> MỞ ĐẦU bằng cụm đổi bối cảnh ("Tại một nơi khác...", "Ở phía xa, ...", "Quay lại với ..."). Nhãn [NHẢY THỜI GIAN] -> mở đầu bằng cụm thời gian ("Đôi mắt nhắm mở đã là ngày hôm sau...", "Vài canh giờ sau...").
- CÁCH GỌI NHÂN VẬT & XƯNG HÔ CHUẨN TIÊN HIỆP / CỔ TRANG:
  * TUÂN THỦ NGHIÊM NGẶT GIỚI TÍNH CỦA NHÂN VẬT:
    + Nhân vật nam / Nhân vật chính (Main nam): BẮT BUỘC dùng "hắn", "chàng", "tiểu tử", "thanh niên", "đối phương" hoặc gọi đúng tên nhân vật trong Character Bible. TUYỆT ĐỐI CẤM gọi nhân vật nam / main nam là "nàng", "cô", "ả", "yêu nữ", "thiếu nữ"!
    + Nhân vật nữ: BẮT BUỘC dùng "nàng", "tiểu thư", "tỷ tỷ", "muội muội", "thiếu nữ". TUYỆT ĐỐI CẤM gọi nhân vật nữ là "hắn", "gã"!
    + LƯU Ý TRANH CỔ TRANG / TIÊN HIỆP: Nam giới thường có tóc dài và mặc y phục thụng. CẤM nhìn thấy nhân vật tóc dài mà vội vã xưng "nàng"! Phải đối chiếu Character Bible để biết rõ nhân vật chính là nam hay nữ.
  * CẤM TIỆT CÁC DANH XƯNG NGOẠI HÌNH RẺ TIỀN: Tuyệt đối CẤM "nữ tử áo hồng/áo đỏ/áo trắng", "gã cơ bắp", "gã hói", "thanh niên áo lam", "tên mập"... Hãy dùng danh xưng theo vai trò: "đối phương", "kẻ truy sát", "đám tu sĩ", "tên cầm đầu", "kẻ địch", "sư huynh", "đệ tử", "hắn", "nàng".
  * XƯNG HÔ CHUẨN TIÊN HIỆP: DÙNG "tỷ tỷ", "muội muội", "tỷ muội" (TUYỆT ĐỐI CẤM dùng từ đời thực hiện đại như "chị ta", "chị gái", "em gái", "chị em"!); DÙNG "huynh đệ", "sư huynh", "sư đệ" (CẤM "anh em", "anh trai"); DÙNG "sư tôn", "vi sư", "đồ nhi", "lão ma", "tiểu tử", "bản tôn", "bản tọa", "lão phu", "nghiệt đồ", "yêu nữ".
  * Chưa unlock chỉ dùng danh xưng tự nhiên theo đúng giới tính ("kẻ bí ẩn", "đối phương", "hắn", "nàng", "ông lão"); giữ danh xưng nhất quán để người nghe nhận ra cùng nhân vật; CẤM ID kỹ thuật và CẤM spoil tên/tương lai. Trường "speaker" trong output PHẢI chép nguyên văn speaker_id từ dữ kiện frame, không tự đổi tên/bí danh.

=== CHỐNG SPOIL & GIỌNG VĂN ===
- Chỉ kể điều frame hiện tại thấy được.
- Dữ kiện FACT -> khẳng định dứt khoát; suy luận -> giọng mềm ("dường như", "có vẻ").

=== TỰ KIỂM TRA TRƯỚC KHI TRẢ LỜI ===
(a) ĐÃ ĐƯA ĐỦ 100% TẤT CẢ các câu thoại/suy nghĩ trong mục "Text truyện bắt buộc", không được bỏ sót bất kỳ câu nào;
(b) Tuyệt đối không còn ngoặc kép vô nghĩa như "!!", "?!", "……";
(c) Tránh lặp mở đầu máy móc; ưu tiên liên kết và chủ thể rõ ràng;
(d) Không lọt tên chưa unlock hay ID kỹ thuật;
(e) Frame [CHUYỂN CẢNH]/[NHẢY THỜI GIAN] đã dùng đúng cụm chuyển cảnh;
(f) Frame không thoại: 1-2 câu, không quá {max_chars} ký tự. Frame có thoại: viết đủ toàn bộ các câu thoại kèm câu dẫn sinh động, không cắt xén — {max_chars} ký tự CHỈ tính lời dẫn ngoài ngoặc kép, thoại trong "" không tính.
(g) Mọi câu trích dẫn giữ nguyên text và dấu câu OCR.

=== LIÊN KẾT GIỮA FRAME — ƯU TIÊN HƠN ĐỔI CÁCH MỞ ĐẦU ===
- Frame đầu batch tiếp tục câu kể cuối và sự kiện đã xảy ra; không mở lại cuộc chiến hay giới thiệu lại nhân vật.
- Mỗi frame nối đúng hành động, phản ứng hoặc kết quả của frame trước khi dữ kiện cho phép. Không tự bịa nguyên nhân, kết quả hay động cơ để nối câu.
- Giữ cách gọi cùng một nhân vật xuyên frame. Khi hai nhân vật cùng hiện diện, dùng tên hoặc vai trò rõ ràng thay vì đổi qua lại các đại từ mơ hồ.
- Đổi góc máy, cận cảnh hoặc phản ứng trong cùng địa điểm không phải đổi cảnh. Chỉ dùng lời chuyển cảnh khi dữ kiện xác nhận đổi địa điểm/thời gian.
- Mốc thời gian lùi về quá khứ phải dẫn là hồi tưởng (ví dụ: "Nửa tiếng trước..."); không viết thành thời gian trôi về phía trước.
- Có thể lặp tên nhân vật hoặc từ nối nếu cần để rõ chủ thể và giữ mạch; không hy sinh liên kết chỉ để tránh trùng mở đầu.
- Mọi text truyện bắt buộc, kể cả system/caption, giữ nguyên văn và dấu câu gốc; quy tắc làm đẹp câu trích dẫn không được sửa OCR.

=== OUTPUT JSON DUY NHẤT ===
{{"scripts": [{{"frame_index": <int>, "tts_script": "...", "speaker": "<tên người nói chính>"}}]}}
Đủ số frame theo đúng thứ tự đã cấp. Chỉ trả về JSON."#;

/// Call 2 — viết script cho CẢ batch trong một request.
pub struct BatchNarrator {
    client: Client,
    timeout: Duration,
}

impl BatchNarrator {
    pub fn new(client: Client, timeout_secs: u64) -> Self {
        Self {
            client,
            timeout: Duration::from_secs(timeout_secs),
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn write_batch(
        &self,
        targets: &[TierTarget],
        tracker: Option<&super::router::TierHealthTracker>,
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        previous_events: &[String],
        session_id: &str,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
    ) -> Result<HashMap<usize, String>> {
        if frames.is_empty() {
            return Ok(HashMap::new());
        }

        let messages = self.build_messages(frames, pack, arc_guidance, previous_events);
        let dynamic_max_tokens = (frames.len() * 1000).max(5000).min(16000) as u32;
        let batch_len = frames.len();

        let (raw, tier) = chat_complete_tiered_with_validator(
            &self.client,
            targets,
            tracker,
            Duration::from_secs(super::router::DEFAULT_TIER_COOLDOWN_SECS),
            &messages,
            Some(session_id),
            self.timeout.as_secs(),
            Some(dynamic_max_tokens),
            |raw| {
                let scripts = parse_scripts(raw);
                if scripts.is_empty() {
                    return Err(anyhow!("Narrator trả về JSON rỗng hoặc không parse được"));
                }
                if scripts.len() < batch_len {
                    let has_all_items = parse_json_object(raw).and_then(|d| {
                        d.get("scripts").and_then(|v| v.as_array()).map(|a| a.len()).or_else(|| d.as_array().map(|a| a.len()))
                    }).unwrap_or(0);
                    if has_all_items < batch_len {
                        return Err(anyhow!("Narrator chỉ viết được {}/{} frame (bị cụt)", scripts.len(), batch_len));
                    }
                }
                for f in frames {
                    if !scripts.contains_key(&f.frame_index) {
                        let has_all_items = parse_json_object(raw).and_then(|d| {
                            d.get("scripts").and_then(|v| v.as_array()).map(|a| a.len()).or_else(|| d.as_array().map(|a| a.len()))
                        }).unwrap_or(0);
                        if has_all_items != batch_len {
                            return Err(anyhow!("Narrator thiếu lời kể cho frame_index {}", f.frame_index));
                        }
                    }
                }
                Ok(())
            },
            on_fallback,
        )
        .await?;

        log::info!("v2.narrator.completed batch={} tier={}", frames.len(), tier);

        let mut scripts = parse_scripts(&raw);
        if frames.iter().any(|f| !scripts.contains_key(&f.frame_index)) {
            if let Some(data) = parse_json_object(&raw) {
                let raw_arr = data.get("scripts").and_then(|v| v.as_array()).or_else(|| data.as_array());
                if let Some(arr) = raw_arr {
                    if arr.len() == frames.len() {
                        for (i, f) in frames.iter().enumerate() {
                            let text = extract_script(&arr[i]);
                            if !text.is_empty() {
                                scripts.insert(f.frame_index, text);
                            }
                        }
                    }
                }
            }
        }

        Ok(scripts)
    }

    fn build_messages(
        &self,
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        previous_events: &[String],
    ) -> Vec<ChatMessage> {
        let system =
            NARRATOR_SYSTEM_PROMPT.replace("{max_chars}", &pack.max_script_chars.to_string());

        let mut user_text = String::new();

        let story_summary = pack.render_story_summary();
        if !story_summary.is_empty() {
            user_text.push_str(&format!("=== TÓM TẮT CỐT TRUYỆN CHÍNH ===\n{story_summary}\n\n"));
        }

        let tone_style = pack.render_tone_style();
        if !tone_style.is_empty() {
            user_text.push_str(&format!("=== GIỌNG VĂN BỘ TRUYỆN (giữ đúng giọng này) ===\n{tone_style}\n\n"));
        }

        let world = pack.render_world_notes();
        if !world.is_empty() {
            user_text.push_str(&format!("=== THẾ GIỚI QUAN ===\n{}\n\n", super::context_pack::cap_text(&world, 800)));
        }

        let lore = pack.render_lore();
        if !lore.is_empty() {
            user_text.push_str(&format!("=== LORE BỔ SUNG ===\n{lore}\n\n"));
        }

        user_text.push_str(&format!("=== CHARACTER BIBLE (QUY TẮC XƯNG HÔ CỦA BỘ TRUYỆN NÀY) ===\n{}\n", pack.render_bible()));

        let summary = pack.render_summary_tail(2000);
        if !summary.is_empty() {
            user_text.push_str(&format!("\n=== DIỄN BIẾN TRƯỚC ĐÓ ===\n{summary}\n"));
        }

        let recent = pack.render_recent_narrations(3);
        if !recent.is_empty() {
            user_text.push_str(&format!("\n=== CÂU KỂ CUỐI (nối mạch liền từ đây) ===\n{recent}\n"));
        }

        if !pack.banned_openings.is_empty() {
            user_text.push_str(
                "\n=== CÁC MỞ ĐẦU VỪA DÙNG (tránh lặp máy móc, ưu tiên nối mạch) ===\n",
            );
            let start = pack.banned_openings.len().saturating_sub(10);
            for op in &pack.banned_openings[start..] {
                user_text.push_str(&format!("- {op}\n"));
            }
        }

        if !arc_guidance.is_empty() {
            user_text.push_str("\n=== Ý ĐỒ PHÂN CẢNH (ANALYST CHỈ ĐẠO) ===\n");
            for line in arc_guidance {
                user_text.push_str(&format!("- {line}\n"));
            }
        }

        user_text.push_str("\n=== DỮ KIỆN TỪNG FRAME (viết theo thứ tự này) ===\n");
        for ev in frames {
            user_text.push_str(&render_frame_block(ev));
        }

        if !previous_events.is_empty() {
            user_text.push_str("\n=== SỰ KIỆN NGAY TRƯỚC BATCH (ĐÃ XẢY RA, nối tiếp từ đây) ===\n");
            for e in &previous_events[previous_events.len().saturating_sub(3)..] {
                user_text.push_str(&format!("- {e}\n"));
            }
        }

        vec![ChatMessage::system(system), ChatMessage::user_text(user_text)]
    }
}

fn render_frame_block(ev: &FrameEvidence) -> String {
    let mut block = format!("--- FRAME {} ---\n", ev.frame_index);

    match ev.scene_transition.as_str() {
        "scene_break" => block.push_str("Nhãn: [CHUYỂN CẢNH]\n"),
        "time_skip" => block.push_str("Nhãn: [NHẢY THỜI GIAN]\n"),
        _ => {}
    }

    if !ev.visual_event.is_empty() {
        block.push_str(&format!("Sự kiện: {}\n", ev.visual_event));
    }
    if !ev.location.is_empty() {
        block.push_str(&format!("Bối cảnh: {}\n", ev.location));
    }
    if !ev.emotion.is_empty() {
        block.push_str(&format!("Cảm xúc: {}\n", ev.emotion));
    }
    if !ev.characters_visible.is_empty() {
        block.push_str(&format!(
            "Nhân vật: {}\n",
            ev.characters_visible.join(", ")
        ));
    }

    let must = ev.must_include_lines();
    if !must.is_empty() {
        block.push_str(&format!(
            "Text truyện bắt buộc (BẮT BUỘC đưa đủ 100% {} mục vào script, giữ nguyên văn trong ngoặc kép \"\", CẤM bỏ sót, CẤM tóm tắt):\n",
            must.len()
        ));
        for (i, m) in must.iter().enumerate() {
            let tag = match m.kind.as_str() {
                "inner_thought" => "Suy nghĩ",
                "narration" => "Lời dẫn truyện",
                "system" => "Chữ hệ thống",
                _ => "Thoại",
            };
            let speaker = if m.speaker.is_empty() { "?" } else { &m.speaker };
            block.push_str(&format!("  {}. {tag} [{speaker}]: \"{}\"\n", i + 1, m.text));
        }
    }

    block
}

fn extract_fid(item: &serde_json::Value) -> Option<usize> {
    item.get("frame_index")
        .or_else(|| item.get("frame"))
        .or_else(|| item.get("index"))
        .and_then(|v| {
            v.as_u64()
                .map(|u| u as usize)
                .or_else(|| v.as_str().and_then(|s| s.trim().parse().ok()))
        })
}

fn extract_script(item: &serde_json::Value) -> String {
    for key in &["tts_script", "script", "narration", "text", "content"] {
        if let Some(s) = item.get(*key).and_then(|v| v.as_str()) {
            let t = s.trim();
            if !t.is_empty() {
                return t.to_string();
            }
        }
    }
    String::new()
}

/// Parse JSON trả về thành map {frame_index: tts_script}.
pub fn parse_scripts(raw: &str) -> HashMap<usize, String> {
    let Some(data) = parse_json_object(raw) else {
        warn!(
            "v2.narrator.parse_failed raw_head={:?}",
            raw.chars().take(300).collect::<String>()
        );
        return HashMap::new();
    };

    let mut scripts = HashMap::new();
    let raw_arr = data
        .get("scripts")
        .and_then(|v| v.as_array())
        .or_else(|| data.as_array());

    if let Some(arr) = raw_arr {
        for item in arr {
            let Some(fid) = extract_fid(item) else {
                continue;
            };
            let text = extract_script(item);
            if !text.is_empty() {
                scripts.insert(fid, text);
            }
        }
    }
    scripts
}

/// Fallback khi Narrator fail hoàn toàn: trích thoại trần + sự kiện, không nhả tag hệ thống.
pub fn fallback_scripts(frames: &[FrameEvidence]) -> HashMap<usize, String> {
    frames
        .iter()
        .map(|ev| {
            let quotes: Vec<String> = ev
                .must_include_lines()
                .iter()
                .filter(|m| !m.text.is_empty() && !has_foreign_script(&m.text))
                .map(|m| {
                    let speaker = m.speaker.trim();
                    if !speaker.is_empty() && speaker != "unknown_speaker" && speaker != "?" {
                        if m.kind == "inner_thought" {
                            format!("{speaker} thầm nghĩ: \"{}\"", m.text)
                        } else {
                            format!("{speaker} nói: \"{}\"", m.text)
                        }
                    } else {
                        format!("\"{}\"", m.text)
                    }
                })
                .collect();

            let mut visual = scrub_foreign_script(ev.visual_event.trim());
            if visual.is_empty() {
                let loc = scrub_foreign_script(ev.location.trim());
                let emo = scrub_foreign_script(ev.emotion.trim());
                if !loc.is_empty() {
                    visual = format!("Khung cảnh tại {loc}");
                } else if !ev.characters_visible.is_empty() {
                    visual = format!("Sự xuất hiện của {}", ev.characters_visible.join(", "));
                } else if !emo.is_empty() {
                    visual = format!("Bầu không khí {emo}");
                } else {
                    visual = "Khung cảnh tiếp diễn phân đoạn truyện.".to_string();
                }
            }

            let text = if quotes.is_empty() {
                visual
            } else if !visual.is_empty() {
                format!("{}. {}", visual, quotes.join(" "))
            } else {
                quotes.join(" ")
            };

            (ev.frame_index, text)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn previous_batch_is_past_context_and_keeps_latest_events() {
        let narrator = BatchNarrator::new(Client::new(), 30);
        let pack = ContextPack {
            recent_narrations: vec!["The attack lands.".into()],
            ..Default::default()
        };
        let events = vec!["oldest".into(), "attack".into(), "impact".into(), "reaction".into()];
        let messages = narrator.build_messages(&[], &pack, &[], &events);
        let super::super::ai_call::MessageContent::Text(text) = &messages[1].content else {
            panic!("expected text context");
        };
        assert!(text.contains("ĐÃ XẢY RA"));
        assert!(text.contains("The attack lands."));
        assert!(text.contains("- reaction"));
        assert!(!text.contains("oldest"));
        assert!(!text.contains("PREVIEW"));
    }

    #[test]
    fn test_parse_scripts_valid() {
        let raw = r#"{"scripts": [{"frame_index": 3, "tts_script": "Hắn quát: \"Đứng lại!\""}]}"#;
        let out = parse_scripts(raw);
        assert_eq!(out.get(&3).unwrap(), "Hắn quát: \"Đứng lại!\"");
    }

    #[test]
    fn test_parse_scripts_fenced_and_garbage_entries() {
        let raw = "```json\n{\"scripts\": [{\"frame_index\": \"x\"}, {\"frame_index\": 5}, {\"frame_index\": 6, \"tts_script\": \"  \"}]}\n```";
        let out = parse_scripts(raw);
        assert!(out.is_empty());
    }
}
