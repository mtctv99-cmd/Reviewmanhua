import { useCallback, useMemo, useReducer } from "react";

import {
  RenderProfile,
  RenderProfileAnimation,
  RenderProfileAudio,
  RenderProfileBackground,
  RenderProfileLogo,
  RenderProfileOutput,
  RenderProfilePlayback,
  RenderProfileSubtitle,
  RenderProfileAspect,
  RenderProfileTransition,
  RenderProfileTts,
  RenderProfileBgm,
  RenderProfileIntroOutro,
  RenderProfileAntiCopyright,
  createDefaultRenderProfile,
} from "./RenderProfileTypes";

type Action =
  | { type: "hydrate"; profile: RenderProfile }
  | { type: "reset" }
  | { type: "patchTts"; key: keyof RenderProfileTts; value: any }
  | { type: "patchAudio"; key: keyof RenderProfileAudio; value: number }
  | { type: "patchAnimation"; key: keyof RenderProfileAnimation; value: any }
  | { type: "patchBackground"; key: keyof RenderProfileBackground; value: any }
  | { type: "patchTransition"; key: keyof RenderProfileTransition; value: any }
  | { type: "patchLogo"; key: keyof RenderProfileLogo; value: any }
  | { type: "patchOutput"; key: keyof RenderProfileOutput; value: any }
  | { type: "patchSubtitle"; key: keyof RenderProfileSubtitle; value: any }
  | { type: "patchAspect"; key: keyof RenderProfileAspect; value: any }
  | { type: "patchPlayback"; key: keyof RenderProfilePlayback; value: number }
  | { type: "patchBgm"; key: keyof RenderProfileBgm; value: any }
  | { type: "patchIntroOutro"; key: keyof RenderProfileIntroOutro; value: any }
  | { type: "patchDraftMode"; value: boolean }
  | { type: "patchAntiCopyright"; key: keyof RenderProfileAntiCopyright; value: any }
  | { type: "patchAntiCopyrightBatch"; patch: Partial<RenderProfileAntiCopyright> };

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
      return {
        ...state,
        animation: { ...state.animation, [action.key]: action.value },
      };
    case "patchBackground":
      return {
        ...state,
        background: { ...state.background, [action.key]: action.value },
      };
    case "patchTransition":
      return {
        ...state,
        transition: { ...state.transition, [action.key]: action.value },
      };
    case "patchLogo":
      return { ...state, logo: { ...state.logo, [action.key]: action.value } };
    case "patchOutput":
      return { ...state, output: { ...state.output, [action.key]: action.value } };
    case "patchSubtitle":
      return { ...state, subtitle: { ...state.subtitle, [action.key]: action.value } };
    case "patchAspect":
      return { ...state, aspect: { ...state.aspect, [action.key]: action.value } };
    case "patchPlayback":
      return { ...state, playback: { ...state.playback, [action.key]: action.value } };
    case "patchBgm":
      return { ...state, bgm: { ...state.bgm, [action.key]: action.value } };
    case "patchIntroOutro":
      return {
        ...state,
        intro_outro: { ...state.intro_outro, [action.key]: action.value },
      };
    case "patchDraftMode":
      return { ...state, draft_mode: action.value };
    case "patchAntiCopyright":
      return {
        ...state,
        anti_copyright: { ...state.anti_copyright, [action.key]: action.value },
      };
    case "patchAntiCopyrightBatch":
      return {
        ...state,
        anti_copyright: { ...state.anti_copyright, ...action.patch },
      };
    default:
      return state;
  }
}

export type RenderProfileStore = {
  profile: RenderProfile;
  hydrate: (profile: RenderProfile) => void;
  reset: () => void;
  setTtsField: <K extends keyof RenderProfileTts>(key: K, value: RenderProfileTts[K]) => void;
  setAudioField: <K extends keyof RenderProfileAudio>(
    key: K,
    value: RenderProfileAudio[K],
  ) => void;
  setAnimationField: <K extends keyof RenderProfileAnimation>(
    key: K,
    value: RenderProfileAnimation[K],
  ) => void;
  setBackgroundField: <K extends keyof RenderProfileBackground>(
    key: K,
    value: RenderProfileBackground[K],
  ) => void;
  setTransitionField: <K extends keyof RenderProfileTransition>(
    key: K,
    value: RenderProfileTransition[K],
  ) => void;
  setLogoField: <K extends keyof RenderProfileLogo>(key: K, value: RenderProfileLogo[K]) => void;
  setOutputField: <K extends keyof RenderProfileOutput>(
    key: K,
    value: RenderProfileOutput[K],
  ) => void;
  setSubtitleField: <K extends keyof RenderProfileSubtitle>(
    key: K,
    value: RenderProfileSubtitle[K],
  ) => void;
  setAspectField: <K extends keyof RenderProfileAspect>(
    key: K,
    value: RenderProfileAspect[K],
  ) => void;
  setPlaybackField: <K extends keyof RenderProfilePlayback>(
    key: K,
    value: RenderProfilePlayback[K],
  ) => void;
  setBgmField: <K extends keyof RenderProfileBgm>(key: K, value: RenderProfileBgm[K]) => void;
  setIntroOutroField: <K extends keyof RenderProfileIntroOutro>(key: K, value: RenderProfileIntroOutro[K]) => void;
  setDraftMode: (value: boolean) => void;
  setAntiCopyrightField: <K extends keyof RenderProfileAntiCopyright>(key: K, value: RenderProfileAntiCopyright[K]) => void;
  patchAntiCopyrightBatch: (patch: Partial<RenderProfileAntiCopyright>) => void;
  applyAntiCopyrightPreset: (preset: "gentle" | "medium" | "aggressive") => void;
};

