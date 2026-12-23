use rusqlite::{Connection, params, OptionalExtension};
use anyhow::Result;
use std::sync::Mutex;

pub struct StoryDb {
    pub(crate) conn: Mutex<Connection>,
    db_path: std::path::PathBuf,
    run_locks: Mutex<std::collections::HashMap<String, std::sync::Arc<tokio::sync::Mutex<()>>>>,
    pub(crate) snapshot_cache: Mutex<std::collections::HashMap<(String, Option<String>, Option<usize>), (u64, crate::story_memory::StoryMemorySnapshot)>>,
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
            CREATE TABLE IF NOT EXISTS story_opencode_sessions (
                story_id TEXT PRIMARY KEY REFERENCES stories(id) ON DELETE CASCADE,
                session_id TEXT NOT NULL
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
            context_revision INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(story_id, project_id));")?;
        for (column, definition) in [("predecessor_project_id", "TEXT"), ("last_frame", "INTEGER NOT NULL DEFAULT -1"), ("context_revision", "INTEGER NOT NULL DEFAULT 0")] {
            let exists = conn.prepare("PRAGMA table_info(story_project_context)")?.query_map([], |r| r.get::<_, String>(1))?.any(|n| n.is_ok_and(|n| n == column));
            if !exists { conn.execute(&format!("ALTER TABLE story_project_context ADD COLUMN {column} {definition}"), [])?; }
        }
        for (column, definition) in [
            ("narration_notes", "TEXT NOT NULL DEFAULT ''"),
            ("tts_notes", "TEXT NOT NULL DEFAULT ''"),
            ("writing_language", "TEXT NOT NULL DEFAULT 'vi'"),
            ("forbidden_patterns", "TEXT NOT NULL DEFAULT '[]'"),
            ("world_notes", "TEXT NOT NULL DEFAULT ''"),
        ] {
            let exists = conn.prepare("PRAGMA table_info(stories)")?
                .query_map([], |row| row.get::<_, String>(1))?
                .any(|name| name.is_ok_and(|name| name == column));
            if !exists {
                conn.execute(&format!("ALTER TABLE stories ADD COLUMN {column} {definition}"), [])?;
            }
        }
        // Tool ngoài/DB copy có thể ghi 'YYYY-MM-DD' vào cột INTEGER; row.get::<u64>()
        // sẽ fail "Invalid column type Text" (bench story profile). Chuẩn hoá về epoch giây.
        for (table, columns) in [
            ("stories", &["created_at", "updated_at"][..]),
            ("characters", &["created_at"][..]),
            ("lore_docs", &["created_at"][..]),
            ("memories", &["created_at", "updated_at"][..]),
        ] {
            for column in columns {
                conn.execute(
                    &format!("UPDATE {table} SET {column} = COALESCE(CAST(strftime('%s', {column}) AS INTEGER), 0) WHERE typeof({column}) = 'text'"),
                    [],
                )?;
            }
        }
        conn.execute_batch("CREATE TABLE IF NOT EXISTS story_run_state(story_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, fingerprint TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS story_context_checkpoints(story_id TEXT,project_id TEXT,last_frame INTEGER,summary TEXT,recent_json TEXT,fingerprint TEXT,PRIMARY KEY(story_id,project_id,last_frame));
            CREATE TABLE IF NOT EXISTS story_project_fingerprints(story_id TEXT NOT NULL, project_id TEXT NOT NULL, fingerprint TEXT NOT NULL, PRIMARY KEY(story_id,project_id));
            CREATE TABLE IF NOT EXISTS story_ai_session_history(story_id TEXT, role TEXT, provider_id TEXT, model TEXT, session_id TEXT, retired_at INTEGER);")?;
        let has_completed = conn.prepare("PRAGMA table_info(story_run_state)")?.query_map([],|r|r.get::<_,String>(1))?.any(|n|n.is_ok_and(|n|n=="completed"));
        if !has_completed { conn.execute("ALTER TABLE story_run_state ADD COLUMN completed INTEGER NOT NULL DEFAULT 0",[])?; }
        let has_story_id = conn.prepare("PRAGMA table_info(memories)")?.query_map([], |r| r.get::<_, String>(1))?.any(|n| n.is_ok_and(|n| n == "story_id"));
        if !has_story_id { conn.execute("ALTER TABLE memories ADD COLUMN story_id TEXT", [])?; }
        conn.execute("CREATE INDEX IF NOT EXISTS memories_story_id ON memories(story_id)", [])?;
        let db = Self { conn: Mutex::new(conn), db_path: db_path.to_path_buf(), run_locks: Mutex::new(std::collections::HashMap::new()), snapshot_cache: Mutex::new(std::collections::HashMap::new()) };
        db.initialize_story_memory()?;
        Ok(db)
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
        self.create_story_once(name, None)
    }

    pub fn create_project_once(
        &self,
        manager: &crate::settings::ProjectManager,
        request_id: &str,
        name: &str,
        file_path: Option<&std::path::Path>,
        story_id: Option<String>,
        story_arc_name: Option<String>,
        create_unique: bool,
    ) -> Result<crate::models::Project> {
        let request_id = uuid::Uuid::parse_str(request_id)?.to_string();
        anyhow::ensure!(file_path.is_some(), "Yêu cầu phục hồi cần đường dẫn lưu dự án");
        let payload = serde_json::to_string(&(name, file_path, &story_id, &story_arc_name, create_unique))?;
        let mut conn = self.conn.lock().unwrap();
        conn.execute_batch("CREATE TABLE IF NOT EXISTS project_creation_requests (request_id TEXT PRIMARY KEY, payload TEXT NOT NULL, project_json TEXT NOT NULL, path TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 0)")?;
        let transaction = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        let receipt: Option<(String, String, String, bool)> = transaction.query_row(
            "SELECT payload, project_json, path, published FROM project_creation_requests WHERE request_id=?1",
            [&request_id],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
        ).optional()?;
        let (project, path, published) = if let Some((saved_payload, project_json, path, published)) = receipt {
            anyhow::ensure!(saved_payload == payload, "Mã yêu cầu đã dùng cho dự án khác");
            (serde_json::from_str::<crate::models::Project>(&project_json)?, std::path::PathBuf::from(path), published)
        } else {
            let requested_path = file_path.unwrap();
            let (effective_name, path) = if create_unique {
                manager.next_available_project_path(name, requested_path)
            } else {
                (name.to_string(), manager.project_creation_path(name, requested_path)?)
            };
            let mut project = manager.prepare_project(&effective_name, story_id, story_arc_name);
            project.project_id = uuid::Uuid::new_v4().to_string();
            transaction.execute(
                "INSERT INTO project_creation_requests (request_id,payload,project_json,path) VALUES (?1,?2,?3,?4)",
                params![request_id, payload, serde_json::to_string(&project)?, path.to_string_lossy()],
            )?;
            (project, path, false)
        };
        transaction.commit()?;
        let project = if path.exists() {
            let existing: crate::models::Project = serde_json::from_slice(&std::fs::read(&path)?)?;
            anyhow::ensure!(existing.project_id == project.project_id && existing.story_id == project.story_id, "PROJECT_EXISTS: Đường dẫn đã thuộc dự án khác, không thể phục hồi");
            existing
        } else {
            anyhow::ensure!(!published, "Tệp dự án đã tạo không còn tồn tại, không tự tạo lại");
            crate::settings::ProjectManager::publish_project(&project, &path)?;
            project
        };
        conn.execute("UPDATE project_creation_requests SET published=1 WHERE request_id=?1", [&request_id])?;
        manager.activate_created_project(project, Some(path))
    }

