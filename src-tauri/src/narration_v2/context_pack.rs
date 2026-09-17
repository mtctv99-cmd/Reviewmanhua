use crate::models::CharacterMemory;

/// Format đầy đủ thông tin nhân vật từ CharacterMemory: nhận dạng thị giác cho Vision + xưng hô cho Narrator.
pub fn format_character_bible(chars: &[CharacterMemory]) -> String {
    if chars.is_empty() {
        return "(Chưa có Character Bible cho bộ truyện này. LƯU Ý: Với truyện manhua/tu tiên có nhân vật chính là nam, TUYỆT ĐỐI CẤM gọi nam chính tóc dài là 'nàng'!).".to_string();
    }

    let mut lines = Vec::new();
    for c in chars {
        let r_lower = c.role.to_lowercase();
        let is_main = r_lower.contains("main")
            || r_lower.contains("chính")
            || r_lower.contains("protagonist");
        let tag = if is_main { " [NHÂN VẬT CHÍNH / MAIN]" } else { "" };
        let mut entry = format!("- Nhân vật: {}{}", c.name, tag);
        if !c.aliases.is_empty() {
            entry.push_str(&format!(" (Biệt danh/Tên khác: {})", c.aliases.join(", ")));
        }
        if !c.role.trim().is_empty() {
            entry.push_str(&format!(" | Vai trò: {}", c.role.trim()));
        }
        let g = c.gender.trim().to_lowercase();
        if !g.is_empty() && g != "unknown" {
            if g.contains("nam") || g == "male" {
                entry.push_str(" | Giới tính: NAM (Đại từ: hắn, chàng, tiểu tử, thanh niên — TUYỆT ĐỐI CẤM gọi là 'nàng')");
            } else if g.contains("nữ") || g == "female" {
                entry.push_str(" | Giới tính: NỮ (Đại từ: nàng, tiểu thư, tỷ tỷ, muội muội — TUYỆT ĐỐI CẤM gọi là 'hắn/gã')");
            } else {
                entry.push_str(&format!(" | Giới tính: {}", c.gender.trim()));
            }
        }
        if !c.appearance.trim().is_empty() {
            entry.push_str(&format!("\n  * ĐẶC ĐIỂM NHẬN DẠNG (soi ảnh): {}", c.appearance.trim()));
        }
        if !c.speech_style.trim().is_empty() {
            entry.push_str(&format!("\n  * CÁCH XƯNG HÔ/NÓI NĂNG: {}", c.speech_style.trim()));
        }
        if !c.description.trim().is_empty() {
            entry.push_str(&format!("\n  * Mô tả khác: {}", c.description.trim()));
        }
        lines.push(entry);
    }
    lines.join("\n\n")
}

/// Gói bối cảnh KHÓA THEO story_id — mọi call AI chỉ được nạp đúng bộ truyện hiện tại.
#[derive(Debug, Clone, Default)]
pub struct ContextPack {
    pub story_id: String,
    pub chapter_index: usize,
    pub story_summary: String,
    pub bible_digest: String,
    /// Giọng văn tổng thể của bộ truyện (DB stories.tone).
    pub tone: String,
    /// Hướng dẫn phong cách kể (DB stories.style_guide).
    pub style_guide: String,
    /// Ghi chú thế giới quan (Brain world_notes).
    pub world_notes: String,
    /// Lore bổ sung (DB lore_docs, đã cap theo priority).
    pub lore_digest: String,
    pub summary_text: String,
    pub recent_narrations: Vec<String>,
    pub vision_history: Vec<String>,
    /// 3 từ đầu của các câu kể gần nhất — narrator cấm dùng lại.
    pub banned_openings: Vec<String>,
    pub max_script_chars: usize,
}

/// Đầu vào ngữ cảnh cấp story cho engine — gộp Brain (runtime) + DB (tone/style/lore).
/// Caller (jobs.rs) nạp một lần rồi engine dùng cho mọi batch.
#[derive(Debug, Clone, Default)]
pub struct StoryPromptContext {
    pub story_summary: String,
    pub bible_digest: String,
    pub tone: String,
    pub style_guide: String,
    pub world_notes: String,
    pub lore_digest: String,
}

/// Cắt giữ tối đa `max` ký tự (theo char), tránh cắt giữa char boundary.
pub fn cap_text(s: &str, max: usize) -> String {
    let s = s.trim();
    if s.is_empty() || s.chars().count() <= max {
        return s.to_string();
    }
    let cut = s
        .char_indices()
        .map(|(i, _)| i)
        .filter(|&i| s[i..].chars().count() <= max)
        .next()
        .unwrap_or(s.len());
    s[..cut].trim().to_string()
}

