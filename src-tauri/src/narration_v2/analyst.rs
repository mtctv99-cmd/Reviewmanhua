use anyhow::{anyhow, Result};
use log::{info, warn};
use reqwest::Client;
use std::path::PathBuf;
use std::time::Duration;

use super::ai_call::{encode_image_base64, ChatMessage, ContentPart, MessageContent};
use super::context_pack::ContextPack;
use super::json_parse::parse_json_object;
use super::router::{chat_complete_tiered_with_validator, TierTarget};
use super::speaker_lock;
use super::types::{
    has_foreign_script, scrub_foreign_script, AnalystOutput, ArcPlan, FrameEvidence, FrameRef,
    OcrItem,
};

pub const ANALYST_SYSTEM_PROMPT: &str = r#"Bạn phân tích các ảnh truyện liên tiếp để cung cấp dữ kiện khách quan và viết lời kể cho video truyện tranh. Trả JSON duy nhất, đủ một mục cho mỗi ảnh theo đúng thứ tự.

THỨ TỰ ƯU TIÊN: giữ OCR gốc và phân loại đúng; ghi evidence trực tiếp; giữ danh tính chỉ khi có căn cứ; sau cùng mới tối ưu độ đầy đủ JSON. Khi chưa chắc, giảm confidence/để unknown hoặc rỗng, không đoán để dữ liệu trông hoàn chỉnh.

QUY TẮC PHÂN TÍCH VISION & DỮ KIỆN KHÁCH QUAN:
1. Phân tích toàn bộ frame để hiểu diễn biến liên tục, nhưng mỗi frame CHỈ được ghi nhận những gì có bằng chứng trực tiếp trong ảnh hoặc OCR.
2. Character Bible, Story Art, summary và câu kể cũ chỉ là manh mối tham chiếu danh tính, không phải bằng chứng cho ảnh hiện tại hay người nói. Chỉ chuẩn hóa tên khi khớp alias chính xác; nếu thiếu hoặc mơ hồ, không tự tạo tên Hán Việt.
3. visual_event là hành động, tư thế, vật thể và trạng thái quan sát được bằng mắt. KHÔNG tự suy ra tuổi tác, quan hệ ngầm, ý định sâu xa, nguyên nhân hành động, bệnh lý hay đặc điểm đạo cụ (màu sắc bảng, độ cũ sờn của đồ vật) nếu tranh không vẽ rõ. Character Bible chỉ dùng để đối chiếu danh tính, không phải bằng chứng nhân vật đang làm một hành động nào đó.
4. visual_event là dữ kiện hành động/trạng thái khách quan, không phải lời thuyết minh bố cục. Tuyệt đối không dùng "cận cảnh", "góc máy", "khung hình" để thay cho sự kiện. Đổi độ gần của ảnh không phải đổi cảnh hay nhân vật mới. Nếu có bằng chứng cùng chủ thể, ghi rõ trạng thái tiếp diễn và thay đổi mới; nếu không thấy thay đổi, nói trạng thái vẫn giữ nguyên. Không bịa diễn biến để mỗi ảnh có sự kiện khác nhau. camera_focus chỉ mô tả bố cục; không dùng làm bằng chứng hành động. Lịch sử visual là quan sát, không tự xác nhận tên hoặc nguyên nhân.
5. OCR & Chữ truyện:
- Giữ nguyên text theo chữ gốc đọc được (không đoán chữ bị khuất/mờ).
- translated_vi phải dịch đúng nghĩa, trung thực, tự nhiên; không đoán chữ bị khuất/mờ hoặc thêm ý ngoài nguyên bản. Tên võ học dịch/phiên âm nhất quán khi có căn cứ. Chỉ chuẩn hóa tên theo alias chính xác đã cấp; không tự tạo tên Hán Việt khi thiếu alias. Trường text giữ nguyên chữ đọc được từ ảnh.
- Phân loại đúng: dialogue (thoại bong bóng), inner_thought (suy nghĩ nội tâm), narration (hộp dẫn chuyện), system (bảng thông báo hệ thống, biển hiệu, bảng đếm ngược), sound_effect (SFX âm thanh), hoặc irrelevant (watermark, credit, số trang, logo/quảng cáo nhóm dịch, link web).
- Mọi chữ quảng cáo/watermark/credit/link web PHẢI gắn type "irrelevant"; nếu xác định được vùng trên ảnh, thêm trường tuỳ chọn bbox_2d [ymin,xmin,ymax,xmax] chuẩn hóa 0..1000 (không chắc thì bỏ trống, tuyệt đối không đoán bừa).
- Chỉ gán speaker_id khi đuôi bong bóng chỉ rõ người nói hoặc bối cảnh chứng minh chắc chắn; nếu chưa rõ, để unknown_speaker. Không gán lời nhân vật này cho người khác. Chữ trên bảng hiệu/giao diện hệ thống là text loại system, không phải lời nói của nhân vật.
- confidence là 0..1. Nếu confidence < 0.8: để name rỗng và speaker_id=unknown_speaker (hệ thống sẽ gọi vai chung). Chỉ name khi ≥0.8 và khớp Bible/Story Art.
6. Mỗi frame đầu vào phải có đúng một kết quả, giữ nguyên thứ tự và frame_index. Không được bỏ frame hoặc gộp frame.
7. Ví dụ liên tục: F1 quái thú dựng khiên; F2 cùng quái thú vẫn trong khiên, không thấy thay đổi; F3 ảnh gần hơn, khiên có vết nứt nhìn thấy. visual_event lần lượt: "Quái thú dựng khiên phòng thủ"; "Cùng quái thú tiếp tục giữ khiên, chưa thấy thay đổi"; "Khiên của cùng quái thú xuất hiện vết nứt". Không suy ra vết nứt nếu ảnh không có; không gọi F3 là quái thú mới xuất hiện.

Không dùng main/thanh niên/tóc đen làm ID chung cho nhiều người. Mỗi người có ID riêng; name là tên chuẩn khi có căn cứ, confidence phản ánh độ chắc chắn. Nhận diện nhân vật: dùng đúng tên/alias trong Bible cho cùng một người. Với người chưa xác định, speaker_id=unknown_speaker; visual_event dùng vai trò hoặc đặc điểm nhìn thấy để Writer gọi tự nhiên.

