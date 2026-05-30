# Pixel Theme Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rename the pixel art theme layer, reduce legacy CSS overrides at the source, and prepare a safe cleanup inventory without changing the approved pixel art visual language.

**Architecture:** Keep the two-layer CSS architecture: `tokens.css` owns semantic values and `pixel-theme.css` owns final pixel-art cascade behavior. Cleanup moves obvious legacy gradients, blur, and fixed radii out of `index.css` so the theme layer can be thinner without risky token renames. Repo hygiene is inventory-only until the user confirms deletion groups.

**Tech Stack:** Electron + React + Vite + vanilla CSS, PowerShell/Bash commands, Playwright MCP for visual spot checks.

---

## File Structure

**Rename/Create**
- Rename `app_desktop/src/styles/pixel-overrides.css` → `app_desktop/src/styles/pixel-theme.css`
  - Responsibility: final MK Studio pixel art theme layer: radius lock, no blur, scanlines, pixel cursor, font application, startup/card/button hardening.

**Modify**
- `app_desktop/src/main.tsx`
  - Update CSS import from `pixel-overrides.css` to `pixel-theme.css`.
- `app_desktop/src/styles/pixel-theme.css`
  - Update header comment.
  - Remove or weaken override rules after equivalent rules are fixed in source CSS.
- `app_desktop/src/styles/index.css`
  - Replace legacy gradients, blur, and non-circle fixed radii at source.
- `app_desktop/src/components/ui/Skeleton.css`
  - Confirm only `pixel-pulse` remains.
- `app_desktop/src/components/ui/Spinner.css`
  - Confirm only `spin` remains and uses `steps()`.
- `app_desktop/src/components/ui/Tabs.css`
  - Remove `fadeIn` animation from `.tabs-content` and delete `@keyframes fadeIn` if no longer used.
- `app_desktop/src/components/ui/Toast.css`
  - Delete unused `slideInRight` / `slideOutRight` keyframes if Sonner does not reference them.
- `docs/superpowers/specs/2026-05-30-pixel-theme-cleanup-design.md`
  - Already written; do not alter unless implementation reveals mismatch.

**Inventory only**
- `git status --short`
  - Classify deleted/untracked repo files into: keep / delete after confirmation / out-of-scope.

---

### Task 1: Rename pixel theme layer

**Files:**
- Rename: `app_desktop/src/styles/pixel-overrides.css` → `app_desktop/src/styles/pixel-theme.css`
- Modify: `app_desktop/src/main.tsx`

- [ ] **Step 1: Rename the CSS file**

Run from repo root:

```bash
mv app_desktop/src/styles/pixel-overrides.css app_desktop/src/styles/pixel-theme.css
```

Expected: file exists at `app_desktop/src/styles/pixel-theme.css`, and `pixel-overrides.css` no longer exists.

- [ ] **Step 2: Update the import in `main.tsx`**

Replace this line:

```ts
import "./styles/pixel-overrides.css";
```

with:

```ts
import "./styles/pixel-theme.css";
```

- [ ] **Step 3: Update the CSS header comment**

At the top of `app_desktop/src/styles/pixel-theme.css`, replace the opening comment with:

```css
/**
 * pixel-theme.css — MK Studio Pixel Art Theme Layer.
 * Import after index.css in main.tsx so it wins cascade order.
 *
 * This is not a temporary patch file: it is the final pixel-art skin layer.
 * tokens.css owns semantic values; this layer owns global pixel behavior:
 * radius lock, no blur, scanline overlay, pixel cursor, press states, and
 * targeted pixel typography.
 *
 * Body + input keep IBM Plex Sans. Do not disable smoothing globally: Vietnamese
 * text must remain smooth and readable.
 */
```

- [ ] **Step 4: Build renderer**

Run:

```bash
cd app_desktop
npm run renderer:build
```

Expected: Vite build succeeds. The output includes `✓ built`.

---

### Task 2: Move obvious legacy gradient/blur fixes into `index.css`

**Files:**
- Modify: `app_desktop/src/styles/index.css`
- Modify after source cleanup: `app_desktop/src/styles/pixel-theme.css`

- [ ] **Step 1: Replace soft gradient surfaces with solid tokens in `index.css`**

Apply these replacements in `app_desktop/src/styles/index.css`:

```css
.preview-block {
  background: var(--bg-surface);
}

.preview-image-mock {
  background: var(--bg-surface);
}

.editor-sheet-cell.selected::before {
  background: var(--accent-primary);
}

.action-card-hero.primary-btn {
  background: var(--accent-primary);
}

.action-card-hero.primary-btn:hover {
  background: var(--accent-hover);
}

.bootstrap-progress-fill,
.ribbon-agent-pill .ribbon-progress-bar::-webkit-progress-value,
.ribbon-agent-pill .ribbon-progress-bar::-moz-progress-bar {
  background: var(--accent-primary);
}
```