    pub fn create_story_once(&self, name: &str, request_id: Option<&str>) -> Result<StorySummary> {
        let conn = self.conn.lock().unwrap();
        let request = request_id.map(uuid::Uuid::parse_str).transpose()?.unwrap_or_else(uuid::Uuid::new_v4);
        let id = format!("story_{}", request.simple());
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        let inserted = conn.execute("INSERT INTO stories (id, name, created_at, updated_at) VALUES (?1, ?2, ?3, ?4) ON CONFLICT(id) DO NOTHING", params![id, name, now, now])?;
        if inserted == 0 {
            let existing: String = conn.query_row("SELECT name FROM stories WHERE id = ?1", [&id], |row| row.get(0))?;
            anyhow::ensure!(existing == name, "Mã yêu cầu đã dùng cho truyện khác");
            return Ok(conn.query_row("SELECT summary,created_at,updated_at FROM stories WHERE id=?1", [&id], |row| Ok(StorySummary {
                id: id.clone(), name: existing, summary: row.get(0)?, created_at: row.get(1)?, updated_at: row.get(2)?,
            }))?);
        }
        Ok(StorySummary { id, name: name.to_string(), summary: String::new(), created_at: now, updated_at: now })
    }

    pub fn delete_story(&self, story_id: &str) -> Result<()> {
        let mut conn = self.conn.lock().unwrap();
        conn.execute_batch("PRAGMA foreign_keys = ON")?;
        let tx = conn.transaction()?;
        tx.execute("DELETE FROM story_memory_session_revisions WHERE session_id IN (SELECT session_id FROM story_ai_sessions WHERE story_id=?1 UNION SELECT session_id FROM story_ai_session_history WHERE story_id=?1)", params![story_id])?;
        tx.execute("DELETE FROM story_memory_batches WHERE story_id=?1", params![story_id])?;
        tx.execute("DELETE FROM story_memory_overrides WHERE story_id=?1", params![story_id])?;
        tx.execute("DELETE FROM story_ai_sessions WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM story_project_context WHERE story_id = ?1", params![story_id])?;
        for table in ["story_run_state","story_project_fingerprints","story_ai_session_history","story_context_checkpoints"] { tx.execute(&format!("DELETE FROM {table} WHERE story_id=?1"),params![story_id])?; }
        tx.execute("DELETE FROM lore_docs WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM characters WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM memories WHERE story_id = ?1", params![story_id])?;
        tx.execute("DELETE FROM story_memory_versions WHERE story_id=?1",params![story_id])?;
        anyhow::ensure!(tx.execute("DELETE FROM stories WHERE id = ?1", params![story_id])? == 1, "Không tìm thấy truyện");
        tx.commit()?;
        Ok(())
    }

