//! Isolated offline integration coverage for the production render pipeline.
//!
//! Run explicitly with:
//!   $env:MK_STUDIO_RUN_OFFLINE_PIPELINE_TEST='1'; cargo test --test local_pipeline_offline -- --nocapture
//!
//! The fixture uses punctuation-only narration. `TtsService::synthesize` converts
//! this to a local silent WAV before provider selection, and the project already
//! has narration so the OpenCode/vision path is not entered. All project files,
//! settings, audio, render chunks, and output live under a fresh temp directory.

use mk_studio_lib::events::EventHub;
use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use mk_studio_lib::jobs::JobManager;
use mk_studio_lib::models::{AiProvider, Chapter, GlobalSettings, RenderProfile, Scene, TtsState};
use mk_studio_lib::render_engine::RenderEngine;
use mk_studio_lib::settings::{ProjectManager, SettingsManager};
use mk_studio_lib::tts::TtsService;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Arc;

struct TempWorkspace(PathBuf);

impl TempWorkspace {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "mk-studio-offline-pipeline-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(&path).expect("create isolated test workspace");
        Self(path)
    }
}

impl Drop for TempWorkspace {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn find_tool(name: &str, locator: impl FnOnce() -> String) -> Option<String> {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let bundled = manifest.join("bin").join(name);
    if bundled.is_file() {
        return Some(bundled.to_string_lossy().into_owned());
    }
    let located = locator();
    (located != name && Path::new(&located).is_file()).then_some(located)
}

fn write_offline_settings(path: &Path, ffmpeg: &str, ffprobe: &str) -> GlobalSettings {
    let mut settings = GlobalSettings::default();
    settings.ai.providers = vec![AiProvider {
        // Settings migration keeps this inert sentinel instead of inserting its
        // own default provider. It has no endpoint, key, or enabled capability.
        id: "server_hub_cloud".into(),
        name: "offline fixture sentinel".into(),
        base_url: String::new(),
        api_key: String::new(),
        enabled: false,
    }];
    settings.ai.api_key.clear();
    settings.ai.base_url.clear();
    settings.ai.provider.clear();
    settings.ai.provider_name.clear();
    settings.ai.engine_mode = "offline-fixture".into();
    settings.ai.auto_fallback = false;
    settings.system.hardware.ffmpeg_bin = ffmpeg.to_string();
    settings.system.hardware.ffprobe_bin = ffprobe.to_string();
    settings.system.hardware.encoder = "libx264".to_string();
    std::fs::write(
        path.join("settings.json"),
        serde_json::to_vec_pretty(&settings).expect("serialize offline fixture settings"),
    )
    .expect("write provider-inert fixture settings");
    settings
}

#[tokio::test]
async fn full_pipeline_renders_relative_project_offline_and_reuses_output() {
    if !matches!(
        std::env::var("MK_STUDIO_RUN_OFFLINE_PIPELINE_TEST"),
        Ok(value) if value == "1"
    ) {
        eprintln!("offline pipeline integration skipped; set MK_STUDIO_RUN_OFFLINE_PIPELINE_TEST=1 to run");
        return;
    }

    let ffmpeg = find_tool("ffmpeg.exe", FfmpegLocator::locate_ffmpeg)
        .or_else(|| find_tool("ffmpeg", FfmpegLocator::locate_ffmpeg))
        .expect("ffmpeg must be available for the opt-in local integration test");
    let ffprobe = find_tool("ffprobe.exe", FfmpegLocator::locate_ffprobe)
        .or_else(|| find_tool("ffprobe", FfmpegLocator::locate_ffprobe))
        .expect("ffprobe must be available for the opt-in local integration test");

    let workspace = TempWorkspace::new();
    let project_dir = workspace.0.join("comic");
    let frame_dir = project_dir.join("frames");
    let settings_dir = workspace.0.join("isolated-settings");
    let output_dir = project_dir.join("render-cache");
    std::fs::create_dir_all(&frame_dir).expect("create synthetic frame directory");
    std::fs::create_dir_all(&settings_dir).expect("create isolated settings directory");

    let frame_paths: Vec<_> = (0..2)
        .map(|index| {
            let path = frame_dir.join(format!("frame-{index}.png"));
            let color = if index == 0 {
                image::Rgb([36, 112, 176])
            } else {
                image::Rgb([196, 92, 44])
            };
            image::RgbImage::from_pixel(320, 180, color)
                .save(&path)
                .expect("write synthetic comic frame");
            path
        })
        .collect();

    let settings = write_offline_settings(&settings_dir, &ffmpeg, &ffprobe);
    let settings_manager = Arc::new(
        SettingsManager::new(&settings_dir).expect("initialize settings only in temp workspace"),
    );
    settings_manager
        .update_settings(settings)
        .expect("write provider-inert fixture settings");

    let project_path = project_dir.join("offline-fixture.mk");
    let project_manager = Arc::new(ProjectManager::new(settings_manager.clone()));
    let mut project = project_manager
        .new_project_with_path("Offline fixture", None, None, Some(&project_path))
        .expect("create fixture .mk project");
    project.chapters = vec![Chapter {
        id: "chapter-1".into(),
        chapter_number: 1,
        title: "Offline chapter".into(),
        scenes: frame_paths
            .iter()
            .enumerate()
            .map(|(index, path)| Scene {
                id: format!("scene-{index}"),
                // Store project-relative paths to exercise reopening/resolution.
                image_path: path
                    .strip_prefix(&project_dir)
                    .expect("frame belongs to project")
                    .to_string_lossy()
                    .into_owned(),
                // Punctuation normalizes to empty and produces a local silent WAV.
                narration_text: "...".into(),
                duration_sec: 0.4,
                ..Scene::default()
            })
            .collect(),
    }];
    project_manager.update_current_project(project.clone());
    project_manager
        .save_project(None)
        .expect("save fixture project before pipeline run");
    project = project_manager
        .load_project(&project_path)
        .expect("reopen saved relative-path .mk project");

    let mut profile = RenderProfile::default();
    profile.output.resolution = "720p".into();
    profile.output.fps = 25;
    profile.animation.auto_zoom_enabled = false;
    profile.audio.frame_silence_seconds = 0.0;

    let manager = JobManager::new(
        Arc::new(RenderEngine::new()),
        Arc::new(TtsService::new()),
        settings_manager,
        project_manager,
        Arc::new(EventHub::default()),
    );
    let output = project_dir.join("offline-final.mp4");

    let first_id = manager
        .run_full_pipeline(
            Some("offline-first".into()),
            project.clone(),
            output_dir.clone(),
            output.clone(),
            profile.clone(),
            false,
        )
        .await
        .expect("first offline full pipeline run");
    assert_eq!(first_id, "offline-first");
    assert!(output.is_file(), "pipeline must produce final MP4");
    assert!(std::fs::metadata(&output).unwrap().len() > 1024);
    let first_meta = FfmpegLocator::probe_media_meta(&ffmpeg, &output);
    assert!(first_meta.video.is_some(), "final output contains video");
    assert!(first_meta.audio.is_some(), "final output contains audio");
    assert_eq!(first_meta.video.as_ref().unwrap().width, 1280);
    assert_eq!(first_meta.video.as_ref().unwrap().height, 720);

    // A second invocation models a process restart: reuse the saved project and
    // pipeline cache while checking that the recovered output remains probeable.
    let mut restarted_config = write_offline_settings(&settings_dir, &ffmpeg, &ffprobe);
    let restarted_settings = Arc::new(
        SettingsManager::new(&settings_dir).expect("reopen isolated settings after restart"),
    );
    restarted_config.system.hardware.ffmpeg_bin = ffmpeg.clone();
    restarted_config.system.hardware.ffprobe_bin = ffprobe.clone();
    restarted_config.system.hardware.encoder = "libx264".to_string();
    restarted_settings
        .update_settings(restarted_config)
        .expect("keep restarted fixture provider-inert");
    let restarted_projects = Arc::new(ProjectManager::new(restarted_settings.clone()));
    let reloaded = restarted_projects
        .load_project(&project_path)
        .expect("reload fixture project before restart run");
    let restarted_manager = JobManager::new(
        Arc::new(RenderEngine::new()),
        Arc::new(TtsService::new()),
        restarted_settings,
        restarted_projects.clone(),
        Arc::new(EventHub::default()),
    );
    let second_id = restarted_manager
        .run_full_pipeline(
            Some("offline-restart".into()),
            reloaded.clone(),
            output_dir.clone(),
            output.clone(),
            profile,
            false,
        )
        .await
        .expect("restart offline full pipeline run");
    assert_eq!(second_id, "offline-restart");
    let recovered = FfmpegLocator::probe_media_meta(&ffmpeg, &output);
    assert!(recovered.video.is_some() && recovered.audio.is_some());

    // Both split modes run with an inert provider registry. If either mode reaches
    // OpenCode or a live TTS provider, the test fails instead of consuming quota.
    let tts_only_id = restarted_manager
        .run_tts_only(Some("offline-tts-only".into()), reloaded.clone(), output_dir.clone(), RenderProfile::default())
        .await
        .expect("TTS-only must reuse local cached audio without providers");
    assert_eq!(tts_only_id, "offline-tts-only");
    let tts_job = restarted_manager.get_job("offline-tts-only").await.expect("TTS-only job is tracked");
    assert_eq!(tts_job.status, "completed");
    assert_eq!(tts_job.result.as_ref().and_then(|result| result["rendered"].as_bool()), Some(false));

    let render_only_output = project_dir.join("render-only.mp4");
    let render_only_id = restarted_manager
        .run_render_only(Some("offline-render-only".into()), reloaded.clone(), output_dir.clone(), render_only_output.clone(), RenderProfile::default())
        .await
        .expect("render-only must produce video from saved narration/audio without providers");
    assert_eq!(render_only_id, "offline-render-only");
    assert!(render_only_output.is_file());
    let render_only_meta = FfmpegLocator::probe_media_meta(&ffmpeg, &render_only_output);
    assert!(render_only_meta.video.is_some() && render_only_meta.audio.is_some());

    let mut missing_audio = reloaded.clone();
    for scene in missing_audio.chapters.iter_mut().flat_map(|chapter| chapter.scenes.iter_mut()) {
        scene.audio_path = None;
        if let Some(state) = &mut scene.pipeline_state { state.tts = None; }
    }
    for index in 0..2 {
        let cached_audio = output_dir.join(format!("tts_idx_{index:05}_scene-{index}.mp3"));
        let _ = std::fs::remove_file(&cached_audio);
        let _ = std::fs::remove_file(cached_audio.with_extension("meta"));
    }
    restarted_projects.update_current_project(missing_audio.clone());
    let blocked_output = project_dir.join("render-only-blocked.mp4");
    let blocked = restarted_manager
        .run_render_only(Some("offline-render-only-blocked".into()), missing_audio, output_dir, blocked_output.clone(), RenderProfile::default())
        .await;
    assert!(blocked.is_err(), "render-only must stop when required saved audio is absent");
    assert!(blocked.unwrap_err().to_string().contains("âm thanh TTS"));
    assert!(!blocked_output.exists(), "failed render-only preflight must not create an MP4");

    let audio_dir = project_dir.join("voice");
    let render_dir = project_dir.join("render");
    std::fs::create_dir_all(&audio_dir).unwrap();
    std::fs::create_dir_all(&render_dir).unwrap();
    let source_audio = audio_dir.join("tone.mp3");
    let tone = Command::new(&ffmpeg)
        .args(["-v", "error", "-f", "lavfi", "-i", "sine=frequency=997:duration=0.5"])
        .arg(&source_audio)
        .output()
        .expect("generate synthetic offline MP3");
    assert!(tone.status.success(), "{}", String::from_utf8_lossy(&tone.stderr));

    let mut voiced = reloaded;
    let mut voice_settings = write_offline_settings(&settings_dir, &ffmpeg, &ffprobe);
    let voice_profile = RenderProfile::default();
    voice_settings.render_profile.tts = voice_profile.tts.clone();
    let narration = "Khung có lời kể.";
    let text = TtsService::preprocess_text_for_tts(narration);
    let hash = TtsService::calculate_hash(&text, &voice_settings);
    std::fs::write(source_audio.with_extension("meta"), &hash).unwrap();

    for (label, scene_audio, stage_audio) in [
        ("stage-only", None, Some(source_audio.to_string_lossy().into_owned())),
        ("relative-fallback", Some("missing.mp3".to_string()), Some("voice/tone.mp3".to_string())),
        ("cache-only", None, None),
    ] {
        let isolated_cache = render_dir.join(label);
        std::fs::create_dir_all(&isolated_cache).unwrap();
        for (index, scene) in voiced.chapters[0].scenes.iter_mut().enumerate() {
            scene.narration_text = narration.to_string();
            scene.audio_path = scene_audio.clone();
            let state = scene.pipeline_state.get_or_insert_with(Default::default);
            state.tts = stage_audio.as_ref().map(|audio| TtsState {
                audio_path: audio.clone(),
                duration_sec: 0.5,
                hash: hash.clone(),
            });
            if stage_audio.is_none() {
                let cached_audio = isolated_cache.join(format!("tts_idx_{index:05}_{}.mp3", scene.id));
                std::fs::copy(&source_audio, &cached_audio).unwrap();
                std::fs::write(cached_audio.with_extension("meta"), &hash).unwrap();
            }
        }
        restarted_projects.update_current_project(voiced.clone());
        let final_video = render_dir.join(format!("{label}.mp4"));
        restarted_manager
            .run_render_only(None, voiced.clone(), isolated_cache, final_video.clone(), voice_profile.clone())
            .await
            .unwrap_or_else(|error| panic!("{label}: RenderOnly rejected valid MP3: {error}"));
        let pcm = Command::new(&ffmpeg)
            .args(["-v", "error", "-i"])
            .arg(&final_video)
            .args(["-map", "0:a:0", "-f", "s16le", "-ac", "1", "-"])
            .output()
            .expect("decode synthetic narration from final MP4");
        assert!(pcm.status.success(), "{label}: {}", String::from_utf8_lossy(&pcm.stderr));
        assert!(
            pcm.stdout.chunks_exact(2).any(|sample| i16::from_le_bytes([sample[0], sample[1]]).unsigned_abs() > 1024),
            "{label}: final MP4 lost the render input tone",
        );
    }
}
