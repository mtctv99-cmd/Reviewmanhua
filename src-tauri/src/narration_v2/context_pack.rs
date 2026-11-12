use crate::models::CharacterMemory;

/// Format đầy đủ thông tin nhân vật từ CharacterMemory: nhận dạng thị giác cho Vision + xưng hô cho Narrator.
pub fn format_character_bible(chars: &[CharacterMemory]) -> String {
    if chars.is_empty() {
        return "(Chưa có Character Bible. Chỉ dùng tên, giới tính và vai trò được xác nhận trong ảnh/OCR; không đoán từ tóc hay trang phục.)".to_string();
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
            entry.push_str(&format!(" | Giới tính: {}. Xưng hô theo bối cảnh và ghi chú nhân vật, không áp đặt thể loại.", c.gender.trim()));
        }
        if !c.appearance.trim().is_empty() {
            entry.push_str(&format!("\n  * ĐẶC ĐIỂM NHẬN DẠNG (chỉ để soi ảnh; CẤM dùng trong lời kể): {}", c.appearance.trim()));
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
    pub live_memory: String,
    pub memory_revision: u64,
    pub story_id: String,
    pub chapter_index: usize,
    pub story_summary: String,
    pub bible_digest: String,
    pub name_aliases: Vec<(String, String)>,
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
    /// Analyst tóm tắt diễn biến batch hiện tại (nối mạch, không phải evidence mới).
    pub scene_brief: String,
    /// Cách gọi an toàn cho người trong batch (tên chuẩn hoặc nhãn tuổi/giới).
    pub scene_cast: Vec<String>,
    /// Tóm tắt batch trước — Vision dùng nối mạch, không phải evidence mới.
    pub previous_scene_brief: String,
    /// Cách gọi an toàn của batch trước.
    pub previous_scene_cast: Vec<String>,
    /// Địa điểm gần nhất Vision đã ghi.
    pub last_location: String,
    /// Cảm xúc gần nhất Vision đã ghi.
    pub last_emotion: String,
    pub max_script_chars: usize,
    pub session_window_size: usize,
    /// Explicit recent script context (filled from current run's ten preceding frames in A/B benchmark).
    pub recent_context_override: Option<String>,
}

/// Đầu vào ngữ cảnh cấp story cho engine — gộp Brain (runtime) + DB (tone/style/lore).
/// Caller (jobs.rs) nạp một lần rồi engine dùng cho mọi batch.
#[derive(Debug, Clone, Default)]
pub struct StoryPromptContext {
    pub story_summary: String,
    pub bible_digest: String,
    pub name_aliases: Vec<(String, String)>,
    pub tone: String,
    pub style_guide: String,
    pub world_notes: String,
    pub lore_digest: String,
    pub session_window_size: usize,
    /// Danh sách tên chuẩn + alias từ Character Bible, để Speaker Lock nhận diện
    /// nhân vật chưa xuất hiện rõ trong batch hiện tại.
    pub cast: Vec<(String, Vec<String>)>,
}

/// Cắt giữ tối đa `max` ký tự (theo char), tránh cắt giữa char boundary.
pub fn cap_text(s: &str, max: usize) -> String {
    let s = s.trim();
    if s.is_empty() || s.chars().count() <= max {
        return s.to_string();
    }
    let cut = s
        .char_indices()
        .nth(max)
        .map(|(i, _)| i)
        .unwrap_or(s.len());
    s[..cut].trim().to_string()
}

/// Cắt văn bản thông minh theo ranh giới câu (. ! ? \n), không cắt cụt giữa từ hoặc câu.
pub fn cap_text_smart(s: &str, max: usize) -> String {
    let s = s.trim();
    let total = s.chars().count();
    if s.is_empty() || total <= max {
        return s.to_string();
    }
    let prefix: String = s.chars().take(max).collect();
    if let Some(pos) = prefix.rfind(|c| c == '\n' || c == '.' || c == '!' || c == '?') {
        let candidate = prefix[..=pos].trim();
        if candidate.chars().count() >= max / 2 {
            return candidate.to_string();
        }
    }
    if let Some(pos) = prefix.rfind(char::is_whitespace) {
        let candidate = prefix[..pos].trim();
        return format!("{candidate}...");
    }
    prefix
}

/// Như `cap_text` nhưng nói rõ đã cắt bao nhiêu ký tự — Story Art không bị cắt im lặng.
pub fn cap_text_marked(s: &str, max: usize) -> String {
    let s = s.trim();
    let total = s.chars().count();
    if s.is_empty() || total <= max {
        return s.to_string();
    }
    let mut out = cap_text(s, max);
    out.push_str(&format!(" [… đã cắt {} ký tự; phần đầy đủ ở Story Art]", total - max));
    out
}

/// Alias nằm trong tên chuẩn ("chưởng môn" ⊂ "Quân Chưởng môn") làm thay thế lặp
/// vô hạn ("Quân Quân Chưởng môn"); bỏ các cặp đó.
pub(super) fn alias_inside_name(alias: &str, name: &str) -> bool {
    fn words(s: &str) -> String {
        s.to_lowercase()
            .split(|c: char| !c.is_alphanumeric())
            .filter(|word| !word.is_empty())
            .collect::<Vec<_>>()
            .join(" ")
    }
    let alias = words(alias);
    let name = words(name);
    !alias.is_empty() && alias != name && format!(" {name} ").contains(&format!(" {alias} "))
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

    /// Tóm tắt batch + cách gọi an toàn do Analyst trả (nguồn phụ, không phải evidence mới).
    pub fn render_scene_brief(&self) -> String {
        let brief = self.scene_brief.trim();
        if brief.is_empty() && self.scene_cast.is_empty() {
            return String::new();
        }
        let mut out = brief.to_string();
        if !self.scene_cast.is_empty() {
            if !out.is_empty() {
                out.push('\n');
            }
            out.push_str(&format!("Cách gọi trong batch: {}", self.scene_cast.join(", ")));
        }
        out
    }

    /// N câu kể cuối (mặc định 2) để narrator nối mạch.
    pub fn render_recent_narrations(&self, n: usize) -> String {
        if let Some(override_text) = self.recent_context_override.as_ref() {
            return override_text.clone();
        }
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

    /// Cắt giữ phần đuôi của summary thông minh: bắt đầu ở đầu một câu hoàn chỉnh, không cụt lửng.
    pub fn render_summary_tail_smart(&self, max: usize) -> String {
        let summary = self.render_summary();
        let count = summary.chars().count();
        if count <= max {
            return summary;
        }
        let raw_tail: String = summary.chars().skip(count - max).collect();
        // Tìm điểm bắt đầu của câu kế tiếp (sau \n hoặc .!?) để không bị lửng câu đầu
        if let Some(pos) = raw_tail.find(|c| c == '\n' || c == '.' || c == '!' || c == '?') {
            let after = raw_tail[pos + 1..].trim_start();
            if after.chars().count() >= max / 3 {
                return after.to_string();
            }
        }
        if let Some(pos) = raw_tail.find(char::is_whitespace) {
            let after = raw_tail[pos + 1..].trim_start();
            return format!("...{after}");
        }
        raw_tail
    }

    /// Trả về Character Bible thông minh: giữ nguyên vẹn từng mục nhân vật, không cắt ngang thông tin.
    pub fn render_bible_smart(&self, max_chars: usize) -> String {
        let bible = self.render_bible();
        if bible.chars().count() <= max_chars {
            return bible;
        }
        let mut entries = Vec::new();
        let mut current_chars = 0;
        for line in bible.split("\n- ") {
            let entry = if line.starts_with("- ") { line.to_string() } else { format!("- {line}") };
            let entry_len = entry.chars().count() + 1;
            if current_chars + entry_len > max_chars && !entries.is_empty() {
                break;
            }
            current_chars += entry_len;
            entries.push(entry);
        }
        entries.join("\n")
    }

    /// Cắt giữ phần đuôi `max` ký tự của summary.
    pub fn render_summary_tail(&self, max: usize) -> String {
        let summary = self.render_summary();
        let count = summary.chars().count();
        if count <= max {
            summary
        } else {
            summary.chars().skip(count - max).collect()
        }
    }

    /// Như `render_summary_tail` nhưng ghi rõ số ký tự đã cắt.
    pub fn render_summary_tail_marked(&self, max: usize) -> String {
        let summary = self.render_summary();
        let count = summary.chars().count();
        if count <= max {
            summary
        } else {
            let tail: String = summary.chars().skip(count - max).collect();
            format!("{tail} [… đã cắt {} ký tự; phần đầy đủ ở Story Art]", count - max)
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

    /// Bảng alias -> tên chuẩn để nhắc model luôn dịch sang Hán Việt.
    pub fn render_name_aliases(&self) -> String {
        if self.name_aliases.is_empty() {
            return String::new();
        }
        let mut seen = std::collections::HashSet::new();
        let mut lines = Vec::new();
        for (alias, canonical) in &self.name_aliases {
            let a = alias.trim();
            let c = canonical.trim();
            if a.is_empty() || c.is_empty() || a.eq_ignore_ascii_case(c) || alias_inside_name(a, c) {
                continue;
            }
            let key = format!("{}::{}", a.to_lowercase(), c.to_lowercase());
            if !seen.contains(&key) {
                seen.insert(key);
                lines.push(format!("- {a} => {c}"));
            }
        }
        lines.join("\n")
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
        assert_eq!(tail.chars().count(), 7);
    }

    #[test]
    fn cap_text_limits_prefix_by_characters() {
        let text = "Đời sống mới".repeat(30);
        assert_eq!(cap_text(&text, 7), "Đời sốn");
        assert!(cap_text(&text, 20).chars().count() <= 20);
        assert_eq!(cap_text("ngắn", 20), "ngắn");
    }

    #[test]
    fn cap_text_marked_reports_truncated_characters() {
        let text = "x".repeat(900);
        let out = cap_text_marked(&text, 800);
        assert!(out.ends_with("phần đầy đủ ở Story Art]"), "{out}");
        assert!(out.contains("đã cắt 100 ký tự"), "{out}");
        assert_eq!(cap_text(&"Đời sống mới".repeat(30), 7), "Đời sốn");
        assert_eq!(cap_text_marked("ngắn", 20), "ngắn");
    }

    #[test]
    fn alias_inside_canonical_name_is_not_an_alias() {
        assert!(alias_inside_name("chưởng môn", "Quân Chưởng môn"));
        assert!(alias_inside_name("Quân", "Quân Chưởng môn"));
        assert!(!alias_inside_name("thanh niên", "Quân Chưởng môn"));
        let pack = ContextPack {
            name_aliases: vec![
                ("chưởng môn".to_string(), "Quân Chưởng môn".to_string()),
                ("thanh niên".to_string(), "Quân Chưởng môn".to_string()),
            ],
            ..Default::default()
        };
        assert_eq!(pack.render_name_aliases(), "- thanh niên => Quân Chưởng môn");
    }

    #[test]
    fn test_render_name_aliases() {
        let pack = ContextPack {
            name_aliases: vec![
                ("Muk Hwi Yeong".to_string(), "Mạc Huy Anh".to_string()),
                ("Shanxi".to_string(), "Sơn Tây".to_string()),
                ("Mạc Huy Anh".to_string(), "Mạc Huy Anh".to_string()),
            ],
            ..Default::default()
        };
        let rendered = pack.render_name_aliases();
        assert!(rendered.contains("Muk Hwi Yeong => Mạc Huy Anh"));
        assert!(rendered.contains("Shanxi => Sơn Tây"));
        assert!(!rendered.contains("Mạc Huy Anh => Mạc Huy Anh"));
    }
}