    pub fn get_story_profile(&self, story_id: &str) -> Result<StoryProfile> {
        let conn = self.conn.lock().unwrap();
        let mut profile = conn.query_row("SELECT id, name, summary, tone, style_guide, created_at, updated_at, narration_notes, tts_notes, writing_language, forbidden_patterns, world_notes FROM stories WHERE id = ?1", params![story_id], |row| {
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
                // DB copy/tool ngoài có thể để '' thay vì '[]'; JSON hỏng không được chặn cả story.
                forbidden_patterns: serde_json::from_str(&row.get::<_, String>(10)?).unwrap_or_default(),
                world_notes: row.get(11)?,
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

    pub fn opencode_session(&self, story_id: &str) -> Result<Option<String>> {
        Ok(self.conn.lock().unwrap().query_row(
            "SELECT session_id FROM story_opencode_sessions WHERE story_id = ?1",
            [story_id],
            |row| row.get(0),
        ).optional()?)
    }

    pub fn save_opencode_session(&self, story_id: &str, session_id: &str) -> Result<()> {
        anyhow::ensure!(
            !session_id.is_empty() && !session_id.chars().any(|c| c.is_whitespace() || c.is_control()),
            "Mã session OpenCode không hợp lệ"
        );
        let updated = self.conn.lock().unwrap().execute(
            "INSERT INTO story_opencode_sessions (story_id, session_id)
             SELECT id, ?2 FROM stories WHERE id = ?1
             ON CONFLICT(story_id) DO UPDATE SET session_id = excluded.session_id",
            params![story_id, session_id],
        )?;
        anyhow::ensure!(updated == 1, "Không tìm thấy truyện");
        Ok(())
    }

    pub fn clear_opencode_session(&self, story_id: &str) -> Result<()> {
        self.conn.lock().unwrap().execute(
            "DELETE FROM story_opencode_sessions WHERE story_id = ?1",
            [story_id],
        )?;
        Ok(())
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

    /// Rewind/profile/image changes retire provider sessions; OpenCode's durable CLI session is kept.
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
        let existing: Option<Option<String>> = tx.query_row(
            "SELECT predecessor_project_id FROM story_project_context WHERE story_id=?1 AND project_id=?2",
            params![story_id, project_id], |r| r.get(0),
        ).optional()?;
        if existing.as_ref().is_some_and(|parent| parent.as_deref() == predecessor) {
            return Ok(());
        }
        let mut cursor = predecessor.map(str::to_string);
        let mut visited = std::collections::HashSet::new();
        while let Some(id) = cursor {
            anyhow::ensure!(id!=project_id && visited.insert(id.clone()), "Chương tiền nhiệm tạo vòng lặp");
            let row: Option<(Option<String>,i64)> = tx.query_row("SELECT predecessor_project_id,last_frame FROM story_project_context WHERE story_id=?1 AND project_id=?2",params![story_id,id],|r|Ok((r.get(0)?,r.get(1)?))).optional()?;
            let (parent, _) = row.ok_or_else(|| anyhow::anyhow!("Project tiền nhiệm không thuộc truyện này"))?;
            cursor = parent;
        }
        tx.execute("INSERT INTO story_project_context(story_id,project_id,predecessor_project_id,updated_at) VALUES(?1,?2,?3,unixepoch()) ON CONFLICT(story_id,project_id) DO UPDATE SET predecessor_project_id=excluded.predecessor_project_id,summary='',recent_json='[]',last_frame=-1",params![story_id,project_id,predecessor])?;
        let affected = "WITH RECURSIVE affected(project_id) AS (
            SELECT ?2
            UNION
            SELECT child.project_id FROM story_project_context child
            JOIN affected parent ON child.predecessor_project_id=parent.project_id
            WHERE child.story_id=?1
        )";
        let scope = "WHERE story_id=?1 AND project_id IN (SELECT project_id FROM affected)";
        for statement in [
            "UPDATE story_project_context SET summary='',recent_json='[]',last_frame=-1",
            "DELETE FROM story_context_checkpoints",
            "DELETE FROM story_memory_batches",
            "DELETE FROM story_memory_checkpoints",
        ] {
            tx.execute(&format!("{affected} {statement} {scope}"), params![story_id, project_id])?;
        }
        if existing.is_some() {
            tx.execute(
                &format!("{affected} UPDATE story_project_context SET context_revision=context_revision+1 {scope}"),
                params![story_id, project_id],
            )?;
        }
        let used: bool = tx.query_row(&format!("{affected} SELECT EXISTS(SELECT 1 FROM story_run_state {scope})"),params![story_id,project_id],|row|row.get(0))?;
        if used {
            tx.execute("DELETE FROM story_run_state WHERE story_id=?1",params![story_id])?;
            tx.execute("INSERT INTO story_ai_session_history SELECT story_id,role,provider_id,model,session_id,unixepoch() FROM story_ai_sessions WHERE story_id=?1",params![story_id])?;
            tx.execute("DELETE FROM story_ai_sessions WHERE story_id=?1",params![story_id])?;
        }
        tx.commit()?;
        self.snapshot_cache.lock().unwrap().clear();
        Ok(())
    }

    pub(crate) fn narration_context_revisions(&self, story_id: &str) -> Result<std::collections::HashMap<String, u64>> {
        let connection = self.conn.lock().unwrap();
        let mut statement = connection.prepare("SELECT project_id, context_revision FROM story_project_context WHERE story_id=?1")?;
        let rows = statement.query_map([story_id], |row| Ok((row.get(0)?, row.get(1)?)))?;
        Ok(rows.collect::<rusqlite::Result<_>>()?)
    }

    /// Allocate lazily only when this provider/model is actually called.
    pub fn ensure_ai_session(&self, story_id: &str, role: &str, provider_id: &str, provider_name: &str, model: &str) -> Result<String> {
        let conn = self.conn.lock().unwrap();
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs() as i64;
        let id = format!("mk-studio-{}-{}", role, uuid::Uuid::new_v4().simple());
        conn.execute("INSERT OR IGNORE INTO story_ai_sessions(story_id,role,provider_id,provider_name,model,session_id,created_at,updated_at) VALUES(?1,?2,?3,?4,?5,?6,?7,?7)", params![story_id,role,provider_id,provider_name,model,id,now])?;
        Ok(conn.query_row("SELECT session_id FROM story_ai_sessions WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND model=?4", params![story_id,role,provider_id,model], |r| r.get(0))?)
    }

    /// Hub Gemini can switch models in the same conversation. Keep roles/providers separate.
    pub fn ensure_shared_gemini_session(&self, story_id: &str, role: &str, provider_id: &str, provider_name: &str, model: &str) -> Result<String> {
        let conn = self.conn.lock().unwrap();
        let session: Option<String> = conn.query_row(
            "SELECT session_id FROM story_ai_sessions WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND model LIKE 'gemini-%' ORDER BY created_at ASC, model ASC LIMIT 1",
            params![story_id, role, provider_id], |r| r.get(0)).optional()?;
        let id = session.unwrap_or_else(|| format!("mk-studio-{}-{}", role, uuid::Uuid::new_v4().simple()));
        conn.execute("INSERT INTO story_ai_sessions(story_id,role,provider_id,provider_name,model,session_id,created_at,updated_at) VALUES(?1,?2,?3,?4,?5,?6,unixepoch(),unixepoch()) ON CONFLICT(story_id,role,provider_id,model) DO UPDATE SET session_id=excluded.session_id,updated_at=excluded.updated_at", params![story_id,role,provider_id,provider_name,model,id])?;
        Ok(id)
    }

    /// Retire only the failed Hub conversation; rehydrate the replacement from Story Art.
    pub fn rotate_shared_gemini_session(&self, story_id: &str, role: &str, provider_id: &str, failed_session: &str, reason: &str) -> Result<bool> {
        let mut conn=self.conn.lock().unwrap();let tx=conn.transaction()?;
        let current:bool=tx.query_row("SELECT EXISTS(SELECT 1 FROM story_ai_sessions WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND session_id=?4 AND model LIKE 'gemini-%')",params![story_id,role,provider_id,failed_session],|r|r.get(0))?;
        if !current {return Ok(false);}
        tx.execute("INSERT INTO story_ai_session_history(story_id,role,provider_id,model,session_id,retired_at) SELECT story_id,role,provider_id,model,session_id,unixepoch() FROM story_ai_sessions WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND model LIKE 'gemini-%'",params![story_id,role,provider_id])?;
        log::warn!("narra.session.retired role={} provider={} reason={}",role,provider_id,reason.chars().take(400).collect::<String>());
        let replacement=format!("mk-studio-{}-{}",role,uuid::Uuid::new_v4().simple());
        let changed=tx.execute("UPDATE story_ai_sessions SET session_id=?5,status='created',last_error='',created_at=unixepoch(),updated_at=unixepoch() WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND model LIKE 'gemini-%'",params![story_id,role,provider_id,failed_session,replacement])?;
        tx.commit()?;Ok(changed>0)
    }

    /// Persist consecutive session-bearing failures across resumed runs.
    pub fn record_session_attempt(&self, session: &str, success: bool) -> Result<u32> {
        let mut conn = self.conn.lock().unwrap();
        let tx = conn.transaction()?;
        tx.execute_batch("CREATE TABLE IF NOT EXISTS story_ai_session_failures(session_id TEXT PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0)")?;
        tx.execute("INSERT INTO story_ai_session_failures(session_id,failures) VALUES(?1,?2) ON CONFLICT(session_id) DO UPDATE SET failures=CASE WHEN ?2=0 THEN 0 ELSE failures+1 END", params![session, if success {0} else {1}])?;
        let count = tx.query_row("SELECT failures FROM story_ai_session_failures WHERE session_id=?1", params![session], |r|r.get::<_,u32>(0))?;
        tx.commit()?;
        Ok(count)
    }

    /// Replace only mappings pointing to the failed session, retaining the audit history.
    pub fn rotate_ai_session(&self, story: &str, role: &str, provider: &str, failed: &str, reason: &str) -> Result<bool> {
        let mut conn=self.conn.lock().unwrap(); let tx=conn.transaction()?;
        tx.execute("INSERT INTO story_ai_session_history(story_id,role,provider_id,model,session_id,retired_at) SELECT story_id,role,provider_id,model,session_id,unixepoch() FROM story_ai_sessions WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND session_id=?4",params![story,role,provider,failed])?;
        let replacement=format!("mk-studio-{}-{}",role,uuid::Uuid::new_v4().simple());
        let count=tx.execute("UPDATE story_ai_sessions SET session_id=?5,status='created',last_error='',created_at=unixepoch(),updated_at=unixepoch() WHERE story_id=?1 AND role=?2 AND provider_id=?3 AND session_id=?4",params![story,role,provider,failed,replacement])?;
        tx.commit()?;
        if count>0 {log::warn!("narra.session.rotated role={} provider={} reason={}",role,provider,reason.chars().take(200).collect::<String>());}
        Ok(count>0)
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
        let forbidden_patterns = if let Some(value) = body.get("forbidden_patterns") {
            let patterns: Vec<String> = serde_json::from_value(value.clone())?;
            anyhow::ensure!(patterns.iter().all(|p| !p.trim().is_empty()), "Forbidden patterns must not be empty");
            Some(serde_json::to_string(&patterns)?)
        } else { None };
        let conn = self.conn.lock().unwrap();
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs();
        let changed = conn.execute(
            "UPDATE stories SET name=COALESCE(?1,name), summary=COALESCE(?2,summary), tone=COALESCE(?3,tone), style_guide=COALESCE(?4,style_guide), narration_notes=COALESCE(?5,narration_notes), tts_notes=COALESCE(?6,tts_notes), writing_language=COALESCE(?7,writing_language), forbidden_patterns=COALESCE(?10,forbidden_patterns), world_notes=COALESCE(?11,world_notes), updated_at=?8 WHERE id=?9",
            params![body["name"].as_str(), body["summary"].as_str(), body["tone"].as_str(), body["style_guide"].as_str(), body["narration_notes"].as_str(), body["tts_notes"].as_str(), body["writing_language"].as_str(), now, story_id, forbidden_patterns, body["world_notes"].as_str()],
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
        let mut stmt = conn.prepare("SELECT id, content, category, tags, created_at, updated_at, story_id FROM memories ORDER BY updated_at DESC")?;
        let rows = stmt.query_map([], |row| {
            let tags_str: String = row.get(3)?;
            let tags: Vec<String> = serde_json::from_str(&tags_str).unwrap_or_default();
            Ok(MemoryNote {
                id: row.get(0)?,
                story_id: row.get(6)?,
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
        anyhow::ensure!(!content.trim().is_empty(), "Memory content must not be empty");
        let conn = self.conn.lock().unwrap();
        let id = format!("mem_{}", uuid::Uuid::new_v4().simple());
        let tags_json = serde_json::to_string(tags)?;
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        conn.execute("INSERT INTO memories (id, content, category, tags, created_at, updated_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6)", params![id, content, category, tags_json, now, now])?;
        Ok(MemoryNote { id, story_id: None, content: content.to_string(), category: category.to_string(), tags: tags.to_vec(), created_at: now, updated_at: now })
    }

    pub fn update_memory(&self, mem_id: &str, content: &str, category: &str, tags: &[String]) -> Result<()> {
        anyhow::ensure!(!content.trim().is_empty(), "Memory content must not be empty");
        let conn = self.conn.lock().unwrap();
        let tags_json = serde_json::to_string(tags)?;
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
        anyhow::ensure!(conn.execute("UPDATE memories SET content=?1, category=?2, tags=?3, updated_at=?4 WHERE id=?5", params![content, category, tags_json, now, mem_id])? == 1, "Memory not found");
        Ok(())
    }

    pub fn delete_memory(&self, mem_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        anyhow::ensure!(conn.execute("DELETE FROM memories WHERE id = ?1", params![mem_id])? == 1, "Memory not found");
        Ok(())
    }

    pub fn clear_memories(&self) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute("DELETE FROM memories", [])?;
        Ok(())
    }

    /// Manual facts belonging to one story. Legacy unassigned notes stay outside this view.
    pub fn list_story_memories(&self, story_id: &str) -> Result<Vec<MemoryNote>> {
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        let mut stmt = conn.prepare("SELECT id, content, category, tags, created_at, updated_at FROM memories WHERE story_id=?1 ORDER BY updated_at DESC, rowid DESC")?;
        let rows = stmt.query_map(params![story_id], |r| Ok(MemoryNote {
            id: r.get(0)?, story_id: Some(story_id.to_string()), content: r.get(1)?, category: r.get(2)?,
            tags: serde_json::from_str(&r.get::<_, String>(3)?).unwrap_or_default(), created_at: r.get(4)?, updated_at: r.get(5)?,
        }))?;
        Ok(rows.collect::<rusqlite::Result<Vec<_>>>()?)
    }

    fn require_story(conn: &Connection, story_id: &str) -> Result<()> {
        anyhow::ensure!(!story_id.trim().is_empty(), "Chưa chọn truyện");
        anyhow::ensure!(conn.query_row("SELECT EXISTS(SELECT 1 FROM stories WHERE id=?1)", params![story_id], |r| r.get::<_, bool>(0))?, "Không tìm thấy truyện");
        Ok(())
    }

    pub fn add_story_memory(&self, story_id: &str, content: &str, category: &str, tags: &[String]) -> Result<MemoryNote> {
        anyhow::ensure!(!content.trim().is_empty(), "Nội dung bộ nhớ không được trống");
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        let id = format!("mem_{}", uuid::Uuid::new_v4().simple());
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs();
        anyhow::ensure!(conn.execute("INSERT INTO memories(id,story_id,content,category,tags,created_at,updated_at) VALUES(?1,?2,?3,?4,?5,?6,?6)", params![id,story_id,content.trim(),category,serde_json::to_string(tags)?,now])? == 1, "Không thêm được bộ nhớ");
        Ok(MemoryNote { id, story_id: Some(story_id.to_string()), content: content.trim().to_string(), category: category.to_string(), tags: tags.to_vec(), created_at: now, updated_at: now })
    }

    pub fn update_story_memory(&self, story_id: &str, mem_id: &str, content: &str, category: &str, tags: &[String]) -> Result<()> {
        anyhow::ensure!(!content.trim().is_empty(), "Nội dung bộ nhớ không được trống");
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs();
        anyhow::ensure!(conn.execute("UPDATE memories SET content=?1,category=?2,tags=?3,updated_at=?4 WHERE id=?5 AND story_id=?6", params![content.trim(),category,serde_json::to_string(tags)?,now,mem_id,story_id])? == 1, "Không tìm thấy bộ nhớ trong truyện này");
        Ok(())
    }

    pub fn delete_story_memory(&self, story_id: &str, mem_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        anyhow::ensure!(conn.execute("DELETE FROM memories WHERE id=?1 AND story_id=?2", params![mem_id,story_id])? == 1, "Không tìm thấy bộ nhớ trong truyện này");
        Ok(())
    }

    pub fn clear_story_memories(&self, story_id: &str) -> Result<usize> {
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        Ok(conn.execute("DELETE FROM memories WHERE story_id=?1", params![story_id])?)
    }

    pub fn patch_story_character(&self, story_id: &str, char_id: &str, body: &serde_json::Value) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        let fields = ["canonical_name", "gender", "role", "appearance", "speech_style", "description"];
        let mut values = conn.query_row("SELECT canonical_name,gender,role,appearance,speech_style,description FROM characters WHERE id=?1 AND story_id=?2", params![char_id,story_id], |r| {
            (0..6).map(|i| r.get::<_, String>(i)).collect::<rusqlite::Result<Vec<_>>>()
        })?;
        for (index, field) in fields.iter().enumerate() {
            if let Some(value) = body.get(*field) { values[index] = value.as_str().ok_or_else(|| anyhow::anyhow!("Invalid character field: {field}"))?.to_string(); }
        }
        anyhow::ensure!(!values[0].trim().is_empty(), "Character name must not be empty");
        anyhow::ensure!(conn.execute("UPDATE characters SET canonical_name=?1,gender=?2,role=?3,appearance=?4,speech_style=?5,description=?6 WHERE id=?7 AND story_id=?8", params![values[0],values[1],values[2],values[3],values[4],values[5],char_id,story_id])? == 1, "Character not found in story");
        Ok(())
    }

    pub fn delete_story_character(&self, story_id: &str, char_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        anyhow::ensure!(conn.execute("DELETE FROM characters WHERE id=?1 AND story_id=?2", params![char_id,story_id])? == 1, "Không tìm thấy nhân vật trong truyện này");
        Ok(())
    }

    pub fn delete_story_lore_doc(&self, story_id: &str, doc_id: &str) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        Self::require_story(&conn, story_id)?;
        anyhow::ensure!(conn.execute("DELETE FROM lore_docs WHERE id=?1 AND story_id=?2", params![doc_id,story_id])? == 1, "Không tìm thấy tài liệu trong truyện này");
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
    #[serde(default)]
    pub forbidden_patterns: Vec<String>,
    #[serde(default)]
    pub world_notes: String,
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
    #[serde(default)]
    pub story_id: Option<String>,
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
    fn failed_shared_session_rotates_atomically_without_crossing_roles() {
        let db=StoryDb::new(std::path::Path::new(":memory:")).unwrap();let story=db.create_story("Rotate").unwrap();
        let old=db.ensure_shared_gemini_session(&story.id,"writer","hub","Hub","gemini-3.1-pro").unwrap();
        assert_eq!(old,db.ensure_shared_gemini_session(&story.id,"writer","hub","Hub","gemini-3.8-flash").unwrap());
        let vision=db.ensure_shared_gemini_session(&story.id,"vision","hub","Hub","gemini-3.8-flash").unwrap();
        assert!(db.rotate_shared_gemini_session(&story.id,"writer","hub",&old,"timeout").unwrap());
        let new=db.ensure_shared_gemini_session(&story.id,"writer","hub","Hub","gemini-3.1-pro").unwrap();assert_ne!(old,new);
        assert_eq!(new,db.ensure_shared_gemini_session(&story.id,"writer","hub","Hub","gemini-3.8-flash").unwrap());
        assert_eq!(vision,db.ensure_shared_gemini_session(&story.id,"vision","hub","Hub","gemini-3.8-flash").unwrap());
        assert!(!db.rotate_shared_gemini_session(&story.id,"writer","hub",&old,"stale parallel failure").unwrap());
        let history:i64=db.conn.lock().unwrap().query_row("SELECT count(*) FROM story_ai_session_history",[],|r|r.get(0)).unwrap();assert_eq!(history,2);
        db.delete_story(&story.id).unwrap();let history:i64=db.conn.lock().unwrap().query_row("SELECT count(*) FROM story_ai_session_history",[],|r|r.get(0)).unwrap();assert_eq!(history,0);
    }

    #[test]
    fn text_timestamps_are_normalized_on_open() {
        let path = std::env::temp_dir().join(format!("mk-studio-storydb-{}.db", uuid::Uuid::new_v4().simple()));
        {
            let db = StoryDb::new(&path).unwrap();
            db.conn.lock().unwrap().execute(
                "INSERT INTO stories (id,name,created_at,updated_at,forbidden_patterns) VALUES ('legacy','Legacy','2026-10-29','2026-10-29','')",
                [],
            ).unwrap();
            db.conn.lock().unwrap().execute(
                "INSERT INTO characters (id,story_id,canonical_name,created_at) VALUES ('c1','legacy','Nhân vật','2026-10-29')",
                [],
            ).unwrap();
        }
        let db = StoryDb::new(&path).unwrap();
        let profile = db.get_story_profile("legacy").unwrap();
        assert!(profile.created_at > 0, "{}", profile.created_at);
        assert_eq!(profile.created_at, profile.updated_at);
        assert!(profile.forbidden_patterns.is_empty());
        assert!(db.list_stories().unwrap().iter().any(|s| s.id == "legacy"));
        let text_columns: i64 = db.conn.lock().unwrap().query_row(
            "SELECT (SELECT count(*) FROM stories WHERE typeof(created_at)='text') + (SELECT count(*) FROM characters WHERE typeof(created_at)='text')",
            [], |r| r.get(0),
        ).unwrap();
        assert_eq!(text_columns, 0);
        drop(db);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn profile_forbidden_patterns_roundtrip_and_validation() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("S").unwrap();
        assert!(db.get_story_profile(&story.id).unwrap().forbidden_patterns.is_empty());
        db.patch_story_profile(&story.id, &serde_json::json!({"forbidden_patterns": ["rule"]})).unwrap();
        db.patch_story_profile(&story.id, &serde_json::json!({"tone": "quiet"})).unwrap();
        assert_eq!(db.get_story_profile(&story.id).unwrap().forbidden_patterns, vec!["rule"]);
        for value in [serde_json::json!(null), serde_json::json!("bad"), serde_json::json!([1]), serde_json::json!([" "])] {
            assert!(db.patch_story_profile(&story.id, &serde_json::json!({"forbidden_patterns": value})).is_err());
        }
        db.patch_story_profile(&story.id, &serde_json::json!({"forbidden_patterns": []})).unwrap();
        assert!(db.get_story_profile(&story.id).unwrap().forbidden_patterns.is_empty());
    }

    #[test]
    fn delete_story_and_change_lineage_clean_live_memory_only_in_scope() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let a = db.create_story("A").unwrap(); let b = db.create_story("B").unwrap();
        let session = db.ensure_ai_session(&a.id, "writer", "p", "P", "m").unwrap();
        let other_session = db.ensure_ai_session(&b.id, "writer", "p", "P", "m").unwrap();
        db.mark_session_memory_revision(&session, 1).unwrap();
        db.mark_session_memory_revision(&other_session, 2).unwrap();
        {
            let conn = db.conn.lock().unwrap();
            for (story,project) in [(&a.id,"chapter"), (&a.id,"other"), (&b.id,"chapter")] {
                conn.execute("INSERT INTO story_memory_batches(story_id,project_id,first_frame,last_frame,fingerprint,payload,status) VALUES(?1,?2,0,1,'fp','{}','committed')", rusqlite::params![story,project]).unwrap();
            }
        }
        db.set_project_predecessor(&a.id,"chapter",None).unwrap();
        {
            let conn = db.conn.lock().unwrap();
            assert_eq!(conn.query_row("SELECT COUNT(*) FROM story_memory_batches WHERE story_id=?1", rusqlite::params![a.id], |r| r.get::<_,usize>(0)).unwrap(), 1);
        }
        db.add_story_memory(&a.id,"fact","general",&[]).unwrap();
        db.delete_story(&a.id).unwrap();
        assert!(db.session_memory_revision(&session).unwrap().is_none());
        assert_eq!(db.session_memory_revision(&other_session).unwrap(), Some(2));
        let conn = db.conn.lock().unwrap();
        assert_eq!(conn.query_row("SELECT COUNT(*) FROM story_memory_batches WHERE story_id=?1",rusqlite::params![a.id],|r|r.get::<_,usize>(0)).unwrap(),0);
        assert_eq!(conn.query_row("SELECT COUNT(*) FROM story_memory_batches WHERE story_id=?1",rusqlite::params![b.id],|r|r.get::<_,usize>(0)).unwrap(),1);
    }

    #[test]
    fn manual_facts_crud_is_scoped_and_validates_rows() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let a = db.create_story("A").unwrap();
        let b = db.create_story("B").unwrap();
        let legacy = db.add_memory("legacy", "general", &[]).unwrap();
        let ma = db.add_story_memory(&a.id, " fact A ", "canon", &["tag".into()]).unwrap();
        let mb = db.add_story_memory(&b.id, "fact B", "general", &[]).unwrap();
        assert_eq!(ma.content, "fact A");
        assert_eq!(db.list_story_memories(&a.id).unwrap().len(), 1);
        assert!(db.update_story_memory(&b.id, &ma.id, "wrong", "general", &[]).is_err());
        assert!(db.delete_story_memory(&b.id, &ma.id).is_err());
        assert!(db.delete_story_memory(&a.id, &legacy.id).is_err());
        assert!(db.add_story_memory(&a.id, "  ", "general", &[]).is_err());
        assert!(db.update_story_memory(&a.id, &ma.id, "  ", "general", &[]).is_err());
        assert!(db.list_story_memories("missing").is_err());
        assert!(db.add_story_memory("missing", "fact", "general", &[]).is_err());
        db.update_story_memory(&a.id, &ma.id, "edited", "canon", &["kept".into()]).unwrap();
        assert_eq!(db.list_story_memories(&a.id).unwrap()[0].content, "edited");
        assert_eq!(db.clear_story_memories(&a.id).unwrap(), 1);
        assert_eq!(db.clear_story_memories(&a.id).unwrap(), 0);
        assert_eq!(db.list_story_memories(&b.id).unwrap()[0].id, mb.id);
        assert!(db.list_memories().unwrap().iter().any(|m| m.id == legacy.id && m.story_id.is_none()));
        db.delete_story_memory(&b.id, &mb.id).unwrap();
        assert!(db.delete_story_memory(&b.id, &mb.id).is_err());
    }

    #[test]
    fn manual_facts_migration_preserves_unassigned_data() {
        let path = std::env::temp_dir().join(format!("mk-memory-{}.db", uuid::Uuid::new_v4()));
        {
            let conn = rusqlite::Connection::open(&path).unwrap();
            conn.execute_batch("CREATE TABLE memories(id TEXT PRIMARY KEY,content TEXT NOT NULL,category TEXT,tags TEXT,created_at INTEGER,updated_at INTEGER); INSERT INTO memories VALUES('old','past','general','[]',1,1);").unwrap();
        }
        {
            let db = StoryDb::new(&path).unwrap();
            let story = db.create_story("New").unwrap();
            assert!(db.list_story_memories(&story.id).unwrap().is_empty());
            let legacy = db.list_memories().unwrap();
            assert_eq!(legacy[0].content, "past");
            assert!(legacy[0].story_id.is_none());
            db.clear_story_memories(&story.id).unwrap();
            assert_eq!(db.list_memories().unwrap().len(), 1);
        }
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn nested_story_deletes_and_character_patch_preserve_scope() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let a = db.create_story("A").unwrap(); let b = db.create_story("B").unwrap();
        let c = db.create_character(&a.id, "Name", "old", "main", "appearance", "speech", "description").unwrap();
        let lore = db.create_lore_doc(&a.id, "fact", "Title", "Content", &[], 0).unwrap();
        assert!(db.delete_story_character(&b.id, &c.id).is_err());
        assert!(db.delete_story_lore_doc(&b.id, &lore.id).is_err());
        assert!(db.patch_story_character(&b.id, &c.id, &serde_json::json!({"gender":"new"})).is_err());
        db.patch_story_character(&a.id, &c.id, &serde_json::json!({"gender":"new"})).unwrap();
        let updated = db.list_characters(&a.id).unwrap();
        assert_eq!(updated[0].canonical_name, "Name"); assert_eq!(updated[0].appearance, "appearance");
        db.delete_story_character(&a.id, &c.id).unwrap(); db.delete_story_lore_doc(&a.id, &lore.id).unwrap();
        assert!(db.get_story_profile(&a.id).is_ok());
        assert!(db.delete_story_character(&a.id, &c.id).is_err());
        db.delete_story(&a.id).unwrap(); assert!(db.delete_story(&a.id).is_err());
    }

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
    fn changing_predecessor_invalidates_the_entire_branch() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("S").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        for (project, parent) in [("B", "A"), ("C", "B"), ("D", "C")] {
            db.set_project_predecessor(&story.id, project, Some(parent)).unwrap();
        }
        for project in ["A", "B", "C", "D"] {
            db.save_project_context(&story.id, project, "saved", &["recent".into()], 4).unwrap();
        }
        db.set_project_predecessor(&story.id, "B", None).unwrap();
        let profile = db.get_story_profile(&story.id).unwrap();
        for project in ["A", "B", "C", "D"] {
            let context = profile.project_contexts.iter().find(|row| row.project_id == project).unwrap();
            assert_eq!(context.last_frame, if project == "A" { 4 } else { -1 });
            assert_eq!(context.summary, if project == "A" { "saved" } else { "" });
        }
    }

    #[test]
    fn story_creation_replays_the_same_request_only() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let request = uuid::Uuid::new_v4().to_string();
        let first = db.create_story_once("Story", Some(&request)).unwrap();
        assert_eq!(db.create_story_once("Story", Some(&request)).unwrap().id, first.id);
        assert!(db.create_story_once("Other", Some(&request)).is_err());
        assert!(db.create_story_once("Story", Some("invalid")).is_err());
        assert_eq!(db.list_stories().unwrap().len(), 1);
    }

    #[test]
    fn story_creation_recovers_a_lost_response_after_restart() {
        let path = std::env::temp_dir().join(format!(
            "mk-story-creation-{}.db",
            uuid::Uuid::new_v4()
        ));
        let request = uuid::Uuid::new_v4().to_string();
        let first_id = {
            let db = StoryDb::new(&path).unwrap();
            db.create_story_once("Story", Some(&request)).unwrap().id
        };
        {
            let db = StoryDb::new(&path).unwrap();
            let recovered = db.create_story_once("Story", Some(&request)).unwrap();
            assert_eq!(recovered.id, first_id);
            assert!(db.create_story_once("Other", Some(&request)).is_err());
            assert_eq!(db.list_stories().unwrap().len(), 1);
        }
        std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn changed_predecessor_persists_revision_for_chapter_and_descendants() {
        let path = std::env::temp_dir().join(format!("story-context-revisions-{}.db", uuid::Uuid::new_v4()));
        let story_id = {
            let db = StoryDb::new(&path).unwrap();
            let story = db.create_story("S").unwrap();
            db.ensure_project_lineage(&story.id, "old").unwrap();
            db.ensure_project_lineage(&story.id, "new").unwrap();
            db.set_project_predecessor(&story.id, "chapter", Some("old")).unwrap();
            db.set_project_predecessor(&story.id, "child", Some("chapter")).unwrap();
            assert!(db.narration_context_revisions(&story.id).unwrap().values().all(|&revision| revision == 0));
            db.set_project_predecessor(&story.id, "chapter", Some("new")).unwrap();
            story.id
        };
        {
            let db = StoryDb::new(&path).unwrap();
            db.set_project_predecessor(&story_id, "chapter", Some("new")).unwrap();
            let revisions = db.narration_context_revisions(&story_id).unwrap();
            assert_eq!(revisions["chapter"], 1);
            assert_eq!(revisions["child"], 1);
            assert_eq!(revisions["old"], 0);
            assert_eq!(revisions["new"], 0);
        }
        std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn unchanged_predecessor_preserves_context_and_memory_batches() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("S").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        db.ensure_project_lineage(&story.id, "B").unwrap();
        db.set_project_predecessor(&story.id, "B", Some("A")).unwrap();
        db.save_project_context(&story.id, "B", "saved", &["recent".into()], 4).unwrap();
        db.conn.lock().unwrap().execute(
            "INSERT INTO story_memory_batches(story_id,project_id,first_frame,last_frame,fingerprint,payload,status) VALUES(?1,'B',0,4,'fp','{}','committed')",
            rusqlite::params![story.id],
        ).unwrap();
        db.set_project_predecessor(&story.id, "B", Some("A")).unwrap();
        let profile = db.get_story_profile(&story.id).unwrap();
        let context = profile.project_contexts.iter().find(|p| p.project_id == "B").unwrap();
        assert_eq!(context.summary, "saved");
        assert_eq!(context.last_frame, 4);
        let count: i64 = db.conn.lock().unwrap().query_row(
            "SELECT COUNT(*) FROM story_memory_batches WHERE story_id=?1 AND project_id='B'",
            rusqlite::params![story.id], |row| row.get(0),
        ).unwrap();
        assert_eq!(count, 1);
    }

    #[test]
    fn predecessor_changes_preserve_opencode_session_per_story() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("S").unwrap();
        let other = db.create_story("Other").unwrap();
        for project in ["A", "B", "C"] {
            db.ensure_project_lineage(&story.id, project).unwrap();
        }
        db.set_project_predecessor(&story.id, "B", Some("A")).unwrap();
        db.save_opencode_session(&story.id, "old-lineage").unwrap();
        db.save_opencode_session(&other.id, "other-story").unwrap();
        db.set_project_predecessor(&story.id, "B", Some("A")).unwrap();
        assert_eq!(db.opencode_session(&story.id).unwrap().as_deref(), Some("old-lineage"));
        db.set_project_predecessor(&story.id, "B", Some("C")).unwrap();
        assert_eq!(db.opencode_session(&story.id).unwrap().as_deref(), Some("old-lineage"));
        assert_eq!(db.opencode_session(&other.id).unwrap().as_deref(), Some("other-story"));
    }

    #[test]
    fn rewind_resets_context_but_preserves_opencode_conversation() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("S").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        db.prepare_narration_run(&story.id, "A", 0, "fp").unwrap();
        db.save_project_context(&story.id, "A", "future", &[], 9).unwrap();
        db.complete_narration_run(&story.id, "A").unwrap();
        db.save_opencode_session(&story.id, "future-session").unwrap();
        assert!(db.prepare_narration_run(&story.id, "A", 5, "fp").unwrap());
        assert_eq!(db.opencode_session(&story.id).unwrap().as_deref(), Some("future-session"));
    }

