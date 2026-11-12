use mk_studio_lib::models::{CharacterMemory, GlobalSettings};
use mk_studio_lib::narration_v2::context_pack::{format_character_bible, StoryPromptContext};
use mk_studio_lib::narration_v2::{FrameRef, NarrationRunStopped, TwoCallNarrationEngine};
use mk_studio_lib::story_db::StoryDb;
use serde_json::json;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("warn")).init();
    let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .to_path_buf();
    let input_dir = std::env::var_os("NARRA_BENCH_INPUT_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| repo.join("test_output/bench_matrix_50f/draft_frames"));
    let mut all_paths = std::fs::read_dir(&input_dir)?
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| {
            path.extension()
                .is_some_and(|ext| ext.eq_ignore_ascii_case("jpg"))
        })
        .collect::<Vec<_>>();
    all_paths.sort();
    if let Some(limit) = std::env::var("NARRA_BENCH_FRAME_LIMIT")
        .ok()
        .and_then(|s| s.parse::<usize>().ok())
    {
        all_paths.truncate(limit);
    }
    let paths = all_paths;
    eprintln!(
        "Benchmarking {} ordered frames (duplicates retained).",
        paths.len()
    );
    anyhow::ensure!(!paths.is_empty(), "No unique input frames found");

    let appdata = std::env::var("APPDATA")?;
    let settings_path = PathBuf::from(appdata).join("mk-studio-v2/settings.json");
    let settings: GlobalSettings = serde_json::from_slice(&std::fs::read(settings_path)?)?;
    let mut ai = settings.ai;
    if let Some(batch_size) = std::env::var("NARRA_BENCH_BATCH_SIZE")
        .ok()
        .and_then(|s| s.parse::<usize>().ok())
    {
        ai.narration_engine_v2.batch_size = batch_size.clamp(1, 8);
    }
    let analyst_model =
        std::env::var("NARRA_BENCH_ANALYST_MODEL").unwrap_or_else(|_| "gemini-3.8-flash".into());
    let analyst_provider =
        std::env::var("NARRA_BENCH_ANALYST_PROVIDER").unwrap_or_else(|_| "server_hub_cloud".into());
    let writer_model =
        std::env::var("NARRA_BENCH_WRITER_MODEL").unwrap_or_else(|_| analyst_model.clone());
    let writer_provider =
        std::env::var("NARRA_BENCH_WRITER_PROVIDER").unwrap_or_else(|_| analyst_provider.clone());
    let endpoint = std::env::var("NARRA_BENCH_ENDPOINT").unwrap_or_default();
    if !endpoint.is_empty() {
        if let Some(p) = ai.providers.iter_mut().find(|provider| provider.id == analyst_provider) {
            p.base_url = endpoint.clone();
        }
        if let Some(p) = ai.providers.iter_mut().find(|provider| provider.id == writer_provider) {
            p.base_url = endpoint.clone();
        }
    }
    anyhow::ensure!(
        ai.providers
            .iter()
            .any(|p| p.id == analyst_provider && p.enabled),
        "Analyst provider is missing or disabled"
    );
    let use_sessions = std::env::var("NARRA_BENCH_USE_SESSIONS").is_ok_and(|s| s == "1");
    anyhow::ensure!(
        ai.providers
            .iter()
            .any(|p| p.id == writer_provider && p.enabled),
        "Writer provider is missing or disabled"
    );
    ai.narration_engine_v2.analyst.tiers = vec![mk_studio_lib::models::NarrationTier {
        provider_id: analyst_provider.clone(),
        model: analyst_model.clone(),
    }];
    ai.narration_engine_v2.qc.tiers = vec![mk_studio_lib::models::NarrationTier {
        provider_id: writer_provider.clone(),
        model: writer_model.clone(),
    }];
    if let Ok(list) = std::env::var("NARRA_BENCH_ANALYST_MODELS") {
        let tiers = list
            .split(',')
            .map(str::trim)
            .filter(|m| !m.is_empty())
            .map(|m| mk_studio_lib::models::NarrationTier {
                provider_id: analyst_provider.clone(),
                model: m.to_string(),
            })
            .collect::<Vec<_>>();
        if !tiers.is_empty() {
            ai.narration_engine_v2.analyst.tiers = tiers;
        }
    }
    let benchmark_story_id = std::env::var("NARRA_BENCH_SESSION_ID").unwrap_or_else(|_| {
        format!(
            "benchmark-50-{}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_secs()
        )
    });
    let source_story_id = std::env::var("NARRA_BENCH_STORY_ID").ok();
    // Production parity: dùng đúng story store (run/fingerprint/session/journal như app).
    let story_store = std::env::var("NARRA_BENCH_STORY_STORE").is_ok_and(|s| s == "1");
    anyhow::ensure!(
        !story_store || source_story_id.is_some(),
        "NARRA_BENCH_STORY_STORE=1 cần NARRA_BENCH_STORY_ID"
    );
    // Ghi run/journal vào story store: bắt buộc DB copy, không đụng DB production.
    anyhow::ensure!(
        !story_store || std::env::var_os("NARRA_BENCH_STORY_DB").is_some(),
        "NARRA_BENCH_STORY_STORE=1 cần NARRA_BENCH_STORY_DB trỏ bản copy của story_context.db"
    );
    let story_project_id =
        std::env::var("NARRA_BENCH_PROJECT_ID").unwrap_or_else(|_| benchmark_story_id.clone());
    let story_db = if source_story_id.is_some() || story_store {
        let path = match std::env::var_os("NARRA_BENCH_STORY_DB") {
            Some(path) => PathBuf::from(path),
            None => PathBuf::from(std::env::var("APPDATA")?).join("mk-studio-v2/story_context.db"),
        };
        Some(std::sync::Arc::new(StoryDb::new(&path)?))
    } else {
        None
    };
    let engine = TwoCallNarrationEngine::new(
        ai.api_key.clone(),
        ai.base_url.clone(),
        ai.models.main_model.clone(),
        ai.narration_engine_v2.clone(),
        ai.providers.clone(),
    );
    let combined_call = std::env::var("NARRA_BENCH_COMBINED_CALL").is_ok_and(|s| s == "1");
    let engine = if combined_call { engine.with_combined_call() } else { engine };
    let vision_sessions = std::env::var("NARRA_BENCH_VISION_SESSION").map_or(true, |s| s != "0");
    let engine = if use_sessions {
        if vision_sessions {
            engine.with_vision_sessions()
        } else {
            engine
        }
    } else {
        engine.without_sessions()
    };
    let speaker_lock = std::env::var("NARRA_BENCH_SPEAKER_LOCK").map_or(true, |s| s != "0");
    let engine = if speaker_lock {
        engine.with_speaker_lock()
    } else {
        engine
    };
    let engine = match (story_store, story_db.clone(), source_story_id.as_deref()) {
        (true, Some(db), Some(sid)) => {
            engine.with_story_store(Some(db), Some(sid), &story_project_id)
        }
        _ => engine,
    };
    let batch_size = ai.narration_engine_v2.batch_size;
    // Bench không có project/chapter: gán scene giả để result.scene_id không rỗng.
    let bench_identity: std::collections::BTreeMap<usize, (String, String, usize)> = paths
        .iter()
        .enumerate()
        .map(|(i, _)| {
            (
                i,
                (
                    benchmark_story_id.clone(),
                    format!("bench_scene_{}", i / batch_size.max(1)),
                    0,
                ),
            )
        })
        .collect();
    let engine = engine.with_source_identity(bench_identity);
    let frames = paths
        .iter()
        .enumerate()
        .map(|(index, path)| FrameRef {
            index,
            image_path: path.to_string_lossy().into_owned(),
        })
        .collect::<Vec<_>>();
    let stage_starts = Mutex::new(Vec::<(String, usize, usize, Instant)>::new());
    let on_step = |step: &str, first: usize, last: usize| {
        let now = Instant::now();
        let mut starts = stage_starts.lock().unwrap();
        println!("[BENCH] starting {step} frames {first}..={last}");
        starts.push((step.to_string(), first, last, now));
    };
    let started = Instant::now();
    let tier_fallbacks = Mutex::new(Vec::new());
    let on_fallback = |from: &str, to: &str, reason: &str| {
        tier_fallbacks
            .lock()
            .unwrap()
            .push(json!({"from":from,"to":to,"reason":reason}));
    };
    let mut context = StoryPromptContext::default();
    if let (Some(sid), Some(db)) = (source_story_id.as_deref(), story_db.as_deref()) {
        let profile = db.get_story_profile(sid)?;
        context.story_summary = profile.summary;
        context.tone = profile.tone;
        context.style_guide = format!("{}\n{}", profile.style_guide, profile.narration_notes);
        let chars: Vec<CharacterMemory> = db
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
        context.bible_digest = format_character_bible(&chars);
        context.cast = chars
            .iter()
            .map(|c| (c.name.clone(), c.aliases.clone()))
            .collect();
        context.session_window_size = 10;
    }
    let result = engine
        .run(
            &frames,
            &benchmark_story_id,
            0,
            &context,
            Vec::new(),
            None,
            None,
            Some(&on_step),
            Some(&on_fallback),
            None,
        )
        .await;
    let elapsed = started.elapsed();
    let (results, error) = match result {
        Ok(results) => (results, None),
        Err(err) => match err.downcast::<NarrationRunStopped>() {
            Ok(stopped) => (stopped.partial_results, Some(stopped.reason)),
            Err(err) => (Vec::new(), Some(err.to_string())),
        },
    };
    let calls = stage_starts.into_inner().unwrap();
    let completed = results.len();
    let frames_per_sec = completed as f64 / elapsed.as_secs_f64();
    let report = json!({
        "benchmark": format!("Narration V2, {} unique frames, {}", frames.len(), if use_sessions { "session" } else { "stateless" }),
        "timestamp_unix": chrono_free_utc(),
        "story_id": benchmark_story_id,
        "source_story_id": source_story_id,
        "story_store": story_store,
        "project_id": story_project_id,
        "input_dir": input_dir,
        "endpoint": endpoint,
        "use_sessions": use_sessions,
        "speaker_lock": speaker_lock,
        "combined_call": combined_call,
        "vision_sessions": use_sessions && vision_sessions,
        "input_frames": paths.iter().map(|p| p.file_name().unwrap().to_string_lossy().to_string()).collect::<Vec<_>>(),
        "configured_batch_size": batch_size,
        "analyst_model_tier_1": ai.narration_engine_v2.analyst.tiers.first().map(|t| format!("{}/{}", t.provider_id, t.model)),
        "tier_fallbacks": tier_fallbacks.into_inner().unwrap(),
        "elapsed_sec": elapsed.as_secs_f64(),
        "stage_start_count": calls.len(),
        "stage_timing_note": "Vision overlaps Writer; use elapsed_sec for wall-clock comparison.",
        "frames_per_sec": frames_per_sec,
        "sec_per_completed_frame": if completed > 0 { elapsed.as_secs_f64() / completed as f64 } else { 0.0 },
        "frame_count": frames.len(),
        "completed_frames": completed,
        "writer_fallback_frames": results.iter().filter(|r| r.error.starts_with("Writer fallback")).count(),
        "failed_or_unreturned_frames": frames.len().saturating_sub(completed),
        "error": error,
        "results": results,
    });
    let out_path = std::env::var_os("NARRA_BENCH_OUTPUT_FILE")
        .map(PathBuf::from)
        .map(|path| if path.is_absolute() { path } else { repo.join(path) })
        .unwrap_or_else(|| {
            repo.join(format!(
                "test_output/benchmark_narra_{}_{}_{}_f{}_b{}_{}_{}.json",
                if endpoint.starts_with("http://192.168.1.117") {
                    "lan"
                } else {
                    "cloud"
                },
                analyst_model.replace('/', "_"),
                writer_model.replace('/', "_"),
                frames.len(),
                batch_size,
                if combined_call { "combined" } else { "two_call" },
                if !use_sessions {
                    "stateless"
                } else if vision_sessions {
                    "session"
                } else {
                    "writer-session"
                }
            ))
        });
    anyhow::ensure!(!out_path.exists(), "Benchmark output already exists: {}", out_path.display());
    if let Some(parent) = out_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(&out_path, serde_json::to_vec_pretty(&report)?)?;
    println!("{}", serde_json::to_string_pretty(&report["benchmark"])?);
    println!(
        "input_frames={} batch={} completed={}/{} elapsed_sec={:.2} fps={:.3} sec/frame={:.2}",
        frames.len(),
        batch_size,
        completed,
        frames.len(),
        elapsed.as_secs_f64(),
        frames_per_sec,
        if completed > 0 {
            elapsed.as_secs_f64() / completed as f64
        } else {
            0.0
        }
    );
    println!("report={}", out_path.display());
    if let Some(error) = report["error"].as_str() {
        println!("error={error}");
    }
    Ok(())
}

fn chrono_free_utc() -> String {
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    format!("unix:{seconds}")
}
