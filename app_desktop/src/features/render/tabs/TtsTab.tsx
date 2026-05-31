import { TtsOptions } from "../renderProfileApi";
import { TtsEngineId } from "../RenderProfileTypes";

import { browseSingleFile, Field, TabProps } from "./_shared";

export function TtsTab({ store, ttsOptions }: TabProps & { ttsOptions: TtsOptions | null }) {
  const { tts } = store.profile;
  const engines = ttsOptions?.engines ?? [];
  const voices = ttsOptions?.voices_by_engine[tts.engine] ?? [];

  return (
    <div className="render-tab-grid">
      <Field label="Engine">
        <select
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

      {tts.engine === "f5_vivoice" ? (
        <>
          <Field label="Model dir">
            <div className="render-tab-browse">
              <input
                value={tts.f5_model_dir}
                onChange={(e) => store.setTtsField("f5_model_dir", e.target.value)}
                placeholder="Đường dẫn thư mục model"
              />
              <button
                type="button"
                onClick={async () => {
                  const picked = await browseSingleFile("Chọn model dir", [
                    { name: "Mọi tệp", extensions: ["*"] },
                  ]);
                  if (picked) store.setTtsField("f5_model_dir", picked);
                }}
              >
                Chọn…
              </button>
            </div>
          </Field>

          <Field label="Ref audio">
            <div className="render-tab-browse">
              <input
                value={tts.f5_ref_audio_path}
                onChange={(e) => store.setTtsField("f5_ref_audio_path", e.target.value)}
                placeholder="File audio tham chiếu"
              />
              <button
                type="button"
                onClick={async () => {
                  const picked = await browseSingleFile("Chọn ref audio", [
                    { name: "Audio", extensions: ["wav", "mp3", "flac", "m4a"] },
                  ]);
                  if (picked) store.setTtsField("f5_ref_audio_path", picked);
                }}
              >
                Chọn…
              </button>
            </div>
          </Field>

          <Field label="Ref text">
            <textarea
              value={tts.f5_ref_text}
              onChange={(e) => store.setTtsField("f5_ref_text", e.target.value)}
              rows={2}
            />
          </Field>
        </>
      ) : null}

      {tts.engine === "omnivoice" ? (
        <>
          <Field label="Num step">
            <input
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
