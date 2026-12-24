"""Build a low-RAM, disk-backed SQLite FTS5 index from storage/derived/rag_v2/*.pkl.

Preserves all 7 collections, all chunk metadata, and all exact Act/Collection
reference mappings so the backend can run inside 512 MB RAM (e.g., Render Free Tier).

Usage:
    python backend/build_fts5_index.py
"""
from __future__ import annotations

import json
import pickle
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAG_V2_PATH = ROOT / "storage" / "derived" / "rag_v2"
BM25_PKL = RAG_V2_PATH / "bm25_precomputed.pkl"
EXACT_PKL = RAG_V2_PATH / "exact_ref_index.pkl"
OUT_DB = RAG_V2_PATH / "rag_fts.db"


def main() -> None:
    t0 = time.perf_counter()
    if not BM25_PKL.exists() or not EXACT_PKL.exists():
        raise FileNotFoundError(f"Missing rag_v2 pickle caches in {RAG_V2_PATH}")

    print(f"[fts5] Loading {BM25_PKL.name} and {EXACT_PKL.name}...")
    with open(BM25_PKL, "rb") as f:
        bm25_data = pickle.load(f)
    with open(EXACT_PKL, "rb") as f:
        exact_data = pickle.load(f)

    tmp_db = OUT_DB.with_suffix(".db.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(str(tmp_db))
    conn.execute("PRAGMA journal_mode=OFF;")
    conn.execute("PRAGMA synchronous=OFF;")
    conn.execute("PRAGMA page_size=4096;")

    conn.executescript(
        """
        CREATE TABLE docs (
            id INTEGER PRIMARY KEY,
            chunk_id TEXT UNIQUE NOT NULL,
            collection TEXT NOT NULL,
            canonical_act TEXT,
            act_name TEXT,
            source_title TEXT,
            act_year INTEGER,
            source_url TEXT,
            section_numbers_json TEXT,
            article_numbers_json TEXT,
            authority_rank INTEGER,
            court TEXT,
            judgment_date TEXT,
            document_version TEXT,
            content TEXT NOT NULL
        );

        CREATE INDEX idx_docs_collection ON docs(collection);

        CREATE VIRTUAL TABLE docs_fts USING fts5(
            content,
            act_name,
            source_title,
            collection UNINDEXED,
            content='docs',
            content_rowid='id',
            tokenize='unicode61 remove_diacritics 0'
        );

        CREATE TABLE exact_refs (
            kind TEXT NOT NULL,
            key1 TEXT NOT NULL,
            key2 TEXT NOT NULL,
            doc_id INTEGER NOT NULL
        );

        CREATE INDEX idx_exact_lookup ON exact_refs(kind, key1, key2);
        """
    )

    chunk_to_id: dict[str, int] = {}
    doc_rows: list[tuple] = []
    next_id = 1

    def _insert_doc(rec: dict) -> int:
        nonlocal next_id
        cid = rec["chunk_id"]
        existing = chunk_to_id.get(cid)
        if existing is not None:
            return existing
        doc_id = next_id
        next_id += 1
        chunk_to_id[cid] = doc_id
        doc_rows.append(
            (
                doc_id,
                cid,
                rec.get("collection") or "",
                rec.get("canonical_act"),
                rec.get("act_name"),
                rec.get("source_title"),
                rec.get("act_year"),
                rec.get("source_url"),
                json.dumps(rec.get("section_numbers") or []),
                json.dumps(rec.get("article_numbers") or []),
                rec.get("authority_rank", 3),
                rec.get("court"),
                rec.get("judgment_date"),
                rec.get("document_version"),
                rec.get("content") or "",
            )
        )
        return doc_id

    for cname, bundle in bm25_data.items():
        for rec in bundle.get("docs", []):
            _insert_doc(rec)

    print(f"[fts5] Inserting {len(doc_rows)} documents across {len(bm25_data)} collections...")
    conn.executemany(
        """
        INSERT INTO docs (
            id, chunk_id, collection, canonical_act, act_name, source_title,
            act_year, source_url, section_numbers_json, article_numbers_json,
            authority_rank, court, judgment_date, document_version, content
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        doc_rows,
    )

    exact_rows: list[tuple[str, str, str, int]] = []
    extra_docs: list[tuple] = []

    for kind in ("by_act", "by_col"):
        mapping = exact_data.get(kind, {})
        for (k1, k2), recs in mapping.items():
            seen_for_key: set[int] = set()
            for rec in recs:
                before = next_id
                doc_id = _insert_doc(rec)
                if next_id > before:
                    extra_docs.append(doc_rows[-1])
                if doc_id not in seen_for_key:
                    seen_for_key.add(doc_id)
                    exact_rows.append((kind, str(k1), str(k2), doc_id))

    if extra_docs:
        print(f"[fts5] Inserting {len(extra_docs)} extra exact-ref docs...")
        conn.executemany(
            """
            INSERT INTO docs (
                id, chunk_id, collection, canonical_act, act_name, source_title,
                act_year, source_url, section_numbers_json, article_numbers_json,
                authority_rank, court, judgment_date, document_version, content
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            extra_docs,
        )

    print(f"[fts5] Inserting {len(exact_rows)} exact reference links...")
    conn.executemany(
        "INSERT INTO exact_refs (kind, key1, key2, doc_id) VALUES (?, ?, ?, ?)",
        exact_rows,
    )

    print("[fts5] Building FTS5 full-text index...")
    conn.execute("INSERT INTO docs_fts(docs_fts) VALUES('rebuild');")
    conn.execute("INSERT INTO docs_fts(docs_fts) VALUES('optimize');")
    conn.commit()
    conn.execute("VACUUM;")
    conn.close()

    if OUT_DB.exists():
        OUT_DB.unlink()
    tmp_db.rename(OUT_DB)

    size_mb = OUT_DB.stat().st_size / (1024 * 1024)
    print(
        f"[fts5] Done in {time.perf_counter() - t0:.1f}s -> {OUT_DB} ({size_mb:.1f} MB, "
        f"{len(chunk_to_id)} docs, {len(exact_rows)} exact refs)"
    )


if __name__ == "__main__":
    main()
