"""Shared Document Intelligence Infrastructure for LexAI.

Provides reusable, cached capabilities across Analyze, Authenticity, and Compare:
  - File metadata & structural parsing (PDF with PyMuPDF tables/images, DOCX paragraphs/tables/headers, Image)
  - Deterministic entity, monetary amount, date, and Indian statute citation extraction
  - Document category classification & completeness heuristics
  - Page-level text/preview mapping & caching keyed by SHA-256
  - Grounded follow-up Q&A engine across Analyze, Authenticity, and Compare results
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

import cv2
import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ExifTags

from document_pipeline import ENHANCED_DIR, compute_sha256, inspect_pdf_content, validate_uploaded_file

# Bounded in-memory SHA-256 cache so repeated inspections on the same document avoid re-parsing
_CONTEXT_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_MAX_CACHE_ITEMS = 16


# ── Deterministic Entity & Legal Pattern Extractors ─────────────

_DATE_RE = re.compile(
    r"\b(?:\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)[,\s]+\d{4}"
    r"|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?[,\s]+\d{4})\b",
    re.IGNORECASE,
)

_MONEY_RE = re.compile(
    r"(?:(?:Rs\.?|INR|₹)\s*[\d,]+(?:\.\d{1,2})?(?:\s*(?:Lakhs?|Lacs?|Crores?|Thousand))?)"
    r"|(?:[\d,]+(?:\.\d{1,2})?\s*(?:Rupees|Lakhs?|Lacs?|Crores?))",
    re.IGNORECASE,
)

_PCT_RE = re.compile(r"\b\d+(?:\.\d+)?\s*%|\b\d+(?:\.\d+)?\s+percent\b", re.IGNORECASE)

_STATUTE_RE = re.compile(
    r"\b(?:Section|Sec\.?|S\.|Article|Art\.?|Order|Rule|Clause)\s+\d+[A-Za-z0-9\(\)\-]*"
    r"(?:\s+(?:of|under|r/w|read\s+with)\s+(?:the\s+)?[A-Z][A-Za-z0-9\s,&'\-]{3,65}(?:Act|Code|Constitution|Rules|Ordinance)(?:,?\s*\d{4})?)?",
    re.IGNORECASE,
)

_ACT_RE = re.compile(
    r"\b(?:Indian\s+Penal\s+Code|Bharatiya\s+Nyaya\s+Sanhita|Code\s+of\s+Criminal\s+Procedure|"
    r"Bharatiya\s+Nagarik\s+Suraksha\s+Sanhita|Bharatiya\s+Sakshya\s+Adhiniyam|"
    r"Indian\s+Evidence\s+Act|Indian\s+Contract\s+Act|Negotiable\s+Instruments\s+Act|"
    r"Transfer\s+of\s+Property\s+Act|Consumer\s+Protection\s+Act|Arbitration\s+and\s+Conciliation\s+Act|"
    r"Right\s+to\s+Information\s+Act|Code\s+of\s+Civil\s+Procedure|Constitution\s+of\s+India|"
    r"Information\s+Technology\s+Act|Companies\s+Act|Hindu\s+Marriage\s+Act|IPC|BNS|CrPC|BNSS|CPC)\b(?:\s*,?\s*\d{4})?",
    re.IGNORECASE,
)

_DURATION_RE = re.compile(
    r"\b\d+\s+(?:days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)


def classify_document_category(text: str, filename: str = "") -> str:
    """Heuristically classify legal document category from content & title."""
    sample = f"{filename}\n{text[:4000]}".lower()
    if any(k in sample for k in ("supreme court", "high court", "coram:", "appellant", "respondent", "judgment", "writ petition", "hon'ble")):
        return "Court Judgment / Order"
    if any(k in sample for k in ("first information report", "f.i.r", "police station", "under section", "accused")):
        return "FIR / Police Record"
    if any(k in sample for k in ("legal notice", "serve this notice", "cease and desist", "within 15 days", "demand notice")):
        return "Legal Notice"
    if any(k in sample for k in ("affidavit", "solemnly affirm", "deponent", "verification", "sworn before")):
        return "Affidavit / Sworn Statement"
    if any(k in sample for k in ("agreement", "hereby agree", "witnesseth", "lessor", "lessee", "landlord", "tenant", "indemnity", "confidentiality", "party of the first part")):
        return "Agreement / Contract"
    if any(k in sample for k in ("power of attorney", "lawful attorney", "constitute and appoint")):
        return "Power of Attorney"
    if any(k in sample for k in ("invoice", "balance sheet", "financial statement", "total amount", "gstin", "taxable")):
        return "Financial Document / Statement"
    if any(k in sample for k in ("aadhaar", "passport", "driving licence", "permanent account number", "pan card", "identity")):
        return "Identity / Official Certificate"
    return "General Legal Document"


def extract_entities_and_sections(pages: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract deterministic entities, numbers, provisions, and structured sections with page locations."""
    dates: list[dict[str, Any]] = []
    amounts: list[dict[str, Any]] = []
    percentages: list[dict[str, Any]] = []
    statutes: list[dict[str, Any]] = []
    durations: list[dict[str, Any]] = []
    sections: list[dict[str, Any]] = []

    seen_dates: set[tuple[str, int]] = set()
    seen_amounts: set[tuple[str, int]] = set()
    seen_statutes: set[tuple[str, int]] = set()

    for page in pages:
        pnum = int(page.get("page_number", 1))
        ptext = page.get("text", "") or ""
        if not ptext.strip():
            continue

        for m in _DATE_RE.finditer(ptext):
            val = " ".join(m.group(0).split())
            key = (val.lower(), pnum)
            if key not in seen_dates:
                seen_dates.add(key)
                ctx_start = max(0, m.start() - 40)
                ctx_end = min(len(ptext), m.end() + 40)
                dates.append({"value": val, "page": pnum, "context": " ".join(ptext[ctx_start:ctx_end].split())})

        for m in _MONEY_RE.finditer(ptext):
            val = " ".join(m.group(0).split())
            key = (val.lower(), pnum)
            if key not in seen_amounts:
                seen_amounts.add(key)
                ctx_start = max(0, m.start() - 45)
                ctx_end = min(len(ptext), m.end() + 45)
                amounts.append({"value": val, "page": pnum, "context": " ".join(ptext[ctx_start:ctx_end].split())})

        for m in _PCT_RE.finditer(ptext):
            val = m.group(0).strip()
            if len(percentages) < 25:
                percentages.append({"value": val, "page": pnum})

        for m in _DURATION_RE.finditer(ptext):
            val = m.group(0).strip()
            if len(durations) < 30:
                durations.append({"value": val, "page": pnum})

        for regex in (_STATUTE_RE, _ACT_RE):
            for m in regex.finditer(ptext):
                val = " ".join(m.group(0).split()).strip(" ,.")
                if len(val) < 4:
                    continue
                key = (val.lower(), pnum)
                if key not in seen_statutes:
                    seen_statutes.add(key)
                    statutes.append({"value": val, "page": pnum})

        # Split page into structured sections / numbered clauses / headings
        lines = [ln.strip() for ln in ptext.splitlines() if ln.strip()]
        cur_heading = f"Page {pnum} Overview"
        cur_lines: list[str] = []
        for ln in lines:
            is_heading = (
                ln.startswith("#")
                or re.match(r"^(?:CLAUSE|SECTION|ARTICLE|ANNEXURE|SCHEDULE|PART)\s+[A-Z0-9IVX]+", ln, re.IGNORECASE)
                or re.match(r"^\d+(?:\.\d+)*[\.\)]\s+[A-Z]", ln)
                or (ln.isupper() and 4 <= len(ln) <= 75)
            )
            if is_heading and cur_lines:
                sections.append({
                    "title": cur_heading[:90],
                    "page": pnum,
                    "excerpt": " ".join(cur_lines)[:500],
                    "word_count": len(" ".join(cur_lines).split()),
                })
                cur_heading = ln.lstrip("# ").strip()
                cur_lines = []
            elif is_heading and not cur_lines:
                cur_heading = ln.lstrip("# ").strip()
            else:
                cur_lines.append(ln)
        if cur_lines:
            sections.append({
                "title": cur_heading[:90],
                "page": pnum,
                "excerpt": " ".join(cur_lines)[:500],
                "word_count": len(" ".join(cur_lines).split()),
            })

    return {
        "dates": dates[:40],
        "amounts": amounts[:40],
        "percentages": percentages[:20],
        "durations": durations[:25],
        "statutes": statutes[:35],
        "sections": sections[:40],
    }


