use serde::{Deserialize, Serialize};

/// Một mục OCR mà Analyst trích xuất từ frame.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct OcrItem {
    /// Nội dung gốc (giữ nguyên Trung/Anh/Việt)
    pub text: String,
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default)]
    pub speaker_id: String,
    #[serde(default)]
    pub translated_vi: String,
    /// Vùng chữ (nếu vision xác định được), chuẩn hóa 0..1000 [ymin,xmin,ymax,xmax].
    /// Chỉ là gợi ý; pipeline xóa logo sẽ snap lại bằng RapidOCR để có tọa độ chính xác.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bbox_2d: Option<[u32; 4]>,
}

/// Kết quả xác thực người nói của Speaker Lock cho một mục OCR (theo index trong ocr_typed).
/// Tách khỏi OcrItem để không phá các literal/test cũ và để Vision output giữ nguyên gốc.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SpeakerNote {
    #[serde(default)]
    pub index: usize,
    #[serde(default)]
    pub name: String,
    /// "" | "confirmed" | "probable" | "unknown"
    #[serde(default)]
    pub status: String,
    /// "vision" | "single_panel" | "alternation" | "unresolved"
    #[serde(default)]
    pub source: String,
    /// Nhân vật bị gọi tên bên trong quote (người được gọi, không phải người nói).
    #[serde(default)]
    pub addressed: String,
    /// ID Vision bền vững của người nói (rỗng khi mơ hồ/không có).
    #[serde(default)]
    pub char_id: String,
}

/// OCR text that must survive verbatim in script.
#[derive(Debug, Clone)]
pub struct MustIncludeLine {
    pub speaker: String,
    pub text: String,
    pub kind: String, // dialogue | inner_thought | system
    /// "" | "confirmed" | "probable" | "unknown" — do speaker_lock điền.
    pub status: String,
    /// Người được gọi tên bên trong quote (nếu có).
    pub addressed: String,
    /// ID Vision của người nói — chỉ dùng cho directive/gate, không vào lời kể.
    pub char_id: String,
}

/// Author narration and signage/system text are context material: Writer may keep,
/// trim, paraphrase, or omit them. Only spoken lines are verbatim-mandatory.
pub const INCLUDE_OCR_KINDS: &[&str] = &["dialogue", "inner_thought"];

impl OcrItem {
    pub fn is_must_include(&self) -> bool {
        INCLUDE_OCR_KINDS.contains(&self.kind.as_str())
    }

    /// Text ưu tiên bản dịch tiếng Việt nếu có và không lẫn chữ lạ.
    pub fn preferred_text(&self) -> &str {
        if !self.translated_vi.trim().is_empty()
            && !has_foreign_script(&self.translated_vi)
        {
            &self.translated_vi
        } else {
            &self.text
        }
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct FrameCharacter {
    #[serde(default)] pub id: String,
    #[serde(default)] pub name: String,
    #[serde(default)] pub confidence: f32,
    #[serde(default)] pub appearance: String,
}

/// Dữ kiện khách quan của một frame (output của Analyst).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct FrameEvidence {
    pub frame_index: usize,
    #[serde(default)]
    pub frame_type: String,
    #[serde(default)]
    pub visual_event: String,
    #[serde(default)]
    pub location: String,
    #[serde(default)]
    pub emotion: String,
    #[serde(default)]
    pub camera_focus: String,
    /// "" | "scene_break" | "time_skip"
    #[serde(default)]
    pub scene_transition: String,
    #[serde(default)]
    pub importance: f32,
    #[serde(default)]
    pub scene_tension: f32,
    #[serde(default)]
    pub confidence: f32,
    #[serde(default)]
    pub extraction_failed: bool,
    #[serde(default)]
    pub ocr_typed: Vec<OcrItem>,
    #[serde(default)]
    pub characters_visible: Vec<String>,
    #[serde(default)]
    pub characters: Vec<FrameCharacter>,
    /// Speaker Lock: ghi chú người nói theo index của ocr_typed (rỗng khi tắt Speaker Lock).
    #[serde(default)]
    pub speaker_meta: Vec<SpeakerNote>,
}

impl FrameEvidence {
    pub fn failed(frame_index: usize) -> Self {
        Self {
            frame_index,
            extraction_failed: true,
            ..Default::default()
        }
    }