export function useRenderProfileStore(): RenderProfileStore {
  const [profile, dispatch] = useReducer(reducer, undefined, createDefaultRenderProfile);

  const api = useMemo(
    () => ({
      hydrate: (p: RenderProfile) => dispatch({ type: "hydrate", profile: p }),
      reset: () => dispatch({ type: "reset" }),
      setTtsField: (key: keyof RenderProfileTts, value: unknown) =>
        dispatch({ type: "patchTts", key, value }),
      setAudioField: (key: keyof RenderProfileAudio, value: number) =>
        dispatch({ type: "patchAudio", key, value }),
      setAnimationField: (key: keyof RenderProfileAnimation, value: unknown) =>
        dispatch({ type: "patchAnimation", key, value }),
      setBackgroundField: (key: keyof RenderProfileBackground, value: unknown) =>
        dispatch({ type: "patchBackground", key, value }),
      setTransitionField: (key: keyof RenderProfileTransition, value: unknown) =>
        dispatch({ type: "patchTransition", key, value }),
      setLogoField: (key: keyof RenderProfileLogo, value: unknown) =>
        dispatch({ type: "patchLogo", key, value }),
      setOutputField: (key: keyof RenderProfileOutput, value: unknown) =>
        dispatch({ type: "patchOutput", key, value }),
      setSubtitleField: (key: keyof RenderProfileSubtitle, value: unknown) =>
        dispatch({ type: "patchSubtitle", key, value }),
      setAspectField: (key: keyof RenderProfileAspect, value: unknown) =>
        dispatch({ type: "patchAspect", key, value }),
      setPlaybackField: (key: keyof RenderProfilePlayback, value: number) =>
        dispatch({ type: "patchPlayback", key, value }),
      setBgmField: (key: keyof RenderProfileBgm, value: unknown) =>
        dispatch({ type: "patchBgm", key, value }),
      setIntroOutroField: (key: keyof RenderProfileIntroOutro, value: unknown) =>
        dispatch({ type: "patchIntroOutro", key, value }),
      setDraftMode: (value: boolean) => dispatch({ type: "patchDraftMode", value }),
      setAntiCopyrightField: (key: keyof RenderProfileAntiCopyright, value: unknown) =>
        dispatch({ type: "patchAntiCopyright", key, value }),
      patchAntiCopyrightBatch: (patch: Partial<RenderProfileAntiCopyright>) =>
        dispatch({ type: "patchAntiCopyrightBatch", patch }),
      applyAntiCopyrightPreset: (preset: "gentle" | "medium" | "aggressive") => {
        if (preset === "gentle") {
          dispatch({
            type: "patchAntiCopyrightBatch",
            patch: {
              preset: "gentle",
              grain_strength: 8,
              crop_percent: 4,
              color_shift: true,
              hue_shift: false,
              vignette: false,
              micro_crop: true,
              flip_horizontal: false,
              running_text: "@maikastudio",
              running_watermark: true,
              running_opacity: 30,
              watermark_motion: "jump",
            },
          });
        } else if (preset === "medium") {
          dispatch({
            type: "patchAntiCopyrightBatch",
            patch: {
              preset: "medium",
              grain_strength: 12,
              crop_percent: 6,
              color_shift: true,
              hue_shift: true,
              vignette: true,
              micro_crop: true,
              flip_horizontal: false,
              running_text: "@maikastudio",
              running_watermark: true,
              running_opacity: 30,
              watermark_motion: "jump",
            },
          });
        } else if (preset === "aggressive") {
          dispatch({
            type: "patchAntiCopyrightBatch",
            patch: {
              preset: "aggressive",
              grain_strength: 18,
              crop_percent: 8,
              color_shift: true,
              hue_shift: true,
              vignette: true,
              micro_crop: true,
              flip_horizontal: false,
              running_text: "@maikastudio",
              running_watermark: true,
              running_opacity: 30,
              watermark_motion: "jump",
            },
          });
        }
      },
    }),
    [],
  );

  return { profile, ...api } as RenderProfileStore;
}
