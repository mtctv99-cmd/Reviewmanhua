# Báo cáo thử nghiệm Narration Text V2

Ngày: 2026-07-01  
Phạm vi: chỉ tạo text thử nghiệm từ project mẫu, không sửa code app.

## 1. Mục tiêu

Tạo một hướng sinh text mới cho pipeline `text -> TTS -> video -> YouTube`, tập trung vào phần narration/text.

Mục tiêu chính:

- Giữ chất lượng kể chuyện kiểu recap YouTube.
- Giảm lỗi bịa tình tiết.
- Giảm lỗi gọi sai tên.
- Chặn lỗi sửa sai OCR, đặc biệt là số tiền, tên riêng, thoại trong ngoặc kép.
- Tách rõ phần AI được phép sáng tác và phần AI không được đụng.

## 2. Vấn đề hiện tại quan sát được

Project mẫu: `C:\Users\MaiThanhChu\Downloads\test4.mk`

Khi chạy bằng pipeline hiện tại của app, text có nhịp kể khá tốt nhưng còn các lỗi nguy hiểm:

- Frame 11: OCR có `50 tỷ kim tệ`, text sinh ra thành `5 tỷ tiền vàng`.
- Frame 15: OCR có `"Đùa kiểu gì thế?!"`, text sinh ra thành `"Đùa cái gì thế?!"`.
- Một số tên/hội bị normalize theo context hoặc Story Brain, có thể đúng hoặc sai tùy dữ liệu gốc: `Giang Thái Hằng`, `Khương Thái Hằng`, `Grisu`, `Grid`, `Griffin`.
- Reviewer/batch rewrite làm câu mượt hơn nhưng cũng có nguy cơ đổi quote/số/ý OCR.
- Progress khi chạy pipeline hiện tại đứng `0%` lâu vì app chỉ cập nhật sau khi batch review persist, không phản ánh từng frame vision đã xong.

## 3. Nguyên tắc thiết kế V2

V2 không để AI “viết lại truyện”. V2 xem AI là người dẫn chuyện trung thành với OCR.

### 3.1. Ba lớp dữ liệu

1. `OCR_LOCK_VI`
   - Nguồn sự thật cao nhất.
   - Dùng cho thoại, lời dẫn, tên riêng, số tiền, vật phẩm, địa danh.
   - Không được tự sửa nếu chưa có bước sửa OCR riêng.

2. `Visual Evidence`
   - Mô tả hình ảnh/visual_event đã có trong project.
   - Dùng để nối câu, thêm cảm giác, mô tả hành động.
   - Không được mâu thuẫn với OCR.

3. `Narration Prose`
   - Phần AI được phép viết.
   - Có nhiệm vụ nối mạch, làm câu nghe tự nhiên cho TTS, tạo nhịp YouTube.
   - Không được đổi quote hoặc số liệu trong OCR.

### 3.2. Luật khóa OCR

- Thoại nằm trong dấu ngoặc kép phải giữ nguyên từng chữ nếu đưa vào text.
- Số tiền, đơn vị, tên riêng, danh xưng không được đổi.
- `[Lời dẫn]` được bỏ tag và làm câu mượt hơn, nhưng không đổi ý chính.
- `[Âm thanh]` không đọc tag thô, chỉ chuyển thành cảm giác nếu cần.
- Nếu OCR mâu thuẫn với context cũ, ưu tiên OCR và ghi `issue` để người dùng biết.

### 3.3. Luật chống bịa

- Không thêm sự kiện ngoài OCR/visual_event/context gần.
- Không tự đặt tên nếu OCR/context không đủ chắc.
- Không tự đổi tổ chức/hội nếu OCR đang ghi khác.
- Không thêm lore dài để câu nghe “ngầu” hơn.

## 4. Cách thử nghiệm đã làm

Không sửa code app.

Đã tạo script tạm ngoài repo để:

