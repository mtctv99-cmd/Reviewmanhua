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

THỨ TỰ ƯU TIÊN: giữ OCR gốc và phân loại đúng; ghi evidence trực tiếp; giữ danh tính chỉ khi có căn cứ; sau cùng mới tối ưu độ đầy đủ JSON. Khi chưa chắc, giảm confidence/để unknown hoặc rỗng, không đoán để dữ liệu trông hoàn chỉnh.

QUY TẮC PHÂN TÍCH VISION & DỮ KIỆN KHÁCH QUAN:
1. Phân tích toàn bộ frame để hiểu diễn biến liên tục, nhưng mỗi frame CHỈ được ghi nhận những gì có bằng chứng trực tiếp trong ảnh hoặc OCR.
2. Character Bible, Story Art, summary và câu kể cũ chỉ là manh mối tham chiếu, không phải bằng chứng cho ảnh hiện tại. Chỉ chuẩn hóa tên khi khớp alias chính xác; nếu thiếu hoặc mơ hồ, không tự tạo tên Hán Việt.
3. visual_event là hành động, tư thế, vật thể và trạng thái quan sát được bằng mắt. KHÔNG tự suy ra tuổi tác, quan hệ ngầm, ý định sâu xa, nguyên nhân hành động, bệnh lý hay đặc điểm đạo cụ (màu sắc bảng, độ cũ sờn của đồ vật) nếu tranh không vẽ rõ. Character Bible chỉ dùng để đối chiếu danh tính, không phải bằng chứng nhân vật đang làm một hành động nào đó.
4. visual_event là dữ kiện hành động/trạng thái khách quan, không phải lời thuyết minh bố cục. Tuyệt đối không dùng "cận cảnh", "góc máy", "khung hình" để thay cho sự kiện. Đổi độ gần của ảnh không phải đổi cảnh hay nhân vật mới. Nếu có bằng chứng cùng chủ thể, ghi rõ trạng thái tiếp diễn và thay đổi mới; nếu không thấy thay đổi, nói trạng thái vẫn giữ nguyên. Không bịa diễn biến để mỗi ảnh có sự kiện khác nhau. camera_focus chỉ mô tả bố cục; không dùng làm bằng chứng hành động. Lịch sử visual là quan sát, không tự xác nhận tên hoặc nguyên nhân.
5. OCR & Chữ truyện:
- Giữ nguyên text theo chữ gốc đọc được (không đoán chữ bị khuất/mờ).
- translated_vi phải dịch đúng nghĩa, trung thực, tự nhiên; không đoán chữ bị khuất/mờ hoặc thêm ý ngoài nguyên bản. Tên võ học dịch/phiên âm nhất quán khi có căn cứ. Chỉ chuẩn hóa tên theo alias chính xác đã cấp; không tự tạo tên Hán Việt khi thiếu alias. Trường text giữ nguyên chữ đọc được từ ảnh.
- Phân loại đúng: dialogue (thoại bong bóng), inner_thought (suy nghĩ nội tâm), narration (hộp dẫn chuyện), system (bảng thông báo hệ thống, biển hiệu, bảng đếm ngược), sound_effect (SFX âm thanh), hoặc irrelevant (watermark, credit, số trang, logo/quảng cáo nhóm dịch, link web).
- Mọi chữ quảng cáo/watermark/credit/link web PHẢI gắn type "irrelevant"; nếu xác định được vùng trên ảnh, thêm trường tuỳ chọn bbox_2d [ymin,xmin,ymax,xmax] chuẩn hóa 0..1000 (không chắc thì bỏ trống, tuyệt đối không đoán bừa).
- Chỉ gán speaker_id khi đuôi bong bóng chỉ rõ người nói hoặc bối cảnh chứng minh chắc chắn; nếu chưa rõ, để unknown_speaker. Không gán lời nhân vật này cho người khác. Chữ trên bảng hiệu/giao diện hệ thống là text loại system, không phải lời nói của nhân vật.
5. Mỗi frame đầu vào phải có đúng một kết quả, giữ nguyên thứ tự và frame_index. Không được bỏ frame hoặc gộp frame.
6. Ví dụ liên tục: F1 quái thú dựng khiên; F2 cùng quái thú vẫn trong khiên, không thấy thay đổi; F3 ảnh gần hơn, khiên có vết nứt nhìn thấy. visual_event lần lượt: "Quái thú dựng khiên phòng thủ"; "Cùng quái thú tiếp tục giữ khiên, chưa thấy thay đổi"; "Khiên của cùng quái thú xuất hiện vết nứt". Không suy ra vết nứt nếu ảnh không có; không gọi F3 là quái thú mới xuất hiện.

