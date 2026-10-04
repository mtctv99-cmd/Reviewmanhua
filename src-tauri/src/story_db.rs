use rusqlite::{Connection, params};
use anyhow::Result;
use std::sync::Mutex;

pub struct StoryDb {
    conn: Mutex<Connection>,
    db_path: std::path::PathBuf,
    run_locks: Mutex<std::collections::HashMap<String, std::sync::Arc<tokio::sync::Mutex<()>>>>,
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
        conn.execute_batch("CREATE TABLE IF NOT EXISTS story_ai_sessions (
            story_id TEXT NOT NULL, role TEXT NOT NULL, provider_id TEXT NOT NULL,
            provider_name TEXT NOT NULL, model TEXT NOT NULL, session_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'created', last_error TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
            PRIMARY KEY(story_id, role, provider_id, model));
            CREATE TABLE IF NOT EXISTS story_project_context (
            story_id TEXT NOT NULL, project_id TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
            recent_json TEXT NOT NULL DEFAULT '[]', updated_at INTEGER NOT NULL,
            predecessor_project_id TEXT, last_frame INTEGER NOT NULL DEFAULT -1,
            PRIMARY KEY(story_id, project_id));")?;
        for (column, definition) in [("predecessor_project_id", "TEXT"), ("last_frame", "INTEGER NOT NULL DEFAULT -1")] {
            let exists = conn.prepare("PRAGMA table_info(story_project_context)")?.query_map([], |r| r.get::<_, String>(1))?.any(|n| n.is_ok_and(|n| n == column));
            if !exists { conn.execute(&format!("ALTER TABLE story_project_context ADD COLUMN {column} {definition}"), [])?; }
        }
        for (column, definition) in [
            ("narration_notes", "TEXT NOT NULL DEFAULT ''"),
            ("tts_notes", "TEXT NOT NULL DEFAULT ''"),
            ("writing_language", "TEXT NOT NULL DEFAULT 'vi'"),
        ] {
            let exists = conn.prepare("PRAGMA table_info(stories)")?
                .query_map([], |row| row.get::<_, String>(1))?
                .any(|name| name.is_ok_and(|name| name == column));
            if !exists {
                conn.execute(&format!("ALTER TABLE stories ADD COLUMN {column} {definition}"), [])?;
            }
        }
        conn.execute_batch("CREATE TABLE IF NOT EXISTS story_run_state(story_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, fingerprint TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS story_context_checkpoints(story_id TEXT,project_id TEXT,last_frame INTEGER,summary TEXT,recent_json TEXT,fingerprint TEXT,PRIMARY KEY(story_id,project_id,last_frame));
            CREATE TABLE IF NOT EXISTS story_project_fingerprints(story_id TEXT NOT NULL, project_id TEXT NOT NULL, fingerprint TEXT NOT NULL, PRIMARY KEY(story_id,project_id));
            CREATE TABLE IF NOT EXISTS story_ai_session_history(story_id TEXT, role TEXT, provider_id TEXT, model TEXT, session_id TEXT, retired_at INTEGER);")?;
        let has_completed = conn.prepare("PRAGMA table_info(story_run_state)")?.query_map([],|r|r.get::<_,String>(1))?.any(|n|n.is_ok_and(|n|n=="completed"));
        if !has_completed { conn.execute("ALTER TABLE story_run_state ADD COLUMN completed INTEGER NOT NULL DEFAULT 0",[])?; }
        Ok(Self { conn: Mutex::new(conn), db_path: db_path.to_path_buf(), run_locks: Mutex::new(std::collections::HashMap::new()) })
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
        let id = format!("story_{}", uuid::Uuid::new_v4().simple());
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute("INSERT INTO stories (id, name, created_at, updated_at) VALUES (?1, ?2, ?3, ?4)", params![id, name, now, now])?;
        Ok(StorySummary { id, name: name.to_string(), summary: String::new(), created_at: now, updated_at: now })
    }

