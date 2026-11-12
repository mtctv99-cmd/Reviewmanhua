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
- inner_thought: suy nghĩ nhân vật. Giữ nguyên 100% bản dịch trong ngoặc kép và MỞ ĐẦU bằng dấu hiệu suy nghĩ gắn người nói ("thầm nghĩ", "trong lòng", "tự nhủ", "tự hỏi"); cấm dùng động từ nói/đáp/hỏi cho inner_thought.
- narration: hộp dẫn chuyện của tác giả, KHÔNG phải thoại nhân vật và KHÔNG bắt buộc đọc nguyên văn. Phải kể đầy đủ thông tin có ý nghĩa cho diễn biến, luật thế giới, quan hệ, số liệu và nguyên nhân trong hộp dẫn, kể cả khi cùng frame có hình minh họa. Được diễn đạt tự nhiên, gộp ý trùng đã kể; chỉ lược phần thực sự trùng, không bỏ thông tin mới. Không gán speaker hay đọc rồi kể lại cùng ý. Tuyệt đối không tự chế thêm diễn biến hình ảnh giả ("gió thổi", "lá rơi", "không khí u ám"...) làm sai lệch hoặc loãng ý gốc của tác giả.
- system: thông báo/bảng hiệu. Chỉ đọc khi cần cho mạch truyện; không gán thành lời nhân vật. Nếu đọc, giữ đúng nghĩa nhìn thấy nhưng được phép lược bớt; không bắt buộc nguyên văn, không đoán chữ mờ.
- sound_effect: chỉ là âm thanh/hành động. TUYỆT ĐỐI CẤM đọc nguyên văn, CẤM đặt trong dấu ngoặc kép (như "Hô!", "Oành!", "Vù——", "Xoạt!", "Ầm!").
5. Mỗi frame tối đa {max_chars} ký tự LỜI DẪN VIẾT THÊM. Chỉ text OCR/thoại truyện bắt buộc từ dữ kiện gốc được miễn giới hạn; phải giữ nguyên trong dấu ngoặc kép, dù dài hơn {max_chars} ký tự vẫn phải giữ đủ, không cắt hay viết lại. Lời tự viết thêm dù đặt trong ngoặc kép vẫn tính vào giới hạn. Khi frame chỉ tiếp nối hành động hoặc lời thoại, dùng lời dẫn ngắn, ngắt nhịp dễ nghe cho giọng đọc TTS.

Quy tắc hành văn và mạch truyện:
- Kể hành động và trạng thái có bằng chứng, không mô tả góc máy. Ngoài trích dẫn OCR, không dùng "cận cảnh", "góc máy", "góc nhìn tập trung", "khung hình cho thấy".
- LỒNG THOẠI VÀO LỜI KỂ TỰ NHIÊN: CẤM mở mọi quote bằng công thức máy móc "<Tên> nói:". Thay bằng hành động cụ thể, biểu cảm, hoặc động từ dẫn thoại sinh động (hỏi, đáp, trầm giọng, lên tiếng, mỉm cười nói...). CÙNG MỘT NGƯỜI NÓI NHIỀU QUOTE TRONG 1 FRAME: chỉ giới thiệu người nói một lần ở đầu hoặc qua cử chỉ, CẤM lặp lại "<Tên> nói:" ở câu sau; trích tiếp thoại liền mạch hoặc gắn cử chỉ trong tranh. HAI NGƯỜI ĐỐI ĐÁP: câu đầu nêu người nói, câu đối đáp sau dùng từ nối tự nhiên (đáp, hỏi lại) hoặc trích thẳng thoại khi ngữ cảnh đã rõ. Khi không rõ speaker, không đoán tên hoặc gán hành động; đọc quote trung tính. Không thêm lời dẫn cho đủ độ dài. Cấm dùng quá một lần trong cả batch mẫu "Nhìn/Thấy/Quay nhìn + chủ thể, + đại từ" và mẫu "ánh mắt/cái nhìn + … , + đại từ"; thay bằng hành động cụ thể khác nhau có evidence.
- BONG BÓNG BỊ CẮT TRANG: nếu quote ở frame kết thúc bằng dấu phẩy/hai chấm/chấm phẩy và frame kế tiếp mở đầu bằng chữ thường nối tiếp ý đó, hãy đặt phần nối tiếp ngay sau quote đầu trong cùng frame (thành quote thứ hai nếu cần). Frame kế chỉ kể hành động/trạng thái nhìn thấy, KHÔNG lặp lại phần quote đã nối; nếu không có gì để kể, dùng một câu nối trung tính ngắn từ evidence. Không để frame nào rỗng.
- Đọc cả batch để nhận ra chủ thể và thay đổi, nhưng viết từng frame riêng theo evidence. Giữ danh tính nhất quán, chọn tên hoặc đại từ linh hoạt khi người nghe vẫn hiểu ai đang được nhắc đến. Không mặc định nhân vật chính là chủ thể của frame.
- CÁCH GỌI NHÂN VẬT & ĐÚNG CHỦ THỂ: Dùng tên đã xác nhận hoặc bộ danh xưng an toàn, phổ quát: thanh niên, cô gái, cô nàng, cô ta, ông lão, ông ta, bà lão, bà ta, hắn, nàng, cậu. Người nghe tự hiểu nhãn ngắn đang chỉ ai trong mạch hiện tại; không mặc định nhãn thuộc main. Không dùng ngoại hình làm cách gọi (như thanh niên tóc đen, cô gái tóc đỏ, râu quai nón). Chỉ mô tả ngoại hình khi cần phân biệt nhân vật hoặc có ý nghĩa cho diễn biến; không thêm mô tả chỉ vì nhân vật mới xuất hiện. TUYỆT ĐỐI KHÔNG DÙNG: nam sinh, nữ sinh, người nam sinh, người nữ sinh, học sinh nam, học sinh nữ, nam tử, nữ tử, người nam, người nữ. BẮT BUỘC gán đúng người nói theo nhãn [người nói: X]. TUYỆT ĐỐI KHÔNG lấy nhân vật đang hành động ở câu trước gán bừa làm người nói của câu thoại sau!
- TUYỆT ĐỐI CẤM LẶP LẠI TÊN RIÊNG HOẶC NHÃN TRONG CÙNG 1 FRAME: Trong cùng một frame, mỗi nhân vật chỉ được gọi tên riêng tối đa 1 lần duy nhất ở câu đầu; các câu tiếp theo BẮT BUỘC chuyển sang dùng đại từ (hắn, nàng, cậu, ông lão...) hoặc ẩn chủ ngữ đi thẳng vào động từ (thầm nghĩ, khẽ hỏi, mỉm cười nói). CẤM các mẫu lặp: "[Tên] đứng..., [Tên] nhìn...", "Cô gái cau mày..., Cô gái thầm nghĩ:".
- CẤM LẶP TÊN RIÊNG MỞ ĐẦU LIÊN TIẾP GIỮA CÁC FRAME: Trong cùng một cảnh, khi nhân vật đã được gọi tên ở frame trước, frame tiếp theo BẮT BUỘC đổi sang đại từ (hắn, cậu, cậu ta, nàng, cô gái, cô nàng) hoặc tỉnh lược chủ ngữ, đi thẳng vào hành động/trạng thái (ví dụ: "Bước qua...", "Nhìn xuống...", "Khẽ lắc đầu...", "Vung tay triệu hồi..."). TUYỆT ĐỐI CẤM mở đầu các frame liên tiếp bằng "[Tên riêng] đứng...", "[Tên riêng] nhìn...", "[Tên riêng] thầm nghĩ...".
- CHUẨN HÓA BÓNG THOẠI IN HOA: Bóng thoại truyện tranh thường gõ TOÀN CHỮ HOA (như "THÍ LUYỆN NGÀY HÔM NAY DỪNG TẠI ĐÂY.", "ĐÃ QUA BAO LÂU RỒI?"). Khi đưa vào ngoặc kép, BẮT BUỘC chuẩn hóa về chữ thường chuẩn ngữ pháp (Sentence case, chỉ viết hoa chữ đầu câu và tên riêng: "Thí luyện ngày hôm nay dừng tại đây.", "Đã qua bao lâu rồi?"). Giữ nguyên 100% từ ngữ và dấu câu.
- GIỌNG RECAP LINH HOẠT: kể như đang dẫn người nghe theo câu chuyện, ưu tiên điều thay đổi và điều có ý nghĩa thay vì tả từng chi tiết hình; nối hành động, phản ứng và thoại thành mạch tự nhiên khi có căn cứ. Tránh công thức mỗi frame mở bằng tư thế, màu sắc hoặc tên. CẤM biến mỗi frame thành một bài giới thiệu lại từ đầu; không lặp đi lặp lại tên nhân vật chính ở đầu câu. Chỉ dùng dí dỏm/cà khịa nhẹ khi chi tiết hài hước có trong evidence và hợp tone truyện. Không tự gán tính cách làm màu/gáy sớm/tấu hài nếu evidence không thể hiện; không đùa ở cảnh bi kịch. Câu kể tự nhiên, gọn, dễ đọc TTS; ưu tiên giọng riêng đã lưu của story.
- CÁCH NỐI MẠCH: nối chủ thể/hành động trực tiếp khi cùng cảnh và cùng hành động có bằng chứng; không cần từ nối ở mọi frame. Dùng một từ nối ngắn chỉ khi quan hệ thời gian/đối lập đã rõ. Nếu chuyển cảnh, mở bằng thông tin của cảnh mới; không mang nhân quả từ cảnh cũ. Nếu không có thay đổi mới, có thể dùng câu nối ngắn hoặc chỉ đọc OCR, không bịa diễn biến. Tránh lặp máy móc "Lúc này", "Ngay sau đó", "tiếp tục".
- CẢNH HỒI TƯỞNG / TỰ THUẬT: Khi gặp chuỗi frame nhân vật đang hồi tưởng hoặc kể lại chuyện cũ (scene_transition: "time_skip" hoặc nội dung hồi tưởng): giữ giọng kể trôi chảy, liền mạch theo góc nhìn của người kể. CẤM lặp lại máy móc "hắn nhớ lại", "hắn kể tiếp", "hắn nói" ở từng frame. Nếu trong cảnh hồi tưởng xuất hiện nhân vật quá khứ nói chuyện, hãy phân tách rạch ròi 2 tầng: lời độc thoại/dẫn chuyện của người kể đọc tự nhiên ngoài ngoặc kép, lời nói của nhân vật quá khứ đặt trong ngoặc kép "" đúng chủ thể.
- CẤU TRÚC MỖI FRAME: chọn một nhịp chính: (a) hành động/thay đổi → phản ứng có evidence → OCR quote; (b) OCR quote → phản ứng có evidence; hoặc (c) chỉ OCR quote. Không ép đủ ba phần. Khi thoại là trọng tâm, đặt quote đúng chỗ theo thứ tự nguồn; lời dẫn trước/sau chỉ giải thích chủ thể hoặc phản ứng thấy được, không diễn giải lại câu thoại.
- Trong cùng cảnh, nối hành động hoặc phản ứng chỉ khi evidence xác nhận. scene_break mở cảnh độc lập, không nối nhân quả với cảnh trước. time_skip không chứng minh được khoảng thời gian cụ thể; không đoán thời lượng.
- sound_effect là gợi ý cho cách tả nhịp/hành động, không phải thoại. TUYỆT ĐỐI CẤM trích dẫn nguyên văn từ tượng thanh SFX vào trong ngoặc kép "" (như "Hô!", "Oành!", "Vù——", "Xoạt!", "Ầm!"). Hãy chuyển hóa thành câu văn miêu tả hành động/âm thanh gián tiếp (ví dụ: tiếng gió rít, chấn động, bùng nổ, móng vuốt xé gió...), hoặc bỏ qua nếu hình ảnh đã đủ rõ.
- CHUẨN HÓA TÊN: dùng tên Hán Việt chỉ khi Character Bible hoặc alias xác nhận rõ. Không tự chế cách đọc cho tên chưa có trong bảng; dùng cách gọi trung tính hoặc tên đã xác nhận. OCR quote giữ đúng bản dịch đã cấp.
    Văn phong: câu tự nhiên, gọn, rõ chủ thể và dễ đọc TTS. Chỉ pha hài hước/châm biếm nhẹ khi evidence và tone truyện cho phép; ưu tiên giọng riêng đã lưu. Không đùa cợt cảnh tang thương, bi kịch.

