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
    /// Cho phép mô tả ngoại hình ở frame xuất hiện đầu tiên của nhân vật.
    pub allow_appearance: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct RenderOptions {
    pub clean_prose: bool,
    pub drop_generic_lead: bool,
    pub drop_unlinked_setup_prose: bool,
    pub label_quote: bool,
    pub fill_missing_ocr: bool,
    pub smooth_subject: bool,
    pub drop_redundant_label: bool,
    pub relabel_on_speaker_change: bool,
    pub strip_color_appearance: bool,
    pub budget: bool,
    pub empty_frame: bool,
    /// Giữ nhãn khi người nói đổi giữa hai quote liền nhau (chỉ áp ở render_planned).
    /// Mặc định false = hành vi cũ.
    pub preserve_speaker_change: bool,
    /// Dùng "stable handle" (nhãn vai ổn định) khi chưa có tên confirmed.
    /// Mặc định false = hành vi cũ (chỉ đọc tên confirmed). `render_planned` bật cờ này.
    pub stable_handle_labels: bool,
    /// Tách caption/địa danh/thời gian/sfx khỏi lời thoại: chèn dấu kết câu khi caption
    /// đứng ngay trước một segment khác, không để "ĐỊA DANH Tiếng hô…".
    /// Mặc định false = hành vi cũ. `render_planned` bật cờ này.
    pub separate_captions: bool,
}

impl Default for RenderOptions {
    fn default() -> Self {
        Self {
            clean_prose: true,
            drop_generic_lead: true,
            drop_unlinked_setup_prose: true,
            label_quote: true,
            fill_missing_ocr: true,
            smooth_subject: true,
            drop_redundant_label: true,
            relabel_on_speaker_change: true,
            strip_color_appearance: true,
            budget: true,
            empty_frame: true,
            preserve_speaker_change: false,
            stable_handle_labels: false,
            separate_captions: false,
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
            allow_appearance: false,
        }
    }
}

pub struct Rendered {
    pub has_prose: bool,
    /// Bản đọc cho TTS ở hành vi cũ (giữ nguyên để engine đang chạy không đổi output).
    /// Bằng `raw_text`.
    pub text: String,
    /// Bản bảo toàn dữ liệu nguồn (chỉ gộp khoảng trắng, chèn dấu kết câu cho caption).
    pub raw_text: String,
    /// Bản chuẩn hoá cho TTS: khoảng trắng, dấu ba chấm, dấu câu lặp. Không đổi nghĩa.
    pub tts_text: String,
    pub warnings: Vec<String>,
    /// ok | tight | overflow — chỉ tính khi có budget_chars.
    pub duration_status: String,
    pub est_ms: u64,
    /// Disposition của MỌI OCR id trong frame (kể cả dòng không được đọc).
    pub ocr_dispositions: Vec<OcrDisposition>,
    /// Index OCR là lời thoại nhưng không resolve được người nói.
    pub unresolved_speakers: Vec<usize>,
    /// Tỉ lệ quote đọc được có attribution trong metadata (0..1).
    pub speaker_metadata_coverage: f32,
    /// Tỉ lệ quote có nhãn người nói được đọc thành tiếng.
    pub spoken_label_coverage: f32,
    /// Tỉ lệ lượt ĐỔI người nói có nhãn đọc thành tiếng.
    pub speaker_change_label_coverage: f32,
}

/// Disposition của một OCR id theo SPEC §19.2.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OcrDisposition {
    pub index: usize,
    pub kind: String,
    /// speech | inner_thought | offscreen_speech | narrator_caption | location_caption |
    /// time_caption | sound_effect | decorative_text | unknown
    pub dialogue_type: String,
    /// rendered_as_dialogue | rendered_as_caption | rendered_as_narration |
    /// excluded_with_reason | duplicate_with_evidence | unresolved
    pub disposition: String,
    pub reason: String,
}

/// Loại chữ của một OCR id theo SPEC §19.2 (chuẩn hoá từ `kind`).
pub fn dialogue_type(kind: &str) -> &'static str {
    match kind.trim().to_lowercase().as_str() {
        "dialogue" | "speech" => "speech",
        "inner_thought" | "thought" => "inner_thought",
        "offscreen_speech" | "offscreen" => "offscreen_speech",
        "narration" | "system" | "narrator_caption" | "caption" => "narrator_caption",
        "location" | "location_caption" => "location_caption",
        "time" | "time_caption" => "time_caption",
        "sfx" | "sound_effect" => "sound_effect",
        "decorative" | "decorative_text" => "decorative_text",
        _ => "unknown",
    }
}

/// Người nói đã resolve cho một OCR id, kèm mức ưu tiên theo SPEC §19.1.
#[derive(Debug, Clone, PartialEq)]
pub struct ResolvedSpeaker {
    /// Nhãn đọc thành tiếng.
    pub label: String,
    /// true = danh tính đã xác nhận (display name / contextual name confirmed).
    pub confirmed: bool,
    /// display_name | contextual_name | handle | generic_role
    pub level: &'static str,
}

/// Metadata kế hoạch của Story Director cho một frame (Call 2).
/// `role` là chuỗi canonical (ESTABLISHING/DIALOGUE/ACTION/REACTION/TRANSITION/
/// REVEAL/CLIMAX/COMEDY/CONTINUATION/SILENT); chấp nhận cả snake_case.
#[derive(Debug, Clone, Default)]
pub struct FramePlanMeta {
    pub role: Option<String>,
    pub scene_id: String,
    pub event_id: String,
    /// Ý nghĩa frame do Director chốt — dùng thay prose tư thế vô nghĩa.
    pub core_message: String,
    /// Cho phép frame im lặng (SILENT/CONTINUATION) không có lời kể.
    pub allow_empty: bool,
}

impl FramePlanMeta {
    pub fn with_role(role: &str) -> Self {
        Self {
            role: Some(role.to_string()),
            ..Default::default()
        }
    }

    pub fn role(&self) -> Option<&'static str> {
        self.role.as_deref().and_then(canonical_role)
    }
}

/// Chuẩn hoá `frame_role` về SCREAMING_SNAKE. Lạ -> None.
pub fn canonical_role(raw: &str) -> Option<&'static str> {
    let normalized = raw
        .trim()
        .to_ascii_uppercase()
        .replace([' ', '-'], "_");
    Some(match normalized.as_str() {
        "ESTABLISHING" => "ESTABLISHING",
        "DIALOGUE" => "DIALOGUE",
        "ACTION" => "ACTION",
        "REACTION" => "REACTION",
        "TRANSITION" => "TRANSITION",
        "REVEAL" => "REVEAL",
        "CLIMAX" => "CLIMAX",
        "COMEDY" => "COMEDY",
        "CONTINUATION" => "CONTINUATION",
        "SILENT" => "SILENT",
        _ => return None,
    })
}

/// Số câu kể tối đa cho một frame_role. Role lạ/không có -> 1 (hành vi cũ).
pub fn prose_budget(role: &str) -> usize {
    match canonical_role(role) {
        Some("SILENT") => 0,
        Some("COMEDY") | Some("REVEAL") | Some("CLIMAX") => 2,
        _ => 1,
    }
}

fn is_transition_role(role: &str) -> bool {
    matches!(
        canonical_role(role),
        Some("SILENT") | Some("CONTINUATION") | Some("TRANSITION")
    )
}