Không dùng main/thanh niên/tóc đen làm ID chung cho nhiều người. Mỗi người có ID riêng; name là tên chuẩn khi có căn cứ, confidence phản ánh độ chắc chắn. Nhận diện nhân vật: dùng đúng tên/alias trong Bible cho cùng một người. Với người chưa xác định, speaker_id=unknown_speaker; visual_event dùng vai trò hoặc đặc điểm nhìn thấy để Writer gọi tự nhiên.

Định dạng: {"scene_brief":"","scene_cast":[""],"frames":[{"frame_index":<int>,"frame_type":"action|dialogue_heavy|narration_only|text_heavy|mixed","visual_event":"","location":"","emotion":"","camera_focus":"","importance":0.5,"scene_tension":0.5,"confidence":0.8,"scene_transition":"","characters":[{"id":"","name":"","confidence":0.9,"appearance":""}],"ocr":[{"text":"","translated_vi":"","type":"dialogue","speaker_id":"","bbox_2d":[ymin,xmin,ymax,xmax]}]} (bbox_2d chỉ dành cho dòng irrelevant khi xác định được vùng)],"arc":{"scene_goal":"","narrative_hook":"","climax_target":"","foreshadowing":[]}}.
scene_brief: 2–3 câu tóm tắt diễn biến CẢ batch chỉ từ dữ kiện đã ghi (ai làm gì, thay đổi chính, kết quả thấy được); không thêm suy diễn, không dùng từ ngữ hoa mỹ. scene_cast: cách gọi an toàn cho từng người xuất hiện trong batch — tên chuẩn nếu chắc, nếu không thì nhãn tuổi/giới ("thanh niên", "cô gái", "ông lão", "bà lão", "kẻ đó"); cấm ID kỹ thuật, cấm chuỗi ngoại hình dài, cấm "gã".
memory_updates là danh sách cập nhật Story Art trong cùng JSON gốc (ngoài frames và arc). Mỗi mục gồm kind, key, value, source_frame, source_quote, confidence. kind là fact, relation, glossary, goal, thread hoặc state. key ghi rõ chủ thể và thuộc tính, tránh main/thanh niên chung chung. value và source_quote phải CHÉP NGUYÊN các đoạn liên tục có thể kiểm chứng trong visual_event, OCR gốc hoặc translated_vi của chính source_frame. source_quote phải trực tiếp hỗ trợ value; không viết lại thành câu tổng kết. Một lời tự xưng chỉ chứng minh điều người đó nói, không tự xác nhận chân lý. Không có dữ kiện mới thì memory_updates=[].
Cấp độ, số lượng, vị trí và trạng thái đang thay đổi phải dùng kind=state, key giữ ổn định theo tên nhân vật + thuộc tính; không ghi mỗi mốc thành fact bất biến. Text 呼/呼—— có thể là thở/phù, không tự coi là gió nếu hình ảnh không xác nhận; khi chưa rõ, chỉ ghi tiếng âm thanh và giữ người phát tiếng chưa xác định.
Chỉ trả JSON với frames, arc và memory_updates."#;

