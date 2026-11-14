//! Chọn ngữ cảnh cho Writer: tên đang xuất hiện trong batch, lọc spoiler theo
//! tên chưa xuất hiện, và dựng canon ưu tiên theo thực thể.

use crate::narration_v2::types::FrameEvidence;
use crate::story_memory::StoryMemorySnapshot;

/// Tên/thực thể đang có mặt trong batch: nhãn người nói, nhân vật nhìn thấy,
/// speaker_id thô trong OCR.
pub fn focus_names(frames: &[FrameEvidence]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut push = |name: &str| {
        let name = name.trim();
        if name.chars().count() >= 2 && !out.iter().any(|existing| existing == name) {
            out.push(name.to_string());
        }
    };
    for frame in frames {
        for note in &frame.speaker_meta {
            push(&note.name);
        }
        for name in &frame.characters_visible {
            push(name);
        }
        for item in &frame.ocr_typed {
            push(&item.speaker_id);
        }
        push(&frame.location);
    }
    out
}

/// Tên thực thể/fact chỉ xuất hiện sau `cursor` — dùng để chặn spoiler.
pub fn unseen_names(snapshot: &StoryMemorySnapshot, cursor: usize) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for entity in &snapshot.entities {
        let name = entity.name.trim();
        if entity.source_frame > cursor && name.chars().count() >= 2 {
            out.push(name.to_string());
        }
    }
    for fact in &snapshot.facts {
        let name = fact.key.trim();
        let looks_name = name.chars().count() >= 2
            && name
                .chars()
                .next()
                .is_some_and(|c| c.is_uppercase());
        if fact.source_frame > cursor && looks_name && !out.iter().any(|n| n == name) {
            out.push(name.to_string());
        }
    }
    out
}

fn contains_name(line: &str, name: &str) -> bool {
    let line_lower = line.to_lowercase();
    let name_lower = name.to_lowercase();
    if name_lower.is_empty() {
        return false;
    }
    line_lower
        .split(|c: char| !c.is_alphanumeric())
        .collect::<Vec<_>>()
        .windows(name_lower.split_whitespace().count().max(1))
        .any(|words| words.join(" ") == name_lower)
}

/// Bỏ từng dòng chứa tên chưa xuất hiện. Trả (text sạch, số dòng bị loại).
pub fn filter_spoilers(text: &str, unseen: &[String]) -> (String, usize) {
    if unseen.is_empty() {
        return (text.to_string(), 0);
    }
    let mut kept: Vec<&str> = Vec::new();
    let mut removed = 0usize;
    for line in text.lines() {
        if unseen.iter().any(|name| contains_name(line, name)) {
            removed += 1;
            continue;
        }
        kept.push(line);
    }
    (kept.join("\n"), removed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::{OcrItem, SpeakerNote};
    use crate::story_memory::{MemoryFact, StoryEntity};

    fn entity(name: &str, frame: usize) -> StoryEntity {
        StoryEntity {
            name: name.to_string(),
            source_frame: frame,
            ..Default::default()
        }
    }

    #[test]
    fn unseen_names_only_include_later_entities() {
        let snapshot = StoryMemorySnapshot {
            entities: vec![entity("Cố Trường Ca", 2), entity("Nguyệt Vương", 90)],
            ..Default::default()
        };
        assert_eq!(unseen_names(&snapshot, 50), vec!["Nguyệt Vương".to_string()]);
    }

    #[test]
    fn filter_spoilers_drops_lines_with_unseen_names() {
        let text = "GIỌNG VĂN: truyện tiên hiệp\nLORE: Nguyệt Vương cai quản Nam Vực\nTÓM TẮT: một kiếm khách.";
        let (out, removed) = filter_spoilers(text, &["Nguyệt Vương".to_string()]);
        assert_eq!(removed, 1);
        assert!(!out.contains("Nguyệt Vương"));
        assert!(out.contains("một kiếm khách"));
    }

    #[test]
    fn fact_key_after_cursor_is_treated_as_spoiler_name() {
        let snapshot = StoryMemorySnapshot {
            facts: vec![MemoryFact {
                key: "Hỗn Độn Thiên Hà".to_string(),
                source_frame: 120,
                status: "confirmed".to_string(),
                ..Default::default()
            }],
            ..Default::default()
        };
        assert_eq!(unseen_names(&snapshot, 100), vec!["Hỗn Độn Thiên Hà".to_string()]);
    }

    #[test]
    fn focus_names_collect_speakers_and_visible_characters() {
        let mut frame = FrameEvidence { frame_index: 7, ..Default::default() };
        frame.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Kim Nguyên".to_string(),
            status: "confirmed".to_string(),
            ..Default::default()
        }];
        frame.characters_visible = vec!["Cố Trường Ca".to_string()];
        frame.ocr_typed = vec![OcrItem {
            speaker_id: "Nguyệt Vương".to_string(),
            ..Default::default()
        }];
        let names = focus_names(&[frame]);
        assert!(names.contains(&"Kim Nguyên".to_string()));
        assert!(names.contains(&"Cố Trường Ca".to_string()));
        assert!(names.contains(&"Nguyệt Vương".to_string()));
    }
}
