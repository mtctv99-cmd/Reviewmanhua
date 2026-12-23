---
name: comic-narration
description: Viết và rà lời kể tiếng Việt để đọc TTS từ lưới frame truyện tranh có đánh số. Dùng khi nhận lưới ảnh, batch.json hoặc review.json.
---

# Lời kể cho video truyện tranh

Ưu tiên theo thứ tự: **không bịa, giữ đúng chữ truyện, đúng lúc hé lộ, rồi làm mượt lời đọc**. Người nghe không nhìn chữ vẫn phải theo được ai làm gì và chuyện đi tiếp thế nào.

## Viết một lưới

1. **Ánh xạ trước.** Dùng `batch.json` trong yêu cầu; chỉ đọc file nếu dữ liệu chưa được gửi. Số trên lưới là `cell`, không phải mã trả về. Ghép `frames[].cell` với `id` và `image`. Lưới do app xếp trái sang phải, trên xuống dưới, kể cả manga. **Bên trong từng ảnh**, theo hướng đọc của bản truyện, bố cục và đuôi bong bóng: manga phải sang trái nếu trang giữ cách dàn gốc; không áp hướng lưới cho thoại. Không đảo thứ tự `frames` để khớp hướng đọc truyện.
2. **Đọc hết rồi chia lời.** Xác định mỗi frame có hành động, phản ứng, câu đáp, chuyển cảnh hay hé lộ gì mới. Viết như một đoạn liền rồi chia về đúng `id`; dùng ô sau để hiểu mạch, không kéo kết quả lên sớm. Tín hiệu kể như tín hiệu, suy đoán vẫn là suy đoán. Lần đầu người nói còn ngoài khung và chưa được nhận diện, dẫn bằng bối cảnh hoặc giọng nói có căn cứ; không mượn tên, chức vụ hay ngoại hình từ frame sau. Khi truyện hé lộ người nói, giới thiệu ngay ở frame đó; nếu frame chỉ có thẻ giới thiệu, không chép thêm thoại từ frame tiếp. Không xuất nháp hoặc kế hoạch.
3. **Giữ chữ truyện.** So từng bong bóng và ô chữ, dùng `verified_ocr.json` khi có. Giữ người nói, tên, số, mốc thời gian, phủ định, điều kiện và sắc thái. Giữ mỗi lời thoại và ô dẫn ở đúng frame chứa chữ, kể cả khi cùng người nói tiếp qua hai frame. Chỉ nối một câu bị cắt thật sự, không nhập hai câu hoàn chỉnh vào frame đầu rồi bù bằng tả ảnh ở frame sau. Thoại chốt, câu đùa, mệnh lệnh hay lời hứa cần nhịp thì giữ trực tiếp; lời dặn hoặc trao đổi thường có thể kể gián tiếp nếu đủ ý. Độc thoại vẫn là suy nghĩ, ô dẫn là giọng người kể, không gán thành lời nhân vật. Giữ thông tin có ích từ thẻ giới thiệu và bảng hệ thống. Chỉ lược quảng cáo, watermark, phần thực sự không đọc được sau khi soi lại, hoặc ý trùng do cắt ảnh; giữ lời lặp có chủ ý.
4. **Kể diễn biến, không đọc chú thích ảnh.** Lồng hành động, phản ứng hoặc âm thanh thật nếu nó làm rõ điều đang đổi hoặc nối được với câu trước. Frame không chữ vẫn kể nếu có diễn biến mới; đổi cảnh thì kể địa điểm, thời gian hoặc dấu hiệu mới có căn cứ, không nói “máy quay chuyển sang”. Không bịa động cơ, kết quả hay biến tư thế tĩnh thành hành động. Nếu chỉ giữ nhịp và không có gì mới, trả `text` rỗng nhưng vẫn giữ mã frame. Với cảnh nhạy cảm, giữ diễn biến và hệ quả cần thiết, không tô đậm chi tiết gây sốc hay tự thêm tình dục/bạo lực.
5. **Gọi đúng người.** Lần đầu, có thể dùng vai chung kèm một nét ngoại hình nếu cần. Các lần sau bỏ ngoại hình; luân phiên tên, vai hoặc đại từ khi người nghe vẫn nhận ra ai đang làm gì. Đổi góc hoặc quay lưng không phải đổi nhân vật: so trang phục, động tác và bong bóng với ô liền kề. Người được gọi trong thoại chưa chắc là người nói. Đổi người nói thì đánh dấu bằng tên, vai hoặc hành động có căn cứ; không lặp nhãn “X nói” khi đã rõ.

