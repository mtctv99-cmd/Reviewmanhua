//! Chạy Writer beat trên một report benchmark: mỗi batch dựng prompt từ evidence,
//! gọi model, parse beat, render tất định bằng `beats::render` và ghi báo cáo.
//! Sau Writer có pass Reviewer (chỉ sửa prose ngắn + cue, không đụng chữ thoại).
//!
//! Dùng: cargo run --bin beats_run -- [--report <json>] [--model <id>] [--provider <id>]
//!                                  [--frames N] [--batch 3] [--out <path>]
//!                                  [--reviewer-provider <id>] [--reviewer-model <id>] [--no-review]
//!
//! Không chạy trong CI: cần mạng + provider đã cấu hình trong settings.json.

use mk_studio_lib::models::{AiSettings, CharacterMemory, GlobalSettings, NarrationTier};
use mk_studio_lib::narration_v2::beats::{self, Beat, FrameBeats, RenderConfig};
use mk_studio_lib::narration_v2::beats_context;
use mk_studio_lib::narration_v2::beats_review;
use mk_studio_lib::narration_v2::beats_writer::{self, WriterFrame};
use mk_studio_lib::narration_v2::context_pack::format_character_bible;
use mk_studio_lib::narration_v2::router::{self, TierTarget};
use mk_studio_lib::narration_v2::types::{FrameEvidence, FrameResult};
use mk_studio_lib::narration_v2::ai_call::ChatMessage;
use mk_studio_lib::story_db::StoryDb;
use serde::Deserialize;
use serde_json::json;
use std::path::{Path, PathBuf};
use std::time::Instant;

const DEFAULT_MODEL: &str = "gemini-3.8-flash-medium";
const DEFAULT_PROVIDER: &str = "server_hub_cloud";
const DEFAULT_REVIEWER_PROVIDER: &str = "9router_mujvhun2";
const DEFAULT_REVIEWER_MODEL: &str = "cx/gpt-6-luna";
const DEFAULT_REPORT: &str = "test_output/benchmark_150_after_fix_c4cc1fb04a7e4dc9a7b22ebd9cacf644.json";
const DEFAULT_OUT: &str = "test_output/beats_run.json";
const DEFAULT_STORY_DB: &str = "test_output/story_context_bench_20261111.db";
const DEFAULT_STORY_ID: &str = "story_1787904970268";
const CALL_TIMEOUT_SECS: u64 = 180;
const MAX_TOKENS: u32 = 4000;
const REVIEW_MAX_TOKENS: u32 = 2000;

#[derive(Deserialize)]
struct Report {
    #[serde(default)]
    results: Vec<FrameResult>,
}

struct Args {
    report: PathBuf,
    model: String,
    provider: String,
    frames: Option<usize>,
    skip: usize,
    batch: usize,
    out: PathBuf,
    review: bool,
    replay: Option<PathBuf>,
    reviewer_provider: String,
    reviewer_model: String,
    summarize: bool,
    summarizer_provider: String,
    summarizer_model: String,
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from("."))
}

fn resolve(path: &Path, repo: &Path) -> PathBuf {
    if path.is_absolute() {
        path.to_path_buf()
    } else {
        repo.join(path)
    }
}

