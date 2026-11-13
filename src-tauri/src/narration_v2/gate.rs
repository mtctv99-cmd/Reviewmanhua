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
        let raw = fold_curly_quotes(scripts.get(&fid).map(|s| s.as_str()).unwrap_or(""));
        let mut text = super::types::normalize_ellipsis(&sanitize_with_evidence(&raw, ev));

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

        // Cách gọi kèm ngoại hình ("cô gái tóc đỏ") → bỏ mô tả, giữ nhãn ngắn.
        let (stripped, stripped_count) = strip_appearance_labels(&text);
        if stripped_count > 0 {
            if required_for_soften.is_empty() || ocr_sequence_matches(&stripped, &required_for_soften) {
                text = stripped;
                warnings.push(format!("frame {fid}: bỏ {stripped_count} mô tả ngoại hình khỏi cách gọi nhân vật"));
            } else {
                warnings.push(format!("frame {fid}: giữ mô tả ngoại hình để bảo toàn OCR"));
            }
        }

        // Mệnh đề mô tả đứng sau tên ("… với mái tóc trắng và đôi mắt xanh") hoặc
        // tính từ khen ngoại hình giữa hai dấu phẩy: bỏ, không đọc thành lời kể.
        let (descriptive, descriptive_count) = strip_descriptive_appearance(&text);
        if descriptive_count > 0 {
            text = descriptive;
            warnings.push(format!("frame {fid}: bỏ {descriptive_count} mệnh đề mô tả ngoại hình"));
        }

        // Caption mở đầu kiểu camera + ngoại hình ("Cận cảnh … mái tóc xám dài, …"):
        // bỏ mệnh đề đó thay vì đọc mô tả ngoại hình như lời kể.
        let (captionless, caption_count) = strip_caption_appearance(&text);
        if caption_count > 0 {
            text = captionless;
            warnings.push(format!("frame {fid}: bỏ caption camera + ngoại hình ở đầu frame"));
        }

        // Model đôi khi lặp tên ("Quân Quân Chưởng môn"): gộp ngoài quote, giữ nguyên OCR.
        let (deduped, repeat_count) = collapse_repeated_names_outside_quotes(&text);
        if repeat_count > 0 {
            text = deduped;
            warnings.push(format!("frame {fid}: gộp {repeat_count} từ lặp trong tên nhân vật"));
        }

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

        // Writer gọi "Một người" hoặc gán nhầm nhân vật khác dù Speaker Lock đã xác định: khôi phục tên đúng.
        let (with_speaker, speaker_count) = restore_speaker_labels_from_meta(&text, ev);
        if speaker_count > 0 {
            text = with_speaker;
            warnings.push(format!("frame {fid}: thay {speaker_count} nhãn chung bằng tên người nói đã xác minh"));
        }

        // Bỏ lặp vấp câu/chuyển cảnh ở đầu frame (như "Mấy năm sau. Mấy năm sau, ...")
        let (deduped_stutter, stutter_count) = dedupe_stutter_sentences(&text);
        if stutter_count > 0 {
            text = deduped_stutter;
            warnings.push(format!("frame {fid}: bỏ {stutter_count} cụm từ lặp vấp câu"));
        }

        // Bỏ lặp tên riêng của cùng một nhân vật trong cùng 1 frame ngoài quote
        let (deduped_names, name_rep_count) = dedupe_repeated_character_names_in_prose(&text, ev);
        if name_rep_count > 0 {
            text = deduped_names;
            warnings.push(format!("frame {fid}: đổi {name_rep_count} tên nhân vật lặp trong frame thành đại từ"));
        }

        // Chuẩn hóa quote IN HOA về Sentence case cho TTS
        let (sanitized_quotes, caps_count) = sanitize_all_caps_quotes(&text);
        if caps_count > 0 {
            text = sanitized_quotes;
            warnings.push(format!("frame {fid}: chuẩn hóa {caps_count} quote IN HOA về Sentence case"));
        }

        // Câu đệm "mọi thứ vẫn chưa rõ ràng": không sự kiện, không OCR, không tên.
        if is_meaningless_filler(&text, ev) {
            text = ev.visual_event.trim().to_string();
            warnings.push(format!("frame {fid}: bỏ câu đệm không có dữ kiện"));
        }

        if let Some(cont) = continuation {
            if continuation_merged(&prev_text, &cont.text) {
                must.remove(0);
                warnings.push(format!("frame {fid}: quote nối tiếp đã gộp vào frame trước"));
            } else {
                // Writer bỏ phần nối → khôi phục nguyên văn ĐÚNG VỊ TRÍ ĐẦU frame:
                // must vẫn giữ quote này ở index 0 nên nối vào cuối sẽ phá thứ tự OCR.
                text = format!("\"{}\" {}", cont.text, text.trim());
                warnings.push(format!("frame {fid}: khôi phục quote nối tiếp bị bỏ"));
            }
        }

        // Writer lặp y nguyên một dòng OCR (TTS đọc 2 lần): cắt về đúng số lần nguồn.
        let required_quotes: Vec<String> = must.iter().map(|line| line.text.clone()).collect();
        let (capped_quotes, duplicate_count) = cap_duplicate_quotes(&text, &required_quotes);
        if duplicate_count > 0 {
            text = capped_quotes;
            warnings.push(format!("frame {fid}: bỏ {duplicate_count} quote OCR lặp thừa"));
        }

        // Script rỗng → chỉ chèn OCR nguồn, không dựng lại frame.
        if text.is_empty() {
            text = ensure_source_quotes("", ev);
            if text.is_empty() {
                cleaned.insert(fid,String::new());
                prev_text.clear();
                warnings.push(format!("frame {fid}: Writer trả text không hợp lệ sau sanitizer"));
                continue;
            }
        }
        let source_quotes = must.iter().map(|line| line.text.clone()).collect::<Vec<_>>();

        // Thiếu/sai thứ tự quote nguồn: dựng lại chuỗi thoại theo đúng thứ tự
        // nguồn, vẫn giữ mọi câu kể không chứa quote. Không bỏ mạch kể.
        if !ocr_sequence_matches(&text, &source_quotes) {
            let repaired = repair_quote_sequence(&text, ev);
            if ocr_sequence_matches(&repaired, &source_quotes) {
                warnings.push(format!("frame {fid}: dựng lại chuỗi thoại theo thứ tự nguồn, giữ lời kể"));
                text = repaired;
            } else {
                let inserted = ensure_source_quotes(&text, ev);
                if inserted != text {
                    warnings.push(format!("frame {fid}: chèn quote OCR thiếu, giữ lời kể"));
                    text = inserted;
                }
            }
        }

        // Chạy sau rebuild/restore: hai bước trên có thể chèn lại nhãn người nói.
        let (deduped_labels, dedupe_count) = dedupe_repeated_speaker_labels(&text);
        if dedupe_count > 0 {
            text = deduped_labels;
            warnings.push(format!("frame {fid}: bỏ {dedupe_count} nhãn người nói lặp giữa quote bị cắt"));
        }

        // OCR type=dialogue mà Writer ghi "thầm nghĩ/thầm than:" → đổi về động từ nói.
        let (spoken, thought_fix) = strip_thought_cues_from_dialogue(&text, ev);
        if thought_fix > 0 {
            text = spoken;
            warnings.push(format!("frame {fid}: đổi {thought_fix} dấu hiệu nội tâm thành lời nói cho dialogue"));
        }

        // inner_thought phải có dấu hiệu suy nghĩ trước quote (TTS không đọc như thoại).
        let (with_cues, cue_count) = ensure_thought_cues(&text, ev);
        if cue_count > 0 {
            text = with_cues;
            warnings.push(format!("frame {fid}: thêm {cue_count} dấu hiệu suy nghĩ cho inner_thought"));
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

        // Thông báo hệ thống/danh xưng là thông tin cốt truyện: phát hiện TRƯỚC khi
        // cắt để CHỪA ngân sách, không nối thêm sau trần (sẽ vượt max_chars/450).
        let mut restored_extras: Vec<String> = Vec::new();
        if let Some(notice) = uncovered_system_notice(&text, ev) {
            restored_extras.push(notice);
            warnings.push(format!("frame {fid}: khôi phục thông báo hệ thống bị bỏ"));
        }
        if let Some(nameplate) = uncovered_nameplate(&text, ev) {
            restored_extras.push(nameplate);
            warnings.push(format!("frame {fid}: khôi phục bảng danh xưng bị bỏ"));
        }
        let reserved: usize = restored_extras.iter().map(|extra| non_ws_chars(extra)).sum();

        // Only evidenced OCR is exempt; Writer prose in unrelated quotes still counts.
        let narration_len = narration_chars_excluding_ocr(&text, &source_quotes);
        // Chừa chỗ cho phần khôi phục, nhưng luôn giữ ít nhất nửa ngân sách cho lời kể.
        let prose_budget = max_chars.saturating_sub(reserved).max(max_chars / 2);
        if max_chars > 0 && narration_len > prose_budget {
            warnings.push(format!(
                "frame {fid}: lời dẫn thêm {narration_len} ký tự vượt {prose_budget} (OCR gốc không tính)"
            ));
            text = limit_prose_preserving_ocr(&text, &source_quotes, prose_budget);
        }

        // Trần TTS: cắt lời dẫn thêm ở ranh giới câu, giữ nguyên OCR bắt buộc và
        // chừa chỗ cho thông báo/danh xưng khôi phục bên dưới.
        let (capped, cap_warning) = enforce_tts_length(&text, &source_quotes, reserved);
        if let Some(warning) = cap_warning {
            text = capped;
            warnings.push(format!("frame {fid}: {warning}"));
        }

        for extra in &restored_extras {
            text = format!("{} {}", text.trim_end(), extra);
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

        // Quote/thông báo kết bằng ngoặc kép không có dấu câu bên trong (OCR cắt
        // bong bóng) → TTS đọc lửng. Chấm câu thêm vào SAU quote, không sửa OCR.
        text = ensure_terminal_punctuation(&text);

        // Fallback dựng từ evidence có thể mang "..." thô: chuẩn hoá lần cuối.
        text = super::types::normalize_ellipsis(&text);
        if ev.ocr_typed.iter().any(|item| matches!(item.kind.as_str(), "narration" | "system") && !item.preferred_text().trim().is_empty()) {
            text = ensure_source_quotes(&text, ev);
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

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum GateErrorCode {
    QuoteNotFound(String),
    DialogueMissing(String),
    ForbiddenAppearance(String),
    ForbiddenCameraTerm(String),
    ForbiddenTechnicalId(String),
    BareSpeakerLabel(String),
    TrailingDanglingPunctuation,
}

impl std::fmt::Display for GateErrorCode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::QuoteNotFound(q) => write!(f, "QUOTE_NOT_FOUND: {q}"),
            Self::DialogueMissing(d) => write!(f, "DIALOGUE_MISSING: {d}"),
            Self::ForbiddenAppearance(a) => write!(f, "FORBIDDEN_APPEARANCE: {a}"),
            Self::ForbiddenCameraTerm(c) => write!(f, "FORBIDDEN_CAMERA_TERM: {c}"),
            Self::ForbiddenTechnicalId(t) => write!(f, "FORBIDDEN_TECHNICAL_ID: {t}"),
            Self::BareSpeakerLabel(b) => write!(f, "BARE_SPEAKER_LABEL: {b}"),
            Self::TrailingDanglingPunctuation => write!(f, "TRAILING_DANGLING_PUNCTUATION"),
        }
    }
}

pub fn validate_frame_script(script: &str, ev: &FrameEvidence) -> Vec<GateErrorCode> {
    let mut issues = Vec::new();
    let must = ev.must_include_lines();

    // 1. Kiểm tra đủ thoại/dẫn chuyện OCR bắt buộc
    for line in &must {
        if !dialogue_present(script, &line.text) {
            if line.kind == "dialogue" {
                issues.push(GateErrorCode::DialogueMissing(line.text.clone()));
            } else {
                issues.push(GateErrorCode::QuoteNotFound(line.text.clone()));
            }
        }
    }

    // 2. Cấm ID kỹ thuật (char_*, entity_*, unknown_*)
    static TECH_ID_RE: OnceLock<Regex> = OnceLock::new();
    let tech_re = TECH_ID_RE.get_or_init(|| {
        Regex::new(r"(?i)\b(?:char_\d+|entity_\d+|unknown_speaker|unknown_character)\b").unwrap()
    });
    for m in tech_re.find_iter(script) {
        issues.push(GateErrorCode::ForbiddenTechnicalId(m.as_str().to_string()));
    }

    // 3. Cấm từ ngữ góc máy kỹ thuật
    static CAMERA_RE: OnceLock<Regex> = OnceLock::new();
    let cam_re = CAMERA_RE.get_or_init(|| {
        Regex::new(r"(?i)\b(?:cận cảnh|góc máy|khung hình|khung tranh|hình ảnh cho thấy|bức ảnh|tấm hình)\b").unwrap()
    });
    for m in cam_re.find_iter(script) {
        issues.push(GateErrorCode::ForbiddenCameraTerm(m.as_str().to_string()));
    }

    // 4. Cấm gọi bằng ngoại hình ngoài quote
    let (_stripped, count) = strip_appearance_labels(script);
    if count > 0 {
        issues.push(GateErrorCode::ForbiddenAppearance(format!("{count} cụm ngoại hình")));
    }

    // 5. Cấm nhãn khô ("Tên:" đứng một mình không có động từ nói/hỏi/đáp/quát/hô/nghĩ)
    static BARE_LABEL_RE: OnceLock<Regex> = OnceLock::new();
    let bare_re = BARE_LABEL_RE.get_or_init(|| {
        Regex::new(r"(?m)^\s*([A-Z\p{Lu}][\p{L}\s]{1,25}):\s*").unwrap()
    });
    const SPEECH_VERBS: &[&str] = &[
        "nói", "hỏi", "đáp", "quát", "hô", "nghĩ", "gầm", "thốt", "than", "kêu", "bảo", "nhủ", "cười", "lẩm bẩm", "nhắc"
    ];
    for caps in bare_re.captures_iter(script) {
        if let Some(label) = caps.get(1) {
            let label_str = label.as_str().to_lowercase();
            if !SPEECH_VERBS.iter().any(|v| label_str.contains(v)) {
                issues.push(GateErrorCode::BareSpeakerLabel(caps[0].to_string()));
            }
        }
    }

    // 6. Cấm dấu lửng lơ ở cuối lời kể
    let trimmed = script.trim();
    if trimmed.ends_with("...") || trimmed.ends_with('…') || trimmed.ends_with('-') || trimmed.ends_with('–') || trimmed.ends_with('—') {
        issues.push(GateErrorCode::TrailingDanglingPunctuation);
    }

    issues
}

/// Chuyển số nguyên không âm < 1.000.000 sang chữ tiếng Việt.
pub fn u32_to_vietnamese_words(n: u32) -> String {
    if n == 0 {
        return "không".to_string();
    }
    const DIGITS: &[&str] = &["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"];

    fn read_under_thousand(num: u32, has_higher: bool) -> Vec<String> {
        let mut words = Vec::new();
        let hundreds = num / 100;
        let remainder = num % 100;
        let tens = remainder / 10;
        let units = remainder % 10;

        if hundreds > 0 {
            words.push(format!("{} trăm", DIGITS[hundreds as usize]));
        } else if has_higher && remainder > 0 {
            words.push("không trăm".to_string());
        }

        if tens > 1 {
            words.push(format!("{} mươi", DIGITS[tens as usize]));
            if units == 1 {
                words.push("mốt".to_string());
            } else if units == 4 {
                words.push("tư".to_string());
            } else if units == 5 {
                words.push("lăm".to_string());
            } else if units > 0 {
                words.push(DIGITS[units as usize].to_string());
            }
        } else if tens == 1 {
            words.push("mười".to_string());
            if units == 5 {
                words.push("lăm".to_string());
            } else if units > 0 {
                words.push(DIGITS[units as usize].to_string());
            }
        } else if tens == 0 && units > 0 {
            if hundreds > 0 || has_higher {
                words.push("lẻ".to_string());
            }
            if units == 4 && (hundreds > 0 || has_higher) {
                words.push("tư".to_string());
            } else {
                words.push(DIGITS[units as usize].to_string());
            }
        }

        words
    }

    let mut parts = Vec::new();
    let millions = n / 1_000_000;
    let thousands = (n % 1_000_000) / 1000;
    let remainder = n % 1000;

    if millions > 0 {
        parts.extend(read_under_thousand(millions, false));
        parts.push("triệu".to_string());
    }
    if thousands > 0 {
        parts.extend(read_under_thousand(thousands, millions > 0));
        parts.push("nghìn".to_string());
    }
    if remainder > 0 {
        parts.extend(read_under_thousand(remainder, millions > 0 || thousands > 0));
    }

    parts.join(" ")
}

pub fn normalize_numbers_to_words_vi(text: &str) -> String {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| Regex::new(r"\b(\d{1,7})\b").unwrap());
    re.replace_all(text, |caps: &regex::Captures| {
        if let Ok(num) = caps[1].parse::<u32>() {
            u32_to_vietnamese_words(num)
        } else {
            caps[0].to_string()
        }
    }).into_owned()
}

/// Placeholder chỉ gồm chữ hoa: không bị regex số/dấu câu/cụm từ của prepare_for_tts chạm tới.
fn tts_quote_marker(index: usize) -> String {
    let mut n = index;
    let mut suffix = Vec::new();
    loop {
        suffix.push((b'A' + (n % 26) as u8) as char);
        n /= 26;
        if n == 0 {
            break;
        }
    }
    suffix.reverse();
    format!("MKQTT{}ZZ", suffix.into_iter().collect::<String>())
}

