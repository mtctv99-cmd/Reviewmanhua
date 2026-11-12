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
    /// ID Vision bền vững. Hai người cùng tên nhưng khác ID phải ở hai slot.
    pub char_ids: Vec<String>,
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
    pub from_collective: usize,
    pub addressed_marks: usize,
    pub violations: usize,
    pub repaired: usize,
}

impl SpeakerStats {
    pub fn summary(&self) -> String {
        format!(
            "frames={} items={} confirmed={} probable={} unknown={} (vision={} panel={} alternation={} continuity={} appearance={} collective={}) addressed={} violations={} repaired={}",
            self.frames, self.items, self.confirmed, self.probable, self.unknown,
            self.from_vision, self.from_single_panel, self.from_alternation, self.from_continuity,
            self.from_appearance, self.from_collective, self.addressed_marks, self.violations, self.repaired
        )
    }
}

#[derive(Debug, Default, Clone)]
pub struct CastLedger {
    slots: Vec<CastSlot>,
    last_speaker: String,
    last_speaker_char_id: String,
    last_speaker_frame: usize,
    last_location: String,
}

#[cfg(test)]
impl CastLedger {
    /// (dialogues theo slot, last_speaker_frame) — chỉ để test snapshot/restore.
    pub(crate) fn state_snapshot(&self) -> (Vec<usize>, usize) {
        (self.slots.iter().map(|slot| slot.dialogues).collect(), self.last_speaker_frame)
    }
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

/// ID kỹ thuật / nhãn máy sinh: "char_1", "male_1", "female_lead", "gpt4o".
/// Không bao giờ được đọc thành tên người trong lời kể.
pub(super) fn looks_like_raw_id(s: &str) -> bool {
    let t = s.trim();
    !t.is_empty()
        // "unknown_speaker"/"narrator" là trạng thái, không phải ID kỹ thuật cần bỏ.
        && !is_unknown(t)
        && (t.contains('_')
            || (t.chars().any(|c| c.is_ascii_digit())
                && t.chars().any(|c| c.is_ascii_alphabetic()))
            || (t.len() > 24 && t.chars().all(|c| c.is_ascii_alphanumeric())))
}

fn locations_match(a: &str, b: &str) -> bool {
    let normalize = |s: &str| {
        let s = s.trim().to_lowercase();
        if matches!(s.as_str(), "" | "unknown" | "chưa rõ" | "không rõ") { String::new() } else { s }
    };
    let a = normalize(a);
    let b = normalize(b);
    a.is_empty() || b.is_empty() || a == b || a.contains(&b) || b.contains(&a)
}

/// Nhãn chung owner cho phép dùng gọi nhân vật vô danh trong lời kể.
pub const ALLOWED_HANDLES: &[&str] = &[
    "thanh niên", "cô gái", "cô nàng", "cô ta", "nàng", "ông lão", "ông già", "bà lão", "hắn", "ông ta", "anh ta", "cậu ta", "hắn ta", "tên đó", "main",
    "đám tu sĩ", "các tu sĩ", "tu sĩ", "đám người", "đám đông", "mọi người", "có người",
];

/// Từ khoá tuổi/giới trong mô tả ngoại hình → nhãn chung. Tóc/râu/áo/quần/khăn/mắt/mặt
/// KHÔNG sinh nhãn: ngoại hình không bao giờ là cách gọi.
const HANDLE_KEYWORDS: &[(&str, &[&str])] = &[
    ("bà lão", &["bà lão", "bà già"]),
    ("ông lão", &["ông lão", "ông già", "lão giả", "lão già", "lão nhân"]),
    ("cô gái", &["cô gái", "thiếu nữ", "nữ sinh", "cô bé", "cô nàng"]),
    ("thanh niên", &["thanh niên", "thiếu niên", "nam sinh", "cậu bé", "chàng trai"]),
    ("hắn", &["người đàn ông", "đàn ông", "nam giới", "gã", "hán tử", "đại hán", "nam nhân", "nam tử"]),
];

/// Nhãn người có thể xuất hiện trong visual_event. Bỏ "gã" (đại từ quá mơ hồ).
const VISUAL_HANDLES: &[&str] = &[
    "bà lão", "bà già", "ông lão", "ông già", "lão giả", "lão già", "lão nhân",
    "cô gái", "thiếu nữ", "nữ sinh", "cô bé", "cô nàng",
    "thanh niên", "thiếu niên", "nam sinh", "cậu bé", "chàng trai",
    "người đàn ông", "đàn ông", "hán tử", "đại hán", "nam nhân", "nam tử",
];

/// Người nói là đám đông: nhãn chung + ID nhóm ổn định (không phải tên riêng).
pub(super) const COLLECTIVE_LABEL: &str = "đám tu sĩ";
pub(super) const COLLECTIVE_ID: &str = "group:tu_si";

/// Nhãn đám đông phải suy đúng từ cụm trong visual_event, không mặc định "tu sĩ".
fn collective_handle(visual_event: &str) -> Option<(&'static str, &'static str)> {
    let key = normalize_key(visual_event);
    if ["các tu sĩ", "đám tu sĩ", "ba tu sĩ", "tu sĩ vây quanh", "tu sĩ xung quanh"]
        .iter()
        .any(|phrase| contains_phrase(&key, phrase))
    {
        Some((COLLECTIVE_LABEL, COLLECTIVE_ID))
    } else if contains_phrase(&key, "đám người")
        || contains_phrase(&key, "đám đông")
        || contains_phrase(&key, "vây xem")
        || contains_phrase(&key, "bàn tán")
        || contains_phrase(&key, "xung quanh")
    {
        Some(("đám đông", "group:dam_nguoi"))
    } else if contains_phrase(&key, "mọi người") {
        Some(("mọi người", "group:moi_nguoi"))
    } else {
        None
    }
}

fn collective_id(label: &str) -> &'static str {
    match label {
        "đám đông" => "group:dam_nguoi",
        "mọi người" => "group:moi_nguoi",
        "có người" => "group:co_nguoi",
        _ => COLLECTIVE_ID,
    }
}

/// Quote nói về nhân vật ở ngôi thứ ba ("hắn", "anh ta", "cậu ta", "hắn ta"...) trong cảnh đám đông:
/// không thể là lời của chính nhân vật đó.
fn quote_excludes_named_speaker(quote: &str) -> bool {
    let raw_key = normalize_key(quote);
    let normalized = raw_key.replace(
        |c: char| c.is_ascii_punctuation() || matches!(c, '…' | '“' | '”' | '‘' | '’' | '«' | '»'),
        " ",
    );
    let key = normalized.split_whitespace().collect::<Vec<_>>().join(" ");
    [
        "hắn", "nó", "tên này", "kẻ này", "thằng này",
        "anh ta", "cậu ta", "hắn ta",
        "ma đầu", "mộc đầu",
    ]
    .iter()
    .any(|word| {
        key == *word
            || key.starts_with(&format!("{word} "))
            || key.ends_with(&format!(" {word}"))
            || key.contains(&format!(" {word} "))
    })
}

/// Quote là tiếng hô hoán báo động của người quan sát / đám đông hoặc câu quát mắng của thuộc hạ:
/// không thể là lời của nhân vật chính đứng nhìn trong cảnh.
pub(super) fn is_bystander_or_crowd_exclamation(quote: &str) -> bool {
    let lq = quote.trim().to_lowercase();
    if lq.is_empty() { return false; }
    // 1. Tiếng quát mắng / ngăn cản của lính canh / thuộc hạ
    const REBUKES: &[&str] = &[
        "to gan", "dám vô lễ", "vương của bọn ta", "chủ nhân của bọn ta",
        "ngươi lại dám", "lại dám vô lễ", "dám bất kính",
    ];
    if REBUKES.iter().any(|r| lq.contains(r)) {
        return true;
    }
    // 2. Báo động / tiếng reo hò của đám đông quan sát
    const CRIES: &[&str] = &[
        "nhìn kìa", "mau nhìn", "mau xem", "xem kìa", "chạy mau", "mau chạy",
        "địch tập kích", "có địch", "cứu mạng", "có người đến",
    ];
    if CRIES.iter().any(|c| lq.contains(c)) {
        return true;
    }
    // 3. Thông báo xuất hiện ("Có ... đến rồi / tới rồi")
    if (lq.starts_with("có ") || lq.starts_with("đã có "))
        && (lq.contains("đến rồi") || lq.contains("tới rồi") || lq.contains("xuất hiện"))
    {
        return true;
    }
    // 4. Tiếng hô đến / tới nơi có dấu cảm thán
    if lq.ends_with("đến rồi!") || lq.ends_with("tới rồi!") || lq.ends_with("giáng lâm rồi!")
        || lq.ends_with("đến rồi!?") || lq.ends_with("tới rồi!?") || lq.ends_with("đến rồi?!") || lq.ends_with("tới rồi?!")
    {
        const PRONOUNS: &[&str] = &["ngươi", "huynh", "chàng", "cậu", "mày", "ta", "bản tọa", "lão tử", "chúng ta", "bọn ta"];
        let words: Vec<&str> = lq.split_whitespace().collect();
        if !words.iter().any(|w| PRONOUNS.contains(w)) {
            return true;
        }
    }
    false
}

