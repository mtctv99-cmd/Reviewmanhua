import { TtsOptions } from "../renderProfileApi";
import { TtsEngineId } from "../RenderProfileTypes";

import { BrowsePathField, browseSingleFile, Field, TabProps } from "./_shared";

export function TtsTab({ store, ttsOptions }: TabProps & { ttsOptions: TtsOptions | null }) {
  const { tts } = store.profile;
  const engines = ttsOptions?.engines ?? [];
  const voices = ttsOptions?.voices_by_engine[tts.engine] ?? [];

  return (
    <div className="render-tab-grid">
      <Field label="Engine">
        <select
          className="modern-select"
          value={tts.engine}
          onChange={(e) => store.setTtsField("engine", e.target.value as TtsEngineId)}
        >
          {engines.length === 0 ? <option value={tts.engine}>{tts.engine}</option> : null}
          {engines.map((engine) => (
            <option key={engine.id} value={engine.id}>
              {engine.name}
            </option>
          ))}
        </select>
      </Field>

      <Field label="Giọng">
        <select
          className="modern-select"
          value={tts.voice_id}
          onChange={(e) => store.setTtsField("voice_id", e.target.value)}
        >
          <option value="">— mặc định —</option>
          {voices.map((voice) => (
            <option key={voice.id} value={voice.id}>
              {voice.name}
              {voice.locale ? ` (${voice.locale})` : ""}
            </option>
          ))}
        </select>
      </Field>

      {tts.engine === "omnivoice" ? (
        <>
          <Field label="Num step">
            <input
              className="input"
              type="number"
              value={tts.omnivoice_num_step ?? ""}
              onChange={(e) =>
                store.setTtsField(
                  "omnivoice_num_step",
                  e.target.value ? Number(e.target.value) : null,
                )
              }
            />
          </Field>
          <Field label="Guidance scale">
            <input
              className="input"
              type="number"
              step="0.1"
              value={tts.omnivoice_guidance_scale ?? ""}
              onChange={(e) =>
                store.setTtsField(
                  "omnivoice_guidance_scale",
                  e.target.value ? Number(e.target.value) : null,
                )
              }
            />
          </Field>
        </>
      ) : null}
    </div>
  );
}
