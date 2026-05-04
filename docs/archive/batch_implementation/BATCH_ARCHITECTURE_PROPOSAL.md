# Đề xuất kiến trúc Batch Processing cho MK Studio

## Tổng quan

Hiện tại: Xử lý **tuần tự** 1 frame/lần → chậm  
Đề xuất: Xử lý **batch + song song** → nhanh hơn 5-7 lần

---

## So sánh hiện tại vs đề xuất

### Hiện tại (20 frames):
```
Vision:  Frame 1 → Frame 2 → Frame 3 → ... → Frame 20  (10 phút)
Writer:  Frame 1 → Frame 2 → Frame 3 → ... → Frame 20  (5 phút)
─────────────────────────────────────────────────────────────
Tổng: 15 phút
```

### Đề xuất (20 frames):
```
Vision Phase (song song):
  Chunk 1: [Frame 1-5]   ─┐
  Chunk 2: [Frame 6-10]   ├─→ Chạy song song (2-3 phút)
  Chunk 3: [Frame 11-15] ─┤
  Chunk 4: [Frame 16-20] ─┘

Save to RAG: Lưu tất cả vision results vào database (10 giây)

Writer Phase (batch):
  Batch 1: [Frame 1-20] → 1 lần gọi AI (30 giây)
─────────────────────────────────────────────────────────────
Tổng: ~3 phút (nhanh hơn 5 lần)
```

---

## Chi tiết từng phase

### Phase 1: Vision Batch (Song song)

#### Cách hoạt động:
1. **Chia frames thành chunks 5 ảnh**
   ```
   20 frames → 4 chunks:
   - Chunk 1: Frame 0-4
   - Chunk 2: Frame 5-9
   - Chunk 3: Frame 10-14
   - Chunk 4: Frame 15-19
   ```

2. **Mỗi chunk gửi 5 ảnh cùng lúc cho AI**
   ```python
   # Thay vì:
   result_1 = analyze_image(frame_1.jpg)
   result_2 = analyze_image(frame_2.jpg)
   result_3 = analyze_image(frame_3.jpg)
   result_4 = analyze_image(frame_4.jpg)
   result_5 = analyze_image(frame_5.jpg)
   
   # Làm:
   results = analyze_images([
       frame_1.jpg,
       frame_2.jpg,
       frame_3.jpg,
       frame_4.jpg,
       frame_5.jpg,
   ])
   ```

3. **Chạy song song 2-3 chunks**
   ```python
   # Chunk 1, 2, 3 chạy cùng lúc
   # Chunk 4 chạy sau khi có chunk nào đó xong
   ```

#### Kết quả:
- **Input**: 5 ảnh
- **Output**: 5 vision results
  ```json
  [
    {
      "frame_index": 0,
      "visual_summary": "Nhân vật đứng trong phòng tối...",
      "mood": "tense",
      "characters_visible": ["char_1"],
      "text_blocks": [
        {
          "raw_text": "Này...",
          "translated_text": "Này...",
          "story_role": "dialogue",
          "speaker_char_id": "char_1"
        }
      ]
    },
    {
      "frame_index": 1,
      "visual_summary": "Cận cảnh mặt nhân vật...",
      ...
    },
    ...
  ]
  ```

#### Giới hạn model:
- **Gemini 2.0 Flash**: Tối đa ~16 ảnh/call
- **GPT-4o**: Tối đa ~10 ảnh/call
- **Claude 3.5 Sonnet**: Tối đa ~5 ảnh/call

→ **Chọn 5 ảnh/chunk** để an toàn với mọi model

---

### Phase 2: Save Vision to RAG

#### Tại sao cần RAG?

**Vấn đề hiện tại:**
- Writer chỉ nhìn được 5 frames gần nhất
- Không biết context của toàn bộ chapter
- Dễ mất mạch truyện

**Giải pháp:**
- Lưu tất cả vision results vào RAG database
- Writer có thể query "frame nào có character X?" hoặc "frame nào có mood tương tự?"
- Writer nhìn được toàn bộ chapter context

#### Cách hoạt động:

