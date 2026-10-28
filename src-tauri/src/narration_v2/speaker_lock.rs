//! Speaker Lock — tầng xác thực người nói tất định (0 call model khi đủ dữ kiện).
//!
//! Vấn đề thực tế của Two-Call engine: Vision thường trả speaker_id = "unknown_speaker"
//! (hoặc id thô char_*/entity_*) khi confidence < 0.85, còn Writer thì không biết quote
//! thuộc ai nên hoặc đọc trung tính, hoặc đoán sai tên. Đây là lỗi "qua vài frame là
//! không biết thoại của ai" khi soi lại một chương dài.
//!
//! Speaker Lock gồm 4 phần, chạy giữa Vision (Analyst) và Writer (Narrator):
//! 1. CastLedger — sổ nhân vật bền theo run: tên chuẩn, alias, id thô, ngoại hình.
//!    Không xoá danh tính chỉ vì confidence < 0.85 như trước.
//! 2. resolve_batch — thang quyết định tất định:
//!    vision (>=0.85) -> alias/Bible -> panel chỉ có 1 người -> luân phiên hội thoại -> unknown.
//!    Đồng thời phát hiện vocative: tên nằm trong quote là người ĐƯỢC GỌI, không phải người nói.
//! 3. render directives — Writer thấy "người nói: X (xác minh)" hoặc "KHÔNG RÕ — cấm gán tên".
//! 4. verify/repair — soát lời kể và sửa tất định lỗi gán nhầm tên.
//!
//! Toàn bộ tất định, chỉ bật khi engine bật cờ speaker_lock.

use super::types::{FrameEvidence, SpeakerNote};

pub const UNKNOWN: &str = "unknown_speaker";

#[derive(Debug, Clone)]
pub struct CastSlot {
    pub canonical: String,
    /// Khoá tra cứu: tên chuẩn, alias, id thô của Vision.
    pub keys: Vec<String>,
    pub appearance: String,
    pub first_frame: usize,
    pub last_frame: usize,
    pub dialogues: usize,
}

impl CastSlot {
    fn matches(&self, key: &str) -> bool {
        let key = normalize_key(key);
        !key.is_empty() && self.keys.iter().any(|k| normalize_key(k) == key)
    }
}

#[derive(Debug, Default, Clone)]
pub struct SpeakerStats {
    pub frames: usize,
    pub items: usize,
    pub confirmed: usize,
    pub probable: usize,
    pub unknown: usize,
    pub from_vision: usize,
    pub from_single_panel: usize,
    pub from_alternation: usize,
    pub from_continuity: usize,
    pub from_appearance: usize,
    pub addressed_marks: usize,
    pub violations: usize,
    pub repaired: usize,
}

impl SpeakerStats {
    pub fn summary(&self) -> String {
        format!(
            "frames={} items={} confirmed={} probable={} unknown={} (vision={} panel={} alternation={} continuity={} appearance={}) addressed={} violations={} repaired={}",
            self.frames, self.items, self.confirmed, self.probable, self.unknown,
            self.from_vision, self.from_single_panel, self.from_alternation, self.from_continuity,
            self.from_appearance, self.addressed_marks, self.violations, self.repaired
        )
    }
}

#[derive(Debug, Default)]
pub struct CastLedger {
    slots: Vec<CastSlot>,
    last_speaker: String,
    last_speaker_frame: usize,
    last_location: String,
}

