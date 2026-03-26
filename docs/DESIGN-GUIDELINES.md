# MK Studio Design Guidelines

**Version:** 1.0
**Last Updated:** 2026-03-26

---

## 1. Design Principles

### 1.1 Core Values
- **Clarity:** Giao diện rõ ràng, dễ hiểu ngay lần đầu sử dụng
- **Efficiency:** Giảm số bước thao tác, tối ưu workflow
- **Consistency:** Nhất quán về màu sắc, typography, spacing
- **Feedback:** Luôn có phản hồi visual cho mọi action

### 1.2 Target Users
- **Primary:** Content creators làm comic/manhwa
- **Secondary:** Translators, editors
- **Skill level:** Beginner to intermediate với AI tools

---

## 2. Visual Language

### 2.1 Color Palette

#### Primary Colors
```css
/* Accent - Cam đất ấm */
--accent-primary: #d97757;
--accent-hover: #c26847;
--accent-pressed: #a35b42;
--accent-light: rgba(217, 119, 87, 0.15);

/* Backgrounds - Tối sâu */
--bg-app: #0b0c0e;        /* App shell */
--bg-surface: #111214;     /* Cards, panels */
--bg-elevated: #141518;    /* Modals, popovers */
--bg-input: rgba(255, 255, 255, 0.03);
```

#### Text Colors
```css
--text-primary: #f3efe9;   /* Headings, body */
--text-secondary: #a8a29e; /* Captions, labels */
--text-tertiary: #666;     /* Disabled, placeholders */
--text-inverse: #0b0c0e;   /* Text on accent bg */
```

#### Semantic Colors
```css
--success: #22c55e;
--success-bg: rgba(34, 197, 94, 0.1);

--warning: #f59e0b;
--warning-bg: rgba(245, 158, 11, 0.1);

--error: #ef4444;
--error-bg: rgba(239, 68, 68, 0.1);

--info: #3b82f6;
--info-bg: rgba(59, 130, 246, 0.1);
```

#### Borders & Dividers
```css
--border-subtle: rgba(255, 255, 255, 0.05);
--border-default: rgba(255, 255, 255, 0.08);
--border-strong: rgba(255, 255, 255, 0.15);
--border-accent: rgba(217, 119, 87, 0.5);
```

### 2.2 Typography

#### Font Stack
```css
--font-sans: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
--font-mono: "JetBrains Mono", "Consolas", monospace;
```

#### Type Scale
```css
/* Display */
--text-display: 40px / 1.1 / 800;  /* Hero titles */

/* Headings */
--text-h1: 28px / 1.2 / 700;       /* Page titles */
--text-h2: 20px / 1.3 / 600;       /* Section titles */
--text-h3: 16px / 1.4 / 600;       /* Card titles */

/* Body */
--text-base: 14px / 1.5 / 400;     /* Default text */
--text-sm: 12px / 1.4 / 400;       /* Captions */
--text-xs: 10px / 1.3 / 500;       /* Labels, badges */

/* Code */
--text-code: 13px / 1.6 / 400;     /* Monospace */
```

#### Usage Rules
- **Headings:** Không dùng ALL CAPS cho h1/h2 (chỉ dùng cho labels/badges)
- **Line height:** Body text 1.5-1.6, headings 1.1-1.3
- **Letter spacing:** Headings -0.02em, labels +0.05em
- **Font weight:** Regular 400, Medium 500, Semibold 600, Bold 700, Extrabold 800

### 2.3 Spacing System

#### Base Unit: 4px
```css
--space-1: 4px;
--space-2: 8px;
--space-3: 12px;
--space-4: 16px;
--space-5: 20px;
--space-6: 24px;
--space-8: 32px;
--space-10: 40px;
--space-12: 48px;
--space-16: 64px;
```

#### Usage
- **Component padding:** 12px (compact), 16px (default), 24px (spacious)
- **Stack gap:** 8px (tight), 12px (default), 20px (loose)
- **Section margin:** 24px (default), 32px (large)