    /// Mỗi OCR bắt buộc giữ nguyên số lần và thứ tự xuất hiện, kể cả câu trùng.
    /// Tự động loại bỏ các ký hiệu thuần cảm thán (!!, ?!, ...) hoặc thán từ cụt không mang nghĩa trọn vẹn
    /// để tránh ép Narrator phải đọc nguyên văn trong ngoặc kép.
    pub fn must_include_lines(&self) -> Vec<MustIncludeLine> {
        let mut lines = Vec::new();
        for (index, item) in self.ocr_typed.iter().enumerate() {
            if !item.is_must_include() {
                continue;
            }
            let note = self.speaker_meta.iter().find(|n| n.index == index);
            // Outer speech uses double quotes; inner title quotes must not break that structure.
            // Original OCR remains unchanged in ocr_typed.
            let text = canonical_ocr_quote(item.preferred_text());
            if text.is_empty() || is_pure_interjection_or_punctuation(&text) {
                continue;
            }
            lines.push(MustIncludeLine {
                speaker: item.speaker_id.clone(),
                text,
                kind: item.kind.clone(),
                status: note.map(|n| n.status.clone()).unwrap_or_default(),
                addressed: note.map(|n| n.addressed.clone()).unwrap_or_default(),
                char_id: note.map(|n| n.char_id.clone()).unwrap_or_default(),
            });
        }
        lines
    }
}

/// Chuẩn hoá dấu ba chấm thô ("...", "....") thành "…" — TTS không đọc "chấm chấm chấm".
pub fn normalize_ellipsis(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut dots = 0usize;
    for ch in text.chars() {
        if ch == '.' {
            dots += 1;
            continue;
        }
        match dots {
            0 => {}
            1 => out.push('.'),
            2 => out.push_str(".."),
            _ => out.push('…'),
        }
        dots = 0;
        out.push(ch);
    }
    match dots {
        1 => out.push('.'),
        2 => out.push_str(".."),
        3.. => out.push('…'),
        _ => {}
    }
    out
}

/// Gộp lặp tên ("Quân Quân Chưởng môn") do model/sửa lỗi sinh ra. Chỉ gộp từ lặp
/// liền kề bắt đầu bằng chữ hoa; quote OCR phải gọi hàm ngoài vùng ngoặc kép.
pub fn collapse_repeated_name_words(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut prev: Option<String> = None;
    let mut word = String::new();
    let flush = |out: &mut String, prev: &mut Option<String>, word: &mut String| {
        if word.is_empty() { return; }
        let key = word.to_lowercase();
        let capitalized = word.chars().next().is_some_and(char::is_uppercase);
        let repeat = capitalized && prev.as_deref() == Some(key.as_str());
        if !repeat {
            out.push_str(word);
            *prev = Some(key);
        }
        word.clear();
    };
    for ch in text.chars() {
        if ch.is_alphanumeric() {
            word.push(ch);
        } else {
            flush(&mut out, &mut prev, &mut word);
            if !ch.is_whitespace() {
                prev = None;
            }
            out.push(ch);
        }
    }
    flush(&mut out, &mut prev, &mut word);
    // Từ bị bỏ để lại hai khoảng trắng liền nhau: gộp phần giữa, giữ nguyên hai đầu.
    if out.trim().is_empty() { return out; }
    let head = out.len() - out.trim_start().len();
    let tail = out.trim_end().len();
    let core = out[head..tail].split_whitespace().collect::<Vec<_>>().join(" ");
    format!("{}{}{}", &out[..head], core, &out[tail..])
}

/// Chuẩn hóa chuỗi IN HOA toàn bộ (thường gặp trong bóng thoại truyện scanlation)
/// về dạng Sentence case tự nhiên cho TTS đọc mượt mà.
pub fn normalize_all_caps_to_sentence_case(text: &str) -> String {
    let alpha_chars: Vec<char> = text.chars().filter(|c| c.is_alphabetic()).collect();
    if alpha_chars.len() < 4 || !alpha_chars.iter().all(|c| c.is_uppercase()) {
        return text.to_string();
    }
    let mut chars: Vec<char> = text.to_lowercase().chars().collect();
    let mut capitalize_next = true;
    for i in 0..chars.len() {
        let c = chars[i];
        if capitalize_next && c.is_alphabetic() {
            chars[i] = c.to_uppercase().next().unwrap_or(c);
            capitalize_next = false;
        } else if c == '.' || c == '!' || c == '?' || c == '\n' || c == '…' || c == '。' {
            capitalize_next = true;
        }
    }
    chars.into_iter().collect()
}

/// Chuẩn hóa duy nhất cho prompt, validator, fallback và deterministic gate.
/// OCR gốc được lưu riêng trong `ocr_typed`; phần TTS dùng một dòng trích dẫn.
pub fn canonical_ocr_quote(text: &str) -> String {
    let stripped = super::gate::strip_citation_markers(text).replace('"', "'");
    let normalized = normalize_all_caps_to_sentence_case(&stripped);
    normalized
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// Kiểm tra xem text có phải chỉ là ký hiệu cảm thán (!, ?, ...) hoặc thán từ âm thanh cụt không
pub fn is_pure_interjection_or_punctuation(text: &str) -> bool {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return true;
    }
    // Nếu không có ký tự chữ hoặc số nào (chỉ toàn ! ? . , … - ~)
    if !trimmed.chars().any(|c| c.is_alphanumeric()) {
        return true;
    }

    let alpha_only: String = trimmed
        .chars()
        .filter(|c| c.is_alphanumeric() || c.is_whitespace())
        .collect::<String>()
        .trim()
        .to_lowercase();

    const INTERJECTIONS: &[&str] = &[
        "ư", "ứ", "hộc", "hực", "hự", "hức", "khụ", "ặc", "ọc", "ọe",
        "phì", "phù", "suýt", "haizz", "haiz", "haizzz", "hừ", "hừm",
        "ha", "haha", "á", "a", "ơ", "ồ", "ối", "chậc",
        "khụ khụ", "hộc hộc", "hộc...", "ư...", "haizz...", "ha ha ha",
        // Từ tượng thanh SFX truyện tranh
        "hô", "hô hô", "hô hô hô", "oành", "oành oành", "vù", "vù vù", "vù hít",
        "xoạt", "xoạt xoạt", "xoạc", "ầm", "ầm ầm", "rầm", "rầm rầm", "bùm", "bùm bùm",
        "keng", "choang", "bộp", "phụt", "bốp", "rắc", "tách", "soạt", "vút", "chát",
        "vèo", "đùng", "két", "rào", "rào rào", "keeng", "xẹt", "roẹt", "bụp", "bịch",
        "vụt", "chíu", "bành", "coong", "leng keng", "ào", "ào ào", "hít",
    ];

    if INTERJECTIONS.contains(&alpha_only.as_str()) {
        return true;
    }

    // Biến thể ghép ("Khụ khụ... hừ", "Ha ha ha...", "Hô! Hô! Hô!"): mọi từ đều là thán từ/SFX
    let words: Vec<&str> = alpha_only.split_whitespace().collect();
    !words.is_empty()
        && words.iter().all(|w| {
            const SHORT: &[&str] = &[
                "ư", "ứ", "hộc", "hực", "hự", "hức", "khụ", "ặc", "ọc", "ọe",
                "phì", "phù", "suýt", "haizz", "haiz", "haizzz", "hừ", "hừm",
                "ha", "haha", "á", "a", "ơ", "ồ", "ối", "chậc",
                // Từ tượng thanh SFX
                "hô", "oành", "vù", "xoạt", "xoạc", "ầm", "rầm", "bùm", "keng",
                "choang", "bộp", "phụt", "bốp", "rắc", "tách", "soạt", "vút",
                "chát", "vèo", "đùng", "két", "rào", "keeng", "xẹt", "roẹt",
                "bụp", "bịch", "vụt", "chíu", "bành", "coong", "leng", "ào", "hít",
            ];
            SHORT.contains(w)
        })
}

/// Ý đồ phân cảnh của cả đoạn (hook → đẩy căng → cao trào → phục bút).
#[derive(Debug, Clone, Default)]
pub struct ArcPlan {
    pub scene_goal: String,
    pub narrative_hook: String,
    pub climax_target: String,
    pub foreshadowing: Vec<String>,
}

impl ArcPlan {
    pub fn from_json(value: &serde_json::Value) -> Self {
        let s = |key: &str| {
            value
                .get(key)
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_string()
        };
        let foreshadowing = value
            .get("foreshadowing")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|v| v.as_str())
                    .map(|s| s.trim().to_string())
                    .filter(|s| !s.is_empty())
                    .collect()
            })
            .unwrap_or_default();
        Self {
            scene_goal: s("scene_goal"),
            narrative_hook: s("narrative_hook"),
            climax_target: s("climax_target"),
            foreshadowing,
        }
    }

    /// Render thành các dòng hướng dẫn cho Narrator.
    pub fn to_guidance_lines(&self) -> Vec<String> {
        let mut lines = Vec::new();
        if !self.scene_goal.is_empty() {
            lines.push(format!("Mục tiêu phân cảnh: {}", self.scene_goal));
        }
        if !self.narrative_hook.is_empty() {
            lines.push(format!("Hook mở đầu: {}", self.narrative_hook));
        }
        if !self.climax_target.is_empty() {
            lines.push(format!("Cao trào hướng tới: {}", self.climax_target));
        }
        for hint in &self.foreshadowing {
            lines.push(format!("Phục bút: {hint}"));
        }
        lines
    }
}

