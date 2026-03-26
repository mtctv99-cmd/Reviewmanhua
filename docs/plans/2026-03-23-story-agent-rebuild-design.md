# Story Agent Rebuild Design

## Mục tiêu

Thay hoàn toàn lõi generator hiện tại bằng một agent mới, tránh tái sử dụng các lớp prompt/formatter/rule cũ đã làm output khô, lặp và thiếu linh hoạt.

Mục tiêu chất lượng:

- Output cuối luôn là tiếng Việt.
- Phần kể/tả/review tối đa 2 câu.
- Nếu có text truyện thật thì thêm phần text đã dịch sang tiếng Việt.
- Loại bỏ logo, watermark, quảng cáo, chữ trang trí và SFX không cần thiết.
- Dùng story context thật để giữ mạch truyện, nhưng không lưu raw caption làm memory chính.

Mục tiêu tốc độ:

- Tận dụng model nhanh cho bước phân tích cơ học.
- Chỉ dùng model mạnh ở bước ra quyết định và viết narration cuối.
- Cho phép preset tốc độ/chất lượng và mapping model chi tiết trong AI Settings.

## Những gì bị loại bỏ khỏi đường chạy chính

- Runtime agent cũ trong flow generator.
- Summary formatter cũ.
- Rewrite for TTS kiểu rule-based cũ.
- Cơ chế ép từ nối như "Ngay sau đó".
- Rolling summary kiểu nối caption cuối.
- Lưu raw caption làm episodic memory chính.

Các thành phần này có thể còn tồn tại tạm trong repo trong lúc refactor, nhưng sẽ không còn được `run-frame` hay `run-batch` gọi tới.

## Kiến trúc mới

### 1. Vision Facts

Input:

- Ảnh hiện tại
- Context ngắn hạn của frame/chapter

Output:

- Nhân vật đang hiện diện
- Hành động chính
- Bối cảnh
- Cảm xúc/tone
- Fact quan sát được
- Mức chắc chắn

Nguyên tắc:

- Không viết caption cuối.
- Không ghép text truyện vào narration.
- Chỉ trả dữ kiện quan sát được.

### 2. Story Text Filter + Translate

Input:

- OCR blocks hoặc text blocks lấy từ vision

Output:

- Danh sách block đã phân loại:
  - speech
  - narration
  - sfx
  - logo
  - watermark
  - ad
  - decorative
- Text truyện thật đã dịch sang tiếng Việt

Nguyên tắc:

- Trung: dịch sang Việt thiên Hán-Việt.
- Anh/Hàn/Nhật: dịch sang Việt tự nhiên.
- Output cuối không được giữ ngoại ngữ.
- Không cho logo/quảng cáo/chữ trang trí đi tiếp.

### 3. Hybrid Memory Engine

Gồm 3 lớp nhớ:

- Story Bible
  - facts cố định của bộ truyện
  - nhân vật, phe phái, cách xưng hô, luật thế giới
  - structured store, không embedding
- Working State
  - trạng thái chapter hiện tại
  - nhân vật active, xung đột, cảm xúc, scene gần nhất, open loops
  - structured store, không embedding
- Episodic Memory
  - facts đã xử lý từ các frame/chapter trước
  - exact search + embedding retrieval

Episodic memory chỉ lưu facts sạch, không lưu raw caption cuối làm nguồn nhớ chính.

### 4. Narrator Writer

Input:

- Vision facts
- Text truyện đã lọc và dịch
- Working state
- Story bible
- Episodic retrieval

Output:

- Phần kể/tả/review tối đa 2 câu
- Phần text truyện đã dịch nếu thật sự có
- Kết quả cuối cùng chỉ bằng tiếng Việt

Vai trò:

- Chọn điều đáng kể nhất của frame
- Quyết định có cần nêu text truyện hay không
- Viết narration gọn, có nhịp, không mô tả khô

### 5. State Update

Sau mỗi frame:

- cập nhật working state
- lưu episodic facts
- cập nhật chapter script line

Sau batch:

- ghép chapter script liền mạch

## Chiến lược model

### Fast path

- Vision facts: model nhanh
- Text filter + translate: model nhanh
- Memory normalization: model nhanh
- Narrator writer: model nhanh

### Balanced path

- Vision facts: model nhanh
- Text filter + translate: model nhanh
- Narrator writer: model mạnh
- Chapter writer: model mạnh

### Best Quality path

- Vision facts: model mạnh hoặc model vision mạnh
- Text filter + translate: model mạnh
- Narrator writer: model mạnh
- Chapter writer: model mạnh

## AI Settings mới

### Cấu trúc

- Provider name
- Base URL
- API key
- Mode preset:
  - Fast
  - Balanced
  - Best Quality
- Auto fallback
- Advanced mapping:
  - vision_facts
  - text_filter_translate
  - narrator
  - chapter_writer
  - embedding

### Nguyên tắc vận hành

- Preset là cấu hình mặc định.
- Nếu bật Advanced thì user có thể override từng tool.
- Nếu bật fallback, tool có thể hạ xuống model phụ khi model chính lỗi.

## Flow `run-frame`

1. Đọc frame hiện tại.
2. Lấy working state và story bible.
3. Chạy vision facts.
4. Chạy text filter + translate.
5. Retrieve episodic memory bằng exact search + embedding.
6. Chạy narrator writer.
7. Ghi output vào text của frame.
8. Cập nhật working state và episodic memory.
9. Cập nhật chapter line.

## Flow `run-batch`

1. Duyệt tuần tự frame từ trên xuống dưới.
2. Mỗi frame dùng state mới nhất của frame trước.
3. Sau mỗi frame ghi kết quả ngay vào project.
4. Kết thúc batch thì ghép chapter script.

## Kiểm thử

- Test frame có text Trung.
- Test frame có text Anh/Hàn.
- Test frame không có text.
- Test frame có logo/SFX/chữ trang trí.
- Test batch nhiều frame để xem mạch có liền.
- Test đổi preset Fast/Balanced/Best Quality.
- Test fallback khi model chính lỗi.

## Kế hoạch refactor

1. Đổi schema AI settings sang preset + advanced mapping + fallback.
2. Viết runtime agent mới thay cho runtime cũ trong đường chạy chính.
3. Đổi `PipelineService` sang wiring mới.
4. Cập nhật UI modal AI Settings.
5. Dọn trạng thái/memory cũ không còn dùng.