### 2.4 Border Radius

```css
--radius-sm: 6px;   /* Buttons, inputs */
--radius-md: 10px;  /* Cards, small panels */
--radius-lg: 14px;  /* Large cards */
--radius-xl: 18px;  /* Modals, hero sections */
--radius-full: 9999px; /* Pills, avatars */
```

### 2.5 Shadows

```css
/* Elevation levels */
--shadow-sm: 0 2px 8px rgba(0, 0, 0, 0.1);
--shadow-md: 0 4px 16px rgba(0, 0, 0, 0.15);
--shadow-lg: 0 8px 24px rgba(0, 0, 0, 0.2);
--shadow-xl: 0 16px 48px rgba(0, 0, 0, 0.3);

/* Accent glow */
--shadow-accent: 0 4px 20px rgba(217, 119, 87, 0.3);
--shadow-accent-strong: 0 8px 32px rgba(217, 119, 87, 0.5);
```

---

## 3. Component Specifications

### 3.1 Buttons

#### Variants

**Primary (Accent)**
```css
.btn-primary {
  background: linear-gradient(135deg, #d97757 0%, #c26847 100%);
  color: #fff;
  border: none;
  padding: 10px 20px;
  border-radius: 10px;
  font-weight: 600;
  box-shadow: var(--shadow-accent);
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}

.btn-primary:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-accent-strong);
}

.btn-primary:active {
  transform: translateY(0);
}
```

**Secondary**
```css
.btn-secondary {
  background: rgba(255, 255, 255, 0.06);
  color: var(--text-primary);
  border: 1px solid var(--border-default);
  padding: 10px 20px;
  border-radius: 10px;
  font-weight: 500;
}

.btn-secondary:hover {
  background: rgba(255, 255, 255, 0.1);
  border-color: var(--border-strong);
}
```

**Ghost**
```css
.btn-ghost {
  background: transparent;
  color: var(--text-secondary);
  border: none;
  padding: 8px 16px;
}

.btn-ghost:hover {
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.05);
}
```

**Danger**
```css
.btn-danger {
  background: var(--error);
  color: #fff;
  border: none;
}

.btn-danger:hover {
  background: #dc2626;
}
```

#### Sizes
```css
.btn-sm { padding: 6px 12px; font-size: 12px; }
.btn-md { padding: 10px 20px; font-size: 14px; } /* default */
.btn-lg { padding: 14px 28px; font-size: 16px; }
```

#### States
- **Disabled:** `opacity: 0.5; cursor: not-allowed;`
- **Loading:** Spinner icon + disabled state
- **Icon only:** Square aspect ratio, centered icon

### 3.2 Inputs

#### Text Input
```css
.input {
  width: 100%;
  padding: 10px 14px;
  background: var(--bg-input);
  border: 1px solid var(--border-default);
  border-radius: 10px;
  color: var(--text-primary);
  font-size: 14px;
  transition: all 0.2s;
}

.input:focus {
  outline: none;
  border-color: var(--accent-primary);
  background: rgba(255, 255, 255, 0.05);
  box-shadow: 0 0 0 3px rgba(217, 119, 87, 0.1);
}

.input::placeholder {
  color: var(--text-tertiary);
}

.input:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
```

#### Input with Label
```html
<div class="input-group">
  <label for="name">Tên dự án</label>
  <input id="name" type="text" placeholder="Nhập tên..." />
  <span class="input-hint">Tối đa 64 ký tự</span>
</div>
```

```css
.input-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.input-group label {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
}

.input-hint {
  font-size: 12px;
  color: var(--text-tertiary);
}

.input-group.error .input {
  border-color: var(--error);
}

.input-group.error .input-hint {
  color: var(--error);
}
```

### 3.3 Cards