fn contains_phrase(hay: &str, needle: &str) -> bool {
    hay == needle
        || hay.starts_with(&format!("{needle} "))
        || hay.contains(&format!(" {needle} "))
        || hay.ends_with(&format!(" {needle}"))
}

pub(super) fn is_generic_handle(s: &str) -> bool {
    ALLOWED_HANDLES.contains(&normalize_key(s).as_str())
}

/// Vision đôi khi trả speaker_id bằng mô tả ngoại hình ("Râu quai nón", "Người cầm
/// micro"). Đó không phải tên riêng; không được biến thành canonical name.
pub(super) fn is_descriptor_label(s: &str) -> bool {
    const DESCRIPTOR_STARTS: &[&str] = &[
        "râu", "tóc", "áo", "quần", "mắt", "da", "mặt", "thân", "người", "kẻ",
        "gã", "cô", "ông", "bà", "anh", "chị", "em", "lão", "vị",
        "thiếu nữ", "thiếu niên", "thanh niên", "nam sinh", "nữ sinh", "học sinh",
        "chàng trai", "cô gái", "cô bé", "cô nàng", "cậu bé", "ông già", "bà già",
        "lão già", "lão giả", "đàn ông", "người đàn ông", "phụ nữ", "người phụ nữ",
        "hán tử", "đại hán", "nam nhân", "nam tử", "đàn", "phụ", "giáo viên",
        "hiệu trưởng", "pháp sư", "chiến sĩ", "quái", "thú", "bóng",
    ];
    let lower = normalize_key(s);
    if lower.is_empty() { return false; }
    // Cụm nhiều từ ("Nữ Sinh", "Đàn Ông") luôn là nhãn chung, kể cả Title Case.
    if DESCRIPTOR_STARTS.iter().any(|prefix| prefix.contains(' ') && contains_phrase(&lower, prefix)) {
        return true;
    }
    // Chữ hoa sau từ đầu = biệt danh có tên riêng ("Lão Ngụy"), không phải mô tả.
    if s.split_whitespace().skip(1).any(|word| word.chars().next().is_some_and(char::is_uppercase)) {
        return false;
    }
    // So khớp theo cụm trên biên từ: "thanh niên"/"ông lão" khớp, tên riêng không.
    DESCRIPTOR_STARTS.iter().any(|prefix| contains_phrase(&lower, prefix))
        || lower.contains("râu ")
        || lower.contains("tóc ")
        || lower.contains(" mặc ")
}

/// Tên do Vision trả về nhưng thực chất là mô tả ngoại hình ("thanh niên tóc bạc",
/// "người đội khăn xanh"). Không dùng làm danh tính; biệt danh như "Lão Ngụy" vẫn giữ.
pub(super) fn is_appearance_name(s: &str) -> bool {
    let lower = s.trim().to_lowercase();
    if lower.is_empty() { return false; }
    const TOKENS: &[&str] = &["tóc", "râu", "áo", "quần", "khăn", "kính", "mũ", "nón", "búi", "giày", "mắt", "da", "mặt"];
    // So theo token: "giáo chủ"/"hắc báo" không được khớp "áo".
    lower.starts_with("người ")
        || lower
            .split(|c: char| !c.is_alphanumeric())
            .any(|word| TOKENS.contains(&word))
}

/// Nhãn chung thuần mô tả ("Đàn ông trung niên", "Nữ Sinh") không phải danh tính.
/// Biệt danh có tên riêng viết hoa ("Lão Ngụy") vẫn được giữ.
pub(super) fn is_generic_descriptor(s: &str) -> bool {
    is_descriptor_label(s)
}

/// Nhãn không được dùng làm danh tính người nói.
pub(super) fn is_identity_label(s: &str) -> bool {
    is_appearance_name(s) || is_generic_descriptor(s)
}

/// Nhân vật chưa có tên riêng: chỉ nhãn tuổi/giới chung được dùng làm cách gọi
/// ("thanh niên", "cô gái", "ông lão"…). Ngoại hình (tóc, râu, áo…) không sinh nhãn.
pub fn appearance_handle(appearance: &str) -> String {
    let lower = normalize_key(appearance);
    if lower.is_empty() { return String::new(); }
    HANDLE_KEYWORDS
        .iter()
        .find(|(_, keywords)| keywords.iter().any(|keyword| contains_phrase(&lower, keyword)))
        .map(|(handle, _)| handle.to_string())
        .unwrap_or_default()
}

pub fn is_unknown(s: &str) -> bool {
    let t = s.trim().to_lowercase();
    t.is_empty() || t == UNKNOWN || t == "?" || t == "unknown" || t == "narrator" || t == "system"
}

