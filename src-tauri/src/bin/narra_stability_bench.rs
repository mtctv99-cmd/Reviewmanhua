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
    let args: Vec<_> = std::env::args().collect();
    anyhow::ensure!(
        args.len() == 3,
        "Dùng: narra_stability_bench <project.mk> <thư mục có story_snapshot.db>"
    );
    let out = PathBuf::from(&args[2]);
    let project: Project = serde_json::from_str(&std::fs::read_to_string(&args[1])?)?;
    anyhow::ensure!(
        scoped_args_valid(&args),
        "Dùng: narra_stability_bench <project.mk> <thư mục có story_snapshot.db>"
    );
    let config = PathBuf::from(std::env::var("APPDATA")?).join("mk-studio-v2/settings.json");
    let settings: GlobalSettings = serde_json::from_str(&std::fs::read_to_string(config)?)?;
    let db = Arc::new(StoryDb::new(&out.join("story_snapshot.db"))?);
    let sid = project
        .story_id
        .as_deref()
        .ok_or_else(|| anyhow::anyhow!("Project phải chọn Story Art"))?;
    let profile = db.get_story_profile(sid)?;
    if std::env::var("NARRA_BENCH_REPLAY_ONLY").ok().as_deref() == Some("1") {
        let pid = format!("audit-{}-B", out.file_name().unwrap().to_string_lossy());
        let memory = db.story_memory_snapshot(sid, Some(&pid), None)?;
        std::fs::write(
            out.join("memory_after.json"),
            serde_json::to_string_pretty(&memory)?,
        )?;
        let mut metrics: serde_json::Value =
            serde_json::from_slice(&std::fs::read(out.join("metrics.json"))?)?;
        metrics["memory_revision"] = memory.revision.into();
        metrics["entities"] = memory.entities.len().into();
        metrics["facts"] = memory.facts.len().into();
        metrics["events"] = memory.timeline.len().into();
        metrics["conflicts"] = memory.conflicts.len().into();
        std::fs::write(
            out.join("metrics.json"),
            serde_json::to_vec_pretty(&metrics)?,
        )?;
        println!(
            "REPLAY verified revision={} facts={} events={}",
            memory.revision,
            memory.facts.len(),
            memory.timeline.len()
        );
        return Ok(());
    }
    let characters: Vec<_> = db
        .list_characters(sid)?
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
            .list_lore_docs(sid)?
            .iter()
            .map(|d| d.content.clone())
            .collect::<Vec<_>>()
            .join("\n"),
        session_window_size: project.session_window_size,
        ..Default::default()
    };
    let scenes: Vec<_> = project
        .chapters
        .iter()
        .flat_map(|c| c.scenes.iter())
        .collect();
    let mut collected = Vec::new();
    let started = Instant::now();
    let mut previous_project: Option<String> = None;
    let count = std::env::var("NARRA_BENCH_FRAME_COUNT")
        .ok()
        .and_then(|v| v.parse::<usize>().ok())
        .unwrap_or(50);
    anyhow::ensure!((2..=200).contains(&count), "Frame count phải từ 2 đến 200");
    let first = std::env::var("NARRA_BENCH_START_INDEX")
        .ok()
        .and_then(|v| v.parse::<usize>().ok())
        .unwrap_or(66);
    let middle = first + count / 2;
    let end = first + count;
    anyhow::ensure!(
        end <= scenes.len(),
        "Đoạn benchmark vượt số frame của project"
    );
    for (part, start, end) in [("A", first, middle), ("B", middle, end)] {
        let pid = format!(
            "audit-{}-{}",
            out.file_name().unwrap().to_string_lossy(),
            part
        );
        if let Some(parent) = &previous_project {
            db.set_project_predecessor(sid, &pid, Some(parent))?;
        }
        let engine = TwoCallNarrationEngine::new(
            settings.ai.api_key.clone(),
            settings.ai.base_url.clone(),
            settings.ai.models.main_model.clone(),
            settings.ai.narration_engine_v2.clone(),
            settings.ai.providers.clone(),
        )
        .with_story_store(Some(db.clone()), Some(sid), &pid)
        .with_source_images(scenes.iter().map(|s| s.image_path.clone()).collect());
        let frames: Vec<_> = (start..end)
            .map(|i| FrameRef {
                index: i,
                image_path: scenes[i].image_path.clone(),
            })
            .collect();
        let seeds = if part == "A" {
            scenes[..start]
                .iter()
                .rev()
                .take(10)
                .rev()
                .map(|s| s.narration_text.clone())
                .collect()
        } else {
            vec![]
        };
        let done = |results: &[mk_studio_lib::narration_v2::FrameResult], _tts_ready: bool| {
            println!(
                "part={} batch={}-{} frames={} elapsed={:.1}s",
                part,
                results.first().unwrap().frame_index + 1,
                results.last().unwrap().frame_index + 1,
                results.len(),
                started.elapsed().as_secs_f64()
            );
            Ok(())
        };
        let result = engine
            .run(
                &frames,
                sid,
                0,
                &context,
                seeds,
                None,
                Some(&done),
                None,
                None,
                None,
            )
            .await;
        match result {
            Ok(results) => {
                collected.extend(results);
            }
            Err(error) => {
                std::fs::write(out.join("error.txt"), error.to_string())?;
                break;
            }
        }
        previous_project = Some(pid);
        std::fs::write(
            out.join("results.json"),
            serde_json::to_string_pretty(&collected)?,
        )?;
    }
    let saved = db.get_story_profile(sid)?;
    let memory = db.story_memory_snapshot(sid, previous_project.as_deref(), None)?;
    std::fs::write(
        out.join("memory_after.json"),
        serde_json::to_string_pretty(&memory)?,
    )?;
    std::fs::write(
        out.join("story_after.json"),
        serde_json::to_string_pretty(&saved)?,
    )?;
    std::fs::write(out.join("metrics.json"),serde_json::json!({"frames":collected.len(),"expected_frames":count,"elapsed_secs":started.elapsed().as_secs_f64(),"sessions":saved.sessions.len(),"character_bible_count":characters.len(),"memory_revision":memory.revision,"entities":memory.entities.len(),"facts":memory.facts.len(),"events":memory.timeline.len(),"conflicts":memory.conflicts.len()}).to_string())?;
    println!(
        "DONE frames={} elapsed={:.1}s sessions={} memory_revision={} facts={}",
        collected.len(),
        started.elapsed().as_secs_f64(),
        saved.sessions.len(),
        memory.revision,
        memory.facts.len()
    );
    anyhow::ensure!(
        collected.len() == count,
        "Benchmark không hoàn thành đủ frame"
    );
    Ok(())
}

fn scoped_args_valid(args: &[String]) -> bool {
    args.len() == 3
}
