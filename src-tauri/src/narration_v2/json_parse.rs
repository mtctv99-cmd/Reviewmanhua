use regex::Regex;
use serde_json::Value;

/// Parse JSON object từ text có thể chứa markdown fences hoặc trích dẫn chưa escape
pub fn parse_json_object(text: &str) -> Option<Value> {
    let text = text.trim();
    if text.is_empty() {
        return None;
    }

    // 0. Bỏ thẻ <think>...</think> của các model suy luận (DeepSeek-R1 / Gemini Thinking)
    let clean_text = strip_think_tags(text);
    let clean_text = clean_text.trim();

    // 1. Thử parse trực tiếp
    if let Ok(val) = serde_json::from_str::<Value>(clean_text) {
        if val.is_object() || val.is_array() {
            return Some(val);
        }
    }

    // 2. Trích xuất chính xác khối bên trong ```json ... ``` (bỏ qua mọi lời dẫn trước/sau fence)
    if let Some(val) = extract_fenced_json(clean_text) {
        return Some(val);
    }

    // 3. Bóc markdown fences
    let stripped = strip_markdown_fences(clean_text);
    if let Ok(val) = serde_json::from_str::<Value>(&stripped) {
        if val.is_object() || val.is_array() {
            return Some(val);
        }
    }

    // 4. Trích xuất block JSON cân bằng ngoặc với cơ chế tự động sửa lỗi dấu ngoặc kép bên trong chuỗi tiếng Việt (Port từ v1)
    if let Some(pos) = stripped.find('{') {
        if let Some(repaired) = extract_balanced_object_with_repair(&stripped, pos) {
            if let Ok(val) = serde_json::from_str::<Value>(&repaired) {
                if val.is_object() || val.is_array() {
                    return Some(val);
                }
            }
            // Sửa dấu phẩy kép hoặc phẩy thừa cuối mảng
            let smoothed = smooth_json_commas(&repaired);
            if let Ok(val) = serde_json::from_str::<Value>(&smoothed) {
                if val.is_object() || val.is_array() {
                    return Some(val);
                }
            }
        }
    }

    // 5. Fallback: trích xuất theo vị trí { ... } hoặc [ ... ]
    if let Some(val) = extract_json_from_text(&stripped) {
        return Some(val);
    }

    // 6. Balanced brace repair
    if let Some(val) = repair_json_braces(&stripped) {
        return Some(val);
    }

    None
}

fn strip_think_tags(text: &str) -> String {
    let re = Regex::new(r"(?s)<think>.*?</think>").unwrap();
    re.replace_all(text, "").to_string()
}

fn extract_fenced_json(text: &str) -> Option<Value> {
    let re = Regex::new(r"(?s)```(?:json)?\s*([\s\S]*?)\s*```").ok()?;
    for cap in re.captures_iter(text) {
        if let Some(m) = cap.get(1) {
            let inner = m.as_str().trim();
            if let Ok(val) = serde_json::from_str::<Value>(inner) {
                if val.is_object() || val.is_array() {
                    return Some(val);
                }
            }
            if let Some(pos) = inner.find('{') {
                if let Some(repaired) = extract_balanced_object_with_repair(inner, pos) {
                    if let Ok(val) = serde_json::from_str::<Value>(&repaired) {
                        if val.is_object() || val.is_array() {
                            return Some(val);
                        }
                    }
                }
            }
        }
    }
    None
}

fn strip_markdown_fences(text: &str) -> String {
    let fence_re = Regex::new(r"(?m)^```(?:json)?\s*$").unwrap();
    fence_re.replace_all(text, "").to_string()
}

fn smooth_json_commas(text: &str) -> String {
    let re_commas = Regex::new(r",(\s*,)+").unwrap();
    let s = re_commas.replace_all(text, ",");
    let re_trailing = Regex::new(r",(\s*[\]}])").unwrap();
    re_trailing.replace_all(&s, "$1").to_string()
}

fn extract_balanced_object_with_repair(src: &str, start: usize) -> Option<String> {
    let n = src.len();
    if start >= n || !src[start..].starts_with('{') {
        return None;
    }

    let mut out = String::with_capacity(n - start);
    let chars: Vec<char> = src[start..].chars().collect();
    let num_chars = chars.len();

    let mut i = 0;
    let mut depth = 0;
    let mut in_string = false;
    let mut escape = false;

    while i < num_chars {
        let ch = chars[i];
        if in_string {
            if escape {
                out.push(ch);
                escape = false;
                i += 1;
                continue;
            }
            if ch == '\\' {
                out.push(ch);
                escape = true;
                i += 1;
                continue;
            }
            if ch == '"' {
                // Kiểm tra xem đây có phải kết thúc chuỗi thật không hay là dấu ngoặc kép trích dẫn trong văn bản tiếng Việt
                let mut j = i + 1;
                while j < num_chars && (chars[j] == ' ' || chars[j] == '\t' || chars[j] == '\r' || chars[j] == '\n') {
                    j += 1;
                }
                let next_char = if j < num_chars { chars[j] } else { '\0' };
                if next_char == ',' || next_char == '}' || next_char == ']' || next_char == ':' {
                    in_string = false;
                    out.push('"');
                } else {
                    // Dấu ngoặc kép bên trong chuỗi không được escape -> tự động thêm escape \"
                    out.push_str("\\\"");
                }
                i += 1;
                continue;
            }
            out.push(ch);
            i += 1;
            continue;
        }

        // Ngoài chuỗi
        if ch == '"' {
            let mut j = i + 1;
            while j < num_chars && (chars[j] == ' ' || chars[j] == '\t' || chars[j] == '\r' || chars[j] == '\n') {
                j += 1;
            }
            let next_char = if j < num_chars { chars[j] } else { '\0' };
            if next_char == ']' || next_char == '}' || next_char == ',' {
                // Stray quote -> bỏ qua
                i += 1;
                continue;
            }
            in_string = true;
            out.push(ch);
            i += 1;
            continue;
        }

        out.push(ch);
        if ch == '{' {
            depth += 1;
        } else if ch == '}' {
            depth -= 1;
            if depth == 0 {
                return Some(out);
            }
        }
        i += 1;
    }

    None
}

