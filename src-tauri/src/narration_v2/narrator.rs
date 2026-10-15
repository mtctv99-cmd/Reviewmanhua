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

NGUYÊN TẮC TRUNG THÀNH VỚI DỮ KIỆN (CHỐNG ẢO GIÁC TRONG SẢN XUẤT HÀNG LOẠT):
1. Dữ kiện từ Vision (visual_event, ocr) là nguồn sự thật duy nhất. Tuyệt đối KHÔNG tự thêm hành động, biểu cảm, màu sắc, vị trí bảng hiệu, chi tiết đạo cụ/trang phục ("cặp sờn vai", "sắc mặt nhợt nhạt", "tấm bảng đỏ trên tường") nếu không có trong dữ kiện đầu vào.
2. Được phép thay đổi cách diễn đạt, nhịp câu, liên từ để lời dẫn tự nhiên, nhưng KHÔNG được làm biến đổi bản chất sự kiện. Không dùng Character Bible để tự sáng tác đặc điểm ngoại hình cho cảnh hiện tại.
3. Với từng mục Text truyện bắt buộc (dialogue/thought): Giữ nguyên 100% bản dịch đã cung cấp, đúng dấu và số, đặt trong ngoặc kép "...". Không đổi từ ngữ, số liệu, phủ định, tên riêng hoặc ý nghĩa lời thoại.
4. Phân biệt lời thoại và lời dẫn:
- Lời thoại: giữ nguyên chính xác nội dung được yêu cầu trong ngoặc kép.
- Lời dẫn: kể hành động và phản ứng có bằng chứng từ visual_event, không phỏng đoán tâm lý ngoài dữ kiện.
- Chữ hệ thống, biển báo, bảng hiệu (loại system): chỉ đọc thành lời khi cần thiết cho mạch truyện, không tự biến thành lời nói của nhân vật.
5. Mỗi frame tối đa {max_chars} ký tự LỜI DẪN VIẾT THÊM. Chỉ text OCR/thoại truyện bắt buộc từ dữ kiện gốc được miễn giới hạn; phải giữ nguyên trong dấu ngoặc kép, dù dài hơn {max_chars} ký tự vẫn phải giữ đủ, không cắt hay viết lại. Lời tự viết thêm dù đặt trong ngoặc kép vẫn tính vào giới hạn. Khi frame chỉ tiếp nối hành động hoặc lời thoại, dùng lời dẫn ngắn, ngắt nhịp dễ nghe cho giọng đọc TTS.

Quy tắc hành văn và mạch truyện:
- Lời đọc kể diễn biến truyện, không mô tả góc máy. Ngoài trích dẫn text truyện, không dùng "cận cảnh", "góc máy", "góc nhìn tập trung", "khung hình cho thấy". Nếu visual_event có kiểu mô tả này, chỉ lấy hành động/trạng thái có bằng chứng.
- Cùng chủ thể đã rõ thì giữ tên/cách gọi ngắn phù hợp; không giới thiệu lại ngoại hình ở mỗi frame. Frame chỉ tiếp tục trạng thái: viết một câu ngắn, không lặp toàn bộ sự kiện trước hoặc thêm tiếng động, kết quả, động cơ.
- Đọc cả batch như một đoạn diễn biến liên tục trước khi tách thành script từng frame. Cùng người thì giữ tên/đại từ đã rõ; khi chuyển trọng tâm sang người khác phải nhắc tên hoặc vai trò để người nghe không hiểu nhầm.
- Trước khi viết câu đầu mỗi frame, xác định quan hệ với frame ngay trước: tiếp diễn, kết quả, phản ứng, diễn biến song song, đổi cảnh hoặc nhảy thời gian. Thể hiện quan hệ đó bằng một cụm nối ngắn hoặc bằng chủ thể/hành động tiếp nối; không kể mỗi frame như một đoạn mở đầu mới. Không tự suy ra đồng thời, tốc độ hoặc quan hệ nhân quả chỉ vì hai frame đứng cạnh nhau.
- Từ nối chỉ nối những gì đã được xác nhận, không tạo thêm sự kiện trung gian. Không bắt mọi frame có từ nối, không lặp "Ngay sau đó" hay "Lúc này" theo mẫu. Phân biệt từ nối diễn biến trong cùng cảnh với từ chuyển cảnh: cùng cảnh vẫn cần nối hành động, kết quả hoặc phản ứng khi câu mở đầu đứng riêng sẽ làm đứt mạch.
- Text loại sound_effect là âm thanh của hành động/đồ vật, không phải người nói. Ví dụ tia sáng phát tiếng “Vút!” → Tia sáng lao tới kèm tiếng “Vút!”; không viết Lão giả lên tiếng: “Vút!”.

