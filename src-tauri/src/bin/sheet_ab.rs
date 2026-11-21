//! A/B Vision: ảnh ghép lưới (contact sheet) so với đọc từng frame riêng.
//! Không đụng engine; đo chất lượng visual_event/location/emotion và thời gian.
//! Đường dẫn ảnh lấy từ project .mk (map frame_index → image_path).

use anyhow::Result;
use image::imageops::FilterType;
use mk_studio_lib::models::{AiSettings, GlobalSettings, NarrationTier};
use mk_studio_lib::narration_v2::ai_call::{encode_image_base64, ChatMessage};
use mk_studio_lib::narration_v2::analyst::SceneAnalyst;
use mk_studio_lib::narration_v2::context_pack::ContextPack;
use mk_studio_lib::narration_v2::router::{chat_complete_tiered, resolve_tiers, TierTarget};
use mk_studio_lib::narration_v2::types::{FrameEvidence, FrameRef};
use serde::Deserialize;
use serde_json::json;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::time::Instant;

const DEFAULT_REPORT: &str =
    "test_output/benchmark_150_after_fix_c4cc1fb04a7e4dc9a7b22ebd9cacf644.json";
const DEFAULT_PROJECT: &str = r"G:\My Drive\1.Manhua\14.Vạn Cổ Tối Cường Tông\pro\Vạn Cổ Tối Cường Tông.mk";
const CALL_TIMEOUT_SECS: u64 = 180;

#[derive(Deserialize)]
struct Report {
    #[serde(default)]
    results: Vec<FrameEvidence>,
}

struct Args {
    report: PathBuf,
    project: PathBuf,
    provider: String,
    model: String,
    skip: usize,
    frames: usize,
    cols: usize,
    cell_w: u32,
    out: PathBuf,
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .to_path_buf()
}

fn resolve(p: &str, repo: &Path) -> PathBuf {
    let pb = PathBuf::from(p);
    if pb.is_absolute() {
        pb
    } else {
        repo.join(pb)
    }
}

fn parse_args() -> Args {
    let repo = repo_root();
    let mut a = Args {
        report: repo.join(DEFAULT_REPORT),
        project: PathBuf::from(DEFAULT_PROJECT),
        provider: "server_hub_cloud".into(),
        model: "gemini-3.8-flash-medium".into(),
        skip: 0,
        frames: 48,
        cols: 3,
        cell_w: 480,
        out: repo.join("test_output/sheet_ab.json"),
    };
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--report" => a.report = resolve(&it.next().unwrap(), &repo),
            "--project" => a.project = PathBuf::from(it.next().unwrap()),
            "--provider" => a.provider = it.next().unwrap(),
            "--model" => a.model = it.next().unwrap(),
            "--skip" => a.skip = it.next().unwrap().parse().unwrap(),
            "--frames" => a.frames = it.next().unwrap().parse().unwrap(),
            "--cols" => a.cols = it.next().unwrap().parse().unwrap(),
            "--cell-w" => a.cell_w = it.next().unwrap().parse().unwrap(),
            "--out" => a.out = resolve(&it.next().unwrap(), &repo),
            _ => {}
        }
    }
    a
}

/// Ghép các ảnh thành lưới cols×(n/cols), viền đen, nền trắng.
fn build_sheet(paths: &[PathBuf], cols: usize, cell_w: u32, tag: &str) -> Result<PathBuf> {
    let dir = std::env::temp_dir().join("mk_sheet_ab");
    std::fs::create_dir_all(&dir)?;
    let out = dir.join(format!("sheet_{tag}.jpg"));
    let rows = paths.len().div_ceil(cols);
    let mut cells = Vec::new();
    for p in paths {
        let img = image::open(p)?;
        let ratio = img.height() as f32 / img.width().max(1) as f32;
        let w = cell_w;
        let h = (w as f32 * ratio).round() as u32;
        cells.push(image::imageops::resize(&img, w, h, FilterType::Lanczos3));
    }
    let cell_h = cells.iter().map(|c| c.height()).max().unwrap_or(1);
    let border = 6u32;
    let sheet_w = cols as u32 * cell_w + (cols as u32 + 1) * border;
    let sheet_h = rows as u32 * cell_h + (rows as u32 + 1) * border;
    let mut canvas =
        image::RgbaImage::from_pixel(sheet_w, sheet_h, image::Rgba([255, 255, 255, 255]));
    for (k, cell) in cells.iter().enumerate() {
        let col = k % cols;
        let row = k / cols;
        let x = ((border as usize + col * (cell_w as usize + border as usize))) as i64;
        let y = ((border as usize + row * (cell_h as usize + border as usize))) as i64;
        image::imageops::overlay(&mut canvas, cell, x, y);
    }
    image::DynamicImage::ImageRgba8(canvas)
        .to_rgb8()
        .save_with_format(&out, image::ImageFormat::Jpeg)?;
    Ok(out)
}