/// Động từ dẫn thoại được phép đứng trước dấu hai chấm.
/// "vọng": writer prompt buộc người nói ngoài khung mở bằng "tiếng … vọng ra"
/// (beats_writer::system_prompt_v2), nên phải nằm trong bảng này.
const CUE_VERBS: &[&str] = &[
    "nói", "hỏi", "đáp", "lên tiếng", "quát", "hô", "gọi", "thầm nghĩ", "thầm nhủ", "cười",
    "đáp lời", "khẽ nói", "trầm giọng", "thốt lên", "nói tiếp", "hỏi lại", "cười nói", "vọng",
    "tiết lộ", "lẩm bẩm", "mỉa mai", "nhếch mép", "cất lời", "thở dài", "cười nhạt", "buông lời",
    "châm chọc", "chế giễu", "hét", "gào", "rít", "thét",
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
    for (pos, (_, _, key)) in items.iter().enumerate() {
        groups.entry(key.clone()).or_default().push(pos);
    }
    for (_, members) in &groups {
        let has_quote = members.iter().any(|pos| !items[*pos].1);
        for pos in members {
            let (orig_i, plain, _) = items[*pos];
            // Lời thoại/suy nghĩ KHÔNG BAO GIỜ bị dedupe theo string equality:
            // hai OCR id khác nhau cùng nội dung có thể là lời lặp có chủ đích
            // (SPEC §19.3, regression F35/F38). Chỉ hộp dẫn (plain) mới bị gộp.
            if is_quote_kind(&frame.ocr_typed[orig_i].kind) {
                continue;
            }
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
        if is_quote_kind(&frame.ocr_typed[*i].kind) {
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
    matches!(
        dialogue_type(kind),
        "speech" | "inner_thought" | "offscreen_speech"
    )
}

/// Kind đã được phát nguyên văn (không gắn speaker, không bọc ngoặc) ở hành vi cũ.
fn is_plain_kind(kind: &str) -> bool {
    matches!(kind, "narration" | "system")
}

/// Nhóm chữ KHÔNG phải lời nói, phát nguyên văn và không bao giờ gắn speaker.
/// Dùng ở render_planned để không xoá nội dung có nghĩa (caption/location/sfx).
fn is_verbatim_kind(kind: &str) -> bool {
    matches!(
        dialogue_type(kind),
        "narrator_caption" | "location_caption" | "time_caption" | "sound_effect" | "decorative_text"
    )
}

/// Caption thuần (địa danh/thời gian/nhãn dẫn) — cần tách khỏi lời thoại.
fn is_caption_type(kind: &str) -> bool {
    matches!(
        dialogue_type(kind),
        "location_caption" | "time_caption" | "narrator_caption" | "sound_effect" | "decorative_text"
    )
}

fn has_appearance_token(text: &str) -> bool {
    let lower = text.to_lowercase();
    lower
        .split(|c: char| !c.is_alphanumeric())
        .any(|word| APPEARANCE_TOKENS.contains(&word))
}

fn normalize_cue(raw: &str) -> String {
    let cleaned = raw
        .trim()
        .trim_end_matches(|c: char| c == ':' || c == ',' || c == '.')
        .trim();
    // Model hay lặp từ ("cười cười", "khẽ khẽ") — TTS đọc rất xấu.
    let mut words: Vec<&str> = Vec::new();
    for word in cleaned.split_whitespace() {
        if words
            .last()
            .is_some_and(|last| last.eq_ignore_ascii_case(word))
        {
            continue;
        }
        words.push(word);
    }
    words.join(" ")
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

/// Công khai hoá người nói theo index OCR cho Director/bench (cùng một nguồn sự thật).
/// Chỉ trả tên khi danh tính đã xác nhận; index không tồn tại -> None.
pub fn speaker_for_index(frame: &FrameEvidence, index: usize) -> Option<String> {
    speaker_for(frame, index)
}

/// Vai chung suy từ nhãn mô tả (tuổi/giới) — bảng token tất định, không đoán danh tính.
/// Chỉ dùng khi chưa có tên confirmed (SPEC §19.1 mức 4).
fn generic_role_from_handle(handle: &str) -> Option<&'static str> {
    let lower = handle.trim().to_lowercase();
    if lower.is_empty() {
        return None;
    }
    let words: Vec<&str> = lower
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect();
    let has = |needles: &[&str]| {
        words.iter().any(|w| needles.contains(w))
            || needles
                .iter()
                .any(|n| n.contains(' ') && lower.contains(n))
    };
    if lower.contains("đàn bà") || has(&["bà", "mụ"]) {
        return Some("bà lão");
    }
    if has(&["cô", "nữ", "gái", "nàng"]) {
        return Some("cô gái");
    }
    if lower.contains("đàn ông") {
        return Some("người đàn ông");
    }
    if has(&["ông", "lão", "già", "râu", "bạc"]) {
        return Some("ông lão");
    }
    if has(&["thanh niên", "nam", "chàng", "gã", "cậu", "trai"]) {
        return Some("thanh niên");
    }
    None
}

fn is_generic_role_label(label: &str) -> bool {
    matches!(
        label,
        "ông lão" | "bà lão" | "cô gái" | "thanh niên" | "người đàn ông" | "kẻ lạ"
    )
}

/// Nhãn "stable handle" từ một mô tả chưa xác nhận. Trả None khi nhãn là ID kỹ thuật,
/// trạng thái rỗng, hoặc mô tả ngoại hình không suy được vai (không đọc tóc/áo/màu).
fn stable_handle_label(raw: &str) -> Option<String> {
    let t = raw.trim();
    if t.is_empty() || speaker_lock::is_unknown(t) || speaker_lock::looks_like_raw_id(t) {
        return None;
    }
    if t.to_lowercase().contains("tông chủ") {
        return Some("vị tông chủ".to_string());
    }
    if speaker_lock::is_generic_handle(t) {
        return Some(t.to_lowercase());
    }
    // Ngoại hình không bao giờ là cách gọi: hạ về vai tuổi/giới nếu suy được.
    if speaker_lock::is_appearance_name(t) || has_appearance_token(t) {
        return generic_role_from_handle(t).map(str::to_string);
    }
    if speaker_lock::is_descriptor_label(t) {
        return Some(t.to_lowercase());
    }
    // Tên/biệt danh chưa xác nhận nhưng ổn định → dùng làm handle, không nhận là danh tính.
    Some(t.to_string())
}

/// Resolve người nói cho mọi OCR là lời thoại theo thứ tự ưu tiên SPEC §19.1:
/// display name confirmed > contextual name confirmed > stable handle > generic role.
///
/// `allow_handle = false` giữ đúng hành vi cũ: chỉ trả tên confirmed.
fn resolve_speakers(frame: &FrameEvidence, allow_handle: bool) -> HashMap<usize, ResolvedSpeaker> {
    let mut out: HashMap<usize, ResolvedSpeaker> = HashMap::new();
    for (index, item) in frame.ocr_typed.iter().enumerate() {
        if !is_quote_kind(&item.kind) {
            continue;
        }
        if let Some(name) = speaker_for(frame, index) {
            out.insert(
                index,
                ResolvedSpeaker {
                    label: name,
                    confirmed: true,
                    level: "display_name",
                },
            );
            continue;
        }
        if !allow_handle {
            continue;
        }
        let raw = frame
            .speaker_meta
            .iter()
            .find(|n| n.index == index)
            .map(|n| n.name.trim().to_string())
            .filter(|s| !s.is_empty())
            .or_else(|| {
                let sid = item.speaker_id.trim();
                if sid.is_empty()
                    || speaker_lock::is_unknown(sid)
                    || speaker_lock::looks_like_raw_id(sid)
                {
                    None
                } else {
                    Some(sid.to_string())
                }
            });
        let Some(raw) = raw else { continue };
        if let Some(label) = stable_handle_label(&raw) {
            let level = if is_generic_role_label(&label) {
                "generic_role"
            } else {
                "handle"
            };
            out.insert(
                index,
                ResolvedSpeaker {
                    label,
                    confirmed: false,
                    level,
                },
            );
        }
    }
    out
}

/// Model đôi khi dán nhãn kỹ thuật vào prose ("Lược chủ ngữ: ..."). Đây là
/// nhãn cho người đọc prompt, không phải lời kể; TTS sẽ đọc nguyên xi.
fn strip_meta_label(raw: &str, warnings: &mut Vec<String>) -> String {
    const PREFIXES: &[&str] = &[
        "lược chủ ngữ",
        "chủ ngữ",
        "câu",
        "diễn giải",
        "ghi chú",
        "lời kể",
        "miêu tả",
    ];
    let trimmed = raw.trim_start();
    let Some(colon) = trimmed.find([':', '：']) else {
        return raw.to_string();
    };
    if colon == 0 || colon > 24 {
        return raw.to_string();
    }
    let prefix = trimmed[..colon].trim().to_lowercase();
    if !PREFIXES.contains(&prefix.as_str()) {
        return raw.to_string();
    }
    let rest = trimmed[colon..]
        .trim_start_matches(|c| c == ':' || c == '：')
        .trim();
    if rest.is_empty() {
        return raw.to_string();
    }
    warnings.push(format!("bỏ nhãn kỹ thuật '{prefix}:' khỏi prose"));
    rest.to_string()
}

/// Bỏ mệnh đề mục đích/động cơ ở cuối câu khi evidence không hề có mục đích
/// (SPEC §17.1, regression F43: "lùi lại để giữ khoảng cách").
///
/// Chỉ chặn các động cơ tâm lý/chiến thuật không nhìn thấy được, không đụng
/// mệnh đề mục đích cụ thể ("để chắn đường") vì đó là hành động quan sát được.
fn strip_unsupported_motive(text: &str, evidence: &str, warnings: &mut Vec<String>) -> String {
    const MENTAL_MOTIVES: &[&str] = &[
        "giữ khoảng cách",
        "đề phòng",
        "phòng thủ",
        "giữ thế phòng thủ",
        "thăm dò",
        "che giấu",
        "khiêu khích",
        "gây chú ý",
        "thử thách",
        "tính toán",
        "do dự",
    ];
    let ev = evidence.to_lowercase();
    let lower = text.to_lowercase();
    for sep in [", để ", " để ", ", nhằm ", " nhằm "] {
        let Some(pos) = lower.rfind(sep) else {
            continue;
        };
        let clause = &lower[pos..];
        let Some(motive) = MENTAL_MOTIVES.iter().find(|m| clause.contains(**m)) else {
            continue;
        };
        if ev.contains(motive) {
            return text.to_string();
        }
        if pos < 12 {
            continue;
        }
        let head = text[..pos].trim_end_matches([',', ' ']).to_string();
        if head.chars().count() < 10 {
            continue;
        }
        warnings.push("bỏ mệnh đề động cơ không có bằng chứng".to_string());
        return format!("{}.", head.trim_end_matches(['.', '!', '?', ' ']));
    }
    text.to_string()
}

/// Caption hiệu ứng ngắn ("Lùi", "Bước tới") đứng riêng cuối câu sẽ bị TTS đọc
/// trơ. Chỉ bỏ khi ngắn và không phải câu; chữ thoại không bị đụng.
fn is_droppable_sfx(frame: &FrameEvidence, index: usize) -> bool {
    let Some(item) = frame.ocr_typed.get(index) else {
        return false;
    };
    if !matches!(
        dialogue_type(&item.kind),
        "sound_effect" | "decorative_text"
    ) {
        return false;
    }
    let text = item.preferred_text();
    let words = text.split_whitespace().count();
    words <= 4
        && text.chars().count() <= 24
        && !text.contains(['.', '!', '?', '…'])
}

fn clean_prose(raw: &str, warnings: &mut Vec<String>) -> String {
    let mut text = strip_meta_label(raw, warnings);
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
        (Some(name), None) => format!("{name}: \"{text}\""),
        (Some(name), Some(cue)) => format!("{name} {cue}: \"{text}\""),
        (None, Some(cue)) => format!("{cue}: \"{text}\""),
        (None, None) if item.kind == "inner_thought" => format!("Thầm nghĩ: \"{text}\""),
        _ => format!("\"{text}\""),
    }
}

/// Cắt đuôi chú thích bị model dán vào prose: "…, kèm chữ lớn bên trái."
fn strip_inline_caption_tail(text: &str) -> Option<String> {
    let lower = text.to_lowercase();
    for pat in [
        ", kèm chữ",
        " kèm chữ",
        ", kèm dòng chữ",
        " kèm dòng chữ",
        ", chữ lớn",
        " chữ lớn",
    ] {
        if let Some(pos) = lower.find(pat) {
            let head = text[..pos].trim_end_matches([',', ' ']).trim();
            if head.chars().count() >= 12 {
                return Some(format!("{head}."));
            }
        }
    }
    None
}

/// Bỏ mệnh đề tả cảnh mở đầu ("Giữa không gian…, ", "Trên mặt đất…, ")
/// khi địa điểm không phải thông tin mới — câu kể vào thẳng hành động.
fn strip_scene_opening(text: &str) -> Option<String> {
    let trimmed = text.trim_start();
    let lower = trimmed.to_lowercase();
    let starts_with_scene = ["giữa ", "trong ", "trên ", "trước ", "tại ", "dưới "]
        .iter()
        .any(|s| lower.starts_with(s));
    if !starts_with_scene {
        return None;
    }
    let comma = trimmed.find(',')?;
    let first = &trimmed[..comma];
    if first.chars().count() > 45 {
        return None;
    }
    let loc = [
        "không gian",
        "mặt đất",
        "sân",
        "nền",
        "trời",
        "tòa",
        "khu",
        "cảnh",
        "bầu",
        "gạch",
    ];
    let first_lower = first.to_lowercase();
    if !loc.iter().any(|w| first_lower.contains(w)) {
        return None;
    }
    let rest = trimmed[comma + 1..].trim();
    if rest.chars().count() < 12 {
        return None;
    }
    Some(rest.to_string())
}

/// Câu kể chỉ tả bước chân/di chuyển, không có nghĩa gì thêm.
fn is_pure_locomotion(text: &str) -> bool {
    let lower = text.trim().to_lowercase();
    let movement = [
        "bước chân",
        "bước lùi chân",
        "bước tiến chân",
        "chân trái",
        "chân phải",
        "lùi chân",
        "bước lùi",
    ]
    .iter()
    .any(|m| lower.contains(m));
    if !movement {
        return false;
    }
    let meaning = [
        "để", "vì", "khiến", "nhưng", "bất ngờ", "quyết", "nhằm", "dọa", "ép", "chặn",
        "buộc", "ánh mắt", "giọng", "nói", "hỏi", "đáp", "cười", "nhếch", "nghiến",
        "sợ", "kinh", "ngạc", "căng", "áp sát",
    ]
    .iter()
    .any(|m| lower.contains(m));
    !meaning && text.chars().count() <= 110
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

/// Chủ thể đứng đầu câu/nhãn: (subject, pronoun). pronoun rỗng = tên riêng.
fn detect_leading_subject(text_lower: &str, names: &[String]) -> Option<(String, String)> {
    let handle = SUBJECT_HANDLES
        .iter()
        .find(|(handle, _)| text_lower.starts_with(handle))
        .map(|(handle, pronoun)| ((*handle).to_string(), (*pronoun).to_string()));
    let name = names
        .iter()
        .find(|name| text_lower.starts_with(&name.to_lowercase()))
        .map(|name| (name.clone(), String::new()));
    match (handle, name) {
        (Some(a), Some(b)) => Some(if a.0.chars().count() >= b.0.chars().count() { a } else { b }),
        (Some(a), None) => Some(a),
        (None, Some(b)) => Some(b),
        (None, None) => None,
    }
}

fn confirmed_names(frame: &FrameEvidence) -> Vec<String> {
    frame
        .speaker_meta
        .iter()
        .filter(|n| n.status.trim().eq_ignore_ascii_case("confirmed"))
        .map(|n| n.name.trim().to_string())
        .filter(|n| !n.is_empty())
        .collect()
}

/// Cùng frame: chủ thể đã xuất hiện thì câu/nhãn sau dùng đại từ
/// ("ông ta", "hắn", "nàng") thay vì lặp "Ông lão… Ông lão…".
///
/// `preserve_speaker_change`: chỉ xét lặp giữa các quote CÙNG người nói; không coi
/// câu prose là nguồn lặp, và không bao giờ xoá nhãn của người nói khác quote trước.
fn smooth_repeated_subjects(
    segments: &mut [Segment],
    frame: &FrameEvidence,
    warnings: &mut Vec<String>,
    preserve_speaker_change: bool,
) {
    let names = confirmed_names(frame);

    if preserve_speaker_change {
        let mut seen: Vec<String> = Vec::new();
        let mut last_speaker: Option<String> = None;
        for seg in segments.iter_mut() {
            if seg.editable {
                continue;
            }
            let lower = seg.text.to_lowercase();
            let Some((subject, pronoun)) = detect_leading_subject(&lower, &names) else {
                continue;
            };
            let speaker_changed = match (last_speaker.as_deref(), seg.speaker.as_deref()) {
                (None, _) => true,
                (Some(prev), Some(current)) => prev != current,
                (Some(_), None) => true,
            };
            if speaker_changed {
                if let Some(current) = seg.speaker.clone() {
                    last_speaker = Some(current);
                }
                if !seen.iter().any(|s| s == &subject) {
                    seen.push(subject);
                }
                continue;
            }
            if seen.iter().any(|s| s == &subject) {
                let rest: String = seg.text.chars().skip(subject.chars().count()).collect();
                let rest = rest.trim_start();
                if !pronoun.is_empty() {
                    seg.text = capitalize_first(&format!("{pronoun} {rest}"));
                    warnings.push(format!("làm mượt: lặp '{subject}' → '{pronoun}'"));
                } else if let Some(pos) = seg.text.find(": \"") {
                    seg.text = seg.text[pos + 2..].to_string();
                    warnings.push(format!("làm mượt: bỏ nhãn lặp '{subject}'"));
                }
            } else {
                seen.push(subject);
            }
        }
        return;
    }

    let mut seen: Vec<String> = Vec::new();
    for seg in segments.iter_mut() {
        let lower = seg.text.to_lowercase();
        let Some((subject, pronoun)) = detect_leading_subject(&lower, &names) else {
            continue;
        };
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

/// Một frame chỉ có 1 người confirmed: đổi nhãn vai chung ("Cô gái nói")
/// thành đúng tên người đó, để bước bỏ nhãn lặp sau nhận ra hai nhãn cùng người.
fn unify_generic_labels_with_frame(
    segments: &mut [Segment],
    frame: &FrameEvidence,
    warnings: &mut Vec<String>,
) {
    let mut names = confirmed_names(frame);
    names.sort();
    names.dedup();
    if names.len() != 1 {
        return;
    }
    let name = names[0].clone();
    for seg in segments.iter_mut() {
        if seg.kind != SegKind::Dialogue || !seg.has_label {
            continue;
        }
        let Some(colon) = seg.text.find(": \"") else {
            continue;
        };
        let label = seg.text[..colon].to_string();
        let Some((Some(subject), verb)) = split_cue(&label) else {
            continue;
        };
        let generic = is_generic_role_label(&subject)
            || SUBJECT_HANDLES.iter().any(|(a, b)| {
                subject.eq_ignore_ascii_case(a) || subject.eq_ignore_ascii_case(b)
            });
        if !generic {
            continue;
        }
        let new_label = format!("{name} {}", lowercase_first(&verb));
        seg.text = format!("{new_label}{}", &seg.text[colon..]);
        seg.speaker = Some(name.clone());
        warnings.push(format!(
            "đổi nhãn '{label}' thành '{new_label}' (cùng một người confirmed)"
        ));
    }
}

/// Prose ngay trước một quote có nhãn, nhưng mở bằng chủ thể chung KHÔNG phải
/// người nói (vd "Người bước đi khựng lại…" rồi "Thủy Vân nói:") → bỏ prose để
/// không kể sai chủ thể trước câu thoại.
fn drop_mismatched_setup_prose(segments: &mut [Segment], warnings: &mut Vec<String>) {
    let mut last_prose: Option<usize> = None;
    for i in 0..segments.len() {
        if segments[i].editable
            && segments[i].kind == SegKind::Prose
            && !segments[i].text.trim().is_empty()
        {
            last_prose = Some(i);
            continue;
        }
        if segments[i].kind != SegKind::Dialogue || !segments[i].has_label {
            continue;
        }
        let Some(pi) = last_prose.take() else { continue };
        let Some(speaker) = segments[i].speaker.as_deref() else {
            continue;
        };
        let prose_lower = segments[pi].text.to_lowercase();
        let speaker_lower = speaker.to_lowercase();
        let starts_generic = [
            "người ",
            "thanh niên ",
            "cô gái ",
            "hắn ",
            "nàng ",
            "ông lão ",
            "bà lão ",
            "kẻ ",
        ]
        .iter()
        .any(|g| prose_lower.trim_start().starts_with(g));
        if starts_generic && !prose_lower.contains(&speaker_lower) {
            warnings.push(format!(
                "bỏ prose tả chủ thể khác trước nhãn '{speaker}'"
            ));
            segments[pi].text.clear();
        }
    }
}

/// Nhãn "Ông ta lên tiếng:" ngay sau câu kể đã nêu chủ thể là nhãn máy móc khi
/// đọc TTS. Bỏ nhãn, để câu thoại nối thẳng câu kể.
///
/// `preserve_speaker_change`: chỉ bỏ khi nhãn thuộc đúng người nói của quote trước
/// (hoặc chưa có quote trước) — nhãn của người mới là thông tin cần giữ.
fn drop_redundant_labels(
    segments: &mut [Segment],
    warnings: &mut Vec<String>,
    _preserve_speaker_change: bool,
) {
    // Động từ dẫn trung tính: bỏ được mà không mất nghĩa. Động từ biểu cảm
    // (quát, hô, cười) giữ lại vì nó mang sắc thái.
    const BLAND: &[&str] = &[
        "nói", "lên tiếng", "đáp", "đáp lời", "nói tiếp", "hỏi", "hỏi lại",
    ];
    let mut prev_prose: Option<String> = None;
    let mut last_quote_speaker: Option<String> = None;
    for seg in segments.iter_mut() {
        if seg.editable {
            prev_prose = Some(seg.text.to_lowercase());
            continue;
        }
        let speaker = seg.speaker.clone();
        let Some(prose) = prev_prose.take() else {
            if speaker.is_some() {
                last_quote_speaker = speaker;
            }
            continue;
        };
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
        let covered = prose_leads_with_subject(&prose, &subject)
            || SUBJECT_HANDLES.iter().any(|(a, b)| {
                (subject == *a || subject == *b)
                    && (prose_leads_with_subject(&prose, a)
                        || prose_leads_with_subject(&prose, b))
            })
            // Prose đã là câu dẫn kết thúc bằng ":" và nêu đúng người nói
            // ("Thủy Vân nức nở hỏi:") → nhãn theo sau là thừa.
            || (prose.trim_end().ends_with(':')
                && (prose.contains(&subject)
                    || SUBJECT_HANDLES.iter().any(|(a, b)| {
                        (subject == *a || subject == *b)
                            && (prose.contains(a) || prose.contains(b))
                    })));
        if !covered {
            continue;
        }
        // Prose ngay trước đã nêu đúng người nói ở mệnh đề cuối → nhãn
        // "X nói/đáp" là thừa, đọc lên bị khựng. Bỏ nhãn, giữ quote.
        let body = seg.text[colon + 3..].trim_end_matches('"').to_string();
        seg.text = format!("\"{body}\"");
        warnings.push(format!("bỏ nhãn thừa '{label}' sau câu kể"));
        if speaker.is_some() {
            last_quote_speaker = speaker;
        }
    }
}

/// Prose mở đầu (hoặc mệnh đề cuối) lấy `subject` làm chủ ngữ.
fn prose_leads_with_subject(prose: &str, subject: &str) -> bool {
    let subject = subject.trim().to_lowercase();
    if subject.is_empty() {
        return false;
    }
    const CONNECTORS: &[&str] = &[
        "nghe vậy,",
        "thấy vậy,",
        "sau đó,",
        "ngay sau đó,",
        "lúc này,",
        "lúc đó,",
        "cùng lúc đó,",
        "trong khi đó,",
        "thế là,",
        "chợt,",
        "bỗng,",
    ];
    let strip_lead = |text: &str| {
        let lower = text.trim().to_lowercase();
        for c in CONNECTORS {
            if lower.starts_with(c) && text.trim().len() > c.len() {
                return text.trim()[c.len()..].trim_start().to_string();
            }
        }
        text.trim().to_string()
    };
    let opens = |text: &str| {
        let text = strip_lead(text).to_lowercase();
        text.starts_with(&subject)
            || text.starts_with(&format!("còn {subject}"))
            || text.starts_with(&format!("nhưng {subject}"))
            || text.starts_with(&format!("rồi {subject}"))
            || text.starts_with(&format!("thế là {subject}"))
    };
    if opens(prose) {
        return true;
    }
    let last = prose.rsplit(['.', '!', '?']).next().unwrap_or(prose);
    opens(last)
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

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum SegKind {
    Prose,
    Dialogue,
    /// Chữ không phải lời nói (địa danh, thời gian, caption, sfx) — phát nguyên văn.
    Caption,
}

struct Segment {
    text: String,
    /// Chỉ prose do model viết mới được rút gọn/cắt; mọi chữ lấy từ evidence là bất biến.
    editable: bool,
    /// Người nói đã xác nhận theo OCR ID (None với prose/chữ không phải lời nói).
    speaker: Option<String>,
    kind: SegKind,
    /// Segment có nhãn người nói được đọc thành tiếng ("X nói: …").
    has_label: bool,
    /// Nhãn do renderer tự thêm khi đổi người nói (không được xoá lại trong cùng lượt).
    auto_labeled: bool,
    /// Người nói khác quote liền trước trong frame.
    speaker_changed: bool,
}

impl Segment {
    fn prose(text: String) -> Self {
        Self {
            text,
            editable: true,
            speaker: None,
            kind: SegKind::Prose,
            has_label: false,
            auto_labeled: false,
            speaker_changed: false,
        }
    }
}

pub fn render(frame: &FrameEvidence, fb: &FrameBeats, cfg: &RenderConfig) -> Rendered {
    render_impl(frame, fb, cfg, None, false, Vec::new())
}

/// Render theo kế hoạch Director (Call 2). Khác `render`:
/// - chuẩn hoá quote slot tất định: đúng thứ tự nguồn, đủ must-include, không trùng;
/// - ngân sách câu kể theo `frame_role`;
/// - frame SILENT/CONTINUATION + `allow_empty` được phép không có lời kể;
/// - bỏ câu kể thuần tư thế ở frame SILENT/CONTINUATION/TRANSITION không có thoại;
/// - tôn trọng loại chữ: caption/location/sfx phát nguyên văn, không gắn speaker.
pub fn render_planned(
    frame: &FrameEvidence,
    fb: &FrameBeats,
    plan: &FramePlanMeta,
    cfg: &RenderConfig,
) -> Rendered {
    let mut warnings = Vec::new();
    let (normalized, pose_stripped) = normalize_planned_beats(frame, fb, plan, &mut warnings);
    render_impl(frame, &normalized, cfg, Some(plan), pose_stripped, warnings)
}

fn normalize_planned_beats(
    frame: &FrameEvidence,
    fb: &FrameBeats,
    plan: &FramePlanMeta,
    warnings: &mut Vec<String>,
) -> (FrameBeats, bool) {
    let dup_ocr = ocr_duplicate_indices(frame);

    // 1) Thu quote slot (index, cue) theo thứ tự model; bỏ index trùng/ngoài phạm vi.
    let mut slots: Vec<usize> = Vec::new();
    let mut quotes: Vec<(usize, String)> = Vec::new();
    let mut seen: HashSet<usize> = HashSet::new();
    for (pos, beat) in fb.beats.iter().enumerate() {
        let Beat::Quote { i, cue } = beat else {
            continue;
        };
        slots.push(pos);
        if *i >= frame.ocr_typed.len() {
            warnings.push(format!("quote index {i} ngoài phạm vi (planned: bỏ)"));
            continue;
        }
        if !seen.insert(*i) {
            warnings.push(format!("quote index {i} lặp (planned: bỏ bản trùng)"));
            continue;
        }
        quotes.push((*i, cue.clone()));
    }

    // 2) Bù mọi must-include còn thiếu theo thứ tự nguồn (bỏ dòng trùng nội dung
    //    và dòng chỉ có dấu câu — renderer cũng không đọc được chúng).
    for (index, item) in frame.ocr_typed.iter().enumerate() {
        if seen.contains(&index) || dup_ocr.contains(&index) {
            continue;
        }
        if !item.is_must_include()
            || !item.preferred_text().chars().any(|c| c.is_alphanumeric())
        {
            continue;
        }
        warnings.push(format!(
            "thiếu quote index {index}, đã chèn nguyên văn (planned)"
        ));
        seen.insert(index);
        quotes.push((index, String::new()));
    }

    // 3) Sắp index tăng dần rồi gán lại vào đúng các vị trí Quote; thừa nối cuối.
    quotes.sort_by_key(|(index, _)| *index);
    let mut by_slot: HashMap<usize, (usize, String)> = HashMap::new();
    for (slot_rank, slot_pos) in slots.iter().enumerate() {
        if let Some(item) = quotes.get(slot_rank) {
            by_slot.insert(*slot_pos, item.clone());
        }
    }
    let mut beats: Vec<Beat> = Vec::with_capacity(fb.beats.len() + quotes.len());
    for (pos, beat) in fb.beats.iter().enumerate() {
        if matches!(beat, Beat::Quote { .. }) {
            if let Some((i, cue)) = by_slot.get(&pos) {
                beats.push(Beat::Quote {
                    i: *i,
                    cue: cue.clone(),
                });
            }
            continue;
        }
        beats.push(beat.clone());
    }
    for (index, cue) in quotes.iter().skip(slots.len()) {
        beats.push(Beat::Quote {
            i: *index,
            cue: cue.clone(),
        });
    }

    // 4) Ngân sách câu kể theo frame_role.
    if let Some(role) = plan.role() {
        let budget = prose_budget(role);
        let mut kept = 0usize;
        let before = beats.len();
        beats.retain(|beat| {
            if matches!(beat, Beat::Prose { .. }) {
                if kept < budget {
                    kept += 1;
                    return true;
                }
                return false;
            }
            true
        });
        if beats.len() != before {
            warnings.push(format!(
                "prose_budget_dropped: role {role} giữ tối đa {budget} câu kể"
            ));
        }
    }

    // 5) Frame chuyển cảnh không có thoại: bỏ câu kể thuần tư thế.
    let has_quote = beats.iter().any(|beat| matches!(beat, Beat::Quote { .. }));
    let mut pose_stripped = false;
    if !has_quote && plan.role().is_some_and(is_transition_role) {
        beats.retain(|beat| match beat {
            Beat::Prose { t } if is_pose_caption(t) => {
                warnings.push(format!("pose_caption_dropped: {t}"));
                pose_stripped = true;
                false
            }
            _ => true,
        });
    }

    (
        FrameBeats {
            frame_index: fb.frame_index,
            beats,
        },
        pose_stripped,
    )
}

/// Câu kể chỉ tả tư thế/bước chân (người xem đã thấy) mà không có marker ý nghĩa.
fn is_pose_caption(raw: &str) -> bool {
    const POSE_PHRASES: &[&str] = &["bước chân", "chân trái", "chân phải", "tư thế", "nghiêng người", "quay lưng", "giơ tay", "vung tay"];
    const POSE_WORDS: &[&str] = &["lùi", "tiến", "cúi", "ngẩng", "nghiêng"];
    const MEANING_MARKERS: &[&str] = &[
        "để", "nhằm", "vì", "nên", "khiến", "bỗng", "liền", "nhưng", "phát", "hiện",
        "quyết", "hòng", "dọa", "ép", "chặn", "buộc",
    ];
    if raw.split_whitespace().count() > 14 {
        return false;
    }
    let lower = raw.to_lowercase();
    let words: Vec<String> = lower
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_string)
        .collect();
    let pose = POSE_PHRASES.iter().any(|p| lower.contains(p))
        || words.iter().any(|w| POSE_WORDS.contains(&w.as_str()));
    if !pose {
        return false;
    }
    !words
        .iter()
        .any(|w| MEANING_MARKERS.contains(&w.as_str()))
}

fn render_impl(
    frame: &FrameEvidence,
    fb: &FrameBeats,
    cfg: &RenderConfig,
    plan: Option<&FramePlanMeta>,
    pose_stripped: bool,
    mut warnings: Vec<String>,
) -> Rendered {
    let planned = plan.is_some();
    let preserve_speaker_change = planned && cfg.options.preserve_speaker_change;
    // V2.1: render_planned luôn dùng nhãn handle và tách caption; legacy `render`
    // chỉ làm khi caller bật cờ (mặc định giữ hành vi cũ).
    let allow_handle = planned || cfg.options.stable_handle_labels;
    let separate_captions = planned || cfg.options.separate_captions;
    let mut segments: Vec<Segment> = Vec::new();
    let mut used: HashSet<usize> = HashSet::new();
    let mut rendered_indices: HashSet<usize> = HashSet::new();
    let mut excluded: HashMap<usize, String> = HashMap::new();
    let mut last_subject: Option<String> = None;
    let mut prev_speaker: Option<String> = None;
    let mut repeat = 0usize;

    let resolved = resolve_speakers(frame, allow_handle);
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
                if let Some(stripped) = strip_scene_opening(&text) {
                    text = stripped;
                    warnings.push("bỏ câu tả cảnh mở đầu, vào thẳng hành động".to_string());
                }
                if let Some(stripped) = strip_inline_caption_tail(&text) {
                    text = stripped;
                    warnings.push("bỏ đuôi chú thích bị dán vào prose".to_string());
                }
                text = strip_unsupported_motive(&text, &frame.visual_event, &mut warnings);
                if is_pure_locomotion(&text) {
                    let replacement = plan
                        .map(|p| p.core_message.trim())
                        .filter(|c| !c.is_empty() && !is_pure_locomotion(c));
                    if let Some(core) = replacement {
                        text = clean_prose(core, &mut warnings);
                        warnings.push(
                            "thay prose chỉ tả bước chân bằng ý nghĩa frame".to_string(),
                        );
                    } else {
                        warnings.push("bỏ prose chỉ tả bước chân".to_string());
                        continue;
                    }
                }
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
                if cfg.options.strip_color_appearance
                    && !cfg.allow_appearance
                    && has_appearance_token(&text)
                {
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
                segments.push(Segment::prose(text));
            }
            Beat::Quote { i, cue } => {
                if dup_ocr.contains(i) {
                    used.insert(*i);
                    continue;
                }
                if planned && is_droppable_sfx(frame, *i) {
                    used.insert(*i);
                    excluded.insert(*i, "caption sfx ngắn, không đọc".to_string());
                    warnings.push(format!(
                        "bỏ caption sfx ngắn: {}",
                        frame.ocr_typed[*i].preferred_text()
                    ));
                    continue;
                }
                if let Some(item) = frame.ocr_typed.get(*i) {
                    if planned && is_caption_type(&item.kind) && !cue.trim().is_empty() {
                        warnings.push(format!(
                            "caption_cue_ignored: quote index {i} là {} nên bỏ cue",
                            item.kind
                        ));
                    }
                }
                let speaker = resolved.get(i).map(|r| r.label.clone());
                match render_quote(
                    frame,
                    *i,
                    cue,
                    resolved.get(i),
                    &mut used,
                    &mut warnings,
                    &mut last_subject,
                    &mut repeat,
                    &mut prev_speaker,
                    cfg,
                    planned,
                ) {
                    Ok(out) => {
                        rendered_indices.insert(*i);
                        let kind = frame
                            .ocr_typed
                            .get(*i)
                            .map(|item| {
                                if is_quote_kind(&item.kind) {
                                    SegKind::Dialogue
                                } else {
                                    SegKind::Caption
                                }
                            })
                            .unwrap_or(SegKind::Caption);
                        segments.push(Segment {
                            text: out.text,
                            editable: false,
                            speaker: if kind == SegKind::Dialogue { speaker } else { None },
                            kind,
                            has_label: out.has_label,
                            auto_labeled: out.auto_labeled,
                            speaker_changed: false,
                        });
                    }
                    Err(reason) => {
                        if *i < frame.ocr_typed.len() {
                            excluded.insert(*i, reason);
                        }
                    }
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
                excluded.insert(index, "chỉ có dấu câu".to_string());
                continue;
            }
            if planned && is_droppable_sfx(frame, index) {
                excluded.insert(index, "caption sfx ngắn, không đọc".to_string());
                warnings.push(format!(
                    "bỏ caption sfx ngắn: {}",
                    item.preferred_text()
                ));
                continue;
            }
            warnings.push(format!("thiếu quote index {index}, đã chèn nguyên văn"));
            let speaker = resolved.get(&index).map(|r| r.label.clone());
            let (text, has_label) = if is_quote_kind(&item.kind) {
                let label = match speaker.as_deref() {
                    Some(n) if prev_speaker.as_deref() != Some(n) => {
                        prev_speaker = Some(n.to_string());
                        (Some(format!("{n} nói")), true)
                    }
                    _ => (None, false),
                };
                (quote_dialogue(item, label.0.as_deref(), None), label.1)
            } else {
                (item.preferred_text().to_string(), false)
            };
            rendered_indices.insert(index);
            segments.push(Segment {
                text,
                editable: false,
                speaker: if is_quote_kind(&item.kind) { speaker } else { None },
                kind: if is_quote_kind(&item.kind) {
                    SegKind::Dialogue
                } else {
                    SegKind::Caption
                },
                has_label,
                auto_labeled: false,
                speaker_changed: false,
            });
        }
    }

    // Đánh dấu lượt đổi người nói (dùng cho speaker_change_label_coverage).
    let mut prev: Option<&str> = None;
    for seg in segments.iter_mut() {
        if seg.kind != SegKind::Dialogue {
            continue;
        }
        let current = seg.speaker.as_deref();
        seg.speaker_changed = match (prev, current) {
            (None, Some(_)) => true,
            (Some(a), Some(b)) => a != b,
            (Some(_), None) => true,
            (None, None) => false,
        };
        if current.is_some() {
            prev = current;
        }
    }

    // Làm mượt: trong một frame không lặp "Ông lão… Ông lão…".
    if cfg.options.smooth_subject {
        smooth_repeated_subjects(
            &mut segments,
            frame,
            &mut warnings,
            preserve_speaker_change,
        );
    }
    unify_generic_labels_with_frame(&mut segments, frame, &mut warnings);
    if cfg.options.drop_unlinked_setup_prose {
        drop_mismatched_setup_prose(&mut segments, &mut warnings);
    }
    if cfg.options.drop_redundant_label {
        drop_redundant_labels(&mut segments, &mut warnings, preserve_speaker_change);
    }

    // Ngân sách là mục tiêu mềm: luôn giữ ít nhất một câu kể nếu tổng vẫn dưới
    // trần TTS tuyệt đối; chỉ cắt/bỏ prose khi thật sự cần. Không cắt chữ nguồn.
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
        // Còn đúng một câu kể: giữ nguyên, không cắt giữa câu/chữ nguồn.
        // Vượt ngân sách chỉ là mục tiêu mềm; TTS đọc dài hơn một chút còn hơn
        // mất nghĩa hoặc còn nửa cụm từ (regression F34).
        if prose_positions.len() == 1 {
            warnings.push("vượt trần kỹ thuật để giữ câu kể".to_string());
            break;
        }
        let pos = *prose_positions.last().expect("not empty");
        segments.remove(pos);
        warnings.push("vượt ngân sách ký tự, đã bỏ beat prose cuối".to_string());
    }

    let quote_count = fb
        .beats
        .iter()
        .filter(|beat| matches!(beat, Beat::Quote { .. }))
        .count();

    // Không còn segment nào (OCR chỉ là dấu câu, quote bị bỏ): dùng hành động
    // evidence làm câu kể, không để frame rỗng mất tiếng.
    // SPEC §16: CHỈ SILENT được phép rỗng; CONTINUATION có thông tin mới không được
    // tự động silent (regression F3). Frame đã bị bỏ câu kể tư thế cũng không được
    // lấy lại đúng câu tư thế đó từ evidence.
    if cfg.options.empty_frame && segments.is_empty() {
        let role = plan.and_then(|p| p.role());
        let silent_allowed = plan.is_some_and(|p| p.allow_empty)
            && role == Some("SILENT")
            && quote_count == 0
            && !frame.ocr_typed.iter().any(|item| {
                item.is_must_include()
                    && item.preferred_text().chars().any(|c| c.is_alphanumeric())
            });
        if silent_allowed {
            warnings.push(
                "silent_frame: frame không có nội dung bắt buộc, giữ im lặng".to_string(),
            );
        } else {
            if role == Some("CONTINUATION") {
                warnings.push(
                    "continuation_missing_prose: CONTINUATION không được tự động im lặng"
                        .to_string(),
                );
            }
            if !pose_stripped {
                let fallback = clean_prose(&frame.visual_event, &mut warnings);
                if !fallback.is_empty() {
                    warnings.push("frame không còn nội dung, dùng hành động evidence".to_string());
                    segments.push(Segment::prose(fallback));
                }
            }
        }
    }

    // Bỏ câu kể chép lại lời thoại (chỉ prose; caption/thoại là chữ nguồn bất biến).
    remove_redundant_prose(&mut segments, &mut warnings);

    // Ghép segment. Caption đứng trước một segment khác phải kết thúc câu để không
    // dán liền địa danh với lời thoại (regression F23: "…VIỆN Tiếng hô vọng ra").
    let mut joined = String::new();
    let mut caption_terminated = 0usize;
    for (pos, seg) in segments.iter().enumerate() {
        if !joined.is_empty() {
            joined.push(' ');
        }
        let mut piece = seg.text.trim().to_string();
        if separate_captions
            && seg.kind == SegKind::Caption
            && segments.get(pos + 1).is_some()
            && !piece.ends_with(['.', '!', '?', '…', ':', '"', '”'])
        {
            piece.push('.');
            caption_terminated += 1;
        }
        joined.push_str(&piece);
    }
    if caption_terminated > 0 {
        warnings.push(format!(
            "caption_terminated: thêm dấu kết câu sau {caption_terminated} caption"
        ));
    }
    let text = capitalize_first(&collapse_ws(&joined));
    let tts_text = tts_normalize(&text);

    // Coverage người nói theo SPEC §19.1 — tách metadata / nhãn đọc / nhãn khi đổi người.
    let dialogue_segs: Vec<&Segment> = segments
        .iter()
        .filter(|s| s.kind == SegKind::Dialogue)
        .collect();
    let ratio = |num: usize, den: usize| -> f32 {
        if den == 0 {
            1.0
        } else {
            num as f32 / den as f32
        }
    };
    let speaker_metadata_coverage =
        ratio(dialogue_segs.iter().filter(|s| s.speaker.is_some()).count(), dialogue_segs.len());
    let spoken_label_coverage =
        ratio(dialogue_segs.iter().filter(|s| s.has_label).count(), dialogue_segs.len());
    let changed: Vec<&&Segment> = dialogue_segs.iter().filter(|s| s.speaker_changed).collect();
    let speaker_change_label_coverage =
        ratio(changed.iter().filter(|s| s.has_label).count(), changed.len());

    let unresolved_speakers: Vec<usize> = frame
        .ocr_typed
        .iter()
        .enumerate()
        .filter(|(index, item)| {
            is_quote_kind(&item.kind)
                && !resolved.contains_key(index)
                && (rendered_indices.contains(index) || item.is_must_include())
        })
        .map(|(index, _)| index)
        .collect();

    let ocr_dispositions = build_dispositions(
        frame,
        &rendered_indices,
        &dup_ocr,
        &excluded,
        &resolved,
    );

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

    Rendered {
        has_prose: segments.iter().any(|s| s.kind == SegKind::Prose && !s.text.trim().is_empty()),
        raw_text: text.clone(),
        tts_text,
        text,
        warnings,
        duration_status,
        est_ms,
        ocr_dispositions,
        unresolved_speakers,
        speaker_metadata_coverage,
        spoken_label_coverage,
        speaker_change_label_coverage,
    }
}

/// Chuẩn hoá TTS: chỉ khoảng trắng/dấu câu/nhịp ngắt, không đổi nghĩa lời thoại.
fn tts_normalize(text: &str) -> String {
    let collapsed = collapse_ws(text);
    // Dấu ba chấm/kéo dài → một dấu chấm để TTS không đọc "chấm chấm chấm".
    static ELLIPSIS: OnceLock<Regex> = OnceLock::new();
    let re = ELLIPSIS.get_or_init(|| Regex::new(r"\.{3,}|…+").unwrap());
    let out = re.replace_all(&collapsed, ".");
    // Dấu câu lặp ("!!!", "?!?") → giữ một dấu mạnh nhất để nhịp đọc không vỡ.
    static REPEAT: OnceLock<Regex> = OnceLock::new();
    let re = REPEAT.get_or_init(|| Regex::new(r"([!?])[!?]+").unwrap());
    collapse_ws(&re.replace_all(&out, "$1"))
}

/// Xoá câu prose trùng nội dung một quote đã có, ghi warning cho từng câu bị xoá
/// (SPEC §18/§27: không xoá chữ im lặng). Chỉ tác động segment prose.
fn remove_redundant_prose(segments: &mut Vec<Segment>, warnings: &mut Vec<String>) {
    let quoted_inners: Vec<String> = segments
        .iter()
        .filter(|s| s.kind == SegKind::Dialogue)
        .filter_map(|s| {
            let start = s.text.find('"')?;
            let end = s.text.rfind('"')?;
            if end <= start + 1 {
                return None;
            }
            let inner = &s.text[start + 1..end];
            (inner.chars().filter(|c| c.is_alphanumeric()).count() >= 15)
                .then(|| norm_key(inner))
        })
        .collect();
    if quoted_inners.is_empty() {
        return;
    }
    for seg in segments.iter_mut() {
        if !seg.editable || seg.kind != SegKind::Prose {
            continue;
        }
        let sentences: Vec<String> = seg
            .text
            .split_inclusive(['.', '!', '?'])
            .map(str::to_string)
            .collect();
        let mut kept: Vec<String> = Vec::new();
        for sentence in sentences {
            let sn = norm_key(&sentence);
            let alnum = sn.chars().filter(|c| c.is_alphanumeric()).count();
            let dup = alnum >= 4
                && quoted_inners
                    .iter()
                    .any(|inner| inner.contains(&sn) || sn.contains(inner.as_str()));
            if dup {
                warnings.push(format!(
                    "bỏ câu kể trùng lời thoại: {}",
                    sentence.trim()
                ));
            } else {
                kept.push(sentence);
            }
        }
        seg.text = collapse_ws(&kept.join(""));
    }
    segments.retain(|s| s.kind != SegKind::Prose || !s.text.trim().is_empty());
}

/// Mỗi OCR id có disposition + lý do (SPEC §19.2).
fn build_dispositions(
    frame: &FrameEvidence,
    rendered: &HashSet<usize>,
    dup_ocr: &HashSet<usize>,
    excluded: &HashMap<usize, String>,
    resolved: &HashMap<usize, ResolvedSpeaker>,
) -> Vec<OcrDisposition> {
    let mut out = Vec::with_capacity(frame.ocr_typed.len());
    for (index, item) in frame.ocr_typed.iter().enumerate() {
        let dtype = dialogue_type(&item.kind).to_string();
        let (disposition, reason) = if dup_ocr.contains(&index) {
            (
                "duplicate_with_evidence",
                "trùng nội dung với hộp dẫn khác trong frame".to_string(),
            )
        } else if rendered.contains(&index) {
            match dialogue_type(&item.kind) {
                "speech" | "inner_thought" | "offscreen_speech" => (
                    "rendered_as_dialogue",
                    if resolved.contains_key(&index) {
                        "đã đọc kèm người nói".to_string()
                    } else {
                        "đã đọc, chưa resolve được người nói".to_string()
                    },
                ),
                "narrator_caption" => ("rendered_as_narration", "phát nguyên văn".to_string()),
                _ => ("rendered_as_caption", "phát nguyên văn dạng caption".to_string()),
            }
        } else if let Some(reason) = excluded.get(&index) {
            ("excluded_with_reason", reason.clone())
        } else if is_quote_kind(&item.kind) {
            (
                "unresolved",
                "lời thoại không được tham chiếu trong beats".to_string(),
            )
        } else {
            (
                "excluded_with_reason",
                "không phải lời thoại/nhãn cần đọc".to_string(),
            )
        };
        out.push(OcrDisposition {
            index,
            kind: item.kind.clone(),
            dialogue_type: dtype,
            disposition: disposition.to_string(),
            reason,
        });
    }
    out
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

struct QuoteOut {
    text: String,
    has_label: bool,
    auto_labeled: bool,
}

fn render_quote(
    frame: &FrameEvidence,
    index: usize,
    raw_cue: &str,
    resolved: Option<&ResolvedSpeaker>,
    used: &mut HashSet<usize>,
    warnings: &mut Vec<String>,
    last_subject: &mut Option<String>,
    repeat: &mut usize,
    prev_speaker: &mut Option<String>,
    cfg: &RenderConfig,
    planned: bool,
) -> Result<QuoteOut, String> {
    let Some(item) = frame.ocr_typed.get(index) else {
        warnings.push(format!("quote index {index} ngoài phạm vi"));
        return Err("ngoài phạm vi".to_string());
    };
    if !used.insert(index) {
        warnings.push(format!("quote index {index} lặp"));
        return Err("index lặp".to_string());
    }
    // Chỉ có dấu câu/thán từ rời ("…", "!?") thì không đọc thành câu thoại.
    if !item.preferred_text().chars().any(|c| c.is_alphanumeric()) {
        warnings.push(format!("quote index {index} chỉ có dấu câu, đã bỏ"));
        return Err("chỉ có dấu câu".to_string());
    }

    // Chữ không phải lời nói: phát nguyên văn, không gắn speaker. Ở planned path
    // nhận thêm caption/location/sfx/sound_effect để không xoá nội dung có nghĩa.
    let verbatim = if planned {
        is_verbatim_kind(&item.kind)
    } else {
        is_plain_kind(&item.kind)
    };
    if verbatim {
        return Ok(QuoteOut {
            text: item.preferred_text().to_string(),
            has_label: false,
            auto_labeled: false,
        });
    }
    if !is_quote_kind(&item.kind) {
        warnings.push(format!(
            "quote index {index} có kind {} — bỏ qua",
            item.kind
        ));
        return Err(format!("kind {} không đọc", item.kind));
    }

    let name = resolved.map(|r| r.label.clone());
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
            (Some(name), Some((Some(subject), verb))) => {
                subject_used = Some(name.to_string());
                // Model có thể viết cue kèm luôn tên ("Thủy Vân run giọng gọi").
                // Bỏ phần tên trùng trước khi ghép để không ra "Thủy Vân thủy Vân…".
                let trimmed = if subject.to_lowercase().starts_with(&name.to_lowercase()) {
                    subject
                        .chars()
                        .skip(name.chars().count())
                        .collect::<String>()
                        .trim()
                        .to_string()
                } else {
                    subject.clone()
                };
                if is_manner_or_action(&trimmed) {
                    Some(format!(
                        "{name} {} {}",
                        lowercase_first(&trimmed),
                        lowercase_first(&verb)
                    ))
                } else {
                    Some(format!("{name} {}", lowercase_first(&verb)))
                }
            }
            (Some(name), Some((None, verb))) => {
                subject_used = Some(name.to_string());
                Some(format!("{name} {}", lowercase_first(&verb)))
            }
            (None, Some((Some(subject), verb))) => {
                if is_manner_or_action(&subject) {
                    warnings.push(format!(
                        "cue của quote index {index} chỉ có hành động mà thiếu chủ thể, đã bỏ cue"
                    ));
                    None
                } else {
                    subject_used = Some(subject.clone());
                    Some(format!("{subject} {}", lowercase_first(&verb)))
                }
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
    // là người cũ. Tự gắn nhãn khi có nhãn đã resolve (tên confirmed hoặc handle).
    let mut auto_labeled = false;
    if cfg.options.relabel_on_speaker_change
        && prefix.is_none()
        && matches!(dialogue_type(&item.kind), "speech" | "offscreen_speech")
    {
        if let Some(name) = name.as_deref() {
            if prev_speaker.as_deref() != Some(name) {
                // Đang trong lượt hội thoại (đã có quote trước) thì "đáp" tự nhiên
                // hơn "nói"; mở đầu mới dùng "nói".
                let verb = if prev_speaker.is_some() { "đáp" } else { "nói" };
                prefix = Some(format!("{name} {verb}"));
                auto_labeled = true;
                warnings.push(format!("quote index {index} thiếu nhãn, đã thêm '{name} {verb}'"));
            }
        }
    }
    if name.is_some() {
        *prev_speaker = name.clone();
    }

    // Nhãn đứng sau câu kể đã kết thúc bằng dấu chấm nên phải viết hoa.
    let prefix = prefix.map(|p| capitalize_first(&p));
    let has_label = prefix.is_some();

    let text = match prefix {
        Some(prefix) => format!("{prefix}: \"{}\"", item.preferred_text()),
        None if item.kind == "inner_thought" => format!("Thầm nghĩ: \"{}\"", item.preferred_text()),
        None => format!("\"{}\"", item.preferred_text()),
    };
    Ok(QuoteOut {
        text,
        has_label,
        auto_labeled,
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
/// Cụm trước động từ dẫn là hành động/biểu cảm (không phải người nói):
/// "bước tới", "lạnh giọng", "siết tay", "khẽ cười".
fn is_manner_or_action(subject: &str) -> bool {
    const ACTION_STARTS: &[&str] = &[
        "bước", "tiến", "lùi", "quay", "cúi", "ngẩng", "giơ", "siết", "nắm", "thở",
        "cười", "nhếch", "lắc", "gật", "đứng", "ngồi", "chau", "nhíu", "nghiến", "hít",
        "vung", "lao", "nhìn", "liếc", "hất", "đẩy", "kéo", "chạm", "vuốt", "khoanh",
        "chống", "xoay", "dừng", "im", "khẽ", "lạnh", "trầm", "nhẹ", "cao", "lớn",
        "ngước", "chế", "giễu", "mỉa", "hét", "gào", "rít", "thét", "bật", "phóng",
    ];
    let lower = subject.trim().to_lowercase();
    if lower.is_empty() {
        return false;
    }
    if lower.ends_with("giọng") {
        return true;
    }
    ACTION_STARTS.iter().any(|v| {
        lower == *v
            || lower
                .strip_prefix(v)
                .is_some_and(|rest| rest.starts_with(char::is_whitespace))
    })
}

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
        // "Nhân vật", "người", "kẻ" không phải cách gọi — không đọc nhãn rỗng.
        const GENERIC_SUBJECTS: &[&str] = &[
            "nhân vật",
            "nhân vật đó",
            "người",
            "người đó",
            "kẻ",
            "kẻ đó",
            "đối tượng",
        ];
        if GENERIC_SUBJECTS.contains(&lower_subject.as_str()) {
            return Some((None, cue.trim().to_string()));
        }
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

/// Mức độ một lỗi beat.
///
/// `DataLoss` = sai cấu trúc làm mất/đọc trùng dữ liệu OCR → batch phải FAILED.
/// `Presentation` = lỗi trình bày mà renderer tất định sửa được (bỏ cue, chuẩn
/// hoá prose, tự gắn nhãn từ resolved speaker) → chỉ hạ DEGRADED, dữ liệu vẫn đủ
/// (SPEC §18 chỉ buộc "không thay đổi speaker attribution").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BeatProblemKind {
    DataLoss,
    Presentation,
}

/// Liệt kê lỗi cấu trúc, không sửa text.
pub fn validate(frame: &FrameEvidence, fb: &FrameBeats) -> Vec<String> {
    validate_classified(frame, fb)
        .into_iter()
        .map(|(_, problem)| problem)
        .collect()
}

/// Như `validate` nhưng kèm mức độ để caller phân biệt FAILED vs DEGRADED.
pub fn validate_classified(
    frame: &FrameEvidence,
    fb: &FrameBeats,
) -> Vec<(BeatProblemKind, String)> {
    use BeatProblemKind::{DataLoss, Presentation};

    let mut problems: Vec<(BeatProblemKind, String)> = Vec::new();
    if fb.beats.is_empty() {
        problems.push((Presentation, "beats rỗng".to_string()));
    }

    let mut seen: HashSet<usize> = HashSet::new();
    let mut prev_index: Option<usize> = None;

    for beat in &fb.beats {
        match beat {
            Beat::Prose { t } => {
                if t.contains('"') {
                    // renderer bóc ngoặc kép khỏi prose, không mất dữ liệu.
                    problems.push((
                        Presentation,
                        format!("prose chứa dấu ngoặc kép: {}", t.trim()),
                    ));
                }
                let lower = t.to_lowercase();
                if let Some(term) = CAMERA_TERMS.iter().find(|term| lower.contains(**term)) {
                    problems.push((
                        Presentation,
                        format!("prose chứa thuật ngữ máy quay ({term}): {}", t.trim()),
                    ));
                }
            }
            Beat::Quote { i, cue } => {
                let Some(item) = frame.ocr_typed.get(*i) else {
                    problems.push((DataLoss, format!("quote index {i} ngoài phạm vi")));
                    if !cue.trim().is_empty() && !cue_allowed(&normalize_cue(cue)) {
                        problems.push((DataLoss, format!("cue của quote index {i} không hợp lệ")));
                    }
                    continue;
                };
                if !seen.insert(*i) {
                    problems.push((DataLoss, format!("quote index {i} lặp")));
                }
                if let Some(prev) = prev_index {
                    if *i < prev {
                        // Renderer đọc theo đúng thứ tự beat; bench ghi riêng
                        // WRITER_QUOTE_ORDER (DEGRADED) cho trường hợp này.
                        problems.push((
                            Presentation,
                            format!("quote index {i} không đúng thứ tự (sau {prev})"),
                        ));
                    }
                }
                prev_index = Some(*i);
                // narration/system được phép tham chiếu: renderer phát nguyên văn
                // dạng prose. Chỉ sai khi gắn cue dẫn thoại vào đó.
                if !is_quote_kind(&item.kind) && !cue.trim().is_empty() {
                    problems.push((
                        Presentation,
                        format!(
                            "quote index {i} là kind {} nhưng có cue dẫn thoại",
                            item.kind
                        ),
                    ));
                }
                let cue = normalize_cue(cue);
                if !cue.is_empty() {
                    if split_cue(&cue).is_none() {
                        // Cue chỉ ghi đúng tên người nói đã xác nhận (vd "Thủy Vân")
                        // không đổi speaker attribution (SPEC §18): renderer bỏ cue
                        // rồi tự gắn nhãn từ resolved speaker. Cue ghi NGƯỜI KHÁC
                        // hoặc không rõ ai vẫn là lỗi beat.
                        let own_label = speaker_for(frame, *i);
                        let names_own_speaker = own_label.as_deref().is_some_and(|name| {
                            normalize_cue(name).to_lowercase() == cue.to_lowercase()
                        });
                        if !names_own_speaker {
                            problems.push((
                                Presentation,
                                format!(
                                    "cue của quote index {i} không có động từ dẫn thoại hợp lệ: {cue}"
                                ),
                            ));
                        }
                    }
                    if has_appearance_token(&cue) {
                        // Renderer bỏ cue chứa ngoại hình và tự gắn nhãn từ
                        // resolved speaker (relabel_on_speaker_change).
                        problems.push((
                            Presentation,
                            format!("cue của quote index {i} chứa từ ngoại hình: {cue}"),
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
            // Renderer bù quote từ OCR (RENDERER_QUOTE_BACKFILL, DEGRADED).
            problems.push((
                Presentation,
                format!("thiếu quote index {index} (must-include)"),
            ));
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
        assert_eq!(out.text, "Quân nói: \"Một.\" Lâm đáp: \"Hai.\"");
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
    fn first_appearance_may_keep_appearance_description() {
        let f = frame(vec![item("Đứng lại.", "dialogue")]);
        let mut cfg_allow = cfg(10_000);
        cfg_allow.allow_appearance = true;
        let out = render(
            &f,
            &beats(vec![prose("Cô gái tóc đỏ bước tới."), quote(0, "nói")]),
            &cfg_allow,
        );
        assert!(out.text.contains("tóc đỏ"), "{}", out.text);
        let out2 = render(
            &f,
            &beats(vec![prose("Cô gái tóc đỏ bước tới."), quote(0, "nói")]),
            &cfg(10_000),
        );
        assert!(!out2.text.contains("tóc đỏ"), "{}", out2.text);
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
    fn missing_dialogue_filled_with_confirmed_speaker_label() {
        let mut f = frame(vec![
            item("Câu một.", "dialogue"),
            item("Câu hai.", "dialogue"),
        ]);
        f.speaker_meta = vec![
            SpeakerNote { index: 0, name: "Tô Tiểu Mạt".into(), status: "confirmed".into(), ..Default::default() },
            SpeakerNote { index: 1, name: "Thủy Vân".into(), status: "confirmed".into(), ..Default::default() },
        ];
        let out = render(&f, &beats(vec![quote(0, "nói")]), &cfg(10_000));
        assert!(out.text.contains("Thủy Vân nói: \"Câu hai.\""), "{}", out.text);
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
    fn beat_problem_kind_separates_data_loss_from_presentation() {
        use BeatProblemKind::{DataLoss, Presentation};
        let f = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        // Cue lạ kiểu ngoại hình/động từ ngoài bảng: renderer sửa được → Presentation.
        let cue_only = validate_classified(&f, &beats(vec![quote(0, "kẻ đội mũ hô"), quote(1, "")]));
        assert!(cue_only.iter().all(|(kind, _)| *kind == Presentation), "{cue_only:?}");
        assert!(cue_only.iter().any(|(_, p)| p.contains("từ ngoại hình")));
        // Cue đúng tên người nói + động từ ngoài bảng (ca thật "Lý Thanh Dương tiếp lời").
        let mut named = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        named.speaker_meta = vec![SpeakerNote {
            index: 1,
            name: "Lý Thanh Dương".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let verbless = validate_classified(
            &named,
            &beats(vec![quote(0, ""), quote(1, "Lý Thanh Dương tiếp lời")]),
        );
        assert!(verbless.iter().all(|(kind, _)| *kind == Presentation), "{verbless:?}");
        // Index ngoài phạm vi / lặp: mất hoặc đọc trùng dữ liệu OCR → DataLoss.
        let out_of_range = validate_classified(&f, &beats(vec![quote(0, ""), quote(9, "")]));
        assert!(out_of_range.iter().any(|(kind, _)| *kind == DataLoss), "{out_of_range:?}");
        let duplicate = validate_classified(&f, &beats(vec![quote(0, ""), quote(0, "")]));
        assert!(duplicate.iter().any(|(kind, _)| *kind == DataLoss), "{duplicate:?}");
        // validate() giữ nguyên API danh sách lỗi.
        assert!(!validate(&f, &beats(vec![quote(0, ""), quote(9, "")])).is_empty());
    }

    #[test]
    fn offscreen_cue_from_prompt_is_valid() {
        // Prompt buộc người nói ngoài khung mở bằng "tiếng … vọng ra".
        let f = frame(vec![item("Xin mời vào!", "dialogue")]);
        let fb = beats(vec![quote(0, "tiếng thanh niên vọng ra")]);
        assert!(validate(&f, &fb).is_empty(), "{:?}", validate(&f, &fb));
        let out = render(&f, &fb, &cfg(10_000));
        assert!(out.text.contains("Tiếng thanh niên vọng ra"), "{}", out.text);
    }

    #[test]
    fn cue_with_own_confirmed_name_is_not_attribution_error() {
        // Model đôi khi ghi cue là đúng tên người nói thay vì "Tên + động từ".
        // Attribution không đổi → không phải lỗi beat; renderer tự gắn nhãn.
        let mut f = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        f.speaker_meta = vec![
            SpeakerNote { index: 0, name: "Tô Tiểu Mạt".into(), status: "confirmed".into(), ..Default::default() },
            SpeakerNote { index: 1, name: "Thủy Vân".into(), status: "confirmed".into(), ..Default::default() },
        ];
        let fb = beats(vec![quote(0, ""), quote(1, "Thủy Vân")]);
        let problems = validate(&f, &fb);
        assert!(problems.is_empty(), "{problems:?}");
        let out = render(&f, &fb, &cfg(10_000));
        assert!(out.text.contains("Thủy Vân"), "{}", out.text);
    }

    #[test]
    fn cue_with_other_speaker_name_still_flagged() {
        let mut f = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        f.speaker_meta = vec![
            SpeakerNote { index: 0, name: "Tô Tiểu Mạt".into(), status: "confirmed".into(), ..Default::default() },
            SpeakerNote { index: 1, name: "Thủy Vân".into(), status: "confirmed".into(), ..Default::default() },
        ];
        let fb = beats(vec![quote(0, ""), quote(1, "Tô Tiểu Mạt")]);
        let problems = validate(&f, &fb);
        assert!(
            problems.iter().any(|p| p.contains("không có động từ dẫn thoại")),
            "{problems:?}"
        );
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

    // ── Planned path (Story Director) ──────────────────────────────────────

    fn planned_cfg() -> RenderConfig {
        let mut cfg = cfg(10_000);
        cfg.options.preserve_speaker_change = true;
        cfg
    }

    #[test]
    fn planned_orders_quotes_by_ocr_index() {
        let f = frame(vec![
            item("Câu một.", "dialogue"),
            item("Câu hai.", "dialogue"),
            item("Câu ba.", "dialogue"),
        ]);
        // Model trả ngược thứ tự và bỏ index 1.
        let out = render_planned(
            &f,
            &beats(vec![quote(2, ""), quote(0, "")]),
            &FramePlanMeta::default(),
            &cfg(10_000),
        );
        let one = out.text.find("Câu một.").expect("có câu một");
        let two = out.text.find("Câu hai.").expect("có câu hai");
        let three = out.text.find("Câu ba.").expect("có câu ba");
        assert!(one < two && two < three, "sai thứ tự: {}", out.text);
        assert_eq!(out.text.matches("Câu một.").count(), 1);
        assert_eq!(out.text.matches("Câu hai.").count(), 1);
        assert_eq!(out.text.matches("Câu ba.").count(), 1);
    }

    #[test]
    fn planned_quote_slots_keep_count_when_model_adds_extra_copies() {
        let f = frame(vec![item("Câu một.", "dialogue"), item("Câu hai.", "dialogue")]);
        let out = render_planned(
            &f,
            &beats(vec![quote(1, ""), quote(1, ""), quote(0, "")]),
            &FramePlanMeta::default(),
            &cfg(10_000),
        );
        assert_eq!(out.text.matches("Câu một.").count(), 1, "{}", out.text);
        assert_eq!(out.text.matches("Câu hai.").count(), 1, "{}", out.text);
        assert!(out.text.find("Câu một.").unwrap() < out.text.find("Câu hai.").unwrap());
    }

    #[test]
    fn planned_silent_frame_without_ocr_stays_empty() {
        let mut f = frame(vec![]);
        f.visual_event = "Kẻ lạ bước chân trái tới.".to_string();
        let plan = FramePlanMeta {
            role: Some("SILENT".to_string()),
            allow_empty: true,
            ..Default::default()
        };
        let out = render_planned(&f, &beats(vec![]), &plan, &cfg(10_000));
        assert_eq!(out.text, "", "{}", out.text);
        assert!(out.warnings.iter().any(|w| w.contains("silent_frame")));
    }

    #[test]
    fn planned_pose_caption_dropped_for_continuation() {
        let mut f = frame(vec![]);
        f.visual_event = "Hắn lùi chân phải về sau trên nền đất.".to_string();
        let plan = FramePlanMeta {
            role: Some("CONTINUATION".to_string()),
            ..Default::default()
        };
        let out = render_planned(
            &f,
            &beats(vec![prose("Hắn lùi chân phải về sau trên nền đất.")]),
            &plan,
            &cfg(10_000),
        );
        assert_eq!(out.text, "", "{}", out.text);
        assert!(out
            .warnings
            .iter()
            .any(|w| w.contains("pose_caption_dropped")));
    }

    #[test]
    fn planned_pose_caption_with_meaning_marker_is_kept() {
        let mut f = frame(vec![]);
        f.visual_event = String::new();
        let plan = FramePlanMeta {
            role: Some("CONTINUATION".to_string()),
            ..Default::default()
        };
        let out = render_planned(
            &f,
            &beats(vec![prose("Hắn lùi lại để chắn đường.")]),
            &plan,
            &cfg(10_000),
        );
        assert!(out.text.contains("chắn đường"), "{}", out.text);
        assert!(!out
            .warnings
            .iter()
            .any(|w| w.contains("pose_caption_dropped")));
    }

    #[test]
    fn meta_label_is_stripped_from_prose() {
        let f = frame(vec![]);
        let out = render(
            &f,
            &beats(vec![prose("Lược chủ ngữ: Nụ cười nhếch mép hiện ra.")]),
            &cfg(10_000),
        );
        assert_eq!(out.text, "Nụ cười nhếch mép hiện ra.", "{}", out.text);
        assert!(out
            .warnings
            .iter()
            .any(|w| w.contains("bỏ nhãn kỹ thuật")));
    }

    #[test]
    fn unsupported_mental_motive_is_removed() {
        let mut f = frame(vec![]);
        f.visual_event = "Tà áo choàng dài bước lùi lại trên mặt phẳng ngang.".to_string();
        let out = render(
            &f,
            &beats(vec![prose("Hắn lùi lại để giữ khoảng cách.")]),
            &cfg(10_000),
        );
        assert_eq!(out.text, "Hắn lùi lại.", "{}", out.text);
        assert!(out
            .warnings
            .iter()
            .any(|w| w.contains("bỏ mệnh đề động cơ")));
    }

    #[test]
    fn short_sfx_caption_is_not_read_standalone() {
        let mut f = frame(vec![item("Lùi", "sfx")]);
        f.visual_event = "bước lùi lại".to_string();
        let out = render_planned(
            &f,
            &beats(vec![quote(0, "")]),
            &FramePlanMeta::with_role("ACTION"),
            &cfg(10_000),
        );
        assert!(!out.text.contains("Lùi"), "{}", out.text);
        assert!(out.warnings.iter().any(|w| w.contains("caption sfx")));
    }

    #[test]
    fn expressive_cue_keeps_action_with_confirmed_name() {
        let mut f = frame(vec![item("Đi.", "dialogue")]);
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Tô Tiểu Mạt".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let out = render(
            &f,
            &beats(vec![quote(0, "bước tới nói")]),
            &cfg(10_000),
        );
        assert!(
            out.text.contains("Tô Tiểu Mạt bước tới nói:"),
            "{}",
            out.text
        );
    }

    #[test]
    fn expressive_cue_without_subject_is_dropped() {
        let f = frame(vec![item("Đi.", "dialogue")]);
        let out = render(
            &f,
            &beats(vec![quote(0, "lạnh giọng đáp")]),
            &cfg(10_000),
        );
        assert_eq!(out.text, "\"Đi.\"", "{}", out.text);
        assert!(out
            .warnings
            .iter()
            .any(|w| w.contains("thiếu chủ thể")));
    }

    #[test]
    fn generic_label_and_name_unify_to_one_speaker() {
        let mut f = frame(vec![item("VẬY…", "dialogue"), item("TẤT CẢ LÀ GIẢ.", "dialogue")]);
        f.speaker_meta = vec![
            SpeakerNote {
                index: 0,
                name: "Thủy Vân".into(),
                status: "confirmed".into(),
                ..Default::default()
            },
            SpeakerNote {
                index: 1,
                name: "Thủy Vân".into(),
                status: "confirmed".into(),
                ..Default::default()
            },
        ];
        let out = render_planned(
            &f,
            &beats(vec![quote(0, "Cô gái nói"), quote(1, "Thủy Vân đáp")]),
            &FramePlanMeta::default(),
            &cfg(10_000),
        );
        assert_eq!(
            out.text,
            "Thủy Vân nói: \"VẬY…\" \"TẤT CẢ LÀ GIẢ.\"",
            "{}",
            out.text
        );
    }

    #[test]
    fn cue_subject_with_name_is_not_duplicated() {
        let mut f = frame(vec![item("Đi.", "dialogue")]);
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Thủy Vân".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let out = render(
            &f,
            &beats(vec![quote(0, "Thủy Vân run giọng gọi")]),
            &cfg(10_000),
        );
        assert!(out.text.starts_with("Thủy Vân run giọng gọi:"), "{}", out.text);
        assert!(!out.text.to_lowercase().contains("thủy vân thủy vân"), "{}", out.text);
    }

    #[test]
    fn planned_respects_verbatim_kinds_without_speaker() {
        let mut f = frame(vec![
            item("Ầm!", "sfx"),
            item("Ba năm sau.", "caption"),
            item("Sân điện.", "location"),
        ]);
        f.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Thủy Vân".into(),
            status: "confirmed".into(),
            ..Default::default()
        }];
        let out = render_planned(
            &f,
            &beats(vec![quote(0, ""), quote(1, ""), quote(2, "")]),
            &FramePlanMeta::default(),
            &cfg(10_000),
        );
        assert!(out.text.contains("Ầm!"), "{}", out.text);
        assert!(out.text.contains("Ba năm sau."), "{}", out.text);
        assert!(out.text.contains("Sân điện."), "{}", out.text);
        assert!(!out.text.contains("Thủy Vân"), "{}", out.text);
        assert!(!out.text.contains(':'), "{}", out.text);
        assert!(!out.text.contains('"'), "{}", out.text);
    }

    #[test]
    fn f0_new_speaker_label_survives_when_preserved() {
        let mut f = frame(vec![
            item("Ngươi là ai?", "dialogue"),
            item("XIN LỖI, TA KHÔNG BIẾT.", "dialogue"),
        ]);
        f.speaker_meta = vec![
            SpeakerNote { index: 0, name: "Thủy Vân".into(), status: "confirmed".into(), ..Default::default() },
            SpeakerNote { index: 1, name: "Tô Tiểu Mạt".into(), status: "confirmed".into(), ..Default::default() },
        ];
        let fb = beats(vec![
            prose("Tô Tiểu Mạt khẽ nhíu mày."),
            quote(0, "hỏi"),
            quote(1, ""),
        ]);
        // Hành vi cũ: nhãn "Tô Tiểu Mạt đáp" bị làm mượt xoá.
        let old = render(&f, &fb, &cfg(10_000));
        assert!(
            old.warnings.iter().any(|w| w.contains("bỏ nhãn lặp")),
            "{:?}",
            old.warnings
        );
        assert!(!old.text.contains("Tô Tiểu Mạt đáp"), "{}", old.text);
        // Planned + preserve: giữ nhãn người nói mới.
        let out = render_planned(&f, &fb, &FramePlanMeta::default(), &planned_cfg());
        assert!(
            out.text.contains("Tô Tiểu Mạt đáp: \"XIN LỖI, TA KHÔNG BIẾT.\""),
            "{}",
            out.text
        );
    }

    #[test]
    fn planned_prose_budget_follows_frame_role() {
        let f = frame(vec![]);
        let fb = beats(vec![prose("Một."), prose("Hai."), prose("Ba.")]);
        let silent = FramePlanMeta {
            role: Some("SILENT".to_string()),
            allow_empty: true,
            ..Default::default()
        };
        let out = render_planned(&f, &fb, &silent, &cfg(10_000));
        assert_eq!(out.text, "", "{}", out.text);
        assert!(out
            .warnings
            .iter()
            .any(|w| w.contains("prose_budget_dropped")));

        let comedy = FramePlanMeta {
            role: Some("COMEDY".to_string()),
            ..Default::default()
        };
        let out = render_planned(&f, &fb, &comedy, &cfg(10_000));
        assert!(out.text.contains("Một.") && out.text.contains("Hai."), "{}", out.text);
        assert!(!out.text.contains("Ba."), "{}", out.text);
    }

    #[test]
    fn speaker_for_index_only_trusts_confirmed() {
        let mut f = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        f.speaker_meta = vec![
            SpeakerNote { index: 0, name: "Thủy Vân".into(), status: "confirmed".into(), ..Default::default() },
            SpeakerNote { index: 1, name: "Tô Tiểu Mạt".into(), status: "probable".into(), ..Default::default() },
        ];
        assert_eq!(speaker_for_index(&f, 0).as_deref(), Some("Thủy Vân"));
        assert_eq!(speaker_for_index(&f, 1), None);
        assert_eq!(speaker_for_index(&f, 9), None);
    }

    #[test]
    fn role_canonicalisation_accepts_snake_and_screaming() {
        assert_eq!(canonical_role("silent"), Some("SILENT"));
        assert_eq!(canonical_role("Silent"), Some("SILENT"));
        assert_eq!(canonical_role("SILENT_TONE"), None);
        assert_eq!(prose_budget("SILENT"), 0);
        assert_eq!(prose_budget("climax"), 2);
        assert_eq!(prose_budget("DIALOGUE"), 1);
        assert_eq!(prose_budget("unknown"), 1);
    }

    // ── V2.1 renderer: speaker priority, caption, dedupe, TTS split ──────

    fn confirmed(index: usize, name: &str) -> SpeakerNote {
        SpeakerNote {
            index,
            name: name.into(),
            status: "confirmed".into(),
            ..Default::default()
        }
    }

    fn unconfirmed(index: usize, name: &str, status: &str) -> SpeakerNote {
        SpeakerNote {
            index,
            name: name.into(),
            status: status.into(),
            ..Default::default()
        }
    }

    #[test]
    fn f49_first_confirmed_label_survives_drop_pass() {
        let mut f = frame(vec![
            item("Ngươi là ai?", "dialogue"),
            item("Ta là Dạ Tinh Thần.", "dialogue"),
        ]);
        f.speaker_meta = vec![
            confirmed(0, "Dạ Tinh Thần"),
            confirmed(1, "Dạ Tinh Thần"),
        ];
        let out = render_planned(
            &f,
            &beats(vec![
                prose("Dạ Tinh Thần bước ra, ánh mắt lạnh như băng."),
                quote(0, ""),
                quote(1, ""),
            ]),
            &FramePlanMeta::default(),
            &planned_cfg(),
        );
        assert!(
            !out.text.contains("Dạ Tinh Thần nói:"),
            "{}",
            out.text
        );
        assert!(out.text.contains("\"Ngươi là ai?\""), "{}", out.text);
    }

    #[test]
    fn f44_auto_added_label_is_not_dropped_in_same_pass() {
        let mut f = frame(vec![item("Quân Thường Tiếu, đợi đã!", "dialogue")]);
        f.speaker_meta = vec![confirmed(0, "Quân Thường Tiếu")];
        let out = render_planned(
            &f,
            &beats(vec![
                prose("Quân Thường Tiếu đứng dậy."),
                quote(0, ""),
            ]),
            &FramePlanMeta::default(),
            &planned_cfg(),
        );
        assert!(
            !out.text.contains("Quân Thường Tiếu nói:"),
            "{}",
            out.text
        );
        assert!(
            out.text.contains("\"Quân Thường Tiếu, đợi đã!\""),
            "{}",
            out.text
        );
        assert!(
            out.warnings.iter().any(|w| w.contains("bỏ nhãn thừa")),
            "{:?}",
            out.warnings
        );
    }

    #[test]
    fn planned_uses_stable_handle_when_speaker_unconfirmed() {
        let mut f = frame(vec![item("Ngươi trả lời đi.", "dialogue")]);
        f.speaker_meta = vec![unconfirmed(0, "kẻ chất vấn", "probable")];
        let out = render_planned(
            &f,
            &beats(vec![quote(0, "")]),
            &FramePlanMeta::default(),
            &planned_cfg(),
        );
        assert!(out.text.contains("Kẻ chất vấn nói: \"Ngươi trả lời đi.\""), "{}", out.text);
        // Legacy render giữ hành vi cũ: không đọc handle chưa xác nhận.
        let legacy = render(&f, &beats(vec![quote(0, "")]), &cfg(10_000));
        assert_eq!(legacy.text, "\"Ngươi trả lời đi.\"", "{}", legacy.text);
    }

    #[test]
    fn planned_appearance_handle_falls_back_to_generic_role() {
        let mut f = frame(vec![item("Ngươi là ai?", "dialogue")]);
        f.speaker_meta = vec![unconfirmed(0, "Người râu xám bạc", "probable")];
        let out = render_planned(
            &f,
            &beats(vec![quote(0, "")]),
            &FramePlanMeta::default(),
            &planned_cfg(),
        );
        assert!(out.text.contains("Ông lão nói: \"Ngươi là ai?\""), "{}", out.text);
        assert!(!out.text.contains("râu"), "không đọc ngoại hình: {}", out.text);
    }

    #[test]
    fn planned_tong_chu_handle_becomes_stable_role_label() {
        let mut f = frame(vec![item("Ngươi dám?", "dialogue")]);
        f.speaker_meta = vec![unconfirmed(0, "người tự xưng là tông chủ", "probable")];
        let out = render_planned(
            &f,
            &beats(vec![quote(0, "")]),
            &FramePlanMeta::default(),
            &planned_cfg(),
        );
        assert!(out.text.contains("Vị tông chủ nói: \"Ngươi dám?\""), "{}", out.text);
    }

    #[test]
    fn planned_location_caption_is_not_glued_to_dialogue() {
        let f = frame(vec![
            item("THÁI HUYỀN TRƯỞNG LÃO VIỆN", "location"),
            item("Tiếng hô vọng ra: xin mời vào!", "dialogue"),
        ]);
        let out = render_planned(
            &f,
            &beats(vec![quote(0, ""), quote(1, "")]),
            &FramePlanMeta::default(),
            &cfg(10_000),
        );
        assert!(out.text.contains("LÃO VIỆN. \"Tiếng hô"), "{}", out.text);
        assert!(!out.text.contains("LÃO VIỆN \"Tiếng"), "{}", out.text);
        assert!(
            out.warnings.iter().any(|w| w.contains("caption_terminated")),
            "{:?}",
            out.warnings
        );
        assert_eq!(
            out.ocr_dispositions[0].disposition,
            "rendered_as_caption",
            "{:?}",
            out.ocr_dispositions
        );
        assert_eq!(out.ocr_dispositions[0].dialogue_type, "location_caption");
    }

    #[test]
    fn two_identical_dialogue_ids_are_not_deduped() {
        let f = frame(vec![
            item("Đứng lại!", "dialogue"),
            item("Đứng lại!", "dialogue"),
        ]);
        let out = render_planned(
            &f,
            &beats(vec![quote(0, ""), quote(1, "")]),
            &FramePlanMeta::default(),
            &cfg(10_000),
        );
        assert_eq!(out.text.matches("Đứng lại!").count(), 2, "{}", out.text);
        assert!(out
            .ocr_dispositions
            .iter()
            .all(|d| d.disposition == "rendered_as_dialogue"));
        assert!(ocr_duplicate_indices(&f).is_empty());
    }

    #[test]
    fn raw_and_tts_text_are_separate() {
        let f = frame(vec![item("Đứng lại...!!!", "dialogue")]);
        let out = render(&f, &beats(vec![quote(0, "")]), &cfg(10_000));
        assert_eq!(out.text, out.raw_text);
        assert!(out.raw_text.contains("..."), "{}", out.raw_text);
        assert!(!out.tts_text.contains("..."), "{}", out.tts_text);
        assert!(!out.tts_text.contains("!!!"), "{}", out.tts_text);
        assert!(out.tts_text.contains("Đứng lại"), "{}", out.tts_text);
    }

    #[test]
    fn continuation_with_new_info_is_not_auto_silent() {
        let mut f = frame(vec![]);
        f.visual_event = "Hắn tiết lộ thân phận thật.".to_string();
        let plan = FramePlanMeta {
            role: Some("CONTINUATION".to_string()),
            allow_empty: true,
            ..Default::default()
        };
        let out = render_planned(&f, &beats(vec![]), &plan, &cfg(10_000));
        assert_eq!(out.text, "Hắn tiết lộ thân phận thật.", "{}", out.text);
        assert!(
            out.warnings.iter().any(|w| w.contains("continuation_missing_prose")),
            "{:?}",
            out.warnings
        );
        assert!(!out.warnings.iter().any(|w| w.contains("silent_frame")));
    }

    #[test]
    fn every_ocr_id_has_a_disposition_with_reason() {
        let f = frame(vec![
            item("Một.", "dialogue"),
            item("Ba năm sau.", "narration"),
            item("…", "dialogue"),
            item("Sân điện", "caption"),
            item("Hai.", "dialogue"),
        ]);
        let out = render_planned(
            &f,
            &beats(vec![quote(0, ""), quote(1, ""), quote(2, ""), quote(3, "")]),
            &FramePlanMeta::default(),
            &cfg(10_000),
        );
        assert_eq!(out.ocr_dispositions.len(), 5);
        for d in &out.ocr_dispositions {
            assert!(!d.disposition.is_empty(), "{d:?}");
            assert!(!d.reason.is_empty(), "{d:?}");
        }
        assert_eq!(out.ocr_dispositions[1].disposition, "rendered_as_narration");
        assert_eq!(out.ocr_dispositions[2].disposition, "excluded_with_reason");
        assert_eq!(out.ocr_dispositions[4].disposition, "rendered_as_dialogue");
    }

    #[test]
    fn speaker_coverage_is_reported_separately() {
        let mut f = frame(vec![item("Một.", "dialogue"), item("Hai.", "dialogue")]);
        f.speaker_meta = vec![confirmed(0, "Thủy Vân"), confirmed(1, "Tô Tiểu Mạt")];
        let out = render_planned(
            &f,
            &beats(vec![quote(0, "nói"), quote(1, "")]),
            &FramePlanMeta::default(),
            &planned_cfg(),
        );
        assert_eq!(out.speaker_metadata_coverage, 1.0);
        assert_eq!(out.spoken_label_coverage, 1.0);
        assert_eq!(out.speaker_change_label_coverage, 1.0);
        assert!(out.unresolved_speakers.is_empty(), "{:?}", out.unresolved_speakers);
        assert!(out.text.contains("Thủy Vân nói") && out.text.contains("Tô Tiểu Mạt đáp"));
    }

    #[test]
    fn dialogue_type_maps_supported_kinds() {
        assert_eq!(dialogue_type("dialogue"), "speech");
        assert_eq!(dialogue_type("inner_thought"), "inner_thought");
        assert_eq!(dialogue_type("offscreen_speech"), "offscreen_speech");
        assert_eq!(dialogue_type("caption"), "narrator_caption");
        assert_eq!(dialogue_type("location"), "location_caption");
        assert_eq!(dialogue_type("time"), "time_caption");
        assert_eq!(dialogue_type("sfx"), "sound_effect");
        assert_eq!(dialogue_type("decorative_text"), "decorative_text");
        assert_eq!(dialogue_type("bất kỳ"), "unknown");
    }

    #[test]
    fn planned_offscreen_speech_renders_as_dialogue() {
        let mut f = frame(vec![item("Ngoài kia có người!", "offscreen_speech")]);
        f.speaker_meta = vec![confirmed(0, "Thủy Vân")];
        let out = render_planned(
            &f,
            &beats(vec![quote(0, "")]),
            &FramePlanMeta::default(),
            &planned_cfg(),
        );
        assert!(out.text.contains("Thủy Vân nói: \"Ngoài kia có người!\""), "{}", out.text);
        assert_eq!(out.ocr_dispositions[0].dialogue_type, "offscreen_speech");
        assert_eq!(out.ocr_dispositions[0].disposition, "rendered_as_dialogue");
    }
}