Giọng mặc định: kể tự nhiên, rõ diễn biến, có hình ảnh vừa đủ; đôi lúc bình luận dí dỏm gắn với tình huống. Không chèn meme theo quota, không dùng câu viral chưa được cung cấp trong context, không đùa ở cảnh đau buồn. Giọng riêng đã lưu của story được ưu tiên.

Trả JSON duy nhất: {"scripts":[{"frame_index":<int>,"tts_script":"...","speaker":"<speaker_id hoặc narrator>"}],"memory_updates":[]}. Đủ mọi frame theo thứ tự đầu vào.
memory_updates chứa cập nhật mới có bằng chứng: kind (reference|glossary|thread|state|fact|relation|goal), key, value, source_frame, source_quote, confidence. Không lấy lời bình, lời dẫn hoặc suy diễn trong script làm kiến thức. Không có điều mới thì trả []."#;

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
    ) -> Result<(HashMap<usize, String>, String, Vec<crate::story_memory::MemoryProposal>)> {
        if frames.is_empty() {
            return Ok((HashMap::new(), String::new(), Vec::new()));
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

        let proposals = parse_json_object(&raw).and_then(|data|data.get("memory_updates").and_then(|v|v.as_array()).cloned()).unwrap_or_default().into_iter().filter_map(|v|serde_json::from_value::<crate::story_memory::MemoryProposal>(v).ok()).filter(|p|frames.iter().any(|f|f.frame_index==p.source_frame)).collect();
        Ok((scripts, tier, proposals))
    }

    fn build_messages(
        &self,
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        previous_events: &[String],
    ) -> Vec<ChatMessage> {
        let system = format!("HỢP ĐỒNG ĐẦU RA: chỉ trả một JSON object hợp lệ, không Markdown hay phân tích. scripts chỉ chứa các ID trong BATCH HIỆN TẠI, mỗi ID đúng một lần. Không viết script cho frame trong Story Art, recent hoặc ví dụ. Escape dấu ngoặc kép trong tts_script. memory_updates là mảng, source_frame là số nguyên của frame hiện tại; không có cập nhật có nguồn thì [].\n{}", NARRATOR_SYSTEM_PROMPT.replace("{max_chars}", &pack.max_script_chars.to_string()));

        let expected_ids = frames.iter().map(|f| f.frame_index).collect::<Vec<_>>();
        let manifest = format!("BATCH HIỆN TẠI: cần đúng {} script, frame_index theo thứ tự {:?}. Chỉ các frame này được viết. Mọi F/FRAME/ID trong bộ nhớ và recent bên dưới là tham chiếu, không phải danh sách cần trả.\n", frames.len(), expected_ids);
        let mut user_text = manifest.clone();
        user_text.push_str(&format!("=== STORY ART ĐANG HOẠT ĐỘNG ===\n{}\n", pack.live_memory));
        user_text.push_str("memory_updates dùng schema trong system prompt; không có dữ kiện mới có nguồn thì []. candidate chưa xác nhận không được kể thành fact. Dùng tên/thuật ngữ confirmed nhất quán; giữ nguyên text trích từ ảnh.\n");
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

        let summary = pack.render_summary_tail(2000);
        if !summary.is_empty() {
            user_text.push_str(&format!("\n=== DIỄN BIẾN TRƯỚC ĐÓ ===\n{summary}\n"));
        }

        let recent = pack.render_recent_narrations(pack.session_window_size.clamp(1, 20));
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

        user_text.push_str("\n=== KIỂM TRA NỐI MẠCH TRƯỚC KHI TRẢ JSON ===\nFrame đầu nối câu kể cuối và sự kiện trước batch nếu có. Các frame sau nối frame liền trước trong batch. Đọc liền các script như một đoạn kể: nếu câu mở đầu làm người nghe tưởng bắt đầu lại, thêm cụm nối phù hợp hoặc tiếp tục chủ thể/hành động đã rõ. Không thêm quan hệ chưa có bằng chứng; không đổi hay bỏ text truyện để nối câu. Không trả phần phân tích này.\n");

        user_text.push_str(&format!("\n=== DANH SÁCH ĐẦU RA BẮT BUỘC ===\n{manifest}Trả JSON gồm scripts và memory_updates. Giữ nguyên từng mục Text truyện bắt buộc của batch hiện tại, kể cả các lần xuất hiện trùng.\n"));
        log::info!("v2.narrator.request ids={:?} context_chars={} system_chars={}", expected_ids, user_text.chars().count(), system.chars().count());
        vec![ChatMessage::system(system), ChatMessage::user_text(user_text)]
    }
}

