import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useRenderProfileStore } from "../useRenderProfileStore";

describe("useRenderProfileStore", () => {
  it("patch field giu nguyen field khac", () => {
    const { result } = renderHook(() => useRenderProfileStore());
    act(() => result.current.setTtsField("voice_id", "v1"));
    expect(result.current.profile.tts.voice_id).toBe("v1");
    expect(result.current.profile.tts.engine).toBe("omnivoice");
  });

  it("hydrate ghi de toan bo profile", () => {
    const { result } = renderHook(() => useRenderProfileStore());
    act(() =>
      result.current.hydrate({
        ...result.current.profile,
        output: { ...result.current.profile.output, resolution: "1080p" },
      }),
    );
    expect(result.current.profile.output.resolution).toBe("1080p");
  });

  it("reset tra ve default", () => {
    const { result } = renderHook(() => useRenderProfileStore());
    act(() => result.current.setTtsField("voice_id", "x"));
    act(() => result.current.reset());
    expect(result.current.profile.tts.voice_id).toBe("");
  });

  it("patch intro_outro giu nguyen field khac", () => {
    const { result } = renderHook(() => useRenderProfileStore());
    act(() => result.current.setIntroOutroField("intro_path", "C:/intro.mp4"));
    expect(result.current.profile.intro_outro.intro_path).toBe("C:/intro.mp4");
    expect(result.current.profile.intro_outro.outro_path).toBe("");
  });
});
