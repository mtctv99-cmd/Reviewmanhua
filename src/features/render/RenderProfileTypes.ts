export type TtsEngineId = "edge" | "google" | "vbee" | "omnivoice";
export type BackgroundMode = "blur" | "solid" | "image";
export type TransitionType = "none" | "fade" | "wipe" | "slide" | "dissolve";
export type LogoPosition = "br" | "bl" | "tr" | "tl";
export type ResolutionId = "720p" | "1080p";
export type AspectRatio = "16:9" | "9:16" | "1:1";
export type QualityPreset = "fast" | "balanced" | "high";
export type FpsValue = 24 | 25 | 30 | 60;

export type RenderProfileTts = {
  engine: TtsEngineId;
  voice_id: string;
  ref_audio_path: string;
  ref_text: string;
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
  flip_horizontal: boolean;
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
  stroke: boolean;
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
  type: string;
  file_path: string;
  duration: number;
};

export type RenderProfilePlayback = {
  speed: number;
};

export type RenderProfileAntiCopyright = {
  enabled: boolean;
  preset: "gentle" | "medium" | "aggressive";
  grain_strength: number;
  crop_percent: number;
  color_shift: boolean;
  hue_shift: boolean;
  vignette: boolean;
  micro_crop: boolean;
  flip_horizontal: boolean;
  running_text: string;
  running_watermark: boolean;
  running_opacity: number;
  watermark_motion: "jump" | "orbit";
  overlay_border: boolean;
  border_style: string;
  overlay_video: boolean;
  overlay_video_path: string;
  overlay_video_speed: number;
  overlay_video_chromakey: string;
  overlay_video_opacity: number;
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
  playback: RenderProfilePlayback;
  draft_mode: boolean;
  anti_copyright: RenderProfileAntiCopyright;
};

export function createDefaultRenderProfile(): RenderProfile {
  return {
    tts: {
      engine: "omnivoice",
      voice_id: "",
      ref_audio_path: "",
      ref_text: "",
      omnivoice_num_step: null,
      omnivoice_guidance_scale: null,
    },
    audio: { frame_silence_seconds: 0.35, master_volume: 1 },
    animation: {
      auto_zoom_enabled: true,
      zoom_delta_max: 0.08,
      zoom_speed: 1,
      flip_horizontal: false,
    },
    background: {
      mode: "blur",
      blur_luma: 20,
      blur_chroma: 4,
      color: "#000000",
      image_path: "",
    },
    transition: { type: "fade", duration: 0.45 },
    logo: {
      enabled: true,
      file_path: "builtin:isekai",
      position: "br",
      margin_px: 16,
      max_width_pct: 12,
    },
    output: { resolution: "720p", fps: 30, quality_preset: "fast" },
    subtitle: {
      enabled: false,
      font: "",
      size: 36,
      color: "#FFFFFF",
      stroke: true,
      position: "bottom",
    },
    aspect: { ratio: "16:9" },
    intro_outro: { intro_path: "", outro_path: "" },
    bgm: { file_path: "", volume: 0.3, ducking: true },
    midroll: [],
    playback: { speed: 1.0 },
    draft_mode: false,
    anti_copyright: {
      enabled: true,
      preset: "aggressive",
      // ponytail: bong bóng overlay đủ kháng bản quyền; mặc định grain=0 để H.264 nén nhẹ và nét chữ
      grain_strength: 0,
      crop_percent: 8,
      color_shift: true,
      hue_shift: true,
      vignette: true,
      micro_crop: true,
      flip_horizontal: true,
      running_text: "@maikastudio",
      running_watermark: true,
      running_opacity: 30,
      watermark_motion: "jump",
      overlay_border: false,
      border_style: "neon_flush",
      overlay_video: true,
      overlay_video_path: "builtin:bubbles",
      overlay_video_speed: 1.0,
      overlay_video_chromakey: "#2BBF80",
      overlay_video_opacity: 25,
    },
  };
}
