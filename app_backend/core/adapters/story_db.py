from __future__ import annotations

import array
import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app_backend.core.domain.story_context_models import (
    CharacterRecord,
    LoreDoc,
    ProjectStoryBinding,
    StoryLesson,
    StoryMemoryHit,
    StoryProfile,
    StoryRecord,
)


def _embedding_blob_to_vector(blob: bytes | None) -> list[float]:
    if not blob:
        return []
    try:
        arr = array.array("f")
        arr.frombytes(blob)
        return [float(x) for x in arr]
    except Exception:
        return []


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def _memory_query_tokens(query_text: str) -> list[str]:
    raw = (query_text or "").strip()
    if not raw:
        return []
    parts = re.split(r"[\s,.;:!?]+", raw)
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if len(p) >= 2:
            out.append(p)
    return out[:16]


def _quote_sqlite_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class StoryContextSQLiteAdapter:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    def _get_conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self):
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS stories (
                    story_id TEXT PRIMARY KEY,
                    story_name TEXT NOT NULL,
                    style_profile TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )""")
            tables = {
                str(row["name"])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for table_name in sorted(tables):
                if table_name.startswith("lore_docs_"):
                    conn.execute(f"DROP TABLE IF EXISTS {_quote_sqlite_identifier(table_name)}")
            if "project_bindings" in tables:
                existing_cols = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(project_bindings)").fetchall()
                }
                if "project_path" not in existing_cols:
                    conn.execute("DROP TABLE project_bindings")
                    tables.discard("project_bindings")
            if "frames" in tables:
                existing_cols = {
                    str(row["name"]) for row in conn.execute("PRAGMA table_info(frames)").fetchall()
                }
                if "evidence_packet" not in existing_cols:
                    conn.execute("DROP TABLE frames")
                    tables.discard("frames")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_bindings (
                    project_uid TEXT PRIMARY KEY,
                    project_name TEXT NOT NULL,
                    story_id TEXT NOT NULL,
                    project_path TEXT,
                    FOREIGN KEY(story_id) REFERENCES stories(story_id)
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS chapters (
                    chapter_id TEXT PRIMARY KEY,
                    project_uid TEXT NOT NULL,
                    story_id TEXT NOT NULL,
                    chapter_index INTEGER,
                    rolling_summary TEXT,
                    FOREIGN KEY(story_id) REFERENCES stories(story_id)
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS frames (
                    frame_id TEXT PRIMARY KEY,
                    chapter_id TEXT NOT NULL,
                    story_id TEXT NOT NULL,
                    frame_index INTEGER,
                    image_path TEXT,
                    image_hash TEXT,
                    pipeline_version TEXT,
                    status TEXT,
                    vision_json TEXT,
                    output_text TEXT,
                    reasoning_short TEXT,
                    needs_human_review INTEGER,
                    error_code TEXT,
                    evidence_packet TEXT,
                    composition_mode TEXT,
                    writer_confidence TEXT,
                    tts_text TEXT,
                    FOREIGN KEY(chapter_id) REFERENCES chapters(chapter_id)
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_docs (
                    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    story_id TEXT NOT NULL,
                    doc_type TEXT,
                    content_text TEXT,
                    metadata TEXT,
                    frame_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS vector_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    story_id TEXT NOT NULL,
                    doc_id INTEGER,
                    chunk_text TEXT,
                    embedding BLOB,
                    chunk_meta TEXT,
                    FOREIGN KEY(doc_id) REFERENCES memory_docs(doc_id)
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS characters (
                    character_id TEXT PRIMARY KEY,
                    story_id TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    aliases TEXT DEFAULT '[]',
                    gender_hint TEXT,
                    role TEXT,
                    appearance_summary TEXT,
                    speech_style TEXT,
                    relationship_notes TEXT,
                    status_notes TEXT,
                    confidence REAL DEFAULT 1.0,
                    revealed_at_chapter INTEGER DEFAULT 1,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(story_id) REFERENCES stories(story_id)
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS lore_docs (
                    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    story_id TEXT NOT NULL,
                    doc_type TEXT,
                    content TEXT,
                    tags TEXT DEFAULT '[]',
                    entities TEXT DEFAULT '[]',
                    priority INTEGER DEFAULT 0,
                    source TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(story_id) REFERENCES stories(story_id)
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS story_lessons (
                    lesson_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    story_id TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'writer',
                    trigger TEXT NOT NULL DEFAULT 'custom',
                    rule_text TEXT NOT NULL,
                    confidence REAL DEFAULT 0.8,
                    source TEXT DEFAULT 'system',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_used_at TIMESTAMP,
                    FOREIGN KEY(story_id) REFERENCES stories(story_id)
                )""")
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_story_lessons_story
                ON story_lessons(story_id, scope, confidence DESC)
                """)
            story_columns = {
                str(row["name"]) for row in conn.execute("PRAGMA table_info(stories)").fetchall()
            }
            if "updated_at" not in story_columns:
                conn.execute("ALTER TABLE stories ADD COLUMN updated_at TIMESTAMP")
                conn.execute(
                    "UPDATE stories SET updated_at = COALESCE(updated_at, created_at, ?)",
                    (self._utc_now(),),
                )
            frame_columns = {
                str(row["name"]) for row in conn.execute("PRAGMA table_info(frames)").fetchall()
            }
            new_frame_cols = {
                "evidence_packet": "TEXT",
                "composition_mode": "TEXT",
                "writer_confidence": "TEXT",
                "tts_text": "TEXT",
            }
            for col, col_type in new_frame_cols.items():
                if col not in frame_columns:
                    conn.execute(f"ALTER TABLE frames ADD COLUMN {col} {col_type}")
            character_columns = {
                str(row["name"]) for row in conn.execute("PRAGMA table_info(characters)").fetchall()
            }
            if "revealed_at_chapter" not in character_columns:
                conn.execute(
                    "ALTER TABLE characters ADD COLUMN revealed_at_chapter INTEGER DEFAULT 1"
                )

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _story_record_from_row(row: sqlite3.Row) -> StoryRecord:
        style_profile = json.loads(row["style_profile"] or "{}")
        created_at = str(row["created_at"] or "")
        updated_at = str(row["updated_at"] or row["created_at"] or "")
        return StoryRecord(
            story_id=row["story_id"],
            story_name=row["story_name"],
            style_profile=style_profile,
            created_at=created_at,
            updated_at=updated_at,
        )

    def list_stories(self) -> list[StoryRecord]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM stories ORDER BY datetime(updated_at) DESC, story_name ASC"
            ).fetchall()
            return [self._story_record_from_row(r) for r in rows]

    def count_project_bindings_for_story(self, story_id: str) -> int:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM project_bindings WHERE story_id = ?",
                (story_id,),
            ).fetchone()
            if row is None:
                return 0
            return int(row["c"])

    def get_story(self, story_id: str) -> StoryRecord | None:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM stories WHERE story_id = ?",
                (story_id,),
            ).fetchone()
            if row is None:
                return None
            return self._story_record_from_row(row)

    def upsert_story(self, story_name: str, style_profile: dict | None = None) -> StoryRecord:
        import uuid

        story_id = str(uuid.uuid4())
        profile_json = json.dumps(style_profile or {})
        now = self._utc_now()
        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT INTO stories (story_id, story_name, style_profile, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (story_id, story_name, profile_json, now, now),
            )
            row = conn.execute(
                "SELECT * FROM stories WHERE story_id = ?",
                (story_id,),
            ).fetchone()
        if row is None:
            return StoryRecord(
                story_id=story_id,
                story_name=story_name,
                style_profile=style_profile or {},
                created_at=now,
                updated_at=now,
            )
        return self._story_record_from_row(row)

    def bind_project(
        self,
        project_uid: str,
        project_name: str,
        story_id: str,
        project_path: str | None,
    ) -> ProjectStoryBinding:
        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO project_bindings (project_uid, project_name, story_id, project_path)
                VALUES (?, ?, ?, ?)
            """,
                (project_uid, project_name, story_id, project_path),
            )
        return ProjectStoryBinding(
            project_uid=project_uid,
            project_name=project_name,
            story_id=story_id,
            project_path=project_path,
        )

    # ---- story_lessons CRUD ----

    def list_lessons(
        self, story_id: str, *, scope: str | None = None, limit: int = 20
    ) -> list[StoryLesson]:
        with self._get_conn() as conn:
            if scope:
                rows = conn.execute(
                    "SELECT * FROM story_lessons WHERE story_id = ? AND scope = ? "
                    "ORDER BY confidence DESC, updated_at DESC LIMIT ?",
                    (story_id, scope, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM story_lessons WHERE story_id = ? "
                    "ORDER BY confidence DESC, updated_at DESC LIMIT ?",
                    (story_id, limit),
                ).fetchall()
            return [self._lesson_from_row(r) for r in rows]

    def add_lesson(
        self,
        story_id: str,
        *,
        scope: str = "writer",
        trigger: str = "custom",
        rule_text: str,
        confidence: float = 0.8,
        source: str = "system",
    ) -> StoryLesson:
        now = self._utc_now()
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                INSERT INTO story_lessons
                    (story_id, scope, trigger, rule_text, confidence, source, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (story_id, scope, trigger, rule_text.strip(), confidence, source, now, now),
            )
            return StoryLesson(
                lesson_id=cursor.lastrowid or 0,
                story_id=story_id,
                scope=scope,
                trigger=trigger,
                rule_text=rule_text.strip(),
                confidence=confidence,
                source=source,
                created_at=now,
                updated_at=now,
            )

    def touch_lesson(self, lesson_id: int) -> None:
        now = self._utc_now()
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE story_lessons SET last_used_at = ? WHERE lesson_id = ?",
                (now, lesson_id),
            )

    def delete_lesson(self, lesson_id: int) -> bool:
        with self._get_conn() as conn:
            deleted = conn.execute(
                "DELETE FROM story_lessons WHERE lesson_id = ?", (lesson_id,)
            ).rowcount
            return bool(deleted)

    def delete_lessons_for_story(self, story_id: str) -> int:
        with self._get_conn() as conn:
            return conn.execute(
                "DELETE FROM story_lessons WHERE story_id = ?", (story_id,)
            ).rowcount

    @staticmethod
    def _lesson_from_row(row: sqlite3.Row) -> StoryLesson:
        return StoryLesson(
            lesson_id=int(row["lesson_id"]),
            story_id=str(row["story_id"]),
            scope=str(row["scope"] or "writer"),
            trigger=str(row["trigger"] or "custom"),
            rule_text=str(row["rule_text"] or ""),
            confidence=float(row["confidence"] or 0.8),
            source=str(row["source"] or "system"),
            created_at=str(row["created_at"] or ""),
            updated_at=str(row["updated_at"] or ""),
            last_used_at=str(row["last_used_at"]) if row["last_used_at"] else None,
        )

    def delete_story(self, story_id: str) -> bool:
        with self._get_conn() as conn:
            binding_count = conn.execute(
                "SELECT COUNT(*) AS c FROM project_bindings WHERE story_id = ?",
                (story_id,),
            ).fetchone()
            if binding_count is not None and int(binding_count["c"]) > 0:
                return False

            conn.execute("DELETE FROM vector_chunks WHERE story_id = ?", (story_id,))
            conn.execute("DELETE FROM memory_docs WHERE story_id = ?", (story_id,))
            conn.execute("DELETE FROM frames WHERE story_id = ?", (story_id,))
            conn.execute("DELETE FROM chapters WHERE story_id = ?", (story_id,))
            conn.execute("DELETE FROM project_bindings WHERE story_id = ?", (story_id,))
            deleted = conn.execute(
                "DELETE FROM stories WHERE story_id = ?",
                (story_id,),
            ).rowcount
            return bool(deleted)

    def get_project_binding(self, project_uid: str) -> ProjectStoryBinding | None:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM project_bindings WHERE project_uid = ?", (project_uid,)
            ).fetchone()
            if not row:
                return None
            return ProjectStoryBinding(
                project_uid=row["project_uid"],
                project_name=row["project_name"],
                story_id=row["story_id"],
                project_path=row["project_path"],
            )

    def ensure_chapter(self, project_uid: str, story_id: str, chapter_index: int) -> str:
        chapter_id = f"{project_uid}_ch{chapter_index}"
        with self._get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO chapters (chapter_id, project_uid, story_id, chapter_index) VALUES (?, ?, ?, ?)",
                (chapter_id, project_uid, story_id, chapter_index),
            )
        return chapter_id

    def get_chapters(self, story_id: str) -> list[dict]:
        """Return all chapters for a story, ordered by chapter_index."""
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chapters WHERE story_id = ? ORDER BY chapter_index ASC",
                (story_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_chapter_rolling_summary(self, chapter_id: str) -> str:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT rolling_summary FROM chapters WHERE chapter_id = ?", (chapter_id,)
            ).fetchone()
            return row["rolling_summary"] if row and row["rolling_summary"] else ""

    def update_chapter_rolling_summary(self, chapter_id: str, summary: str):
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE chapters SET rolling_summary = ? WHERE chapter_id = ?",
                (summary, chapter_id),
            )

    def get_frame(self, frame_id: str) -> dict | None:
        with self._get_conn() as conn:
            row = conn.execute("SELECT * FROM frames WHERE frame_id = ?", (frame_id,)).fetchone()
            return dict(row) if row else None

    def upsert_frame(self, **kwargs):
        cols = [
            "frame_id",
            "chapter_id",
            "story_id",
            "frame_index",
            "image_path",
            "image_hash",
            "pipeline_version",
            "status",
            "vision_json",
            "output_text",
            "reasoning_short",
            "needs_human_review",
            "error_code",
        ]
        vals = [kwargs.get(c) for c in cols]
        if isinstance(vals[8], (dict, list)):
            vals[8] = json.dumps(vals[8])
        vals[11] = 1 if vals[11] else 0
        qs = ",".join(["?"] * len(cols))
        with self._get_conn() as conn:
            conn.execute(
                f"INSERT OR REPLACE INTO frames ({','.join(cols)}) VALUES ({qs})", tuple(vals)
            )

    def find_frame_by_idempotency(
        self, frame_id: str, image_hash: str, pipeline_version: str
    ) -> dict | None:
        with self._get_conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM frames
                WHERE frame_id = ? AND image_hash = ? AND pipeline_version = ? AND status = 'completed'
            """,
                (frame_id, image_hash, pipeline_version),
            ).fetchone()
            return dict(row) if row else None

    def add_memory_doc(
        self,
        story_id: str,
        doc_type: str,
        content_text: str,
        metadata: dict | None = None,
        frame_id: str | None = None,
    ) -> int:
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                INSERT INTO memory_docs (story_id, doc_type, content_text, metadata, frame_id)
                VALUES (?, ?, ?, ?, ?)
            """,
                (story_id, doc_type, content_text, json.dumps(metadata or {}), frame_id),
            )
            return cursor.lastrowid

    def delete_memory_docs_by_frame(self, story_id: str, frame_id: str, doc_type: str):
        with self._get_conn() as conn:
            cursor = conn.execute(
                "DELETE FROM memory_docs WHERE story_id = ? AND frame_id = ? AND doc_type = ?",
                (story_id, frame_id, doc_type),
            )
            return cursor.rowcount

    def list_memory_docs(
        self, story_id: str, doc_type: str | None = None, limit: int = 20
    ) -> list[dict]:
        with self._get_conn() as conn:
            query = "SELECT * FROM memory_docs WHERE story_id = ?"
            params = [story_id]
            if doc_type:
                query += " AND doc_type = ?"
                params.append(doc_type)
            query += " ORDER BY datetime(created_at) DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(query, tuple(params)).fetchall()
            return [dict(r) for r in rows]

    def update_memory_doc(
        self, story_id: str, doc_id: int, content_text: str, metadata: dict | None = None
    ) -> bool:
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                UPDATE memory_docs
                SET content_text = ?, metadata = ?
                WHERE story_id = ? AND doc_id = ?
                """,
                (content_text, json.dumps(metadata or {}), story_id, doc_id),
            )
            conn.execute(
                "DELETE FROM vector_chunks WHERE story_id = ? AND doc_id = ?", (story_id, doc_id)
            )
            return cursor.rowcount > 0

    def delete_memory_doc(self, story_id: str, doc_id: int) -> bool:
        with self._get_conn() as conn:
            conn.execute(
                "DELETE FROM vector_chunks WHERE story_id = ? AND doc_id = ?", (story_id, doc_id)
            )
            cursor = conn.execute(
                "DELETE FROM memory_docs WHERE story_id = ? AND doc_id = ?",
                (story_id, doc_id),
            )
            return cursor.rowcount > 0

    def delete_memory_docs_by_type(self, story_id: str, doc_type: str) -> int:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT doc_id FROM memory_docs WHERE story_id = ? AND doc_type = ?",
                (story_id, doc_type),
            ).fetchall()
            doc_ids = [int(row["doc_id"]) for row in rows]
            for doc_id in doc_ids:
                conn.execute(
                    "DELETE FROM vector_chunks WHERE story_id = ? AND doc_id = ?",
                    (story_id, doc_id),
                )
            cursor = conn.execute(
                "DELETE FROM memory_docs WHERE story_id = ? AND doc_type = ?",
                (story_id, doc_type),
            )
            return cursor.rowcount

    def upsert_vector_chunk(self, **kwargs):
        import uuid

        chunk_id = str(uuid.uuid4())
        embedding_blob = None
        if "embedding" in kwargs:
            embedding_blob = array.array("f", kwargs["embedding"]).tobytes()
        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT INTO vector_chunks (chunk_id, story_id, doc_id, chunk_text, embedding, chunk_meta)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (
                    chunk_id,
                    kwargs["story_id"],
                    kwargs["doc_id"],
                    kwargs["chunk_text"],
                    embedding_blob,
                    json.dumps(kwargs.get("chunk_meta", {})),
                ),
            )
        return chunk_id

    def query_fts(
        self, story_id: str, query_text: str, top_k: int, allowed_doc_types: Any = None
    ) -> list[StoryMemoryHit]:
        tokens = _memory_query_tokens(query_text)
        with self._get_conn() as conn:
            if tokens:
                conds = ["content_text LIKE ?" for _ in tokens]
                params: list[Any] = [story_id]
                for t in tokens:
                    params.append(f"%{t}%")
                type_filter = ""
                if allowed_doc_types:
                    placeholders = ",".join(["?"] * len(allowed_doc_types))
                    type_filter = f" AND doc_type IN ({placeholders})"
                    params.extend(list(allowed_doc_types))
                params.append(top_k * 4)
                rows = conn.execute(
                    f"""
                    SELECT * FROM memory_docs
                    WHERE story_id = ? AND ({' OR '.join(conds)}){type_filter}
                    LIMIT ?
                    """,
                    tuple(params),
                ).fetchall()
            else:
                q = (query_text or "").strip()
                if not q:
                    return []
                params2: list[Any] = [story_id, f"%{q}%"]
                type_filter = ""
                if allowed_doc_types:
                    placeholders = ",".join(["?"] * len(allowed_doc_types))
                    type_filter = f" AND doc_type IN ({placeholders})"
                    params2.extend(list(allowed_doc_types))
                params2.append(top_k * 4)
                rows = conn.execute(
                    f"""
                    SELECT * FROM memory_docs
                    WHERE story_id = ? AND content_text LIKE ?{type_filter}
                    LIMIT ?
                    """,
                    tuple(params2),
                ).fetchall()

        def _overlap_score(content: str, toks: list[str]) -> float:
            if not toks:
                return 1.0
            c = content.lower()
            matched = sum(1 for t in toks if t.lower() in c)
            return matched / max(1, len(toks))

        scored: list[tuple[float, sqlite3.Row]] = []
        for r in rows:
            fts = _overlap_score(r["content_text"] or "", tokens) if tokens else 1.0
            scored.append((fts, r))
        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[StoryMemoryHit] = []
        for fts, r in scored[:top_k]:
            out.append(
                StoryMemoryHit(
                    doc_id=r["doc_id"],
                    story_id=r["story_id"],
                    doc_type=r["doc_type"] or "",
                    content_text=r["content_text"] or "",
                    metadata=json.loads(r["metadata"] or "{}"),
                    fts_score=float(fts),
                    vector_score=None,
                )
            )
        return out

    def query_vector_chunks(
        self, story_id: str, embedding_query: list[float], top_k: int, allowed_doc_types: Any = None
    ) -> list[StoryMemoryHit]:
        if not embedding_query:
            return []
        qdim = len(embedding_query)
        type_filter = ""
        params: list[Any] = [story_id]
        if allowed_doc_types:
            placeholders = ",".join(["?"] * len(allowed_doc_types))
            type_filter = f" AND md.doc_type IN ({placeholders})"
            params.extend(list(allowed_doc_types))
        with self._get_conn() as conn:
            rows = conn.execute(
                f"""
                SELECT vc.doc_id, vc.embedding, md.story_id, md.doc_type, md.content_text, md.metadata
                FROM vector_chunks vc
                INNER JOIN memory_docs md ON md.doc_id = vc.doc_id
                WHERE vc.story_id = ? AND vc.embedding IS NOT NULL{type_filter}
                """,
                tuple(params),
            ).fetchall()

        scored: list[tuple[float, sqlite3.Row]] = []
        for r in rows:
            vec = _embedding_blob_to_vector(r["embedding"])
            if len(vec) != qdim:
                continue
            sim = _cosine_similarity(embedding_query, vec)
            scored.append((sim, r))

        scored.sort(key=lambda x: x[0], reverse=True)
        best_by_doc: dict[int, tuple[float, sqlite3.Row]] = {}
        for sim, r in scored:
            did = int(r["doc_id"])
            if did not in best_by_doc or sim > best_by_doc[did][0]:
                best_by_doc[did] = (sim, r)

        uniq = sorted(best_by_doc.values(), key=lambda x: x[0], reverse=True)[: max(1, top_k)]
        out: list[StoryMemoryHit] = []
        for sim, r in uniq:
            sim01 = max(0.0, min(1.0, (float(sim) + 1.0) / 2.0))
            out.append(
                StoryMemoryHit(
                    doc_id=int(r["doc_id"]),
                    story_id=r["story_id"],
                    doc_type=r["doc_type"] or "",
                    content_text=r["content_text"] or "",
                    metadata=json.loads(r["metadata"] or "{}"),
                    fts_score=None,
                    vector_score=float(sim01),
                )
            )
        return out

    def get_recent_docs(
        self, story_id: str, top_k: int, allowed_doc_types: tuple[str, ...] | None = None
    ) -> list[StoryMemoryHit]:
        """Get most recent documents without query, sorted by created_at DESC."""
        type_filter = ""
        params: list[Any] = [story_id]
        if allowed_doc_types:
            placeholders = ",".join(["?"] * len(allowed_doc_types))
            type_filter = f" AND doc_type IN ({placeholders})"
            params.extend(list(allowed_doc_types))
        params.append(top_k)

        with self._get_conn() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM memory_docs
                WHERE story_id = ?{type_filter}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()

        out: list[StoryMemoryHit] = []
        for r in rows:
            out.append(
                StoryMemoryHit(
                    doc_id=r["doc_id"],
                    story_id=r["story_id"],
                    doc_type=r["doc_type"] or "",
                    content_text=r["content_text"] or "",
                    metadata=json.loads(r["metadata"] or "{}"),
                    fts_score=1.0,  # No query, all docs equally relevant
                    vector_score=None,
                )
            )
        return out

    # ------------------------------------------------------------------
    # Task 3.1 — Character CRUD
    # ------------------------------------------------------------------

    def get_characters(self, story_id: str) -> list[CharacterRecord]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM characters WHERE story_id = ? ORDER BY canonical_name",
                (story_id,),
            ).fetchall()
            result = []
            for row in rows:
                result.append(
                    CharacterRecord(
                        character_id=row["character_id"],
                        story_id=row["story_id"],
                        canonical_name=row["canonical_name"],
                        aliases=json.loads(row["aliases"] or "[]"),
                        gender_hint=row["gender_hint"] or "unknown",
                        role=row["role"] or "",
                        appearance_summary=row["appearance_summary"] or "",
                        speech_style=row["speech_style"] or "",
                        relationship_notes=row["relationship_notes"] or "",
                        status_notes=row["status_notes"] or "",
                        confidence=float(row["confidence"] or 1.0),
                        revealed_at_chapter=int(row["revealed_at_chapter"] or 1),
                        updated_at=row["updated_at"] or "",
                    )
                )
            return result

    def upsert_character(
        self,
        story_id: str,
        canonical_name: str,
        character_id: str | None = None,
        aliases: list[str] | None = None,
        gender_hint: str = "unknown",
        role: str = "",
        appearance_summary: str = "",
        speech_style: str = "",
        relationship_notes: str = "",
        status_notes: str = "",
        confidence: float = 1.0,
        revealed_at_chapter: int = 1,
    ) -> CharacterRecord:
        import uuid

        cid = character_id or str(uuid.uuid4())
        now = self._utc_now()
        with self._get_conn() as conn:
            conn.execute(
                """INSERT INTO characters
                   (character_id, story_id, canonical_name, aliases, gender_hint, role,
                    appearance_summary, speech_style, relationship_notes, status_notes,
                    confidence, revealed_at_chapter, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(character_id) DO UPDATE SET
                     canonical_name=excluded.canonical_name,
                     aliases=excluded.aliases,
                     gender_hint=excluded.gender_hint,
                     role=excluded.role,
                     appearance_summary=excluded.appearance_summary,
                     speech_style=excluded.speech_style,
                     relationship_notes=excluded.relationship_notes,
                     status_notes=excluded.status_notes,
                     confidence=excluded.confidence,
                     revealed_at_chapter=excluded.revealed_at_chapter,
                     updated_at=excluded.updated_at
                """,
                (
                    cid,
                    story_id,
                    canonical_name,
                    json.dumps(aliases or []),
                    gender_hint,
                    role,
                    appearance_summary,
                    speech_style,
                    relationship_notes,
                    status_notes,
                    confidence,
                    int(revealed_at_chapter or 1),
                    now,
                ),
            )
        return CharacterRecord(
            character_id=cid,
            story_id=story_id,
            canonical_name=canonical_name,
            aliases=aliases or [],
            gender_hint=gender_hint,
            role=role,
            appearance_summary=appearance_summary,
            speech_style=speech_style,
            relationship_notes=relationship_notes,
            status_notes=status_notes,
            confidence=confidence,
            revealed_at_chapter=int(revealed_at_chapter or 1),
            updated_at=now,
        )

    def delete_character(self, character_id: str, story_id: str | None = None) -> bool:
        with self._get_conn() as conn:
            if story_id is None:
                cur = conn.execute("DELETE FROM characters WHERE character_id = ?", (character_id,))
            else:
                cur = conn.execute(
                    "DELETE FROM characters WHERE character_id = ? AND story_id = ?",
                    (character_id, story_id),
                )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Task 3.2 — LoreDoc CRUD
    # ------------------------------------------------------------------

    def get_lore_docs(self, story_id: str) -> list[LoreDoc]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM lore_docs WHERE story_id = ? ORDER BY priority DESC",
                (story_id,),
            ).fetchall()
            result = []
            for row in rows:
                result.append(
                    LoreDoc(
                        doc_id=row["doc_id"],
                        story_id=row["story_id"],
                        doc_type=row["doc_type"] or "",
                        content=row["content"] or "",
                        tags=json.loads(row["tags"] or "[]"),
                        entities=json.loads(row["entities"] or "[]"),
                        priority=row["priority"] or 0,
                        source=row["source"] or "",
                        updated_at=row["updated_at"] or "",
                    )
                )
            return result

    def add_lore_doc(
        self,
        story_id: str,
        doc_type: str,
        content: str,
        tags: list[str] | None = None,
        entities: list[str] | None = None,
        priority: int = 0,
        source: str = "",
    ) -> LoreDoc:
        now = self._utc_now()
        with self._get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO lore_docs
                   (story_id, doc_type, content, tags, entities, priority, source, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    story_id,
                    doc_type,
                    content,
                    json.dumps(tags or []),
                    json.dumps(entities or []),
                    priority,
                    source,
                    now,
                ),
            )
            doc_id = cur.lastrowid
        return LoreDoc(
            doc_id=doc_id,
            story_id=story_id,
            doc_type=doc_type,
            content=content,
            tags=tags or [],
            entities=entities or [],
            priority=priority,
            source=source,
            updated_at=now,
        )

    def delete_lore_doc(self, doc_id: int, story_id: str | None = None) -> bool:
        with self._get_conn() as conn:
            if story_id is None:
                cur = conn.execute("DELETE FROM lore_docs WHERE doc_id = ?", (doc_id,))
            else:
                cur = conn.execute(
                    "DELETE FROM lore_docs WHERE doc_id = ? AND story_id = ?",
                    (doc_id, story_id),
                )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Task 3.3 — Story profile structured read/write
    # ------------------------------------------------------------------

    def get_story_profile(self, story_id: str) -> StoryProfile:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT story_name, style_profile FROM stories WHERE story_id = ?",
                (story_id,),
            ).fetchone()
        if row is None:
            return StoryProfile(story_id=story_id, story_name="")
        profile_data = json.loads(row["style_profile"] or "{}") if row["style_profile"] else {}
        return StoryProfile(
            story_id=story_id,
            story_name=row["story_name"],
            summary=profile_data.get("summary", ""),
            tone=profile_data.get("tone", "neutral"),
            style_guide=profile_data.get("style_guide", ""),
            forbidden_patterns=profile_data.get("forbidden_patterns", []),
            narration_notes=profile_data.get("narration_notes", ""),
            tts_notes=profile_data.get("tts_notes", ""),
            world_rules=profile_data.get("world_rules", ""),
            writing_language=profile_data.get("writing_language", "vi"),
            profile_version=profile_data.get("profile_version", "1.0"),
        )

    def update_story_profile(self, story_id: str, fields: dict) -> StoryProfile:
        profile = self.get_story_profile(story_id)
        for key, value in fields.items():
            if hasattr(profile, key):
                setattr(profile, key, value)
        profile_dict = {
            "summary": profile.summary,
            "tone": profile.tone,
            "style_guide": profile.style_guide,
            "forbidden_patterns": profile.forbidden_patterns,
            "narration_notes": profile.narration_notes,
            "tts_notes": profile.tts_notes,
            "world_rules": profile.world_rules,
            "writing_language": profile.writing_language,
            "profile_version": profile.profile_version,
        }
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE stories SET style_profile = ?, updated_at = ? WHERE story_id = ?",
                (json.dumps(profile_dict), self._utc_now(), story_id),
            )
        return profile
