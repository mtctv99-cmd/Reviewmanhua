# Kế hoạch: Tái cấu trúc & sửa toàn diện giao diện MK Studio Desktop

Ngày tạo: 2026-05-31
Phạm vi: Toàn bộ renderer `app_desktop/src` (Start Screen, Editor Workspace, Ribbon, Modals, Download/Crop Tool, AI Settings, Render Settings, Story Memory, UI Kit, hệ thống CSS).
Mục tiêu: Thống nhất hệ thiết kế pixel-art, sửa lỗi accessibility, loại bỏ xung đột cascade, dọn dead code, và chuẩn hoá token.

---

## Nguyên tắc chung khi thực hiện

- Giữ nguyên phong cách Fantasy RPG Pixel Art (Handjet + IBM Plex Sans, parchment/midnight-tavern, double-border, emboss, scanline).
- Không phá vỡ source-order cascade hiện tại trừ khi task yêu cầu rõ ràng.
- Mỗi thay đổi logic/feature: append một dòng có ngày vào `docs/changes.md`.
- Sau mỗi nhóm: chạy `tsc --noEmit`, `vitest` liên quan, `renderer:build` (trong `app_desktop/`).
- Thay hardcoded color bằng token; nếu thiếu token thì bổ sung vào `tokens.css`.
- Ưu tiên `<button>` native cho mọi phần tử clickable thay vì `<div role="button">`.

---

## PHASE 0 — Chuẩn bị & đo lường (baseline)

