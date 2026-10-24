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
    expect(p.logo.enabled).toBe(true);
    expect(p.logo.file_path).toBe("builtin:isekai");
    expect(p.logo.position).toBe("tr");
    expect(p.output.resolution).toBe("1080p");
    expect(p.output.quality_preset).toBe("fast");
    expect(p.aspect.ratio).toBe("16:9");
    expect(p.anti_copyright.enabled).toBe(true);
    expect(p.anti_copyright.preset).toBe("aggressive");
    expect(p.anti_copyright.grain_strength).toBe(0);
    expect(p.anti_copyright.crop_percent).toBe(8);
    expect(p.anti_copyright.color_shift).toBe(false);
    expect(p.anti_copyright.hue_shift).toBe(false);
    expect(p.anti_copyright.vignette).toBe(false);
    expect(p.anti_copyright.micro_crop).toBe(false);
    expect(p.anti_copyright.flip_horizontal).toBe(false);
    expect(p.anti_copyright.running_text).toBe("@maikastudio");
    expect(p.anti_copyright.running_watermark).toBe(true);
    expect(p.anti_copyright.running_opacity).toBe(30);
    expect(p.anti_copyright.watermark_motion).toBe("jump");
    expect(p.anti_copyright.overlay_border).toBe(false);
    expect(p.anti_copyright.border_style).toBe("none");
    expect(p.anti_copyright.overlay_video).toBe(true);
    expect(p.anti_copyright.overlay_video_path).toBe("builtin:bubbles");
    expect(p.anti_copyright.overlay_video_speed).toBe(1.0);
    expect(p.anti_copyright.overlay_video_chromakey).toBe("#2BBF80");
    expect(p.anti_copyright.overlay_video_opacity).toBe(8);
  });

  it("instances doc lap (deep clone)", () => {
    const a = createDefaultRenderProfile();
    const b = createDefaultRenderProfile();
    a.tts.voice_id = "x";
    expect(b.tts.voice_id).toBe("");
  });
});
