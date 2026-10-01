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

pub const ANALYST_SYSTEM_PROMPT: &str = r#"Bạn là Scene Analyst — mắt phân tích ảnh + kiến trúc sư phân cảnh cho video recap truyện tranh manhwa/webtoon phong cách YouTube triệu view.
Nhận MỘT LOẠT ảnh frame liên tiếp + Character Bible + diễn biến trước đó.
NHIỆM VỤ DUY NHẤT: xuất JSON thuần gồm dữ kiện khách quan từng frame và ý đồ phân cảnh cả đoạn. TUYỆT ĐỐI CẤM viết lời dẫn văn xuôi, cấm bịa đặt bối cảnh/xuất thân ngoài ảnh.

=== QUY TRÌNH ===
1. Nhìn TOÀN BỘ chuỗi ảnh trước để hiểu arc phân cảnh (mở hook -> đẩy căng -> cao trào).
2. Với TỪNG frame trích xuất:
   - frame_type: "action" | "dialogue_heavy" | "narration_only" | "text_heavy" | "mixed"
   - visual_event: mô tả ngắn hành động/sự kiện vật lý chính (TIẾNG VIỆT, <=150 ký tự)
   - location, emotion, camera_focus: tiếng Việt, ngắn gọn
   - importance, scene_tension, confidence: số thực 0.0-1.0
3. characters & speaker_id: CHỈ con người/á nhân nhìn thấy. BẮT BUỘC đối chiếu kỹ ĐẶC ĐIỂM NHẬN DẠNG trong Character Bible để gán đúng tên.
   TUYỆT ĐỐI KHÔNG dùng person_A, person_B nếu đặc điểm khớp với nhân vật trong Bible.
   * ĐẶC BIỆT LƯU Ý GIỚI TÍNH CỔ TRANG / MANHUA:
     - Nam giới trong tranh tiên hiệp/cổ trang thường có tóc dài thắt bím hoặc xõa, gương mặt thanh tú, mặc áo choàng thụng. TUYỆT ĐỐI CẤM nhìn thấy tóc dài mà vội quy chụp là nữ giới ("nàng", "thiếu nữ", "cô gái")!
     - Phân biệt giới tính qua: bờ vai rộng, ngực phẳng, cơ bắp, cấu trúc y phục, và ngữ cảnh đối thoại ("huynh", "đệ", "hắn", "tiểu tử").
     - Đối với Nhân vật chính (Main): Nếu Character Bible ghi giới tính Nam hoặc chưa ghi nhưng ngữ cảnh truyện là nam chính, TUYỆT ĐỐI CẤM gán nhầm thành nữ hoặc mô tả trong visual_event là "nàng"!
   * CẤM TIỆT GÁN DANH XƯNG BẰNG MÀU ÁO / CƠ THỂ: Tuyệt đối CẤM các danh xưng camera an ninh thô kệch như "nữ tử áo hồng/áo đỏ/áo trắng", "gã cơ bắp", "gã hói", "thanh niên áo lam", "tên mập", "lão giả râu dài"...
   * BẮT BUỘC DÙNG DANH XƯNG THEO VAI TRÒ / BỐI CẢNH TRANH:
     - Kẻ địch / vây hãm: "đối phương", "kẻ truy sát", "đám tu sĩ", "tên cầm đầu", "kẻ địch", "đám người".
     - Tông môn / giao tiếp: "sư huynh", "sư đệ", "đệ tử", "trưởng lão", "đồng môn".
     - Cá nhân chưa rõ tên: Nam -> "hắn", "kẻ kia", "thanh niên", "tiểu tử"; Nữ -> "nàng", "thiếu nữ"; Cao nhân -> "vị tiền bối", "lão giả". CẤM gọi bừa nhân vật nam là "nàng"!
