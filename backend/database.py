"""SQLite-based chat persistence — replaces Supabase for chat threads/messages."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from models import ChatTurn, Citation, ThreadSummary
import supabase_store

DB_PATH = Path(__file__).parent / "chat.db"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    """Create tables if they don't exist."""
    conn = _connect()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS chat_threads (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT 'New consultation',
            language TEXT NOT NULL DEFAULT 'en',
            matter_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_threads_session
            ON chat_threads(session_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS chat_messages (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            citations TEXT NOT NULL DEFAULT '[]',
            grounding TEXT NOT NULL DEFAULT 'none',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_thread
            ON chat_messages(thread_id, created_at ASC);

        CREATE TABLE IF NOT EXISTS uploaded_documents (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            thread_id TEXT,
            filename TEXT NOT NULL,
            stored_path TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            analysis TEXT,
            cleaned_text TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_uploads_session
            ON uploaded_documents(session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_uploads_thread
            ON uploaded_documents(thread_id, created_at ASC);
        """
    )
    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Thread operations ──────────────────────────────────────────────


def get_or_create_thread(
    session_id: str,
    thread_id: Optional[str] = None,
    matter_id: Optional[str] = None,
    language: str = "en",
) -> str:
    """Return an existing thread_id if valid, or create a new one."""
    if supabase_store.is_supabase_user(session_id):
        return supabase_store.get_or_create_thread(session_id, thread_id, matter_id, language)

    conn = _connect()

    if thread_id:
        row = conn.execute(
            "SELECT id FROM chat_threads WHERE id = ? AND session_id = ?",
            (thread_id, session_id),
        ).fetchone()
        if row:
            conn.close()
            return str(row["id"])

    new_id = str(uuid.uuid4())
    now = _now()
    conn.execute(
        """INSERT INTO chat_threads (id, session_id, title, language, matter_id, created_at, updated_at)
           VALUES (?, ?, 'New consultation', ?, ?, ?, ?)""",
        (new_id, session_id, language, matter_id, now, now),
    )
    conn.commit()
    conn.close()
    return new_id


def list_threads(session_id: str) -> list[ThreadSummary]:
    if supabase_store.is_supabase_user(session_id):
        return supabase_store.list_threads(session_id)
    conn = _connect()
    rows = conn.execute(
        """SELECT id, title, language, matter_id, updated_at
           FROM chat_threads WHERE session_id = ?
           ORDER BY updated_at DESC LIMIT 60""",
        (session_id,),
    ).fetchall()
    conn.close()
    return [
        ThreadSummary(
            id=r["id"],
            title=r["title"],
            language=r["language"],
            matterId=r["matter_id"],
            updatedAt=r["updated_at"],
        )
        for r in rows
    ]


def get_thread(
    session_id: str, thread_id: str
) -> Optional[dict]:
    if supabase_store.is_supabase_user(session_id):
        return supabase_store.get_thread(session_id, thread_id)
    conn = _connect()
    thread_row = conn.execute(
        """SELECT id, title, language, matter_id, updated_at
           FROM chat_threads WHERE id = ? AND session_id = ?""",
        (thread_id, session_id),
    ).fetchone()
    if not thread_row:
        conn.close()
        return None

    msg_rows = conn.execute(
        """SELECT id, role, content, citations, grounding, created_at
           FROM chat_messages WHERE thread_id = ?
           ORDER BY created_at ASC""",
        (thread_id,),
    ).fetchall()
    conn.close()

    return {
        "thread": ThreadSummary(
            id=thread_row["id"],
            title=thread_row["title"],
            language=thread_row["language"],
            matterId=thread_row["matter_id"],
            updatedAt=thread_row["updated_at"],
        ),
        "turns": [
            ChatTurn(
                id=m["id"],
                role=m["role"],
                content=m["content"],
                citations=json.loads(m["citations"]),
                grounding=m["grounding"],
                createdAt=m["created_at"],
            )
            for m in msg_rows
        ],
    }


def delete_thread(session_id: str, thread_id: str) -> bool:
    if supabase_store.is_supabase_user(session_id):
        return supabase_store.delete_thread(session_id, thread_id)
    conn = _connect()
    cursor = conn.execute(
        "DELETE FROM chat_threads WHERE id = ? AND session_id = ?",
        (thread_id, session_id),
    )
    conn.commit()
    deleted = cursor.rowcount > 0
    conn.close()
    return deleted


# ── Message operations ─────────────────────────────────────────────


def add_message(
    thread_id: str,
    role: str,
    content: str,
    citations: list[dict] | None = None,
    grounding: str = "none",
) -> str:
    if supabase_store.is_configured() and supabase_store.get_thread_title(thread_id) is not None:
        return supabase_store.add_message(thread_id, role, content, citations, grounding)
    msg_id = str(uuid.uuid4())
    conn = _connect()
    conn.execute(
        """INSERT INTO chat_messages (id, thread_id, role, content, citations, grounding, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (msg_id, thread_id, role, content, json.dumps(citations or []), grounding, _now()),
    )
    conn.commit()
    conn.close()
    return msg_id


def get_history(thread_id: str, limit: int = 24) -> list[dict]:
    if supabase_store.is_configured():
        sb_hist = supabase_store.get_history(thread_id, limit)
        if sb_hist:
            return sb_hist
    conn = _connect()
    rows = conn.execute(
        """SELECT role, content FROM chat_messages
           WHERE thread_id = ? ORDER BY created_at ASC LIMIT ?""",
        (thread_id, limit),
    ).fetchall()
    conn.close()
    return [{"role": r["role"], "content": r["content"]} for r in rows]


def update_thread_title(thread_id: str, title: str, language: str = "en") -> None:
    if supabase_store.is_configured() and supabase_store.get_thread_title(thread_id) is not None:
        supabase_store.update_thread_title(thread_id, title, language)
        return
    conn = _connect()
    conn.execute(
        "UPDATE chat_threads SET title = ?, language = ?, updated_at = ? WHERE id = ?",
        (title, language, _now(), thread_id),
    )
    conn.commit()
    conn.close()


def get_thread_title(thread_id: str) -> Optional[str]:
    if supabase_store.is_configured():
        sb_title = supabase_store.get_thread_title(thread_id)
        if sb_title is not None:
            return sb_title
    conn = _connect()
    row = conn.execute("SELECT title FROM chat_threads WHERE id = ?", (thread_id,)).fetchone()
    conn.close()
    return row["title"] if row else None


# ── Document operations ────────────────────────────────────────────


def save_uploaded_document(
    session_id: str,
    filename: str,
    stored_path: str,
    mime_type: str,
    file_size: int,
    thread_id: Optional[str] = None,
    analysis: Optional[dict] = None,
    cleaned_text: Optional[str] = None,
) -> str:
    if supabase_store.is_supabase_user(session_id):
        return supabase_store.save_uploaded_document(
            session_id, filename, stored_path, mime_type, file_size, thread_id, analysis, cleaned_text
        )
    doc_id = str(uuid.uuid4())
    conn = _connect()
    conn.execute(
        """INSERT INTO uploaded_documents
           (id, session_id, thread_id, filename, stored_path, mime_type, file_size,
            analysis, cleaned_text, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            doc_id, session_id, thread_id, filename, stored_path, mime_type,
            file_size, json.dumps(analysis) if analysis else None,
            cleaned_text, _now(),
        ),
    )
    conn.commit()
    conn.close()
    return doc_id


def update_document_analysis(
    doc_id: str,
    analysis: dict,
    cleaned_text: Optional[str] = None,
) -> None:
    if supabase_store.is_configured() and supabase_store.get_document(doc_id) is not None:
        supabase_store.update_document_analysis(doc_id, analysis, cleaned_text)
        return
    conn = _connect()
    conn.execute(
        "UPDATE uploaded_documents SET analysis = ?, cleaned_text = ? WHERE id = ?",
        (json.dumps(analysis), cleaned_text, doc_id),
    )
    conn.commit()
    conn.close()


def get_document(doc_id: str) -> Optional[dict]:
    if supabase_store.is_configured():
        sb_doc = supabase_store.get_document(doc_id)
        if sb_doc is not None:
            return sb_doc
    conn = _connect()
    row = conn.execute(
        "SELECT * FROM uploaded_documents WHERE id = ?", (doc_id,)
    ).fetchone()
    conn.close()
    if not row:
        return None
    return {
        "id": row["id"],
        "sessionId": row["session_id"],
        "threadId": row["thread_id"],
        "filename": row["filename"],
        "storedPath": row["stored_path"],
        "mimeType": row["mime_type"],
        "fileSize": row["file_size"],
        "analysis": json.loads(row["analysis"]) if row["analysis"] else None,
        "cleanedText": row["cleaned_text"],
        "createdAt": row["created_at"],
    }


def get_thread_documents(thread_id: str) -> list[dict]:
    if supabase_store.is_configured():
        sb_docs = supabase_store.get_thread_documents(thread_id)
        if sb_docs:
            return sb_docs
    conn = _connect()
    rows = conn.execute(
        """SELECT id, filename, mime_type, analysis, cleaned_text, created_at
           FROM uploaded_documents WHERE thread_id = ?
           ORDER BY created_at ASC""",
        (thread_id,),
    ).fetchall()
    conn.close()
    return [
        {
            "id": r["id"],
            "filename": r["filename"],
            "mimeType": r["mime_type"],
            "analysis": json.loads(r["analysis"]) if r["analysis"] else None,
            "cleanedText": r["cleaned_text"],
            "createdAt": r["created_at"],
        }
        for r in rows
    ]


def list_session_documents(session_id: str, limit: int = 50) -> list[dict]:
    if supabase_store.is_supabase_user(session_id):
        return supabase_store.list_session_documents(session_id, limit)
    conn = _connect()
    rows = conn.execute(
        """SELECT id, thread_id, filename, mime_type, file_size, analysis,
                  cleaned_text, created_at
           FROM uploaded_documents WHERE session_id = ?
           ORDER BY created_at DESC LIMIT ?""",
        (session_id, limit),
    ).fetchall()
    conn.close()
    return [
        {
            "id": r["id"],
            "threadId": r["thread_id"],
            "filename": r["filename"],
            "mimeType": r["mime_type"],
            "fileSize": r["file_size"],
            "analysis": json.loads(r["analysis"]) if r["analysis"] else None,
            "cleanedText": r["cleaned_text"],
            "createdAt": r["created_at"],
        }
        for r in rows
    ]


# ── Local SQLite -> Supabase Postgres migration helpers ────────────


def count_local_threads() -> int:
    if not DB_PATH.exists():
        return 0
    conn = _connect()
    row = conn.execute("SELECT COUNT(*) FROM chat_threads").fetchone()
    conn.close()
    return int(row[0]) if row else 0


def migrate_local_sqlite_to_supabase(user_id: str) -> dict[str, int]:
    """Copy existing local chat.db threads and messages into Supabase for user_id (idempotent)."""
    if not supabase_store.is_supabase_user(user_id):
        raise ValueError("Verified Supabase user required for migration.")
    if not DB_PATH.exists():
        return {"migratedThreads": 0, "migratedMessages": 0}

    import httpx

    base = supabase_store._base_url()
    headers = supabase_store._headers({"Prefer": "return=minimal"})
    existing_resp = httpx.get(
        f"{base}/rest/v1/chat_threads",
        params={"select": "id"},
        headers=supabase_store._headers(),
        timeout=10.0,
    )
    existing_ids = {row["id"] for row in existing_resp.json()} if existing_resp.status_code == 200 else set()

    conn = _connect()
    threads = conn.execute(
        "SELECT id, title, language, created_at, updated_at FROM chat_threads ORDER BY created_at ASC"
    ).fetchall()

    migrated_threads = 0
    migrated_messages = 0
    for t in threads:
        tid = t["id"]
        if tid in existing_ids:
            continue
        r = httpx.post(
            f"{base}/rest/v1/chat_threads",
            headers=headers,
            json={
                "id": tid,
                "user_id": user_id,
                "title": t["title"] or "Previous consultation",
                "language": t["language"] or "en",
                "created_at": t["created_at"],
                "updated_at": t["updated_at"],
            },
            timeout=10.0,
        )
        if r.status_code not in (200, 201):
            continue
        migrated_threads += 1

        msgs = conn.execute(
            "SELECT id, role, content, citations, grounding, created_at FROM chat_messages WHERE thread_id = ? ORDER BY created_at ASC",
            (tid,),
        ).fetchall()
        for m in msgs:
            try:
                cites = json.loads(m["citations"]) if m["citations"] else []
            except Exception:
                cites = []
            mr = httpx.post(
                f"{base}/rest/v1/chat_messages",
                headers=headers,
                json={
                    "id": m["id"],
                    "thread_id": tid,
                    "role": m["role"],
                    "content": m["content"],
                    "citations": cites,
                    "grounding": m["grounding"] or "none",
                    "created_at": m["created_at"],
                },
                timeout=10.0,
            )
            if mr.status_code in (200, 201):
                migrated_messages += 1

    conn.close()
    return {"migratedThreads": migrated_threads, "migratedMessages": migrated_messages}