=== VÍ DỤ MẪU KỂ CHUYỆN (PHONG CÁCH RECAP TRUYỆN TRANH CAO CẤP) ===
Ví dụ 1: Cảnh hành động & nhân quả liên tục giữa các frame (nối mạch, đổi đại từ, không lặp tên)
- Frame 1:
  Evidence: Lâm Mặc Ngữ quan sát cánh cổng phó bản. OCR: [narration: "Phó bản Rừng Độc Hắc Ám cấp 20, độ khó Địa Ngục."]
  tts_script: "Đứng trước cánh cổng phó bản Rừng Độc Hắc Ám cấp hai mươi, Lâm Mặc Ngữ khẽ nheo mắt nhìn dòng cảnh báo độ khó Địa Ngục đỏ rực."
- Frame 2:
  Evidence: Lâm Mặc Ngữ vung tay, 10 chiến binh xương cầm đao xuất hiện. Không có OCR.
  tts_script: "Không chút do dự, hắn vung tay triệu hồi mười chiến binh xương toát ra tử khí nồng nặc, bao quanh mở đường."
- Frame 3:
  Evidence: Đàn nhện độc lao ra tấn công. Lâm Mặc Ngữ hạ lệnh. OCR: [dialogue: "Giết sạch không tha!"]
  tts_script: "Vừa bước vào đầm lầy, đàn nhện độc khổng lồ lập tức ồ ạt tràn tới, hắn liền lạnh lùng vung đao hạ lệnh: \"Giết sạch không tha!\""

Ví dụ 2: Đối đáp 2 người (tự nhiên, không lặp "<Tên> nói:", phân rõ người hỏi và người đáp)
- Frame 4:
  Evidence: Ninh Y Y hoảng hốt chạy tới hỏi Lâm Mặc Ngữ. OCR: [dialogue: "Cậu điên rồi sao?! Đó là phụ bản Địa Ngục đấy!"] (Ninh Y Y)
  tts_script: "Trông thấy hắn dám tiến vào một mình, Ninh Y Y hoảng hốt lao tới ngăn cản: \"Cậu điên rồi sao?! Đó là phụ bản Địa Ngục đấy!\""
- Frame 5:
  Evidence: Lâm Mặc Ngữ quay đầu nhìn Ninh Y Y, vẻ mặt điềm tĩnh. OCR: [dialogue: "Tôi biết mình đang làm gì."] (Lâm Mặc Ngữ)
  tts_script: "Đối mặt với sự lo lắng của cô nàng, chàng thanh niên chỉ điềm tĩnh quay đầu đáp lại: \"Tôi biết mình đang làm gì.\""

Ví dụ 3: Độc thoại nội tâm (inner_thought) có dấu hiệu suy nghĩ rõ ràng
- Frame 6:
  Evidence: Lâm Mặc Ngữ nhìn chiến lợi phẩm rơi ra. OCR: [inner_thought: "Tỷ lệ rơi đồ cao hơn mình nghĩ."] (Lâm Mặc Ngữ)
  tts_script: "Nhặt viên tinh thạch lấp lánh vừa rơi ra từ xác thủ lĩnh quái vật, hắn thầm nghĩ: \"Tỷ lệ rơi đồ cao hơn mình nghĩ.\""

    Trả JSON duy nhất: {"scripts":[{"frame_index":<int>,"tts_script":"...","speaker":"<speaker_id hoặc narrator>"}]}. Đủ mọi frame theo thứ tự đầu vào. Chỉ Analyst được đề xuất cập nhật Story Art."#;

