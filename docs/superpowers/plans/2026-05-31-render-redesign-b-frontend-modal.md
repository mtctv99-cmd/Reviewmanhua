# Render Redesign — Plan B: Frontend Modal 12 Tab + Wire Profile + Dọn Dẹp

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Viết lại modal Render thành layout CapCut-style: preview tĩnh trên + tabs hybrid + settings panel dưới + footer 3 nút. Đủ 12 tab (7 sáng đèn phase 1, 5 disabled badge "Sắp có"). Wire `RenderProfile` với backend Plan A: GET/POST `/render/profile`, gửi `profile` body khi render-video / render-full. Bỏ nút TTS riêng (gộp vào tab TTS), nút "ngoài" chạy thẳng + toast resume. Xóa `TtsModal.tsx` + `ModalContainers.tsx` (dead code).

**Phụ thuộc:** Plan A (backend `/render/profile` endpoint + service nhận profile body) đã merge và chạy. Plan này KHÔNG sửa backend.

**Architecture:**
- `RenderProfileTypes.ts` — type TS đối ứng pydantic schema từ Plan A.
- `useRenderProfileStore` — state container nội bộ modal (Zustand-style hoặc useReducer), live update setting → preview re-render < 16ms.
- `RenderPreviewCanvas` — vẽ tĩnh 1 frame: nền (blur/solid/image), ảnh chính (zoom đích nếu auto_zoom), logo overlay, subtitle preview (phase 2 placeholder).
- `RenderSettingsModal` — viết lại từ đầu: shell layout + 12 tab component nhỏ.
- `usePipelineJobs.ts` — `enqueueRenderVideo(profile?)` và `queueFullRender({ profile?, ... })` thêm option profile, spread vào body. Nút "ngoài" bỏ dialog continue/restart, gọi thẳng + `showToast.info("Đang tiếp tục từ bước…")`.
- Profile lifecycle: mở modal → GET `/render/profile` → store nhận default; user sửa → ephemeral trong store; "Lưu mặc định" → POST `/render/profile`; "Render ngay" → POST `/pipeline/render-video` body `{ profile: <ephemeral> }`; đóng modal → state ephemeral mất, lần sau lại GET global.

**Tech Stack:** React 18 · TypeScript · Vite · vitest. KHÔNG thêm dependency mới (dùng pattern store sẵn có trong repo nếu có; nếu không, useReducer + Context đủ).

**Spec nguồn:** `docs/superpowers/specs/2026-05-30-render-redesign-design.md` mục "Quyết định cốt lõi", "Kiến trúc tổng & dòng dữ liệu", "Phân kỳ phase".

**Phạm vi không làm:**
- Backend filter ffmpeg mới cho phase 2/3 — Plan A đã giữ logic phase 1.
- Per-project profile, preview động (play video / nghe TTS), timeline playout — spec đã loại.
- Sửa bug `${detail.total_frames}` ở `EditorWorkspaceModals.tsx:130` — verify thực tế cú pháp ĐÚNG (template literal nested), spec ghi nhầm. **Skip.**

---

## File Structure

### Tạo mới
- `app_desktop/src/features/render/RenderProfileTypes.ts` — type `RenderProfile` + sub-types đối ứng pydantic schema Plan A. Có default factory `createDefaultRenderProfile()`.
- `app_desktop/src/features/render/useRenderProfileStore.ts` — store + reducer + selector + hook `useRenderProfile()`. Patch nông từng block (`setTtsField`, `setAudioField`, ...).
- `app_desktop/src/features/render/RenderPreviewCanvas.tsx` — canvas/div tĩnh layered: bg → ảnh chính (frame được chọn) → logo → subtitle placeholder.
- `app_desktop/src/features/render/renderProfileApi.ts` — `getRenderProfile()`, `saveRenderProfile(profile)` gọi `/render/profile`.
- `app_desktop/src/features/render/tabs/TtsTab.tsx` — phase 1 sáng đèn.
- `app_desktop/src/features/render/tabs/AudioTab.tsx` — phase 1.
- `app_desktop/src/features/render/tabs/AnimationTab.tsx` — phase 1.
- `app_desktop/src/features/render/tabs/BackgroundTab.tsx` — phase 1 (chỉ mode=blur sáng, solid/image disabled).
- `app_desktop/src/features/render/tabs/TransitionTab.tsx` — phase 1 (chỉ none/fade sáng, wipe/slide/dissolve disabled).
- `app_desktop/src/features/render/tabs/LogoTab.tsx` — phase 1.
- `app_desktop/src/features/render/tabs/OutputTab.tsx` — phase 1 (720p sáng, 1080p disabled).
- `app_desktop/src/features/render/tabs/SubtitleTab.tsx` — phase 2 placeholder.
- `app_desktop/src/features/render/tabs/AspectTab.tsx` — phase 2 placeholder.
- `app_desktop/src/features/render/tabs/IntroOutroTab.tsx` — phase 3 placeholder.
- `app_desktop/src/features/render/tabs/BgmTab.tsx` — phase 3 placeholder.
- `app_desktop/src/features/render/tabs/MidrollTab.tsx` — phase 3 placeholder.
- `app_desktop/src/features/render/tabs/TabBadge.tsx` — badge "🔒 Sắp có".

### Sửa
- `app_desktop/src/features/render/RenderSettingsModal.tsx` — viết lại từ đầu. Giữ tên file để wiring `EditorWorkspaceModals` không phải đổi import.
- `app_desktop/src/pages/editor/usePipelineJobs.ts` — `enqueueRenderVideo(options?)` thêm `profile?: RenderProfile`. `queueFullRender(options?)` thêm `profile?`. Nút ngoài chạy thẳng — bỏ check dialog continue/restart trong `EditorRibbon` flow.
- `app_desktop/src/pages/editor/EditorRibbon.tsx` — bỏ prop `onOpenTts` + nút TTS (dòng 55, 127, 248-251). Giữ `onOpenRenderSettings` + `onRenderFull`.
- `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx` — bỏ prop `showTtsModal` + `setShowTtsModal`, bỏ render `<TtsModal />` và `onOpenTtsSettings` callback. `onRenderStarted` đổi sang gọi `handleRenderVideo({ profile })` (signature mới).
- `app_desktop/src/pages/editor/EditorPage.tsx` (hoặc nơi useState `showTtsModal`) — xóa state `showTtsModal`.
- `app_desktop/src/styles/07-editor.css` (hoặc file CSS render section) — pixel theme styles cho modal mới: grid layout, tab strip, preview frame.

### Xóa
- `app_desktop/src/features/tts/TtsModal.tsx` (434 dòng) — gộp vào TtsTab.
- `app_desktop/src/features/editor/ModalContainers.tsx` (421 dòng) — dead code, không import ở đâu.

