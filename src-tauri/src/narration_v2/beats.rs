//! Beat renderer: model references OCR items by index, deterministic code inserts verbatim text.
//! Không bao giờ để model gõ lại OCR — chỉ số index + prose.

use std::collections::HashSet;
use std::sync::OnceLock;

use regex::Regex;
use serde::{Deserialize, Serialize};

use crate::narration_v2::types::{FrameEvidence, OcrItem};
use crate::narration_v2::{gate, speaker_lock};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(tag = "k")]
pub enum Beat {
    #[serde(rename = "p")]
    Prose { t: String },
    #[serde(rename = "q")]
    Quote {
        i: usize,
        #[serde(default)]
        cue: String,
    },
}

#[derive(Debug, Clone, Deserialize)]
pub struct FrameBeats {
    pub frame_index: usize,
    #[serde(default)]
    pub beats: Vec<Beat>,
}

pub struct RenderConfig {
    /// Ngân sách ký tự KHÔNG tính khoảng trắng.
    pub max_chars: usize,
}

pub struct Rendered {
    pub text: String,
    pub warnings: Vec<String>,
}

/// Động từ dẫn thoại được phép đứng trước dấu hai chấm.
const CUE_VERBS: &[&str] = &[
    "nói", "hỏi", "đáp", "lên tiếng", "quát", "hô", "gọi", "thầm nghĩ", "thầm nhủ", "cười",
    "đáp lời", "khẽ nói", "trầm giọng", "thốt lên", "nói tiếp", "hỏi lại", "cười nói",
];

/// Trạng từ đứng đầu cue — không phải chủ thể người nói.
const CUE_ADVERBS: &[&str] = &[
    "hốt hoảng", "kinh ngạc", "sững sờ", "hoảng sợ", "nghi hoặc", "điềm tĩnh", "ngạo nghễ",
    "tức giận", "vội", "khẽ", "lạnh lùng", "trầm ngâm", "bình thản", "dữ dội",
];

/// Từ khoá ngoại hình không bao giờ được làm cách gọi trong cue.
const APPEARANCE_TOKENS: &[&str] = &[
    "tóc", "râu", "áo", "quần", "khăn", "kính", "mũ", "nón", "búi", "giày", "mắt", "da", "mặt",
];

const CAMERA_TERMS: &[&str] = &["cận cảnh", "khung hình", "góc máy"];