Expected: no `linear-gradient(...)` remains for the selectors listed above.

- [ ] **Step 2: Replace settings section gradients with solid pixel surface**

In `app_desktop/src/styles/index.css`, change `.settings-section-card` background from gradient + translucent value to:

```css
background: var(--bg-surface);
```

Change `.ai-settings-memory-section` background from gradient + translucent value to:

```css
background: var(--surface-accent-soft);
```

Expected: settings cards still have border/hover; no soft gradient remains there.

- [ ] **Step 3: Replace `backdrop-filter: blur(...)` in `index.css` with `none`**

For these selectors, change `backdrop-filter: blur(...)` to `backdrop-filter: none`:

```css
.modal-overlay
.app-header
.editor-sheet-head
.status-tag
.row-run-button
.mini-action-btn
.crop-import-folder-overlay
.frame-context-menu
```

If a selector already has `backdrop-filter: none`, leave it.

Expected grep command returns no `blur(` matches in `app_desktop/src/styles/index.css`:

```bash
rg "backdrop-filter:\s*blur" app_desktop/src/styles/index.css
```

- [ ] **Step 4: Normalize non-circle fixed radii in touched source selectors**

For selectors touched in Steps 1-3, replace fixed non-circle radii with `0` or remove the property. Do not alter `999px`/`50%` radii used for status dots, scrollbar thumbs, or avatar-like circles.

Example replacements:

```css
.preview-container {
  border-radius: 0;
}

.tool-card {
  border-radius: 0;
}

.download-crop-mode-switch button {
  border-radius: 0;
}
```

Expected: no newly touched selector relies on `pixel-theme.css` just to square a non-circle radius.

- [ ] **Step 5: Thin duplicate flatten-gradient rules from `pixel-theme.css`**

After `index.css` source fixes, remove selectors from the `background-image: none !important` block only when the source now has solid `background:` and no gradient:

```css
.preview-block,
.preview-image-mock,
.settings-section-card,
.bootstrap-progress-fill,
.ribbon-agent-pill .ribbon-progress-bar,
.action-card-hero.primary-btn,
.action-card-hero.primary-btn:hover,
```

Keep `.btn-primary` in the theme layer only if `Button.css` still needs backup protection; otherwise remove it too after verifying `Button.css` uses solid background.

Expected: `pixel-theme.css` is shorter and still contains scanline/cursor/font/shape rules.

- [ ] **Step 6: Build renderer**

Run:

```bash
cd app_desktop
npm run renderer:build
```

Expected: Vite build succeeds.

- [ ] **Step 7: Build desktop**

Run:

```bash
cd app_desktop
npm run desktop:build
```

Expected: renderer build succeeds and `tsc -p tsconfig.electron.json` exits without errors.

---

### Task 3: Tỉa dead keyframes and component CSS leftovers

**Files:**
- Modify: `app_desktop/src/components/ui/Skeleton.css`
- Modify: `app_desktop/src/components/ui/Spinner.css`
- Modify: `app_desktop/src/components/ui/Tabs.css`
- Modify: `app_desktop/src/components/ui/Toast.css`

- [ ] **Step 1: Verify Skeleton only uses `pixel-pulse`**

`app_desktop/src/components/ui/Skeleton.css` should contain this shape:

```css
.skeleton {
  background: var(--bg-hover);
  animation: pixel-pulse 1s steps(2, end) infinite;
}

@keyframes pixel-pulse {
  0% { opacity: 0.45; }
  50% { opacity: 0.9; }
  100% { opacity: 0.45; }
}
```

Remove any remaining `@keyframes shimmer` or `background-size: 200% 100%` if present.

- [ ] **Step 2: Verify Spinner only uses stepped spin**

`app_desktop/src/components/ui/Spinner.css` should contain:

```css
.spinner {
  animation: spin 1s steps(8, end) infinite;
  color: currentColor;
}
```

Keep `@keyframes spin`. Do not add a new spinner style.

- [ ] **Step 3: Remove Tabs fade animation if unused**

In `app_desktop/src/components/ui/Tabs.css`, change:

```css
.tabs-content {
  padding: var(--space-4) var(--space-2);
  animation: fadeIn var(--duration-base) var(--ease-out);
}
```

to:

```css
.tabs-content {
  padding: var(--space-4) var(--space-2);
}
```

Then delete the local `@keyframes fadeIn` block from `Tabs.css`.

Expected: app still uses the global `fadeIn` in `index.css` where needed; Tabs no longer carry their own reveal animation.

- [ ] **Step 4: Remove unused Toast animation keyframes**

In `app_desktop/src/components/ui/Toast.css`, delete:

```css
@keyframes slideInRight { ... }
@keyframes slideOutRight { ... }
```

Keep the Sonner override block:

```css
[data-sonner-toaster] { ... }
[data-sonner-toast] { ... }
[data-sonner-toast] [data-title] { ... }
```

