# Kế hoạch nâng cấp UI/UX MK Studio → 10/10

> **Ngày tạo:** 2026-05-12
> **Backup:** `backups/ui-v1-current/` (toàn bộ CSS, components, pages)
> **Mục tiêu:** Từ 6.1/10 → 10/10
> **Triết lý:** Warm, professional, consistent, accessible — không AI slop

---

## Tổng quan vấn đề

| Hạng mục | Điểm hiện tại | Điểm mục tiêu | Gap |
|---|---|---|---|
| Màu sắc | 7/10 | 10/10 | -3 |
| Typography | 5/10 | 10/10 | -5 |
| Spacing | 7/10 | 9/10 | -2 |
| Layout | 7/10 | 9/10 | -2 |
| Components | 7/10 | 10/10 | -3 |
| Consistency | 4/10 | 10/10 | -6 |
| Accessibility | 5/10 | 9/10 | -4 |
| Brand Identity | 6/10 | 9/10 | -3 |

---

## Phase 1 · Foundation — Fix hệ thống (Critical)

> **Mục tiêu:** Loại bỏ mọi mâu thuẫn, hardcoded, inconsistency
> **Thời gian ước tính:** 2-3 giờ
> **Rủi ro:** Thấp — chỉ refactor CSS variables, không đổi visual

### Task 1.1 — Thống nhất font-size base

**Vấn đề:** `ui-scale.css` set `body { font-size: 13px }` nhưng `tokens.css` định nghĩa `--text-base: 14px`

**Giải pháp:**
```css
/* ui-scale.css — thay đổi */
body, #root {
  font-size: 14px;  /* Đồng bộ với --text-base */
}

/* Heading scale — tăng khoảng cách */
h1 { font-size: 28px; }  /* 2.0x base — trước là 20px (1.54x) */
h2 { font-size: 22px; }  /* 1.57x — trước là 16px (1.23x) */
h3 { font-size: 18px; }  /* 1.29x — trước là 14px (1.08x) */
h4 { font-size: 16px; }  /* 1.14x — trước là 13px (1.0x) */
h5 { font-size: 14px; }  /* 1.0x — trước là 12px */
h6 { font-size: 12px; }  /* 0.86x — trước là 11px */
```

**File cần sửa:**
- `app_desktop/src/styles/ui-scale.css`

---

### Task 1.2 — Loại bỏ ALL hardcoded colors trong index.css

**Vấn đề:** ~30+ chỗ dùng color literal thay vì CSS var

**Danh sách hardcoded colors cần thay:**

