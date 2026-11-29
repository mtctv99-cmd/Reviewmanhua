//! Reviewer pass cho luồng beat: model chỉ được sửa prose ngắn và cue dẫn thoại.
//! Chữ trong thoại là bất biến — reviewer không bao giờ nhìn thấy nội dung quote,
//! nên mọi thao tác lên quote (trừ `cue`) đều bị từ chối.

use serde::Deserialize;
use serde_json::Value;

use crate::narration_v2::beats::{Beat, FrameBeats};
use crate::narration_v2::beats_writer::speaker_label;
use crate::narration_v2::context_pack::cap_text;
use crate::narration_v2::json_parse::parse_json_object;
use crate::narration_v2::types::FrameEvidence;

/// Prose reviewer viết lại không được dài hơn ngưỡng này.
pub const MAX_PROSE_CHARS: usize = 45;
const VISUAL_EVENT_CAP: usize = 300;

pub const SYSTEM_PROMPT: &str = r#"Bạn là biên tập viên lời kể video truyện tranh. Bạn chỉ được sửa prose ngắn và cue dẫn thoại.
- Bạn KHÔNG được sửa chữ trong thoại: quote lấy nguyên văn từ evidence và bạn không nhìn thấy nội dung của nó. Không xoá, không đổi thứ tự, không thay index quote.
- Mục tiêu: mạch liền với các frame trước, không lặp ý, không mô tả ngoại hình (màu tóc/da/trang phục), không bịa hành động không có trong ảnh, mỗi prose là câu hoàn chỉnh.
- Không lặp cùng một chủ thể ở hai beat liền nhau ("Cố Trường Ca… Cố Trường Ca…"): câu sau dùng đại từ hoặc lược chủ ngữ. Cue chỉ giữ khi có chủ thể rõ; không đặt trạng từ làm chủ thể ("hốt hoảng hô:").
- Cue chỉ để đánh dấu ĐỔI người nói: cùng một người nói tiếp thì "cue":""; đổi người mới cần cue, và chọn từ tự nhiên (hỏi/đáp/khẽ nói/trầm giọng/hô), không lặp cùng một động từ dẫn quá 1 lần trong 3 frame. Không bỏ prose tả cảnh/hành động chỉ để tránh lặp tên.
- Chỉ sửa khi thật cần. Frame ổn thì bỏ trống hoặc không trả frame đó.
- Output JSON thuần: {"frames":[{"frame_index":N,"replace":[{"beat":i,"t":"..."}],"drop":[i],"insert":[{"after":i,"t":"..."}],"cue":[{"beat":i,"cue":"..."}]}]}
- `beat`/`after` là vị trí beat trong mảng Beats của frame đó (bắt đầu từ 0). `insert` chèn prose ngay sau beat `after`.
- Prose mới: ≤ 45 ký tự, không dấu ngoặc kép, không chữ số, không "cận cảnh/khung hình/góc máy". Cách gọi: tên khi đã xác nhận → vai chung hợp ngữ cảnh (thanh niên/cô gái/ông lão/bà lão/người đàn ông/kẻ lạ) → đại từ (hắn/nàng/ông ta/cô ta/y) hoặc lược chủ ngữ. Cấm mô tả ngoại hình/trang phục để phân biệt (tóc/áo/váy/màu), cấm "gã/kẻ đó/tên đó/người đó".
- Cue mới: 1–3 từ, mở đầu bằng nói/hỏi/đáp/lên tiếng/quát/hô/gọi/thầm nghĩ/cười/khẽ nói/trầm giọng; không tên riêng, không ngoại hình, không ngoặc kép, KHÔNG chép nội dung thoại vào cue.
- Tổng ký tự mỗi frame (không tính khoảng trắng) phải ≤ {max_chars}."#;