fn collapse_ws(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn count_chars(segments: &[Segment]) -> usize {
    segments
        .iter()
        .map(|s| s.text.chars().filter(|c| !c.is_whitespace()).count())
        .sum()
}

/// Cắt prose tại ranh giới từ, thêm dấu chấm nếu câu bị cụt.
fn truncate_words(text: &str, keep: usize) -> String {
    let mut out = String::new();
    let mut used = 0usize;
    for ch in text.chars() {
        let cost = usize::from(!ch.is_whitespace());
        if used + cost > keep {
            break;
        }
        used += cost;
        out.push(ch);
    }
    // Luôn cắt tại khoảng trắng cuối để không giữ nửa từ.
    if let Some(pos) = out.rfind(|c: char| c.is_whitespace()) {
        out.truncate(pos);
    }
    let mut out = out
        .trim()
        .trim_end_matches([',', ';', ':', '-', '—'])
        .trim()
        .to_string();
    if !out.is_empty() && !out.ends_with(['.', '!', '?', '…', '"']) {
        out.push('.');
    }
    out
}

fn is_quote_kind(kind: &str) -> bool {
    matches!(kind, "dialogue" | "inner_thought")
}

fn is_plain_kind(kind: &str) -> bool {
    matches!(kind, "narration" | "system")
}

fn has_appearance_token(text: &str) -> bool {
    let lower = text.to_lowercase();
    lower
        .split(|c: char| !c.is_alphanumeric())
        .any(|word| APPEARANCE_TOKENS.contains(&word))
}

fn normalize_cue(raw: &str) -> String {
    raw.trim()
        .trim_end_matches(|c: char| c == ':' || c == ',' || c == '.')
        .trim()
        .to_string()
}

fn cue_allowed(cue: &str) -> bool {
    let lower = cue.to_lowercase();
    CUE_VERBS.iter().any(|verb| {
        lower == *verb
            || lower
                .strip_prefix(verb)
                .is_some_and(|rest| rest.starts_with(char::is_whitespace))
    })
}

/// Người nói theo index OCR. "" hoặc None = không được nêu tên.
fn speaker_for(frame: &FrameEvidence, index: usize) -> Option<String> {
    if let Some(meta) = frame.speaker_meta.iter().find(|n| n.index == index) {
        // Có entry speaker_meta: chỉ status "confirmed" mới được nêu tên, mọi trạng thái khác = im lặng.
        if meta.status.trim().eq_ignore_ascii_case("confirmed") {
            let name = meta.name.trim();
            if !name.is_empty() {
                return Some(name.to_string());
            }
        }
        return None;
    }
    let item = frame.ocr_typed.get(index)?;
    let sid = item.speaker_id.trim();
    if sid.is_empty()
        || speaker_lock::is_unknown(sid)
        || speaker_lock::looks_like_raw_id(sid)
        || speaker_lock::is_appearance_name(sid)
    {
        None
    } else {
        Some(sid.to_string())
    }
}

fn clean_prose(raw: &str, warnings: &mut Vec<String>) -> String {
    let mut text = raw.to_string();
    if text.contains('"') {
        text = text.replace('"', "");
        warnings.push("prose chứa dấu ngoặc kép, đã bỏ".to_string());
    }
    text = text.replace('%', " phần trăm").replace('&', " và ");
    text = gate::normalize_numbers_to_words_vi(&text);
    static ELLIPSIS: OnceLock<Regex> = OnceLock::new();
    let re = ELLIPSIS.get_or_init(|| Regex::new(r"\.{3,}|…").unwrap());
    text = re.replace_all(&text, ".").into_owned();
    collapse_ws(&text)
}

fn quote_dialogue(item: &OcrItem, name: Option<&str>, cue: Option<&str>) -> String {
    let text = item.preferred_text();
    match (name, cue) {
        (Some(name), Some(cue)) => format!("{name} {cue}: \"{text}\""),
        (None, Some(cue)) => format!("{cue}: \"{text}\""),
        (None, None) if item.kind == "inner_thought" => format!("Thầm nghĩ: \"{text}\""),
        _ => format!("\"{text}\""),
    }
}

struct Segment {
    text: String,
    /// Chỉ prose do model viết mới được rút gọn/cắt; mọi chữ lấy từ evidence là bất biến.
    editable: bool,
}

pub fn render(frame: &FrameEvidence, fb: &FrameBeats, cfg: &RenderConfig) -> Rendered {
    let mut warnings = Vec::new();
    let mut segments: Vec<Segment> = Vec::new();
    let mut used: HashSet<usize> = HashSet::new();

    if fb.beats.is_empty() {
        warnings.push("không có beat nào".to_string());
    }

    for beat in &fb.beats {
        match beat {
            Beat::Prose { t } => {
                let text = clean_prose(t, &mut warnings);
                if text.is_empty() {
                    warnings.push("beat prose rỗng, đã bỏ".to_string());
                    continue;
                }
                segments.push(Segment { text, editable: true });
            }
            Beat::Quote { i, cue } => {
                if let Some(text) = render_quote(frame, *i, cue, &mut used, &mut warnings) {
                    segments.push(Segment { text, editable: false });
                }
            }
        }
    }

    // Bù mọi must-include chưa được tham chiếu, theo thứ tự nguồn.
    for (index, item) in frame.ocr_typed.iter().enumerate() {
        if item.is_must_include() && !used.contains(&index) {
            // Thán từ/dấu câu rời ("…", "!?") không phải câu để đọc.
            if !item.preferred_text().chars().any(|c| c.is_alphanumeric()) {
                continue;
            }
            warnings.push(format!("thiếu quote index {index}, đã chèn nguyên văn"));
            let text = if is_quote_kind(&item.kind) {
                quote_dialogue(item, None, None)
            } else {
                item.preferred_text().to_string()
            };
            segments.push(Segment { text, editable: false });
        }
    }

    // Ngân sách: rút gọn prose trước, chỉ bỏ khi không còn chỗ; không bao giờ cắt nguồn.
    while count_chars(&segments) > cfg.max_chars {
        let Some(pos) = segments.iter().rposition(|s| s.editable && !s.text.is_empty()) else {
            break;
        };
        let over = count_chars(&segments) - cfg.max_chars;
        let cur = segments[pos].text.chars().filter(|c| !c.is_whitespace()).count();
        if cur > over + 20 {
            segments[pos].text = truncate_words(&segments[pos].text, cur - over - 1);
            warnings.push("vượt ngân sách ký tự, đã rút gọn prose".to_string());
        } else {
            segments.remove(pos);
            warnings.push("vượt ngân sách ký tự, đã bỏ beat prose cuối".to_string());
        }
    }

    let text = capitalize_first(&collapse_ws(
        &segments
            .iter()
            .map(|s| s.text.as_str())
            .collect::<Vec<_>>()
            .join(" "),
    ));

    Rendered { text, warnings }
}

fn capitalize_first(text: &str) -> String {
    let mut chars = text.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
        None => String::new(),
    }
}