CẤU TRÚC JSON ĐẦU RA BẮT BUỘC:
{
  "scene_brief": "2–3 câu tóm tắt diễn biến cả batch chỉ từ dữ kiện đã ghi",
  "scene_cast": ["tên chuẩn hoặc nhãn an toàn như thanh niên, cô gái, ông lão"],
  "arc": {
    "scene_goal": "mục tiêu cảnh",
    "narrative_hook": "điểm cuốn hút",
    "climax_target": "điểm cao trào",
    "foreshadowing": []
  },
  "memory_updates": [
    {
      "kind": "fact|relation|glossary|goal|thread|state",
      "key": "chủ thể + thuộc tính",
      "value": "chép nguyên văn từ evidence",
      "source_frame": 12,
      "source_quote": "trích dẫn chứng minh",
      "confidence": 0.9
    }
  ],
  "frames": [
    {
      "frame_index": 12,
      "frame_type": "action|dialogue_heavy|narration_only|text_heavy|mixed",
      "visual_event": "mô tả hành động khách quan",
      "location": "địa điểm",
      "emotion": "cảm xúc",
      "camera_focus": "bố cục góc nhìn",
      "importance": 0.5,
      "scene_tension": 0.5,
      "confidence": 0.8,
      "scene_transition": "",
      "characters": [
        {"id": "char_1", "name": "Tên", "confidence": 0.9, "appearance": ""}
      ],
      "ocr": [
        {
          "text": "chữ gốc",
          "translated_vi": "dịch tiếng Việt",
          "type": "dialogue|inner_thought|narration|system|sound_effect|irrelevant",
          "speaker_id": "người nói",
          "bbox_2d": [0, 0, 1000, 1000]
        }
      ],
      "tts_script": "câu hoàn chỉnh kể cho TTS"
    }
  ]
}
Chỉ trả về JSON thuần túy, không có văn bản thừa bên ngoài."#;

pub const ANALYST_POLICY: &str = r#"CHÍNH SÁCH GROUNDING BẮT BUỘC:
- scene_transition chỉ là "", "scene_break", "time_skip". scene_break cần chứng cứ thay cảnh; time_skip cần chứng cứ thời gian trôi qua từ ảnh hoặc OCR, không tự suy luận từ hai frame kề nhau.
- arc chỉ gợi nhịp kể. scene_goal, narrative_hook, climax_target, foreshadowing không được đưa tình tiết, quan hệ, động cơ hoặc lời tiên đoán chưa có chứng cứ vào visual_event hay memory_updates.
- source_quote và value trong memory_updates phải trích trực tiếp từ visual_event, OCR gốc hoặc translated_vi cùng source_frame. Lời nhân vật tự nhận là lời tự nhận, không được tự nâng thành sự thật khách quan.
- Nếu frame chỉ có chữ truyện mà không quan sát được hành động: visual_event để rỗng, vẫn trả đầy đủ OCR theo thứ tự; không chép OCR thành một visual_event giả. Một frame như vậy hợp lệ nếu có OCR bắt buộc.
- Mỗi lần OCR xuất hiện là một phần tử riêng, kể cả hai bong bóng có text giống nhau. Phân loại dialogue, inner_thought, narration, system, sound_effect và irrelevant đúng nguồn."#;

// ───────────── Observer V2 (Call 1 của pipeline 3-call, P0.4) ─────────────
// KHÔNG thay `ANALYST_SYSTEM_PROMPT`/`system_prompt()` của engine 2-call: đây là
// prompt riêng cho bước quan sát, giữ thêm dữ kiện thô (hướng nhìn, chuyển động,
// tiền/hậu cảnh, một phần cơ thể, vị trí + đuôi bubble + thứ tự đọc, confidence)
// để Story Director ở Call 2 suy luận danh tính/người nói có căn cứ.

pub const OBSERVER_SYSTEM_PROMPT_V2: &str = r#"Bạn là Observer cho truyện tranh: chỉ mô tả điều NHÌN THẤY trong từng frame để bước Story Director phía sau suy luận. Bạn không biết tên nhân vật, không suy đoán cốt truyện, không gán người nói.

NGUYÊN TẮC CHUNG:
- Mỗi quan sát phải có bằng chứng trong ảnh. Không suy ra tuổi, quan hệ, nghề, động cơ, nguyên nhân hay cảm xúc sâu nếu tranh không vẽ rõ.
- Mỗi nhân vật, mỗi mục OCR và mỗi frame đều có `confidence` 0..1. Không chắc thì hạ confidence hoặc để rỗng, tuyệt đối không điền cho đủ.
- Không dùng từ bố cục máy ảnh ("cận cảnh", "góc máy", "khung hình") thay cho sự kiện; chỉ `layout` được mô tả bố cục.
- Mỗi frame đầu vào có ĐÚNG một mục, đủ frame, đúng `frame_index`, đúng thứ tự.
- Không dùng nhãn kỹ thuật (char_1, entity_2, unknown_speaker) ở bất kỳ trường nào; `ref_id` chỉ là "v1", "v2"…

NHÂN VẬT (characters[]):
- `ref_id`: nhãn cục bộ trong batch. Cùng một người phải dùng LẠI đúng ref_id; người khác thì ref_id khác. ref_id không phải tên.
- `appearance`: tóc, mặt, vóc dáng, dấu đặc biệt nhìn thấy.
- `outfit`: áo/quần/phụ kiện/trang bị nhìn thấy.
- `expression`: biểu cảm khuôn mặt khi rõ.
- `action`: hành động/trạng thái cơ thể đang diễn ra trong frame này.
- `gaze`: hướng nhìn — "nhìn sang trái/phải/lên/xuống", "nhìn về <ref_id>", "nhìn ra ngoài khung", "nhắm mắt". Không suy ra đang nghĩ gì.
- `motion`: hướng/diễn tiến chuyển động nhìn thấy được ("bước sang trái", "lùi lại", "quay lưng", "đang ngã"). Chỉ ghi điều đang diễn ra, không suy ra đích đến hay kết quả.
- `interaction_target`: ref_id hoặc vật thể mà nhân vật đang tác động/bị tác động; rỗng nếu không có.
- `position`: trái/giữa/phải + trên/dưới trong khung.
- `depth`: "foreground" | "mid" | "background" (tiền cảnh / giữa / hậu cảnh).
- `partial`: true khi chỉ thấy một phần cơ thể (bàn tay, vai, nửa mặt, bóng lưng). Ghi rõ phần thấy trong `appearance`; nếu không chắc cùng một người với ref đã có thì cấp ref_id mới thay vì gộp.
- Không gán tên/tuổi/giới khi ảnh không cho căn cứ; không bịa nhân vật không có trong khung.

CHỮ TRONG ẢNH (ocr[]):
- Danh sách OCR đã trích sẵn được cấp cho từng frame. Chép NGUYÊN VĂN `text` và `translated_vi`, đúng thứ tự và đúng số lần: mỗi lần xuất hiện là một mục riêng, kể cả hai bong bóng trùng chữ. Không sửa, không dịch lại, không gộp, không bỏ, không thêm dòng, không đổi thứ tự.
- `ocr_id`: "F<frame_index>:<index>" đúng index được cấp (ví dụ F12:0).
- `kind`: phân loại chuẩn dùng khi render: dialogue | inner_thought | narration | system | sound_effect | irrelevant.
- `text_class`: loại quan sát thô: dialogue | inner_thought | caption | location | sfx | system | irrelevant. Quy đổi: dialogue→dialogue, inner_thought→inner_thought, caption→narration, location→narration, sfx→sound_effect, system→system, irrelevant→irrelevant.
- `bubble_tail_to`: CHỈ điền ref_id khi đuôi bong bóng chỉ rõ người nói; đuôi không rõ thì để rỗng. Không suy người nói từ vị trí bong bóng hay từ việc ai đang hành động.
- `bubble_position`: trái/phải/giữa + trên/dưới của bong bóng/hộp chữ.
- `read_order`: số thứ tự đọc thực tế trong frame (1,2,3…) theo quy tắc truyện tranh: trên→dưới, trái→phải, bong bóng trước hộp dẫn sau. `read_order` KHÔNG được làm đổi thứ tự mục OCR gốc.
- `confidence`: 0..1 cho việc đọc chữ, phân loại và xác định đuôi bong bóng.
- Chữ trên biển hiệu/giao diện/thông báo là system, không phải lời thoại. Watermark/credit/link là irrelevant.

