use std::collections::HashMap;

use regex::Regex;
use std::sync::OnceLock;

use super::types::{has_foreign_script, scrub_foreign_script, FrameEvidence};

/// Áp gate deterministic (0 LLM call) lên script của batch.
/// Trả về (script đã sạch, danh sách cảnh báo).
/// `max_chars` CHỈ áp cho lời dẫn thêm — thoại gốc trong "" không tính.
pub fn apply_gate(
    scripts: &HashMap<usize, String>,
    frames: &[FrameEvidence],
    prev_script: &str,
    max_chars: usize,
) -> (HashMap<usize, String>, Vec<String>) {
    let mut cleaned = HashMap::with_capacity(frames.len());
    let mut warnings = Vec::new();
    let mut prev_opening = opening_words(prev_script);

    for ev in frames {
        let fid = ev.frame_index;
        let mut text = sanitize(scripts.get(&fid).map(|s| s.as_str()).unwrap_or(""));

        // Script rỗng → dựng lại từ facts
        if text.is_empty() {
            text = sanitize(&rebuild_from_facts(ev));
            if text.is_empty() {
                text = "Khung cảnh tiếp diễn theo diễn biến câu chuyện.".to_string();
            }
            warnings.push(format!("frame {fid}: script rỗng, dựng fallback từ facts"));
        }

        // Restore OCR verbatim after sanitizer: OCR text is source material, not generated prose.
        let must = ev.must_include_lines();
        for line in &must {
            if !text.contains(&line.text) {
                let exact = format!("\"{}\"", line.text);
                if !text.is_empty() {
                    text.push(' ');
                }
                text.push_str(&exact);
                warnings.push(format!("frame {fid}: OCR {} được khôi phục nguyên văn", line.kind));
            }
        }

        // Chữ truyện bắt buộc thiếu → warning; OCR text không được paraphrase.
        let missing: Vec<&str> = must
            .iter()
            .map(|m| m.text.as_str())
            .filter(|t| !text.contains(*t))
            .collect();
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

        // max_chars CHỈ tính lời dẫn thêm — strip mọi nội dung trong "" (thoại gốc) rồi mới đo
        let narration_only: String = quote_re().replace_all(&text, "").into_owned();
        let narration_len = narration_only.chars().filter(|c| !c.is_whitespace()).count();
        if max_chars > 0 && narration_len > max_chars {
            warnings.push(format!(
                "frame {fid}: lời dẫn thêm {narration_len} ký tự vượt {max_chars} (thoại gốc không tính)"
            ));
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

        cleaned.insert(fid, text);
    }

    (cleaned, warnings)
}


/// Chuẩn hoá xưng hô đời thường sang phong cách tiên hiệp / cổ trang / manhua chuẩn mực.
pub fn normalize_xianxia_kinship(text: &str) -> String {
    static KINSHIP_PATTERNS: &[(&str, &str)] = &[
        (r"\bchị ta\b", "tỷ ấy"),
        (r"\bChị ta\b", "Tỷ ấy"),
        (r"\bchị gái\b", "tỷ tỷ"),
        (r"\bChị gái\b", "Tỷ tỷ"),
        (r"\bchị em\b", "tỷ muội"),
        (r"\bChị em\b", "Tỷ muội"),
        (r"\bem gái\b", "muội muội"),
        (r"\bEm gái\b", "Muội muội"),
        (r"\banh trai\b", "huynh trưởng"),
        (r"\bAnh trai\b", "Huynh trưởng"),
        (r"\banh em\b", "huynh đệ"),
        (r"\bAnh em\b", "Huynh đệ"),
    ];

    let mut result = text.to_string();
    for (pat, repl) in KINSHIP_PATTERNS {
        let re = Regex::new(pat).unwrap();
        result = re.replace_all(&result, *repl).into_owned();
    }
    result
}

/// Tự động sửa dấu câu cho quote để TTS không bị ngắt cụt câu giữa chừng:
/// - Đổi quote kết thúc bằng dấu phẩy hoặc chấm phẩy (,") thành (\.")
/// - Dọn dấu chấm dư thừa ngay sau dấu ngoặc kép (\."\.) thành (\.")
pub fn auto_fix_quote_punctuation(text: &str) -> String {
    static RE_COMMA_QUOTE: OnceLock<Regex> = OnceLock::new();
    let re_cq = RE_COMMA_QUOTE.get_or_init(|| Regex::new(r#"[,;]\s*""#).unwrap());
    let mut out = re_cq.replace_all(text, ".\"").into_owned();

    static RE_EXTRA_DOT: OnceLock<Regex> = OnceLock::new();
    let re_ed = RE_EXTRA_DOT.get_or_init(|| Regex::new(r#"([.!?]")\s*\."#).unwrap());
    out = re_ed.replace_all(&out, "$1").into_owned();
    out
}

/// Sanitizer deterministic nhiều lớp cho một script.
pub fn sanitize(text: &str) -> String {
    if text.is_empty() {
        return String::new();
    }

    let mut result = strip_citation_markers(text);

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
    result = strip_garbage_quotes(&result);

    // Lớp 8: Chuẩn hoá xưng hô sang phong cách tiên hiệp / cổ trang (tỷ muội, huynh đệ...)
    result = normalize_xianxia_kinship(&result);

    // Lớp 9: Tự động sửa quote cụt kết bằng dấu phẩy cho TTS
    result = auto_fix_quote_punctuation(&result);

    // Lớp 7: gọn whitespace
    collapse_whitespace(&result)
}

pub fn strip_citation_markers(text: &str) -> String {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)\[cite:\s*\d+(?:\s*,\s*\d+)*\]").unwrap())
        .replace_all(text, "")
        .into_owned()
}

fn strip_garbage_quotes(text: &str) -> String {
    static RE_QUOTES: OnceLock<Regex> = OnceLock::new();
    let re = RE_QUOTES.get_or_init(|| Regex::new(r#""([^"]*)""#).unwrap());
    re.replace_all(text, |caps: &regex::Captures| {
        let inside = caps.get(1).map(|m| m.as_str()).unwrap_or("");
        if super::types::is_pure_interjection_or_punctuation(inside) {
            String::new()
        } else {
            caps.get(0).map(|m| m.as_str()).unwrap_or("").to_string()
        }
    })
    .into_owned()
}

fn rebuild_from_facts(ev: &FrameEvidence) -> String {
    let must = ev.must_include_lines();
    let quotes: Vec<String> = must
        .iter()
        .filter(|m| !m.text.is_empty() && !has_foreign_script(&m.text))
        .map(|m| {
            let speaker = m.speaker.trim();
            if !speaker.is_empty() && speaker != "unknown_speaker" && speaker != "?" {
                if m.kind == "narration" || m.kind == "system" {
                    format!("\"{}\"", m.text)
                } else if m.kind == "inner_thought" {
                    format!("{speaker} thầm nghĩ: \"{}\"", m.text)
                } else {
                    format!("{speaker} nói: \"{}\"", m.text)
                }
            } else {
                format!("\"{}\"", m.text)
            }
        })
        .collect();

    let mut visual = scrub_foreign_script(ev.visual_event.trim());
    if visual.is_empty() {
        let loc = scrub_foreign_script(ev.location.trim());
        let emo = scrub_foreign_script(ev.emotion.trim());
        if !loc.is_empty() {
            visual = format!("Khung cảnh tại {}", loc);
        } else if !emo.is_empty() {
            visual = format!("Bầu không khí {}", emo);
        } else if !ev.characters_visible.is_empty() {
            visual = format!("Sự xuất hiện của {}", ev.characters_visible.join(", "));
        } else {
            visual = "Khung cảnh tiếp diễn phân đoạn truyện.".to_string();
        }
    }

    if quotes.is_empty() {
        visual
    } else if !visual.is_empty() {
        format!("{}. {}", visual, quotes.join(" "))
    } else {
        quotes.join(" ")
    }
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
    RE.get_or_init(|| Regex::new(r"\b(character_\d+|char_\d{2,3}|person_[A-Z])\b").unwrap())
}

fn quote_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#""[^"]*""#).unwrap())
}

fn uuid_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
            .unwrap()
    })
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
    fn test_auto_fix_quote_punctuation_and_xianxia_kinship() {
        let input = r#"Nàng quát: "Ngươi lừa gạt thân xác chị ta, khiến chị ta hương tiêu ngọc nát,". Rồi quay sang chị em nói: "Giết hắn!""#;
        let out = sanitize(input);
        assert!(!out.contains("chị ta"), "Phải đổi 'chị ta' thành 'tỷ ấy'");
        assert!(out.contains("tỷ ấy"), "Phải có 'tỷ ấy'");
        assert!(!out.contains("chị em"), "Phải đổi 'chị em' thành 'tỷ muội'");
        assert!(out.contains("tỷ muội"), "Phải có 'tỷ muội'");
        assert!(!out.contains(r#",""#), "Không được có quote kết thúc bằng dấu phẩy");
        assert!(out.contains(r#"nát.""#), "Dấu phẩy trong quote phải chuyển thành dấu chấm");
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
    fn test_max_chars_ignores_quoted_dialogue() {
        use std::collections::HashMap;
        use super::super::types::FrameEvidence;
        let ev = FrameEvidence {
            frame_index: 0,
            ..Default::default()
        };
        let mut scripts = HashMap::new();
        // Thoại gốc dài trong "" + lời dẫn ngắn → không warning vượt giới hạn
        scripts.insert(0, "Hắn quát: \"Ngươi thoát được sao, Chu Lão Ma, hôm nay ngươi phải chết ở đây!\"".to_string());
        let (_, warnings) = apply_gate(&scripts, std::slice::from_ref(&ev), "", 10);
        assert!(!warnings.iter().any(|w| w.contains("vượt")), "thoại gốc không tính vào max_chars: {warnings:?}");
        // Lời dẫn dài ngoài quote → warning
        scripts.insert(0, "Hắn gằn giọng với ánh mắt đầy căm phẫn và sát khí ngút trời: \"Đứng lại!\"".to_string());
        let (_, warnings) = apply_gate(&scripts, std::slice::from_ref(&ev), "", 10);
        assert!(warnings.iter().any(|w| w.contains("vượt")), "lời dẫn dài phải warning: {warnings:?}");
    }

    #[test]
    fn gate_restores_narration_and_system_ocr_verbatim() {
        use super::super::types::{FrameEvidence, OcrItem};
        let ev = FrameEvidence {
            frame_index: 21,
            ocr_typed: vec![
                OcrItem { text: "Mọi người đều gọi ông ta là lão ma".into(), translated_vi: "Mọi người đều gọi ông ta là lão ma".into(), kind: "narration".into(), speaker_id: "narrator".into() },
                OcrItem { text: "Cảnh báo: phong ấn đã vỡ".into(), translated_vi: "Cảnh báo: phong ấn đã vỡ".into(), kind: "system".into(), speaker_id: "system".into() },
            ],
            ..Default::default()
        };
        let scripts = HashMap::from([(21, "Ông ta sống có nhân tính hơn phần đông tu sĩ.".to_string())]);
        let (out, warnings) = apply_gate(&scripts, &[ev], "", 200);
        let text = out.get(&21).unwrap();
        assert!(text.contains("\"Mọi người đều gọi ông ta là lão ma\""));
        assert!(text.contains("\"Cảnh báo: phong ấn đã vỡ\""));
        assert!(warnings.iter().any(|w| w.contains("được khôi phục nguyên văn")));
    }

    #[test]
    fn gate_removes_citation_marker_without_dropping_story_text() {
        use super::super::types::{FrameEvidence, OcrItem};
        let ev = FrameEvidence {
            frame_index: 37,
            ocr_typed: vec![OcrItem { text: "Ta cần biết sự thật[cite: 2].".into(), translated_vi: "".into(), kind: "dialogue".into(), speaker_id: "hero".into() }],
            ..Default::default()
        };
        let scripts = HashMap::from([(37, "Hắn hỏi: \"Ta cần biết sự thật[cite: 2].\"".to_string())]);
        let (out, _) = apply_gate(&scripts, &[ev], "", 200);
        assert_eq!(out[&37], "Hắn hỏi: \"Ta cần biết sự thật.\"");
    }
}