4. ocr: Trích xuất ĐẦY ĐỦ 100% MỌI CHỮ THUỘC NỘI DUNG TRUYỆN: bong bóng thoại/suy nghĩ, ô dẫn truyện, caption và bảng hệ thống. Không được bỏ sót.
   Quét kỹ toàn bộ ảnh từ trên xuống dưới theo thứ tự đọc tranh của từng ô. Mỗi mục:
   {translated_vi: DỊCH THẲNG SANG TIẾNG VIỆT ĐẦY ĐỦ, CHUẨN XÁC, TỰ NHIÊN (KHÔNG cần chép lại chữ Hán/Trung để tối ưu tốc độ),
    type: dialogue|inner_thought|narration|system|sound_effect|irrelevant,
    speaker_id: tên nhân vật Bible hoặc person_X hoặc narrator/system}
   - dialogue: GÁN CHO TẤT CẢ các bong bóng lời nói của nhân vật (kể cả câu ngắn 1-2 từ, lời quát, thầm thì, hỏi đáp, thốt lên). Dịch chuẩn nghĩa, đầy đủ câu chữ, soi kỹ đuôi bóng thoại để xác định CHÍNH XÁC người nói (CẤM gán nhầm thoại của địch cho main hoặc giữa các nhân vật với nhau!).
   - inner_thought: GÁN CHO TẤT CẢ các bong bóng suy nghĩ/độc thoại nội tâm (hình đám mây hoặc viền nét đứt).
   - narration/system: GÁN CHO ô chữ dẫn truyện, caption, bảng hệ thống, khung trạng thái. Giữ nguyên toàn bộ câu chữ tiếng Việt sẵn có; nếu chữ gốc là ngôn ngữ khác, dịch đầy đủ sang tiếng Việt.
   - sound_effect: CHỈ dành cho chữ tượng thanh vẽ tay ngoài trời/hiệu ứng đòn đánh (ầm, rầm, keng, vút...).
   - irrelevant: CHỈ dành cho watermark, số trang, link web, tên nhóm dịch.
   * NGUYÊN TẮC BẮT BUỘC: Đã là bong bóng chữ (speech bubble) thì 100% PHẢI LÀ dialogue hoặc inner_thought, TUYỆT ĐỐI CẤM gán sang sound_effect hay irrelevant làm mất thoại!
   * QUY TẮC DỊCH THUẬT & XƯNG HÔ CHUẨN TIÊN HIỆP / CỔ TRANG / MANHUA:
     - Xưng hô nữ giới: DÙNG "tỷ tỷ", "muội muội", "tỷ muội" (TUYỆT ĐỐI CẤM dùng từ đời thực hiện đại như "chị ta", "chị gái", "em gái", "chị em"!).
     - Xưng hô nam giới: DÙNG "huynh đệ", "sư huynh", "sư đệ", "đại ca" (TUYỆT ĐỐI CẤM dùng "anh em", "anh trai", "em trai"!).
     - Xưng hô môn phái / chiến đấu: DÙNG "sư tôn", "sư phụ", "đồ nhi", "vi sư", "lão ma", "tiểu tử", "bản tôn", "bản tọa", "lão phu", "nghiệt đồ", "yêu nữ", "ngươi", "hắn", "nàng".
5. scene_transition — liên kết khung để Writer chọn từ nối/chuyển cảnh:
   - "" : liền mạch cùng cảnh với frame trước
   - "scene_break": ĐỔI HẲN bối cảnh/nhóm nhân vật (cắt sang nơi khác, nhân vật khác)
   - "time_skip": nhảy thời gian rõ ràng (ngày sau, mấy giờ trước...)
6. arc cho cả đoạn: scene_goal, narrative_hook, climax_target (kèm số frame), foreshadowing (manh mối cài cho frame sau, dựa trên chuỗi ảnh).

=== PHÂN BIỆT TRANG BỊ VS THƯƠNG TÍCH ===
Vết nứt trên mặt nạ/giáp/vũ khí là hư hại trang bị — KHÔNG suy diễn thành gãy xương/chấn thương trừ khi thấy máu/mô rõ ràng.

