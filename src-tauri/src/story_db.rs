use rusqlite::{Connection, params};
use anyhow::Result;
use std::sync::Mutex;

pub struct StoryDb {
    conn: Mutex<Connection>,
}

impl StoryDb {
    pub fn new(db_path: &std::path::Path) -> Result<Self> {
        let conn = Connection::open(db_path)?;
        conn.execute_batch("
            CREATE TABLE IF NOT EXISTS stories (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                summary TEXT DEFAULT '',
                tone TEXT DEFAULT '',
                style_guide TEXT DEFAULT '',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS characters (
                id TEXT PRIMARY KEY,
                story_id TEXT NOT NULL,
                canonical_name TEXT NOT NULL,
                aliases TEXT DEFAULT '[]',
                gender TEXT DEFAULT '',
                role TEXT DEFAULT '',
                appearance TEXT DEFAULT '',
                speech_style TEXT DEFAULT '',
                description TEXT DEFAULT '',
                created_at INTEGER NOT NULL,
                FOREIGN KEY (story_id) REFERENCES stories(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS lore_docs (
                id TEXT PRIMARY KEY,
                story_id TEXT NOT NULL,
                doc_type TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT DEFAULT '',
                tags TEXT DEFAULT '[]',
                priority INTEGER DEFAULT 0,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (story_id) REFERENCES stories(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                category TEXT DEFAULT 'general',
                tags TEXT DEFAULT '[]',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS download_series (
                series_id TEXT PRIMARY KEY,
                series_name TEXT NOT NULL,
                seed_url TEXT NOT NULL,
                next_url TEXT,
                last_source_url TEXT,
                last_chapter_label TEXT,
                last_chapter_number INTEGER,
                status TEXT NOT NULL,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_accessed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS download_series_chapters (
                entry_id TEXT PRIMARY KEY,
                series_id TEXT NOT NULL,
                chapter_label TEXT NOT NULL,
                chapter_number INTEGER,
                source_url TEXT NOT NULL,
                session_id TEXT,
                image_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
        ")?;
        Ok(Self { conn: Mutex::new(conn) })
    }

    pub fn list_stories(&self) -> Result<Vec<StorySummary>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare("SELECT id, name, summary, created_at, updated_at FROM stories ORDER BY updated_at DESC")?;
        let rows = stmt.query_map([], |row| {
            Ok(StorySummary {
                id: row.get(0)?,
                name: row.get(1)?,
                summary: row.get(2)?,
                created_at: row.get(3)?,
                updated_at: row.get(4)?,
            })
        })?;
        Ok(rows.filter_map(|r| r.ok()).collect())
    }

    pub fn create_story(&self, name: &str) -> Result<StorySummary> {
        let conn = self.conn.lock().unwrap();
        let id = format!("story_{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis());
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute("INSERT INTO stories (id, name, created_at, updated_at) VALUES (?1, ?2, ?3, ?4)", params![id, name, now, now])?;
        Ok(StorySummary { id, name: name.to_string(), summary: String::new(), created_at: now, updated_at: now })
    }

    pub fn delete_story(&self, story_id: &str) -> Result<()> {
        let mut conn = self.conn.lock().unwrap();
        conn.execute_batch("PRAGMA foreign_keys = ON")?;
        let tx = conn.transaction()?;
        tx.execute("DELETE FROM lore_docs WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM characters WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM stories WHERE id = ?1", params![story_id])?;
        tx.commit()?;
        Ok(())
    }

    pub fn get_story_profile(&self, story_id: &str) -> Result<StoryProfile> {
        let conn = self.conn.lock().unwrap();
        conn.query_row("SELECT id, name, summary, tone, style_guide, created_at, updated_at FROM stories WHERE id = ?1", params![story_id], |row| {
            Ok(StoryProfile {
                id: row.get(0)?,
                name: row.get(1)?,
                summary: row.get(2)?,
                tone: row.get(3)?,
                style_guide: row.get(4)?,
                created_at: row.get(5)?,
                updated_at: row.get(6)?,
            })
        }).map_err(|e| anyhow::anyhow!("Story not found: {}", e))
    }

    pub fn update_story_profile(&self, story_id: &str, name: &str, summary: &str, tone: &str, style_guide: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute("UPDATE stories SET name=?1, summary=?2, tone=?3, style_guide=?4, updated_at=?5 WHERE id=?6", params![name, summary, tone, style_guide, now, story_id])?;
        Ok(())
    }

    pub fn list_characters(&self, story_id: &str) -> Result<Vec<CharacterProfile>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare("SELECT id, canonical_name, aliases, gender, role, appearance, speech_style, description FROM characters WHERE story_id = ?1 ORDER BY canonical_name")?;
        let rows = stmt.query_map(params![story_id], |row| {
            let aliases_str: String = row.get(2)?;
            let aliases: Vec<String> = serde_json::from_str(&aliases_str).unwrap_or_default();
            Ok(CharacterProfile {
                id: row.get(0)?,
                story_id: story_id.to_string(),
                canonical_name: row.get(1)?,
                aliases,
                gender: row.get(3)?,
                role: row.get(4)?,
                appearance: row.get(5)?,
                speech_style: row.get(6)?,
                description: row.get(7)?,
            })
        })?;
        Ok(rows.filter_map(|r| r.ok()).collect())
    }

    pub fn create_character(&self, story_id: &str, name: &str, gender: &str, role: &str, appearance: &str, speech_style: &str, description: &str) -> Result<CharacterProfile> {
        let conn = self.conn.lock().unwrap();
        let id = format!("char_{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis());
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute(
            "INSERT INTO characters (id, story_id, canonical_name, aliases, gender, role, appearance, speech_style, description, created_at) VALUES (?1, ?2, ?3, '[]', ?4, ?5, ?6, ?7, ?8, ?9)",
            params![id, story_id, name, gender, role, appearance, speech_style, description, now]
        )?;
        Ok(CharacterProfile {
            id,
            story_id: story_id.to_string(),
            canonical_name: name.to_string(),
            aliases: vec![],
            gender: gender.to_string(),
            role: role.to_string(),
            appearance: appearance.to_string(),
            speech_style: speech_style.to_string(),
            description: description.to_string(),
        })
    }

    pub fn update_character(&self, char_id: &str, name: &str, gender: &str, role: &str, appearance: &str, speech_style: &str, description: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute(
            "UPDATE characters SET canonical_name=?1, gender=?2, role=?3, appearance=?4, speech_style=?5, description=?6 WHERE id=?7",
            params![name, gender, role, appearance, speech_style, description, char_id]
        )?;
        Ok(())
    }

    pub fn delete_character(&self, char_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute("DELETE FROM characters WHERE id=?1", params![char_id])?;
        Ok(())
    }

    pub fn list_lore_docs(&self, story_id: &str) -> Result<Vec<LoreDoc>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare("SELECT id, story_id, doc_type, title, content, tags, priority FROM lore_docs WHERE story_id = ?1 ORDER BY priority DESC, title")?;
        let rows = stmt.query_map(params![story_id], |row| {
            let tags_str: String = row.get(5)?;
            let tags: Vec<String> = serde_json::from_str(&tags_str).unwrap_or_default();
            Ok(LoreDoc {
                id: row.get(0)?,
                story_id: row.get(1)?,
                doc_type: row.get(2)?,
                title: row.get(3)?,
                content: row.get(4)?,
                tags,
                priority: row.get(6)?,
            })
        })?;
        Ok(rows.filter_map(|r| r.ok()).collect())
    }

    pub fn create_lore_doc(&self, story_id: &str, doc_type: &str, title: &str, content: &str, tags: &[String], priority: i32) -> Result<LoreDoc> {
        let conn = self.conn.lock().unwrap();
        let id = format!("lore_{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis());
        let tags_json = serde_json::to_string(tags)?;
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute(
            "INSERT INTO lore_docs (id, story_id, doc_type, title, content, tags, priority, created_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            params![id, story_id, doc_type, title, content, tags_json, priority, now]
        )?;
        Ok(LoreDoc {
            id,
            story_id: story_id.to_string(),
            doc_type: doc_type.to_string(),
            title: title.to_string(),
            content: content.to_string(),
            tags: tags.to_vec(),
            priority,
        })
    }

    pub fn delete_lore_doc(&self, doc_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute("DELETE FROM lore_docs WHERE id=?1", params![doc_id])?;
        Ok(())
    }

    pub fn list_memories(&self) -> Result<Vec<MemoryNote>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare("SELECT id, content, category, tags, created_at, updated_at FROM memories ORDER BY updated_at DESC")?;
        let rows = stmt.query_map([], |row| {
            let tags_str: String = row.get(3)?;
            let tags: Vec<String> = serde_json::from_str(&tags_str).unwrap_or_default();
            Ok(MemoryNote {
                id: row.get(0)?,
                content: row.get(1)?,
                category: row.get(2)?,
                tags,
                created_at: row.get(4)?,
                updated_at: row.get(5)?,
            })
        })?;
        Ok(rows.filter_map(|r| r.ok()).collect())
    }

    pub fn add_memory(&self, content: &str, category: &str, tags: &[String]) -> Result<MemoryNote> {
        let conn = self.conn.lock().unwrap();
        let id = format!("mem_{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis());
        let tags_json = serde_json::to_string(tags)?;
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute("INSERT INTO memories (id, content, category, tags, created_at, updated_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6)", params![id, content, category, tags_json, now, now])?;
        Ok(MemoryNote { id, content: content.to_string(), category: category.to_string(), tags: tags.to_vec(), created_at: now, updated_at: now })
    }

    pub fn update_memory(&self, mem_id: &str, content: &str, category: &str, tags: &[String]) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        let tags_json = serde_json::to_string(tags)?;
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute("UPDATE memories SET content=?1, category=?2, tags=?3, updated_at=?4 WHERE id=?5", params![content, category, tags_json, now, mem_id])?;
        Ok(())
    }

    pub fn delete_memory(&self, mem_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute("DELETE FROM memories WHERE id = ?1", params![mem_id])?;
        Ok(())
    }

    pub fn clear_memories(&self) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute("DELETE FROM memories", [])?;
        Ok(())
    }

    // ==========================================
    // DOWNLOAD SERIES & CHAPTERS PERSISTENCE
    // ==========================================

    pub fn list_download_series(&self) -> Result<Vec<serde_json::Value>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare("SELECT series_id, series_name, seed_url, next_url, last_source_url, last_chapter_label, last_chapter_number, status, last_error, created_at, updated_at, (SELECT COUNT(*) FROM download_series_chapters WHERE series_id = download_series.series_id) as ch_count FROM download_series ORDER BY updated_at DESC")?;
        let rows = stmt.query_map([], |row| {
            let ch_count: i64 = row.get(11)?;
            Ok(serde_json::json!({
                "id": row.get::<_, String>(0)?,
                "name": row.get::<_, String>(1)?,
                "seed_url": row.get::<_, String>(2)?,
                "next_url": row.get::<_, Option<String>>(3)?.unwrap_or_default(),
                "last_source_url": row.get::<_, Option<String>>(4)?.unwrap_or_default(),
                "last_chapter_label": row.get::<_, Option<String>>(5)?.unwrap_or_default(),
                "last_chapter_number": row.get::<_, Option<i64>>(6)?,
                "status": row.get::<_, String>(7)?,
                "last_error": row.get::<_, Option<String>>(8)?,
                "created_at": row.get::<_, String>(9)?,
                "updated_at": row.get::<_, String>(10)?,
                "chapter_count": ch_count
            }))
        })?;
        Ok(rows.filter_map(|r| r.ok()).collect())
    }

    pub fn get_download_series(&self, series_id: &str) -> Result<serde_json::Value> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare("SELECT series_id, series_name, seed_url, next_url, last_source_url, last_chapter_label, last_chapter_number, status, last_error, created_at, updated_at, (SELECT COUNT(*) FROM download_series_chapters WHERE series_id = download_series.series_id) as ch_count FROM download_series WHERE series_id = ?1")?;
        let row = stmt.query_row(params![series_id], |row| {
            let ch_count: i64 = row.get(11)?;
            Ok(serde_json::json!({
                "id": row.get::<_, String>(0)?,
                "name": row.get::<_, String>(1)?,
                "seed_url": row.get::<_, String>(2)?,
                "next_url": row.get::<_, Option<String>>(3)?.unwrap_or_default(),
                "last_source_url": row.get::<_, Option<String>>(4)?.unwrap_or_default(),
                "last_chapter_label": row.get::<_, Option<String>>(5)?.unwrap_or_default(),
                "last_chapter_number": row.get::<_, Option<i64>>(6)?,
                "status": row.get::<_, String>(7)?,
                "last_error": row.get::<_, Option<String>>(8)?,
                "created_at": row.get::<_, String>(9)?,
                "updated_at": row.get::<_, String>(10)?,
                "chapter_count": ch_count
            }))
        })?;
        Ok(row)
    }

    /// Sắp xếp chuỗi số, giữ thứ tự tạo khi ghi nhanh nối tiếp.
    fn now_micros() -> Result<String> {
        Ok(format!(
            "{:020}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_micros()
        ))
    }

    pub fn create_download_series(&self, name: &str, source_url: &str) -> Result<serde_json::Value> {
        let conn = self.conn.lock().unwrap();
        let id = format!("series_{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis());
        let now = Self::now_micros()?;
        conn.execute(
            "INSERT INTO download_series (series_id, series_name, seed_url, next_url, status, created_at, updated_at) VALUES (?1, ?2, ?3, ?4, 'ready', ?5, ?6)",
            params![id, name, source_url, source_url, now, now]
        )?;
        Ok(serde_json::json!({
            "id": id,
            "name": name,
            "seed_url": source_url,
            "next_url": source_url,
            "last_source_url": "",
            "last_chapter_label": "",
            "last_chapter_number": null,
            "status": "ready",
            "last_error": null,
            "created_at": now,
            "updated_at": now,
            "chapter_count": 0
        }))
    }

        pub fn add_download_chapter(&self, series_id: &str, chapter_label: &str, source_url: &str, next_url: Option<&str>, image_count: usize) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        let entry_id = format!("ch_{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis());
        let now = Self::now_micros()?;
        conn.execute(
            "INSERT INTO download_series_chapters (entry_id, series_id, chapter_label, source_url, image_count, status, created_at) VALUES (?1, ?2, ?3, ?4, ?5, 'downloaded', ?6)",
            params![entry_id, series_id, chapter_label, source_url, image_count as i64, now]
        )?;
        if let Some(next) = next_url {
            conn.execute(
                "UPDATE download_series SET next_url = ?1, last_source_url = ?2, last_chapter_label = ?3, updated_at = ?4 WHERE series_id = ?5",
                params![next, source_url, chapter_label, now, series_id]
            )?;
        } else {
            conn.execute(
                "UPDATE download_series SET last_source_url = ?1, last_chapter_label = ?2, updated_at = ?3 WHERE series_id = ?4",
                params![source_url, chapter_label, now, series_id]
            )?;
        }
        Ok(())
    }

    pub fn list_download_chapters(&self, series_id: &str) -> Result<Vec<serde_json::Value>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare("SELECT entry_id, series_id, chapter_label, source_url, image_count, status, created_at FROM download_series_chapters WHERE series_id = ?1 ORDER BY created_at DESC")?;
        let rows = stmt.query_map(params![series_id], |row| {
            Ok(serde_json::json!({
                "id": row.get::<_, String>(0)?,
                "series_id": row.get::<_, String>(1)?,
                "chapter_label": row.get::<_, String>(2)?,
                "source_url": row.get::<_, String>(3)?,
                "image_count": row.get::<_, i64>(4)?,
                "status": row.get::<_, String>(5)?,
                "created_at": row.get::<_, String>(6)?
            }))
        })?;
        Ok(rows.filter_map(|r| r.ok()).collect())
    }

    pub fn update_download_series_link(&self, series_id: &str, source_url: &str) -> Result<serde_json::Value> {
        let conn = self.conn.lock().unwrap();
        let now = Self::now_micros()?;
        conn.execute(
            "UPDATE download_series SET next_url = ?1, last_source_url = ?1, status = 'ready', last_error = NULL, updated_at = ?2 WHERE series_id = ?3",
            params![source_url, now, series_id],
        )?;
        drop(conn);
        self.get_download_series(series_id)
    }

    pub fn touch_download_series(&self, series_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        let now = Self::now_micros()?;
        conn.execute(
            "UPDATE download_series SET updated_at = ?1 WHERE series_id = ?2",
            params![now, series_id],
        )?;
        Ok(())
    }

    pub fn delete_download_series(&self, series_id: &str) -> Result<()> {
        let mut conn = self.conn.lock().unwrap();
        conn.execute_batch("PRAGMA foreign_keys = ON")?;
        let tx = conn.transaction()?;
        tx.execute("DELETE FROM download_series_chapters WHERE series_id = ?1", params![series_id])?;
        tx.execute("DELETE FROM download_series WHERE series_id = ?1", params![series_id])?;
        tx.commit()?;
        Ok(())
    }
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct StorySummary {
    pub id: String,
    pub name: String,
    pub summary: String,
    pub created_at: u64,
    pub updated_at: u64,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct StoryProfile {
    pub id: String,
    pub name: String,
    pub summary: String,
    pub tone: String,
    pub style_guide: String,
    pub created_at: u64,
    pub updated_at: u64,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct CharacterProfile {
    pub id: String,
    pub story_id: String,
    pub canonical_name: String,
    pub aliases: Vec<String>,
    pub gender: String,
    pub role: String,
    pub appearance: String,
    pub speech_style: String,
    pub description: String,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct LoreDoc {
    pub id: String,
    pub story_id: String,
    pub doc_type: String,
    pub title: String,
    pub content: String,
    pub tags: Vec<String>,
    pub priority: i32,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct MemoryNote {
    pub id: String,
    pub content: String,
    pub category: String,
    pub tags: Vec<String>,
    pub created_at: u64,
    pub updated_at: u64,
}