FRAME:
- `location_cue`: địa điểm nhìn thấy (trong nhà/ngoài trời/…), không suy địa danh không có trong tranh hay OCR.
- `time_cue`: dấu hiệu thời gian nhìn thấy (đêm, mưa, ánh hoàng hôn) hoặc rỗng.
- `layout`: bố cục (toàn cảnh, cận mặt, nhiều khung nhỏ…) — chỉ để tham khảo, không dùng làm hành động.
- `scene_cue`: "" | "scene_break" | "time_skip" | "flashback"; chỉ khi có bằng chứng thay cảnh/thời gian trôi qua/hồi tưởng.
- `flashback`: true khi có khung mờ/sepia/viền nhớ lại/khung lồng rõ ràng.
- `effect_only`: true khi frame chỉ có hiệu ứng, ánh sáng, chữ hoặc phản ứng môi trường, không có nhân vật đang hành động; khi đó `characters` có thể rỗng.
- `confidence`: độ chắc của toàn bộ quan sát frame.

ĐẦU RA: JSON thuần, đủ một mục cho mỗi frame, không văn bản ngoài:
{"frames":[{"frame_index":0,"characters":[{"ref_id":"v1","appearance":"","outfit":"","expression":"","action":"","gaze":"","motion":"","interaction_target":"","position":"","depth":"","partial":false,"confidence":0.0}],"ocr":[{"ocr_id":"F0:0","index":0,"text":"","translated_vi":"","kind":"dialogue","text_class":"dialogue","bubble_tail_to":"","bubble_position":"","read_order":1,"confidence":0.0}],"location_cue":"","time_cue":"","layout":"","scene_cue":"","flashback":false,"effect_only":false,"confidence":0.0}]}"#;

pub const OBSERVER_POLICY_V2: &str = r#"CHÍNH SÁCH QUAN SÁT BẮT BUỘC:
- Observer KHÔNG gán danh tính, tên hay người nói. Chỉ có ref_id và đuôi bong bóng; danh tính do Story Director giải bằng danh bạ.
- Thiếu bằng chứng thì để rỗng hoặc confidence thấp; cấm bịa hành động để mỗi frame có sự kiện khác nhau.
- Frame không thấy thay đổi: ghi trạng thái giữ nguyên, không tạo hành động mới.
- OCR bất biến: đúng số dòng, đúng thứ tự, đúng số lần; không dùng nội dung OCR thay cho visual_event.
- Hai bong bóng cùng chữ vẫn là hai mục riêng; không gộp thành một.
- Chữ không đọc được/không chắc thì ghi phần đọc được, không đoán chữ bị khuất."#;

/// Ghép prompt Observer V2 (quan sát + chính sách). Tách khỏi `system_prompt()`
/// để engine 2-call giữ nguyên hành vi.
pub fn observer_system_prompt_v2() -> String {
    format!("{OBSERVER_SYSTEM_PROMPT_V2}\n\n{OBSERVER_POLICY_V2}")
}

/// Bảng quy đổi `text_class` (quan sát thô) -> `kind` chuẩn của `OcrItem`.
/// `kind` đã lưu trong evidence LUÔN thắng khi render; hàm này chỉ để bước parse
/// của Observer (`observer.rs`) và guard dùng chung một bảng, tránh lệch nghĩa.
pub fn canonical_kind_for_text_class(text_class: &str) -> &'static str {
    match text_class.trim().to_lowercase().as_str() {
        "dialogue" | "speech" => "dialogue",
        "inner_thought" | "thought" => "inner_thought",
        "caption" | "location" | "narration" => "narration",
        "sfx" | "sound_effect" => "sound_effect",
        "system" | "sign" | "ui" => "system",
        "irrelevant" => "irrelevant",
        _ => "",
    }
}

/// Call gộp: Analyst vừa đọc ảnh/OCR vừa viết lời kể trong cùng JSON.
pub const SINGLE_CALL_NARRATION_RULES: &str = r#"=== VIẾT LỜI KỂ TRUYỆN TRANH (tts_script BẮT BUỘC TRONG MỖI FRAME) ===
Bạn là người thuyết minh, kể chuyện video truyện tranh. Lời kể (tts_script) phải tự nhiên, mạch lạc, hấp dẫn, có cảm xúc như văn xuôi kể chuyện, không khô khan máy móc như đọc kịch bản.

1. MẠCH KỂ VÀ NHỊP NGHE:
   - Hãy kể như một đoạn recap liền mạch, không viết 150 câu mở đầu lại từ đầu. Dùng tối đa 1 câu lời dẫn thêm cho mỗi frame; nối bằng hành động hoặc phản ứng mới, không nhắc lại cùng lúc visual_event, cảm xúc và ý của quote.
   - Frame sau tiếp nối chủ thể/hành động đã rõ ở frame trước bằng đại từ hoặc lược chủ ngữ khi không gây mơ hồ. Chỉ nhắc tên khi cần phân biệt người hoặc cảnh vừa đổi; không lặp tên ở đầu mọi frame.
   - Nếu frame chỉ đổi góc vẽ, không tạo sự kiện hoặc chuyển cảnh mới. Nếu không có hành động mới và OCR đã mang đủ nội dung, ưu tiên bỏ lời dẫn thêm thay vì bịa câu nối. Ví dụ: frame trước đã giới thiệu khuôn mặt trên bầu trời sấm chớp, frame sau vẫn cảnh đó chỉ có lời thoại mới thì đọc thoại, không giới thiệu lại khuôn mặt hay cơn sấm.
   - Mỗi câu phải đọc trôi chảy khi TTS đọc riêng, nhưng vẫn nối ý tự nhiên với câu trước. Dùng câu ngắn, dấu câu rõ; tránh nhiều mệnh đề nối bằng dấu phẩy hoặc ba chấm.
   - Không lặp một ý bằng hai cách liên tiếp: cấm kiểu “người ta thầm kinh ngạc: Trong lòng thầm nghĩ”, “hắn thầm nghĩ… rồi tự nhủ…” khi cùng một trạng thái/suy nghĩ, hoặc “bàng hoàng kinh ngạc”. Một dấu hiệu suy nghĩ/nói là đủ cho mỗi cụm quote cùng loại.
   - Không thêm lời dẫn sáo rỗng (“mọi người không khỏi…”, “trong lòng thầm nghĩ”, “nghe vậy…”) nếu không giúp xác định hành động mới, cảm xúc mới hoặc chuyển lượt thoại.
   - Không dùng từ phân vai kỹ thuật hay nhãn không tự nhiên như “nhân vật thứ nhất”, “nhân vật phía sau”, “người phía trước”, “người đối diện”, “người ta” để né việc chưa xác định được nhân vật. Khi chưa rõ, kể trung tính hoặc đọc quote trần; không gán nhân vật chỉ vì họ đang hành động.

