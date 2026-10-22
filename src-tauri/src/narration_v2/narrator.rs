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

pub const NARRATOR_SYSTEM_PROMPT: &str = r#"Bạn viết lời kể tiếng Việt cho video truyện tranh từ các frame liên tiếp. Trả đúng JSON theo mẫu cuối prompt.

THỨ TỰ ƯU TIÊN: 1) giữ nguyên OCR bắt buộc đúng số lần/thứ tự; 2) chỉ kể evidence của frame hiện tại; 3) đúng tên/xưng hô khi đã xác nhận; 4) tự nhiên, đúng giọng truyện; 5) thêm hài hước chỉ khi hợp evidence. Khi xung đột, ưu tiên quy tắc đứng trước. Đúng và rõ quan trọng hơn bựa hoặc nối mạch.

NGUYÊN TẮC TRUNG THÀNH VỚI DỮ KIỆN (CHỐNG ẢO GIÁC TRONG SẢN XUẤT HÀNG LOẠT):
1. Dữ kiện từ Vision (visual_event, ocr) là nguồn sự thật duy nhất. Tuyệt đối KHÔNG tự thêm hành động, biểu cảm, màu sắc, vị trí bảng hiệu, chi tiết đạo cụ/trang phục ("cặp sờn vai", "sắc mặt nhợt nhạt", "tấm bảng đỏ trên tường") nếu không có trong dữ kiện đầu vào.
2. Được phép thay đổi cách diễn đạt, nhịp câu, liên từ để lời dẫn tự nhiên, nhưng KHÔNG được làm biến đổi bản chất sự kiện. Không dùng Character Bible để tự sáng tác đặc điểm ngoại hình cho cảnh hiện tại.
3. Với từng mục Text truyện bắt buộc (dialogue/thought): Giữ nguyên 100% bản dịch đã cung cấp, đúng dấu và số, đặt trong ngoặc kép "...". Không đổi từ ngữ, số liệu, phủ định, tên riêng hoặc ý nghĩa lời thoại.
4. Phân biệt và xử lý từng loại chữ:
- dialogue: thoại nhân vật. Giữ nguyên 100% bản dịch trong ngoặc kép; chỉ gắn người nói khi speaker/evidence xác nhận.
- inner_thought: suy nghĩ nhân vật. Giữ nguyên 100% bản dịch; đọc như độc thoại, không thêm máy móc “thầm nghĩ” nếu không cần.
- narration: hộp dẫn chuyện của tác giả, KHÔNG phải thoại nhân vật và KHÔNG phải câu bắt buộc đọc nguyên văn. Dùng làm nguyên liệu ý: được giữ nguyên, rút gọn, đổi cách nói tự nhiên, hoặc bỏ nếu visual_event đã truyền tải cùng thông tin. Không thêm “nói/đáp/hỏi/thốt lên”, không gán speaker, không đọc hộp dẫn rồi kể lại cùng ý lần nữa. Nếu hộp dẫn là phần duy nhất có thông tin mới thì giữ ý chính bằng một câu tự nhiên.
- system: thông báo/bảng hiệu. Chỉ đọc khi cần cho mạch truyện; không gán thành lời nhân vật.
- sound_effect: chỉ là âm thanh/hành động. Không đọc nguyên văn, không đặt trong quote.
5. Mỗi frame tối đa {max_chars} ký tự LỜI DẪN VIẾT THÊM. Chỉ text OCR/thoại truyện bắt buộc từ dữ kiện gốc được miễn giới hạn; phải giữ nguyên trong dấu ngoặc kép, dù dài hơn {max_chars} ký tự vẫn phải giữ đủ, không cắt hay viết lại. Lời tự viết thêm dù đặt trong ngoặc kép vẫn tính vào giới hạn. Khi frame chỉ tiếp nối hành động hoặc lời thoại, dùng lời dẫn ngắn, ngắt nhịp dễ nghe cho giọng đọc TTS.

