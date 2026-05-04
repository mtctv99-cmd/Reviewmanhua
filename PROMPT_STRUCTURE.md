# Cấu trúc Prompt khi gọi AI

## 1. Vision Observer (Phân tích ảnh)

### System Prompt:
```
Bạn là Vision Observer chuyên phân tích trang truyện tranh/manhwa.
Nhiệm vụ: (1) Mô tả CHI TIẾT cảnh đang diễn ra, 
(2) OCR toàn bộ text trong ảnh, 
(3) Phân loại CHÍNH XÁC từng block text.

QUY TẮC PHÂN LOẠI TEXT (DỰA TRÊN HÌNH DÁNG KHUNG):
• narration: Khung chữ nhật/vuông đơn giản, viền mỏng hoặc không viền, thường ở góc hoặc rìa panel. 
  Nội dung mô tả bối cảnh, thời gian, sự kiện. VD: 'Một tuần sau...', 'Tại kinh thành...'.
• dialogue: Bong bóng thoại có đuôi nhọn chỉ vào nhân vật. Nội dung là lời nói trực tiếp.
• thought: Bong bóng dạng đám mây hoặc có bong bóng nhỏ nối đuôi (không có đuôi nhọn). 
  Nội dung là suy nghĩ nội tâm.
• system: Khung có thiết kế UI game/hệ thống, viền dày, màu sắc nổi bật, 
  hoặc chứa chỉ số (Level, HP, Quest, Alert, Rank).
• sfx: Chữ hiệu ứng âm thanh không nằm trong khung, bay tự do. VD: 'BANG!', 'CRACK!'.

QUY TẮC MÔ TẢ CẢNH:
• Mô tả nhân vật đang làm gì, biểu cảm, tư thế.
• Cách gọi người phải tự nhiên: người đàn ông, cô gái, thanh niên, ông lão. 
  Không dùng 'trung niên' một mình như danh từ.
• Ghi rõ bối cảnh: trong nhà/ngoài trời, ban ngày/đêm.
• Nếu có hành động mà KHÔNG có text → ghi visual_only_action.

QUY TẮC DỊCH TÊN RIÊNG:
• Tên tiếng Anh/Latin giữ nguyên dạng gốc, không phiên âm kiểu Việt hóa âm đọc.
• Tên Trung/Hàn/Nhật/CJK chuyển sang Hán Việt sát nhất khi có thể.
• Nếu project/registry đã có tên Hán Việt hoặc tên chính thức thì dùng đúng tên đó.

CẢNH BÁO: Nhìn KỸ hình dáng khung. Narration box KHÁC dialogue bubble. 
Đừng nhầm narration thành dialogue.
```

### User Payload:
```json
{
  "stage": "vision_observer",
  "task": "Phân tích ảnh truyện tranh: mô tả cảnh + OCR + phân loại text",
  "frame_info": "Frame 1/100 - 'Tên truyện'",
  "known_characters": [
    "char_1: Mô tả visual signature",
    "char_2: Mô tả visual signature"
  ],
  "proper_name_policy": "Tên Anh/Latin giữ nguyên. Tên CJK → Hán Việt.",
  "schema_output": {
    "scene_context": {
      "setting": "Bối cảnh/địa điểm cụ thể",
      "visual_action": "Hành động chính đang diễn ra",
      "mood": "Không khí/cảm xúc chung của cảnh",
      "characters_visible": ["Mô tả ngắn từng nhân vật thấy trong ảnh"]
    },
    "text_blocks": [
      {
        "raw": "Text gốc (giữ nguyên ngôn ngữ gốc)",
        "content": "Bản dịch tiếng Việt tự nhiên",
        "type": "narration|dialogue|thought|system|sfx",
        "speaker": "Mô tả người nói (dialogue/thought), rỗng nếu không",
        "emotion_cue": "Gợi ý cảm xúc/giọng: tức giận, lo lắng, lạnh lùng...",
        "importance": "high|medium|low"
      }
    ],
    "focus_point": "Điểm nhấn quan trọng nhất",
    "visual_only_action": "Hành động chỉ thấy qua hình, không có text (rỗng nếu không có)"
  }
}
```