    #[test]
    fn opencode_session_survives_reopen_and_remains_isolated_by_story() {
        let path = std::env::temp_dir().join(format!("mk_opencode_session_{}.db", uuid::Uuid::new_v4()));
        let story_id;
        let other_id;
        {
            let db = StoryDb::new(&path).unwrap();
            story_id = db.create_story("CLI story").unwrap().id;
            other_id = db.create_story("Other story").unwrap().id;
            db.save_opencode_session(&story_id, "cli-session-1").unwrap();
            db.save_opencode_session(&other_id, "other-cli-session").unwrap();
        }
        {
            let db = StoryDb::new(&path).unwrap();
            assert_eq!(db.opencode_session(&story_id).unwrap().as_deref(), Some("cli-session-1"));
            assert_eq!(db.opencode_session(&other_id).unwrap().as_deref(), Some("other-cli-session"));
            db.save_opencode_session(&story_id, "cli-session-2").unwrap();
            assert_eq!(db.opencode_session(&story_id).unwrap().as_deref(), Some("cli-session-2"));
            assert_eq!(db.opencode_session(&other_id).unwrap().as_deref(), Some("other-cli-session"));
            db.clear_opencode_session(&story_id).unwrap();
            assert!(db.opencode_session(&story_id).unwrap().is_none());
            assert_eq!(db.opencode_session(&other_id).unwrap().as_deref(), Some("other-cli-session"));
        }
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn failed_predecessor_change_preserves_opencode_session() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("S").unwrap();
        db.ensure_project_lineage(&story.id, "B").unwrap();
        db.save_opencode_session(&story.id, "cli-session").unwrap();
        assert!(db.set_project_predecessor(&story.id, "B", Some("missing")).is_err());
        assert_eq!(db.opencode_session(&story.id).unwrap().as_deref(), Some("cli-session"));
    }

