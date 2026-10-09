use anyhow::{anyhow, Result};
use log::{info, warn};
use reqwest::Client;
use std::time::Duration;

use super::ai_call::{encode_image_base64, ChatMessage};
use super::context_pack::ContextPack;
use super::json_parse::parse_json_object;
use super::router::{chat_complete_tiered_with_validator, TierTarget};
use super::types::{
    has_foreign_script, scrub_foreign_script, AnalystOutput, ArcPlan, FrameEvidence, FrameRef,
    OcrItem,
};

pub const ANALYST_SYSTEM_PROMPT: &str = r#"Bạn phân tích các ảnh truyện liên tiếp để cung cấp dữ kiện khách quan cho người viết lời kể. Trả JSON duy nhất, đủ một mục cho mỗi ảnh theo đúng thứ tự.

Đọc toàn bộ các frame để hiểu mạch hành động. Với từng frame, ghi visual_event ngắn bằng tiếng Việt, địa điểm, cảm xúc, chủ thể nhìn thấy và mối liên hệ với frame trước. scene_transition chỉ là scene_break khi đổi thật sự địa điểm/nhóm nhân vật, time_skip khi có dấu hiệu thời gian rõ; còn lại để rỗng. Không suy diễn động cơ, kết quả hoặc tên khi ảnh và Character Bible không xác nhận.

visual_event là dữ kiện hành động/trạng thái, không phải lời thuyết minh bố cục. Không dùng "cận cảnh", "góc máy", "khung hình" để thay cho sự kiện. Đổi độ gần của ảnh không phải đổi cảnh hay nhân vật mới. Nếu có bằng chứng cùng chủ thể, ghi rõ trạng thái tiếp diễn và thay đổi mới; nếu không thấy thay đổi, nói trạng thái vẫn giữ nguyên. Không bịa diễn biến để mỗi ảnh có sự kiện khác nhau. camera_focus chỉ mô tả bố cục; không dùng làm bằng chứng hành động. Lịch sử visual là quan sát, không tự xác nhận tên hoặc nguyên nhân.
Ví dụ liên tục (chỉ học cách phân tích): F1 quái thú dựng khiên; F2 cùng quái thú vẫn trong khiên, không thấy thay đổi; F3 ảnh gần hơn, khiên có vết nứt nhìn thấy. visual_event lần lượt: "Quái thú dựng khiên phòng thủ"; "Cùng quái thú tiếp tục giữ khiên, chưa thấy thay đổi"; "Khiên của cùng quái thú xuất hiện vết nứt". Không suy ra vết nứt nếu ảnh không có; không gọi F3 là quái thú mới xuất hiện.

Trích xuất đầy đủ chữ thuộc nội dung truyện theo thứ tự đọc. Mỗi ô chữ là một OCR item: text là nguyên văn chữ nhìn thấy; translated_vi là bản dịch Việt đầy đủ, tự nhiên; type là dialogue, inner_thought, narration, system, sound_effect hoặc irrelevant; speaker_id là tên trong Bible hoặc unknown_speaker nếu không xác định được. Giữ nguyên tên riêng, con số, năm học, cấp bậc; phân biệt số 8 với chữ B, 高二 với lớp 11. Nếu chữ mờ/không chắc, không đoán rồi trình bày như sự thật. Không gán lời của nhân vật này cho nhân vật khác khi đuôi bong bóng không rõ. Watermark/số trang là irrelevant; bóng thoại phải là dialogue hoặc inner_thought.

Dùng ngôn ngữ theo bối cảnh truyện và Bible. Không áp danh xưng tiên hiệp cho cảnh hiện đại. Nhân vật tóc dài không tự động là nữ. Tránh gọi tên theo màu áo khi có vai trò hoặc tên đã biết.

- translated_vi bắt buộc chỉ có tiếng Việt và ký tự Latin, không chứa chữ Hán/Kana/Cyrillic. Tên võ học phải phiên âm hoặc dịch trọn vẹn; kiểm lại từng chữ trước khi trả JSON. Chữ OCR gốc vẫn giữ đủ trong text.

