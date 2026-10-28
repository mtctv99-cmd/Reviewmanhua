use std::collections::HashMap;

use regex::Regex;
use std::sync::OnceLock;

use super::types::{has_foreign_script, scrub_foreign_script, FrameEvidence};

/// Áp gate deterministic (0 LLM call) lên script của batch.
/// Trả về (script đã sạch, danh sách cảnh báo).
/// `max_chars` CHỈ áp cho lời dẫn thêm — OCR bắt buộc trích nguyên văn không tính.
pub fn apply_gate(
    scripts: &HashMap<usize, String>,
    frames: &[FrameEvidence],
    prev_script: &str,
    max_chars: usize,
) -> (HashMap<usize, String>, Vec<String>) {
    let mut cleaned = HashMap::with_capacity(frames.len());
    let mut warnings = Vec::new();
    let mut prev_opening = opening_words(prev_script);
    let mut prev_text = prev_script.to_string();
    let mut template_openings = 0usize;

    for (pos, ev) in frames.iter().enumerate() {
        let fid = ev.frame_index;
        let mut text = sanitize_with_evidence(scripts.get(&fid).map(|s| s.as_str()).unwrap_or(""), ev);

        // Bong bóng bị cắt trang: quote đầu của frame này là phần nối của frame trước.
        let mut must = ev.must_include_lines();
        let continuation = pos
            .checked_sub(1)
            .and_then(|i| frames.get(i))
            .and_then(|prev_ev| {
                must.first()
                    .filter(|first| quote_continues_prev_frame(prev_ev, prev_ev.frame_index, &first.text, fid))
                    .cloned()
            });
        let required_for_soften: Vec<String> = must
            .iter()
            .skip(usize::from(continuation.is_some()))
            .map(|line| line.text.clone())
            .collect();

        // Nhãn giới tính chung chung → viết lại tất định, không reject cứng.
        let (softened, softened_count) = soften_generic_labels(&text, ev);
        if softened_count > 0 {
            // An toàn: chỉ nhận bản viết lại nếu chuỗi OCR bắt buộc còn nguyên.
            if required_for_soften.is_empty() || ocr_sequence_matches(&softened, &required_for_soften) {
                text = softened;
                warnings.push(format!("frame {fid}: viết lại {softened_count} nhãn nhân vật chung chung"));
            } else {
                warnings.push(format!("frame {fid}: giữ nguyên nhãn chung chung để bảo toàn OCR"));
            }
        }

        if let Some(cont) = continuation {
            if continuation_merged(&prev_text, &cont.text) {
                must.remove(0);
                warnings.push(format!("frame {fid}: quote nối tiếp đã gộp vào frame trước"));
            } else {
                // Writer bỏ phần nối → khôi phục nguyên văn, không để mất chữ.
                text = format!("{} \"{}\"", text.trim_end(), cont.text);
                warnings.push(format!("frame {fid}: khôi phục quote nối tiếp bị bỏ"));
            }
        }

        // Script rỗng → dựng lại từ facts
        if text.is_empty() {
            cleaned.insert(fid,String::new());
            prev_text.clear();
            warnings.push(format!("frame {fid}: Writer trả text không hợp lệ sau sanitizer"));
            continue;
        }
        let source_quotes = must.iter().map(|line| line.text.clone()).collect::<Vec<_>>();

        // If a required source quote is missing, rebuild from ordered Analyst
        // evidence. Appending it at the end can change chronology or speaker.
        let missing_required = !ocr_sequence_matches(&text, &source_quotes);
        if missing_required {
            let fallback = super::narrator::fallback_scripts(std::slice::from_ref(ev));
            if let Some(safe_text) = fallback.get(&fid) {
                text = sanitize_with_evidence(safe_text, ev);
            }
            warnings.push(format!("frame {fid}: OCR thiếu hoặc sai thứ tự, dựng lại từ evidence theo thứ tự nguồn"));
        }

        // Chữ truyện bắt buộc thiếu → warning; OCR text không được paraphrase.
        let mut verified = HashMap::<String, usize>::new();
        let missing: Vec<&str> = must.iter().filter_map(|m| {
            let count = verified.entry(m.text.clone()).or_default();
            *count += 1;
            (ocr_quote_count(&text, &m.text) < *count).then_some(m.text.as_str())
        }).collect();
        if !missing.is_empty() {
            warnings.push(format!(
                "frame {fid}: thiếu hoặc đã sửa nguyên văn {} mục text truyện ({})",
                missing.len(),
                missing.join("; ")
            ));
        }

        // Quote cụt cho TTS: quote kết bằng dấu phẩy → warning (prompt yêu cầu câu hoàn chỉnh)
        for q in incomplete_quotes(&text) {
            warnings.push(format!("frame {fid}: quote cụt cho TTS ({q})"));
        }

        // Only evidenced OCR is exempt; Writer prose in unrelated quotes still counts.
        let narration_len = narration_chars_excluding_ocr(&text, &source_quotes);
        if max_chars > 0 && narration_len > max_chars {
            warnings.push(format!(
                "frame {fid}: lời dẫn thêm {narration_len} ký tự vượt {max_chars} (OCR gốc không tính)"
            ));
            text = limit_prose_preserving_ocr(&text, &source_quotes, max_chars);
        }

        // Cảnh báo lặp mở đầu với frame trước (chỉ log — narrator lo đa dạng)
        let opening = opening_words(&text);
        if opening.len() >= 3
            && prev_opening.len() >= 3
            && opening == prev_opening
        {
            warnings.push(format!("frame {fid}: mở đầu trùng frame trước"));
        }
        prev_opening = opening;

        if has_template_opening(&text) {
            template_openings += 1;
        }

        prev_text = text.clone();
        cleaned.insert(fid, text);
    }

    if template_openings >= 3 {
        warnings.push(format!(
            "batch: {template_openings} frame mở bằng mẫu Nhìn/Thấy + chủ thể + đại từ; cần biến tấu hành động"
        ));
    }

    (cleaned, warnings)
}