| Line | Giá trị cũ | Thay bằng | Ghi chú |
|---|---|---|---|
| 18 | `#252525` | `var(--border-default)` | Không dùng, xóa |
| 264 | `rgba(9, 10, 12, 0.75)` | `var(--surface-panel)` | App header bg |
| 285 | `#d97757` | `var(--accent-primary)` | Brand kicker |
| 286 | `#b5b0aa` | `var(--text-secondary)` | Muted text |
| 314 | `#f3efe9` | `var(--text-primary)` | Nav button text |
| 321 | `#d97757` | `var(--accent-primary)` | Active/primary bg |
| 327 | `#f3efe9` | `var(--text-primary)` | Secondary btn text |
| 346 | `#cfc8c1` | `var(--text-secondary)` | Backend pill |
| 402 | `rgba(17, 18, 20, 0.8)` | `var(--surface-panel)` | Hero/panel card bg |
| 443 | `#d97757` | `var(--accent-primary)` | Active outline |
| 444 | `rgba(217, 119, 87, 0.12)` | `var(--surface-accent-soft)` | Active bg |
| 474 | `#cfc8c1` | `var(--text-secondary)` | Window pill |
| 480 | `rgba(217, 119, 87, 0.12)` | `var(--surface-accent-soft)` | Preview gradient start |
| 492 | `#f3efe9` | `var(--text-primary)` | Editor textarea text |
| 565 | `rgba(17, 18, 20, 0.82)` | `var(--surface-panel-soft)` | Editor sheet bg |
| 620 | `#fff` | `var(--text-primary)` | Row index pill |
| 621 | `rgba(255, 255, 255, 0.3)` | `var(--text-label)` | Row index opacity |
| 638 | `rgba(0, 0, 0, 0.6)` | `rgba(0,0,0,0.6)` | Status tag bg — OK, semantic |
| 649 | `rgba(217, 119, 87, 0.25)` | `var(--surface-accent-soft)` | Row run button |
| 651 | `#fff` | `var(--text-primary)` | Row run button text |
| 670 | `#0b0c0e` | `var(--bg-surface)` | Preview container bg |
| 711 | `rgba(15, 15, 15, 0.8)` | `var(--bg-surface)` | Mini action btn bg |
| 712 | `#fff` | `var(--text-primary)` | Mini action btn text |
| 718 | `#dc2626` | `var(--error)` | Delete hover bg |
| 719 | `#ef4444` | `var(--error-border)` | Delete hover border |
| 724 | `#16a34a` | `var(--success)` | Add hover bg |
| 725 | `#22c55e` | `var(--success-border)` | Add hover border |
| 728 | `rgba(217, 119, 87, 0.4)` | `var(--border-accent)` | Selected preview border |
| 737 | `#1a1b1e, #111214` | `var(--bg-surface), var(--bg-elevated)` | Mock preview gradient |
| 746 | `rgba(217, 119, 87, 0.04)` | `var(--surface-accent-soft)` | Selected cell bg |
| 747 | `#d97757` | `var(--accent-primary)` | Selected cell accent bar |
| 765 | `#f3efe9` | `var(--text-primary)` | Textarea text |
| 781 | `#82ffad` | `var(--success)` hoặc `var(--accent-primary)` | **Text export border — mint green lạc tone** |
| 828 | `#fff` | `var(--text-primary)` | Row index button text |
| 834 | `rgba(217, 119, 87, 0.16)` | `var(--surface-accent-soft)` | Mini action bg |
| 835 | `#fff` | `var(--text-primary)` | Mini action text |
| 839 | `#ff8f70` | `var(--error)` hoặc `#ff8f70` (giữ nếu intentional) | Error text |

**File cần sửa:**
- `app_desktop/src/styles/index.css`

---

### Task 1.3 — Thống nhất border radius system

**Vấn đề:** Nhiều giá trị radius không nằm trong scale (`14px`, `16px`, `18px` hardcoded)

**Giải pháp:** Thêm token mới + thay thế hardcoded

```css
/* tokens.css — thêm */
--radius-control: 14px;    /* Nút, input, chip */
--radius-card: 16px;       /* Card, panel nhỏ */
--radius-surface: 18px;    /* Surface lớn (hero, editor sheet) */
```

**Thay thế:**
- `border-radius: 14px` → `var(--radius-control)`
- `border-radius: 16px` → `var(--radius-card)`
- `border-radius: 18px` → `var(--radius-surface)`

**File cần sửa:**
- `app_desktop/src/styles/tokens.css` (thêm token)
- `app_desktop/src/styles/index.css` (thay hardcoded)
- `app_desktop/src/components/ui/Button.css` (dùng var)

---

### Task 1.4 — Fix z-index scale

**Vấn đề:** Modal dùng `z-index: 12000`, crop overlay `13000` — quá cao

**Giải pháp:**
```css
/* tokens.css — sửa */
--z-base: 0;
--z-dropdown: 100;
--z-sticky: 200;
--z-overlay: 300;       /* Modal overlay */
--z-modal: 400;         /* Modal panel */
--z-toast: 500;
--z-tooltip: 600;
--z-critical: 9999;     /* Chỉ cho system-level (window drag, v.v.) */
```

**File cần sửa:**
- `app_desktop/src/styles/tokens.css`
- `app_desktop/src/styles/index.css` (`.modal-overlay`, `.crop-import-folder-overlay`)

---

## Phase 2 · Typography — Nâng cấp font & hierarchy