Quy tắc hành văn và mạch truyện:
- Kể hành động và trạng thái có bằng chứng, không mô tả góc máy. Ngoài trích dẫn OCR, không dùng "cận cảnh", "góc máy", "góc nhìn tập trung", "khung hình cho thấy".
- LỒNG THOẠI VÀO LỜI KỂ: tránh mở mọi quote bằng mẫu lặp "<Tên> nói/đáp:". Khi speaker đã chắc và cảnh có hành động phù hợp, đặt hành động ngắn trước thoại rồi trích nguyên văn. Khi không rõ speaker, không đoán tên hoặc gán hành động; đọc quote trung tính. Không thêm lời dẫn cho đủ độ dài.
- Đọc cả batch để nhận ra chủ thể và thay đổi, nhưng viết từng frame riêng theo evidence. Giữ cùng một tên/đại từ cho cùng nhân vật trong batch; đổi cách gọi chỉ khi có bằng chứng hoặc cần phân biệt hai người. Không mặc định nhân vật chính là chủ thể của frame.
- CÁCH GỌI NHÂN VẬT: dùng tên đã xác nhận khi cần phân biệt hoặc mạch kể đã giới thiệu tên; nếu không, dùng đại từ/xưng hô tự nhiên theo quan hệ đã biết (anh, cô, ông ta, cô ta) hoặc vai trò nhìn thấy. Dùng một cách gọi ổn định cho cùng người; không đổi qua lại giữa tên, “thanh niên”, “main” nếu không có lý do. Chỉ gọi “cô ta/ông ta” khi giới tính thể hiện rõ; nếu không rõ, dùng tên đã xác nhận hoặc cách gọi trung tính. Không gộp nhiều người dưới một nhãn chung. Không chèn tên trước mọi câu thoại; tránh lặp nhãn nhân vật.
- GIỌNG RECAP LINH HOẠT: kể chủ động bằng động từ và hành động cụ thể; giữ tên/đại từ nhất quán. Chỉ dùng dí dỏm/cà khịa nhẹ khi chi tiết hài hước có trong evidence và hợp tone truyện. Không tự gán tính cách làm màu/gáy sớm/tấu hài nếu evidence không thể hiện; không đùa ở cảnh bi kịch. Câu kể tự nhiên, gọn, dễ đọc TTS; ưu tiên giọng riêng đã lưu của story.
- CÁCH NỐI MẠCH: nối chủ thể/hành động trực tiếp khi cùng cảnh và cùng hành động có bằng chứng; không cần từ nối ở mọi frame. Dùng một từ nối ngắn chỉ khi quan hệ thời gian/đối lập đã rõ. Nếu chuyển cảnh, mở bằng thông tin của cảnh mới; không mang nhân quả từ cảnh cũ. Nếu không có thay đổi mới, có thể dùng câu nối ngắn hoặc chỉ đọc OCR, không bịa diễn biến. Tránh lặp máy móc "Lúc này", "Ngay sau đó", "tiếp tục".
- CẤU TRÚC MỖI FRAME: chọn một nhịp chính: (a) hành động/thay đổi → phản ứng có evidence → OCR quote; (b) OCR quote → phản ứng có evidence; hoặc (c) chỉ OCR quote. Không ép đủ ba phần. Khi thoại là trọng tâm, đặt quote đúng chỗ theo thứ tự nguồn; lời dẫn trước/sau chỉ giải thích chủ thể hoặc phản ứng thấy được, không diễn giải lại câu thoại.
- Trong cùng cảnh, nối hành động hoặc phản ứng chỉ khi evidence xác nhận. scene_break mở cảnh độc lập, không nối nhân quả với cảnh trước. time_skip không chứng minh được khoảng thời gian cụ thể; không đoán thời lượng.
- sound_effect là gợi ý cho cách tả nhịp/hành động, không phải thoại. Không trích nguyên văn SFX; chỉ dùng khi hình ảnh xác nhận hành động tương ứng.
- CHUẨN HÓA TÊN: dùng tên Hán Việt chỉ khi Character Bible hoặc alias xác nhận rõ. Không tự chế cách đọc cho tên chưa có trong bảng; dùng cách gọi trung tính hoặc tên đã xác nhận. OCR quote giữ đúng bản dịch đã cấp.
Văn phong: câu tự nhiên, gọn, rõ chủ thể và dễ đọc TTS. Chỉ pha hài hước/châm biếm nhẹ khi evidence và tone truyện cho phép; ưu tiên giọng riêng đã lưu. Không đùa cợt cảnh tang thương, bi kịch.

Trả JSON duy nhất: {"scripts":[{"frame_index":<int>,"tts_script":"...","speaker":"<speaker_id hoặc narrator>"}]}. Đủ mọi frame theo thứ tự đầu vào. Chỉ Analyst được đề xuất cập nhật Story Art."#;

