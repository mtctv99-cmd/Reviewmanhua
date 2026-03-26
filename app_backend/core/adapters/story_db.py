from __future__ import annotations
import sqlite3
import json
import os
from datetime import datetime, timezone
from typing import Any
from app_backend.core.domain.story_context_models import (
    StoryRecord, ProjectStoryBinding, StoryMemoryHit
)

class StoryContextSQLiteAdapter:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    def _get_conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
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
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_bindings (
                    project_uid TEXT PRIMARY KEY,
                    project_name TEXT NOT NULL,
                    story_id TEXT NOT NULL,
                    legacy_project_path TEXT,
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
            story_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(stories)").fetchall()
            }
            if "updated_at" not in story_columns:
                conn.execute(
                    "ALTER TABLE stories ADD COLUMN updated_at TIMESTAMP"
                )
                conn.execute(
                    "UPDATE stories SET updated_at = COALESCE(updated_at, created_at, ?)",
                    (self._utc_now(),),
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
            rows = conn.execute("SELECT * FROM stories").fetchall()
            return [self._story_record_from_row(r) for r in rows]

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

    def bind_project(self, project_uid: str, project_name: str, story_id: str, legacy_project_path: str | None) -> ProjectStoryBinding:
        with self._get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO project_bindings (project_uid, project_name, story_id, legacy_project_path)
                VALUES (?, ?, ?, ?)
            """, (project_uid, project_name, story_id, legacy_project_path))
        return ProjectStoryBinding(project_uid=project_uid, project_name=project_name, story_id=story_id, legacy_project_path=legacy_project_path)

    def get_project_binding(self, project_uid: str) -> ProjectStoryBinding | None:
        with self._get_conn() as conn:
            row = conn.execute("SELECT * FROM project_bindings WHERE project_uid = ?", (project_uid,)).fetchone()
            if not row: return None
            return ProjectStoryBinding(project_uid=row['project_uid'], project_name=row['project_name'], 
                                    story_id=row['story_id'], legacy_project_path=row['legacy_project_path'])

    def ensure_chapter(self, project_uid: str, story_id: str, chapter_index: int) -> str:
        chapter_id = f"{project_uid}_ch{chapter_index}"
        with self._get_conn() as conn:
            conn.execute("INSERT OR IGNORE INTO chapters (chapter_id, project_uid, story_id, chapter_index) VALUES (?, ?, ?, ?)",
                         (chapter_id, project_uid, story_id, chapter_index))
        return chapter_id

    def get_chapter_rolling_summary(self, chapter_id: str) -> str:
        with self._get_conn() as conn:
            row = conn.execute("SELECT rolling_summary FROM chapters WHERE chapter_id = ?", (chapter_id,)).fetchone()
            return row['rolling_summary'] if row and row['rolling_summary'] else ""

    def update_chapter_rolling_summary(self, chapter_id: str, summary: str):
        with self._get_conn() as conn:
            conn.execute("UPDATE chapters SET rolling_summary = ? WHERE chapter_id = ?", (summary, chapter_id))

    def get_frame(self, frame_id: str) -> dict | None:
        with self._get_conn() as conn:
            row = conn.execute("SELECT * FROM frames WHERE frame_id = ?", (frame_id,)).fetchone()
            return dict(row) if row else None

    def upsert_frame(self, **kwargs):
        cols = ["frame_id", "chapter_id", "story_id", "frame_index", "image_path", "image_hash", 
                "pipeline_version", "status", "vision_json", "output_text", "reasoning_short", 
                "needs_human_review", "error_code"]
        vals = [kwargs.get(c) for c in cols]
        if isinstance(vals[8], (dict, list)): vals[8] = json.dumps(vals[8])
        vals[11] = 1 if vals[11] else 0
        qs = ",".join(["?"] * len(cols))
        with self._get_conn() as conn:
            conn.execute(f"INSERT OR REPLACE INTO frames ({','.join(cols)}) VALUES ({qs})", tuple(vals))

    def find_frame_by_idempotency(self, frame_id: str, image_hash: str, pipeline_version: str) -> dict | None:
        with self._get_conn() as conn:
            row = conn.execute("""
                SELECT * FROM frames 
                WHERE frame_id = ? AND image_hash = ? AND pipeline_version = ? AND status = 'completed'
            """, (frame_id, image_hash, pipeline_version)).fetchone()
            return dict(row) if row else None

    def add_memory_doc(self, story_id: str, doc_type: str, content_text: str, metadata: dict | None = None, frame_id: str | None = None) -> int:
        with self._get_conn() as conn:
            cursor = conn.execute("""
                INSERT INTO memory_docs (story_id, doc_type, content_text, metadata, frame_id)
                VALUES (?, ?, ?, ?, ?)
            """, (story_id, doc_type, content_text, json.dumps(metadata or {}), frame_id))
            return cursor.lastrowid

    def delete_memory_docs_by_frame(self, story_id: str, frame_id: str, doc_type: str):
        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM memory_docs WHERE story_id = ? AND frame_id = ? AND doc_type = ?", 
                                 (story_id, frame_id, doc_type))
            return cursor.rowcount

    def upsert_vector_chunk(self, **kwargs):
        import uuid
        chunk_id = str(uuid.uuid4())
        embedding_blob = None
        if "embedding" in kwargs:
            import array
            embedding_blob = array.array('f', kwargs['embedding']).tobytes()
        with self._get_conn() as conn:
            conn.execute("""
                INSERT INTO vector_chunks (chunk_id, story_id, doc_id, chunk_text, embedding, chunk_meta)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (chunk_id, kwargs['story_id'], kwargs['doc_id'], kwargs['chunk_text'], embedding_blob, json.dumps(kwargs.get('chunk_meta', {}))))
        return chunk_id

    def query_fts(self, story_id: str, query_text: str, top_k: int, allowed_doc_types: Any = None) -> list[StoryMemoryHit]:
        # Basic LIKE search because SQLite FTS5 needs extra setup. For now, this suffices.
        with self._get_conn() as conn:
            rows = conn.execute("""
                SELECT * FROM memory_docs 
                WHERE story_id = ? AND content_text LIKE ?
                LIMIT ?
            """, (story_id, f"%{query_text}%", top_k)).fetchall()
            return [StoryMemoryHit(doc_id=r['doc_id'], content_text=r['content_text'], doc_type=r['doc_type'], 
                                   fts_score=1.0, vector_score=None, metadata=json.loads(r['metadata'] or '{}')) for r in rows]

    def query_vector_chunks(self, story_id: str, embedding_query: list[float], top_k: int, allowed_doc_types: Any = None) -> list[StoryMemoryHit]:
        # Mock vector search for now as we don't have a vector extension in standard sqlite3
        return []