1. Đọc `C:\Users\MaiThanhChu\Downloads\test4.mk`.
2. Lấy mỗi frame gồm:
   - đường dẫn ảnh,
   - OCR từ cột `row[3]`,
   - text cũ từ `row[2]` chỉ để tham khảo,
   - `visual_event` từ `settings.pipeline.frames`.
3. Gửi 18 frame vào AI bằng prompt V2.
4. Xuất output mới, không ghi đè project gốc.

File output:

- `C:\Users\MaiThanhChu\Downloads\test4.codex-text-v2.txt`
- `C:\Users\MaiThanhChu\Downloads\test4.codex-text-v2.json`
- `C:\Users\MaiThanhChu\Downloads\test4.codex-text-v2.mk`

## 5. Prompt V2 đã dùng

```text
Bạn là biên kịch lời dẫn YouTube recap manhwa tiếng Việt.
Mục tiêu: viết text TTS tự nhiên, cuốn, trung thành tuyệt đối với OCR và bằng chứng trong project.

LUẬT CỨNG:
1. OCR_LOCK_VI là nguồn sự thật. Không được đổi số, tiền tệ, tên riêng, danh xưng, nội dung thoại.
2. Mọi câu nằm trong dấu ngoặc kép từ OCR_LOCK_VI phải giữ nguyên từng chữ khi đưa vào narration_text.
3. Không sửa 50 tỷ thành 5 tỷ, không đổi kim tệ thành tiền vàng, không đổi "Đùa kiểu gì thế?!" thành câu khác.
4. Với [Lời dẫn], được bỏ tag và làm câu mượt hơn, nhưng không đổi ý chính.
5. Với [Âm thanh], chỉ dùng nếu tăng cảm giác; không đọc tag thô.
6. Nếu OCR có tên khác với ngữ cảnh cũ, ưu tiên tên đã ổn định trong các frame liền trước, nhưng ghi chú issue.
7. Không bịa sự kiện ngoài visual_event/OCR/context. Không thêm lore mới.
8. Text mỗi frame 1-2 câu, đủ TTS, nhịp YouTube, không dài lan man.
9. Tạo mạch liên tục như một đoạn truyện; tránh lặp opener.
10. Trả JSON hợp lệ, không markdown.

STYLE:
- Giọng kể drama, gọn, có lực.
- Ưu tiên câu nghe hay khi đọc TTS.
- Thoại đặt inline sau dấu hai chấm nếu hợp nhịp.
- Không dùng marker [Lời dẫn], [Âm thanh].
```

## 6. Kết quả đáng chú ý

### 6.1. Frame 11

OCR:

```text
"Tất cả xông lên!"
"Sống phải thấy người, chết phải thấy xác! Bắt được hắn là có thể lấy được 50 tỷ kim tệ!!"
```

Text pipeline hiện tại từng sinh:

```text
... "Tất cả xông lên! Sống phải thấy người, chết phải thấy xác! Bắt được hắn là có thể nhận được 5 tỷ tiền vàng!!"
```

Text V2:

```text
Lòng tham lập tức nuốt sạch lý trí, đám lính gào lên: "Tất cả xông lên!" "Sống phải thấy người, chết phải thấy xác! Bắt được hắn là có thể lấy được 50 tỷ kim tệ!!"
```

Đánh giá:

- V2 giữ đúng `50 tỷ kim tệ`.
- V2 giữ nguyên quote.
- Câu vẫn có thể mượt hơn bằng pass làm nhịp, nhưng không làm mất dữ liệu.

### 6.2. Frame 15

OCR:

```text
[Âm thanh] !!
"Đùa kiểu gì thế?!"
```

Text V2:

```text
Đám lính chết đứng, mồ hôi túa ra khi Cốt Long hiện hình trước mắt. Chúng chỉ còn biết kinh hãi thốt lên: "Đùa kiểu gì thế?!"
```

Đánh giá:

- V2 giữ đúng quote.
- Câu nghe ổn cho TTS.
- `[Âm thanh] !!` không bị đọc thô.

