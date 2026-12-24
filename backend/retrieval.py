"""Hybrid RAG retrieval for LexAI: O(1) Act+Section Lookup + Cleaned BM25 + Optional V2 Dense + Calibrated Abstention.

Fallback chain: Local Knowledge Base (rag_v2 / Chroma + BM25) → Indian Kanoon (with 403 circuit breaker) → India Code → none.
Preserves full Unicode queries (English, Hindi, Telugu) and enforces canonical Act routing,
effective-date/transitional awareness, source authority ranking, and evidence-based abstention.
"""
from __future__ import annotations

from collections import OrderedDict
import gzip
import json
import os
import pickle
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus

import chromadb
from chromadb.config import Settings
import httpx
from bs4 import BeautifulSoup
from rank_bm25 import BM25Okapi

from legal_taxonomy import (
    CANONICAL_TO_ACT,
    resolve_act_from_filename,
    resolve_query_routing,
)
from models import Citation, RetrievalResult
from multilingual import prepare_multilingual_query, tokenize_unicode
from web_scraper import scrape_legal_info

_raw_storage = os.getenv("STORAGE_PATH")
if _raw_storage:
    _p = Path(_raw_storage)
    STORAGE_PATH = _p if _p.is_absolute() else (Path(__file__).parent / _p).resolve()
else:
    STORAGE_PATH = (Path(__file__).parent.parent / "storage").resolve()

CHROMA_PATH = STORAGE_PATH / "derived" / "chroma"
CHROMA_V2_PATH = STORAGE_PATH / "derived" / "chroma_v2"
BM25_PATH = STORAGE_PATH / "derived" / "bm25"
RAG_V2_PATH = STORAGE_PATH / "derived" / "rag_v2"

INDIA_CODE_SEARCH_URL = "https://www.indiacode.nic.in/handle/123456789/1362/simple-search"
WEB_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
CONFIDENT_SCORE = 0.42

LEGAL_QUERY_ALIASES = {
    "rti": "right to information",
    "ipc": "indian penal code",
    "crpc": "code of criminal procedure",
    "ni act": "negotiable instruments act",
    "dpdp": "digital personal data protection",
    "pocso": "protection of children from sexual offences",
    "hma": "hindu marriage act",
    "pwdva": "domestic violence",
}

GENERIC_LEGAL_TERMS = {
    "act", "law", "laws", "legal", "court", "courts", "order", "orders", "case", "cases",
    "section", "sections", "article", "articles", "right", "rights", "rule", "rules",
    "india", "indian", "constitution", "government", "person", "persons", "someone",
    "anyone", "petition", "appeal", "supreme", "high", "federal", "criminal", "civil",
    "procedure", "code", "full", "text", "paragraphs", "paragraph", "explain", "amendment",
    "judgment", "judgement", "decided", "provision", "provisions", "punishment", "penalty",
    "under", "about", "what", "which", "when", "does", "compare", "old", "new",
}

# ── Runtime caches (loaded once in FastAPI lifespan or first call) ──

_chroma_client: Optional[chromadb.ClientAPI] = None
_chroma_collections: list = []
_chroma_v2_coll = None

_bm25_indexes: dict[str, dict] = {}
_rag_v2_bm25: dict[str, dict] = {}
_rag_v2_exact: dict[str, dict] = {}
_rag_v2_loaded: bool = False
_fts_db_path: Optional[Path] = None
_fts_loaded: bool = False
_fts_collections: list[str] = []
_fts_local = threading.local()

_EMBED_CACHE: OrderedDict[str, list[float]] = OrderedDict()
_RETRIEVAL_CACHE: OrderedDict[str, RetrievalResult] = OrderedDict()
_ik_blocked_until: float = 0.0


