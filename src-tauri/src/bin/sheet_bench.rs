//! Chạy narration thật 2 lần (sheet vs single) trên cùng đoạn frame của
//! project hiện tại, lưu text kết quả + timing để so sánh chất lượng.
//! Frames = project order SKIP..SKIP+FRAMES; evidence OCR + image_path cùng nguồn.

use anyhow::Result;
use mk_studio_lib::models::{AiProvider, AiSettings, NarrationEngineV2};
use mk_studio_lib::narration_v2::context_pack::{cap_text, format_character_bible, StoryPromptContext};
use mk_studio_lib::narration_v2::engine::TwoCallNarrationEngine;
use mk_studio_lib::narration_v2::types::{FrameEvidence, FrameRef};
use mk_studio_lib::story_db::StoryDb;
use serde_json::json;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Instant;

const DEFAULT_PROJECT: &str =
    r"G:\My Drive\1.Manhua\14.Vạn Cổ Tối Cường Tông\pro\Vạn Cổ Tối Cường Tông.mk";
const DEFAULT_DB: &str = "test_output/story_context_bench_20261111.db";
const STORY_ID: &str = "story_1787904970268";
const SKIP: usize = 100;
const FRAMES: usize = 60;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .to_path_buf()
}

#[allow(clippy::too_many_arguments)]
async fn run_mode(
    sheet: bool,
    tag: &'static str,
    provider: AiProvider,
    ai: AiSettings,
    cfg_base: NarrationEngineV2,
    pre: HashMap<usize, FrameEvidence>,
    frames: Vec<FrameRef>,
    seed: Vec<(usize, String)>,
    db: Arc<StoryDb>,
    story: String,
    ctx: StoryPromptContext,
) -> Result<(std::time::Duration, Vec<mk_studio_lib::narration_v2::types::FrameResult>)> {
    let mut cfg = cfg_base.clone();
    cfg.vision_sheet = sheet;
    let providers: Vec<AiProvider> = vec![provider.clone()];
    let engine = TwoCallNarrationEngine::new(
        provider.api_key.clone(),
        provider.base_url.clone(),
        ai.models.main_model.clone(),
        cfg,
        providers,
    )
    .with_story_store(Some(db.clone()), Some(&story), tag)
    .with_source_narrations(seed)
    .with_pre_ocr(if sheet { pre } else { HashMap::new() })
    .with_speaker_lock()
    .with_correlation_id(format!("sheet-bench-{tag}"));
    let started = Instant::now();
    let results = engine
        .run(
            &frames,
            &story,
            0,
            &ctx,
            vec![],
            None,
            None,
            None,
            None,
            None,
        )
        .await?;
    let elapsed = started.elapsed();
    Ok((elapsed, results))
}