### 6.3. Frame 4 và 6

V2 ưu tiên OCR nên dùng `Giang Thái Hằng`, `Grisu`, `Grid`.

Đánh giá:

- Đây là điểm cần quyết định sản phẩm.
- Nếu Story Bible đã xác nhận tên đúng là `Khương Thái Hằng` và hội đúng là `Griffin`, cần có lớp `approved glossary` để sửa OCR có kiểm soát.
- Nếu không có glossary, giữ OCR là an toàn hơn để tránh AI tự sửa sai.

## 7. Đánh giá chất lượng V2

Điểm mạnh:

- Chặn tốt lỗi đổi số tiền.
- Chặn tốt lỗi đổi thoại.
- Ít bịa hơn pipeline hiện tại.
- Có `issues` khi OCR/context lệch nhau.
- Phù hợp hướng sản xuất TTS/video vì text gọn, không marker thô.

Điểm yếu:

- Một số câu chưa thật mượt, ví dụ frame 0: `đưa hắn đã trở thành...`.
- Nếu OCR dịch tên sai, V2 sẽ giữ sai theo OCR.
- Gọi 18 frame một lần dễ làm AI bị áp lực context; với project dài nên chia batch nhỏ.
- Chưa có kiểm tra tự động sau sinh text.

## 8. Đề xuất pipeline chuẩn tiếp theo

Không nên đưa V2 thẳng vào app ngay. Nên làm 2-pass có kiểm chứng.

### Pass 1: Locked Writer

Input:

- OCR_LOCK_VI
- visual_event
- context 3-5 frame trước
- approved glossary nếu có

Output:

- narration_text
- used_locked_quotes
- changed_terms
- issues

Luật:

- Quote giữ nguyên.
- Số/tên/đơn vị giữ nguyên hoặc chỉ sửa theo glossary đã duyệt.
- Nếu lệch OCR/context, ghi issue.

### Pass 2: Safety Polish

Input:

- output pass 1
- OCR_LOCK_VI

Nhiệm vụ:

- Chỉ làm mượt phần ngoài quote.
- Không đổi quote.
- Không đổi số/tên/đơn vị.
- Nếu muốn sửa quote, phải từ chối và ghi issue.

### Post-check tự động

Sau AI, chạy kiểm tra deterministic:

- Mọi quote trong OCR phải còn trong text nếu đã được dùng.
- Mọi số trong OCR không được biến mất hoặc đổi giá trị.
- Các cụm tiền tệ như `50 tỷ kim tệ` phải giữ nguyên.
- Không còn marker `[Lời dẫn]`, `[Âm thanh]` trong text cuối.

Nếu fail:

- Không ghi vào project.
- Trả frame cần review.
- Có thể retry với prompt ngắn chỉ sửa lỗi đó.

## 9. Quyết định tạm thời

Nên dùng V2 làm nền mới cho sinh text, nhưng cần thêm lớp glossary trước khi thay pipeline hiện tại.

Lý do:

- User đang rất ưng chất lượng cảm xúc hiện tại.
- V2 an toàn hơn về dữ liệu nhưng đôi chỗ bớt bay.
- Cách tốt nhất là giữ “chất recap” hiện tại, thêm khóa OCR/quote/số bằng rule và post-check.

## 10. Bước tiếp theo đề xuất

1. Tạo bộ test text từ `test4.mk` gồm frame 0, 4, 6, 11, 15.
2. Viết `approved glossary` cho truyện này:
   - tên nhân vật chính chuẩn,
   - tên hội/công hội chuẩn,
   - cách chuẩn hóa tiền tệ nếu cần.
3. Chạy lại V2 batch nhỏ 5 frame/lần để mượt hơn.
4. So sánh 3 bản:
   - text cũ user thích,
   - pipeline hiện tại,
   - V2 locked OCR.
5. Sau khi chọn, mới sửa code app tối thiểu.
