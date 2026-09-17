import { describe, expect, it } from "vitest";

import { createDefaultRenderProfile } from "../RenderProfileTypes";

describe("createDefaultRenderProfile", () => {
  it("tra ve shape phase 1 day du", () => {
    const p = createDefaultRenderProfile();
    expect(p.tts.engine).toBe("omnivoice");
    expect(p.audio.frame_silence_seconds).toBe(0.35);
    expect(p.audio.master_volume).toBe(1);
    expect(p.animation.auto_zoom_enabled).toBe(true);
    expect(p.animation.flip_horizontal).toBe(false);
    expect(p.background.mode).toBe("blur");
    expect(p.transition.type).toBe("fade");
    expect(p.logo.enabled).toBe(false);
    expect(p.output.resolution).toBe("720p");
    expect(p.aspect.ratio).toBe("16:9");
    expect(p.anti_copyright.enabled).toBe(false);
    expect(p.anti_copyright.grain_strength).toBe(8);
  });

  it("instances doc lap (deep clone)", () => {
    const a = createDefaultRenderProfile();
    const b = createDefaultRenderProfile();
    a.tts.voice_id = "x";
    expect(b.tts.voice_id).toBe("");
  });
});