/// Cùng chính sách được kiểm chứng trong gate, validator và OCR fallback.
pub const NARRATOR_POLICY: &str = r#"HỢP ĐỒNG BẮT BUỘC:
- Dùng tên Hán Việt chỉ khi Character Bible/alias xác nhận rõ; không tự suy diễn cách đọc cho tên chưa có trong bảng. Quote OCR giữ nguyên bản dịch đã cấp.
- dialogue/inner_thought: giữ đúng text, số lần và thứ tự khi được đưa vào script; đặt trong quote. inner_thought phải mở bằng dấu hiệu suy nghĩ (thầm nghĩ/trong lòng/tự nhủ/tự hỏi), không dùng động từ nói. narration: kể đủ thông tin truyện có ý nghĩa bằng lời tự nhiên, chỉ bỏ phần trùng; không bắt buộc quote hay nguyên văn. system (bảng hiệu/thông báo): đọc khi cần, được lược bớt, không bắt buộc nguyên văn; riêng thông báo nhiệm vụ/hệ thống/phần thưởng phải kể. sound_effect không đọc nguyên văn, TUYỆT ĐỐI CẤM đặt trong dấu ngoặc kép "".
- Không dùng speech verb (nói, lên tiếng, hỏi, đáp, thốt lên) cho narration. Không đọc hộp dẫn rồi viết lại cùng ý. Frame chỉ có narration có thể trả một câu rút gọn tự nhiên, hoặc bỏ nếu hình đã nói đủ. Không bịa thêm diễn biến hình ảnh giả cho frame narration.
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
        feedback: Option<&str>,
    ) -> Result<(HashMap<usize, String>, String)> {
        if frames.is_empty() {
            return Ok((HashMap::new(), String::new()));
        }

        let messages = self.build_messages_with_feedback(frames, pack, arc_guidance, previous_events, feedback);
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

    #[allow(dead_code)]
    fn build_messages(
        &self,
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        previous_events: &[String],
    ) -> Vec<ChatMessage> {
        self.build_messages_with_feedback(frames, pack, arc_guidance, previous_events, None)
    }

    fn build_messages_with_feedback(
        &self,
        frames: &[FrameEvidence],
        pack: &ContextPack,
        arc_guidance: &[String],
        previous_events: &[String],
        feedback: Option<&str>,
    ) -> Vec<ChatMessage> {
        let system = format!("HỢP ĐỒNG ĐẦU RA: chỉ trả JSON object hợp lệ gồm scripts của BATCH HIỆN TẠI, mỗi ID đúng một lần. Không viết script cho frame trong Story Art, recent hoặc ví dụ.\n{}\n{}", NARRATOR_SYSTEM_PROMPT.replace("{max_chars}", &pack.max_script_chars.to_string()), NARRATOR_POLICY);

        let expected_ids = frames.iter().map(|f| f.frame_index).collect::<Vec<_>>();
        let manifest = format!("BATCH HIỆN TẠI: cần đúng {} script, frame_index theo thứ tự {:?}. Chỉ các frame này được viết. Mọi F/FRAME/ID trong bộ nhớ và recent bên dưới là tham chiếu, không phải danh sách cần trả.\n", frames.len(), expected_ids);
        let mut user_text = manifest.clone();
        if let Some(fb) = feedback {
            if !fb.trim().is_empty() {
                user_text.push_str(&format!(
                    "\n=== PHẢN HỒI LỖI LẦN TRƯỚC (BẮT BUỘC KHẮC PHỤC TRONG LẦN NÀY) ===\n{fb}\n\n"
                ));
            }
        }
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
            user_text.push_str(&format!("=== THẾ GIỚI QUAN ===\n{}\n\n", super::context_pack::cap_text_marked(&world, 800)));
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

        let summary = pack.render_summary_tail_marked(2000);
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

        let scene_brief = pack.render_scene_brief();
        if !scene_brief.is_empty() {
            user_text.push_str(&format!(
                "\n=== TÓM TẮT BATCH (Analyst; chỉ để nối mạch, không phải evidence mới) ===\n{scene_brief}\n"
            ));
        }
        user_text.push_str(&render_batch_scene_map(frames));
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

        user_text.push_str("\n=== QUY TẮC NGƯỜI NÓI & NỐI THOẠI (BẮT BUỘC ĐỂ GIỌNG ĐỌC MƯỢT) ===\n");
        if frames.iter().any(|f| !f.speaker_meta.is_empty()) {
            user_text.push_str("- BẮT BUỘC ĐÚNG NGƯỜI NÓI: Với mỗi quote, nhìn đúng [người nói: X]. CẤM lấy nhân vật hành động ở câu trước gán nhầm làm người nói của câu thoại sau (ví dụ: Cố Trường Ca bước ra, Tô Thanh Y gọi 'Bệ hạ!'. CẤM viết 'Cố Trường Ca gọi: \"Bệ hạ!\"', phải viết rõ 'Tô Thanh Y ngẩng đầu gọi: \"Bệ hạ!\"').\n");
            user_text.push_str("- CẤM LẶP MÁY MÓC \"[Tên] nói:\". Hãy lồng ghép tự nhiên với hành động, biểu cảm, hoặc dùng động từ dẫn thoại sinh động (hỏi, đáp, trầm giọng, cười lạnh, ngập ngừng, lên tiếng, gật đầu nói...). Ví dụ: 'Tô Thanh Y ngẩng đầu gọi: \"Bệ hạ!\". Hắn hơi nghiêng đầu hỏi: \"...\". Nàng liền đáp: \"...\"'.\n");
            user_text.push_str("- CÙNG MỘT NGƯỜI NÓI NHIỀU CÂU TRONG CÙNG 1 FRAME: CHỈ giới thiệu người nói một lần ở đầu hoặc qua cử chỉ. CẤM lặp lại '[Tên] nói:' ở câu tiếp theo; để các câu thoại nối tiếp nhau trong cùng khung hoặc gắn với cử chỉ mới.\n");
        }
        user_text.push_str("- CẤM LẶP TÊN RIÊNG TRONG CÙNG 1 FRAME: Mỗi nhân vật chỉ gọi tên riêng tối đa 1 lần trong 1 frame; câu sau trong frame BẮT BUỘC dùng đại từ (hắn/nàng/cậu) hoặc ẩn chủ ngữ.\n");
        user_text.push_str("- CẤM LẶP TÊN RIÊNG MỞ ĐẦU LIÊN TIẾP: Trong cùng một cảnh, khi nhân vật đã được gọi tên ở frame trước, frame kế tiếp BẮT BUỘC thay bằng đại từ ('hắn', 'cậu', 'cậu ta', 'nàng', 'cô gái', 'cô nàng') hoặc đi thẳng vào hành động ('Bước tới...', 'Nhìn xuống...', 'Khẽ gật đầu...'). CẤM mở đầu các frame liên tiếp bằng [Tên riêng].\n");
        user_text.push_str("- CHUẨN HÓA BÓNG THOẠI IN HOA: Chuyển toàn bộ bóng thoại IN HOA về chữ thường chuẩn Sentence case (viết hoa chữ cái đầu câu và tên riêng). Giữ nguyên 100% từ ngữ và dấu câu.\n");
        user_text.push_str("- Mục không ghi người nói hoặc [người nói: KHÔNG RÕ]: đọc quote trung tính, TUYỆT ĐỐI không chèn tên nhân vật nào sát trước/sau quote, không dùng mẫu \"X nói/đáp/hỏi/thốt lên\", không gán hành động/cử chỉ cho một nhân vật cụ thể trong khung.\n");
        user_text.push_str("- Tên nhân vật xuất hiện BÊN TRONG quote là người đang được gọi, KHÔNG phải người nói; không biến nó thành chủ thể của câu kể.\n");
        user_text.push_str("- Không dùng lại ID kỹ thuật (char_..., entity_...) trong lời kể.\n");

        user_text.push_str("\n=== SOÁT GIỌNG ĐỌC TRƯỚC KHI TRẢ JSON ===\nĐọc scripts liền nhau: chủ thể có ổn định không; đại từ có rõ không; từ nối có evidence không; quote có giữ đúng nguồn/thứ tự không; phần dẫn có lặp quote hoặc thêm sự kiện không. Cắt lời đệm và câu lặp. Chỉ dùng từ nối thời gian/đối lập/nhân quả khi quan hệ được evidence xác nhận. Mỗi frame có script riêng; câu ngắn hoặc chỉ có OCR là hợp lệ nếu tự nhiên.\n");

        user_text.push_str(&format!("\n=== DANH SÁCH ĐẦU RA BẮT BUỘC ===\n{manifest}Trả JSON chỉ gồm scripts. Giữ nguyên từng mục Text truyện bắt buộc của batch hiện tại, kể cả các lần xuất hiện trùng. Nếu frame có nhãn scene_break, không nối với cảnh trước; time_skip không cho phép đoán khoảng thời gian.\n"));
        log::info!("v2.narrator.request ids={:?} context_chars={} system_chars={}", expected_ids, user_text.chars().count(), system.chars().count());
        vec![ChatMessage::system(system), ChatMessage::user_text(user_text)]
    }
}

