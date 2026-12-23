"""Non-destructive Knowledge Base Audit, Deduplication, Metadata Enrichment & RAG-v2 Cache Builder.

Reads ONLY from:
  - storage/derived/chroma/chroma.sqlite3 (?mode=ro&immutable=1)
  - storage/derived/bm25/*.pkl (binary read-only)

Writes strictly to new side-by-side directory:
  - storage/derived/rag_v2/kb_audit_report.json
  - storage/derived/rag_v2/bm25_precomputed.pkl
  - storage/derived/rag_v2/exact_ref_index.pkl
  - (Optional --embed-v2) storage/derived/chroma_v2/ (new versioned collection using gemini-embedding-001)

Original ChromaDB and BM25 files remain 100% unmodified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pickle
import re
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

from dotenv import load_dotenv
import httpx
from rank_bm25 import BM25Okapi

BACKEND_DIR = Path(__file__).resolve().parent
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))
load_dotenv(BACKEND_DIR / ".env", override=True)

from legal_taxonomy import resolve_act_from_filename  # noqa: E402
from multilingual import tokenize_unicode  # noqa: E402

STORAGE_PATH = Path(os.getenv("STORAGE_PATH") or (ROOT_DIR / "storage"))
if not STORAGE_PATH.is_absolute():
    STORAGE_PATH = (BACKEND_DIR / STORAGE_PATH).resolve()

ORIG_CHROMA_DB = STORAGE_PATH / "derived" / "chroma" / "chroma.sqlite3"
ORIG_BM25_DIR = STORAGE_PATH / "derived" / "bm25"
RAG_V2_DIR = STORAGE_PATH / "derived" / "rag_v2"
CHROMA_V2_DIR = STORAGE_PATH / "derived" / "chroma_v2"


def _fingerprint(text: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return hashlib.sha1(norm[:450].encode("utf-8")).hexdigest()


def _detect_mojibake(text: str) -> bool:
    """Detect broken Kruti/legacy Hindi font glyphs (e.g., E-Commerce Gazette mojibake)."""
    if not text:
        return False
    # Broken Kruti Dev / Chanakya encoding produces strange Devanagari consonant clusters like 'ऄसाधारण', 'जिकायत', 'जस्ट्थजत'
    mojibake_markers = ("ऄ", "जस्ट्थ", "जिकायत", "रटकट", "आकाइ")
    return any(m in text for m in mojibake_markers)


def _extract_sc_metadata(text: str, source_file: str) -> dict:
    """Extract case title, neutral citation, court, bench, and judgment year/date."""
    head = text[:500]
    cit = re.search(r"\b(20\d{2}\s+INSC\s+\d+)\b", head)
    yr_m = re.search(r"(?:^|\\|/)(19\d{2}|20\d{2})(?:\\|/)", source_file) or re.search(r"\b(19\d{2}|20\d{2})\b", head)
    date_m = re.search(r"\b(\d{1,2}\.\d{1,2}\.\d{4}|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})\b", head, re.I)
    case_m = re.search(r"([A-Z][A-Za-z.\s,&@()]+?\s+(?:v\.|vs\.?|VERSUS)\s+[A-Z][A-Za-z.\s,&@()]{2,70})", head)
    return {
        "case_title": " ".join(case_m.group(1).split())[:140] if case_m else source_file,
        "neutral_citation": cit.group(1) if cit else None,
        "judgment_year": int(yr_m.group(1)) if yr_m else None,
        "judgment_date": date_m.group(1) if date_m else None,
        "court": "Supreme Court of India",
    }


def _extract_heading_refs(text: str, is_constitution: bool) -> list[str]:
    """Identify statutory sections or Constitutional articles defined in this chunk."""
    if "ARRANGEMENT OF SECTIONS" in text[:280]:
        return []
    found: list[str] = []
    if is_constitution:
        # Constitutional headings: "14. Equality", "19. Protection", "2[226. Power", "51A. Fundamental", "300A. Persons"
        for m in re.finditer(r"(?:^|\n|\.\s+|\])\s*(?:\d+\[)?(\d{1,3}[A-Z]?)\s*[.\-—]\s*[A-Z]", text):
            num = m.group(1).lower()
            if num not in found:
                found.append(num)
        for m in re.finditer(r"\bArticle\s+(\d{1,3}[A-Z]?)\b", text, re.I):
            num = m.group(1).lower()
            if num not in found:
                found.append(num)
    else:
        for m in re.finditer(r"(?:^|\n|\s)(\d{1,4}[A-Z]?)\.\s*(?:\(\d+\)|[A-Z“\"])", text):
            num = m.group(1).lower()
            if num not in found:
                found.append(num)
    return found


def load_clean_records() -> tuple[dict[str, list[dict]], dict]:
    """Load, audit, deduplicate, and enrich all corpus records strictly read-only."""
    RAG_V2_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{ORIG_CHROMA_DB.as_posix()}?mode=ro&immutable=1", uri=True)
    cur = conn.cursor()

    audit_stats = {"collections": {}, "total_raw": 0, "total_clean": 0, "duplicates_removed": 0}
    records_by_col: dict[str, list[dict]] = {}

    for cid, cname in cur.execute("SELECT id, name FROM collections").fetchall():
        rows = cur.execute(
            """
            SELECT e.id,
                   MAX(CASE WHEN em.key='filename' THEN em.string_value END) AS fname,
                   MAX(CASE WHEN em.key='source_file' THEN em.string_value END) AS sfile,
                   MAX(CASE WHEN em.key='year' THEN COALESCE(CAST(em.int_value AS TEXT), em.string_value) END) AS yr,
                   MAX(CASE WHEN em.key='chunk_index' THEN em.int_value END) AS cidx,
                   MAX(CASE WHEN em.key='page' THEN em.int_value END) AS pnum,
                   MAX(CASE WHEN em.key='case_name' THEN em.string_value END) AS cname_meta,
                   MAX(CASE WHEN em.key='chroma:document' THEN em.string_value END) AS doc
            FROM embeddings e
            JOIN segments s ON e.segment_id = s.id
            JOIN embedding_metadata em ON em.id = e.id
            WHERE s.collection = ?
            GROUP BY e.id
            ORDER BY e.id
            """,
            (cid,),
        ).fetchall()

        seen_fp: set[str] = set()
        seen_bns_secs: set[str] = set()
        clean_recs: list[dict] = []
        dup_cnt = 0
        mojibake_cnt = 0

        for eid, fname, sfile, yr, cidx, pnum, case_meta, doc in rows:
            if not doc or len(doc.strip()) < 20:
                continue
            src = fname or sfile or cname
            fp = _fingerprint(doc)
            if fp in seen_fp:
                dup_cnt += 1
                continue

            # For central_acts, drop duplicate eng201935.pdf chunks if overlapping CPA or keep unique
            spec = resolve_act_from_filename(src)
            if cname == "central_acts" and src.lower() == "eng201935.pdf":
                dup_cnt += 1
                continue

            # For BNS, prefer bns.pdf over bns2.pdf ONLY when same section appears in bns.pdf already;
            # keep bns2.pdf chunks covering any missing sections!
            if cname == "bns" and src.lower() == "bns.pdf":
                for sr in _extract_heading_refs(doc, False):
                    seen_bns_secs.add(sr)
            elif cname == "bns" and src.lower() == "bns2.pdf":
                secs = _extract_heading_refs(doc, False)
                if secs and all(s in seen_bns_secs for s in secs):
                    dup_cnt += 1
                    continue

            seen_fp.add(fp)
            is_moj = _detect_mojibake(doc)
            if is_moj:
                mojibake_cnt += 1

            is_con = (cname == "constitution")
            heading_refs = _extract_heading_refs(doc, is_con)
            sc_meta = _extract_sc_metadata(doc, src) if cname == "supreme_court" else {}

            if spec:
                act_name = spec.display_name
                act_short = spec.short_name
                canon_act = spec.canonical_id
                auth_rank = spec.authority_rank
                doc_type = "constitution" if is_con else ("rules" if spec.authority_rank == 2 else "statute")
                act_year = spec.year
            elif cname == "supreme_court":
                act_name = f"Supreme Court Judgment ({sc_meta.get('case_title', src)[:60]})"
                act_short = "Supreme Court"
                canon_act = "supreme_court_judgment"
                auth_rank = 3
                doc_type = "judgment"
                act_year = sc_meta.get("judgment_year") or (int(yr) if yr and str(yr).isdigit() else None)
            else:
                act_name = f"Legal Q&A ({case_meta})" if case_meta else "Legal Q&A Database"
                act_short = "Legal Q&A"
                canon_act = "legal_qa"
                auth_rank = 5
                doc_type = "legal_qa"
                act_year = int(yr) if yr and str(yr).isdigit() else None

            rec = {
                "chunk_id": f"{cname}:{eid}",
                "document_id": f"{cname}:{src}",
                "collection": cname,
                "document_type": doc_type,
                "canonical_act": canon_act,
                "act_name": act_name,
                "act_short_name": act_short,
                "act_year": act_year,
                "source_title": src,
                "source_url": None,
                "section_numbers": heading_refs if not is_con else [],
                "article_numbers": heading_refs if is_con else [],
                "court": sc_meta.get("court"),
                "judgment_date": sc_meta.get("judgment_date"),
                "neutral_citation": sc_meta.get("neutral_citation"),
                "effective_date": "2024-07-01" if cname in ("bns", "bnss", "bsa") else None,
                "document_version": "bns_oct2025" if src.lower() == "bns.pdf" else ("constitution_may2022" if is_con else "corpus_v1"),
                "language": "hi_mojibake" if is_moj else "en",
                "page_number": pnum if pnum is not None else cidx,
                "authority_rank": auth_rank,
                "content": doc,
                "fp": fp,
            }
            clean_recs.append(rec)

        records_by_col[cname] = clean_recs
        audit_stats["collections"][cname] = {
            "chroma_raw": len(rows),
            "clean_retained": len(clean_recs),
            "duplicates_removed": dup_cnt,
            "mojibake_flagged": mojibake_cnt,
        }
        audit_stats["total_raw"] += len(rows)
        audit_stats["total_clean"] += len(clean_recs)
        audit_stats["duplicates_removed"] += dup_cnt

    conn.close()

    # Merge unique historical Supreme Court records (1950-1978) from supreme_court_bm25.pkl
    sc_pkl = ORIG_BM25_DIR / "supreme_court_bm25.pkl"
    if sc_pkl.exists():
        with open(sc_pkl, "rb") as f:
            sb = pickle.load(f)
        sc_seen = {r["fp"] for r in records_by_col.get("supreme_court", [])}
        bm25_added = 0
        for idx, toks in enumerate(sb.get("corpus", [])):
            text = " ".join(toks)
            if len(text) < 40:
                continue
            fp = _fingerprint(text)
            if fp in sc_seen:
                continue
            sc_seen.add(fp)
            sid = sb["ids"][idx] if idx < len(sb.get("ids", [])) else f"sc_hist_{idx}"
            base_id = sid.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
            sc_meta = _extract_sc_metadata(text, sid)
            records_by_col.setdefault("supreme_court", []).append({
                "chunk_id": f"sc_hist:{idx}",
                "document_id": f"supreme_court:{base_id}",
                "collection": "supreme_court",
                "document_type": "judgment",
                "canonical_act": "supreme_court_judgment",
                "act_name": f"Supreme Court Judgment ({sc_meta.get('judgment_year') or 'SCR'})",
                "act_short_name": "Supreme Court",
                "act_year": sc_meta.get("judgment_year"),
                "source_title": base_id,
                "source_url": None,
                "section_numbers": [],
                "article_numbers": [],
                "court": "Supreme Court of India",
                "judgment_date": sc_meta.get("judgment_date"),
                "neutral_citation": None,
                "effective_date": None,
                "document_version": "scr_1950_1978",
                "language": "en",
                "page_number": None,
                "authority_rank": 3,
                "content": text,
                "fp": fp,
            })
            bm25_added += 1
        audit_stats["collections"]["supreme_court"]["historical_bm25_merged"] = bm25_added
        audit_stats["total_clean"] += bm25_added

    return records_by_col, audit_stats


def build_precomputed_caches(records_by_col: dict[str, list[dict]], audit_stats: dict):
    """Build punctuation-cleaned pre-initialized BM25Okapi + O(1) Exact Reference lookup."""
    t0 = time.perf_counter()
    bm25_bundle: dict[str, dict] = {}
    exact_by_act: dict[tuple[str, str], list[dict]] = defaultdict(list)
    exact_by_col: dict[tuple[str, str], list[dict]] = defaultdict(list)

    for cname, recs in records_by_col.items():
        tokenized_corpus = [tokenize_unicode(r["content"], strip_stopwords=False) for r in recs]
        # Strip fp & build compact metadata store
        docs_meta = []
        for idx, r in enumerate(recs):
            item = {k: v for k, v in r.items() if k != "fp"}
            docs_meta.append(item)

            # Populate O(1) Exact Reference lookup (never map sections to constitution!)
            if cname == "constitution":
                for art in r.get("article_numbers", []):
                    exact_by_act[("constitution_of_india", art)].append(item)
                    exact_by_col[("constitution", art)].append(item)
            else:
                for sec in r.get("section_numbers", []):
                    exact_by_act[(r["canonical_act"], sec)].append(item)
                    exact_by_col[(cname, sec)].append(item)

        bm25_obj = BM25Okapi(tokenized_corpus)
        bm25_bundle[cname] = {"bm25": bm25_obj, "docs": docs_meta}
        print(f"  Precomputed BM25 [{cname}]: {len(docs_meta)} clean docs", flush=True)

    with open(RAG_V2_DIR / "bm25_precomputed.pkl", "wb") as f:
        pickle.dump(bm25_bundle, f, protocol=pickle.HIGHEST_PROTOCOL)

    with open(RAG_V2_DIR / "exact_ref_index.pkl", "wb") as f:
        pickle.dump({"by_act": dict(exact_by_act), "by_col": dict(exact_by_col)}, f, protocol=pickle.HIGHEST_PROTOCOL)

    audit_stats["build_time_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    audit_stats["exact_act_section_keys"] = len(exact_by_act)
    (RAG_V2_DIR / "kb_audit_report.json").write_text(json.dumps(audit_stats, indent=2), encoding="utf-8")
    print(f"Saved RAG-v2 caches in {audit_stats['build_time_ms']}ms -> {RAG_V2_DIR}")


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def build_chroma_v2(records_by_col: dict[str, list[dict]], include_sc: bool = True):
    """Build a NEW versioned ChromaDB collection using consistent gemini-embedding-001 (768d L2-norm)."""
    import chromadb
    from chromadb.config import Settings

    key = os.getenv("GOOGLE_API_KEY", "").strip()
    model = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001").strip() or "gemini-embedding-001"
    if not key:
        raise RuntimeError("GOOGLE_API_KEY required to build chroma_v2 embeddings.")

    # Embed all clean statutes + 2024 SC Chroma chunks (keep under ~5,000 total for fast, verifiable migration)
    target_cols = ["constitution", "bns", "bnss", "bsa", "central_acts"]
    if include_sc:
        target_cols.append("supreme_court")

    to_embed: list[dict] = []
    for cname in target_cols:
        for r in records_by_col.get(cname, []):
            # Skip un-updated historical 1950 SCR BM25-only chunks if huge (28k) — keep 2024 INSC SC (2,911)
            if r["document_version"] == "scr_1950_1978":
                continue
            to_embed.append(r)

    print(f"Estimated embedding batches: {math.ceil(len(to_embed)/100)} requests ({len(to_embed)} clean docs)", flush=True)

    CHROMA_V2_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_V2_DIR), settings=Settings(anonymized_telemetry=False))
    # Use cosine distance cleanly on L2-normalized vectors
    coll = client.get_or_create_collection(name="lexai_v2_core", metadata={"hnsw:space": "cosine"})
    existing_ids = set(coll.get(include=[])["ids"]) if coll.count() > 0 else set()

    pending = [r for r in to_embed if r["chunk_id"] not in existing_ids]
    print(f"Already embedded: {len(existing_ids)}, pending: {len(pending)}", flush=True)
    if not pending:
        return

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents?key={key}"
    batch_size = 100
    t0 = time.perf_counter()
    for i in range(0, len(pending), batch_size):
        batch = pending[i:i + batch_size]
        reqs = [
            {
                "model": f"models/{model}",
                "content": {"parts": [{"text": f"{r['act_name']}\n{r['content'][:3000]}"}]},
                "taskType": "RETRIEVAL_DOCUMENT",
                "outputDimensionality": 768,
            }
            for r in batch
        ]
        resp = httpx.post(url, json={"requests": reqs}, timeout=45.0)
        if resp.status_code != 200:
            raise RuntimeError(f"batchEmbedContents HTTP {resp.status_code}: {resp.text[:250]}")
        embs = [_l2_normalize(e["values"]) for e in resp.json()["embeddings"]]

        coll.upsert(
            ids=[r["chunk_id"] for r in batch],
            embeddings=embs,
            documents=[r["content"] for r in batch],
            metadatas=[
                {
                    "collection": r["collection"],
                    "canonical_act": r["canonical_act"],
                    "act_name": r["act_name"],
                    "act_year": int(r["act_year"]) if r["act_year"] else 0,
                    "section_numbers": ",".join(r["section_numbers"][:8]),
                    "article_numbers": ",".join(r["article_numbers"][:8]),
                    "source_title": r["source_title"],
                    "document_type": r["document_type"],
                    "authority_rank": int(r["authority_rank"]),
                }
                for r in batch
            ],
        )
        print(f"  Embedded {min(i + batch_size, len(pending))}/{len(pending)} ({time.perf_counter()-t0:.1f}s)", flush=True)
        time.sleep(0.25)

    print(f"Completed chroma_v2 migration: {coll.count()} total vectors in {CHROMA_V2_DIR}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--embed-v2", action="store_true", help="Also build separate chroma_v2 collection via gemini-embedding-001")
    args = parser.parse_args()

    recs, stats = load_clean_records()
    build_precomputed_caches(recs, stats)
    if args.embed_v2:
        build_chroma_v2(recs)