### Test thêm (nhẹ, chỉ phần logic)
- `app_desktop/src/features/render/__tests__/useRenderProfileStore.test.ts` — patch field, reset về default.
- `app_desktop/src/features/render/__tests__/RenderProfileTypes.test.ts` — `createDefaultRenderProfile()` đúng shape.

---

## Tham chiếu mã hiện tại

- `app_desktop/src/features/render/RenderSettingsModal.tsx:1-50` — modal cũ 477 dòng, 3 section dọc, gọi 3 endpoint legacy (`/settings/tts-options`, `/settings/tts-tool-defaults`, `/settings/render-tool-defaults`). Sẽ bị viết lại hoàn toàn nhưng giữ filename + named export `RenderSettingsModal`.
- `app_desktop/src/features/tts/TtsModal.tsx:1-434` — modal TTS riêng. Logic chọn engine + voice + ref audio (F5/Omnivoice) sẽ port sang `TtsTab.tsx`.
- `app_desktop/src/features/editor/ModalContainers.tsx:1-421` — dead code. Grep xác nhận không import.
- `app_desktop/src/pages/editor/EditorRibbon.tsx:55,127,248-251` — `onOpenTts` prop + nút.
- `app_desktop/src/pages/editor/EditorRibbon.tsx:56,128,252` — `onOpenRenderSettings` (giữ).
- `app_desktop/src/pages/editor/EditorRibbon.tsx:64,136,426` — `onRenderFull` (giữ, đổi behavior).
- `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx:6,41-42,175-176,241-246,260-263` — wiring TtsModal (xóa).
- `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx:4,45-46,179-180,254-264` — wiring RenderSettingsModal (giữ, đổi props).
- `app_desktop/src/pages/editor/usePipelineJobs.ts:331-349` — `enqueueRenderVideo` body `{}` rỗng. Sẽ thêm `{ profile? }`.
- `app_desktop/src/pages/editor/usePipelineJobs.ts:355-385` — `queueFullRender` body `{ force_text, start_frame_index }`. Sẽ thêm `profile?`.
- `app_desktop/src/api/client.ts` — `fetchJson` sẵn có. Dùng cho `/render/profile`.

---


## Task 1: RenderProfile types + default factory + store

**Files:**
- Create: `app_desktop/src/features/render/RenderProfileTypes.ts`
- Create: `app_desktop/src/features/render/useRenderProfileStore.ts`
- Test: `app_desktop/src/features/render/__tests__/RenderProfileTypes.test.ts`
- Test: `app_desktop/src/features/render/__tests__/useRenderProfileStore.test.ts`

- [ ] **Step 1: Viết test default factory**

`app_desktop/src/features/render/__tests__/RenderProfileTypes.test.ts`:
```ts
import { describe, expect, it } from "vitest";
import { createDefaultRenderProfile } from "../RenderProfileTypes";

describe("createDefaultRenderProfile", () => {
  it("trả về shape phase 1 đầy đủ", () => {
    const p = createDefaultRenderProfile();
    expect(p.tts.engine).toBe("edge");
    expect(p.audio.frame_silence_seconds).toBe(0.35);
    expect(p.audio.master_volume).toBe(1);
    expect(p.animation.auto_zoom_enabled).toBe(true);
    expect(p.background.mode).toBe("blur");
    expect(p.transition.type).toBe("fade");
    expect(p.logo.enabled).toBe(false);
    expect(p.output.resolution).toBe("720p");
    expect(p.aspect.ratio).toBe("16:9");
  });

  it("instances độc lập (deep clone)", () => {
    const a = createDefaultRenderProfile();
    const b = createDefaultRenderProfile();
    a.tts.voice_id = "x";
    expect(b.tts.voice_id).toBe("");
  });
});
```

- [ ] **Step 2: Viết test store**

`app_desktop/src/features/render/__tests__/useRenderProfileStore.test.ts`:
```ts
import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useRenderProfileStore } from "../useRenderProfileStore";

describe("useRenderProfileStore", () => {
  it("patch field giữ nguyên field khác", () => {
    const { result } = renderHook(() => useRenderProfileStore());
    act(() => result.current.setTtsField("voice_id", "v1"));
    expect(result.current.profile.tts.voice_id).toBe("v1");
    expect(result.current.profile.tts.engine).toBe("edge");
  });

  it("hydrate ghi đè toàn bộ profile", () => {
    const { result } = renderHook(() => useRenderProfileStore());
    act(() =>
      result.current.hydrate({
        ...result.current.profile,
        output: { ...result.current.profile.output, resolution: "1080p" },
      }),
    );
    expect(result.current.profile.output.resolution).toBe("1080p");
  });

  it("reset trả về default", () => {
    const { result } = renderHook(() => useRenderProfileStore());
    act(() => result.current.setTtsField("voice_id", "x"));
    act(() => result.current.reset());
    expect(result.current.profile.tts.voice_id).toBe("");
  });
});
```

- [ ] **Step 3: Implement `RenderProfileTypes.ts`**