fn render_quote(
    frame: &FrameEvidence,
    index: usize,
    raw_cue: &str,
    used: &mut HashSet<usize>,
    warnings: &mut Vec<String>,
) -> Option<String> {
    let Some(item) = frame.ocr_typed.get(index) else {
        warnings.push(format!("quote index {index} ngoài phạm vi"));
        return None;
    };
    if !used.insert(index) {
        warnings.push(format!("quote index {index} lặp"));
        return None;
    }
    // Chỉ có dấu câu/thán từ rời ("…", "!?") thì không đọc thành câu thoại.
    if !item.preferred_text().chars().any(|c| c.is_alphanumeric()) {
        warnings.push(format!("quote index {index} chỉ có dấu câu, đã bỏ"));
        return None;
    }

    if is_plain_kind(&item.kind) {
        return Some(item.preferred_text().to_string());
    }
    if !is_quote_kind(&item.kind) {
        warnings.push(format!(
            "quote index {index} có kind {} — bỏ qua",
            item.kind
        ));
        return None;
    }

    let name = speaker_for(frame, index);
    let cue = normalize_cue(raw_cue);
    // Model hay trả cue dạng "ông lão khẽ nói" / "cô gái hỏi". Tách chủ thể khỏi
    // động từ; nếu renderer đã có tên thì tên thắng, nếu chưa thì dùng chủ thể.
    let parsed = if cue.is_empty() { None } else { split_cue(&cue) };
    let prefix = if cue.is_empty() {
        None
    } else if cue.contains('"') {
        warnings.push(format!("cue của quote index {index} chứa ngoặc kép, đã bỏ"));
        None
    } else if has_appearance_token(&cue) {
        warnings.push(format!(
            "cue của quote index {index} chứa từ ngoại hình, đã bỏ"
        ));
        None
    } else {
        match (name.as_deref(), parsed) {
            (Some(name), Some((_, verb))) => Some(format!("{name} {verb}")),
            (None, Some((Some(subject), verb))) => Some(format!("{subject} {verb}")),
            // Chỉ có động từ mà không rõ ai nói: "hỏi:" đứng trơ, đọc quote trần.
            (None, Some((None, _))) => {
                warnings.push(format!(
                    "cue của quote index {index} không có người nói, đã bỏ cue"
                ));
                None
            }
            _ => {
                warnings.push(format!(
                    "cue của quote index {index} không có động từ dẫn thoại, đã bỏ"
                ));
                None
            }
        }
    };
    // Nhãn đứng sau câu kể đã kết thúc bằng dấu chấm nên phải viết hoa.
    let prefix = prefix.map(|p| capitalize_first(&p));

    Some(match prefix {
        Some(prefix) => format!("{prefix}: \"{}\"", item.preferred_text()),
        None if item.kind == "inner_thought" => format!("Thầm nghĩ: \"{}\"", item.preferred_text()),
        None => format!("\"{}\"", item.preferred_text()),
    })
}