/// Viết lại tất định nhãn giới tính chung chung (thay vì reject và làm chết run).
/// Ưu tiên handle ngắn, an toàn trong evidence; nếu không có thì dùng nhãn tuổi/giới.
pub fn soften_generic_labels(text: &str, frame: &FrameEvidence) -> (String, usize) {
    let handle = frame
        .speaker_meta
        .iter()
        .map(|n| n.name.trim())
        .find(|n| {
            let len = n.chars().count();
            (4..=16).contains(&len)
                && !n.contains('_')
                && !n.chars().any(|c| c.is_ascii_digit())
        });
    let male = handle.unwrap_or("kẻ đó");
    let replacements: [(&str, &str); 6] = [
        ("người đàn ông", male),
        ("người phụ nữ", "người đó"),
        ("nam tử", male),
        ("nữ tử", "người đó"),
        ("lão giả", handle.unwrap_or("ông lão")),
        ("gã", male),
    ];
    let mut out = String::with_capacity(text.len());
    let mut changed = 0usize;
    let mut in_quote = false;
    let mut buffer = String::new();
    let flush = |buffer: &mut String, in_quote: bool, out: &mut String, changed: &mut usize| {
        if buffer.is_empty() { return; }
        if in_quote {
            out.push_str(buffer);
        } else {
            let mut seg = buffer.clone();
            for (label, pronoun) in replacements {
                if !seg.to_lowercase().contains(label) { continue; }
                if let Ok(re) = Regex::new(&format!(r"(?i)\b{}\b", regex::escape(label))) {
                    let hits = re.find_iter(&seg).count();
                    if hits > 0 {
                        let source = seg.clone();
                        seg = re
                            .replace_all(&seg, |caps: &regex::Captures| {
                                let start = caps.get(0).map(|m| m.start()).unwrap_or(0);
                                let at_start = source[..start]
                                    .chars()
                                    .next_back()
                                    .map_or(true, |c| matches!(c, '.' | '!' | '?' | '\n' | ':' | ';'));
                                let mut chars = pronoun.chars();
                                match chars.next() {
                                    Some(first) if at_start => {
                                        first.to_uppercase().collect::<String>() + chars.as_str()
                                    }
                                    _ => pronoun.to_string(),
                                }
                            })
                            .into_owned();
                        *changed += hits;
                    }
                }
            }
            out.push_str(&seg);
        }
        buffer.clear();
    };
    for ch in text.chars() {
        if ch == '"' || ch == '“' || ch == '”' {
            flush(&mut buffer, in_quote, &mut out, &mut changed);
            out.push(ch);
            in_quote = !in_quote;
        } else {
            buffer.push(ch);
        }
    }
    flush(&mut buffer, in_quote, &mut out, &mut changed);
    (out, changed)
}

/// Sanitizer deterministic nhiều lớp cho một script.
pub fn sanitize(text: &str) -> String {
    sanitize_preserving_quotes(text, &[])
}

pub fn sanitize_with_evidence(text: &str, frame: &FrameEvidence) -> String {
    let source_quotes = frame.must_include_lines().into_iter().map(|line|line.text).collect::<Vec<_>>();
    sanitize_preserving_quotes(text, &source_quotes)
}

fn sanitize_preserving_quotes(text: &str, source_quotes: &[String]) -> String {
    if text.is_empty() {
        return String::new();
    }

    let mut result = text.to_string();
    // Mask OCR trước các phép xóa meta/ID và chuẩn hóa whitespace. Nếu chính
    // OCR chứa những chuỗi đó thì sanitizer cũng không được sửa nội dung nguồn.
    let mut allowed = HashMap::<&str, usize>::new();
    for source in source_quotes {
        *allowed.entry(source.as_str()).or_default() += 1;
    }
    let mut preserved = Vec::<String>::new();
    // Never choose a marker that is already present in user/provider text.
    // The nonce is deterministic for repeatable gate output and cannot collide
    // with a technical ID or any of the quotes being protected.
    let mut nonce = 0usize;
    while result.contains(&format!("MKPRESERVEDOCR{nonce}MARK")) {
        nonce += 1;
    }
    result = quote_re().replace_all(&result, |caps: &regex::Captures| {
        let content = caps.get(0).unwrap().as_str();
        let canonical = super::types::canonical_ocr_quote(&content[1..content.len()-1]);
        if let Some(remaining) = allowed.get_mut(canonical.as_str()) {
            if *remaining > 0 {
                *remaining -= 1;
                let id = preserved.len();
                preserved.push(format!("\"{canonical}\""));
                return format!("MKPRESERVEDOCR{nonce}MARK{id}END");
            }
        }
        content.to_string()
    }).into_owned();
    // Citations are generated metadata only when outside protected source OCR.
    result = strip_citation_markers(&result);

    // Lớp 1: scrub chữ CJK/Cyrillic
    if has_foreign_script(&result) {
        result = scrub_foreign_script(&result);
    }

    // Lớp 2: mô tả meta của frame ("trong ảnh", "khung này"...) — nhiễu khi đọc TTS
    for pattern in META_PATTERNS {
        result = result.replace(pattern, "");
        if let Some(cap) = capitalize_first(pattern) {
            result = result.replace(&cap, "");
        }
    }

    // Lớp 3+4: ID kỹ thuật và UUID lộ ra
    result = tech_id_re().replace_all(&result, "").into_owned();
    result = uuid_re().replace_all(&result, "").into_owned();

    // Lớp 5: đại từ trung tính
    result = result.replace("Người này", "người đó");

    // Lớp 6: Xóa bỏ các ngoặc kép vô nghĩa (chỉ chứa !!, ?!, ..., thán từ âm thanh cụt)
    result = strip_garbage_quotes(&result, source_quotes);

    // Preserve the story's own kinship terms and quote punctuation verbatim.

    // Lớp 7: gọn whitespace
    let mut result = collapse_whitespace(&result);
    for (id, quote) in preserved.iter().enumerate() {
        result = result.replace(&format!("MKPRESERVEDOCR{nonce}MARK{id}END"), quote);
    }
    result
}

