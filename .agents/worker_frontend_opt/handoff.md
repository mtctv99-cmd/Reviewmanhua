# Handoff Report

## 1. Observation
- File đích cần chỉnh sửa: `d:\MK Studio v1 - Copy\app_desktop\src\features\downloadCrop\CropModal.tsx`
- Biến trạng thái liên quan đến AI gợi ý trước đó được khai báo dưới dạng chỉ mục tĩnh (dòng 142 - 143):
  ```typescript
  const [aiExcludedIndices, setAiExcludedIndices] = useState<number[]>([]);
  const [aiReasons, setAiReasons] = useState<string[]>([]);
  ```
- Sự kiện gợi ý đoạn ảnh `handleSectionSuggested` trước đó cập nhật trực tiếp mảng chỉ mục tĩnh qua `setAiExcludedIndices` và `setAiReasons` (dòng 404 - 410):
  ```typescript
  setAiExcludedIndices((prev) => {
    if (prev.includes(detail.index)) return prev;
    return [...prev, detail.index];
  });
  setAiReasons((prev) => {
    return [...prev, detail.reason || "quảng cáo / rác"];
  });
  ```
- Lệnh build để xác minh quá trình biên dịch: `cmd /c npm run renderer:build` chạy tại `d:\MK Studio v1 - Copy\app_desktop`. Kết quả thành công:
  ```
  vite v6.4.1 building for production...
  transforming...
  ✓ 4662 modules transformed.
  rendering chunks...
  computing gzip size...
  dist/assets/index-TfXHZdts.js                            496.59 kB │ gzip: 141.57 kB
  ✓ built in 10.54s
  ```

## 2. Logic Chain
- Từ việc quan sát thấy AI exclusions và reasons lưu bằng chỉ mục tĩnh (`index`), khi người dùng thêm/bớt các đường cắt thủ công, các `sections` sẽ bị chia lại và thay đổi chỉ mục (index), dẫn đến việc ánh xạ chỉ mục tĩnh bị lệch so với dữ liệu AI thực tế (vị trí Y-range).
- Do đó, giải pháp tối ưu là lưu trữ gợi ý AI trực tiếp dưới dạng dải Y-range thực tế (`{ start: number, end: number, reason: string }[]`) trong một state mới: `aiExclusions`.
- Dựa trên `sections` động (được cập nhật mỗi khi đường cắt thay đổi) và `aiExclusions` tĩnh về mặt toạ độ Y, ta sử dụng `useMemo` để tính toán động (`derived state`) `aiExcludedIndices` và `aiReasons` bằng cách so sánh dải Y của từng section với dải Y của gợi ý AI (có dung sai sai số ±5px).
- Trong các trường hợp dọn dẹp (bắt đầu gọi AI gợi ý mới `handleSuggestCrop`, hoặc hydration resets khi không có bản nháp hoặc có bản nháp), ta gọi `setAiExclusions([])` để làm sạch gợi ý AI cũ.
- Việc biên dịch thành công qua `npm run renderer:build` xác nhận rằng các thay đổi về kiểu dữ liệu và derived states hoàn toàn hợp lệ, không gây lỗi TypeScript hay build hệ thống.

## 3. Caveats
- Giả định rằng sai số ±5px là đủ để bắt các dải toạ độ Y do AI trả về và khớp với các phân đoạn ảnh trong UI. Đây là dung sai chuẩn được sử dụng rộng rãi trong các phần khác của file.

## 4. Conclusion
- Đã thay thế thành công cơ chế quản lý AI exclusions/reasons từ chỉ mục tĩnh sang cơ chế dải tọa độ Y (Y-range) thông qua derived states (`useMemo`).
- Đảm bảo AI exclusions và reasons luôn đồng bộ chính xác với phân đoạn hiện tại ngay cả khi người dùng thực hiện cắt thủ công.

## 5. Verification Method
- **Lệnh chạy**: Chạy `npm run renderer:build` trong thư mục `app_desktop/` để đảm bảo hệ thống frontend biên dịch thành công.
- **Tập tin kiểm tra**: Kiểm tra `app_desktop/src/features/downloadCrop/CropModal.tsx` để xác nhận logic `useMemo` và việc dọn dẹp state `aiExclusions` được triển khai đúng như tài liệu yêu cầu.