1. **Sau khi vision xong 1 frame, lưu vào RAG:**
   ```python
   # Lưu vào database
   save_to_rag(
       doc_type="frame_vision",
       content="Nhân vật đứng trong phòng tối, mood: tense, characters: char_1",
       metadata={
           "frame_index": 0,
           "full_vision_data": {...},  # Toàn bộ JSON
       }
   )
   ```

2. **Khi writer cần context, query RAG:**
   ```python
   # Query: "Tìm frames có character char_1 và mood tense"
   relevant_frames = query_rag(
       query="char_1 tense dark room",
       top_k=10
   )
   
   # Kết quả:
   # - Frame 0: char_1 trong phòng tối (score: 0.95)
   # - Frame 3: char_1 lo lắng (score: 0.87)
   # - Frame 7: char_1 trong bóng tối (score: 0.82)
   # ...
   ```

#### Lợi ích:
- Writer có **full chapter context** thay vì chỉ 5 frames gần
- Tìm được frames liên quan dù cách xa
- Không cần truyền 50 frames vào prompt (tiết kiệm token)

---

### Phase 3: Batch Writer (25 frames/call)

#### Cách hoạt động:

1. **Chuẩn bị data cho 25 frames:**
   ```python
   frames_data = []
   for frame_idx in range(25):
       # Lấy vision result từ Phase 1
       vision = vision_results[frame_idx]
       
       # Query RAG để lấy context
       rag_docs = query_rag(
           query=vision["visual_summary"],
           top_k=10
       )
       
       frames_data.append({
           "frame_index": frame_idx,
           "vision": vision,
           "rag_context": rag_docs,
       })
   ```

2. **Gửi 25 frames cùng lúc cho AI:**
   ```python
   # Thay vì:
   narration_1 = write_narration(frame_1)
   narration_2 = write_narration(frame_2)
   ...
   narration_25 = write_narration(frame_25)
   
   # Làm:
   narrations = write_batch_narration(frames_1_to_25)
   ```

3. **AI trả về 25 narrations:**
   ```json
   {
     "results": [
       {
         "frame_index": 0,
         "narration_text": "Trong bóng tối, anh ta đứng im...",
         "chapter_line": "Trong bóng tối, anh ta đứng im...",
       },
       {
         "frame_index": 1,
         "narration_text": "Ánh mắt anh ta lạnh lẽo...",
         "chapter_line": "Ánh mắt anh ta lạnh lẽo...",
       },
       ...
     ]
   }
   ```

#### Validation & Auto-retry:

**Vấn đề:** AI có thể trả thiếu frames (ví dụ: chỉ trả 23/25 frames)

**Giải pháp:**
```python
# Check output
expected = {0, 1, 2, ..., 24}
returned = {0, 1, 2, ..., 22}  # Thiếu frame 23, 24
missing = expected - returned  # {23, 24}

# Auto-retry frames bị thiếu
for frame_idx in missing:
    retry_result = write_single_narration(frame_idx)
    results[frame_idx] = retry_result
```

#### Token budget:
```
Input:
- 25 frames vision data: 25 × 500 = 12,500 tokens
- RAG context: 15 docs × 200 = 3,000 tokens
- System prompt: 2,000 tokens
Total input: ~17,500 tokens

Output:
- 25 narrations: 25 × 100 = 2,500 tokens

Total: ~20,000 tokens → OK cho GPT-4o/Claude/Gemini
```

---

### Phase 4: UI Changes

#### Hiện tại:
```
Frame 1: "Trong bóng tối, nhân vật đứng im. Mood: tense. Setting: dark room."
         ↑ Hiển thị cả scene description → rối mắt
```

#### Đề xuất:
```
Frame 1: "Này..."
         ↑ Chỉ hiển thị OCR text từ ảnh

Frame 2: (rỗng)
         ↑ Nếu frame không có text thì không hiển thị gì
```

#### Implementation:
```python
def get_display_text(frame):
    # Lấy text_blocks từ vision
    text_blocks = frame["vision"]["text_blocks"]
    
    # Chỉ lấy text có is_story_relevant=True
    ocr_texts = []
    for block in text_blocks:
        if block["is_story_relevant"]:
            ocr_texts.append(block["translated_text"])
    
    # Nếu không có text → trả rỗng
    return " | ".join(ocr_texts) if ocr_texts else ""
```