```ts
export type TtsEngineId = "edge" | "google" | "vbee" | "f5_vivoice" | "omnivoice";
export type BackgroundMode = "blur" | "solid" | "image";
export type TransitionType = "none" | "fade" | "wipe" | "slide" | "dissolve";
export type LogoPosition = "br" | "bl" | "tr" | "tl";
export type ResolutionId = "720p" | "1080p";
export type AspectRatio = "16:9" | "9:16" | "1:1";
export type QualityPreset = "fast" | "balanced" | "high";
export type FpsValue = 30 | 60;

export type RenderProfileTts = {
  engine: TtsEngineId;
  voice_id: string;
  f5_model_dir: string;
  f5_ref_audio_path: string;
  f5_ref_text: string;
  omnivoice_num_step: number | null;
  omnivoice_guidance_scale: number | null;
};

export type RenderProfileAudio = {
  frame_silence_seconds: number;
  master_volume: number;
};

export type RenderProfileAnimation = {
  auto_zoom_enabled: boolean;
  zoom_delta_max: number;
  zoom_speed: number;
};

export type RenderProfileBackground = {
  mode: BackgroundMode;
  blur_luma: number;
  blur_chroma: number;
  color: string;
  image_path: string;
};

export type RenderProfileTransition = {
  type: TransitionType;
  duration: number;
};

export type RenderProfileLogo = {
  enabled: boolean;
  file_path: string;
  position: LogoPosition;
  margin_px: number;
  max_width_pct: number;
};

export type RenderProfileOutput = {
  resolution: ResolutionId;
  fps: FpsValue;
  quality_preset: QualityPreset;
};

export type RenderProfileSubtitle = {
  enabled: boolean;
  font: string;
  size: number;
  color: string;
  stroke: string;
  position: "top" | "bottom";
};

export type RenderProfileAspect = { ratio: AspectRatio };

export type RenderProfileIntroOutro = {
  intro_path: string;
  outro_path: string;
};

export type RenderProfileBgm = {
  file_path: string;
  volume: number;
  ducking: boolean;
};

export type RenderProfileMidrollEntry = {
  after_frame: number;
  type: "image" | "video" | "text";
  file_path: string;
  duration: number;
};

export type RenderProfile = {
  tts: RenderProfileTts;
  audio: RenderProfileAudio;
  animation: RenderProfileAnimation;
  background: RenderProfileBackground;
  transition: RenderProfileTransition;
  logo: RenderProfileLogo;
  output: RenderProfileOutput;
  subtitle: RenderProfileSubtitle;
  aspect: RenderProfileAspect;
  intro_outro: RenderProfileIntroOutro;
  bgm: RenderProfileBgm;
  midroll: RenderProfileMidrollEntry[];
};

export function createDefaultRenderProfile(): RenderProfile {
  return {
    tts: {
      engine: "edge",
      voice_id: "",
      f5_model_dir: "",
      f5_ref_audio_path: "",
      f5_ref_text: "",
      omnivoice_num_step: null,
      omnivoice_guidance_scale: null,
    },
    audio: { frame_silence_seconds: 0.35, master_volume: 1 },
    animation: { auto_zoom_enabled: true, zoom_delta_max: 0.08, zoom_speed: 1 },
    background: {
      mode: "blur",
      blur_luma: 20,
      blur_chroma: 20,
      color: "#000000",
      image_path: "",
    },
    transition: { type: "fade", duration: 0.5 },
    logo: {
      enabled: false,
      file_path: "",
      position: "br",
      margin_px: 24,
      max_width_pct: 18,
    },
    output: { resolution: "720p", fps: 30, quality_preset: "balanced" },
    subtitle: {
      enabled: false,
      font: "Arial",
      size: 28,
      color: "#FFFFFF",
      stroke: "#000000",
      position: "bottom",
    },
    aspect: { ratio: "16:9" },
    intro_outro: { intro_path: "", outro_path: "" },
    bgm: { file_path: "", volume: 0.3, ducking: true },
    midroll: [],
  };
}
```

- [ ] **Step 4: Implement `useRenderProfileStore.ts`** (useReducer, không thêm dep)

```ts
import { useCallback, useMemo, useReducer } from "react";
import {
  RenderProfile,
  RenderProfileAudio,
  RenderProfileAnimation,
  RenderProfileBackground,
  RenderProfileLogo,
  RenderProfileOutput,
  RenderProfileTransition,
  RenderProfileTts,
  createDefaultRenderProfile,
} from "./RenderProfileTypes";

type Action =
  | { type: "hydrate"; profile: RenderProfile }
  | { type: "reset" }
  | { type: "patchTts"; key: keyof RenderProfileTts; value: unknown }
  | { type: "patchAudio"; key: keyof RenderProfileAudio; value: number }
  | { type: "patchAnimation"; key: keyof RenderProfileAnimation; value: unknown }
  | { type: "patchBackground"; key: keyof RenderProfileBackground; value: unknown }
  | { type: "patchTransition"; key: keyof RenderProfileTransition; value: unknown }
  | { type: "patchLogo"; key: keyof RenderProfileLogo; value: unknown }
  | { type: "patchOutput"; key: keyof RenderProfileOutput; value: unknown };

function reducer(state: RenderProfile, action: Action): RenderProfile {
  switch (action.type) {
    case "hydrate":
      return action.profile;
    case "reset":
      return createDefaultRenderProfile();
    case "patchTts":
      return { ...state, tts: { ...state.tts, [action.key]: action.value } };
    case "patchAudio":
      return { ...state, audio: { ...state.audio, [action.key]: action.value } };
    case "patchAnimation":
      return { ...state, animation: { ...state.animation, [action.key]: action.value } };
    case "patchBackground":
      return { ...state, background: { ...state.background, [action.key]: action.value } };
    case "patchTransition":
      return { ...state, transition: { ...state.transition, [action.key]: action.value } };
    case "patchLogo":
      return { ...state, logo: { ...state.logo, [action.key]: action.value } };
    case "patchOutput":
      return { ...state, output: { ...state.output, [action.key]: action.value } };
    default:
      return state;
  }
}

export function useRenderProfileStore() {
  const [profile, dispatch] = useReducer(reducer, undefined, createDefaultRenderProfile);

  const api = useMemo(
    () => ({
      hydrate: (p: RenderProfile) => dispatch({ type: "hydrate", profile: p }),
      reset: () => dispatch({ type: "reset" }),
      setTtsField: <K extends keyof RenderProfileTts>(key: K, value: RenderProfileTts[K]) =>
        dispatch({ type: "patchTts", key, value }),
      setAudioField: <K extends keyof RenderProfileAudio>(key: K, value: RenderProfileAudio[K]) =>
        dispatch({ type: "patchAudio", key, value }),
      setAnimationField: <K extends keyof RenderProfileAnimation>(key: K, value: RenderProfileAnimation[K]) =>
        dispatch({ type: "patchAnimation", key, value }),
      setBackgroundField: <K extends keyof RenderProfileBackground>(key: K, value: RenderProfileBackground[K]) =>
        dispatch({ type: "patchBackground", key, value }),
      setTransitionField: <K extends keyof RenderProfileTransition>(key: K, value: RenderProfileTransition[K]) =>
        dispatch({ type: "patchTransition", key, value }),
      setLogoField: <K extends keyof RenderProfileLogo>(key: K, value: RenderProfileLogo[K]) =>
        dispatch({ type: "patchLogo", key, value }),
      setOutputField: <K extends keyof RenderProfileOutput>(key: K, value: RenderProfileOutput[K]) =>
        dispatch({ type: "patchOutput", key, value }),
    }),
    [],
  );

  return useCallback(() => ({ profile, ...api }), [profile, api])();
}
```

- [ ] **Step 5: Chạy test xác nhận PASS**

```bash
cd app_desktop
npx vitest run src/features/render/__tests__/RenderProfileTypes.test.ts src/features/render/__tests__/useRenderProfileStore.test.ts
```

Expected: cả 2 file pass.

---

## Task 2: renderProfileApi — GET/POST /render/profile + TTS options

**Files:**
- Create: `app_desktop/src/features/render/renderProfileApi.ts`

- [ ] **Step 1: Implement API client**