fn parse_args() -> anyhow::Result<Args> {
    let repo = repo_root();
    let mut args = Args {
        report: repo.join(DEFAULT_REPORT),
        model: DEFAULT_MODEL.to_string(),
        provider: DEFAULT_PROVIDER.to_string(),
        frames: None,
        skip: 0,
        batch: 3,
        out: repo.join(DEFAULT_OUT),
        review: true,
        replay: None,
        reviewer_provider: DEFAULT_REVIEWER_PROVIDER.to_string(),
        reviewer_model: DEFAULT_REVIEWER_MODEL.to_string(),
        summarize: true,
        summarizer_provider: DEFAULT_PROVIDER.to_string(),
        summarizer_model: "gemma-4-colab".to_string(),
    };
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        let mut value = |name: &str| -> anyhow::Result<String> {
            it.next()
                .ok_or_else(|| anyhow::anyhow!("thiếu giá trị cho {name}"))
        };
        match arg.as_str() {
            "--report" => args.report = resolve(Path::new(&value("--report")?), &repo),
            "--model" => args.model = value("--model")?,
            "--provider" => args.provider = value("--provider")?,
            "--frames" => {
                let raw = value("--frames")?;
                args.frames = Some(
                    raw.parse::<usize>()
                        .map_err(|_| anyhow::anyhow!("--frames cần số nguyên: {raw}"))?,
                );
            }
            "--skip" => {
                let raw = value("--skip")?;
                args.skip = raw
                    .parse::<usize>()
                    .map_err(|_| anyhow::anyhow!("--skip cần số nguyên: {raw}"))?;
            }
            "--batch" => {
                let raw = value("--batch")?;
                args.batch = raw
                    .parse::<usize>()
                    .map_err(|_| anyhow::anyhow!("--batch cần số nguyên: {raw}"))?;
                anyhow::ensure!(args.batch > 0, "--batch phải > 0");
            }
            "--out" => args.out = resolve(Path::new(&value("--out")?), &repo),
            "--reviewer-provider" => args.reviewer_provider = value("--reviewer-provider")?,
            "--reviewer-model" => args.reviewer_model = value("--reviewer-model")?,
            "--summarizer-model" => args.summarizer_model = value("--summarizer-model")?,
            "--summarizer-provider" => args.summarizer_provider = value("--summarizer-provider")?,
            "--no-summary" => args.summarize = false,
            "--no-review" => args.review = false,
            "--replay" => args.replay = Some(resolve(Path::new(&value("--replay")?), &repo)),
            other => anyhow::bail!("tham số lạ: {other}"),
        }
    }
    Ok(args)
}