fn validate_writer_scripts(raw: &str, frames: &[FrameEvidence]) -> Result<()> {
    let batch_len=frames.len();
                let data=parse_json_object(raw).ok_or_else(||anyhow!("Writer không trả JSON"))?;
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
                    let mut prose = text.clone();
                    for line in frame.must_include_lines() {
                        prose = prose.replace(&line.text, "");
                    }
                    let prose = prose.to_lowercase();
                    anyhow::ensure!(!["cận cảnh", "góc máy", "góc nhìn tập trung", "khung hình cho thấy"].iter().any(|phrase| prose.contains(phrase)), "Writer dùng mô tả góc máy thay lời kể ở frame {}", frame.frame_index);
                    for item in frame.ocr_typed.iter().filter(|o|o.kind=="sound_effect") {
                        let pattern=format!(r#"(?i)(?:nói|lên tiếng|hỏi|đáp|thốt lên)\s*:?\s*["“]{}["”]"#,regex::escape(item.preferred_text()));
                        anyhow::ensure!(!regex::Regex::new(&pattern)?.is_match(text),"Writer gán âm thanh thành lời nói ở frame {}",frame.frame_index);
                    }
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
                "sound_effect" => "Âm thanh trong truyện",
                _ => "Thoại",
            };
            let speaker = if m.kind == "sound_effect" { "âm thanh, không gán người nói" } else if m.speaker.is_empty() { "?" } else { &m.speaker };
            block.push_str(&format!("  {}. {tag} [{speaker}]: \"{}\"\n", i + 1, m.text));
        }
    }

    block
}

/// Normalize only explicit Bible aliases in generated prose; quoted source text stays intact.
pub fn normalize_names_outside_quotes(text: &str, aliases: &[(String,String)]) -> String {
    let mut choices: HashMap<String,std::collections::HashSet<String>>=HashMap::new();
    for (alias,name) in aliases { choices.entry(alias.to_lowercase()).or_default().insert(name.clone()); }
    let mut aliases:Vec<_> = aliases.iter().filter(|(alias,_)|choices.get(&alias.to_lowercase()).is_some_and(|names|names.len()==1)).cloned().collect();
    aliases.sort_by_key(|(a,_)| std::cmp::Reverse(a.len()));
    let normalize = |part: &str| {
        let mut result = part.to_string();
        for (alias,name) in &aliases {
            if alias.trim().is_empty() || alias == name { continue; }
            if let Ok(re) = regex::Regex::new(&format!(r"(?i)\b{}\b", regex::escape(alias))) {
                result = re.replace_all(&result, regex::NoExpand(name)).into_owned();
            }
        }
        result
    };
    let mut output = String::new();
    let mut prose = String::new();
    let mut quote_end: Option<char> = None;
    for ch in text.chars() {
        if let Some(end) = quote_end {
            output.push(ch);
            if ch == end { quote_end = None; }
        } else if ch == '"' || ch == '“' {
            output.push_str(&normalize(&prose)); prose.clear();
            output.push(ch); quote_end = Some(if ch == '“' { '”' } else { '"' });
        } else { prose.push(ch); }
    }
    output.push_str(&normalize(&prose));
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
                    if !speaker.is_empty() && !speaker.contains('_') && speaker != "?" {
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
    fn camera_prose_is_rejected_but_source_dialogue_is_preserved() {
        let frame = FrameEvidence { frame_index: 10, ..Default::default() };
        assert!(validate_writer_scripts(r#"{"scripts":[{"frame_index":10,"tts_script":"Cận cảnh con quái thú."}]}"#, &[frame.clone()]).is_err());
        let frame = FrameEvidence { ocr_typed: vec![super::super::types::OcrItem { text: "Cận cảnh con quái thú.".into(), translated_vi: "Cận cảnh con quái thú.".into(), kind: "dialogue".into(), speaker_id: String::new() }], ..frame };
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
    fn fallback_keeps_ocr_without_speaking_internal_ids() {
        let frame = FrameEvidence {
            frame_index: 1,
            visual_event: "Cậu nhìn quanh.".into(),
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Mình phải thử thôi!".into(),
                translated_vi: String::new(),
                kind: "inner_thought".into(),
                speaker_id: "male_protagonist".into(),
            }],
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
        assert!(text.contains("ĐÃ XẢY RA"));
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
        assert!(system.contains("cùng cảnh vẫn cần nối"));
        assert!(system.contains("Không bắt mọi frame có từ nối"));
        assert!(system.contains("Không tự suy ra đồng thời"));
        assert!(!system.contains("Chỉ thêm từ chuyển cảnh khi có"));
        assert!(user.contains("Đội quân xương đã tăng lên tám con."));
        assert!(user.contains("Đội quân xương vừa được triệu hồi."));
        assert!(user.contains("[CHUYỂN CẢNH]"));
        assert!(user.contains("Frame đầu nối câu kể cuối"));
        assert!(user.contains("không đổi hay bỏ text truyện"));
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