```ts
import { fetchJson } from "../../api/client";
import { RenderProfile, createDefaultRenderProfile } from "./RenderProfileTypes";

type ApiResponse<T> = { ok: boolean; data: T; error: string | null };

export type TtsOptions = {
  engines: { id: string; name: string }[];
  voices_by_engine: Record<string, { id: string; name: string; locale?: string }[]>;
};

export async function getRenderProfile(): Promise<RenderProfile> {
  const res = await fetchJson<ApiResponse<RenderProfile>>("/render/profile", {
    method: "GET",
  });
  // Backend trả profile đầy đủ; merge nông để forward-compat nếu thiếu block.
  return { ...createDefaultRenderProfile(), ...(res.data ?? {}) };
}

export async function saveRenderProfile(profile: RenderProfile): Promise<RenderProfile> {
  const res = await fetchJson<ApiResponse<RenderProfile>>("/render/profile", {
    method: "POST",
    body: JSON.stringify(profile),
  });
  return res.data ?? profile;
}

export async function getTtsOptions(): Promise<TtsOptions> {
  // Tái dùng endpoint TTS options sẵn có (TtsModal cũ gọi /settings/tts-options).
  const res = await fetchJson<ApiResponse<TtsOptions>>("/settings/tts-options", {
    method: "GET",
  });
  return res.data ?? { engines: [], voices_by_engine: {} };
}
```

**Lưu ý:** verify path TTS options thực tế bằng grep `TtsModal.tsx` (`/settings/tts-options` hay tên khác) trước khi code Step 1. Nếu khác, dùng path thực tế.

- [ ] **Step 2: Verify endpoint path**

```bash
cd app_desktop
rg "tts-options|tts_options" src/features/tts/TtsModal.tsx
```

Khớp path API. Sửa Step 1 nếu lệch.

---

## Task 3: RenderPreviewCanvas — preview tĩnh layered

**Files:**
- Create: `app_desktop/src/features/render/RenderPreviewCanvas.tsx`

**Mục tiêu:** vẽ tĩnh 1 frame phản ánh profile live. Không animate (zoom đích hiển thị bằng transform scale tĩnh). Layer: nền → ảnh chính → logo → subtitle placeholder.

- [ ] **Step 1: Implement component**

```tsx
import { CSSProperties, useMemo } from "react";
import { RenderProfile } from "./RenderProfileTypes";

type RenderPreviewCanvasProps = {
  profile: RenderProfile;
  /** URL ảnh frame đang chọn (đã resolve sẵn ở modal). */
  frameImageUrl: string | null;
};

const ASPECT_RATIO: Record<RenderProfile["aspect"]["ratio"], number> = {
  "16:9": 16 / 9,
  "9:16": 9 / 16,
  "1:1": 1,
};

export function RenderPreviewCanvas({ profile, frameImageUrl }: RenderPreviewCanvasProps) {
  const ratio = ASPECT_RATIO[profile.aspect.ratio] ?? 16 / 9;

  const bgStyle = useMemo<CSSProperties>(() => {
    if (profile.background.mode === "solid") {
      return { background: profile.background.color };
    }
    if (profile.background.mode === "image" && profile.background.image_path) {
      return {
        backgroundImage: `url(${profile.background.image_path})`,
        backgroundSize: "cover",
        backgroundPosition: "center",
      };
    }
    // blur: dùng chính ảnh frame phóng to + blur
    if (frameImageUrl) {
      return {
        backgroundImage: `url(${frameImageUrl})`,
        backgroundSize: "cover",
        backgroundPosition: "center",
        filter: `blur(${Math.max(profile.background.blur_luma, profile.background.blur_chroma) / 2}px)`,
        transform: "scale(1.1)",
      };
    }
    return { background: "#000" };
  }, [profile.background, frameImageUrl]);

  const mainScale = profile.animation.auto_zoom_enabled
    ? 1 + profile.animation.zoom_delta_max
    : 1;

  const logoStyle = useMemo<CSSProperties>(() => {
    const m = profile.logo.margin_px;
    const pos: Record<RenderProfile["logo"]["position"], CSSProperties> = {
      br: { right: m, bottom: m },
      bl: { left: m, bottom: m },
      tr: { right: m, top: m },
      tl: { left: m, top: m },
    };
    return {
      position: "absolute",
      width: `${profile.logo.max_width_pct}%`,
      ...pos[profile.logo.position],
    };
  }, [profile.logo]);

  return (
    <div className="render-preview" style={{ aspectRatio: String(ratio) }}>
      <div className="render-preview__bg" style={bgStyle} />
      {frameImageUrl ? (
        <img
          className="render-preview__main"
          src={frameImageUrl}
          alt="preview"
          style={{ transform: `scale(${mainScale})` }}
        />
      ) : (
        <div className="render-preview__empty">Chưa có frame để xem trước</div>
      )}
      {profile.logo.enabled && profile.logo.file_path ? (
        <img className="render-preview__logo" src={profile.logo.file_path} alt="logo" style={logoStyle} />
      ) : null}
      {profile.subtitle.enabled ? (
        <div
          className="render-preview__subtitle"
          style={{
            color: profile.subtitle.color,
            fontSize: profile.subtitle.size,
            fontFamily: profile.subtitle.font,
            [profile.subtitle.position === "top" ? "top" : "bottom"]: "6%",
          }}
        >
          Phụ đề mẫu
        </div>
      ) : null}
    </div>
  );
}
```

- [ ] **Step 2: Sanity build check**

```bash
cd app_desktop
npx tsc --noEmit -p tsconfig.json 2>&1 | rg "RenderPreviewCanvas" || echo "no type errors in preview"
```

---

## Task 4: RenderSettingsModal — shell layout mới

**Files:**
- Modify (rewrite): `app_desktop/src/features/render/RenderSettingsModal.tsx`

**Layout:**
```
┌──────────────────────────────────────────────────┐
│ Modal title: Render video                        │
├──────────────────────────────────────────────────┤
│  ┌──────────── Preview (~50% h) ───────────┐     │
│  │ <RenderPreviewCanvas />                 │     │
│  └─────────────────────────────────────────┘     │
│  ┌──── Frame strip (chọn frame xem trước) ─┐     │
│  └─────────────────────────────────────────┘     │
│  ┌──── Tab strip (12 tab, hybrid label/icon) ─┐  │
│  └─────────────────────────────────────────────┘ │
│  ┌──── Settings panel (tab đang chọn) ────┐      │
│  └─────────────────────────────────────────┘     │
├──────────────────────────────────────────────────┤
│ [Đóng]    [Lưu mặc định]  [Render ngay]          │
└──────────────────────────────────────────────────┘
```