    pub fn delete_story(&self, story_id: &str) -> Result<()> {
        let mut conn = self.conn.lock().unwrap();
        conn.execute_batch("PRAGMA foreign_keys = ON")?;
        let tx = conn.transaction()?;
        tx.execute("DELETE FROM story_ai_sessions WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM story_project_context WHERE story_id = ?1", params![story_id])?;
        for table in ["story_run_state","story_project_fingerprints","story_ai_session_history","story_context_checkpoints"] { tx.execute(&format!("DELETE FROM {table} WHERE story_id=?1"),params![story_id])?; }
        tx.execute("DELETE FROM lore_docs WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM characters WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM stories WHERE id = ?1", params![story_id])?;
        tx.commit()?;
        Ok(())
    }

    pub fn get_story_profile(&self, story_id: &str) -> Result<StoryProfile> {
        let conn = self.conn.lock().unwrap();
        let mut profile = conn.query_row("SELECT id, name, summary, tone, style_guide, created_at, updated_at, narration_notes, tts_notes, writing_language FROM stories WHERE id = ?1", params![story_id], |row| {
            Ok(StoryProfile {
                id: row.get(0)?,
                name: row.get(1)?,
                summary: row.get(2)?,
                tone: row.get(3)?,
                style_guide: row.get(4)?,
                created_at: row.get(5)?,
                updated_at: row.get(6)?,
                narration_notes: row.get(7)?,
                tts_notes: row.get(8)?,
                writing_language: row.get(9)?,
                vision_session_id: String::new(),
                writer_session_id: String::new(),
                sessions: Vec::new(),
                project_contexts: Vec::new(),
            })
        }).map_err(|e| anyhow::anyhow!("Story not found: {}", e))?;
        let mut stmt = conn.prepare("SELECT role, provider_id, provider_name, model, session_id, status, updated_at FROM story_ai_sessions WHERE story_id=?1 ORDER BY updated_at DESC, rowid DESC")?;
        profile.sessions = stmt.query_map(params![story_id], |r| Ok(StoryAiSession {
            role: r.get(0)?, provider_id: r.get(1)?, provider_name: r.get(2)?, model: r.get(3)?,
            session_id: r.get(4)?, status: r.get(5)?, updated_at: r.get(6)?,
        }))?.collect::<rusqlite::Result<Vec<_>>>()?;
        profile.vision_session_id = profile.sessions.iter().find(|s| s.role == "vision").map(|s| s.session_id.clone()).unwrap_or_default();
        profile.writer_session_id = profile.sessions.iter().find(|s| s.role == "writer").map(|s| s.session_id.clone()).unwrap_or_default();
        let mut stmt = conn.prepare("SELECT project_id, summary, recent_json, updated_at, predecessor_project_id, last_frame FROM story_project_context WHERE story_id=?1 ORDER BY updated_at DESC, rowid DESC")?;
        profile.project_contexts = stmt.query_map(params![story_id], |r| Ok(StoryProjectContext {
            project_id: r.get(0)?, summary: r.get(1)?, recent_narrations: serde_json::from_str(&r.get::<_, String>(2)?).unwrap_or_default(), updated_at: r.get(3)?, predecessor_project_id: r.get(4)?, last_frame: r.get(5)?,
        }))?.collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(profile)
    }

    pub fn narration_lock(&self, story_id: &str) -> std::sync::Arc<tokio::sync::Mutex<()>> {
        self.run_locks.lock().unwrap().entry(story_id.to_string()).or_insert_with(|| std::sync::Arc::new(tokio::sync::Mutex::new(()))).clone()
    }

    /// OS lock is released on process exit/crash. Separate processes cannot mutate one story together.
    pub fn try_process_lock(&self, story_id: &str) -> Result<Option<std::fs::File>> {
        if self.db_path == std::path::Path::new(":memory:") { return Ok(None); }
        use sha2::{Digest, Sha256};
        let name = format!("narra-{:x}.lock", Sha256::digest(story_id.as_bytes()));
        let file = std::fs::OpenOptions::new().create(true).read(true).write(true).open(self.db_path.with_file_name(name))?;
        file.try_lock().map_err(|_| anyhow::anyhow!("Truyện này đang chạy Narra ở một tiến trình khác"))?;
        Ok(Some(file))
    }