#[tokio::main]
async fn main() -> Result<()> {
    let repo = repo_root();
    let project_path = PathBuf::from(DEFAULT_PROJECT);
    let db_path = if Path::new(&repo.join(DEFAULT_DB)).exists() {
        repo.join(DEFAULT_DB)
    } else {
        PathBuf::from(DEFAULT_DB)
    };

    let settings: mk_studio_lib::models::GlobalSettings = serde_json::from_slice(&std::fs::read(
        PathBuf::from(std::env::var("APPDATA").unwrap()).join("mk-studio-v2/settings.json"),
    )?)?;
    let ai = settings.ai.clone();
    let provider = ai
        .providers
        .iter()
        .find(|p| p.id == "server_hub_cloud")
        .cloned()
        .ok_or_else(|| anyhow::anyhow!("thiếu server_hub_cloud"))?;

    let project: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&project_path)?)?;
    let mut scenes_all: Vec<serde_json::Value> = Vec::new();
    for ch in project["chapters"].as_array().unwrap_or(&vec![]) {
        for s in ch["scenes"].as_array().unwrap_or(&vec![]) {
            scenes_all.push(s.clone());
        }
    }

    let mut pre: HashMap<usize, FrameEvidence> = HashMap::new();
    let mut images: HashMap<usize, String> = HashMap::new();
    let mut seeds: Vec<(usize, String)> = Vec::new();
    for (order, s) in scenes_all.iter().enumerate() {
        if let Some(p) = s["image_path"].as_str() {
            images.insert(order, p.to_string());
        }
        let nt = s["narration_text"].as_str().unwrap_or("");
        if !nt.trim().is_empty() {
            seeds.push((order, nt.to_string()));
        }
        if order >= SKIP && order < SKIP + FRAMES {
            let evv = s
                .get("pipeline_state")
                .and_then(|ps| ps.get("narration"))
                .and_then(|n| n.get("evidence"));
            if let Some(evv) = evv {
                if let Ok(fe) = serde_json::from_value::<FrameEvidence>(evv.clone()) {
                    if !fe.extraction_failed && !fe.ocr_typed.is_empty() {
                        pre.insert(order, fe);
                    }
                }
            }
        }
    }
    println!("project scenes={} · pre={} · images={}", scenes_all.len(), pre.len(), images.len());

    let frames: Vec<FrameRef> = (SKIP..SKIP + FRAMES)
        .filter(|i| pre.contains_key(i) && images.contains_key(i))
        .map(|i| FrameRef { index: i, image_path: images[&i].clone() })
        .collect();
    anyhow::ensure!(
        frames.len() >= 40,
        "chỉ dựng được {} frame từ project",
        frames.len()
    );
    let seed_recent: Vec<(usize, String)> =
        seeds.iter().filter(|(i, _)| *i < SKIP).cloned().collect();

    let db = Arc::new(StoryDb::new(&db_path)?);
    let story = match db.get_story_profile(STORY_ID) {
        Ok(_) => STORY_ID.to_string(),
        Err(_) => db.create_story("SheetBench")?.id,
    };

    // Dựng ngữ cảnh truyện như production (jobs.build_prompt_ctx): tóm tắt,
    // tone/style, lore, bible + Story Art cast đã xác nhận trước frame bắt đầu.
    let mut summary = String::new();
    let mut bible = String::new();
    let mut name_aliases: Vec<(String, String)> = Vec::new();
    let mut world_notes = String::new();
    let mut cast: Vec<(String, Vec<String>)> = Vec::new();
    let mut tone = String::new();
    let mut style_guide = String::new();
    let mut lore_digest = String::new();
    {
        let profile = db.get_story_profile(STORY_ID)?;
        summary = profile.summary.clone();
        tone = profile.tone.clone();
        world_notes = profile.world_notes.clone();
        style_guide.push_str(&profile.style_guide);
        if !profile.narration_notes.trim().is_empty() {
            style_guide.push('\n');
            style_guide.push_str(profile.narration_notes.trim());
        }
        let chars = db.list_characters(STORY_ID)?;
        if !chars.is_empty() {
            let mems: Vec<mk_studio_lib::models::CharacterMemory> = chars
                .into_iter()
                .map(|c| mk_studio_lib::models::CharacterMemory {
                    name: c.canonical_name,
                    aliases: c.aliases,
                    gender: c.gender,
                    role: c.role,
                    appearance: c.appearance,
                    speech_style: c.speech_style,
                    description: c.description,
                })
                .collect();
            bible = format_character_bible(&mems);
            name_aliases = mems
                .iter()
                .flat_map(|c| c.aliases.iter().map(|a| (a.clone(), c.name.clone())))
                .collect();
            cast = mems.iter().map(|c| (c.name.clone(), c.aliases.clone())).collect();
        }
        let docs = db.list_lore_docs(STORY_ID)?;
        let joined = docs
            .iter()
            .filter(|d| !d.content.trim().is_empty())
            .map(|d| format!("[{}] {}", d.title.trim(), d.content.trim()))
            .collect::<Vec<_>>()
            .join("

");
        lore_digest = cap_text(&joined, 2400);
    }
    // Story Art cast đã xác nhận trước frame bắt đầu.
    if let Ok(snapshot) = db.story_memory_snapshot(&story, None, Some(SKIP)) {
        let mut known: std::collections::HashSet<String> =
            cast.iter().map(|(n, _)| n.trim().to_lowercase()).collect();
        let mut extra = Vec::new();
        for entity in snapshot
            .entities
            .iter()
            .filter(|e| e.status == "confirmed" && e.name.trim().chars().count() >= 2)
        {
            let name = entity.name.trim().to_string();
            let key = name.to_lowercase();
            if !known.insert(key) {
                continue;
            }
            let appearance = cap_text(&entity.appearance, 160);
            extra.push(format!("- {name} | ngoại hình: {appearance}"));
            cast.push((name, Vec::new()));
        }
        if !extra.is_empty() {
            if !bible.trim().is_empty() {
                bible.push_str("

");
            }
            bible.push_str("=== STORY ART CAST (đã xác nhận; dùng đúng tên này khi nhận ra ngoại hình) ===
");
            bible.push_str(&extra.join("
"));
        }
        let canon = snapshot.render("");
        println!(
            "ctx: summary={} bible={} lore={} tone={} story_art_chars={} entities={}",
            summary.chars().count(),
            bible.chars().count(),
            lore_digest.chars().count(),
            tone.chars().count(),
            canon.chars().count(),
            snapshot.entities.len()
        );
    }
    let ctx = StoryPromptContext {
        story_summary: summary,
        bible_digest: bible,
        name_aliases,
        tone,
        style_guide,
        world_notes,
        lore_digest,
        session_window_size: 10,
        cast,
        ..Default::default()
    };

    let mut cfg_base: NarrationEngineV2 = ai.narration_engine_v2.clone();
    cfg_base.batch_size = 3;
    cfg_base.beats_batch_size = 3;

    let mut all = serde_json::Map::new();
    let mut summary = Vec::new();

    for (sheet, tag) in [(true, "sheet"), (false, "single")] {
        println!("== RUN {tag} ==");
        let started = Instant::now();
        let res = run_mode(
            sheet,
            tag,
            provider.clone(),
            ai.clone(),
            cfg_base.clone(),
            pre.clone(),
            frames.clone(),
            seed_recent.clone(),
            db.clone(),
            story.clone(),
            ctx.clone(),
        )
        .await;
        let _elapsed_wall = started.elapsed();
        match res {
            Ok((elapsed, results)) => {
                let sec = elapsed.as_secs_f64();
                println!(
                    "{tag}: {}/{} frame · {:.1}s ({:.2}s/frame)",
                    results.len(),
                    FRAMES,
                    sec,
                    sec / FRAMES as f64
                );
                summary.push(json!({
                    "mode": tag,
                    "frames": results.len(),
                    "elapsed_s": sec,
                    "s_per_frame": sec / FRAMES as f64,
                }));
                let arr: Vec<serde_json::Value> = results
                    .iter()
                    .map(|r| {
                        json!({
                            "frame_index": r.frame_index,
                            "text": r.narration_text,
                            "warnings": r.warnings,
                            "model": r.writer_model,
                        })
                    })
                    .collect();
                all.insert(tag.to_string(), json!(arr));
                let txt: String = results
                    .iter()
                    .map(|r| format!("F{}: {}\n", r.frame_index, r.narration_text))
                    .collect();
                let out_txt = repo.join(format!("test_output/sheet_bench_{tag}.txt"));
                std::fs::write(&out_txt, txt)?;
                println!("  txt: {}", out_txt.display());
            }
            Err(err) => {
                println!("{tag} FAILED: {err:#}");
                summary.push(json!({ "mode": tag, "error": format!("{err:#}") }));
            }
        }
    }

    let out = repo.join("test_output/sheet_bench.json");
    std::fs::write(
        &out,
        serde_json::to_string_pretty(&json!({ "runs": summary, "frames": all }))?,
    )?;
    println!("đã ghi {}", out.display());
    Ok(())
}
