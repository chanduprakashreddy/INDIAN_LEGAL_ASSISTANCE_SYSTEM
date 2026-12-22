"""Advanced Intelligent Document Comparison Engine (Module 3) for LexAI.

Provides:
  - Multi-format structural extraction via document_shared (PDF, DOCX, Image, Text)
  - Moved / reordered section detection (prevents false delete+add on reordered clauses)
  - Word-level inline diff tokens for highlighted original vs modified comparison
  - Structured table-by-table cell comparison (PDF & DOCX tables)
  - Visual alignment registration (phase correlation) before Image / PDF visual diffing
  - Page-level A <-> B mapping and legal significance classification
  - Downloadable Markdown comparison report & grounded AI legal interpretation
"""

from __future__ import annotations

import difflib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import cv2
import fitz  # PyMuPDF
import numpy as np

from document_image_processing import load_image, save_image
from document_pipeline import ENHANCED_DIR, validate_uploaded_file
from document_shared import extract_rich_document_context
from llm import complete_text


def _file_url(job_id: str, filename: str) -> str:
    return f"/api/document-intelligence/files/{job_id}/{filename}"


# ── Inline Word Diff & Moved Section Helpers ────────────────────

def _word_diff_tokens(a: str, b: str) -> list[dict[str, str]]:
    """Compute word-level inline diff tokens for highlighted UI rendering."""
    tokens_a = re.findall(r"\S+\s*", a)
    tokens_b = re.findall(r"\S+\s*", b)
    sm = difflib.SequenceMatcher(None, tokens_a, tokens_b)
    out: list[dict[str, str]] = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out.append({"op": "equal", "text": "".join(tokens_a[i1:i2])})
        elif op == "delete":
            out.append({"op": "delete", "text": "".join(tokens_a[i1:i2])})
        elif op == "insert":
            out.append({"op": "insert", "text": "".join(tokens_b[j1:j2])})
        elif op == "replace":
            out.append({"op": "delete", "text": "".join(tokens_a[i1:i2])})
            out.append({"op": "insert", "text": "".join(tokens_b[j1:j2])})
    return out


def _categorize_and_score_change(original: str, modified: str) -> tuple[str, str, str]:
    """Classify legal category, significance, and human explanation."""
    if original and modified and " ".join(original.split()) == " ".join(modified.split()):
        return "formatting_only", "low", "Whitespace or line-wrap formatting difference only."

    combined = f"{original} {modified}".lower()
    if any(w in combined for w in ("rs.", "₹", "rupee", "inr", "amount", "price", "fee", "deposit", "penalty", "damages")):
        return "amount_change", "high", "Financial / monetary amount modified."
    if any(w in combined for w in ("date", "dated", "deadline", "within ", "days", "months", "years")):
        return "date_change", "high", "Timeline, date, or compliance deadline altered."
    if ("shall" in original.lower() and "may" in modified.lower()) or ("may" in original.lower() and "shall" in modified.lower()):
        return "obligation_change", "high", "Modal verb shifted between mandatory ('shall') and discretionary ('may')."
    if any(w in combined for w in ("shall", "must", "obligat", "liable", "liability", "indemnif", "warrant")):
        return "obligation_change", "high", "Contractual obligation or liability clause changed."
    if any(w in combined for w in ("terminat", "cancel", "revoke", "breach", "default")):
        return "termination_change", "high", "Termination or breach provision changed."
    if any(w in combined for w in ("jurisdiction", "arbitrat", "court", "confidential", "nda")):
        return "legal_clause_change", "high", "Jurisdiction, dispute resolution, or confidentiality term changed."
    if any(w in combined for w in ("party", "parties", "between", "lessor", "lessee", "section", "act")):
        return "party_or_statute_change", "high", "Party identity or statutory reference changed."
    if any(w in combined for w in ("clause", "article", "provision", "sub-clause")):
        return "clause_change", "medium", "Clause wording changed."
    return "content_change", "medium", "Substantive wording changed."


def _build_page_tagged_lines(pages: list[dict[str, Any]]) -> list[tuple[int, str]]:
    tagged: list[tuple[int, str]] = []
    for p in pages:
        pnum = int(p.get("page_number", 1))
        for raw_ln in (p.get("text") or "").splitlines():
            s = raw_ln.strip()
            if s:
                tagged.append((pnum, s))
    return tagged