- [ ] **Step 1: Định nghĩa props + tab list**

Props mới (giữ filename + named export `RenderSettingsModal`):
```ts
type RenderSettingsModalProps = {
  open: boolean;
  onClose: () => void;
  frames: { index: number; text: string; imageUrl?: string }[];
  canRender: boolean;
  /** Callback khi user nhấn "Render ngay" — modal gửi profile ephemeral xuống. */
  onRenderStarted: (profile: RenderProfile) => void;
};
```

Bỏ prop `onOpenTtsSettings` (không còn modal TTS riêng).

- [ ] **Step 2: Tab metadata**

```ts
type TabId =
  | "tts" | "audio" | "animation" | "background" | "transition" | "logo" | "output"
  | "subtitle" | "aspect" | "intro_outro" | "bgm" | "midroll";

const TABS: { id: TabId; label: string; phase: 1 | 2 | 3 }[] = [
  { id: "tts", label: "Giọng đọc", phase: 1 },
  { id: "audio", label: "Âm thanh", phase: 1 },
  { id: "animation", label: "Hiệu ứng", phase: 1 },
  { id: "background", label: "Nền", phase: 1 },
  { id: "transition", label: "Chuyển cảnh", phase: 1 },
  { id: "logo", label: "Logo", phase: 1 },
  { id: "output", label: "Xuất", phase: 1 },
  { id: "subtitle", label: "Phụ đề", phase: 2 },
  { id: "aspect", label: "Tỉ lệ", phase: 2 },
  { id: "intro_outro", label: "Intro/Outro", phase: 3 },
  { id: "bgm", label: "Nhạc nền", phase: 3 },
  { id: "midroll", label: "Mid-roll", phase: 3 },
];
```

- [ ] **Step 3: Implement modal shell**

Pseudocode (component thật ~150 dòng):
```tsx
export function RenderSettingsModal({ open, onClose, frames, canRender, onRenderStarted }: RenderSettingsModalProps) {
  const store = useRenderProfileStore();
  const [tab, setTab] = useState<TabId>("tts");
  const [selectedFrameIndex, setSelectedFrameIndex] = useState(0);
  const [ttsOptions, setTtsOptions] = useState<TtsOptions | null>(null);
  const [saving, setSaving] = useState(false);

  // Load profile + tts options khi mở
  useEffect(() => {
    if (!open) return;
    void getRenderProfile().then(store.hydrate).catch(() => {});
    void getTtsOptions().then(setTtsOptions).catch(() => {});
  }, [open]);

  const selectedFrame = frames[selectedFrameIndex] ?? frames[0] ?? null;

  const handleSaveDefault = async () => {
    setSaving(true);
    try {
      await saveRenderProfile(store.profile);
      showToast.success("Đã lưu mặc định.");
    } catch (e) {
      showToast.error(e instanceof Error ? e.message : "Lưu thất bại");
    } finally {
      setSaving(false);
    }
  };

  const handleRenderNow = () => {
    if (!canRender) return;
    onRenderStarted(store.profile);
    onClose();
  };

  return (
    <Modal open={open} onClose={onClose} title="Render video" size="xl">
      <div className="render-modal">
        <RenderPreviewCanvas profile={store.profile} frameImageUrl={selectedFrame?.imageUrl ?? null} />
        <FrameStrip frames={frames} selected={selectedFrameIndex} onSelect={setSelectedFrameIndex} />
        <TabStrip tabs={TABS} active={tab} onChange={setTab} />
        <div className="render-modal__panel">
          <TabContent tabId={tab} store={store} ttsOptions={ttsOptions} />
        </div>
      </div>
      <div className="render-modal__footer">
        <Button variant="ghost" onClick={onClose}>Đóng</Button>
        <Button variant="secondary" onClick={handleSaveDefault} disabled={saving}>Lưu mặc định</Button>
        <Button variant="primary" onClick={handleRenderNow} disabled={!canRender}>Render ngay</Button>
      </div>
    </Modal>
  );
}
```

`TabContent` switch tab.id render component tab tương ứng. `FrameStrip` + `TabStrip` là sub-component nhỏ trong cùng file (không cần file riêng).

- [ ] **Step 4: TS check**

```bash
cd app_desktop
npx tsc --noEmit -p tsconfig.json 2>&1 | rg "RenderSettingsModal" | head -30
```

Sửa lỗi type cho đến khi sạch. Tab component chưa có sẽ báo missing — sang Task 5.

---

## Task 5: Tab components phase 1 (sáng đèn)

**Files:**
- Create: `app_desktop/src/features/render/tabs/TabBadge.tsx`
- Create: `app_desktop/src/features/render/tabs/TtsTab.tsx`
- Create: `app_desktop/src/features/render/tabs/AudioTab.tsx`
- Create: `app_desktop/src/features/render/tabs/AnimationTab.tsx`
- Create: `app_desktop/src/features/render/tabs/BackgroundTab.tsx`
- Create: `app_desktop/src/features/render/tabs/TransitionTab.tsx`
- Create: `app_desktop/src/features/render/tabs/LogoTab.tsx`
- Create: `app_desktop/src/features/render/tabs/OutputTab.tsx`

**Common props:**
```ts
type TabProps = {
  store: ReturnType<typeof useRenderProfileStore>;
  ttsOptions?: TtsOptions | null; // chỉ TtsTab dùng
};
```

- [ ] **Step 1: TabBadge**

```tsx
export function TabBadge({ phase }: { phase: 1 | 2 | 3 }) {
  if (phase === 1) return null;
  return <span className="tab-badge" title="Tính năng đang phát triển">🔒 Sắp có</span>;
}
```

- [ ] **Step 2: TtsTab — port logic từ TtsModal cũ**

Lấy 3 phần từ `app_desktop/src/features/tts/TtsModal.tsx`:
- Dropdown engine (filter theo `ttsOptions.engines`).
- Dropdown voice (theo `ttsOptions.voices_by_engine[engine]`).
- Conditional input cho `f5_vivoice` (model_dir, ref_audio_path, ref_text) và `omnivoice` (num_step, guidance_scale).

**KHÔNG** port `mode: "all" | "per_frame"` — render luôn per_frame.

