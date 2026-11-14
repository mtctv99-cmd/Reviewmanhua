//! Xem trước luồng Beats trên evidence thật của một report benchmark.
//! Không gọi mạng: beats ở đây do baseline tất định dựng từ evidence, mục đích là
//! kiểm tra định dạng và các bảo đảm của renderer (quote nguyên văn, hộp dẫn không
//! ngoặc kép, budget chỉ cắt prose).
//!
//! Dùng: cargo run --bin beats_preview -- <report.json> [--frames 1,3,36] [--all]

use mk_studio_lib::narration_v2::beats::{self, Beat, FrameBeats, RenderConfig};
use mk_studio_lib::narration_v2::types::{FrameEvidence, FrameResult};
use serde::Deserialize;
use std::path::PathBuf;

#[derive(Deserialize)]
struct Report {
    #[serde(default)]
    input_frames: Vec<String>,
    results: Vec<FrameResult>,
}

fn main() -> anyhow::Result<()> {
    let mut args = std::env::args().skip(1);
    let report_path = PathBuf::from(args.next().unwrap_or_else(|| {
        "test_output/benchmark_150_after_fix_c4cc1fb04a7e4dc9a7b22ebd9cacf644.json".into()
    }));
    let mut selected: Vec<usize> = Vec::new();
    let mut all = false;
    let mut plain = false;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--all" => all = true,
            "--plain" => {
                plain = true;
                all = true;
            }
            "--frames" => {
                if let Some(list) = args.next() {
                    selected = list
                        .split(',')
                        .filter_map(|s| s.trim().parse::<usize>().ok())
                        .collect();
                }
            }
            other => anyhow::bail!("tham số lạ: {other}"),
        }
    }
    if selected.is_empty() {
        selected = vec![1, 3, 20, 36, 42, 44, 45, 47, 51, 108, 124];
    }

    let report: Report = serde_json::from_slice(&std::fs::read(&report_path)?)?;
    let cfg = RenderConfig { max_chars: 180, ..Default::default() };
    let mut out = String::new();
    let mut printed = 0usize;

    for (pos, result) in report.results.iter().enumerate() {
        let frame_no = pos + 1;
        if !all && !selected.contains(&frame_no) {
            continue;
        }
        let image = report
            .input_frames
            .get(pos)
            .cloned()
            .unwrap_or_else(|| format!("frame#{frame_no}"));
        let evidence = FrameEvidence::from(result);
        let fb = baseline_beats(&evidence);
        let rendered = beats::render(&evidence, &fb, &cfg);
        let problems = beats::validate(&evidence, &fb);

        if plain {
            out.push_str(&format!("F{frame_no} ({image}):\n{}\n\n", one_line(&rendered.text)));
            printed += 1;
            continue;
        }

        out.push_str(&format!("\n===== F{frame_no} · {image} =====\n"));
        out.push_str("OCR:\n");
        for (i, item) in evidence.ocr_typed.iter().enumerate() {
            out.push_str(&format!(
                "  [{i}] {}/{} · {}\n",
                item.kind,
                if item.speaker_id.is_empty() { "-" } else { &item.speaker_id },
                one_line(item.preferred_text())
            ));
        }
        out.push_str(&format!(
            "BEATS: {}\n",
            serde_json::to_string(&fb.beats).unwrap_or_default()
        ));
        out.push_str(&format!("RENDER ({} ký tự): {}\n", count_chars(&rendered.text), rendered.text));
        if !rendered.warnings.is_empty() {
            out.push_str(&format!("RENDER WARN: {}\n", rendered.warnings.join(" | ")));
        }
        if !problems.is_empty() {
            out.push_str(&format!("VALIDATE: {}\n", problems.join(" | ")));
        }
        out.push_str(&format!("HIỆN TẠI: {}\n", one_line(&result.narration_text)));
        printed += 1;
    }

    print!("{out}");
    let path = PathBuf::from(if plain {
        "test_output/beats_render_150f.txt"
    } else {
        "test_output/beats_preview.txt"
    });
    std::fs::write(&path, &out)?;
    println!("\nđã ghi {path:?} · {printed} frame");
    Ok(())
}

/// Baseline tất định: prose = visual_event, rồi quote/narration/system theo đúng
/// thứ tự OCR. Đây là sàn chất lượng, không phải bản Writer thật.
fn baseline_beats(ev: &FrameEvidence) -> FrameBeats {
    let mut beats_out = Vec::new();
    if !ev.visual_event.trim().is_empty() {
        beats_out.push(Beat::Prose {
            t: ev.visual_event.trim().to_string(),
        });
    }
    for (i, item) in ev.ocr_typed.iter().enumerate() {
        match item.kind.as_str() {
            "dialogue" | "inner_thought" | "narration" | "system" => {
                beats_out.push(Beat::Quote {
                    i,
                    cue: String::new(),
                })
            }
            _ => {}
        }
    }
    FrameBeats {
        frame_index: ev.frame_index,
        beats: beats_out,
    }
}

fn count_chars(text: &str) -> usize {
    text.chars().filter(|c| !c.is_whitespace()).count()
}

fn one_line(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}
