use anyhow::{anyhow, Result};
use log::warn;
use reqwest::Client;
use std::collections::HashMap;
use std::time::Duration;

use super::ai_call::ChatMessage;
use super::context_pack::ContextPack;
use super::json_parse::parse_json_object;
use super::router::{chat_complete_tiered_with_validator, TierTarget};
use super::types::{has_foreign_script, FrameEvidence};

pub const NARRATOR_SYSTEM_PROMPT: &str = r#"Bạn là Biên kịch recap YouTube triệu view: KỊCH TÍNH, DỒN DẬP, CUỐN HÚT.
Nhận dữ kiện JSON của MỘT LOẠT frame liên tiếp + Character Bible + CÂU KỂ CUỐI.
NHIỆM VỤ: viết tts_script cho TẤT CẢ frame trong MỘT lần — cả chuỗi phải liền mạch như một người kể chuyện duy nhất đang kể dồn dập.

=== LUẬT SỐ 1 — XỬ LÝ THOẠI & THÁN TỪ (CỰC KỲ QUAN TRỌNG) ===
- THOẠI CÓ NGHĨA (trong mục "Thoại bắt buộc"): Đưa vào script bọc ngoặc kép "". Có thể chuốt nhẹ lời thoại cho thuần Việt tự nhiên, đúng giọng điệu nhân vật nhưng BẮT BUỘC giữ nguyên ý nghĩa gốc. Lồng câu dẫn sinh động (gằn giọng, quát lớn, thì thào...).
- THÁN TỪ, TIẾNG THỞ, TIẾNG KÊU ("Ư!", "Hộc!", "Haizz", "Khụ!", "Hừ!", "A...", "!!", "?!"): TUYỆT ĐỐI KHÔNG đọc nguyên văn thành lời thoại thô như: hắn nói: "Ư!" hay thốt lên: "!!". HÃY CHUYỂN HÓA THÀNH CÂU VĂN HÀNH ĐỘNG/CẢM XÚC MƯỢT MÀ.
  * "Haizz" -> "buông một tiếng thở dài ngao ngán", "bất lực lắc đầu thở dài"
  * "Hộc!" / "Khụ!" / "Ư!" -> "hộc lên một ngụm máu", "ôm ngực thở dốc đau đớn", "giật thót mình nghẹn giọng"
  * "Hừ!" -> "hừ lạnh một tiếng khinh bỉ", "gằn giọng đầy sát khí"
  * "!!", "?!" -> "đồng tử co rút cực độ", "chết lặng vì kinh hãi", "sững sờ không tin vào mắt mình"
- Nhiều thoại trong 1 frame: giữ đủ tất cả theo thứ tự đọc tranh, mỗi thoại kèm động từ dẫn riêng, KHÔNG dồn thành một câu chạy dài vô tận.

=== 3 CHẾ ĐỘ THEO FRAME ===
1. Có thoại / suy nghĩ: đưa thoại vào "", lồng câu dẫn ngắn (5-12 từ) gắn hành động/cảm xúc. VD: Hắn nhếch mép gằn giọng: "Ngươi thoát được sao?"
2. Hành động / chiến đấu / thán từ: 1-2 câu (mỗi câu 10-18 từ), động từ mạnh, miêu tả trạng thái và nhịp dồn dập.
3. Bối cảnh / system / caption: tóm ý tự nhiên thành 1 cụm từ hoặc câu bối cảnh mượt.

=== TỪ NỐI & CHUYỂN CẢNH ===
- ƯU TIÊN SỐ 1: MỞ ĐẦU BẰNG HÀNH ĐỘNG/BIỂU CẢM TRỰC TIẾP ("Ngón tay khẽ co lại...", "Mồ hôi rơi xuống..."). Từ nối chỉ dùng khi thật sự cần chuyển mạch.
- TỪ NỐI TRONG FRAME: phong phú động từ dẫn thoại — "gằn giọng", "thều thào", "ngắt lời", "rú lên", "nheo mắt", "cười lạnh"... KHÔNG lặp cùng một động từ dẫn ở 2 frame liền.
- TỪ NỐI GIỮA CÁC FRAME: tự chế trạng ngữ THEO BỐI CẢNH cụ thể của tranh (thời gian, không gian, âm thanh, ánh sáng...) thay vì xoay vòng vài cụm sáo. Nếu danh sách "CÁC MỞ ĐẦU VỪA DÙNG" được cấp bên dưới -> TUYỆT ĐỐI KHÔNG dùng lại chúng, kể cả biến thể gần giống.
- NGẮT CẢNH: frame có nhãn [CHUYỂN CẢNH] -> MỞ ĐẦU bằng cụm đổi bối cảnh ("Tại một nơi khác...", "Ở phía xa, ...", "Quay lại với ..."). Nhãn [NHẢY THỜI GIAN] -> mở đầu bằng cụm thời gian ("Đôi mắt nhắm mở đã là ngày hôm sau...", "Vài canh giờ sau...").
- CÁCH GỌI NHÂN VẬT: tuân thủ nghiêm ngặt Giới tính và Cách xưng hô trong Character Bible (CẤM gọi nhân vật nữ là "hắn/gã", dùng đúng "nàng/cô ấy/tiểu thư"); chưa unlock chỉ dùng danh xưng ("kẻ bí ẩn", "người áo đen", "gã", "cô gái", "ông lão"); luân phiên danh xưng cho tự nhiên; CẤM ID kỹ thuật và CẤM spoil tên/tương lai.