```tsx
export function TtsTab({ store, ttsOptions }: TabProps) {
  const { tts } = store.profile;
  const voices = ttsOptions?.voices_by_engine[tts.engine] ?? [];
  return (
    <div className="tab-grid">
      <Field label="Engine">
        <select value={tts.engine} onChange={(e) => store.setTtsField("engine", e.target.value as TtsEngineId)}>
          {(ttsOptions?.engines ?? []).map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
        </select>
      </Field>
      <Field label="Giọng">
        <select value={tts.voice_id} onChange={(e) => store.setTtsField("voice_id", e.target.value)}>
          <option value="">— mặc định —</option>
          {voices.map((v) => <option key={v.id} value={v.id}>{v.name}{v.locale ? ` (${v.locale})` : ""}</option>)}
        </select>
      </Field>
      {tts.engine === "f5_vivoice" && (
        <>
          <Field label="Model dir"><BrowseInput value={tts.f5_model_dir} onChange={(v) => store.setTtsField("f5_model_dir", v)} mode="directory" /></Field>
          <Field label="Ref audio"><BrowseInput value={tts.f5_ref_audio_path} onChange={(v) => store.setTtsField("f5_ref_audio_path", v)} mode="file" /></Field>
          <Field label="Ref text"><textarea value={tts.f5_ref_text} onChange={(e) => store.setTtsField("f5_ref_text", e.target.value)} /></Field>
        </>
      )}
      {tts.engine === "omnivoice" && (
        <>
          <Field label="Num step"><input type="number" value={tts.omnivoice_num_step ?? ""} onChange={(e) => store.setTtsField("omnivoice_num_step", e.target.value ? Number(e.target.value) : null)} /></Field>
          <Field label="Guidance scale"><input type="number" step="0.1" value={tts.omnivoice_guidance_scale ?? ""} onChange={(e) => store.setTtsField("omnivoice_guidance_scale", e.target.value ? Number(e.target.value) : null)} /></Field>
        </>
      )}
    </div>
  );
}
```

`Field`, `BrowseInput` là helper nhỏ — đặt trong cùng file `TtsTab.tsx` hoặc `tabs/_shared.tsx`. `BrowseInput` gọi `window.mkStudioDesktop?.openFileDialog?.()` (xem preload bridge).

- [ ] **Step 3: AudioTab**

```tsx
export function AudioTab({ store }: TabProps) {
  const { audio } = store.profile;
  return (
    <div className="tab-grid">
      <Field label="Khoảng lặng giữa frame (giây)">
        <input type="range" min={0} max={3} step={0.05}
          value={audio.frame_silence_seconds}
          onChange={(e) => store.setAudioField("frame_silence_seconds", Number(e.target.value))}
        />
        <span>{audio.frame_silence_seconds.toFixed(2)}s</span>
      </Field>
      <Field label="Âm lượng tổng">
        <input type="range" min={0} max={1.5} step={0.05}
          value={audio.master_volume}
          onChange={(e) => store.setAudioField("master_volume", Number(e.target.value))}
        />
        <span>{Math.round(audio.master_volume * 100)}%</span>
      </Field>
    </div>
  );
}
```

- [ ] **Step 4: AnimationTab, BackgroundTab, TransitionTab, LogoTab, OutputTab**

Pattern giống AudioTab. Mỗi tab ~30-60 dòng. Field disabled cho phase 2/3 dùng `<option disabled>`:

- AnimationTab: checkbox `auto_zoom_enabled`, slider `zoom_delta_max` (0..0.2), `zoom_speed` (0.5..2).
- BackgroundTab: dropdown `mode` (`blur` enabled, `solid` + `image` disabled với suffix "(phase 2)"), slider `blur_luma`, `blur_chroma`.
- TransitionTab: dropdown `type` (`none`, `fade` enabled; `wipe`, `slide`, `dissolve` disabled), slider `duration` (0..2).
- LogoTab: checkbox `enabled`, BrowseInput `file_path`, dropdown `position`, number `margin_px`, slider `max_width_pct`.
- OutputTab: dropdown `resolution` (`720p` enabled, `1080p` disabled), dropdown `fps` (30/60), dropdown `quality_preset` (fast/balanced/high).

Khi field disabled vì phase, render thêm `<TabBadge phase={2} />` ở đầu tab? Không — `TabBadge` chỉ ở tab strip. Trong nội dung tab phase 1, các option disable đơn lẻ ghi suffix "(sắp có)" trong `<option>`.

- [ ] **Step 5: TS + smoke run**

```bash
cd app_desktop
npx tsc --noEmit -p tsconfig.json 2>&1 | rg "tabs/" | head -40
```

---

## Task 6: Tab components phase 2/3 (placeholder)

**Files:**
- Create: `app_desktop/src/features/render/tabs/SubtitleTab.tsx`
- Create: `app_desktop/src/features/render/tabs/AspectTab.tsx`
- Create: `app_desktop/src/features/render/tabs/IntroOutroTab.tsx`
- Create: `app_desktop/src/features/render/tabs/BgmTab.tsx`
- Create: `app_desktop/src/features/render/tabs/MidrollTab.tsx`

- [ ] **Step 1: Implement placeholder**

Mỗi tab: render control nhưng `<fieldset disabled>`, banner "🔒 Tính năng đang phát triển — phase 2/3". Vẫn cho user xem layout, không cho sửa.

```tsx
export function SubtitleTab({ store }: TabProps) {
  const { subtitle } = store.profile;
  return (
    <fieldset disabled className="tab-grid tab-grid--locked">
      <p className="tab-locked-banner">🔒 Phụ đề tự động — Phase 2</p>
      <Field label="Bật"><input type="checkbox" checked={subtitle.enabled} readOnly /></Field>
      <Field label="Font"><input value={subtitle.font} readOnly /></Field>
      <Field label="Cỡ chữ"><input type="number" value={subtitle.size} readOnly /></Field>
      {/* ... */}
    </fieldset>
  );
}
```

Tương tự cho `AspectTab` (radio 16:9/9:16/1:1, chỉ 16:9 enabled), `IntroOutroTab`, `BgmTab`, `MidrollTab`.

- [ ] **Step 2: Wire vào TabContent switch trong RenderSettingsModal**

```tsx
function TabContent({ tabId, store, ttsOptions }: { tabId: TabId; store: ...; ttsOptions: TtsOptions | null }) {
  switch (tabId) {
    case "tts": return <TtsTab store={store} ttsOptions={ttsOptions} />;
    case "audio": return <AudioTab store={store} />;
    case "animation": return <AnimationTab store={store} />;
    case "background": return <BackgroundTab store={store} />;
    case "transition": return <TransitionTab store={store} />;
    case "logo": return <LogoTab store={store} />;
    case "output": return <OutputTab store={store} />;
    case "subtitle": return <SubtitleTab store={store} />;
    case "aspect": return <AspectTab store={store} />;
    case "intro_outro": return <IntroOutroTab store={store} />;
    case "bgm": return <BgmTab store={store} />;
    case "midroll": return <MidrollTab store={store} />;
  }
}
```

---

## Task 7: usePipelineJobs — wire profile + nút ngoài chạy thẳng