Không dùng main/thanh niên/tóc đen làm ID chung cho nhiều người. Mỗi người có ID riêng; name là tên chuẩn khi có căn cứ, confidence phản ánh độ chắc chắn. Khi một frame có nhiều người, xác định riêng từng đuôi thoại và hành động; không gộp lời của họ cho người nổi bật nhất.
Nhận diện nhân vật: dùng đúng tên/alias trong Bible cho cùng một người, không tự tạo các ID khác nhau như yi_he và char_001 cho nhân vật đã biết. Danh sách characters chỉ là người nhìn thấy; speaker_id phải dựa trên đuôi thoại/ngữ cảnh có căn cứ, không đồng nhất hai danh sách. Với người chưa xác định, speaker_id=unknown_speaker; visual_event dùng vai trò hoặc đặc điểm nhìn thấy để Writer gọi tự nhiên. Không gán tên chỉ vì ngoại hình tương tự hoặc tên vừa có trong recent.

Định dạng: {"frames":[{"frame_index":<int>,"frame_type":"action|dialogue_heavy|narration_only|text_heavy|mixed","visual_event":"","location":"","emotion":"","camera_focus":"","importance":0.5,"scene_tension":0.5,"confidence":0.8,"scene_transition":"","characters":[{"id":"","name":"","confidence":0.9,"appearance":""}],"ocr":[{"text":"","translated_vi":"","type":"dialogue","speaker_id":""}]}],"arc":{"scene_goal":"","narrative_hook":"","climax_target":"","foreshadowing":[]}}.
memory_updates là danh sách cập nhật Story Art trong cùng JSON gốc (ngoài frames và arc). Mỗi mục gồm kind, key, value, source_frame, source_quote, confidence. kind là fact, relation, glossary, goal, thread hoặc state. key ghi rõ chủ thể và thuộc tính, tránh main/thanh niên chung chung. value phải CHÉP NGUYÊN một đoạn liên tục trong translated_vi hoặc visual_event của chính source_frame, không viết lại thành câu tổng kết. source_quote phải CHÉP NGUYÊN đoạn OCR gốc hoặc đoạn Việt hóa chứng minh value. Một lời tự xưng chỉ chứng minh điều người đó nói, không tự xác nhận chân lý. Không có dữ kiện mới thì memory_updates=[].
Ví dụ OCR text="老夫可是52级的职业者", translated_vi="Lão phu là chức nghiệp giả cấp 52!": cập nhật {"kind":"fact","key":"lão giả: lời tự xưng cấp bậc","value":"chức nghiệp giả cấp 52","source_frame":<chỉ số frame đó>,"source_quote":"老夫可是52级的职业者","confidence":0.9}. Không tự thêm tên cho lão giả. Với glossary, key chép thuật ngữ gốc, value chép đúng thuật ngữ Việt hóa tương ứng trong translated_vi; không chọn một cách dịch khác. Dùng lại thuật ngữ confirmed từ Story Art ngay khi dịch OCR mới.
Cấp độ, số lượng, vị trí và trạng thái đang thay đổi phải dùng kind=state, key giữ ổn định theo tên nhân vật + thuộc tính; không ghi mỗi mốc thành fact bất biến. Text 呼/呼—— có thể là thở/phù, không tự coi là gió nếu hình ảnh không xác nhận; khi chưa rõ, chỉ ghi tiếng âm thanh và giữ người phát tiếng chưa xác định.
Chỉ trả JSON với frames, arc và memory_updates."#;

const VALID_OCR_KINDS: &[&str] = &[
    "dialogue",
    "inner_thought",
    "narration",
    "system",
    "sound_effect",
    "irrelevant",
];

/// OCR type aliases — chuẩn hóa các biến thể model hay trả.
fn normalize_ocr_kind(raw: &str) -> &str {
    match raw.trim() {
        s if s.eq_ignore_ascii_case("thought") => "inner_thought",
        s if s.eq_ignore_ascii_case("sfx") => "sound_effect",
        s if s.eq_ignore_ascii_case("sign") || s.eq_ignore_ascii_case("ui") => "system",
        s if s.eq_ignore_ascii_case("caption") => "narration",
        other => other,
    }
}