> **Mục tiêu:** Brand identity qua typography, heading phân cấp rõ
> **Thời gian ước tính:** 1-2 giờ
> **Rủi ro:** Trung bình — đổi font có thể ảnh hưởng layout

### Task 2.1 — Thay Inter bằng font có đặc trưng

**Lựa chọn font (theo thứ tự ưu tiên):**

| Option | Display Font | Body Font | Lý do |
|---|---|---|---|
| **A (Recommended)** | `Source Serif 4` | `IBM Plex Sans` | Serif warmth + sans clarity — phù hợp storytelling app |
| B | `Newsreader` | `Inter` (giữ) | Serif display giữ lại Inter cho body (an toàn) |
| C | `Playfair Display` | `Source Sans 3` | Elegant + readable |

**Recommendation: Option A** — `Source Serif 4` cho headings tạo cảm giác "story/narrative" phù hợp với app làm truyện tranh/comic. `IBM Plex Sans` cho body — professional, không generic như Inter.

```css
/* tokens.css — sửa */
--font-display: "Source Serif 4", "Georgia", serif;
--font-sans: "IBM Plex Sans", "Segoe UI", system-ui, sans-serif;
--font-mono: "JetBrains Mono", "Consolas", monospace;
```

**Áp dụng:**
- `brand-title` → `var(--font-display)`
- `h1, h2, h3` → `var(--font-display)`
- Body text, UI labels → `var(--font-sans)`
- Code, log, paths → `var(--font-mono)`

**File cần sửa:**
- `app_desktop/src/styles/tokens.css`
- `app_desktop/index.html` (thêm Google Fonts link)
- Tất cả component dùng `font-family: var(--font-sans)` → kiểm tra lại

---

### Task 2.2 — Tăng cường heading hierarchy

**Sau khi fix Task 1.1 (base font), heading scale mới:**

```css
/* tokens.css — thêm heading tokens */
--text-h1: 28px;    /* Page title, brand */
--text-h2: 22px;    /* Section title */
--text-h3: 18px;    /* Subsection */
--text-h4: 16px;    /* Card title */
--text-h5: 14px;    /* Label, kicker */
--text-h6: 12px;    /* Meta, caption */
```

**Line-height cho heading:**
```css
--leading-h1: 1.15;
--leading-h2: 1.2;
--leading-h3: 1.25;
--leading-h4: 1.3;
```

**Letter-spacing:**
```css
--tracking-h1: -0.04em;
--tracking-h2: -0.03em;
--tracking-h3: -0.02em;
--tracking-h4: -0.01em;
```

---

### Task 2.3 — Thêm font-weight scale rõ ràng

```css
/* tokens.css — hiện đã có, nhưng cần áp dụng đều */
--font-light: 300;     /* Mới thêm — cho meta text */
--font-normal: 400;
--font-medium: 500;
--font-semibold: 600;
--font-bold: 700;
--font-extrabold: 800;
```

**Quy tắc áp dụng:**
- Display/H1 → `800` (extrabold)
- H2, H3 → `700` (bold)
- H4, card title → `600` (semibold)
- Body → `400` (normal)
- Label, meta → `500` (medium)
- Kicker, uppercase → `700` + `letter-spacing: 0.12em`

---

## Phase 3 · Color System — Hoàn thiện palette

> **Mục tiêu:** 100% CSS var, light theme hoạt động hoàn chỉnh
> **Thời gian ước tính:** 2-3 giờ
> **Rủi ro:** Thấp

### Task 3.1 — Thêm semantic color tokens còn thiếu

```css
/* tokens.css — thêm */

/* Surface states */
--surface-disabled: rgba(255, 255, 255, 0.02);
--surface-readonly: rgba(255, 255, 255, 0.03);

/* Text states */
--text-link: var(--accent-primary);
--text-link-hover: var(--accent-hover);
--text-on-accent: #ffffff;
--text-disabled: rgba(255, 255, 255, 0.25);

/* Border states */
--border-focus: rgba(var(--accent-rgb), 0.5);
--border-error: var(--error);
--border-disabled: rgba(255, 255, 255, 0.03);

/* Overlay */
--overlay-backdrop: rgba(0, 0, 0, 0.5);
--overlay-backdrop-light: rgba(45, 42, 38, 0.28);  /* Cho light theme */
```

