# Đánh giá Giao diện MK Studio v1

**Ngày đánh giá:** 2026-03-26
**Phạm vi:** Frontend (Electron + React + Vite)

---

## 1. Tổng quan Hiện trạng

### 1.1 Kiến trúc UI
- **Framework:** Electron + React 18 + TypeScript + Vite
- **Styling:** CSS thuần (không dùng framework như Tailwind/MUI)
- **Theme:** Dark mode với accent màu cam (#d97757)
- **Layout:** Dual-view (Start Screen + Editor Workspace)

### 1.2 Màu sắc & Typography
```css
--mk-accent: #d97757 (cam đất)
--bg-dark-deep: #0b0c0e (nền tối sâu)
--bg-dark-surface: #111214
--bg-dark-panel: #141518
--text-primary: #f3efe9 (trắng ấm)
--text-secondary: #a8a29e (xám)
--font-family: "Segoe UI", system-ui
```

**Đánh giá:**
- ✅ Palette nhất quán, tông ấm phù hợp với creative tool
- ✅ Contrast đủ cho accessibility (text trắng trên nền tối)
- ⚠️ Thiếu màu semantic (success/warning/error) rõ ràng
- ⚠️ Font system mặc định, chưa có character riêng

---

## 2. Phân tích từng Màn hình

### 2.1 Start Screen (`StartScreenPage.tsx`)

#### Điểm mạnh:
1. **Layout rõ ràng:**
   - Hero section với 2 CTA chính (Dự án mới / Mở dự án)
   - Grid 2 cột: Recent Projects + Tools
   - Drag strip ở trên cùng (Windows-style)

2. **Visual hierarchy tốt:**
   - Logo + brand title nổi bật
   - Action cards có icon SVG inline
   - Recent list với path formatting thông minh

3. **Accessibility:**
   - Proper ARIA labels (`aria-labelledby`, `role="dialog"`)
   - Keyboard navigation support
   - Focus trap trong modal

#### Điểm yếu:
1. **Thiếu visual feedback:**
   - Không có loading skeleton khi fetch data
   - Empty state đơn giản (chỉ text)
   - Không có animation khi hover/click

2. **Modal "Tạo dự án" phức tạp:**
   - Form có 3 fields + inline story context creation
   - UX flow không mượt (phải click "Mới" → nhập → "Thêm")
   - Validation error hiển thị ở banner dưới cùng (xa input)

3. **Tool section chưa tối ưu:**
   - Tool cards không clickable (trừ download/crop)
   - Badge "Toàn cục/Theo ngữ cảnh" không rõ ý nghĩa
   - Thiếu visual cue cho disabled state (crop khi chưa có session)

#### Code issues:
```typescript
// Hardcoded fallback tools - nên load từ backend
const FALLBACK_TOOLS: ToolItem[] = [
  { id: "ai-settings", title: "Cài đặt AI", kind: "global" },
  // ...
];

// Path formatting có thể gây confusion
function formatProjectPath(path: string) {
  // "G:\My Drive\..." → "G:\...\MK Studio v1"
  // User có thể không hiểu path đầy đủ
}
```

---

### 2.2 Editor Workspace (`EditorWorkspacePage.tsx`)

#### Điểm mạnh:
1. **Office-style Ribbon UI:**
   - Tabs: Home / Nhập / Công cụ / Cài đặt
   - Grouped actions với icons
   - Window controls tích hợp (minimize/maximize/close)

2. **Split-pane editor:**
   - Grid 2 cột: Media (45%) + Text (55%)
   - Sticky headers
   - Selected row highlight với accent color

3. **Real-time features:**
   - Auto-save với debounce
   - SSE event stream cho job progress
   - Frame-level status tracking

4. **Context menu:**
   - Right-click trên frame → process single frame
   - Conditional actions dựa trên state

#### Điểm yếu:
1. **Ribbon quá dày:**
   - Min-height 80px + tabs ~32px = 112px
   - Chiếm nhiều vertical space
   - Một số actions ít dùng (Import tab gần như trống)

2. **Editor sheet thiếu polish:**
   - Preview image không có zoom/pan
   - Text editor không có toolbar (bold/italic/undo)
   - Không có split view cho text_export preview

3. **AI Settings modal quá phức tạp:**
   - 300+ dòng code trong 1 component
   - Form có 10+ fields
   - Test connection UI không rõ ràng (nested results)
   - Manual model entry vs catalog loading gây confusion

4. **Performance concerns:**
   ```typescript
   // Re-render toàn bộ frames array khi 1 frame thay đổi
   setFrames((current) =>
     current.map((frame) =>
       frame.index === frameIndex ? { ...frame, text } : frame
     )
   );

   // Không có virtualization cho long frame list
   ```

5. **Status feedback yếu:**
   - Save text chỉ là "Lưu" / "Đang lưu..." / "Đã lưu" / "Lỗi"
   - Job progress không có visual progress bar
   - Frame errors hiển thị inline text (không có error boundary)

---

### 2.3 Download & Crop Modals

#### Điểm mạnh:
1. **Workflow rõ ràng:**
   - Download: Form → After download (choice)
   - Crop: Interactive canvas → Finalize

2. **Advanced features:**
   - Crop với AI suggestions
   - Blur areas với brush tool
   - Preview zoom/pan

3. **Session-based:**
   - Persistent state qua backend
   - Resume capability

#### Điểm yếu:
1. **Crop modal quá phức tạp:**
   - 1000+ dòng code
   - Canvas interaction logic lẫn với UI logic
   - Không tách thành sub-components

2. **UX không mượt:**
   - Không có onboarding/tutorial cho crop tool
   - Tooltip dài (CROP_TOOLTIP) khó đọc
   - Keyboard shortcuts không documented

3. **Visual feedback thiếu:**
   - AI suggest không có loading animation
   - Blur preview không real-time (phải finalize)

---

## 3. Design System Issues

### 3.1 Không có Component Library
- Buttons: 10+ variants (primary-btn, secondary-btn, ribbon-button, action-small-btn, ...)
- Inputs: Inline styles khác nhau
- Modals: Duplicate code (modal-overlay, modal-content, ...)

### 3.2 CSS Architecture
```
index.css: 2000+ dòng
├─ Global styles
├─ App shell
├─ Start screen (500+ dòng)
├─ Editor (800+ dòng)
├─ Modals (400+ dòng)
└─ Utilities
```

**Problems:**
- Không có CSS modules/scoped styles
- Class names dễ conflict
- Khó maintain khi scale

### 3.3 Responsive Design
- ⚠️ Không có mobile support (desktop-only app)
- ⚠️ Không có breakpoints cho window resize
- ⚠️ Fixed widths/heights nhiều nơi

---

## 4. Accessibility Audit

### ✅ Làm tốt:
- Semantic HTML (`<button>`, `<label>`, `<dialog>`)
- ARIA attributes (`aria-label`, `aria-modal`, `role`)
- Keyboard navigation (Tab, Enter, Escape)
- Focus management với `useDialogA11y` hook

### ⚠️ Cần cải thiện:
- Không có skip links
- Color contrast chưa test với WCAG AAA
- Không có screen reader testing
- Focus indicators mờ (default browser style)

---

## 5. Performance Analysis

### Bottlenecks:
1. **Large component re-renders:**
   - EditorWorkspacePage: 1400+ dòng, quản lý 20+ states
   - Mỗi keystroke trong text editor trigger re-render

2. **No code splitting:**
   - Bundle size lớn (chưa đo nhưng có thể >1MB)
   - Tất cả modals load cùng lúc

3. **Image loading:**
   - Không có lazy loading
   - Không có placeholder/blur-up
   - Không có image optimization

4. **Event stream:**
   - SSE connection luôn mở (có thể leak memory)
   - Không có reconnection logic rõ ràng

---

## 6. Gợi ý Cải thiện

### 6.1 Quick Wins (1-2 ngày)

#### A. Visual Polish
```css
/* Thêm transitions mượt hơn */
.action-card-hero {
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}

.action-card-hero:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(217, 119, 87, 0.2);
}

/* Loading skeleton */
.skeleton {
  background: linear-gradient(
    90deg,
    rgba(255,255,255,0.03) 25%,
    rgba(255,255,255,0.08) 50%,
    rgba(255,255,255,0.03) 75%
  );
  background-size: 200% 100%;
  animation: shimmer 1.5s infinite;
}
```

#### B. Error Handling
- Thêm toast notifications (thay vì banner)
- Error boundary cho từng section
- Retry button cho failed operations

#### C. Empty States
- Illustrations cho empty recent projects
- Onboarding checklist cho new users
- Sample project template

### 6.2 Medium Term (1 tuần)

#### A. Component Library
Tạo design system với:
```
src/components/ui/
├─ Button/
│  ├─ Button.tsx
│  ├─ Button.module.css
│  └─ variants: primary, secondary, ghost, danger
├─ Input/
├─ Modal/
├─ Card/
└─ Toast/
```

#### B. Refactor Editor
- Tách Ribbon thành component riêng
- Virtualize frame list (react-window)
- Memoize frame rows
- Debounce auto-save (đã có nhưng cần tune)

#### C. Improve Modals
- Wizard pattern cho "Tạo dự án" (steps)
- Tabs cho AI Settings (General / Models / Advanced)
- Crop tool: Toolbar riêng + canvas riêng

### 6.3 Long Term (2-4 tuần)

#### A. Design System Overhaul
**Option 1: Shadcn/ui**
- Radix UI primitives + Tailwind
- Copy-paste components (không phụ thuộc package)
- Accessibility built-in

**Option 2: Mantine**
- Rich component library
- Dark mode support
- TypeScript-first

**Option 3: Custom với CSS-in-JS**
- Styled-components hoặc Emotion
- Theme provider
- Scoped styles

#### B. Animation System
```typescript
// Framer Motion cho complex animations
import { motion } from 'framer-motion';

<motion.div
  initial={{ opacity: 0, y: 20 }}
  animate={{ opacity: 1, y: 0 }}
  exit={{ opacity: 0, y: -20 }}
  transition={{ duration: 0.3 }}
>
  {content}
</motion.div>
```

#### C. State Management
- Zustand hoặc Jotai (thay vì useState everywhere)
- Separate UI state vs server state
- React Query cho data fetching

#### D. Testing
- Vitest + React Testing Library
- Visual regression testing (Chromatic/Percy)
- E2E với Playwright

---

## 7. Mockups & Wireframes

### 7.1 Start Screen Redesign

**Current issues:**
- Tool section không rõ purpose
- Recent projects list đơn điệu
- Modal tạo dự án quá nhiều bước

**Proposed:**
```
┌─────────────────────────────────────────────┐
│  [Drag strip]          MK Studio            │
├─────────────────────────────────────────────┤
│                                             │
│              [Logo - lớn hơn]               │
│                MK Studio                    │
│         Tạo comic/manhwa với AI             │
│                                             │
│  ┌──────────────┐  ┌──────────────┐        │
│  │  📄 Dự án    │  │  📂 Mở       │        │
│  │     mới      │  │   dự án      │        │
│  └──────────────┘  └──────────────┘        │
│                                             │
│  ┌─────────────────────────────────────┐   │
│  │ Gần đây                         [⋮] │   │
│  ├─────────────────────────────────────┤   │
│  │ 📁 Project A                        │   │
│  │    G:\...\Projects\ProjectA         │   │
│  │    Sửa 2 giờ trước                  │   │
│  ├─────────────────────────────────────┤   │
│  │ 📁 Project B                        │   │
│  │    ...                              │   │
│  └─────────────────────────────────────┘   │
│                                             │
│  Quick Actions:                             │
│  [🔽 Tải ảnh]  [✂️ Cắt ảnh]  [⚙️ Cài đặt] │
│                                             │
└─────────────────────────────────────────────┘
```

**Changes:**
- Hero section lớn hơn, centered
- Recent projects có metadata (last modified, frame count)
- Quick actions ở dưới (không cần section riêng)
- Remove tool section (move vào editor)

### 7.2 Editor Ribbon Compact

**Current:** 112px height
**Proposed:** 64px height

```
┌─────────────────────────────────────────────────────┐
│ [Home] [Nhập] [Công cụ] [Cài đặt]    [─][□][✕]    │
├─────────────────────────────────────────────────────┤
│ [▶ Chạy] [⏸ Dừng] │ [+ Frame] [🗑️] │ [💾 Lưu]     │
└─────────────────────────────────────────────────────┘
```

**Changes:**
- Single row (không có label dưới icon)
- Icon 16px (thay vì 14px)
- Grouping với dividers
- Collapse ít dùng vào dropdown

### 7.3 AI Settings Modal Tabs

**Current:** Single long form
**Proposed:** Tabbed interface

```
┌─────────────────────────────────────────┐
│  Cài đặt AI                        [✕]  │
├─────────────────────────────────────────┤
│  [Kết nối] [Models] [Nâng cao]         │
├─────────────────────────────────────────┤
│  Tab "Kết nối":                         │
│  Provider: [OpenAI Compatible ▼]        │
│  Base URL: [https://...]                │
│  API Key:  [••••••••••]  [Test]         │
│                                         │
│  Preset: ○ Fast  ● Balanced  ○ Best    │
│                                         │
│  [✓] Connection OK                      │
├─────────────────────────────────────────┤
│              [Hủy]  [Lưu]               │
└─────────────────────────────────────────┘
```

### 7.4 Frame Editor Improvements

**Add:**
- Zoom controls cho preview image
- Text formatting toolbar (bold/italic)
- Split view cho text vs text_export
- Diff view khi AI generate

```
┌─────────────────────────────────────────┐
│  Media                │  Text           │
├───────────────────────┼─────────────────┤
│  [#1] [pending]       │  [B][I][U]      │
│                       │                 │
│  [Image preview]      │  [Text editor]  │
│  [🔍+ 🔍-]           │                 │
│                       │  ───────────    │
│  [▶ Chạy frame này]   │  [Export view]  │
└───────────────────────┴─────────────────┘
```

---

## 8. Technical Recommendations

### 8.1 Immediate Actions
1. **Extract components:**
   - `src/components/ui/Button.tsx`
   - `src/components/ui/Modal.tsx`
   - `src/components/ui/Input.tsx`

2. **Add loading states:**
   - Skeleton screens
   - Spinner components
   - Progress bars

3. **Improve error handling:**
   - Toast library (react-hot-toast)
   - Error boundaries
   - Retry logic

### 8.2 Architecture Changes
1. **State management:**
   ```typescript
   // Zustand store
   import create from 'zustand';

   const useEditorStore = create((set) => ({
     frames: [],
     selectedIndex: 0,
     setFrames: (frames) => set({ frames }),
     selectFrame: (index) => set({ selectedIndex: index }),
   }));
   ```

2. **Code splitting:**
   ```typescript
   // Lazy load modals
   const DownloadModal = lazy(() => import('./features/downloadCrop/DownloadModal'));
   const CropModal = lazy(() => import('./features/downloadCrop/CropModal'));
   ```

3. **Performance:**
   ```typescript
   // Virtualize long lists
   import { FixedSizeList } from 'react-window';

   <FixedSizeList
     height={600}
     itemCount={frames.length}
     itemSize={200}
   >
     {FrameRow}
   </FixedSizeList>
   ```

### 8.3 Design Tokens
```typescript
// src/styles/tokens.ts
export const tokens = {
  colors: {
    accent: '#d97757',
    accentHover: '#c26847',
    bg: {
      deep: '#0b0c0e',
      surface: '#111214',
      panel: '#141518',
    },
    text: {
      primary: '#f3efe9',
      secondary: '#a8a29e',
      muted: '#666',
    },
    semantic: {
      success: '#22c55e',
      warning: '#f59e0b',
      error: '#ef4444',
      info: '#3b82f6',
    },
  },
  spacing: {
    xs: '4px',
    sm: '8px',
    md: '12px',
    lg: '16px',
    xl: '24px',
  },
  radius: {
    sm: '8px',
    md: '12px',
    lg: '16px',
    xl: '24px',
  },
  typography: {
    fontFamily: '"Segoe UI", system-ui, -apple-system, sans-serif',
    fontSize: {
      xs: '10px',
      sm: '12px',
      base: '14px',
      lg: '16px',
      xl: '20px',
      '2xl': '28px',
    },
  },
};
```

---

## 9. Priority Matrix

### High Priority (Tuần 1-2)
- [ ] Tạo component library cơ bản (Button, Input, Modal)
- [ ] Refactor AI Settings modal (tabs)
- [ ] Add loading states & skeletons
- [ ] Improve error handling (toast)
- [ ] Compact ribbon UI

### Medium Priority (Tuần 3-4)
- [ ] Virtualize frame list
- [ ] Add animations (Framer Motion)
- [ ] Improve crop tool UX
- [ ] State management (Zustand)
- [ ] Code splitting

### Low Priority (Sau 1 tháng)
- [ ] Visual regression testing
- [ ] Accessibility audit đầy đủ
- [ ] Performance profiling
- [ ] Design system documentation
- [ ] Storybook setup

---

## 10. Kết luận

### Điểm mạnh tổng thể:
- ✅ Architecture rõ ràng, dễ navigate
- ✅ Dark theme nhất quán
- ✅ Accessibility cơ bản tốt
- ✅ Real-time features hoạt động

### Điểm yếu chính:
- ⚠️ Thiếu design system
- ⚠️ Components quá lớn (1000+ dòng)
- ⚠️ CSS không scalable
- ⚠️ Performance chưa optimize
- ⚠️ UX một số flows phức tạp

### Recommendation:
**Ưu tiên refactor từng phần nhỏ** thay vì rewrite toàn bộ:
1. Tuần 1: Component library + loading states
2. Tuần 2: Refactor modals
3. Tuần 3: Performance optimization
4. Tuần 4: Polish animations & transitions

Approach này giúp:
- Giữ được momentum development
- Test từng thay đổi riêng lẻ
- Không break existing features
- Team có thể review dễ hơn

---

**Người đánh giá:** Claude Code
**Tài liệu tham khảo:**
- `app_desktop/src/pages/start/StartScreenPage.tsx`
- `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`
- `app_desktop/src/styles/index.css`
- `app_desktop/src/features/downloadCrop/*.tsx`
