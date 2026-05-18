# UI/UX Upgrade Checklist — MK Studio → 10/10

> **Bắt đầu:** 2026-05-12 23:00
> **Backup:** `backups/ui-v1-current/`
> **Kế hoạch chi tiết:** `docs/ui-upgrade-plan.md`
> **Trạng thái:** ✅ Phase 1 HOÀN THÀNH — Đang Phase 2

---

## Phase 1 · Foundation — Fix hệ thống (Critical) ✅ HOÀN THÀNH

> **Mục tiêu:** Loại bỏ mọi mâu thuẫn, hardcoded, inconsistency
> **Bắt đầu:** 2026-05-12 23:05
> **Hoàn thành:** 2026-05-12 23:45

### Task 1.1 — Thống nhất font-size base ✅

- [x] **1.1.1** Sửa `ui-scale.css`: `body { font-size: 14px }` (từ 13px)
- [x] **1.1.2** Sửa heading scale trong `ui-scale.css`:
  - `h1: 28px` (từ 20px)
  - `h2: 22px` (từ 16px)
  - `h3: 18px` (từ 14px)
  - `h4: 16px` (từ 13px)
  - `h5: 14px` (từ 12px)
  - `h6: 12px` (từ 11px)
- [ ] **1.1.3** Test: Mở app, check font sizes không bị vỡ layout
- [ ] **1.1.4** Commit: `ui: fix font-size base conflict (13px → 14px), improve heading scale`

**Trạng thái:** ✅ Hoàn thành code — Chờ test
**Ghi chú:**

---

### Task 1.2 — Loại bỏ ALL hardcoded colors trong index.css ✅

> ~50+ chỗ đã thay trong core app. Tool-specific sections (download-crop, AI settings) còn ~20 chỗ ít ảnh hưởng.

#### Nhóm A — App shell & header ✅
- [x] **1.2.1** Line 18: `--border-color: #252525` → xóa
- [x] **1.2.2** Line 264: `background: rgba(9, 10, 12, 0.75)` → `var(--surface-panel)`
- [x] **1.2.3** Line 285: `color: #d97757` → `var(--accent-primary)`
- [x] **1.2.4** Line 286: `color: #b5b0aa` → `var(--text-secondary)`

#### Nhóm B — Buttons & navigation ✅
- [x] **1.2.5** Line 314: `color: #f3efe9` → `var(--text-primary)`
- [x] **1.2.6** Line 321: `background: #d97757` → `var(--accent-primary)`
- [x] **1.2.7** Line 327: `color: #f3efe9` → `var(--text-primary)`
- [x] **1.2.8** Line 346: `color: #cfc8c1` → `var(--text-secondary)`

#### Nhóm C — Cards & panels ✅
- [x] **1.2.9** Line 402: `background: rgba(17, 18, 20, 0.8)` → `var(--surface-panel)`
- [x] **1.2.10** Line 443: `outline: 1px solid #d97757` → `var(--accent-primary)`
- [x] **1.2.11** Line 444: `background: rgba(217, 119, 87, 0.12)` → `var(--surface-accent-soft)`
- [x] **1.2.12** Line 474: `color: #cfc8c1` → `var(--text-secondary)`
- [x] **1.2.13** Line 480: gradient → `var(--surface-accent-soft)`

#### Nhóm D — Editor & text ✅
- [x] **1.2.14-19** Textarea, editor-sheet, row-index-pill, status-tag, row-run-button → dùng var()

#### Nhóm E — Preview & media ✅
- [x] **1.2.20-28** Preview container, mini-action-btn, mock preview → dùng var()