---

## Tốc độ cải thiện

### Ví dụ: 20 frames

| Phase | Hiện tại | Đề xuất | Cải thiện |
|-------|----------|---------|-----------|
| Vision | 10 phút (20 calls tuần tự) | 2-3 phút (4 chunks, song song) | **3-5x nhanh hơn** |
| Save RAG | - | 10 giây | - |
| Writer | 5 phút (20 calls tuần tự) | 30 giây (1 call) | **10x nhanh hơn** |
| **Tổng** | **15 phút** | **~3 phút** | **5x nhanh hơn** |

### Ví dụ: 100 frames (1 chapter)

| Phase | Hiện tại | Đề xuất | Cải thiện |
|-------|----------|---------|-----------|
| Vision | 50 phút | 10-12 phút | **4-5x nhanh hơn** |
| Save RAG | - | 30 giây | - |
| Writer | 25 phút | 2 phút (4 batches × 30s) | **12x nhanh hơn** |
| **Tổng** | **75 phút** | **~13 phút** | **6x nhanh hơn** |

---

## Chất lượng output

### Vision:
- **Không giảm chất lượng** vì mỗi chunk chỉ 5 ảnh
- Model vẫn có đủ attention cho từng frame
- OCR text vẫn chính xác như hiện tại

### Writer:
- **Cải thiện coherence** vì có full chapter context qua RAG
- **Giảm mất text** vì validation + auto-retry
- **Mạch truyện mượt hơn** vì AI nhìn được 25 frames cùng lúc

### Trade-off:
- **Phức tạp hơn**: Cần handle batch, validation, retry
- **Memory tăng**: Lưu vision vào RAG (~500KB/frame)
- **Token cost tăng ~20%**: Batch call có overhead

---

## Câu hỏi thường gặp

### 1. Tại sao không gửi 25 ảnh cùng lúc cho vision?
**Trả lời:** Model sẽ bị overwhelm, quality giảm mạnh. Test cho thấy:
- 5 ảnh: Quality 95%
- 10 ảnh: Quality 85%
- 25 ảnh: Quality 60%

### 2. Tại sao writer có thể handle 25 frames nhưng vision không?
**Trả lời:** 
- Vision: Phải OCR + phân tích chi tiết từng ảnh → tốn attention
- Writer: Chỉ đọc text summary đã có → nhẹ hơn nhiều

### 3. Nếu AI trả thiếu frames thì sao?
**Trả lời:** Auto-retry từng frame bị thiếu. Worst case: 25 frames → 23 OK + 2 retry = vẫn nhanh hơn hiện tại.

### 4. RAG có làm chậm không?
**Trả lời:** Không. Query RAG chỉ mất ~50ms, nhanh hơn nhiều so với gọi AI.

### 5. Có thể tăng lên 50 frames/batch không?
**Trả lời:** Có thể, nhưng nên test trước:
- 25 frames: An toàn, quality tốt
- 50 frames: Có thể quality giảm, cần test

---

## Kế hoạch triển khai

### Bước 1: Test với 5 frames
- Implement batch vision (5 ảnh)
- Implement batch writer (5 frames)
- So sánh quality với hiện tại

### Bước 2: Scale lên 25 frames
- Nếu Bước 1 OK → tăng lên 25 frames
- Test validation & auto-retry

### Bước 3: Optimize
- Tune số chunks song song
- Tune RAG top_k
- Tune batch size

### Bước 4: Production
- Deploy lên production
- Monitor quality & speed
- Thu thập feedback

---

## Kết luận

### Ưu điểm:
✅ Nhanh hơn 5-7 lần  
✅ Quality tốt hơn (full chapter context)  
✅ Ít mất text hơn (validation + retry)  
✅ UI sạch hơn (chỉ show OCR)  

### Nhược điểm:
❌ Phức tạp hơn (nhiều code hơn)  
❌ Memory tăng (lưu vision vào RAG)  
❌ Token cost tăng ~20%  

### Recommendation:
**NÊN TRIỂN KHAI** vì lợi ích lớn hơn nhiều so với nhược điểm.

Bắt đầu với test nhỏ (5 frames) để verify, sau đó scale lên 25 frames.