pub fn normalize_key(s: &str) -> String {
    s.trim()
        .to_lowercase()
        .replace(['_', '-'], " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn strip_technical_prefix(s: &str) -> &str {
    s.trim().trim_start_matches("char_").trim_start_matches("entity_").trim()
}

fn looks_like_raw_id(s: &str) -> bool {
    let t = s.trim();
    t.starts_with("char_")
        || t.starts_with("entity_")
        || (t.len() > 24 && t.chars().all(|c| c.is_ascii_alphanumeric()))
}

fn locations_match(a: &str, b: &str) -> bool {
    let a = a.trim().to_lowercase();
    let b = b.trim().to_lowercase();
    a.is_empty() || b.is_empty() || a == b || a.contains(&b) || b.contains(&a)
}

/// Vision đôi khi trả speaker_id bằng mô tả ngoại hình ("Râu quai nón", "Người cầm
/// micro"). Đó không phải tên riêng; không được biến thành canonical name.
fn is_descriptor_label(s: &str) -> bool {
    const DESCRIPTOR_STARTS: &[&str] = &[
        "râu", "tóc", "áo", "quần", "mắt", "da", "mặt", "thân", "người", "kẻ",
        "gã", "cô", "ông", "bà", "anh", "chị", "em", "lão", "thiếu nữ", "thanh niên",
        "nam sinh", "nữ sinh", "đàn ông", "phụ nữ", "học sinh", "giáo viên",
        "hiệu trưởng", "pháp sư", "chiến sĩ", "quái", "thú", "bóng", "vị",
    ];
    let lower = s.trim().to_lowercase();
    let first = lower.split_whitespace().next().unwrap_or("");
    DESCRIPTOR_STARTS.contains(&first)
        || lower.contains("râu ")
        || lower.contains("tóc ")
        || lower.contains(" mặc ")
}

/// Nhân vật chưa có tên riêng: dựng "handle" ngắn từ ngoại hình để Writer có cách gọi
/// nhất quán và gate kiểm tra được, thay vì ép Writer dùng nhãn giới tính bị cấm.
pub fn appearance_handle(appearance: &str) -> String {
    let first = appearance.split([',', ';', '.', '|']).next().unwrap_or("").trim();
    if first.chars().count() < 3 { return String::new(); }
    let handle: String = first.chars().take(38).collect();
    // Bỏ đuôi mô tả quá dài để handle đọc lên tự nhiên.
    let handle = handle.split(" mặc ").next().unwrap_or(&handle).trim().to_string();
    handle
}

pub fn is_unknown(s: &str) -> bool {
    let t = s.trim().to_lowercase();
    t.is_empty() || t == UNKNOWN || t == "?" || t == "unknown" || t == "narrator" || t == "system"
}

/// Chỉ số char bắt đầu cửa sổ trước vị trí byte pos.
fn char_start_before(text: &str, pos: usize, max_chars: usize) -> usize {
    let mut start = pos;
    let mut n = 0usize;
    for (i, _) in text[..pos].char_indices().rev() {
        if n >= max_chars { break; }
        start = i;
        n += 1;
    }
    start
}

impl CastLedger {
    pub fn new() -> Self {
        Self::default()
    }

    /// Nạp sẵn Character Bible để nhận diện nhân vật đã biết cả khi batch hiện tại
    /// không có ảnh/mô tả rõ ràng. Không ghi đè slot đã quan sát.
    pub fn seed_cast(&mut self, cast: &[(String, Vec<String>)]) {
        for (name, aliases) in cast {
            let canonical = name.trim();
            if canonical.is_empty() {
                continue;
            }
            let keys: Vec<String> = std::iter::once(canonical.to_string())
                .chain(aliases.iter().map(|a| a.trim().to_string()))
                .filter(|k| !k.is_empty())
                .collect();
            if let Some(slot) = self.slots.iter_mut().find(|s| normalize_key(&s.canonical) == normalize_key(canonical)) {
                for key in keys {
                    if !slot.keys.iter().any(|k| normalize_key(k) == normalize_key(&key)) {
                        slot.keys.push(key);
                    }
                }
            } else {
                self.slots.push(CastSlot {
                    canonical: canonical.to_string(),
                    keys,
                    appearance: String::new(),
                    first_frame: 0,
                    last_frame: 0,
                    dialogues: 0,
                });
            }
        }
    }

    fn observe(&mut self, frame_index: usize, ev: &FrameEvidence, canonicalize: &dyn Fn(&str) -> String) {
        let mut observed: Vec<(String, Vec<String>)> = Vec::new();
        for c in &ev.characters {
            let mut name = canonicalize(&c.name);
            if name.trim().is_empty() {
                // Không có tên riêng: dùng handle ngoại hình làm danh tính tạm.
                name = appearance_handle(&c.appearance);
            }
            if name.trim().is_empty() { continue; }
            observed.push((name, vec![c.id.clone(), c.appearance.clone()]));
        }
        for ocr in &ev.ocr_typed {
            let raw = ocr.speaker_id.trim();
            if is_unknown(raw) { continue; }
            let name = canonicalize(strip_technical_prefix(raw));
            if name.trim().is_empty() || is_descriptor_label(&name) { continue; }
            observed.push((name, vec![raw.to_string()]));
        }
        for (name, hints) in observed {
            let slot = self.slot_mut(&name);
            slot.last_frame = frame_index;
            if slot.first_frame == 0 { slot.first_frame = frame_index; }
            for hint in hints {
                let hint = canonicalize(hint.trim());
                if hint.trim().is_empty() { continue; }
                if !slot.matches(&hint) { slot.keys.push(hint); }
            }
        }
    }

    fn slot_mut(&mut self, canonical: &str) -> &mut CastSlot {
        let key = normalize_key(canonical);
        if let Some(pos) = self
            .slots
            .iter()
            .position(|s| normalize_key(&s.canonical) == key || s.matches(&key))
        {
            return &mut self.slots[pos];
        }
        self.slots.push(CastSlot {
            canonical: canonical.trim().to_string(),
            keys: vec![canonical.trim().to_string()],
            appearance: String::new(),
            first_frame: 0,
            last_frame: 0,
            dialogues: 0,
        });
        self.slots.last_mut().expect("vừa push")
    }

    pub fn find(&self, key: &str) -> Option<&CastSlot> {
        let k = normalize_key(strip_technical_prefix(key));
        if k.is_empty() { return None; }
        self.slots
            .iter()
            .find(|s| normalize_key(&s.canonical) == k || s.matches(&k))
    }

    pub fn canonical_of(&self, key: &str) -> Option<String> {
        self.find(key).map(|s| s.canonical.clone())
    }

    /// Nhân vật bị gọi trực tiếp trong quote (vocative).
    fn addressed_in_quote(&self, quote: &str) -> Option<String> {
        let lowered = quote.to_lowercase();
        let head: Vec<String> = lowered
            .chars()
            .map(|c| if c.is_alphanumeric() { c } else { ' ' })
            .collect::<String>()
            .split_whitespace()
            .take(4)
            .map(|w| w.to_string())
            .collect();
        if head.is_empty() { return None; }
        let mut best: Option<(usize, String)> = None;
        for slot in &self.slots {
            for key in &slot.keys {
                let key = normalize_key(key);
                if key.is_empty() || key.len() < 3 || looks_like_raw_id(&key) { continue; }
                let tail = key.split_whitespace().last().unwrap_or(&key).to_string();
                let head_join = head.join(" ");
                let hit = head_join.contains(&key) || (tail.len() >= 3 && head.iter().any(|w| w == &tail));
                if hit && best.as_ref().is_none_or(|(len, _)| key.len() > *len) {
                    best = Some((key.len(), slot.canonical.clone()));
                }
            }
        }
        best.map(|(_, name)| name)
    }

    /// Khớp mô tả ngoại hình với slot đã biết bằng token, tránh biến mô tả thành tên.
    fn find_by_appearance(&self, descriptor: &str) -> Option<&CastSlot> {
        const STOP: &[&str] = &[
            "và", "với", "của", "một", "cái", "chiếc", "màu", "bên", "trong",
            "ngoài", "đang", "cầm", "mặc", "trên", "dưới", "hai", "ba",
        ];
        let tokens: std::collections::HashSet<String> = descriptor
            .to_lowercase()
            .split(|c: char| !c.is_alphanumeric())
            .filter(|word| word.chars().count() >= 2 && !STOP.contains(word))
            .map(str::to_string)
            .collect();
        if tokens.len() < 2 {
            return None;
        }
        let mut best: Option<(f32, &CastSlot)> = None;
        let mut tied = false;
        for slot in &self.slots {
            if slot.canonical.trim().is_empty() || is_descriptor_label(&slot.canonical) {
                continue;
            }
            let hay = slot.keys.join(" ").to_lowercase();
            let hits = tokens.iter().filter(|token| hay.contains(token.as_str())).count();
            if hits < 2 {
                continue;
            }
            let score = hits as f32 / tokens.len() as f32;
            if score < 0.6 {
                continue;
            }
            match best {
                Some((best_score, _)) if score + 0.001 < best_score => {}
                Some((best_score, _)) if (score - best_score).abs() <= 0.001 => tied = true,
                _ => {
                    tied = false;
                    best = Some((score, slot));
                }
            }
        }
        if tied { None } else { best.map(|(_, slot)| slot) }
    }

    /// Xác thực người nói cho toàn batch. Trả thống kê để log/báo cáo.
    pub fn resolve_batch(
        &mut self,
        facts: &mut [FrameEvidence],
        canonicalize: &dyn Fn(&str) -> String,
        alternation: bool,
    ) -> SpeakerStats {
        let mut stats = SpeakerStats::default();
        for ev in facts.iter_mut() {
            let frame_index = ev.frame_index;
            self.observe(frame_index, ev, canonicalize);
            stats.frames += 1;

            let mut panel: Vec<(String, f32)> = Vec::new();
            for c in &ev.characters {
                let mut name = canonicalize(&c.name);
                if name.trim().is_empty() { name = appearance_handle(&c.appearance); }
                if name.trim().is_empty() { continue; }
                match panel.iter_mut().find(|(n, _)| n == &name) {
                    Some(entry) => entry.1 = entry.1.max(c.confidence),
                    None => panel.push((name, c.confidence)),
                }
            }
            panel.sort_by(|a, b| b.1.total_cmp(&a.1));

            let dialogue_positions: Vec<usize> = ev
                .ocr_typed
                .iter()
                .enumerate()
                .filter(|(_, o)| o.kind == "dialogue" || o.kind == "inner_thought")
                .map(|(i, _)| i)
                .collect();
            let dialogue_count = dialogue_positions.len();
            let mut frame_speaker = String::new();

            for idx in dialogue_positions.iter() {
                let quote_owned = ev.ocr_typed[*idx].preferred_text().to_string();
                let addressed = self.addressed_in_quote(&quote_owned).unwrap_or_default();
                stats.items += 1;
                if !addressed.is_empty() { stats.addressed_marks += 1; }

                let raw = ev.ocr_typed[*idx].speaker_id.trim().to_string();
                let mut resolved: Option<(String, &'static str, &'static str)> = None;

                if !is_unknown(&raw) {
                    let candidate = canonicalize(strip_technical_prefix(&raw));
                    if let Some(slot) = self.find(&candidate).or_else(|| self.find(&raw)) {
                        let canonical = slot.canonical.clone();
                        let conf = panel
                            .iter()
                            .find(|(n, _)| n == &canonical)
                            .map(|(_, c)| *c)
                            .unwrap_or(0.9);
                        let status = if conf >= 0.85 { "confirmed" } else { "probable" };
                        resolved = Some((canonical, status, "vision"));
                    } else if !looks_like_raw_id(&raw)
                        && candidate.chars().count() > 1
                        && !is_descriptor_label(&candidate)
                    {
                        resolved = Some((candidate, "probable", "vision"));
                    }
                }

                if resolved.is_none() && !is_unknown(&raw) {
                    if let Some(slot) = self.find_by_appearance(&raw) {
                        resolved = Some((slot.canonical.clone(), "probable", "appearance"));
                    }
                }
                if resolved.is_none() && is_unknown(&raw) {
                    // Người nói không rõ nhưng trong khung có đúng một ngoại hình khớp cast.
                    let matches: std::collections::HashSet<String> = panel
                        .iter()
                        .filter(|(handle, _)| is_descriptor_label(handle))
                        .filter_map(|(handle, _)| self.find_by_appearance(handle).map(|slot| slot.canonical.clone()))
                        .collect();
                    if matches.len() == 1 {
                        resolved = Some((matches.into_iter().next().unwrap(), "probable", "appearance"));
                    }
                }

                if resolved.is_none() {
                    let candidates: Vec<&(String, f32)> = panel
                        .iter()
                        .filter(|(n, _)| addressed.is_empty() || n != &addressed)
                        .collect();
                    let continuity_scene = !self.last_speaker.is_empty()
                        && frame_index == self.last_speaker_frame + 1
                        && ev.scene_transition != "scene_break"
                        && locations_match(&ev.location, &self.last_location);
                    if candidates.len() == 1 && candidates[0].1 >= 0.5 {
                        let candidate = candidates[0].0.clone();
                        if continuity_scene
                            && (self.find(&candidate).is_none() || is_descriptor_label(&candidate))
                        {
                            // Ứng viên chỉ là mô tả ngoại hình, không phải tên: nối người nói frame trước.
                            resolved = Some((self.last_speaker.clone(), "probable", "continuity"));
                        } else {
                            resolved = Some((candidate, "probable", "single_panel"));
                        }
                    } else if alternation
                        && candidates.len() == 2
                        && dialogue_count == 1
                        && !self.last_speaker.is_empty()
                        && frame_index <= self.last_speaker_frame + 3
                    {
                        if let Some(other) = candidates
                            .iter()
                            .find(|(n, _)| normalize_key(n) != normalize_key(&self.last_speaker))
                        {
                            resolved = Some((other.0.clone(), "probable", "alternation"));
                        }
                    } else if continuity_scene
                        && (candidates.is_empty()
                            || candidates
                                .iter()
                                .any(|(n, _)| normalize_key(n) == normalize_key(&self.last_speaker)))
                    {
                        // Cùng cảnh, frame kế tiếp, không có ai khác trong khung: giữ người nói
                        // của frame trước thay vì bỏ trống để Writer gọi bằng mô tả ngoại hình.
                        resolved = Some((self.last_speaker.clone(), "probable", "continuity"));
                    }
                }

                let note = match resolved {
                    Some((name, status, source)) => {
                        ev.ocr_typed[*idx].speaker_id = name.clone();
                        if status == "confirmed" { stats.confirmed += 1; } else { stats.probable += 1; }
                        match source {
                            "single_panel" => stats.from_single_panel += 1,
                            "alternation" => stats.from_alternation += 1,
                            "continuity" => stats.from_continuity += 1,
                            "appearance" => stats.from_appearance += 1,
                            _ => stats.from_vision += 1,
                        }
                        frame_speaker = name.clone();
                        SpeakerNote { index: *idx, name, status: status.to_string(), source: source.to_string(), addressed: addressed.clone() }
                    }
                    None => {
                        ev.ocr_typed[*idx].speaker_id = UNKNOWN.to_string();
                        stats.unknown += 1;
                        SpeakerNote { index: *idx, name: UNKNOWN.to_string(), status: "unknown".to_string(), source: "unresolved".to_string(), addressed: addressed.clone() }
                    }
                };
                ev.speaker_meta.push(note);
            }

            if !frame_speaker.is_empty() && frame_speaker != UNKNOWN {
                if let Some(pos) = self
                    .slots
                    .iter()
                    .position(|s| normalize_key(&s.canonical) == normalize_key(&frame_speaker))
                {
                    self.slots[pos].dialogues += 1;
                }
                self.last_speaker = frame_speaker;
                self.last_speaker_frame = frame_index;
            }
            self.last_location = ev.location.trim().to_string();
        }
        stats
    }

    pub fn vocabulary(&self) -> Vec<String> {
        // Handle quá ngắn ("Người", "Kẻ", "Lão"…) gây thay thế sai vào giữa quote.
        const GENERIC: &[&str] = &["người", "kẻ", "hắn", "ả", "thị", "lão", "gã", "nàng", "cô ta"];
        let mut out: Vec<String> = self
            .slots
            .iter()
            .map(|s| s.canonical.clone())
            .filter(|n| {
                let words = n.split_whitespace().count();
                n.chars().count() >= 4
                    && !looks_like_raw_id(n)
                    && !GENERIC.contains(&n.to_lowercase().as_str())
                    && (words >= 2 || n.chars().count() >= 8)
            })
            .collect();
        out.sort_by_key(|n| std::cmp::Reverse(n.chars().count()));
        out.dedup();
        out
    }
}

fn last_name_before(text_before: &str, vocab: &[String]) -> Option<(String, usize)> {
    let lowered: Vec<char> = text_before.to_lowercase().chars().collect();
    let mut best: Option<(String, usize)> = None;
    for name in vocab {
        let needle: Vec<char> = name.to_lowercase().chars().collect();
        if needle.is_empty() || needle.len() > lowered.len() { continue; }
        let mut found: Option<usize> = None;
        for start in (0..=lowered.len() - needle.len()).rev() {
            if lowered[start..start + needle.len()] == needle[..] {
                found = Some(start);
                break;
            }
        }
        if let Some(pos) = found {
            if best.as_ref().is_none_or(|(_, bp)| pos > *bp) {
                best = Some((name.clone(), pos));
            }
        }
    }
    best
}

/// Soát lời kể: quote đã xác thực người nói không được gắn cho nhân vật khác;
/// quote chưa rõ người nói thì không được gắn tên nào cả.
pub fn verify_attribution(text: &str, ev: &FrameEvidence, vocab: &[String]) -> Vec<String> {
    let mut problems = Vec::new();
    if text.contains("char_") || text.contains("entity_") {
        problems.push(format!("frame {}: lộ ID kỹ thuật trong lời kể", ev.frame_index));
    }
    for line in ev.must_include_lines() {
        if line.kind != "dialogue" && line.kind != "inner_thought" { continue; }
        let needle = format!("\"{}\"", line.text);
        let Some(pos) = text.find(&needle) else { continue };
        let start = char_start_before(text, pos, 70);
        let tag = last_name_before(&text[start..pos], vocab);
        let speaker = line.speaker.trim();
        match line.status.as_str() {
            "confirmed" | "probable" => {
                if let Some((name, _)) = &tag {
                    if normalize_key(name) != normalize_key(speaker) {
                        problems.push(format!(
                            "frame {}: quote của {} bị gán cho {}",
                            ev.frame_index, speaker, name
                        ));
                    }
                }
                if !line.addressed.is_empty()
                    && tag.as_ref().is_some_and(|(n, _)| normalize_key(n) == normalize_key(&line.addressed))
                {
                    problems.push(format!(
                        "frame {}: quote gọi tên {} nhưng lại bị gán cho chính người được gọi",
                        ev.frame_index, line.addressed
                    ));
                }
            }
            "unknown" => {
                if let Some((name, _)) = &tag {
                    problems.push(format!(
                        "frame {}: chưa rõ người nói nhưng lời kể gán cho {}",
                        ev.frame_index, name
                    ));
                }
            }
            _ => {}
        }
    }
    problems
}

/// Sửa tất định lỗi gán nhầm tên: thay tên sai bằng tên đã xác thực trong cửa sổ trước quote.
pub fn repair_attribution(text: &str, ev: &FrameEvidence, vocab: &[String]) -> (String, usize) {
    let mut out = text.to_string();
    let mut fixed = 0usize;
    for line in ev.must_include_lines() {
        if line.kind != "dialogue" && line.kind != "inner_thought" { continue; }
        if line.status != "confirmed" && line.status != "probable" { continue; }
        let needle = format!("\"{}\"", line.text);
        let Some(pos) = out.find(&needle) else { continue };
        let start_byte = char_start_before(&out, pos, 70);
        let window = out[start_byte..pos].to_string();
        let Some((wrong, _)) = last_name_before(&window, vocab) else { continue };
        if normalize_key(&wrong) == normalize_key(&line.speaker) { continue; }
        let lowered_window: Vec<char> = window.to_lowercase().chars().collect();
        let needle_chars: Vec<char> = wrong.to_lowercase().chars().collect();
        if needle_chars.is_empty() || needle_chars.len() > lowered_window.len() { continue; }
        let mut found: Option<usize> = None;
        for start in (0..=lowered_window.len() - needle_chars.len()).rev() {
            if lowered_window[start..start + needle_chars.len()] == needle_chars[..] {
                found = Some(start);
                break;
            }
        }
        let Some(rel_char) = found else { continue };
        let abs_char = out[..start_byte].chars().count() + rel_char;
        let Some((byte_start, _)) = out.char_indices().nth(abs_char) else { continue };
        let byte_end = out
            .char_indices()
            .nth(abs_char + wrong.chars().count())
            .map(|(b, _)| b)
            .unwrap_or(out.len());
        out.replace_range(byte_start..byte_end, &line.speaker);
        fixed += 1;
    }
    (out, fixed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::{FrameCharacter, OcrItem};

    fn dialogue(text: &str, speaker: &str) -> OcrItem {
        OcrItem {
            text: text.into(),
            translated_vi: text.into(),
            kind: "dialogue".into(),
            speaker_id: speaker.into(),
            bbox_2d: None,
        }
    }

    fn frame(index: usize, chars: Vec<(&str, f32, &str)>, ocr: Vec<OcrItem>) -> FrameEvidence {
        FrameEvidence {
            frame_index: index,
            characters: chars
                .into_iter()
                .map(|(n, c, a)| FrameCharacter {
                    id: format!("char_{}", n.to_lowercase()),
                    name: n.into(),
                    confidence: c,
                    appearance: a.into(),
                })
                .collect(),
            ocr_typed: ocr,
            ..Default::default()
        }
    }

    #[test]
    fn bible_cast_is_seeded_before_batch() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Mạc Huy Anh".into(), vec!["Muk Hwi Yeong".into()])]);
        let mut facts = vec![frame(10, vec![], vec![dialogue("Đi thôi!", "Muk Hwi Yeong")])];
        let canonicalize = |s: &str| {
            if s.eq_ignore_ascii_case("Muk Hwi Yeong") { "Mạc Huy Anh".to_string() } else { s.to_string() }
        };
        let stats = ledger.resolve_batch(&mut facts, &canonicalize, true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Mạc Huy Anh");
        assert_eq!(facts[0].speaker_meta[0].status, "confirmed");
        assert_eq!(stats.unknown, 0);
    }

    #[test]
    fn low_confidence_identity_is_kept_as_probable() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(0, vec![("Lý Thanh Dương", 0.62, "")], vec![dialogue("Đi thôi!", "char_lý thanh dương")])];
        let stats = ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Lý Thanh Dương");
        assert_eq!(facts[0].speaker_meta[0].status, "probable");
        assert_eq!(stats.unknown, 0);
    }

    #[test]
    fn single_character_panel_is_attributed() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(5, vec![("Dạ Tinh Thần", 0.9, "")], vec![dialogue("Không thể nào!", UNKNOWN)])];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Dạ Tinh Thần");
        assert_eq!(facts[0].speaker_meta[0].source, "single_panel");
    }

    #[test]
    fn appearance_handle_gives_unnamed_character_an_identity() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(3, vec![("", 0.9, "Thanh niên tóc bạc, mặc áo lam")], vec![dialogue("Quý hoá quá!", UNKNOWN)])];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Thanh niên tóc bạc");
        assert!(ledger.vocabulary().iter().any(|n| n == "Thanh niên tóc bạc"));
    }

    #[test]
    fn descriptor_labels_are_recognized() {
        assert!(is_descriptor_label("Râu quai nón"));
        assert!(is_descriptor_label("Người cầm micro"));
        assert!(!is_descriptor_label("Lục Vân"));
    }

    #[test]
    fn unknown_speaker_resolves_from_single_matching_appearance() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![
            frame(2, vec![("Lục Vân", 0.95, "Đàn ông trung niên, râu quai nón dày, tóc nâu, áo khoác đen, cầm micro")], vec![]),
            frame(3, vec![
                ("", 0.8, "Đàn ông trung niên có râu quai nón, tóc nâu ngắn, áo khoác đen, cầm micro"),
                ("", 0.8, "Hình bóng đen mặc áo choàng viền vàng, tỏa hào quang"),
            ], vec![dialogue("Ta không nói nhảm nhiều nữa.", UNKNOWN)]),
        ];
        let stats = ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[1].ocr_typed[0].speaker_id, "Lục Vân");
        assert_eq!(facts[1].speaker_meta[0].source, "appearance");
        assert_eq!(stats.from_appearance, 1);
    }

    #[test]
    fn following_unknown_frame_continues_previous_speaker() {
        let mut ledger = CastLedger::new();
        let mut first = frame(2, vec![("Lục Vân", 0.95, "đàn ông trung niên, râu quai nón")], vec![dialogue("Hôm nay chuyển chức!", UNKNOWN)]);
        first.location = "Sân trường học / Khán đài".into();
        let mut second = frame(3, vec![("", 0.8, "Râu quai nón rậm")], vec![dialogue("Ta không nói nhảm nhiều nữa.", "Râu quai nón")]);
        second.location = "Sân trường học".into();
        let mut third = frame(4, vec![], vec![dialogue("Các ngươi mau rời đi.", UNKNOWN)]);
        third.location = "Sân trường học".into();
        let mut facts = vec![first, second, third];
        let stats = ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Lục Vân");
        assert_eq!(facts[1].ocr_typed[0].speaker_id, "Lục Vân");
        assert_eq!(facts[1].speaker_meta[0].source, "appearance");
        assert_eq!(facts[2].ocr_typed[0].speaker_id, "Lục Vân");
        assert_eq!(facts[2].speaker_meta[0].source, "continuity");
        assert_eq!(stats.from_appearance, 1);
        assert_eq!(stats.from_continuity, 1);
    }

    #[test]
    fn vocative_inside_quote_is_marked_and_not_used_as_speaker() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(
            1,
            vec![("Ngải gia chủ", 0.9, ""), ("Quân Chưởng môn", 0.9, "")],
            vec![dialogue("Quân Chưởng môn, ngài có thể buông tay ra không!", UNKNOWN)],
        )];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        let note = &facts[0].speaker_meta[0];
        assert_eq!(note.addressed, "Quân Chưởng môn");
        assert_ne!(facts[0].ocr_typed[0].speaker_id, note.addressed);
    }

    #[test]
    fn verify_and_repair_fix_wrong_speaker_tag() {
        let mut ev = frame(
            3,
            vec![("Dạ Tinh Thần", 0.9, ""), ("Quân Thường Tiếu", 0.9, "")],
            vec![dialogue("Trưởng môn, phối hợp chứ?", UNKNOWN)],
        );
        ev.ocr_typed[0].speaker_id = "Dạ Tinh Thần".into();
        ev.speaker_meta.push(SpeakerNote { index: 0, name: "Dạ Tinh Thần".into(), status: "confirmed".into(), source: "vision".into(), addressed: String::new() });
        let vocab = vec!["Dạ Tinh Thần".to_string(), "Quân Thường Tiếu".to_string()];
        let text = "Bên cạnh, Quân Thường Tiếu mỉm cười: \"Trưởng môn, phối hợp chứ?\"";
        assert!(!verify_attribution(text, &ev, &vocab).is_empty());
        let (fixed, count) = repair_attribution(text, &ev, &vocab);
        assert_eq!(count, 1);
        assert!(verify_attribution(&fixed, &ev, &vocab).is_empty(), "fixed={fixed}");
    }
}
