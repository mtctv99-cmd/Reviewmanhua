//! Entity registry: danh tính cố định cho nhân vật.
//!
//! Nguyên tắc:
//! - Mọi API trả `entity_id`; `display_name` luôn lấy từ record (tên dài chuẩn).
//! - Tên KHÔNG bao giờ là khoá luân chuyển — tên/bí danh chỉ là alias trỏ về id.
//! - `StoryMemorySnapshot.entity_aliases` là map id→id (gộp nhân vật), KHÔNG phải
//!   alias tên. Nó chỉ được dùng để REDIRECT id cũ sang id mới.
//! - Alias tên lấy từ `CharacterProfile.aliases` + luật token-suffix có kiểm soát
//!   ("Tiểu Mạt" là hậu tố token của "Tô Tiểu Mạt").

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::story_db::CharacterProfile;
use crate::story_memory::StoryMemorySnapshot;

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct EntityRecord {
    pub entity_id: String,
    pub display_name: String,
    pub aliases: Vec<String>,
    pub appearance: String,
    pub gender: String,
    pub role: String,
    pub first_frame: Option<usize>,
    pub last_frame: Option<usize>,
    /// story_art | story_memory | director
    pub source: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct AliasAddition {
    pub entity_id: String,
    pub alias: String,
    /// OCR id (Fx:y) làm bằng chứng; registry không tự kiểm chứng — Director
    /// normalize kiểm alias có xuất hiện nguyên văn trong OCR đó trước khi gọi.
    pub evidence_ocr_id: String,
}

/// Chuẩn hoá tên để so khớp: lowercase, gộp whitespace, bỏ dấu câu, GIỮ dấu tiếng Việt.
pub fn name_key(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for ch in raw.chars() {
        if ch.is_alphanumeric() {
            out.extend(ch.to_lowercase());
        } else {
            out.push(' ');
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn token_list(text: &str) -> Vec<String> {
    name_key(text)
        .split_whitespace()
        .map(str::to_string)
        .collect()
}

/// `needle` xuất hiện trong `haystack` như một dãy token liên tiếp.
fn token_contains(haystack: &str, needle: &str) -> bool {
    let h = token_list(haystack);
    let n = token_list(needle);
    if n.is_empty() || n.len() > h.len() {
        return false;
    }
    h.windows(n.len()).any(|w| w == n.as_slice())
}

/// `short` là dãy token hậu tố (ngắn hơn) của `long`.
fn token_suffix_of(short: &str, long: &str) -> bool {
    let s = token_list(short);
    let l = token_list(long);
    s.len() >= 2 && s.len() < l.len() && l.ends_with(&s)
}

#[derive(Debug, Clone, Default)]
pub struct EntityRegistry {
    records: Vec<EntityRecord>,
    /// name_key(tên/bí danh) -> entity_id.
    alias_index: BTreeMap<String, String>,
    /// id cũ -> id chuẩn (từ StoryMemorySnapshot.entity_aliases hoặc gộp token-suffix).
    merged_ids: BTreeMap<String, String>,
}

impl EntityRegistry {
    pub fn new() -> Self {
        Self::default()
    }

    /// Nạp nhân vật từ Story Art (SQLite `characters`): canonical_name + aliases.
    pub fn from_character_profiles(chars: &[CharacterProfile]) -> Self {
        let mut reg = Self::default();
        for ch in chars {
            let id = reg.insert_record(
                &ch.canonical_name,
                &ch.aliases,
                &ch.appearance,
                &ch.gender,
                &ch.role,
                "story_art",
            );
            // Giữ id riêng của Story Art (char_…) thay vì id băm tự sinh.
            if !ch.id.trim().is_empty() {
                reg.assign_id(&id, ch.id.trim());
            }
        }
        reg
    }

    /// Đổi id băm sang id chuẩn của Story Art khi id đó còn trống.
    fn assign_id(&mut self, current: &str, wanted: &str) {
        if current == wanted || wanted.is_empty() {
            return;
        }
        if self.records.iter().any(|r| r.entity_id == wanted) || self.merged_ids.contains_key(wanted)
        {
            return;
        }
        let Some(rec) = self.records.iter_mut().find(|r| r.entity_id == current) else {
            return;
        };
        rec.entity_id = wanted.to_string();
        for value in self.alias_index.values_mut() {
            if value == current {
                *value = wanted.to_string();
            }
        }
        for value in self.merged_ids.values_mut() {
            if value == current {
                *value = wanted.to_string();
            }
        }
    }

    /// Gộp entity + redirect id từ Story Memory.
    /// `entity_aliases` là map id→id (gộp nhân vật) — không bao giờ dựng alias tên từ đây.
    pub fn merge_story_memory(&mut self, snap: &StoryMemorySnapshot) {
        for entity in &snap.entities {
            let name = entity.name.trim();
            if name.is_empty() {
                continue;
            }
            let id = self.insert_record(
                name,
                &[],
                &entity.appearance,
                "",
                &entity.status,
                "story_memory",
            );
            if !entity.id.trim().is_empty() && entity.id != id {
                self.merged_ids.insert(entity.id.clone(), id);
            }
        }
        // Redirect id cũ -> id mới, resolve chuỗi.
        for (from, to) in &snap.entity_aliases {
            let from = from.trim();
            let to = to.trim();
            if from.is_empty() || to.is_empty() || from == to {
                continue;
            }
            let target = self.follow_merged(to);
            self.merged_ids.insert(from.to_string(), target);
        }
    }

    pub fn insert_record(
        &mut self,
        display_name: &str,
        aliases: &[String],
        appearance: &str,
        gender: &str,
        role: &str,
        source: &str,
    ) -> String {
        let display = display_name.split_whitespace().collect::<Vec<_>>().join(" ");
        let key = name_key(&display);
        if key.is_empty() {
            return String::new();
        }
        if let Some(existing) = self.alias_index.get(&key).cloned() {
            self.enrich(&existing, aliases, appearance);
            return existing;
        }
        let id = format!("ent_{:x}", fnv1a(&key));
        // Tránh đụng id với record đã có (hash trùng cực hiếm): thêm hậu tố.
        let mut final_id = id.clone();
        let mut salt = 4u32;
        while self.records.iter().any(|r| r.entity_id == final_id) || self.merged_ids.contains_key(&final_id) {
            final_id = format!("{id}_{salt:x}");
            salt += 1;
            if salt == 0 {
                break;
            }
        }
        let mut record = EntityRecord {
            entity_id: final_id.clone(),
            display_name: display,
            aliases: Vec::new(),
            appearance: appearance.trim().to_string(),
            gender: gender.trim().to_string(),
            role: role.trim().to_string(),
            first_frame: None,
            last_frame: None,
            source: source.to_string(),
        };
        for alias in aliases {
            push_unique(&mut record.aliases, alias);
        }
        self.alias_index.insert(key, final_id.clone());
        for alias in &record.aliases {
            let alias_key = name_key(alias);
            if !alias_key.is_empty() && !self.alias_index.contains_key(&alias_key) {
                self.alias_index.insert(alias_key, final_id.clone());
            }
        }
        self.records.push(record);
        final_id
    }

    fn enrich(&mut self, entity_id: &str, aliases: &[String], appearance: &str) {
        if let Some(rec) = self.records.iter_mut().find(|r| r.entity_id == entity_id) {
            for alias in aliases {
                push_unique(&mut rec.aliases, alias);
            }
            if rec.appearance.trim().is_empty() && !appearance.trim().is_empty() {
                rec.appearance = appearance.trim().to_string();
            }
            for alias in rec.aliases.clone() {
                let key = name_key(&alias);
                if !key.is_empty() && !self.alias_index.contains_key(&key) {
                    self.alias_index.insert(key, entity_id.to_string());
                }
            }
        }
    }

    /// Gộp record ngắn vào record dài khi tên ngắn là hậu tố token của tên dài.
    /// Chỉ chạy khi tên ngắn >=2 token, là hậu tố của ĐÚNG MỘT record dài hơn,
    /// và cả hai đến từ story_art/story_memory. Trả về mô tả các lần gộp.
    pub fn derive_token_suffix_aliases(&mut self) -> Vec<String> {
        let mut actions = Vec::new();
        let snapshot = self.records.clone();
        for short in &snapshot {
            if short.display_name.trim().is_empty() {
                continue;
            }
            if !matches!(short.source.as_str(), "story_art" | "story_memory") {
                continue;
            }
            let short_tokens = token_list(&short.display_name).len();
            if short_tokens < 2 {
                continue;
            }
            let candidates: Vec<EntityRecord> = snapshot
                .iter()
                .filter(|long| {
                    long.entity_id != short.entity_id
                        && matches!(long.source.as_str(), "story_art" | "story_memory")
                        && token_suffix_of(&short.display_name, &long.display_name)
                })
                .cloned()
                .collect();
            if candidates.len() != 1 {
                continue;
            }
            let long = &candidates[0];
            let long_id = long.entity_id.clone();
            let short_id = short.entity_id.clone();
            if self.records.iter().all(|r| r.entity_id != short_id)
                || self.records.iter().all(|r| r.entity_id != long_id)
            {
                continue;
            }
            // Chuyển alias + id sang record dài.
            let short_aliases = short.aliases.clone();
            let short_display = short.display_name.clone();
            {
                if let Some(rec) = self.records.iter_mut().find(|r| r.entity_id == long_id) {
                    for alias in short_aliases {
                        push_unique(&mut rec.aliases, &alias);
                    }
                    push_unique(&mut rec.aliases, &short_display);
                }
            }
            self.merged_ids.insert(short_id.clone(), long_id.clone());
            self.records.retain(|r| r.entity_id != short_id);
            for value in self.alias_index.values_mut() {
                if *value == short_id {
                    *value = long_id.clone();
                }
            }
            let short_key = name_key(&short_display);
            if !short_key.is_empty() {
                self.alias_index.insert(short_key, long_id.clone());
            }
            actions.push(format!(
                "gộp '{}' vào '{}' (hậu tố tên)",
                short_display,
                self.display_name(&long_id)
            ));
        }
        actions
    }

    fn follow_merged(&self, id: &str) -> String {
        let mut current = id.to_string();
        let mut hops = 0usize;
        while let Some(next) = self.merged_ids.get(&current) {
            if *next == current || hops > 8 {
                break;
            }
            current = next.clone();
            hops += 1;
        }
        current
    }

    /// Khớp chính xác display/alias (so khớp biên token, alias dài nhất thắng).
    pub fn resolve(&self, raw: &str) -> Option<&EntityRecord> {
        let key = name_key(raw);
        if key.is_empty() {
            return None;
        }
        if let Some(id) = self.alias_index.get(&key) {
            let id = self.follow_merged(id);
            if let Some(rec) = self.records.iter().find(|r| r.entity_id == id) {
                return Some(rec);
            }
        }
        // raw có thể chứa tên kèm chú thích: "Tô Tiểu Mạt (Tiểu Mạt)".
        let mut best: Option<(&EntityRecord, usize)> = None;
        for rec in &self.records {
            for name in std::iter::once(&rec.display_name).chain(rec.aliases.iter()) {
                let candidate = name_key(name);
                if candidate.is_empty() || !token_contains(&key, &candidate) {
                    continue;
                }
                let len = candidate.chars().count();
                if best.map_or(true, |(_, best_len)| len > best_len) {
                    best = Some((rec, len));
                }
            }
        }
        best.map(|(rec, _)| rec)
    }

    /// Mọi entity được nhắc nguyên văn trong text, theo thứ tự xuất hiện
    /// (không chồng lấn; tên dài thắng trên cùng vị trí).
    pub fn resolve_token_in(&self, text: &str) -> Vec<&EntityRecord> {
        struct Hit<'a> {
            start: usize,
            len: usize,
            rec: &'a EntityRecord,
        }
        let key = name_key(text);
        let words: Vec<String> = key.split_whitespace().map(str::to_string).collect();
        if words.is_empty() {
            return Vec::new();
        }
        let mut hits: Vec<Hit<'_>> = Vec::new();
        for rec in &self.records {
            for name in std::iter::once(&rec.display_name).chain(rec.aliases.iter()) {
                let candidate = token_list(name);
                if candidate.is_empty() || candidate.len() > words.len() {
                    continue;
                }
                for start in 0..=(words.len() - candidate.len()) {
                    if words[start..start + candidate.len()] == candidate[..] {
                        hits.push(Hit {
                            start,
                            len: candidate.len(),
                            rec,
                        });
                    }
                }
            }
        }
        hits.sort_by(|a, b| a.start.cmp(&b.start).then(b.len.cmp(&a.len)));
        let mut taken = vec![false; words.len()];
        let mut out: Vec<&EntityRecord> = Vec::new();
        for hit in hits {
            if (hit.start..hit.start + hit.len).any(|i| taken[i]) {
                continue;
            }
            for i in hit.start..hit.start + hit.len {
                taken[i] = true;
            }
            if !out.iter().any(|r| r.entity_id == hit.rec.entity_id) {
                out.push(hit.rec);
            }
        }
        out
    }

    /// Trả entity_id đã áp redirect id cũ -> mới; None nếu không nhận ra.
    pub fn resolve_or_unknown(&self, raw: &str) -> Option<String> {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return None;
        }
        if self.merged_ids.contains_key(trimmed) {
            let id = self.follow_merged(trimmed);
            if self.records.iter().any(|r| r.entity_id == id) {
                return Some(id);
            }
        }
        if let Some(rec) = self.records.iter().find(|r| r.entity_id == trimmed) {
            return Some(rec.entity_id.clone());
        }
        self.resolve(trimmed).map(|rec| rec.entity_id.clone())
    }

    /// Tên dài chuẩn để render. id không tồn tại -> chuỗi rỗng (caller tự quyết).
    pub fn display_name(&self, entity_id: &str) -> &str {
        let id = self.follow_merged(entity_id);
        self.records
            .iter()
            .find(|r| r.entity_id == id)
            .map(|r| r.display_name.as_str())
            .unwrap_or("")
    }

    pub fn is_valid_id(&self, id: &str) -> bool {
        let id = self.follow_merged(id);
        self.records.iter().any(|r| r.entity_id == id)
    }

    pub fn record(&self, entity_id: &str) -> Option<&EntityRecord> {
        let id = self.follow_merged(entity_id);
        self.records.iter().find(|r| r.entity_id == id)
    }

    pub fn records(&self) -> &[EntityRecord] {
        &self.records
    }

    pub fn redirects(&self) -> &BTreeMap<String, String> {
        &self.merged_ids
    }

    /// Thêm bí danh đã xác nhận. Từ chối alias <2 ký tự hoặc đã thuộc entity khác.
    pub fn add_alias(&mut self, entity_id: &str, alias: &str) -> bool {
        let alias = alias.trim();
        if alias.chars().count() < 2 {
            return false;
        }
        let id = self.follow_merged(entity_id);
        if !self.records.iter().any(|r| r.entity_id == id) {
            return false;
        }
        let key = name_key(alias);
        if key.is_empty() {
            return false;
        }
        if let Some(existing) = self.alias_index.get(&key) {
            return self.follow_merged(existing) == id;
        }
        self.alias_index.insert(key, id.clone());
        if let Some(rec) = self.records.iter_mut().find(|r| r.entity_id == id) {
            push_unique(&mut rec.aliases, alias);
        }
        true
    }

    pub fn add_alias_raw(&mut self, entity_id: &str, alias: &str) {
        let alias = alias.trim();
        let key = name_key(alias);
        if key.is_empty() {
            return;
        }
        let id = self.follow_merged(entity_id);
        self.alias_index.insert(key, id.clone());
        if let Some(rec) = self.records.iter_mut().find(|r| r.entity_id == id) {
            push_unique(&mut rec.aliases, alias);
        }
    }

    pub fn note_seen(&mut self, entity_id: &str, frame: usize) {
        let id = self.follow_merged(entity_id);
        if let Some(rec) = self.records.iter_mut().find(|r| r.entity_id == id) {
            if rec.first_frame.map_or(true, |f| frame < f) {
                rec.first_frame = Some(frame);
            }
            if rec.last_frame.map_or(true, |f| frame > f) {
                rec.last_frame = Some(frame);
            }
        }
    }

    /// Khối glossary cho prompt Call 2/3; cắt theo `cap` ký tự.
    pub fn glossary_block(&self, cap: usize) -> String {
        let mut out = String::new();
        for rec in &self.records {
            if rec.display_name.trim().is_empty() {
                continue;
            }
            let mut line = format!("- {} [{}]", rec.display_name, rec.entity_id);
            if !rec.aliases.is_empty() {
                line.push_str(&format!(" | bí danh: {}", rec.aliases.join(", ")));
            }
            if !rec.role.is_empty() {
                line.push_str(&format!(" | vai: {}", rec.role));
            }
            if !rec.appearance.is_empty() {
                line.push_str(&format!(
                    " | ngoại hình: {}",
                    truncate_chars(&rec.appearance, 80)
                ));
            }
            if out.chars().count() + line.chars().count() + 1 > cap {
                break;
            }
            out.push_str(&line);
            out.push('\n');
        }
        out
    }

    pub fn snapshot(&self) -> Vec<EntityRecord> {
        self.records.clone()
    }

    pub fn load_snapshot(&mut self, records: Vec<EntityRecord>) {
        self.records.clear();
        self.alias_index.clear();
        self.records = records;
        self.rebuild_index();
    }

    pub fn load_redirects(&mut self, redirects: BTreeMap<String, String>) {
        self.merged_ids = redirects;
    }

    fn rebuild_index(&mut self) {
        self.alias_index.clear();
        for rec in &self.records {
            let key = name_key(&rec.display_name);
            if !key.is_empty() {
                self.alias_index.insert(key, rec.entity_id.clone());
            }
            for alias in &rec.aliases {
                let key = name_key(alias);
                if !key.is_empty() && !self.alias_index.contains_key(&key) {
                    self.alias_index.insert(key, rec.entity_id.clone());
                }
            }
        }
        let remaps: Vec<(String, String)> = self
            .alias_index
            .iter()
            .map(|(key, value)| (key.clone(), self.follow_merged(value)))
            .collect();
        for (key, value) in remaps {
            self.alias_index.insert(key, value);
        }
    }
}

fn push_unique(list: &mut Vec<String>, value: &str) {
    let value = value.trim();
    if value.is_empty() {
        return;
    }
    let key = name_key(value);
    if list.iter().any(|existing| name_key(existing) == key) {
        return;
    }
    list.push(value.to_string());
}

fn truncate_chars(text: &str, max: usize) -> String {
    if text.chars().count() <= max {
        return text.to_string();
    }
    let mut out: String = text.chars().take(max).collect();
    out.push('…');
    out
}

fn fnv1a(text: &str) -> u64 {
    let mut hash = 0xcbf2_9ce4_8422_2325u64;
    for byte in text.as_bytes() {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::FrameEvidence;

    fn profile(id: &str, name: &str, aliases: &[&str]) -> CharacterProfile {
        CharacterProfile {
            id: id.to_string(),
            story_id: "s1".to_string(),
            canonical_name: name.to_string(),
            aliases: aliases.iter().map(|s| s.to_string()).collect(),
            gender: String::new(),
            role: String::new(),
            appearance: String::new(),
            speech_style: String::new(),
            description: String::new(),
        }
    }

    #[test]
    fn token_suffix_alias_maps_short_name_to_long_entity() {
        let mut reg = EntityRegistry::new();
        let long_id = reg.insert_record("Tô Tiểu Mạt", &[], "", "", "", "story_art");
        let short_id = reg.insert_record("Tiểu Mạt", &[], "", "", "", "story_art");
        assert_ne!(long_id, short_id);
        let actions = reg.derive_token_suffix_aliases();
        assert_eq!(actions.len(), 1, "{actions:?}");
        let resolved_short = reg.resolve("Tiểu Mạt").expect("short resolves");
        let resolved_long = reg.resolve("Tô Tiểu Mạt").expect("long resolves");
        assert_eq!(resolved_short.entity_id, long_id);
        assert_eq!(resolved_long.entity_id, long_id);
        assert_eq!(reg.display_name(&long_id), "Tô Tiểu Mạt");
        assert_eq!(reg.resolve_or_unknown("Tiểu Mạt").as_deref(), Some(long_id.as_str()));
        // Tên khác không bị gộp.
        assert!(reg.resolve("Tô Cẩu Thặng").is_none());
    }

    #[test]
    fn single_token_short_name_is_not_merged() {
        let mut reg = EntityRegistry::new();
        reg.insert_record("Tô Tiểu Mạt", &[], "", "", "", "story_art");
        reg.insert_record("Mạt", &[], "", "", "", "story_art");
        assert!(reg.derive_token_suffix_aliases().is_empty());
        assert_ne!(
            reg.resolve("Mạt").unwrap().entity_id,
            reg.resolve("Tô Tiểu Mạt").unwrap().entity_id
        );
    }

    #[test]
    fn story_memory_aliases_redirect_ids_and_never_become_names() {
        let mut snap = StoryMemorySnapshot::default();
        snap.entities = vec![crate::story_memory::StoryEntity {
            id: "e_new".to_string(),
            name: "Tô Cẩu Thặng".to_string(),
            ..Default::default()
        }];
        snap.entity_aliases
            .insert("e_old".to_string(), "e_new".to_string());
        let mut reg = EntityRegistry::new();
        reg.merge_story_memory(&snap);
        let id = reg
            .resolve_or_unknown("e_old")
            .expect("old id redirects");
        assert_eq!(id, reg.resolve("Tô Cẩu Thặng").unwrap().entity_id);
        assert_eq!(reg.resolve_or_unknown("e_new").as_deref(), Some(id.as_str()));
        // id KHÔNG trở thành tên có thể resolve.
        assert!(reg.resolve("e_old").is_none());
    }

    #[test]
    fn alias_guards_reject_short_and_conflicting_aliases() {
        let mut reg = EntityRegistry::new();
        let a = reg.insert_record("Tô Tiểu Mạt", &[], "", "", "", "story_art");
        let b = reg.insert_record("Tô Cẩu Thặng", &[], "", "", "", "story_art");
        assert!(!reg.add_alias(&a, "M"));
        assert!(reg.add_alias(&a, "Tiểu Mạt"));
        assert!(!reg.add_alias(&b, "Tiểu Mạt"));
        assert_eq!(reg.resolve("Tiểu Mạt").unwrap().entity_id, a);
        assert_eq!(reg.display_name(&a), "Tô Tiểu Mạt");
    }

    #[test]
    fn resolve_token_in_prefers_longest_name_and_keeps_order() {
        let mut reg = EntityRegistry::new();
        reg.insert_record("Tô Tiểu Mạt", &[], "", "", "", "story_art");
        reg.insert_record("Thủy Vân", &[], "", "", "", "story_art");
        let hits = reg.resolve_token_in("Thủy Vân hỏi Tô Tiểu Mạt có nghe không");
        let names: Vec<&str> = hits.iter().map(|r| r.display_name.as_str()).collect();
        assert_eq!(names, vec!["Thủy Vân", "Tô Tiểu Mạt"]);
    }

    #[test]
    fn snapshot_round_trip_rebuilds_aliases() {
        let mut reg = EntityRegistry::new();
        let id = reg.insert_record("Tô Tiểu Mạt", &["Mạt Mạt".to_string()], "", "", "", "story_art");
        let snapshot = reg.snapshot();
        let mut restored = EntityRegistry::new();
        restored.load_snapshot(snapshot);
        assert_eq!(restored.resolve("Mạt Mạt").unwrap().entity_id, id);
        assert_eq!(restored.display_name(&id), "Tô Tiểu Mạt");
        assert!(restored.glossary_block(200).contains("Tô Tiểu Mạt"));
        let _ = FrameEvidence::default();
    }
}