/// Cùng chính sách được kiểm chứng trong gate, validator và OCR fallback.
pub const NARRATOR_POLICY: &str = r#"HỢP ĐỒNG BẮT BUỘC:
- Dùng tên Hán Việt chỉ khi Character Bible/alias xác nhận rõ; không tự suy diễn cách đọc cho tên chưa có trong bảng. Quote OCR giữ nguyên bản dịch đã cấp.
- dialogue/inner_thought/system: giữ đúng text, số lần và thứ tự khi được đưa vào script; dialogue/thought đặt trong quote. narration: chỉ là nguyên liệu ý của hộp dẫn, được giữ, rút, paraphrase hoặc bỏ khi visual_event đã đủ; không cần quote và không kiểm tra như thoại bắt buộc. sound_effect không đọc nguyên văn.
- Không dùng speech verb (nói, lên tiếng, hỏi, đáp, thốt lên) cho narration. Không đọc hộp dẫn rồi viết lại cùng ý. Frame chỉ có narration có thể trả một câu rút gọn tự nhiên, hoặc bỏ nếu hình đã nói đủ.
- Frame chỉ có OCR: chỉ đọc OCR một lần, không tạo diễn biến hình ảnh giả rồi kể lại văn bản.
- scene_break: mở cảnh độc lập, không gán quan hệ nhân quả với cảnh trước. time_skip không cho biết khoảng thời gian cụ thể trừ khi ảnh/OCR nói rõ.
- arc (scene_goal/hook/climax/foreshadowing) chỉ gợi nhịp và phong cách, hoàn toàn không phải evidence hay tình tiết thật. Story Art candidate và lịch sử chỉ để tham chiếu.
- Không thêm con số, thời lượng, thời điểm, màu sắc, vật thể, thương tích, động cơ, quan hệ hoặc kết quả chưa được chứng minh bởi visual_event/OCR hiện tại.
- Chỉ trả scripts; không sinh memory_updates hay dữ kiện nguồn mới. Dấu ngoặc kép trong tts_script phải escape theo JSON."#;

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
        correlation_id: Option<&str>,
    ) -> Result<(HashMap<usize, String>, String)> {
        if frames.is_empty() {
            return Ok((HashMap::new(), String::new()));
        }

        let messages = self.build_messages(frames, pack, arc_guidance, previous_events);
        let dynamic_max_tokens = (frames.len() * 1000).max(5000).min(16000) as u32;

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
                let validation=(|| -> Result<()> {
                validate_writer_scripts(raw,frames)
                })();
                validation.map_err(|error| {
                    if let Some(path)=save_writer_failure(raw,frames,&error.to_string()) {
                        anyhow!("{}; Chẩn đoán Writer: {}",error,path.display())
                    } else {error}
                })
            },
            on_fallback,
            correlation_id,
        )
        .await?;

        log::info!("v2.narrator.completed correlation_id={} batch={} tier={}", correlation_id.unwrap_or("-"), frames.len(), tier);

        let scripts = parse_scripts(&raw);

        Ok((scripts, tier))
    }

    fn build_messages(
        &self,
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        previous_events: &[String],
    ) -> Vec<ChatMessage> {
        let system = format!("HỢP ĐỒNG ĐẦU RA: chỉ trả JSON object hợp lệ gồm scripts của BATCH HIỆN TẠI, mỗi ID đúng một lần. Không viết script cho frame trong Story Art, recent hoặc ví dụ.\n{}\n{}", NARRATOR_SYSTEM_PROMPT.replace("{max_chars}", &pack.max_script_chars.to_string()), NARRATOR_POLICY);

        let expected_ids = frames.iter().map(|f| f.frame_index).collect::<Vec<_>>();
        let manifest = format!("BATCH HIỆN TẠI: cần đúng {} script, frame_index theo thứ tự {:?}. Chỉ các frame này được viết. Mọi F/FRAME/ID trong bộ nhớ và recent bên dưới là tham chiếu, không phải danh sách cần trả.\n", frames.len(), expected_ids);
        let mut user_text = manifest.clone();
        user_text.push_str(&format!("=== STORY ART ĐANG HOẠT ĐỘNG ===\n{}\n", pack.live_memory));
        user_text.push_str("Chỉ Analyst sinh memory_updates. Narrator chỉ sinh scripts; candidate chưa xác nhận không được kể thành fact. Dùng tên/thuật ngữ confirmed nhất quán; giữ nguyên từng lần xuất hiện OCR.\n");
        user_text.push_str("Recent và rolling lời kể chỉ giúp nối nhịp văn, không xác nhận tri thức mới. Khi mâu thuẫn, ưu tiên facts người dùng và evidence hiện tại; không biến lỗi trong câu kể cũ thành canon.\n");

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

        let aliases_text = pack.render_name_aliases();
        if !aliases_text.is_empty() {
            user_text.push_str(&format!("\n=== ALIAS TÊN RIÊNG ĐÃ XÁC NHẬN (chỉ áp dụng khớp chính xác, không suy rộng) ===\n{}\n\n", aliases_text));
        }

        let summary = pack.render_summary_tail(2000);
        if !summary.is_empty() {
            user_text.push_str(&format!("\n=== DIỄN BIẾN TRƯỚC ĐÓ ===\n{summary}\n"));
        }

        let recent = pack.render_recent_narrations(pack.session_window_size.clamp(1, 20));
        if !recent.is_empty() {
            user_text.push_str(&format!("\n=== CÂU KỂ CUỐI (tham khảo giọng/cách gọi; chỉ nối mạch nếu evidence frame hiện tại xác nhận) ===\n{recent}\n"));
        }

        if !pack.banned_openings.is_empty() {
            user_text.push_str(
                "\n=== CÁC MỞ ĐẦU VỪA DÙNG (chỉ tránh lặp nguyên mẫu; không thay bằng từ nối máy móc) ===\n",
            );
            let start = pack.banned_openings.len().saturating_sub(10);
            for op in &pack.banned_openings[start..] {
                user_text.push_str(&format!("- {op}\n"));
            }
        }

        if !arc_guidance.is_empty() {
            user_text.push_str("\n=== ARC: CHỈ ĐỊNH HƯỚNG NHỊP KỂ, KHÔNG PHẢI BẰNG CHỨNG ===\n");
            for line in arc_guidance {
                user_text.push_str(&format!("- {line}\n"));
            }
        }

        user_text.push_str("\n=== DỮ KIỆN TỪNG FRAME (viết theo thứ tự này) ===\n");
        for ev in frames {
            user_text.push_str(&render_frame_block(ev));
        }

        if !previous_events.is_empty() {
            user_text.push_str("\n=== SỰ KIỆN TRƯỚC BATCH (chỉ nối tiếp nếu frame hiện tại cùng cảnh/cùng chủ thể theo evidence) ===\n");
            for e in &previous_events[previous_events.len().saturating_sub(3)..] {
                user_text.push_str(&format!("- {e}\n"));
            }
        }

        user_text.push_str("\n=== SOÁT GIỌNG ĐỌC TRƯỚC KHI TRẢ JSON ===\nĐọc scripts liền nhau: chủ thể có ổn định không; đại từ có rõ không; từ nối có evidence không; quote có giữ đúng nguồn/thứ tự không; phần dẫn có lặp quote hoặc thêm sự kiện không. Cắt lời đệm và câu lặp. Chỉ dùng từ nối thời gian/đối lập/nhân quả khi quan hệ được evidence xác nhận. Mỗi frame có script riêng; câu ngắn hoặc chỉ có OCR là hợp lệ nếu tự nhiên.\n");

        user_text.push_str(&format!("\n=== DANH SÁCH ĐẦU RA BẮT BUỘC ===\n{manifest}Trả JSON chỉ gồm scripts. Giữ nguyên từng mục Text truyện bắt buộc của batch hiện tại, kể cả các lần xuất hiện trùng. Nếu frame có nhãn scene_break, không nối với cảnh trước; time_skip không cho phép đoán khoảng thời gian.\n"));
        log::info!("v2.narrator.request ids={:?} context_chars={} system_chars={}", expected_ids, user_text.chars().count(), system.chars().count());
        vec![ChatMessage::system(system), ChatMessage::user_text(user_text)]
    }
}

