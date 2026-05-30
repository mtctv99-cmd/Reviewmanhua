# Pixel Art Theme — Cleanup & Rename Spec

**Date:** 2026-05-30
**Branch:** master
**Project:** MK Studio v1 — `app_desktop/`
**Owner:** mtctv99-cmd

## Context

Sau khi redesign UI sang phong cách pixel art, app pass build và Playwright e2e
(start screen dark/light, console errors 0). Tuy nhiên còn nợ kỹ thuật:

- Lớp `pixel-overrides.css` đặt tên kiểu “patch” không phản ánh đúng vai trò
  thực: nó là theme layer chính, không phải override tạm thời.
- `index.css` còn rule legacy (gradient mềm, `backdrop-filter: blur`,
  `border-radius` cố định) khiến `pixel-overrides.css` phải dùng nhiều
  `!important` để cưỡng chế.
- Một số keyframe và rule trong component CSS đã bị thay (Skeleton shimmer →
  pulse, Spinner → steps), nhưng phần cũ chưa được rà.
- Working tree còn rác từ session khác: spec đã xoá, docs cũ, `task.md`,
  `run.bat`, `requirements*.txt`. Không thuộc UI, nhưng cần xác nhận chủ ý
  trước khi commit.

Mục tiêu: gọn lại theme layer, giảm `!important`, đặt tên đúng vai trò, không
phá UI đang chạy.

## Non-goals

- Không rename sâu token cốt lõi (`--shadow-*`, `--modal-chrome-*`,
  `--control-radius-tool`). Quá nhiều selector phụ thuộc; rủi ro cao, lợi ích
  thấp ở vòng này.
- Không đụng backend, narration engine, hay logic nào ngoài CSS/import.
- Không thay đổi phong cách thị giác đã được duyệt.

## Approach

Chia thành 4 bước nhỏ, **mỗi bước build verify riêng** trước khi sang bước sau.
Một bước nếu phá UI thì revert đúng bước đó, không kéo theo phần khác.

### Bước 1 — Rename theme layer

- `app_desktop/src/styles/pixel-overrides.css` → `pixel-theme.css`
- Comment đầu file: “MK Studio Pixel Art Theme Layer”.
- `app_desktop/src/main.tsx`: cập nhật `import "./styles/pixel-theme.css"`.
- **Không** rename token, **không** đụng class.
- Verify: `npm run renderer:build`.

### Bước 2 — Hạ legacy ngay tại nguồn (index.css)

Sửa tại nguồn các rule mà `pixel-theme.css` đang phải cưỡng chế:

- Gradient → solid:
  - `.action-card-hero.primary-btn` (`index.css:999/1006`)
  - `.preview-block` (`index.css:506`)
  - `.preview-image-mock` (`index.css:763`)
  - `.editor-sheet-cell.selected::before` (`index.css:783`)
  - `.bootstrap-progress-fill` (`index.css:4068`)
  - `.ribbon-agent-pill .ribbon-progress-bar` (`index.css:4156/4161`)
  - `.settings-section-card` (`index.css:3479`)
- `backdrop-filter: blur(...)` → `none` hoặc xóa property:
  - `.app-header` (`index.css:291`)
  - `.editor-sheet-head` (`index.css:607`)
  - `.status-tag` (`index.css:665`)
  - `.row-run-button` (`index.css:676`)
  - `.mini-action-btn` (`index.css:739`)
  - `.crop-import-folder-overlay` (`index.css:1459`)
  - `.frame-context-menu` (`index.css:4014`)
  - `.modal-overlay` (`index.css:165`) — giữ blur hay không cần xác nhận; theo
    quyết định pixel art trước đây là bỏ blur, nhưng đây là overlay modal,
    để chắc chắn ta thay bằng `none` đồng nhất với toàn cục.
- `border-radius: <px cụ thể>` không có chủ đích hình tròn → `0`:
  - `.preview-container` (16px), `.editor-sheet` v.v.
  - **Bỏ qua** `border-radius: 999px / 50%` cho status dot, scrollbar thumb,
    avatar — đã có allow-list trong theme layer.

Sau bước này, có thể bỏ một phần `!important` tương ứng trong
`pixel-theme.css`. Verify: build + Playwright start screen dark/light + chụp
modal AI settings.

### Bước 3 — Tỉa rule chết trong component CSS

- `Skeleton.css`: kiểm tra còn `@keyframes shimmer` cũ không, xoá.
- `Spinner.css`: chỉ giữ `spin` đang dùng.
- `Tabs.css`: bỏ `@keyframes fadeIn` nếu không còn class nào tham chiếu.
- `Toast.css`: bỏ `slideInRight/slideOutRight` nếu sonner không gọi.
- `Card.css` / `Input.css`: bỏ rule blur/transform cũ đã thay.
- Verify: build, mắt thấy skeleton và spinner còn animate đúng.

### Bước 4 — Working tree hygiene

- Liệt kê file đã xoá khỏi git nhưng còn untracked rác:
  - `task.md`, `run.bat`, `requirements*.txt`, `START-HERE.md`, `README.md`,
    `.kiro/specs/remove-legacy-pipeline/*`, `docs/HYBRID_PIPELINE.md`, …
- **Không tự xoá file**. Chỉ in danh sách kèm phân loại đề xuất
  (giữ / xoá / cần xác nhận); người dùng chốt từng nhóm trước khi xoá.
- **Không** đụng file backend hoặc app code mới (`narration/`, narrator
  agent, settings.py, …) — nằm ngoài phạm vi cleanup UI.
- Không tự ý commit. Chỉ chuẩn bị working tree sạch hơn để lần commit sau gọn.
- Verify: `git status --short` phản ánh đúng phân loại đã chốt.

## Test Plan

Mỗi bước:

1. `cd app_desktop && npm run renderer:build`
2. Khi đụng layout/modal: `npm run desktop:build`
3. Spot-check:
   - Start screen dark + light (toggle)
   - Modal AI settings, TTS modal nếu chạm gradient/blur của modal
   - Cửa sổ Crop tool riêng (đảm bảo theme pixel scoped vẫn chạy, không bị
     theme toàn cục “đè” thêm)
4. Console errors phải = 0.

Không có test CSS tự động. Verify chủ yếu = mắt thấy + DOM computed style nếu
nghi ngờ.

## Risks & Mitigations

| Rủi ro | Giảm thiểu |
|---|---|
| Bỏ `backdrop-filter` modal làm overlay nhìn “phẳng” | Modal vốn đã có `--overlay-backdrop` mờ tối, đủ tách layer |
| Bỏ `border-radius` legacy trong index.css đụng phải class hình tròn có chủ đích | Allow-list đã ở `pixel-theme.css`; thêm class nào lộ ra trong cleanup |
| Working tree bước 4 xóa nhầm file người dùng còn cần | Hỏi xác nhận từng nhóm trước khi xóa |
| Rename file gây lỗi import | Đổi `main.tsx` đồng bộ; build verify ngay bước 1 |

## Rollout

- Một branch nội bộ; bốn commit nhỏ tương ứng 4 bước, message tiếng Việt
  ngắn:
  - `chore(ui): rename pixel-overrides → pixel-theme`
  - `chore(ui): hạ legacy gradient/blur/radius trong index.css`
  - `chore(ui): tỉa keyframe & rule chết component CSS`
  - `chore(repo): dọn working tree spec/docs đã xoá`
- Không commit nếu chưa được người dùng yêu cầu rõ.
