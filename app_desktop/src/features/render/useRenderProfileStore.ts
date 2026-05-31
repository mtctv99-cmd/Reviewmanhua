import { useCallback, useMemo, useReducer } from "react";

import {
  RenderProfile,
  RenderProfileAnimation,
  RenderProfileAudio,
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
    }),
    [],
  );

  return { profile, ...api } as RenderProfileStore;
}