def detect_legal_clauses(text: str) -> list[dict[str, Any]]:
    """Detect presence and excerpts of standard Indian legal/contractual clauses."""
    clause_patterns = [
        ("Jurisdiction & Governing Law", r"(?:jurisdiction|governing\s+law|courts?\s+(?:at|in)\s+[A-Z][a-z]+|subject\s+to\s+the\s+exclusive)"),
        ("Dispute Resolution & Arbitration", r"(?:arbitration|arbitrator|mediation|conciliation|dispute\s+resolution)"),
        ("Termination & Notice Period", r"(?:terminat(?:e|ion)|revoke|cancel(?:lation)?|notice\s+period)"),
        ("Indemnity & Liability", r"(?:indemnif(?:y|ication)|hold\s+harmless|liabilit(?:y|ies)|damages)"),
        ("Confidentiality / NDA", r"(?:confidential(?:ity)?|non-disclosure|proprietary\s+information)"),
        ("Payment & Penalty / Interest", r"(?:payment|consideration|security\s+deposit|default|interest|penalty|late\s+fee)"),
        ("Force Majeure", r"(?:force\s+majeure|act\s+of\s+god)"),
    ]
    found: list[dict[str, Any]] = []
    for name, pat in clause_patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            s = max(0, m.start() - 60)
            e = min(len(text), m.end() + 140)
            found.append({
                "clause_type": name,
                "present": True,
                "excerpt": " ".join(text[s:e].split()),
            })
    return found