fn ocr_block(ev: &FrameEvidence) -> String {
    let mut out = String::new();
    for (i, o) in ev.ocr_typed.iter().enumerate() {
        let text = if o.translated_vi.is_empty() {
            o.text.trim()
        } else {
            o.translated_vi.trim()
        };
        if text.is_empty() {
            continue;
        }
        out.push_str(&format!(" [{}] {} | {}\n", i, o.kind, text));
    }
    if out.is_empty() {
        " (không có chữ)\n".into()
    } else {
        out
    }
}

#[tokio::main]
async fn main() -> Result<()> {
    let args = parse_args();
    let settings: GlobalSettings = serde_json::from_slice(&std::fs::read(
        PathBuf::from(std::env::var("APPDATA").unwrap())
            .join("mk-studio-v2/settings.json"),
    )?)?;
    let ai: AiSettings = settings.ai;
    let provider = ai
        .providers
        .iter()
        .find(|p| p.id == args.provider)
        .ok_or_else(|| anyhow::anyhow!("provider {} không tồn tại", args.provider))?;
    let targets: Vec<TierTarget> = resolve_tiers(
        &[NarrationTier {
            provider_id: args.provider.clone(),
            model: args.model.clone(),
        }],
        &ai.providers,
        &provider.base_url,
        &provider.api_key,
        &ai.models.main_model,
    );
    anyhow::ensure!(!targets.is_empty(), "không resolve được target");

    let report: Report = serde_json::from_slice(&std::fs::read(&args.report)?)?;
    let mut evs: Vec<FrameEvidence> = report
        .results
        .into_iter()
        .skip(args.skip)
        .take(args.frames)
        .collect();
    evs.retain(|e| !e.extraction_failed);
    anyhow::ensure!(!evs.is_empty(), "không còn frame nào");

    // Map frame_index → image_path từ project .mk.
    let project: serde_json::Value = serde_json::from_slice(&std::fs::read(&args.project)?)?;
    // Dựng map theo thứ tự scene toàn cục: index = vị trí trong project.
    let mut images: HashMap<usize, String> = HashMap::new();
    let mut order_index = 0usize;
    for ch in project["chapters"].as_array().unwrap_or(&vec![]) {
        for s in ch["scenes"].as_array().unwrap_or(&vec![]) {
            if let Some(p) = s["image_path"].as_str() {
                images.entry(order_index).or_insert_with(|| p.to_string());
            }
            order_index += 1;
        }
    }

    let client = reqwest::Client::new();
    let analyst = SceneAnalyst::new(client.clone(), CALL_TIMEOUT_SECS);
    let pack = ContextPack {
        max_script_chars: ai.narration_engine_v2.max_script_chars,
        ..Default::default()
    };
    let session = "mk-studio-narra-vision-sheet-test";

    let mut out_frames = Vec::new();
    let mut sheet_ms_total = 0u64;
    let mut single_ms_total = 0u64;
    let mut sheet_calls = 0u32;
    let mut single_calls = 0u32;

    for chunk in evs.chunks(args.cols * 2) {
        let indices: Vec<usize> = chunk.iter().map(|e| e.frame_index).collect();
        let mut paths = Vec::new();
        let mut usable = Vec::new();
        for ev in chunk {
            if let Some(p) = images.get(&ev.frame_index) {
                if Path::new(p).exists() {
                    paths.push(PathBuf::from(p));
                    usable.push(ev);
                }
            }
        }
        if usable.is_empty() {
            continue;
        }
        // 1) SHEET: 1 call cho cả nhóm
        let sheet_started = Instant::now();
        let tag = format!("{}", indices.first().unwrap());
        let sheet = build_sheet(&paths, args.cols, args.cell_w, &tag)?;
        let b64 = encode_image_base64(sheet.to_str().unwrap())
            .ok_or_else(|| anyhow::anyhow!("encode sheet lỗi"))?;
        let order: Vec<String> = usable.iter().map(|e| format!("F{}", e.frame_index)).collect();
        let mut user = format!(
            "Ảnh ghép {} frame truyện (mỗi ô là 1 frame), thứ tự TRÁI→PHẢI, TRÊN→DƯỚI tương ứng: {}.\n\
             Mỗi frame kèm OCR đã trích sẵn bên dưới — KHÔNG đọc lại chữ trong ảnh, chỉ dùng ảnh để tả bố cục/hành động/biểu cảm.\n\
             Trả JSON thuần: {{\"frames\":[{{\"frame_index\":N,\"visual_event\":\"...\",\"location\":\"...\",\"emotion\":\"...\"}}]}}.\n\
             visual_event ≤ 30 từ, không bịa chi tiết không có trong ảnh/OCR.\n\n",
            usable.len(),
            order.join(", ")
        );
        for ev in &usable {
            user.push_str(&format!(
                "\n### FRAME {}\nOCR:\n{}",
                ev.frame_index,
                ocr_block(ev)
            ));
        }
        let messages = vec![
            ChatMessage::system(
                "Bạn phân tích frame truyện tranh cho engine kể chuyện. Trả JSON thuần.".to_string(),
            ),
            ChatMessage::user_multimodal(user, vec![b64]),
        ];
        let (content, _tier) = chat_complete_tiered(
            &client,
            &targets,
            &messages,
            CALL_TIMEOUT_SECS,
            Some(4000),
        )
        .await?;
        sheet_ms_total += sheet_started.elapsed().as_millis() as u64;
        sheet_calls += 1;

        #[derive(Deserialize, Default)]
        struct SheetFrame {
            frame_index: usize,
            #[serde(default)]
            visual_event: String,
            #[serde(default)]
            location: String,
            #[serde(default)]
            emotion: String,
        }
        #[derive(Deserialize, Default)]
        struct SheetResp {
            #[serde(default)]
            frames: Vec<SheetFrame>,
        }
        let parsed: SheetResp =
            serde_json::from_value(mk_studio_lib::narration_v2::json_parse::parse_json_object(
                &content,
            )
            .unwrap_or(serde_json::Value::Null))
            .unwrap_or_default();
        let sheet_by_idx: HashMap<usize, SheetFrame> = parsed
            .frames
            .into_iter()
            .map(|f| (f.frame_index, f))
            .collect();

        // 2) SINGLE (baseline): analyst từng frame
        for ev in &usable {
            let single_started = Instant::now();
            let refs = vec![FrameRef {
                index: ev.frame_index,
                image_path: images
                    .get(&ev.frame_index)
                    .cloned()
                    .unwrap_or_default(),
            }];
            let analyst_out = analyst
                .analyze(&targets, None, &refs, &pack, session, None, None)
                .await;
            single_ms_total += single_started.elapsed().as_millis() as u64;
            single_calls += 1;
            let (ve, loc, emo) = match &analyst_out {
                Ok(o) if !o.frames.is_empty() => (
                    o.frames[0].visual_event.clone(),
                    o.frames[0].location.clone(),
                    o.frames[0].emotion.clone(),
                ),
                _ => (String::new(), String::new(), String::new()),
            };
            let sf = sheet_by_idx.get(&ev.frame_index);
            out_frames.push(json!({
                "frame_index": ev.frame_index,
                "sheet": {
                    "visual_event": sf.map(|f| f.visual_event.clone()).unwrap_or_default(),
                    "location": sf.map(|f| f.location.clone()).unwrap_or_default(),
                    "emotion": sf.map(|f| f.emotion.clone()).unwrap_or_default(),
                },
                "single": { "visual_event": ve, "location": loc, "emotion": emo },
                "single_error": analyst_out.as_ref().err().map(|e| format!("{e:#}")),
                "ocr_lines": ev.ocr_typed.len(),
            }));
        }
        println!(
            "sheet F{}..F{} ok ({} call cho {} frame)",
            indices.first().unwrap(),
            indices.last().unwrap(),
            sheet_calls,
            usable.len()
        );
    }

    println!(
        "TỔNG: {} frame | sheet: {} call, {} ms ({} ms/call) | single: {} call, {} ms ({} ms/frame) | model={}",
        out_frames.len(),
        sheet_calls,
        sheet_ms_total,
        if sheet_calls > 0 { sheet_ms_total / sheet_calls as u64 } else { 0 },
        single_calls,
        single_ms_total,
        if single_calls > 0 { single_ms_total / single_calls as u64 } else { 0 },
        targets[0].label
    );
    std::fs::write(
        &args.out,
        serde_json::to_string_pretty(&json!({
            "model": args.model,
            "provider": args.provider,
            "sheet_ms_total": sheet_ms_total,
            "single_ms_total": single_ms_total,
            "frames": out_frames,
        }))?,
    )?;
    println!("đã ghi {}", args.out.display());
    Ok(())
}