/// Kiểm tra xem model có phải thuần xử lý văn bản (không hỗ trợ nhận ảnh đầu vào) không.
pub fn is_known_non_vision_model(model: &str) -> bool {
    let m = model.to_lowercase();
    m.starts_with("deepseek")
        || m == "gpt-5.6"
        || m.starts_with("gpt-3.5")
        || m.starts_with("o1-mini")
        || m.starts_with("o1-preview")
        || m.starts_with("text-embedding")
}

/// Kiểm tra xem một TierTarget cụ thể có hỗ trợ Vision hay không.
pub fn is_known_non_vision_target(target: &TierTarget) -> bool {
    let m = target.model.to_lowercase();
    if is_known_non_vision_model(&target.model) {
        return true;
    }
    // Server Hub cloud không hỗ trợ ảnh cho model AGY (chỉ 9router local mới có AGY vision)
    if target.base_url.contains("hub.maika.sbs") && (m == "agy" || m.contains("chat") || m.contains("reasoner")) {
        return true;
    }
    false
}

/// Call 1 — phân tích CẢ batch ảnh trong một request multimodal.
pub struct SceneAnalyst {
    client: Client,
    timeout: Duration,
}

impl SceneAnalyst {
    pub fn new(client: Client, timeout_secs: u64) -> Self {
        Self {
            client,
            timeout: Duration::from_secs(timeout_secs),
        }
    }

    pub async fn analyze(
        &self,
        targets: &[TierTarget],
        tracker: Option<&super::router::TierHealthTracker>,
        frames: &[FrameRef],
        pack: &ContextPack,
        session_id: &str,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: Option<&str>,
    ) -> Result<AnalystOutput> {
        if frames.is_empty() {
            return Ok(AnalystOutput::default());
        }

        // Lọc bỏ các model text-only không hỗ trợ multimodal để tránh lỗi 400 Bad Request
        let vision_targets: Vec<TierTarget> = targets
            .iter()
            .filter(|t| {
                if is_known_non_vision_target(t) {
                    log::warn!(
                        "v2.analyst: Bỏ qua tầng '{}' vì model '{}' ({}) là text-only không hỗ trợ ảnh",
                        t.label, t.model, t.base_url
                    );
                    false
                } else {
                    true
                }
            })
            .cloned()
            .collect();

        anyhow::ensure!(!vision_targets.is_empty(), "Các tier Vision đã chọn đều là model chỉ nhận text. Hãy chọn model hỗ trợ ảnh trong thiết lập Vision.");

        let messages = self.build_messages(frames, pack).await?;
        let dynamic_max_tokens = (frames.len() * 1200).max(6000).min(16000) as u32;
        let batch_len = frames.len();

        let (raw_text, tier) = chat_complete_tiered_with_validator(
            &self.client,
            &vision_targets,
            tracker,
            Duration::from_secs(super::router::DEFAULT_TIER_COOLDOWN_SECS),
            &messages,
            Some(session_id),
            self.timeout.as_secs(),
            Some(dynamic_max_tokens),
            |raw| {
                let Some(data) = parse_json_object(raw) else {
                    return Err(anyhow!("Phản hồi không phải JSON hợp lệ hoặc bị cụt"));
                };
                let raw_frames = data.get("frames").and_then(|v| v.as_array());
                if let Some(arr) = raw_frames {
                    if arr.is_empty() {
                        return Err(anyhow!("Mảng 'frames' rỗng"));
                    }
                    if arr.len() != batch_len {
                        return Err(anyhow!("Mảng 'frames' chỉ có {}/{} frame (bị cụt)", arr.len(), batch_len));
                    }
                    for f in frames {
                        let raw_frame = arr.iter().find(|item| item.get("frame_index").and_then(|v|v.as_u64()).map(|v|v as usize)==Some(f.index));
                        anyhow::ensure!(!coerce_frame(raw_frame,f.index).extraction_failed, "Vision không có dữ kiện hợp lệ cho frame {}",f.index);
                        let evidence=coerce_frame(raw_frame,f.index);
                        anyhow::ensure!(evidence.ocr_typed.iter().filter(|o|o.is_must_include()).all(|o|!has_foreign_script(o.preferred_text())),"Vision chưa dịch đầy đủ text truyện ở frame {}",f.index);
                        let has_frame = arr.iter().any(|item| {
                            item.get("frame_index")
                                .and_then(|v| v.as_u64())
                                .map(|v| v as usize)
                                == Some(f.index)
                        });
                        // Cho phép map theo thứ tự nếu model không sinh frame_index nhưng có đủ số phần tử
                        if !has_frame {
                            return Err(anyhow!("Thiếu phân tích cho frame_index {}", f.index));
                        }
                    }
                } else {
                    return Err(anyhow!("Thiếu trường 'frames' trong JSON"));
                }
                Ok(())
            },
            on_fallback,
            correlation_id,
        )
        .await?;

        info!("v2.analyst.completed batch={} tier={}", frames.len(), tier);

        Ok(self.parse_response(&raw_text, frames))
    }