pub fn strip_citation_markers(text: &str) -> String {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)\[cite:\s*\d+(?:\s*,\s*\d+)*\]").unwrap())
        .replace_all(text, "")
        .into_owned()
}

fn strip_garbage_quotes(text: &str, source_quotes: &[String]) -> String {
    static RE_QUOTES: OnceLock<Regex> = OnceLock::new();
    let re = RE_QUOTES.get_or_init(|| Regex::new(r#""([^"]*)""#).unwrap());
    re.replace_all(text, |caps: &regex::Captures| {
        let inside = caps.get(1).map(|m| m.as_str()).unwrap_or("");
        if !source_quotes.iter().any(|q| q.trim() == inside.trim()) && super::types::is_pure_interjection_or_punctuation(inside) {
            " ".to_string()
        } else {
            caps.get(0).map(|m| m.as_str()).unwrap_or("").to_string()
        }
    })
    .into_owned()
}

/// So khớp thoại có mặt trong narration: exact hoặc fuzzy ≥70% từ khớp.
pub fn dialogue_present(narration: &str, dialogue: &str) -> bool {
    let norm_dial = normalize_for_match(dialogue);
    if norm_dial.is_empty() {
        return true;
    }
    let norm_narr = normalize_for_match(narration);
    if norm_narr.is_empty() {
        return false;
    }

    if norm_narr.contains(&norm_dial) {
        return true;
    }

    let dial_words: Vec<&str> = norm_dial.split_whitespace().collect();
    if dial_words.is_empty() {
        return true;
    }
    if dial_words.len() <= 2 {
        let narr_word_set: std::collections::HashSet<&str> = norm_narr.split_whitespace().collect();
        return dial_words.iter().all(|w| narr_word_set.contains(w));
    }

    let narr_words: std::collections::HashSet<&str> = norm_narr.split_whitespace().collect();
    let matched = dial_words.iter().filter(|w| narr_words.contains(*w)).count();
    (matched as f32 / dial_words.len() as f32) >= 0.7
}

fn normalize_for_match(s: &str) -> String {
    let lower = s.to_lowercase();
    let cleaned: String = lower
        .chars()
        .map(|c| if c.is_alphanumeric() { c } else { ' ' })
        .collect();
    cleaned.split_whitespace().collect::<Vec<_>>().join(" ")
}

#[allow(dead_code)]
fn ocr_present(script: &str, source: &str) -> bool {
    ocr_quote_count(script, source) > 0
}

/// Only an exact quoted source line is preserved. Prose mentions are not OCR.
/// Repeated occurrences matter, including identical lines by distinct speakers.
fn ocr_quote_count(script: &str, source: &str) -> usize {
    if source.is_empty() {
        return 0;
    }
    quote_re().find_iter(script)
        .filter(|q| &script[q.start() + 1..q.end() - 1] == source)
        .count()
}

/// Check an ordered multiset, including repeated OCR from different speakers.
/// The repair itself uses an evidence-based fallback to avoid shifting a quote
/// under the wrong speaker label in the Writer's surrounding prose.
fn ocr_sequence_matches(script: &str, required: &[String]) -> bool {
    if required.is_empty() { return true; }
    let mut quotas = HashMap::<&str, usize>::new();
    for item in required { *quotas.entry(item.as_str()).or_default() += 1; }
    let mut observed = Vec::new();
    for quoted in quote_re().find_iter(script) {
        let inside = &script[quoted.start() + 1..quoted.end() - 1];
        if let Some(count) = quotas.get_mut(inside) {
            if *count > 0 {
                *count -= 1;
                observed.push(inside);
            }
        }
    }
    observed.iter().copied().eq(required.iter().map(String::as_str))
}

/// Reject scripts whose mandatory OCR occurs in the wrong order or count.
pub(super) fn validate_ocr_sequence(script: &str, frame: &FrameEvidence) -> bool {
    ocr_sequence_matches(
        script,
        &frame.must_include_lines().into_iter().map(|line| line.text).collect::<Vec<_>>(),
    )
}

/// Bong bóng thoại bị cắt sang frame sau: quote cuối của frame trước kết bằng
/// `,`/`:`/`;` và quote đầu của frame hiện tại bắt đầu bằng chữ thường.
/// Khi đó Writer được phép đã nối trọn câu vào frame trước, không bắt buộc
/// quote này xuất hiện lại ở frame sau.
pub(super) fn quote_continues_prev_frame(prev: &FrameEvidence, prev_index: usize, current: &str, current_index: usize) -> bool {
    if prev_index + 1 != current_index {
        return false;
    }
    let must = prev.must_include_lines();
    let Some(last) = must.last() else { return false; };
    let tail = last.text.trim_end();
    if !(tail.ends_with(',') || tail.ends_with(':') || tail.ends_with(';')) {
        return false;
    }
    current.trim_start().chars().next().is_some_and(char::is_lowercase)
}

/// Writer đã thực sự đưa phần nối tiếp vào frame trước chưa? Nếu chưa, gate phải
/// khôi phục quote này để không mất chữ của tác giả.
pub(super) fn continuation_merged(prev_script: &str, continuation: &str) -> bool {
    let head = continuation.split_whitespace().take(4).collect::<Vec<_>>().join(" ");
    !head.is_empty() && prev_script.to_lowercase().contains(&head.to_lowercase())
}

/// Như `validate_ocr_sequence` nhưng bỏ quote nối tiếp đã được gộp vào frame trước.
pub(super) fn validate_ocr_sequence_with_prev(
    script: &str,
    frame: &FrameEvidence,
    prev: Option<&FrameEvidence>,
) -> bool {
    let mut required = frame.must_include_lines().into_iter().map(|line| line.text).collect::<Vec<_>>();
    if let (Some(prev), Some(first)) = (prev, required.first()) {
        if quote_continues_prev_frame(prev, prev.frame_index, first, frame.frame_index) {
            required.remove(0);
        }
    }
    ocr_sequence_matches(script, &required)
}

/// Remove only the mandatory OCR occurrences from generated prose validation.
/// A repeated source line is removed at most as often as it appeared in Vision.
pub(super) fn prose_without_evidenced_ocr(script: &str, frame: &FrameEvidence) -> String {
    let required = frame.must_include_lines().into_iter().map(|m| m.text).collect::<Vec<_>>();
    let mut quotas = HashMap::<&str, usize>::new();
    for item in &required { *quotas.entry(item.as_str()).or_default() += 1; }
    let mut out = String::new();
    let mut cursor = 0;
    for quoted in quote_re().find_iter(script) {
        out.push_str(&script[cursor..quoted.start()]);
        let inside = &script[quoted.start() + 1..quoted.end() - 1];
        if let Some(count) = quotas.get_mut(inside) {
            if *count > 0 { *count -= 1; } else { out.push_str(quoted.as_str()); }
        } else { out.push_str(quoted.as_str()); }
        cursor = quoted.end();
    }
    out.push_str(&script[cursor..]);
    out
}

/// Limit only generated prose, retaining all mandatory quotes and their multiplicity.
/// Text is budgeted by non-whitespace characters, matching the gate counter.
fn limit_prose_preserving_ocr(script: &str, source_quotes: &[String], limit: usize) -> String {
    let mut allowed = HashMap::<&str, usize>::new();
    for quote in source_quotes {
        *allowed.entry(quote.as_str()).or_default() += 1;
    }
    let mut remaining = limit;
    let mut out = String::new();
    let mut cursor = 0;
    for quoted in quote_re().find_iter(script) {
        append_budgeted_prose(&mut out, &script[cursor..quoted.start()], &mut remaining);
        let inside = &script[quoted.start() + 1..quoted.end() - 1];
        if let Some(count) = allowed.get_mut(inside) {
            if *count > 0 {
                *count -= 1;
                out.push_str(quoted.as_str());
            } else if inside.chars().filter(|c| !c.is_whitespace()).count() <= remaining {
                out.push_str(quoted.as_str());
                remaining -= inside.chars().filter(|c| !c.is_whitespace()).count();
            }
        } else if inside.chars().filter(|c| !c.is_whitespace()).count() <= remaining {
            out.push_str(quoted.as_str());
            remaining -= inside.chars().filter(|c| !c.is_whitespace()).count();
        }
        cursor = quoted.end();
    }
    append_budgeted_prose(&mut out, &script[cursor..], &mut remaining);
    collapse_whitespace(out.trim())
}

fn append_budgeted_prose(out: &mut String, chunk: &str, remaining: &mut usize) {
    if *remaining == 0 { return; }
    let cost = chunk.chars().filter(|c| !c.is_whitespace()).count();
    if cost <= *remaining {
        out.push_str(chunk);
        *remaining -= cost;
        return;
    }
    let mut copied = String::new();
    for ch in chunk.chars() {
        if !ch.is_whitespace() {
            if *remaining == 0 { break; }
            *remaining -= 1;
        }
        copied.push(ch);
    }
    // Prefer a complete sentence for TTS. Otherwise keep complete words only;
    // a very long first word is omitted instead of being spoken half-cut.
    if let Some(end) = copied.rfind(&['.', '!', '?'][..]) {
        copied.truncate(end + 1);
    } else if let Some(end) = copied.rfind(char::is_whitespace) {
        copied.truncate(end);
    } else {
        copied.clear();
    }
    out.push_str(copied.trim_end());
    out.push(' ');
}

// ── Lazy statics ─────────────────────────────────────────────────────────────

const META_PATTERNS: &[&str] = &[
    "khung này",
    "khung tranh này",
    "trong ảnh",
    "trong khung",
    "hình ảnh cho thấy",
    "hình ảnh thể hiện",
    "bức ảnh",
    "tấm hình",
];

fn capitalize_first(s: &str) -> Option<String> {
    let mut chars = s.chars();
    let first = chars.next()?.to_uppercase().collect::<String>();
    Some(format!("{first}{}", chars.as_str()))
}

fn tech_id_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"\b(?:character_\d+|char_\d{2,3}|person_[A-Z]|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b").unwrap())
}