fn extract_json_from_text(text: &str) -> Option<Value> {
    let (start_char, end_char) = if let Some(pos) = text.find('{') {
        (pos, '}')
    } else if let Some(pos) = text.find('[') {
        (pos, ']')
    } else {
        return None;
    };

    let last_pos = text.rfind(end_char)?;
    if last_pos <= start_char {
        return None;
    }

    let candidate = &text[start_char..=last_pos];
    serde_json::from_str::<Value>(candidate).ok()
}

fn repair_json_braces(text: &str) -> Option<Value> {
    // 5.1 Thử đóng ngoặc trực tiếp
    let open_braces = text.chars().filter(|&c| c == '{').count() as i32;
    let close_braces = text.chars().filter(|&c| c == '}').count() as i32;
    let open_brackets = text.chars().filter(|&c| c == '[').count() as i32;
    let close_brackets = text.chars().filter(|&c| c == ']').count() as i32;

    let brace_diff = open_braces - close_braces;
    let bracket_diff = open_brackets - close_brackets;

    let mut repaired = text.to_string();
    for _ in 0..bracket_diff {
        repaired.push(']');
    }
    for _ in 0..brace_diff {
        repaired.push('}');
    }

    if let Ok(val) = serde_json::from_str::<Value>(&repaired) {
        return Some(val);
    }

    // 5.2 Nếu bị cụt dở ở một phần tử JSON (ví dụ đang viết dở trong object mảng), cắt lùi về dấu `}` hoặc `]` gần nhất rồi đóng tiếp
    if let Some(last_clean_obj_pos) = text.rfind('}') {
        let truncated = &text[..=last_clean_obj_pos];
        let t_open_braces = truncated.chars().filter(|&c| c == '{').count() as i32;
        let t_close_braces = truncated.chars().filter(|&c| c == '}').count() as i32;
        let t_open_brackets = truncated.chars().filter(|&c| c == '[').count() as i32;
        let t_close_brackets = truncated.chars().filter(|&c| c == ']').count() as i32;

        let mut rep = truncated.to_string();
        for _ in 0..(t_open_brackets - t_close_brackets) {
            rep.push(']');
        }
        for _ in 0..(t_open_braces - t_close_braces) {
            rep.push('}');
        }
        if let Ok(val) = serde_json::from_str::<Value>(&rep) {
            return Some(val);
        }
    }

    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_plain_json() {
        let text = r#"{"key": "value"}"#;
        let result = parse_json_object(text);
        assert!(result.is_some());
        assert_eq!(result.unwrap()["key"], "value");
    }

    #[test]
    fn test_parse_fenced_json() {
        let text = "```json\n{\"key\": \"value\"}\n```";
        let result = parse_json_object(text);
        assert_eq!(result.unwrap()["key"], "value");
    }

    #[test]
    fn test_parse_truncated_fenced_json_response() {
        let text = "```json\n{\"scripts\":[{\"frame_index\":6456,\"text\":\"Lời kể\"}]";
        let result = parse_json_object(text).expect("recover complete object from truncated fence");
        assert_eq!(result["scripts"][0]["frame_index"], 6456);
        assert_eq!(result["scripts"][0]["text"], "Lời kể");
    }

    #[test]
    fn test_parse_fenced_json_with_prose() {
        let text = "Kết quả:\n```json\n{\"key\": \"value\"}\n```\nHoàn tất.";
        let result = parse_json_object(text).expect("extract JSON from prose and fence");
        assert_eq!(result["key"], "value");
    }

    #[test]
    fn test_parse_json_with_unescaped_quotes_vietnamese() {
        let text = r#"{"visual_event": "Nhân vật thi triển chiêu "Bất Tử Vương" rực sáng"}"#;
        let result = parse_json_object(text);
        assert!(result.is_some());
        assert!(result.unwrap()["visual_event"].as_str().unwrap().contains("Bất Tử Vương"));
    }

    #[test]
    fn test_parse_json_in_text() {
        let text = "Here is the result: {\"a\": 1} and more text";
        let result = parse_json_object(text);
        assert!(result.is_some());
        assert_eq!(result.unwrap()["a"], 1);
    }

    #[test]
    fn test_unclosed_brace_repair() {
        let text = r#"{"key": "value""#;
        let result = parse_json_object(text);
        assert!(result.is_some());
    }

    #[test]
    fn test_empty_returns_none() {
        assert!(parse_json_object("").is_none());
        assert!(parse_json_object("   ").is_none());
    }
}