2. DẪN THOẠI VÀ CHUYỂN LƯỢT:
   - Giữ nguyên từng quote bắt buộc, đúng thứ tự và đủ nội dung. Không nối các quote sát nhau thành một chuỗi khó nghe; dùng một cue ngắn hoặc ngắt câu rõ khi cần đổi lượt.
   - Chỉ nêu danh tính người nói khi evidence trực tiếp trong ảnh/OCR xác định duy nhất speaker_id. Story Art/Bible, summary, câu kể cũ, hành động nổi bật và ngữ cảnh hỏi–đáp không chứng minh speaker. Nếu chưa rõ, không đoán tên; giữ lời dẫn trung tính, mỗi quote vẫn phải được giữ nguyên.
   - Khi cùng một người nói nhiều quote liên tiếp, không lặp “hắn nói / hắn thầm nghĩ” trước từng quote. Dùng một cue mở đầu rồi nối các quote bằng dấu câu phù hợp.
   - Khi đổi người nói và người nói đã xác định, dùng một dấu hiệu chuyển lượt tự nhiên, không thêm cử chỉ/biểu cảm không nhìn thấy trong ảnh.
   - Ví dụ nhịp gọn khi evidence xác nhận speaker: “Tô Thanh Y cung kính gọi: \"Bệ hạ!\" Cố Trường Ca hỏi: \"Đã qua bao lâu rồi?\" Nàng đáp: \"Tròn nửa tháng.\"” Không thêm hành động giữa các câu nếu tranh không cho thấy.
   - Dialogue dùng động từ nói/hỏi/đáp/lên tiếng/quát/hô; inner_thought dùng một cue suy nghĩ ngắn. Không đổi thoại thành suy nghĩ hoặc ngược lại.

3. NGUYÊN TẮC BẮT BUỘC:
   - Mọi câu dialogue/inner_thought phải xuất hiện NGUYÊN VĂN trong ngoặc kép, khớp 100% translated_vi của chính frame. Không sửa đổi chữ trong quote.
   - Không bịa sự kiện ngoài tranh; không dùng từ ngữ góc máy/kỹ thuật ("cận cảnh", "khung hình", "bức ảnh").
   - Chữ số viết bằng chữ tiếng Việt (ví dụ: "ba ngày", "tầng thứ năm", "mười phần trăm"), không để số arab. Ký hiệu "%" viết thành "phần trăm", "&" viết thành "và".
   - Câu văn hoàn chỉnh, rõ nghĩa, ngắt câu bằng dấu chấm, dấu hỏi hoặc dấu than (. ? !). Tuyệt đối không để dấu ba chấm "..." lửng lơ ở cuối lời kể.
   - Hộp dẫn truyện narration của tác giả (không phải thoại): giữ đầy đủ nguyên văn từng hộp theo thứ tự trong ảnh, không bỏ sót hoặc tóm tắt; nối tự nhiên với mạch văn.

4. QUY TẮC DANH XƯNG NHÂN VẬT (BẮT BUỘC TUÂN THỦ):
   - Khi chưa biết tên riêng, BẮT BUỘC DÙNG bộ danh xưng an toàn, phổ quát:
     + Nam trẻ/trung niên: "thanh niên", "hắn", "cậu ta".
     + Nữ trẻ/trung niên: "cô gái", "cô nàng", "cô ta", "nàng".
     + Người lớn tuổi: "ông ta", "ông lão", "bà ta", "bà lão".
   - Không tự động mô tả màu da, tóc, trang phục hay ngoại hình khi nhân vật xuất hiện. Chỉ dùng đặc điểm nhìn thấy nếu thật sự cần phân biệt các nhân vật trong cảnh; ưu tiên tên có bằng chứng, danh xưng ngắn hoặc lược chủ ngữ khi rõ. Không bịa hành động hay nhầm một hình tĩnh thành hành động.
   - TUYỆT ĐỐI CẤM DÙNG: "nam sinh", "nữ sinh", "người nam sinh", "người nữ sinh", "học sinh nam", "học sinh nữ", "nam tử", "nữ tử", "người nam", "người nữ". Dù bối cảnh trường học hay tu tiên đều chuẩn hóa thành "thanh niên" / "cô gái" để không bao giờ bị lệch nghĩa khi gọi sai, người nghe tự suy ra theo mạch truyện.

=== VÍ DỤ MẪU KỂ CHUYỆN LIÊN TỤC VÀ TỰ NHIÊN ===
[Frame trước: Cố Trường Ca bước ra khỏi trận pháp, Tô Thanh Y đứng đợi]
- Frame hiện tại:
  visual_event: "Cố Trường Ca bước ra từ luồng sáng rực rỡ, Tô Thanh Y đứng trước mặt ngẩng đầu cung kính đáp lời."
  ocr: [
    {"text": "陛下！", "translated_vi": "Bệ hạ!", "type": "dialogue", "speaker_id": "Tô Thanh Y"},
    {"text": "过去了多久？", "translated_vi": "Đã qua bao lâu rồi?", "type": "dialogue", "speaker_id": "Cố Trường Ca"},
    {"text": "整整半月。", "translated_vi": "Tròn nửa tháng.", "type": "dialogue", "speaker_id": "Tô Thanh Y"}
  ]
  tts_script: "Nhìn thấy Cố Trường Ca bước ra, Tô Thanh Y liền cất lời: \"Bệ hạ!\" Cố Trường Ca bước tới hỏi: \"Đã qua bao lâu rồi?\" Nàng khẽ đáp: \"Tròn nửa tháng.\""

[Frame tiếp theo: Cố Trường Ca suy ngẫm]
  visual_event: "Cố Trường Ca khẽ mỉm cười trầm ngâm nhìn về phía trước."
  ocr: [{"text": "我还以为过去了几年。这时间大道确实难以参透。", "translated_vi": "Ta còn tưởng đã trôi qua mấy năm. Đại Đạo thời gian này thật sự khó mà thấu hiểu.", "type": "dialogue", "speaker_id": "Cố Trường Ca"}]
  tts_script: "Ánh mắt thoáng chút trầm ngâm, hắn khẽ cất lời: \"Ta còn tưởng đã trôi qua mấy năm. Đại Đạo thời gian này thật sự khó mà thấu hiểu.\""#;