fn quote_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#""[^"]*""#).unwrap())
}

fn narration_chars_excluding_ocr(script: &str, source_quotes: &[String]) -> usize {
    let mut allowed = HashMap::<&str, usize>::new();
    for quote in source_quotes {
        *allowed.entry(quote.as_str()).or_default() += 1;
    }
    let mut narration = String::with_capacity(script.len());
    let mut cursor = 0;
    for quoted in quote_re().find_iter(script) {
        narration.push_str(&script[cursor..quoted.start()]);
        let contents = &script[quoted.start() + 1..quoted.end() - 1];
        if let Some(remaining) = allowed.get_mut(contents) {
            if *remaining > 0 {
                *remaining -= 1;
            } else {
                narration.push_str(contents);
            }
        } else {
            narration.push_str(contents);
        }
        cursor = quoted.end();
    }
    narration.push_str(&script[cursor..]);
    narration.chars().filter(|c| !c.is_whitespace()).count()
}

fn uuid_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
            .unwrap()
    })
}

/// Mẫu mở đầu máy móc: "Nhìn X, hắn/cô ta …" — lặp nhiều frame thì giọng đọc rất dở.
fn template_opening_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r#"(?i)^\s*(?:nhìn|thấy|quay nhìn|nhìn thấy|liếc|chứng kiến|đưa mắt)\b[^,:."“”]{0,40},\s*(?:anh|hắn|cô|bà|ông|nó|cậu|gã|cô ta|hắn ta|nàng|lão)\b"#)
            .unwrap()
    })
}

/// Dùng cho validator Writer: đếm frame mở bằng mẫu lặp để trả feedback retry.
pub fn has_template_opening(text: &str) -> bool {
    template_opening_re().is_match(text)
}

fn collapse_whitespace(text: &str) -> String {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| Regex::new(r"\s+").unwrap());
    re.replace_all(text, " ").trim().to_string()
}