pub(super) fn validate_script_contract(
    frames: &[FrameEvidence],
    scripts: &HashMap<usize, String>,
) -> Result<()> {
    let batch_len = frames.len();
    if scripts.len() != batch_len || frames.iter().any(|f| !scripts.contains_key(&f.frame_index)) {
        return Err(anyhow!("Thiếu hoặc sai frame_index: cần {} frame theo đúng ID đầu vào", batch_len));
    }
    anyhow::ensure!(
        frames.iter().all(|f| !super::gate::sanitize_with_evidence(&scripts[&f.frame_index], f).trim().is_empty()),
        "Trả text rỗng hoặc không hợp lệ sau sanitizer"
    );
    for (pos, frame) in frames.iter().enumerate() {
        let text = &scripts[&frame.frame_index];
        let prev = pos.checked_sub(1).and_then(|i| frames.get(i));
        anyhow::ensure!(
            super::gate::validate_ocr_sequence_with_prev(text, frame, prev),
            "Thiếu, lặp hoặc đảo thứ tự OCR bắt buộc ở frame {}",
            frame.frame_index
        );
        validate_narration_placement(frame, text)?;
        validate_narration_repetition(frame, text)?;
        let prose = super::gate::prose_without_evidenced_ocr(text, frame).to_lowercase();
        anyhow::ensure!(
            !["cận cảnh", "góc máy", "góc nhìn tập trung", "khung hình cho thấy"]
                .iter()
                .any(|phrase| prose.contains(phrase)),
            "Dùng mô tả góc máy thay lời kể ở frame {}",
            frame.frame_index
        );
        validate_character_labels(frame, text)?;
        validate_no_repeated_character_names(frame, text)?;
        validate_speaker_attribution(frame, text)?;
        for item in frame.ocr_typed.iter().filter(|o| o.kind == "sound_effect") {
            let sfx_text = item.preferred_text().trim();
            if sfx_text.is_empty() {
                continue;
            }
            let pattern = format!(
                r#"(?i)(?:nói|lên tiếng|hỏi|đáp|thốt lên)\s*:?\s*["“]{}["”]"#,
                regex::escape(sfx_text)
            );
            anyhow::ensure!(
                !regex::Regex::new(&pattern)?.is_match(text),
                "Gán âm thanh thành lời nói ở frame {}",
                frame.frame_index
            );

            let sfx_norm = super::types::normalize_ellipsis(sfx_text).to_lowercase();
            let sfx_alpha: String = sfx_norm.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect();
            let sfx_alpha = sfx_alpha.trim();
            if !sfx_alpha.is_empty() {
                for cap in super::gate::quote_re().find_iter(text) {
                    let quote_content = cap.as_str().trim_matches('"').trim_matches('“').trim_matches('”').trim();
                    let q_alpha: String = quote_content.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect();
                    let q_alpha = q_alpha.trim().to_lowercase();
                    if q_alpha == sfx_alpha
                        || (q_alpha.len() <= 20
                            && q_alpha.split_whitespace().all(|w| sfx_alpha.split_whitespace().any(|sw| sw == w)))
                    {
                        anyhow::bail!(
                            "Trích dẫn nguyên văn SFX \"{}\" trong ngoặc kép ở frame {}; SFX chỉ dùng để miêu tả hành động trong câu kể, tuyệt đối CẤM trích thành quote đọc",
                            quote_content,
                            frame.frame_index
                        );
                    }
                }
            }
        }
        validate_evidence_claims(frame, text)?;
    }
    Ok(())
}

fn validate_writer_scripts(raw: &str, frames: &[FrameEvidence]) -> Result<()> {
    let batch_len = frames.len();
    let data = parse_json_object(raw).ok_or_else(|| anyhow!("Writer không trả JSON"))?;
    anyhow::ensure!(
        data.get("memory_updates").is_none(),
        "Narrator không được sinh memory_updates; chỉ Analyst quản lý Story Art"
    );
    let items = data
        .get("scripts")
        .and_then(|v| v.as_array())
        .or_else(|| data.as_array())
        .ok_or_else(|| anyhow!("Writer thiếu scripts"))?;
    let expected_ids = frames.iter().map(|f| f.frame_index).collect::<Vec<_>>();
    let received_ids = items.iter().map(extract_fid).collect::<Vec<_>>();
    anyhow::ensure!(
        items.len() == batch_len,
        "Writer trả thừa/thiếu script: cần {} với ID {:?}; nhận {} với ID {:?}",
        batch_len,
        expected_ids,
        items.len(),
        received_ids
    );
    anyhow::ensure!(
        received_ids.iter().copied().collect::<std::collections::HashSet<_>>().len() == batch_len,
        "Writer trùng ID: cần {:?}; nhận {:?}",
        expected_ids,
        received_ids
    );
    let scripts = parse_scripts(raw);
    if scripts.is_empty() {
        return Err(anyhow!("Narrator trả về JSON rỗng hoặc không parse được"));
    }

    validate_script_contract(frames, &scripts)?;

    let template_frames = frames
        .iter()
        .filter(|f| {
            scripts
                .get(&f.frame_index)
                .is_some_and(|text| super::gate::has_template_opening(text))
        })
        .count();
    anyhow::ensure!(
        template_frames < 3,
        "Writer lặp mẫu mở \"Nhìn/Thấy + chủ thể, + đại từ\" ở {template_frames} frame trong batch; đổi sang hành động cụ thể khác nhau"
    );

    let mut consecutive_openings = 1usize;
    let mut last_two_words = String::new();
    for (pos, f) in frames.iter().enumerate() {
        if let Some(text) = scripts.get(&f.frame_index) {
            let words: Vec<&str> = text.split_whitespace().take(2).collect();
            let cur_two = words.join(" ").to_lowercase();
            if pos > 0 && f.scene_transition != "scene_break" && !cur_two.is_empty() && cur_two == last_two_words {
                consecutive_openings += 1;
                anyhow::ensure!(
                    consecutive_openings < 3,
                    "Writer lặp từ mở đầu \"{}\" ở 3 frame liên tiếp; hãy đổi sang đại từ (hắn/nàng/cậu ta) hoặc đi thẳng vào hành động",
                    words.join(" ")
                );
            } else {
                consecutive_openings = 1;
            }
            last_two_words = cur_two;
        }
    }

    Ok(())
}

fn validate_narration_repetition(frame: &FrameEvidence, text: &str) -> Result<()> {
    for item in frame.ocr_typed.iter().filter(|o| o.kind == "narration") {
        let source = super::types::canonical_ocr_quote(item.preferred_text());
        if source.chars().count() < 24 {
            continue;
        }
        // Chỉ chặn lỗi đọc rồi kể lại cùng ý (double-reading): script vừa trích nguyên văn
        // trong ngoặc kép "" vừa lặp lại nội dung đó ở văn xuôi ngoài ngoặc kép.
        let has_quote = super::gate::quote_re().find_iter(text).any(|m| {
            let inside = super::types::canonical_ocr_quote(&text[m.start() + 1..m.end() - 1]);
            inside == source || (!source.is_empty() && inside.contains(&source))
        });
        if !has_quote {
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
            "Writer vừa đọc quote hộp dẫn truyện vừa lặp lại ý bằng prose ở frame {}",
            frame.frame_index
        );
    }
    Ok(())
}

/// Panel có hộp dẫn truyện của tác giả: nội dung này phải được kể lại,
/// dù frame có hình minh họa hay không.
pub(super) fn author_narration_source(ev: &FrameEvidence) -> Option<String> {
    let mut parts: Vec<String> = Vec::new();
    for item in ev.ocr_typed.iter().filter(|o| o.kind == "narration") {
        let text = item.preferred_text().split_whitespace().collect::<Vec<_>>().join(" ");
        if text.is_empty() || parts.iter().any(|part| part == &text) {
            continue;
        }
        parts.push(text);
    }
    if parts.is_empty() {
        None
    } else {
        Some(parts.join(" "))
    }
}

/// Script đã truyền đạt phần lớn từ khoá của TỪNG dòng hộp dẫn truyện chưa.
/// Chỉ cần bỏ một dòng narration là phải dựng lại từ nguồn.
pub(super) fn author_narration_covered(ev: &FrameEvidence, text: &str) -> bool {
    let prose = text.to_lowercase();
    let prose_clean: String = prose.chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let prose_words: std::collections::HashSet<&str> = prose_clean.split_whitespace().collect();
    for item in ev.ocr_typed.iter().filter(|o| o.kind == "narration") {
        let source = item
            .preferred_text()
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        let words: Vec<String> = source
            .split_whitespace()
            .map(|word| word.chars().filter(|c| c.is_alphanumeric()).collect::<String>().to_lowercase())
            .filter(|w| !w.is_empty())
            .collect();
        if words.is_empty() {
            continue;
        }
        let significant: Vec<&String> = if words.len() <= 4 {
            words.iter().collect()
        } else {
            words.iter().filter(|w| w.chars().count() >= 3).collect()
        };
        if significant.is_empty() {
            continue;
        }
        let hits = significant.iter().filter(|word| prose_words.contains(word.as_str())).count();
        if hits * 2 < significant.len() {
            return false;
        }
    }
    true
}

