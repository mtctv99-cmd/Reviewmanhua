use mk_studio_lib::models::GlobalSettings;
use mk_studio_lib::narration_v2::context_pack::StoryPromptContext;
use mk_studio_lib::narration_v2::{FrameRef, NarrationRunStopped, TwoCallNarrationEngine};
use serde_json::json;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

#[tokio::main]
async fn main() -> anyhow::Result<()> {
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
    let mut hashes = std::collections::HashSet::new();
    let mut paths = all_paths
        .into_iter()
        .filter(|path| {
            let Ok(bytes) = std::fs::read(path) else {
                return false;
            };
            hashes.insert(bytes)
        })
        .collect::<Vec<_>>();
    if let Some(limit) = std::env::var("NARRA_BENCH_FRAME_LIMIT")
        .ok()
        .and_then(|s| s.parse::<usize>().ok())
    {
        paths.truncate(limit);
    }
    eprintln!(
        "Benchmarking {} unique frames (deduplicated exact file contents).",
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
    let analyst_provider_id =
        std::env::var("NARRA_BENCH_ANALYST_PROVIDER").unwrap_or_else(|_| "server_hub_cloud".into());
    if let Ok(ep) = std::env::var("NARRA_BENCH_ENDPOINT") {
        if let Some(hub) = ai
            .providers
            .iter_mut()
            .find(|provider| provider.id == analyst_provider_id)
        {
            hub.base_url = ep;
        }
    }
    let endpoint = ai
        .providers
        .iter()
        .find(|p| p.id == analyst_provider_id)
        .map(|p| p.base_url.clone())
        .unwrap_or_default();
    let analyst_model =
        std::env::var("NARRA_BENCH_ANALYST_MODEL").unwrap_or_else(|_| "gemini-3.8-flash".into());
    let use_sessions = std::env::var("NARRA_BENCH_USE_SESSIONS").map_or(true, |s| s != "0");
    ai.narration_engine_v2.analyst.tiers = vec![mk_studio_lib::models::NarrationTier {
        provider_id: analyst_provider_id.clone(),
        model: analyst_model.clone(),
    }];
    let engine = TwoCallNarrationEngine::new(
        ai.api_key.clone(),
        ai.base_url.clone(),
        ai.models.main_model.clone(),
        ai.narration_engine_v2.clone(),
        ai.providers.clone(),
    );
    let vision_sessions = std::env::var("NARRA_BENCH_VISION_SESSION").is_ok_and(|s| s == "1");
    let engine = if use_sessions {
        if vision_sessions {
            engine.with_vision_sessions()
        } else {
            engine
        }
    } else {
        engine.without_sessions()
    };
    let batch_size = ai.narration_engine_v2.batch_size;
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
        if let Some((prev_step, prev_first, prev_last, prev_at)) = starts.last() {
            println!(
                "[BENCH] {prev_step} frames {prev_first}..={prev_last} finished in {:.2}s",
                now.duration_since(*prev_at).as_secs_f64()
            );
        }
        println!("[BENCH] starting {step} frames {first}..={last}");
        starts.push((step.to_string(), first, last, now));
    };
    env_logger::Builder::new()
        .filter_module("mk_studio_lib::narration_v2", log::LevelFilter::Info)
        .init();
    let started = Instant::now();
    let benchmark_story_id = format!(
        "benchmark-50-{}",
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs()
    );
    let result = engine
        .run(
            &frames,
            &benchmark_story_id,
            0,
            &StoryPromptContext::default(),
            Vec::new(),
            None,
            None,
            Some(&on_step),
            None,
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
    let mut analyst_secs = 0.0;
    let mut writer_secs = 0.0;
    for (i, (stage, _, _, at)) in calls.iter().enumerate() {
        let end = calls
            .get(i + 1)
            .map(|next| next.3)
            .unwrap_or_else(Instant::now);
        let seconds = end.duration_since(*at).as_secs_f64();
        if stage == "analyst" {
            analyst_secs += seconds;
        } else {
            writer_secs += seconds;
        }
    }
    let completed = results.len();
    let frames_per_sec = completed as f64 / elapsed.as_secs_f64();
    let report = json!({
        "benchmark": format!("Narration V2, {} unique frames, {}", frames.len(), if use_sessions { "session" } else { "stateless" }),
        "timestamp_unix": chrono_free_utc(),
        "story_id": benchmark_story_id,
        "input_dir": input_dir,
        "endpoint": endpoint,
        "use_sessions": use_sessions,
        "vision_sessions": use_sessions && vision_sessions,
        "input_frames": paths.iter().map(|p| p.file_name().unwrap().to_string_lossy().to_string()).collect::<Vec<_>>(),
        "configured_batch_size": batch_size,
        "analyst_model_tier_1": ai.narration_engine_v2.analyst.tiers.first().map(|t| format!("{}/{}", t.provider_id, t.model)),
        "writer_model_tier_1": ai.narration_engine_v2.analyst.tiers.first().map(|t| format!("{}/{}", t.provider_id, t.model)),
        "elapsed_sec": elapsed.as_secs_f64(),
        "analyst_sec": analyst_secs,
        "writer_sec": writer_secs,
        "frames_per_sec": frames_per_sec,
        "sec_per_completed_frame": if completed > 0 { elapsed.as_secs_f64() / completed as f64 } else { 0.0 },
        "frame_count": frames.len(),
        "completed_frames": completed,
        "failed_or_unreturned_frames": frames.len().saturating_sub(completed),
        "error": error,
        "results": results,
    });
    let out_path = repo.join(format!(
        "test_output/benchmark_narra_{}_{}_{}_f{}_b{}_{}.json",
        if endpoint.starts_with("http://192.168.1.117") {
            "lan"
        } else {
            "cloud"
        },
        analyst_model.replace('/', "_"),
        analyst_model.replace('/', "_"),
        frames.len(),
        batch_size,
        if !use_sessions {
            "stateless"
        } else if vision_sessions {
            "session"
        } else {
            "writer-session"
        }
    ));
    std::fs::write(&out_path, serde_json::to_vec_pretty(&report)?)?;
    println!("{}", serde_json::to_string_pretty(&report["benchmark"])?);
    println!("input_frames={} batch={} completed={}/{} elapsed_sec={:.2} analyst_sec={:.2} writer_sec={:.2} fps={:.3} sec/frame={:.2}", frames.len(), batch_size, completed, frames.len(), elapsed.as_secs_f64(), analyst_secs, writer_secs, frames_per_sec, if completed > 0 { elapsed.as_secs_f64() / completed as f64 } else { 0.0 });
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