    #[test]
    fn opencode_session_rejects_invalid_ids_and_stories() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("CLI story").unwrap();
        db.save_opencode_session(&story.id, "ses_valid").unwrap();

        for invalid in ["", " ", "ses_bad\nvalue", "ses_bad\0value"] {
            assert!(db.save_opencode_session(&story.id, invalid).is_err());
        }
        assert_eq!(db.opencode_session(&story.id).unwrap().as_deref(), Some("ses_valid"));
        assert!(db.save_opencode_session("missing", "ses_valid").is_err());
        assert!(db.opencode_session("missing").unwrap().is_none());

        db.delete_story(&story.id).unwrap();
        assert!(db.opencode_session(&story.id).unwrap().is_none());
        assert!(db.save_opencode_session(&story.id, "ses_valid").is_err());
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
            "tone": "kịch tính", "narration_notes": "Giữ tên nhân vật", "tts_notes": "Đọc chậm", "writing_language": "vi",
            "world_notes": "Võ Đang đứng đầu chính đạo, triều đình suy yếu."
        })).unwrap();
        let profile = db.get_story_profile(&story.id).unwrap();
        assert_eq!(profile.name, "Tên truyện");
        assert_eq!(profile.summary, "Tóm tắt gốc");
        assert_eq!(profile.narration_notes, "Giữ tên nhân vật");
        assert_eq!(profile.tts_notes, "Đọc chậm");
        assert_eq!(profile.world_notes, "Võ Đang đứng đầu chính đạo, triều đình suy yếu.");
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
        assert!(db.opencode_session("old").unwrap().is_none());
        db.save_opencode_session("old", "ses_migrated").unwrap();
        drop(db);
        let reopened = StoryDb::new(&path).unwrap();
        assert_eq!(reopened.opencode_session("old").unwrap().as_deref(), Some("ses_migrated"));
        drop(reopened);
        std::fs::remove_file(path).unwrap();
    }
}




