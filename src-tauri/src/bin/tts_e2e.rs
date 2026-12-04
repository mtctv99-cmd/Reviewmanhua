//! E2E TTS: đọc text narration (kết quả sheet bench) → tổng hợp audio từng
//! frame → đo thời lượng, tốc độ đọc (ký tự/giây), phát hiện overflow so với
//! thời lượng frame và phát hiện file câm. Kết quả: JSON + bảng txt.

use anyhow::Result;
use mk_studio_lib::models::GlobalSettings;
use mk_studio_lib::tts::TtsService;
use serde_json::json;
use std::collections::HashMap;
use std::path::PathBuf;

const DEFAULT_PROJECT: &str =
    r"G:\My Drive\1.Manhua\14.Vạn Cổ Tối Cường Tông\pro\Vạn Cổ Tối Cường Tông.mk";
const BENCH_JSON: &str = "test_output/sheet_bench.json";

fn mean_volume_db(stderr: &str) -> Option<f32> {
    let (_, value) = stderr.split_once("mean_volume:")?;
    value.split_whitespace().next()?.parse().ok()
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .to_path_buf()
}

#[tokio::main]
async fn main() -> Result<()> {
    let repo = repo_root();
    let project_path = PathBuf::from(DEFAULT_PROJECT);
    let bench: serde_json::Value =
        serde_json::from_slice(&std::fs::read(repo.join(BENCH_JSON))?)?;
    let settings: GlobalSettings = serde_json::from_slice(&std::fs::read(
        PathBuf::from(std::env::var("APPDATA").unwrap()).join("mk-studio-v2/settings.json"),
    )?)?;

    let project: serde_json::Value = serde_json::from_slice(&std::fs::read(&project_path)?)?;
    let mut durations: HashMap<usize, f32> = HashMap::new();
    let mut order = 0usize;
    for ch in project["chapters"].as_array().unwrap_or(&vec![]) {
        for s in ch["scenes"].as_array().unwrap_or(&vec![]) {
            let d = s["duration_sec"].as_f64().unwrap_or(3.0) as f32;
            durations.insert(order, d);
            order += 1;
        }
    }

    let out_dir = repo.join("test_output/tts_e2e");
    std::fs::create_dir_all(&out_dir)?;

    let tts = TtsService::new();
    let ffprobe = &settings.system.hardware.ffprobe_bin;
    let ffmpeg = &settings.system.hardware.ffmpeg_bin;

    let mut rows: Vec<serde_json::Value> = Vec::new();
    let mut overflow = Vec::new();
    let mut silent = Vec::new();
    let mut cps_all: Vec<f32> = Vec::new();
    let mut tts_ms_total = 0u64;
    let mut audio_sec_total = 0f32;

    for f in bench["frames"]["sheet"].as_array().unwrap_or(&vec![]) {
        let idx = f["frame_index"].as_u64().unwrap_or(0) as usize;
        let text = f["text"].as_str().unwrap_or("");
        if text.trim().is_empty() {
            continue;
        }
        let path = out_dir.join(format!("F{}.mp3", idx));
        let started = std::time::Instant::now();
        let synth = tts.synthesize(text, &path, &settings, true).await;
        tts_ms_total += started.elapsed().as_millis() as u64;
        if let Err(e) = synth {
            rows.push(json!({ "frame_index": idx, "error": format!("{e:#}") }));
            continue;
        }
        let dur = tts
            .get_audio_duration(ffprobe, &path)
            .await
            .unwrap_or(0.0);
        // volumedetect: file câm thì mean_volume rất thấp
        let vol = {
            let out = std::process::Command::new(ffmpeg)
                .args(["-hide_banner", "-i"])
                .arg(&path)
                .args(["-af", "volumedetect", "-f", "null", "-"])
                .output();
            match out {
                Ok(o) if o.status.success() => mean_volume_db(&String::from_utf8_lossy(&o.stderr)),
                _ => None,
            }
        };
        let scene_dur = durations.get(&idx).copied().unwrap_or(3.0);
        let chars: usize = text
            .chars()
            .filter(|c| !c.is_whitespace() && *c != '"')
            .count();
        let cps = if dur > 0.05 { chars as f32 / dur } else { 0.0 };
        cps_all.push(cps);
        audio_sec_total += dur;
        let status = if dur < 0.3 || vol.is_some_and(|db| db <= -60.0) {
            silent.push(idx);
            "SILENT"
        } else if dur > scene_dur * 1.05 {
            overflow.push((idx, dur, scene_dur));
            "overflow"
        } else {
            "ok"
        };
        rows.push(json!({
            "frame_index": idx,
            "audio_sec": (dur * 100.0).round() / 100.0,
            "scene_sec": scene_dur,
            "chars": chars,
            "chars_per_sec": (cps * 10.0).round() / 10.0,
            "mean_volume_db": vol,
            "tts_ms": started.elapsed().as_millis() as u64,
            "status": status,
        }));
    }

    let n = rows.len();
    let cps_avg = if cps_all.is_empty() {
        0.0
    } else {
        cps_all.iter().sum::<f32>() / cps_all.len() as f32
    };
    println!(
        "TTS E2E: {} frame | tổng audio {:.1}s | TTS {}s | cps trung bình {:.1} | overflow {} | câm {}",
        n,
        audio_sec_total,
        tts_ms_total / 1000,
        cps_avg,
        overflow.len(),
        silent.len()
    );
    for (idx, dur, scene) in overflow.iter().take(10) {
        println!(
            "  overflow F{}: audio {:.1}s > frame {:.1}s (+{:.1}s)",
            idx,
            dur,
            scene,
            dur - scene
        );
    }

    let report = json!({
        "voice": settings.render_profile.tts.voice_id,
        "frames": rows,
        "summary": {
            "cps_avg": (cps_avg * 10.0).round() / 10.0,
            "audio_sec_total": (audio_sec_total * 10.0).round() / 10.0,
            "tts_sec_total": tts_ms_total as f64 / 1000.0,
            "overflow_count": overflow.len(),
            "silent_count": silent.len(),
        }
    });
    std::fs::write(
        repo.join("test_output/tts_e2e_report.json"),
        serde_json::to_string_pretty(&report)?,
    )?;
    let mut txt = String::new();
    for r in &rows {
        txt.push_str(&format!(
            "F{:<4} {:>6.2}s / frame {:>5.2}s | cps {:>5.1} | {:>6} dB | {}\n",
            r["frame_index"].as_u64().unwrap_or(0),
            r["audio_sec"].as_f64().unwrap_or(0.0),
            r["scene_sec"].as_f64().unwrap_or(0.0),
            r["chars_per_sec"].as_f64().unwrap_or(0.0),
            r["mean_volume_db"].as_f64().unwrap_or(0.0),
            r["status"].as_str().unwrap_or("?"),
        ));
    }
    std::fs::write(repo.join("test_output/tts_e2e_report.txt"), txt)?;
    println!(
        "audio: {} | report: test_output/tts_e2e_report.json(.txt)",
        out_dir.display()
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::mean_volume_db;

    #[test]
    fn reads_ffmpeg_volume_and_preserves_silence() {
        assert_eq!(mean_volume_db("[Parsed_volumedetect_0 @ 123] mean_volume: -18.5 dB\n"), Some(-18.5));
        assert_eq!(mean_volume_db("mean_volume: -inf dB\n"), Some(f32::NEG_INFINITY));
        assert_eq!(mean_volume_db("Error opening input"), None);
    }
}