pub fn prepare_for_tts(text: &str) -> String {
    let mut out = text.to_string();

    // Thoại/hộp thoại OCR phải ra TTS nguyên văn: che mọi span trong ngoặc kép
    // trước các phép thay số/ký hiệu/cụm từ, phục hồi sau bước gọn whitespace.
    let mut masked = Vec::<String>::new();
    out = quote_re()
        .replace_all(&out, |caps: &regex::Captures| {
            let marker = tts_quote_marker(masked.len());
            masked.push(caps[0].to_string());
            marker
        })
        .into_owned();

    // 1. Ký hiệu % -> "phần trăm", & -> "và"
    out = out.replace('%', " phần trăm");
    out = out.replace('&', " và ");

    // 2. Chuyển số arab sang chữ tiếng Việt
    out = normalize_numbers_to_words_vi(&out);

    // 3. Xóa dấu ba chấm "..." hoặc "…" -> "."
    static ELLIPSIS_RE: OnceLock<Regex> = OnceLock::new();
    let ell_re = ELLIPSIS_RE.get_or_init(|| Regex::new(r"\.{3,}|…").unwrap());
    out = ell_re.replace_all(&out, ".").into_owned();

    // 4. Dọn gạch ngang lửng lơ
    static DASH_RE: OnceLock<Regex> = OnceLock::new();
    let dash_re = DASH_RE.get_or_init(|| Regex::new(r"\s+[-–—]+\s+").unwrap());
    out = dash_re.replace_all(&out, ", ").into_owned();

    // 5. Dọn dấu chấm kép liên tiếp hoặc cách nhau bởi khoảng trắng: ". ." hoặc ".." -> "."
    static MULTI_DOT: OnceLock<Regex> = OnceLock::new();
    let multi_dot = MULTI_DOT.get_or_init(|| Regex::new(r"\.\s*\.+").unwrap());
    out = multi_dot.replace_all(&out, ".").into_owned();

    // 6. Dọn khoảng trắng thừa trước ngoặc kép đóng: "Bệ hạ! " -> "Bệ hạ!"
    static TRAILING_QUOTE_SPACE: OnceLock<Regex> = OnceLock::new();
    let quote_space_re = TRAILING_QUOTE_SPACE.get_or_init(|| Regex::new(r#"\s+(["”])"#).unwrap());
    out = quote_space_re.replace_all(&out, "$1").into_owned();

    // 7. Dọn dấu chấm mồ côi ngay sau quote đã có dấu kết câu: "Bệ hạ!". -> "Bệ hạ!"
    static DOT_AFTER_QUOTE: OnceLock<Regex> = OnceLock::new();
    let dot_after_quote = DOT_AFTER_QUOTE.get_or_init(|| Regex::new(r#"([!?.])(["”])\s*\.+"#).unwrap());
    out = dot_after_quote.replace_all(&out, "$1$2").into_owned();

    // 8. Dọn khoảng trắng trước dấu câu: " từ ," -> " từ,"
    static SPACE_BEFORE_PUNCT: OnceLock<Regex> = OnceLock::new();
    let space_punct = SPACE_BEFORE_PUNCT.get_or_init(|| Regex::new(r"\s+([,.:;!?])").unwrap());
    out = space_punct.replace_all(&out, "$1").into_owned();

    // 9. Dọn dấu câu lặp: ", ," -> ", "
    static DUP_PUNCT: OnceLock<Regex> = OnceLock::new();
    let dup_punct = DUP_PUNCT.get_or_init(|| Regex::new(r"([,;])\s*[,;]+").unwrap());
    out = dup_punct.replace_all(&out, "$1").into_owned();

    // 10. Đảm bảo dấu cách sau dấu câu (ngoại trừ khi trước số hoặc dấu ngoặc kép đóng): ".Từ" -> ". Từ", "quát:\"" -> "quát: \""
    static SPACE_AFTER_PUNCT: OnceLock<Regex> = OnceLock::new();
    let space_after = SPACE_AFTER_PUNCT.get_or_init(|| Regex::new(r#"([.,!?:])([^\s0-9.,!?":”’])"#).unwrap());
    out = space_after.replace_all(&out, "$1 $2").into_owned();

    // 11. Dọn các nhãn kịch bản rò rỉ nội bộ hoặc mô tả góc máy
    static SCRIPT_METADATA_RE: OnceLock<Regex> = OnceLock::new();
    let meta_re = SCRIPT_METADATA_RE.get_or_init(|| {
        Regex::new(r"(?i)\b(?:người\s+chưa\s+xác\s+định|nhân\s+vật\s+chưa\s+xác\s+định|bảng\s+giới\s+thiệu\s+ghi|bảng\s+danh\s+xưng\s+ghi)\s*").unwrap()
    });
    out = meta_re.replace_all(&out, "").into_owned();

    // 12. Thay alias 'main' thành 'nhân vật chính' cho TTS
    static MAIN_WORD_RE: OnceLock<Regex> = OnceLock::new();
    let main_re = MAIN_WORD_RE.get_or_init(|| {
        Regex::new(r"\b([Mm])ain\b").unwrap()
    });
    out = main_re.replace_all(&out, |caps: &regex::Captures| {
        if &caps[1] == "M" { "Nhân vật chính" } else { "nhân vật chính" }
    }).into_owned();

    // 13. Dọn các cụm từ ngớ ngẩn lặp hoặc mô tả thừa
    out = out.replace("quanh quanh thân", "quanh thân");
    out = out.replace("Điềm nhiên thản nhiên", "Thản nhiên");
    out = out.replace("điềm nhiên thản nhiên", "thản nhiên");
    out = out.replace("người ngồi trên ghế", "người đó");
    out = out.replace("Người ngồi trên ghế", "Người đó");
    out = out.replace("các nhân vật bên dưới", "những người xung quanh");

    let mut res = collapse_whitespace(out.trim());
    // Phục hồi nguyên văn từng span quote sau khi đã gọn whitespace ngoài quote.
    for (index, span) in masked.iter().enumerate() {
        res = res.replace(&tts_quote_marker(index), span);
    }
    // Chỉ thêm khoảng cách ngoài quote, không sửa nội dung OCR bên trong.
    let mut spaced = String::with_capacity(res.len());
    let mut in_quote = false;
    for ch in res.chars() {
        let is_open = (ch == '"' && !in_quote) || ch == '“';
        if is_open && spaced.chars().next_back().is_some_and(|c| !c.is_whitespace() && !matches!(c, '(' | '[' | '{')) {
            spaced.push(' ');
        } else if !in_quote && !matches!(ch, '"' | '”' | '.' | ',' | '!' | '?' | ':' | ';' | ')' | ']' | '}')
            && !ch.is_whitespace() && spaced.ends_with(['"', '”']) {
            spaced.push(' ');
        }
        spaced.push(ch);
        if ch == '"' { in_quote = !in_quote; }
        else if ch == '“' { in_quote = true; }
        else if ch == '”' { in_quote = false; }
    }
    res = spaced;

    // 14. Đảm bảo câu kết thúc bằng dấu chấm câu hợp lệ nếu chưa có
    if !res.is_empty() && !res.ends_with(&['.', '!', '?', '"', '”'][..]) {
        res.push('.');
    }

    res
}


const APPEARANCE_ROLE: &str = concat!(
    r"(?:thanh niên|thiếu niên|thiếu nữ|cô gái|cô nàng|chàng trai|nam sinh|nữ sinh|",
    r"cậu bé|cô bé|ông lão|bà lão|lão giả|người đàn ông|người phụ nữ|nữ nhân|nữ tử|nam tử|",
    r"đại hán|hán tử|chưởng môn|trưởng lão|kẻ đó|kẻ|gã|người|nhân vật)"
);

const APPEARANCE_COLOR: &str = "đen|trắng|bạc|đỏ|vàng|nâu|hồng|xanh|tím|lam|xám|tro|sáng|tối";

fn appearance_phrase() -> String {
    format!(concat!(
        r"(?:",
        r"(?:mái\s+)?tóc\s+(?:(?:dài|ngắn|búi|xoăn|thẳng|rối|lượt|mượt)\s*)?(?:màu\s+)?(?:{color})(?:\s+(?:nhạt|đậm|sẫm))?",
        r"|tóc\s+(?:nhọn|bù\s+xù|gai|búi\s+cao|búi\s+gọn)",
        r"|(?:bạc|trắng)\s+tóc",
        r"|râu\s+(?:quai\s+nón|cằm|mép|dê|dài|bạc|trắng|nâu|đen|ngắn|thưa|rậm|xám|đỏ|hồng|lam|tím)",
        r"|(?:đôi\s+|ánh\s+)?mắt\s+(?:màu\s+)?(?:{color})(?:\s+(?:nhạt|đậm|sẫm|u\s+uất|sắc\s+lạnh|lạnh\s+lùng|sâu\s+thẳm|buồn|long\s+lanh))?",
        r"|lông\s+mày\s+\S+",
        r"|(?:đội|quấn|buộc)\s+(?:khăn|mũ|nón)\s+\S+",
        r"|khăn\s+(?:vải\s+)?(?:{color})",
        r"|(?:đeo\s+)?kính\s+\S+",
        r"|(?:mang|mặc|khoác)\s+(?:(?:trang|y)\s+phục\s+(?:màu\s+)?(?:{color})(?:\s+(?:nhạt|đậm|sẫm|{color}))?|(?:áo|bộ|đồ)\s+(?:(?:choàng|dài|ngắn|thô|rách)\s+)?(?:màu\s+)?(?:{color})(?:\s+viền\s+(?:{color}))?)",
        r"|(?:mặc|khoác)\s+(?:áo|bộ|đồ)\s+\S+",
        r"|áo\s+(?:{color})(?:\s+viền\s+(?:{color}))?",
        r"|quần\s+(?:{color}|ngắn|dài|ống|jean|tây|bò|thụng|áo)",
        r"|(?:lực\s+lưỡng|vạm\s+vỡ|to\s+lớn|gầy\s+gò|mảnh\s+khảnh|béo|mập)",
        r")"
    ), color = APPEARANCE_COLOR)
}

fn labelled_appearance_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(&format!(r"(?i)(^|[^\p{{L}}])({APPEARANCE_ROLE})\s+({})", appearance_phrase()))
            .expect("labelled appearance regex")
    })
}

fn bare_appearance_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(&format!(r"(?i)(^|[.!?]\s+|\n\s*)({})\s+(\p{{L}})", appearance_phrase()))
            .expect("bare appearance regex")
    })
}

/// "Tề Mộng Điệp với mái tóc trắng và đôi mắt xanh" → bỏ cụm mô tả, giữ mệnh đề hành động.
fn with_appearance_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(&format!(
            r"(?i)\s+với\s+{}(?:\s+và\s+(?:đôi\s+mắt|ánh\s+mắt|khuôn\s+mặt|gương\s+mặt|làn\s+da|dáng\s+người)(?:\s+(?:{color}))?)?",
            appearance_phrase(), color = APPEARANCE_COLOR
        ))
        .expect("descriptive with-clause regex")
    })
}

/// Cụm nhận xét ngoại hình thuần túy giữa hai dấu phẩy: ", tuấn lãng tà mị,".
/// Mệnh đề ngoại hình đứng riêng sau dấu phẩy: ", y phục trắng tung bay nhẹ,".
fn bare_appearance_clause_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(&format!(
            r"(?i),\s*(?:y\s+phục|trang\s+phục|áo|quần|mái\s+tóc|râu|đôi\s+mắt|ánh\s+mắt|khuôn\s+mặt)[^,.;!?]*?(?:{color})[^,.;!?]*([,.;!?]|$)",
            color = APPEARANCE_COLOR
        ))
        .expect("bare appearance clause regex")
    })
}

fn flattering_appositive_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"(?i),\s*(?:tuấn\s+lãng|tà\s+mị|thanh\s+tú|xinh\s+đẹp|phong\s+độ)(?:\s+(?:tuấn\s+lãng|tà\s+mị|thanh\s+tú|xinh\s+đẹp|phong\s+độ))*,?")
            .expect("flattering appositive regex")
    })
}

fn strip_appearance_segment(seg: &str) -> (String, usize) {
    // Cụm tả hợp lệ ("Mái tóc đen của cô…", "Áo xanh của hắn…") không phải
    // cách gọi nhân vật: giữ nguyên thay vì bỏ mất phần đứng sau.
    const RELATIONAL: &[&str] = &[
        "của", "trên", "dưới", "trong", "ngoài", "làm", "khiến",
        "xõa", "phủ", "rủ", "ướt", "bay", "tung", "bám",
    ];
    let next_word = |at: usize| -> String {
        seg.get(at..)
            .unwrap_or("")
            .split(|c: char| !c.is_alphanumeric())
            .find(|w| !w.is_empty())
            .unwrap_or("")
            .to_lowercase()
    };
    let mut changed = 0usize;
    let mut out = String::with_capacity(seg.len());
    let mut last = 0usize;
    for caps in labelled_appearance_re().captures_iter(seg) {
        let Some(full) = caps.get(0) else { continue };
        let Some(prefix) = caps.get(1) else { continue };
        let Some(role) = caps.get(2) else { continue };
        if RELATIONAL.contains(&next_word(full.end()).as_str()) {
            out.push_str(&seg[last..full.end()]);
            last = full.end();
            continue;
        }
        out.push_str(&seg[last..full.start()]);
        out.push_str(prefix.as_str());
        out.push_str(role.as_str());
        last = full.end();
        changed += 1;
    }
    out.push_str(&seg[last..]);

    let mut bare = String::with_capacity(out.len());
    let mut last = 0usize;
    for caps in bare_appearance_re().captures_iter(&out) {
        let Some(full) = caps.get(0) else { continue };
        let Some(prefix) = caps.get(1) else { continue };
        let Some(phrase) = caps.get(2) else { continue };
        let Some(first_letter) = caps.get(3) else { continue };
        let next_word = out[first_letter.start()..]
            .split(|c: char| !c.is_alphanumeric())
            .next()
            .unwrap_or("")
            .to_lowercase();
        if phrase.as_str().trim().to_lowercase().starts_with("mái ")
            || RELATIONAL.contains(&next_word.as_str())
        {
            continue;
        }
        bare.push_str(&out[last..full.start()]);
        bare.push_str(prefix.as_str());
        bare.push_str("Người đó ");
        bare.push_str(first_letter.as_str());
        last = full.end();
        changed += 1;
    }
    bare.push_str(&out[last..]);
    (bare, changed)
}

/// Bỏ mệnh đề mô tả ngoại hình không đứng sau nhãn nhân vật: "Tên với mái tóc…",
/// ", tuấn lãng tà mị,". Chỉ chạy ngoài quote OCR.
fn strip_descriptive_segment(seg: &str) -> (String, usize) {
    let mut out = seg.to_string();
    let mut changed = 0usize;
    let with_hits = with_appearance_re().find_iter(&out).count();
    if with_hits > 0 {
        out = with_appearance_re().replace_all(&out, "").into_owned();
        changed += with_hits;
    }
    let appositive_hits = flattering_appositive_re().find_iter(&out).count();
    if appositive_hits > 0 {
        out = flattering_appositive_re().replace_all(&out, ",").into_owned();
        changed += appositive_hits;
    }
    let clause_hits = bare_appearance_clause_re().find_iter(&out).count();
    if clause_hits > 0 {
        out = bare_appearance_clause_re().replace_all(&out, "$1").into_owned();
        changed += clause_hits;
    }
    (out, changed)
}

pub(super) fn strip_descriptive_appearance(text: &str) -> (String, usize) {
    let mut out = String::with_capacity(text.len());
    let mut changed = 0usize;
    let mut in_quote = false;
    let mut buffer = String::new();
    let mut flush = |buffer: &mut String, in_quote: bool, out: &mut String| {
        if buffer.is_empty() { return; }
        if in_quote {
            out.push_str(buffer);
        } else {
            let (stripped, count) = strip_descriptive_segment(buffer);
            out.push_str(&stripped);
            changed += count;
        }
        buffer.clear();
    };
    for ch in text.chars() {
        if ch == '"' || ch == '“' || ch == '”' || ch == '\'' {
            flush(&mut buffer, in_quote, &mut out);
            out.push(ch);
            in_quote = !in_quote;
        } else {
            buffer.push(ch);
        }
    }
    flush(&mut buffer, in_quote, &mut out);
    (out, changed)
}

/// Bỏ mô tả ngoại hình khỏi cách gọi nhân vật, chỉ ngoài quote thoại.
/// "thanh niên tóc đen" → "thanh niên"; "Áo xanh bước tới." → "Người đó bước tới."
pub fn strip_appearance_labels(text: &str) -> (String, usize) {
    let mut out = String::with_capacity(text.len());
    let mut changed = 0usize;
    let mut in_quote = false;
    let mut buffer = String::new();
    let mut flush = |buffer: &mut String, in_quote: bool, out: &mut String| {
        if buffer.is_empty() { return; }
        if in_quote {
            out.push_str(buffer);
        } else {
            let (stripped, count) = strip_appearance_segment(buffer);
            out.push_str(&stripped);
            changed += count;
        }
        buffer.clear();
    };
    for ch in text.chars() {
        if ch == '"' || ch == '“' || ch == '”' || ch == '\'' {
            flush(&mut buffer, in_quote, &mut out);
            out.push(ch);
            in_quote = !in_quote;
        } else {
            buffer.push(ch);
        }
    }
    flush(&mut buffer, in_quote, &mut out);
    (out, changed)
}

/// Mệnh đề mở đầu vừa là góc máy vừa là mô tả ngoại hình ("Cận cảnh nửa trên khuôn mặt
/// mái tóc xám dài, …") là caption của ảnh, không phải lời kể: bỏ mệnh đề đó.
pub(super) fn strip_caption_appearance(text: &str) -> (String, usize) {
    const CAMERA: &[&str] = &["cận cảnh", "toàn cảnh", "trung cảnh", "viễn cảnh", "góc máy", "khung hình"];
    const APPEARANCE: &[&str] = &["tóc ", "râu ", "áo ", "quần ", "khăn ", "kính ", "mũ ", "nón "];
    let lower = text.to_lowercase();
    let head_end = lower.find(|c: char| matches!(c, ',' | '.' | '!' | '?' | ';')).unwrap_or(lower.len());
    let head = &lower[..head_end];
    if !CAMERA.iter().any(|word| head.starts_with(word) || head.contains(&format!(" {word}")))
        || !APPEARANCE.iter().any(|word| head.contains(word))
    {
        return (text.to_string(), 0);
    }
    let rest = text[head_end..].trim_start_matches(|c: char| matches!(c, ',' | '.' | '!' | '?' | ';')).trim_start();
    if !rest.chars().any(char::is_alphanumeric) {
        return (text.to_string(), 0);
    }
    let mut chars = rest.chars();
    let mut out = match chars.next() {
        Some(first) => first.to_uppercase().collect::<String>(),
        None => return (text.to_string(), 0),
    };
    out.extend(chars);
    (out, 1)
}

