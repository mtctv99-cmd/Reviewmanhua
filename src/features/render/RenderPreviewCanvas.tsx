import { CSSProperties, useMemo } from "react";

import { RenderProfile } from "./RenderProfileTypes";

type RenderPreviewCanvasProps = {
  profile: RenderProfile;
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
        backgroundImage: `url("${profile.background.image_path}")`,
        backgroundSize: "cover",
        backgroundPosition: "center",
      };
    }
    if (frameImageUrl) {
      const blurStrength = Math.max(profile.background.blur_luma, profile.background.blur_chroma);
      const bgFlip = profile.animation.flip_horizontal ? " scaleX(-1)" : "";
      return {
        backgroundImage: `url("${frameImageUrl}")`,
        backgroundSize: "cover",
        backgroundPosition: "center",
        filter: `blur(${blurStrength / 2}px)`,
        transform: `scale(1.1)${bgFlip}`,
      };
    }
    return { background: "#000" };
  }, [profile.background, profile.animation.flip_horizontal, frameImageUrl]);

  const mainScale = profile.animation.auto_zoom_enabled
    ? 1 + profile.animation.zoom_delta_max
    : 1;
  const mainTransform = `scale(${mainScale})${profile.animation.flip_horizontal ? " scaleX(-1)" : ""}`;

  const logoStyle = useMemo<CSSProperties>(() => {
    const m = profile.logo.margin_px;
    const map: Record<RenderProfile["logo"]["position"], CSSProperties> = {
      br: { right: m, bottom: m },
      bl: { left: m, bottom: m },
      tr: { right: m, top: m },
      tl: { left: m, top: m },
    };
    return {
      position: "absolute",
      width: `${profile.logo.max_width_pct}%`,
      ...map[profile.logo.position],
    };
  }, [profile.logo]);

  const subtitleStyle = useMemo<CSSProperties>(() => {
    if (!profile.subtitle.enabled) return {};
    const sideKey = profile.subtitle.position === "top" ? "top" : "bottom";
    return {
      color: profile.subtitle.color,
      fontSize: profile.subtitle.size,
      fontFamily: profile.subtitle.font || undefined,
      [sideKey]: "6%",
      textShadow: profile.subtitle.stroke ? "0 0 4px rgba(0,0,0,0.85)" : undefined,
    } as CSSProperties;
  }, [profile.subtitle]);

  return (
    <div className="render-preview" style={{ aspectRatio: String(ratio) }}>
      <div className="render-preview__bg" style={bgStyle} />
      {frameImageUrl ? (
        <img
          className="render-preview__main"
          src={frameImageUrl}
          alt="preview"
          style={{ transform: mainTransform }}
        />
      ) : (
        <div className="render-preview__empty">Chưa có frame để xem trước</div>
      )}
      {profile.logo.enabled && profile.logo.file_path ? (
        <img
          className="render-preview__logo"
          src={profile.logo.file_path}
          alt="logo"
          style={logoStyle}
        />
      ) : null}
      {profile.subtitle.enabled ? (
        <div className="render-preview__subtitle" style={subtitleStyle}>
          Phụ đề mẫu
        </div>
      ) : null}
    </div>
  );
}