def _extract_structured_changes(
    tagged1: list[tuple[int, str]],
    tagged2: list[tuple[int, str]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Compute diff, detect moved/reordered blocks, and build word-level tokens."""
    lines1 = [t[1] for t in tagged1]
    lines2 = [t[1] for t in tagged2]

    matcher = difflib.SequenceMatcher(None, lines1, lines2)
    raw_deletes: list[dict[str, Any]] = []
    raw_inserts: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []

    counts = {"added": 0, "removed": 0, "modified": 0, "moved": 0, "formatting_only": 0, "unchanged": 0}

    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            counts["unchanged"] += (i2 - i1)
            continue

        page_a = tagged1[i1][0] if i1 < len(tagged1) else (tagged1[-1][0] if tagged1 else 1)
        page_b = tagged2[j1][0] if j1 < len(tagged2) else (tagged2[-1][0] if tagged2 else 1)
        orig = "\n".join(lines1[i1:i2]).strip()
        mod = "\n".join(lines2[j1:j2]).strip()

        if op == "delete":
            raw_deletes.append({"i1": i1, "i2": i2, "page_a": page_a, "page_b": page_b, "text": orig, "used": False})
        elif op == "insert":
            raw_inserts.append({"j1": j1, "j2": j2, "page_a": page_a, "page_b": page_b, "text": mod, "used": False})
        elif op == "replace":
            block_sim = difflib.SequenceMatcher(None, orig, mod).ratio()
            if block_sim < 0.50 and ((i2 - i1) > 1 or (j2 - j1) > 1):
                for k in range(i1, i2):
                    line_txt = lines1[k].strip()
                    if line_txt:
                        raw_deletes.append({"i1": k, "i2": k + 1, "page_a": tagged1[k][0], "page_b": page_b, "text": line_txt, "used": False})
                for k in range(j1, j2):
                    line_txt = lines2[k].strip()
                    if line_txt:
                        raw_inserts.append({"j1": k, "j2": k + 1, "page_a": page_a, "page_b": tagged2[k][0], "text": line_txt, "used": False})
                continue
            cat, sig, reason = _categorize_and_score_change(orig, mod)
            if cat == "formatting_only":
                counts["formatting_only"] += 1
            else:
                counts["modified"] += 1
            changes.append({
                "type": "modified",
                "category": cat,
                "significance": sig,
                "page_a": page_a,
                "page_b": page_b,
                "location": f"Doc A P.{page_a} L.{i1 + 1} ↔ Doc B P.{page_b} L.{j1 + 1}",
                "description": f"Modified: {reason}",
                "original": orig[:600],
                "modified": mod[:600],
                "inline_diff": _word_diff_tokens(orig[:600], mod[:600]),
            })

    # Stage 1: Match moved / reordered blocks among deletes & inserts
    def _match_moves(del_list: list[dict[str, Any]], ins_list: list[dict[str, Any]]) -> None:
        for d in del_list:
            if d["used"] or len(d["text"]) < 25:
                continue
            best_ins = None
            best_ratio = 0.0
            for ins in ins_list:
                if ins["used"] or len(ins["text"]) < 25:
                    continue
                ratio = difflib.SequenceMatcher(None, d["text"], ins["text"]).ratio()
                if ratio >= 0.80 and ratio > best_ratio:
                    best_ratio = ratio
                    best_ins = ins
            if best_ins is not None:
                d["used"] = True
                best_ins["used"] = True
                counts["moved"] += 1
                changes.append({
                    "type": "moved",
                    "category": "reordered_section",
                    "significance": "low" if best_ratio > 0.98 else "medium",
                    "page_a": d["page_a"],
                    "page_b": best_ins["page_b"],
                    "location": f"Moved from Doc A P.{d['page_a']} L.{d['i1'] + 1} → Doc B P.{best_ins['page_b']} L.{best_ins['j1'] + 1}",
                    "description": f"Section reordered ({round(best_ratio * 100)}% text match).",
                    "original": d["text"][:600],
                    "modified": best_ins["text"][:600],
                    "inline_diff": _word_diff_tokens(d["text"][:600], best_ins["text"][:600]) if best_ratio < 0.99 else [],
                })

    _match_moves(raw_deletes, raw_inserts)

    # Stage 2: Expand any leftover multi-line delete/insert blocks into per-line items and match moved lines
    expanded_dels: list[dict[str, Any]] = []
    for d in raw_deletes:
        if d["used"]:
            continue
        if (d["i2"] - d["i1"]) > 1:
            for k in range(d["i1"], d["i2"]):
                lt = lines1[k].strip()
                if lt:
                    expanded_dels.append({"i1": k, "i2": k + 1, "page_a": tagged1[k][0], "page_b": d["page_b"], "text": lt, "used": False})
        else:
            expanded_dels.append(d)

    expanded_ins: list[dict[str, Any]] = []
    for ins in raw_inserts:
        if ins["used"]:
            continue
        if (ins["j2"] - ins["j1"]) > 1:
            for k in range(ins["j1"], ins["j2"]):
                lt = lines2[k].strip()
                if lt:
                    expanded_ins.append({"j1": k, "j2": k + 1, "page_a": ins["page_a"], "page_b": tagged2[k][0], "text": lt, "used": False})
        else:
            expanded_ins.append(ins)

    _match_moves(expanded_dels, expanded_ins)

    for d in expanded_dels:
        if d["used"]:
            continue
        cat, sig, reason = _categorize_and_score_change(d["text"], "")
        counts["removed"] += 1
        changes.append({
            "type": "removed",
            "category": cat,
            "significance": sig,
            "page_a": d["page_a"],
            "page_b": d["page_b"],
            "location": f"Doc A P.{d['page_a']} L.{d['i1'] + 1}",
            "description": f"Removed ({reason}): {d['text'][:160]}",
            "original": d["text"][:600],
            "modified": "",
            "inline_diff": [{"op": "delete", "text": d["text"][:600]}],
        })

    for ins in expanded_ins:
        if ins["used"]:
            continue
        cat, sig, reason = _categorize_and_score_change("", ins["text"])
        counts["added"] += 1
        changes.append({
            "type": "added",
            "category": cat,
            "significance": sig,
            "page_a": ins["page_a"],
            "page_b": ins["page_b"],
            "location": f"Doc B P.{ins['page_b']} L.{ins['j1'] + 1}",
            "description": f"Added ({reason}): {ins['text'][:160]}",
            "original": "",
            "modified": ins["text"][:600],
            "inline_diff": [{"op": "insert", "text": ins["text"][:600]}],
        })

    return changes[:80], counts


def _extract_changes(text1: str, text2: str) -> list[dict[str, Any]]:
    """Backward-compatible helper delegating plain text diffs to `_extract_structured_changes`."""
    t1 = [(1, ln.strip()) for ln in text1.splitlines() if ln.strip()]
    t2 = [(1, ln.strip()) for ln in text2.splitlines() if ln.strip()]
    changes, _ = _extract_structured_changes(t1, t2)
    return changes


# ── Structured Table Comparison ─────────────────────────────────

def _compare_tables(
    tables1: list[dict[str, Any]],
    tables2: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compare extracted tables cell-by-cell."""
    table_diffs: list[dict[str, Any]] = []
    max_tables = max(len(tables1), len(tables2))
    for t_idx in range(min(max_tables, 10)):
        rows1 = tables1[t_idx]["rows"] if t_idx < len(tables1) else []
        rows2 = tables2[t_idx]["rows"] if t_idx < len(tables2) else []
        page_a = tables1[t_idx]["page"] if t_idx < len(tables1) else None
        page_b = tables2[t_idx]["page"] if t_idx < len(tables2) else None

        max_rows = max(len(rows1), len(rows2))
        for r in range(min(max_rows, 50)):
            r1 = rows1[r] if r < len(rows1) else []
            r2 = rows2[r] if r < len(rows2) else []
            for c in range(max(len(r1), len(r2))):
                v1 = r1[c] if c < len(r1) else ""
                v2 = r2[c] if c < len(r2) else ""
                if v1 != v2:
                    table_diffs.append({
                        "table_index": t_idx + 1,
                        "page_a": page_a,
                        "page_b": page_b,
                        "row": r + 1,
                        "col": c + 1,
                        "original": v1,
                        "modified": v2,
                        "type": "added" if not v1 else ("removed" if not v2 else "modified"),
                    })
    return table_diffs[:40]


# ── Visual Registration & Diffing ───────────────────────────────

def _align_and_compare_images(img1: np.ndarray, img2: np.ndarray) -> dict[str, Any]:
    """Align img2 to img1 via phase correlation to absorb minor scan shifts,
    then compute SSIM and a significant-pixel visual diff overlay."""
    h1, w1 = img1.shape[:2]
    h2, w2 = img2.shape[:2]
    img2_resized = cv2.resize(img2, (w1, h1), interpolation=cv2.INTER_AREA) if (w1, h1) != (w2, h2) else img2.copy()

    g1 = cv2.cvtColor(img1, cv2.COLOR_BGR2GRAY).astype(np.float32)
    g2 = cv2.cvtColor(img2_resized, cv2.COLOR_BGR2GRAY).astype(np.float32)

    # Phase correlation translation registration (safe up to 5% frame shift)
    shift_applied = (0.0, 0.0)
    try:
        (dx, dy), resp = cv2.phaseCorrelate(g1, g2)
        if resp > 0.25 and (0.4 < abs(dx) < w1 * 0.06 or 0.4 < abs(dy) < h1 * 0.06):
            M = np.float32([[1, 0, -dx], [0, 1, -dy]])
            img2_resized = cv2.warpAffine(img2_resized, M, (w1, h1), borderMode=cv2.BORDER_REPLICATE)
            g2 = cv2.cvtColor(img2_resized, cv2.COLOR_BGR2GRAY).astype(np.float32)
            shift_applied = (round(float(dx), 1), round(float(dy), 1))
    except Exception:
        pass

    g1_64, g2_64 = g1.astype(np.float64), g2.astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu1 = cv2.GaussianBlur(g1_64, (11, 11), 1.5)
    mu2 = cv2.GaussianBlur(g2_64, (11, 11), 1.5)
    s1 = cv2.GaussianBlur(g1_64 * g1_64, (11, 11), 1.5) - mu1 * mu1
    s2 = cv2.GaussianBlur(g2_64 * g2_64, (11, 11), 1.5) - mu2 * mu2
    s12 = cv2.GaussianBlur(g1_64 * g2_64, (11, 11), 1.5) - mu1 * mu2
    ssim_map = ((2 * mu1 * mu2 + c1) * (2 * s12 + c2)) / ((mu1 * mu1 + mu2 * mu2 + c1) * (s1 + s2 + c2))
    ssim_score = round(float(np.clip(np.mean(ssim_map), 0.0, 1.0)), 4)

    # Suppress subtle JPEG/compression residuals (< 22) and tiny 1px edge jitter
    abs_diff = np.abs(g1_64 - g2_64)
    significant = cv2.morphologyEx((abs_diff > 22.0).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)) > 0
    changed_ratio = round(float(np.mean(significant)) * 100, 2)

    overlay = img1.copy()
    overlay[significant] = [35, 35, 235]
    visual_diff = cv2.addWeighted(img1, 0.55, overlay, 0.45, 0)

    return {
        "ssim_score": ssim_score,
        "changed_pixel_percentage": changed_ratio,
        "dimensions_1": f"{w1}×{h1}",
        "dimensions_2": f"{w2}×{h2}",
        "dimensions_match": (w1 == w2 and h1 == h2),
        "alignment_shift": shift_applied,
        "visual_diff_img": visual_diff,
    }


# ── AI Legal Semantic Comparison (Explicitly Labeled) ───────────

async def _analyse_changes_semantically(
    text1: str,
    text2: str,
    changes: list[dict[str, Any]],
    table_changes: list[dict[str, Any]],
    language: str,
) -> dict[str, str]:
    substantive = [c for c in changes if c.get("category") != "formatting_only"]
    if not substantive and not table_changes:
        return {
            "summary": "No meaningful differences detected.",
            "markdown": "No substantive textual, clause, or table differences were found between the two documents.",
        }

    from prompts import language_label
    lang = language_label(language)

    digest = "\n".join(
        f"{i}. [{ch['type'].upper()} | {ch['category']} | {ch['location']}] {ch['description']} "
        f"(Orig: '{ch['original'][:110]}' -> Mod: '{ch['modified'][:110]}')"
        for i, ch in enumerate(substantive[:18], 1)
    )
    if table_changes:
        digest += "\nTable cell changes:\n" + "\n".join(
            f"- Table {tc['table_index']} R{tc['row']}C{tc['col']}: '{tc['original']}' -> '{tc['modified']}'"
            for tc in table_changes[:8]
        )

    messages = [
        {"role": "system", "content": (
            "You are a legal document comparison analyst. Explain the substantive impact of these changes "
            "across rights, obligations, deadlines, financial exposure, termination, liability, and jurisdiction.\n"
            "Clearly treat your explanation as an AI-assisted interpretation, never as a binding legal verdict.\n"
            'Return ONLY valid JSON: {"summary": str, "significant_changes": [{"description": str, "significance": "low"|"medium"|"high", "implication": str}], "risk_assessment": str}'
        )},
        {"role": "user", "content": f"Analyse changes ({lang}):\n{digest}\n\nDoc1 excerpt:\n{text1[:1500]}\n\nDoc2 excerpt:\n{text2[:1500]}"},
    ]

    try:
        raw = await complete_text(messages)
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
        candidate = (fenced.group(1) if fenced else raw).strip()
        start, end = candidate.find("{"), candidate.rfind("}")
        if start != -1 and end != -1:
            parsed = json.loads(candidate[start:end + 1])
            summary = str(parsed.get("summary", ""))
            sig_lines = [
                f"- **[{str(c.get('significance', 'medium')).upper()}]** {c.get('description', '')} — *{c.get('implication', '')}*"
                for c in parsed.get("significant_changes", [])
                if isinstance(c, dict)
            ]
            risk = str(parsed.get("risk_assessment", ""))
            md_parts = [f"*(AI Interpretation)* {summary}"] if summary else []
            if sig_lines:
                md_parts.append("### Potential Legal & Financial Implications\n" + "\n".join(sig_lines))
            if risk:
                md_parts.append(f"### Overall Change Assessment\n{risk}")
            return {"summary": summary, "markdown": "\n\n".join(md_parts)}
    except Exception as exc:
        print(f"[compare] Optional semantic LLM analysis unavailable: {exc}")

    high_cnt = sum(1 for c in substantive if c.get("significance") == "high")
    return {
        "summary": f"Detected {len(substantive)} substantive change(s) ({high_cnt} high-significance) and {len(table_changes)} table difference(s).",
        "markdown": (
            f"Detected **{len(substantive)}** substantive change(s) (**{high_cnt}** high-significance) "
            f"and **{len(table_changes)}** table cell change(s). Review the highlighted line and table diffs above."
        ),
    }


def _write_comparison_report(
    result_dir: Path,
    filename1: str,
    filename2: str,
    summary: str,
    stats: dict[str, Any],
    changes: list[dict[str, Any]],
    table_changes: list[dict[str, Any]],
    semantic_md: str,
) -> str:
    lines = [
        "# Document Comparison Report",
        "",
        f"- **Document A:** {filename1}",
        f"- **Document B:** {filename2}",
        f"- **Similarity:** {stats.get('similarity_percentage', 0)}%",
        "",
        "## Summary",
        summary,
        "",
        "## Statistics",
        *[f"- **{k.replace('_', ' ').title()}:** {v}" for k, v in stats.items()],
        "",
        "## Detailed Changes",
    ]
    if not changes and not table_changes:
        lines.append("No meaningful differences detected.")
    else:
        for idx, ch in enumerate(changes, 1):
            lines.append(f"{idx}. **[{ch['type'].upper()} · {ch.get('significance', 'medium').upper()}]** ({ch.get('location', '')}) {ch['description']}")
            if ch.get("original"):
                lines.append(f"   - Original: `{ch['original'][:200]}`")
            if ch.get("modified"):
                lines.append(f"   - Modified: `{ch['modified'][:200]}`")
        if table_changes:
            lines.extend(["", "## Table Cell Differences"])
            for tc in table_changes:
                lines.append(f"- Table {tc['table_index']} Row {tc['row']} Col {tc['col']}: `{tc['original']}` → `{tc['modified']}`")
    if semantic_md:
        lines.extend(["", "## Semantic Legal Interpretation", semantic_md])

    p = result_dir / "comparison_report.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p.name


# ── Main Comparison Entry Point ─────────────────────────────────

async def compare_documents(
    file_path_1: str,
    mime_type_1: str,
    file_path_2: str,
    mime_type_2: str,
    language: str = "en",
    filename_1: str | None = None,
    filename_2: str | None = None,
) -> dict[str, Any]:
    """Compare two PDFs, DOCX files, Images, or mixed documents with structural,
    word-level, table-level, and visual alignment comparison."""
    t0 = time.perf_counter()
    val1 = validate_uploaded_file(file_path_1, mime_type_1)
    val2 = validate_uploaded_file(file_path_2, mime_type_2)

    cat1, cat2 = val1["category"], val2["category"]
    name1 = filename_1 or Path(file_path_1).name
    name2 = filename_2 or Path(file_path_2).name

    job_id = uuid.uuid4().hex[:12]
    result_dir = ENHANCED_DIR / f"cmp_{job_id}"
    result_dir.mkdir(parents=True, exist_ok=True)
    cmp_job_key = f"cmp_{job_id}"

    # ── Case 1: Image vs Image (aligned visual + optional OCR text diff) ──
    if cat1 == "image" and cat2 == "image":
        img1 = load_image(file_path_1)
        img2 = load_image(file_path_2)
        save_image(img1, result_dir / "doc1_preview.png")
        save_image(img2, result_dir / "doc2_preview.png")

        vis = _align_and_compare_images(img1, img2)
        save_image(vis["visual_diff_img"], result_dir / "visual_diff.png")

        changes: list[dict[str, Any]] = []
        if not vis["dimensions_match"]:
            changes.append({
                "type": "modified",
                "category": "dimensions",
                "significance": "low",
                "location": "Image Dimensions",
                "description": f"Image size changed from {vis['dimensions_1']} to {vis['dimensions_2']}",
                "original": vis["dimensions_1"],
                "modified": vis["dimensions_2"],
                "inline_diff": [],
            })

        identical = (val1["sha256"] == val2["sha256"]) or (
            vis["ssim_score"] >= 0.992 and vis["changed_pixel_percentage"] < 0.25 and vis["dimensions_match"]
        )
        if not identical and vis["changed_pixel_percentage"] >= 0.25:
            changes.append({
                "type": "modified",
                "category": "visual_content",
                "significance": "high" if vis["changed_pixel_percentage"] > 3.0 else "medium",
                "location": "Aligned Visual Frame",
                "description": (
                    f"{vis['changed_pixel_percentage']}% of pixels differ significantly after alignment "
                    f"(SSIM: {round(vis['ssim_score'] * 100, 1)}%, shift compensated: {vis['alignment_shift']})."
                ),
                "original": vis["dimensions_1"],
                "modified": vis["dimensions_2"],
                "inline_diff": [],
            })

        sim_score = 1.0 if identical else vis["ssim_score"]
        sim_pct = round(sim_score * 100, 1)
        summary = (
            "No meaningful differences detected."
            if identical
            else f"Aligned visual comparison shows {sim_pct}% structural similarity and {vis['changed_pixel_percentage']}% changed pixel area."
        )
        stats = {
            "similarity_percentage": sim_pct,
            "changed_pixel_percentage": vis["changed_pixel_percentage"],
            "alignment_shift_px": str(vis["alignment_shift"]),
            "lines_added": 0,
            "lines_removed": 0,
            "lines_modified": len(changes),
            "lines_moved": 0,
            "lines_unchanged": 1 if identical else 0,
            "table_changes": 0,
        }
        rep_name = _write_comparison_report(result_dir, name1, name2, summary, stats, changes, [], summary)

        return {
            "success": True,
            "job_id": job_id,
            "status": "completed",
            "identical": identical,
            "comparison_type": "image",
            "summary": summary,
            "similarity_score": sim_score,
            "similarity_percentage": sim_pct,
            "changes": changes,
            "table_changes": [],
            "semantic_analysis": summary,
            "statistics": stats,
            "doc1_preview": "",
            "doc2_preview": "",
            "doc1_preview_url": _file_url(cmp_job_key, "doc1_preview.png"),
            "doc2_preview_url": _file_url(cmp_job_key, "doc2_preview.png"),
            "visual_diff_url": _file_url(cmp_job_key, "visual_diff.png"),
            "report_download_url": _file_url(cmp_job_key, rep_name),
            "page_differences": [],
            "duration_ms": round((time.perf_counter() - t0) * 1000),
        }

    # ── Case 2: PDF / DOCX / Text / Mixed Comparison ─────────────
    ctx1 = await extract_rich_document_context(file_path_1, mime_type_1, name1, render_previews=False)
    ctx2 = await extract_rich_document_context(file_path_2, mime_type_2, name2, render_previews=False)

    text1, text2 = ctx1["full_text"], ctx2["full_text"]
    if not text1.strip():
        raise ValueError(f"Could not extract readable text from '{name1}'.")
    if not text2.strip():
        raise ValueError(f"Could not extract readable text from '{name2}'.")

    tagged1 = _build_page_tagged_lines(ctx1["pages"])
    tagged2 = _build_page_tagged_lines(ctx2["pages"])
    changes, counts = _extract_structured_changes(tagged1, tagged2)
    table_changes = _compare_tables(ctx1.get("tables", []), ctx2.get("tables", []))

    # PDF visual page previews & aligned visual diff on page 1
    doc1_preview_url: Optional[str] = None
    doc2_preview_url: Optional[str] = None
    visual_diff_url: Optional[str] = None
    page_differences: list[dict[str, Any]] = []

    if cat1 == "pdf":
        d1 = fitz.open(file_path_1)
        (result_dir / "doc1_page1.png").write_bytes(d1[0].get_pixmap(matrix=fitz.Matrix(120 / 72.0, 120 / 72.0)).tobytes("png"))
        doc1_preview_url = _file_url(cmp_job_key, "doc1_page1.png")
        d1.close()
    if cat2 == "pdf":
        d2 = fitz.open(file_path_2)
        (result_dir / "doc2_page1.png").write_bytes(d2[0].get_pixmap(matrix=fitz.Matrix(120 / 72.0, 120 / 72.0)).tobytes("png"))
        doc2_preview_url = _file_url(cmp_job_key, "doc2_page1.png")
        d2.close()

    if cat1 == "pdf" and cat2 == "pdf":
        img1_p1 = load_image(result_dir / "doc1_page1.png")
        img2_p1 = load_image(result_dir / "doc2_page1.png")
        vis_p1 = _align_and_compare_images(img1_p1, img2_p1)
        save_image(vis_p1["visual_diff_img"], result_dir / "visual_diff.png")
        visual_diff_url = _file_url(cmp_job_key, "visual_diff.png")

        p1_list = ctx1["pages"]
        p2_list = ctx2["pages"]
        for idx in range(max(len(p1_list), len(p2_list))):
            t_a = p1_list[idx]["text"] if idx < len(p1_list) else ""
            t_b = p2_list[idx]["text"] if idx < len(p2_list) else ""
            ratio = round(difflib.SequenceMatcher(None, t_a, t_b).ratio(), 4)
            page_differences.append({
                "page_number": idx + 1,
                "status": "unchanged" if t_a.strip() == t_b.strip() else "modified",
                "similarity_score": ratio,
            })

    substantive_changes = [c for c in changes if c.get("category") != "formatting_only"]
    identical = (val1["sha256"] == val2["sha256"]) or (len(substantive_changes) == 0 and len(table_changes) == 0)

    sim_score = 1.0 if identical else round(difflib.SequenceMatcher(None, text1, text2).ratio(), 4)
    sim_pct = round(sim_score * 100, 1)

    semantic = await _analyse_changes_semantically(text1, text2, changes, table_changes, language)
    summary = (
        "No meaningful differences detected."
        if identical
        else (semantic.get("summary") or f"Found {len(substantive_changes)} difference(s) and {len(table_changes)} table change(s).")
    )

    stats = {
        "similarity_percentage": sim_pct,
        "lines_added": counts["added"],
        "lines_removed": counts["removed"],
        "lines_modified": counts["modified"],
        "lines_moved": counts["moved"],
        "formatting_only": counts["formatting_only"],
        "lines_unchanged": counts["unchanged"],
        "table_changes": len(table_changes),
        "total_pages_doc1": ctx1["structure"].get("page_count", 1),
        "total_pages_doc2": ctx2["structure"].get("page_count", 1),
    }

    rep_name = _write_comparison_report(
        result_dir, name1, name2, summary, stats, changes, table_changes, semantic.get("markdown", summary)
    )

    return {
        "success": True,
        "job_id": job_id,
        "status": "completed",
        "identical": identical,
        "comparison_type": f"{cat1}_vs_{cat2}",
        "summary": summary,
        "similarity_score": sim_score,
        "similarity_percentage": sim_pct,
        "changes": changes,
        "table_changes": table_changes,
        "semantic_analysis": semantic.get("markdown", summary),
        "statistics": stats,
        "doc1_preview": text1[:4000],
        "doc2_preview": text2[:4000],
        "doc1_preview_url": doc1_preview_url,
        "doc2_preview_url": doc2_preview_url,
        "visual_diff_url": visual_diff_url,
        "report_download_url": _file_url(cmp_job_key, rep_name),
        "page_differences": page_differences,
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }
