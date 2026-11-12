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

    let args: Vec<String> = std::env::args().collect();
    anyhow::ensure!(args.len() >= 5, "Usage: scene_narration_eval SOURCE.mk LIMIT OUTPUT_DIR COPIED_DB [START]");
    let project_path = &args[1];
    let limit_frames: usize = args[2].parse()?;
    let output_dir = PathBuf::from(&args[3]);
    std::fs::create_dir_all(&output_dir)?;
    let mut project: Project = serde_json::from_slice(&std::fs::read(project_path)?)?;
    let appdata = std::env::var("APPDATA")?;
    let settings_path = PathBuf::from(appdata).join("mk-studio-v2/settings.json");
    let settings: GlobalSettings = serde_json::from_slice(&std::fs::read(settings_path)?)?;
    let original_db = PathBuf::from(std::env::var("APPDATA")?).join("mk-studio-v2/story_context.db");
    anyhow::ensure!(std::fs::canonicalize(&args[4])? != std::fs::canonicalize(original_db)?, "Evaluation requires a copied database");
    let db = Arc::new(StoryDb::new(&PathBuf::from(&args[4]))?);
    let start_frame: usize = args.get(5).map(|s|s.parse()).transpose()?.unwrap_or(0);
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
    let frames: Vec<_> = (start_frame..(start_frame+target_count).min(all_scenes.len()))
        .map(|i| FrameRef {
            index: i,
            image_path: all_scenes[i].image_path.clone(),
        })
        .collect();

    println!(
        ">>> CHẠY SCENE NARRATION (REVIEW BẮT BUỘC) CHO {} FRAMES...",
        frames.len()
    );

    let engine = TwoCallNarrationEngine::new(
        settings.ai.api_key.clone(),
        settings.ai.base_url.clone(),
        settings.ai.models.main_model.clone(),
        settings.ai.narration_engine_v2.clone(),
        settings.ai.providers.clone(),
    )
    .with_correlation_id(format!("scene-eval-{}", uuid::Uuid::new_v4().simple()))
    .with_story_store(Some(db.clone()), Some(&sid), &format!("scene-eval-{}", uuid::Uuid::new_v4().simple()));

    let start_time = Instant::now();
    let results = engine
        .run(&frames, &sid, 0, &context, vec![], None, None, Some(&|stage, first, last| println!("stage={stage} F{}-F{}", first+1, last+1)), None, None)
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

    std::fs::write(output_dir.join("results.json"), serde_json::to_vec_pretty(&results)?)?;
    // Save only the isolated output copy.
    let mut flat: Vec<_> = project.chapters.iter_mut().flat_map(|c| c.scenes.iter_mut()).collect();
    for r in &results {
        if let Some(sc) = flat.get_mut(r.frame_index) {
            sc.narration_text = r.narration_text.clone();
            sc.audio_path = None;
            sc.pipeline_state = Some(mk_studio_lib::models::PipelineState { narration: Some(mk_studio_lib::models::NarrationState { evidence: serde_json::to_value(r)?, prompt_version: "narra-scene-v1".into(), segment: r.segment.clone(), text: r.narration_text.clone(), provider: r.writer_provider.clone(), model: r.writer_model.clone(), generated_at: 0 }), ..Default::default() });
        }
    }
    std::fs::write(output_dir.join("project.mk"), serde_json::to_vec_pretty(&project)?)?;
    println!(">>> Đã lưu lời kể vào project: {}", project_path);

    Ok(())
}