### Task 3.2 — Fix `#82ffad` mint green

**Vấn đề:** `.text-export-preview` có `border-left: 3px solid #82ffad` — hoàn toàn lạc tone

**Giải pháp:**
```css
/* Thay bằng accent hoặc success */
.text-export-preview {
  border-left: 3px solid var(--accent-primary);  /* Hoặc var(--success) nếu là success state */
}
```

### Task 3.3 — Đảm bảo 100% light theme coverage

**Kiểm tra từng component trong light mode:**

| Component | Trạng thái | Action |
|---|---|---|
| Start screen | ✅ Đã có override | Kiểm tra lại contrast |
| Ribbon | ✅ Đã có override | OK |
| Editor grid | ✅ Đã có override | OK |
| Modal overlay | ✅ Đã có override | OK |
| Download/Crop tool | ✅ Đã có override | OK |
| **Recent empty placeholder** | ❌ Hardcoded `#181a1f` | → Dùng `var(--bg-surface)` |
| **Frame context menu** | ⚠️ Chưa check | Thêm light override |
| **Review agent progress** | ⚠️ Chưa check | Thêm light override |
| **Autosave indicator** | ⚠️ Chưa check | Thêm light override |
| **Error banner** | ⚠️ Chưa check | Thêm light override |

---

## Phase 4 · Layout & Spacing — Tối ưu không gian

> **Mục tiêu:** Ribbon gọn hơn, start screen cân đối, editor tận dụng tối đa
> **Thời gian ước tính:** 2-3 giờ
> **Rủi ro:** Trung bình — thay đổi layout có thể ảnh hưởng UX

### Task 4.1 — Thu gọn Ribbon

**Hiện tại:** Ribbon chiếm ~150-180px chiều dọc (tabs + panel + fixed)

**Giải pháp:**
1. Giảm tab height: `40px` → `34px`
2. Giảm ribbon button padding: `8px 12px` → `6px 10px`
3. Gộp "MK STUDIO" brand vào tab strip (bỏ dòng riêng)
4. Giảm gap giữa các ribbon group: `12px` → `8px`
5. Ribbon panel height: giảm từ ~70px → ~52px

**Target:** Ribbon tổng ~100-110px (tiết kiệm ~50-70px cho editor)

**File cần sửa:**
- Ribbon CSS (trong `index.css` hoặc file riêng)
- `EditorRibbon.tsx` (có thể cần restructure JSX)

### Task 4.2 — Cân đối Start Screen

**Vấn đề:**
- Action grid `max-width: 620px` giữa container `1160px` → lơ lửng
- Padding `10px 16px 12px` quá chật

**Giải pháp:**
```css
.start-hero-container {
  max-width: min(900px, 100%);  /* Giảm từ 1160px → 900px */
  padding: 20px 24px 24px;      /* Tăng từ 12px 16px 14px */
}

.action-grid-hero {
  max-width: min(100%, 560px);  /* Giảm từ 620px → 560px, cân đối hơn */
  gap: 12px;                     /* Tăng từ 10px */
}

.action-card-hero {
  min-height: 68px;              /* Tăng từ 60px — dễ click hơn */
  padding: 14px 16px;            /* Tăng từ 12px 14px */
}

.start-lower-grid {
  gap: 12px;                     /* Tăng từ 10px */
}
```

### Task 4.3 — Editor: Resizable split pane

**Hiện tại:** `editor-sheet` dùng fixed `0.45fr / 0.55fr` — không resize được

**Giải pháp:** Thêm resize handle giữa media và text columns

```css
.editor-sheet {
  display: grid;
  grid-template-columns: var(--editor-media-width, 40%) 4px 1fr;
  /* Resize handle ở column 2 (4px) */
}

.editor-sheet-resize-handle {
  grid-column: 2;
  cursor: col-resize;
  background: var(--border-subtle);
  transition: background 0.15s;
}

.editor-sheet-resize-handle:hover {
  background: var(--accent-primary);
}
```