    async fn build_messages(&self, frames: &[FrameRef], pack: &ContextPack) -> Result<Vec<ChatMessage>> {
        let indices: Vec<String> = frames.iter().map(|f| f.index.to_string()).collect();

        let mut user_text = format!(
            "=== PHÂN TÍCH {} FRAME LIÊN TIẾP: {} ===\n",
            frames.len(),
            indices.join(", ")
        );
        user_text.push_str(&format!("\n=== STORY ART ĐANG HOẠT ĐỘNG ===\n{}\n", pack.live_memory));
        user_text.push_str("\nCập nhật bộ nhớ trong JSON memory_updates: [{kind: fact|relation|glossary|goal|thread|state, key, value, source_frame, source_quote, confidence}]. source_quote phải chép từ OCR/visual_event của frame đang đọc. Không coi suy diễn là fact. Nhân vật dùng ID bền vững trong Story Art; người chưa biết tên giữ ID, không đoán tên hay main. Chỉ đề xuất điều mới có bằng chứng; không cần lặp mọi dữ kiện.\n");

        let story_summary = pack.render_story_summary();
        if !story_summary.is_empty() {
            user_text.push_str(&format!("\n=== TÓM TẮT CỐT TRUYỆN CHÍNH ===\n{story_summary}\n"));
        }

        let tone_style = pack.render_tone_style();
        if !tone_style.is_empty() {
            user_text.push_str(&format!("\n=== GIỌNG VĂN BỘ TRUYỆN ===\n{tone_style}\n"));
        }

        let world = pack.render_world_notes();
        if !world.is_empty() {
            user_text.push_str(&format!("\n=== THẾ GIỚI QUAN ===\n{}\n", super::context_pack::cap_text(&world, 800)));
        }

        let lore = pack.render_lore();
        if !lore.is_empty() {
            user_text.push_str(&format!("\n=== LORE BỔ SUNG ===\n{lore}\n"));
        }

        user_text.push_str(&format!("\n=== CHARACTER BIBLE (BỘ TRUYỆN NÀY) ===\n{}\n", pack.render_bible()));

        let summary = pack.render_summary_tail(1200);
        if !summary.is_empty() {
            user_text.push_str(&format!("\n=== DIỄN BIẾN TRƯỚC ĐÓ (ROLLING SUMMARY) ===\n{summary}\n"));
        }

        let recent = pack.render_recent_narrations(pack.session_window_size.clamp(1,20));
        if !recent.is_empty() {
            user_text.push_str(&format!("\n=== CÂU KỂ GẦN NHẤT (để theo mạch cảnh; không gán tên chỉ vì được nhắc ở đây) ===\n{recent}\n"));
        }
        let history = pack.render_vision_history(9);
        if !history.is_empty() {
            user_text.push_str(&format!("\n=== DIỄN BIẾN VISUAL CÁC FRAME TRƯỚC ===\n{history}\n"));
        }

        user_text.push_str("\n=== DANH SÁCH ẢNH GỬI KÈM (theo thứ tự) ===\n");
        for (i, f) in frames.iter().enumerate() {
            user_text.push_str(&format!("  • Ảnh {}: Frame {}\n", i + 1, f.index));
        }

        let image_paths: Vec<String> = frames.iter().map(|f| f.image_path.clone()).collect();
        let images: Vec<(String, String)> = tokio::task::spawn_blocking(move || {
            image_paths
                .into_iter()
                .filter_map(|p| encode_image_base64(&p))
                .collect()
        })
        .await
        .unwrap_or_default();

        anyhow::ensure!(images.len() == frames.len(),
            "Vision chỉ đọc được {}/{} ảnh nguồn; dừng để tránh ghép sai thứ tự ảnh", images.len(), frames.len());
        Ok(vec![
            ChatMessage::system(ANALYST_SYSTEM_PROMPT),
            ChatMessage::user_multimodal(user_text, images),
        ])
    }