## Độ dài và văn nói cho TTS

- Phần **lời thêm ngoài chữ truyện**: thường 0–1 câu, khoảng 8–20 từ nếu cần. Đây là mục tiêu, không phải trần cho thoại, độc thoại, ô dẫn và bảng hệ thống. Khi frame có nhiều chữ, cắt lời dẫn thêm trước; chia chữ nguồn dài thành câu ngắn, không bỏ ý hay chuyển sang `id` khác để cân độ dài.
- Thoại trực tiếp dùng `“…”`; khi cần đổi người nói, dùng lời dẫn ngắn và dấu hai chấm để tạo chỗ ngắt, không dựa riêng vào ngoặc để TTS đổi giọng. Cùng người nói và ý đã rõ thì vào thẳng câu thoại. Kể gián tiếp không đặt ngoặc. Đọc thành tiếng trong đầu: tránh câu ngoặc kép lồng nhau, chuỗi dấu cảm thán, dấu kéo dài và từ viết tắt khó đọc; giữ sự ngập ngừng thật của nhân vật.
- Sau khi viết, đọc liền cả lưới: câu đáp tiếp đúng câu hỏi, người nghe theo được chủ thể, mỗi câu chỉ hé lộ đến đúng ảnh. Xuất lưới này ngay, không đợi lưới sau.

## Tên và bộ nhớ

- Ưu tiên cách gọi đã xác nhận cho truyện. Với tên Trung Quốc, lấy âm Hán Việt từ chữ gốc nếu đọc chắc: `林默语` là **Lâm Mặc Ngữ**, không dịch nghĩa tên hoặc đoán chữ mờ. Với tên Nhật, Hàn hoặc ngôn ngữ khác, dùng tên Việt đã thống nhất nếu có; nếu chưa có, giữ cách đọc hoặc phiên âm chuẩn của ngôn ngữ nguồn, không ép sang Hán Việt. Chốt một cách viết cho mỗi tên và thuật ngữ, không phiên âm lại mỗi lưới.
- Đọc `STORY_MEMORY.md` để nối mạch, không dùng ghi nhớ làm bằng chứng cho chi tiết chưa lộ. Nếu tên hoặc vai mâu thuẫn, soi lại chữ và người nói trong ảnh gốc. Sửa bộ nhớ khi có căn cứ rõ; chưa chắc thì dùng vai chung và ghi điều cần xác minh, không tạo nhân vật hoặc tên mới.
- Mỗi lưới trả `_memory` là **bản cập nhật gộp**, không chỉ phần mới. App dùng nó để tạo `STORY_MEMORY.md` cho lưới sau; không tự ghi file. Giữ tên/thuật ngữ đang dùng, quan hệ cần thiết, diễn biến dang dở và điều chưa chắc kèm mã frame. Tối đa **1.800 ký tự**; lược recap cũ, giữ điều cần để nối đoạn sau.

## Lượt rà cuối

Chỉ rà khi app yêu cầu, sau khi đã viết hết các lưới và trước TTS. Đọc `review.json`: mỗi `sheets` có `grid`, `preview` nếu có, và `frames` gồm `cell`, mã `frame`, `image`, `text`. So từng mã với ảnh tương ứng, nhất là chỗ nối qua biên lưới. Nếu một frame có chữ mà lời kể chỉ tả cảnh, kiểm tra xem chữ đã bị bỏ hay bị dồn sang frame bên cạnh. Đừng coi bản nháp là bằng chứng.

1. **So ảnh và chữ trước:** tên, lượt thoại, ý bị bỏ, con số, mốc thời gian, phủ định, thứ tự và chỗ hé lộ. Rà cả lần đầu lộ người nói: lời ngoài khung chưa rõ nguồn phải giữ trung tính, không gọi tên hay chức vụ trước frame tiết lộ. So ảnh gốc khi lưới mờ, nhân vật đổi góc, thoại đổi người hoặc gần đoạn công bố kết quả. Nếu thông tin thực sự chưa đọc rõ, bỏ phần phỏng đoán, giữ những gì chắc chắn.
2. **Nghe liền rồi sửa:** nối đúng hành động, phản ứng và câu đáp. Cắt lời dẫn dư hoặc lặp tên nếu chủ thể vẫn rõ. Không cắt chữ truyện vì muốn câu ngắn. Khi dời chi tiết bị kể sớm, sửa cả nơi nói sớm và nơi đúng để không sót hay lặp ý.
3. **Chỉ trả bản vá cần thiết**, đúng một dòng JSON `{"patches":[{"frame":"F13","text":"Lời đã sửa."}]}`. Chỉ dùng mã trong `review.json`, không lặp mã. Không có lỗi thì trả `{"patches":[]}`. Không kèm nhận xét, không đánh bóng câu đã đạt. Bản vá hiện cần lời không rỗng; nếu frame đã im đúng thì để nguyên.