### Kèm theo:
- **Image**: Ảnh frame cần phân tích
- **Temperature**: 0.2 (lần 1), 0.05 (retry)
- **Max tokens**: 2500

---

## 2. Batch Narration Writer (Viết narration hàng loạt)

### System Prompt:
```
Bạn là AI writer chuyên viết narration cho video truyện tranh/manhwa. 
Nhiệm vụ: Viết narration cho NHIỀU frames cùng lúc, đảm bảo nhất quán và mượt mà.

QUY TẮC QUAN TRỌNG:
1. CHARACTER NAMING: Dùng đúng cách gọi đã khóa trong character_reference_lock. 
   Không dùng forbidden_refs. Nhất quán xuyên suốt.
2. COHERENCE: Frame sau nối mượt với frame trước. 
   Nếu is_scene_start=true thì thêm transition cue như 'Lúc này...', 'Cùng lúc đó...'.
3. TEXT COVERAGE: Bắt buộc giữ nguyên văn text từ text_blocks (dialogue, thought). 
   Không được bỏ sót hoặc thay đổi. Kể đủ hành động và chi tiết quan trọng để câu chuyện liền mạch.
4. PROPER NAMES: Tên tiếng Anh/Latin giữ nguyên. Tên CJK chuyển Hán Việt sát nhất.

OUTPUT: Trả JSON array với đúng số lượng frames. 
Mỗi frame phải có frame_index, narration_text, chapter_line, episodic_fact.
```

### User Payload:
```json
{
  "task": "Viết narration cho 25 frames",
  "story_name": "Tên truyện",
  "story_context": "Bối cảnh tổng quan của truyện",
  "chapter_rag_context": [
    {
      "content": "Nội dung RAG document 1",
      "type": "narration|chapter_line|episodic_fact"
    }
  ],
  "character_reference_lock": {
    "char_1": {
      "first_reference": "Cách gọi đầu tiên",
      "short_reference": "Cách gọi ngắn",
      "forbidden_refs": ["Cách gọi không được dùng"]
    }
  },
  "frames": [
    {
      "frame_index": 0,
      "visual_summary": "Mô tả cảnh",
      "text_blocks": [
        {
          "raw": "Text gốc",
          "translated": "Text đã dịch",
          "role": "dialogue|thought|narration"
        }
      ],
      "is_scene_start": false,
      "scene_setting": "Bối cảnh cảnh này"
    }
  ],
  "quality_rules": {
    "character_naming": "Dùng đúng first_reference hoặc short_reference từ lock. Không dùng forbidden_refs.",
    "coherence": "Frame sau nối mượt với frame trước. Scene start cần transition cue.",
    "text_coverage": "Giữ nguyên văn text từ text_blocks. Không bỏ sót."
  },
  "output_schema": {
    "frames": [
      {
        "frame_index": "int - frame index",
        "narration_text": "str - câu narration cuối cùng",
        "chapter_line": "str - câu để nối chapter",
        "episodic_fact": "str - fact ngắn để lưu RAG",
        "selected_text_extracts": ["list - text blocks đã dùng"]
      }
    ]
  }
}
```

### Kèm theo:
- **Temperature**: 0.3 (lần 1), 0.15 (retry)
- **Max tokens**: batch_size * 100 (VD: 25 frames = 2500 tokens)
- **Allow fallback**: true

---

## Luồng xử lý hiện tại:

1. **Vision Phase**: 
   - Gửi từng frame (hoặc chunk nhiều frames) với ảnh
   - Nhận về: scene_context + text_blocks đã phân loại
   - Lưu vào frame data

2. **RAG Phase** (hiện đang disabled):
   - Lấy context từ các frame trước
   - Build chapter_rag_context

3. **Writer Phase**:
   - Gom nhiều frames thành batch (25/50/75/100)
   - Gửi tất cả frames trong batch cùng lúc
   - Nhận về narration_text cho từng frame

---

## Cài đặt hiện tại:

- **Vision chunk size**: 3/5/10 ảnh (có thể chọn qua dropdown)
- **Writer batch size**: 25/50/75/100 frames (có thể chọn qua dropdown)
- **RAG**: Hiện đang disabled (chapter_rag = [])
- **TTS Guard**: Chưa tích hợp vào writer prompt