**Files:**
- Modify: `app_desktop/src/pages/editor/usePipelineJobs.ts`

- [ ] **Step 1: enqueueRenderVideo nhận profile**

Tại `usePipelineJobs.ts:331-349`, đổi signature để nhận option profile và spread vào body:
```ts
type EnqueueRenderVideoOptions = {
  profile?: RenderProfile;
  skipBusyCheck?: boolean;
  skipClientCanRenderCheck?: boolean;
};

const enqueueRenderVideo = useCallback(async (options?: EnqueueRenderVideoOptions) => {
  // ... giữ guard cũ ...
  const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/render-video", {
    method: "POST",
    body: JSON.stringify(options?.profile ? { profile: options.profile } : {}),
    timeout: NO_TIMEOUT,
  });
  // ... giữ phần còn lại ...
}, [/* deps cũ */]);
```

Cập nhật `handleRenderVideo` (line 351) nhận profile optional và truyền xuống:
```ts
const handleRenderVideo = useCallback(async (profile?: RenderProfile) => {
  await enqueueRenderVideo(profile ? { profile } : undefined);
}, [enqueueRenderVideo]);
```

**Lưu ý:** giữ tương thích các call site cũ của `handleRenderVideo()` (không truyền arg vẫn chạy global default backend).

- [ ] **Step 2: queueFullRender nhận profile (optional)**

Tại `usePipelineJobs.ts:355-385`, thêm `profile` vào `QueueFullRenderOptions` (line 51) và body:
```ts
body: JSON.stringify({
  force_text: options?.forceText ?? false,
  start_frame_index: options?.startFrameIndex ?? 0,
  ...(options?.profile ? { profile: options.profile } : {}),
}),
```

- [ ] **Step 3: Nút "ngoài" chạy thẳng + toast resume**

Tìm call site nút ngoài (`onRenderFull` → handler gọi `queueFullRender`). Theo spec: bỏ dialog continue/restart cho nút ngoài, chạy thẳng global default + toast resume.

```bash
cd app_desktop
rg "onRenderFull|continueReviewStartIndex|batch-run-choice|queueFullRender\(" src/pages/editor
```

- Xác định handler hiện gọi dialog trước `queueFullRender`. Với nút ngoài: gọi thẳng `queueFullRender()` (không profile → backend dùng global) + `showToast.info("Đang tiếp tục từ bước chưa hoàn thành…")`.
- **Giữ** dialog `batch-run-choice` cho nút Run thường nếu còn dùng (đừng xóa nhầm).

- [ ] **Step 4: Import RenderProfile type**

Thêm `import { RenderProfile } from "../../features/render/RenderProfileTypes";` vào `usePipelineJobs.ts`.

- [ ] **Step 5: TS check**

```bash
cd app_desktop
npx tsc --noEmit -p tsconfig.json 2>&1 | rg "usePipelineJobs" | head -20
```

---

## Task 8: Dọn ribbon + workspace modals (bỏ TTS riêng)

**Files:**
- Modify: `app_desktop/src/pages/editor/EditorRibbon.tsx`
- Modify: `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx`
- Modify: `app_desktop/src/pages/editor/EditorPage.tsx` (nơi khai báo state `showTtsModal`)

- [ ] **Step 1: EditorRibbon — bỏ nút TTS**

- Xóa prop `onOpenTts: () => void;` (line 55).
- Xóa `onOpenTts,` trong destructure (line 127).
- Xóa block `<button ... onClick={onOpenTts} ...>` (line 248-251).
- **Giữ** `onOpenRenderSettings` và `onRenderFull`.

- [ ] **Step 2: EditorWorkspaceModals — bỏ wiring TtsModal**

- Xóa import `TtsModal` (line 6).
- Xóa props `showTtsModal`, `setShowTtsModal` khỏi type (line 41-42) + destructure (line 175-176).
- Xóa block `<TtsModal ... />` (line 241-246).
- Trong `<RenderSettingsModal>` (line 254-264):
  - Xóa prop `onOpenTtsSettings` (line 260-263).
  - Đổi `onRenderStarted={() => void handleRenderVideo()}` → `onRenderStarted={(profile) => void handleRenderVideo(profile)}`.
  - Thêm prop `frames` map kèm `imageUrl` nếu có sẵn (xem cách frame strip resolve ảnh; nếu frame object có field ảnh, truyền vào).

- [ ] **Step 3: EditorPage — xóa state showTtsModal**

```bash
cd app_desktop
rg "showTtsModal|setShowTtsModal|onOpenTts" src/pages/editor
```

Xóa mọi khai báo `useState` + truyền prop liên quan `showTtsModal` / `onOpenTts`. Không để lại biến mồ côi.

- [ ] **Step 4: TS check**

```bash
cd app_desktop
npx tsc --noEmit -p tsconfig.json 2>&1 | rg "EditorRibbon|EditorWorkspaceModals|EditorPage" | head -30
```

---

## Task 9: Xóa dead code

**Files:**
- Delete: `app_desktop/src/features/tts/TtsModal.tsx`
- Delete: `app_desktop/src/features/editor/ModalContainers.tsx`

- [ ] **Step 1: Xác nhận không còn import**

```bash
cd app_desktop
rg "TtsModal|ModalContainers" src --glob '!**/*.test.*'
```

Kỳ vọng: không còn match nào (sau Task 8). Nếu còn, sửa nốt trước khi xóa.

- [ ] **Step 2: Xóa file**

```bash
cd app_desktop
Remove-Item -LiteralPath "src/features/tts/TtsModal.tsx"
Remove-Item -LiteralPath "src/features/editor/ModalContainers.tsx"
```

Nếu `src/features/tts/` trống sau khi xóa, kiểm tra còn file khác không trước khi xóa thư mục.

- [ ] **Step 3: TS check toàn bộ**

```bash
cd app_desktop
npx tsc --noEmit -p tsconfig.json
```

Kỳ vọng: 0 lỗi.

---

## Task 10: CSS pixel theme cho modal mới

**Files:**
- Modify: `app_desktop/src/styles/07-editor.css` (hoặc file CSS render section gần nhất)

- [ ] **Step 1: Verify file CSS thực tế**

```bash
cd app_desktop
rg -l "render-settings|RenderSettings|render-modal" src/styles
ls src/styles
```

Xác định file CSS đang style modal render cũ. Append section mới vào cùng file để giữ pixel theme nhất quán.

- [ ] **Step 2: Append styles**