**File cần sửa:**
- `index.css` (thêm resize handle styles)
- `EditorFrameList.tsx` (thêm resize handle JSX + logic)

---

## Phase 5 · Components — Polish & Consistency

> **Mục tiêu:** Mọi component nhất quán, accessible, đẹp
> **Thời gian ước tính:** 3-4 giờ
> **Rủi ro:** Thấp

### Task 5.1 — Button component

**Thay đổi:**
1. Bỏ `transform: translateY(-1px)` trên hover (không cần thiết cho desktop)
2. Thống nhất radius: dùng `var(--radius-control)`
3. Thêm `:focus-visible` style rõ ràng hơn
4. Tăng `btn-sm` min-height từ `28px` → `32px` (dễ click hơn)

```css
/* Button.css — sửa */
.btn-primary:hover:not(:disabled) {
  /* Bỏ transform: translateY(-1px) */
  box-shadow: var(--shadow-accent-strong);
}

.btn-sm {
  padding: 6px 14px;
  font-size: var(--text-sm);
  min-height: 32px;  /* Tăng từ 28px */
}

.btn-md {
  border-radius: var(--radius-control);  /* Thay vì --control-radius-tool */
}
```

### Task 5.2 — Focus ring system

**Hiện tại:** Có `ui-focus-ring` class nhưng không áp dụng đều

**Giải pháp:**
1. Tạo global focus style cho tất cả interactive elements
2. `ui-focus-ring` chỉ dùng cho special cases

```css
/* tokens.css — thêm */
--focus-ring-width: 2px;
--focus-ring-offset: 2px;
--focus-ring-color: rgba(var(--accent-rgb), 0.5);

/* index.css — global focus */
button:focus-visible,
a:focus-visible,
input:focus-visible,
textarea:focus-visible,
select:focus-visible,
[tabindex]:focus-visible {
  outline: var(--focus-ring-width) solid var(--focus-ring-color);
  outline-offset: var(--focus-ring-offset);
}

/* Override cho elements có border riêng */
.ui-focus-ring:focus-visible {
  outline: none;
  border-color: var(--border-focus);
  box-shadow: var(--shadow-focus), var(--shadow-md);
}
```

### Task 5.3 — Icon system

**Hiện tại:** SVG inline, size không nhất quán (15px, 16px, 18px)

**Giải pháp:**
```css
/* tokens.css — thêm */
--icon-xs: 12px;
--icon-sm: 14px;
--icon-md: 16px;
--icon-lg: 20px;
--icon-xl: 24px;

/* Global icon reset */
.icon,
[class*="icon-"],
svg[aria-hidden] {
  width: var(--icon-md);
  height: var(--icon-md);
  flex-shrink: 0;
}
```

### Task 5.4 — Modal polish

**Thay đổi:**
1. Giảm z-index từ `12000` → `var(--z-modal)`
2. Thêm transition cho open/close
3. Thêm backdrop blur nhất quán

```css
.modal-shell {
  z-index: var(--z-modal);
  opacity: 0;
  transition: opacity 0.2s ease;
}

.modal-shell.modal-open {
  opacity: 1;
}

.modal-overlay {
  background: var(--overlay-backdrop);
  backdrop-filter: blur(4px);
}
```

---

## Phase 6 · Accessibility — WCAG AA compliance

> **Mục tiêu:** Đạt WCAG 2.1 AA cho tất cả text và interactive elements
> **Thời gian ước tính:** 1-2 giờ
> **Rủi ro:** Thấp

### Task 6.1 — Fix contrast ratios

| Element | Hiện tại | Yêu cầu AA | Fix |
|---|---|---|---|
| `--text-tertiary: #666` trên `#0f0e0c` | ~3.5:1 | ≥4.5:1 | → `#8a8580` (~5.5:1) |
| `--text-label: rgba(255,255,255,0.36)` | ~3.1:1 | ≥3.0:1 (large) | OK cho large text, → `0.45` cho small |
| Status tag text `#b5b0aa` trên `rgba(0,0,0,0.6)` | ~4.2:1 | ≥4.5:1 | → `#c5c0ba` |