/// Panel chỉ có chữ (không có visual_event): lời dẫn nguồn là nội dung duy nhất.
pub(super) fn text_only_narration_source(ev: &FrameEvidence) -> Option<String> {
    if !ev.visual_event.trim().is_empty() {
        return None;
    }
    author_narration_source(ev)
}

/// Script có truyền đạt ít nhất một nửa từ khoá chính của panel chỉ chữ không.
pub(super) fn text_only_narration_covered(ev: &FrameEvidence, text: &str) -> bool {
    let Some(source) = text_only_narration_source(ev) else {
        return true;
    };
    let prose = text.to_lowercase();
    let prose_clean: String = prose.chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let prose_words: std::collections::HashSet<&str> = prose_clean.split_whitespace().collect();
    let words: Vec<String> = source
        .split_whitespace()
        .map(|word| word.chars().filter(|c| c.is_alphanumeric()).collect::<String>().to_lowercase())
        .filter(|w| !w.is_empty())
        .collect();
    if words.is_empty() {
        return true;
    }
    let significant: Vec<&String> = if words.len() <= 4 {
        words.iter().collect()
    } else {
        words.iter().filter(|w| w.chars().count() >= 3).collect()
    };
    if significant.is_empty() {
        return true;
    }
    let hits = significant.iter().filter(|word| prose_words.contains(word.as_str())).count();
    hits * 2 >= significant.len()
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
/// Nhãn giới tính chung chung là lỗi văn phong, KHÔNG phải lỗi dữ kiện: chỉ cảnh báo để
/// gate viết lại tất định, không reject cứng (reject cứng từng làm run chết sau 480 s).
fn validate_character_labels(frame: &FrameEvidence, text: &str) -> Result<()> {
    let prose = super::gate::prose_without_evidenced_ocr(text, frame).to_lowercase();
    static BANNED: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let banned = BANNED.get_or_init(|| {
        regex::Regex::new(r"(?i)\b(?:gã|người đàn ông|người phụ nữ|nam tử|nữ tử|lão giả|nam sinh|nữ sinh|người nam sinh|người nữ sinh|học sinh nam|học sinh nữ)\b").unwrap()
    });
    if banned.is_match(&prose) {
        log::warn!(
            "v2.writer.generic_label frame={} (gate sẽ viết lại bằng đại từ/handle)",
            frame.frame_index
        );
    }
    let tech_id = ["entity_", "char_", "male_", "female_", "unknown_speaker"]
        .iter()
        .any(|prefix| prose.contains(prefix));
    let long_label = frame
        .ocr_typed
        .iter()
        .map(|item| item.speaker_id.trim().to_lowercase())
        .filter(|label| label.chars().count() > 20)
        .any(|label| prose.contains(&label));
    if tech_id || long_label {
        log::warn!(
            "v2.writer.label_leak frame={} tech_id={} long_label={}",
            frame.frame_index,
            tech_id,
            long_label
        );
    }
    Ok(())
}

fn validate_no_repeated_character_names(frame: &FrameEvidence, text: &str) -> Result<()> {
    let prose = super::gate::prose_without_evidenced_ocr(text, frame);
    for character in &frame.characters {
        if character.confidence < 0.85
            || character.name.chars().count() < 3
            || super::speaker_lock::is_generic_handle(&character.name)
        {
            continue;
        }
        let name = &character.name;
        let count = prose.matches(name.as_str()).count();
        anyhow::ensure!(
            count < 2,
            "Lặp tên riêng '{}' {} lần trong cùng frame {}; sau câu đầu phải đổi sang đại từ (hắn/nàng/cậu ta) hoặc ẩn chủ ngữ",
            name,
            count,
            frame.frame_index
        );
    }
    Ok(())
}

fn validate_speaker_attribution(frame: &FrameEvidence, text: &str) -> Result<()> {
    for line in frame.must_include_lines() {
        if line.status != "confirmed" || line.speaker.is_empty() {
            continue;
        }
        let speaker = line.speaker.trim();
        if super::speaker_lock::is_unknown(speaker)
            || super::speaker_lock::is_identity_label(speaker)
            || super::speaker_lock::is_generic_handle(speaker)
        {
            continue;
        }
        let needle = format!("\"{}\"", super::types::normalize_ellipsis(&line.text));
        let Some(pos) = text.find(&needle) else { continue };
        let window_start = super::speaker_lock::char_start_before(text, pos, 80);
        let window = &text[window_start..pos];
        for other in &frame.characters {
            if other.confidence < 0.85
                || other.name == speaker
                || other.name.chars().count() < 3
                || super::speaker_lock::is_generic_handle(&other.name)
            {
                continue;
            }
            let pattern = format!(
                r"(?i)({})(\s+(?:[^,.!?:]{{0,24}}?\s+)?(?:nói|hô\s+lớn|hô|quát\s+lớn|quát|hỏi|đáp|gọi|hét|thét|lớn\s+tiếng|lên\s+tiếng|thầm\s+nghĩ|nghĩ\s+thầm|tự\s+nhủ|thốt|tuyên\s+bố)\s*:)\s*$",
                regex::escape(&other.name)
            );
            if let Ok(other_re) = regex::Regex::new(&pattern) {
                if other_re.is_match(window) {
                    anyhow::bail!(
                        "Gán nhầm người nói ở frame {}: câu '{}' là của '{}', nhưng script lại gán cho '{}'",
                        frame.frame_index,
                        line.text,
                        speaker,
                        other.name
                    );
                }
            }
        }
    }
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

/// Nhãn an toàn để đưa vào prompt/fallback. ID kỹ thuật hoặc mô tả ngoại hình dài
/// không bao giờ được đọc thành tên người nói.
fn display_speaker_label(speaker: &str) -> &str {
    let s = speaker.trim();
    if s.is_empty() || matches!(s, "?" | "unknown_speaker" | "unknown" | "system" | "narrator") {
        return "chưa rõ";
    }
    if super::speaker_lock::is_identity_label(s) && !super::speaker_lock::is_generic_handle(s) {
        return "chưa rõ";
    }
    if s.contains('_') || s.chars().any(|c| c.is_ascii_digit()) || s.chars().count() > 16 {
        return "kẻ đó";
    }
    s
}

/// Bản đồ cảnh tất định từ Analyst: chặn trôi chủ thể/địa điểm giữa các frame.
fn render_batch_scene_map(frames: &[FrameEvidence]) -> String {
    struct Scene {
        first: usize,
        last: usize,
        location: String,
        cast: Vec<String>,
    }
    let mut scenes: Vec<Scene> = Vec::new();
    for ev in frames {
        if scenes.is_empty() || ev.scene_transition == "scene_break" {
            scenes.push(Scene {
                first: ev.frame_index,
                last: ev.frame_index,
                location: String::new(),
                cast: Vec::new(),
            });
        }
        let scene = scenes.last_mut().expect("scene vừa được tạo");
        scene.last = ev.frame_index;
        if scene.location.is_empty() && !ev.location.trim().is_empty() {
            scene.location = ev.location.trim().to_string();
        }
        let labels = ev
            .speaker_meta
            .iter()
            .map(|note| note.name.trim())
            .chain(ev.characters_visible.iter().map(|name| name.trim()))
            .filter(|name| {
                let label = display_speaker_label(name);
                !matches!(label, "chưa rõ" | "kẻ đó")
            })
            .map(str::to_string);
        for label in labels {
            if !scene.cast.contains(&label) && scene.cast.len() < 6 {
                scene.cast.push(label);
            }
        }
    }
    if scenes.is_empty() {
        return String::new();
    }

    let mut out = String::from("=== BẢN ĐỒ CẢNH CỦA BATCH (tất định từ Analyst) ===\n");
    for (i, scene) in scenes.iter().take(12).enumerate() {
        let location = if scene.location.is_empty() { "chưa rõ" } else { scene.location.as_str() };
        let cast = if scene.cast.is_empty() { "chưa rõ".to_string() } else { scene.cast.join(", ") };
        out.push_str(&format!(
            "- Cảnh {}: F{}–F{}, địa điểm: {}, nhân vật: {}\n",
            i + 1,
            scene.first,
            scene.last,
            location,
            cast
        ));
    }
    if scenes.len() > 12 {
        out.push_str(&format!("- … {} cảnh nữa\n", scenes.len() - 12));
    }
    out.push_str("Mỗi frame thuộc đúng cảnh ghi ở trên. Không đổi chủ thể/địa điểm giữa các frame cùng cảnh; sang cảnh mới thì mở bằng thông tin của cảnh đó. Bản đồ này chỉ gom dữ kiện Analyst, không phải sự kiện mới.\n");
    out
}

fn render_frame_block(ev: &FrameEvidence) -> String {
    let mut block = format!("--- FRAME {} ---\n", ev.frame_index);

    match ev.scene_transition.as_str() {
        "scene_break" => block.push_str("Nhãn: [CHUYỂN CẢNH]\n"),
        "time_skip" => block.push_str("Nhãn: [NHẢY THỜI GIAN]\n"),
        _ => {}
    }

    if !ev.visual_event.is_empty() {
        let (visual_event, _) = super::gate::strip_appearance_labels(&ev.visual_event);
        block.push_str(&format!("Sự kiện: {}\n", visual_event));
    }
    if !ev.location.is_empty() {
        block.push_str(&format!("Bối cảnh: {}\n", ev.location));
    }
    if !ev.emotion.is_empty() {
        block.push_str(&format!("Cảm xúc: {}\n", ev.emotion));
    }
    if !ev.characters.is_empty() {
        block.push_str("Danh tính từ Vision (tên có confidence thấp chưa được xác nhận; không tự nâng thành tên chắc chắn):\n");
        for c in &ev.characters {
            let name_str = c.name.trim();
            let is_valid = c.confidence >= 0.85
                && !name_str.is_empty()
                && !super::speaker_lock::is_unknown(name_str)
                && !super::speaker_lock::looks_like_raw_id(name_str);
            let display_name = if is_valid { name_str } else { "chưa xác nhận" };
            block.push_str(&format!(
                "- ID={} | Tên={} | Độ chắc chắn={:.2}\n",
                c.id, display_name, c.confidence
            ));
        }
    }
    let sfx_items: Vec<_> = ev
        .ocr_typed
        .iter()
        .filter(|o| o.kind == "sound_effect" && !o.preferred_text().trim().is_empty())
        .collect();
    if !sfx_items.is_empty() {
        block.push_str("Gợi ý âm thanh/SFX (CHỈ dùng để miêu tả hành động trong lời dẫn, CẤM trích dẫn nguyên văn thành lời đọc hay đặt trong dấu ngoặc kép): ");
        let texts: Vec<_> = sfx_items.iter().map(|o| o.preferred_text()).collect();
        block.push_str(&texts.join(", "));
        block.push('\n');
    }
    for item in ev.ocr_typed.iter().filter(|o| o.kind == "narration") {
        let text = item.preferred_text().trim();
        if !text.is_empty() {
            block.push_str(&format!("Hộp dẫn truyện (kể đủ ý quan trọng, không cần nguyên văn): {text}\n"));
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
                _ => "Thoại",
            };
            // Speaker Lock: chỉ rõ người nói đã xác thực, hoặc cấm đoán khi chưa rõ.
            let label = display_speaker_label(&m.speaker);
            let speaker = match (m.status.as_str(), label) {
                (_, "chưa rõ" | "kẻ đó") => "người nói: KHÔNG RÕ".to_string(),
                ("confirmed", _) => format!("người nói: {} (đã xác minh)", label),
                ("probable", _) => format!("người nói: {} (suy ra từ ngữ cảnh)", label),
                ("unknown", _) => "người nói: KHÔNG RÕ".to_string(),
                _ => format!("người nói: {}", label),
            };
            let addressed = if m.addressed.is_empty() {
                String::new()
            } else {
                format!(" | trong quote có gọi tên {} (người được gọi, KHÔNG phải người nói)", m.addressed)
            };
            // Mã chỉ để Writer phân biệt hai người cùng nhãn; cấm đưa vào lời kể.
            let char_id = if m.char_id.trim().is_empty() || speaker.contains("KHÔNG RÕ") {
                String::new()
            } else {
                format!(" | nhân vật {}", m.char_id.trim())
            };
            block.push_str(&format!("  {}. {tag} [{speaker}{char_id}{addressed}]: \"{}\"\n", i + 1, m.text));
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
    unique.retain(|(alias, name)| !super::context_pack::alias_inside_name(alias, name));
    // Khiêm xưng ngôi thứ nhất và đại từ nhân xưng không phải tên: không được thay thế
    // để tránh làm hỏng thoại tự xưng hoặc làm biến dạng ngôi kể.
    const SELF_REFERENCE: &[&str] = &[
        "lão nô", "lão phu", "lão hủ", "bổn tọa", "bần đạo", "tại hạ", "tiểu nhân",
        "thiếp thân", "tiểu nữ", "bản cung", "nàng", "chàng", "hắn", "ta", "ngươi",
        "huynh", "muội", "đệ", "tỷ", "ca ca", "muội muội"
    ];
    unique.retain(|(alias, _)| !SELF_REFERENCE.contains(&alias.trim().to_lowercase().as_str()));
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

/// Dựng lại lời kể từ evidence bảo toàn đồng thời hộp dẫn truyện, thoại, suy nghĩ theo đúng thứ tự OCR.
/// Nếu script hiện có đã có câu thoại tự nhiên, ưu tiên giữ câu đó để tránh giật cục.
pub(super) fn build_evidence_fallback(ev: &FrameEvidence, existing_script: Option<&str>) -> String {
    let mut parts: Vec<String> = Vec::new();
    let mut last_speaker: Option<String> = None;
    let mut used_sentences: Vec<usize> = Vec::new();

    let existing_sentences: Vec<&str> = existing_script
        .map(|s| s.split_terminator(['.', '!', '?']).map(str::trim).filter(|s| !s.is_empty()).collect())
        .unwrap_or_default();

    for (index, item) in ev.ocr_typed.iter().enumerate() {
        let text = item.preferred_text().trim();
        if text.is_empty() || has_foreign_script(text) {
            continue;
        }
        match item.kind.as_str() {
            "narration" => {
                let norm = text.split_whitespace().collect::<Vec<_>>().join(" ");
                let norm_clean: String = norm.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect::<String>().to_lowercase();
                let already_in_existing = existing_script.is_some_and(|s| {
                    let s_clean: String = s.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect::<String>().to_lowercase();
                    s_clean.contains(&norm_clean) || (!norm_clean.is_empty() && norm_clean.split_whitespace().all(|w| s_clean.contains(w)))
                });
                if !norm.is_empty() && !already_in_existing && !parts.iter().any(|p| p.contains(&norm)) {
                    parts.push(norm);
                }
            }
            "dialogue" | "inner_thought" => {
                let quote_text = super::types::canonical_ocr_quote(text);
                if quote_text.is_empty() || super::types::is_pure_interjection_or_punctuation(&quote_text) {
                    continue;
                }
                // Nếu existing_script đã có câu chứa đúng quote này, ưu tiên giữ nguyên câu thoại đó
                let matched_existing = existing_sentences.iter().enumerate().find(|(idx, sentence)| {
                    !used_sentences.contains(idx)
                        && (sentence.contains(&format!("\"{quote_text}\""))
                            || sentence.contains(&format!("“{quote_text}”"))
                            || (sentence.contains(&quote_text) && (sentence.contains('"') || sentence.contains('“'))))
                });

                if let Some((idx, existing)) = matched_existing {
                    used_sentences.push(idx);
                    let cleaned = existing.trim().trim_end_matches(['.', '!', '?', '。']).to_string();
                    parts.push(cleaned);
                } else {
                    let note = ev.speaker_meta.iter().find(|n| n.index == index);
                    let raw_speaker = note.map(|n| n.name.as_str()).unwrap_or(&item.speaker_id);
                    let speaker = display_speaker_label(raw_speaker);
                    let known = !matches!(speaker, "chưa rõ" | "kẻ đó");
                    let is_generic = super::speaker_lock::is_generic_handle(speaker);
                    let is_same_speaker = last_speaker.as_deref() == Some(speaker);
                    if known {
                        last_speaker = Some(speaker.to_string());
                    } else {
                        last_speaker = None;
                    }
                    let show_speaker = known && (!is_same_speaker || !is_generic);
                    let line = match item.kind.as_str() {
                        "dialogue" if show_speaker => format!("{speaker} nói: \"{quote_text}\""),
                        "inner_thought" if show_speaker => format!("{speaker} thầm nghĩ: \"{quote_text}\""),
                        _ => format!("\"{quote_text}\""),
                    };
                    parts.push(line);
                }
            }
            "system" => {
                let quote_text = super::types::canonical_ocr_quote(text);
                if !quote_text.is_empty() {
                    parts.push(format!("\"{quote_text}\""));
                }
            }
            _ => {}
        }
    }

    if parts.is_empty() {
        return scrub_foreign_script(ev.visual_event.trim());
    }

    let has_prose = parts.iter().any(|p| !p.starts_with('"') && !p.starts_with('“'));
    let visual = scrub_foreign_script(ev.visual_event.trim());
    if !has_prose && !visual.is_empty() {
        parts.insert(0, visual);
    }

    parts
        .into_iter()
        .map(|p| {
            let trimmed = p.trim();
            if trimmed.ends_with('"') || trimmed.ends_with('”') || trimmed.ends_with('.') || trimmed.ends_with('!') || trimmed.ends_with('?') || trimmed.ends_with('…') || trimmed.ends_with('。') {
                trimmed.to_string()
            } else {
                format!("{trimmed}.")
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// Fallback khi Narrator fail hoàn toàn: trích thoại trần + sự kiện, không nhả tag hệ thống.
pub fn fallback_scripts(frames: &[FrameEvidence]) -> HashMap<usize, String> {
    frames
        .iter()
        .map(|ev| (ev.frame_index, build_evidence_fallback(ev, None)))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::types::OcrItem;

    #[test]
    fn rejects_narrator_memory_proposals() {
        let frame = FrameEvidence { frame_index: 4, ..Default::default() };
        let raw = r#"{"scripts":[{"frame_index":4,"tts_script":"Anh đứng dậy."}],"memory_updates":[]}"#;
        assert!(validate_writer_scripts(raw, &[frame]).unwrap_err().to_string().contains("memory_updates"));
    }

    #[test]
    fn writer_accepts_merged_split_bubble_without_duplicate_quote() {
        let ocr = |frame_index: usize, text: &str| FrameEvidence {
            frame_index,
            ocr_typed: vec![super::super::types::OcrItem {
                text: text.into(),
                translated_vi: text.into(),
                kind: "dialogue".into(),
                speaker_id: "Mạc Huy Anh".into(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let frames = [
            ocr(7, "Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,"),
            ocr(8, "đang dẫn dắt bước chân ta."),
        ];
        let raw = r#"{"scripts":[
            {"frame_index":7,"tts_script":"\"Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,\" \"đang dẫn dắt bước chân ta.\""},
            {"frame_index":8,"tts_script":"Cậu tiếp tục leo lên."}]}"#;
        assert!(validate_writer_scripts(raw, &frames).is_ok());
    }

    #[test]
    fn writer_retries_when_template_openings_repeat() {
        let frames: Vec<FrameEvidence> = (1..=3)
            .map(|frame_index| FrameEvidence { frame_index, ..Default::default() })
            .collect();
        let raw = r#"{"scripts":[
            {"frame_index":1,"tts_script":"Nhìn cô gái, hắn cau mày."},
            {"frame_index":2,"tts_script":"Nhìn ông lão, hắn lùi lại."},
            {"frame_index":3,"tts_script":"Thấy thanh niên, hắn siết nắm đấm."}]}"#;
        let error = validate_writer_scripts(raw, &frames).unwrap_err().to_string();
        assert!(error.contains("lặp mẫu mở"), "{error}");
    }

    #[test]
    fn writer_retries_when_consecutive_name_openings_repeat() {
        let frames: Vec<FrameEvidence> = (1..=3)
            .map(|frame_index| FrameEvidence { frame_index, ..Default::default() })
            .collect();
        let raw = r#"{"scripts":[
            {"frame_index":1,"tts_script":"Lâm Mặc Ngữ bước tới cửa phó bản."},
            {"frame_index":2,"tts_script":"Lâm Mặc Ngữ nhìn xuống vực sâu."},
            {"frame_index":3,"tts_script":"Lâm Mặc Ngữ khẽ vung tay triệu hồi."}]}"#;
        let error = validate_writer_scripts(raw, &frames).unwrap_err().to_string();
        assert!(error.contains("lặp từ mở đầu"), "{error}");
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
    fn text_only_panel_may_repeat_its_narration_evidence() {
        let mut frame = FrameEvidence {
            frame_index: 4,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.".into(),
                translated_vi: "Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.".into(),
                kind: "narration".into(),
                speaker_id: String::new(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let script = "Nhân loại trên Lam Tinh từ xưa đến nay luôn phải đối mặt với thiên tai.";
        assert!(validate_narration_repetition(&frame, script).is_ok());
        assert!(text_only_narration_covered(&frame, script));
        assert!(!text_only_narration_covered(&frame, "Khung cảnh chìm trong im lặng."));
        assert_eq!(
            text_only_narration_source(&frame).as_deref(),
            Some("Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.")
        );
        frame.ocr_typed.push(super::super::types::OcrItem {
            text: "Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.\n".into(),
            translated_vi: "Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.\n".into(),
            kind: "narration".into(),
            speaker_id: String::new(),
            bbox_2d: None,
        });
        assert_eq!(
            text_only_narration_source(&frame).as_deref(),
            Some("Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.")
        );
        frame.visual_event = "Bầu trời tối.".into();
        assert!(text_only_narration_source(&frame).is_none());
        assert!(validate_narration_repetition(&frame, script).is_ok());
        let double_script = "\"Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.\" Nhân loại trên Lam Tinh từ xưa đến nay luôn phải đối mặt với thiên tai.";
        assert!(validate_narration_repetition(&frame, double_script).is_err());
    }

    #[test]
    fn author_narration_is_required_even_when_frame_has_visual() {
        let frame = FrameEvidence {
            frame_index: 6,
            visual_event: "Các chức nghiệp giả chiến đấu với ác quỷ.".into(),
            ocr_typed: vec![
                super::super::types::OcrItem {
                    text: "Còn các chức nghiệp giả sau khi chuyển chức, có thể thông qua việc chinh phục phụ bản bí cảnh, tiêu diệt quái vật để nhận kinh nghiệm.".into(),
                    translated_vi: "Còn các chức nghiệp giả sau khi chuyển chức, có thể thông qua việc chinh phục phụ bản bí cảnh, tiêu diệt quái vật để nhận kinh nghiệm.".into(),
                    kind: "narration".into(),
                    speaker_id: String::new(),
                    bbox_2d: None,
                },
                super::super::types::OcrItem {
                    text: "Nâng cao cấp độ và thực lực của bản thân!".into(),
                    translated_vi: "Nâng cao cấp độ và thực lực của bản thân!".into(),
                    kind: "narration".into(),
                    speaker_id: String::new(),
                    bbox_2d: None,
                },
            ],
            ..Default::default()
        };
        let source = author_narration_source(&frame).unwrap();
        assert!(source.contains("chinh phục phụ bản"));
        assert!(source.contains("Nâng cao cấp độ"));
        assert!(!author_narration_covered(&frame, "Hình ảnh minh họa các chức nghiệp giả chiến đấu."));
        assert!(!author_narration_covered(
            &frame,
            "Còn các chức nghiệp giả sau khi chuyển chức có thể chinh phục phụ bản bí cảnh để nhận kinh nghiệm."
        ));
        assert!(author_narration_covered(&frame, &source));
    }

    #[test]
    fn narration_box_may_contextualize_when_prose_tracks_visual_event() {
        let frame = FrameEvidence {
            frame_index: 0,
            visual_event: "Huy Anh Hội chìm trong khói lửa, tiền vàng vương vãi khắp sàn.".into(),
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Huy Anh Hội từng được tán dương là bang hội thương nhân vĩ đại nhất vùng Trung Nguyên.".into(),
                translated_vi: "Huy Anh Hội từng được tán dương là bang hội thương nhân vĩ đại nhất vùng Trung Nguyên.".into(),
                kind: "narration".into(),
                speaker_id: String::new(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let script = "Huy Anh Hội từng là bang hội thương nhân vĩ đại nhất Trung Nguyên. Đêm nay, những dãy nhà chìm trong khói lửa.";
        assert!(validate_narration_repetition(&frame, script).is_ok());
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
    fn writer_rejects_sfx_in_quotes() {
        let frame = FrameEvidence {
            frame_index: 0,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "呼".into(),
                translated_vi: "Hô!".into(),
                kind: "sound_effect".into(),
                speaker_id: "".into(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let bad_json = r#"{"scripts":[{"frame_index":0,"tts_script":"Tiếng gió rít vang lên xé rách không gian:\"Hô!\"","speaker":"narrator"}]}"#;
        assert!(validate_writer_scripts(bad_json, &[frame.clone()]).is_err());

        let good_json = r#"{"scripts":[{"frame_index":0,"tts_script":"Tiếng gió rít vang lên xé rách không gian dữ dội.","speaker":"narrator"}]}"#;
        assert!(validate_writer_scripts(good_json, &[frame]).is_ok());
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
    fn alias_inside_canonical_name_does_not_duplicate_tokens() {
        let aliases = vec![("chưởng môn".to_string(), "Quân Chưởng môn".to_string())];
        assert_eq!(
            replace_aliases_everywhere("Quân Chưởng môn bước tới", &aliases),
            "Quân Chưởng môn bước tới"
        );
    }

    #[test]
    fn humble_self_reference_alias_is_not_replaced_inside_dialogue() {
        let aliases = vec![("lão nô".to_string(), "Lão Ngụy".to_string())];
        assert_eq!(
            replace_aliases_everywhere("Lão Ngụy nói: \"Lão nô đề nghị trồng thêm dược liệu.\"", &aliases),
            "Lão Ngụy nói: \"Lão nô đề nghị trồng thêm dược liệu.\""
        );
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
        // Nhãn chung chung chỉ cảnh báo; viết lại tất định nằm ở gate.
        assert!(validate_character_labels(&frame, "Người đàn ông bước tới.").is_ok());
        assert!(validate_character_labels(&frame, "Nam tử bước tới.").is_ok());
        let (rewritten, changed) = super::super::gate::soften_generic_labels("Người đàn ông bước tới.", &frame);
        assert!(changed > 0);
        assert_eq!(rewritten, "Kẻ đó bước tới.");
        assert!(!rewritten.to_lowercase().contains("gã"));
        let (g, _) = super::super::gate::soften_generic_labels("Gã bước tới.", &frame);
        assert_eq!(g, "Tên đó bước tới.");
        // OCR gốc trong quote không bị gate viết lại (chỉ thoại bắt buộc giữ nguyên).
        let quoted = "Anh ta gọi: \"Nam tử, tiến lên!\"";
        assert_eq!(super::super::gate::soften_generic_labels(quoted, &frame).1, 0);
    }

    #[test]
    fn fallback_does_not_speak_long_or_technical_labels() {
        for speaker in ["Bàn tay mở rộng có luồng năng lượng ba", "male_subordinate", "char001"] {
            let frame = FrameEvidence {
                frame_index: 1,
                ocr_typed: vec![super::super::types::OcrItem {
                    text: "Lẽ nào...".into(),
                    translated_vi: "Lẽ nào...".into(),
                    kind: "dialogue".into(),
                    speaker_id: speaker.into(),
                    bbox_2d: None,
                }],
                ..Default::default()
            };
            let out = fallback_scripts(&[frame]);
            assert_eq!(out[&1], "\"Lẽ nào...\"", "speaker={speaker}");
        }
    }

    #[test]
    fn inferred_appearance_is_not_presented_as_a_speaker_name() {
        let frame = FrameEvidence {
            frame_index: 1,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Đi thôi!".into(), translated_vi: "Đi thôi!".into(),
                kind: "dialogue".into(), speaker_id: "Râu quai nón".into(), bbox_2d: None,
            }],
            speaker_meta: vec![super::super::types::SpeakerNote {
                index: 0, name: "Râu quai nón".into(), status: "probable".into(),
                source: "single_panel".into(), addressed: String::new(),
                char_id: String::new(),
            }],
            ..Default::default()
        };
        let block = render_frame_block(&frame);
        assert!(block.contains("người nói: KHÔNG RÕ"));
        assert!(!block.contains("người nói: Râu quai nón"));
    }

    #[test]
    fn writer_receives_story_caption_even_when_frame_has_visual_event() {
        let frame = FrameEvidence {
            visual_event: "Chiến binh tấn công quái vật".into(),
            ocr_typed: vec![super::super::types::OcrItem {
                text: "击杀怪物获得经验".into(), translated_vi: "Tiêu diệt quái vật để nhận kinh nghiệm".into(),
                kind: "narration".into(), speaker_id: "unknown_speaker".into(), bbox_2d: None,
            }],
            ..Default::default()
        };
        let block = render_frame_block(&frame);
        assert!(block.contains("Tiêu diệt quái vật để nhận kinh nghiệm"));
        assert!(block.contains("kể đủ ý quan trọng"));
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
        assert!(system.contains("cô gái"));
        assert!(system.contains("ông lão"));
        assert!(system.contains("không mặc định nhãn thuộc main"));
        assert!(system.contains("Không dùng ngoại hình làm cách gọi"));
        assert!(system.contains("Chỉ mô tả ngoại hình khi cần phân biệt nhân vật hoặc có ý nghĩa cho diễn biến"));
        assert!(system.contains("không thêm mô tả chỉ vì nhân vật mới xuất hiện"));
    }

    #[test]
    fn scene_map_groups_frames_and_keeps_cast() {
        let frames = vec![
            FrameEvidence { frame_index: 1, location: "Sơn cốc".into(), characters_visible: vec!["Mạc Huy Anh".into()], ..Default::default() },
            FrameEvidence { frame_index: 2, location: "Sơn cốc".into(), ..Default::default() },
            FrameEvidence { frame_index: 3, scene_transition: "scene_break".into(), location: "Thành trấn".into(), characters_visible: vec!["entity_123".into()], ..Default::default() },
        ];
        let map = render_batch_scene_map(&frames);
        assert!(map.contains("Cảnh 1: F1–F2, địa điểm: Sơn cốc, nhân vật: Mạc Huy Anh"), "{map}");
        assert!(map.contains("Cảnh 2: F3–F3, địa điểm: Thành trấn, nhân vật: chưa rõ"), "{map}");
    }

    #[test]
    fn prompt_includes_analyst_batch_brief_and_safe_cast() {
        let narrator = BatchNarrator::new(Client::new(), 10);
        let pack = ContextPack {
            scene_brief: "Mạc Huy Anh rút kiếm chặn đòn.".into(),
            scene_cast: vec!["Mạc Huy Anh".into(), "thanh niên".into()],
            ..Default::default()
        };
        let messages = narrator.build_messages(
            &[FrameEvidence { frame_index: 1, ..Default::default() }],
            &pack,
            &[],
            &[],
        );
        let super::super::ai_call::MessageContent::Text(text) = &messages[1].content else {
            panic!("expected text context");
        };
        assert!(text.contains("TÓM TẮT BATCH"));
        assert!(text.contains("Mạc Huy Anh rút kiếm chặn đòn."));
        assert!(text.contains("Cách gọi trong batch: Mạc Huy Anh, thanh niên"));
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

    #[test]
    fn fallback_does_not_repeat_speaker_tag_for_consecutive_quotes() {
        let ev = FrameEvidence {
            frame_index: 1240,
            visual_event: "Đám tu sĩ nhìn lên kinh ngạc.".into(),
            ocr_typed: vec![
                OcrItem {
                    text: "Khô lâu của cậu ta hại như vậy sao!?".into(),
                    kind: "dialogue".into(),
                    speaker_id: "đám tu sĩ".into(),
                    ..Default::default()
                },
                OcrItem {
                    text: "Đó là thức thần cấp Truyền Thuyết đấy!".into(),
                    kind: "dialogue".into(),
                    speaker_id: "đám tu sĩ".into(),
                    ..Default::default()
                },
                OcrItem {
                    text: "Cậu ta cấp mấy rồi?".into(),
                    kind: "dialogue".into(),
                    speaker_id: "đám tu sĩ".into(),
                    ..Default::default()
                },
            ],
            ..Default::default()
        };
        let scripts = fallback_scripts(&[ev]);
        let script = scripts.get(&1240).unwrap();
        // Chỉ xuất hiện "đám tu sĩ nói:" đúng 1 lần
        let count = script.matches("đám tu sĩ nói:").count();
        assert_eq!(count, 1, "Script should only introduce speaker once: {script}");
        assert!(script.contains("\"Khô lâu của cậu ta hại như vậy sao!?\""));
        assert!(script.contains("\"Đó là thức thần cấp Truyền Thuyết đấy!\""));
        assert!(script.contains("\"Cậu ta cấp mấy rồi?\""));
    }
}