    /// Rewind/profile/image changes retire upstream sessions; explicit context remains authoritative.
    pub fn prepare_narration_run(&self, story_id: &str, project_id: &str, first_frame: usize, fingerprint: &str) -> Result<bool> {
        use rusqlite::OptionalExtension;
        let mut conn = self.conn.lock().unwrap();
        let tx = conn.transaction()?;
        let own: Option<(i64,Option<String>)> = tx.query_row("SELECT last_frame,predecessor_project_id FROM story_project_context WHERE story_id=?1 AND project_id=?2", params![story_id,project_id], |r| Ok((r.get(0)?,r.get(1)?))).optional()?;
        let previous: Option<String> = tx.query_row("SELECT fingerprint FROM story_project_fingerprints WHERE story_id=?1 AND project_id=?2",params![story_id,project_id],|r|r.get(0)).optional()?;
        let active: Option<(String,bool)> = tx.query_row("SELECT project_id,completed FROM story_run_state WHERE story_id=?1",params![story_id],|r|Ok((r.get(0)?,r.get(1)?))).optional()?;
        let legacy_sessions = previous.is_none() && active.is_none() && tx.query_row("SELECT EXISTS(SELECT 1 FROM story_ai_sessions WHERE story_id=?1)",params![story_id],|r|r.get::<_,bool>(0))?;
        let changed = previous.as_deref().is_some_and(|p|p!=fingerprint);
        let rewind = own.as_ref().is_some_and(|(last,_)| *last >= first_frame as i64);
        let wrong_branch = active.as_ref().is_some_and(|(a,complete)| !*complete || (a!=project_id && own.as_ref().and_then(|(_,p)|p.as_deref())!=Some(a.as_str())));
        if changed || rewind || wrong_branch || legacy_sessions {
            tx.execute("INSERT INTO story_ai_session_history SELECT story_id,role,provider_id,model,session_id,unixepoch() FROM story_ai_sessions WHERE story_id=?1",params![story_id])?;
            tx.execute("DELETE FROM story_ai_sessions WHERE story_id=?1",params![story_id])?;
            if changed || rewind {
                let checkpoint: Option<(i64,String,String)> = if changed { None } else { tx.query_row("SELECT last_frame,summary,recent_json FROM story_context_checkpoints WHERE story_id=?1 AND project_id=?2 AND last_frame<?3 AND fingerprint=?4 ORDER BY last_frame DESC LIMIT 1",params![story_id,project_id,first_frame as i64,fingerprint],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?))).optional()? };
                let (last,summary,recent) = checkpoint.unwrap_or((-1,String::new(),"[]".into()));
                tx.execute("UPDATE story_project_context SET summary=?3,recent_json=?4,last_frame=?5 WHERE story_id=?1 AND project_id=?2",params![story_id,project_id,summary,recent,last])?;
                if changed { tx.execute("DELETE FROM story_context_checkpoints WHERE story_id=?1 AND project_id=?2",params![story_id,project_id])?; }
                else { tx.execute("DELETE FROM story_context_checkpoints WHERE story_id=?1 AND project_id=?2 AND last_frame>=?3",params![story_id,project_id,first_frame as i64])?; }
            }
        }
        tx.execute("INSERT INTO story_run_state(story_id,project_id,fingerprint,completed) VALUES(?1,?2,?3,0) ON CONFLICT(story_id) DO UPDATE SET project_id=excluded.project_id,fingerprint=excluded.fingerprint,completed=0",params![story_id,project_id,fingerprint])?;
        tx.execute("INSERT INTO story_project_fingerprints VALUES(?1,?2,?3) ON CONFLICT(story_id,project_id) DO UPDATE SET fingerprint=excluded.fingerprint",params![story_id,project_id,fingerprint])?;
        tx.commit()?;
        Ok(changed || rewind || wrong_branch || legacy_sessions)
    }

    pub fn complete_narration_run(&self, story_id: &str, project_id: &str) -> Result<()> {
        self.conn.lock().unwrap().execute("UPDATE story_run_state SET completed=1 WHERE story_id=?1 AND project_id=?2",params![story_id,project_id])?;
        Ok(())
    }

    pub fn set_project_predecessor(&self, story_id: &str, project_id: &str, predecessor: Option<&str>) -> Result<()> {
        use rusqlite::OptionalExtension;
        let _run_guard=self.narration_lock(story_id).try_lock_owned().map_err(|_|anyhow::anyhow!("Dừng Narra trước khi đổi chương tiền nhiệm"))?;
        let _process_guard=self.try_process_lock(story_id)?;
        anyhow::ensure!(!project_id.trim().is_empty(), "Thiếu project ID");
        let mut conn = self.conn.lock().unwrap();
        let tx = conn.transaction()?;
        let mut cursor = predecessor.map(str::to_string);
        let mut visited = std::collections::HashSet::new();
        while let Some(id) = cursor {
            anyhow::ensure!(id!=project_id && visited.insert(id.clone()), "Chương tiền nhiệm tạo vòng lặp");
            let row: Option<(Option<String>,i64)> = tx.query_row("SELECT predecessor_project_id,last_frame FROM story_project_context WHERE story_id=?1 AND project_id=?2",params![story_id,id],|r|Ok((r.get(0)?,r.get(1)?))).optional()?;
            let (parent, _) = row.ok_or_else(|| anyhow::anyhow!("Project tiền nhiệm không thuộc truyện này"))?;
            cursor = parent;
        }
        tx.execute("INSERT INTO story_project_context(story_id,project_id,predecessor_project_id,updated_at) VALUES(?1,?2,?3,unixepoch()) ON CONFLICT(story_id,project_id) DO UPDATE SET predecessor_project_id=excluded.predecessor_project_id,summary='',recent_json='[]',last_frame=-1",params![story_id,project_id,predecessor])?;
        tx.execute("DELETE FROM story_context_checkpoints WHERE story_id=?1 AND project_id=?2",params![story_id,project_id])?;
        let used: bool = tx.query_row("SELECT EXISTS(SELECT 1 FROM story_run_state WHERE story_id=?1 AND project_id=?2)",params![story_id,project_id],|r|r.get(0))?;
        if used {
            tx.execute("DELETE FROM story_run_state WHERE story_id=?1",params![story_id])?;
            tx.execute("INSERT INTO story_ai_session_history SELECT story_id,role,provider_id,model,session_id,unixepoch() FROM story_ai_sessions WHERE story_id=?1",params![story_id])?;
            tx.execute("DELETE FROM story_ai_sessions WHERE story_id=?1",params![story_id])?;
        }
        tx.commit()?;
        Ok(())
    }

    /// Allocate lazily only when this provider/model is actually called.
    pub fn ensure_ai_session(&self, story_id: &str, role: &str, provider_id: &str, provider_name: &str, model: &str) -> Result<String> {
        let conn = self.conn.lock().unwrap();
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs() as i64;
        let id = format!("mk-studio-{}-{}", role, uuid::Uuid::new_v4().simple());
        conn.execute("INSERT OR IGNORE INTO story_ai_sessions(story_id,role,provider_id,provider_name,model,session_id,created_at,updated_at) VALUES(?1,?2,?3,?4,?5,?6,?7,?7)", params![story_id,role,provider_id,provider_name,model,id,now])?;
        Ok(conn.query_row("SELECT session_id FROM story_ai_sessions WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND model=?4", params![story_id,role,provider_id,model], |r| r.get(0))?)
    }

    pub fn mark_ai_session(&self, session_id: &str, success: bool) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute("UPDATE story_ai_sessions SET status=?2, updated_at=unixepoch() WHERE session_id=?1", params![session_id, if success { "ok" } else { "failed" }])?;
        Ok(())
    }

    /// Pin a predecessor once; later reruns must not inherit from a newer chapter.
    pub fn ensure_project_lineage(&self, story_id: &str, project_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute("INSERT OR IGNORE INTO story_project_context(story_id,project_id,predecessor_project_id,updated_at) VALUES(?1,?2,NULL,unixepoch())", params![story_id,project_id])?;
        Ok(())
    }

    pub fn save_project_context(&self, story_id: &str, project_id: &str, summary: &str, recent: &[String], last_frame: usize) -> Result<()> {
        let mut conn = self.conn.lock().unwrap();
        let tx=conn.transaction()?;
        tx.execute("INSERT INTO story_project_context(story_id,project_id,summary,recent_json,updated_at,last_frame) VALUES(?1,?2,?3,?4,unixepoch(),?5) ON CONFLICT(story_id,project_id) DO UPDATE SET summary=excluded.summary,recent_json=excluded.recent_json,updated_at=excluded.updated_at,last_frame=excluded.last_frame", params![story_id,project_id,summary,serde_json::to_string(recent)?,last_frame as i64])?;
        tx.execute("INSERT INTO story_context_checkpoints(story_id,project_id,last_frame,summary,recent_json,fingerprint) VALUES(?1,?2,?3,?4,?5,COALESCE((SELECT fingerprint FROM story_project_fingerprints WHERE story_id=?1 AND project_id=?2),'')) ON CONFLICT(story_id,project_id,last_frame) DO UPDATE SET summary=excluded.summary,recent_json=excluded.recent_json,fingerprint=excluded.fingerprint",params![story_id,project_id,last_frame as i64,summary,serde_json::to_string(recent)?])?;
        tx.commit()?;
        Ok(())
    }

    pub fn update_story_profile(&self, story_id: &str, name: &str, summary: &str, tone: &str, style_guide: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute("UPDATE stories SET name=?1, summary=?2, tone=?3, style_guide=?4, updated_at=?5 WHERE id=?6", params![name, summary, tone, style_guide, now, story_id])?;
        Ok(())
    }

    pub fn patch_story_profile(&self, story_id: &str, body: &serde_json::Value) -> Result<()> {
        if let Some(project) = body.get("context_project_id") {
            let project = project.as_str().ok_or_else(||anyhow::anyhow!("context_project_id phải là chuỗi"))?;
            let parent = body.get("predecessor_project_id").ok_or_else(||anyhow::anyhow!("Thiếu lựa chọn chương tiền nhiệm"))?;
            anyhow::ensure!(parent.is_null() || parent.is_string(), "Chương tiền nhiệm phải là chuỗi hoặc null");
            return self.set_project_predecessor(story_id,project,parent.as_str());
        }
        if let Some(language) = body.get("writing_language") {
            anyhow::ensure!(language.as_str().is_some_and(|s|matches!(s,"vi"|"vi-VN"|"Tiếng Việt")), "Narra hiện hỗ trợ lời đọc tiếng Việt; chọn vi");
        }
        let conn = self.conn.lock().unwrap();
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs();
        let changed = conn.execute(
            "UPDATE stories SET name=COALESCE(?1,name), summary=COALESCE(?2,summary), tone=COALESCE(?3,tone), style_guide=COALESCE(?4,style_guide), narration_notes=COALESCE(?5,narration_notes), tts_notes=COALESCE(?6,tts_notes), writing_language=COALESCE(?7,writing_language), updated_at=?8 WHERE id=?9",
            params![body["name"].as_str(), body["summary"].as_str(), body["tone"].as_str(), body["style_guide"].as_str(), body["narration_notes"].as_str(), body["tts_notes"].as_str(), body["writing_language"].as_str(), now, story_id],
        )?;
        anyhow::ensure!(changed == 1, "Story not found: {story_id}");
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
        let id = format!("char_{}", uuid::Uuid::new_v4().simple());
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
        let id = format!("lore_{}", uuid::Uuid::new_v4().simple());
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
        let id = format!("mem_{}", uuid::Uuid::new_v4().simple());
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
        let id = format!("series_{}", uuid::Uuid::new_v4().simple());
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
    pub narration_notes: String,
    pub tts_notes: String,
    pub writing_language: String,
    pub vision_session_id: String,
    pub writer_session_id: String,
    #[serde(default)]
    pub sessions: Vec<StoryAiSession>,
    #[serde(default)]
    pub project_contexts: Vec<StoryProjectContext>,
    pub created_at: u64,
    pub updated_at: u64,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct StoryAiSession {
    pub role: String, pub provider_id: String, pub provider_name: String, pub model: String,
    pub session_id: String, pub status: String, pub updated_at: u64,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct StoryProjectContext {
    pub project_id: String, pub summary: String, pub recent_narrations: Vec<String>, pub updated_at: u64,
    #[serde(default)] pub predecessor_project_id: Option<String>,
    #[serde(default)] pub last_frame: i64,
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

#[cfg(test)]
mod tests {
    use super::StoryDb;

    #[test]
    fn legacy_session_is_retired_on_first_upgrade_run_without_losing_past() {
        let db=StoryDb::new(std::path::Path::new(":memory:")).unwrap();let s=db.create_story("Legacy").unwrap();db.ensure_project_lineage(&s.id,"A").unwrap();db.save_project_context(&s.id,"A","past",&[],4).unwrap();let old=db.ensure_ai_session(&s.id,"writer","p","P","m").unwrap();
        assert!(db.prepare_narration_run(&s.id,"A",5,"fp").unwrap());assert_eq!(db.get_story_profile(&s.id).unwrap().project_contexts[0].summary,"past");assert_ne!(old,db.ensure_ai_session(&s.id,"writer","p","P","m").unwrap());
    }

    #[test]
    fn rewind_restores_only_past_checkpoint_and_retires_sessions() {
        let db=StoryDb::new(std::path::Path::new(":memory:")).unwrap();let story=db.create_story("S").unwrap();
        db.ensure_project_lineage(&story.id,"A").unwrap();
        db.prepare_narration_run(&story.id,"A",0,"fp").unwrap();
        let old=db.ensure_ai_session(&story.id,"writer","p","P","m").unwrap();
        db.save_project_context(&story.id,"A","past",&["past".into()],4).unwrap();
        db.save_project_context(&story.id,"A","future",&["future".into()],9).unwrap();db.complete_narration_run(&story.id,"A").unwrap();
        assert!(db.prepare_narration_run(&story.id,"A",5,"fp").unwrap());
        let profile=db.get_story_profile(&story.id).unwrap();let context=&profile.project_contexts[0];
        assert_eq!(context.last_frame,4);assert_eq!(context.summary,"past");assert!(!context.recent_narrations.contains(&"future".into()));
        assert_ne!(old,db.ensure_ai_session(&story.id,"writer","p","P","m").unwrap());
        db.complete_narration_run(&story.id,"A").unwrap();
        assert!(db.prepare_narration_run(&story.id,"A",5,"new-fp").unwrap());
        assert_eq!(db.get_story_profile(&story.id).unwrap().project_contexts[0].last_frame,-1);
    }

    #[test]
    fn chapter_selection_is_explicit_and_rejects_cycles_or_other_stories() {
        let db=StoryDb::new(std::path::Path::new(":memory:")).unwrap();let s=db.create_story("S").unwrap();let other=db.create_story("Other").unwrap();
        db.ensure_project_lineage(&s.id,"A").unwrap();db.save_project_context(&s.id,"A","A",&[],3).unwrap();
        db.ensure_project_lineage(&s.id,"B").unwrap();
        assert!(db.get_story_profile(&s.id).unwrap().project_contexts.iter().find(|p|p.project_id=="B").unwrap().predecessor_project_id.is_none());
        db.set_project_predecessor(&s.id,"B",Some("A")).unwrap();
        assert!(db.set_project_predecessor(&s.id,"A",Some("B")).is_err());
        db.ensure_project_lineage(&other.id,"X").unwrap();assert!(db.set_project_predecessor(&s.id,"B",Some("X")).is_err());
    }

    #[test]
    fn incomplete_run_rotates_sessions_without_losing_committed_past() {
        let db=StoryDb::new(std::path::Path::new(":memory:")).unwrap();let s=db.create_story("S").unwrap();db.ensure_project_lineage(&s.id,"A").unwrap();db.prepare_narration_run(&s.id,"A",0,"fp").unwrap();
        let old=db.ensure_ai_session(&s.id,"vision","p","P","m").unwrap();db.save_project_context(&s.id,"A","past",&[],4).unwrap();
        assert!(db.prepare_narration_run(&s.id,"A",5,"fp").unwrap());assert_eq!(db.get_story_profile(&s.id).unwrap().project_contexts[0].summary,"past");assert_ne!(old,db.ensure_ai_session(&s.id,"vision","p","P","m").unwrap());
    }

    #[test]
    fn process_lock_blocks_second_database_handle_and_releases_on_drop() {
        let path=std::env::temp_dir().join(format!("mk-lock-{}.db",uuid::Uuid::new_v4()));let a=StoryDb::new(&path).unwrap();let b=StoryDb::new(&path).unwrap();
        let lock=a.try_process_lock("story").unwrap();assert!(b.try_process_lock("story").is_err());drop(lock);assert!(b.try_process_lock("story").is_ok());drop(a);drop(b);std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn chapter_predecessor_is_pinned_and_survives_reopening() {
        let path = std::env::temp_dir().join(format!("mk_lineage_{}.db", uuid::Uuid::new_v4()));
        let db = StoryDb::new(&path).unwrap();
        let story = db.create_story("Lineage").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        db.save_project_context(&story.id,"A","A summary",&["A end".into()],24).unwrap();
        db.ensure_project_lineage(&story.id,"B").unwrap();
        db.set_project_predecessor(&story.id,"B",Some("A")).unwrap();
        db.save_project_context(&story.id,"B","B summary",&["B end".into()],24).unwrap();
        db.ensure_project_lineage(&story.id,"C").unwrap();
        db.save_project_context(&story.id,"C","C summary",&["C end".into()],24).unwrap();
        let session = db.ensure_ai_session(&story.id,"writer","hub","Hub","gemini").unwrap();
        drop(db);
        let db = StoryDb::new(&path).unwrap();
        db.ensure_project_lineage(&story.id,"B").unwrap();
        let profile = db.get_story_profile(&story.id).unwrap();
        assert_eq!(profile.project_contexts.iter().find(|p| p.project_id=="B").unwrap().predecessor_project_id.as_deref(), Some("A"));
        assert_eq!(session, db.ensure_ai_session(&story.id,"writer","hub","Hub","gemini").unwrap());
        drop(db); std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn patch_profile_preserves_identity_and_saves_notes() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Tên truyện").unwrap();
        db.update_story_profile(&story.id, "Tên truyện", "Tóm tắt gốc", "neutral", "").unwrap();
        db.patch_story_profile(&story.id, &serde_json::json!({
            "tone": "kịch tính", "narration_notes": "Giữ tên nhân vật", "tts_notes": "Đọc chậm", "writing_language": "vi"
        })).unwrap();
        let profile = db.get_story_profile(&story.id).unwrap();
        assert_eq!(profile.name, "Tên truyện");
        assert_eq!(profile.summary, "Tóm tắt gốc");
        assert_eq!(profile.narration_notes, "Giữ tên nhân vật");
        assert_eq!(profile.tts_notes, "Đọc chậm");
        assert!(profile.sessions.is_empty());
        let primary = db.ensure_ai_session(&story.id, "writer", "hub", "Hub", "gemini").unwrap();
        assert_eq!(primary, db.ensure_ai_session(&story.id, "writer", "hub", "Hub", "gemini").unwrap());
        assert_eq!(db.get_story_profile(&story.id).unwrap().sessions.len(), 1);
        let fallback = db.ensure_ai_session(&story.id, "writer", "hub", "Hub", "deepseek").unwrap();
        let vision = db.ensure_ai_session(&story.id, "vision", "hub", "Hub", "gemini").unwrap();
        assert_ne!(primary, fallback);
        assert_ne!(primary, vision);
        db.mark_ai_session(&primary, false).unwrap();
        db.mark_ai_session(&fallback, true).unwrap();
        db.save_project_context(&story.id, "chapter-1", "Diễn biến chap trước", &["Câu cuối".into()], 9).unwrap();
        let profile = db.get_story_profile(&story.id).unwrap();
        assert_eq!(profile.sessions.len(), 3);
        assert_eq!(profile.project_contexts[0].recent_narrations, vec!["Câu cuối"]);
        assert_eq!(profile.sessions.iter().find(|s| s.session_id == primary).unwrap().status, "failed");
    }

    #[test]
    fn opens_legacy_story_database_and_adds_profile_columns() {
        let path = std::env::temp_dir().join(format!("mk_story_migration_{}.db", uuid::Uuid::new_v4()));
        {
            let conn = rusqlite::Connection::open(&path).unwrap();
            conn.execute_batch("CREATE TABLE stories (id TEXT PRIMARY KEY, name TEXT NOT NULL, summary TEXT DEFAULT '', tone TEXT DEFAULT '', style_guide TEXT DEFAULT '', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL); INSERT INTO stories (id,name,created_at,updated_at) VALUES ('old','Truyện cũ',1,1);").unwrap();
        }
        let db = StoryDb::new(&path).unwrap();
        let profile = db.get_story_profile("old").unwrap();
        assert_eq!(profile.name, "Truyện cũ");
        assert_eq!(profile.writing_language, "vi");
        drop(db);
        std::fs::remove_file(path).unwrap();
    }
}