### Task 6.2 — Keyboard navigation

1. Đảm bảo tất cả interactive elements có `tabindex` và focus style
2. Thêm skip link cho screen readers
3. Đảm bảo modal trap focus đúng cách (đã có `useDialogA11y` — kiểm tra lại)

### Task 6.3 — Aria labels

1. Thêm `aria-label` cho icon-only buttons (theme toggle, undo, redo, close)
2. Đảm bảo `aria-live` cho status indicators
3. Thêm `role="navigation"` cho ribbon tabs

---

## Phase 7 · Brand Identity — Hoàn thiện nhận diện

> **Mục tiêu:** MK Studio nhìn "độc" hơn, không generic
> **Thời gian ước tính:** 2-3 giờ
> **Rủi ro:** Thấp

### Task 7.1 — Nâng cấp logo

**Hiện tại:** SVG chữ M cách điệu — OK nhưng đơn giản

**Giải pháp (theo thứ tự ưu tiên):**
1. **Option A:** Giữ SVG hiện tại nhưng thêm animation subtle (glow pulse trên accent color)
2. **Option B:** Thiết kế logo mới kết hợp M + storyboard/comic element
3. **Option C:** Dùng logo hiện tại + thêm wordmark "MK STUDIO" với font display

**Recommendation:** Option A — ít rủi ro nhất, thêm character qua animation

```css
.brand-logo-svg {
  animation: logo-glow 3s ease-in-out infinite;
}

@keyframes logo-glow {
  0%, 100% { filter: drop-shadow(0 0 4px rgba(var(--accent-rgb), 0.3)); }
  50% { filter: drop-shadow(0 0 8px rgba(var(--accent-rgb), 0.6)); }
}
```

### Task 7.2 — Thêm signature detail

**Nguyên tắc:** "Một chi tiết做到 120%, còn lại 80%"

**Gợi ý signature details cho MK Studio:**

1. **Editor sheet selected state:** Thay vì `box-shadow: inset 4px 0 0 #d97757`, thêm subtle gradient bar:
   ```css
   .editor-sheet-cell.selected::before {
     content: '';
     position: absolute;
     left: 0;
     top: 8px;
     bottom: 8px;
     width: 3px;
     background: linear-gradient(180deg, var(--accent-primary), var(--accent-hover));
     border-radius: 2px;
   }
   ```

2. **Frame row hover:** Thêm subtle scale trên media preview:
   ```css
   .frame-row:hover .media-aspect-wrap {
     transform: scale(1.02);
     transition: transform 0.2s ease;
   }
   ```

3. **Ribbon active tab:** Thay vì underline, dùng subtle background + accent left border:
   ```css
   .ribbon-tab.active {
     background: var(--surface-accent-soft);
     border-left: 2px solid var(--accent-primary);
   }
   ```

### Task 7.3 — Micro-interactions

**Thêm transition cho các state changes:**

| Element | Transition | Duration |
|---|---|---|
| Frame row selection | `background, box-shadow` | 150ms |
| Button hover | `box-shadow, background` | 200ms |
| Modal open/close | `opacity, transform` | 200ms |
| Tab switch | `background, border` | 150ms |
| Media preview hover | `transform` | 200ms |

---

## Phase 8 · Polish & Testing

> **Mục tiêu:** Không có bug visual, hoạt động mượt trên mọi resolution
> **Thời gian ước tính:** 2-3 giờ
> **Rủi ro:** Thấp

### Task 8.1 — Responsive check

| Resolution | Check |
|---|---|
| 1366×768 | Start screen action grid, editor grid |
| 1920×1080 | Layout cân đối, không khoảng trống lớn |
| 2560×1440 | Max-width containers hoạt động đúng |
| 125% DPI | Font sizes, spacing không vỡ |
| 150% DPI |同上 |

### Task 8.2 — Light theme full test