/// Tách "chủ thể + động từ dẫn thoại". Trả `(subject, verb)`; subject chỉ giữ khi
/// ngắn, không số, không ngoại hình.
fn split_cue(cue: &str) -> Option<(Option<String>, String)> {
    let lower = cue.to_lowercase();
    let mut best: Option<(usize, usize)> = None; // (vị trí, độ dài) — cùng vị trí lấy động từ dài hơn
    for verb in CUE_VERBS {
        let mut from = 0usize;
        while let Some(pos) = lower[from..].find(verb) {
            let abs = from + pos;
            let before_ok = abs == 0 || lower[..abs].ends_with(char::is_whitespace);
            let tail = &lower[abs + verb.len()..];
            let after_ok = tail.is_empty() || tail.starts_with(char::is_whitespace);
            if before_ok && after_ok {
                let better = match best {
                    None => true,
                    Some((bp, bl)) => abs < bp || (abs == bp && verb.len() > bl),
                };
                if better {
                    best = Some((abs, verb.len()));
                }
            }
            from = abs + verb.len();
        }
    }
    let (pos, _) = best?;
    let verb = cue[pos..].trim().to_string();
    let subject = cue[..pos].trim();
    let subject = if subject.is_empty() {
        None
    } else {
        let clean = subject.split_whitespace().count() <= 4
            && !subject.chars().any(|c| c.is_ascii_digit())
            && !has_appearance_token(subject);
        // Trạng từ mở đầu ("hốt hoảng", "sững sờ") không phải chủ thể; bỏ cả cue
        // thay vì tạo câu cụt "hốt hoảng hô:".
        let lower_subject = subject.to_lowercase();
        let adverb = CUE_ADVERBS.iter().any(|a| {
            lower_subject == *a || lower_subject.starts_with(&format!("{a} "))
        });
        if !clean || adverb {
            if adverb {
                return Some((None, cue.trim().to_string()));
            }
            return None;
        }
        Some(subject.to_string())
    };
    Some((subject, verb))
}