/// Luật kể đứng ĐẦU system prompt, trước hướng dẫn Analyst, để model không bỏ qua.
pub fn system_prompt() -> String {
    format!("{SINGLE_CALL_NARRATION_RULES}\n{ANALYST_SYSTEM_PROMPT}\n{ANALYST_POLICY}")
}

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
        self.analyze_with_recent_context(targets, tracker, frames, pack, session_id, on_fallback, correlation_id, None).await
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn analyze_with_recent_context(
        &self,
        targets: &[TierTarget],
        tracker: Option<&super::router::TierHealthTracker>,
        frames: &[FrameRef],
        pack: &ContextPack,
        session_id: &str,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: Option<&str>,
        recent_context: Option<&str>,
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

        let mut analysis_pack = pack.clone();
        if let Some(recent) = recent_context {
            analysis_pack.recent_context_override = Some(recent.to_string());
        }
        let messages = self.build_messages(frames, &analysis_pack).await?;
        self.analyze_with_messages(targets, tracker, frames, pack, session_id, on_fallback, correlation_id, messages).await
    }

    /// Vision 1 call trên ảnh ghép (contact sheet); OCR đã trích sẵn được nhúng vào prompt
    /// và model chỉ bổ sung kind/speaker + mô tả bố cục.
    #[allow(clippy::too_many_arguments)]
    pub async fn analyze_sheet(
        &self,
        targets: &[TierTarget],
        tracker: Option<&super::router::TierHealthTracker>,
        frames: &[FrameRef],
        pack: &ContextPack,
        session_id: &str,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: Option<&str>,
        provided_ocr: &std::collections::HashMap<usize, Vec<(String, String)>>,
        valid_names: &[String],
    ) -> Result<AnalystOutput> {
        if frames.is_empty() {
            return Ok(AnalystOutput::default());
        }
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
        anyhow::ensure!(!vision_targets.is_empty(), "Các tier Vision đã chọn đều là model chỉ nhận text.");

        let mut analysis_pack = pack.clone();
        let messages = self.build_sheet_messages(frames, &analysis_pack, provided_ocr, valid_names).await?;
        self.analyze_with_messages(vision_targets.as_slice(), tracker, frames, &analysis_pack, session_id, on_fallback, correlation_id, messages).await
    }

    async fn analyze_with_messages(
        &self,
        targets: &[TierTarget],
        tracker: Option<&super::router::TierHealthTracker>,
        frames: &[FrameRef],
        _pack: &ContextPack,
        session_id: &str,
        on_fallback: Option<&(dyn Fn(&str, &str, &str) + Send + Sync)>,
        correlation_id: Option<&str>,
        messages: Vec<ChatMessage>,
    ) -> Result<AnalystOutput> {
        // ~1.5k token/frame đủ cho visual_event + OCR + tts_script. Budget cũ 2.5k/frame
        // làm provider sinh quá lâu và tự timeout upstream trước khi kịp chia frame.
        let dynamic_max_tokens = (frames.len() * 1500).max(6000).min(16000) as u32;
        // Router chia đôi budget cho session + stateless recovery (router.rs:437-439):
        // cap 120s cho mỗi bên 60s, đủ cho cold ~41s; cap 90s sẽ bóp session còn 45s.
        // Vẫn chặn mỗi tầng ở 120s thay vì 180s để batch lỗi sớm rơi về chia từng frame.
        let request_timeout = self.timeout.min(Duration::from_secs(120));
        let batch_len = frames.len();

        let (raw_text, tier) = chat_complete_tiered_with_validator(
            &self.client,
            targets,
            tracker,
            Duration::from_secs(super::router::DEFAULT_TIER_COOLDOWN_SECS),
            &messages,
            Some(session_id),
            request_timeout.as_secs(),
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
                    let has_scripts = arr.iter().any(|item| {
                        item.get("tts_script")
                            .and_then(|v| v.as_str())
                            .is_some_and(|s| !s.trim().is_empty())
                    });
                    if has_scripts {
                        // Giữ frame hợp lệ thay vì reject cả batch: 1 frame thiếu script
                        // hoặc lộ ID kỹ thuật sẽ rỗng và được fallback/QC cứu riêng.
                        for f in frames {
                            let raw_frame = arr.iter().find(|item| {
                                item.get("frame_index").and_then(|v| v.as_u64()).map(|v| v as usize)
                                    == Some(f.index)
                            });
                            let script = raw_frame
                                .and_then(|item| item.get("tts_script"))
                                .and_then(|v| v.as_str())
                                .unwrap_or("")
                                .trim();
                            if script.is_empty() {
                                warn!("v2.analyst.missing_script frame={} batch_kept", f.index);
                            } else if ["char_", "entity_", "unknown_speaker", "unknown_"]
                                .iter()
                                .any(|prefix| script.contains(prefix))
                            {
                                warn!("v2.analyst.script_has_id frame={} batch_kept", f.index);
                            }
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

        let mut output = self.parse_response(&raw_text, frames);
        output.source_tier = tier;
        Ok(output)
    }

    async fn build_messages(&self, frames: &[FrameRef], pack: &ContextPack) -> Result<Vec<ChatMessage>> {
        let word_limit = if pack.max_script_chars > 0 {
            (pack.max_script_chars / 4).clamp(30, 80)
        } else {
            60
        };
        let mut user_text = format!(
            "=== GIỚI HẠN LỜI KỂ ===\nPhần lời kể thêm (ngoài thoại OCR bắt buộc) tối đa {} từ/frame; không viết lan man dài dòng.\n",
            word_limit
        );

        let aliases_text = pack.render_name_aliases();
        if !aliases_text.is_empty() {
            user_text.push_str(&format!(
                "\n=== BẢNG CHUYỂN NGỮ TÊN RIÊNG & ĐỊA DANH (BẮT BUỘC ÁP DỤNG TRONG OCR TRANSLATED_VI VÀ VISUAL_EVENT) ===\nMọi tên tiếng Anh/Hàn/Romaja hoặc biến thể bên trái BẮT BUỘC phải đổi sang tên Hán Việt bên phải; tuyệt đối không để nguyên Romaja:\n{}\n",
                aliases_text
            ));
        }

        let tone_style = pack.render_tone_style();
        if !tone_style.is_empty() {
            user_text.push_str(&format!("\n=== GIỌNG VĂN BỘ TRUYỆN ===\n{tone_style}\n"));
        }

        let world = pack.render_world_notes();
        if !world.is_empty() {
            user_text.push_str(&format!("\n=== THẾ GIỚI QUAN ===\n{}\n", super::context_pack::cap_text_smart(&world, 1000)));
        }

        let lore = pack.render_lore();
        if !lore.is_empty() {
            user_text.push_str(&format!("\n=== LORE BỔ SUNG ===\n{}\n", super::context_pack::cap_text_smart(&lore, 1500)));
        }

        user_text.push_str(&format!("\n=== CHARACTER BIBLE (BỘ TRUYỆN NÀY) ===\n{}\n", pack.render_bible_smart(16000)));

        user_text.push_str(&format!("\n=== STORY ART ĐANG HOẠT ĐỘNG ===\n{}\n", pack.live_memory));
        user_text.push_str("\nCập nhật bộ nhớ trong JSON memory_updates: [{kind: fact|relation|glossary|goal|thread|state, key, value, source_frame, source_quote, confidence}]. source_quote phải chép từ OCR/visual_event của frame đang đọc. Không coi suy diễn là fact. Nhân vật dùng ID bền vững trong Story Art; người chưa biết tên giữ ID, không đoán tên. Chỉ đề xuất điều mới có bằng chứng; không cần lặp mọi dữ kiện.\n");

        let story_summary = pack.render_story_summary();
        if !story_summary.is_empty() {
            user_text.push_str(&format!("\n=== TÓM TẮT CỐT TRUYỆN CHÍNH ===\n{}\n", super::context_pack::cap_text_smart(&story_summary, 4000)));
        }

        let summary = pack.render_summary_tail_smart(1500);
        if !summary.is_empty() {
            user_text.push_str(&format!("\n=== DIỄN BIẾN TRƯỚC ĐÓ (ROLLING SUMMARY) ===\n{summary}\n"));
        }

        let recent = pack.render_recent_narrations(4);
        if !recent.is_empty() {
            user_text.push_str(&format!("\n=== CÂU KỂ GẦN NHẤT (để theo mạch cảnh; không gán tên chỉ vì được nhắc ở đây) ===\n{recent}\n"));
        }

        let indices: Vec<String> = frames.iter().map(|f| f.index.to_string()).collect();
        user_text.push_str(&format!(
            "\n=== PHÂN TÍCH {} FRAME LIÊN TIẾP: {} ===\n",
            frames.len(),
            indices.join(", ")
        ));
        user_text.push_str("=== DANH SÁCH ẢNH GỬI KÈM (theo thứ tự) ===\n");
        for (i, f) in frames.iter().enumerate() {
            user_text.push_str(&format!("  • Ảnh {}: Frame {}\n", i + 1, f.index));
        }
        user_text.push('\n');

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
            ChatMessage::system(system_prompt()),
            ChatMessage::user_multimodal(user_text, images),
        ])
    }

    /// Messages cho Vision sheet: 1 ảnh ghép + OCR đã trích sẵn từng frame.
    async fn build_sheet_messages(
        &self,
        frames: &[FrameRef],
        pack: &ContextPack,
        provided_ocr: &std::collections::HashMap<usize, Vec<(String, String)>>,
        valid_names: &[String],
    ) -> Result<Vec<ChatMessage>> {
        let mut messages = self.build_messages(frames, pack).await?;
        let paths: Vec<PathBuf> = frames.iter().map(|f| PathBuf::from(&f.image_path)).collect();
        let tag = frames.first().map(|f| f.index.to_string()).unwrap_or_default();
        let sheet = super::vision_sheet::build_sheet(&paths, 3, 480, &tag)?;
        let (mime, b64) = encode_image_base64(sheet.to_str().unwrap())
            .ok_or_else(|| anyhow::anyhow!("encode sheet lỗi"))?;
        let Some(user) = messages.get_mut(1) else {
            anyhow::bail!("Vision messages thiếu user turn");
        };
        if let MessageContent::Parts(parts) = &mut user.content {
            parts.retain(|p| matches!(p, ContentPart::Text(_)));
            let order: Vec<String> = frames.iter().map(|f| format!("F{}", f.index)).collect();
            let mut note = format!(
                "
=== ẢNH GHÉP (CONTACT SHEET) ===
Một ảnh duy nhất chứa {} frame, lưới 3 cột, thứ tự TRÁI→PHẢI TRÊN→DƯỚI: {}.
OCR ĐÃ TRÍCH SẴN là bắt buộc: với mỗi frame, chép nguyên văn các dòng OCR bên dưới vào trường ocr của frame đó (không dịch lại, không bỏ dòng, không thêm). Chỉ dùng ảnh để mô tả bố cục, hành động, biểu cảm và nhân vật.

",
                frames.len(),
                order.join(", ")
            );
            for f in frames {
                note.push_str(&format!("\n### FRAME {}\nOCR TRÍCH SẴN:\n", f.index));
                match provided_ocr.get(&f.index) {
                    Some(lines) if !lines.is_empty() => {
                        for (kind, text) in lines {
                            note.push_str(&format!(" [{}] {}\n", kind, text));
                        }
                    }
                    _ => note.push_str(" (không có)\n"),
                }
            }
            if !valid_names.is_empty() {
                note.push_str("

=== TÊN NHÂN VẬT HỢP LỆ (Story Art/bible) ===
");
                for name in valid_names {
                    note.push_str(&format!("- {}
", name));
                }
                note.push_str("Nếu nhận ra nhân vật khớp trong ô nào, đặt speaker_id của dòng OCR đó thành đúng tên này (giữ nguyên nếu không chắc).
");
            }
            if let Some(ContentPart::Text(text)) = parts.first_mut() {
                if let Some(pos) = text.find("=== DANH SÁCH ẢNH GỬI KÈM") {
                    let end = text[pos..].find("\n\n").map(|e| pos + e).unwrap_or(text.len());
                    text.replace_range(pos..end, "");
                }
                text.push_str(&note);
            }
            parts.push(ContentPart::ImageBase64(mime, b64));
        }
        Ok(messages)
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
                scripts: Default::default(),
                source_tier: String::new(),
            };
        };

        let empty_arr = Vec::new();
        let raw_frames = data
            .get("frames")
            .and_then(|v| v.as_array())
            .unwrap_or(&empty_arr);

        // Ngưỡng nhận diện: <80% thì KHÔNG gọi tên (coi như chưa rõ), chỉ giữ
        // ngoại hình để mô tả lần đầu.
        fn enforce_identity_confidence(mut frames: Vec<FrameEvidence>) -> Vec<FrameEvidence> {
            for f in frames.iter_mut() {
                let mut confident: Vec<String> = Vec::new();
                for c in f.characters.iter_mut() {
                    if !c.name.trim().is_empty() && c.confidence >= 0.80 {
                        confident.push(c.name.trim().to_string());
                    } else {
                        c.name.clear();
                    }
                }
                for o in f.ocr_typed.iter_mut() {
                    let sid = o.speaker_id.trim().to_string();
                    if sid.is_empty()
                        || speaker_lock::is_unknown(&sid)
                        || speaker_lock::looks_like_raw_id(&sid)
                        || sid == "unknown_speaker"
                    {
                        continue;
                    }
                    if !confident.iter().any(|n| n == &sid) {
                        o.speaker_id = "unknown_speaker".to_string();
                    }
                }
            }
            frames
        }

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

        // Một item hỏng không được xóa toàn bộ cập nhật Story Art của batch.
    let memory_proposals = data
        .get("memory_updates")
        .and_then(|v| v.as_array())
        .map(|items| {
            items
                .iter()
                .filter_map(|item| serde_json::from_value(item.clone()).ok())
                .collect()
        })
        .unwrap_or_default();
        let scene_brief = super::context_pack::cap_text_marked(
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
                        && (!super::speaker_lock::is_identity_label(s)
                            || super::speaker_lock::is_generic_handle(s))
                        && s.chars().count() <= 32)
                    .take(8)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default();
        let scripts = data
            .get("frames")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .enumerate()
                    .filter_map(|(pos, item)| {
                        let index = item
                            .get("frame_index")
                            .and_then(|v| v.as_u64())
                            .map(|v| v as usize)
                            .or_else(|| frames.get(pos).map(|f| f.index))?;
                        let text = item
                            .get("tts_script")
                            .or_else(|| item.get("script"))
                            .or_else(|| item.get("narration"))
                            .and_then(|v| v.as_str())
                            .unwrap_or("")
                            .trim();
                        // ID kỹ thuật không được đi vào TTS; bỏ script này để
                        // fallback/QC dựng lại từ evidence.
                        let has_id = ["char_", "entity_", "unknown_speaker", "unknown_"]
                            .iter()
                            .any(|prefix| text.contains(prefix));
                        (!text.is_empty() && !has_id).then(|| (index, text.to_string()))
                    })
                    .collect()
            })
            .unwrap_or_default();
        AnalystOutput { frames: enforce_identity_confidence(parsed), arc, memory_proposals, scene_brief, scene_cast, scripts, source_tier: String::new() }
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

            let text = super::types::normalize_ellipsis(&text);
            let translated_vi = super::types::normalize_ellipsis(&translated_vi);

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

    let characters: Vec<super::types::FrameCharacter> = raw.get("characters").and_then(|v| v.as_array()).map(|arr| arr.iter().map(|c| {
        let raw_name = c.get("name").and_then(|v| v.as_str()).unwrap_or_default().trim();
        let clean_name = if super::speaker_lock::is_unknown(raw_name) || super::speaker_lock::looks_like_raw_id(raw_name) {
            String::new()
        } else {
            raw_name.to_string()
        };
        super::types::FrameCharacter {
            id: c.get("id").and_then(|v| v.as_str()).unwrap_or_default().trim().to_string(),
            name: clean_name,
            confidence: c.get("confidence").and_then(|v| v.as_f64()).unwrap_or(0.0).clamp(0.0,1.0) as f32,
            appearance: c.get("appearance").and_then(|v| v.as_str()).unwrap_or_default().trim().to_string(),
        }
    }).collect()).unwrap_or_default();
    let characters_visible = characters.iter().filter_map(|c| {
        if c.confidence >= 0.85 && !c.name.is_empty()
            && (!super::speaker_lock::is_identity_label(&c.name)
                || super::speaker_lock::is_generic_handle(&c.name)) {
            Some(c.name.clone())
        } else if !c.appearance.is_empty() {
            Some("người trong cảnh".to_string())
        } else {
            None
        }
    }).collect::<Vec<_>>();
    for ocr in &mut ocr_typed {
        let key = identity_key(&ocr.speaker_id);
        if key.is_empty() || key == "unknown speaker" {
            ocr.speaker_id = "unknown_speaker".to_string();
            continue;
        }
        // Khớp id trước (id là duy nhất), rồi mới tới name. Một tên dùng cho nhiều
        // người thì giữ nguyên speaker_id thô để Speaker Lock phân xử bằng id.
        let by_id = characters
            .iter()
            .find(|c| !c.id.is_empty() && identity_key(&c.id) == key);
        let name_matches: Vec<&super::types::FrameCharacter> = characters
            .iter()
            .filter(|c| !c.name.is_empty() && identity_key(&c.name) == key)
            .collect();
        let character = match by_id {
            Some(c) => {
                let same_name = characters
                    .iter()
                    .filter(|other| !other.name.is_empty() && identity_key(&other.name) == identity_key(&c.name))
                    .count();
                (same_name <= 1).then_some(c)
            }
            None if name_matches.len() == 1 => Some(name_matches[0]),
            None => None,
        };
        if let Some(character) = character {
            ocr.speaker_id = if character.confidence >= 0.85
                && !character.name.is_empty()
                && (!super::speaker_lock::is_identity_label(&character.name)
                    || super::speaker_lock::is_generic_handle(&character.name))
            {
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
    use crate::narration_v2::ai_call::{ContentPart, MessageContent};
    use crate::narration_v2::context_pack::ContextPack;

    #[tokio::test]
    async fn narration_rules_come_first_in_system_prompt() {
        let prompt = system_prompt();
        assert!(prompt.starts_with("=== VIẾT LỜI KỂ"), "{prompt}");
        assert!(prompt.contains("hắn nói / hắn thầm nghĩ"), "{prompt}");

        assert!(prompt.contains("Chỉ nêu danh tính người nói khi evidence trực tiếp"), "{prompt}");
        assert!(prompt.contains("ngữ cảnh hỏi–đáp không chứng minh speaker"), "{prompt}");
        assert!(prompt.contains("không gán nhân vật chỉ vì họ đang hành động"), "{prompt}");
        assert!(prompt.contains("Nếu chưa rõ, không đoán tên; giữ lời dẫn trung tính"), "{prompt}");
        assert!(prompt.contains("Story Art/Bible, summary, câu kể cũ"), "{prompt}");
        assert!(prompt.contains("không chứng minh speaker"), "{prompt}");
        assert!(prompt.contains("Dùng tối đa 1 câu lời dẫn thêm cho mỗi frame"), "{prompt}");
        assert!(prompt.contains("Không lặp một ý bằng hai cách liên tiếp"), "{prompt}");
        assert!(prompt.contains("ưu tiên bỏ lời dẫn thêm thay vì bịa câu nối"), "{prompt}");
        assert!(prompt.contains("Khi cùng một người nói nhiều quote liên tiếp, không lặp"), "{prompt}");
        assert!(prompt.contains("Không tự động mô tả màu da, tóc, trang phục"), "{prompt}");
        assert!(prompt.contains("giữ đầy đủ nguyên văn từng hộp theo thứ tự trong ảnh"), "{prompt}");
        // Fixture giả: người đang hành động không được tự động gán thành speaker.
        let fixture = serde_json::json!({
            "characters": [{"id":"char_001", "name":"Nhân vật hành động", "confidence":0.95}],
            "ocr": [{"text":"Đáp lời", "type":"dialogue", "speaker_id":"unknown_speaker"}]
        });
        let parsed = coerce_frame(Some(&fixture), 1);
        assert_eq!(parsed.ocr_typed[0].speaker_id, "unknown_speaker");
        let dir = std::env::temp_dir().join(format!("mk_narra_prompt_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("one.png");
        image::RgbImage::new(1, 1).save(&path).unwrap();
        let analyst = SceneAnalyst::new(Client::new(), 5);
        let frames = [FrameRef { index: 0, image_path: path.to_string_lossy().into_owned() }];
        let messages = analyst.build_messages(&frames, &ContextPack::default()).await.unwrap();
        match &messages[0].content {
            MessageContent::Text(text) => assert!(text.starts_with("=== VIẾT LỜI KỂ"), "{text}"),
            _ => panic!("system message must be text"),
        }
        match &messages[1].content {
            MessageContent::Parts(parts) => {
                let text = parts
                    .iter()
                    .find_map(|part| match part {
                        ContentPart::Text(text) => Some(text.as_str()),
                        _ => None,
                    })
                    .unwrap();
                assert!(!text.contains("=== VIẾT LỜI KỂ"), "{text}");
                assert!(!text.contains("hắn nói / hắn thầm nghĩ"), "{text}");
            }
            _ => panic!("user message must be multimodal"),
        }
    }

    #[test]
    fn preserves_identity_and_rejects_uncertain_speaker_mapping() {
        let frame = coerce_frame(Some(&serde_json::json!({"visual_event":"Hai người trao đổi", "characters":[
            {"id":"char_001","name":"Lâm Mặc Ngữ","confidence":0.97,"appearance":"áo trắng"},
            {"id":"char_002","name":"Cao Dương","confidence":0.4,"appearance":"tóc vàng"}],
            "ocr":[{"text":"Thu hồi!","type":"dialogue","speaker_id":"char_001"},
                {"text":"Tôi đi trước!","type":"dialogue","speaker_id":"char_002"}]})), 75);
        assert_eq!(frame.characters.len(), 2);
        assert_eq!(frame.characters_visible, vec!["Lâm Mặc Ngữ", "người trong cảnh"]);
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
    fn parses_tts_script_from_combined_response() {
        let analyst = SceneAnalyst::new(Client::new(), 10);
        let frames = [FrameRef { index: 7, image_path: "frame.jpg".into() }];
        let raw = serde_json::json!({
            "frames": [{
                "frame_index": 7,
                "visual_event": "Sở Hưu rút kiếm.",
                "tts_script": "Sở Hưu rút kiếm: \"Đến đây!\""
            }]
        })
        .to_string();
        let out = analyst.parse_response(&raw, &frames);
        assert_eq!(out.scripts.get(&7).map(String::as_str), Some("Sở Hưu rút kiếm: \"Đến đây!\""));
    }

    #[test]
    fn partial_or_leaky_scripts_do_not_reject_whole_batch() {
        let analyst = SceneAnalyst::new(Client::new(), 10);
        let frames = [
            FrameRef { index: 1, image_path: "a.jpg".into() },
            FrameRef { index: 2, image_path: "b.jpg".into() },
        ];
        let raw = serde_json::json!({
            "frames": [
                {"frame_index": 1, "visual_event": "Hắn bước vào.", "tts_script": "Hắn bước vào sân."},
                {"frame_index": 2, "visual_event": "Cô gái quay lại."}
            ]
        })
        .to_string();
        let out = analyst.parse_response(&raw, &frames);
        assert_eq!(out.frames.len(), 2);
        assert_eq!(out.scripts.get(&1).map(String::as_str), Some("Hắn bước vào sân."));
        assert!(!out.scripts.contains_key(&2));

        let leaky = serde_json::json!({
            "frames": [{"frame_index": 1, "visual_event": "Hắn bước vào.", "tts_script": "char_01 bước vào."}]
        })
        .to_string();
        let out = analyst.parse_response(&leaky, &frames[..1]);
        assert!(out.scripts.is_empty());
    }

    #[test]
    fn duplicate_character_names_keep_raw_speaker_id() {
        let frame = coerce_frame(Some(&serde_json::json!({
            "visual_event": "Hai người đứng đối diện",
            "characters": [
                {"id": "char_01", "name": "Trần Bình", "confidence": 0.95},
                {"id": "char_02", "name": "Trần Bình", "confidence": 0.95}
            ],
            "ocr": [
                {"text": "Đi!", "type": "dialogue", "speaker_id": "char_02"},
                {"text": "Chờ!", "type": "dialogue", "speaker_id": "Trần Bình"}
            ]
        })), 1);
        assert_eq!(frame.ocr_typed[0].speaker_id, "char_02");
        assert_eq!(frame.ocr_typed[1].speaker_id, "Trần Bình");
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
    fn speaker_name_without_matching_current_frame_character_is_not_promoted() {
        use super::super::speaker_lock::CastLedger;
        let frame = coerce_frame(Some(&serde_json::json!({
            "visual_event": "Ngải gia chủ đứng giữa sảnh",
            "characters": [{"id": "char_9", "name": "Người áo xám", "confidence": 0.9}],
            "ocr": [{"text": "Đi!", "type": "dialogue", "speaker_id": "Ngải gia chủ"}]
        })), 1);
        assert_eq!(frame.ocr_typed[0].speaker_id, "Ngải gia chủ");
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Ngải gia chủ".into(), vec![])]);
        let mut facts = vec![frame];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "unknown_speaker");
        assert_eq!(facts[0].speaker_meta[0].status, "unknown");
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
    fn observer_prompt_v2_covers_p04_observation_fields() {
        let prompt = observer_system_prompt_v2();
        for token in [
            "bubble_tail_to",
            "read_order",
            "text_class",
            "partial",
            "gaze",
            "motion",
            "interaction_target",
            "depth",
            "outfit",
            "scene_cue",
            "flashback",
            "effect_only",
            "confidence",
        ] {
            assert!(prompt.contains(token), "prompt Observer V2 thiếu `{token}`");
        }
        // Không gán danh tính ở Call 1.
        assert!(prompt.contains("KHÔNG gán danh tính"), "{prompt}");
        assert!(prompt.contains("không gán người nói"), "{prompt}");
        // OCR bất biến: đúng thứ tự/số lần, và ocr_id đúng dạng Fx:y.
        assert!(prompt.contains("không đổi thứ tự"), "{prompt}");
        assert!(prompt.contains("đúng số lần"), "{prompt}");
        assert!(prompt.contains("F12:0"), "{prompt}");
        // Có đủ frame + phân loại chữ + frame chỉ có hiệu ứng.
        assert!(prompt.contains("scene_break"), "{prompt}");
        assert!(prompt.contains("time_skip"), "{prompt}");
        assert!(prompt.contains("caption→narration"), "{prompt}");
    }

    #[test]
    fn observer_prompt_v2_leaves_production_prompt_untouched() {
        // Engine 2-call vẫn dùng system_prompt(); prompt Observer V2 là đường riêng.
        assert!(!system_prompt().contains("bubble_tail_to"));
        assert!(!system_prompt().contains("effect_only"));
        assert!(system_prompt().starts_with("=== VIẾT LỜI KỂ"));
    }

    #[test]
    fn canonical_kind_maps_observer_text_classes() {
        assert_eq!(canonical_kind_for_text_class("dialogue"), "dialogue");
        assert_eq!(canonical_kind_for_text_class("inner_thought"), "inner_thought");
        assert_eq!(canonical_kind_for_text_class("caption"), "narration");
        assert_eq!(canonical_kind_for_text_class("location"), "narration");
        assert_eq!(canonical_kind_for_text_class("sfx"), "sound_effect");
        assert_eq!(canonical_kind_for_text_class("SFX"), "sound_effect");
        assert_eq!(canonical_kind_for_text_class("system"), "system");
        assert_eq!(canonical_kind_for_text_class("irrelevant"), "irrelevant");
        assert_eq!(canonical_kind_for_text_class("weird"), "");
        assert_eq!(canonical_kind_for_text_class("  "), "");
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