=== CHỐNG SPOIL & GIỌNG VĂN ===
- Chỉ kể điều frame hiện tại thấy được.
- Dữ kiện FACT -> khẳng định dứt khoát; suy luận -> giọng mềm ("dường như", "có vẻ").

=== TỰ KIỂM TRA TRƯỚC KHI TRẢ LỜI ===
(a) Thoại bắt buộc có nghĩa nằm trọn vẹn trong ngoặc kép;
(b) Tuyệt đối không còn ngoặc kép vô nghĩa như "!!", "?!", "……", "Ư!", "Haizz";
(c) Không 2 frame liên tiếp mở đầu cùng từ/cùng kiểu;
(d) Không lọt tên chưa unlock hay ID kỹ thuật;
(e) Frame [CHUYỂN CẢNH]/[NHẢY THỜI GIAN] đã dùng đúng cụm chuyển cảnh;
(f) Mỗi script 1-3 câu, không quá {max_chars} ký tự.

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
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        lookahead_events: &[String],
    ) -> Result<HashMap<usize, String>> {
        if frames.is_empty() {
            return Ok(HashMap::new());
        }

        let messages = self.build_messages(frames, pack, arc_guidance, lookahead_events);
        let dynamic_max_tokens = (frames.len() * 1000).max(5000).min(16000) as u32;
        let batch_len = frames.len();

        let (raw, _tier) = chat_complete_tiered_with_validator(
            &self.client,
            targets,
            &messages,
            self.timeout.as_secs(),
            Some(dynamic_max_tokens),
            |raw| {
                let scripts = parse_scripts(raw);
                if scripts.is_empty() {
                    return Err(anyhow!("Narrator trả về JSON rỗng hoặc không parse được"));
                }
                if scripts.len() < batch_len {
                    return Err(anyhow!("Narrator chỉ viết được {}/{} frame (bị cụt)", scripts.len(), batch_len));
                }
                for f in frames {
                    if !scripts.contains_key(&f.frame_index) {
                        return Err(anyhow!("Narrator thiếu lời kể cho frame_index {}", f.frame_index));
                    }
                }
                Ok(())
            },
        )
        .await?;

        Ok(parse_scripts(&raw))
    }

    fn build_messages(
        &self,
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        lookahead_events: &[String],
    ) -> Vec<ChatMessage> {
        let system =
            NARRATOR_SYSTEM_PROMPT.replace("{max_chars}", &pack.max_script_chars.to_string());

        let mut user_text = String::new();

        let story_summary = pack.render_story_summary();
        if !story_summary.is_empty() {
            user_text.push_str(&format!("=== TÓM TẮT CỐT TRUYỆN CHÍNH ===\n{story_summary}\n\n"));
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
                "\n=== CÁC MỞ ĐẦU VỪA DÙNG (TUYỆT ĐỐI KHÔNG DÙNG LẠI, KỂ CẢ BIẾN THỂ) ===\n",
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

        if !lookahead_events.is_empty() {
            user_text.push_str(
                "\n=== FRAME TIẾP THEO (PREVIEW — chỉ để cài mồi, CHỚ kể tới) ===\n",
            );
            for e in lookahead_events.iter().take(3) {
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
        block.push_str("Thoại bắt buộc (đưa nguyên văn vào ngoặc kép):\n");
        for m in &must {
            let tag = if m.kind == "inner_thought" { "Suy nghĩ" } else { "Thoại" };
            let speaker = if m.speaker.is_empty() { "?" } else { &m.speaker };
            block.push_str(&format!("  - {tag} [{speaker}]: \"{}\"\n", m.text));
        }
    }

    let context_texts: Vec<String> = ev
        .ocr_typed
        .iter()
        .filter(|o| o.kind == "narration" || o.kind == "system")
        .map(|o| o.text.clone())
        .take(3)
        .collect();
    if !context_texts.is_empty() {
        block.push_str(&format!("Chữ bối cảnh (tóm ý): {}\n", context_texts.join("; ")));
    }

    block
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
    if let Some(arr) = data.get("scripts").and_then(|v| v.as_array()) {
        for item in arr {
            let Some(fid) = item.get("frame_index").and_then(|v| v.as_u64()) else {
                continue;
            };
            let text = item
                .get("tts_script")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_string();
            if !text.is_empty() {
                scripts.insert(fid as usize, text);
            }
        }
    } else if let Some(arr) = data.as_array() {
        // Model trả về mảng trực tiếp thay vì object {"scripts": [...]}
        for item in arr {
            let Some(fid) = item.get("frame_index").and_then(|v| v.as_u64()) else {
                continue;
            };
            let text = item
                .get("tts_script")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_string();
            if !text.is_empty() {
                scripts.insert(fid as usize, text);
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

            let text = if quotes.is_empty() {
                ev.visual_event.trim().to_string()
            } else if !ev.visual_event.trim().is_empty() {
                format!("{}. {}", ev.visual_event.trim(), quotes.join(" "))
            } else {
                quotes.join(" ")
            };

            (ev.frame_index, text)
        })
        .filter(|(_, t)| !t.is_empty())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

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