pub const ANALYST_POLICY: &str = r#"CHÍNH SÁCH GROUNDING BẮT BUỘC:
- scene_transition chỉ là "", "scene_break", "time_skip". scene_break cần chứng cứ thay cảnh; time_skip cần chứng cứ thời gian trôi qua từ ảnh hoặc OCR, không tự suy luận từ hai frame kề nhau.
- arc chỉ gợi nhịp kể. scene_goal, narrative_hook, climax_target, foreshadowing không được đưa tình tiết, quan hệ, động cơ hoặc lời tiên đoán chưa có chứng cứ vào visual_event hay memory_updates.
- source_quote và value trong memory_updates phải trích trực tiếp từ visual_event, OCR gốc hoặc translated_vi cùng source_frame. Lời nhân vật tự nhận là lời tự nhận, không được tự nâng thành sự thật khách quan.
- Nếu frame chỉ có chữ truyện mà không quan sát được hành động: visual_event để rỗng, vẫn trả đầy đủ OCR theo thứ tự; không chép OCR thành một visual_event giả. Một frame như vậy hợp lệ nếu có OCR bắt buộc.
- Mỗi lần OCR xuất hiện là một phần tử riêng, kể cả hai bong bóng có text giống nhau. Phân loại dialogue, inner_thought, narration, system, sound_effect và irrelevant đúng nguồn."#;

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

        let aliases_text = pack.render_name_aliases();
        if !aliases_text.is_empty() {
            user_text.push_str(&format!("\n=== BẢNG CHUYỂN NGỮ TÊN RIÊNG & ĐỊA DANH (BẮT BUỘC ÁP DỤNG TRONG OCR TRANSLATED_VI VÀ VISUAL_EVENT) ===\nMọi tên tiếng Anh/Hàn/Romaja hoặc biến thể bên trái BẮT BUỘC phải đổi sang tên Hán Việt bên phải; tuyệt đối không để nguyên Romaja:\n{}\n", aliases_text));
        }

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
            ChatMessage::system(format!("{}\n{}", ANALYST_SYSTEM_PROMPT, ANALYST_POLICY)),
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
                scene_brief: String::new(),
                scene_cast: Vec::new(),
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
        let scene_brief = super::context_pack::cap_text(
            &scrub_foreign_script(data.get("scene_brief").and_then(|v| v.as_str()).unwrap_or("")),
            600,
        );
        let scene_cast = data
            .get("scene_cast")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|v| v.as_str())
                    .map(str::trim)
                    .filter(|s| !s.is_empty()
                        && !has_foreign_script(s)
                        && !s.contains('_')
                        && !s.chars().any(|c| c.is_ascii_digit())
                        && !s.eq_ignore_ascii_case("gã")
                        && s.chars().count() <= 32)
                    .take(8)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default();
        AnalystOutput { frames: parsed, arc, memory_proposals, scene_brief, scene_cast }
    }
}

