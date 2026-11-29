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

    // 3. Bóc markdown fences. Model đôi khi viết `,null]` / `,null}` thay vì đóng
    // chuỗi hoặc object; bỏ token lạc đó trước khi thử các bước sửa khác.
    let stripped = strip_markdown_fences(clean_text)
        .replace(",null:\"\"", "")
        .replace(",null]", "]")
        .replace(",null}", "}");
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

    // 4b. Đóng ngoặc sai thứ tự (model hay viết `[{..."]},{"..."}]` thay vì
    // `[{...},{"..."}]`): bỏ token lạc thay vì đoán/cắt dữ liệu.
    if let Some(repaired) = repair_bracket_order(&stripped) {
        if let Ok(val) = serde_json::from_str::<Value>(&repaired) {
            if val.is_object() || val.is_array() {
                return Some(val);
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

/// Bỏ các token đóng ngoặc lạc thứ tự. Model đôi khi đóng mảng trước khi đóng
/// object đang mở (`[{..."]},{"..."}]`), làm JSON hỏng dù nội dung vẫn đủ.
/// Cách sửa tất định: giữ nguyên dữ liệu, chỉ bỏ `]`/`}` không khớp ngoặc mở
/// trong cùng. Chỉ trả `Some` khi thực sự bỏ ít nhất một token và ngoặc đã cân
/// bằng trở lại; caller vẫn phải parse lại bằng serde_json để xác nhận.
fn repair_bracket_order(text: &str) -> Option<String> {
    let chars: Vec<char> = text.chars().collect();
    let start = chars.iter().position(|&c| c == '{' || c == '[')?;

    let mut out = String::with_capacity(text.len());
    let mut stack: Vec<char> = Vec::new();
    let mut in_string = false;
    let mut escape = false;
    let mut skipped = 0usize;

    for &ch in chars.iter().skip(start) {
        if in_string {
            out.push(ch);
            if escape {
                escape = false;
            } else if ch == '\\' {
                escape = true;
            } else if ch == '"' {
                in_string = false;
            }
            continue;
        }
        match ch {
            '"' => {
                in_string = true;
                out.push(ch);
            }
            '{' | '[' => {
                stack.push(ch);
                out.push(ch);
            }
            '}' | ']' => {
                let opening = if ch == '}' { '{' } else { '[' };
                if stack.last() == Some(&opening) {
                    stack.pop();
                    out.push(ch);
                    if stack.is_empty() {
                        // Đã đóng khối gốc: bỏ mọi lời dẫn sau JSON.
                        return if skipped > 0 { Some(out) } else { None };
                    }
                } else {
                    // Token lạc: nếu giữ lại thì dữ liệu phía sau bị dồn sai cấp.
                    skipped += 1;
                }
            }
            _ => out.push(ch),
        }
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

/// Kết quả quét object frame độc lập trong raw model.
///
/// Model thường trả `{"frames":[{...},{...}]}` nhưng có lúc bỏ dấu phẩy giữa các
/// object hoặc cắt cụt mảng. `parse_json_object` chỉ lấy object cân bằng đầu tiên
/// nên phần sau bị mất im lặng. Hàm này quét từng object có `frame_index` ở cấp
/// ngoài, kể cả khi cả khối không phải JSON hợp lệ.
#[derive(Debug, Clone, Default)]
pub struct FrameObjectScan {
    pub objects: Vec<Value>,
    /// Số object frame thực tế thấy trong raw (kể cả object parse lỗi).
    pub occurrences: usize,
    pub malformed: Vec<String>,
}

pub fn scan_frame_objects(text: &str) -> FrameObjectScan {
    let clean = strip_think_tags(text);
    let mut scan = FrameObjectScan::default();
    scan.occurrences = clean.matches("\"frame_index\"").count();
    let mut seen: std::collections::HashSet<i64> = std::collections::HashSet::new();
    let bytes = clean.as_bytes();
    let mut i = 0usize;
    let mut kept_spans: Vec<(usize, usize)> = Vec::new();
    while i < bytes.len() {
        if bytes[i] != b'{' {
            i += 1;
            continue;
        }
        let Some(end) = balanced_object_end(&clean, i) else {
            i += 1;
            continue;
        };
        let obj = &clean[i..end];
        if let Some(v) = parse_value_repaired(obj) {
            if let Some(idx) = v.get("frame_index").and_then(|x| x.as_i64()) {
                if seen.insert(idx) {
                    kept_spans.push((i, end));
                    scan.objects.push(v);
                }
                i = end;
                continue;
            }
        }
        i += 1;
    }
    // Fallback: model có lúc bỏ `},{` giữa hai frame, làm object sau dính vào
    // object trước. Mỗi key `"frame_index"` đánh dấu một frame; dựng lại frame
    // từ key đó tới trước key kế tiếp rồi parse có sửa lỗi.
    let positions: Vec<usize> = clean
        .match_indices("\"frame_index\"")
        .map(|(p, _)| p)
        .collect();
    for (k, &pos) in positions.iter().enumerate() {
        let Some(idx) = frame_index_at(&clean, pos) else {
            scan.malformed
                .push("key frame_index không đọc được số".to_string());
            continue;
        };
        if seen.contains(&idx) {
            // Nếu key này nằm trong object đã giữ (frame lồng/parse gộp) thì bỏ
            // qua; nằm ngoài mới là frame lặp thật.
            let inside_kept = kept_spans.iter().any(|(s, e)| pos >= *s && pos < *e);
            if !inside_kept {
                scan.malformed
                    .push(format!("frame_index {idx} bị lặp trong raw"));
            }
            continue;
        }
        let end = positions.get(k + 1).copied().unwrap_or(clean.len());
        let chunk = clean[pos..end].trim_end().trim_end_matches(',').trim_end();
        let wrapped = format!("{{{chunk}}}");
        if let Some(v) = parse_json_object(&wrapped) {
            if v.get("frame_index").and_then(|x| x.as_i64()) == Some(idx) {
                seen.insert(idx);
                scan.objects.push(v);
                continue;
            }
        }
        scan.malformed
            .push(format!("frame_index {idx} không parse được từ raw"));
    }
    scan.objects.sort_by_key(|v| {
        v.get("frame_index")
            .and_then(|x| x.as_i64())
            .unwrap_or(i64::MAX)
    });
    scan
}

fn parse_value_repaired(text: &str) -> Option<Value> {
    serde_json::from_str::<Value>(text).ok().or_else(|| {
        let smoothed = smooth_json_commas(text);
        serde_json::from_str::<Value>(&smoothed).ok()
    })
}

fn frame_index_at(text: &str, pos: usize) -> Option<i64> {
    let after = text.get(pos + "\"frame_index\"".len()..)?;
    let after = after.trim_start().strip_prefix(':')?.trim_start();
    let digits: String = after.chars().take_while(|c| c.is_ascii_digit()).collect();
    digits.parse().ok()
}

/// Vị trí kết thúc (byte, exclusive) của object cân bằng bắt đầu tại `start`.
fn balanced_object_end(text: &str, start: usize) -> Option<usize> {
    let b = text.as_bytes();
    let mut depth = 0i32;
    let mut in_str = false;
    let mut escape = false;
    let mut i = start;
    while i < b.len() {
        let c = b[i];
        if in_str {
            if escape {
                escape = false;
            } else if c == b'\\' {
                escape = true;
            } else if c == b'"' {
                in_str = false;
            }
        } else {
            match c {
                b'"' => in_str = true,
                b'{' => depth += 1,
                b'}' => {
                    depth -= 1;
                    if depth == 0 {
                        return Some(i + 1);
                    }
                }
                _ => {}
            }
        }
        i += 1;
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
    fn test_drops_stray_null_before_close() {
        let text = r#"{"frames":[{"frame_index":0,"beats":[{"type":"quote","spoken_text":"Cậu là Vô Diệu đúng không?",null]}]}]}"#;
        let result = parse_json_object(text).unwrap();
        assert_eq!(result["frames"][0]["frame_index"], 0);

        let text = r#"{"frames":[{"frame_index":0,"beats":[{"type":"quote","spoken_text":"OK",null:"","speaker":null}]}]}"#;
        assert!(parse_json_object(text).is_some());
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
    fn test_parse_json_with_misordered_array_close() {
        // Model đóng mảng trước khi đóng object: `[{..."]},{"..."}]` thay vì `[{...},{"..."}]`.
        let text = concat!(
            r#"{"frames":[{"frame_id":"F0","characters":[{"display_name":"A""#,
            r#"]},{"display_name":"B"}],"dialogues":[{"ocr_id":"F0:0"}]}],"#,
            r#""state_update":{"active_scene_id":"S1"}}"#
        );
        let result = parse_json_object(text).expect("repair misordered array close");
        assert_eq!(result["frames"].as_array().unwrap().len(), 1);
        let chars = result["frames"][0]["characters"].as_array().unwrap();
        assert_eq!(chars.len(), 2);
        assert_eq!(chars[0]["display_name"], "A");
        assert_eq!(chars[1]["display_name"], "B");
        assert_eq!(result["frames"][0]["dialogues"][0]["ocr_id"], "F0:0");
        assert_eq!(result["state_update"]["active_scene_id"], "S1");
    }

    #[test]
    fn test_misordered_close_repair_ignores_balanced_json() {
        // JSON cân bằng thì bước sửa ngoặc không được đụng vào.
        let text = r#"{"a":[1,2],"b":{"c":3}}"#;
        assert!(repair_bracket_order(text).is_none());
        assert_eq!(parse_json_object(text).unwrap()["b"]["c"], 3);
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

#[cfg(test)]
mod frame_scan_tests {
    use super::scan_frame_objects;

    #[test]
    fn scans_frames_when_commas_are_missing() {
        // Model bỏ dấu phẩy giữa các object: parse cả khối thất bại nhưng từng
        // object vẫn cân bằng và phải được giữ.
        let raw = r#"{"frames":[{"frame_index":6,"characters":[{"ref_id":"v1"}]}
        {"frame_index":7,"characters":[]}
        {"frame_index":8,"characters":[]}]}"#;
        let scan = scan_frame_objects(raw);
        assert_eq!(scan.occurrences, 3);
        assert_eq!(scan.objects.len(), 3);
        assert!(scan.malformed.is_empty());
    }

    #[test]
    fn scans_proper_json_without_counting_wrapper() {
        let raw = r#"{"frames":[{"frame_index":0},{"frame_index":1}]}"#;
        let scan = scan_frame_objects(raw);
        assert_eq!(scan.occurrences, 2);
        assert_eq!(scan.objects.len(), 2);
    }

    #[test]
    fn counts_unparseable_frame_object() {
        let raw = r#"{"frames":[{"frame_index":0,"x":1},{"frame_index":1,"x":}]}"#;
        let scan = scan_frame_objects(raw);
        assert_eq!(scan.objects.len(), 1);
        assert_eq!(scan.occurrences, 2);
        assert_eq!(scan.malformed.len(), 1);
    }

    #[test]
    fn duplicate_frame_index_is_reported_not_kept_twice() {
        let raw = r#"{"frames":[{"frame_index":2},{"frame_index":2}]}"#;
        let scan = scan_frame_objects(raw);
        assert_eq!(scan.occurrences, 2);
        assert_eq!(scan.objects.len(), 1);
        assert_eq!(scan.malformed.len(), 1);
    }
}

#[cfg(test)]
mod frame_scan_glued_tests {
    use super::scan_frame_objects;

    #[test]
    fn recovers_frames_when_object_separator_is_missing() {
        // Ca thật: F6 đóng bằng `}],` rồi frame kế tiếp bắt đầu bằng
        // `"frame_index":7` không có `{` và không có dấu phẩy ngăn cách.
        let raw = r#"{"frames":[{"frame_index":6,"characters":[],"ocr":[]}],"frame_index":7,"characters":[{"ref_id":"v1"}],"ocr":[]},{"frame_index":8,"characters":[],"ocr":[]}]}"#;
        let scan = scan_frame_objects(raw);
        let idxs: Vec<i64> = scan
            .objects
            .iter()
            .filter_map(|v| v.get("frame_index").and_then(|x| x.as_i64()))
            .collect();
        assert_eq!(idxs, vec![6, 7, 8]);
        assert_eq!(scan.occurrences, 3);
        assert!(scan.malformed.is_empty(), "{:?}", scan.malformed);
    }
}