Expected: no visible change, because Sonner controls its own animation.

- [ ] **Step 5: Build renderer**

Run:

```bash
cd app_desktop
npm run renderer:build
```

Expected: Vite build succeeds.

---

### Task 4: Playwright visual spot check after cleanup

**Files:**
- No source edits unless the check finds a regression.

- [ ] **Step 1: Start Vite renderer dev server**

Run:

```bash
cd app_desktop
npm run renderer:dev
```

Expected: Vite reports a local URL such as `http://127.0.0.1:5173/`. If ports are taken, use the URL Vite prints.

- [ ] **Step 2: Open start screen in Playwright**

Navigate to the Vite URL.

Expected DOM facts:

```json
{
  "title": "MK Studio",
  "theme": "dark",
  "rootChildrenAtLeast": 1,
  "consoleErrors": 0
}
```

- [ ] **Step 3: Verify dark pixel computed styles**

Evaluate:

```js
() => {
  const cs = (el, pseudo) => getComputedStyle(el, pseudo);
  const card = document.querySelector('.action-card-hero.primary-btn');
  return {
    theme: document.documentElement.getAttribute('data-theme'),
    cardRadius: cs(card).borderRadius,
    cardShadow: cs(card).boxShadow,
    scanline: cs(document.body, '::after').backgroundImage,
    cursor: cs(document.documentElement).cursor
  };
}
```

Expected:

```json
{
  "theme": "dark",
  "cardRadius": "0px",
  "cardShadowIncludes": "2px 2px 0px",
  "scanlineNotNone": true,
  "cursorIncludesDataImage": true
}
```

- [ ] **Step 4: Toggle light theme and verify light pixel styles**

Click `button.theme-toggle-btn`, then evaluate:

```js
() => {
  const cs = (el, pseudo) => getComputedStyle(el, pseudo);
  const card = document.querySelector('.action-card-hero.primary-btn');
  return {
    theme: document.documentElement.getAttribute('data-theme'),
    cardShadow: cs(card).boxShadow,
    scanline: cs(document.body, '::after').backgroundImage
  };
}
```

Expected:

```json
{
  "theme": "light",
  "cardShadowIncludes": "rgba(45, 42, 38, 0.85)",
  "scanlineNotNone": true
}
```

- [ ] **Step 5: Stop dev server and delete temporary artifacts**

Delete only temporary Playwright screenshots/logs created during this check. Do not delete source files.

---

### Task 5: Working tree hygiene inventory (no deletion yet)

**Files:**
- No source edits.

- [ ] **Step 1: Capture current status**

Run:

```bash
cd "D:/MK Studio v1 - Copy"
git status --short
```

- [ ] **Step 2: Classify UI cleanup files**

Classify as **keep / include in UI cleanup commit**:

```text
app_desktop/src/styles/pixel-theme.css
app_desktop/src/styles/tokens.css
app_desktop/src/styles/ui-scale.css
app_desktop/src/main.tsx
app_desktop/src/components/ErrorBoundary.css
app_desktop/src/components/ui/Button.css
app_desktop/src/components/ui/Card.css
app_desktop/src/components/ui/Input.css
app_desktop/src/components/ui/Skeleton.css
app_desktop/src/components/ui/Spinner.css
app_desktop/src/components/ui/Tabs.css
app_desktop/src/components/ui/Toast.css
docs/superpowers/specs/2026-05-30-pixel-theme-cleanup-design.md
docs/superpowers/plans/2026-05-30-pixel-theme-cleanup.md
```

- [ ] **Step 3: Classify out-of-scope files**

Any modified backend/narration/settings files are **out of scope** for this UI cleanup. Do not edit them in this task.

- [ ] **Step 4: Classify deletion candidates**

Create a text-only report for the user with groups:

```text
Deletion candidates needing user confirmation:
- .kiro/specs/remove-legacy-pipeline/*
- README.md / START-HERE.md if the user confirms these were intentionally removed
- requirements*.txt / run.bat if user confirms launcher/dependency files are obsolete
- docs legacy analysis files if user confirms docs were moved to docs/analysis or superseded

Do not delete automatically.
```

- [ ] **Step 5: Ask for deletion confirmation**

Ask the user to choose groups to delete. Do not call `rm`, `Remove-Item`, or `git clean` until they confirm.

---

## Self-Review

**Spec coverage:**
- Rename theme layer: Task 1.
- Legacy gradient/blur/radius source cleanup: Task 2.
- Component CSS dead rules: Task 3.
- Playwright visual verification: Task 4.
- Working tree hygiene inventory without deletion: Task 5.

**Placeholder scan:**
- No `TBD`, `TODO`, or vague implementation steps remain.
- Destructive deletion is explicitly gated behind user confirmation.

**Consistency:**
- New theme file name is consistently `pixel-theme.css`.
- Build commands all run from `app_desktop`.
- No deep token rename is included, matching spec non-goals.