fn opening_words(text: &str) -> Vec<String> {
    text.split_whitespace().take(3).map(|w| w.to_lowercase()).collect()
}

/// Quote kết bằng `,`/`;`/`:` → TTS ngắt hơi giữa câu (thoại cụt từ bong bóng tràn trang).
fn incomplete_quotes(text: &str) -> Vec<String> {
    static RE_QUOTES: OnceLock<Regex> = OnceLock::new();
    let re = RE_QUOTES.get_or_init(|| Regex::new(r#""([^"]*)""#).unwrap());
    re.captures_iter(text)
        .filter_map(|caps| {
            let inside = caps.get(1)?.as_str().trim().to_string();
            match inside.chars().last() {
                Some(',' | ';' | ':') => Some(
                    if inside.chars().count() > 40 {
                        format!("{}…", inside.chars().take(40).collect::<String>())
                    } else {
                        inside
                    },
                ),
                _ => None,
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generic_label_without_handle_stays_neutral() {
        let frame = FrameEvidence::default();
        let (out, changed) = soften_generic_labels("Ba gã mặc áo choàng xanh.", &frame);
        assert_eq!(changed, 1);
        assert!(out.contains("Ba kẻ đó"), "{out}");
        assert!(!out.contains("hắn ta"), "{out}");
    }

    fn ocr_frame(lines: &[(&str, &str, &str)]) -> FrameEvidence {
        FrameEvidence {
            frame_index: 7,
            ocr_typed: lines.iter().map(|(text, kind, speaker)| super::super::types::OcrItem {
                text: (*text).into(), translated_vi: (*text).into(),
                kind: (*kind).into(), speaker_id: (*speaker).into(),
            bbox_2d: None, }).collect(),
            ..Default::default()
        }
    }

    #[test]
    fn split_bubble_continuation_is_not_required_twice() {
        let prev = FrameEvidence {
            frame_index: 7,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,".into(),
                translated_vi: "Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,".into(),
                kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None,
            }],
            ..Default::default()
        };
        let next = FrameEvidence {
            frame_index: 8,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "đang dẫn dắt bước chân ta.".into(),
                translated_vi: "đang dẫn dắt bước chân ta.".into(),
                kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None,
            }],
            ..Default::default()
        };
        let scripts = HashMap::from([
            (7, "\"Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,\" \"đang dẫn dắt bước chân ta.\"".to_string()),
            (8, "Cậu tiếp tục leo lên.".to_string()),
        ]);
        let (out, warnings) = apply_gate(&scripts, &[prev, next], "", 180);
        assert_eq!(out[&8], "Cậu tiếp tục leo lên.");
        assert!(!warnings.iter().any(|w| w.contains("dựng lại từ evidence")), "{warnings:?}");
    }

    #[test]
    fn dropped_continuation_is_restored_instead_of_lost() {
        let prev = FrameEvidence {
            frame_index: 7,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,".into(),
                translated_vi: "Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,".into(),
                kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None,
            }],
            ..Default::default()
        };
        let next = FrameEvidence {
            frame_index: 8,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "đang dẫn dắt bước chân ta.".into(),
                translated_vi: "đang dẫn dắt bước chân ta.".into(),
                kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None,
            }],
            ..Default::default()
        };
        let scripts = HashMap::from([
            (7, "\"Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,\"".to_string()),
            (8, "Cậu tiếp tục leo lên.".to_string()),
        ]);
        let (out, warnings) = apply_gate(&scripts, &[prev, next], "", 180);
        assert!(out[&8].contains("đang dẫn dắt bước chân ta."), "{}", out[&8]);
        assert!(warnings.iter().any(|w| w.contains("khôi phục quote nối tiếp")), "{warnings:?}");
    }

    #[test]
    fn repeated_look_template_openings_are_reported() {
        let frames = [1usize, 2, 3].map(|frame_index| FrameEvidence { frame_index, ..Default::default() });
        let scripts = HashMap::from([
            (1, "Nhìn cô gái, hắn cau mày.".to_string()),
            (2, "Nhìn ông lão, hắn lùi lại.".to_string()),
            (3, "Thấy thanh niên, hắn siết nắm đấm.".to_string()),
        ]);
        let (_, warnings) = apply_gate(&scripts, &frames, "", 200);
        assert!(warnings.iter().any(|w| w.contains("mẫu Nhìn/Thấy")), "{warnings:?}");
    }

    #[test]
    fn pure_punctuation_dialogue_is_not_mandatory() {
        let frame = ocr_frame(&[("......", "dialogue", "Lan"), ("Đi thôi!", "dialogue", "Lan")]);
        let must = frame.must_include_lines();
        assert_eq!(must.len(), 1);
        assert_eq!(must[0].text, "Đi thôi!");
    }

    #[test]
    fn identical_ocr_from_two_speakers_is_not_deduplicated() {
        let frame = ocr_frame(&[("Đi thôi!", "dialogue", "Lan"), ("Đi thôi!", "dialogue", "Mai")]);
        assert_eq!(frame.must_include_lines().len(), 2);
        let (out, _) = apply_gate(&HashMap::from([(7, "Lan nói: \"Đi thôi!\"".into())]), &[frame], "", 10);
        assert_eq!(ocr_quote_count(&out[&7], "Đi thôi!"), 2);
    }

    #[test]
    fn missing_ocr_quote_is_restored_even_when_mentioned_in_prose() {
        let frame = ocr_frame(&[("Tạm biệt", "dialogue", "Lan")]);
        let (out, _) = apply_gate(&HashMap::from([(7, "Lan nói Tạm biệt rồi đi.".into())]), &[frame], "", 100);
        assert_eq!(ocr_quote_count(&out[&7], "Tạm biệt"), 1);
    }

    #[test]
    fn missing_middle_ocr_rebuilds_in_source_order_with_speaker_labels() {
        let frame = ocr_frame(&[
            ("Mở cửa!", "dialogue", "Lan"),
            ("Đến đây!", "dialogue", "Mai"),
            ("Cẩn thận!", "dialogue", "Lan"),
        ]);
        let scripts = HashMap::from([(7,
            "Lan nói: \"Mở cửa!\" Rồi Lan quay lại. Lan nói: \"Cẩn thận!\"".into())]);

        let (out, warnings) = apply_gate(&scripts, &[frame], "", 180);
        let result = &out[&7];
        assert!(result.find("Lan nói: \"Mở cửa!\"").unwrap()
            < result.find("Mai nói: \"Đến đây!\"").unwrap());
        assert!(result.find("Mai nói: \"Đến đây!\"").unwrap()
            < result.find("Lan nói: \"Cẩn thận!\"").unwrap());
        assert!(!result.contains("Lan nói: \"Đến đây!\""));
        assert!(warnings.iter().any(|warning| warning.contains("dựng lại")));
    }

    #[test]
    fn out_of_order_ocr_is_reordered_by_gate() {
        let frame = ocr_frame(&[("Đầu tiên", "dialogue", "Lan"), ("Sau đó", "dialogue", "Lan")]);
        let (out, warnings) = apply_gate(&HashMap::from([(7, "\"Sau đó\" \"Đầu tiên\"".into())]), &[frame], "", 50);
        assert!(out[&7].find("\"Đầu tiên\"").unwrap() < out[&7].find("\"Sau đó\"").unwrap());
        assert!(out[&7].contains("Lan nói: \"Sau đó\""));
        assert!(warnings.iter().any(|w| w.contains("thứ tự")));
    }

    #[test]
    fn wrong_order_with_two_speakers_cannot_swap_their_lines() {
        let frame = ocr_frame(&[("Mở cửa!", "dialogue", "Lan"), ("Đi thôi!", "dialogue", "Mai")]);
        let (out, _) = apply_gate(&HashMap::from([(7,
            "Lan nói: \"Đi thôi!\" Mai nói: \"Mở cửa!\"".into())]), &[frame], "", 150);
        assert!(out[&7].contains("Lan nói: \"Mở cửa!\""));
        assert!(out[&7].contains("Mai nói: \"Đi thôi!\""));
        assert!(!out[&7].contains("Lan nói: \"Đi thôi!\""));
    }

    #[test]
    fn existing_placeholder_like_text_does_not_corrupt_ocr_quote() {
        let frame = ocr_frame(&[("Bí mật", "dialogue", "Lan")]);
        let raw = "MKPRESERVEDOCR0MARK0END Lan nói: \"Bí mật\"";
        assert_eq!(sanitize_with_evidence(raw, &frame), raw);
    }

    #[test]
    fn trimming_long_prose_keeps_complete_sentences_for_tts() {
        let mut output = String::new();
        let mut left = 19;
        append_budgeted_prose(&mut output, "Cậu tới nơi. Một cuộc chiến lớn đang chờ.", &mut left);
        assert_eq!(output.trim(), "Cậu tới nơi.");
    }

    #[test]
    fn budget_drops_generated_prose_but_preserves_long_ocr() {
        let quote = "Đây là câu thoại rất dài bắt buộc đọc nguyên văn dù vượt giới hạn.";
        let frame = ocr_frame(&[(quote, "dialogue", "Lan")]);
        let text = format!("Lời tự viết quá dài ở phía trước. \"{quote}\" Phần thừa phía sau.");
        let (out, warnings) = apply_gate(&HashMap::from([(7, text)]), &[frame.clone()], "", 9);
        let req = frame.must_include_lines().into_iter().map(|m| m.text).collect::<Vec<_>>();
        assert_eq!(ocr_quote_count(&out[&7], quote), 1);
        assert!(narration_chars_excluding_ocr(&out[&7], &req) <= 9);
        assert!(warnings.iter().any(|w| w.contains("vượt")));
    }

    #[test]
    fn ocr_technical_id_citation_and_internal_quotes_survive_sanitizer() {
        let frame = ocr_frame(&[("character_001 [cite: 12] gọi \"Lan\"", "dialogue", "Lan")]);
        let canonical = frame.must_include_lines()[0].text.clone();
        let raw = format!("Thông báo: \"{canonical}\"");
        assert_eq!(sanitize_with_evidence(&raw, &frame), raw);
        assert!(canonical.contains("character_001"));
        assert!(canonical.contains("'Lan'"));
        assert!(!canonical.contains("[cite:"));
    }

    #[test]
    fn unrelated_quotes_count_as_prose_and_duplicate_ocr_is_stable() {
        let frame = ocr_frame(&[("Có!", "dialogue", "Lan"), ("Có!", "dialogue", "Mai")]);
        let scripts = HashMap::from([(7, "\"Có!\" \"Có!\" \"Câu tự viết thêm này dài\"".into())]);
        let (out, _) = apply_gate(&scripts, &[frame.clone()], "", 2);
        assert_eq!(ocr_quote_count(&out[&7], "Có!"), 2);
        assert!(!out[&7].contains("Câu tự viết"));
        let (again, _) = apply_gate(&out, &[frame], "", 2);
        assert_eq!(again, out);
    }

    #[test]
    fn sfx_is_not_mandatory_and_gate_does_not_force_restore() {
        let frame = ocr_frame(&[("Vút!", "sound_effect", "")]);
        let (out, warnings) = apply_gate(&HashMap::from([(7, "Tia sáng lao tới xé toạc không khí.".into())]), &[frame], "", 100);
        assert_eq!(out[&7], "Tia sáng lao tới xé toạc không khí.");
        assert!(warnings.is_empty());
    }

    #[test]
    fn ocr_sequence_validator_requires_all_occurrences_in_order() {
        let frame = ocr_frame(&[("Đầu", "dialogue", "Lan"), ("Cuối", "dialogue", "Lan")]);
        assert!(validate_ocr_sequence("Lan nói: \"Đầu\" Lan nói: \"Cuối\"", &frame));
        assert!(!validate_ocr_sequence("Lan nói: \"Cuối\" Lan nói: \"Đầu\"", &frame));
        assert!(!validate_ocr_sequence("Lan nói: \"Đầu\"", &frame));
    }

    #[test]
    fn punctuation_only_ocr_is_not_forced_into_script() {
        use super::super::types::OcrItem;
        let frame=FrameEvidence {frame_index:2930,ocr_typed:vec![OcrItem{text:"!".into(),translated_vi:String::new(),kind:"dialogue".into(),speaker_id:String::new(),bbox_2d:None}],..Default::default()};
        assert!(!ocr_present("Con quái vật gầm!", "!"));
        let (out,warnings)=apply_gate(&HashMap::from([(2930,"Con quái vật gầm!".into())]),&[frame.clone()],"",500);
        assert_eq!(out[&2930], "Con quái vật gầm!");
        assert!(!warnings.iter().any(|w|w.contains("dựng lại từ evidence")));
        let (again,warnings)=apply_gate(&out,&[frame],"",500);
        assert_eq!(again,out);assert!(warnings.is_empty());
    }

    #[test]
    fn preserves_story_interjections_and_omits_sfx_from_mandatory_restore() {
        use super::super::types::OcrItem;
        let ev=FrameEvidence {frame_index:0,ocr_typed:vec![OcrItem {text:"Hả?".into(),translated_vi:"Hả?".into(),kind:"dialogue".into(),speaker_id:"unknown_speaker".into(), bbox_2d: None, },OcrItem {text:"Rầm!".into(),translated_vi:"Rầm!".into(),kind:"sound_effect".into(),speaker_id:String::new(), bbox_2d: None, }],..Default::default()};
        let (out,_)=apply_gate(&HashMap::from([(0,"Anh ta giật mình.".into())]),&[ev.clone()],"",180);
        assert!(out[&0].contains("Hả?"));
        // Sound effect "Rầm!" không bắt buộc, gate không tự ý nhồi ép vào script khi writer đã mô tả bằng lời
        assert!(!out[&0].contains("Rầm!"));
        let (empty,_)=apply_gate(&HashMap::new(),&[ev],"",180);
        assert!(empty[&0].is_empty());
    }

    #[test]
    fn sanitize_preserves_story_terms_and_quote_punctuation() {
        let input = "Co noi: \"Chi em minh di thoi,\"";
        let out = sanitize(input);
        assert!(out.contains("Chi em minh"));
        assert!(out.contains("thoi,"));
    }

    #[test]
    fn ocr_presence_requires_exact_quote_even_for_multiline_ocr() {
        let source = super::super::types::canonical_ocr_quote("Võ học:\n《Lan Sơn Quyền》\n《Ngạnh Khí Công》。");
        assert!(ocr_present(&format!("Thông báo: \"{source}\""), &source));
        assert!(!ocr_present(&format!("Thông báo: {source}"), &source));
        assert!(!ocr_present("\"Thể chất: 18\"", "Thể chất: 8"));
        assert!(!ocr_present("\"Lan Sơn Quyền\"", "Lan Sơn Quyền Ngạnh Khí Công"));
    }

    #[test]
    fn gate_keeps_translated_system_text_and_avoids_newline_duplicate() {
        use super::super::types::{FrameEvidence, OcrItem};
        let ev = FrameEvidence {
            frame_index: 3,
            ocr_typed: vec![OcrItem {
                text: "武学：《拦山拳》".into(),
                translated_vi: "Võ học: 《Lan Sơn Quyền》".into(),
                kind: "system".into(),
                speaker_id: "system".into(),
            bbox_2d: None, }, OcrItem {
                text: "夏国,\n安城一中".into(),
                translated_vi: "Hạ Quốc,\nTrường số 1 An Thành".into(),
                kind: "narration".into(),
                speaker_id: "narrator".into(),
            bbox_2d: None, }],
            ..Default::default()
        };
        let scripts = HashMap::from([(3, "teacher_invigilator nói: \"Võ học: 《Lan Sơn Quyền》\" \"Hạ Quốc, Trường số 1 An Thành\"".into())]);
        let (out, _) = apply_gate(&scripts, &[ev], "", 200);
        let text = &out[&3];
        assert!(!text.contains("teacher_invigilator"));
        assert!(!has_foreign_script(text));
        assert_eq!(text.matches("Hạ Quốc").count(), 1);
        assert_eq!(text.matches("Lan Sơn Quyền").count(), 1);
    }

    #[test]
    fn test_sanitize_strips_cjk_keeps_vietnamese() {
        let out = sanitize("Hắn cười lạnh 哈哈 rồi bỏ đi");
        assert!(!out.contains('哈'));
        assert!(out.contains("Hắn cười lạnh rồi bỏ đi"));
    }

    #[test]
    fn test_sanitize_strips_garbage_quotes() {
        let out = sanitize(r#"Đồng tử co rút "!!" và thốt lên "?!""#);
        assert_eq!(out, "Đồng tử co rút và thốt lên");
        let out2 = sanitize(r#"Hắn đưa tay thở dài "Haizz.""#);
        assert_eq!(out2, "Hắn đưa tay thở dài");
        let out3 = sanitize(r#"Hắn quát: "Đứng lại!""#);
        assert_eq!(out3, r#"Hắn quát: "Đứng lại!""#);
    }
    #[test]
    fn source_sound_effect_interjection_quote_is_sanitized_if_not_in_prose() {
        let frame = FrameEvidence { frame_index: 0, ocr_typed: vec![super::super::types::OcrItem { text: "呼——".into(), translated_vi: "Phù...".into(), kind: "sound_effect".into(), speaker_id: "unknown_speaker".into(), bbox_2d: None, }], ..Default::default() };
        let input = "Cậu thở phào nhẹ nhõm.";
        let (scripts, _) = apply_gate(&HashMap::from([(0, input.into())]), &[frame], "", 500);
        assert_eq!(scripts[&0], input);
        assert_eq!(sanitize("\"Haizz.\""), "");
    }

    #[test]
    fn test_sanitize_strips_ids_and_uuid() {
        let out = sanitize("character_0 nói với char_001 id 550e8400-e29b-41d4-a716-446655440000");
        assert_eq!(out, "nói với id");
    }

    #[test]
    fn test_sanitize_strips_meta_description_any_case() {
        assert_eq!(sanitize("Trong ảnh, gã chiến đấu"), ", gã chiến đấu");
        assert_eq!(sanitize("trong khung hắn cười"), "hắn cười".to_string());
    }

    #[test]
    fn test_dialogue_present_exact_and_fuzzy_and_missing() {
        assert!(dialogue_present(
            "Hắn gằn giọng: \"Ngươi thoát được sao?\"",
            "Ngươi thoát được sao?"
        ));
        // Fuzzy: các từ thoại xuất hiện RẢI RÁC (không liền mạch) nhưng đủ ≥70%
        assert!(dialogue_present(
            "ngươi không thể thoát khỏi tay ta được, sao?",
            "Ngươi thoát được sao"
        ));
        assert!(!dialogue_present("Hắn im lặng bỏ đi", "Ngươi thoát được sao"));
        assert!(dialogue_present("", ""));
    }

    #[test]
    fn test_incomplete_quotes_flags_comma_ending() {
        let out = incomplete_quotes(r#"Gã thốt lên: "Chu Lão Ma," rồi im lặng"#);
        assert_eq!(out.len(), 1);
        let ok = incomplete_quotes(r#"Hắn quát: "Đứng lại!" rồi bỏ đi"#);
        assert!(ok.is_empty());
    }

    #[test]
    fn test_max_chars_counts_quoted_prose_without_ocr_evidence() {
        use std::collections::HashMap;
        use super::super::types::FrameEvidence;
        let ev = FrameEvidence {
            frame_index: 0,
            ..Default::default()
        };
        let mut scripts = HashMap::new();
        // Không có OCR làm bằng chứng: nội dung tự viết trong ngoặc kép vẫn tính.
        scripts.insert(0, "Hắn quát: \"Ngươi thoát được sao, Chu Lão Ma, hôm nay ngươi phải chết ở đây!\"".to_string());
        let (_, warnings) = apply_gate(&scripts, std::slice::from_ref(&ev), "", 10);
        assert!(warnings.iter().any(|w| w.contains("vượt")), "quote không có bằng chứng OCR vẫn tính vào max_chars: {warnings:?}");
        // Lời dẫn dài ngoài quote → warning
        scripts.insert(0, "Hắn gằn giọng với ánh mắt đầy căm phẫn và sát khí ngút trời: \"Đứng lại!\"".to_string());
        let (_, warnings) = apply_gate(&scripts, std::slice::from_ref(&ev), "", 10);
        assert!(warnings.iter().any(|w| w.contains("vượt")), "lời dẫn dài phải warning: {warnings:?}");
    }

    #[test]
    fn max_chars_excludes_mandatory_ocr_but_counts_unrelated_quotes() {
        use super::super::types::OcrItem;
        let ocr = "Lời thoại gốc rất dài cần giữ nguyên toàn bộ!";
        let frame = FrameEvidence {
            frame_index: 5,
            ocr_typed: vec![OcrItem {
                text: ocr.into(), translated_vi: ocr.into(),
                kind: "dialogue".into(), speaker_id: "hero".into(),
            bbox_2d: None, }],
            ..Default::default()
        };
        let only_ocr = HashMap::from([(5, format!("Nói: \"{ocr}\""))]);
        let (_, warnings) = apply_gate(&only_ocr, std::slice::from_ref(&frame), "", 5);
        assert!(!warnings.iter().any(|w| w.contains("vượt")), "{warnings:?}");

        let with_added_quote = HashMap::from([(
            5, format!("Nói: \"{ocr}\" \"Một đoạn lời kể tự thêm quá dài!\""),
        )]);
        let (_, warnings) = apply_gate(&with_added_quote, &[frame], "", 5);
        assert!(warnings.iter().any(|w| w.contains("vượt")), "{warnings:?}");
    }

    #[test]
    fn gate_does_not_rebuild_optional_author_narration() {
        use super::super::types::{FrameEvidence, OcrItem};
        let ev = FrameEvidence {
            frame_index: 21,
            ocr_typed: vec![
                OcrItem { text: "Mọi người đều gọi ông ta là lão ma".into(), translated_vi: "Mọi người đều gọi ông ta là lão ma".into(), kind: "narration".into(), speaker_id: "narrator".into(), bbox_2d: None, },
                OcrItem { text: "Cảnh báo: phong ấn đã vỡ".into(), translated_vi: "Cảnh báo: phong ấn đã vỡ".into(), kind: "system".into(), speaker_id: "system".into(), bbox_2d: None, },
            ],
            ..Default::default()
        };
        let scripts = HashMap::from([(21, "Ông ta sống có nhân tính hơn phần đông tu sĩ.".to_string())]);
        let (out, warnings) = apply_gate(&scripts, &[ev], "", 200);
        let text = out.get(&21).unwrap();
        assert_eq!(text, "Ông ta sống có nhân tính hơn phần đông tu sĩ.");
        assert!(!text.contains("Mọi người đều gọi ông ta là lão ma"));
        assert!(!text.contains("Cảnh báo: phong ấn đã vỡ"));
        assert!(!warnings.iter().any(|w| w.contains("dựng lại từ evidence")));
    }

    #[test]
    fn gate_removes_citation_marker_without_dropping_story_text() {
        use super::super::types::{FrameEvidence, OcrItem};
        let ev = FrameEvidence {
            frame_index: 37,
            ocr_typed: vec![OcrItem { text: "Ta cần biết sự thật[cite: 2].".into(), translated_vi: "".into(), kind: "dialogue".into(), speaker_id: "hero".into(), bbox_2d: None, }],
            ..Default::default()
        };
        let scripts = HashMap::from([(37, "Hắn hỏi: \"Ta cần biết sự thật[cite: 2].\"".to_string())]);
        let (out, _) = apply_gate(&scripts, &[ev], "", 200);
        assert_eq!(out[&37], "Hắn hỏi: \"Ta cần biết sự thật.\"");
    }
}