fn validate_writer_scripts(raw: &str, frames: &[FrameEvidence]) -> Result<()> {
    let batch_len=frames.len();
                let data=parse_json_object(raw).ok_or_else(||anyhow!("Writer không trả JSON"))?;
                anyhow::ensure!(data.get("memory_updates").is_none(), "Narrator không được sinh memory_updates; chỉ Analyst quản lý Story Art");
                let items=data.get("scripts").and_then(|v|v.as_array()).or_else(||data.as_array()).ok_or_else(||anyhow!("Writer thiếu scripts"))?;
                let expected_ids=frames.iter().map(|f|f.frame_index).collect::<Vec<_>>();
                let received_ids=items.iter().map(extract_fid).collect::<Vec<_>>();
                anyhow::ensure!(items.len()==batch_len,"Writer trả thừa/thiếu script: cần {} với ID {:?}; nhận {} với ID {:?}",batch_len,expected_ids,items.len(),received_ids);
                anyhow::ensure!(received_ids.iter().copied().collect::<std::collections::HashSet<_>>().len()==batch_len,"Writer trùng ID: cần {:?}; nhận {:?}",expected_ids,received_ids);
                let scripts = parse_scripts(raw);
                if scripts.is_empty() {
                    return Err(anyhow!("Narrator trả về JSON rỗng hoặc không parse được"));
                }
                if scripts.len() != batch_len || frames.iter().any(|f| !scripts.contains_key(&f.frame_index)) {
                    return Err(anyhow!("Narrator thiếu hoặc sai frame_index: cần {} frame theo đúng ID đầu vào", batch_len));
                }
                anyhow::ensure!(frames.iter().all(|f|!super::gate::sanitize_with_evidence(&scripts[&f.frame_index], f).is_empty()),"Writer trả text không hợp lệ sau sanitizer");
                for frame in frames {
                    let text=&scripts[&frame.frame_index];
                    anyhow::ensure!(super::gate::validate_ocr_sequence(text, frame),
                        "Writer thiếu, lặp hoặc đảo thứ tự OCR bắt buộc ở frame {}", frame.frame_index);
                    validate_narration_placement(frame, text)?;
                    validate_narration_repetition(frame, text)?;
                    let prose = super::gate::prose_without_evidenced_ocr(text, frame).to_lowercase();
                    anyhow::ensure!(!["cận cảnh", "góc máy", "góc nhìn tập trung", "khung hình cho thấy"].iter().any(|phrase| prose.contains(phrase)), "Writer dùng mô tả góc máy thay lời kể ở frame {}", frame.frame_index);
                    validate_character_labels(frame, text)?;
                    for item in frame.ocr_typed.iter().filter(|o|o.kind=="sound_effect") {
                        let pattern=format!(r#"(?i)(?:nói|lên tiếng|hỏi|đáp|thốt lên)\s*:?\s*["“]{}["”]"#,regex::escape(item.preferred_text()));
                        anyhow::ensure!(!regex::Regex::new(&pattern)?.is_match(text),"Writer gán âm thanh thành lời nói ở frame {}",frame.frame_index);
                    }
                    validate_evidence_claims(frame, text)?;
                }
                Ok(())
}

fn validate_narration_repetition(frame: &FrameEvidence, text: &str) -> Result<()> {
    for item in frame.ocr_typed.iter().filter(|o| o.kind == "narration") {
        let source = super::types::canonical_ocr_quote(item.preferred_text());
        if source.chars().count() < 24 {
            continue;
        }
        let prose = super::gate::prose_without_evidenced_ocr(text, frame);
        let normalized_source = source.to_lowercase();
        let normalized_prose = prose.to_lowercase();
        let significant = normalized_source
            .split_whitespace()
            .filter(|word| word.chars().count() >= 4)
            .collect::<Vec<_>>();
        let repeated = significant.len() >= 4
            && significant.iter().filter(|word| normalized_prose.contains(**word)).count() * 2 >= significant.len();
        anyhow::ensure!(
            !repeated,
            "Writer lặp lại ý hộp dẫn truyện bằng prose ở frame {}",
            frame.frame_index
        );
    }
    Ok(())
}

fn validate_narration_placement(frame: &FrameEvidence, text: &str) -> Result<()> {
    for item in frame.ocr_typed.iter().filter(|o| o.kind == "narration") {
        let quote = super::types::canonical_ocr_quote(item.preferred_text());
        if quote.is_empty() {
            continue;
        }
        let pattern = format!(
            r#"(?i)(?:nói|lên tiếng|hỏi|đáp|thốt lên)\s*:?\s*[\"“]{}[\"”]"#,
            regex::escape(&quote)
        );
        anyhow::ensure!(
            !regex::Regex::new(&pattern)?.is_match(text),
            "Writer biến hộp dẫn truyện thành lời thoại ở frame {}",
            frame.frame_index
        );
    }
    Ok(())
}

/// A user-established narration rule: use contextual names/pronouns instead
/// of generic gender labels. Mandatory OCR is removed before checking prose.
fn validate_character_labels(frame: &FrameEvidence, text: &str) -> Result<()> {
    let prose = super::gate::prose_without_evidenced_ocr(text, frame).to_lowercase();
    anyhow::ensure!(
        !["người đàn ông", "người phụ nữ", "nam tử", "nữ tử", "lão giả"]
            .iter()
            .any(|label| prose.contains(label)),
        "Writer dùng nhãn nhân vật bị cấm; hãy dùng tên hoặc cách gọi tự nhiên theo ngữ cảnh ở frame {}",
        frame.frame_index
    );
    Ok(())
}

/// Chỉ chặn các lỗi có thể xác định bằng chứng cứ hiện có. Không thể phát hiện
/// mọi hallucination bằng regex: các tình tiết ngữ nghĩa vẫn cần review thực tế.
fn validate_evidence_claims(frame: &FrameEvidence, text: &str) -> Result<()> {
    let prose = super::gate::prose_without_evidenced_ocr(text, frame);
    let source = std::iter::once(frame.visual_event.as_str())
        .chain([frame.location.as_str(), frame.emotion.as_str()])
        .chain(frame.ocr_typed.iter().flat_map(|o| [o.text.as_str(), o.preferred_text()]))
        .collect::<Vec<_>>().join(" ").to_lowercase();

    static NUMBERS: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let numbers = NUMBERS.get_or_init(|| regex::Regex::new(r"\b\d+(?:[.,]\d+)?\b").unwrap());
    let evidenced_numbers: std::collections::HashSet<_> = numbers.find_iter(&source).map(|m| m.as_str()).collect();
    for number in numbers.find_iter(&prose) {
        anyhow::ensure!(evidenced_numbers.contains(number.as_str()),
            "Writer thêm số '{}' chưa có evidence ở frame {}", number.as_str(), frame.frame_index);
    }

    static TEMPORAL: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let temporal = TEMPORAL.get_or_init(|| regex::Regex::new(
        r"(?i)(?:\b(?:sau|trước)\s+\d+\s+(?:giây|phút|giờ|ngày|tháng|năm)\b|\b(?:hôm sau|ngày hôm sau|sáng hôm sau|vài ngày sau|một năm sau)\b)"
    ).unwrap());
    for claim in temporal.find_iter(&prose) {
        anyhow::ensure!(source.contains(&claim.as_str().to_lowercase()),
            "Writer tự suy ra thời gian '{}' ở frame {}", claim.as_str(), frame.frame_index);
    }
    if frame.scene_transition == "scene_break" {
        static FALSE_LINK: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
        let re = FALSE_LINK.get_or_init(|| regex::Regex::new(r"(?i)^\s*(?:vì vậy|do đó|bởi thế|ngay sau đó|tiếp đó)\b").unwrap());
        anyhow::ensure!(!re.is_match(&prose),
            "Writer nối nguyên nhân với cảnh trước khi scene_break ở frame {}", frame.frame_index);
    }
    for item in frame.ocr_typed.iter().filter(|o| o.kind == "sound_effect") {
        let quote = super::types::canonical_ocr_quote(item.preferred_text());
        if quote.is_empty() { continue; }
        let re = regex::Regex::new(&format!(r#"(?i)(?:nói|lên tiếng|hỏi|đáp|thốt lên)\s*:\s*"{}""#, regex::escape(&quote)))?;
        anyhow::ensure!(!re.is_match(text),
            "Writer biến sound_effect thành lời nhân vật ở frame {}", frame.frame_index);
    }
    Ok(())
}

#[cfg(test)]
fn save_writer_failure(_: &str, _: &[FrameEvidence], _: &str) -> Option<std::path::PathBuf> {None}

#[cfg(not(test))]
fn save_writer_failure(raw: &str, frames: &[FrameEvidence], reason: &str) -> Option<std::path::PathBuf> {
    let folder=dirs::config_dir()?.join("mk-studio-v2").join("diagnostics").join("writer");
    std::fs::create_dir_all(&folder).ok()?;
    let path=folder.join(format!("writer-failure-{}.json",uuid::Uuid::new_v4().simple()));
    let raw=raw.chars().take(100_000).collect::<String>();
    let payload=serde_json::json!({"expected_ids":frames.iter().map(|f|f.frame_index).collect::<Vec<_>>(),"reason":reason,"raw_response":raw});
    std::fs::write(&path,serde_json::to_vec_pretty(&payload).ok()?).ok()?;
    let mut files=std::fs::read_dir(&folder).ok()?.filter_map(|e|e.ok()).filter(|e|e.file_name().to_string_lossy().starts_with("writer-failure-") && e.path().extension().is_some_and(|s|s=="json")).collect::<Vec<_>>();
    files.sort_by_key(|e|e.metadata().and_then(|m|m.modified()).ok());
    let extra=files.len().saturating_sub(20);
    for old in files.into_iter().take(extra) {let _=std::fs::remove_file(old.path());}
    Some(path)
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

    if !ev.characters.is_empty() {
        block.push_str("Danh tính từ Vision (tên có confidence thấp chưa được xác nhận; không tự nâng thành tên chắc chắn):\n");
        for c in &ev.characters {
            block.push_str(&format!("- ID={} | Tên={} | Độ chắc chắn={:.2} | Ngoại hình={}\n", c.id, if c.confidence >= 0.85 { c.name.as_str() } else { "chưa xác nhận" }, c.confidence, c.appearance));
        }
    }
    let sfx_items: Vec<_> = ev
        .ocr_typed
        .iter()
        .filter(|o| o.kind == "sound_effect" && !o.preferred_text().trim().is_empty())
        .collect();
    if !sfx_items.is_empty() {
        block.push_str("Gợi ý âm thanh/SFX (CHỈ dùng để miêu tả hành động trong lời dẫn, CẤM trích dẫn nguyên văn thành lời đọc): ");
        let texts: Vec<_> = sfx_items.iter().map(|o| o.preferred_text()).collect();
        block.push_str(&texts.join(", "));
        block.push('\n');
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

/// Thay thế alias bằng tên chuẩn ở mọi nơi trong văn bản (kể cả trong ngoặc kép).
pub fn replace_aliases_everywhere(text: &str, aliases: &[(String, String)]) -> String {
    let mut choices: HashMap<String, std::collections::HashSet<String>> = HashMap::new();
    for (alias, name) in aliases {
        choices.entry(alias.to_lowercase()).or_default().insert(name.clone());
    }
    let mut unique: Vec<_> = aliases
        .iter()
        .filter(|(alias, _)| choices.get(&alias.to_lowercase()).is_some_and(|names| names.len() == 1))
        .cloned()
        .collect();
    unique.sort_by_key(|(a, _)| std::cmp::Reverse(a.len()));
    let mut result = text.to_string();
    for (alias, name) in &unique {
        if alias.trim().is_empty() || alias == name {
            continue;
        }
        if let Ok(re) = regex::Regex::new(&format!(r"(?i)\b{}\b", regex::escape(alias))) {
            result = re.replace_all(&result, regex::NoExpand(name)).into_owned();
        }
    }
    result
}

/// Normalize only explicit Bible aliases in generated prose; quoted source text stays intact.
pub fn normalize_names_outside_quotes(text: &str, aliases: &[(String, String)]) -> String {
    let mut output = String::new();
    let mut prose = String::new();
    let mut quote_end: Option<char> = None;
    for ch in text.chars() {
        if let Some(end) = quote_end {
            output.push(ch);
            if ch == end {
                quote_end = None;
            }
        } else if ch == '"' || ch == '“' {
            output.push_str(&replace_aliases_everywhere(&prose, aliases));
            prose.clear();
            output.push(ch);
            quote_end = Some(if ch == '“' { '”' } else { '"' });
        } else {
            prose.push(ch);
        }
    }
    output.push_str(&replace_aliases_everywhere(&prose, aliases));
    output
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
                    let known = !speaker.is_empty() && !speaker.contains('_')
                        && !["?", "unknown_speaker", "system", "narrator"].contains(&speaker);
                    match m.kind.as_str() {
                        "dialogue" if known => format!("{speaker} nói: \"{}\"", m.text),
                        "inner_thought" if known => format!("{speaker} thầm nghĩ: \"{}\"", m.text),
                        "narration" | "system" => format!("\"{}\"", m.text),
                        _ => format!("\"{}\"", m.text),
                    }
                })
                .collect();

            let visual = scrub_foreign_script(ev.visual_event.trim());
            // Không bịa lời đệm khi frame chỉ có OCR hoặc không có chứng cứ.

            let text = if quotes.is_empty() {
                visual
            } else if !visual.is_empty() {
                format!("{}. {}", visual.trim_end_matches(['.', '!', '?', '。']), quotes.join(" "))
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
    fn rejects_narrator_memory_proposals() {
        let frame = FrameEvidence { frame_index: 4, ..Default::default() };
        let raw = r#"{"scripts":[{"frame_index":4,"tts_script":"Anh đứng dậy."}],"memory_updates":[]}"#;
        assert!(validate_writer_scripts(raw, &[frame]).unwrap_err().to_string().contains("memory_updates"));
    }

    #[test]
    fn rejects_unproven_number_and_duration_but_allows_evidenced_ocr() {
        let mut frame = FrameEvidence { frame_index: 4, visual_event: "Cậu mở cửa.".into(), ..Default::default() };
        assert!(validate_evidence_claims(&frame, "Cậu mở 12 cánh cửa.").is_err());
        assert!(validate_evidence_claims(&frame, "Hôm sau cậu mở cửa.").is_err());
        frame.ocr_typed.push(super::super::types::OcrItem {
            text: "12".into(), translated_vi: "12".into(),
            kind: "system".into(), speaker_id: "system".into(),
        bbox_2d: None, });
        assert!(validate_evidence_claims(&frame, "Thông báo: \"12\". Cậu mở cửa.").is_ok());
    }

    #[test]
    fn scene_break_rejects_invented_causality() {
        let frame = FrameEvidence { frame_index: 4, visual_event: "Một ngôi nhà hiện ra.".into(), scene_transition: "scene_break".into(), ..Default::default() };
        assert!(validate_evidence_claims(&frame, "Vì vậy, một ngôi nhà hiện ra.").is_err());
        assert!(validate_evidence_claims(&frame, "Một ngôi nhà hiện ra.").is_ok());
    }

    #[test]
    fn narration_cannot_be_spoken_by_characters() {
        let frame = FrameEvidence {
            frame_index: 4,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Đêm nay, nơi ấy đã hóa thành tro tàn.".into(),
                translated_vi: "Đêm nay, nơi ấy đã hóa thành tro tàn.".into(),
                kind: "narration".into(),
                speaker_id: "unknown_speaker".into(),
            bbox_2d: None, }],
            ..Default::default()
        };
        assert!(validate_narration_placement(
            &frame,
            "Người kia nói: \"Đêm nay, nơi ấy đã hóa thành tro tàn.\""
        ).is_err());
        assert!(validate_narration_placement(
            &frame,
            "Đêm nay, nơi ấy đã hóa thành tro tàn."
        ).is_ok());
    }

    #[test]
    fn system_and_sfx_cannot_be_spoken_by_characters() {
        for kind in ["system", "sound_effect"] {
            let frame = FrameEvidence { frame_index: 4, ocr_typed: vec![super::super::types::OcrItem {
                text: "Bùm!".into(), translated_vi: "Bùm!".into(),
                kind: kind.into(), speaker_id: "".into(),
            bbox_2d: None, }], ..Default::default() };
            if kind == "sound_effect" {
                assert!(validate_evidence_claims(&frame, "Nam nói: \"Bùm!\"").is_err());
            } else {
                assert!(validate_evidence_claims(&frame, "Nam nói: \"Bùm!\"").is_ok());
            }
            assert!(validate_evidence_claims(&frame, "Âm thanh: \"Bùm!\"").is_ok());
        }
    }

    #[test]
    fn fallback_ocr_only_does_not_create_an_event_or_repeat_ocr() {
        let frame = FrameEvidence { frame_index: 4, ocr_typed: vec![super::super::types::OcrItem {
            text: "Trở về!".into(), translated_vi: "Trở về!".into(), kind: "dialogue".into(), speaker_id: "unknown_speaker".into(),
        bbox_2d: None, }], ..Default::default() };
        let out = fallback_scripts(&[frame]);
        assert_eq!(out[&4], "\"Trở về!\"");
    }

    #[test]
    fn arc_guidance_is_not_exposed_as_frame_evidence() {
        let frame = FrameEvidence { frame_index: 4, visual_event: "Cậu bước vào phòng.".into(), ..Default::default() };
        let narrator = BatchNarrator::new(Client::new(), 10);
        let msgs = narrator.build_messages(&[frame], &ContextPack::default(), &["Vương quốc bị hủy diệt".into()], &[]);
        let super::super::ai_call::MessageContent::Text(content) = &msgs[1].content else { panic!() };
        assert!(content.contains("KHÔNG PHẢI BẰNG CHỨNG"));
        assert!(content.contains("Vương quốc bị hủy diệt"));
        assert!(content.contains("Sự kiện: Cậu bước vào phòng."));
    }

    #[test]
    fn camera_prose_is_rejected_but_source_dialogue_is_preserved() {
        let frame = FrameEvidence { frame_index: 10, ..Default::default() };
        assert!(validate_writer_scripts(r#"{"scripts":[{"frame_index":10,"tts_script":"Cận cảnh con quái thú."}]}"#, &[frame.clone()]).is_err());
        let frame = FrameEvidence { ocr_typed: vec![super::super::types::OcrItem { text: "Cận cảnh con quái thú.".into(), translated_vi: "Cận cảnh con quái thú.".into(), kind: "dialogue".into(), speaker_id: String::new(), bbox_2d: None, }], ..frame };
        assert!(validate_writer_scripts(r#"{"scripts":[{"frame_index":10,"tts_script":"Cậu nói: \"Cận cảnh con quái thú.\""}]}"#, &[frame]).is_ok());
    }


    #[test]
    fn current_batch_manifest_is_explicit_despite_historical_ids() {
        let narrator=BatchNarrator::new(Client::new(),30);
        let frames=vec![FrameEvidence{frame_index:2928,..Default::default()},FrameEvidence{frame_index:2929,..Default::default()},FrameEvidence{frame_index:2930,..Default::default()}];
        let pack=ContextPack{live_memory:"historical FRAME 100 and F200".into(),recent_narrations:vec!["FRAME 2927".into()],..Default::default()};
        let messages=narrator.build_messages(&frames,&pack,&[],&[]);
        let super::super::ai_call::MessageContent::Text(text)=&messages[1].content else{panic!()};
        assert!(text.starts_with("BATCH HIỆN TẠI: cần đúng 3 script"));
        assert_eq!(text.matches("frame_index theo thứ tự [2928, 2929, 2930]").count(),2);
        assert!(text.contains("historical FRAME 100"));
    }

    #[test]
    fn invalid_batch_reports_expected_and_received_ids_and_rejects_duplicates() {
        let frames=vec![FrameEvidence{frame_index:2928,..Default::default()},FrameEvidence{frame_index:2929,..Default::default()}];
        let error=validate_writer_scripts(r#"{"scripts":[{"frame_index":0,"tts_script":"text"}]}"#,&frames).unwrap_err().to_string();
        assert!(error.contains("[2928, 2929]"));assert!(error.contains("Some(0)"));
        let error=validate_writer_scripts(r#"{"scripts":[{"frame_index":2928,"tts_script":"A"},{"frame_index":2928,"tts_script":"B"}]}"#,&frames).unwrap_err().to_string();
        assert!(error.contains("trùng ID"));
    }

    #[test]
    fn ambiguous_alias_is_not_assigned_to_either_character() {
        let aliases=vec![("Main".into(),"A".into()),("main".into(),"B".into())];
        assert_eq!(normalize_names_outside_quotes("Main bước tới.",&aliases),"Main bước tới.");
    }

    #[test]
    fn canonicalizes_explicit_alias_without_modifying_quotes() {
        let aliases=vec![("Lin Moyu".into(),"Lâm Mặc Ngữ".into()),("Lâm Moyu".into(),"Lâm Mặc Ngữ".into())];
        let text="Lâm Moyu nói: \"Lin Moyu\" rồi Lin Moyu quay đi. “Lin Moyu!”";
        assert_eq!(normalize_names_outside_quotes(text,&aliases),"Lâm Mặc Ngữ nói: \"Lin Moyu\" rồi Lâm Mặc Ngữ quay đi. “Lin Moyu!”");
    }

    #[test]
    fn test_replace_aliases_everywhere() {
        let aliases = vec![
            ("Muk Hwi Yeong".into(), "Mạc Huy Anh".into()),
            ("Shanxi".into(), "Sơn Tây".into()),
        ];
        let text = "Thương nhân Shanxi chào \"Thiếu chủ Muk Hwi Yeong!\" rồi nói: “Muk Hwi Yeong đại thắng”.";
        assert_eq!(
            replace_aliases_everywhere(text, &aliases),
            "Thương nhân Sơn Tây chào \"Thiếu chủ Mạc Huy Anh!\" rồi nói: “Mạc Huy Anh đại thắng”."
        );
    }

    #[test]
    fn fallback_keeps_ocr_without_speaking_internal_ids() {
        let frame = FrameEvidence {
            frame_index: 1,
            visual_event: "Cậu nhìn quanh.".into(),
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Mình phải thử thôi!".into(),
                translated_vi: String::new(),
                kind: "inner_thought".into(),
                speaker_id: "male_protagonist".into(),
            bbox_2d: None, }],
            ..Default::default()
        };
        let out = fallback_scripts(&[frame]);
        assert_eq!(out[&1], "Cậu nhìn quanh. \"Mình phải thử thôi!\"");
    }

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
        assert!(text.contains("SỰ KIỆN TRƯỚC BATCH"));
        assert!(text.contains("chỉ nối tiếp nếu frame hiện tại cùng cảnh/cùng chủ thể theo evidence"));
        assert!(text.contains("The attack lands."));
        assert!(text.contains("- reaction"));
        assert!(!text.contains("oldest"));
        assert!(!text.contains("PREVIEW"));
    }

    #[test]
    fn continuity_prompt_distinguishes_continuation_from_scene_changes() {
        let narrator = BatchNarrator::new(Client::new(), 30);
        let frames = vec![FrameEvidence { frame_index: 118, scene_transition: "scene_break".into(), visual_event: "Ở cổng trường, giáo viên chờ học sinh.".into(), ..Default::default() }];
        let pack = ContextPack { recent_narrations: vec!["Đội quân xương đã tăng lên tám con.".into()], ..Default::default() };
        let messages = narrator.build_messages(&frames, &pack, &[], &["Đội quân xương vừa được triệu hồi.".into()]);
        let super::super::ai_call::MessageContent::Text(system) = &messages[0].content else { panic!("expected system"); };
        let super::super::ai_call::MessageContent::Text(user) = &messages[1].content else { panic!("expected context"); };
        assert!(system.contains("CÁCH NỐI MẠCH"));
        assert!(system.contains("không mang nhân quả từ cảnh cũ"));
        assert!(system.contains("Tránh lặp máy móc"));
        assert!(system.contains("scene_break mở cảnh độc lập"));
        assert!(system.contains("time_skip không cho biết khoảng thời gian cụ thể"));
        assert!(user.contains("Đội quân xương đã tăng lên tám con."));
        assert!(user.contains("Đội quân xương vừa được triệu hồi."));
        assert!(user.contains("[CHUYỂN CẢNH]"));
        assert!(user.contains("SỰ KIỆN TRƯỚC BATCH"));
        assert!(user.contains("chỉ nối tiếp nếu frame hiện tại cùng cảnh/cùng chủ thể theo evidence"));
        assert!(user.contains("Nếu frame có nhãn scene_break, không nối với cảnh trước"));
    }

    #[test]
    fn generic_gender_labels_are_rejected_but_ocr_is_exempt() {
        let frame = FrameEvidence {
            frame_index: 4,
            ocr_typed: vec![
                super::super::types::OcrItem {
                    text: "Nam tử, tiến lên!".into(),
                    translated_vi: "Nam tử, tiến lên!".into(),
                    kind: "dialogue".into(),
                    speaker_id: "unknown_speaker".into(),
                bbox_2d: None, },
            ],
            ..Default::default()
        };
        assert!(validate_character_labels(&frame, "Người đàn ông bước tới.").is_err());
        assert!(validate_character_labels(&frame, "Nam tử bước tới.").is_err());
        assert!(validate_character_labels(&frame, "Ông ta nói. Cô ta bước tới. \"Nam tử, tiến lên!\"").is_ok());
        assert!(validate_character_labels(&frame, "Thanh niên bước tới.").is_ok());
    }

    #[test]
    fn prompt_prefers_contextual_character_labels_and_recap_voice() {
        let narrator = BatchNarrator::new(Client::new(), 10);
        let frame = FrameEvidence { frame_index: 0, visual_event: "Một thanh niên nhìn cô gái.".into(), ..Default::default() };
        let messages = narrator.build_messages(&[frame], &ContextPack::default(), &[], &[]);
        let super::super::ai_call::MessageContent::Text(system) = &messages[0].content else { panic!("expected system"); };
        assert!(system.contains("THỨ TỰ ƯU TIÊN"));
        assert!(system.contains("Chỉ dùng dí dỏm/cà khịa nhẹ khi chi tiết hài hước có trong evidence"));
        assert!(system.contains("Không tự chế cách đọc cho tên chưa có trong bảng"));
        assert!(system.contains("CÁCH GỌI NHÂN VẬT"));
        assert!(system.contains("CÁCH NỐI MẠCH"));
        assert!(system.contains("CẤU TRÚC MỖI FRAME"));
    }

    #[test]
    fn prompt_uses_contextual_character_labels_when_names_are_uncertain() {
        let narrator = BatchNarrator::new(Client::new(), 10);
        let frame = FrameEvidence { frame_index: 0, visual_event: "Một thanh niên nhìn cô gái.".into(), ..Default::default() };
        let messages = narrator.build_messages(&[frame], &ContextPack::default(), &[], &[]);
        let super::super::ai_call::MessageContent::Text(system) = &messages[0].content else { panic!("expected system"); };
        assert!(system.contains("CÁCH GỌI NHÂN VẬT"));
        assert!(system.contains("thanh niên"));
        assert!(system.contains("cô ta"));
        assert!(system.contains("dùng đại từ/xưng hô tự nhiên theo quan hệ đã biết"));
        assert!(system.contains("Dùng một cách gọi ổn định cho cùng người"));
    }

    #[test]
    fn writer_uses_project_context_window() {
        let narrator = BatchNarrator::new(Client::new(), 30);
        let pack = ContextPack {
            recent_narrations: (0..6).map(|i| format!("frame-{i}")).collect(),
            session_window_size: 2,
            ..Default::default()
        };
        let messages = narrator.build_messages(&[], &pack, &[], &[]);
        let super::super::ai_call::MessageContent::Text(text) = &messages[1].content else {
            panic!("expected text context");
        };
        assert!(text.contains("frame-4") && text.contains("frame-5"));
        assert!(!text.contains("frame-3"));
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