    fn parse_response(&self, raw: &str, frames: &[FrameRef]) -> AnalystOutput {
        let Some(data) = parse_json_object(raw) else {
            // Log đầu phản hồi thô để chẩn đoán vì sao parse fail (provider trả gì).
            warn!(
                "v2.analyst.parse_failed batch_size={} raw_head={:?}",
                frames.len(),
                raw.chars().take(400).collect::<String>()
            );
            return AnalystOutput {
                frames: frames.iter().map(|f| FrameEvidence::failed(f.index)).collect(),
                arc: ArcPlan::default(),
                memory_proposals: Vec::new(),
            };
        };

        let empty_arr = Vec::new();
        let raw_frames = data
            .get("frames")
            .and_then(|v| v.as_array())
            .unwrap_or(&empty_arr);

        let parsed: Vec<FrameEvidence> = frames
            .iter()
            .map(|f_ref| {
                let matching = raw_frames.iter().find(|rf| {
                    rf.get("frame_index")
                        .or_else(|| rf.get("frame"))
                        .or_else(|| rf.get("index"))
                        .and_then(|v| {
                            v.as_u64()
                                .map(|u| u as usize)
                                .or_else(|| v.as_str().and_then(|s| s.trim().parse().ok()))
                        })
                        == Some(f_ref.index)
                });
                coerce_frame(matching, f_ref.index)
            })
            .collect();

        let arc = data.get("arc").map(ArcPlan::from_json).unwrap_or_default();
        let ok_count = parsed.iter().filter(|f| !f.extraction_failed).count();
        info!(
            "v2.analyst.ok batch={} ok={}/{} arc_guides={}",
            frames.len(),
            ok_count,
            parsed.len(),
            arc.to_guidance_lines().len()
        );

        let memory_proposals = data.get("memory_updates").and_then(|v|serde_json::from_value(v.clone()).ok()).unwrap_or_default();
        AnalystOutput { frames: parsed, arc, memory_proposals }
    }
}