pub fn system_prompt(max_chars: usize) -> String {
    SYSTEM_PROMPT.replace("{max_chars}", &max_chars.to_string())
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct ReplaceProse {
    #[serde(default)]
    pub beat: usize,
    #[serde(default)]
    pub t: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct InsertProse {
    #[serde(default)]
    pub after: usize,
    #[serde(default)]
    pub t: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct CueFix {
    #[serde(default)]
    pub beat: usize,
    #[serde(default)]
    pub cue: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct PatchOp {
    #[serde(default)]
    pub frame_index: usize,
    #[serde(default)]
    pub replace: Vec<ReplaceProse>,
    #[serde(default)]
    pub drop: Vec<usize>,
    #[serde(default)]
    pub insert: Vec<InsertProse>,
    #[serde(default)]
    pub cue: Vec<CueFix>,
}

fn or_dash(text: &str) -> &str {
    let t = text.trim();
    if t.is_empty() {
        "—"
    } else {
        t
    }
}

/// Prompt review cho một batch. Nội dung thoại chỉ hiện index/kind/nhãn người nói,
/// reviewer phải đọc `Lời kể hiện tại` để đánh giá.
pub fn build_user_prompt(frames: &[FrameEvidence], beats: &[FrameBeats], rendered: &[String]) -> String {
    let mut out = String::new();
    out.push_str(
        "Đánh giá lời kể của từng frame bên dưới. Nội dung thoại KHÔNG hiển thị (cố ý: nó lấy nguyên văn \
         từ evidence và không thể sửa). Chỉ đánh giá prose và cue dựa trên \"Lời kể hiện tại\".\n",
    );
    for (pos, frame) in frames.iter().enumerate() {
        out.push_str(&format!(
            "\n### FRAME {}\nHành động (evidence): {}\n",
            frame.frame_index,
            or_dash(&cap_text(&frame.visual_event, VISUAL_EVENT_CAP))
        ));
        out.push_str("OCR:\n");
        if frame.ocr_typed.is_empty() {
            out.push_str(" (không có)\n");
        }
        for (i, item) in frame.ocr_typed.iter().enumerate() {
            let speaker = speaker_label(item, i, &frame.speaker_meta)
                .map(|label| format!("người nói: {label}"))
                .unwrap_or_else(|| "—".to_string());
            let ocr_text = item.preferred_text().trim();
            let form = match ocr_text.chars().last() {
                Some('?') => "hỏi",
                Some('!') => "cảm thán",
                _ => "thường",
            };
            out.push_str(&format!(
                " [{}] {} | {} | len={} | form={} | emotion={}\n",
                i,
                item.kind,
                speaker,
                ocr_text.chars().count(),
                form,
                frame.emotion.trim()
            ));
        }
        let text = rendered
            .get(pos)
            .map(|t| t.as_str())
            .filter(|t| !t.trim().is_empty())
            .unwrap_or("(không có)");
        out.push_str(&format!("Lời kể hiện tại: {text}\n"));
        let fb = beats
            .iter()
            .find(|fb| fb.frame_index == frame.frame_index)
            .map(|fb| serde_json::to_string(&fb.beats).unwrap_or_else(|_| "[]".to_string()))
            .unwrap_or_else(|| "[]".to_string());
        out.push_str(&format!("Beats: {fb}\n"));
    }
    out
}

/// Nhận `{"frames":[…]}` hoặc `[…]`; frame hỏng/no-op bị bỏ, không làm fail cả batch.
pub fn parse_response(text: &str) -> Vec<PatchOp> {
    let Some(value) = parse_json_object(text) else {
        return Vec::new();
    };
    let items = match &value {
        Value::Object(_) => value
            .get("frames")
            .and_then(|f| f.as_array())
            .cloned()
            .unwrap_or_default(),
        Value::Array(items) => items.clone(),
        _ => Vec::new(),
    };
    items
        .into_iter()
        .filter_map(|item| serde_json::from_value::<PatchOp>(item).ok())
        .filter(|op| {
            !op.replace.is_empty() || !op.drop.is_empty() || !op.insert.is_empty() || !op.cue.is_empty()
        })
        .collect()
}

/// Chuẩn hoá + kiểm prose reviewer: bỏ ngoặc kép, quá dài, rỗng.
fn accept_prose(raw: &str, limit: usize, ctx: &str, warnings: &mut Vec<String>) -> Option<String> {
    let text = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    if text.is_empty() {
        warnings.push(format!("{ctx}: prose rỗng, bỏ"));
        return None;
    }
    if text.contains('"') {
        warnings.push(format!("{ctx}: prose chứa dấu ngoặc kép, bỏ"));
        return None;
    }
    let len = text.chars().count();
    if len > limit {
        warnings.push(format!("{ctx}: prose {len} ký tự > {limit}, bỏ"));
        return None;
    }
    Some(text)
}

#[derive(Default)]
struct Slot {
    prose: Option<String>,
    dropped: bool,
    cue: Option<String>,
}

/// Áp patch lên `fb`. Index = vị trí trong `fb.beats`. Chỉ sửa prose và cue của quote;
/// không bao giờ xoá hay đổi thứ tự quote. Trả về `(beats mới, cảnh báo)`.
pub fn apply_patches(fb: &FrameBeats, op: &PatchOp, max_prose_chars: usize) -> (FrameBeats, Vec<String>) {
    let limit = if max_prose_chars == 0 {
        MAX_PROSE_CHARS
    } else {
        max_prose_chars.min(MAX_PROSE_CHARS)
    };
    let len = fb.beats.len();
    let mut warnings = Vec::new();
    let mut slots: Vec<Slot> = (0..len).map(|_| Slot::default()).collect();

    for r in &op.replace {
        if r.beat >= len {
            warnings.push(format!("replace: beat {} ngoài phạm vi (0..{len})", r.beat));
            continue;
        }
        if matches!(fb.beats[r.beat], Beat::Quote { .. }) {
            warnings.push(format!(
                "replace: beat {} là thoại, từ chối sửa chữ (chỉ sửa được cue)",
                r.beat
            ));
            continue;
        }
        let ctx = format!("replace beat {}", r.beat);
        if let Some(t) = accept_prose(&r.t, limit, &ctx, &mut warnings) {
            slots[r.beat].prose = Some(t);
        }
    }

    for &idx in &op.drop {
        if idx >= len {
            warnings.push(format!("drop: beat {idx} ngoài phạm vi (0..{len})"));
            continue;
        }
        if matches!(fb.beats[idx], Beat::Quote { .. }) {
            warnings.push(format!("drop: beat {idx} là thoại, từ chối xoá"));
            continue;
        }
        slots[idx].dropped = true;
    }

    for c in &op.cue {
        if c.beat >= len {
            warnings.push(format!("cue: beat {} ngoài phạm vi (0..{len})", c.beat));
            continue;
        }
        if matches!(fb.beats[c.beat], Beat::Prose { .. }) {
            warnings.push(format!("cue: beat {} là prose, bỏ", c.beat));
            continue;
        }
        let cue = c
            .cue
            .trim()
            .trim_end_matches([':', ',', '.'])
            .trim()
            .to_string();
        if cue.chars().count() > 40 || cue.split_whitespace().count() > 5 {
            warnings.push(format!("cue: beat {} quá dài (có thể chép thoại), bỏ", c.beat));
            continue;
        }
        if cue.contains('"') || cue.contains(['.', '?', '!']) {
            warnings.push(format!("cue: beat {} chứa ngoặc kép/dấu câu câu thoại, bỏ", c.beat));
            continue;
        }
        slots[c.beat].cue = Some(cue);
    }

    let mut inserts: Vec<Vec<String>> = vec![Vec::new(); len];
    for ins in &op.insert {
        if ins.after >= len {
            warnings.push(format!("insert: after {} ngoài phạm vi (0..{len})", ins.after));
            continue;
        }
        let ctx = format!("insert after {}", ins.after);
        if let Some(t) = accept_prose(&ins.t, limit, &ctx, &mut warnings) {
            inserts[ins.after].push(t);
        }
    }

    let mut beats_out = Vec::with_capacity(len + inserts.iter().map(Vec::len).sum::<usize>());
    for (i, beat) in fb.beats.iter().enumerate() {
        if !slots[i].dropped {
            beats_out.push(match beat {
                Beat::Prose { t } => Beat::Prose {
                    t: slots[i].prose.clone().unwrap_or_else(|| t.clone()),
                },
                Beat::Quote { i: qi, cue } => Beat::Quote {
                    i: *qi,
                    cue: slots[i].cue.clone().unwrap_or_else(|| cue.clone()),
                },
            });
        }
        for t in &inserts[i] {
            beats_out.push(Beat::Prose { t: t.clone() });
        }
    }

    (
        FrameBeats {
            frame_index: fb.frame_index,
            beats: beats_out,
        },
        warnings,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::{OcrItem, SpeakerNote};

    fn prose(t: &str) -> Beat {
        Beat::Prose { t: t.to_string() }
    }

    fn quote(i: usize, cue: &str) -> Beat {
        Beat::Quote {
            i,
            cue: cue.to_string(),
        }
    }

    fn fb(beats: Vec<Beat>) -> FrameBeats {
        FrameBeats {
            frame_index: 0,
            beats,
        }
    }

    #[test]
    fn parse_response_reads_wrapped_and_bare_and_skips_empty() {
        let wrapped = r#"{"frames":[
            {"frame_index":3,"replace":[{"beat":0,"t":"Mưa tạnh."}],"drop":[2],"insert":[{"after":1,"t":"Gió nổi."}],"cue":[{"beat":1,"cue":"hỏi"}]},
            {"frame_index":4,"replace":[],"drop":[],"insert":[],"cue":[]},
            {"foo":1}
        ]}"#;
        let ops = parse_response(wrapped);
        assert_eq!(ops.len(), 1, "frame no-op/hỏng phải bị bỏ: {ops:?}");
        assert_eq!(ops[0].frame_index, 3);
        assert_eq!(ops[0].replace.len(), 1);
        assert_eq!(ops[0].drop, vec![2]);
        assert_eq!(ops[0].insert[0].after, 1);

        let bare = r#"[{"frame_index":7,"cue":[{"beat":0,"cue":"nói"}]}]"#;
        let ops = parse_response(bare);
        assert_eq!(ops.len(), 1);
        assert_eq!(ops[0].cue[0].cue, "nói");
        assert!(parse_response("không phải json").is_empty());
    }

    #[test]
    fn rejects_cue_that_copies_dialogue_text() {
        let fb = FrameBeats {
            frame_index: 1,
            beats: vec![Beat::Quote { i: 0, cue: "nói".to_string() }],
        };
        let op = PatchOp {
            frame_index: 1,
            cue: vec![CueFix {
                beat: 0,
                cue: "Đại nhân, bây giờ chạy mau đi".to_string(),
            }],
            ..Default::default()
        };
        let (out, warnings) = apply_patches(&fb, &op, MAX_PROSE_CHARS);
        assert_eq!(out.beats, fb.beats);
        assert!(warnings.iter().any(|w| w.contains("quá dài") || w.contains("chứa")));
    }

    #[test]
    fn applies_replace_drop_insert_and_cue() {
        let frame = fb(vec![prose("Mưa rơi."), quote(0, ""), prose("Gió thổi.")]);
        let op = PatchOp {
            frame_index: 0,
            replace: vec![ReplaceProse {
                beat: 0,
                t: "Mưa đã tạnh.".into(),
            }],
            drop: vec![2],
            insert: vec![InsertProse {
                after: 1,
                t: "Gió nổi lên.".into(),
            }],
            cue: vec![CueFix {
                beat: 1,
                cue: " hỏi ".into(),
            }],
        };
        let (out, warnings) = apply_patches(&frame, &op, 45);
        assert_eq!(
            out.beats,
            vec![
                prose("Mưa đã tạnh."),
                quote(0, "hỏi"),
                prose("Gió nổi lên."),
            ]
        );
        assert!(warnings.is_empty(), "{warnings:?}");
    }

    #[test]
    fn refuses_dropping_quote_beat() {
        let frame = fb(vec![prose("Mưa."), quote(1, "")]);
        let op = PatchOp {
            drop: vec![1],
            ..Default::default()
        };
        let (out, warnings) = apply_patches(&frame, &op, 45);
        assert_eq!(out.beats, frame.beats, "quote không được xoá");
        assert!(warnings.iter().any(|w| w.contains("từ chối xoá")), "{warnings:?}");
    }

    #[test]
    fn refuses_replacing_quote_text() {
        let frame = fb(vec![quote(0, "")]);
        let op = PatchOp {
            replace: vec![ReplaceProse {
                beat: 0,
                t: "Chữ khác.".into(),
            }],
            ..Default::default()
        };
        let (out, warnings) = apply_patches(&frame, &op, 45);
        assert_eq!(out.beats, frame.beats);
        assert!(warnings.iter().any(|w| w.contains("là thoại")), "{warnings:?}");
    }

    #[test]
    fn refuses_prose_with_quote_char() {
        let frame = fb(vec![prose("Mưa.")]);
        let op = PatchOp {
            replace: vec![ReplaceProse {
                beat: 0,
                t: "Hắn \"hét\" lớn".into(),
            }],
            insert: vec![InsertProse {
                after: 0,
                t: "Ai \"đó\" đến.".into(),
            }],
            ..Default::default()
        };
        let (out, warnings) = apply_patches(&frame, &op, 45);
        assert_eq!(out.beats, frame.beats);
        assert_eq!(
            warnings.iter().filter(|w| w.contains("ngoặc kép")).count(),
            2,
            "{warnings:?}"
        );
    }

    #[test]
    fn refuses_prose_longer_than_limit() {
        let frame = fb(vec![prose("Mưa.")]);
        let long = "Một câu rất dài về chiến trường đầy khói lửa và tiếng gào thét vang vọng";
        assert!(long.chars().count() > 45);
        let op = PatchOp {
            replace: vec![ReplaceProse {
                beat: 0,
                t: long.into(),
            }],
            ..Default::default()
        };
        let (out, warnings) = apply_patches(&frame, &op, 45);
        assert_eq!(out.beats, frame.beats);
        assert!(warnings.iter().any(|w| w.contains("> 45")), "{warnings:?}");

        // max_prose_chars nhỏ hơn 45 vẫn siết đúng ngưỡng đó.
        let op = PatchOp {
            replace: vec![ReplaceProse {
                beat: 0,
                t: "Mưa đã tạnh.".into(),
            }],
            ..Default::default()
        };
        let (out, warnings) = apply_patches(&frame, &op, 5);
        assert_eq!(out.beats, frame.beats);
        assert!(warnings.iter().any(|w| w.contains("> 5")), "{warnings:?}");
    }

    #[test]
    fn unknown_beat_index_warns_and_skips() {
        let frame = fb(vec![prose("Mưa.")]);
        let op = PatchOp {
            replace: vec![ReplaceProse {
                beat: 9,
                t: "Gió.".into(),
            }],
            drop: vec![7],
            insert: vec![InsertProse {
                after: 5,
                t: "Tuyết.".into(),
            }],
            cue: vec![CueFix {
                beat: 8,
                cue: "hỏi".into(),
            }],
            frame_index: 0,
        };
        let (out, warnings) = apply_patches(&frame, &op, 45);
        assert_eq!(out.beats, frame.beats);
        assert_eq!(warnings.len(), 4, "{warnings:?}");
        assert!(warnings.iter().all(|w| w.contains("ngoài phạm vi")));
    }

    #[test]
    fn prompt_hides_dialogue_text_and_shows_rendered() {
        let ev = FrameEvidence {
            frame_index: 9,
            visual_event: "Hai người đối mặt trong mưa".to_string(),
            ocr_typed: vec![OcrItem {
                text: "Ngươi đứng lại!".to_string(),
                kind: "dialogue".to_string(),
                ..Default::default()
            }],
            speaker_meta: vec![SpeakerNote {
                index: 0,
                name: "Quân".to_string(),
                status: "confirmed".to_string(),
                ..Default::default()
            }],
            ..Default::default()
        };
        let beats = vec![FrameBeats {
            frame_index: 9,
            beats: vec![prose("Mưa nặng hạt."), quote(0, "nói")],
        }];
        let prompt = build_user_prompt(&[ev], &beats, &["Mưa nặng hạt. Quân nói: \"…\"".to_string()]);
        assert!(prompt.contains("### FRAME 9"));
        assert!(prompt.contains("Hành động (evidence): Hai người đối mặt trong mưa"));
        assert!(prompt.contains(" [0] dialogue | người nói: Quân [XÁC NHẬN]"));
        assert!(!prompt.contains("Ngươi đứng lại!"), "không được lộ nội dung thoại");
        assert!(prompt.contains("Lời kể hiện tại: Mưa nặng hạt."));
        assert!(prompt.contains(r#"Beats: [{"k":"p","t":"Mưa nặng hạt."},{"k":"q","i":0,"cue":"nói"}]"#));
    }

    #[test]
    fn system_prompt_carries_budget() {
        assert!(system_prompt(1234).contains("≤ 1234"));
    }
}
