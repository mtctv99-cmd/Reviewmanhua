use regex::Regex;

pub struct NarrationProcessor;

impl NarrationProcessor {
    /// Clean OCR text: remove junk chars, collapse whitespace
    pub fn clean_ocr_text(ocr_text: &str) -> String {
        let re = Regex::new(r"[\r\n\t]+").unwrap();
        let cleaned = re.replace_all(ocr_text, " ");
        let space_re = Regex::new(r"\s+").unwrap();
        space_re.replace_all(cleaned.trim(), " ").to_string()
    }

    /// Soft truncate: keep sentence boundaries, don't cut mid-word
    pub fn soft_truncate(text: &str, max_chars: usize) -> (String, bool) {
        let trimmed = text.trim();
        if trimmed.chars().count() <= max_chars {
            return (trimmed.to_string(), false);
        }

        let slice: String = trimmed.chars().take(max_chars).collect();
        let split_pos = slice
            .rfind(['.', '!', '?', ';', ',', ' '])
            .unwrap_or(slice.len());

        let truncated: String = slice.chars().take(split_pos).collect();
        let final_text = format!("{}...", truncated.trim_end_matches([',', ' ']));
        (final_text, true)
    }

    /// Add silence padding to audio duration
    pub fn add_silence_padding(duration_sec: f32, silence_sec: f32) -> f32 {
        duration_sec + silence_sec
    }

    /// Generate SRT timestamp format
    pub fn format_srt_time(seconds: f32) -> String {
        let millis = ((seconds - seconds.floor()) * 1000.0).round() as u32;
        let total_secs = seconds.floor() as u32;
        let mins = total_secs / 60;
        let secs = total_secs % 60;
        let hours = mins / 60;
        let mins = mins % 60;
        format!("{:02}:{:02}:{:02},{:03}", hours, mins, secs, millis)
    }

    /// Generate SRT content from segments
    pub fn generate_srt(
        texts: &[(f32, f32, &str)],
        fade_overlap: f32,
    ) -> String {
        let mut srt_lines = Vec::new();
        for (i, (start, end, text)) in texts.iter().enumerate() {
            if text.trim().is_empty() {
                continue;
            }
            let mut s = *start;
            let mut e = *end;
            if i > 0 {
                s += fade_overlap / 2.0;
            }
            if i < texts.len() - 1 {
                e -= fade_overlap / 2.0;
            }
            if s >= e {
                s = *start;
                e = *end;
            }
            srt_lines.push(format!("{}", i + 1));
            srt_lines.push(format!(
                "{} --> {}",
                Self::format_srt_time(s),
                Self::format_srt_time(e)
            ));
            srt_lines.push(text.to_string());
            srt_lines.push(String::new());
        }
        srt_lines.join("\n")
    }
}