def detect_deterministic_inconsistencies(
    entities: dict[str, Any],
    doc_category: str,
    full_text: str,
) -> dict[str, Any]:
    """Identify numeric/date variations and missing standard sections without claiming fraud."""
    inconsistencies: list[dict[str, Any]] = []
    missing_elements: list[str] = []

    # Check if multiple distinct monetary amounts appear with no table/schedule context
    unique_money_vals = {a["value"].lower() for a in entities.get("amounts", [])}
    if len(unique_money_vals) >= 4:
        inconsistencies.append({
            "type": "multiple_monetary_values",
            "severity": "info",
            "description": f"Document references {len(unique_money_vals)} distinct monetary amounts across sections.",
            "evidence": ", ".join(a["value"] for a in entities["amounts"][:6]),
            "explanation": "Verify whether each amount corresponds to distinct charges (e.g. rent vs deposit vs penalty) rather than conflicting figures.",
        })

    # Check for conflicting repeated clause/section placeholders like [FILL] or ___
    placeholders = re.findall(r"\[[A-Z\s_]{3,35}\]|_{4,}", full_text)
    if placeholders:
        missing_elements.append(f"Unfilled template placeholder(s) found: {', '.join(list(dict.fromkeys(placeholders))[:5])}")

    lower = full_text.lower()
    if doc_category == "Agreement / Contract":
        if "signature" not in lower and "signed" not in lower and "witness" not in lower:
            missing_elements.append("No explicit signature / witness execution block text detected.")
        if not entities.get("dates"):
            missing_elements.append("No execution or effective date found in extracted text.")
        if not any(c["clause_type"] == "Dispute Resolution & Arbitration" for c in detect_legal_clauses(full_text)) and "jurisdiction" not in lower:
            missing_elements.append("No explicit Jurisdiction or Dispute Resolution clause detected.")
    elif doc_category == "Legal Notice":
        if not entities.get("dates"):
            missing_elements.append("No explicit notice date or compliance deadline detected.")
        if not entities.get("durations"):
            missing_elements.append("No specific compliance period (e.g., 15 days) detected.")
    elif doc_category == "Affidavit / Sworn Statement":
        if "verification" not in lower:
            missing_elements.append("No explicit 'Verification' paragraph text detected.")

    return {
        "inconsistencies": inconsistencies,
        "missing_elements": missing_elements,
    }


# ── Unified Rich Document Context Extractor (with SHA-256 cache) ─

