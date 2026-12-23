"""Supabase Auth verification and PostgREST persistence helpers for LexAI backend.

Uses the Supabase project's REST API (/auth/v1 and /rest/v1) over HTTPS via httpx
so no C-extension database drivers are required on Windows.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from models import ChatTurn, Citation, ThreadSummary

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

# Short-lived in-memory caches to keep streaming and polling fast
_TOKEN_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_VERIFIED_USERS: set[str] = set()
_NON_SUPABASE_IDS: set[str] = set()


def _base_url() -> str:
    raw = (os.getenv("SUPABASE_URL") or "").strip().strip("\"'")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return raw.rstrip("/")


def _service_key() -> str:
    return (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip().strip("\"'")


def is_configured() -> bool:
    return bool(_base_url() and _service_key())


def _headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    key = _service_key()
    h = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if extra:
        h.update(extra)
    return h


def verify_access_token(auth_header: Optional[str]) -> Optional[dict[str, Any]]:
    """Verify a Supabase user JWT via /auth/v1/user and return {'id', 'email'} or None."""
    if not is_configured() or not auth_header or not auth_header.startswith("Bearer "):
        return None
    token = auth_header[7:].strip()
    if not token or token.count(".") != 2:
        return None

    t_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.monotonic()
    cached = _TOKEN_CACHE.get(t_hash)
    if cached and cached[0] > now:
        return cached[1]

    base = _base_url()
    key = _service_key()
    try:
        r = httpx.get(
            f"{base}/auth/v1/user",
            headers={"apikey": key, "Authorization": f"Bearer {token}"},
            timeout=6.0,
        )
        if r.status_code != 200:
            return None
        data = r.json()
        uid = data.get("id")
        if not uid:
            return None
        user_info = {"id": uid, "email": data.get("email")}
        _VERIFIED_USERS.add(uid)
        _NON_SUPABASE_IDS.discard(uid)
        _TOKEN_CACHE[t_hash] = (now + 60.0, user_info)
        if len(_TOKEN_CACHE) > 256:
            _TOKEN_CACHE.pop(next(iter(_TOKEN_CACHE)))
        return user_info
    except Exception:
        return None


def is_supabase_user(session_id: Optional[str]) -> bool:
    """Return True if session_id corresponds to a real Supabase auth.users account."""
    if not is_configured() or not session_id or not _UUID_RE.match(session_id):
        return False
    if session_id in _VERIFIED_USERS:
        return True
    if session_id in _NON_SUPABASE_IDS:
        return False

    base = _base_url()
    try:
        r = httpx.get(
            f"{base}/auth/v1/admin/users/{session_id}",
            headers=_headers(),
            timeout=5.0,
        )
        if r.status_code == 200 and r.json().get("id") == session_id:
            _VERIFIED_USERS.add(session_id)
            return True
    except Exception:
        return False

    _NON_SUPABASE_IDS.add(session_id)
    if len(_NON_SUPABASE_IDS) > 512:
        _NON_SUPABASE_IDS.clear()
    return False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Thread operations ──────────────────────────────────────────────


def get_or_create_thread(
    user_id: str,
    thread_id: Optional[str] = None,
    matter_id: Optional[str] = None,
    language: str = "en",
) -> str:
    base = _base_url()
    if thread_id and _UUID_RE.match(thread_id):
        r = httpx.get(
            f"{base}/rest/v1/chat_threads",
            params={"id": f"eq.{thread_id}", "user_id": f"eq.{user_id}", "select": "id"},
            headers=_headers(),
            timeout=8.0,
        )
        if r.status_code == 200 and r.json():
            return str(r.json()[0]["id"])

    new_id = str(uuid.uuid4())
    now = _now()
    payload: dict[str, Any] = {
        "id": new_id,
        "user_id": user_id,
        "title": "New consultation",
        "language": language,
        "created_at": now,
        "updated_at": now,
    }
    if matter_id and _UUID_RE.match(matter_id):
        payload["matter_id"] = matter_id

    r = httpx.post(
        f"{base}/rest/v1/chat_threads",
        headers=_headers({"Prefer": "return=representation"}),
        json=payload,
        timeout=8.0,
    )
    r.raise_for_status()
    return new_id


def list_threads(user_id: str) -> list[ThreadSummary]:
    base = _base_url()
    r = httpx.get(
        f"{base}/rest/v1/chat_threads",
        params={
            "user_id": f"eq.{user_id}",
            "select": "id,title,language,matter_id,updated_at",
            "order": "updated_at.desc",
            "limit": "60",
        },
        headers=_headers(),
        timeout=8.0,
    )
    r.raise_for_status()
    return [
        ThreadSummary(
            id=row["id"],
            title=row["title"],
            language=row.get("language") or "en",
            matterId=row.get("matter_id"),
            updatedAt=row["updated_at"],
        )
        for row in r.json()
    ]


def get_thread(user_id: str, thread_id: str) -> Optional[dict]:
    if not _UUID_RE.match(thread_id):
        return None
    base = _base_url()
    tr = httpx.get(
        f"{base}/rest/v1/chat_threads",
        params={
            "id": f"eq.{thread_id}",
            "user_id": f"eq.{user_id}",
            "select": "id,title,language,matter_id,updated_at",
        },
        headers=_headers(),
        timeout=8.0,
    )
    if tr.status_code != 200 or not tr.json():
        return None
    trow = tr.json()[0]

    mr = httpx.get(
        f"{base}/rest/v1/chat_messages",
        params={
            "thread_id": f"eq.{thread_id}",
            "select": "id,role,content,citations,grounding,created_at",
            "order": "created_at.asc",
        },
        headers=_headers(),
        timeout=8.0,
    )
    mr.raise_for_status()
    turns = []
    for m in mr.json():
        raw_cites = m.get("citations") or []
        cites = [Citation(**c) if isinstance(c, dict) else c for c in raw_cites]
        turns.append(
            ChatTurn(
                id=m["id"],
                role=m["role"],
                content=m["content"],
                citations=cites,
                grounding=m.get("grounding") or "none",
                createdAt=m["created_at"],
            )
        )

    return {
        "thread": ThreadSummary(
            id=trow["id"],
            title=trow["title"],
            language=trow.get("language") or "en",
            matterId=trow.get("matter_id"),
            updatedAt=trow["updated_at"],
        ),
        "turns": turns,
    }


def delete_thread(user_id: str, thread_id: str) -> bool:
    if not _UUID_RE.match(thread_id):
        return False
    base = _base_url()
    r = httpx.delete(
        f"{base}/rest/v1/chat_threads",
        params={"id": f"eq.{thread_id}", "user_id": f"eq.{user_id}"},
        headers=_headers({"Prefer": "return=representation"}),
        timeout=8.0,
    )
    return r.status_code == 200 and len(r.json()) > 0


# ── Message operations ─────────────────────────────────────────────


def add_message(
    thread_id: str,
    role: str,
    content: str,
    citations: list[dict] | None = None,
    grounding: str = "none",
) -> str:
    base = _base_url()
    msg_id = str(uuid.uuid4())
    now = _now()
    r = httpx.post(
        f"{base}/rest/v1/chat_messages",
        headers=_headers({"Prefer": "return=minimal"}),
        json={
            "id": msg_id,
            "thread_id": thread_id,
            "role": role,
            "content": content,
            "citations": citations or [],
            "grounding": grounding,
            "created_at": now,
        },
        timeout=8.0,
    )
    r.raise_for_status()
    httpx.patch(
        f"{base}/rest/v1/chat_threads",
        params={"id": f"eq.{thread_id}"},
        headers=_headers({"Prefer": "return=minimal"}),
        json={"updated_at": now},
        timeout=6.0,
    )
    return msg_id


def get_history(thread_id: str, limit: int = 24) -> list[dict]:
    base = _base_url()
    r = httpx.get(
        f"{base}/rest/v1/chat_messages",
        params={
            "thread_id": f"eq.{thread_id}",
            "select": "role,content",
            "order": "created_at.asc",
            "limit": str(limit),
        },
        headers=_headers(),
        timeout=8.0,
    )
    if r.status_code != 200:
        return []
    return [{"role": row["role"], "content": row["content"]} for row in r.json()]


def update_thread_title(thread_id: str, title: str, language: str = "en") -> None:
    base = _base_url()
    httpx.patch(
        f"{base}/rest/v1/chat_threads",
        params={"id": f"eq.{thread_id}"},
        headers=_headers({"Prefer": "return=minimal"}),
        json={"title": title, "language": language, "updated_at": _now()},
        timeout=6.0,
    )


def get_thread_title(thread_id: str) -> Optional[str]:
    base = _base_url()
    r = httpx.get(
        f"{base}/rest/v1/chat_threads",
        params={"id": f"eq.{thread_id}", "select": "title"},
        headers=_headers(),
        timeout=6.0,
    )
    if r.status_code == 200 and r.json():
        return r.json()[0].get("title")
    return None


# ── Document operations ────────────────────────────────────────────


def save_uploaded_document(
    user_id: str,
    filename: str,
    stored_path: str,
    mime_type: str,
    file_size: int,
    thread_id: Optional[str] = None,
    analysis: Optional[dict] = None,
    cleaned_text: Optional[str] = None,
) -> str:
    base = _base_url()
    doc_id = str(uuid.uuid4())
    status = f"thread:{thread_id}" if thread_id else "uploaded"
    meta_analysis = dict(analysis) if analysis else None
    r = httpx.post(
        f"{base}/rest/v1/user_documents",
        headers=_headers({"Prefer": "return=minimal"}),
        json={
            "id": doc_id,
            "user_id": user_id,
            "title": filename,
            "mime_type": mime_type,
            "file_path": stored_path,
            "cleaned_text": cleaned_text,
            "analysis": meta_analysis,
            "status": status,
            "created_at": _now(),
        },
        timeout=8.0,
    )
    r.raise_for_status()
    return doc_id


def update_document_analysis(
    doc_id: str,
    analysis: dict,
    cleaned_text: Optional[str] = None,
) -> None:
    base = _base_url()
    httpx.patch(
        f"{base}/rest/v1/user_documents",
        params={"id": f"eq.{doc_id}"},
        headers=_headers({"Prefer": "return=minimal"}),
        json={"analysis": analysis, "cleaned_text": cleaned_text},
        timeout=8.0,
    )


def _format_doc_row(row: dict[str, Any]) -> dict[str, Any]:
    st = row.get("status") or ""
    tid = st[7:] if st.startswith("thread:") else None
    return {
        "id": row["id"],
        "sessionId": row["user_id"],
        "threadId": tid,
        "filename": row["title"],
        "storedPath": row["file_path"],
        "mimeType": row.get("mime_type") or "application/octet-stream",
        "fileSize": 0,
        "analysis": row.get("analysis"),
        "cleanedText": row.get("cleaned_text"),
        "createdAt": row["created_at"],
    }


def get_document(doc_id: str) -> Optional[dict]:
    if not _UUID_RE.match(doc_id):
        return None
    base = _base_url()
    r = httpx.get(
        f"{base}/rest/v1/user_documents",
        params={"id": f"eq.{doc_id}", "select": "*"},
        headers=_headers(),
        timeout=8.0,
    )
    if r.status_code == 200 and r.json():
        return _format_doc_row(r.json()[0])
    return None


def get_thread_documents(thread_id: str) -> list[dict]:
    if not _UUID_RE.match(thread_id):
        return []
    base = _base_url()
    r = httpx.get(
        f"{base}/rest/v1/user_documents",
        params={
            "status": f"eq.thread:{thread_id}",
            "select": "id,title,mime_type,analysis,cleaned_text,created_at,user_id,file_path,status",
            "order": "created_at.asc",
        },
        headers=_headers(),
        timeout=8.0,
    )
    if r.status_code != 200:
        return []
    return [_format_doc_row(row) for row in r.json()]


def list_session_documents(user_id: str, limit: int = 50) -> list[dict]:
    base = _base_url()
    r = httpx.get(
        f"{base}/rest/v1/user_documents",
        params={
            "user_id": f"eq.{user_id}",
            "select": "*",
            "order": "created_at.desc",
            "limit": str(limit),
        },
        headers=_headers(),
        timeout=8.0,
    )
    if r.status_code != 200:
        return []
    return [_format_doc_row(row) for row in r.json()]