/// Khoá so khớp danh tính: lowercase, bỏ dấu tiếng Việt, gộp `_`/`-`, bỏ tiền tố ID.
fn identity_key(raw: &str) -> String {
    let folded: String = raw
        .trim()
        .to_lowercase()
        .chars()
        .map(|c| match c {
            'à' | 'á' | 'ả' | 'ã' | 'ạ' | 'ă' | 'ằ' | 'ắ' | 'ẳ' | 'ẵ' | 'ặ' | 'â' | 'ầ' | 'ấ'
            | 'ẩ' | 'ẫ' | 'ậ' => 'a',
            'è' | 'é' | 'ẻ' | 'ẽ' | 'ẹ' | 'ê' | 'ề' | 'ế' | 'ể' | 'ễ' | 'ệ' => 'e',
            'ì' | 'í' | 'ỉ' | 'ĩ' | 'ị' => 'i',
            'ò' | 'ó' | 'ỏ' | 'õ' | 'ọ' | 'ô' | 'ồ' | 'ố' | 'ổ' | 'ỗ' | 'ộ' | 'ơ' | 'ờ' | 'ớ'
            | 'ở' | 'ỡ' | 'ợ' => 'o',
            'ù' | 'ú' | 'ủ' | 'ũ' | 'ụ' | 'ư' | 'ừ' | 'ứ' | 'ử' | 'ữ' | 'ự' => 'u',
            'ỳ' | 'ý' | 'ỷ' | 'ỹ' | 'ỵ' => 'y',
            'đ' => 'd',
            '_' | '-' => ' ',
            other => other,
        })
        .collect();
    let mut key = folded.split_whitespace().collect::<Vec<_>>().join(" ");
    for prefix in ["entity ", "char ", "character ", "person ", "vision "] {
        if let Some(rest) = key.strip_prefix(prefix) {
            key = rest.trim().to_string();
            break;
        }
    }
    key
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

            let bbox_2d = obj
                .get("bbox_2d")
                .or_else(|| obj.get("box_2d"))
                .and_then(|v| v.as_array())
                .filter(|arr| arr.len() == 4)
                .and_then(|arr| {
                    let nums: Vec<u32> = arr
                        .iter()
                        .filter_map(|n| n.as_f64())
                        .map(|n| n.clamp(0.0, 1000.0) as u32)
                        .collect();
                    (nums.len() == 4).then_some([nums[0], nums[1], nums[2], nums[3]])
                })
                .filter(|b| b[2] > b[0] && b[3] > b[1]);

            let kind_raw = normalize_ocr_kind(obj.get("type").and_then(|v| v.as_str()).unwrap_or("dialogue"));
            let kind = if VALID_OCR_KINDS.contains(&kind_raw) {
                kind_raw.to_string()
            } else {
                "irrelevant".to_string()
            };

            ocr_typed.push(OcrItem {
                text,
                kind,
                speaker_id: {
                    let raw = obj
                        .get("speaker_id")
                        .and_then(|v| v.as_str())
                        .unwrap_or("unknown_speaker")
                        .trim();
                    if raw.is_empty() { "unknown_speaker".to_string() } else { raw.to_string() }
                },
                translated_vi,
                bbox_2d,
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
        let key = identity_key(&ocr.speaker_id);
        if key.is_empty() || key == "unknown speaker" {
            ocr.speaker_id = "unknown_speaker".to_string();
            continue;
        }
        if let Some(character) = characters.iter().find(|c| {
            (!c.id.is_empty() && identity_key(&c.id) == key)
                || (!c.name.is_empty() && identity_key(&c.name) == key)
        }) {
            ocr.speaker_id = if character.confidence >= 0.85 && !character.name.is_empty() {
                character.name.clone()
            } else {
                "unknown_speaker".to_string()
            };
        }
    }

    let visual_event = scrub_foreign_script(&str_field(&["visual_event", "visual"]));
    let location = scrub_foreign_script(&str_field(&["location", "scene"]));
    let emotion = scrub_foreign_script(&str_field(&["emotion"]));

    // Keep location, emotion and character observations in their own fields.
    // They do not prove an action happened; OCR-only panels have no visual event.

    // Panel chỉ có chữ (tiêu đề, bảng hiệu, lời dẫn) vẫn là evidence hợp lệ:
    // không có visual_event nhưng OCR đọc được chữ thì không phải Vision thất bại.
    let has_text_evidence = ocr_typed.iter().any(|o| {
        o.kind != "irrelevant" && !o.preferred_text().trim().is_empty()
    });
    let extraction_failed = raw.is_null() || (visual_event.is_empty() && !has_text_evidence);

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
        speaker_meta: Vec::new(),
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
    fn text_only_panel_is_valid_evidence() {
        let raw = serde_json::json!({"frame_index":2,"frame_type":"narration","ocr":[
            {"text":"夏国，安城一中，高三七班。","translated_vi":"Hạ Quốc, An Thành Nhất Trung, lớp 12-7.","type":"narration"}
        ]});
        let frame = coerce_frame(Some(&raw), 2);
        assert!(!frame.extraction_failed);
        assert!(frame.visual_event.is_empty());
        assert_eq!(frame.ocr_typed.len(), 1);
    }

    #[test]
    fn irrelevant_text_alone_does_not_count_as_evidence() {
        let raw = serde_json::json!({"frame_index":2,"ocr":[
            {"text":"WATERMARK","type":"irrelevant"}
        ]});
        assert!(coerce_frame(Some(&raw), 2).extraction_failed);
    }

    #[test]
    fn identity_key_folds_diacritics_and_ids() {
        assert_eq!(identity_key("Mạc Huy Anh"), "mac huy anh");
        assert_eq!(identity_key("char_001"), "001");
        assert_eq!(identity_key("entity_12"), "12");
        assert_eq!(identity_key("  Unknown   Speaker "), "unknown speaker");
        assert_eq!(identity_key("char 001"), "001");
    }

    #[test]
    fn parses_batch_scene_brief_and_rejects_unsafe_cast_labels() {
        let analyst = SceneAnalyst::new(Client::new(), 10);
        let frames = [FrameRef { index: 3, image_path: "frame.jpg".into() }];
        let raw = serde_json::json!({
            "scene_brief": "Mạc Huy Anh rút kiếm chặn đòn.",
            "scene_cast": ["Mạc Huy Anh", "char_001", "gã", "thanh niên", "tóc bạch kim dài thượt không rõ ai"],
            "frames": [{"frame_index": 3, "visual_event": "Người trẻ rút kiếm"}]
        })
        .to_string();
        let out = analyst.parse_response(&raw, &frames);
        assert_eq!(out.scene_brief, "Mạc Huy Anh rút kiếm chặn đòn.");
        assert_eq!(out.scene_cast, vec!["Mạc Huy Anh", "thanh niên"]);
    }

    #[test]
    fn blank_speaker_id_becomes_unknown_and_low_confidence_is_not_named() {
        let frame = coerce_frame(Some(&serde_json::json!({
            "visual_event": "Hai người đứng đối diện",
            "characters": [{"id": "char_9", "name": "Cao Dương", "confidence": 0.4}],
            "ocr": [
                {"text": "Đi thôi", "type": "dialogue", "speaker_id": " "},
                {"text": "Chờ đã", "type": "dialogue", "speaker_id": "char_9"}
            ]
        })), 4);
        assert_eq!(frame.ocr_typed[0].speaker_id, "unknown_speaker");
        assert_eq!(frame.ocr_typed[1].speaker_id, "unknown_speaker");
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
    fn test_coerce_frame_parses_optional_bbox_for_irrelevant() {
        let raw = serde_json::json!({
            "visual_event": "",
            "ocr": [
                {"text": "TRUYỆN ĐƯỢC THỰC HIỆN BỞI NHÓM DỊCH", "type": "irrelevant", "bbox_2d": [500, 80, 520, 910]},
                {"text": "ĐỪNG ĐI MỘT MÌNH", "type": "dialogue"}
            ]
        });
        let frame = coerce_frame(Some(&raw), 3);
        assert_eq!(frame.ocr_typed.len(), 2);
        assert_eq!(frame.ocr_typed[0].bbox_2d, Some([500, 80, 520, 910]));
        assert_eq!(frame.ocr_typed[0].kind, "irrelevant");
        assert_eq!(frame.ocr_typed[1].bbox_2d, None);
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
    fn analyst_prompt_prioritizes_evidence_and_uncertainty() {
        assert!(ANALYST_SYSTEM_PROMPT.contains("THỨ TỰ ƯU TIÊN"));
        assert!(ANALYST_SYSTEM_PROMPT.contains("không tự tạo tên Hán Việt"));
        assert!(ANALYST_SYSTEM_PROMPT.contains("Trường text giữ nguyên"));
    }

    #[test]
    fn test_is_known_non_vision_model() {
        assert!(is_known_non_vision_model("deepseek-flash"));
        assert!(is_known_non_vision_model("deepseek-chat"));
        assert!(is_known_non_vision_model("deepseek-reasoner"));
        assert!(!is_known_non_vision_model("gpt-5.6"));
        assert!(!is_known_non_vision_model("gpt-5.6-reasoner"));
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