Mở app → switch light theme → check từng màn hình:
- [ ] Start screen
- [ ] Editor (ribbon + frame list)
- [ ] Download/Crop modal
- [ ] AI Settings modal
- [ ] Story Memory modal
- [ ] TTS modal
- [ ] Context menu
- [ ] Toast notifications
- [ ] Error banners

### Task 8.3 — Performance check

| Metric | Target | Tool |
|---|---|---|
| First paint | < 500ms | DevTools Performance |
| CSS file size | < 100KB (gzipped) | Build output |
| No layout shift | CLS < 0.1 | DevTools |
| Smooth scroll | 60fps | DevTools Rendering |

---

## Thứ tự thực hiện recommended

```
Phase 1 (Foundation) ──────────────────────────────────┐
  1.1 Font-size base                                    │
  1.2 Hardcoded colors → CSS var                       │  Làm trước — foundation
  1.3 Border radius system                             │
  1.4 Z-index scale                                    │
                                                        │
Phase 2 (Typography) ──────────────────────────────────┤
  2.1 Font swap (Inter → Source Serif 4 + IBM Plex)    │
  2.2 Heading hierarchy                                │  Làm sau Phase 1
  2.3 Font-weight scale                                │
                                                        │
Phase 3 (Color) ───────────────────────────────────────┤
  3.1 Semantic tokens                                   │
  3.2 Fix #82ffad                                      │  Làm song song Phase 2
  3.3 Light theme coverage                             │
                                                        │
Phase 4 (Layout) ──────────────────────────────────────┤
  4.1 Ribbon compact                                   │
  4.2 Start screen balance                             │  Làm sau Phase 1-3
  4.3 Resizable split pane                             │
                                                        │
Phase 5 (Components) ──────────────────────────────────┤
  5.1 Button polish                                    │
  5.2 Focus ring system                                │  Làm sau Phase 1-3
  5.3 Icon system                                      │
  5.4 Modal polish                                     │
                                                        │
Phase 6 (Accessibility) ───────────────────────────────┤
  6.1 Contrast ratios                                  │
  6.2 Keyboard navigation                              │  Làm sau Phase 5
  6.3 Aria labels                                      │
                                                        │
Phase 7 (Brand) ───────────────────────────────────────┤
  7.1 Logo animation                                   │
  7.2 Signature details                                │  Làm cuối cùng
  7.3 Micro-interactions                               │
                                                        │
Phase 8 (Testing) ─────────────────────────────────────┘
  8.1 Responsive check
  8.2 Light theme test
  8.3 Performance check
```

---

## Checklist tổng sau khi hoàn thành

- [ ] 0 hardcoded colors trong CSS
- [ ] Font-size base thống nhất (14px)
- [ ] Heading scale rõ ràng (2.0x, 1.57x, 1.29x, 1.14x, 1.0x, 0.86x)
- [ ] Border radius dùng 100% var()
- [ ] Z-index theo scale (max 9999)
- [ ] Display font ≠ Inter (Source Serif 4 hoặc tương đương)
- [ ] Tất cả text đạt WCAG AA contrast
- [ ] Light theme hoạt động hoàn chỉnh
- [ ] Focus ring nhất quán
- [ ] Icon sizes theo scale
- [ ] Ribbon ≤ 110px height
- [ ] Start screen cân đối (không khoảng trống lớn)
- [ ] Button hover không transform
- [ ] Modal transition mượt
- [ ] Logo có signature detail
- [ ] Responsive 1366px → 2560px
- [ ] Performance: first paint < 500ms

---

## Ghi chú quan trọng

1. **LUÔN backup trước mỗi Phase** — copy `app_desktop/src/styles/` và `app_desktop/src/components/ui/` vào `backups/ui-v1-phase-N/`
2. **Test sau mỗi Task** — đừng làm batch nhiều tasks rồi mới test
3. **Git commit sau mỗi Phase** — message: `ui: Phase N — <mô tả>`
4. **Nếu break light theme** — rollback ngay, fix trước khi tiếp tục
5. **Font swap (Task 2.1)** — test kỹ vì có thể làm thay đổi layout (font metrics khác nhau)