/// Output của Call 1 (Analyst).
#[derive(Debug, Clone, Default)]
pub struct AnalystOutput {
    pub frames: Vec<FrameEvidence>,
    pub arc: ArcPlan,
    pub memory_proposals: Vec<crate::story_memory::MemoryProposal>,
    /// Tóm tắt diễn biến cả batch (Analyst) — để Writer nối mạch, không phải evidence mới.
    pub scene_brief: String,
    /// Cách gọi an toàn cho người xuất hiện trong batch (tên chuẩn hoặc nhãn tuổi/giới).
    pub scene_cast: Vec<String>,
    /// Lời kể do call gộp sinh cùng evidence. Rỗng = chưa có, dùng Writer fallback.
    pub scripts: std::collections::BTreeMap<usize, String>,
    /// Label tier đã trả lời call gộp (provenance cho writer_provider/writer_model).
    pub source_tier: String,
}

/// Frame input cho engine.
#[derive(Debug, Clone)]
pub struct FrameRef {
    pub index: usize,
    pub image_path: String,
}

/// Kết quả narration của một frame.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct FrameResult {
    #[serde(default)] pub chapter_id: String,
    #[serde(default)] pub scene_id: String,
    #[serde(default)] pub chapter_number: usize,
    #[serde(default)] pub memory_revision: u64,
    #[serde(default)] pub memory_proposals: Vec<crate::story_memory::MemoryProposal>,
    #[serde(default)] pub location: String,
    #[serde(default)] pub scene_transition: String,
    #[serde(default)]
    pub characters: Vec<FrameCharacter>,
    #[serde(default)]
    pub writer_provider: String,
    #[serde(default)]
    pub writer_model: String,
    pub frame_index: usize,
    pub narration_text: String,
    #[serde(default)]
    pub error: String,
    /// Cảnh báo gate của riêng frame này — UI dùng để đánh dấu "cần review".
    #[serde(default)]
    pub warnings: Vec<String>,
    #[serde(default)]
    pub scene_purpose: String,
    #[serde(default)]
    pub visual_event: String,
    #[serde(default)]
    pub emotion: String,
    #[serde(default)]
    pub importance_score: f32,
    #[serde(default)]
    pub vision_confidence: f32,
    #[serde(default)]
    pub ocr_typed: Vec<OcrItem>,
    #[serde(default)]
    pub characters_visible: Vec<String>,
    /// Speaker Lock: trạng thái người nói theo index OCR (giữ qua FrameResult để QC/repair dùng lại).
    #[serde(default)]
    pub speaker_meta: Vec<SpeakerNote>,
}