/// Chuẩn hóa JSON thô của một frame thành FrameEvidence có kiểu.
fn coerce_frame(raw: Option<&serde_json::Value>, fallback_index: usize) -> FrameEvidence {
    let empty = serde_json::Value::Null;
    let raw = raw.unwrap_or(&empty);

    let str_field = |names: &[&str]| -> String {
        names
            .iter()
            .find_map(|n| raw.get(*n).and_then(|v| v.as_str()))
            .unwrap_or("")
            .trim()
            .to_string()
    };
    let num_field = |name: &str| -> f32 {
        raw.get(name)
            .and_then(|v| v.as_f64())
            .map(|v| v.clamp(0.0, 1.0) as f32)
            .unwrap_or(0.0)
    };

    let mut ocr_typed = Vec::new();
    if let Some(arr) = raw
        .get("ocr")
        .or_else(|| raw.get("dialogues"))
        .or_else(|| raw.get("dialogue"))
        .or_else(|| raw.get("text_elements"))
        .or_else(|| raw.get("ocr_typed"))
        .and_then(|v| v.as_array())
    {
        for item in arr {
            // Model thỉnh thoảng trả string trần thay vì object
            let obj = if item.is_object() {
                item.clone()
            } else if let Some(s) = item.as_str() {
                serde_json::json!({ "text": s.trim() })
            } else {
                continue;
            };

            let translated_vi = obj
                .get("translated_vi")
                .or_else(|| obj.get("vi"))
                .or_else(|| obj.get("text"))
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_string();

            let text = obj
                .get("text")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_string();

            let (text, translated_vi) = if text.is_empty() && !translated_vi.is_empty() {
                (translated_vi.clone(), translated_vi)
            } else if translated_vi.is_empty() && !text.is_empty() {
                (text.clone(), text)
            } else {
                (text, translated_vi)
            };

            if text.is_empty() && translated_vi.is_empty() {
                continue;
            }

            let kind_raw = normalize_ocr_kind(obj.get("type").and_then(|v| v.as_str()).unwrap_or("dialogue"));
            let kind = if VALID_OCR_KINDS.contains(&kind_raw) {
                kind_raw.to_string()
            } else {
                "irrelevant".to_string()
            };

            ocr_typed.push(OcrItem {
                text,
                kind,
                speaker_id: obj
                    .get("speaker_id")
                    .and_then(|v| v.as_str())
                    .unwrap_or("unknown_speaker")
                    .trim()
                    .to_string(),
                translated_vi,
            });
        }
    }

    let characters: Vec<super::types::FrameCharacter> = raw.get("characters").and_then(|v| v.as_array()).map(|arr| arr.iter().map(|c| super::types::FrameCharacter {
        id: c.get("id").and_then(|v| v.as_str()).unwrap_or_default().trim().to_string(),
        name: c.get("name").and_then(|v| v.as_str()).unwrap_or_default().trim().to_string(),
        confidence: c.get("confidence").and_then(|v| v.as_f64()).unwrap_or(0.0).clamp(0.0,1.0) as f32,
        appearance: c.get("appearance").and_then(|v| v.as_str()).unwrap_or_default().trim().to_string(),
    }).collect()).unwrap_or_default();
    let characters_visible = characters.iter().filter_map(|c| {
        if c.confidence >= 0.85 && !c.name.is_empty() { Some(c.name.clone()) }
        else if !c.appearance.is_empty() { Some(c.appearance.clone()) } else { None }
    }).collect::<Vec<_>>();
    for ocr in &mut ocr_typed {
        if let Some(character) = characters.iter().find(|c| c.id == ocr.speaker_id || (!c.name.is_empty() && c.name == ocr.speaker_id)) {
            ocr.speaker_id = if character.confidence >= 0.85 && !character.name.is_empty() { character.name.clone() } else { "unknown_speaker".to_string() };
        }
    }

    let mut visual_event = scrub_foreign_script(&str_field(&["visual_event", "visual"]));
    let location = scrub_foreign_script(&str_field(&["location", "scene"]));
    let emotion = scrub_foreign_script(&str_field(&["emotion"]));

    if visual_event.is_empty() && raw.is_object() {
        if !location.is_empty() {
            visual_event = format!("Khung cảnh tại {location}");
        } else if !emotion.is_empty() {
            visual_event = format!("Bầu không khí {emotion}");
        } else if !characters_visible.is_empty() {
            visual_event = format!("Sự xuất hiện của {}", characters_visible.join(", "));
        } else {
            let ocr_summary: Vec<String> = ocr_typed
                .iter()
                .filter(|o| !o.preferred_text().is_empty() && !has_foreign_script(o.preferred_text()))
                .map(|o| o.preferred_text().to_string())
                .collect();
            if !ocr_summary.is_empty() {
                visual_event = format!("Diễn biến: {}", ocr_summary.join("; "));
            } else {
                // Composition alone cannot establish an event or a usable frame.
                visual_event.clear();
            }
        }
    }

    let extraction_failed = raw.is_null() || visual_event.is_empty();

    FrameEvidence {
        frame_index: fallback_index,
        frame_type: str_field(&["frame_type"]),
        visual_event,
        location,
        emotion,
        camera_focus: str_field(&["camera_focus"]),
        scene_transition: normalize_transition(&str_field(&[
            "scene_transition",
            "continuity_type",
        ])),
        importance: num_field("importance"),
        scene_tension: num_field("scene_tension"),
        confidence: num_field("confidence"),
        extraction_failed,
        ocr_typed,
        characters_visible,
        characters,
    }
}