- [ ] 0.1 Chụp screenshot baseline tất cả màn hình (dark + light): Start, Editor, Download v2, Crop, AI Settings, Render Settings, Story Memory, các Confirm/Modal.
- [ ] 0.2 Ghi lại bundle size CSS hiện tại (`npm run renderer:build` → xem dist/assets/*.css).
- [ ] 0.3 Liệt kê toàn bộ class button/card đang dùng (grep) để xác nhận phạm vi deprecate.

---

## PHASE 1 — ACCESSIBILITY (🔴 Ưu tiên cao nhất)

### 1.1 Sửa contrast fail WCAG AA
- [ ] `tokens.css` dark: nâng `--text-tertiary` (#968866 ~3.8:1) lên đạt ≥4.5:1 trên `--bg-app` (#18120c). Đề xuất ~#b09a6e trở lên.
- [ ] `tokens.css` dark: kiểm tra `--text-label: rgba(235,224,200,0.7)` (~4.2:1) → nâng alpha hoặc đổi sang giá trị đặc đạt AA cho text 12px.
- [ ] `tokens.css` light: `--accent-primary` (#a85837 ~3.9:1) dùng làm `--text-link` fail AA. Thêm token riêng `--text-link` đậm hơn cho light theme (vd #8f4022) hoặc dùng underline bắt buộc.
- [ ] `05-download-crop.css`: `.download-crop-banner.error` dùng `var(--error)` trên `var(--error-bg)` (~2.8:1) → đổi text sang giá trị đậm hơn đạt AA.
- [ ] Verify bằng công cụ contrast (ghi lại ratio trước/sau trong changes.md).

### 1.2 Sửa keyboard accessibility
- [ ] `features/downloadCrop/CropModal.tsx`: `.download-crop-option-card` đang là `<div>` + onClick → chuyển sang `<button>` hoặc thêm `role="button"` + `tabIndex={0}` + `onKeyDown` (Enter/Space).
- [ ] `pages/start/StartScreenPage.tsx`: tool rows `.tool-row-start` đang `<div role="button">` → cân nhắc chuyển `<button>` native để có focus ring + keyboard miễn phí.
- [ ] `components/ui/Card.tsx`: card clickable dùng `<div role="button">` → cân nhắc render `<button>` khi có `onClick`.
- [ ] Ribbon buttons (`pages/editor/EditorRibbon.tsx`): label bị `display:none`, chỉ dựa `title`. Thêm `aria-label` cho mọi `.ribbon-button` (title không trigger khi focus bằng keyboard).

### 1.3 Sửa ARIA roles
- [ ] `components/ui/Modal.tsx`: overlay đang `role="presentation"` + onClick. Đổi sang `role="none"` hoặc bỏ role; đảm bảo panel `role="dialog"` giữ `aria-modal`, `aria-labelledby`.
- [ ] Kiểm tra mọi modal có `ariaLabelledBy` trỏ tới heading id hợp lệ.

### 1.4 Sửa indicator chỉ dựa màu
- [ ] `07-editor.css` / `pixel-game-ui.css`: trạng thái `.frame-row.processing` (viền vàng mỏng) khó thấy với color-blind → thêm icon/nhãn text hoặc tăng độ dày/độ tương phản viền.

---

## PHASE 2 — BUNDLE FONTS LOCAL (🔴 Offline-first)

- [ ] 2.1 Tải các font dùng thật: Handjet (400–700), VT323, IBM Plex Sans (300–600) vào `app_desktop/src/assets/fonts/`.
- [ ] 2.2 Tạo `styles/00-fonts.css` với `@font-face` trỏ tới file local; import đầu chuỗi cascade trong `index.css`.
- [ ] 2.3 Bỏ `<link>` Google Fonts trong `index.html` (giữ preconnect nếu vẫn cần fallback online; mặc định offline-first).
- [ ] 2.4 Bỏ `Source Serif 4` khỏi mọi nơi load (không dùng trong CSS) — xác nhận bằng grep trước khi xoá.
- [ ] 2.5 Verify FOUT/FOIT biến mất khi chạy offline.

---

## PHASE 3 — THỐNG NHẤT HỆ BUTTON (🟠)

Hiện có 5 hệ: `Button.tsx (.btn-*)`, legacy `.primary-button/.secondary-button/.nav-button`, `.download-crop-primary/secondary/ghost`, `.crop-ai-review-btn--*`, `.generator-giant-btn/.run-all-giant-btn`.

- [ ] 3.1 Chốt `Button.tsx` là nguồn chuẩn duy nhất; định nghĩa variant: `primary | secondary | ghost | danger` và size `sm | md | lg`, thêm variant `giant` nếu cần cho ribbon generator.
- [ ] 3.2 Refactor Download tool: thay `.download-crop-primary/secondary/ghost` bằng `<Button variant>`; giữ class layout-only nếu cần spacing.
- [ ] 3.3 Refactor Crop AI review: thay `.crop-ai-review-btn--primary/--secondary` bằng `<Button>`.
- [ ] 3.4 Refactor `.generator-giant-btn/.run-all-giant-btn` → `<Button variant="giant">` hoặc giữ class nhưng map style về cùng token với Button.
- [ ] 3.5 Hợp nhất `.btn-cancel` (06-forms-settings) và `.btn-ghost` → chỉ giữ một.
- [ ] 3.6 Thống nhất hover behavior: chốt 1 quy tắc (vd pixel press `translate(2px,2px)` khi `:active`, KHÔNG dùng `translateY(-1px)` nhấc lên). Sửa `.download-crop-*:hover` và `.card-hover:hover` cho khớp.
- [ ] 3.7 Tăng affordance ghost button (thêm viền subtle khi rảnh để không invisible trên dark).
- [ ] 3.8 Dọn selector list dài trong `pixel-game-ui.css` sau khi giảm số class button.

---

## PHASE 4 — THỐNG NHẤT HỆ CARD (🟠)

Hiện có: `Card.tsx (.card)`, `.action-card-hero`, `.download-mru-card`, `.download-crop-option-card`, `.settings-section-card`, `.copilot-account-card`.

- [ ] 4.1 Chuẩn hoá padding card về thang token (vd luôn `var(--space-4)` cho card lớn, `var(--space-3)` cho card nhỏ) — bỏ giá trị lẻ.
- [ ] 4.2 Chuẩn hoá border: thống nhất 1px hay 2px ở base, để pixel-game-ui lo phần skin 3px+rivets. Quyết định card nào có rivets, card nào không (card trong list dài KHÔNG nên có rivets vì noise + perf).
- [ ] 4.3 Đưa `.download-mru-card` và `.settings-section-card` vào cùng visual language pixel (hoặc cố ý loại trừ, ghi rõ lý do).
- [ ] 4.4 Sửa `.settings-section-card:hover` và các hover dùng blur shadow `0 6px 18px rgba(...)` → đổi sang offset block `var(--shadow-md)` để tuân pixel rule.
- [ ] 4.5 Thống nhất accessibility cho clickable card (xem 1.2).

---

## PHASE 5 — TOKEN HOÁ MÀU HARDCODE (🟠)

- [ ] 5.1 `06-forms-settings.css`: `#202329`, `#2c3038`, `rgba(255,255,255,0.52)` → token.
- [ ] 5.2 `07-editor.css`: `#f87171`, `#ef4444`, `#dc3545`, `#c82333` → dùng `var(--error)` / token danger mới.
- [ ] 5.3 `05-download-crop.css`: cut-line `#ff9f67/#ffc49a`, blur-dot `rgba(108,206,155,...)`, excluded-overlay `rgba(202,94,94,...)` → token (thêm `--crop-cutline`, `--crop-blur`, `--crop-excluded` vào tokens.css, có biến cho cả dark/light).
- [ ] 5.4 `CropAIReviewPanel.css`: `rgba(255,255,255,0.03)` → token surface (đảm bảo hiển thị trên light theme).
- [ ] 5.5 `06-forms-settings.css` AI Settings: thay custom prop không tồn tại (`--surface-border`, `--surface`, `--accent-soft`, `--accent-ink`) bằng token chuẩn trong tokens.css; nếu cần thì định nghĩa các token đó.
- [ ] 5.6 Grep lại toàn bộ `#`, `rgba(255,255,255` còn sót và xử lý.

---

## PHASE 6 — PIXEL THEME: WHITELIST RADIUS RÕ RÀNG (🟡-🟠)

- [ ] 6.1 Rà soát các element bị `border-radius: 0 !important` vuông hoá ngoài ý muốn: `.copilot-account-toggle-track` (toggle pill), progress bar v2, `.crop-section-sidebar-count` (count badge), `.download-crop-option-card`.
- [ ] 6.2 Quyết định: hoặc chấp nhận vuông (đúng pixel), hoặc thêm vào whitelist radius trong `pixel-theme.css`. Ghi rõ tiêu chí (toggle/track nên giữ pill để nhận diện affordance).
- [ ] 6.3 Tạo comment block liệt kê tiêu chí whitelist để dev sau dễ thêm.

---

## PHASE 7 — DỌN DEAD/DUPLICATE CSS (🟡)

- [ ] 7.1 `07-editor.css`: xoá rule `.ribbon-button` (46px/column/label 9px) bị `pixel-game-ui.css` override hoàn toàn; xoá `.generator-giant-btn` gradient bị flatten (giữ phần còn dùng).
- [ ] 7.2 `DownloadModal.css`: nếu v2 là default, xoá CSS v1 (`.download-mru-widget`, `.download-form-container`, `.download-after-container` và phần đang bị `display:none`). Xác nhận v1 không còn render trong `.tsx` trước khi xoá.
- [ ] 7.3 Gộp `@keyframes spin` trùng (Button.css + CropAIReviewPanel.css) → một nguồn chung (vd 01-globals.css).
- [ ] 7.4 Rà `@keyframes` trùng tên khác (fadeIn, pulse...) và hợp nhất.
- [ ] 7.5 Xoá ghi chú dead-code đã xử lý để giảm nhiễu.

---

## PHASE 8 — TYPOGRAPHY (🟠)

- [ ] 8.1 `ui-scale.css`: bỏ `text-transform: uppercase` ép cứng trên h1–h4 (chữ HOA tiếng Việt có dấu khó đọc). Chỉ uppercase nhãn ngắn không dấu (giữ logic khối B trong pixel-theme).
- [ ] 8.2 Chốt 1 nguồn font-size: ưu tiên token `--text-*` / `--text-h*`; bỏ hardcode px ở ui-scale.css nếu trùng.
- [ ] 8.3 Xem lại `-webkit-font-smoothing: none` cho số VT323 trên HiDPI 125%/150% — nếu vỡ pixel xấu thì giới hạn áp dụng hoặc bỏ.
- [ ] 8.4 Đảm bảo line-height đủ cho dấu tiếng Việt ở heading (tránh cắt dấu).

---

## PHASE 9 — SPACING & LAYOUT / RESPONSIVE DESKTOP (🟡-🟠)

- [ ] 9.1 Chuẩn hoá padding panel/modal theo thang `--space-*` (Start `14/16`, modal `20`, download shell `18/20`, frame-text `6` → rà về thang chung hợp lý).
- [ ] 9.2 Xem lại `clamp(..., vw, ...)` trong Electron: `.brand-title (4.4vw)`, `.frame-row (19vw)` → cân nhắc fixed size hoặc breakpoint cố định để tránh layout shift khi resize.
- [ ] 9.3 Thêm `min-width` cho app shell (vd 720px) để tránh vỡ layout khi Windows snap 1/4 màn hình.
- [ ] 9.4 `padding-right: 140px/148px` cho Windows titlebar buttons → đưa thành biến `--titlebar-controls-width` để dễ chỉnh / cross-platform.
- [ ] 9.5 Crop sidebar width cố định 180px → `min(180px, 25%)` hoặc collapsible trên cửa sổ nhỏ.
- [ ] 9.6 AI Settings sidebar 180px → thêm breakpoint cho modal hẹp.

---

## PHASE 10 — MOTION & INTERACTION (🟡)

- [ ] 10.1 `prefers-reduced-motion`: thay vì kill về 0.001ms toàn bộ, giữ transition ngắn (~100ms) cho hover/focus để không "giật" trạng thái.
- [ ] 10.2 `transform: translate(2px,2px)` khi `:active`: cân nhắc chỉ áp cho con trỏ chuột (pointer: fine) để trackpad không giật.
- [ ] 10.3 `logo-glow ... infinite` → giới hạn số vòng hoặc dừng khi không hover (giảm composite layer liên tục).
- [ ] 10.4 Crop AI drawer: thêm exit animation (slide-out/fade) trước khi unmount.

---

## PHASE 11 — PERFORMANCE (🟡)

- [ ] 11.1 Rivets `::before` (4 radial-gradient) trên list dài (recent rows, frame rows): giới hạn rivets cho panel lớn, bỏ trên row trong list (giảm số gradient render).
- [ ] 11.2 Giảm box-shadow stacking (3–4 layer) trên trạng thái frame-row khi có nhiều rows.
- [ ] 11.3 Sau khi gộp button/card class, kiểm tra lại style recalc trên DOM lớn (50+ frame rows).
- [ ] 11.4 So sánh bundle CSS trước/sau (mục tiêu giảm sau khi xoá dead code).

---

## PHASE 12 — REFACTOR FILE LỚN (🟡, optional/cuối)

- [ ] 12.1 `StoryMemoryModal.tsx` (39.8KB): tách sub-components + CSS file riêng (`StoryMemoryModal.css`) dùng token.
- [ ] 12.2 `CropModal.tsx` (55.5KB), `DownloadModal.tsx` (42.9KB): tách phần render con nếu hợp lý (không bắt buộc, tránh regression).

---

## PHASE 13 — KIỂM THỬ & NGHIỆM THU

- [ ] 13.1 `tsc --noEmit` sạch.
- [ ] 13.2 `vitest` các test hiện có pass (EditorRibbon, EditorFrameList, usePipelineJobs, StoryMemoryModal...).
- [ ] 13.3 `renderer:build` pass.
- [ ] 13.4 Smoke test thủ công cả dark + light: Start, Editor, Download, Crop, AI Settings, Render Settings, Story Memory.
- [ ] 13.5 So sánh screenshot trước/sau (Phase 0) — xác nhận không regression thị giác ngoài ý muốn.
- [ ] 13.6 Cập nhật `docs/changes.md` với tóm tắt từng phase đã hoàn thành.

---

## Bảng tổng hợp ưu tiên

| Ưu tiên | Phase | Nội dung |
|--------|-------|----------|
| 🔴 Cao | 1 | Accessibility: contrast, keyboard, ARIA, color-only indicator |
| 🔴 Cao | 2 | Bundle fonts local (offline-first) |
| 🟠 TB | 3 | Thống nhất hệ Button |
| 🟠 TB | 4 | Thống nhất hệ Card |
| 🟠 TB | 5 | Token hoá màu hardcode |
| 🟠 TB | 8 | Typography (bỏ uppercase tiếng Việt, 1 scale) |
| 🟡-🟠 | 6 | Pixel theme whitelist radius |
| 🟡-🟠 | 9 | Spacing & responsive desktop |
| 🟡 Thấp | 7 | Dọn dead/duplicate CSS |
| 🟡 Thấp | 10 | Motion & interaction |
| 🟡 Thấp | 11 | Performance |
| 🟡 Thấp | 12 | Refactor file lớn |

---

## Đề xuất đổi tên (naming) để rõ nghĩa & nhất quán

Mục tiêu: gom prefix theo miền, bỏ hậu tố version, thống nhất hệ button/card.

- [ ] `.download-tool-v2-*` → `.download-tool-*` (bỏ hậu tố version sau khi xoá v1).
- [ ] `.download-crop-primary/secondary/ghost` → deprecate, dùng `Button` (nếu phải giữ class layout: `.crop-action-row`).
- [ ] `.crop-ai-review-btn--primary/--secondary` → deprecate, dùng `Button`.
- [ ] `.generator-giant-btn` / `.run-all-giant-btn` → gom dưới `.btn.btn-giant` (variant của Button) thay vì 2 class rời.
- [ ] `.btn-cancel` → bỏ, dùng `.btn.btn-ghost`.
- [ ] `.btn-primary-gradient` (06-forms-settings) → bỏ "gradient" (không còn gradient sau pixel flatten) → `.btn.btn-primary`.
- [ ] `.action-small-btn` → `.btn.btn-sm` hoặc `.field-action-btn` nếu là nút cạnh input.
- [ ] `.action-card-hero` → `.start-action-card` (rõ thuộc Start screen, bỏ "hero").
- [ ] `.card-icon-modern` / `.input-group-modern` / `.modern-popup` / `.modern-select` → bỏ tiền/hậu tố "modern" (vô nghĩa hoá theo thời gian): `.card-icon`, `.input-group`, `.popup`, `.select`. (Đổi đồng loạt, cẩn thận vì dùng nhiều nơi.)
- [ ] Custom props lạ trong AI Settings (`--surface`, `--surface-border`, `--accent-soft`, `--accent-ink`) → đổi về token chuẩn (`--bg-surface`, `--border-subtle`, `--surface-accent-soft`, `--text-on-accent`).
- [ ] Thống nhất tiền tố theo miền: `download-`, `crop-`, `ai-settings-`, `render-`, `story-`, `ribbon-`, `start-`, `frame-`, `ui-` (UI kit dùng chung).

Lưu ý: mỗi lần đổi tên class phải grep cả `.tsx` + `.css` + test, đổi đồng bộ, build lại. Làm theo nhóm nhỏ để dễ rollback.
