import { BrowsePathField, browseSingleFile, Field, TabProps } from "./_shared";

export function IntroOutroTab({ store }: TabProps) {
  const { intro_outro } = store.profile;

  return (
    <div className="render-tab">
      <Field label="Video Intro (Đầu video)" hint="File video ghép vào phần mở đầu (hỗ trợ MP4, MOV, MKV).">
        <BrowsePathField
          value={intro_outro.intro_path}
          placeholder="Đường dẫn file video intro..."
          buttonTitle="Chọn video intro"
          onChange={(next) => store.setIntroOutroField("intro_path", next)}
          onBrowse={() =>
            browseSingleFile("Chọn video Intro", [
              { name: "File video", extensions: ["mp4", "mov", "mkv", "avi", "webm"] },
            ])
          }
        />
      </Field>

      <div style={{ marginTop: "1rem" }}>
        <Field label="Video Outro (Cuối video)" hint="File video ghép vào phần kết thúc video.">
          <BrowsePathField
            value={intro_outro.outro_path}
            placeholder="Đường dẫn file video outro..."
            buttonTitle="Chọn video outro"
            onChange={(next) => store.setIntroOutroField("outro_path", next)}
            onBrowse={() =>
              browseSingleFile("Chọn video Outro", [
                { name: "File video", extensions: ["mp4", "mov", "mkv", "avi", "webm"] },
              ])
            }
          />
        </Field>
      </div>
    </div>
  );
}
