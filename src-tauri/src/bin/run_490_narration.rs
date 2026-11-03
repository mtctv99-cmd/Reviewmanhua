use anyhow::Result;
use mk_studio_lib::{
    models::{CharacterMemory, GlobalSettings, Project},
    narration_v2::{
        context_pack::{format_character_bible, StoryPromptContext},
        FrameRef, TwoCallNarrationEngine,
    },
    story_db::StoryDb,
};
use std::{path::PathBuf, sync::Arc, time::Instant};

#[tokio::main]
async fn main() -> Result<()> {
    env_logger::Builder::from_env(
        env_logger::Env::default().default_filter_or("mk_studio_lib::narration_v2=info"),
    )
    .format_timestamp_millis()
    .init();

    let project_path = std::env::args().nth(1).unwrap_or_else(|| {
        "G:/My Drive/1.Manhua/3.Ta Trời Sinh Là Nhân Vật Phản Diện/project/490sinh la nhan avt.mk".to_string()
    });

    let limit_frames: usize = std::env::args()
        .nth(2)
        .and_then(|s| s.parse().ok())
        .unwrap_or(5);

    println!(">>> NẠP PROJECT: {}", project_path);
    let project_bytes = std::fs::read(&project_path)?;
    let mut project: Project = serde_json::from_slice(&project_bytes)?;

    let appdata = std::env::var("APPDATA")?;
    let db_path = PathBuf::from(&appdata).join("mk-studio-v2/story_context.db");
    let settings_path = PathBuf::from(&appdata).join("mk-studio-v2/settings.json");

    let settings: GlobalSettings = serde_json::from_slice(&std::fs::read(&settings_path)?)?;
    let db = Arc::new(StoryDb::new(&db_path)?);

    let sid = project
        .story_id
        .clone()
        .unwrap_or_else(|| "story_1787904970268".to_string());
    let profile = db.get_story_profile(&sid)?;

    let characters: Vec<_> = db
        .list_characters(&sid)?
        .into_iter()
        .map(|c| CharacterMemory {
            name: c.canonical_name,
            aliases: c.aliases,
            gender: c.gender,
            role: c.role,
            appearance: c.appearance,
            speech_style: c.speech_style,
            description: c.description,
        })
        .collect();

    println!(">>> BIBLE CAST: {} nhân vật", characters.len());
    for c in &characters {
        println!("  - {} ({}): {:?}", c.name, c.role, c.aliases);
    }

    let context = StoryPromptContext {
        story_summary: profile.summary,
        bible_digest: format_character_bible(&characters),
        name_aliases: characters
            .iter()
            .flat_map(|c| c.aliases.iter().map(|a| (a.clone(), c.name.clone())))
            .collect(),
        tone: profile.tone,
        style_guide: format!("{}\n{}", profile.style_guide, profile.narration_notes),
        lore_digest: db
            .list_lore_docs(&sid)?
            .iter()
            .map(|d| d.content.clone())
            .collect::<Vec<_>>()
            .join("\n"),
        session_window_size: project.session_window_size,
        ..Default::default()
    };

    let all_scenes: Vec<_> = project
        .chapters
        .iter()
        .flat_map(|c| c.scenes.iter())
        .collect();

    let target_count = limit_frames.min(all_scenes.len());
    let frames: Vec<_> = (0..target_count)
        .map(|i| FrameRef {
            index: i,
            image_path: all_scenes[i].image_path.clone(),
        })
        .collect();

    println!(
        ">>> CHẠY NARRATION ONE-CALL (TẮT QC) CHO {} FRAMES...",
        frames.len()
    );

    let engine = TwoCallNarrationEngine::new(
        settings.ai.api_key.clone(),
        settings.ai.base_url.clone(),
        settings.ai.models.main_model.clone(),
        settings.ai.narration_engine_v2.clone(),
        settings.ai.providers.clone(),
    )
    .without_qc();

    let start_time = Instant::now();
    let results = engine
        .run(&frames, &sid, 0, &context, vec![], None, None, None, None, None)
        .await?;

    println!("\n============================================================");
    println!(">>> KẾT QUẢ NARRATION TEXT TẬP 490 (KHÔNG QC):");
    println!("============================================================");
    for r in &results {
        println!("\n[FRAME {}] (Ảnh: {})", r.frame_index + 1, all_scenes[r.frame_index].image_path);
        println!("Lời kể: {}", r.narration_text);
        if !r.warnings.is_empty() {
            println!("  (Warnings: {:?})", r.warnings);
        }
    }
    println!("\nThời gian chạy: {:.2}s cho {} frames", start_time.elapsed().as_secs_f64(), results.len());

    // Cập nhật lại vào project file nếu kết quả hợp lệ
    let mut flat: Vec<_> = project.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
    for r in &results {
        if let Some(sc) = flat.get_mut(r.frame_index) {
            sc.narration_text = r.narration_text.clone();
        }
    }
    std::fs::write(&project_path, serde_json::to_vec_pretty(&project)?)?;
    println!(">>> Đã lưu lời kể vào project: {}", project_path);

    Ok(())
}