/// Baseline tất định: prose = visual_event, rồi quote mọi index thuộc loại được chèn.
/// Prompt cập nhật tóm tắt tích luỹ: đoạn cũ + lời kể mới của batch.
fn build_recap_prompt(prev: &str, new_texts: &[String]) -> String {
    let mut out = String::new();
    out.push_str("TÓM TẮT CŨ:
");
    out.push_str(if prev.trim().is_empty() { "(chưa có)" } else { prev.trim() });
    out.push_str("

LỜI KỂ MỚI:
");
    for text in new_texts {
        out.push_str(&format!("- {}
", text.split_whitespace().collect::<Vec<_>>().join(" ")));
    }
    out
}

fn baseline_beats(ev: &FrameEvidence) -> FrameBeats {
    let mut out = Vec::new();
    if !ev.visual_event.trim().is_empty() {
        out.push(Beat::Prose {
            t: ev.visual_event.trim().to_string(),
        });
    }
    for (i, item) in ev.ocr_typed.iter().enumerate() {
        if matches!(
            item.kind.as_str(),
            "dialogue" | "inner_thought" | "narration" | "system"
        ) {
            out.push(Beat::Quote {
                i,
                cue: String::new(),
            });
        }
    }
    FrameBeats {
        frame_index: ev.frame_index,
        beats: out,
    }
}

fn snippet(text: &str, max: usize) -> String {
    let one_line = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if one_line.chars().count() <= max {
        one_line
    } else {
        format!("{}…", one_line.chars().take(max).collect::<String>())
    }
}

struct FrameOut {
    frame_index: usize,
    text: String,
    warnings: Vec<String>,
    problems: Vec<String>,
    beats: Vec<Beat>,
    review_warnings: Vec<String>,
    patched: bool,
}

/// Target reviewer resolve độc lập với Writer (tier riêng, không fallback text).
fn resolve_review_targets(ai: &AiSettings, provider_id: &str, model: &str) -> Option<Vec<TierTarget>> {
    let provider = ai
        .providers
        .iter()
        .find(|p| p.id == provider_id && p.enabled)?;
    if provider.base_url.trim().is_empty() {
        return None;
    }
    let targets = router::resolve_tiers(
        &[NarrationTier {
            provider_id: provider.id.clone(),
            model: model.to_string(),
        }],
        &ai.providers,
        &provider.base_url,
        &provider.api_key,
        &ai.models.main_model,
    );
    if targets.is_empty() {
        None
    } else {
        Some(targets)
    }
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("warn")).init();
    let args = parse_args()?;
    let repo = repo_root();

    let appdata = std::env::var("APPDATA")?;
    let settings_path = PathBuf::from(appdata).join("mk-studio-v2/settings.json");
    let settings: GlobalSettings = serde_json::from_slice(&std::fs::read(&settings_path)?)?;
    let ai = settings.ai;

    let provider = ai
        .providers
        .iter()
        .find(|p| p.id == args.provider)
        .ok_or_else(|| {
            anyhow::anyhow!(
                "không tìm thấy provider '{}' trong settings.ai.providers ({})",
                args.provider,
                settings_path.display()
            )
        })?;
    anyhow::ensure!(
        provider.enabled,
        "provider '{}' đang bị tắt trong settings.json",
        args.provider
    );
    anyhow::ensure!(
        !provider.base_url.trim().is_empty(),
        "provider '{}' thiếu base_url",
        args.provider
    );

    let targets: Vec<TierTarget> = router::resolve_tiers(
        &[NarrationTier {
            provider_id: args.provider.clone(),
            model: args.model.clone(),
        }],
        &ai.providers,
        &provider.base_url,
        &provider.api_key,
        &ai.models.main_model,
    );
    anyhow::ensure!(!targets.is_empty(), "không resolve được target AI nào");

    let report: Report = serde_json::from_slice(&std::fs::read(&args.report)?)?;
    let mut evidences: Vec<FrameEvidence> = report.results.iter().map(FrameEvidence::from).collect();
    anyhow::ensure!(!evidences.is_empty(), "report không có frame nào");
    if args.skip > 0 {
        evidences = evidences.into_iter().skip(args.skip).collect();
        anyhow::ensure!(!evidences.is_empty(), "--skip vượt quá số frame");
    }
    if let Some(limit) = args.frames {
        evidences.truncate(limit);
    }
    anyhow::ensure!(!evidences.is_empty(), "không còn frame nào để chạy");

    let story_db_path = std::env::var_os("BEATS_STORY_DB")
        .map(PathBuf::from)
        .map(|p| resolve(&p, &repo))
        .unwrap_or_else(|| repo.join(DEFAULT_STORY_DB));
    let story_id = std::env::var("BEATS_STORY_ID").unwrap_or_else(|_| DEFAULT_STORY_ID.to_string());
    let story_ctx = load_story_context(&story_db_path, &story_id);
    let story_db = StoryDb::new(&story_db_path).ok();
    if let Some(db) = &story_db {
        match db.story_memory_snapshot(&story_id, None, None) {
            Ok(snap) => {
                let canon = snap.render("");
                println!(
                    "story art: entities={} facts={} threads={} canon_chars={}",
                    snap.entities.len(),
                    snap.facts.len(),
                    snap.timeline.len(),
                    canon.chars().count()
                );
                if std::env::var_os("BEATS_DUMP_CAST").is_some() {
                    for e in &snap.entities {
                        println!(
                            "  cast name={:?} status={} locked={} frame={} appearance={:?}",
                            e.name, e.status, e.user_locked, e.source_frame, e.appearance
                        );
                    }
                }
                // Mốc section trong canon: dùng để biết cap cắt mất phần nào.
                for marker in ["NHÂN VẬT BỀN VỮNG", "TRẠNG THÁI CẢNH", "TRI THỨC CÓ NGUỒN", "TÓM TẮT CHƯƠNG ĐÃ CHỐT", "DIỄN BIẾN QUAN SÁT"] {
                    let pos = canon.find(marker).map(|i| canon[..i].chars().count());
                    println!("  section {marker}: {pos:?}");
                }
            }
            Err(err) => eprintln!("story art: không đọc được snapshot: {err:#}"),
        }
    }

    let max_chars = ai.narration_engine_v2.max_script_chars.max(1);
    let render_cfg = RenderConfig { max_chars, ..Default::default() };
    let client = reqwest::Client::new();
    let system = beats_writer::system_prompt(max_chars);

    // Khối tĩnh dựng một lần cho cả run + lọc spoiler theo tên chưa xuất hiện.
    let run_start = evidences[0].frame_index;
    let unseen = story_db
        .as_ref()
        .and_then(|db| db.story_memory_snapshot(&story_id, None, Some(run_start)).ok())
        .map(|snap| beats_context::unseen_names(&snap, run_start))
        .unwrap_or_default();
    let (static_prompt, spoiler_leaks) =
        beats_context::filter_spoilers(&beats_writer::build_static_prompt(&story_ctx), &unseen);
    let static_hash = beats_writer::static_blocks_hash(&static_prompt);
    println!(
        "prompt: static_chars={} static_hash={static_hash} spoiler_leaks={spoiler_leaks} unseen_names={}",
        static_prompt.chars().count(),
        unseen.len()
    );

    fn pct(values: &mut Vec<u64>, p: f64) -> u64 {
        if values.is_empty() { return 0; }
        values.sort_unstable();
        let idx = ((values.len() - 1) as f64 * p).round() as usize;
        values[idx]
    }

    // Chỉ render lại beats đã lưu (không gọi model) để kiểm hồi quy renderer.
    if let Some(path) = &args.replay {
        let raw: serde_json::Value = serde_json::from_slice(&std::fs::read(path)?)?;
        let saved = raw
            .get("frames")
            .and_then(|f| f.as_array())
            .cloned()
            .unwrap_or_default();
        let mut out = String::new();
        for ev in &evidences {
            let fb = saved
                .iter()
                .find(|f| f["frame_index"].as_u64() == Some(ev.frame_index as u64))
                .and_then(|v| serde_json::from_value::<FrameBeats>(v.clone()).ok());
            let text = match fb {
                Some(fb) => beats::render(ev, &fb, &render_cfg).text,
                None => String::new(),
            };
            out.push_str(&format!("F{}: {}
", ev.frame_index, text));
        }
        print!("{out}");
        let out_path = args.out.with_extension("replay.txt");
        std::fs::write(&out_path, &out)?;
        println!("replay -> {}", out_path.display());
        return Ok(());
    }

    let review_targets = if args.review {
        let targets = resolve_review_targets(&ai, &args.reviewer_provider, &args.reviewer_model);
        if targets.is_none() {
            eprintln!(
                "reviewer: provider '{}' thiếu/đang tắt trong settings.json — mọi batch sẽ báo review=fail, giữ nguyên output Writer",
                args.reviewer_provider
            );
        }
        targets
    } else {
        None
    };
    let review_system = beats_review::system_prompt(max_chars);
    let summary_targets = if args.summarize {
        let targets = resolve_review_targets(&ai, &args.summarizer_provider, &args.summarizer_model);
        if targets.is_none() {
            eprintln!(
                "summarizer: provider '{}' thiếu/đang tắt trong settings.json — bỏ bước tóm tắt",
                args.summarizer_provider
            );
        }
        targets
    } else {
        None
    };

    let started = Instant::now();
    let mut recent: Vec<String> = Vec::new();
    // Tóm tắt tích luỹ: bắt đầu từ tóm tắt truyện, cập nhật dần bằng model nhanh.
    let mut rolling = story_ctx.summary.trim().to_string();
    let mut out_frames: Vec<FrameOut> = Vec::new();
    let mut fallback_frames = 0usize;
    let mut review_patched_frames = 0usize;
    let mut review_failed_batches = 0usize;
    let mut writer_retries = 0usize;
    let mut t_build: Vec<u64> = Vec::new();
    let mut t_writer: Vec<u64> = Vec::new();
    let mut t_retry: Vec<u64> = Vec::new();
    let mut t_render: Vec<u64> = Vec::new();
    let mut t_validate: Vec<u64> = Vec::new();
    let mut t_review: Vec<u64> = Vec::new();
    let mut t_recap: Vec<u64> = Vec::new();

    for (batch_no, chunk) in evidences.chunks(args.batch).enumerate() {
        let start = batch_no * args.batch + 1;
        let end = start + chunk.len() - 1;
        let writer_frames: Vec<WriterFrame<'_>> = chunk
            .iter()
            .map(|ev| WriterFrame {
                index: ev.frame_index,
                visual_event: &ev.visual_event,
                location: &ev.location,
                emotion: &ev.emotion,
                ocr: &ev.ocr_typed,
                speaker_meta: &ev.speaker_meta,
            })
            .collect();
        // Story Art canon đúng vị trí frame đầu của batch (evidence hiện tại vẫn thắng).
        let mut batch_ctx = story_ctx.clone();
        batch_ctx.rolling = rolling.clone();
        let before = chunk[0].frame_index;
        let focus = beats_context::focus_names(chunk);
        if let Some(db) = &story_db {
            if let Ok(snap) = db.story_memory_snapshot(&story_id, None, Some(before)) {
                let (art, omitted) = snap.render_focused(&focus, 16000);
                batch_ctx.story_art = art;
                if omitted > 0 {
                    println!("  canon: bỏ {omitted} thực thể ít liên quan");
                }
            }
        }
        let build_started = Instant::now();
        let prompt = format!(
            "{static_prompt}{}",
            beats_writer::build_dynamic_prompt(
                &writer_frames,
                &batch_ctx.story_art,
                &batch_ctx.rolling,
                &recent,
            )
        );
        t_build.push(build_started.elapsed().as_millis() as u64);
        let messages = [
            ChatMessage::system(system.clone()),
            ChatMessage::user_text(prompt.clone()),
        ];
        let writer_started = Instant::now();
        let (parsed, response_snippet) = match router::chat_complete_tiered(
            &client,
            &targets,
            &messages,
            CALL_TIMEOUT_SECS,
            Some(MAX_TOKENS),
        )
        .await
        {
            Ok((content, _tier)) => (beats_writer::parse_response(&content), snippet(&content, 200)),
            Err(err) => {
                eprintln!("batch {start}..{end}: gọi AI lỗi: {err:#}");
                (Vec::new(), snippet(&format!("{err:#}"), 200))
            }
        };
        t_writer.push(writer_started.elapsed().as_millis() as u64);

        // Writer thiếu frame → retry MỘT lần chỉ cho các frame thiếu, rồi mới fallback.
        let mut parsed = parsed;
        let missing: Vec<usize> = chunk
            .iter()
            .map(|ev| ev.frame_index)
            .filter(|idx| {
                !parsed
                    .iter()
                    .any(|fb| fb.frame_index == *idx && !fb.beats.is_empty())
            })
            .collect();
        let mut retry_count = 0usize;
        if !missing.is_empty() {
            let retry_started = Instant::now();
            retry_count = 1;
            let list = missing
                .iter()
                .map(|i| i.to_string())
                .collect::<Vec<_>>()
                .join(", ");
            let retry_prompt = format!(
                "{prompt}

THIẾU: các frame {list} chưa có beats. Chỉ trả JSON cho đúng các frame này, mỗi frame dùng đủ mọi index OCR theo thứ tự tăng dần."
            );
            let retry_messages = [
                ChatMessage::system(system.clone()),
                ChatMessage::user_text(retry_prompt),
            ];
            if let Ok((content, _tier)) = router::chat_complete_tiered(
                &client,
                &targets,
                &retry_messages,
                CALL_TIMEOUT_SECS,
                Some(MAX_TOKENS),
            )
            .await
            {
                for fb in beats_writer::parse_response(&content) {
                    if missing.contains(&fb.frame_index) && !fb.beats.is_empty() {
                        parsed.retain(|old| old.frame_index != fb.frame_index);
                        parsed.push(fb);
                    }
                }
            }
            t_retry.push(retry_started.elapsed().as_millis() as u64);
        }
        writer_retries += retry_count;

        let mut ok = 0usize;
        let mut fallback = 0usize;
        let first = out_frames.len();
        let mut batch_beats: Vec<FrameBeats> = Vec::with_capacity(chunk.len());
        let mut batch_texts: Vec<String> = Vec::with_capacity(chunk.len());
        for ev in chunk {
            let mut warnings = Vec::new();
            let fb = match parsed.iter().find(|fb| fb.frame_index == ev.frame_index) {
                Some(fb) => fb.clone(),
                None => {
                    fallback += 1;
                    warnings.push(format!(
                        "AI không trả beat cho frame {}; dùng baseline (phản hồi: {response_snippet})",
                        ev.frame_index
                    ));
                    baseline_beats(ev)
                }
            };
            let render_started = Instant::now();
            let rendered = beats::render(ev, &fb, &render_cfg);
            t_render.push(render_started.elapsed().as_millis() as u64);
            let validate_started = Instant::now();
            let problems = beats::validate(ev, &fb);
            t_validate.push(validate_started.elapsed().as_millis() as u64);
            warnings.extend(rendered.warnings.iter().cloned());
            ok += 1;
            batch_texts.push(rendered.text.clone());
            batch_beats.push(fb.clone());
            out_frames.push(FrameOut {
                frame_index: ev.frame_index,
                text: rendered.text,
                warnings,
                problems,
                beats: fb.beats,
                review_warnings: Vec::new(),
                patched: false,
            });
        }
        fallback_frames += fallback;

        // Reviewer pass: chỉ sửa prose ngắn + cue, không bao giờ đụng chữ thoại.
        let mut review_status = "skip";
        if args.review {
            match review_targets.as_ref() {
                None => {
                    review_failed_batches += 1;
                    review_status = "fail";
                }
                Some(targets) => {
                    let review_prompt =
                        beats_review::build_user_prompt(chunk, &batch_beats, &batch_texts);
                    let review_messages = [
                        ChatMessage::system(review_system.clone()),
                        ChatMessage::user_text(review_prompt),
                    ];
                    let review_started = Instant::now();
                    let result = router::chat_complete_tiered(
                        &client,
                        targets,
                        &review_messages,
                        CALL_TIMEOUT_SECS,
                        Some(REVIEW_MAX_TOKENS),
                    )
                    .await;
                    t_review.push(review_started.elapsed().as_millis() as u64);
                    match result
                    {
                        Ok((content, _tier)) => {
                            review_status = "ok";
                            let ops = beats_review::parse_response(&content);
                            for (pos, ev) in chunk.iter().enumerate() {
                                let Some(op) =
                                    ops.iter().find(|op| op.frame_index == ev.frame_index)
                                else {
                                    continue;
                                };
                                let (new_fb, mut warns) = beats_review::apply_patches(
                                    &batch_beats[pos],
                                    op,
                                    beats_review::MAX_PROSE_CHARS,
                                );
                                let out = &mut out_frames[first + pos];
                                if new_fb.beats != batch_beats[pos].beats {
                                    let rendered = beats::render(ev, &new_fb, &render_cfg);
                                    warns.extend(rendered.warnings.iter().cloned());
                                    out.problems = beats::validate(ev, &new_fb);
                                    out.text = rendered.text;
                                    out.beats = new_fb.beats;
                                    out.patched = true;
                                    review_patched_frames += 1;
                                }
                                out.review_warnings.extend(warns);
                            }
                        }
                        Err(err) => {
                            eprintln!(
                                "batch {start}..{end}: reviewer lỗi, giữ output Writer: {err:#}"
                            );
                            review_failed_batches += 1;
                            review_status = "fail";
                        }
                    }
                }
            }
        }
        // Nối mạch giữa frame: frame sau không mở lại đúng chủ thể frame trước.
        let mut prev_text = recent.last().cloned().unwrap_or_default();
        for f in out_frames[first..].iter_mut() {
            let (smoothed, changed) = beats::smooth_cross_frame(&prev_text, &f.text);
            if changed {
                f.warnings.push("nối mạch: đổi chủ thể lặp thành đại từ/lược".to_string());
                f.text = smoothed;
            }
            prev_text = f.text.clone();
        }
        // Cửa sổ nối mạch dùng bản CUỐI (đã review) để Writer bám đúng giọng đã duyệt.
        for f in &out_frames[first..] {
            recent.push(f.text.clone());
            if recent.len() > 8 {
                recent.remove(0);
            }
        }
        // Cập nhật tóm tắt tích luỹ từ lời kể CUỐI của batch (đã review).
        if let Some(targets) = summary_targets.as_ref() {
            let new_texts: Vec<String> = out_frames[first..]
                .iter()
                .map(|f| f.text.clone())
                .filter(|t| !t.trim().is_empty())
                .collect();
            if !new_texts.is_empty() {
                let messages = [
                    ChatMessage::system(beats_writer::RECAP_PROMPT.to_string()),
                    ChatMessage::user_text(build_recap_prompt(&rolling, &new_texts)),
                ];
                let recap_started = Instant::now();
                let result = router::chat_complete_tiered(&client, targets, &messages, 60, Some(800)).await;
                t_recap.push(recap_started.elapsed().as_millis() as u64);
                match result {
                    Ok((content, _tier)) => {
                        let recap = beats_writer::clean_recap(&content);
                        if !recap.is_empty() {
                            rolling = recap;
                            let head: String = rolling.chars().take(220).collect();
                            println!("  recap[{} ký tự]: {head}", rolling.chars().count());
                        }
                    }
                    Err(err) => eprintln!("batch {start}..{end}: cập nhật tóm tắt lỗi: {err:#}"),
                }
            }
        }
        println!("batch {start}..{end} ok={ok} fallback={fallback} review={review_status}");
    }

    let elapsed = started.elapsed();
    let completed = out_frames.len();
    let sec_per_frame = if completed > 0 {
        elapsed.as_secs_f64() / completed as f64
    } else {
        0.0
    };
    println!(
        "TIMING p50/p95 ms: build={}/{} writer={}/{} retry={}/{} render={}/{} validate={}/{} review={}/{} recap={}/{}",
        pct(&mut t_build.clone(), 0.5), pct(&mut t_build, 0.95),
        pct(&mut t_writer.clone(), 0.5), pct(&mut t_writer, 0.95),
        pct(&mut t_retry.clone(), 0.5), pct(&mut t_retry, 0.95),
        pct(&mut t_render.clone(), 0.5), pct(&mut t_render, 0.95),
        pct(&mut t_validate.clone(), 0.5), pct(&mut t_validate, 0.95),
        pct(&mut t_review.clone(), 0.5), pct(&mut t_review, 0.95),
        pct(&mut t_recap.clone(), 0.5), pct(&mut t_recap, 0.95)
    );
    println!(
        "TỔNG: {completed}/{} frame · fallback={fallback_frames} · review_patched={review_patched_frames} review_fail_batches={review_failed_batches} · {:.1}s · {:.2}s/frame · provider={} model={} · reviewer={} {}",
        evidences.len(),
        elapsed.as_secs_f64(),
        sec_per_frame,
        args.provider,
        args.model,
        args.reviewer_provider,
        args.reviewer_model
    );

    let frames_json = out_frames
        .iter()
        .map(|f| {
            json!({
                "frame_index": f.frame_index,
                "text": f.text,
                "warnings": f.warnings,
                "problems": f.problems,
                "beats": f.beats,
                "review_warnings": f.review_warnings,
                "patched": f.patched,
            })
        })
        .collect::<Vec<_>>();
    let report_out = json!({
        "model": args.model,
        "provider": args.provider,
        "reviewer_provider": args.reviewer_provider,
        "reviewer_model": args.reviewer_model,
        "frame_count": evidences.len(),
        "completed": completed,
        "fallback_frames": fallback_frames,
        "review_patched_frames": review_patched_frames,
        "review_failed_batches": review_failed_batches,
        "writer_retries": writer_retries,
        "elapsed_sec": elapsed.as_secs_f64(),
        "frames": frames_json,
    });

    if let Some(parent) = args.out.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(&args.out, serde_json::to_string_pretty(&report_out)?)?;
    let txt_path = PathBuf::from(format!("{}.txt", args.out.display()));
    let txt = out_frames
        .iter()
        .map(|f| format!("F{}: {}\n", f.frame_index, f.text))
        .collect::<String>();
    std::fs::write(&txt_path, txt)?;
    println!("đã ghi {} và {}", args.out.display(), txt_path.display());

    Ok(())
}

/// Tóm tắt + Character Bible từ story store. Thiếu DB/story → ngữ cảnh rỗng, run vẫn chạy.
fn load_story_context(db_path: &Path, story_id: &str) -> beats_writer::StoryContext {
    let empty = beats_writer::StoryContext::default();
    if !db_path.exists() {
        eprintln!("không thấy story DB {}, bỏ qua ngữ cảnh truyện", db_path.display());
        return empty;
    }
    let db = match StoryDb::new(db_path) {
        Ok(db) => db,
        Err(err) => {
            eprintln!("mở story DB lỗi: {err:#}");
            return empty;
        }
    };
    let mut ctx = beats_writer::StoryContext::default();
    match db.get_story_profile(story_id) {
        Ok(profile) => {
            ctx.summary = profile.summary;
            ctx.tone_style = format!(
                "{}
{}
Ghi chú chuẩn bị TTS: {}
Tránh các mẫu: {}",
                profile.style_guide,
                profile.narration_notes,
                profile.tts_notes,
                profile.forbidden_patterns.join("; ")
            );
        }
        Err(err) => eprintln!("không đọc được story '{story_id}': {err:#}"),
    }
    let chars: Vec<CharacterMemory> = db
        .list_characters(story_id)
        .unwrap_or_default()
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
    if !chars.is_empty() {
        ctx.bible = format_character_bible(&chars);
    }
    if let Ok(docs) = db.list_lore_docs(story_id) {
        ctx.lore = docs
            .iter()
            .map(|d| format!("{}: {}", d.title, d.content))
            .collect::<Vec<_>>()
            .join("
");
    }
    ctx
}