async def extract_rich_document_context(
    file_path: str | Path,
    mime_type: str = "",
    original_filename: Optional[str] = None,
    render_previews: bool = True,
    max_pdf_pages: int = 30,
) -> dict[str, Any]:
    """Extract metadata, pages, tables, images, entities, and preview URLs from Image, PDF, DOCX, or TXT."""
    val = validate_uploaded_file(file_path, mime_type)
    sha256 = val["sha256"]
    orig_name = original_filename or Path(file_path).name

    cache_key = f"{sha256}:{int(render_previews)}"
    if cache_key in _CONTEXT_CACHE:
        _CONTEXT_CACHE.move_to_end(cache_key)
        return _CONTEXT_CACHE[cache_key]

    category = val["category"]
    job_id = uuid.uuid4().hex[:12]
    preview_dir = ENHANCED_DIR / f"ctx_{job_id}"
    if render_previews:
        preview_dir.mkdir(parents=True, exist_ok=True)

    metadata: dict[str, Any] = {
        "filename": orig_name,
        "format": val["actual_format"].upper(),
        "mime_type": mime_type or category,
        "file_size_bytes": val["size_bytes"],
        "sha256": sha256,
        "extension_mismatch": val["extension_mismatch"],
    }
    pages: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    structure_summary: dict[str, Any] = {
        "page_count": 1,
        "table_count": 0,
        "image_count": 0,
        "has_headers_footers": False,
        "is_scanned": False,
    }
    unavailable_metadata: list[str] = []

    if category == "pdf":
        pdf_info = inspect_pdf_content(file_path)
        doc = fitz.open(str(file_path))
        meta = doc.metadata or {}
        for k in ("title", "author", "subject", "creator", "producer", "creationDate", "modDate"):
            if meta.get(k):
                metadata[k] = meta[k]
            else:
                unavailable_metadata.append(k)
        metadata["is_encrypted"] = doc.is_encrypted

        total_pages = len(doc)
        proc_pages = min(total_pages, max_pdf_pages)
        img_count = 0
        scanned_count = 0

        for idx in range(proc_pages):
            pnum = idx + 1
            page = doc[idx]
            text = page.get_text("text").strip()
            p_imgs = page.get_images()
            img_count += len(p_imgs)
            is_scanned = len(text) < 40

            # Extract tables using PyMuPDF built-in table finder
            page_tables: list[list[list[str]]] = []
            try:
                finder = page.find_tables()
                for tbl in finder.tables:
                    rows = [[str(c or "").strip() for c in row] for row in tbl.extract()]
                    if rows:
                        page_tables.append(rows)
                        tables.append({"page": pnum, "rows": rows})
            except Exception:
                pass

            preview_url = None
            if render_previews:
                pix = page.get_pixmap(matrix=fitz.Matrix(135 / 72.0, 135 / 72.0))
                pname = f"page_{pnum:03d}.png"
                (preview_dir / pname).write_bytes(pix.tobytes("png"))
                preview_url = f"/api/document-intelligence/files/ctx_{job_id}/{pname}"

            if is_scanned:
                scanned_count += 1
                # Try Gemini OCR if API key configured (never fails whole parse if offline)
                try:
                    hi_pix = page.get_pixmap(matrix=fitz.Matrix(180 / 72.0, 180 / 72.0))
                    from document_ocr import ocr_image_with_gemini
                    ocr_res = await ocr_image_with_gemini(hi_pix.tobytes("png"), "image/png")
                    if ocr_res.get("text"):
                        text = ocr_res["text"]
                except Exception:
                    pass

            pages.append({
                "page_number": pnum,
                "text": text,
                "is_scanned": is_scanned,
                "image_count": len(p_imgs),
                "table_count": len(page_tables),
                "preview_url": preview_url,
            })

        doc.close()
        structure_summary.update({
            "page_count": total_pages,
            "table_count": len(tables),
            "image_count": img_count,
            "is_scanned": scanned_count > 0 and scanned_count >= proc_pages * 0.5,
            "pdf_kind": pdf_info["pdf_kind"],
        })

    elif category == "docx":
        import docx
        d = docx.Document(str(file_path))
        cp = d.core_properties
        for attr in ("title", "author", "last_modified_by", "subject", "created", "modified", "revision"):
            v = getattr(cp, attr, None)
            if v is not None and str(v).strip():
                metadata[attr] = str(v)
            else:
                unavailable_metadata.append(attr)

        blocks: list[str] = []
        for para in d.paragraphs:
            t = para.text.strip()
            if not t:
                continue
            sname = (para.style.name or "").lower() if para.style else ""
            blocks.append(f"## {t}" if "heading" in sname else t)

        headers_text: list[str] = []
        for sec in d.sections:
            for p in sec.header.paragraphs:
                if p.text.strip():
                    headers_text.append(p.text.strip())
            for p in sec.footer.paragraphs:
                if p.text.strip():
                    headers_text.append(p.text.strip())

        for t_idx, tbl in enumerate(d.tables, 1):
            rows = [[c.text.strip().replace("\n", " ") for c in row.cells] for row in tbl.rows]
            tables.append({"page": 1, "table_index": t_idx, "rows": rows})

        with zipfile.ZipFile(file_path, "r") as zf:
            media = [n for n in zf.namelist() if n.startswith("word/media/") and not n.endswith("/")]

        joined = "\n\n".join(blocks)
        if tables:
            tbl_text = "\n".join(" | ".join(r) for tbl in tables for r in tbl["rows"])
            joined = f"{joined}\n\n{tbl_text}".strip()

        pages.append({
            "page_number": 1,
            "text": joined,
            "is_scanned": False,
            "image_count": len(media),
            "table_count": len(tables),
            "preview_url": None,
        })
        structure_summary.update({
            "page_count": 1,
            "paragraph_count": len(blocks),
            "table_count": len(tables),
            "image_count": len(media),
            "has_headers_footers": len(headers_text) > 0,
            "headers_footers": headers_text[:6],
            "is_scanned": False,
        })

    elif category == "image":
        with Image.open(file_path) as im:
            metadata["width"] = im.width
            metadata["height"] = im.height
            metadata["color_mode"] = im.mode
            if "dpi" in im.info:
                metadata["dpi"] = str(im.info["dpi"])
            else:
                unavailable_metadata.append("dpi")
            exif = im.getexif()
            if exif:
                for tid, val_ex in exif.items():
                    tname = ExifTags.TAGS.get(tid, str(tid))
                    if tname in ("Software", "Make", "Model", "DateTime", "DateTimeOriginal"):
                        metadata[tname] = str(val_ex)
            preview_url = None
            if render_previews:
                im.convert("RGB").save(preview_dir / "page_001.png", format="PNG")
                preview_url = f"/api/document-intelligence/files/ctx_{job_id}/page_001.png"

        ocr_text = ""
        try:
            from document_ocr import extract_text_from_image
            ocr_out = await extract_text_from_image(str(file_path), mime_type or "image/png", enhance_first=False)
            ocr_text = ocr_out.get("best_text", "")
        except Exception:
            pass

        pages.append({
            "page_number": 1,
            "text": ocr_text,
            "is_scanned": True,
            "image_count": 1,
            "table_count": 0,
            "preview_url": preview_url,
        })
        structure_summary.update({
            "page_count": 1,
            "image_count": 1,
            "is_scanned": True,
        })

    else:
        txt = Path(file_path).read_text(encoding="utf-8", errors="replace")
        pages.append({
            "page_number": 1,
            "text": txt,
            "is_scanned": False,
            "image_count": 0,
            "table_count": 0,
            "preview_url": None,
        })

    full_text = "\n\n".join(
        f"--- Page {p['page_number']} ---\n{p['text']}" if len(pages) > 1 else p["text"]
        for p in pages if p.get("text")
    )
    doc_category = classify_document_category(full_text, orig_name)
    entities = extract_entities_and_sections(pages)
    legal_clauses = detect_legal_clauses(full_text)
    consistency = detect_deterministic_inconsistencies(entities, doc_category, full_text)

    ctx = {
        "category": category,
        "document_category": doc_category,
        "metadata": metadata,
        "unavailable_metadata": unavailable_metadata,
        "structure": structure_summary,
        "pages": pages,
        "tables": tables,
        "full_text": full_text,
        "entities": entities,
        "legal_clauses": legal_clauses,
        "inconsistencies": consistency["inconsistencies"],
        "missing_elements": consistency["missing_elements"],
    }

    _CONTEXT_CACHE[cache_key] = ctx
    if len(_CONTEXT_CACHE) > _MAX_CACHE_ITEMS:
        _CONTEXT_CACHE.popitem(last=False)
    return ctx