```css
.card {
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  border-radius: 14px;
  padding: 20px;
  transition: all 0.2s;
}

.card:hover {
  border-color: var(--border-strong);
  box-shadow: var(--shadow-md);
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.card-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.card-body {
  color: var(--text-secondary);
  line-height: 1.6;
}
```

### 3.4 Modals

```css
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.7);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
  animation: fadeIn 0.2s;
}

.modal-content {
  background: var(--bg-elevated);
  border: 1px solid var(--border-default);
  border-radius: 18px;
  width: 90%;
  max-width: 560px;
  max-height: 90vh;
  overflow: hidden;
  box-shadow: var(--shadow-xl);
  animation: slideUp 0.3s cubic-bezier(0.16, 1, 0.3, 1);
}

.modal-header {
  padding: 20px 24px;
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.modal-body {
  padding: 24px;
  overflow-y: auto;
  max-height: calc(90vh - 140px);
}

.modal-footer {
  padding: 16px 24px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  gap: 12px;
  justify-content: flex-end;
}

@keyframes fadeIn {
  from { opacity: 0; }
  to { opacity: 1; }
}

@keyframes slideUp {
  from {
    opacity: 0;
    transform: translateY(20px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}
```

### 3.5 Toast Notifications

```css
.toast {
  position: fixed;
  bottom: 24px;
  right: 24px;
  background: var(--bg-elevated);
  border: 1px solid var(--border-default);
  border-radius: 12px;
  padding: 14px 18px;
  min-width: 300px;
  max-width: 420px;
  box-shadow: var(--shadow-lg);
  display: flex;
  align-items: center;
  gap: 12px;
  animation: slideInRight 0.3s cubic-bezier(0.16, 1, 0.3, 1);
  z-index: 2000;
}

.toast-success {
  border-left: 3px solid var(--success);
}

.toast-error {
  border-left: 3px solid var(--error);
}

.toast-warning {
  border-left: 3px solid var(--warning);
}

.toast-info {
  border-left: 3px solid var(--info);
}

@keyframes slideInRight {
  from {
    opacity: 0;
    transform: translateX(100px);
  }
  to {
    opacity: 1;
    transform: translateX(0);
  }
}
```

### 3.6 Loading States

#### Skeleton
```css
.skeleton {
  background: linear-gradient(
    90deg,
    rgba(255, 255, 255, 0.03) 25%,
    rgba(255, 255, 255, 0.08) 50%,
    rgba(255, 255, 255, 0.03) 75%
  );
  background-size: 200% 100%;
  animation: shimmer 1.5s infinite;
  border-radius: 8px;
}

@keyframes shimmer {
  0% { background-position: -200% 0; }
  100% { background-position: 200% 0; }
}
```

#### Spinner
```html
<svg class="spinner" viewBox="0 0 24 24">
  <circle cx="12" cy="12" r="10"
    stroke="currentColor"
    stroke-width="3"
    fill="none"
    stroke-dasharray="60"
    stroke-dashoffset="20"
    stroke-linecap="round" />
</svg>
```

```css
.spinner {
  width: 20px;
  height: 20px;
  animation: spin 1s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}
```

---

## 4. Layout Patterns

### 4.1 Start Screen Layout

```
┌─────────────────────────────────────────┐
│  [Drag area]                            │ 26px
├─────────────────────────────────────────┤
│                                         │
│  [Logo + Title]                         │ 80px
│                                         │
├─────────────────────────────────────────┤
│  [Primary Actions Grid]                 │ 80px
├─────────────────────────────────────────┤
│                                         │
│  ┌─────────────┐  ┌─────────────┐      │
│  │  Recent     │  │  Quick      │      │
│  │  Projects   │  │  Actions    │      │
│  │             │  │             │      │
│  └─────────────┘  └─────────────┘      │
│                                         │
├─────────────────────────────────────────┤
│  [Footer]                               │ 40px
└─────────────────────────────────────────┘
```

