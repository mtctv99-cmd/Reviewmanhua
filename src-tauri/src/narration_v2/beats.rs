//! Beat renderer: model references OCR items by index, deterministic code inserts verbatim text.
//! Không bao giờ để model gõ lại OCR — chỉ số index + prose.

use std::collections::{HashMap, HashSet};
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

#[derive(Clone)]
pub struct RenderConfig {
    /// Ngân sách ký tự KHÔNG tính khoảng trắng.
    pub max_chars: usize,
    /// Cờ từng luật R01–R10; tắt để A/B hoặc khi luật gây lỗi.
    pub options: RenderOptions,
    /// Ngân sách suy từ thời lượng frame (None = chưa cấu hình thời lượng).
    pub budget_chars: Option<usize>,
    /// Tốc độ đọc ước tính của giọng TTS (0 = chưa đo).
    pub chars_per_sec: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct RenderOptions {
    pub clean_prose: bool,
    pub drop_generic_lead: bool,
    pub label_quote: bool,
    pub fill_missing_ocr: bool,
    pub smooth_subject: bool,
    pub drop_redundant_label: bool,
    pub relabel_on_speaker_change: bool,
    pub strip_color_appearance: bool,
    pub budget: bool,
    pub empty_frame: bool,
}

impl Default for RenderOptions {
    fn default() -> Self {
        Self {
            clean_prose: true,
            drop_generic_lead: true,
            label_quote: true,
            fill_missing_ocr: true,
            smooth_subject: true,
            drop_redundant_label: true,
            relabel_on_speaker_change: true,
            strip_color_appearance: true,
            budget: true,
            empty_frame: true,
        }
    }
}

impl Default for RenderConfig {
    fn default() -> Self {
        Self {
            max_chars: 180,
            options: RenderOptions::default(),
            budget_chars: None,
            chars_per_sec: 0.0,
        }
    }
}

pub struct Rendered {
    pub text: String,
    pub warnings: Vec<String>,
    /// ok | tight | overflow — chỉ tính khi có budget_chars.
    pub duration_status: String,
    pub est_ms: u64,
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

/// Chuẩn hoá để so hai dòng OCR có cùng nội dung: chỉ giữ chữ/số, lower.
fn norm_key(text: &str) -> String {
    text.chars().filter(|c| c.is_alphanumeric()).collect::<String>().to_lowercase()
}

/// Set index OCR cần bỏ vì trùng/là bản dài hơn của dòng khác trong cùng frame
/// (hộp dẫn hệ thống trùng thoại, model copy nhân bản dòng).
pub fn ocr_duplicate_indices(frame: &FrameEvidence) -> HashSet<usize> {
    let mut dup: HashSet<usize> = HashSet::new();
    let items: Vec<(usize, bool, String)> = frame
        .ocr_typed
        .iter()
        .enumerate()
        .map(|(i, o)| (i, is_plain_kind(&o.kind), norm_key(o.preferred_text())))
        .filter(|(_, _, k)| k.chars().count() >= 8)
        .collect();
    // Gom theo key; nếu nhóm có cả hộp dẫn (plain) và thoại/suy nghĩ thì giữ
    // thoại, bỏ hộp dẫn. Nhóm toàn hộp dẫn: giữ dòng đầu.
    let mut groups: HashMap<String, Vec<usize>> = HashMap::new();
    for (pos, (i, plain, key)) in items.iter().enumerate() {
        groups.entry(key.clone()).or_default().push(pos);
        let _ = i;
    }
    for (_, members) in &groups {
        let has_quote = members.iter().any(|pos| !items[*pos].1);
        for pos in members {
            let (orig_i, plain, _) = items[*pos];
            if has_quote && plain {
                dup.insert(orig_i);
            } else if !has_quote && pos > &members[0] {
                dup.insert(orig_i);
            }
        }
    }
    // Containment: hộp dẫn (narration/system) chứa hoặc nằm trong thoại.
    for (i, plain, key) in &items {
        if !*plain || dup.contains(i) {
            continue;
        }
        for (j, plain_j, key_j) in &items {
            if j == i || *plain_j || dup.contains(j) {
                continue;
            }
            let (a, b) = (key.len(), key_j.len());
            if a == 0 || b == 0 {
                continue;
            }
            let (short, long) = if a <= b { (key, key_j) } else { (key_j, key) };
            let ratio = short.len() as f32 / long.len() as f32;
            if ratio >= 0.6 && long.contains(short.as_str()) {
                dup.insert(*i);
                break;
            }
        }
    }
    dup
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

/// Bỏ cụm ngoại hình/trang phục ở đầu câu kể ("Cô gái tóc xanh…",
/// "Thanh niên áo đen…"). Người nghe không thấy ảnh nên chi tiết này gây lệch.
/// Đếm số cụm chỉ người trong mô tả cảnh (để biết cảnh có nhiều nhân vật).
fn person_head_count(text: &str) -> usize {
    const HEADS: &[&str] = &[
        "ông", "bà", "cô", "gái", "thanh niên", "người", "kẻ", "chàng", "nữ", "thiếu nữ",
        "đứa", "bé", "hắn", "nàng", "y",
    ];
    let lower = text.to_lowercase();
    HEADS
        .iter()
        .map(|head| lower.matches(head).count())
        .sum()
}

fn strip_leading_appearance(text: &str) -> String {
    let words: Vec<&str> = text.split_whitespace().collect();
    let mut out: Vec<&str> = Vec::new();
    let mut i = 0usize;
    while i < words.len() {
        let bare: String = words[i]
            .to_lowercase()
            .chars()
            .filter(|c| c.is_alphanumeric())
            .collect();
        // Chỉ cắt khi đứng ngay sau danh từ chỉ người (nhãn chủ thể), để không
        // đụng hành động như "nhắm mắt", "vuốt râu".
        // Chỉ cắt cụm mô tả có màu: "tóc xanh", "áo đen", "váy đỏ". Hành động
        // như "nhắm mắt", "vuốt râu" không có màu nên giữ nguyên.
        const COLOR_WORDS: &[&str] = &[
            "đỏ", "xanh", "đen", "trắng", "vàng", "bạc", "hồng", "tím", "nâu", "xám",
            "lam", "lục", "rêu",
        ];
        let next_is_color = words
            .get(i + 1)
            .map(|w| {
                w.to_lowercase()
                    .trim_matches(|c: char| !c.is_alphanumeric())
                    .to_string()
            })
            .is_some_and(|w| COLOR_WORDS.contains(&w.as_str()));
        if i < 6 && next_is_color && APPEARANCE_TOKENS.contains(&bare.as_str()) {
            i += if words.get(i + 1).is_some() { 2 } else { 1 };
            continue;
        }
        out.push(words[i]);
        i += 1;
    }
    out.join(" ")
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

/// Câu dẫn cảnh không có hành động mới: "đứng trò chuyện", "im lặng"…
fn is_generic_scene_filler(text: &str) -> bool {
    const FILLERS: &[&str] = &[
        "trò chuyện",
        "nói chuyện",
        "trao đổi",
        "đứng im",
        "im lặng",
        "lặng thinh",
        "nhìn nhau",
        "chăm chú",
        "tiếp tục quan sát",
    ];
    let lower = text.to_lowercase();
    FILLERS.iter().any(|f| lower.contains(f))
}

const SUBJECT_HANDLES: &[(&str, &str)] = &[
    ("ông lão", "ông ta"),
    ("lão giả", "ông ta"),
    ("ông ta", "ông ta"),
    ("thanh niên", "hắn"),
    ("gã", "hắn"),
    ("tên đó", "hắn"),
    ("kẻ đó", "hắn"),
    ("cô gái", "nàng"),
    ("cô nàng", "nàng"),
    ("cô ta", "nàng"),
    ("bà lão", "bà ta"),
    ("bà ta", "bà ta"),
];

/// Cùng frame: chủ thể đã xuất hiện thì câu/nhãn sau dùng đại từ
/// ("ông ta", "hắn", "nàng") thay vì lặp "Ông lão… Ông lão…".
fn smooth_repeated_subjects(
    segments: &mut [Segment],
    frame: &FrameEvidence,
    warnings: &mut Vec<String>,
) {
    let names: Vec<String> = frame
        .speaker_meta
        .iter()
        .filter(|n| n.status.trim().eq_ignore_ascii_case("confirmed"))
        .map(|n| n.name.trim().to_string())
        .filter(|n| !n.is_empty())
        .collect();

    let mut seen: Vec<String> = Vec::new();
    for seg in segments.iter_mut() {
        let lower = seg.text.to_lowercase();
        let handle = SUBJECT_HANDLES
            .iter()
            .find(|(handle, _)| lower.starts_with(handle))
            .map(|(handle, pronoun)| ((*handle).to_string(), (*pronoun).to_string()));
        let name = names
            .iter()
            .find(|name| lower.starts_with(&name.to_lowercase()))
            .map(|name| (name.clone(), String::new()));
        let hit = match (handle, name) {
            (Some(a), Some(b)) => Some(if a.0.chars().count() >= b.0.chars().count() { a } else { b }),
            (Some(a), None) => Some(a),
            (None, Some(b)) => Some(b),
            (None, None) => None,
        };
        let Some((subject, pronoun)) = hit else { continue };
        if pronoun == subject {
            continue;
        }
        if seen.iter().any(|s| s == &subject) {
            let rest: String = seg.text.chars().skip(subject.chars().count()).collect();
            let rest = rest.trim_start();
            if !pronoun.is_empty() {
                seg.text = capitalize_first(&format!("{pronoun} {rest}"));
                warnings.push(format!("làm mượt: lặp '{subject}' → '{pronoun}'"));
            } else if let Some(pos) = seg.text.find(": \"") {
                // Tên riêng không suy được giới: bỏ nhãn, đọc thẳng lời thoại.
                seg.text = seg.text[pos + 2..].to_string();
                warnings.push(format!("làm mượt: bỏ nhãn lặp '{subject}'"));
            }
        } else {
            seen.push(subject);
        }
    }
}

/// Nhãn "Ông ta lên tiếng:" ngay sau câu kể đã nêu chủ thể là nhãn máy móc khi
/// đọc TTS. Bỏ nhãn, để câu thoại nối thẳng câu kể.
fn drop_redundant_labels(segments: &mut [Segment], warnings: &mut Vec<String>) {
    // Động từ dẫn trung tính: bỏ được mà không mất nghĩa. Động từ biểu cảm
    // (quát, hô, cười) giữ lại vì nó mang sắc thái.
    const BLAND: &[&str] = &[
        "nói", "lên tiếng", "đáp", "đáp lời", "nói tiếp", "hỏi", "hỏi lại",
    ];
    let mut prev_prose: Option<String> = None;
    for seg in segments.iter_mut() {
        if seg.editable {
            prev_prose = Some(seg.text.to_lowercase());
            continue;
        }
        let Some(prose) = prev_prose.take() else { continue };
        let Some(colon) = seg.text.find(": \"") else { continue };
        let label = seg.text[..colon].to_string();
        let lower = label.to_lowercase();
        let Some(verb) = BLAND
            .iter()
            .find(|v| lower == **v || lower.ends_with(&format!(" {v}")))
        else {
            continue;
        };
        let subject = lower[..lower.len() - verb.len()].trim().to_string();
        if subject.is_empty() {
            continue;
        }
        let covered = prose.contains(&subject)
            || SUBJECT_HANDLES.iter().any(|(a, b)| {
                (subject == *a || subject == *b)
                    && (prose.contains(a) || prose.contains(b))
            });
        if !covered {
            continue;
        }
        let body = seg.text[colon + 3..].trim_end_matches('"').to_string();
        seg.text = format!("\"{body}\"");
        warnings.push(format!("bỏ nhãn thừa '{label}' sau câu kể"));
    }
}

/// Nối hai frame liền nhau thành một mạch: nếu frame sau mở lại đúng chủ thể
/// vừa dùng ở frame trước thì thay bằng đại từ (hoặc bỏ nhãn với tên riêng).
pub fn smooth_cross_frame(prev: &str, current: &str) -> (String, bool) {
    let prev_lower = prev.to_lowercase();
    let cur = current.trim_start();
    if cur.is_empty() || prev_lower.trim().is_empty() {
        return (current.to_string(), false);
    }

    // Nhãn vai: "Ông lão…", "Cô gái…", "Thanh niên…"
    for (handle, pronoun) in SUBJECT_HANDLES {
        let lower = cur.to_lowercase();
        if !lower.starts_with(handle) {
            continue;
        }
        let after = lower[handle.len()..].chars().next();
        if after.is_some_and(|c| c.is_alphanumeric()) {
            continue;
        }
        if prev_lower.contains(handle) && pronoun != handle {
            let rest: String = cur.chars().skip(handle.chars().count()).collect();
            return (
                capitalize_first(&format!("{pronoun} {}", rest.trim_start())),
                true,
            );
        }
    }

    // Tên riêng: chuỗi 2–4 từ viết hoa ở đầu câu.
    let words: Vec<&str> = cur.split_whitespace().collect();
    let mut name_words = 0usize;
    for word in words.iter().take(4) {
        let clean = word.trim_matches(|c: char| !c.is_alphanumeric());
        if clean.chars().next().is_some_and(|c| c.is_uppercase()) {
            name_words += 1;
        } else {
            break;
        }
    }
    if name_words >= 2 {
        let name = words[..name_words].join(" ");
        if prev_lower.contains(&name.to_lowercase()) {
            let rest = words[name_words..].join(" ");
            if !rest.is_empty() {
                return (capitalize_first(&rest), true);
            }
        }
    }

    (current.to_string(), false)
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
    let mut last_subject: Option<String> = None;
    let mut prev_speaker: Option<String> = None;
    let mut repeat = 0usize;

    let dup_ocr = ocr_duplicate_indices(frame);
    let dup_ocr_warn: Vec<usize> = dup_ocr.iter().copied().collect();
    for i in &dup_ocr_warn {
        warnings.push(format!("bỏ dòng OCR trùng nội dung (dòng {})", i));
    }

    if fb.beats.is_empty() {
        warnings.push("không có beat nào".to_string());
    }

    for (pos, beat) in fb.beats.iter().enumerate() {
        match beat {
            Beat::Prose { t } => {
                let mut text = if cfg.options.clean_prose {
                    clean_prose(t, &mut warnings)
                } else {
                    t.trim().to_string()
                };
                if text.is_empty() {
                    warnings.push("beat prose rỗng, đã bỏ".to_string());
                    continue;
                }
                // Prose chép lại thoại (writer liếc OCR): bỏ, TTS sẽ đọc trùng.
                {
                    let pn = norm_key(&text);
                    if pn.chars().count() >= 12 {
                        // So với MỌI dòng OCR (kể cả hộp hệ thống) — writer hay
                        // chép lại hộp nhiệm vụ/thương thành mà renderer cũng phát.
                        let dup_dialogue = frame.ocr_typed.iter().any(|o| {
                            let qn = norm_key(o.preferred_text());
                            if qn.chars().count() < 8 {
                                false
                            } else {
                                // Prose chứa trọn một dòng OCR (kể cả khi writer
                                // nối nhiều dòng lại) → TTS sẽ nghe trùng, bỏ.
                                if pn.len() <= qn.len() {
                                    qn.contains(&pn) && pn.chars().count() >= 15
                                } else {
                                    qn.chars().count() >= 15 && pn.contains(&qn)
                                }
                            }
                        });
                        if dup_dialogue {
                            warnings.push("bỏ prose trùng nội dung thoại".to_string());
                            continue;
                        }
                    }
                }
                if cfg.options.strip_color_appearance && has_appearance_token(&text) {
                    // Giữ mô tả nếu cảnh có từ hai người trở lên: đó có thể là
                    // thứ duy nhất phân biệt hai nhân vật cùng giới chưa có tên.
                    let people = person_head_count(&frame.visual_event);
                    if people >= 2 {
                        warnings.push("appearance_kept_for_disambiguation".to_string());
                    } else {
                        text = strip_leading_appearance(&text);
                        warnings.push("bỏ mô tả ngoại hình khỏi prose".to_string());
                        if text.trim().is_empty() {
                            continue;
                        }
                    }
                }
                // Câu dẫn cảnh chung chung ("Cô gái đứng trò chuyện trước điện cổ.")
                // không thêm thông tin; nếu câu thoại ngay sau đã có cue thì bỏ prose
                // để nhãn thoại giữ vai trò dẫn — đọc tự nhiên hơn.
                let cue_follows = matches!(fb.beats.get(pos + 1), Some(Beat::Quote { .. }));
                if cfg.options.drop_generic_lead && cue_follows && is_generic_scene_filler(&text) {
                    warnings.push(format!("bỏ câu dẫn cảnh chung chung: {text}"));
                    continue;
                }
                segments.push(Segment { text, editable: true });
            }
            Beat::Quote { i, cue } => {
                if dup_ocr.contains(i) {
                    used.insert(*i);
                    continue;
                }
                if let Some(text) = render_quote(
                    frame,
                    *i,
                    cue,
                    &mut used,
                    &mut warnings,
                    &mut last_subject,
                    &mut repeat,
                    &mut prev_speaker,
                    cfg,
                )
                {
                    segments.push(Segment { text, editable: false });
                }
            }
        }
    }

    // Bù mọi must-include chưa được tham chiếu, theo thứ tự nguồn.
    for (index, item) in frame.ocr_typed.iter().enumerate() {
        if cfg.options.fill_missing_ocr
            && item.is_must_include()
            && !used.contains(&index)
            && !dup_ocr.contains(&index)
        {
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

    // Làm mượt: trong một frame không lặp "Ông lão… Ông lão…".
    if cfg.options.smooth_subject {
        smooth_repeated_subjects(&mut segments, frame, &mut warnings);
    }
    if cfg.options.drop_redundant_label {
        drop_redundant_labels(&mut segments, &mut warnings);
    }

    // Ngân sách là mục tiêu mềm: luôn giữ ít nhất một câu kể nếu tổng vẫn dưới
    // trần TTS tuyệt đối; chỉ cắt/bỏ prose khi thật sự cần. Không cắt chữ nguồn.
    const ABSOLUTE_TTS_CAP: usize = 450;
    while cfg.options.budget && count_chars(&segments) > cfg.max_chars {
        let prose_positions: Vec<usize> = segments
            .iter()
            .enumerate()
            .filter(|(_, s)| s.editable && !s.text.is_empty())
            .map(|(i, _)| i)
            .collect();
        if prose_positions.is_empty() {
            break;
        }
        // Còn đúng một câu kể và vẫn dưới trần tuyệt đối → giữ, chấp nhận vượt nhẹ.
        if prose_positions.len() == 1 && count_chars(&segments) <= ABSOLUTE_TTS_CAP {
            warnings.push("vượt trần kỹ thuật để giữ câu kể".to_string());
            break;
        }
        let pos = *prose_positions.last().expect("not empty");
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

    // Không còn segment nào (OCR chỉ là dấu câu, quote bị bỏ): dùng hành động
    // evidence làm câu kể, không để frame rỗng mất tiếng.
    if cfg.options.empty_frame && segments.is_empty() {
        let fallback = clean_prose(&frame.visual_event, &mut warnings);
        if !fallback.is_empty() {
            warnings.push("frame không còn nội dung, dùng hành động evidence".to_string());
            segments.push(Segment { text: fallback, editable: true });
        }
    }

    let text = capitalize_first(&collapse_ws(
        &segments
            .iter()
            .map(|s| s.text.as_str())
            .collect::<Vec<_>>()
            .join(" "),
    ));

    let text = remove_bare_quote_duplicates(&text);

    // Thời lượng: thoại bắt buộc không bao giờ bị cắt, nên chỉ báo trạng thái.
    let total = text.chars().filter(|c| !c.is_whitespace()).count();
    let mandatory: usize = segments
        .iter()
        .filter(|s| !s.editable)
        .map(|s| s.text.chars().filter(|c| !c.is_whitespace()).count())
        .sum();
    let (duration_status, est_ms) = match cfg.budget_chars {
        Some(budget) if budget > 0 => {
            let status = if mandatory > budget {
                warnings.push("overflow_dialogue: thoại bắt buộc vượt ngân sách thời lượng".to_string());
                "overflow"
            } else if mandatory * 100 / budget > 80 {
                "tight"
            } else if total > budget {
                "tight"
            } else {
                "ok"
            };
            let est = if cfg.chars_per_sec > 0.0 {
                (total as f32 / cfg.chars_per_sec * 1000.0) as u64
            } else {
                0
            };
            (status.to_string(), est)
        }
        _ => ("unknown".to_string(), 0),
    };

    Rendered { text, warnings, duration_status, est_ms }
}

fn lowercase_first(text: &str) -> String {
    let mut chars = text.chars();
    match chars.next() {
        Some(first) => first.to_lowercase().collect::<String>() + chars.as_str(),
        None => String::new(),
    }
}

/// Xoá bản "trần" của câu thoại khi nó vừa nằm trong ngoặc kép vừa xuất hiện
/// lặp bên ngoài (hộp hệ thống + writer chép lại) — giữ bản trong ngoặc kép.
pub fn remove_bare_quote_duplicates(text: &str) -> String {
    let parts: Vec<&str> = text.split('"').collect();
    if parts.len() < 3 {
        return text.to_string();
    }
    let mut quoted_inners: Vec<String> = Vec::new();
    for (i, part) in parts.iter().enumerate() {
        if i % 2 == 1 && part.chars().filter(|c| c.is_alphanumeric()).count() >= 15 {
            quoted_inners.push(norm_key(part));
        }
    }
    if quoted_inners.is_empty() {
        return text.to_string();
    }
    let mut out: Vec<String> = Vec::new();
    for (i, part) in parts.iter().enumerate() {
        if i % 2 == 1 {
            out.push(format!("\"{}\"", part));
            continue;
        }
        let mut seg = part.to_string();
        loop {
            let mut removed = false;
            let sentences: Vec<String> = seg
                .clone()
                .split_inclusive(|c| c == '.' || c == '!' || c == '?')
                .map(str::to_string)
                .collect();
            for sentence in &sentences {
                let sn = norm_key(sentence);
                let alnum = sn.chars().filter(|c| c.is_alphanumeric()).count();
                if alnum >= 4
                    && quoted_inners
                        .iter()
                        .any(|inner| inner.contains(&sn) || sn.contains(inner.as_str()))
                {
                    seg = seg.replace(sentence.as_str(), "");
                    removed = true;
                    break;
                }
            }
            if !removed {
                break;
            }
        }
        out.push(seg);
    }
    let joined = out.join("");
    collapse_ws(&joined)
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
    last_subject: &mut Option<String>,
    repeat: &mut usize,
    prev_speaker: &mut Option<String>,
    cfg: &RenderConfig,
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
    let mut subject_used: Option<String> = None;
    let mut prefix = if cue.is_empty() {
        None
    } else if cue.contains('"') {
        warnings.push(format!("cue của quote index {index} chứa ngoặc kép, đã bỏ"));
        None
    } else if has_appearance_token(&cue) {
        // Người nghe không thấy ảnh: nhãn ngoại hình ("cô gái tóc vàng",
        // "thanh niên áo đen") làm lệch hình dung. Dùng vai chung/đại từ thay thế.
        warnings.push(format!(
            "cue của quote index {index} chứa ngoại hình, đã bỏ cue"
        ));
        None
    } else {
        match (name.as_deref(), parsed) {
            (Some(name), Some((_, verb))) => {
                subject_used = Some(name.to_string());
                Some(format!("{name} {}", lowercase_first(&verb)))
            }
            (None, Some((Some(subject), verb))) => {
                subject_used = Some(subject.clone());
                Some(format!("{subject} {}", lowercase_first(&verb)))
            }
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
    // Chống lặp chủ thể trong CÙNG frame: lần 2 đổi đại từ, lần 3 bỏ nhãn.
    if let (Some(subject), Some(current)) = (subject_used.as_deref(), prefix.clone()) {
        if last_subject.as_deref() == Some(subject) {
            *repeat += 1;
            if *repeat == 1 {
                if let Some(pronoun) = pronoun_for(subject) {
                    let verb = current
                        .strip_prefix(subject)
                        .map(str::trim)
                        .unwrap_or("nói");
                    prefix = Some(format!("{pronoun} {verb}"));
                    warnings.push(format!(
                        "đổi nhãn lặp '{subject}' thành '{pronoun}' trong frame"
                    ));
                } else {
                    prefix = None;
                    warnings.push(format!("bỏ nhãn lặp '{subject}' trong frame"));
                }
            } else {
                prefix = None;
                warnings.push(format!("bỏ nhãn lặp '{subject}' trong frame"));
            }
        } else {
            *repeat = 0;
            *last_subject = Some(subject.to_string());
        }
    }
    if !cfg.options.label_quote {
        prefix = None;
    }
    // Đổi người nói trong cùng frame mà model bỏ cue: người nghe sẽ tưởng vẫn
    // là người cũ. Chỉ tự gắn nhãn khi danh tính đã xác nhận (không đoán giới).
    if cfg.options.relabel_on_speaker_change && prefix.is_none() && item.kind == "dialogue" {
        if let Some(name) = name.as_deref() {
            if prev_speaker.as_deref() != Some(name) {
                prefix = Some(format!("{name} nói"));
                warnings.push(format!("quote index {index} thiếu nhãn, đã thêm '{name} nói'"));
            }
        }
    }
    if name.is_some() {
        *prev_speaker = name.clone();
    }

    // Nhãn đứng sau câu kể đã kết thúc bằng dấu chấm nên phải viết hoa.
    let prefix = prefix.map(|p| capitalize_first(&p));

    Some(match prefix {
        Some(prefix) => format!("{prefix}: \"{}\"", item.preferred_text()),
        None if item.kind == "inner_thought" => format!("Thầm nghĩ: \"{}\"", item.preferred_text()),
        None => format!("\"{}\"", item.preferred_text()),
    })
}

/// Đại từ thay cho nhãn lặp trong cùng frame; None = bỏ nhãn.
fn pronoun_for(subject: &str) -> Option<&'static str> {
    let s = subject.to_lowercase();
    if s.contains("cô") || s.contains("nàng") || s.contains("bà") || s.contains("nữ") {
        Some("nàng")
    } else if s.contains("ông") || s.contains("thanh niên") || s.contains("hắn") || s.contains("gã")
        || s.contains("lão") || s.contains("nam")
    {
        Some("hắn")
    } else {
        None
    }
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
        // Cho phép nhãn kèm ngoại hình ngắn ("cô gái tóc đỏ", "kẻ sừng đen")
        // để phân biệt người chưa có tên; render_quote kiểm ngoại hình đó có
        // trong evidence hay không.
        let clean = subject.split_whitespace().count() <= 6
            && !subject.chars().any(|c| c.is_ascii_digit());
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
        RenderConfig { max_chars: max, ..Default::default() }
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
    fn redundant_label_after_prose_dropped() {
        let f = frame(vec![item("Những đáp án này, có lẽ chỉ có cường giả mới biết.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![
                prose("Ông lão nhắm mắt, vuốt râu trầm tư."),
                quote(0, "ông ta lên tiếng"),
            ]),
            &cfg(10_000),
        );
        assert_eq!(
            out.text,
            "Ông lão nhắm mắt, vuốt râu trầm tư. \"Những đáp án này, có lẽ chỉ có cường giả mới biết.\""
        );
        assert!(out.warnings.iter().any(|w| w.contains("bỏ nhãn thừa")));
    }

    #[test]
    fn expressive_cue_kept_after_prose() {
        let f = frame(vec![item("Cút đi!", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![prose("Ông lão đập bàn."), quote(0, "ông ta quát")]),
            &cfg(10_000),
        );
        assert!(out.text.contains("Ông ta quát: \"Cút đi!\""), "{}", out.text);
    }

    #[test]
    fn second_speaker_without_cue_gets_confirmed_label() {
        let mut f = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        f.speaker_meta = vec![
            SpeakerNote { index: 0, name: "Quân".into(), status: "confirmed".into(), ..Default::default() },
            SpeakerNote { index: 1, name: "Lâm".into(), status: "confirmed".into(), ..Default::default() },
        ];
        let out = render(&f, &beats(vec![quote(0, "nói"), quote(1, "")]), &cfg(10_000));
        assert_eq!(out.text, "Quân nói: \"Một.\" Lâm nói: \"Hai.\"");
    }

    #[test]
    fn appearance_label_dropped_even_when_evidence_describes_it() {
        let mut f = frame(vec![item("Đứng lại.", "dialogue")]);
        f.visual_event = "Cô gái tóc đỏ chắn trước cổng.".into();
        let out = render(&f, &beats(vec![quote(0, "cô gái tóc đỏ nói")]), &cfg(10_000));
        assert_eq!(out.text, "\"Đứng lại.\"");
        assert!(out.warnings.iter().any(|w| w.contains("chứa ngoại hình")));
    }

    #[test]
    fn leading_appearance_stripped_from_prose() {
        let f = frame(vec![item("Đứng lại.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![prose("Thanh niên áo đen bước tới."), quote(0, "nói")]),
            &cfg(10_000),
        );
        assert_eq!(out.text, "Thanh niên bước tới. \"Đứng lại.\"");
        assert!(out.warnings.iter().any(|w| w.contains("bỏ mô tả ngoại hình")));
    }

    #[test]
    fn appearance_label_dropped_when_speaker_has_name() {
        let mut f = frame(vec![item("Đi.", "dialogue")]);
        f.visual_event = "Cô gái tóc đỏ đứng đó.".into();
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Giang Sở Sở".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let out = render(&f, &beats(vec![quote(0, "cô gái tóc đỏ nói")]), &cfg(10_000));
        assert_eq!(out.text, "Giang Sở Sở nói: \"Đi.\"");
    }

    #[test]
    fn capitalized_cue_verb_is_lowercased_after_name() {
        let mut f = frame(vec![item("Chuyện này…", "dialogue")]);
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Cố Trường Ca".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let out = render(&f, &beats(vec![quote(0, "Nói")]), &cfg(10_000));
        assert_eq!(out.text, "Cố Trường Ca nói: \"Chuyện này…\"");
    }

    #[test]
    fn duration_budget_reports_tight_and_overflow() {
        let f = frame(vec![item("Một câu thoại rất dài để vượt ngân sách thời lượng.", "dialogue")]);
        let fb = beats(vec![quote(0, "")]);
        let cfg = RenderConfig { max_chars: 180, budget_chars: Some(10), chars_per_sec: 12.0, ..Default::default() };
        let out = render(&f, &fb, &cfg);
        assert_eq!(out.duration_status, "overflow");
        assert!(out.warnings.iter().any(|w| w.contains("overflow_dialogue")));
        assert!(out.est_ms > 0);
    }

    #[test]
    fn budget_status_ok_when_within() {
        let f = frame(vec![item("Đi.", "dialogue")]);
        let fb = beats(vec![prose("Hắn bước."), quote(0, "")]);
        let cfg = RenderConfig { max_chars: 180, budget_chars: Some(500), chars_per_sec: 10.0, ..Default::default() };
        let out = render(&f, &fb, &cfg);
        assert_eq!(out.duration_status, "ok");
    }

    #[test]
    fn cross_frame_repeats_generic_handle_as_pronoun() {
        let (out, changed) = smooth_cross_frame("Ông lão nhắm mắt.", "Ông lão đáp: \"Đi.\"");
        assert!(changed);
        assert_eq!(out, "Ông ta đáp: \"Đi.\"");
    }

    #[test]
    fn cross_frame_drops_repeated_proper_name() {
        let (out, changed) = smooth_cross_frame(
            "Cố Trường Ca nói: \"Chuyện này…\"",
            "Cố Trường Ca đứng dậy.",
        );
        assert!(changed);
        assert_eq!(out, "Đứng dậy.");
    }

    #[test]
    fn cross_frame_keeps_new_subject() {
        let (out, changed) = smooth_cross_frame("Ông lão nhắm mắt.", "Cô gái bước vào.");
        assert!(!changed);
        assert_eq!(out, "Cô gái bước vào.");
    }

    #[test]
    fn real_f121_text_is_cleaned() {
        let t = "Quân Thường Tiếu liếc mắt sắc bén. Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết đệ tử Linh Tuyền Tông khiêu khích không trên bốn người. \"Đinh! Nhiệm vụ phụ kích hoạt!\" \"Giải quyết đệ tử Linh Tuyền Tông khiêu khích không trên bốn người\"";
        let out = remove_bare_quote_duplicates(t);
        let key = "Nhiệm vụ phụ kích hoạt";
        assert_eq!(out.matches(key).count(), 1, "OUT: {}", out);
    }

    #[test]
    fn bare_duplicate_of_quoted_sentence_is_removed() {
        let t = "Bảng hiện lên. Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết một trên bốn. \"Đinh! Nhiệm vụ phụ kích hoạt!\" \"Giải quyết một trên bốn!\"";
        let out = remove_bare_quote_duplicates(t);
        let key = "Nhiệm vụ phụ kích hoạt";
        assert_eq!(out.matches(key).count(), 1, "{}", out);
    }

    #[test]
    fn prose_copying_system_box_is_dropped() {
        let f = frame(vec![
            item("Đinh! Nhiệm vụ phụ kích hoạt!", "system"),
            item("Giải quyết đệ tử Linh Tuyền Tông khiêu khích không trên bốn người", "system"),
        ]);
        let out = render(
            &f,
            &beats(vec![
                prose("Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết đệ tử Linh Tuyền Tông khiêu khích không trên bốn người."),
                quote(0, ""),
                quote(1, ""),
            ]),
            &cfg(10_000),
        );
        assert_eq!(out.text.matches("Nhiệm vụ phụ").count(), 1, "{}", out.text);
    }

    #[test]
    fn prose_copying_dialogue_is_dropped() {
        let f = frame(vec![
            item("Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết một trên bốn.", "narration"),
            item("Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết một trên bốn!", "dialogue"),
        ]);
        let out = render(
            &f,
            &beats(vec![
                prose("Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết một trên bốn."),
                quote(1, ""),
            ]),
            &cfg(10_000),
        );
        assert_eq!(out.text.matches("Nhiệm vụ phụ").count(), 1, "{}", out.text);
    }

    #[test]
    fn narration_box_with_punctuation_diff_still_dropped() {
        let f = frame(vec![
            item("Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết một trên bốn.", "narration"),
            item("Đinh! Nhiệm vụ phụ kích hoạt! Giải quyết một trên bốn!", "dialogue"),
        ]);
        let out = render(&f, &beats(vec![quote(0, ""), quote(1, "")]), &cfg(10_000));
        assert_eq!(out.text.matches("Nhiệm vụ phụ").count(), 1, "{}", out.text);
    }

    #[test]
    fn narration_box_containing_dialogue_text_is_dropped() {
        let f = frame(vec![
            item("Sơ Phẩm Liệu Thương Đan Mua một điểm", "narration"),
            item("Sơ Phẩm Liệu Thương Đan", "dialogue"),
        ]);
        let out = render(&f, &beats(vec![quote(0, ""), quote(1, "")]), &cfg(10_000));
        assert_eq!(out.text.matches("Sơ Phẩm Liệu Thương Đan").count(), 1, "{}", out.text);
    }

    #[test]
    fn narration_box_duplicating_dialogue_is_dropped() {
        let f = frame(vec![
            item("Đinh! Nhiệm vụ phụ kích hoạt!", "narration"),
            item("Đinh! Nhiệm vụ phụ kích hoạt!", "dialogue"),
        ]);
        let out = render(&f, &beats(vec![quote(0, ""), quote(1, "")]), &cfg(10_000));
        assert_eq!(out.text.matches("Đinh! Nhiệm vụ phụ kích hoạt!").count(), 1, "{}", out.text);
        assert!(out.warnings.iter().any(|w| w.contains("trùng nội dung")));
    }

    #[test]
    fn punctuation_only_frame_falls_back_to_evidence_action() {
        let mut f = frame(vec![item("…", "dialogue")]);
        f.visual_event = "Hai người đối mặt trong mưa.".into();
        let out = render(&f, &beats(vec![quote(0, "")]), &cfg(10_000));
        assert_eq!(out.text, "Hai người đối mặt trong mưa.");
    }

    #[test]
    fn generic_scene_filler_dropped_when_quote_has_cue() {
        let mut f = frame(vec![item("TRUNG PHƯƠNG TIÊN VỰC SAO?", "dialogue")]);
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Lâm Uyển".to_string(),
            status: "confirmed".to_string(),
            ..Default::default()
        }];
        let out = render(
            &f,
            &beats(vec![
                prose("Cô gái đứng trò chuyện trước điện cổ."),
                quote(0, "nói"),
            ]),
            &cfg(10_000),
        );
        assert_eq!(out.text, "Lâm Uyển nói: \"TRUNG PHƯƠNG TIÊN VỰC SAO?\"");
        assert!(out.warnings.iter().any(|w| w.contains("dẫn cảnh")));
    }

    #[test]
    fn concrete_prose_kept_even_when_quote_has_cue() {
        let f = frame(vec![item("Đi mau!", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![prose("Kiếm quang lóe sau điện."), quote(0, "nói")]),
            &cfg(10_000),
        );
        assert!(out.text.contains("Kiếm quang lóe sau điện."), "{}", out.text);
        assert!(!out.warnings.iter().any(|w| w.contains("dẫn cảnh")));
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
    fn budget_keeps_one_prose_under_absolute_cap() {
        let f = frame(vec![item("Ta sẽ giết ngươi.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![prose("Một đoạn kể rất dài về khung cảnh"), quote(0, "")]),
            &cfg(5),
        );
        // Chất lượng ưu tiên: vẫn giữ câu kể khi tổng dưới trần TTS tuyệt đối.
        assert!(out.text.contains("Một đoạn kể rất dài"), "{}", out.text);
        assert!(out.text.ends_with("\"Ta sẽ giết ngươi.\""), "{}", out.text);
        assert!(
            out.warnings.iter().any(|w| w.contains("giữ câu kể")),
            "{:?}",
            out.warnings
        );
    }

    #[test]
    fn adverb_subject_cue_is_dropped() {
        let f = frame(vec![item("Hả?!", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, "hốt hoảng hô")]), &cfg(200));
        assert_eq!(out.text, "\"Hả?!\"");
    }

    #[test]
    fn repeated_subject_across_prose_and_label_is_smoothed() {
        let f = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![
                prose("Ông lão nhắm mắt, khẽ vuốt chòm râu dài."),
                quote(0, "ông lão trầm giọng"),
                quote(1, "ông lão nói"),
            ]),
            &cfg(10_000),
        );
        assert!(out.text.contains("Ông ta trầm giọng"), "{}", out.text);
        assert_eq!(out.text.matches("Ông lão").count(), 1, "{}", out.text);
    }

    #[test]
    fn repeated_subject_becomes_pronoun_then_bare() {
        let f = frame(vec![
            item("Một.", "dialogue"),
            item("Hai.", "dialogue"),
            item("Ba.", "dialogue"),
        ]);
        let out = render(
            &f,
            &beats(vec![
                quote(0, "ông lão nói"),
                quote(1, "ông lão nói"),
                quote(2, "ông lão nói"),
            ]),
            &cfg(10_000),
        );
        assert!(out.text.contains("Ông lão nói: \"Một.\""), "{}", out.text);
        assert!(out.text.contains("Hắn nói: \"Hai.\""), "{}", out.text);
        assert!(out.text.contains("\"Ba.\""), "{}", out.text);
        assert!(!out.text.matches("Ông lão").count().gt(&1), "{}", out.text);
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
    }

    #[test]
    fn budget_shortens_long_prose_before_dropping_it() {
        let f = frame(vec![item("Ta sẽ giết ngươi.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![
                prose("Trời tối dần trên chiến trường đầy khói lửa và tiếng gào thét"),
                prose("Gió lạnh thổi qua đống đổ nát của tòa thành cổ kính"),
                quote(0, ""),
            ]),
            &cfg(40),
        );
        assert!(out.text.ends_with("\"Ta sẽ giết ngươi.\""), "{}", out.text);
        assert!(!out.text.starts_with('"'), "prose phải còn: {}", out.text);
        assert!(
            out.warnings
                .iter()
                .any(|w| w.contains("rút gọn prose") || w.contains("bỏ beat prose")),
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
