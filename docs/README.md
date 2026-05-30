# MK Studio documentation

> Historical note: thư mục `docs/` lưu hướng dẫn hiện tại, changelog, và các phân tích/kế hoạch theo từng giai đoạn. Khi một doc mâu thuẫn với code hiện tại, **code hiện tại thắng**.

## Nên đọc gì trước?

### Current truth (ưu tiên)

1. [`current-logic-build.md`](current-logic-build.md) — logic batch/story-agent/TTS/render và cách build Windows portable.
2. [`changes.md`](changes.md) — changelog lịch sử đáng tin cậy nhất khi cần lần lại quá trình đổi logic/feature.
3. [`codex-node-env-fix.md`](codex-node-env-fix.md) — sửa môi trường Codex/Node/npm trên shell Windows.
4. Code hiện tại trong `app_backend/` và `app_desktop/`, cùng `CLAUDE.md` ở repo root.

### Spec chi tiết đang dùng

- [`plans/2026-05-27-final-text-narration-flow-spec.md`](plans/2026-05-27-final-text-narration-flow-spec.md) — OCR route, mạch frame, Character Resolver, Critic/Repair, style polish cho luồng sinh text cuối.

## Thư mục con

- `docs/plans/` — design/refactor notes theo mốc thời gian. Dùng làm ngữ cảnh lịch sử trừ khi nói rõ là spec hiện hành.
- `docs/analysis/` — assessment/report/kế hoạch 1-lần (UI upgrade, TTS text requirements, run-flow summary, mockup, spec.docx). Tham khảo lịch sử, không phải spec hiện tại.
- `docs/superpowers/` — plans/specs phụ trợ.

## Quy ước khi đọc tài liệu cũ

- Nếu doc nói về `generator`, `vision facts`, `hybrid pipeline`, `review agent`, hoặc flow nhiều pass cũ, hãy hiểu đó là context lịch sử trừ khi code hiện tại còn dùng rõ ràng.
- Nếu cần hành vi thực tế của app, kiểm tra API/backend/frontend hiện tại thay vì suy ra từ báo cáo cũ.

## Ghi chú bảo trì

- Khi thêm doc mới, nói rõ đó là **current guidance** hay **historical note**.
- Không viết lại lịch sử các assessment cũ; thay vào đó thêm note hoặc tạo doc mới phản ánh trạng thái hiện tại.