**Spacing:**
- Outer padding: 16px
- Section gap: 20px
- Grid columns: 1fr 1fr (equal width)

### 4.2 Editor Layout

```
┌─────────────────────────────────────────┐
│  [Ribbon Tabs + Window Controls]        │ 32px
├─────────────────────────────────────────┤
│  [Ribbon Panel]                         │ 64px
├─────────────────────────────────────────┤
│  ┌──────────────┬────────────────────┐  │
│  │              │                    │  │
│  │   Media      │   Text Editor      │  │
│  │   (45%)      │   (55%)            │  │
│  │              │                    │  │
│  └──────────────┴────────────────────┘  │
└─────────────────────────────────────────┘
```

**Spacing:**
- No outer padding (full bleed)
- Ribbon groups: 20px padding, 8px gap
- Editor cells: 12px padding

### 4.3 Modal Sizes

```css
/* Small - Confirmations */
.modal-sm { max-width: 400px; }

/* Medium - Forms */
.modal-md { max-width: 560px; }

/* Large - Complex forms, settings */
.modal-lg { max-width: 720px; }

/* Full - Image preview, crop tool */
.modal-full {
  width: 95vw;
  height: 95vh;
  max-width: none;
  max-height: none;
}
```

---

## 5. Animation Guidelines

### 5.1 Timing Functions

```css
/* Ease out - Entrances */
--ease-out: cubic-bezier(0, 0, 0.2, 1);

/* Ease in - Exits */
--ease-in: cubic-bezier(0.4, 0, 1, 1);

/* Ease in-out - Movements */
--ease-in-out: cubic-bezier(0.4, 0, 0.2, 1);

/* Spring - Playful interactions */
--spring: cubic-bezier(0.16, 1, 0.3, 1);
```

### 5.2 Duration Scale

```css
--duration-fast: 150ms;    /* Hover, focus */
--duration-base: 200ms;    /* Default transitions */
--duration-slow: 300ms;    /* Modals, drawers */
--duration-slower: 500ms;  /* Page transitions */
```

### 5.3 Common Animations

**Fade In**
```css
@keyframes fadeIn {
  from { opacity: 0; }
  to { opacity: 1; }
}
```

**Slide Up**
```css
@keyframes slideUp {
  from {
    opacity: 0;
    transform: translateY(20px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
```

**Scale In**
```css
@keyframes scaleIn {
  from {
    opacity: 0;
    transform: scale(0.95);
  }
  to {
    opacity: 1;
    transform: scale(1);
  }
}
```

### 5.4 Hover Effects

```css
/* Lift */
.card:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-lg);
}

/* Glow */
.btn-primary:hover {
  box-shadow: 0 0 0 4px rgba(217, 119, 87, 0.2);
}

/* Scale */
.icon-button:hover {
  transform: scale(1.1);
}
```

---

## 6. Accessibility

### 6.1 Focus Indicators

```css
/* Default focus ring */
*:focus-visible {
  outline: 2px solid var(--accent-primary);
  outline-offset: 2px;
}

/* Custom focus for buttons */
.btn:focus-visible {
  outline: none;
  box-shadow: 0 0 0 3px rgba(217, 119, 87, 0.4);
}
```

### 6.2 Color Contrast

**Minimum ratios (WCAG AA):**
- Normal text (14px): 4.5:1
- Large text (18px+): 3:1
- UI components: 3:1

**Current palette compliance:**
- ✅ `#f3efe9` on `#0b0c0e`: 14.2:1 (AAA)
- ✅ `#a8a29e` on `#0b0c0e`: 7.8:1 (AAA)
- ⚠️ `#666` on `#0b0c0e`: 4.1:1 (AA large text only)

### 6.3 Keyboard Navigation

**Tab order:**
1. Primary actions
2. Secondary actions
3. Form inputs (top to bottom)
4. List items
5. Footer links

