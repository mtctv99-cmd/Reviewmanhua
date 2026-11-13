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
    batch: usize,
    out: PathBuf,
    review: bool,
    reviewer_provider: String,
    reviewer_model: String,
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
        batch: 3,
        out: repo.join(DEFAULT_OUT),
        review: true,
        reviewer_provider: DEFAULT_REVIEWER_PROVIDER.to_string(),
        reviewer_model: DEFAULT_REVIEWER_MODEL.to_string(),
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
            "--no-review" => args.review = false,
            other => anyhow::bail!("tham số lạ: {other}"),
        }
    }
    Ok(args)
}

/// Baseline tất định: prose = visual_event, rồi quote mọi index thuộc loại được chèn.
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
    if let Some(limit) = args.frames {
        evidences.truncate(limit);
    }

    let story_db_path = std::env::var_os("BEATS_STORY_DB")
        .map(PathBuf::from)
        .map(|p| resolve(&p, &repo))
        .unwrap_or_else(|| repo.join(DEFAULT_STORY_DB));
    let story_id = std::env::var("BEATS_STORY_ID").unwrap_or_else(|_| DEFAULT_STORY_ID.to_string());
    let (story_summary, bible) = load_story_context(&story_db_path, &story_id);

    let max_chars = ai.narration_engine_v2.max_script_chars.max(1);
    let render_cfg = RenderConfig { max_chars };
    let client = reqwest::Client::new();
    let system = beats_writer::system_prompt(max_chars);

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

    let started = Instant::now();
    let mut recent: Vec<String> = Vec::new();
    let mut out_frames: Vec<FrameOut> = Vec::new();
    let mut fallback_frames = 0usize;
    let mut review_patched_frames = 0usize;
    let mut review_failed_batches = 0usize;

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
        let prompt = beats_writer::build_user_prompt(&writer_frames, &story_summary, &bible, &recent);
        let messages = [
            ChatMessage::system(system.clone()),
            ChatMessage::user_text(prompt),
        ];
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
            let rendered = beats::render(ev, &fb, &render_cfg);
            let problems = beats::validate(ev, &fb);
            warnings.extend(rendered.warnings.iter().cloned());
            // ponytail: cửa sổ "4 frame gần nhất" giữ text của Writer, không cập nhật sau review.
            // Đổi khi cần Writer bám sát bản đã review — khi đó đẩy index vào recent.
            recent.push(rendered.text.clone());
            if recent.len() > 4 {
                recent.remove(0);
            }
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
                    match router::chat_complete_tiered(
                        &client,
                        targets,
                        &review_messages,
                        CALL_TIMEOUT_SECS,
                        Some(REVIEW_MAX_TOKENS),
                    )
                    .await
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
fn load_story_context(db_path: &Path, story_id: &str) -> (String, String) {
    if !db_path.exists() {
        eprintln!("không thấy story DB {}, bỏ qua ngữ cảnh truyện", db_path.display());
        return (String::new(), String::new());
    }
    let db = match StoryDb::new(db_path) {
        Ok(db) => db,
        Err(err) => {
            eprintln!("mở story DB lỗi: {err:#}");
            return (String::new(), String::new());
        }
    };
    let summary = match db.get_story_profile(story_id) {
        Ok(profile) => profile.summary,
        Err(err) => {
            eprintln!("không đọc được story '{story_id}': {err:#}");
            String::new()
        }
    };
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
    let bible = if chars.is_empty() {
        String::new()
    } else {
        format_character_bible(&chars)
    };
    (summary, bible)
}
