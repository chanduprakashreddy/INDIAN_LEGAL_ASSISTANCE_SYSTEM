"""Advanced Intelligent Document Analysis Engine (Module 1) for LexAI.

Combines deterministic multi-format structural/entity/clause/inconsistency
inspection, optional RAG statute linking (kept strictly separate from document
facts), and LLM deep legal interpretation into a unified structured report.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from document_pipeline import ENHANCED_DIR
from document_shared import extract_rich_document_context
from llm import analyze_document_with_file, complete_text
from retrieval import retrieve_context


def _write_analysis_report(
    result_dir: Path,
    filename: str,
    report: dict[str, Any],
) -> str:
    """Write a structured Markdown analysis report to disk."""
    lines = [
        f"# Legal Document Intelligence Report: {filename}",
        "",
        f"- **Document Category:** {report.get('documentType', 'Legal Document')}",
        f"- **Pages:** {report.get('structure_summary', {}).get('page_count', 1)}",
        "",
        "## Executive Summary",
        str(report.get("executive_summary") or report.get("summary") or ""),
        "",
    ]
    if report.get("parties"):
        lines.extend(["## Parties & Entities", *[f"- {p}" for p in report["parties"]], ""])
    if report.get("obligations"):
        lines.extend(["## Key Obligations & Rights", *[f"- {o}" for o in report["obligations"]], ""])
    if report.get("dates"):
        lines.extend(["## Dates & Deadlines", *[f"- {d}" for d in report["dates"]], ""])
    if report.get("risks"):
        lines.extend(["## Risks & Observations", *[f"- {r}" for r in report["risks"]], ""])
    if report.get("nextSteps"):
        lines.extend(["## Recommended Next Steps", *[f"- {n}" for n in report["nextSteps"]], ""])
    if report.get("limitations"):
        lines.extend(["## Analysis Limitations", *[f"- {l}" for l in report["limitations"]], ""])

    out_path = result_dir / "analysis_report.md"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path.name


async def analyze_document_deep(
    file_path: str,
    mime_type: str,
    language: str = "en",
    original_filename: Optional[str] = None,
) -> dict[str, Any]:
    """Perform deep, multi-format document intelligence analysis on Image, PDF, DOCX, or TXT."""
    t0 = time.perf_counter()
    orig_name = original_filename or Path(file_path).name

    # 1. Unified cached structural + entity + metadata + table + preview extraction
    ctx = await extract_rich_document_context(
        file_path, mime_type, original_filename=orig_name, render_previews=True
    )

    category = ctx["category"]
    doc_type = ctx["document_category"]
    full_text = ctx["full_text"]
    entities = ctx["entities"]
    legal_clauses = ctx["legal_clauses"]
    det_inconsistencies = ctx["inconsistencies"]
    missing_elements = ctx["missing_elements"]

    job_id = uuid.uuid4().hex[:12]
    result_dir = ENHANCED_DIR / f"an_{job_id}"
    result_dir.mkdir(parents=True, exist_ok=True)

    # 2. Optional RAG linking for detected statutory provisions (strictly separated from doc content)
    rag_references: list[dict[str, Any]] = []
    statute_queries = [s["value"] for s in entities.get("statutes", [])[:3]]
    if statute_queries:
        try:
            rag_res = await retrieve_context(" ".join(statute_queries))
            rag_references = [
                {
                    "actName": c.actName,
                    "section": c.section,
                    "year": c.year,
                    "origin": c.origin,
                    "excerpt": c.excerpt[:350],
                    "sourceUrl": c.sourceUrl,
                }
                for c in rag_res.citations[:5]
            ]
        except Exception as exc:
            print(f"[analyze] Optional RAG lookup skipped: {exc}")

    # 3. AI Deep Reasoning (multimodal for image/scanned PDF, text-based for DOCX/digital PDF/TXT)
    ai_data: dict[str, Any] = {}
    ai_available = False
    limitations: list[str] = [
        "Automated document intelligence is informational guidance and not formal legal advice.",
    ]

    if ctx["unavailable_metadata"]:
        limitations.append(
            f"Unavailable embedded metadata fields: {', '.join(ctx['unavailable_metadata'])}."
        )

    try:
        # For scanned images/PDFs with thin local text, use multimodal Gemini directly
        if category in ("image", "pdf") and (ctx["structure"].get("is_scanned") or len(full_text.strip()) < 150):
            ai_data = await analyze_document_with_file(file_path, mime_type, language)
            ai_available = True
            if not full_text.strip() and ai_data.get("cleanedText"):
                full_text = ai_data["cleanedText"]
        if len(full_text.strip()) >= 40:
            deep_ai = await _run_deep_legal_reasoning(
                full_text, doc_type, ctx["structure"], language
            )
            ai_data = {**ai_data, **deep_ai}
            ai_available = True
    except Exception as exc:
        print(f"[analyze] AI deep reasoning unavailable (using deterministic fallback): {exc}")
        limitations.append(
            f"AI interpretation layer was unavailable ({type(exc).__name__}); report shows verified deterministic extraction, structure, entities, clauses, and inconsistencies."
        )

    # Merge deterministic entities + AI results cleanly without duplicating or inventing data
    parties = ai_data.get("parties") or []
    obligations = ai_data.get("obligations") or [
        f"[{c['clause_type']}] {c['excerpt'][:180]}" for c in legal_clauses
    ]
    dates_list = ai_data.get("dates") or [
        f"{d['value']} (Page {d['page']}): {d['context'][:90]}"
        for d in entities.get("dates", [])[:12]
    ]
    risks = ai_data.get("risks") or []
    next_steps = ai_data.get("nextSteps") or [
        "Verify key dates, monetary amounts, and party identities against original records.",
        *(
            [f"Review missing/incomplete item: {m}" for m in missing_elements[:3]]
            if missing_elements
            else []
        ),
    ]

    exec_summary = (
        ai_data.get("executive_summary")
        or ai_data.get("summary")
        or _build_deterministic_summary(orig_name, doc_type, ctx)
    )

    relationships = ai_data.get("relationships") or _build_deterministic_relationships(
        entities, legal_clauses
    )
    important_findings = ai_data.get("important_findings") or _build_deterministic_findings(
        ctx, entities, legal_clauses
    )
    all_inconsistencies = list(det_inconsistencies)
    for inc in ai_data.get("inconsistencies", []):
        if isinstance(inc, dict):
            all_inconsistencies.append(inc)

    # Recompute deterministic entities if multimodal OCR added new text
    if not entities.get("sections") and full_text.strip():
        from document_shared import extract_entities_and_sections
        entities = extract_entities_and_sections([{"page_number": 1, "text": full_text}])

    quality_desc = ai_data.get("quality") or (
        "Digitally structured text"
        if not ctx["structure"].get("is_scanned")
        else f"Scanned/image content ({ctx['structure'].get('page_count', 1)} page(s))"
    )

    report = {
        # Legacy DocumentAnalysis fields (100% compatible with chat.tsx & StoredDocument)
        "documentType": ai_data.get("documentType") or doc_type,
        "summary": exec_summary,
        "parties": parties,
        "obligations": obligations,
        "dates": dates_list,
        "risks": risks,
        "nextSteps": next_steps,
        "quality": quality_desc,
        "cleanedText": full_text or None,
        # Advanced Deep Intelligence fields
        "success": True,
        "ai_assisted": ai_available,
        "executive_summary": exec_summary,
        "document_identification": {
            "filename": orig_name,
            "category": ai_data.get("documentType") or doc_type,
            "format": ctx["metadata"]["format"],
            "file_size_bytes": ctx["metadata"]["file_size_bytes"],
            "sha256": ctx["metadata"]["sha256"],
        },
        "metadata_analysis": {
            "present": ctx["metadata"],
            "unavailable": ctx["unavailable_metadata"],
        },
        "structure_summary": ctx["structure"],
        "sections": entities.get("sections", []),
        "entities": {
            "dates": entities.get("dates", []),
            "amounts": entities.get("amounts", []),
            "percentages": entities.get("percentages", []),
            "durations": entities.get("durations", []),
            "statutes": entities.get("statutes", []),
        },
        "tables": ctx["tables"][:10],
        "legal_clauses": legal_clauses,
        "relationships": relationships,
        "inconsistencies": all_inconsistencies,
        "completeness": {
            "missing_elements": missing_elements,
            "status": "Potential gaps noted" if missing_elements else "No obvious structural omissions detected",
        },
        "important_findings": important_findings,
        "rag_legal_references": rag_references,
        "limitations": limitations,
        "page_previews": [
            {
                "page_number": p["page_number"],
                "is_scanned": p["is_scanned"],
                "preview_url": p["preview_url"],
                "table_count": p["table_count"],
                "image_count": p["image_count"],
            }
            for p in ctx["pages"]
        ],
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }

    report_name = _write_analysis_report(result_dir, orig_name, report)
    report["report_download_url"] = f"/api/document-intelligence/files/an_{job_id}/{report_name}"
    return report


async def _run_deep_legal_reasoning(
    text: str,
    doc_category: str,
    structure: dict[str, Any],
    language: str,
) -> dict[str, Any]:
    """Structured LLM contextual & relationship understanding (never fabricates missing data)."""
    from prompts import language_label
    lang = language_label(language)

    messages = [
        {"role": "system", "content": (
            f"You are a senior Indian legal document intelligence analyst inspecting a '{doc_category}'.\n"
            "Analyze the extracted document text and return ONLY valid JSON with:\n"
            '"documentType" (string),\n'
            '"executive_summary" (string — 4-8 clear sentences covering purpose, parties, key terms, and status),\n'
            '"parties" (array of strings — parties & roles),\n'
            '"obligations" (array of strings — party + action + deadline + consequence),\n'
            '"dates" (array of strings — key dates & deadlines with context),\n'
            '"risks" (array of strings — specific legal/financial risks or penalties in text),\n'
            '"nextSteps" (array of strings — practical next verification/legal actions),\n'
            '"relationships" (array of {"source": str, "relation": str, "target": str, "page": int}),\n'
            '"important_findings" (array of {"title": str, "detail": str, "page": int, "evidence": str, "importance": "high"|"medium"|"low"}),\n'
            '"inconsistencies" (array of {"type": str, "severity": "low"|"medium"|"high", "description": str, "evidence": str, "explanation": str}).\n\n'
            "STRICT RULES:\n"
            "- Cite exact page numbers from '--- Page N ---' markers whenever present.\n"
            "- Ground every statement in the document text; never fabricate provisions or facts.\n"
            f"- Respond in {lang}."
        )},
        {"role": "user", "content": (
            f"Structure: {structure.get('page_count', 1)} page(s), {structure.get('table_count', 0)} table(s).\n\n"
            f"DOCUMENT CONTENT:\n{text[:14000]}"
        )},
    ]

    raw = await complete_text(messages)
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    candidate = (fenced.group(1) if fenced else raw).strip()
    start, end = candidate.find("{"), candidate.rfind("}")
    if start == -1 or end == -1:
        return {}
    parsed = json.loads(candidate[start:end + 1])
    if not isinstance(parsed, dict):
        return {}
    return parsed


def _build_deterministic_summary(filename: str, doc_category: str, ctx: dict[str, Any]) -> str:
    st = ctx["structure"]
    ent = ctx["entities"]
    return (
        f"'{filename}' is classified as a {doc_category} ({ctx['metadata']['format']}, "
        f"{st.get('page_count', 1)} page(s), {st.get('table_count', 0)} table(s), "
        f"{st.get('image_count', 0)} embedded image(s)). Extracted {len(ent.get('sections', []))} "
        f"section(s), {len(ent.get('dates', []))} date reference(s), {len(ent.get('amounts', []))} "
        f"monetary figure(s), and {len(ent.get('statutes', []))} statutory reference(s)."
    )


def _build_deterministic_relationships(
    entities: dict[str, Any],
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rels: list[dict[str, Any]] = []
    for amt in entities.get("amounts", [])[:4]:
        rels.append({
            "source": amt["value"],
            "relation": "referenced in financial context",
            "target": amt["context"][:100],
            "page": amt["page"],
        })
    for cl in clauses[:4]:
        rels.append({
            "source": cl["clause_type"],
            "relation": "governs",
            "target": cl["excerpt"][:100],
            "page": 1,
        })
    return rels


def _build_deterministic_findings(
    ctx: dict[str, Any],
    entities: dict[str, Any],
    clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for cl in clauses[:4]:
        findings.append({
            "title": f"{cl['clause_type']} detected",
            "detail": cl["excerpt"][:200],
            "page": 1,
            "evidence": cl["excerpt"][:120],
            "importance": "medium",
        })
    for amt in entities.get("amounts", [])[:3]:
        findings.append({
            "title": f"Monetary amount: {amt['value']}",
            "detail": amt["context"],
            "page": amt["page"],
            "evidence": amt["context"],
            "importance": "high",
        })
    for st in entities.get("statutes", [])[:3]:
        findings.append({
            "title": f"Statutory reference: {st['value']}",
            "detail": f"Legal provision cited on Page {st['page']}.",
            "page": st["page"],
            "evidence": st["value"],
            "importance": "medium",
        })
    if ctx["tables"]:
        findings.append({
            "title": f"Structured table data extracted ({len(ctx['tables'])} table(s))",
            "detail": f"First table on Page {ctx['tables'][0]['page']} contains {len(ctx['tables'][0]['rows'])} row(s).",
            "page": ctx["tables"][0]["page"],
            "evidence": " | ".join(ctx["tables"][0]["rows"][0])[:120] if ctx["tables"][0]["rows"] else "",
            "importance": "medium",
        })
    return findings