def _use_low_memory_mode() -> bool:
    flag = (os.getenv("LEXAI_LOW_MEMORY") or "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    if flag in ("0", "false", "no", "off"):
        return False
    return False


def _ensure_fts_db() -> Optional[Path]:
    db_path = RAG_V2_PATH / "rag_fts.db"
    gz_path = RAG_V2_PATH / "rag_fts.db.gz"
    if db_path.exists():
        return db_path
    if gz_path.exists():
        tmp_path = db_path.with_suffix(".db.tmp")
        try:
            print(f"[retrieval] Decompressing {gz_path.name} -> {db_path.name}...")
            with gzip.open(gz_path, "rb") as fi, open(tmp_path, "wb") as fo:
                shutil.copyfileobj(fi, fo)
            tmp_path.replace(db_path)
            return db_path
        except Exception as e:
            print(f"[retrieval] Failed to decompress FTS5 DB: {e}")
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    return None


def _get_fts_conn() -> sqlite3.Connection:
    conn = getattr(_fts_local, "conn", None)
    if conn is None:
        if _fts_db_path is None:
            raise RuntimeError("FTS5 DB not initialized")
        conn = sqlite3.connect(f"file:{_fts_db_path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA mmap_size=0;")
        conn.execute("PRAGMA cache_size=-4000;")
        _fts_local.conn = conn
    return conn


def _load_fts5() -> bool:
    global _fts_db_path, _fts_loaded, _fts_collections
    if _fts_loaded:
        return True
    db_path = _ensure_fts_db()
    if db_path is None:
        return False
    try:
        _fts_db_path = db_path
        conn = _get_fts_conn()
        rows = conn.execute("SELECT DISTINCT collection FROM docs ORDER BY collection").fetchall()
        _fts_collections = [r[0] for r in rows if r[0]]
        exact_cnt = conn.execute("SELECT COUNT(*) FROM exact_refs").fetchone()[0]
        doc_cnt = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        _fts_loaded = True
        print(f"[retrieval] Loaded low-RAM SQLite FTS5 index ({len(_fts_collections)} collections, {doc_cnt} docs, {exact_cnt} exact refs)")
        return True
    except Exception as e:
        print(f"[retrieval] Failed to load FTS5 index: {e}")
        _fts_db_path = None
        return False


def _row_to_doc(row: sqlite3.Row) -> dict:
    try:
        sec_nums = json.loads(row["section_numbers_json"] or "[]")
    except Exception:
        sec_nums = []
    try:
        art_nums = json.loads(row["article_numbers_json"] or "[]")
    except Exception:
        art_nums = []
    return {
        "chunk_id": row["chunk_id"],
        "collection": row["collection"],
        "canonical_act": row["canonical_act"],
        "act_name": row["act_name"],
        "source_title": row["source_title"],
        "act_year": row["act_year"],
        "source_url": row["source_url"],
        "section_numbers": sec_nums,
        "article_numbers": art_nums,
        "authority_rank": row["authority_rank"] or 3,
        "court": row["court"],
        "judgment_date": row["judgment_date"],
        "document_version": row["document_version"],
        "content": row["content"],
    }


def _fts_exact_lookup(kind: str, key1: str, key2: str) -> list[dict]:
    conn = _get_fts_conn()
    rows = conn.execute(
        """
        SELECT d.* FROM exact_refs e
        JOIN docs d ON d.id = e.doc_id
        WHERE e.kind = ? AND e.key1 = ? AND e.key2 = ?
        """,
        (kind, str(key1), str(key2)),
    ).fetchall()
    return [_row_to_doc(r) for r in rows]


def _fts_bm25_query(tokens: list[str], collections: list[str], limit: int) -> list[tuple[dict, float]]:
    safe_terms = []
    seen = set()
    for t in tokens[:24]:
        clean = t.replace('"', "").strip()
        if not clean or clean in seen:
            continue
        if len(clean) < 2 and not clean.isdigit():
            continue
        seen.add(clean)
        safe_terms.append(f'"{clean}"')
    if not safe_terms or not collections:
        return []
    match_expr = " OR ".join(safe_terms)
    placeholders = ",".join("?" for _ in collections)
    conn = _get_fts_conn()
    rows = conn.execute(
        f"""
        SELECT d.*, -bm25(docs_fts) AS fts_score
        FROM docs_fts
        JOIN docs d ON d.id = docs_fts.rowid
        WHERE docs_fts MATCH ? AND docs_fts.collection IN ({placeholders})
        ORDER BY bm25(docs_fts) ASC
        LIMIT ?
        """,
        [match_expr, *collections, int(limit)],
    ).fetchall()
    return [(_row_to_doc(r), float(r["fts_score"])) for r in rows]


def preload_indexes() -> dict[str, float]:
    """Load precomputed RAG-v2 indexes once at startup to eliminate cold query stalls."""
    t0 = time.perf_counter()
    if _use_low_memory_mode() and _load_fts5():
        t_v2 = round((time.perf_counter() - t0) * 1000, 1)
        return {"fts5_ms": t_v2, "total_ms": t_v2}
    _load_rag_v2()
    t_v2 = round((time.perf_counter() - t0) * 1000, 1)
    if not _rag_v2_loaded and not _fts_loaded:
        if not _load_fts5():
            _load_bm25_indexes()
            _get_chroma()
    elif _rag_v2_loaded and (CHROMA_V2_PATH / "chroma.sqlite3").exists():
        _get_chroma_v2()
    return {"rag_v2_ms": t_v2, "total_ms": round((time.perf_counter() - t0) * 1000, 1)}


def _load_rag_v2() -> bool:
    global _rag_v2_bm25, _rag_v2_exact, _rag_v2_loaded
    if _fts_loaded:
        return False
    if _use_low_memory_mode() and _load_fts5():
        return False
    if _rag_v2_loaded:
        return True
    bm_file = RAG_V2_PATH / "bm25_precomputed.pkl"
    ex_file = RAG_V2_PATH / "exact_ref_index.pkl"
    if bm_file.exists() and ex_file.exists():
        try:
            with open(bm_file, "rb") as f:
                _rag_v2_bm25 = pickle.load(f)
            with open(ex_file, "rb") as f:
                _rag_v2_exact = pickle.load(f)
            _rag_v2_loaded = True
            print(f"[retrieval] Loaded precomputed RAG-v2 cache ({len(_rag_v2_bm25)} collections, {len(_rag_v2_exact.get('by_act', {}))} exact keys)")
            return True
        except Exception as e:
            print(f"[retrieval] Failed to load RAG-v2 cache, falling back: {e}")
    return _load_fts5() and False


def _get_chroma() -> chromadb.ClientAPI:
    global _chroma_client, _chroma_collections
    if _chroma_client is None:
        _chroma_client = chromadb.PersistentClient(
            path=str(CHROMA_PATH),
            settings=Settings(anonymized_telemetry=False),
        )
        coll_names = _chroma_client.list_collections()
        _chroma_collections = []
        for name in coll_names:
            try:
                _chroma_collections.append(_chroma_client.get_collection(name))
            except Exception as e:
                print(f"[retrieval] Could not load collection {name}: {e}")
    return _chroma_client


def _get_chroma_v2():
    global _chroma_v2_coll
    if _chroma_v2_coll is not None:
        return _chroma_v2_coll
    if not (CHROMA_V2_PATH / "chroma.sqlite3").exists():
        return None
    try:
        client = chromadb.PersistentClient(
            path=str(CHROMA_V2_PATH),
            settings=Settings(anonymized_telemetry=False),
        )
        colls = client.list_collections()
        if "lexai_v2_core" in colls:
            c = client.get_collection("lexai_v2_core")
            if c.count() > 0:
                _chroma_v2_coll = c
                print(f"[retrieval] Loaded Chroma-v2 compatible collection ({c.count()} vectors)")
                return _chroma_v2_coll
    except Exception as e:
        print(f"[retrieval] Chroma-v2 unavailable: {e}")
    return None


def _load_bm25_indexes() -> None:
    """Legacy loader preserved for compatibility when rag_v2 cache is absent."""
    global _bm25_indexes
    if _bm25_indexes:
        return
    if not BM25_PATH.exists():
        return
    for pkl_file in BM25_PATH.glob("*.pkl"):
        name = pkl_file.stem
        try:
            with open(pkl_file, "rb") as f:
                data = pickle.load(f)
            if not isinstance(data, dict) or "corpus" not in data:
                continue
            corpus = data["corpus"]
            _bm25_indexes[name] = {
                "bm25": BM25Okapi(corpus),
                "corpus": corpus,
                "ids": data.get("ids", []),
            }
        except Exception as e:
            print(f"[retrieval] Failed to load BM25 index {name}: {e}")


# ── Normalization, Tokenization & Coverage Helpers ────────────────


def _excerpt(text: str, limit: int = 900) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    return clean[:limit] + "…" if len(clean) > limit else clean


def _smart_excerpt(text: str, query: str = "", matched_ref: str | None = None, limit: int = 950) -> str:
    """Slice long statutory chunks around the exact matched heading or rare query terms."""
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= limit:
        return clean

    start_pos = 0
    if matched_ref:
        # Prefer actual section/article heading (e.g., "103. (1)" or "103. Punishment") over passing cross-references
        rx_head = re.compile(rf"(?:\b|\[|\s){re.escape(matched_ref)}\s*[.\-—]\s*(?:\(\d+\)|[A-Z“\"])")
        m = rx_head.search(clean)
        if m:
            start_pos = max(0, m.start() - 40)
        else:
            m2 = re.search(rf"\b(?:section|article|sec\.|art\.)?\s*{re.escape(matched_ref)}\b", clean, re.I)
            if m2:
                start_pos = max(0, m2.start() - 60)
    elif query:
        for term in _rare_query_terms(query):
            m = re.search(rf"\b{re.escape(term)}\b", clean, re.I)
            if m:
                start_pos = max(0, m.start() - 120)
                break

    if start_pos == 0:
        return clean[:limit] + "…"
    snippet = clean[start_pos:start_pos + limit]
    return ("…" if start_pos > 0 else "") + snippet + ("…" if start_pos + limit < len(clean) else "")


def _keywords(question: str) -> list[str]:
    """Unicode-aware keyword extractor (never drops Hindi or Telugu queries)."""
    ml = prepare_multilingual_query(question)
    return ml["keywords"]


def _expand_legal_aliases(question: str) -> str:
    expanded = question
    for abbr, title in LEGAL_QUERY_ALIASES.items():
        expanded = re.sub(rf"\b{re.escape(abbr)}\b", title, expanded, flags=re.IGNORECASE)
    return expanded


def _rare_query_terms(question: str) -> list[str]:
    """Extract substantive content terms (excluding ultra-common generic legal words)."""
    ml = prepare_multilingual_query(_expand_legal_aliases(question))
    ascii_terms = [t for t in ml["keywords"] if re.fullmatch(r"[a-z0-9]+", t) and t not in GENERIC_LEGAL_TERMS and len(t) >= 3]
    # Also keep multi-digit numbers (section/year/amount like 103, 1964, 2025)
    nums = [n for n in re.findall(r"\b\d{2,4}[a-z]?\b", ml["search_query"].lower()) if n not in ascii_terms]
    combined = list(dict.fromkeys(ascii_terms + nums))
    return combined[:10]


def _query_coverage(question: str, result: dict) -> float:
    """Weighted overlap favoring rare substantive & numerical legal terms."""
    rare = _rare_query_terms(question)
    terms = rare if rare else _keywords(_expand_legal_aliases(question))
    if not terms:
        return 0.0
    haystack = f"{result.get('act_name', '')} {result.get('source_title', '')} {result.get('content', '')}".lower()
    hits = sum(1 for t in terms if re.search(rf"(?:^|\W){re.escape(t)}(?:$|\W)", haystack))
    return hits / len(terms)


def _document_key(content: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", content.lower()).strip()[:500]


def _extract_section_from_text(text: str) -> str | None:
    m = re.search(r"\b(?:section|article|sec\.|art\.)\s*(\d+[a-z]?)\b", text[:500], re.IGNORECASE)
    return m.group(1) if m else None


def _collection_label(name: str) -> str:
    return name.replace("_bm25", "").replace("_", " ").title()


def _better_act_name(name: str, source_id: str, doc_text: str) -> str:
    spec = resolve_act_from_filename(source_id) if source_id else None
    if spec:
        return spec.display_name
    base = name.replace("_bm25", "")
    ACT_LABELS = {
        "constitution": "Constitution of India",
        "bns": "Bharatiya Nyaya Sanhita (BNS), 2023",
        "bnss": "Bharatiya Nagarik Suraksha Sanhita (BNSS), 2023",
        "bsa": "Bharatiya Sakshya Adhiniyam (BSA), 2023",
        "central_acts": "Central Acts",
        "legal_qa": "Legal Q&A Database",
        "supreme_court": "Supreme Court Judgment",
    }
    return ACT_LABELS.get(base, _collection_label(name))


# ── Embedding Helper (Only active when chroma_v2 is built & enabled) ──


def _get_gemini_embedding(text: str) -> list[float] | None:
    # Safety & Latency Rule: Legacy Chroma vectors are incompatible (9.2% Hit@5).
    # Only embed at runtime if compatible chroma_v2 exists OR explicitly forced via env.
    if os.getenv("ENABLE_LEGACY_DENSE", "0") != "1" and _get_chroma_v2() is None:
        return None

    key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not key or key == "paste-your-google-api-key-here":
        return None

    norm_q = text.strip()[:2000]
    if norm_q in _EMBED_CACHE:
        _EMBED_CACHE.move_to_end(norm_q)
        return _EMBED_CACHE[norm_q]

    model = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001").strip() or "gemini-embedding-001"
    model_path = model if model.startswith("models/") else f"models/{model}"
    payload = {
        "model": model_path,
        "content": {"parts": [{"text": norm_q}]},
        "taskType": "RETRIEVAL_QUERY",
        "outputDimensionality": 768,
    }
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/{model_path}:embedContent?key={key}"
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(url, json=payload)
            if resp.status_code == 200:
                vec = resp.json().get("embedding", {}).get("values")
                if vec:
                    norm = sum(v * v for v in vec) ** 0.5 or 1.0
                    uvec = [v / norm for v in vec]
                    _EMBED_CACHE[norm_q] = uvec
                    if len(_EMBED_CACHE) > 256:
                        _EMBED_CACHE.popitem(last=False)
                    return uvec
    except Exception as e:
        print(f"[retrieval] Gemini query embedding failed: {e}")
    return None


# ── Exact Statutory Reference Lookup (O(1) via rag_v2) ────────────


def _search_exact_reference(question: str, collections: list | None = None, routing: dict | None = None) -> list[dict]:
    """O(1) canonical Act + Section/Article resolution without Constitution hijacking."""
    _load_rag_v2()
    ml = prepare_multilingual_query(question)
    rt = routing or resolve_query_routing(ml["original_query"], ml["english_expansions"])

    if _rag_v2_loaded or _fts_loaded:
        by_act = _rag_v2_exact.get("by_act", {}) if _rag_v2_loaded else None
        by_col = _rag_v2_exact.get("by_col", {}) if _rag_v2_loaded else None
        candidates: list[dict] = []
        seen_ids: set[str] = set()

        def _get_by_act(canon: str, num: str) -> list[dict]:
            if _rag_v2_loaded and by_act is not None:
                return by_act.get((canon, num), [])
            return _fts_exact_lookup("by_act", canon, num)

        def _get_by_col(col_name: str, sec: str) -> list[dict]:
            if _rag_v2_loaded and by_col is not None:
                return by_col.get((col_name, sec), [])
            return _fts_exact_lookup("by_col", col_name, sec)

        def _push(rec: dict, matched_ref: str, score_boost: float = 1.0):
            cid = rec["chunk_id"]
            if cid in seen_ids:
                return
            seen_ids.add(cid)
            content = rec["content"]
            # Boost score strongly when this chunk defines the actual section/article heading (vs passing citation)
            rx_def = re.compile(
                rf"(?:^|\n|\.\s+|\]|\s)(?:\d+\[)?{re.escape(matched_ref)}\.\s*(?:[A-Z“\"(]|—)|"
                rf"\b{re.escape(matched_ref)}\s*[.\-—]\s*(?:\(\d+\)|[A-Z“\"])"
            )
            m_def = rx_def.search(content)
            # Check if matched_ref appears cleanly at start of a clause, NOT after "Section " / "under " / "in "
            has_true_def = False
            for mm in rx_def.finditer(content):
                prefix = content[max(0, mm.start() - 18): mm.start()].lower()
                if not re.search(r"\b(?:section|sections|sec\.|article|clauses?|to|under|of|or|and)\s*$", prefix):
                    has_true_def = True
                    break
            is_toc = "ARRANGEMENT OF SECTIONS" in content[:280]
            eff_score = score_boost + (0.80 if has_true_def else (0.15 if m_def else 0.0)) - (0.50 if is_toc else 0.0)
            sliced = _smart_excerpt(content, ml["search_query"], matched_ref=matched_ref, limit=1100)
            candidates.append({
                "content": sliced,
                "full_content": content,
                "act_name": rec["act_name"],
                "canonical_act": rec["canonical_act"],
                "source_title": rec["source_title"],
                "section": matched_ref,
                "act_year": rec.get("act_year"),
                "source_url": rec.get("source_url"),
                "score": eff_score,
                "collection": rec["collection"],
                "authority_rank": rec.get("authority_rank", 1),
                "document_version": rec.get("document_version"),
                "is_exact_reference": True,
                "has_true_def": has_true_def,
            })

        # 1. Explicit canonical Acts identified -> lookup ONLY inside those Acts!
        if rt["canonical_acts"]:
            for canon in rt["canonical_acts"]:
                nums = rt["articles"] if canon == "constitution_of_india" else rt["sections"]
                for num in nums:
                    for rec in _get_by_act(canon, num):
                        _push(rec, num, 1.0)
        # 2. Transitional repealed Act sections -> lookup mapped BNS/BNSS/BSA counterpart ONLY when not SC case query
        if rt["mapped_transitional_sections"] and not rt["is_case_query"]:
            for code_col in rt["target_collections"]:
                if code_col in ("bns", "bnss", "bsa"):
                    for sec in rt["mapped_transitional_sections"]:
                        base_sec = sec.split("(")[0]
                        for rec in _get_by_col(code_col, base_sec):
                            _push(rec, base_sec, 0.92)
        # 3. Articles without explicit "constitution" keyword -> safe lookup in constitution_of_india
        if rt["articles"] and "constitution_of_india" not in rt["canonical_acts"]:
            for art in rt["articles"]:
                for rec in _get_by_act("constitution_of_india", art):
                    _push(rec, art, 0.98)
        # 4. Bare sections without explicit Act name (NEVER touch constitution!)
        if rt["sections"] and not rt["canonical_acts"] and not rt["is_case_query"]:
            for col_name in ("bns", "bnss", "bsa", "central_acts"):
                for sec in rt["sections"]:
                    for rec in _get_by_col(col_name, sec):
                        # Verify at least one rare content keyword matches when Act was unstated
                        if _query_coverage(ml["search_query"], rec) > 0:
                            _push(rec, sec, 0.85)

        candidates.sort(key=lambda r: (r["score"], _query_coverage(ml["search_query"], r)), reverse=True)
        return candidates[:6]

    # Legacy fallback if rag_v2 cache missing (still block constitution on section-only queries!)
    if not collections:
        return []
    safe_cols = [c for c in collections if rt["allow_constitution"] or c.name != "constitution"]
    out: list[dict] = []
    seen: set[str] = set()
    ref_nums = rt["articles"] + rt["sections"]
    for num in ref_nums[:3]:
        rx = re.compile(rf"(?:\b(?:article|section|sec\.)\s+{re.escape(num)}\b|(?:^|\n)\s*{re.escape(num)}\s*[.\-—])", re.I)
        for coll in safe_cols:
            recs = coll.get(include=["documents", "metadatas"])
            for doc, meta in zip(recs.get("documents") or [], recs.get("metadatas") or []):
                if not doc or "ARRANGEMENT OF SECTIONS" in doc[:250]:
                    continue
                m = rx.search(doc)
                if not m:
                    continue
                ex = doc[m.start():]
                k = _document_key(ex)
                if k in seen:
                    continue
                seen.add(k)
                fname = (meta or {}).get("filename") or (meta or {}).get("source_file") or ""
                out.append({
                    "content": ex,
                    "act_name": _better_act_name(coll.name, fname, doc),
                    "source_title": fname,
                    "section": num,
                    "score": 1.0,
                    "collection": coll.name,
                    "authority_rank": 1,
                    "is_exact_reference": True,
                })
                if len(out) >= 4:
                    break
    return out[:4]


# ── Dense & Sparse Search ─────────────────────────────────────────


def _search_chroma(question: str, n_results: int = 8, target_collections: list[str] | None = None, routing: dict | None = None) -> list[dict]:
    _load_rag_v2()
    ml = prepare_multilingual_query(question)
    rt = routing or resolve_query_routing(ml["original_query"], ml["english_expansions"])

    exact_results = _search_exact_reference(question, collections=None if (_rag_v2_loaded or _fts_loaded) else _chroma_collections, routing=rt)

    # Try Chroma-v2 compatible embeddings first if present
    v2_coll = _get_chroma_v2()
    if v2_coll is not None:
        qvec = _get_gemini_embedding(ml["original_query"])
        if qvec is not None:
            try:
                where_filter = None
                if rt["canonical_acts"]:
                    where_filter = {"canonical_act": {"$in": rt["canonical_acts"]}} if len(rt["canonical_acts"]) > 1 else {"canonical_act": rt["canonical_acts"][0]}
                elif target_collections:
                    valid_cols = [c for c in target_collections if c in ("constitution", "bns", "bnss", "bsa", "central_acts", "supreme_court")]
                    if len(valid_cols) == 1:
                        where_filter = {"collection": valid_cols[0]}
                    elif valid_cols:
                        where_filter = {"collection": {"$in": valid_cols}}
                res = v2_coll.query(query_embeddings=[qvec], n_results=n_results, where=where_filter)
                dense_hits: list[dict] = []
                exact_keys = {_document_key(r["content"]) for r in exact_results}
                for i, doc in enumerate((res.get("documents") or [[]])[0]):
                    if _document_key(doc) in exact_keys:
                        continue
                    meta = res["metadatas"][0][i]
                    dist = res["distances"][0][i] if res.get("distances") else 0.5
                    sim = max(0.0, 1.0 - float(dist))
                    dense_hits.append({
                        "content": doc,
                        "act_name": meta.get("act_name", "Unknown"),
                        "canonical_act": meta.get("canonical_act"),
                        "source_title": meta.get("source_title", ""),
                        "section": (meta.get("section_numbers") or meta.get("article_numbers") or "").split(",")[0] or None,
                        "act_year": meta.get("act_year") or None,
                        "score": round(sim, 4),
                        "collection": meta.get("collection", "chroma_v2"),
                        "authority_rank": int(meta.get("authority_rank", 2)),
                    })
                return exact_results + sorted(dense_hits, key=lambda x: x["score"], reverse=True)[:max(0, n_results - len(exact_results))]
            except Exception as e:
                print(f"[retrieval] Chroma-v2 query error: {e}")

    return exact_results


def _search_bm25(question: str, n_results: int = 8, target_collections: list[str] | None = None, routing: dict | None = None) -> list[dict]:
    """Unicode-aware BM25 search using cleaned rag_v2 caches when available."""
    _load_rag_v2()
    ml = prepare_multilingual_query(_expand_legal_aliases(question))
    rt = routing or resolve_query_routing(ml["original_query"], ml["english_expansions"])
    tokenized_query = ml["tokens"]
    if not tokenized_query:
        return []

    if _fts_loaded and not _rag_v2_loaded:
        targeted, other = [], []
        cols = target_collections if target_collections is not None else rt["target_collections"]
        for name in _fts_collections:
            if name == "constitution" and not rt["allow_constitution"] and not cols:
                continue
            (targeted if cols and name in cols else other).append(name)

        def _score_fts(col_list: list[str], max_r: int) -> list[dict]:
            if not col_list:
                return []
            out = []
            for doc_meta, sc in _fts_bm25_query(tokenized_query, col_list, max_r):
                if sc <= 0.15:
                    continue
                cname = doc_meta["collection"]
                if rt["canonical_acts"] and cname == "central_acts":
                    if doc_meta["canonical_act"] not in rt["canonical_acts"]:
                        sc *= 0.35
                sec = (doc_meta.get("section_numbers") or doc_meta.get("article_numbers") or [None])[0] or _extract_section_from_text(doc_meta["content"])
                out.append({
                    "content": doc_meta["content"],
                    "act_name": doc_meta["act_name"],
                    "canonical_act": doc_meta["canonical_act"],
                    "source_title": doc_meta["source_title"],
                    "section": sec,
                    "act_year": doc_meta.get("act_year"),
                    "source_url": doc_meta.get("source_url"),
                    "score": sc,
                    "collection": cname,
                    "authority_rank": doc_meta.get("authority_rank", 3),
                    "court": doc_meta.get("court"),
                    "judgment_date": doc_meta.get("judgment_date"),
                    "document_version": doc_meta.get("document_version"),
                })
            return out

        all_res_fts: list[dict] = []
        if targeted:
            all_res_fts.extend(_score_fts(targeted, n_results))
            all_res_fts.extend(_score_fts(other, max(2, n_results // 4)))
        else:
            all_res_fts.extend(_score_fts(other, n_results))
        all_res_fts.sort(key=lambda r: r["score"], reverse=True)
        if targeted:
            t_res = [r for r in all_res_fts if r["collection"] in targeted]
            o_res = [r for r in all_res_fts if r["collection"] not in targeted]
            if t_res:
                return (t_res + o_res[:max(2, n_results // 4)])[:n_results]
        return all_res_fts[:n_results]

    if _rag_v2_loaded:
        targeted, other = [], []
        cols = target_collections if target_collections is not None else rt["target_collections"]
        for name in _rag_v2_bm25:
            if name == "constitution" and not rt["allow_constitution"] and not cols:
                continue
            (targeted if cols and name in cols else other).append(name)

        def _score_v2(cname: str, max_r: int) -> list[dict]:
            bundle = _rag_v2_bm25[cname]
            scores = bundle["bm25"].get_scores(tokenized_query)
            top_idx = scores.argsort()[-max_r:][::-1]
            out = []
            for idx in top_idx:
                sc = float(scores[idx])
                if sc <= 0.15:
                    continue
                doc_meta = bundle["docs"][idx]
                # Filter by canonical Act if specified inside central_acts!
                if rt["canonical_acts"] and cname == "central_acts":
                    if doc_meta["canonical_act"] not in rt["canonical_acts"]:
                        # Mild penalty for other central acts when exact Act requested
                        sc *= 0.35
                sec = (doc_meta.get("section_numbers") or doc_meta.get("article_numbers") or [None])[0] or _extract_section_from_text(doc_meta["content"])
                out.append({
                    "content": doc_meta["content"],
                    "act_name": doc_meta["act_name"],
                    "canonical_act": doc_meta["canonical_act"],
                    "source_title": doc_meta["source_title"],
                    "section": sec,
                    "act_year": doc_meta.get("act_year"),
                    "source_url": doc_meta.get("source_url"),
                    "score": sc,
                    "collection": cname,
                    "authority_rank": doc_meta.get("authority_rank", 3),
                    "court": doc_meta.get("court"),
                    "judgment_date": doc_meta.get("judgment_date"),
                    "document_version": doc_meta.get("document_version"),
                })
            return out

        all_res: list[dict] = []
        if targeted:
            for c in targeted:
                all_res.extend(_score_v2(c, n_results))
            for c in other:
                all_res.extend(_score_v2(c, max(2, n_results // 4)))
        else:
            for c in other:
                all_res.extend(_score_v2(c, n_results))
        all_res.sort(key=lambda r: r["score"], reverse=True)
        if targeted:
            t_res = [r for r in all_res if r["collection"] in targeted]
            o_res = [r for r in all_res if r["collection"] not in targeted]
            if t_res:
                return (t_res + o_res[:max(2, n_results // 4)])[:n_results]
        return all_res[:n_results]

    # Legacy fallback
    _load_bm25_indexes()
    if not _bm25_indexes:
        return []
    out: list[dict] = []
    for name, idx_data in _bm25_indexes.items():
        scores = idx_data["bm25"].get_scores(tokenized_query)
        for idx in scores.argsort()[-n_results:][::-1]:
            if scores[idx] <= 0.1:
                continue
            doc_text = " ".join(idx_data["corpus"][idx])
            sid = idx_data["ids"][idx] if idx < len(idx_data.get("ids", [])) else ""
            out.append({
                "content": doc_text,
                "act_name": _better_act_name(name, sid, doc_text),
                "section": _extract_section_from_text(doc_text),
                "score": float(scores[idx]),
                "collection": name,
                "authority_rank": 3,
            })
    out.sort(key=lambda r: r["score"], reverse=True)
    return out[:n_results]


# ── RRF & Target Helpers ──────────────────────────────────────────


def _rrf_fuse(dense_results: list[dict], sparse_results: list[dict], k: int = 60, top_n: int = 8) -> list[dict]:
    scores: dict[str, float] = {}
    docs: dict[str, dict] = {}
    max_dense = dense_results[0]["score"] if dense_results else 0
    max_sparse = sparse_results[0]["score"] if sparse_results else 0

    for rank, result in enumerate(dense_results):
        key = _document_key(result["content"])
        scores[key] = scores.get(key, 0) + 1.0 / (k + rank + 1)
        docs[key] = result

    for rank, result in enumerate(sparse_results):
        key = _document_key(result["content"])
        scores[key] = scores.get(key, 0) + 1.0 / (k + rank + 1)
        if key not in docs:
            docs[key] = result

    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:top_n]
    boost = max(max_dense, max_sparse, 0.1) / (1.0 / (k + 1))
    out = []
    for key, fused_score in ranked:
        doc = dict(docs[key])
        doc["score"] = fused_score * boost
        out.append(doc)
    return out


def _detect_target_collections(question: str) -> list[str]:
    ml = prepare_multilingual_query(question)
    rt = resolve_query_routing(ml["original_query"], ml["english_expansions"])
    return rt["target_collections"]


def _filter_by_target(results: list[dict], targets: list[str]) -> list[dict]:
    if not targets:
        return results
    t_res, o_res = [], []
    for r in results:
        col_base = (r.get("collection") or "").replace("_bm25", "")
        (t_res if col_base in targets else o_res).append(r)
    if not t_res:
        return results
    return (t_res + o_res[:2])[:8]


# ── Evidence Validation & Out-of-Corpus Abstention Gate ───────────


def _assess_evidence_and_abstain(question: str, ml: dict, routing: dict, candidates: list[dict]) -> tuple[list[dict], str, Optional[str]]:
    """Multi-signal abstention verifier:
      - Distinguishes outside_jurisdiction, source_unavailable, partial_evidence, and evidence_found.
      - Never accepts loose BM25 word matches on unindexed courts, foreign laws, or fake sections.
    """
    ql = ml["search_query"].lower()

    # 1. Explicit non-Indian jurisdiction check
    foreign_markers = (
        "united states", "u.s. federal", "us federal", "fifth amendment", "miranda",
        "supreme court of the united states", "uk parliament", "california", "new york law",
    )
    indian_anchors = ("india", "indian", "bns", "bnss", "bsa", "constitution of india", "supreme court of india", "dpdp")
    if any(fm in ql for fm in foreign_markers) and not any(ia in ql for ia in indian_anchors):
        return [], "outside_jurisdiction", (
            "This question refers to non-Indian law (e.g., US Federal law), which lies outside LexAI's Indian statutory and judicial corpus."
        )

    # 2. Impossible statutory section number check for indexed Sanhitas / Constitution
    if "bns_2023" in routing["canonical_acts"] and routing["sections"]:
        if all(s.isdigit() and int(s) > 358 for s in routing["sections"]):
            return [], "source_unavailable", (
                f"Section {', '.join(routing['sections'])} does not exist in the Bharatiya Nyaya Sanhita, 2023 (which concludes at Section 358)."
            )
    if "bnss_2023" in routing["canonical_acts"] and routing["sections"]:
        if all(s.isdigit() and int(s) > 531 for s in routing["sections"]):
            return [], "source_unavailable", (
                f"Section {', '.join(routing['sections'])} exceeds the section range of BNSS, 2023 (531 sections)."
            )

    # 3. Unindexed Court / Tribunal / Gazette Circular & Judgment-Year consistency check
    unindexed_fora = (
        "high court", "nclat", "nclt", "itat", "sat ", "aptel", "ncdrc",
        "gst council", "sebi circular", "rbi circular",
    )
    matched_fora = [f.strip() for f in unindexed_fora if f in ql]
    mentions_unindexed = bool(matched_fora)
    # Extract requested decision years (ignoring statutory enactment years like "Act, 1996")
    decision_years: list[int] = []
    if mentions_unindexed or routing["is_case_query"] or re.search(r"\b202[4-6]\b", ql):
        for ym in re.finditer(r"\b(19\d{2}|20[0-2]\d)\b", ql):
            ctx_before = ql[max(0, ym.start() - 25):ym.start()]
            if any(k in ctx_before for k in ("act", "sanhita", "adhiniyam", "code", "rules")):
                continue
            decision_years.append(int(ym.group(1)))
    specific_future_yr = any(y >= 2025 for y in decision_years)

    def _doc_year(cand: dict) -> int | None:
        raw_y = cand.get("act_year") or cand.get("judgment_date")
        if raw_y:
            m = re.search(r"\b(19\d{2}|20[0-2]\d)\b", str(raw_y))
            if m:
                return int(m.group(1))
        m2 = re.search(r"\b(19\d{2}|20[0-2]\d)\b", f"{cand.get('act_name', '')} {cand.get('source_title', '')}")
        return int(m2.group(1)) if m2 else None

    if (mentions_unindexed or specific_future_yr) and not routing["canonical_acts"]:
        # LexAI indexes Supreme Court decisions (mostly 1950-1978 + select SC cases), not HC/NCLAT/NCLT judgments or 2025+ circulars
        if not candidates:
            return [], "source_unavailable", (
                "The requested High Court, tribunal, or circular source is unavailable in the local corpus."
            )
        # Keep only candidates that plausibly match BOTH the requested forum and judgment era
        compatible: list[dict] = []
        for cand in candidates:
            dy = _doc_year(cand)
            if decision_years and cand.get("collection") == "supreme_court":
                if dy is not None and dy < max(decision_years) - 2:
                    continue
            best_text = f"{cand.get('act_name', '')} {cand.get('source_title', '')} {cand.get('content', '')}".lower()
            if mentions_unindexed and not any(f in best_text for f in matched_fora):
                continue
            compatible.append(cand)
        if not compatible:
            return [], "source_unavailable", (
                "The requested High Court judgment, tribunal order, or recent administrative circular is not present in LexAI's local corpus."
            )
        rare = [
            t for t in _rare_query_terms(ml["search_query"])
            if t not in ("tribunal", "council", "circular", "high", "delhi", "bombay", "madras", "appeal", "company", "case", "order", "judgment", "court", "bench")
        ]
        if rare:
            best_text = f"{compatible[0].get('act_name', '')} {compatible[0].get('source_title', '')} {compatible[0].get('content', '')}".lower()
            matched_rare = sum(1 for t in rare if re.search(rf"(?:^|\W){re.escape(t)}(?:$|\W)", best_text))
            min_needed = max(2, (len(rare) + 1) // 2)
            if matched_rare < min_needed:
                return [], "source_unavailable", (
                    "The requested High Court judgment, tribunal order, or recent administrative circular is not present in LexAI's local corpus."
                )

    # 4. Score & rare-term content relevance filtering
    rare_terms = _rare_query_terms(ml["search_query"])
    verified: list[dict] = []
    for r in candidates:
        # Reject out-of-era Supreme Court judgments when user explicitly requested a recent year decision
        if decision_years and r.get("collection") == "supreme_court" and not routing["canonical_acts"]:
            dy = _doc_year(r)
            if dy is not None and dy < max(decision_years) - 2:
                continue

        cov = _query_coverage(ml["search_query"], r)
        r["query_coverage"] = cov

        # Verify canonical Act consistency if user explicitly named an Act
        if routing["canonical_acts"] and not routing["is_case_query"]:
            col_ok = r.get("canonical_act") in routing["canonical_acts"] or (r.get("collection") in routing["target_collections"])
            if not col_ok and not r.get("is_exact_reference"):
                continue

        if r.get("is_exact_reference"):
            verified.append(r)
            continue

        # For non-exact BM25/semantic candidates, require solid rare-term coverage AND reasonable BM25 signal
        if rare_terms:
            min_cov = 0.34 if len(rare_terms) >= 3 else 0.50
            if cov >= min_cov and r["score"] >= 0.45:
                verified.append(r)
        elif r["score"] >= 1.5:
            verified.append(r)

    if not verified:
        note = " ".join(routing["transitional_notes"]) if routing["transitional_notes"] else None
        return [], "source_unavailable", note

    # Context-aware Authority Ranking:
    # Exact ref > Statutes (1) > Rules (2) > Supreme Court (3) > LegalQA (5)
    # Unless user explicitly asked for a Supreme Court judgment!
    if routing["is_case_query"]:
        verified.sort(key=lambda r: (r["collection"] == "supreme_court", r["query_coverage"], r["score"]), reverse=True)
    else:
        verified.sort(
            key=lambda r: (
                bool(r.get("has_true_def")),
                bool(r.get("is_exact_reference")),
                1.0 - (r.get("authority_rank", 3) * 0.08),
                round(r["query_coverage"], 2),
                r["score"],
            ),
            reverse=True,
        )

    note = " ".join(routing["transitional_notes"]) if routing["transitional_notes"] else None
    status = "partial_evidence" if routing["transitional_notes"] else "evidence_found"
    return verified[:8], status, note


# ── India Code Fallback (Unicode-Preserving) ──────────────────────


async def _search_indiacode(question: str) -> list[Citation]:
    ml = prepare_multilingual_query(question)
    if not ml["tokens"]:
        return []
    search_query = ml["original_query"]
    search_url = (
        f"{INDIA_CODE_SEARCH_URL}?query={quote_plus(search_query)}"
        "&rpp=10&sort_by=score&order=desc&etal=0"
    )
    try:
        async with httpx.AsyncClient(
            timeout=6.0,
            headers={"User-Agent": WEB_USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            follow_redirects=True,
        ) as client:
            response = await client.get(INDIA_CODE_SEARCH_URL, params={
                "query": search_query, "rpp": 10, "sort_by": "score", "order": "desc", "etal": 0,
            })
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
    except Exception:
        return [Citation(
            index=1,
            actName="India Code — official statutory search",
            section=None, year=None, sourceUrl=search_url,
            excerpt=f"Official India Code search for: {search_query}.",
            origin="indiacode", score=None,
        )]

    soup = BeautifulSoup(response.text, "lxml")
    citations: list[Citation] = []
    seen_urls: set[str] = set()
    for link in soup.select("a[href*='/handle/']"):
        href = link.get("href", "")
        title = _excerpt(link.get_text(" ", strip=True), 180)
        if not title or "simple-search" in href or href in seen_urls:
            continue
        full_url = href if href.startswith("http") else f"https://www.indiacode.nic.in{href}"
        seen_urls.add(href)
        year_match = re.search(r"\b(18|19|20)\d{2}\b", title)
        citations.append(Citation(
            index=len(citations) + 1, actName=title, section=None,
            year=int(year_match.group(0)) if year_match else None,
            sourceUrl=full_url,
            excerpt=f"{title} — listed in the official India Code catalogue.",
            origin="indiacode", score=None,
        ))
        if len(citations) == 4:
            break

    return citations or [Citation(
        index=1, actName="India Code — official statutory search",
        section=None, year=None, sourceUrl=search_url,
        excerpt=f"Official India Code search for: {search_query}.",
        origin="indiacode", score=None,
    )]


# ── Main Public Retrieval Entry Point ─────────────────────────────


async def retrieve_context(question: str, use_cache: bool = True) -> RetrievalResult:
    """Unified read-only retrieval with canonical Act routing, multilingual normalization,
    O(1) reference lookup, calibrated abstention, and 403-aware fallback.
    """
    global _ik_blocked_until
    q_norm = question.strip()
    if use_cache and q_norm in _RETRIEVAL_CACHE:
        _RETRIEVAL_CACHE.move_to_end(q_norm)
        return _RETRIEVAL_CACHE[q_norm]

    ml = prepare_multilingual_query(q_norm)
    routing = resolve_query_routing(ml["original_query"], ml["english_expansions"])
    targets = routing["target_collections"]

    dense_results = _search_chroma(q_norm, target_collections=targets, routing=routing)
    sparse_results = _search_bm25(q_norm, target_collections=targets, routing=routing)

    if dense_results and sparse_results:
        fused = _rrf_fuse(dense_results, sparse_results, top_n=8)
    else:
        fused = dense_results or sparse_results

    exact_local = [r for r in dense_results if r.get("is_exact_reference")]
    if exact_local:
        exact_keys = {_document_key(r["content"]) for r in exact_local}
        fused = exact_local + [r for r in fused if _document_key(r["content"]) not in exact_keys]
        fused = fused[:8]

    confident, r_status, r_note = _assess_evidence_and_abstain(q_norm, ml, routing, fused)

    if confident:
        rag_citations = [
            Citation(
                index=i + 1,
                actName=r.get("act_name") or "Unknown",
                section=str(r["section"]) if r.get("section") else None,
                year=int(r["act_year"]) if r.get("act_year") else None,
                sourceUrl=r.get("source_url"),
                excerpt=_smart_excerpt(r["content"], q_norm, matched_ref=str(r["section"]) if r.get("section") else None, limit=950),
                origin="corpus",
                score=round(float(r["score"]), 4),
                documentTitle=r.get("source_title"),
                court=r.get("court"),
                judgmentDate=r.get("judgment_date"),
                documentVersion=r.get("document_version"),
            )
            for i, r in enumerate(confident)
        ]
        res = RetrievalResult(
            citations=rag_citations,
            context=_build_context(rag_citations),
            grounding="corpus",
            retrievalStatus=r_status,
            statusNote=r_note,
        )
    elif r_status == "outside_jurisdiction" or (r_status == "source_unavailable" and r_note and ("does not exist" in r_note or "exceeds the section range" in r_note or "not present in LexAI" in r_note)):
        res = RetrievalResult(citations=[], context="", grounding="none", retrievalStatus=r_status, statusNote=r_note)
    else:
        # Tier 2 fallback (skip during 10-min circuit breaker window if Indian Kanoon returned 403)
        scraped: list[Citation] = []
        if time.monotonic() > _ik_blocked_until:
            scraped = await scrape_legal_info(ml["search_query"])
            if not scraped:
                _ik_blocked_until = time.monotonic() + 600.0
        if scraped:
            res = RetrievalResult(citations=scraped, context=_build_context(scraped), grounding="webscrape", retrievalStatus=r_status, statusNote=r_note)
        else:
            external = await _search_indiacode(q_norm)
            if external:
                res = RetrievalResult(citations=external, context=_build_context(external), grounding="indiacode", retrievalStatus=r_status, statusNote=r_note)
            else:
                res = RetrievalResult(citations=[], context="", grounding="none", retrievalStatus=r_status, statusNote=r_note)

    if use_cache:
        _RETRIEVAL_CACHE[q_norm] = res
        if len(_RETRIEVAL_CACHE) > 256:
            _RETRIEVAL_CACHE.popitem(last=False)
    return res


def validate_and_prune_citations(answer: str, citations: list[Citation], retrieval_status: str = "evidence_found") -> list[Citation]:
    """Ensure every retained citation is valid, non-hallucinated, and relevant to the answer.

    Fixes issues like appending spurious un-cited BNS Section 10 onto a Contract Act answer:
    - If prose explicitly uses [N] chips, keep cited chips PLUS corpus citations whose Act/section appears in prose.
    - If retrieval_status is outside_jurisdiction or source_unavailable, return [] (no misleading footer).
    """
    if not citations or retrieval_status == "outside_jurisdiction":
        return []

    cited_indices = {int(m) for m in re.findall(r"\[(\d{1,2})\]", answer or "")}
    ans_low = (answer or "").lower()
    kept: list[Citation] = []
    for c in citations:
        if c.index in cited_indices:
            kept.append(c)
            continue
        # Also allow verified corpus citations whose Act short name or section is genuinely discussed
        act_toks = [w for w in re.findall(r"[a-z]{4,}", c.actName.lower()) if w not in ("india", "indian", "central", "acts", "database", "judgment")]
        act_mentioned = any(tok in ans_low for tok in act_toks)
        sec_mentioned = (c.section and c.section.lower() in ans_low) if act_mentioned else False
        if c.origin == "corpus" and (act_mentioned and (sec_mentioned or not c.section)):
            kept.append(c)

    return kept if kept else (citations if any(c.origin in ("indiacode", "webscrape") for c in citations) and retrieval_status == "evidence_found" else [])


def _build_context(citations: list[Citation]) -> str:
    parts = []
    for c in citations:
        header_parts = [f"[{c.index}]", c.actName]
        if c.section:
            header_parts.append(f"Section {c.section}")
        if c.year:
            header_parts.append(f"({c.year})")
        if c.documentTitle and c.documentTitle not in c.actName:
            header_parts.append(f"[{c.documentTitle}]")
        if c.origin == "indiacode":
            header_parts.append("— from the India Code register")
        elif c.origin == "corpus":
            header_parts.append("— from local legal database")
        elif c.origin == "webscrape":
            header_parts.append("— from Indian Kanoon (web)")
        parts.append(f"{' '.join(header_parts)}\n{c.excerpt}")
    return "\n\n".join(parts)