/// Gộp tên bị lặp do model ("Quân Quân Chưởng môn"), chỉ ngoài quote OCR.
pub(super) fn collapse_repeated_names_outside_quotes(text: &str) -> (String, usize) {
    let mut out = String::with_capacity(text.len());
    let mut changed = 0usize;
    let mut in_quote = false;
    let mut buffer = String::new();
    let flush = |buffer: &mut String, in_quote: bool, out: &mut String, changed: &mut usize| {
        if buffer.is_empty() { return; }
        if in_quote {
            out.push_str(buffer);
        } else {
            let collapsed = super::types::collapse_repeated_name_words(buffer);
            *changed += buffer.split_whitespace().count().saturating_sub(collapsed.split_whitespace().count());
            out.push_str(&collapsed);
        }
        buffer.clear();
    };
    for ch in text.chars() {
        // Quote OCR đã được canonical_ocr_quote đổi " bên trong thành ': chỉ
        // ngoặc kép ngoài cùng mới là biên quote, nếu không sẽ gộp cả quote lồng.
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

/// Tách các câu chỉ ở ranh giới dấu câu NGOÀI quote.
fn split_sentences_outside_quotes(text: &str) -> Vec<String> {
    let mut sentences = Vec::new();
    let mut in_quote = false;
    let mut current = String::new();
    for ch in text.chars() {
        if ch == '"' || ch == '“' || ch == '”' {
            in_quote = !in_quote;
        }
        current.push(ch);
        if !in_quote && (ch == '.' || ch == '!' || ch == '?' || ch == '。') {
            sentences.push(current.clone());
            current.clear();
        }
    }
    if !current.trim().is_empty() {
        sentences.push(current);
    }
    sentences
}

/// Bỏ các câu lặp giật cục/vấp đĩa ở đầu frame (như "Mấy năm sau. Mấy năm sau, ...").
pub(super) fn dedupe_stutter_sentences(text: &str) -> (String, usize) {
    let sentences = split_sentences_outside_quotes(text);
    if sentences.len() < 2 {
        return (text.to_string(), 0);
    }
    let mut out = String::new();
    let mut changed = 0usize;
    let mut i = 0;
    while i < sentences.len() {
        let cur = sentences[i].trim();
        let cur_clean: String = cur.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect();
        let cur_words: Vec<&str> = cur_clean.split_whitespace().collect();
        if i + 1 < sentences.len() && cur_words.len() >= 2 && cur_words.len() <= 6 {
            let next = sentences[i + 1].trim();
            let next_clean: String = next.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect();
            let next_words: Vec<&str> = next_clean.split_whitespace().collect();
            if next_words.len() >= cur_words.len()
                && cur_words.iter().zip(next_words.iter()).all(|(w1, w2)| w1.eq_ignore_ascii_case(w2))
            {
                changed += 1;
                i += 1;
                continue;
            }
        }
        if !out.is_empty() && !out.ends_with(' ') {
            out.push(' ');
        }
        out.push_str(cur);
        i += 1;
    }
    (out.trim().to_string(), changed)
}

/// Chuẩn hóa các quote IN HOA về dạng Sentence case tự nhiên cho TTS đọc mượt mà.
pub(super) fn sanitize_all_caps_quotes(text: &str) -> (String, usize) {
    let mut out = String::with_capacity(text.len());
    let mut changed = 0usize;
    let mut cursor = 0;
    for q in quote_re().find_iter(text) {
        out.push_str(&text[cursor..q.start() + 1]);
        let inside = &text[q.start() + 1..q.end() - 1];
        let normalized = super::types::normalize_all_caps_to_sentence_case(inside);
        if normalized != inside {
            changed += 1;
            out.push_str(&normalized);
        } else {
            out.push_str(inside);
        }
        out.push_str(&text[q.end() - 1..q.end()]);
        cursor = q.end();
    }
    out.push_str(&text[cursor..]);
    (out, changed)
}

/// Thay thế các lần lặp tên riêng của cùng một nhân vật trong cùng 1 frame ngoài quote bằng đại từ phù hợp.
pub(super) fn dedupe_repeated_character_names_in_prose(text: &str, ev: &FrameEvidence) -> (String, usize) {
    let mut candidates: Vec<(String, &'static str)> = Vec::new();
    for c in &ev.characters {
        if c.confidence < 0.85 || c.name.chars().count() < 3 {
            continue;
        }
        let name = c.name.trim();
        let is_female = name.to_lowercase().contains("cô")
            || name.to_lowercase().contains("nữ")
            || name.to_lowercase().contains("nàng")
            || name.contains('Y')
            || name.contains("Sở")
            || name.contains("Ly");
        let pronoun = if is_female { "nàng" } else { "hắn" };
        if !candidates.iter().any(|(cand_name, _)| cand_name == name) {
            candidates.push((name.to_string(), pronoun));
        }
    }
    if candidates.is_empty() {
        return (text.to_string(), 0);
    }

    let mut parts: Vec<(String, bool)> = Vec::new(); // (content, is_quote)
    let mut cursor = 0;
    for q in quote_re().find_iter(text) {
        if q.start() > cursor {
            parts.push((text[cursor..q.start()].to_string(), false));
        }
        parts.push((text[q.start()..q.end()].to_string(), true));
        cursor = q.end();
    }
    if cursor < text.len() {
        parts.push((text[cursor..].to_string(), false));
    }

    let mut total_changed = 0usize;
    for (name, pronoun) in candidates {
        let mut seen = 0usize;
        for (content, is_quote) in &mut parts {
            if *is_quote {
                continue;
            }
            let mut cur = 0usize;
            while let Some(idx) = content[cur..].find(&name) {
                let actual_idx = cur + idx;
                seen += 1;
                if seen > 1 {
                    let prefix = content[..actual_idx].trim_end();
                    let at_start = prefix.is_empty()
                        || prefix.ends_with('.')
                        || prefix.ends_with('!')
                        || prefix.ends_with('?')
                        || prefix.ends_with(':')
                        || prefix.ends_with(';');
                    let mut pr_chars = pronoun.chars();
                    let rep = if at_start {
                        pr_chars.next().map(|c| c.to_uppercase().to_string()).unwrap_or_default() + pr_chars.as_str()
                    } else {
                        pronoun.to_string()
                    };
                    content.replace_range(actual_idx..actual_idx + name.len(), &rep);
                    cur = actual_idx + rep.len();
                    total_changed += 1;
                } else {
                    cur = actual_idx + name.len();
                }
            }
        }
    }

    let out = parts.into_iter().map(|(s, _)| s).collect::<Vec<_>>().join("");
    (out, total_changed)
}

/// Viết lại nhãn chung bằng cách gọi trung tính, không suy chủ thể từ người nói.
pub fn soften_generic_labels(text: &str, _frame: &FrameEvidence) -> (String, usize) {
    // Speaker metadata does not establish the subject of every phrase in a frame.
    let replacements: [(&str, &str); 12] = [
        ("người nam sinh", "thanh niên"),
        ("học sinh nam", "thanh niên"),
        ("người nữ sinh", "cô gái"),
        ("học sinh nữ", "cô gái"),
        ("nam sinh", "thanh niên"),
        ("nữ sinh", "cô gái"),
        ("nam tử", "thanh niên"),
        ("nữ tử", "cô gái"),
        ("lão giả", "ông lão"),
        ("người đàn ông", "kẻ đó"),
        ("người phụ nữ", "người đó"),
        ("gã", "tên đó"),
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
                    let source = seg.clone();
                    let protected = |start: usize, end: usize| {
                        let before = source[..start].trim_end();
                        let next = source[end..].trim_start();
                        let modifier = Regex::new(r"(?i)^(?:khổng\s+lồ|to\s+lớn|lực\s+lưỡng|vạm\s+vỡ|cao\s+lớn)\b").unwrap();
                        let quantified = Regex::new(r"(?i)\b(?:một|những|các|ba|hai|bốn|năm|mấy|nhiều)\s*$").unwrap();
                        matches!(label, "người đàn ông" | "người phụ nữ" | "gã")
                            && (quantified.is_match(before) || modifier.is_match(next))
                    };
                    let hits = re.find_iter(&seg).filter(|m| !protected(m.start(), m.end())).count();
                    if hits > 0 {
                        seg = re
                            .replace_all(&seg, |caps: &regex::Captures| {
                                let matched = caps.get(0).unwrap();
                                let start = matched.start();
                                if protected(start, matched.end()) { return matched.as_str().to_string(); }
                                let at_start = source[..start]
                                    .trim_end()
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

/// Chuẩn hóa các danh xưng bị cấm (nam sinh, nữ sinh, nam tử, nữ tử...) sang danh xưng an toàn, phổ quát.
/// Chỉ chạy ngoài quote thoại/OCR.
pub fn normalize_character_labels(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut in_quote = false;
    let mut buffer = String::new();
    let flush = |buffer: &mut String, in_quote: bool, out: &mut String| {
        if buffer.is_empty() { return; }
        if in_quote {
            out.push_str(buffer);
        } else {
            out.push_str(&normalize_labels_segment(buffer));
        }
        buffer.clear();
    };
    for ch in text.chars() {
        if ch == '"' || ch == '“' || ch == '”' || ch == '\'' {
            flush(&mut buffer, in_quote, &mut out);
            out.push(ch);
            in_quote = !in_quote;
        } else {
            buffer.push(ch);
        }
    }
    flush(&mut buffer, in_quote, &mut out);
    out
}

fn normalize_labels_segment(seg: &str) -> String {
    const REPLACEMENTS: &[(&str, &str)] = &[
        ("người nam sinh", "thanh niên"),
        ("học sinh nam", "thanh niên"),
        ("người nữ sinh", "cô gái"),
        ("học sinh nữ", "cô gái"),
        ("nam sinh", "thanh niên"),
        ("nữ sinh", "cô gái"),
        ("nam tử", "thanh niên"),
        ("nữ tử", "cô gái"),
    ];

    let mut current = seg.to_string();
    for (label, target) in REPLACEMENTS {
        let pattern = format!(r"(?i)\b{}\b", regex::escape(label));
        let Ok(re) = Regex::new(&pattern) else { continue };
        if !re.is_match(&current) {
            continue;
        }
        let source = current.clone();
        current = re.replace_all(&source, |caps: &regex::Captures| {
            let matched = caps.get(0).unwrap().as_str();
            let start = caps.get(0).unwrap().start();
            let at_start = source[..start]
                .chars()
                .next_back()
                .map_or(true, |c| matches!(c, '.' | '!' | '?' | '\n' | ':' | ';' | '-' | '–' | '—'));
            let is_capitalized = matched.chars().next().is_some_and(|c| c.is_uppercase());
            if at_start || is_capitalized {
                let mut chars = target.chars();
                match chars.next() {
                    Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
                    None => target.to_string(),
                }
            } else {
                target.to_string()
            }
        }).into_owned();
    }
    current
}

/// Câu đệm vô nghĩa: chỉ có chủ thể rỗng ("mọi thứ", "tình hình"…) + sắc thái mơ hồ
/// ("chưa rõ", "khó nói"…), không quote, không từ nào trùng evidence, không tên nhân vật.
/// Nhiều điều kiện AND để không xoá prose hợp lệ.
fn is_meaningless_filler(text: &str, ev: &FrameEvidence) -> bool {
    const SUBJECTS: &[&str] = &[
        "mọi thứ", "mọi người", "mọi việc", "tất cả", "tình hình",
        "không khí", "khung cảnh", "bối cảnh", "cả lớp",
    ];
    const VAGUE: &[&str] = &["chưa rõ", "không rõ", "khó nói", "vẫn chưa", "mơ hồ", "chưa tỏ"];
    let trimmed = text.trim();
    if trimmed.contains('"') || trimmed.contains('“') || trimmed.contains('”') { return false; }
    if trimmed.split_whitespace().count() < 6
        || trimmed.chars().filter(|c| !c.is_whitespace()).count() < 20
    {
        return false;
    }
    let lower = trimmed.to_lowercase();
    if !SUBJECTS.iter().any(|s| lower.contains(s)) || !VAGUE.iter().any(|s| lower.contains(s)) {
        return false;
    }
    // Chỉ tên riêng thật; nhãn chung ("thanh niên") và placeholder ("người trong cảnh")
    // không chặn câu đệm.
    let name_tokens = ev
        .characters
        .iter()
        .map(|c| c.name.as_str())
        .chain(ev.speaker_meta.iter().map(|n| n.name.as_str()))
        .filter(|name| {
            let name = name.trim();
            !name.is_empty()
                && !super::speaker_lock::is_unknown(name)
                && !super::speaker_lock::is_identity_label(name)
        })
        .flat_map(|name| name.split_whitespace())
        .filter(|token| token.chars().count() >= 3);
    if name_tokens.into_iter().any(|token| lower.contains(&token.to_lowercase())) {
        return false;
    }
    let evidence = std::iter::once(ev.visual_event.as_str())
        .chain([ev.location.as_str(), ev.emotion.as_str()])
        .chain(ev.ocr_typed.iter().flat_map(|o| [o.text.as_str(), o.preferred_text()]));
    let evidence_tokens = evidence
        .flat_map(str_tokens)
        .collect::<std::collections::HashSet<String>>();
    let tokens = str_tokens(&lower).collect::<std::collections::HashSet<String>>();
    if tokens.is_empty() || !tokens.is_disjoint(&evidence_tokens) {
        return false;
    }
    // Chỉ thay khi MỌI mệnh đề đều rỗng nghĩa; một mệnh đề cụ thể ("chạy trốn")
    // là đủ để giữ nguyên cả câu.
    trimmed
        .split(|c: char| matches!(c, ',' | ';' | ':' | '.' | '!' | '?' | '…'))
        .filter(|clause| clause.chars().any(char::is_alphanumeric))
        .all(clause_is_generic)
}

/// Mệnh đề chỉ gồm từ nối/địa điểm/chủ thể rỗng/sắc thái mơ hồ → không có dữ kiện.
fn clause_is_generic(clause: &str) -> bool {
    const GENERIC: &[&str] = &[
        "trong", "ngoài", "giữa", "trên", "dưới", "tại", "ở", "lớp", "học", "trường",
        "cảnh", "mọi", "thứ", "người", "việc", "tất", "cả", "vẫn", "chưa", "rõ", "ràng",
        "khó", "nói", "mơ", "hồ", "tình", "hình", "không", "khí", "khung", "bối", "này",
        "đó", "kia", "và", "với", "của", "là", "thì", "rồi", "đang", "đã", "sẽ", "có",
        "một", "nhưng", "nên", "vì", "rất", "quá", "lắm", "cũng", "đều", "như", "vậy",
        "thế", "ra", "vào", "lại", "lên", "xuống", "đi", "đến", "còn", "phía", "bên",
        "trước", "sau", "khi", "lúc", "nào", "gì", "ai", "sao", "thật", "vẻ", "mang",
        "tạo", "cho", "thấy", "cảm", "giác",
    ];
    clause
        .split(|c: char| !c.is_alphanumeric())
        .filter(|word| word.chars().count() >= 2)
        .all(|word| GENERIC.contains(&word.to_lowercase().as_str()))
}

fn str_tokens(text: &str) -> impl Iterator<Item = String> + '_ {
    text.split(|c: char| !c.is_alphanumeric())
        .filter(|word| word.chars().count() >= 4)
        .map(str::to_lowercase)
}

/// Ngoặc kép cong → thẳng để quote_re và mọi bước so khớp OCR dùng chung một dạng.
pub(super) fn fold_curly_quotes(text: &str) -> String {
    text.chars()
        .map(|c| match c {
            '“' | '”' => '"',
            '‘' | '’' => '\'',
            other => other,
        })
        .collect()
}

struct SourceLine {
    kind: String,
    quote: String,
    speaker: Option<String>,
}

/// Tên người nói chỉ dùng khi Speaker Lock đã xác nhận và tên không phải nhãn rác.

/// Các dòng nguồn theo đúng thứ tự ocr_typed: thoại/nội tâm (qua must_include_lines)
/// trộn với narration/system. Bỏ dòng rỗng, thán từ cụt và sound_effect.
fn ordered_source_lines(frame: &FrameEvidence) -> Vec<SourceLine> {
    let mut must = frame.must_include_lines().into_iter().peekable();
    let mut lines = Vec::new();
    for (index, item) in frame.ocr_typed.iter().enumerate() {
        let kind = item.kind.as_str();
        if item.is_must_include() {
            let canonical = fold_curly_quotes(&super::types::canonical_ocr_quote(item.preferred_text()));
            let aligned = must
                .peek()
                .is_some_and(|line| fold_curly_quotes(&line.text) == canonical);
            if !aligned {
                continue;
            }
            let line = must.next().expect("peeked");
            lines.push(SourceLine {
                kind: line.kind.clone(),
                quote: fold_curly_quotes(&line.text),
                speaker: line_speaker(frame, index, &item.speaker_id),
            });
        } else if matches!(kind, "narration" | "system") {
            let quote = fold_curly_quotes(&super::types::canonical_ocr_quote(item.preferred_text()));
            if quote.is_empty() || super::types::is_pure_interjection_or_punctuation(&quote) {
                continue;
            }
            lines.push(SourceLine {
                kind: kind.to_string(),
                quote,
                speaker: None,
            });
        }
    }
    lines
}

/// Tên người nói cho một dòng nguồn. Speaker Lock đã có ý kiến cho index này thì
/// chỉ dùng khi `confirmed`; chưa có ý kiến mới tin speaker_id sạch của Vision.
fn line_speaker(frame: &FrameEvidence, index: usize, speaker_id: &str) -> Option<String> {
    match frame.speaker_meta.iter().find(|note| note.index == index) {
        Some(note) if note.status == "confirmed" => clean_speaker_id(&note.name),
        Some(_) => None,
        None => clean_speaker_id(speaker_id),
    }
}

/// speaker_id chỉ dùng khi là tên sạch: không unknown, không ID thô, không phải
/// cụm mô tả ngoại hình.
fn clean_speaker_id(speaker_id: &str) -> Option<String> {
    let name = speaker_id.trim();
    if name.is_empty()
        || super::speaker_lock::is_unknown(name)
        || super::speaker_lock::looks_like_raw_id(name)
        || super::speaker_lock::is_appearance_name(name)
    {
        return None;
    }
    Some(name.to_string())
}

fn source_line_render(line: &SourceLine) -> String {
    match (line.kind.as_str(), line.speaker.as_deref()) {
        ("dialogue", Some(name)) => format!("{name} nói: \"{}\"", line.quote),
        ("inner_thought", Some(name)) => format!("{name} thầm nghĩ: \"{}\"", line.quote),
        ("inner_thought", None) => format!("Thầm nghĩ: \"{}\"", line.quote),
        _ => format!("\"{}\"", line.quote),
    }
}

/// Chỉ chèn quote nguồn còn thiếu vào đúng vị trí; không xoá prose, không dựng lại frame.
pub(super) fn ensure_source_quotes(text: &str, frame: &FrameEvidence) -> String {
    let lines = ordered_source_lines(frame);
    let mut folded = fold_curly_quotes(text);
    if lines.is_empty() {
        return folded;
    }

    // Vị trí từng span ngoặc kép đã có trong text, kèm ruột đã chuẩn hoá.
    let spans: Vec<(usize, usize, String)> = quote_re()
        .find_iter(&folded)
        .map(|m| {
            (
                m.start(),
                m.end(),
                normalize_for_match(&folded[m.start() + 1..m.end() - 1]),
            )
        })
        .collect();

    // Khớp theo containment + multiplicity: mỗi dòng nguồn tiêu thụ tối đa một span.
    let mut used = vec![false; spans.len()];
    let mut matched: Vec<Option<(usize, usize)>> = Vec::with_capacity(lines.len());
    for line in &lines {
        let norm = normalize_for_match(&line.quote);
        let hit = spans
            .iter()
            .enumerate()
            .position(|(i, (_, _, content))| !used[i] && content.contains(&norm));
        match hit {
            Some(i) => {
                used[i] = true;
                matched.push(Some((spans[i].0, spans[i].1)));
            }
            None => matched.push(None),
        }
    }

    let mut insertions: Vec<(usize, usize, String)> = Vec::new();
    for (i, line) in lines.iter().enumerate() {
        if matched[i].is_some() {
            continue;
        }
        let prev_end = matched[..i].iter().rev().find_map(|m| m.map(|(_, end)| end));
        let next_start = matched[i + 1..].iter().find_map(|m| m.map(|(start, _)| start));
        let pos = prev_end.or(next_start).unwrap_or(folded.len());
        insertions.push((pos, i, source_line_render(line)));
    }
    if insertions.is_empty() {
        return folded;
    }
    // Chèn từ cuối lên để offset không lệch; cùng vị trí thì chèn ngược thứ tự
    // để dòng nguồn trước vẫn nằm trước dòng sau.
    insertions.sort_by(|a, b| b.0.cmp(&a.0).then(b.1.cmp(&a.1)));
    for (pos, _, piece) in insertions {
        let mut ins = piece;
        let before_ws = pos == 0 || folded[..pos].chars().next_back().is_some_and(char::is_whitespace);
        let after_ws = pos >= folded.len() || folded[pos..].chars().next().is_some_and(char::is_whitespace);
        if !before_ws {
            ins.insert(0, ' ');
        }
        if !after_ws {
            ins.push(' ');
        }
        folded.replace_range(pos..pos, &ins);
    }
    folded
}

/// Sai thứ tự/thiếu quote: dựng lại đúng CHUỖI THOẠI theo thứ tự nguồn, nhưng
/// giữ toàn bộ câu kể không chứa quote. Không bỏ lời kể, không đoán thêm hành động.
fn repair_quote_sequence(text: &str, frame: &FrameEvidence) -> String {
    let lines = ordered_source_lines(frame);
    if lines.is_empty() {
        return text.to_string();
    }
    let quotes = lines.iter().map(source_line_render).collect::<Vec<_>>().join(" ");

    let mut prose = String::new();
    let mut last = 0;
    for m in quote_re().find_iter(text) {
        prose.push_str(&text[last..m.start()]);
        prose.push(' ');
        last = m.end();
    }
    prose.push_str(&text[last..]);
    let prose = strip_orphan_speaker_labels(&prose);
    let prose = collapse_whitespace(prose.trim());
    if prose.is_empty() {
        quotes
    } else {
        format!("{prose} {quotes}")
    }
}

/// Bỏ nhãn dẫn còn trơ lại sau khi tách quote khỏi câu ("Lan nói:" không còn quote).
fn strip_orphan_speaker_labels(prose: &str) -> String {
    static ORPHAN_RE: OnceLock<Regex> = OnceLock::new();
    let re = ORPHAN_RE.get_or_init(|| {
        Regex::new(
            r"(?i)\b[^.!?…:]{0,40}\b(?:nói|hỏi|đáp|lên tiếng|thầm nghĩ|thầm nhủ|hô|quát|gọi|đáp lời)\s*:\s*",
        )
        .unwrap()
    });
    re.replace_all(prose, " ").into_owned()
}

/// Sanitizer deterministic nhiều lớp cho một script.
pub fn sanitize(text: &str) -> String {
    sanitize_preserving_quotes_with_sfx(text, &[], &[])
}

pub fn sanitize_with_evidence(text: &str, frame: &FrameEvidence) -> String {
    let source_quotes = frame.must_include_lines().into_iter().map(|line|line.text).collect::<Vec<_>>();
    let sfx_quotes: Vec<String> = frame.ocr_typed.iter()
        .filter(|o| o.kind == "sound_effect")
        .map(|o| o.preferred_text().to_string())
        .collect();
    sanitize_preserving_quotes_with_sfx(text, &source_quotes, &sfx_quotes)
}

fn sanitize_preserving_quotes_with_sfx(text: &str, source_quotes: &[String], sfx_quotes: &[String]) -> String {
    if text.is_empty() {
        return String::new();
    }

    let mut result = text.to_string();
    // Mask OCR trước các phép xóa meta/ID và chuẩn hóa whitespace. Nếu chính
    // OCR chứa những chuỗi đó thì sanitizer cũng không được sửa nội dung nguồn.
    let mut allowed = HashMap::<String, usize>::new();
    for source in source_quotes {
        *allowed.entry(super::types::normalize_ellipsis(source)).or_default() += 1;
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
        let key = super::types::normalize_ellipsis(&canonical);
        if let Some(remaining) = allowed.get_mut(key.as_str()) {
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
    result = result.replace("unknown_speaker", "").replace("unknown_character", "").replace("unknown speaker", "");
    result = tech_id_re().replace_all(&result, "").into_owned();
    result = uuid_re().replace_all(&result, "").into_owned();

    // Lớp 5: đại từ trung tính & dọn lỗi lắp bắp từ thế từ
    result = result.replace("Người này", "người đó");
    result = result.replace("người người đó", "người đó").replace("Người người đó", "Người đó");
    result = result.replace("hỏa hoả", "hỏa diễm");
    result = normalize_character_labels(&result);

    // Lớp 6: Xóa bỏ các ngoặc kép vô nghĩa (chỉ chứa !!, ?!, ..., thán từ âm thanh cụt, SFX)
    result = strip_garbage_quotes(&result, source_quotes, sfx_quotes);

    // Lớp 7: dấu câu treo sau khi bỏ quote ("cuồng: .") và quote dính nhau.
    result = cleanup_dangling_punctuation(&result);

    // Preserve the story's own kinship terms and quote punctuation verbatim.

    // Lớp 8: gọn whitespace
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

/// Dọn dấu câu mồ côi và ngoặc kép rỗng/dính sau khi bỏ quote.
/// Không chạm ruột quote OCR (đã được thay bằng placeholder trước lớp này).
fn cleanup_dangling_punctuation(text: &str) -> String {
    static EMPTY_QUOTE: OnceLock<Regex> = OnceLock::new();
    static ADJACENT: OnceLock<Regex> = OnceLock::new();
    static TRAILING_COLON: OnceLock<Regex> = OnceLock::new();
    static DANGLING: OnceLock<Regex> = OnceLock::new();
    static SPACE_BEFORE: OnceLock<Regex> = OnceLock::new();
    static SPACED_DOTS: OnceLock<Regex> = OnceLock::new();

    // Quote rỗng đứng riêng (giữa khoảng trắng) → bỏ hẳn.
    let out = EMPTY_QUOTE
        .get_or_init(|| Regex::new(r#"(^|[\s(])["“]\s*["”]([\s.,!?…]|$)"#).unwrap())
        .replace_all(text, "$1$2")
        .into_owned();
    // Hai quote dính nhau (bong bóng bị cắt) → tách bằng khoảng trắng.
    let out = ADJACENT
        .get_or_init(|| Regex::new(r#"["“]\s*["”]"#).unwrap())
        .replace_all(&out, "\" \"")
        .into_owned();
    // Colon cuối câu → chấm, trước khi bị coi là dấu treo.
    let out = TRAILING_COLON
        .get_or_init(|| Regex::new(r":\s*$").unwrap())
        .replace_all(&out, ".")
        .into_owned();
    // ": .", ", .", "— …" → bỏ dấu nối thừa.
    let out = DANGLING
        .get_or_init(|| Regex::new(r"([:;,–—-])\s*([.!?…]|$)").unwrap())
        .replace_all(&out, "$2")
        .into_owned();
    let out = SPACE_BEFORE
        .get_or_init(|| Regex::new(r"\s+([.,!?…])").unwrap())
        .replace_all(&out, "$1")
        .into_owned();
    SPACED_DOTS
        .get_or_init(|| Regex::new(r"\.\s+\.").unwrap())
        .replace_all(&out, ".")
        .into_owned()
}

fn strip_garbage_quotes(text: &str, source_quotes: &[String], sfx_quotes: &[String]) -> String {
    static RE_QUOTES: OnceLock<Regex> = OnceLock::new();
    let re = RE_QUOTES.get_or_init(|| Regex::new(r#"([:;,–—-])?\s*"([^"]*)""#).unwrap());
    re.replace_all(text, |caps: &regex::Captures| {
        let punct = caps.get(1).map(|m| m.as_str()).unwrap_or("");
        let inside = caps.get(2).map(|m| m.as_str()).unwrap_or("");
        let inside_norm = super::types::normalize_ellipsis(inside.trim());
        let is_source = source_quotes.iter().any(|q| super::types::normalize_ellipsis(q.trim()) == inside_norm);
        if !is_source {
            let is_interjection = super::types::is_pure_interjection_or_punctuation(inside);
            let inside_alpha: String = inside.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect();
            let inside_alpha = inside_alpha.trim().to_lowercase();
            let is_sfx = !inside_alpha.is_empty() && sfx_quotes.iter().any(|s| {
                let s_norm = super::types::normalize_ellipsis(s.trim());
                if s_norm.eq_ignore_ascii_case(&inside_norm) {
                    return true;
                }
                let s_alpha: String = s.chars().filter(|c| c.is_alphanumeric() || c.is_whitespace()).collect();
                let s_alpha = s_alpha.trim().to_lowercase();
                !s_alpha.is_empty() && (s_alpha == inside_alpha || inside_alpha.split_whitespace().all(|w| s_alpha.split_whitespace().any(|sw| sw == w)))
            });

            if is_interjection || is_sfx {
                return if punct == ":" { ". ".to_string() } else if !punct.is_empty() { format!("{punct} ") } else { " ".to_string() };
            }
        }
        caps.get(0).map(|m| m.as_str()).unwrap_or("").to_string()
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
    let norm_source = normalize_for_match(source);
    quote_re().find_iter(script)
        .filter(|q| normalize_for_match(&script[q.start() + 1..q.end() - 1]) == norm_source)
        .count()
}

/// Check an ordered multiset, including repeated OCR from different speakers.
/// The repair itself uses an evidence-based fallback to avoid shifting a quote
/// under the wrong speaker label in the Writer's surrounding prose.
fn ocr_sequence_matches(script: &str, required: &[String]) -> bool {
    if required.is_empty() { return true; }
    let required_norm: Vec<String> = required.iter().map(|item| normalize_for_match(item)).collect();
    let mut quotas = HashMap::<&str, usize>::new();
    for item in &required_norm { *quotas.entry(item.as_str()).or_default() += 1; }
    let mut observed = Vec::new();
    for quoted in quote_re().find_iter(script) {
        let inside = normalize_for_match(&script[quoted.start() + 1..quoted.end() - 1]);
        if let Some(count) = quotas.get_mut(inside.as_str()) {
            if *count > 0 {
                *count -= 1;
                observed.push(inside);
            }
        }
    }
    observed.iter().map(String::as_str).eq(required_norm.iter().map(String::as_str))
}

/// Reject scripts whose mandatory OCR occurs in the wrong order or count.
pub(super) fn validate_ocr_sequence(script: &str, frame: &FrameEvidence) -> bool {
    ocr_sequence_matches(
        script,
        &frame.must_include_lines().into_iter().map(|line| line.text).collect::<Vec<_>>(),
    )
}

const THOUGHT_CUES: &[&str] = &["thầm nghĩ", "nghĩ thầm", "trong lòng", "tự nhủ", "tự hỏi", "nghĩ:"];

/// Quote là dialogue nhưng Writer ghi cue nội tâm ngay trước → đổi cue thành "nói".
fn strip_thought_cues_from_dialogue(text: &str, frame: &FrameEvidence) -> (String, usize) {
    const CUES: &[&str] = &["thầm than", "thầm nghĩ", "nghĩ thầm", "trong lòng", "tự nhủ", "tự hỏi"];
    let mut edits = Vec::<(usize, usize)>::new();
    for line in frame.must_include_lines().iter().filter(|line| line.kind == "dialogue") {
        let needle = format!("\"{}\"", super::types::normalize_ellipsis(&line.text));
        let Some(pos) = text.find(&needle) else { continue };
        let start = super::speaker_lock::char_start_before(text, pos, 60);
        let window = text[start..pos].trim_end();
        for cue in CUES {
            if window.to_lowercase().ends_with(&format!("{cue}:")) {
                let cue_pos = start + window.len() - cue.len() - 1;
                edits.push((cue_pos, cue_pos + cue.len()));
                break;
            }
        }
    }
    if edits.is_empty() {
        return (text.to_string(), 0);
    }
    let mut out = text.to_string();
    for (start, end) in edits.iter().rev() {
        out.replace_range(*start..*end, "nói");
    }
    (out, edits.len())
}

/// inner_thought đứng trơn sẽ bị TTS đọc như thoại: chèn cue suy nghĩ trước quote.
pub(super) fn ensure_thought_cues(text: &str, frame: &FrameEvidence) -> (String, usize) {
    let mut out = super::types::normalize_ellipsis(text);
    let mut added = 0usize;
    let mut search_from = 0usize;
    for line in frame.must_include_lines().iter().filter(|line| line.kind == "inner_thought") {
        let needle = format!("\"{}\"", super::types::normalize_ellipsis(&line.text));
        let Some(relative) = out[search_from..].find(&needle) else { continue };
        let pos = search_from + relative;
        let window = out[super::speaker_lock::char_start_before(&out, pos, 60)..pos].to_lowercase();
        if THOUGHT_CUES.iter().any(|cue| window.contains(cue)) {
            search_from = pos + needle.len();
            continue;
        }
        let speaker = line.speaker.trim();
        let label = if super::speaker_lock::is_unknown(speaker)
            || super::speaker_lock::looks_like_raw_id(speaker)
            || (super::speaker_lock::is_identity_label(speaker) && !super::speaker_lock::is_generic_handle(speaker))
        {
            "Trong lòng".to_string()
        } else {
            let mut chars = speaker.chars();
            match chars.next() {
                Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
                None => "Trong lòng".to_string(),
            }
        };
        let space = out[..pos].chars().next_back().is_some_and(|c| !c.is_whitespace());
        let cue = format!("{}{label} thầm nghĩ: ", if space { " " } else { "" });
        out.insert_str(pos, &cue);
        added += 1;
        search_from = pos + cue.len() + needle.len();
    }
    (out, added)
}

const SYSTEM_NOTICE_MARKERS: &[&str] = &["nhiệm vụ", "mục tiêu", "hệ thống", "thông báo", "phần thưởng", "quán quân"];

/// Text system chứa thông báo nhiệm vụ/hệ thống mà lời kể chưa phủ ≥60% token.
fn uncovered_system_notice(text: &str, frame: &FrameEvidence) -> Option<String> {
    for item in frame.ocr_typed.iter().filter(|item| item.kind == "system") {
        let source = item.preferred_text().trim();
        let lower = source.to_lowercase();
        if source.is_empty() || !SYSTEM_NOTICE_MARKERS.iter().any(|marker| lower.contains(marker)) {
            continue;
        }
        if notice_covered(text, source) { continue; }
        return Some(format!("Hệ thống thông báo: \"{}\"", super::types::canonical_ocr_quote(source)));
    }
    None
}

const NAMEPLATE_TITLES: &[&str] = &[
    "phong chủ", "chưởng môn", "tông chủ", "điện chủ", "thành chủ", "gia chủ",
    "minh chủ", "trưởng lão", "thánh địa", "thánh chủ",
];

/// Dòng OCR dạng "Tên - Chức danh/Môn phái" bị Writer bỏ: trả lại nguyên văn.
fn uncovered_nameplate(text: &str, frame: &FrameEvidence) -> Option<String> {
    for item in frame.ocr_typed.iter().filter(|item| {
        matches!(item.kind.as_str(), "narration" | "system")
    }) {
        let source = item.preferred_text().trim();
        let lower = source.to_lowercase();
        if !lower.contains(" - ") || !NAMEPLATE_TITLES.iter().any(|title| lower.contains(title)) {
            continue;
        }
        if notice_covered(text, source) {
            continue;
        }
        return Some(source.to_string());
    }
    None
}

fn notice_covered(text: &str, source: &str) -> bool {
    let quote = super::types::canonical_ocr_quote(source);
    if !quote.is_empty() && text.contains(&quote) {
        return true;
    }
    let tokens: Vec<String> = normalize_for_match(source)
        .split_whitespace()
        .filter(|word| word.chars().count() >= 2)
        .map(str::to_string)
        .collect();
    if tokens.is_empty() { return true; }
    let hay = normalize_for_match(text);
    let matched = tokens.iter().filter(|token| hay.contains(token.as_str())).count();
    (matched as f32 / tokens.len() as f32) >= 0.6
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

/// "Một người hô lớn:" trước quote có speaker đã xác định → thay bằng tên.
fn restore_speaker_labels_from_meta(text: &str, frame: &FrameEvidence) -> (String, usize) {
    static GENERIC_SUBJECT: OnceLock<Regex> = OnceLock::new();
    let re = GENERIC_SUBJECT.get_or_init(|| {
        Regex::new(r"(?i)(một người|một kẻ|có người|ai đó|một tu sĩ|đám người|đám tu sĩ|các tu sĩ)(\s+(?:[^,.!?:]{0,24}?\s+)?(?:nói|hô\s+lớn|hô|quát\s+lớn|quát|hỏi|đáp|gọi|hét|thét|lớn\s+tiếng|thốt)\s*:)\s*$")
            .unwrap()
    });
    let mut edits = Vec::<(usize, usize, String)>::new();
    let mut search_from = 0usize;
    for line in frame.must_include_lines() {
        let speaker = line.speaker.trim();
        if super::speaker_lock::is_unknown(speaker)
            || super::speaker_lock::looks_like_raw_id(speaker)
            || super::speaker_lock::is_identity_label(speaker)
            || super::speaker_lock::is_generic_handle(speaker)
        {
            continue;
        }
        let needle = format!("\"{}\"", super::types::normalize_ellipsis(&line.text));
        let Some(relative) = text[search_from..].find(&needle) else { continue };
        let pos = search_from + relative;
        let window_start = super::speaker_lock::char_start_before(text, pos, 80);
        let window = &text[window_start..pos];
        if let Some(caps) = re.captures(window) {
            if let Some(subject) = caps.get(1) {
                let start = window_start + subject.start();
                let end = window_start + subject.end();
                let at_start = text[..start]
                    .chars()
                    .next_back()
                    .map_or(true, |c| matches!(c, '.' | '!' | '?' | '\n' | ':' | ';'));
                let mut chars = speaker.chars();
                let replacement = match chars.next() {
                    Some(first) if at_start => first.to_uppercase().collect::<String>() + chars.as_str(),
                    _ => speaker.to_string(),
                };
                edits.push((start, end, replacement));
                search_from = pos + needle.len();
                continue;
            }
        }

        for other in &frame.characters {
            if other.confidence < 0.85
                || other.name == speaker
                || other.name.chars().count() < 3
                || super::speaker_lock::is_generic_handle(&other.name)
            {
                continue;
            }
            let pattern = format!(
                r"(?i)({})(\s+(?:[^,.!?:]{{0,24}}?\s+)?(?:nói|hô\s+lớn|hô|quát\s+lớn|quát|hỏi|đáp|gọi|hét|thét|lớn\s+tiếng|lên\s+tiếng|thầm\s+nghĩ|nghĩ\s+thầm|tự\s+nhủ|thốt|tuyên\s+bố)\s*:)\s*$",
                regex::escape(&other.name)
            );
            if let Ok(other_re) = Regex::new(&pattern) {
                if let Some(caps) = other_re.captures(window) {
                    if let Some(subject) = caps.get(1) {
                        let start = window_start + subject.start();
                        let end = window_start + subject.end();
                        let at_start = text[..start]
                            .chars()
                            .next_back()
                            .map_or(true, |c| matches!(c, '.' | '!' | '?' | '\n' | ':' | ';'));
                        let mut chars = speaker.chars();
                        let replacement = match chars.next() {
                            Some(first) if at_start => first.to_uppercase().collect::<String>() + chars.as_str(),
                            _ => speaker.to_string(),
                        };
                        edits.push((start, end, replacement));
                        break;
                    }
                }
            }
        }
        search_from = pos + needle.len();
    }
    if edits.is_empty() {
        return (text.to_string(), 0);
    }
    let mut out = text.to_string();
    for (start, end, replacement) in edits.iter().rev() {
        out.replace_range(*start..*end, replacement);
    }
    (out, edits.len())
}

/// Mỗi dòng OCR chỉ được xuất hiện đúng số lần nó có trong nguồn; quote lặp thừa bị bỏ.
fn cap_duplicate_quotes(text: &str, source_quotes: &[String]) -> (String, usize) {
    if source_quotes.is_empty() {
        return (text.to_string(), 0);
    }
    let mut quotas = HashMap::<String, usize>::new();
    for quote in source_quotes {
        *quotas.entry(super::types::normalize_ellipsis(quote)).or_default() += 1;
    }
    let mut out = String::with_capacity(text.len());
    let mut cursor = 0usize;
    let mut removed = 0usize;
    for quoted in quote_re().find_iter(text) {
        let inside = super::types::normalize_ellipsis(&text[quoted.start() + 1..quoted.end() - 1]);
        out.push_str(&text[cursor..quoted.start()]);
        match quotas.get_mut(&inside) {
            Some(remaining) if *remaining > 0 => {
                *remaining -= 1;
                out.push_str(quoted.as_str());
            }
            Some(_) => removed += 1,
            None => out.push_str(quoted.as_str()),
        }
        cursor = quoted.end();
    }
    out.push_str(&text[cursor..]);
    (out, removed)
}

/// Nhãn + speech verb ngay trước một quote, chuẩn hoá để so sánh:
/// (nhãn chuẩn hoá, byte bắt đầu, byte kết thúc trong `text`).
fn speaker_tail(text: &str) -> Option<(String, usize, usize)> {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| {
        Regex::new(r"(?i)(\p{L}[\p{L}\s]{0,40}?)\s+(nói|hỏi|đáp|quát|hét|thì\s+thầm|cất\s+lời|thầm\s+nghĩ)\s*:\s*$")
            .unwrap()
    });
    let trimmed = text.trim_end();
    let span = re.find(trimmed)?;
    let caps = re.captures(trimmed)?;
    Some((
        format!(
            "{} {}",
            caps.get(1)?.as_str().split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase(),
            caps.get(2)?.as_str().split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase()
        ),
        span.start(),
        span.end(),
    ))
}

/// Hai quote liền nhau của cùng một người: model lặp "Tên nói:" ở mảnh sau.
/// Chỉ xoá đúng span nhãn lặp, giữ lời kể nằm giữa hai quote.
fn dedupe_repeated_speaker_labels(text: &str) -> (String, usize) {
    let quotes: Vec<(usize, usize)> = quote_re()
        .find_iter(text)
        .map(|m| (m.start(), m.end()))
        .collect();
    if quotes.len() < 2 {
        return (text.to_string(), 0);
    }
    let mut removals = Vec::new();
    for pair in quotes.windows(2) {
        let between = &text[pair[0].1..pair[1].0];
        if between.trim().is_empty() {
            continue;
        }
        let Some((next, next_start, next_end)) = speaker_tail(between) else { continue };
        let Some((previous, _, _)) = speaker_tail(&text[..pair[0].0]) else { continue };
        // Bỏ nhãn lặp khi:
        // 1. Quote trước bị cắt giữa câu (kết thúc bằng dấu nối/ba chấm).
        // 2. Hoặc nhãn đứng sát giữa 2 quote của cùng 1 người mà không có lời kể chen giữa
        //    (vd: "Tên nói: \"...\" Tên nói: \"...\"" -> bỏ nhãn thứ hai).
        let is_pure_repeated_label = between[..next_start].trim().is_empty() && between[next_end..].trim().is_empty();
        let split = text[pair[0].0..pair[0].1]
            .trim()
            .trim_start_matches('"')
            .trim_end_matches('"')
            .trim_end()
            .chars()
            .next_back()
            .is_some_and(|c| matches!(c, ',' | ';' | ':' | '—' | '-' | '…'));
        if next == previous && (split || is_pure_repeated_label) {
            removals.push((pair[0].1 + next_start, pair[0].1 + next_end));
        }
    }
    if removals.is_empty() {
        return (text.to_string(), 0);
    }
    let mut out = String::with_capacity(text.len());
    let mut cursor = 0usize;
    for (start, end) in &removals {
        out.push_str(&text[cursor..*start]);
        // Chỉ chèn khoảng trắng khi hai bên dính nhau (nhãn nằm sát 2 quote).
        if !out.ends_with(char::is_whitespace) && !text[*end..].starts_with(char::is_whitespace) {
            out.push(' ');
        }
        cursor = *end;
    }
    out.push_str(&text[cursor..]);
    (collapse_whitespace(&out), removals.len())
}

/// Writer đã thực sự đưa phần nối tiếp vào frame trước chưa? Nếu chưa, gate phải
/// khôi phục quote này để không mất chữ của tác giả.
pub(super) fn continuation_merged(prev_script: &str, continuation: &str) -> bool {
    // Gate đã chuẩn hoá dấu ba chấm ở frame trước; so cùng dạng để không chèn lặp.
    let prev = super::types::normalize_ellipsis(prev_script);
    let cont = super::types::normalize_ellipsis(continuation);
    let head = cont.split_whitespace().take(4).collect::<Vec<_>>().join(" ");
    !head.is_empty() && prev.to_lowercase().contains(&head.to_lowercase())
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
    let required = frame.must_include_lines().into_iter().map(|m| normalize_for_match(&m.text)).collect::<Vec<_>>();
    let mut quotas = HashMap::<&str, usize>::new();
    for item in &required { *quotas.entry(item.as_str()).or_default() += 1; }
    let mut out = String::new();
    let mut cursor = 0;
    for quoted in quote_re().find_iter(script) {
        out.push_str(&script[cursor..quoted.start()]);
        let inside = normalize_for_match(&script[quoted.start() + 1..quoted.end() - 1]);
        if let Some(count) = quotas.get_mut(inside.as_str()) {
            if *count > 0 { *count -= 1; } else { out.push_str(quoted.as_str()); }
        } else { out.push_str(quoted.as_str()); }
        cursor = quoted.end();
    }
    out.push_str(&script[cursor..]);
    out
}

/// Trần ký tự cho một khung TTS (không tính khoảng trắng). OCR bắt buộc được ưu tiên.
pub const MAX_TTS_CHARS: usize = 450;

fn non_ws_chars(text: &str) -> usize {
    text.chars().filter(|c| !c.is_whitespace()).count()
}

/// `reserved`: số ký tự (không khoảng trắng) sẽ nối thêm SAU khi cắt
/// (thông báo/danh xưng khôi phục), để tổng không vượt MAX_TTS_CHARS.
fn enforce_tts_length(text: &str, source_quotes: &[String], reserved: usize) -> (String, Option<String>) {
    let limit = MAX_TTS_CHARS.saturating_sub(reserved);
    let total = non_ws_chars(text);
    if total <= limit {
        return (text.to_string(), None);
    }
    let mandatory: usize = source_quotes.iter().map(|q| non_ws_chars(q) + 2).sum();
    if mandatory >= limit {
        return (
            limit_prose_preserving_ocr(text, source_quotes, 0),
            Some(format!(
                "OCR bắt buộc {mandatory} ký tự vượt trần TTS {limit}, giữ nguyên nguyên văn"
            )),
        );
    }
    let capped = limit_prose_preserving_ocr(text, source_quotes, limit - mandatory);
    (
        capped,
        Some(format!(
            "lời kể {total} ký tự vượt trần TTS {MAX_TTS_CHARS}, cắt ở ranh giới câu"
        )),
    )
}

/// Limit only generated prose, retaining all mandatory quotes and their multiplicity.
/// Text is budgeted by non-whitespace characters, matching the gate counter.
fn limit_prose_preserving_ocr(script: &str, source_quotes: &[String], limit: usize) -> String {
    let mut allowed = HashMap::<String, usize>::new();
    for quote in source_quotes {
        *allowed.entry(normalize_for_match(quote)).or_default() += 1;
    }
    let mut remaining = limit;
    let mut out = String::new();
    let mut cursor = 0;
    for quoted in quote_re().find_iter(script) {
        append_budgeted_prose(&mut out, &script[cursor..quoted.start()], &mut remaining);
        let inside = normalize_for_match(&script[quoted.start() + 1..quoted.end() - 1]);
        if let Some(count) = allowed.get_mut(&inside) {
            if *count > 0 {
                *count -= 1;
                out.push_str(quoted.as_str());
            } else if non_ws_chars(quoted.as_str()) <= remaining {
                out.push_str(quoted.as_str());
                remaining -= non_ws_chars(quoted.as_str());
            }
        } else if non_ws_chars(quoted.as_str()) <= remaining {
            out.push_str(quoted.as_str());
            remaining -= non_ws_chars(quoted.as_str());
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
        // Dấu "…" cũng tính vào ngân sách: bỏ thêm một từ để không vượt trần.
        if let Some(start) = copied.rfind(char::is_whitespace) {
            copied.truncate(start);
        }
        // Cụt giữa mệnh đề: đánh dấu lửng thay vì để TTS đọc cụt không dấu.
        copied.push('…');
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
    ", kèm hiệu ứng âm thanh",
    ", với hiệu ứng âm thanh",
];

fn capitalize_first(s: &str) -> Option<String> {
    let mut chars = s.chars();
    let first = chars.next()?.to_uppercase().collect::<String>();
    Some(format!("{first}{}", chars.as_str()))
}

fn tech_id_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)\b(?:character_\d+|char_\d{2,3}|person_[A-Z]|unknown_speaker|unknown_character|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b").unwrap())
}

pub(crate) fn quote_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#""[^"]*""#).unwrap())
}

fn narration_chars_excluding_ocr(script: &str, source_quotes: &[String]) -> usize {
    let mut allowed = HashMap::<String, usize>::new();
    for quote in source_quotes {
        *allowed.entry(super::types::normalize_ellipsis(quote)).or_default() += 1;
    }
    let mut narration = String::with_capacity(script.len());
    let mut cursor = 0;
    for quoted in quote_re().find_iter(script) {
        narration.push_str(&script[cursor..quoted.start()]);
        let contents = super::types::normalize_ellipsis(&script[quoted.start() + 1..quoted.end() - 1]);
        if let Some(remaining) = allowed.get_mut(&contents) {
            if *remaining > 0 {
                *remaining -= 1;
            } else {
                narration.push_str(&contents);
            }
        } else {
            narration.push_str(&contents);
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

/// Câu kết bằng ngoặc kép mà bên trong không có dấu kết câu → thêm chấm sau quote.
pub(super) fn ensure_terminal_punctuation(text: &str) -> String {
    let trimmed = text.trim_end();
    let Some(last) = trimmed.chars().next_back() else { return text.to_string() };
    let closed = matches!(last, '"' | '”');
    let inner_last = if closed {
        trimmed[..trimmed.len() - last.len_utf8()].trim_end().chars().next_back()
    } else {
        Some(last)
    };
    if closed && !matches!(inner_last, Some('.' | '!' | '?' | '…')) {
        return format!("{trimmed}.");
    }
    if matches!(inner_last, Some('.' | '!' | '?' | '…' | ',' | ';' | ':')) || closed {
        return text.to_string();
    }
    format!("{trimmed}.")
}

/// Quote kết bằng `,`/`;`/`:` → TTS ngắt hơi giữa câu (thoại cụt từ bong bóng tràn trang).
fn incomplete_quotes(text: &str) -> Vec<String> {
    static RE_QUOTES: OnceLock<Regex> = OnceLock::new();
    let re = RE_QUOTES.get_or_init(|| Regex::new(r#""([^"]*)""#).unwrap());
    re.captures_iter(text)
        .filter_map(|caps| {
            let inside = caps.get(1)?.as_str().trim().to_string();
            match inside.chars().last() {
                Some(',' | ';' | ':' | '—' | '-') => Some(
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
    fn appearance_is_removed_from_character_labels() {
        let (out, changed) = strip_appearance_labels(
            "Thanh niên tóc đen bước tới. Cô gái tóc đỏ quay lại. Ông lão râu quai nón ho khẽ.",
        );
        assert_eq!(changed, 3);
        assert_eq!(out, "Thanh niên bước tới. Cô gái quay lại. Ông lão ho khẽ.");
    }

    #[test]
    fn vision_style_appearance_names_are_removed() {
        let (out, changed) = strip_appearance_labels(
            "Người đội khăn xanh đứng dậy. Thiếu niên tóc nhọn gật đầu. Người áo xám lùi lại. Kẻ đó khăn xanh cười.",
        );
        assert_eq!(changed, 4);
        assert_eq!(out, "Người đứng dậy. Thiếu niên gật đầu. Người lùi lại. Kẻ đó cười.");
    }

    #[test]
    fn beard_and_non_clothing_quan_are_handled() {
        let (out, changed) = strip_appearance_labels(
            "Thanh niên râu cằm đổ mồ hôi. Một quần thể kiến trúc hiện ra. Kẻ đó râu dê cười. Cô gái buộc khăn xanh đứng dậy.",
        );
        assert_eq!(changed, 3);
        assert_eq!(
            out,
            "Thanh niên đổ mồ hôi. Một quần thể kiến trúc hiện ra. Kẻ đó cười. Cô gái đứng dậy."
        );
    }

    #[test]
    fn bare_appearance_subject_becomes_neutral() {
        let (out, changed) = strip_appearance_labels("Áo xanh bước tới. Tóc bạc quay đầu.");
        assert_eq!(changed, 2);
        assert_eq!(out, "Người đó bước tới. Người đó quay đầu.");
    }

    #[test]
    fn possessive_appearance_phrase_is_not_rewritten() {
        for input in [
            "Mái tóc đen của cô xõa xuống.",
            "Áo xanh của hắn ướt đẫm.",
        ] {
            let (out, changed) = strip_appearance_labels(input);
            assert_eq!(out, input);
            assert_eq!(changed, 0);
        }
    }

    #[test]
    fn single_quoted_dialogue_keeps_appearance_words() {
        let (out, _) = strip_appearance_labels("Cô gái tóc đỏ nói: 'Đừng gọi ta là cô gái tóc đỏ.'");
        assert!(out.contains("'Đừng gọi ta là cô gái tóc đỏ.'"), "{out}");
        assert!(out.starts_with("Cô gái nói:"), "{out}");
    }

    #[test]
    fn clothing_phrase_is_not_a_character_label() {
        let (out, changed) = strip_appearance_labels(
            "Vụ nổ hất văng người mặc trang phục xám đen về phía sau.",
        );
        assert_eq!(changed, 1);
        assert_eq!(out, "Vụ nổ hất văng người về phía sau.");
    }

    #[test]
    fn clothing_phrase_with_relational_tail_is_kept() {
        for input in [
            "Hắn nhìn người mặc trang phục của tông môn bước vào.",
            "Cô gái mặc trang phục màu xám của hắn đứng đó.",
            "Lão giả mặc y phục vải thô tiến lại.",
            "Người mặc trang phục da thú đứng đó.",
        ] {
            let (out, changed) = strip_appearance_labels(input);
            assert_eq!(out, input);
            assert_eq!(changed, 0);
        }
    }

    #[test]
    fn closing_quote_without_end_punctuation_gets_a_stop() {
        assert_eq!(
            ensure_terminal_punctuation("Quân Chưởng môn nói: \"Nghe nói giải thưởng khá hậu hĩnh\""),
            "Quân Chưởng môn nói: \"Nghe nói giải thưởng khá hậu hĩnh\"."
        );
        let complete = "Quân Chưởng môn nói: \"Xong!\"";
        assert_eq!(ensure_terminal_punctuation(complete), complete);
    }

    #[test]
    fn appearance_inside_dialogue_is_preserved() {
        let (out, changed) = strip_appearance_labels(
            "Cô gái tóc đỏ nói: \"Đừng gọi ta là cô gái tóc đỏ.\"",
        );
        assert_eq!(changed, 1);
        assert!(out.contains("\"Đừng gọi ta là cô gái tóc đỏ.\""), "{out}");
    }

    #[test]
    fn plain_role_labels_are_untouched() {
        let (out, changed) = strip_appearance_labels("Thanh niên nhìn ông lão rồi rời đi.");
        assert_eq!(changed, 0);
        assert_eq!(out, "Thanh niên nhìn ông lão rồi rời đi.");
    }

    #[test]
    fn generic_label_without_handle_stays_neutral() {
        let frame = FrameEvidence::default();
        let (out, changed) = soften_generic_labels("Ba gã mặc áo choàng xanh.", &frame);
        assert_eq!(changed, 0);
        assert_eq!(out, "Ba gã mặc áo choàng xanh.");
        assert!(!out.contains("hắn ta"), "{out}");
    }

    #[test]
    fn enumeration_is_stripped() {
        let input = "Ba tu sĩ gồm một kẻ đó lực lưỡng, một cô gái mặc áo hồng và một ông lão râu xám giận dữ gào thét kết tội.";
        let (stripped, _) = strip_appearance_labels(input);
        let (out, _) = strip_descriptive_appearance(&stripped);
        assert!(!out.contains("áo hồng"), "{out}");
        assert!(!out.contains("râu xám"), "{out}");
        assert!(!out.contains("lực lưỡng"), "{out}");
        assert!(out.contains("cô gái"), "{out}");
        assert!(out.contains("ông lão"), "{out}");
        assert!(out.contains("kẻ đó"), "{out}");
    }

    #[test]
    fn bench_eye_and_robe_appearance_is_removed() {
        let (f4_labels, _) = strip_appearance_labels(
            "Sở Hưu ngoảnh mặt nhìn nghiêng với đôi mắt đỏ u uất, phía trên vang lên tiếng gọi.",
        );
        let (f4, _) = strip_descriptive_appearance(&f4_labels);
        assert!(!f4.contains("đôi mắt"), "{f4}");
        assert!(!f4.contains("u uất"), "{f4}");
        assert!(f4.starts_with("Sở Hưu ngoảnh mặt nhìn nghiêng"), "{f4}");

        let (f6_labels, _) = strip_appearance_labels(
            "Tề Mộng Điệp đứng thẳng, y phục trắng tung bay nhẹ, lãnh đạm hỏi.",
        );
        let (f6, _) = strip_descriptive_appearance(&f6_labels);
        assert!(!f6.contains("y phục"), "{f6}");
        assert!(!f6.contains("trắng"), "{f6}");
        assert_eq!(f6, "Tề Mộng Điệp đứng thẳng, lãnh đạm hỏi.");
    }

    #[test]
    fn duplicate_ocr_quote_is_removed_but_legit_repeat_kept() {
        let frame = ocr_frame(&[("ngươi hôm nay luân lạc,", "dialogue", "Tề Mộng Điệp")]);
        let script = "Tề Mộng Điệp nói: \"ngươi hôm nay luân lạc,\" \"ngươi hôm nay luân lạc,\"";
        let (out, warnings) = apply_gate(&HashMap::from([(7, script.into())]), &[frame], "", 300);
        assert_eq!(ocr_quote_count(&out[&7], "ngươi hôm nay luân lạc,"), 1, "{}", out[&7]);
        assert!(warnings.iter().any(|w| w.contains("quote OCR lặp")), "{warnings:?}");

        let twice = ocr_frame(&[
            ("Đi thôi!", "dialogue", "Lan"),
            ("Đi thôi!", "dialogue", "Mai"),
        ]);
        let (out, _) = apply_gate(
            &HashMap::from([(7, "Lan nói: \"Đi thôi!\" Mai nói: \"Đi thôi!\"".into())]),
            &[twice],
            "",
            300,
        );
        assert_eq!(ocr_quote_count(&out[&7], "Đi thôi!"), 2, "{}", out[&7]);
    }

    #[test]
    fn nameplate_is_restored_when_writer_omits_it() {
        let frame = FrameEvidence {
            frame_index: 6,
            ocr_typed: vec![
                super::super::types::OcrItem {
                    text: "Tề Mộng Điệp - Phong chủ Vân Hà Phong Thái Tố Thánh Địa".into(),
                    translated_vi: "Tề Mộng Điệp - Phong chủ Vân Hà Phong Thái Tố Thánh Địa".into(),
                    kind: "narration".into(), speaker_id: "unknown_speaker".into(), bbox_2d: None,
                },
                super::super::types::OcrItem {
                    text: "Có hối hận không?".into(),
                    translated_vi: "Có hối hận không?".into(),
                    kind: "dialogue".into(), speaker_id: "Tề Mộng Điệp".into(), bbox_2d: None,
                },
            ],
            ..Default::default()
        };
        let (out, warnings) = apply_gate(
            &HashMap::from([(6, "Tề Mộng Điệp lạnh lùng hỏi: \"Có hối hận không?\"".into())]),
            &[frame],
            "",
            400,
        );
        assert!(out[&6].contains("Phong chủ Vân Hà Phong"), "{}", out[&6]);
        assert!(warnings.iter().any(|w| w.contains("bảng danh xưng")), "{warnings:?}");
    }

    #[test]
    fn dialogue_with_thought_cue_becomes_speech() {
        let frame = ocr_frame(&[("Bản tọa chỉ tiếc, thời gian vô tình,", "dialogue", "Sở Hưu")]);
        let script = "Sở Hưu mỉm cười tà mị, hắn thầm than: \"Bản tọa chỉ tiếc, thời gian vô tình,\"";
        let (out, warnings) = apply_gate(&HashMap::from([(7, script.into())]), &[frame], "", 300);
        assert!(out[&7].contains("hắn nói:"), "{}", out[&7]);
        assert!(!out[&7].contains("thầm than"), "{}", out[&7]);
        assert!(warnings.iter().any(|w| w.contains("dấu hiệu nội tâm")), "{warnings:?}");
    }

    #[test]
    fn confirmed_named_speaker_replaces_generic_subject() {
        let frame = ocr_frame(&[("Bản tôn phải báo thù!", "dialogue", "Sở Hưu")]);
        let script = "Sở Hưu đứng trên đỉnh núi. Một người hô lớn: \"Bản tôn phải báo thù!\"";
        let (out, warnings) = apply_gate(&HashMap::from([(7, script.into())]), &[frame], "", 300);
        assert!(out[&7].contains("Sở Hưu hô lớn:"), "{}", out[&7]);
        assert!(!out[&7].contains("Một người hô"), "{}", out[&7]);
        assert!(warnings.iter().any(|w| w.contains("tên người nói")), "{warnings:?}");
    }

    #[test]
    fn bench_f1_enumeration_is_clean_after_gate() {
        let lines = [
            "Sở Hưu! Ngươi một đời khinh nam bá nữ, làm điều ác nhiều vô kể,",
            "có từng nghĩ hôm nay sẽ táng mạng tại Quy Hồn Nhai?",
            "Sở Hưu! Ngươi lừa thân xác tỷ tỷ ta, hại nàng hương tiêu ngọc vẫn,",
            "Hôm nay ta nhất định phải băm thây ngươi vạn đoạn!",
            "Truy sát ngươi ba năm, rốt cuộc không còn chỗ trốn rồi chứ!",
        ];
        let frame = FrameEvidence {
            frame_index: 1,
            ocr_typed: lines.iter().map(|text| super::super::types::OcrItem {
                text: (*text).into(), translated_vi: (*text).into(),
                kind: "dialogue".into(), speaker_id: "unknown_speaker".into(), bbox_2d: None,
            }).collect(),
            ..Default::default()
        };
        let script = "Ba tu sĩ gồm một kẻ đó lực lưỡng, một cô gái mặc áo hồng và một ông lão râu xám giận dữ gào thét kết tội. \"Sở Hưu! Ngươi một đời khinh nam bá nữ, làm điều ác nhiều vô kể,\" \"có từng nghĩ hôm nay sẽ táng mạng tại Quy Hồn Nhai?\" \"Sở Hưu! Ngươi lừa thân xác tỷ tỷ ta, hại nàng hương tiêu ngọc vẫn,\" \"Hôm nay ta nhất định phải băm thây ngươi vạn đoạn!\" \"Truy sát ngươi ba năm, rốt cuộc không còn chỗ trốn rồi chứ!\"";
        let (out, _) = apply_gate(&HashMap::from([(1, script.into())]), &[frame.clone()], "", 0);
        let text = &out[&1];
        assert!(!text.contains("áo hồng"), "{text}");
        assert!(!text.contains("râu xám"), "{text}");
        assert!(!text.contains("lực lưỡng"), "{text}");
        assert!(text.contains("cô gái") && text.contains("ông lão"), "{text}");
        assert!(validate_ocr_sequence(text, &frame), "{text}");
    }

    #[test]
    fn descriptive_with_clause_is_stripped() {
        let (stripped, _) = strip_appearance_labels(
            "Tề Mộng Điệp với mái tóc trắng và đôi mắt xanh lạnh lùng nhìn về phía trước.",
        );
        let (out, changed) = strip_descriptive_appearance(&stripped);
        assert!(changed > 0);
        assert_eq!(out, "Tề Mộng Điệp lạnh lùng nhìn về phía trước.");
        let (out2, changed2) = strip_descriptive_appearance(&out);
        assert_eq!(out2, out);
        assert_eq!(changed2, 0);
    }

    #[test]
    fn clothing_color_tail_is_cleaned() {
        let (stripped, _) = strip_appearance_labels("Ba gã mặc áo choàng xanh tới.");
        let frame = FrameEvidence::default();
        let (out, _) = soften_generic_labels(&stripped, &frame);
        assert_eq!(out, "Ba gã tới.");
    }

    #[test]
    fn appositive_appearance_clause_is_stripped() {
        let (labelled, _) = strip_appearance_labels(
            "Nam tử áo đen viền đỏ, tuấn lãng tà mị, mi tâm có huyết ma ấn đỏ rực đứng đó.",
        );
        let (out, changed) = strip_descriptive_appearance(&labelled);
        assert!(changed > 0);
        assert!(!out.contains("áo đen"), "{out}");
        assert!(!out.contains("tuấn lãng"), "{out}");
        assert!(out.contains("mi tâm"), "{out}");
    }

    #[test]
    fn appearance_strip_is_idempotent() {
        let input = "Một cô gái mặc áo hồng và một ông lão râu xám đứng đó.";
        let (once, _) = strip_appearance_labels(input);
        let (twice, changed) = strip_appearance_labels(&once);
        assert_eq!(once, twice);
        assert_eq!(changed, 0);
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
        assert!(out[&7].contains("\"Sau đó\""));
        assert!(!out[&7].contains("Lan nói: \"Sau đó\""));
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
        assert!(empty[&0].contains("Hả?"));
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
    fn test_sanitize_strips_sfx_quotes_and_cleans_dangling_colons() {
        let frame = FrameEvidence {
            frame_index: 0,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "呼".into(),
                translated_vi: "Hô!".into(),
                kind: "sound_effect".into(),
                speaker_id: "unknown_speaker".into(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let input = "Luồng ma năng cuồng cuộn trào dâng, tiếng gió rít vang lên xé rách không gian:\"Hô!\"";
        let out = sanitize_with_evidence(input, &frame);
        assert_eq!(out, "Luồng ma năng cuồng cuộn trào dâng, tiếng gió rít vang lên xé rách không gian.");

        let input2 = "Móng vuốt chém rít trong không khí bùng nổ ánh sáng dữ dội:\"Xoạt!\" Luồng uy áp sát thương quét qua.";
        let out2 = sanitize_with_evidence(input2, &frame);
        assert_eq!(out2, "Móng vuốt chém rít trong không khí bùng nổ ánh sáng dữ dội. Luồng uy áp sát thương quét qua.");

        let input3 = "Một tiếng nổ xé toạc không gian: \"Ầm!\"";
        let out3 = sanitize_with_evidence(input3, &frame);
        assert_eq!(out3, "Một tiếng nổ xé toạc không gian.");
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
    fn inner_thought_gets_thought_cue_before_quote() {
        use super::super::types::OcrItem;
        let frame = FrameEvidence {
            frame_index: 8,
            ocr_typed: vec![OcrItem {
                text: "Cũng không biết đây là đâu.".into(),
                translated_vi: "Cũng không biết đây là đâu.".into(),
                kind: "inner_thought".into(),
                speaker_id: "thanh niên".into(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let script = "Vẫn ngồi khoanh chân trầm tư. \"Cũng không biết đây là đâu.\"";
        let (out, warnings) = apply_gate(&HashMap::from([(8, script.into())]), &[frame.clone()], "", 300);
        let text = &out[&8];
        assert!(text.contains("Thanh niên thầm nghĩ: \"Cũng không biết"), "{text}");
        assert!(validate_ocr_sequence(text, &frame));
        assert!(warnings.iter().any(|w| w.contains("dấu hiệu suy nghĩ")), "{warnings:?}");
    }

    #[test]
    fn existing_thought_cue_is_not_duplicated() {
        use super::super::types::OcrItem;
        let frame = FrameEvidence {
            frame_index: 50,
            ocr_typed: vec![OcrItem {
                text: "Vậy là hết.".into(),
                translated_vi: "Vậy là hết.".into(),
                kind: "inner_thought".into(),
                speaker_id: "unknown_speaker".into(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let script = "Hắn đứng đó, bất lực nghĩ: \"Vậy là hết.\"";
        let (out, warnings) = apply_gate(&HashMap::from([(50, script.into())]), &[frame], "", 300);
        assert_eq!(out[&50], script);
        assert!(!warnings.iter().any(|w| w.contains("dấu hiệu suy nghĩ")), "{warnings:?}");
    }

    #[test]
    fn system_task_notice_is_restored_when_writer_omits_it() {
        use super::super::types::OcrItem;
        let frame = FrameEvidence {
            frame_index: 32,
            ocr_typed: vec![OcrItem {
                text: "Nhiệm vụ tinh anh: đạt giải quán quân".into(),
                translated_vi: "Nhiệm vụ tinh anh: đạt giải quán quân".into(),
                kind: "system".into(),
                speaker_id: "system".into(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let scripts = HashMap::from([(32, "Tấm bảng lớn hiện ra trước mắt.".to_string())]);
        let (out, warnings) = apply_gate(&scripts, &[frame.clone()], "", 200);
        assert!(out[&32].contains("Hệ thống thông báo: \"Nhiệm vụ tinh anh: đạt giải quán quân\""), "{}", out[&32]);
        assert!(warnings.iter().any(|w| w.contains("thông báo hệ thống")), "{warnings:?}");

        // Writer đã kể đủ nội dung nhiệm vụ → không chèn trùng.
        let covered = "Hệ thống hiện nhiệm vụ tinh anh, đạt giải quán quân là phần thưởng.";
        let (out, _) = apply_gate(&HashMap::from([(32, covered.to_string())]), &[frame.clone()], "", 200);
        assert!(!out[&32].contains("Hệ thống thông báo:"), "{}", out[&32]);

        // Biển hiệu hệ thống cũng phải được giữ nguyên văn.
        let sign = FrameEvidence {
            frame_index: 19,
            ocr_typed: vec![OcrItem {
                text: "Một trăm".into(),
                translated_vi: "Một trăm".into(),
                kind: "system".into(),
                speaker_id: "system".into(),
                bbox_2d: None,
            }],
            ..Default::default()
        };
        let (out, _) = apply_gate(&HashMap::from([(19, "Tấm biển ghi giá.".to_string())]), &[sign], "", 200);
        assert!(out[&19].contains("\"Một trăm\""));
    }

    #[test]
    fn raw_ellipsis_is_normalized_for_tts() {
        use super::super::types::normalize_ellipsis;
        assert_eq!(normalize_ellipsis("Ta chọn..."), "Ta chọn…");
        assert_eq!(normalize_ellipsis("HU HU....ĐÂY"), "HU HU…ĐÂY");
        assert_eq!(normalize_ellipsis("Đi."), "Đi.");
        let frame = ocr_frame(&[("Ta chọn...", "dialogue", "Quân")]);
        let (out, warnings) = apply_gate(&HashMap::from([(7, "Quân nói: \"Ta chọn...\"".into())]), &[frame.clone()], "", 100);
        assert!(!out[&7].contains("..."), "{}", out[&7]);
        assert!(out[&7].contains("Ta chọn…"), "{}", out[&7]);
        // Chuẩn hoá không được kích hoạt fallback dựng lại từ evidence.
        assert!(!warnings.iter().any(|w| w.contains("OCR thiếu")), "{warnings:?}");
        assert!(validate_ocr_sequence(&out[&7], &frame), "{}", out[&7]);
    }

    #[test]
    fn repeated_name_words_are_collapsed_outside_quotes() {
        let (out, changed) = collapse_repeated_names_outside_quotes(
            "Quân Quân Quân Chưởng môn giang tay. \"Quân Quân Chưởng môn!\"",
        );
        assert_eq!(changed, 2);
        assert_eq!(out, "Quân Chưởng môn giang tay. \"Quân Quân Chưởng môn!\"");
    }

    #[test]
    fn nested_quote_after_canonicalization_is_not_collapsed() {
        // canonical_ocr_quote đổi " lồng bên trong OCR thành ': quote bắt buộc không được sửa.
        let (out, changed) = collapse_repeated_names_outside_quotes(
            "Quân Quân bước tới. \"Hắn hét 'Quân Quân' lên\"",
        );
        assert_eq!(changed, 1);
        assert_eq!(out, "Quân bước tới. \"Hắn hét 'Quân Quân' lên\"");
        let frame = ocr_frame(&[("Hắn hét \"Quân Quân\" lên", "dialogue", "Quân")]);
        let script = "Quân Quân bước tới. \"Hắn hét 'Quân Quân' lên\"";
        let (out, warnings) = apply_gate(&HashMap::from([(7, script.into())]), &[frame.clone()], "", 200);
        assert!(out[&7].contains("'Quân Quân'"), "{}", out[&7]);
        assert!(!warnings.iter().any(|w| w.contains("OCR thiếu")), "{warnings:?}");
        assert!(validate_ocr_sequence(&out[&7], &frame), "{}", out[&7]);
    }

    #[test]
    fn continuation_merge_compares_normalized_ellipsis() {
        assert!(continuation_merged(
            "Lan nói: \"Mở cửa đi, ta… đang tới.\"",
            "ta... đang tới."
        ));
    }

    #[test]
    fn camera_caption_with_appearance_is_not_narrated() {
        let frame = ocr_frame(&[("Quân Chưởng môn, NGÀI NÓI VỪA ĐI ĐƯỜNG VỪA LUYỆN TẬP THÂN PHÁP", "dialogue", "Quân Chưởng môn")]);
        let script = "Cận cảnh nửa trên khuôn mặt mái tóc xám dài, mặc trang phục cổ trang viền nâu xám, trên má chảy giọt mồ hôi, kèm hiệu ứng âm thanh. \"Quân Chưởng môn, NGÀI NÓI VỪA ĐI ĐƯỜNG VỪA LUYỆN TẬP THÂN PHÁP\"";
        let (out, warnings) = apply_gate(&HashMap::from([(7, script.into())]), &[frame], "", 300);
        assert!(!out[&7].to_lowercase().contains("tóc "), "{}", out[&7]);
        assert!(!out[&7].contains("hiệu ứng âm thanh"), "{}", out[&7]);
        assert!(!out[&7].contains("Cận cảnh"), "{}", out[&7]);
        assert!(warnings.iter().any(|w| w.contains("caption")), "{warnings:?}");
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
    fn soften_labels_capitalizes_after_whitespace_and_preserves_quotes() {
        let frame = FrameEvidence::default();
        let (out, _) = soften_generic_labels("Hắn dừng lại.  Nam tử bước tới: \"người người đó\"", &frame);
        assert_eq!(out, "Hắn dừng lại.  Thanh niên bước tới: \"người người đó\"");
    }

    #[test]
    fn soften_keeps_quantified_and_modified_nouns_grammatical() {
        let frame = FrameEvidence::default();
        let input = "Một người đàn ông bước tới. Gã khổng lồ nhìn một người phụ nữ. \"Một người đàn ông và gã khổng lồ.\"";
        let (out, _) = soften_generic_labels(input, &frame);
        assert_eq!(out, input);
        assert!(!out.contains("một kẻ đó"));
        assert!(!out.contains("tên đó khổng lồ"));
    }

    #[test]
    fn tts_spaces_quotes_without_changing_quote_contents() {
        let input = "Hắn nói:\"Xin chào!\"\"Đi thôi!\"Rồi đi. Nàng bảo:“Được!”";
        let output = prepare_for_tts(input);
        assert_eq!(output, "Hắn nói: \"Xin chào!\" \"Đi thôi!\" Rồi đi. Nàng bảo: “Được!”");
        assert_eq!(prepare_for_tts(&output), output);
    }

    #[test]
    fn narration_boxes_and_dialogue_survive_budgets_and_final_tts() {
        let first = "Có điều, Chư Thiên sụp đổ, kỷ nguyên đứt đoạn, khiến khoảng thời gian này rơi vào cấm kỵ.";
        let second = "Hơn nữa, Thượng Giới đã mất đi cơ hội đột phá tới cảnh giới cao hơn…";
        let dialogue = "Vậy tiếp theo, ta chọn thế nào?";
        let frame = ocr_frame(&[(first, "narration", ""), (dialogue, "dialogue", "Lan"), (second, "narration", ""), (first, "narration", "")]);
        let script = format!("Lời dẫn rất dài. \"{dialogue}\"");
        let (out, _) = apply_gate(&HashMap::from([(7, script)]), std::slice::from_ref(&frame), "", 5);
        let text = &out[&7];
        let required = vec![first.to_string(), dialogue.to_string(), second.to_string(), first.to_string()];
        assert!(ocr_sequence_matches(text, &required), "{text}");
        let final_text = ensure_source_quotes(&prepare_for_tts(text), &frame);
        assert!(ocr_sequence_matches(&final_text, &required), "{final_text}");
        assert!(final_text.contains(second), "{final_text}");
        assert_eq!(ocr_quote_count(&final_text, first), 2);
    }

    #[test]
    fn f47_thoughts_survive_tts_ellipsis_normalization() {
        let frame = ocr_frame(&[("Thì ra là vậy…", "inner_thought", "Cố Trường Ca"), ("Vậy tiếp theo, là dựa theo ước định trước kia với Cố Thanh Y hay là…", "inner_thought", "Cố Trường Ca")]);
        let input = "Cố Trường Ca thầm nghĩ: \"Thì ra là vậy…\" rồi tự hỏi: \"Vậy tiếp theo, là dựa theo ước định trước kia với Cố Thanh Y hay là…\"";
        let final_text = ensure_source_quotes(&prepare_for_tts(input), &frame);
        assert!(final_text.contains("Thì ra là vậy…"), "{final_text}");
        assert!(final_text.contains("Vậy tiếp theo, là dựa theo ước định trước kia với Cố Thanh Y hay là…"), "{final_text}");
        assert!(validate_ocr_sequence(&final_text, &frame));
    }

    #[test]
    fn ensure_source_quotes_inserts_missing_dialogue_without_rebuilding_frame() {
        let frame = ocr_frame(&[("Mở đầu", "narration", ""), ("Đi thôi!", "dialogue", "Lan"), ("Cảnh báo", "system", "")]);
        let text = "Cánh cửa mở ra. Hệ thống báo: \"Cảnh báo\". \"Mở đầu\" \"Mở đầu\"";
        let repaired = ensure_source_quotes(text, &frame);
        assert_eq!(repaired, "Cánh cửa mở ra. Hệ thống báo: \"Cảnh báo\". \"Mở đầu\" Lan nói: \"Đi thôi!\" \"Mở đầu\"");
        assert!(repaired.contains("Cánh cửa mở ra."), "{repaired}");
        assert!(!repaired.starts_with('"'), "{repaired}");
    }

    #[test]
    fn system_only_and_mixed_ocr_preserve_order_and_occurrences() {
        let system = ocr_frame(&[("Cảnh báo!", "system", ""), ("Cảnh báo!", "system", "")]);
        let (out, _) = apply_gate(&HashMap::from([(7, "Hắn nhìn lên.".into())]), &[system], "", 10);
        assert!(out[&7].contains("Hắn"), "{}", out[&7]);
        assert_eq!(out[&7].matches("\"Cảnh báo!\"").count(), 2, "{}", out[&7]);
        let mixed = ocr_frame(&[("Thông báo", "system", ""), ("Đi thôi!", "dialogue", "Lan"), ("Thông báo", "system", ""), ("Trời tối", "narration", "")]);
        let out = ensure_source_quotes("Lan nói: \"Đi thôi!\" Hệ thống báo: \"Thông báo\"", &mixed);
        assert_eq!(out, "Lan nói: \"Đi thôi!\" \"Thông báo\" \"Trời tối\" Hệ thống báo: \"Thông báo\"");
    }

    #[test]
    fn ensure_source_quotes_keeps_prose_and_has_no_tts_cap() {
        let long = "Dài ".repeat(180);
        let mut frame = ocr_frame(&[(&long, "system", ""), ("Đi thôi!", "dialogue", "Lan")]);
        frame.speaker_meta.push(super::super::types::SpeakerNote { index: 1, name: "Lan".into(), status: "confirmed".into(), ..Default::default() });
        let out = ensure_source_quotes("Sai nói: \"Đi thôi!\"", &frame);
        assert!(out.contains(&format!("\"{}\"", long.trim())), "{out}");
        assert!(out.contains("Sai nói:"), "{out}");
        assert_eq!(out.matches("\"Đi thôi!\"").count(), 1, "{out}");
        assert!(non_ws_chars(&out) > MAX_TTS_CHARS);
    }

    #[test]
    fn ensure_source_quotes_appends_missing_quote_and_keeps_prose() {
        let frame = ocr_frame(&[("A", "dialogue", "Lan"), ("B", "dialogue", "Lan")]);
        let out = ensure_source_quotes("Hắn cười lớn. \"A\"", &frame);
        assert!(out.contains("Hắn cười lớn."), "{out}");
        assert!(out.contains("\"A\""), "{out}");
        assert!(out.contains("\"B\""), "{out}");
    }

    #[test]
    fn ensure_source_quotes_inserts_middle_line_in_source_order() {
        let frame = ocr_frame(&[("A", "dialogue", "Lan"), ("B", "dialogue", "Lan"), ("C", "dialogue", "Lan")]);
        let out = ensure_source_quotes("\"A\" \"C\"", &frame);
        let (a, b, c) = (
            out.find("\"A\"").unwrap(),
            out.find("\"B\"").unwrap(),
            out.find("\"C\"").unwrap(),
        );
        assert!(a < b && b < c, "{out}");
    }

    #[test]
    fn ensure_source_quotes_is_idempotent() {
        let frame = ocr_frame(&[("A", "dialogue", "Lan"), ("B", "dialogue", "Lan"), ("C", "dialogue", "Lan")]);
        let once = ensure_source_quotes("\"A\" \"C\"", &frame);
        let twice = ensure_source_quotes(&once, &frame);
        assert_eq!(once, twice);
    }

    #[test]
    fn ensure_source_quotes_keeps_narration_box_and_prose() {
        let frame = ocr_frame(&[("Hộp dẫn truyện", "narration", "")]);
        let (out, _) = apply_gate(&HashMap::from([(7, "Hắn bước tới.".into())]), &[frame], "", 200);
        let text = &out[&7];
        assert!(text.contains("Hắn bước tới."), "{text}");
        assert!(text.contains("\"Hộp dẫn truyện\""), "{text}");
        assert!(!text.trim_start().starts_with('"'), "{text}");
    }

    #[test]
    fn ensure_source_quotes_uses_bare_quote_for_unknown_speaker() {
        let mut frame = ocr_frame(&[("Đi thôi!", "dialogue", "Lan")]);
        frame.speaker_meta.push(super::super::types::SpeakerNote { index: 0, name: "Lan".into(), status: "unknown".into(), ..Default::default() });
        let out = ensure_source_quotes("", &frame);
        assert_eq!(out, "\"Đi thôi!\"");
    }

    #[test]
    fn ensure_source_quotes_labels_confirmed_speaker_once() {
        let mut frame = ocr_frame(&[("Đi thôi!", "dialogue", "Lan")]);
        frame.speaker_meta.push(super::super::types::SpeakerNote { index: 0, name: "Lan".into(), status: "confirmed".into(), ..Default::default() });
        let once = ensure_source_quotes("", &frame);
        assert_eq!(once, "Lan nói: \"Đi thôi!\"");
        let twice = ensure_source_quotes(&once, &frame);
        assert_eq!(twice, once);
        assert_eq!(twice.matches("Lan nói:").count(), 1, "{twice}");
    }

    #[test]
    fn ensure_source_quotes_folds_curly_quotes_without_duplicating() {
        let frame = ocr_frame(&[("Đi thôi!", "dialogue", "Lan")]);
        let out = ensure_source_quotes("“Đi thôi!”", &frame);
        assert_eq!(out, "\"Đi thôi!\"");
        assert_eq!(ocr_quote_count(&out, "Đi thôi!"), 1);
    }

    #[test]
    fn prepare_for_tts_keeps_quoted_digits_byte_identical() {
        let input = "Lan nói: \"Cấp 9\"";
        assert_eq!(prepare_for_tts(input), input);
    }

    #[test]
    fn tts_budget_includes_quote_delimiters_and_drops_prose_when_source_exceeds_cap() {
        let source = "x".repeat(MAX_TTS_CHARS);
        let script = format!("Lời thêm. \"{source}\"");
        let (out, _) = enforce_tts_length(&script, &[source.clone()], 0);
        assert_eq!(out, format!("\"{source}\""));
        let short = "x".repeat(MAX_TTS_CHARS - 3);
        let (out, _) = enforce_tts_length(&format!("Ab. \"{short}\""), &[short], 0);
        assert!(non_ws_chars(&out) <= MAX_TTS_CHARS, "{}", non_ws_chars(&out));
    }

    #[test]
    fn narration_exceeding_tts_limit_is_not_truncated() {
        let source = "Nội dung hộp dẫn phải giữ nguyên. ".repeat(30);
        let frame = ocr_frame(&[(&source, "narration", "")]);
        let (out, _) = apply_gate(&HashMap::from([(7, "Tóm tắt.".into())]), &[frame], "", 10);
        assert!(out[&7].contains(source.trim()), "{}", out[&7]);
        assert!(non_ws_chars(&out[&7]) > MAX_TTS_CHARS);
    }

    #[test]
    fn gate_restores_author_narration_and_system_text() {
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
        assert!(text.contains("Mọi người đều gọi ông ta là lão ma"));
        assert!(text.contains("Cảnh báo: phong ấn đã vỡ"));
        assert!(!warnings.iter().any(|w| w.contains("dựng lại từ evidence")));
    }

    #[test]
    fn meaningless_filler_is_replaced_by_visual_event() {
        let filler = "Trong lớp học, mọi thứ vẫn chưa rõ ràng.";
        let ev = FrameEvidence { frame_index: 9, visual_event: "Hắn bước vào sân.".into(), ..Default::default() };
        assert!(is_meaningless_filler(filler, &ev));
        let (out, warnings) = apply_gate(&HashMap::from([(9, filler.into())]), std::slice::from_ref(&ev), "", 200);
        assert_eq!(out[&9], "Hắn bước vào sân.");
        assert!(warnings.iter().any(|w| w.contains("bỏ câu đệm")), "{warnings:?}");
    }

    #[test]
    fn filler_gate_keeps_a_concrete_clause() {
        let ev = FrameEvidence { frame_index: 9, visual_event: "Cô gái đứng trong lớp.".into(), ..Default::default() };
        let script = "Cô gái chạy trốn, mọi thứ vẫn chưa rõ ràng.";
        assert!(!is_meaningless_filler(script, &ev));
        let (out, warnings) = apply_gate(&HashMap::from([(9, script.into())]), std::slice::from_ref(&ev), "", 200);
        assert_eq!(out[&9], script);
        assert!(!warnings.iter().any(|w| w.contains("bỏ câu đệm")), "{warnings:?}");
    }

    #[test]
    fn filler_gate_leaves_evidenced_prose_and_ocr_only_frames_alone() {
        let concrete = FrameEvidence { frame_index: 9, visual_event: "Hắn bước vào sân.".into(), ..Default::default() };
        let (out, _) = apply_gate(&HashMap::from([(9, "Hắn bước vào sân.".into())]), std::slice::from_ref(&concrete), "", 200);
        assert_eq!(out[&9], "Hắn bước vào sân.");

        let ocr_only = ocr_frame(&[("Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai.", "narration", "")]);
        let script = "Nhân loại trên Lam Tinh từ xưa đến nay luôn phải đối mặt với thiên tai.";
        let (out, warnings) = apply_gate(&HashMap::from([(7, script.into())]), std::slice::from_ref(&ocr_only), "", 200);
        assert!(out[&7].contains("Từ xưa đến nay, nhân loại trên Lam Tinh vẫn luôn phải đối mặt với thiên tai."));
        assert!(!warnings.iter().any(|w| w.contains("bỏ câu đệm")), "{warnings:?}");
    }

    #[test]
    fn garbage_quote_leaves_no_dangling_colon() {
        let frame = ocr_frame(&[("哈哈哈 哈哈哈", "sound_effect", "")]);
        let script = "Sở Hưu ngửa đầu cười vang đầy ngông cuồng: \"Ha ha ha ha ha ha\"";
        let (out, _) = apply_gate(&HashMap::from([(7, script.into())]), &[frame], "", 300);
        let text = &out[&7];
        assert!(!text.contains(": ."), "{text}");
        assert!(text.trim_end().ends_with('.'), "{text}");
    }

    #[test]
    fn adjacent_quotes_are_separated() {
        let out = sanitize("Mọi người lao \"Không xong!\"\"Mau ngăn hắn lại!\"");
        assert!(out.contains("\" \""), "{out}");
        assert!(!out.contains("\"\"M"), "{out}");
    }

    #[test]
    fn tts_cap_keeps_ocr_and_ends_cleanly() {
        let quote = "Đứng lại!";
        let frame = ocr_frame(&[(quote, "dialogue", "Lan")]);
        let prose = "Hắn quay người nhìn về phía xa ".repeat(20);
        let script = format!("\"{quote}\" {prose}");
        let (out, warnings) = apply_gate(&HashMap::from([(7, script)]), &[frame], "", 0);
        let text = &out[&7];
        assert!(non_ws_chars(text) <= MAX_TTS_CHARS, "{}", non_ws_chars(text));
        assert_eq!(ocr_quote_count(text, quote), 1);
        assert!(
            matches!(text.chars().next_back(), Some('.' | '!' | '?' | '…' | '"')),
            "{text}"
        );
        assert!(warnings.iter().any(|w| w.contains("trần TTS")), "{warnings:?}");
    }

    #[test]
    fn long_prose_is_not_cut_mid_clause() {
        let prose = vec!["chiến"; 300].join(" ");
        let (out, warning) = enforce_tts_length(&prose, &[], 0);
        assert!(warning.is_some());
        assert!(non_ws_chars(&out) <= MAX_TTS_CHARS);
        assert!(out.ends_with('…'), "{out}");
        let last = out.trim_end_matches('…').split_whitespace().next_back().unwrap();
        assert_eq!(last, "chiến");
    }

    #[test]
    fn repeated_speaker_label_between_split_quotes_is_dropped() {
        let frame = ocr_frame(&[
            ("Trong đám cùng thế hệ, ngoại trừ bản tọa,", "dialogue", "Sở Hưu"),
            ("ai dám xưng vô địch, kẻ nào dám nói bất bại?", "dialogue", "Sở Hưu"),
        ]);
        let script = "Sở Hưu nói: \"Trong đám cùng thế hệ, ngoại trừ bản tọa,\" Sở Hưu nói: \"ai dám xưng vô địch, kẻ nào dám nói bất bại?\"";
        let (out, _) = apply_gate(&HashMap::from([(7, script.into())]), &[frame.clone()], "", 300);
        let text = &out[&7];
        assert_eq!(text.matches("Sở Hưu nói:").count(), 1, "{text}");
        assert!(validate_ocr_sequence(text, &frame), "{text}");
        let (again, _) = apply_gate(&out, &[frame], "", 300);
        assert_eq!(again, out);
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

    #[test]
    fn ellipsis_quote_survives_prose_budget() {
        // Quote nguồn có "..." nhưng script đã normalize thành "…": vẫn phải được
        // miễn ngân sách max_chars, không bị coi là lời kể thêm.
        let ev = ocr_frame(&[("Hắn nói... rồi thôi", "dialogue", "Sở Hưu")]);
        let prose = vec!["Lời kể rất dài"; 20].join(" ");
        let scripts = HashMap::from([(7, format!("{prose} \"Hắn nói… rồi thôi\""))]);
        let (out, _) = apply_gate(&scripts, &[ev], "", 40);
        assert_eq!(ocr_quote_count(&out[&7], "Hắn nói... rồi thôi"), 1, "{}", out[&7]);
    }

    #[test]
    fn restored_continuation_goes_first_and_keeps_prose() {
        let prev = FrameEvidence {
            frame_index: 8,
            ocr_typed: vec![super::super::types::OcrItem {
                text: "Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,".into(),
                translated_vi: "Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,".into(),
                kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None,
            }],
            ..Default::default()
        };
        let next = FrameEvidence {
            frame_index: 9,
            ocr_typed: vec![
                super::super::types::OcrItem {
                    text: "đang dẫn dắt bước chân ta.".into(),
                    translated_vi: "đang dẫn dắt bước chân ta.".into(),
                    kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None,
                },
                super::super::types::OcrItem {
                    text: "Đi thôi!".into(), translated_vi: "Đi thôi!".into(),
                    kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None,
                },
            ],
            ..Default::default()
        };
        let scripts = HashMap::from([
            (8, "\"Một lộ trình độc đạo, được tạo ra vì mục đích riêng biệt,\"".to_string()),
            (9, "Hắn bước tới. \"Đi thôi!\"".to_string()),
        ]);
        let (out, _) = apply_gate(&scripts, &[prev, next], "", 300);
        let text = &out[&9];
        assert!(text.contains("Hắn bước tới."), "{text}");
        assert!(validate_ocr_sequence(text, &FrameEvidence {
            frame_index: 9,
            ocr_typed: vec![
                super::super::types::OcrItem { text: "đang dẫn dắt bước chân ta.".into(), translated_vi: "đang dẫn dắt bước chân ta.".into(), kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None },
                super::super::types::OcrItem { text: "Đi thôi!".into(), translated_vi: "Đi thôi!".into(), kind: "dialogue".into(), speaker_id: "Mạc Huy Anh".into(), bbox_2d: None },
            ],
            ..Default::default()
        }), "{text}");
        let cont = text.find("đang dẫn dắt bước chân ta.").unwrap();
        let talk = text.find("Đi thôi!").unwrap();
        assert!(cont < talk, "{text}");
    }

    #[test]
    fn restored_system_notice_survives_tts_cap() {
        let ev = FrameEvidence {
            frame_index: 7,
            ocr_typed: vec![
                super::super::types::OcrItem { text: "Đi thôi!".into(), translated_vi: "Đi thôi!".into(), kind: "dialogue".into(), speaker_id: "Sở Hưu".into(), bbox_2d: None },
                super::super::types::OcrItem { text: "Nhiệm vụ: giết ma đầu".into(), translated_vi: "Nhiệm vụ: giết ma đầu".into(), kind: "system".into(), speaker_id: "system".into(), bbox_2d: None },
            ],
            ..Default::default()
        };
        let prose = vec!["Hắn bước tới rất chậm."; 40].join(" ");
        let scripts = HashMap::from([(7, format!("{prose} \"Đi thôi!\""))]);
        let (out, _) = apply_gate(&scripts, &[ev], "", 1000);
        assert!(out[&7].contains("Đi thôi!"), "{}", out[&7]);
        assert!(out[&7].contains("Hệ thống thông báo"), "{}", out[&7]);
        assert!(non_ws_chars(&out[&7]) <= MAX_TTS_CHARS, "{}", out[&7]);
    }

    #[test]
    fn raw_speaker_id_is_never_spoken() {
        let ev = ocr_frame(&[("Đừng lại!", "inner_thought", "male_1")]);
        let scripts = HashMap::from([(7, "\"Đừng lại!\"".to_string())]);
        let (out, _) = apply_gate(&scripts, &[ev], "", 500);
        assert!(!out[&7].contains("male"), "{}", out[&7]);
        assert!(out[&7].contains("Trong lòng"), "{}", out[&7]);
    }

    #[test]
    fn repeated_speaker_label_removal_keeps_intervening_prose() {
        let text = "Sở Hưu nói: \"Trong đám cùng thế hệ,\" Hắn siết chặt tay. Sở Hưu nói: \"ai dám xưng vô địch?\"";
        let (out, removed) = dedupe_repeated_speaker_labels(text);
        assert_eq!(removed, 1);
        assert!(out.contains("Hắn siết chặt tay."), "{out}");
        assert_eq!(out.matches("Sở Hưu nói:").count(), 1, "{out}");
        assert!(out.contains("Trong đám cùng thế hệ,") && out.contains("ai dám xưng vô địch?"), "{out}");
    }

    #[test]
    fn test_u32_to_vietnamese_words() {
        assert_eq!(u32_to_vietnamese_words(0), "không");
        assert_eq!(u32_to_vietnamese_words(1), "một");
        assert_eq!(u32_to_vietnamese_words(3), "ba");
        assert_eq!(u32_to_vietnamese_words(10), "mười");
        assert_eq!(u32_to_vietnamese_words(11), "mười một");
        assert_eq!(u32_to_vietnamese_words(15), "mười lăm");
        assert_eq!(u32_to_vietnamese_words(20), "hai mươi");
        assert_eq!(u32_to_vietnamese_words(21), "hai mươi mốt");
        assert_eq!(u32_to_vietnamese_words(24), "hai mươi tư");
        assert_eq!(u32_to_vietnamese_words(25), "hai mươi lăm");
        assert_eq!(u32_to_vietnamese_words(100), "một trăm");
        assert_eq!(u32_to_vietnamese_words(105), "một trăm lẻ năm");
        assert_eq!(u32_to_vietnamese_words(490), "bốn trăm chín mươi");
        assert_eq!(u32_to_vietnamese_words(1000), "một nghìn");
    }

    #[test]
    fn test_prepare_for_tts() {
        let input = "Main tiến lên 3 bước, đạt 10% công lực... Người chưa xác định nói: Bảng giới thiệu ghi Diệp Lang Thiên. Hắn quát: \"Chết đi! \". .";
        let out = prepare_for_tts(input);
        assert!(out.contains("ba bước"), "{out}");
        assert!(out.contains("mười phần trăm"), "{out}");
        assert!(!out.contains("..."), "{out}");
        assert!(!out.contains(". ."), "{out}");
        // Quote nguồn ra TTS nguyên văn, kể cả khoảng trắng trước ngoặc đóng.
        assert!(out.contains("\"Chết đi! \""), "{out}");
        assert!(!out.contains("!\"."), "{out}");
        assert!(!out.contains("Người chưa xác định"), "{out}");
        assert!(!out.contains("Bảng giới thiệu ghi"), "{out}");
        assert!(out.contains("Nhân vật chính"), "{out}");
        assert!(!out.contains("Main") && !out.contains("main"), "{out}");
    }

    #[test]
    fn test_validate_frame_script_codes() {
        let ev = FrameEvidence {
            frame_index: 1,
            ocr_typed: vec![
                super::super::types::OcrItem {
                    text: "Đi thôi!".into(),
                    translated_vi: "Đi thôi!".into(),
                    kind: "dialogue".into(),
                    speaker_id: "Sở Hưu".into(),
                    bbox_2d: None,
                }
            ],
            ..Default::default()
        };

        // 1. Missing dialogue
        let issues = validate_frame_script("Hắn không nói gì cả.", &ev);
        assert!(issues.iter().any(|e| matches!(e, GateErrorCode::DialogueMissing(_))));

        // 2. Camera term
        let issues = validate_frame_script("Cận cảnh khuôn mặt. \"Đi thôi!\"", &ev);
        assert!(issues.iter().any(|e| matches!(e, GateErrorCode::ForbiddenCameraTerm(_))));

        // 3. Technical ID
        let issues = validate_frame_script("char_1 nói: \"Đi thôi!\"", &ev);
        assert!(issues.iter().any(|e| matches!(e, GateErrorCode::ForbiddenTechnicalId(_))));

        // 4. Trailing dangling punctuation
        let issues = validate_frame_script("\"Đi thôi!\"...", &ev);
        assert!(issues.iter().any(|e| matches!(e, GateErrorCode::TrailingDanglingPunctuation)));

        // 5. Bare speaker label ("Sở Hưu: \"Đi thôi!\"")
        let issues = validate_frame_script("Sở Hưu: \"Đi thôi!\"", &ev);
        assert!(issues.iter().any(|e| matches!(e, GateErrorCode::BareSpeakerLabel(_))));

        // 6. Valid with "main" preserved
        let valid_script = "Main quay đầu hô lớn: \"Đi thôi!\"";
        let issues = validate_frame_script(valid_script, &ev);
        assert!(issues.is_empty(), "{issues:?}");
    }

    #[test]
    fn test_normalize_character_labels() {
        let input = "Nam sinh tóc cam hoảng hốt chỉ lên trời, hét lớn: \"Là khô lâu! Trong mây toàn là khô lâu!\"";
        let out = normalize_character_labels(input);
        assert_eq!(
            out,
            "Thanh niên tóc cam hoảng hốt chỉ lên trời, hét lớn: \"Là khô lâu! Trong mây toàn là khô lâu!\""
        );

        let input2 = "Một nam sinh bước tới cùng người nam sinh kia. Nữ sinh áo trắng vẫy tay.";
        let out2 = normalize_character_labels(input2);
        assert_eq!(
            out2,
            "Một thanh niên bước tới cùng thanh niên kia. Cô gái áo trắng vẫy tay."
        );

        let input3 = "Nam tử khẽ đáp: \"Tôi là nam sinh lớp mười hai.\"";
        let out3 = normalize_character_labels(input3);
        assert_eq!(
            out3,
            "Thanh niên khẽ đáp: \"Tôi là nam sinh lớp mười hai.\""
        );

        let input4 = "Người nữ sinh và học sinh nam cùng lùi lại.";
        let out4 = normalize_character_labels(input4);
        assert_eq!(
            out4,
            "Cô gái và thanh niên cùng lùi lại."
        );
    }

    #[test]
    fn test_normalize_all_caps_quotes() {
        let input = "Ông lão mỉm cười nói: \"THÍ LUYỆN NGÀY HÔM NAY DỪNG TẠI ĐÂY.\" Hắn hỏi: \"ĐÃ QUA BAO LÂU RỒI?\"";
        let (out, count) = sanitize_all_caps_quotes(input);
        assert_eq!(count, 2);
        assert!(out.contains("\"Thí luyện ngày hôm nay dừng tại đây.\""), "{out}");
        assert!(out.contains("\"Đã qua bao lâu rồi?\""), "{out}");
    }

    #[test]
    fn test_dedupe_stutter_sentences() {
        let input = "Mấy năm sau. Mấy năm sau, tại phủ đệ Diệp gia giữa núi non hùng vĩ, Diệp Lang Thiên dặn dò: \"Đi thôi!\"";
        let (out, count) = dedupe_stutter_sentences(input);
        assert_eq!(count, 1);
        assert_eq!(out, "Mấy năm sau, tại phủ đệ Diệp gia giữa núi non hùng vĩ, Diệp Lang Thiên dặn dò: \"Đi thôi!\"");
    }

    #[test]
    fn test_dedupe_repeated_character_names_in_prose() {
        use super::super::types::FrameCharacter;
        let ev = FrameEvidence {
            frame_index: 4,
            characters: vec![
                FrameCharacter { id: "char_1".into(), name: "Cố Trường Ca".into(), confidence: 0.95, appearance: "".into() },
            ],
            ..Default::default()
        };
        let input = "Trong điện phủ, Cố Trường Ca đứng trước tinh đồ rực rỡ, Cố Trường Ca lặng lẽ lắng nghe phía sau. Hắn trầm giọng: \"Bọn họ.\"";
        let (out, count) = dedupe_repeated_character_names_in_prose(input, &ev);
        assert_eq!(count, 1);
        assert_eq!(out, "Trong điện phủ, Cố Trường Ca đứng trước tinh đồ rực rỡ, hắn lặng lẽ lắng nghe phía sau. Hắn trầm giọng: \"Bọn họ.\"");
    }

    #[test]
    fn test_restore_inverted_speaker_from_meta() {
        use super::super::types::{FrameCharacter, OcrItem, SpeakerNote};
        let ev = FrameEvidence {
            frame_index: 1,
            characters: vec![
                FrameCharacter { id: "char_co".into(), name: "Cố Trường Ca".into(), confidence: 0.98, appearance: "".into() },
                FrameCharacter { id: "char_to".into(), name: "Tô Thanh Y".into(), confidence: 0.95, appearance: "".into() },
            ],
            ocr_typed: vec![
                OcrItem { text: "Bệ hạ!".into(), translated_vi: "Bệ hạ!".into(), kind: "dialogue".into(), speaker_id: "Tô Thanh Y".into(), bbox_2d: None },
            ],
            speaker_meta: vec![
                SpeakerNote { index: 0, name: "Tô Thanh Y".into(), status: "confirmed".into(), addressed: "Bệ hạ".into(), char_id: "char_to".into(), source: "vision".into() },
            ],
            ..Default::default()
        };
        let input = "Cố Trường Ca tỏa kim quang bước ra. Cố Trường Ca ngẩng đầu gọi: \"Bệ hạ!\"";
        let (out, count) = restore_speaker_labels_from_meta(input, &ev);
        assert_eq!(count, 1);
        assert_eq!(out, "Cố Trường Ca tỏa kim quang bước ra. Tô Thanh Y ngẩng đầu gọi: \"Bệ hạ!\"");
    }

    #[test]
    fn test_f1_exact() {
        use super::super::types::{FrameCharacter, OcrItem, SpeakerNote, FrameEvidence};
        let ev = FrameEvidence {
            frame_index: 1,
            characters: vec![
                FrameCharacter { id: "char_to".into(), name: "Tô Thanh Y".into(), confidence: 0.95, appearance: "".into() },
                FrameCharacter { id: "char_co".into(), name: "Cố Trường Ca".into(), confidence: 0.95, appearance: "".into() },
            ],
            ocr_typed: vec![
                OcrItem { text: "BỆ HẠ!".into(), translated_vi: "Bệ hạ!".into(), kind: "dialogue".into(), speaker_id: "Tô Thanh Y".into(), bbox_2d: None },
                OcrItem { text: "ĐÃ QUA BAO LÂU RỒI?".into(), translated_vi: "Đã qua bao lâu rồi?".into(), kind: "dialogue".into(), speaker_id: "Cố Trường Ca".into(), bbox_2d: None },
                OcrItem { text: "… TRÒN NỬA THÁNG.".into(), translated_vi: "… Tròn nửa tháng.".into(), kind: "dialogue".into(), speaker_id: "Tô Thanh Y".into(), bbox_2d: None },
            ],
            speaker_meta: vec![
                SpeakerNote { index: 0, name: "Tô Thanh Y".into(), status: "confirmed".into(), addressed: "".into(), char_id: "char_to".into(), source: "vision".into() },
                SpeakerNote { index: 1, name: "Cố Trường Ca".into(), status: "confirmed".into(), addressed: "".into(), char_id: "char_co".into(), source: "vision".into() },
                SpeakerNote { index: 2, name: "Tô Thanh Y".into(), status: "confirmed".into(), addressed: "".into(), char_id: "char_to".into(), source: "vision".into() },
            ],
            ..Default::default()
        };
        let input = "Cố Trường Ca xuất hiện giữa dải sáng hoàng kim. Đứng phía sau, Cố Trường Ca cung kính gọi:\"Bệ hạ!\" Hắn hỏi:\"Đã qua bao lâu rồi?\" Nàng đáp:\". Tròn nửa tháng.\"";
        let (out, warns) = apply_gate(&std::collections::HashMap::from([(1, input.into())]), &[ev], "", 300);
        println!("F1 EXACT OUT: {}", out[&1]);
        println!("F1 EXACT WARNS: {:?}", warns);
        assert!(out[&1].contains("Tô Thanh Y cung kính gọi:\"Bệ hạ!\""), "{}", out[&1]);
    }
}