impl FrameResult {
    pub fn is_empty_or_failed(&self) -> bool {
        self.narration_text.trim().is_empty() || !self.error.is_empty()
    }
}

/// Run dừng giữa chừng vì provider hỏng sau retry — mang theo kết quả một phần.
#[derive(Debug)]
pub struct NarrationRunStopped {
    pub reason: String,
    pub frame_index: i32,
    pub partial_results: Vec<FrameResult>,
}

impl std::fmt::Display for NarrationRunStopped {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.reason)
    }
}

impl std::error::Error for NarrationRunStopped {}

// ── Text utilities dùng chung ────────────────────────────────────────────────

/// Kiểm tra text có chứa chữ Trung/Hàn/Nhật/Cyrillic không.
pub fn has_foreign_script(text: &str) -> bool {
    text.chars().any(|c| matches!(c, '\u{3040}'..='\u{9FFF}' | '\u{F900}'..='\u{FAFF}' | '\u{0400}'..='\u{04FF}'))
}

/// Loại bỏ chữ CJK/Cyrillic, giữ Latin + tiếng Việt + số + dấu câu.
pub fn scrub_foreign_script(text: &str) -> String {
    text.chars()
        .filter(|&c| !matches!(c, '\u{3040}'..='\u{9FFF}' | '\u{F900}'..='\u{FAFF}' | '\u{0400}'..='\u{04FF}'))
        .collect::<String>()
        .trim()
        .to_string()
}