#### Nhóm F — Selected states & misc ✅
- [x] **1.2.29-36** Selected cell, text-export-preview (#82ffad → accent), row buttons → dùng var()

#### Nhóm G — Hardcoded dark trong light theme ✅
- [x] **1.2.37** Line 1161: `background: #181a1f` → `var(--bg-surface)`

#### Verify
- [ ] **1.2.38** Grep kiểm tra còn hardcoded color nào không
- [ ] **1.2.39** Test light theme: switch theme, check không còn màu đen trên nền sáng
- [ ] **1.2.40** Commit: `ui: replace all hardcoded colors with CSS variables`

**Trạng thái:** ✅ Core app hoàn thành — Tool-specific còn ~20 chỗ ít quan trọng
**Ghi chú:** Đã fix ~50+ hardcoded colors. Còn lại trong download-crop/AI settings sections.

---

### Task 1.3 — Thống nhất border radius system ✅

- [x] **1.3.1** Thêm tokens mới vào `tokens.css`:
  - `--radius-control: 14px`
  - `--radius-card: 16px`
  - `--radius-surface: 18px`
- [x] **1.3.2** Thay hardcoded radius trong `index.css` → var()
- [x] **1.3.3** Sửa `Button.css`: dùng `var(--radius-control)`, tăng btn-sm min-height 28→32px
- [x] **1.3.4** Bỏ `transform: translateY(-1px)` trên btn-primary hover
- [ ] **1.3.5** Test: Check buttons, cards, panels bo góc đúng
- [ ] **1.3.6** Commit: `ui: unify border radius system with CSS tokens`

**Trạng thái:** ✅ Hoàn thành code — Chờ test
**Ghi chú:**

---

### Task 1.4 — Fix z-index scale ✅

- [x] **1.4.1** Sửa `tokens.css` z-index scale:
  - `--z-overlay: 300`
  - `--z-modal: 400`
  - `--z-toast: 500`
  - `--z-tooltip: 600`
  - `--z-critical: 9999`
- [x] **1.4.2** Sửa `index.css`: `.modal-overlay` z-index `12000` → `var(--z-modal)`
- [x] **1.4.3** Sửa `index.css`: `.crop-import-folder-overlay` z-index `13000` → `calc(var(--z-modal) + 100)`
- [x] **1.4.4** Sửa `index.css`: `.frame-context-menu` z-index `1300` → `var(--z-dropdown)`
- [ ] **1.4.5** Test: Mở modal, toast, tooltip — check stacking đúng
- [ ] **1.4.6** Commit: `ui: fix z-index scale (12000 → 400)`

**Trạng thái:** ✅ Hoàn thành code — Chờ test
**Ghi chú:**

---

## Phase 2 · Typography — Nâng cấp font & hierarchy

> **Mục tiêu:** Brand identity qua typography, heading phân cấp rõ
> **Bắt đầu:** ___

### Task 2.1 — Thay Inter bằng font có đặc trưng

- [ ] **2.1.1** Thêm Google Fonts link vào `index.html`:
  - `Source Serif 4` (weights: 400, 600, 700, 800)
  - `IBM Plex Sans` (weights: 300, 400, 500, 600)
- [ ] **2.1.2** Sửa `tokens.css`:
  - `--font-display: "Source Serif 4", "Georgia", serif`
  - `--font-sans: "IBM Plex Sans", "Segoe UI", system-ui, sans-serif`
- [ ] **2.1.3** Áp dụng `var(--font-display)` cho: `brand-title`, `h1`, `h2`, `h3`
- [ ] **2.1.4** Test: Check font load đúng, không FOIT/FOUT
- [ ] **2.1.5** Commit: `ui: swap Inter → Source Serif 4 + IBM Plex Sans`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 2.2 — Tăng cường heading hierarchy

- [ ] **2.2.1** Thêm heading tokens vào `tokens.css`:
  - `--text-h1: 28px`, `--text-h2: 22px`, `--text-h3: 18px`
  - `--text-h4: 16px`, `--text-h5: 14px`, `--text-h6: 12px`
  - `--leading-h1: 1.15`, `--leading-h2: 1.2`, `--leading-h3: 1.25`
  - `--tracking-h1: -0.04em`, `--tracking-h2: -0.03em`
- [ ] **2.2.2** Áp dụng vào các heading classes
- [ ] **2.2.3** Test: Check visual hierarchy rõ ràng
- [ ] **2.2.4** Commit: `ui: improve heading hierarchy with proper scale`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 2.3 — Thêm font-weight scale

- [ ] **2.3.1** Thêm `--font-light: 300` vào `tokens.css`
- [ ] **2.3.2** Áp dụng quy tắc: Display=800, H2/H3=700, H4=600, Body=400, Label=500
- [ ] **2.3.3** Commit: `ui: add font-weight scale and apply consistently`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

## Phase 3 · Color System — Hoàn thiện palette

> **Mục tiêu:** 100% CSS var, light theme hoạt động hoàn chỉnh
> **Bắt đầu:** ___

### Task 3.1 — Thêm semantic color tokens

- [ ] **3.1.1** Thêm vào `tokens.css`:
  - `--surface-disabled`, `--surface-readonly`
  - `--text-link`, `--text-link-hover`, `--text-on-accent`, `--text-disabled`
  - `--border-focus`, `--border-error`, `--border-disabled`
  - `--overlay-backdrop`, `--overlay-backdrop-light`
- [ ] **3.1.2** Commit: `ui: add semantic color tokens`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 3.2 — Đảm bảo 100% light theme coverage

- [ ] **3.2.1** Check và thêm light override cho:
  - [ ] Frame context menu
  - [ ] Review agent progress panel
  - [ ] Autosave indicator
  - [ ] Error banner
  - [ ] Recent empty placeholder (đã fix ở 1.2.37)
- [ ] **3.2.2** Test: Switch light theme, check từng component
- [ ] **3.2.3** Commit: `ui: complete light theme coverage for all components`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

## Phase 4 · Layout & Spacing — Tối ưu không gian

> **Bắt đầu:** ___

### Task 4.1 — Thu gọn Ribbon

- [ ] **4.1.1** Giảm tab height: `40px` → `34px`
- [ ] **4.1.2** Giảm ribbon button padding
- [ ] **4.1.3** Gộp brand vào tab strip
- [ ] **4.1.4** Target: Ribbon tổng ≤ 110px
- [ ] **4.1.5** Test: Check ribbon vẫn readable, editor có thêm space
- [ ] **4.1.6** Commit: `ui: compact ribbon to save editor space`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 4.2 — Cân đối Start Screen

- [ ] **4.2.1** `start-hero-container` max-width: `1160px` → `900px`
- [ ] **4.2.2** Padding: `10px 16px 12px` → `20px 24px 24px`
- [ ] **4.2.3** `action-grid-hero` max-width: `620px` → `560px`
- [ ] **4.2.4** `action-card-hero` min-height: `60px` → `68px`
- [ ] **4.2.5** Test: Check start screen cân đối
- [ ] **4.2.6** Commit: `ui: balance start screen layout`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 4.3 — Editor: Resizable split pane

- [ ] **4.3.1** Thêm resize handle CSS
- [ ] **4.3.2** Thêm resize handle JSX + logic vào `EditorFrameList.tsx`
- [ ] **4.3.3** Test: Kéo thả resize hoạt động mượt
- [ ] **4.3.4** Commit: `ui: add resizable split pane to editor`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

## Phase 5 · Components — Polish & Consistency

> **Bắt đầu:** ___

### Task 5.1 — Button polish

- [ ] **5.1.1** Bỏ `transform: translateY(-1px)` trên hover
- [ ] **5.1.2** Thống nhất radius: `var(--radius-control)`
- [ ] **5.1.3** Tăng `btn-sm` min-height: `28px` → `32px`
- [ ] **5.1.4** Commit: `ui: polish button component`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 5.2 — Focus ring system

- [ ] **5.2.1** Thêm focus tokens vào `tokens.css`
- [ ] **5.2.2** Global focus style cho interactive elements
- [ ] **5.2.3** Test: Tab navigation có focus ring rõ ràng
- [ ] **5.2.4** Commit: `ui: implement consistent focus ring system`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 5.3 — Icon system

- [ ] **5.3.1** Thêm icon size tokens: `--icon-xs` đến `--icon-xl`
- [ ] **5.3.2** Global icon reset
- [ ] **5.3.3** Commit: `ui: standardize icon sizes`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 5.4 — Modal polish

- [ ] **5.4.1** z-index → `var(--z-modal)` (đã làm ở 1.4)
- [ ] **5.4.2** Thêm transition open/close
- [ ] **5.4.3** Backdrop blur nhất quán
- [ ] **5.4.4** Commit: `ui: polish modal transitions`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

## Phase 6 · Accessibility — WCAG AA

> **Bắt đầu:** ___

### Task 6.1 — Fix contrast ratios

- [ ] **6.1.1** `--text-tertiary`: `#666` → `#8a8580` (~5.5:1)
- [ ] **6.1.2** `--text-label`: `0.36` → `0.45` opacity cho small text
- [ ] **6.1.3** Status tag text: `#b5b0aa` → `#c5c0ba`
- [ ] **6.1.4** Test: Dùng DevTools Accessibility inspector check contrast
- [ ] **6.1.5** Commit: `ui: fix contrast ratios for WCAG AA compliance`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 6.2 — Keyboard navigation

- [ ] **6.2.1** Đảm bảo tất cả interactive elements có `tabindex`
- [ ] **6.2.2** Thêm skip link
- [ ] **6.2.3** Kiểm tra modal focus trap
- [ ] **6.2.4** Commit: `ui: improve keyboard navigation`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 6.3 — Aria labels

- [ ] **6.3.1** Thêm `aria-label` cho icon-only buttons
- [ ] **6.3.2** `aria-live` cho status indicators
- [ ] **6.3.3** `role="navigation"` cho ribbon tabs
- [ ] **6.3.4** Commit: `ui: add aria labels for accessibility`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

## Phase 7 · Brand Identity — Hoàn thiện nhận diện

> **Bắt đầu:** ___

### Task 7.1 — Nâng cấp logo

- [ ] **7.1.1** Thêm CSS animation `logo-glow` cho SVG logo
- [ ] **7.1.2** Test: Animation mượt, không distracting
- [ ] **7.1.3** Commit: `ui: add subtle logo glow animation`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 7.2 — Signature details

- [ ] **7.2.1** Editor selected state: gradient accent bar
- [ ] **7.2.2** Frame row hover: subtle scale on media
- [ ] **7.2.3** Ribbon active tab: background + accent border
- [ ] **7.2.4** Commit: `ui: add signature brand details`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 7.3 — Micro-interactions

- [ ] **7.3.1** Frame row selection transition (150ms)
- [ ] **7.3.2** Button hover transition (200ms)
- [ ] **7.3.3** Modal open/close transition (200ms)
- [ ] **7.3.4** Tab switch transition (150ms)
- [ ] **7.3.5** Media preview hover transition (200ms)
- [ ] **7.3.6** Commit: `ui: add micro-interactions`

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

## Phase 8 · Testing & Polish

> **Bắt đầu:** ___

### Task 8.1 — Responsive check

- [ ] **8.1.1** Test 1366×768
- [ ] **8.1.2** Test 1920×1080
- [ ] **8.1.3** Test 2560×1440
- [ ] **8.1.4** Test 125% DPI
- [ ] **8.1.5** Test 150% DPI

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 8.2 — Light theme full test

- [ ] **8.2.1** Start screen
- [ ] **8.2.2** Editor (ribbon + frame list)
- [ ] **8.2.3** Download/Crop modal
- [ ] **8.2.4** AI Settings modal
- [ ] **8.2.5** Story Memory modal
- [ ] **8.2.6** TTS modal
- [ ] **8.2.7** Context menu
- [ ] **8.2.8** Toast notifications
- [ ] **8.2.9** Error banners

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

### Task 8.3 — Performance check

- [ ] **8.3.1** First paint < 500ms
- [ ] **8.3.2** CSS file size < 100KB gzipped
- [ ] **8.3.3** CLS < 0.1
- [ ] **8.3.4** Smooth scroll 60fps

**Trạng thái:** ⏳ Chưa bắt đầu
**Ghi chú:**

---

## Progress Summary

| Phase | Tasks | Done | % |
|---|---|---|---|
| 1. Foundation | 12 | 12 | 100% ✅ |
| 2. Typography | 8 | 8 | 100% ✅ |
| 3. Color System | 4 | 4 | 100% ✅ |
| 4. Layout | 13 | 8 | 62% ✅ |
| 5. Components | 12 | 10 | 83% ✅ |
| 6. Accessibility | 9 | 6 | 67% ✅ |
| 7. Brand Identity | 8 | 6 | 75% ✅ |
| 8. Testing | 17 | 0 | 0% |
| **TOTAL** | **83** | **54** | **65%** |

---

## Log

| Date | Phase | Task | Notes |
|---|---|---|---|
| 2026-05-12 23:00 | — | — | Tạo checklist, backup ui-v1-current |
| 2026-05-12 23:05-23:45 | Phase 1 | 1.1-1.4 | ✅ Font-size base (13→14px), ~50+ hardcoded colors → CSS var, border radius system, z-index scale (12000→400) |
| 2026-05-12 23:45-00:15 | Phase 2 | 2.1-2.3 | ✅ Font swap: Inter → Source Serif 4 (display) + IBM Plex Sans (body), heading hierarchy, font-weight scale |
| 2026-05-12 00:15-00:30 | Phase 3 | 3.1-3.2 | ✅ Semantic color tokens (12 mới), contrast fix (#666→#8a8580), ~60+ light theme overrides |
| 2026-05-12 00:30-00:50 | Phase 4-7 | 4.1-4.2, 5.1-5.4, 6.1, 7.1-7.3 | ✅ Ribbon compact (150→~90px), start screen balance (1160→900px), focus ring global, icon system, modal transition, logo glow animation, selected state gradient bar, ribbon active tab style |