**Shortcuts:**
- `Ctrl+N`: New project
- `Ctrl+O`: Open project
- `Ctrl+S`: Save
- `Ctrl+R`: Run generator
- `Esc`: Close modal/cancel

### 6.4 Screen Reader Support

```html
<!-- Button with icon -->
<button aria-label="Đóng cửa sổ">
  <svg aria-hidden="true">...</svg>
</button>

<!-- Loading state -->
<div role="status" aria-live="polite">
  Đang tải dự án...
</div>

<!-- Error message -->
<div role="alert" aria-live="assertive">
  Lỗi: Không thể lưu file
</div>
```

---

## 7. Responsive Behavior

### 7.1 Breakpoints

```css
/* Desktop app - không cần mobile breakpoints */
/* Nhưng cần handle window resize */

@media (max-width: 1200px) {
  /* Compact ribbon */
  .ribbon-group { padding: 0 12px; }
}

@media (max-width: 900px) {
  /* Stack editor columns */
  .editor-sheet {
    grid-template-columns: 1fr;
  }
}

@media (max-height: 700px) {
  /* Reduce vertical spacing */
  .ribbon-panel { min-height: 60px; }
}
```

### 7.2 Minimum Window Size

```javascript
// electron/main.ts
const mainWindow = new BrowserWindow({
  width: 1200,
  height: 800,
  minWidth: 900,
  minHeight: 600,
});
```

---

## 8. Icon System

### 8.1 Icon Library

**Recommended:** Lucide Icons (React)
- Consistent stroke width (2px)
- 24x24 base size
- Tree-shakeable

```bash
npm install lucide-react
```

```tsx
import { Plus, Folder, Settings } from 'lucide-react';

<Plus size={16} strokeWidth={2.5} />
```

### 8.2 Icon Sizes

```css
--icon-xs: 12px;  /* Inline with text */
--icon-sm: 16px;  /* Buttons, inputs */
--icon-md: 20px;  /* Default */
--icon-lg: 24px;  /* Large buttons */
--icon-xl: 32px;  /* Hero sections */
```

### 8.3 Icon Colors

```css
/* Match text color by default */
.icon { color: currentColor; }

/* Semantic colors */
.icon-success { color: var(--success); }
.icon-error { color: var(--error); }
.icon-warning { color: var(--warning); }
.icon-muted { color: var(--text-tertiary); }
```

---

## 9. Implementation Checklist

### Phase 1: Foundation (Tuần 1)
- [ ] Setup design tokens (CSS variables)
- [ ] Create base components (Button, Input, Card)
- [ ] Implement toast notification system
- [ ] Add loading skeletons
- [ ] Setup icon library

### Phase 2: Refactor (Tuần 2)
- [ ] Refactor Start Screen với new components
- [ ] Compact Editor Ribbon
- [ ] Split AI Settings modal thành tabs
- [ ] Improve error handling

### Phase 3: Polish (Tuần 3)
- [ ] Add animations (Framer Motion)
- [ ] Implement focus indicators
- [ ] Add empty state illustrations
- [ ] Improve hover effects

### Phase 4: Optimize (Tuần 4)
- [ ] Code splitting
- [ ] Virtualize long lists
- [ ] Image optimization
- [ ] Performance profiling

---

## 10. Resources

### Design Tools
- **Figma:** Mockups & prototypes
- **Coolors:** Color palette generator
- **Type Scale:** Typography calculator

### Code Libraries
- **Lucide Icons:** Icon system
- **Framer Motion:** Animations
- **React Hot Toast:** Notifications
- **React Window:** Virtualization

### References
- [Radix UI](https://www.radix-ui.com/) - Accessible primitives
- [Shadcn/ui](https://ui.shadcn.com/) - Component examples
- [WCAG 2.1](https://www.w3.org/WAI/WCAG21/quickref/) - Accessibility guidelines

---

**Maintained by:** MK Studio Team
**Questions?** Check `docs/UI-ASSESSMENT.md` for detailed analysis