# ── Grounded Interactive Follow-Up Q&A ──────────────────────────

async def answer_grounded_followup(
    module: str,  # "analyze" | "authenticity" | "compare"
    question: str,
    context_payload: dict[str, Any],
    language: str = "en",
) -> str:
    """Answer a follow-up question strictly grounded in the extracted document context
    and analysis/authenticity/comparison findings, with deterministic offline fallback."""
    from llm import complete_text
    from prompts import language_label

    q = question.strip()
    if not q:
        return "Please enter a specific question about the results."

    lang = language_label(language)
    serialized = json_safe_compact(context_payload, max_chars=12000)

    messages = [
        {"role": "system", "content": (
            f"You are an expert legal document assistant answering a follow-up question about a {module.upper()} report.\n"
            "STRICT GROUNDING RULES:\n"
            "1. Answer ONLY from the provided document content, extracted metadata, checks, findings, or comparison differences.\n"
            "2. Always cite exact page numbers, finding numbers, check names, or section titles when available.\n"
            "3. Clearly distinguish observed facts from AI interpretations.\n"
            "4. If the requested information is not present in the provided report or document text, state that explicitly rather than inventing anything.\n"
            f"5. Respond concisely and clearly in {lang}."
        )},
        {"role": "user", "content": (
            f"REPORT & DOCUMENT DATA:\n{serialized}\n\n"
            f"USER QUESTION: {q}"
        )},
    ]

    try:
        return await complete_text(messages)
    except Exception:
        # Deterministic grounded fallback when LLM is offline/quota-exhausted
        return _deterministic_followup_answer(module, q, context_payload)