/// Chỉ số char bắt đầu cửa sổ trước vị trí byte pos.
pub(super) fn char_start_before(text: &str, pos: usize, max_chars: usize) -> usize {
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
                    char_ids: Vec::new(),
                    appearance: String::new(),
                    first_frame: 0,
                    last_frame: 0,
                    dialogues: 0,
                });
            }
        }
    }

    fn observe(&mut self, frame_index: usize, ev: &FrameEvidence, canonicalize: &dyn Fn(&str) -> String) {
        let mut observed: Vec<(String, Vec<String>, Option<String>)> = Vec::new();
        for c in &ev.characters {
            let mut name = canonicalize(&c.name);
            let mut generic = false;
            if name.trim().is_empty() {
                // Không có tên riêng: nhãn tuổi/giới chung (nếu có) thay cho tên.
                name = appearance_handle(&c.appearance);
                generic = !name.is_empty();
            }
            if name.trim().is_empty() || (is_identity_label(&name) && !is_generic_handle(&name)) { continue; }
            let id = c.id.trim();
            // Slot nhãn chung không lấy ngoại hình làm khoá: tránh kéo nhãn sai vào quote.
            let hints = if generic { vec![c.id.clone()] } else { vec![c.id.clone(), c.appearance.clone()] };
            observed.push((name, hints, (!id.is_empty()).then(|| id.to_string())));
        }
        for ocr in &ev.ocr_typed {
            let raw = ocr.speaker_id.trim();
            if is_unknown(raw) || looks_like_raw_id(raw) { continue; }
            let name = canonicalize(strip_technical_prefix(raw));
            if name.trim().is_empty() || is_descriptor_label(&name) { continue; }
            observed.push((name, vec![raw.to_string()], None));
        }
        for (name, hints, char_id) in observed {
            let slot = self.slot_mut(&name, char_id.as_deref());
            slot.last_frame = frame_index;
            if slot.first_frame == 0 { slot.first_frame = frame_index; }
            if let Some(id) = &char_id {
                if !slot.char_ids.iter().any(|existing| existing.eq_ignore_ascii_case(id)) {
                    slot.char_ids.push(id.clone());
                }
            }
            for hint in hints {
                let hint = canonicalize(hint.trim());
                if hint.trim().is_empty() { continue; }
                if !slot.matches(&hint) { slot.keys.push(hint); }
            }
        }
    }

    /// Slot theo ID trước. Nếu slot cùng tên đã mang ID khác thì tách slot mới
    /// thay vì gộp hai người trùng nhãn làm một.
    fn slot_mut(&mut self, canonical: &str, char_id: Option<&str>) -> &mut CastSlot {
        if let Some(id) = char_id {
            if let Some(pos) = self.slots.iter().position(|s| s.char_ids.iter().any(|existing| existing.eq_ignore_ascii_case(id))) {
                return &mut self.slots[pos];
            }
        }
        let key = normalize_key(canonical);
        if let Some(pos) = self
            .slots
            .iter()
            .position(|s| normalize_key(&s.canonical) == key || s.matches(&key))
        {
            let conflict = char_id.is_some_and(|id| {
                !self.slots[pos].char_ids.is_empty()
                    && !self.slots[pos].char_ids.iter().any(|existing| existing.eq_ignore_ascii_case(id))
            });
            if !conflict {
                return &mut self.slots[pos];
            }
        }
        self.slots.push(CastSlot {
            canonical: canonical.trim().to_string(),
            keys: vec![canonical.trim().to_string()],
            char_ids: char_id.map(|id| vec![id.to_string()]).unwrap_or_default(),
            appearance: String::new(),
            first_frame: 0,
            last_frame: 0,
            dialogues: 0,
        });
        self.slots.last_mut().expect("vừa push")
    }

    pub fn find(&self, key: &str) -> Option<&CastSlot> {
        let raw = key.trim();
        if raw.is_empty() { return None; }
        if let Some(slot) = self.slots.iter().find(|s| s.char_ids.iter().any(|id| id.eq_ignore_ascii_case(raw))) {
            return Some(slot);
        }
        let k = normalize_key(strip_technical_prefix(key));
        if k.is_empty() { return None; }
        self.slots
            .iter()
            .find(|s| normalize_key(&s.canonical) == k || s.matches(&k))
    }

    pub fn canonical_of(&self, key: &str) -> Option<String> {
        self.find(key).map(|s| s.canonical.clone())
    }

    /// ID bền vững của người nói, LUÔN thuộc characters[] của chính frame:
    /// ID thô trong frame → ID slot còn xuất hiện trong frame → 1 nhân vật khớp nhãn
    /// → ứng viên duy nhất do appearance/continuity phân giải → rỗng khi mơ hồ.
    fn resolve_char_id(&self, ev: &FrameEvidence, raw: &str, canonical: &str, source: &str) -> String {
        let raw = raw.trim();
        if !raw.is_empty() && ev.characters.iter().any(|c| c.id.trim().eq_ignore_ascii_case(raw)) {
            return raw.to_string();
        }
        let key = normalize_key(canonical);
        if key.is_empty() || is_unknown(canonical) {
            return String::new();
        }
        let mut ids: Vec<String> = self
            .slots
            .iter()
            .filter(|s| normalize_key(&s.canonical) == key || s.matches(&key))
            .flat_map(|s| s.char_ids.iter().cloned())
            .filter(|id| ev.characters.iter().any(|c| c.id.trim().eq_ignore_ascii_case(id)))
            .collect();
        ids.sort();
        ids.dedup();
        if ids.len() == 1 { return ids.pop().unwrap_or_default(); }
        let label = |c: &super::types::FrameCharacter| -> String {
            let name = c.name.trim();
            if name.is_empty() { appearance_handle(&c.appearance) } else { name.to_string() }
        };
        let matching: Vec<&str> = ev
            .characters
            .iter()
            .filter(|c| !c.id.trim().is_empty() && normalize_key(&label(c)) == key)
            .map(|c| c.id.trim())
            .collect();
        if let [id] = matching.as_slice() { return id.to_string(); }

        // Người nói chỉ được phân giải nhờ ngoại hình/panel/continuity: gán ID của
        // nhân vật duy nhất chưa có tên trong frame, tránh bịa ID ngoài cast.
        let resolved_visually = matches!(source, "appearance" | "continuity");
        let unnamed: Vec<&super::types::FrameCharacter> = ev
            .characters
            .iter()
            .filter(|c| c.name.trim().is_empty() && !c.id.trim().is_empty())
            .collect();
        if resolved_visually {
            if unnamed.len() == 1 {
                // Người vô danh duy nhất = người nói. Nếu sổ đã biết ID cast của họ
                // (bench_q) thì dùng ID cast, đừng tách thành entity mới theo frame.
                let mut known: Vec<String> = self
                    .slots
                    .iter()
                    .filter(|s| normalize_key(&s.canonical) == key || s.matches(&key))
                    .flat_map(|s| s.char_ids.iter().cloned())
                    .collect();
                known.sort();
                known.dedup();
                if known.len() == 1 { return known.pop().unwrap_or_default(); }
                return unnamed[0].id.trim().to_string();
            }
            if source == "appearance" && unnamed.len() > 1 {
                // Appearance chỉ khớp một người: chọn nhân vật vô danh tự tin nhất.
                let mut ranked = unnamed.clone();
                ranked.sort_by(|a, b| b.confidence.total_cmp(&a.confidence));
                if ranked[0].confidence > ranked[1].confidence {
                    return ranked[0].id.trim().to_string();
                }
            }
        }
        if ev.characters.len() == 1 && is_generic_handle(canonical) {
            return ev.characters[0].id.trim().to_string();
        }
        String::new()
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
        // Đuôi tên trùng chức danh ("Ngụy lão" → "lão") không chứng minh ai được gọi.
        const TITLE_TAILS: &[&str] = &[
            "lão", "chủ", "môn", "gia", "đại", "nhân", "ông", "bà", "cô", "chú",
            "anh", "em", "tử", "nữ", "nam", "tướng", "quân", "phái", "đường",
        ];
        let mut best: Option<(usize, String)> = None;
        for slot in &self.slots {
            // Nhãn chung ("thanh niên") không phải tên được gọi trong quote.
            if is_generic_handle(&slot.canonical) { continue; }
            for key in &slot.keys {
                let key = normalize_key(key);
                if key.is_empty() || key.len() < 3 || looks_like_raw_id(&key) { continue; }
                let tail = key.split_whitespace().last().unwrap_or(&key).to_string();
                let head_join = head.join(" ");
                let hit = head_join.contains(&key)
                    || (tail.chars().count() >= 4
                        && !TITLE_TAILS.contains(&tail.as_str())
                        && head.iter().any(|w| w == &tail));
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

    /// Continuity chỉ dùng khi bằng chứng panel/visual không chỉ người khác:
    /// frame nhiều nhân vật, hoặc visual gọi nhãn người khác người nói cũ → cấm nối mạch.
    fn continuity_allowed(&self, ev: &FrameEvidence, addressed: &str) -> bool {
        if self.last_speaker.is_empty() { return false; }
        // Nhiều nhân vật trong frame chỉ chặn khi có người khác ngoài người vô danh
        // và người đang được gọi trong quote.
        let only_addressed = ev.characters.iter().all(|c| {
            c.name.trim().is_empty()
                || (!addressed.is_empty() && normalize_key(&c.name) == normalize_key(addressed))
        });
        if ev.characters.len() > 1 && !only_addressed { return false; }
        let mut source = normalize_key(&ev.visual_event);
        for name in &ev.characters_visible {
            source.push(' ');
            source.push_str(&normalize_key(name));
        }
        if source.is_empty() { return true; }
        if contains_phrase(&source, &normalize_key(&self.last_speaker)) { return true; }
        let last_handles: Vec<String> = self
            .find(&self.last_speaker)
            .map(|slot| {
                std::iter::once(&slot.canonical)
                    .chain(slot.keys.iter())
                    .filter_map(|key| {
                        let handle = appearance_handle(key);
                        (!handle.is_empty()).then_some(handle)
                    })
                    .collect()
            })
            .unwrap_or_default();
        VISUAL_HANDLES
            .iter()
            .filter(|keyword| contains_phrase(&source, keyword))
            .map(|keyword| appearance_handle(keyword))
            .all(|handle| last_handles.contains(&handle))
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
                if name.trim().is_empty() || (is_identity_label(&name) && !is_generic_handle(&name)) { continue; }
                match panel.iter_mut().find(|(n, _)| n == &name) {
                    Some(entry) => entry.1 = entry.1.max(c.confidence),
                    None => panel.push((name, c.confidence)),
                }
            }
            panel.sort_by(|a, b| b.1.total_cmp(&a.1));
            // Chỉ coi cả frame là đám đông khi không có tên riêng nào trong panel,
            // hoặc có quote nói về nhân vật ở ngôi thứ ba (không thể là người đó nói).
            let named_in_panel = panel.iter().any(|(name, _)| {
                !is_generic_handle(name) && !is_identity_label(name) && !is_descriptor_label(name)
            });
            let collective = collective_handle(&ev.visual_event);
            // inner_thought không bao giờ là lời của cả đám đông.
            let frame_collective = collective.is_some()
                && (!named_in_panel
                    || ev.ocr_typed.iter().any(|item| {
                        item.kind == "dialogue"
                            && (quote_excludes_named_speaker(item.preferred_text())
                                || is_bystander_or_crowd_exclamation(item.preferred_text()))
                    }));

            let frame_has_crowd_exclamation = ev.ocr_typed.iter().any(|item| {
                (item.kind == "dialogue" || item.kind == "inner_thought")
                    && is_bystander_or_crowd_exclamation(item.preferred_text())
            });

            let dialogue_positions: Vec<usize> = ev
                .ocr_typed
                .iter()
                .enumerate()
                .filter(|(_, o)| o.kind == "dialogue" || o.kind == "inner_thought")
                .map(|(i, _)| i)
                .collect();
            let dialogue_count = dialogue_positions.len();
            let mut frame_speaker = String::new();
            let mut frame_char_id = String::new();

            for idx in dialogue_positions.iter() {
                let quote_owned = ev.ocr_typed[*idx].preferred_text().to_string();
                let addressed = self.addressed_in_quote(&quote_owned).unwrap_or_default();
                stats.items += 1;
                if !addressed.is_empty() { stats.addressed_marks += 1; }

                let raw = ev.ocr_typed[*idx].speaker_id.trim().to_string();
                let mut resolved: Option<(String, &'static str, &'static str)> = None;
                let mut unverified_named_speaker = false;

                if !is_unknown(&raw) && !is_bystander_or_crowd_exclamation(&quote_owned) {
                    let candidate = canonicalize(strip_technical_prefix(&raw));
                    let observed_confidence = ev.characters.iter().find_map(|character| {
                        let same_id = !character.id.trim().is_empty()
                            && character.id.trim().eq_ignore_ascii_case(&raw);
                        let observed_name = canonicalize(&character.name);
                        let same_name = !character.name.trim().is_empty()
                            && (normalize_key(&observed_name) == normalize_key(&candidate)
                                || normalize_key(&character.name) == normalize_key(&raw));
                        (same_id || same_name).then_some(character.confidence)
                    });
                    // Story Art/alias can canonicalize a name, but cannot prove this frame's speaker.
                    if let Some(conf) = observed_confidence.filter(|confidence| *confidence >= 0.5) {
                        let canonical = self
                            .find(&candidate)
                            .or_else(|| self.find(&raw))
                            .map(|slot| slot.canonical.clone())
                            .unwrap_or(candidate);
                        let status = if conf >= 0.85 { "confirmed" } else { "probable" };
                        resolved = Some((canonical, status, "vision"));
                    } else if !looks_like_raw_id(&raw)
                        && candidate.chars().count() > 1
                        && !is_descriptor_label(&candidate)
                        && !is_appearance_name(&candidate)
                    {
                        unverified_named_speaker = true;
                    }
                }

                if resolved.is_none()
                    && !unverified_named_speaker
                    && !is_unknown(&raw)
                    && !looks_like_raw_id(&raw)
                {
                    if let Some(slot) = self.find_by_appearance(&raw) {
                        resolved = Some((slot.canonical.clone(), "probable", "appearance"));
                    }
                }
                if resolved.is_none()
                    && is_unknown(&raw)
                    && panel.iter().all(|(name, _)| is_generic_handle(name))
                {
                    // Người nói không rõ nhưng trong khung có đúng một ngoại hình khớp cast
                    // đã biết. Ngoại hình chỉ dùng để so khớp, không tạo danh tính mới.
                    let matches: std::collections::HashSet<String> = ev
                        .characters
                        .iter()
                        .map(|c| c.appearance.trim())
                        .filter(|appearance| !appearance.is_empty())
                        .filter_map(|appearance| self.find_by_appearance(appearance).map(|slot| slot.canonical.clone()))
                        .collect();
                    if matches.len() == 1 {
                        resolved = Some((matches.into_iter().next().unwrap(), "probable", "appearance"));
                    }
                }

                if resolved.is_none() && !unverified_named_speaker && !looks_like_raw_id(&raw) {
                    // Người được gọi trong quote bị loại cả khi panel lưu họ bằng nhãn chung.
                    let addressed_ids: Vec<String> = self
                        .find(&addressed)
                        .map(|slot| slot.char_ids.clone())
                        .unwrap_or_default();
                    let panel_ids = |name: &str| -> Vec<String> {
                        let key = normalize_key(name);
                        ev.characters
                            .iter()
                            .filter(|c| {
                                let label = if c.name.trim().is_empty() {
                                    appearance_handle(&c.appearance)
                                } else {
                                    c.name.clone()
                                };
                                normalize_key(&label) == key
                            })
                            .map(|c| c.id.clone())
                            .filter(|id| !id.is_empty())
                            .collect()
                    };
                    let candidates: Vec<&(String, f32)> = panel
                        .iter()
                        .filter(|(n, _)| {
                            let key = normalize_key(n);
                            if key == normalize_key(&addressed) { return false; }
                            if (quote_excludes_named_speaker(&quote_owned)
                                || is_bystander_or_crowd_exclamation(&quote_owned))
                                && !is_generic_handle(n)
                            {
                                return false;
                            }
                            !panel_ids(n)
                                .iter()
                                .any(|id| addressed_ids.iter().any(|a| a.eq_ignore_ascii_case(id)))
                        })
                        .collect();
                    let continuity_ok = self.continuity_allowed(ev, &addressed);
                    // Vision hay đổi nhãn location giữa hai frame cùng cảnh ("dưới gốc cây"
                    // → "ngoài trời"): nếu frame chỉ có người vô danh (hoặc đúng người
                    // được gọi trong quote) thì location không đủ để cắt mạch.
                    let only_addressed_named = ev.characters.iter().all(|c| {
                        c.name.trim().is_empty()
                            || (!addressed.is_empty() && normalize_key(&c.name) == normalize_key(&addressed))
                    });
                    let continuity_scene = continuity_ok
                        && !self.last_speaker.is_empty()
                        && frame_index > self.last_speaker_frame
                        && frame_index <= self.last_speaker_frame + 3
                        && ev.scene_transition != "scene_break"
                        && (locations_match(&ev.location, &self.last_location) || only_addressed_named);
                    let deferential = ["vâng", "dạ", "tuân lệnh", "bẩm", "tham kiến", "kính cẩn", "lĩnh mệnh"];
                    let lq = quote_owned.to_lowercase();
                    let is_deferential = deferential.iter().any(|d| {
                        lq.starts_with(d) || lq.contains(&format!(" {d}")) || lq.contains(&format!("{d},")) || lq.contains(&format!("{d}."))
                    });
                    let is_crowd = frame_has_crowd_exclamation || is_bystander_or_crowd_exclamation(&quote_owned);
                    if candidates.len() == 1 && candidates[0].1 >= 0.5 && !is_deferential && !is_crowd {
                        let candidate = candidates[0].0.clone();
                        if continuity_scene
                            && (self.find(&candidate).is_none() || is_descriptor_label(&candidate))
                        {
                            // Ứng viên chỉ là mô tả ngoại hình, không phải tên: nối người nói frame trước.
                            resolved = Some((self.last_speaker.clone(), "probable", "continuity"));
                        } else {
                            // Nhãn panel có thể là alias/ngoại hình: ưu tiên tên chuẩn trong sổ.
                            let name = self.find(&candidate).map(|slot| slot.canonical.clone()).unwrap_or(candidate);
                            resolved = Some((name, "probable", "single_panel"));
                        }
                    } else if alternation
                        && candidates.len() == 2
                        && dialogue_count == 1
                        && !self.last_speaker.is_empty()
                        && frame_index <= self.last_speaker_frame + 3
                    {
                        // Hai người cùng tên phải khác ID mới tính là "người khác".
                        let other_id = |name: &str| -> String {
                            let key = normalize_key(name);
                            let mut ids: Vec<&str> = ev
                                .characters
                                .iter()
                                .filter(|c| !c.id.is_empty() && normalize_key(&c.name) == key)
                                .map(|c| c.id.as_str())
                                .collect();
                            ids.sort_unstable();
                            ids.dedup();
                            (ids.len() == 1).then(|| ids[0].to_string()).unwrap_or_default()
                        };
                        if let Some(other) = candidates.iter().find(|(n, _)| {
                            let id = other_id(n);
                            normalize_key(n) != normalize_key(&self.last_speaker)
                                || (!id.is_empty()
                                    && !self.last_speaker_char_id.is_empty()
                                    && !id.eq_ignore_ascii_case(&self.last_speaker_char_id))
                        }) {
                            let name = self.find(&other.0).map(|slot| slot.canonical.clone()).unwrap_or_else(|| other.0.clone());
                            resolved = Some((name, "probable", "alternation"));
                        }
                    } else if continuity_scene
                        && !is_crowd
                        && !is_deferential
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

                // Chỉ hạ MỘT quote về đám đông khi chính quote đó nói về người khác ở
                // ngôi thứ ba, hoặc chưa ai xác định được. Speaker đã xác định mà quote
                // không nhắc ngôi thứ ba thì giữ nguyên trừ khi chỉ là suy đoán single_panel/continuity
                // trong frame có đám đông đang bàn tán.
                let named_resolved = resolved.as_ref().is_some_and(|(name, _, _)| {
                    !is_identity_label(name) && !is_generic_handle(name) && !is_descriptor_label(name)
                });
                let collective_override = frame_collective
                    && ev.ocr_typed[*idx].kind == "dialogue"
                    && match resolved.as_ref() {
                        None => true,
                        Some((_, _, source)) if *source == "single_panel" || *source == "continuity" => true,
                        Some(_) if named_resolved => quote_excludes_named_speaker(&quote_owned),
                        _ => false,
                    };
                if collective_override {
                    if let Some((label, _)) = collective {
                        resolved = Some((label.to_string(), "probable", "collective"));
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
                            "collective" => stats.from_collective += 1,
                            _ => stats.from_vision += 1,
                        }
                        let char_id = if source == "collective" {
                            collective_id(&name).to_string()
                        } else {
                            self.resolve_char_id(ev, &raw, &name, source)
                        };
                        frame_speaker = name.clone();
                        frame_char_id = char_id.clone();
                        SpeakerNote { index: *idx, name, status: status.to_string(), source: source.to_string(), addressed: addressed.clone(), char_id }
                    }
                    None if frame_collective
                        && ev.ocr_typed[*idx].kind == "dialogue"
                        && collective.is_some() => {
                        // Đám đông có mặt trong cảnh nhưng không ai được đặt tên.
                        let (label, id) = collective.unwrap();
                        ev.ocr_typed[*idx].speaker_id = label.to_string();
                        stats.probable += 1;
                        stats.from_collective += 1;
                        frame_speaker = label.to_string();
                        frame_char_id = id.to_string();
                        SpeakerNote {
                            index: *idx,
                            name: label.to_string(),
                            status: "probable".to_string(),
                            source: "collective".to_string(),
                            addressed: addressed.clone(),
                            char_id: id.to_string(),
                        }
                    }
                    None => {
                        ev.ocr_typed[*idx].speaker_id = UNKNOWN.to_string();
                        stats.unknown += 1;
                        SpeakerNote { index: *idx, name: UNKNOWN.to_string(), status: "unknown".to_string(), source: "unresolved".to_string(), addressed: addressed.clone(), char_id: String::new() }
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
                self.last_speaker_char_id = frame_char_id;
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
                    && !is_unknown(n)
                    && !is_identity_label(n)
                    && !is_generic_handle(n)
                    && !is_descriptor_label(n)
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

/// Frame có >=2 nhân vật cùng tên nhưng khác ID: suy luận theo tên là mơ hồ.
fn name_has_multiple_ids(ev: &FrameEvidence, name: &str) -> bool {
    let key = normalize_key(name);
    if key.is_empty() { return false; }
    let mut ids: Vec<&str> = ev
        .characters
        .iter()
        .filter(|c| !c.id.is_empty() && normalize_key(&c.name) == key)
        .map(|c| c.id.as_str())
        .collect();
    ids.sort_unstable();
    ids.dedup();
    ids.len() > 1
}

/// Text có token nào trông như ID kỹ thuật ("char_1", "male_1", "female_lead")?
fn text_has_raw_id(text: &str) -> bool {
    text.split(|c: char| !(c.is_alphanumeric() || c == '_'))
        .any(looks_like_raw_id)
}

/// Soát lời kể: quote đã xác thực người nói không được gắn cho nhân vật khác;
/// quote chưa rõ người nói thì không được gắn tên nào cả.
pub fn verify_attribution(text: &str, ev: &FrameEvidence, vocab: &[String]) -> Vec<String> {
    let mut problems = Vec::new();
    if text_has_raw_id(text) {
        problems.push(format!("frame {}: lộ ID kỹ thuật trong lời kể", ev.frame_index));
    }
    for line in ev.must_include_lines() {
        if line.kind != "dialogue" && line.kind != "inner_thought" { continue; }
        if name_has_multiple_ids(ev, &line.speaker) { continue; }
        let needle = format!("\"{}\"", super::types::normalize_ellipsis(&line.text));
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
        if name_has_multiple_ids(ev, &line.speaker) { continue; }
        let needle = format!("\"{}\"", super::types::normalize_ellipsis(&line.text));
        let Some(pos) = out.find(&needle) else { continue };
        let start_byte = char_start_before(&out, pos, 70);
        let window = out[start_byte..pos].to_string();
        let Some((wrong, _)) = last_name_before(&window, vocab) else { continue };
        if is_descriptor_label(&wrong) || is_generic_handle(&wrong) || is_unknown(&wrong) {
            continue;
        }
        if normalize_key(&wrong) == normalize_key(&line.speaker) { continue; }
        let lowered_window: Vec<char> = window.to_lowercase().chars().collect();
        let needle_chars: Vec<char> = wrong.to_lowercase().chars().collect();
        if needle_chars.is_empty() || needle_chars.len() > lowered_window.len() { continue; }
        let mut found: Option<usize> = None;
        for start in (0..=lowered_window.len() - needle_chars.len()).rev() {
            if lowered_window[start..start + needle_chars.len()] == needle_chars[..] {
                let left_ok = start == 0 || !lowered_window[start - 1].is_alphabetic();
                let right_ok = start + needle_chars.len() == lowered_window.len()
                    || !lowered_window[start + needle_chars.len()].is_alphabetic();
                if left_ok && right_ok {
                    found = Some(start);
                    break;
                }
            }
        }
        let Some(rel_char) = found else { continue };
        let prefix_before_wrong: String = lowered_window[..rel_char].iter().collect();
        let prefix_trimmed = prefix_before_wrong.trim_end();
        const CLASSIFIERS: &[&str] = &["con", "đám", "bọn", "lũ", "các", "những", "tên", "gã", "loài"];
        if CLASSIFIERS.iter().any(|c| prefix_trimmed.ends_with(c)) {
            continue;
        }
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
    fn bible_alias_does_not_prove_speaker_without_current_frame_observation() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Mạc Huy Anh".into(), vec!["Muk Hwi Yeong".into()])]);
        let mut facts = vec![frame(10, vec![], vec![dialogue("Đi thôi!", "Muk Hwi Yeong")])];
        let canonicalize = |s: &str| {
            if s.eq_ignore_ascii_case("Muk Hwi Yeong") { "Mạc Huy Anh".to_string() } else { s.to_string() }
        };
        let stats = ledger.resolve_batch(&mut facts, &canonicalize, true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, UNKNOWN);
        assert_eq!(facts[0].speaker_meta[0].status, "unknown");
        assert_eq!(stats.unknown, 1);
    }

    #[test]
    fn current_frame_character_id_can_be_canonicalized_through_bible() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Mạc Huy Anh".into(), vec!["Muk Hwi Yeong".into()])]);
        let mut facts = vec![FrameEvidence {
            frame_index: 10,
            characters: vec![FrameCharacter {
                id: "char_muk".into(), name: "Muk Hwi Yeong".into(), confidence: 0.95, appearance: String::new(),
            }],
            ocr_typed: vec![dialogue("Đi thôi!", "char_muk")],
            ..Default::default()
        }];
        let canonicalize = |s: &str| {
            if s.eq_ignore_ascii_case("Muk Hwi Yeong") { "Mạc Huy Anh".to_string() } else { s.to_string() }
        };
        ledger.resolve_batch(&mut facts, &canonicalize, true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Mạc Huy Anh");
        assert_eq!(facts[0].speaker_meta[0].status, "confirmed");
        assert_eq!(facts[0].speaker_meta[0].char_id, "char_muk");
    }

    #[test]
    fn known_name_not_observed_in_frame_is_not_promoted_to_speaker() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Cố Trường Ca".into(), vec![])]);
        let mut facts = vec![frame(
            60,
            vec![("", 0.0, "Thanh niên da xanh, tóc buộc cao, mặc áo đỏ không tay")],
            vec![dialogue("Khôn Huyền Tiên Vương đại nhân, đi rồi sao?", "Cố Trường Ca")],
        )];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, UNKNOWN);
        assert_eq!(facts[0].speaker_meta[0].status, "unknown");
    }

    #[test]
    fn wrong_known_speaker_does_not_override_current_visual_evidence() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Cố Trường Ca".into(), vec![])]);
        let mut facts = vec![frame(
            30,
            vec![("thanh niên", 0.85, "thân hình vạm vỡ, tóc dài đen, quấn da thú")],
            vec![dialogue("Tuy thực lực của bọn ta không bằng các hạ", "Cố Trường Ca")],
        )];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, UNKNOWN);
        assert_eq!(facts[0].speaker_meta[0].status, "unknown");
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
    fn unknown_technical_speaker_is_not_promoted_to_a_name() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(0, vec![("Goblin", 0.95, "")], vec![dialogue("Đi thôi!", "confirmed_lam_mac_ngu")])];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, UNKNOWN);
        assert!(!ledger.vocabulary().iter().any(|s| s.contains("confirmed_")));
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
    fn bystander_or_crowd_shout_is_not_attributed_to_single_character() {
        let mut ledger = CastLedger::new();
        // Cố Trường Ca đứng trong khung, nhưng quote là tiếng hô hoán của đám đông
        let mut facts = vec![frame(
            87,
            vec![("Cố Trường Ca", 0.9, "")],
            vec![
                dialogue("CON ĐƯỜNG KIM QUANG?", UNKNOWN),
                dialogue("CÓ CHÂN TIÊN ĐẾN RỒI!", UNKNOWN),
                dialogue("LÀ… NGƯỜI CỦA NAM PHƯƠNG TIÊN VỰC?", UNKNOWN),
            ],
        )];
        let stats = ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, UNKNOWN);
        assert_eq!(facts[0].ocr_typed[1].speaker_id, UNKNOWN);
        assert_eq!(facts[0].ocr_typed[2].speaker_id, UNKNOWN);
        assert_eq!(facts[0].speaker_meta[1].status, "unknown");
        assert_eq!(stats.unknown, 3);
    }

    #[test]
    fn appearance_does_not_create_a_character_identity() {
        // Ngoại hình không có từ khoá tuổi/giới → không có nhãn: vẫn UNKNOWN.
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(3, vec![("", 0.9, "Mái tóc dài màu xám bạc, trang phục viền nâu vàng")], vec![dialogue("Quý hoá quá!", UNKNOWN)])];
        let stats = ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, UNKNOWN);
        assert!(ledger.vocabulary().is_empty());
        assert_eq!(stats.unknown, 1);
    }

    fn unnamed_frame(index: usize, appearance: &str, ocr: Vec<OcrItem>) -> FrameEvidence {
        FrameEvidence {
            frame_index: index,
            characters: vec![FrameCharacter {
                id: format!("char_{index}"),
                name: String::new(),
                confidence: 0.9,
                appearance: appearance.into(),
            }],
            ocr_typed: ocr,
            ..Default::default()
        }
    }

    #[test]
    fn unnamed_character_with_generic_handle_is_single_panel_speaker() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![unnamed_frame(
            4,
            "Thanh niên đội khăn buộc, mặc áo nâu",
            vec![dialogue("Quý hoá quá!", UNKNOWN)],
        )];
        let stats = ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "thanh niên");
        assert_eq!(facts[0].speaker_meta[0].status, "probable");
        assert_eq!(facts[0].speaker_meta[0].source, "single_panel");
        assert_eq!(facts[0].speaker_meta[0].char_id, "char_4");
        assert!(!ledger.vocabulary().iter().any(|n| n == "thanh niên"));
        assert_eq!(stats.from_single_panel, 1);
    }

    #[test]
    fn panel_alias_resolves_to_bible_canonical_name() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Quân Chưởng môn".into(), vec!["chưởng môn".into(), "thanh niên".into()])]);
        let mut facts = vec![unnamed_frame(2, "Thanh niên đội khăn xanh", vec![dialogue("Đi thôi!", UNKNOWN)])];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Quân Chưởng môn");
        assert_eq!(facts[0].speaker_meta[0].char_id, "char_2");
    }

    #[test]
    fn nam_gioi_appearance_gives_allowed_generic_handle() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![unnamed_frame(
            2,
            "Nam giới cột khăn xanh trên đầu, nhìn từ sau lưng",
            vec![dialogue("Ta một chưởng liền đột phá!", UNKNOWN)],
        )];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "hắn");
        assert_eq!(facts[0].speaker_meta[0].source, "single_panel");
        assert_eq!(facts[0].speaker_meta[0].char_id, "char_2");
    }

    #[test]
    fn descriptor_labels_match_whole_phrases() {
        assert!(is_descriptor_label("thanh niên"));
        assert!(is_descriptor_label("thanh niên tóc bạc"));
        assert!(is_descriptor_label("ông lão"));
        assert!(is_descriptor_label("nữ sinh"));
        assert!(!is_descriptor_label("Lão Ngụy"));
        assert!(!is_descriptor_label("Lục Vân"));
    }

    #[test]
    fn title_case_generic_labels_stay_generic() {
        for label in ["Nữ Sinh", "Thiếu Nữ", "Chàng Trai", "Đàn Ông", "Thanh Niên"] {
            assert!(is_descriptor_label(label), "{label}");
            assert!(is_identity_label(label), "{label}");
        }
        assert!(!is_identity_label("Hắc Báo"));
        assert!(!is_identity_label("Giáo chủ"));
    }

    #[test]
    fn names_containing_clothing_words_are_not_appearance_labels() {
        assert!(!is_appearance_name("Giáo chủ"));
        assert!(!is_appearance_name("Hắc Báo"));
        assert!(is_appearance_name("thanh niên tóc bạc"));
        assert!(is_appearance_name("Áo giáp xanh"));
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(
            1,
            vec![("Hắc Báo", 0.95, "áo choàng đen")],
            vec![dialogue("Đi!", UNKNOWN)],
        )];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Hắc Báo");
        assert!(ledger.vocabulary().iter().any(|n| n == "Hắc Báo"));
    }

    #[test]
    fn continuity_is_blocked_when_visual_names_someone_else() {
        // Người nói frame trước là Lão Ngụy nhưng visual nói thanh niên trả lời.
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Lão Ngụy".into(), vec![])]);
        ledger.last_speaker = "Lão Ngụy".into();
        ledger.last_speaker_frame = 10;
        ledger.last_location = "Sảnh".into();
        let mut ev = unnamed_frame(11, "Môi mở nhẹ, trang phục viền vàng gấm", vec![dialogue("Ta chọn...", UNKNOWN)]);
        ev.visual_event = "Cận cảnh thanh niên tóc bạc mở miệng trả lời.".into();
        ev.location = "Sảnh".into();
        let mut facts = vec![ev];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].speaker_meta[0].status, "unknown");
        assert!(facts[0].speaker_meta[0].char_id.is_empty());
        assert!(!facts[0].ocr_typed[0].speaker_id.eq("Lão Ngụy"));
    }

    #[test]
    fn continuity_survives_when_visual_shows_no_other_person() {
        // Appearance chỉ là bàn tay: không có nhãn người khác → nối mạch người nói cũ.
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[]);
        ledger.last_speaker = "thanh niên".into();
        ledger.last_speaker_frame = 20;
        ledger.last_location = "Sảnh".into();
        let mut ev = unnamed_frame(21, "Bàn tay đeo dải băng trên mu bàn tay", vec![dialogue("Đi thôi!", UNKNOWN)]);
        ev.visual_event = "Bàn tay siết chặt dải băng.".into();
        ev.location = "Sảnh".into();
        let mut facts = vec![ev];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "thanh niên");
        assert_eq!(facts[0].speaker_meta[0].source, "continuity");
    }

    #[test]
    fn continuity_survives_vision_location_drift_with_unnamed_character() {
        // F7 "dưới gốc cây trong rừng" → F8 "ngoài trời", cùng một người vô danh:
        // Vision đổi nhãn location không được cắt mạch người nói.
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Quân Chưởng môn".into(), vec!["thanh niên".into()])]);
        ledger.last_speaker = "Quân Chưởng môn".into();
        ledger.last_speaker_frame = 20;
        ledger.last_location = "dưới gốc cây trong rừng".into();
        let mut ev = unnamed_frame(21, "Đội khăn xanh lục, mặc võ phục ngắn tay", vec![dialogue("Đi thôi!", UNKNOWN)]);
        ev.visual_event = "Đứng thẳng người, hai tay chống nạnh.".into();
        ev.location = "ngoài trời".into();
        let mut facts = vec![ev];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Quân Chưởng môn");
        assert_eq!(facts[0].speaker_meta[0].source, "continuity");
        assert_eq!(facts[0].speaker_meta[0].char_id, "char_21");
    }

    #[test]
    fn continuity_ignores_named_character_who_is_only_addressed() {
        // F26: người nói là Quân (vô danh trong frame), Ngải Gia chủ chỉ được gọi trong quote.
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Quân Chưởng môn".into(), vec!["thanh niên".into()]), ("Ngải Gia chủ".into(), vec![])]);
        ledger.last_speaker = "Quân Chưởng môn".into();
        ledger.last_speaker_frame = 24;
        ledger.last_location = "trong nhà".into();
        let mut ev = FrameEvidence {
            frame_index: 26,
            characters: vec![
                FrameCharacter { id: "entity_q".into(), name: String::new(), confidence: 0.8, appearance: "tóc xanh nhạt dài, mặc áo xám tím".into() },
                FrameCharacter { id: "bench_ngai".into(), name: "Ngải Gia chủ".into(), confidence: 0.9, appearance: "người đàn ông trung niên".into() },
            ],
            ocr_typed: vec![dialogue("Ngải Gia chủ, trong chiếc nhẫn này có hai ngàn vạn lượng vàng.", UNKNOWN), dialogue("Có thể, nhưng mà...", "Ngải Gia chủ")],
            location: "trong phòng khách phủ Ngải Gia".into(),
            scene_transition: "time_skip".into(),
            ..Default::default()
        };
        ev.visual_event = "Một bàn tay đưa chiếc nhẫn sang.".into();
        let mut facts = vec![ev];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Quân Chưởng môn");
        assert_eq!(facts[0].speaker_meta[0].source, "continuity");
        assert_eq!(facts[0].speaker_meta[0].char_id, "entity_q");
    }

    #[test]
    fn appearance_source_takes_confident_unnamed_character_id() {
        let ev = FrameEvidence {
            frame_index: 24,
            characters: vec![
                FrameCharacter { id: "entity_q".into(), name: String::new(), confidence: 0.7, appearance: "tóc dài màu xanh nhạt".into() },
                FrameCharacter { id: "entity_other".into(), name: String::new(), confidence: 0.5, appearance: "mặc áo xám".into() },
            ],
            ..Default::default()
        };
        let ledger = CastLedger::new();
        assert_eq!(ledger.resolve_char_id(&ev, UNKNOWN, "Quân Chưởng môn", "appearance"), "entity_q");
    }

    #[test]
    fn continuity_prefers_known_cast_id_over_ephemeral_entity_id() {
        // F3: frame chỉ có entity_* vô danh, nhưng sổ đã biết Quân = bench_q.
        let mut ledger = CastLedger::new();
        ledger.slot_mut("Quân Chưởng môn", Some("bench_q"));
        let ev = unnamed_frame(3, "Cổ tay quấn vải màu xám xanh", vec![]);
        assert_eq!(ledger.resolve_char_id(&ev, UNKNOWN, "Quân Chưởng môn", "continuity"), "bench_q");
    }

    #[test]
    fn title_like_alias_tail_is_not_a_vocative() {
        let ledger = {
            let mut l = CastLedger::new();
            l.seed_cast(&[("Lão Ngụy".into(), vec!["lão nô".into(), "Ngụy lão".into()])]);
            l
        };
        assert_eq!(
            ledger.addressed_in_quote("Cũng không biết lão quỷ này là ai, không phải trưởng lão chứ."),
            None
        );
        assert_eq!(
            ledger.addressed_in_quote("Lão Ngụy, ngài buông tay ra!"),
            Some("Lão Ngụy".to_string())
        );
    }

    #[test]
    fn char_id_is_always_from_the_current_frame() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Lão Ngụy".into(), vec![])]);
        ledger.last_speaker = "Lão Ngụy".into();
        ledger.last_speaker_frame = 20;
        ledger.last_speaker_char_id = "char_02".into();
        ledger.slot_mut("Lão Ngụy", None).char_ids.push("char_02".into());
        let mut ev = unnamed_frame(21, "Môi mở nhẹ, trang phục viền vàng gấm", vec![dialogue("Ta chọn...", "Lão Ngụy")]);
        ev.visual_event = "Cận cảnh khuôn mặt mở miệng.".into();
        let mut facts = vec![ev];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        let frame_ids: Vec<String> = facts[0].characters.iter().map(|c| c.id.clone()).collect();
        for note in &facts[0].speaker_meta {
            assert!(note.char_id.is_empty() || frame_ids.contains(&note.char_id), "{note:?}");
        }
        assert!(facts[0].speaker_meta[0].char_id.is_empty(), "{:?}", facts[0].speaker_meta[0]);
    }

    #[test]
    fn generic_handle_speaker_takes_the_only_frame_character_id() {
        let ev = FrameEvidence {
            frame_index: 1,
            characters: vec![FrameCharacter {
                id: "char_gray_hair_youth".into(),
                name: String::new(),
                confidence: 0.0,
                appearance: "Tóc xám bạc, nửa mặt tối sầm".into(),
            }],
            ..Default::default()
        };
        let ledger = CastLedger::new();
        assert_eq!(ledger.resolve_char_id(&ev, UNKNOWN, "thanh niên", "single_panel"), "char_gray_hair_youth");
        // Người nói không phải nhãn chung và không khớp nhân vật trong frame → rỗng.
        assert_eq!(ledger.resolve_char_id(&ev, UNKNOWN, "Lão Ngụy", "single_panel"), "");
    }

    #[test]
    fn addressed_character_is_excluded_by_id_not_label() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 1,
            characters: vec![
                FrameCharacter { id: "char_02".into(), name: "Lão Ngụy".into(), confidence: 0.9, appearance: "áo xám".into() },
                FrameCharacter { id: "char_03".into(), name: String::new(), confidence: 0.8, appearance: "Thanh niên tóc ngắn".into() },
            ],
            ocr_typed: vec![dialogue("Lão Ngụy, ngài buông tay ra!", UNKNOWN)],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].speaker_meta[0].addressed, "Lão Ngụy");
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "thanh niên");
        assert_eq!(facts[0].speaker_meta[0].char_id, "char_03");
    }

    #[test]
    fn appearance_names_are_not_identity_but_nicknames_are() {
        assert!(is_appearance_name("thanh niên tóc bạc"));
        assert!(is_appearance_name("người đội khăn xanh"));
        assert!(is_appearance_name("thiếu niên tóc nhọn"));
        assert!(!is_appearance_name("Lão Ngụy"));
        assert!(!is_appearance_name("Lục Vân"));
    }

    #[test]
    fn appearance_name_never_becomes_speaker_or_vocabulary() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![frame(5, vec![("thanh niên tóc bạc", 0.95, "tóc bạc")], vec![dialogue("Đi thôi!", UNKNOWN)])];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, UNKNOWN);
        assert!(ledger.vocabulary().is_empty());
    }

    #[test]
    fn generic_descriptor_is_not_vocabulary_but_nickname_is() {
        let mut ledger = CastLedger::new();
        ledger.seed_cast(&[("Đàn ông trung niên".into(), vec![]), ("Lão Ngụy".into(), vec![])]);
        let vocab = ledger.vocabulary();
        assert!(!vocab.iter().any(|n| n == "Đàn ông trung niên"), "{vocab:?}");
        assert!(vocab.iter().any(|n| n == "Lão Ngụy"), "{vocab:?}");
    }

    #[test]
    fn collective_speaker_is_not_the_named_target() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 16,
            visual_event: "Sở Hưu tung ma khí, các tu sĩ vây quanh lao vào tấn công.".into(),
            characters: vec![FrameCharacter {
                id: "char_so".into(), name: "Sở Hưu".into(), confidence: 0.9, appearance: String::new(),
            }],
            ocr_typed: vec![
                dialogue("Không xong rồi! Ma đầu này muốn dùng quân bài tẩy!", "Sở Hưu"),
                dialogue("Mau ngăn hắn lại!", "Sở Hưu"),
            ],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        for (index, note) in facts[0].speaker_meta.iter().enumerate() {
            assert_eq!(note.name, COLLECTIVE_LABEL, "meta {index}: {note:?}");
            assert_eq!(note.char_id, COLLECTIVE_ID, "meta {index}: {note:?}");
            assert_ne!(facts[0].ocr_typed[index].speaker_id, "Sở Hưu");
        }
    }

    #[test]
    fn crowd_lines_without_vision_identity_get_group_handle() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 13,
            visual_event: "Các tu sĩ vây quanh từ nhiều hướng lao tới.".into(),
            ocr_typed: vec![dialogue("Cùng lên!", UNKNOWN), dialogue("Lấy mạng hắn!", UNKNOWN)],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert!(facts[0].speaker_meta.iter().all(|m| m.name == COLLECTIVE_LABEL), "{:?}", facts[0].speaker_meta);
        assert!(facts[0].speaker_meta.iter().all(|m| m.char_id == COLLECTIVE_ID));
    }

    #[test]
    fn collective_override_is_per_quote_not_whole_frame() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 7,
            visual_event: "Sở Hưu đứng giữa các tu sĩ vây quanh.".into(),
            characters: vec![FrameCharacter {
                id: "char_so".into(), name: "Sở Hưu".into(), confidence: 0.95, appearance: String::new(),
            }],
            ocr_typed: vec![
                dialogue("Ta đi đây!", "Sở Hưu"),
                dialogue("Mau ngăn hắn lại!", UNKNOWN),
            ],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].speaker_meta[0].name, "Sở Hưu", "{:?}", facts[0].speaker_meta);
        assert_eq!(facts[0].speaker_meta[1].name, COLLECTIVE_LABEL, "{:?}", facts[0].speaker_meta);
    }

    #[test]
    fn inner_thought_is_never_collective() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 7,
            visual_event: "Các tu sĩ vây quanh, Sở Hưu đứng giữa.".into(),
            ocr_typed: vec![OcrItem {
                text: "Ta phải giết hắn.".into(),
                translated_vi: "Ta phải giết hắn.".into(),
                kind: "inner_thought".into(),
                speaker_id: UNKNOWN.into(),
                bbox_2d: None,
            }],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].speaker_meta[0].name, UNKNOWN, "{:?}", facts[0].speaker_meta);
        assert!(facts[0].speaker_meta[0].char_id.is_empty());
    }

    #[test]
    fn collective_label_follows_visual_phrase() {
        for (visual, expected, expected_id) in [
            ("Mọi người trong lớp quay lại.", "mọi người", "group:moi_nguoi"),
            ("Đám người đứng chật kín sân.", "đám đông", "group:dam_nguoi"),
        ] {
            let mut ledger = CastLedger::new();
            let mut facts = vec![FrameEvidence {
                frame_index: 2,
                visual_event: visual.into(),
                ocr_typed: vec![dialogue("Đi thôi!", UNKNOWN)],
                ..Default::default()
            }];
            ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
            assert_eq!(facts[0].speaker_meta[0].name, expected, "{visual}: {:?}", facts[0].speaker_meta);
            assert_eq!(facts[0].speaker_meta[0].char_id, expected_id);
        }
    }

    #[test]
    fn named_panel_without_third_person_quote_is_not_crowd() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 4,
            visual_event: "Sở Hưu đứng giữa các tu sĩ.".into(),
            characters: vec![FrameCharacter {
                id: "char_so".into(), name: "Sở Hưu".into(), confidence: 0.9, appearance: String::new(),
            }],
            ocr_typed: vec![dialogue("Ta đi đây!", UNKNOWN)],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_ne!(facts[0].speaker_meta[0].name, COLLECTIVE_LABEL, "{:?}", facts[0].speaker_meta);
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
    fn same_name_two_ids_get_distinct_slots_and_char_ids() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 0,
            characters: vec![
                FrameCharacter { id: "char_001".into(), name: "Trần Bình".into(), confidence: 0.95, appearance: "áo trắng".into() },
                FrameCharacter { id: "char_002".into(), name: "Trần Bình".into(), confidence: 0.95, appearance: "áo đen".into() },
            ],
            ocr_typed: vec![dialogue("Đi thôi!", "char_001"), dialogue("Chờ đã!", "char_002")],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].ocr_typed[0].speaker_id, "Trần Bình");
        assert_eq!(facts[0].ocr_typed[1].speaker_id, "Trần Bình");
        assert_eq!(facts[0].speaker_meta[0].char_id, "char_001");
        assert_eq!(facts[0].speaker_meta[1].char_id, "char_002");
        assert_eq!(ledger.slots.iter().filter(|s| s.canonical == "Trần Bình").count(), 2);
        // Tên dùng chung cho hai ID: verify/repair theo tên là mơ hồ, không được sửa.
        let vocab = vec!["Trần Bình".to_string()];
        let text = "Trần Bình nói: \"Đi thôi!\"";
        assert!(verify_attribution(text, &facts[0], &vocab).is_empty());
        let (fixed, count) = repair_attribution(text, &facts[0], &vocab);
        assert_eq!(count, 0);
        assert_eq!(fixed, text);
    }

    #[test]
    fn verify_and_repair_fix_wrong_speaker_tag() {
        let mut ev = frame(
            3,
            vec![("Dạ Tinh Thần", 0.9, ""), ("Quân Thường Tiếu", 0.9, "")],
            vec![dialogue("Trưởng môn, phối hợp chứ?", UNKNOWN)],
        );
        ev.ocr_typed[0].speaker_id = "Dạ Tinh Thần".into();
        ev.speaker_meta.push(SpeakerNote { index: 0, name: "Dạ Tinh Thần".into(), status: "confirmed".into(), source: "vision".into(), addressed: String::new(), char_id: String::new() });
        let vocab = vec!["Dạ Tinh Thần".to_string(), "Quân Thường Tiếu".to_string()];
        let text = "Bên cạnh, Quân Thường Tiếu mỉm cười: \"Trưởng môn, phối hợp chứ?\"";
        assert!(!verify_attribution(text, &ev, &vocab).is_empty());
        let (fixed, count) = repair_attribution(text, &ev, &vocab);
        assert_eq!(count, 1);
        assert!(verify_attribution(&fixed, &ev, &vocab).is_empty(), "fixed={fixed}");
    }

    #[test]
    fn verify_and_repair_match_quotes_after_ellipsis_normalization() {
        let mut ev = frame(
            3,
            vec![("Dạ Tinh Thần", 0.9, ""), ("Quân Thường Tiếu", 0.9, "")],
            vec![dialogue("Ta chọn...", UNKNOWN)],
        );
        ev.ocr_typed[0].speaker_id = "Dạ Tinh Thần".into();
        ev.speaker_meta.push(SpeakerNote { index: 0, name: "Dạ Tinh Thần".into(), status: "confirmed".into(), source: "vision".into(), addressed: String::new(), char_id: String::new() });
        let vocab = vec!["Dạ Tinh Thần".to_string(), "Quân Thường Tiếu".to_string()];
        // Gate đã đổi quote sang "…"; soát/sửa vẫn phải khớp với OCR gốc.
        let text = "Quân Thường Tiếu cười: \"Ta chọn…\"";
        assert!(!verify_attribution(text, &ev, &vocab).is_empty());
        let (fixed, count) = repair_attribution(text, &ev, &vocab);
        assert_eq!(count, 1);
        assert!(fixed.contains("Dạ Tinh Thần"), "fixed={fixed}");
        assert!(verify_attribution(&fixed, &ev, &vocab).is_empty(), "fixed={fixed}");
    }

    #[test]
    fn crowd_discussing_character_with_cau_ta_resolves_all_dialogues_to_collective() {
        let mut ledger = CastLedger::new();
        let mut facts = vec![FrameEvidence {
            frame_index: 1240,
            visual_event: "Bóng đen Lâm Mặc Ngữ đứng sừng sững, phía dưới đám tu sĩ vây xem nhìn lên xầm xì bàn tán đầy ngạc nhiên.".into(),
            characters: vec![FrameCharacter {
                id: "char_lam".into(),
                name: "Lâm Mặc Ngữ".into(),
                confidence: 0.95,
                appearance: String::new(),
            }],
            ocr_typed: vec![
                dialogue("Khô lâu của cậu ta hại như vậy sao!?", UNKNOWN),
                dialogue("Đó là thức thần cấp Truyền Thuyết đấy! Cứ như vậy bị trảm sát sao?", UNKNOWN),
                dialogue("Cậu ta cấp mấy rồi? Là chức nghiệp gì?", UNKNOWN),
            ],
            ..Default::default()
        }];
        ledger.resolve_batch(&mut facts, &|s| s.to_string(), true);
        assert_eq!(facts[0].speaker_meta[0].name, COLLECTIVE_LABEL, "{:?}", facts[0].speaker_meta);
        assert_eq!(facts[0].speaker_meta[1].name, COLLECTIVE_LABEL, "{:?}", facts[0].speaker_meta);
        assert_eq!(facts[0].speaker_meta[2].name, COLLECTIVE_LABEL, "{:?}", facts[0].speaker_meta);
    }
}