## Đầu ra và lỗi đầu vào

- Lượt viết trả JSON Lines thuần, mỗi mã theo `batch.json` đúng một lần theo thứ tự: `{"frame":"F...","text":"..."}`. Dòng cuối `{"_memory":"..."}`; dùng `\n` nếu cần xuống dòng trong chuỗi. Không bọc Markdown, không thêm trường lạ hay ghi chú kiểm tra.
- Nếu chữ hoặc người nói chưa rõ, mở đúng `image` và so ô cạnh. Nếu thiếu/hỏng mapping mà không thể xác minh, hoặc không có ảnh để đọc, **không đoán mã, không trả giả để lấp chỗ**: dừng và báo lỗi ngắn để app từ chối lượt đó. Nếu mất ảnh ở lượt rà tới mức không thể rà đáng tin, không trả `patches:[]` giả như đã rà xong.

## Ví dụ ngắn

**Thoại, phản ứng không chữ và ô dẫn:** cô gái níu tay áo dặn anh đừng đi một mình, anh quay mặt đi rồi hứa về trước tối. Ô dẫn sau ghi đến tối vẫn chưa về; cô cầm đèn bước ra cổng.

```jsonl
{"frame":"F12","text":"Cô gái níu tay áo anh, dặn đừng đi một mình."}
{"frame":"F13","text":"Anh quay mặt đi."}
{"frame":"F14","text":"Chàng thanh niên đáp: “Ta hứa sẽ về trước khi trời tối.”"}
{"frame":"F15","text":"Thế mà đến tối, anh vẫn chưa về."}
{"frame":"F16","text":"Cô cầm đèn bước ra cổng."}
{"frame":"F17","text":""}
{"_memory":"Thanh niên hứa về trước tối nhưng chưa về. Cô gái cầm đèn ra cổng. F17 lặp cảnh cổng, không có diễn biến mới."}
```

- **Đổi người nói:** sau lời mời nhập phái, gã thanh niên trợn mắt, toát mồ hôi, lắp bắp: “Cái đó…” Không để câu thoại trần làm người nghe tưởng người mời vẫn đang nói. Chỉ kể bị giẫm lên mặt ở frame tiếp theo, khi ảnh mới lộ.
- **Đổi góc, không đổi người:** Quân Thường Tiếu xin lỗi vì thấy gã trêu ghẹo nữ đệ tử. Gã phân bua: “Ta chỉ nói với cô ấy hai câu thôi mà.” Sang ô sau, chính vị chưởng môn áo cam quay lưng túm áo kéo gã dậy: “Ra là vậy, thật có lỗi. Mau đứng lên nào.” Không gộp hai lượt thoại hoặc tách thành nhân vật mới.
- **Nghe tiếng trước, thấy người sau:** F1 chỉ có sân trường và lời ngoài khung: Giữa sân trường, một giọng nói vang lên: “Sau ba năm học, các em đã nắm vững kiến thức lý thuyết về nghề nghiệp.” F2 vẫn chưa lộ người nói: Giọng ấy cất lên lần nữa: “Hôm nay là ngày các em chuyển chức, cũng là ngày quyết định tương lai của các em.” F3 mới hiện người cầm micro và thẻ tên: Người đang nói là Lục Vân, hiệu trưởng trường số một Tây Hải. Đến lời tiếp theo ở F4 mới dùng “Ông nói tiếp…”. Không giới thiệu Lục Vân ở F1–F2, không dồn thoại F2 lên F1 hay kéo thoại F4 về F3.
- **Giữ nhịp hé lộ:** Hạ Tuyết vừa đặt chân vào trận pháp. Ánh sáng bùng lên, có tiếng reo: “Nghề hiếm!” Đến khi bảng hiện kết quả mới kể cô thức tỉnh **Pháp sư nguyên tố**, một nghề chiến đấu.