def json_safe_compact(obj: Any, max_chars: int = 12000) -> str:
    import json
    text = json.dumps(obj, default=str, ensure_ascii=False)
    return text[:max_chars]


def _deterministic_followup_answer(module: str, question: str, data: dict[str, Any]) -> str:
    """Provide accurate deterministic lookup when LLM network calls are unavailable."""
    ql = question.lower()
    lines: list[str] = [f"**Grounded Lookup ({module.title()} Report):**"]

    if module == "authenticity":
        if "signature" in ql or "cert" in ql:
            sig = data.get("signature_verification") or {}
            lines.append(f"- Digital signature check: {sig.get('summary', 'See Verification Checks.')}")
        if "hash" in ql or "sha" in ql or "metadata" in ql:
            info = data.get("document_info") or {}
            lines.append(f"- File: {info.get('filename', 'N/A')} | SHA-256: `{info.get('sha256', 'N/A')}`")
        findings = data.get("findings") or []
        if findings:
            lines.append(f"- Recorded findings ({len(findings)}):")
            for idx, f in enumerate(findings[:5], 1):
                lines.append(f"  {idx}. **[{f.get('severity', 'low').upper()}]** {f.get('description', '')} — {f.get('details', '')}")
        else:
            lines.append("- No anomalies were flagged in automated checks.")
        lines.append(f"- Status: {data.get('verification_status', 'Completed')}")
        return "\n".join(lines)

    if module == "compare":
        changes = data.get("changes") or []
        if data.get("identical"):
            return "The two documents showed **no meaningful differences**."
        lines.append(f"- Overall summary: {data.get('summary', '')}")
        lines.append(f"- Total detected changes: {len(changes)}")
        for idx, ch in enumerate(changes[:6], 1):
            lines.append(f"  {idx}. **[{ch.get('type', '').upper()}]** ({ch.get('location', '')}) {ch.get('description', '')}")
        return "\n".join(lines)

    # Analyze module fallback
    if "summary" in ql or "high" in ql or "risk" in ql:
        lines.append(f"- Summary: {data.get('summary', data.get('executive_summary', 'N/A'))}")
        for r in (data.get("risks") or [])[:5]:
            lines.append(f"  - Risk: {r}")
        return "\n".join(lines)
    if "date" in ql:
        return "Extracted dates: " + (", ".join(data.get("dates") or []) or "None found in extracted text.")
    if "part" in ql or "who" in ql:
        return "Identified parties/entities: " + (", ".join(data.get("parties") or []) or "None listed.")

    # Keyword match against document text / sections
    text = str(data.get("cleanedText") or data.get("full_text") or "")
    words = [w for w in re.findall(r"[a-zA-Z0-9]{4,}", ql)]
    matches: list[str] = []
    for para in text.split("\n\n"):
        if any(w in para.lower() for w in words):
            matches.append(para.strip()[:300])
        if len(matches) >= 3:
            break
    if matches:
        lines.append("Matching document excerpts:")
        for m in matches:
            lines.append(f"> {m}")
    else:
        lines.append(f"Executive summary: {data.get('summary', 'See full report sections.')}")
    return "\n".join(lines)