impl ContextPack {
    pub fn render_story_summary(&self) -> String {
        self.story_summary.trim().to_string()
    }

    pub fn render_bible(&self) -> String {
        if self.bible_digest.trim().is_empty() {
            "(Chưa có Character Bible cho bộ truyện này.)".to_string()
        } else {
            self.bible_digest.trim().to_string()
        }
    }

    /// N câu kể cuối (mặc định 2) để narrator nối mạch.
    pub fn render_recent_narrations(&self, n: usize) -> String {
        let tail: Vec<String> = self
            .recent_narrations
            .iter()
            .rev()
            .take(n)
            .filter(|s| !s.trim().is_empty())
            .rev()
            .map(|s| format!("\"{s}\""))
            .collect();
        tail.join("\n")
    }

    pub fn render_summary(&self) -> String {
        self.summary_text.trim().to_string()
    }

    /// Cắt giữ phần đuôi `max` ký tự của summary.
    pub fn render_summary_tail(&self, max: usize) -> String {
        let summary = self.render_summary();
        if summary.len() <= max {
            summary
        } else {
            let start = summary.len() - max;
            // Tránh cắt giữa char boundary
            let start = summary
                .char_indices()
                .map(|(i, _)| i)
                .filter(|&i| i >= start)
                .next()
                .unwrap_or(start);
            summary[start..].to_string()
        }
    }

    pub fn render_vision_history(&self, n: usize) -> String {
        let start = self.vision_history.len().saturating_sub(n);
        self.vision_history[start..].join("\n")
    }

    /// Giọng văn + phong cách kể (DB stories.tone/style_guide) — neo giọng narrator.
    pub fn render_tone_style(&self) -> String {
        let tone = self.tone.trim();
        let style = self.style_guide.trim();
        match (tone.is_empty(), style.is_empty()) {
            (true, true) => String::new(),
            (false, true) => format!("Giọng văn: {tone}"),
            (true, false) => format!("Phong cách kể: {style}"),
            (false, false) => format!("Giọng văn: {tone}\nPhong cách kể: {style}"),
        }
    }

    pub fn render_world_notes(&self) -> String {
        self.world_notes.trim().to_string()
    }

    pub fn render_lore(&self) -> String {
        self.lore_digest.trim().to_string()
    }
}

/// Trích mở đầu 3 từ của một câu kể — làm banned opening.
pub fn extract_banned_opening(narration: &str) -> String {
    narration
        .split_whitespace()
        .take(3)
        .collect::<Vec<_>>()
        .join(" ")
}

/// Nối event mới vào rolling summary rồi compact: vượt budget thì bỏ dòng cũ nhất.
pub fn compact_rolling_summary(summary: &str, new_events: &[String], max_chars: usize) -> String {
    let mut combined = summary.to_string();
    for event in new_events {
        if !combined.is_empty() {
            combined.push('\n');
        }
        combined.push_str(event);
    }

    if combined.chars().count() <= max_chars {
        return combined;
    }

    // Giữ các dòng MỚI NHẤT vừa đủ budget
    let mut kept: Vec<&str> = Vec::new();
    let mut total = 0usize;
    for line in combined.lines().rev() {
        let cost = line.chars().count() + 1; // +1 cho '\n'
        if total + cost > max_chars {
            break;
        }
        total += cost;
        kept.push(line);
    }
    kept.reverse();
    kept.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_compact_keeps_newest_lines() {
        let events: Vec<String> = (0..10).map(|i| format!("dong {i} {}", "x".repeat(30))).collect();
        let out = compact_rolling_summary("", &events, 200);
        // Giữ các dòng MỚI NHẤT, bỏ dòng cũ nhất
        assert!(out.contains("dong 9"));
        assert!(!out.contains("dong 0 "));
        assert!(!out.starts_with("dong 0"));
    }

    #[test]
    fn test_extract_banned_opening() {
        assert_eq!(extract_banned_opening("Ngón tay khẽ co lại rồi"), "Ngón tay khẽ");
        assert_eq!(extract_banned_opening("hai"), "hai");
    }

    #[test]
    fn test_render_summary_tail_safe_boundary() {
        let pack = ContextPack {
            summary_text: "áàạ".repeat(100),
            ..Default::default()
        };
        let tail = pack.render_summary_tail(7);
        assert!(tail.chars().count() <= 7);
    }
}