Selector cần style:
- `.render-modal` — grid layout dọc: preview / framestrip / tabstrip / panel.
- `.render-preview` — `position: relative; width: 100%; max-height: 50vh; aspect-ratio: 16/9` (override bằng inline style).
- `.render-preview__bg` — `position: absolute; inset: 0; z-index: 0`.
- `.render-preview__main` — `position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; z-index: 1; transition: transform 120ms ease`.
- `.render-preview__logo` — `z-index: 2`.
- `.render-preview__subtitle` — `position: absolute; left: 50%; transform: translateX(-50%); text-shadow: 0 0 4px rgba(0,0,0,0.8); z-index: 3`.
- `.render-modal__framestrip` — flex row scroll-x, thumb 80x45.
- `.render-modal__tabstrip` — flex row wrap, gap 4px, button pixel theme.
- `.render-modal__tabstrip button[aria-selected="true"]` — accent color.
- `.tab-grid` — grid 2 cột, gap, padding.
- `.tab-grid--locked` — opacity 0.6.
- `.tab-locked-banner` — banner top, accent warning color.
- `.tab-badge` — inline pill nhỏ cạnh tab label.
- `.render-modal__footer` — flex justify-end, gap 8px.

Bám theo pattern màu/border/shadow đã dùng trong file CSS cũ (đọc 30 dòng đầu để khớp variable `--color-*`).

- [ ] **Step 3: Smoke check trong dev**

```bash
cd app_desktop
npm run desktop:dev
```

Mở app, click Render → modal mở, layout không vỡ, preview hiển thị, đổi setting thấy preview cập nhật.

---

## Task 11: Verification end-to-end

- [ ] **Step 1: TS toàn repo**

```bash
cd app_desktop
npx tsc --noEmit -p tsconfig.json
```

Kỳ vọng: 0 lỗi.

- [ ] **Step 2: Vitest**

```bash
cd app_desktop
npx vitest run src/features/render
```

Kỳ vọng: pass `RenderProfileTypes.test.ts`, `useRenderProfileStore.test.ts`.

- [ ] **Step 3: Smoke kịch bản**

Trong dev (`run.bat dev`):
1. Mở Editor → click nút Render → modal mở, GET `/render/profile` thành công.
2. Tab strip có 12 tab; 5 tab phase 2/3 có badge "🔒 Sắp có".
3. Đổi voice TTS → preview không thay đổi (không liên quan visual). Đổi blur strength → preview blur thay đổi tức thì.
4. Toggle logo + chọn file → logo hiện đúng góc trong preview.
5. Click "Lưu mặc định" → toast success, POST `/render/profile` 200.
6. Click "Render ngay" → modal đóng, job render-video chạy, body request có field `profile`.
7. Đóng modal, mở lại → state ephemeral mất, load lại global default vừa lưu.
8. Nút Render full ngoài (ribbon đáy) → chạy thẳng, toast "Đang tiếp tục từ bước…", không hiện dialog continue/restart.
9. Verify ribbon **KHÔNG** còn nút TTS riêng.

- [ ] **Step 4: Backend integration**

```bash
# Backend đang chạy (qua run.bat dev)
curl -s http://127.0.0.1:8765/render/profile | python -m json.tool
```

Kỳ vọng: trả profile shape đầy đủ.

- [ ] **Step 5: Cập nhật changelog**

Append note vào `docs/changes.md`:
```
- 2026-05-31: Render redesign Plan B — modal 12 tab CapCut-style, gộp TTS vào tab TTS, nút ngoài chạy thẳng + toast resume, profile global ephemeral. Xóa TtsModal + ModalContainers dead code.
```

---

## Self-Review

**Khớp spec:**
- 12 tab đầy đủ (7 sáng đèn + 5 badge "Sắp có") — ✓ Task 5/6.
- Layout preview-trên + tabs hybrid + settings-dưới + footer 3 nút — ✓ Task 4.
- Profile global only, ephemeral khi chưa lưu — ✓ Task 2 (lifecycle) + Task 4 (footer logic).
- 2 nút trong modal: "Lưu mặc định" (POST /render/profile) + "Render ngay" (POST /pipeline/render-video body profile) — ✓ Task 4.
- Nút ngoài chạy thẳng + toast resume, không dialog — ✓ Task 7 Step 3.
- Gộp TTS vào tab TTS, xóa nút TTS riêng + TtsModal — ✓ Task 5 Step 2 + Task 8 + Task 9.
- Xóa ModalContainers dead code — ✓ Task 9.
- Preview tĩnh live update < 16ms (useReducer patch nông, không async) — ✓ Task 1 + Task 3.

**Lệch spec đã xử lý:**
- Bug `${detail.total_frames}` ở `EditorWorkspaceModals.tsx:130`: verify thực tế cú pháp ĐÚNG → **skip**, ghi rõ ở "Phạm vi không làm".

**Phụ thuộc Plan A:** endpoint `/render/profile` + service nhận `profile` body phải có trước. Nếu Plan A chưa merge, Task 2/7 sẽ fail ở smoke test (Step verify) — đó là tín hiệu chờ Plan A.

**Rủi ro & giảm thiểu:**
- TTS options endpoint path: Task 2 Step 2 verify trước khi hardcode.
- File dialog bridge (`BrowseInput`): verify tên API thực tế trong `preload.ts` trước khi gọi (Task 5 Step 2 lưu ý).
- `frames[].imageUrl`: nếu frame object chưa có URL ảnh, Task 8 Step 2 cần resolve từ nguồn ảnh hiện có (xem cách RenderSettingsModal cũ / frame strip lấy ảnh). Không giả định field tồn tại.
- Repo ít test FE: chỉ thêm 2 test logic thuần, không ép test UI phức tạp.

**YAGNI tôn trọng:** không thêm dependency, không per-project profile, không preview động, không timeline.

## Execution Handoff

**Thứ tự thực thi:** Task 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 → 11. Task 1-3 độc lập (có thể song song qua subagent). Task 4 cần 1-3. Task 5-6 cần 4. Task 7-8 cần types ở Task 1. Task 9 cần Task 8 xong. Task 10-11 cuối.

**Lệnh verify chính (chạy trong `app_desktop/`):**
```bash
npx tsc --noEmit -p tsconfig.json
npx vitest run src/features/render
```

**Tiền điều kiện:** Plan A (`docs/superpowers/plans/2026-05-31-render-redesign-a-backend-profile.md`) đã merge + backend chạy `/render/profile`.

**Definition of done:**
- TS 0 lỗi, vitest render pass.
- Modal 12 tab mở/đổi tab/đổi setting/preview live OK trong dev.
- "Lưu mặc định" + "Render ngay" + nút ngoài hoạt động đúng spec.
- Ribbon không còn nút TTS; TtsModal + ModalContainers đã xóa; không còn import mồ côi.
- `docs/changes.md` có note ngày 2026-05-31.