/// Liệt kê lỗi cấu trúc, không sửa text.
pub fn validate(frame: &FrameEvidence, fb: &FrameBeats) -> Vec<String> {
    let mut problems = Vec::new();
    if fb.beats.is_empty() {
        problems.push("beats rỗng".to_string());
    }

    let mut seen: HashSet<usize> = HashSet::new();
    let mut prev_index: Option<usize> = None;

    for beat in &fb.beats {
        match beat {
            Beat::Prose { t } => {
                if t.contains('"') {
                    problems.push(format!("prose chứa dấu ngoặc kép: {}", t.trim()));
                }
                let lower = t.to_lowercase();
                if let Some(term) = CAMERA_TERMS.iter().find(|term| lower.contains(**term)) {
                    problems.push(format!("prose chứa thuật ngữ máy quay ({term}): {}", t.trim()));
                }
            }
            Beat::Quote { i, cue } => {
                let Some(item) = frame.ocr_typed.get(*i) else {
                    problems.push(format!("quote index {i} ngoài phạm vi"));
                    if !cue.trim().is_empty() && !cue_allowed(&normalize_cue(cue)) {
                        problems.push(format!("cue của quote index {i} không hợp lệ"));
                    }
                    continue;
                };
                if !seen.insert(*i) {
                    problems.push(format!("quote index {i} lặp"));
                }
                if let Some(prev) = prev_index {
                    if *i < prev {
                        problems.push(format!("quote index {i} không đúng thứ tự (sau {prev})"));
                    }
                }
                prev_index = Some(*i);
                // narration/system được phép tham chiếu: renderer phát nguyên văn
                // dạng prose. Chỉ sai khi gắn cue dẫn thoại vào đó.
                if !is_quote_kind(&item.kind) && !cue.trim().is_empty() {
                    problems.push(format!(
                        "quote index {i} là kind {} nhưng có cue dẫn thoại",
                        item.kind
                    ));
                }
                let cue = normalize_cue(cue);
                if !cue.is_empty() {
                    if split_cue(&cue).is_none() {
                        problems.push(format!(
                            "cue của quote index {i} không có động từ dẫn thoại hợp lệ: {cue}"
                        ));
                    }
                    if has_appearance_token(&cue) {
                        problems.push(format!(
                            "cue của quote index {i} chứa từ ngoại hình: {cue}"
                        ));
                    }
                }
            }
        }
    }

    for (index, item) in frame.ocr_typed.iter().enumerate() {
        if item.is_must_include()
            && !seen.contains(&index)
            && item.preferred_text().chars().any(|c| c.is_alphanumeric())
        {
            problems.push(format!("thiếu quote index {index} (must-include)"));
        }
    }

    problems
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::{OcrItem, SpeakerNote};

    fn item(text: &str, kind: &str) -> OcrItem {
        OcrItem {
            text: text.to_string(),
            kind: kind.to_string(),
            ..Default::default()
        }
    }

    fn frame(items: Vec<OcrItem>) -> FrameEvidence {
        FrameEvidence {
            frame_index: 0,
            ocr_typed: items,
            ..Default::default()
        }
    }

    fn cfg(max: usize) -> RenderConfig {
        RenderConfig { max_chars: max }
    }

    fn quote(i: usize, cue: &str) -> Beat {
        Beat::Quote { i, cue: cue.to_string() }
    }

    fn prose(t: &str) -> Beat {
        Beat::Prose { t: t.to_string() }
    }

    fn beats(fb: Vec<Beat>) -> FrameBeats {
        FrameBeats { frame_index: 0, beats: fb }
    }

    #[test]
    fn verbatim_quote_with_confirmed_speaker() {
        let mut f = frame(vec![item("Ngươi đứng lại!", "dialogue")]);
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Quân".to_string(),
            status: "confirmed".to_string(),
            ..Default::default()
        }];
        let out = render(&f, &beats(vec![quote(0, "nói")]), &cfg(10_000));
        assert_eq!(out.text, "Quân nói: \"Ngươi đứng lại!\"");
        assert!(out.warnings.is_empty());
    }

    #[test]
    fn narration_box_renders_without_quotes() {
        let f = frame(vec![item("Ba năm sau.", "narration")]);
        let out = render(&f, &beats(vec![quote(0, "")]), &cfg(10_000));
        assert_eq!(out.text, "Ba năm sau.");
        assert!(!out.text.contains('"'));
    }

    #[test]
    fn missing_must_include_appended_exactly_once() {
        let f = frame(vec![
            item("Câu một.", "dialogue"),
            item("Câu hai.", "dialogue"),
        ]);
        let out = render(&f, &beats(vec![quote(0, "")]), &cfg(10_000));
        assert_eq!(out.text.matches("Câu hai.").count(), 1);
        assert!(out
            .warnings
            .iter()
            .any(|w| w.contains("thiếu quote index 1")));
    }

    #[test]
    fn duplicate_index_dropped() {
        let f = frame(vec![item("Một.", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, ""), quote(0, "")]), &cfg(10_000));
        assert_eq!(out.text.matches("Một.").count(), 1);
        assert!(out.warnings.iter().any(|w| w.contains("quote index 0 lặp")));
    }

    #[test]
    fn out_of_order_reported_by_validate() {
        let f = frame(vec![
            item("Một.", "dialogue"),
            item("Hai.", "dialogue"),
        ]);
        let fb = beats(vec![quote(1, ""), quote(0, "")]);
        let problems = validate(&f, &fb);
        assert!(problems.iter().any(|p| p.contains("không đúng thứ tự")));
    }

    #[test]
    fn prose_digits_become_words_quote_stays_verbatim() {
        let f = frame(vec![item("Năm 2024.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![prose("Hắn có 3 thanh kiếm"), quote(0, "")]),
            &cfg(10_000),
        );
        assert!(out.text.starts_with("Hắn có ba thanh kiếm"));
        assert!(out.text.contains("\"Năm 2024.\""));
    }

    #[test]
    fn cue_with_appearance_word_dropped() {
        let f = frame(vec![item("Đi.", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, "tóc bạc nói")]), &cfg(10_000));
        assert_eq!(out.text, "\"Đi.\"");
        assert!(out.warnings.iter().any(|w| w.contains("ngoại hình")));
    }

    #[test]
    fn budget_drops_prose_keeps_quotes() {
        let f = frame(vec![item("Ta sẽ giết ngươi.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![prose("Một đoạn kể rất dài về khung cảnh"), quote(0, "")]),
            &cfg(5),
        );
        assert_eq!(out.text, "\"Ta sẽ giết ngươi.\"");
        assert!(out.warnings.iter().any(|w| w.contains("ngân sách")));
    }

    #[test]
    fn adverb_subject_cue_is_dropped() {
        let f = frame(vec![item("Hả?!", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, "hốt hoảng hô")]), &cfg(200));
        assert_eq!(out.text, "\"Hả?!\"");
    }

    #[test]
    fn cue_subject_survives_when_speaker_unknown() {
        let f = frame(vec![item("Đi thôi!", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, "cô gái hỏi")]), &cfg(200));
        assert_eq!(out.text, "Cô gái hỏi: \"Đi thôi!\"");
    }

    #[test]
    fn cue_subject_yields_to_confirmed_name() {
        let mut f = frame(vec![item("Đi thôi!", "dialogue")]);
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Lan".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let out = render(&f, &beats(vec![quote(0, "cô gái hỏi")]), &cfg(200));
        assert_eq!(out.text, "Lan hỏi: \"Đi thôi!\"");
    }

    #[test]
    fn punctuation_only_quote_is_not_auto_appended() {
        let f = frame(vec![item("!?", "dialogue")]);
        let out = render(&f, &beats(vec![]), &cfg(200));
        assert_eq!(out.text, "", "{}", out.text);
    }

    #[test]
    fn output_starts_with_capital_letter() {
        let f = frame(vec![item("Đi thôi!", "dialogue")]);
        let out = render(&f, &beats(vec![prose("trời tối dần."), quote(0, "")]), &cfg(200));
        assert!(out.text.starts_with("Trời"), "{}", out.text);
    }

    #[test]
    fn punctuation_only_quote_is_dropped() {
        let f = frame(vec![item("…", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, "")]), &cfg(200));
        assert_eq!(out.text, "", "{}", out.text);
        assert!(
            out.warnings.iter().any(|w| w.contains("chỉ có dấu câu")),
            "{:?}",
            out.warnings
        );
    }

    #[test]
    fn budget_never_truncates_source_narration() {
        let long = "Một hộp dẫn rất dài về lịch sử Tiên Vực và các cường giả đã ngã xuống.";
        let f = frame(vec![item(long, "narration")]);
        let out = render(&f, &beats(vec![prose("Kể."), quote(0, "")]), &cfg(20));
        assert!(out.text.contains(long), "chữ nguồn bị cắt: {}", out.text);
        assert!(!out.text.contains("Kể."), "prose phải bị bỏ trước: {}", out.text);
    }

    #[test]
    fn budget_shortens_long_prose_before_dropping_it() {
        let f = frame(vec![item("Ta sẽ giết ngươi.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![
                prose("Trời tối dần trên chiến trường đầy khói lửa và tiếng gào thét"),
                quote(0, ""),
            ]),
            &cfg(40),
        );
        assert!(out.text.ends_with("\"Ta sẽ giết ngươi.\""), "{}", out.text);
        assert!(!out.text.starts_with('"'), "prose phải còn: {}", out.text);
        assert!(
            out.warnings.iter().any(|w| w.contains("rút gọn prose")),
            "{:?}",
            out.warnings
        );
    }

    #[test]
    fn prose_with_quote_char_flagged_and_stripped() {
        let f = frame(vec![]);
        let fb = beats(vec![prose("Hắn \"hét\" lớn")]);
        assert!(validate(&f, &fb).iter().any(|p| p.contains("ngoặc kép")));
        let out = render(&f, &fb, &cfg(10_000));
        assert!(!out.text.contains('"'));
        assert_eq!(out.text, "Hắn hét lớn");
    }

    #[test]
    fn unknown_index_skipped_and_reported() {
        let f = frame(vec![item("Một.", "dialogue")]);
        let out = render(&f, &beats(vec![quote(9, "")]), &cfg(10_000));
        assert!(out.warnings.iter().any(|w| w.contains("ngoài phạm vi")));
        assert!(!out.text.contains("ngoài phạm vi"));
    }

    #[test]
    fn curly_quotes_in_ocr_kept_verbatim() {
        let f = frame(vec![item("“Đi thôi”", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, "")]), &cfg(10_000));
        assert_eq!(out.text, "\"“Đi thôi”\"");
    }
}
