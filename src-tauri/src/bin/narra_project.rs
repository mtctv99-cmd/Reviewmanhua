//! Rerun narration cho một project .mk cụ thể (có sẵn evidence OCR) với
//! Story Art name index đầy đủ; ghi đè narration_text (backup tự động).
//!
//! cargo run --bin narra_project -- --mk <path> [--limit N] [--write]

use anyhow::Result;
use mk_studio_lib::models::{AiProvider, AiSettings, CharacterMemory, NarrationEngineV2};
use mk_studio_lib::narration_v2::context_pack::{
    cap_text, format_character_bible, StoryPromptContext,
};
use mk_studio_lib::narration_v2::engine::TwoCallNarrationEngine;
use mk_studio_lib::narration_v2::types::{FrameEvidence, FrameRef};
use mk_studio_lib::story_db::StoryDb;
use serde_json::json;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Instant;

#[tokio::main]
async fn main() -> Result<()> {
    let mut it = std::env::args().skip(1);
    let mut mk_path = PathBuf::new();
    let mut limit: Option<usize> = None;
    let mut write = false;
    let mut model_override: Option<String> = None;
    while let Some(a) = it.next() {
        match a.as_str() {
            "--mk" => mk_path = PathBuf::from(it.next().unwrap()),
            "--limit" => limit = it.next().unwrap().parse().ok(),
            "--write" => write = true,
            "--model" => model_override = Some(it.next().unwrap()),
            _ => {}
        }
    }
    anyhow::ensure!(!mk_path.as_os_str().is_empty(), "thiếu --mk");

    let mut doc: serde_json::Value = serde_json::from_slice(&std::fs::read(&mk_path)?)?;
    let story_id = doc["story_id"].as_str().unwrap_or("").to_string();
    anyhow::ensure!(!story_id.is_empty(), "mk thiếu story_id");

    let settings: mk_studio_lib::models::GlobalSettings = serde_json::from_slice(&std::fs::read(
        PathBuf::from(std::env::var("APPDATA").unwrap()).join("mk-studio-v2/settings.json"),
    )?)?;
    let ai: AiSettings = settings.ai.clone();
    let provider = ai
        .providers
        .iter()
        .find(|p| p.id == "server_hub_cloud")
        .cloned()
        .ok_or_else(|| anyhow::anyhow!("thiếu server_hub_cloud"))?;

    let db_path = PathBuf::from(std::env::var("APPDATA").unwrap())
        .join("mk-studio-v2/story_context.db");
    let db = Arc::new(StoryDb::new(&db_path)?);

    // ── Context: bible + lore + tone + danh bạ tên toàn truyện ──
    let mut bible = String::new();
    let mut cast: Vec<(String, Vec<String>)> = Vec::new();
    let mut tone = String::new();
    let mut style_guide = String::new();
    let mut summary = String::new();
    let mut lore_digest = String::new();
    let mut name_aliases: Vec<(String, String)> = Vec::new();
    if let Ok(profile) = db.get_story_profile(&story_id) {
        summary = profile.summary.clone();
        tone = profile.tone.clone();
        style_guide.push_str(&profile.style_guide);
        if !profile.narration_notes.trim().is_empty() {
            style_guide.push('\n');
            style_guide.push_str(profile.narration_notes.trim());
        }
    }
    if let Ok(chars) = db.list_characters(&story_id) {
        let mems: Vec<CharacterMemory> = chars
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
        bible = format_character_bible(&mems);
        name_aliases = mems
            .iter()
            .flat_map(|c| c.aliases.iter().map(|a| (a.clone(), c.name.clone())))
            .collect();
        cast = mems.iter().map(|c| (c.name.clone(), c.aliases.clone())).collect();
    }
    if let Ok(docs) = db.list_lore_docs(&story_id) {
        let joined = docs
            .iter()
            .filter(|d| !d.content.trim().is_empty())
            .map(|d| format!("[{}] {}", d.title.trim(), d.content.trim()))
            .collect::<Vec<_>>()
            .join("\n\n");
        lore_digest = cap_text(&joined, 2400);
    }
    if let Ok(full) = db.story_memory_snapshot(&story_id, None, None) {
        let mut known: std::collections::HashSet<String> =
            cast.iter().map(|(n, _)| n.trim().to_lowercase()).collect();
        let mut extra = Vec::new();
        for e in full
            .entities
            .iter()
            .filter(|e| e.status == "confirmed" && e.name.trim().chars().count() >= 2)
        {
            let name = e.name.trim().to_string();
            if !known.insert(name.to_lowercase()) {
                continue;
            }
            extra.push(format!("- {name} | ngoại hình: {}", cap_text(&e.appearance, 80)));
            cast.push((name, Vec::new()));
        }
        if !extra.is_empty() {
            bible.push_str("\n\n=== DANH BẠ TÊN TOÀN TRUYỆN (dùng để gọi tên khi nhận ra ngoại hình) ===\n");
            bible.push_str(&extra.join("\n"));
        }
        println!("name index: {} entity, bible {} ký tự", extra.len(), bible.chars().count());
    }
    let cast_names: Vec<String> = cast.iter().map(|(n, _)| n.clone()).collect();
    let ctx = StoryPromptContext {
        story_summary: summary,
        bible_digest: bible,
        name_aliases,
        tone,
        style_guide,
        world_notes: String::new(),
        lore_digest,
        session_window_size: 10,
        cast,
        ..Default::default()
    };

    // ── Frames: scene index → image + evidence OCR (pre_ocr) ──
    let scenes = doc["chapters"][0]["scenes"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let mut frames: Vec<FrameRef> = Vec::new();
    let mut pre: HashMap<usize, FrameEvidence> = HashMap::new();
    for (i, s) in scenes.iter().enumerate() {
        if limit.is_some_and(|n| i >= n) {
            break;
        }
        if let Some(img) = s["image_path"].as_str() {
            if let Some(evv) = s
                .get("pipeline_state")
                .and_then(|p| p.get("narration"))
                .and_then(|n| n.get("evidence"))
            {
                if let Ok(fe) = serde_json::from_value::<FrameEvidence>(evv.clone()) {
                    if !fe.ocr_typed.is_empty() && !fe.extraction_failed {
                        pre.insert(i, fe);
                        frames.push(FrameRef { index: i, image_path: img.to_string() });
                    }
                }
            }
        }
    }
    anyhow::ensure!(!frames.is_empty(), "không có frame nào có evidence OCR");

    let mut cfg: NarrationEngineV2 = ai.narration_engine_v2.clone();
    if let Some(m) = &model_override {
        cfg.analyst = mk_studio_lib::models::NarrationCallSiteV2 {
            tiers: vec![mk_studio_lib::models::NarrationTier {
                provider_id: provider.id.clone(),
                model: m.clone(),
            }],
        };
    }
    cfg.vision_sheet = true;
    cfg.batch_size = 3;
    cfg.beats_batch_size = 3;
    // Lấy tóm tắt project thật (bơm vào ctx), nhưng chạy với project_id tạm để
    // không rewind/xoá checkpoint của project thật khi test.
    let real_project_id = doc["project_id"].as_str().unwrap_or("").to_string();
    anyhow::ensure!(!real_project_id.is_empty(), "mk thiếu project_id");
    if let Ok(profile) = db.get_story_profile(&story_id) {
        if let Some(ctxrow) = profile
            .project_contexts
            .iter()
            .find(|c| c.project_id == real_project_id)
        {
            if !ctxrow.summary.trim().is_empty() {
                summary = ctxrow.summary.clone();
                println!("seed summary: {} ký tự", summary.chars().count());
            }
        }
    }
    let project_id = format!("rerun-{}", std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)?.as_secs());
    let engine = TwoCallNarrationEngine::new(
        provider.api_key.clone(),
        provider.base_url.clone(),
        ai.models.main_model.clone(),
        cfg,
        vec![provider.clone() as AiProvider],
    )
    .with_story_store(Some(db.clone()), Some(&story_id), &project_id)
    .with_pre_ocr(pre)
    .with_speaker_lock()
    .with_correlation_id(format!("rerun-{}", frames.len()));

    println!("rerun {} frame · story={}", frames.len(), story_id);
    let started = Instant::now();
    let results = engine.run(&frames, &story_id, 0, &ctx, vec![], None, None, None, None, None).await?;
    let sec = started.elapsed().as_secs_f64();
    let confirmed = results
        .iter()
        .flat_map(|r| r.speaker_meta.iter())
        .filter(|n| n.status == "confirmed")
        .count();
    let known_named = results
        .iter()
        .filter(|r| {
            r.narration_text.chars().filter(|c| c.is_uppercase()).count() > 0
                && cast_names.iter().any(|n| r.narration_text.contains(n))
        })
        .count();
    println!(
        "xong {}/{} frame · {:.1}s ({:.2}s/frame) · speaker confirmed {} · frame có tên canon {}",
        results.len(), frames.len(), sec, sec / frames.len() as f64, confirmed, known_named
    );

    if write {
        let backup = mk_path.with_extension(format!(
            "mk.bak.{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_secs()
        ));
        std::fs::copy(&mk_path, &backup)?;
        let arr = doc["chapters"][0]["scenes"].as_array_mut().unwrap();
        let mut written = 0usize;
        for r in &results {
            if let Some(s) = arr.get_mut(r.frame_index) {
                if !r.narration_text.trim().is_empty() {
                    s["narration_text"] = json!(r.narration_text);
                    written += 1;
                }
            }
        }
        doc["updated_at"] = json!(std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_secs());
        let tmp = mk_path.with_extension("mk.tmp");
        std::fs::write(&tmp, serde_json::to_string_pretty(&doc)?)?;
        std::fs::rename(&tmp, &mk_path)?;
        println!("đã ghi {} frame · backup {}", written, backup.display());
    }

    let out = PathBuf::from("test_output/narra_project_rerun.json");
    std::fs::write(
        &out,
        serde_json::to_string_pretty(&json!({
            "story_id": story_id,
            "project_id": project_id,
            "frames": results.iter().map(|r| json!({
                "frame_index": r.frame_index,
                "text": r.narration_text,
                "speakers": r.speaker_meta.iter().map(|n| json!({"index": n.index, "name": n.name, "status": n.status})).collect::<Vec<_>>(),
            })).collect::<Vec<_>>(),
        }))?,
    )?;
    println!("report {}", out.display());
    Ok(())
}