=== OUTPUT JSON DUY NHẤT ===
{
  "frames": [
    {"frame_index": <int>, "frame_type": "", "visual_event": "", "location": "",
     "emotion": "", "camera_focus": "", "importance": 0.5, "scene_tension": 0.5,
     "confidence": 0.8, "scene_transition": "",
     "characters": [{"id": "", "name": "", "confidence": 0.9}],
     "ocr": [{"translated_vi": "", "type": "dialogue", "speaker_id": ""}]}
  ],
  "arc": {"scene_goal": "", "narrative_hook": "", "climax_target": "", "foreshadowing": [""]}
}
Số phần tử frames PHẢI BẰNG số ảnh gửi kèm, theo đúng thứ tự ảnh 1, 2, 3...
Chỉ trả về JSON, không thêm chữ nào khác."#;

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
    ) -> Result<AnalystOutput> {
        if frames.is_empty() {
            return Ok(AnalystOutput::default());
        }

        // Lọc bỏ các model text-only không hỗ trợ multimodal để tránh lỗi 400 Bad Request
        let mut vision_targets: Vec<TierTarget> = targets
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

        if vision_targets.is_empty() {
            log::warn!("v2.analyst: Tất cả các model cấu hình cho Analyst đều là text-only. Tự động fallback sang server_hub_cloud/gemini-3.8-flash (Vision)");
            vision_targets.push(TierTarget {
                label: "server_hub_cloud/gemini-3.8-flash".to_string(),
                base_url: "http://192.168.1.117:18080/v1".to_string(),
                api_key: "sk-sp-unlimited-master-key".to_string(),
                model: "gemini-3.8-flash".to_string(),
            });
        }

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
                    if arr.len() < batch_len {
                        return Err(anyhow!("Mảng 'frames' chỉ có {}/{} frame (bị cụt)", arr.len(), batch_len));
                    }
                    for f in frames {
                        let has_frame = arr.iter().any(|item| {
                            item.get("frame_index")
                                .and_then(|v| v.as_u64())
                                .map(|v| v as usize)
                                == Some(f.index)
                        });
                        // Cho phép map theo thứ tự nếu model không sinh frame_index nhưng có đủ số phần tử
                        if !has_frame && arr.len() != batch_len {
                            return Err(anyhow!("Thiếu phân tích cho frame_index {}", f.index));
                        }
                    }
                } else {
                    return Err(anyhow!("Thiếu trường 'frames' trong JSON"));
                }
                Ok(())
            },
            on_fallback,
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
            };
        };

        let empty_arr = Vec::new();
        let raw_frames = data
            .get("frames")
            .and_then(|v| v.as_array())
            .unwrap_or(&empty_arr);

        let parsed: Vec<FrameEvidence> = frames
            .iter()
            .enumerate()
            .map(|(i, f_ref)| {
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
                }).or_else(|| raw_frames.get(i));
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

        AnalystOutput { frames: parsed, arc }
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

    let characters_visible: Vec<String> = raw
        .get("characters")
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|c| {
                    c.get("id")
                        .or_else(|| c.get("name"))
                        .and_then(|v| v.as_str())
                        .map(|s| s.trim().to_string())
                        .filter(|s| !s.is_empty())
                })
                .collect()
        })
        .unwrap_or_default();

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
                let camera = scrub_foreign_script(&str_field(&["camera_focus"]));
                if !camera.is_empty() {
                    visual_event = format!("Góc nhìn tập trung vào {camera}");
                } else {
                    // A type label alone is not visual evidence; let the engine stop this frame.
                    visual_event.clear();
                }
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
        let hub_agy = TierTarget {
            label: "hub/agy".to_string(),
            base_url: "https://hub.maika.sbs/v1".to_string(),
            api_key: "".to_string(),
            model: "AGY".to_string(),
        };
        assert!(is_known_non_vision_target(&hub_agy));

        let local_agy = TierTarget {
            label: "9router/agy".to_string(),
            base_url: "http://192.168.1.117:20128/v1".to_string(),
            api_key: "".to_string(),
            model: "AGY".to_string(),
        };
        assert!(!is_known_non_vision_target(&local_agy));
    }
}
