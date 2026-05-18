# MK Studio documentation

> Historical note: thư mục `docs/` chủ yếu lưu assessment, kế hoạch, báo cáo refactor, và changelog theo từng giai đoạn. Nhiều file ở đây phản ánh **bối cảnh lịch sử tại thời điểm được viết**, không phải current truth của app.

## Nên đọc gì trước?

### Nếu cần current truth
Ưu tiên theo thứ tự này:

1. [`current-logic-build.md`](current-logic-build.md)
2. [`review-agent.md`](review-agent.md) nếu đang làm Review Agent
3. `README.md`
4. `CLAUDE.md`
5. `docs/changes.md`
5. code hiện tại trong `app_backend/` và `app_desktop/`

### Nếu cần hiểu lịch sử refactor
Đọc `docs/plans/*.md` và các entry cũ trong `docs/changes.md` như tài liệu lưu trữ lịch sử. Các assessment/report cũ đã được dọn khỏi working docs hoặc chỉ còn trong lịch sử git.

## Cách dùng thư mục này đúng ngữ cảnh

- `docs/changes.md`: changelog lịch sử; hữu ích để biết app đã đổi gì qua các giai đoạn.
- `docs/current-logic-build.md`: mô tả logic hiện tại và cách build/release đúng.
- `docs/review-agent.md`: mô tả luồng Review Agent hiện tại.
- `docs/plans/`: design/refactor notes cũ; chỉ dùng làm ngữ cảnh lịch sử, không dùng làm spec hiện tại.
- các file assessment/report cũ: chỉ dùng để hiểu quyết định trước đây, không dùng làm spec hiện tại.

## Tài liệu hiện còn hữu ích trực tiếp

### [current-logic-build.md](current-logic-build.md)
Nguồn hướng dẫn hiện tại cho logic batch/story-agent/TTS/render và build Windows portable zip.

### [review-agent.md](review-agent.md)
Nguồn hướng dẫn hiện tại cho Review Agent: prompt + ảnh, lưu segment theo frame, không còn flow nhiều phiên bản.

### [changes.md](changes.md)
Nguồn lịch sử thay đổi đáng tin cậy nhất trong `docs/` khi cần lần lại quá trình đổi logic hoặc feature.

## Quy ước khi đọc tài liệu cũ

- Nếu một doc nói về `generator`, `vision facts`, `narrator`, `chapter writer`, `crop agent`, hoặc flow nhiều pass cũ, hãy hiểu đó là context lịch sử trừ khi code hiện tại còn dùng rõ ràng.
- Nếu doc mâu thuẫn với code hiện tại, **code hiện tại thắng**.
- Nếu cần hành vi thực tế của app, kiểm tra API/backend/frontend hiện tại thay vì suy ra từ báo cáo cũ.

## Ghi chú bảo trì

- Khi thêm doc mới trong `docs/`, hãy nói rõ đó là **current guidance** hay **historical note**.
- Không nên cập nhật các assessment cũ theo kiểu viết lại lịch sử; thay vào đó thêm note hoặc tạo doc mới phản ánh trạng thái hiện tại.