fn normalize_transition(raw: &str) -> String {
    match raw.trim().to_lowercase().as_str() {
        "scene_break" | "cut" | "new_scene" => "scene_break".to_string(),
        "time_skip" | "timeskip" => "time_skip".to_string(),
        _ => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_identity_and_rejects_uncertain_speaker_mapping() {
        let frame = coerce_frame(Some(&serde_json::json!({"visual_event":"Hai người trao đổi", "characters":[
            {"id":"char_001","name":"Lâm Mặc Ngữ","confidence":0.97,"appearance":"áo trắng"},
            {"id":"char_002","name":"Cao Dương","confidence":0.4,"appearance":"tóc vàng"}],
            "ocr":[{"text":"Thu hồi!","type":"dialogue","speaker_id":"char_001"},
                {"text":"Tôi đi trước!","type":"dialogue","speaker_id":"char_002"}]})), 75);
        assert_eq!(frame.characters.len(), 2);
        assert_eq!(frame.characters_visible, vec!["Lâm Mặc Ngữ", "tóc vàng"]);
        assert_eq!(frame.ocr_typed[0].speaker_id, "Lâm Mặc Ngữ");
        assert_eq!(frame.ocr_typed[1].speaker_id, "unknown_speaker");
    }

    #[test]
    fn empty_visual_evidence_is_not_replaced_with_generic_story_text() {
        let raw = serde_json::json!({"frame_index":2,"frame_type":"action","confidence":0.9});
        let frame = coerce_frame(Some(&raw),2);
        assert!(frame.extraction_failed);
        assert!(frame.visual_event.is_empty());
    }

    #[test]
    fn test_normalize_ocr_kind() {
        assert_eq!(normalize_ocr_kind("thought"), "inner_thought");
        assert_eq!(normalize_ocr_kind("SFX"), "sound_effect");
        assert_eq!(normalize_ocr_kind("caption"), "narration");
        assert_eq!(normalize_ocr_kind("weird"), "weird");
    }

    #[test]
    fn test_normalize_transition() {
        assert_eq!(normalize_transition("SCENE_BREAK"), "scene_break");
        assert_eq!(normalize_transition(""), "");
        assert_eq!(normalize_transition("random"), "");
    }

    #[test]
    fn test_coerce_frame_missing_data_is_failed() {
        let ev = coerce_frame(None, 7);
        assert_eq!(ev.frame_index, 7);
        assert!(ev.extraction_failed);
    }

    #[test]
    fn test_coerce_frame_with_ocr_string_items() {
        let raw = serde_json::json!({
            "ocr": ["Xin chào", {"text": "Hắn nói", "type": "thought", "translated_vi": "Hắn nghĩ"}]
        });
        let ev = coerce_frame(Some(&raw), 1);
        assert_eq!(ev.ocr_typed.len(), 2);
        assert_eq!(ev.ocr_typed[0].kind, "dialogue"); // default khi thiếu type
        assert_eq!(ev.ocr_typed[1].kind, "inner_thought");
        assert!(!ev.extraction_failed);
    }

    #[test]
    fn test_has_foreign_script_ranges() {
        use super::super::types::has_foreign_script;
        assert!(has_foreign_script("abc 你好"));
        assert!(has_foreign_script("привет"));
        assert!(!has_foreign_script("Tiếng Việt có dấu ăâđê"));
    }

    #[test]
    fn test_is_known_non_vision_model() {
        assert!(is_known_non_vision_model("deepseek-flash"));
        assert!(is_known_non_vision_model("deepseek-chat"));
        assert!(is_known_non_vision_model("deepseek-reasoner"));
        assert!(is_known_non_vision_model("gpt-5.6"));
        assert!(is_known_non_vision_model("gpt-3.5-turbo"));
        assert!(is_known_non_vision_model("o1-mini"));
        assert!(!is_known_non_vision_model("gemini-3.8-flash"));
        assert!(!is_known_non_vision_model("gemini-3.1-pro"));
        assert!(!is_known_non_vision_model("AGY"));
        assert!(!is_known_non_vision_model("gpt-4o"));

        // AGY trên hub.maika.sbs là text-only, nhưng trên 9router là vision
        let hub_agy = TierTarget { provider_id: String::new(),
            label: "hub/agy".to_string(),
            base_url: "https://hub.maika.sbs/v1".to_string(),
            api_key: "".to_string(),
            model: "AGY".to_string(),
        };
        assert!(is_known_non_vision_target(&hub_agy));

        let local_agy = TierTarget { provider_id: String::new(),
            label: "9router/agy".to_string(),
            base_url: "http://192.168.1.117:20128/v1".to_string(),
            api_key: "".to_string(),
            model: "AGY".to_string(),
        };
        assert!(!is_known_non_vision_target(&local_agy));
    }
}
