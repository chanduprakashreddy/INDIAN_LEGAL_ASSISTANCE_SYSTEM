"""Document comparison service.

Supports comparing:
  - Two PDFs (page-by-page & full text diff)
  - Two DOCX files (paragraphs, headings, tables)
  - Two Images (dimensions, structural similarity, pixel diff, visual diff overlay)
  - Two text / mixed documents

Generates a downloadable Markdown comparison report and returns a unified
response matching the frontend CompareResult schema.
"""

from __future__ import annotations

import difflib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import cv2
import fitz  # PyMuPDF
import numpy as np

from document_image_processing import load_image, save_image
from document_ocr import extract_document_text
from document_pipeline import ENHANCED_DIR, validate_uploaded_file
from llm import complete_text


def _file_url(job_id: str, filename: str) -> str:
    return f"/api/document-intelligence/files/{job_id}/{filename}"


def _extract_docx_structured_text(file_path: str) -> str:
    """Extract headings, paragraphs, and table rows from DOCX preserving order."""
    import docx

    doc = docx.Document(file_path)
    lines: list[str] = []

    for para in doc.paragraphs:
        txt = para.text.strip()
        if not txt:
            continue
        style_name = (para.style.name or "").lower() if para.style else ""
        if "heading" in style_name:
            lines.append(f"## {txt}")
        else:
            lines.append(txt)

    for t_idx, table in enumerate(doc.tables, 1):
        lines.append(f"[Table {t_idx}]")
        for row in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            lines.append(" | ".join(cells))

    return "\n".join(lines)


def _compute_image_similarity(img1: np.ndarray, img2: np.ndarray) -> dict[str, Any]:
    """Compare two BGR images using dimensions, structural similarity, and pixel diff."""
    h1, w1 = img1.shape[:2]
    h2, w2 = img2.shape[:2]

    # Resize img2 to match img1 for pixel/SSIM comparison if dimensions differ
    target_w, target_h = w1, h1
    img2_resized = cv2.resize(img2, (target_w, target_h), interpolation=cv2.INTER_AREA) if (w1, h1) != (w2, h2) else img2

    g1 = cv2.cvtColor(img1, cv2.COLOR_BGR2GRAY).astype(np.float64)
    g2 = cv2.cvtColor(img2_resized, cv2.COLOR_BGR2GRAY).astype(np.float64)

    # SSIM-like structural similarity
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    mu1 = cv2.GaussianBlur(g1, (11, 11), 1.5)
    mu2 = cv2.GaussianBlur(g2, (11, 11), 1.5)
    mu1_sq, mu2_sq, mu1_mu2 = mu1 * mu1, mu2 * mu2, mu1 * mu2
    sigma1_sq = cv2.GaussianBlur(g1 * g1, (11, 11), 1.5) - mu1_sq
    sigma2_sq = cv2.GaussianBlur(g2 * g2, (11, 11), 1.5) - mu2_sq
    sigma12 = cv2.GaussianBlur(g1 * g2, (11, 11), 1.5) - mu1_mu2

    ssim_map = ((2 * mu1_mu2 + c1) * (2 * sigma12 + c2)) / ((mu1_sq + mu2_sq + c1) * (sigma1_sq + sigma2_sq + c2))
    ssim_score = float(np.clip(np.mean(ssim_map), 0.0, 1.0))

    # Ignore insignificant JPEG/encoding noise (< 18 intensity units)
    abs_diff = np.abs(g1 - g2)
    significant_mask = abs_diff > 18.0
    changed_ratio = float(np.mean(significant_mask))

    # Build visual diff overlay highlighting changed pixels in red
    overlay = img1.copy()
    overlay[significant_mask] = [40, 40, 235]  # BGR red highlight
    visual_diff = cv2.addWeighted(img1, 0.55, overlay, 0.45, 0)

    return {
        "ssim_score": round(ssim_score, 4),
        "changed_pixel_percentage": round(changed_ratio * 100, 2),
        "dimensions_1": f"{w1}×{h1}",
        "dimensions_2": f"{w2}×{h2}",
        "dimensions_match": (w1 == w2 and h1 == h2),
        "visual_diff_img": visual_diff,
    }


def _extract_changes(lines1: list[str], lines2: list[str]) -> list[dict[str, str]]:
    """Extract structured change descriptions from two line lists."""
    matcher = difflib.SequenceMatcher(None, lines1, lines2)
    changes: list[dict[str, str]] = []

    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue

        original = "\n".join(lines1[i1:i2]).strip()
        modified = "\n".join(lines2[j1:j2]).strip()

        if op == "insert":
            change_type = "added"
            desc = f"Added at line {j1 + 1}: {modified[:180]}"
        elif op == "delete":
            change_type = "removed"
            desc = f"Removed from lines {i1 + 1}–{i2}: {original[:180]}"
        else:
            change_type = "modified"
            desc = f"Modified lines {i1 + 1}–{i2}: '{original[:90]}' → '{modified[:90]}'"

        category = _categorize_change(original, modified)
        changes.append({
            "type": change_type,
            "category": category,
            "description": desc,
            "location": f"Lines {i1 + 1}-{i2}" if original else f"After line {i1}",
            "original": original[:500] if original else "",
            "modified": modified[:500] if modified else "",
        })

    return changes[:60]


def _categorize_change(original: str, modified: str) -> str:
    combined = (original + " " + modified).lower()
    if any(word in combined for word in ("rs.", "₹", "rupee", "amount", "price", "cost", "fee")):
        return "amount_change"
    if any(word in combined for word in ("date", "dated", "day of", "month", "year")):
        return "date_change"
    if any(word in combined for word in ("party", "parties", "between", "hereinafter")):
        return "party_change"
    if any(word in combined for word in ("shall", "must", "obligat", "require", "duty")):
        return "obligation_change"
    if any(word in combined for word in ("terminat", "cancel", "revoke", "end")):
        return "termination_change"
    if any(word in combined for word in ("clause", "section", "article", "provision")):
        return "clause_change"
    if original.strip().replace(" ", "") == modified.strip().replace(" ", ""):
        return "formatting_only"
    return "content_change"


async def _analyse_changes_semantically(
    text1: str,
    text2: str,
    changes: list[dict[str, str]],
    language: str,
) -> dict[str, Any]:
    """Use LLM to identify legally significant changes, with graceful fallback."""
    if not changes:
        return {
            "summary": "No meaningful differences detected.",
            "markdown": "No meaningful differences were found between the two documents.",
        }

    from prompts import language_label
    lang = language_label(language)

    change_summary = "\n".join(
        f"{i}. [{ch['type'].upper()}] ({ch['category']}) {ch['description']}"
        for i, ch in enumerate(changes[:20], 1)
    )

    messages = [
        {"role": "system", "content": (
            "You are a legal document comparison analyst. Analyse the differences between two documents "
            "and explain what changed, why it matters legally, and any potential risks.\n"
            'Return ONLY valid JSON: {"summary": str, "significant_changes": [{"description": str, "significance": "low"|"medium"|"high", "implication": str}], "risk_assessment": str}'
        )},
        {"role": "user", "content": (
            f"Compare these document versions ({lang}):\n\n"
            f"DOCUMENT 1 (excerpt):\n{text1[:2000]}\n\n"
            f"DOCUMENT 2 (excerpt):\n{text2[:2000]}\n\n"
            f"DETECTED CHANGES:\n{change_summary}"
        )},
    ]

    try:
        raw = await complete_text(messages)
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
        candidate = (fenced.group(1) if fenced else raw).strip()
        start, end = candidate.find("{"), candidate.rfind("}")
        if start != -1 and end != -1:
            parsed = json.loads(candidate[start:end + 1])
            summary = str(parsed.get("summary", ""))
            sig_lines = []
            for c in parsed.get("significant_changes", []):
                if isinstance(c, dict):
                    sig_lines.append(
                        f"- **[{str(c.get('significance', 'low')).upper()}]** {c.get('description', '')} — *{c.get('implication', '')}*"
                    )
            risk = str(parsed.get("risk_assessment", ""))
            md_parts = [summary] if summary else []
            if sig_lines:
                md_parts.append("### Significant Legal Changes\n" + "\n".join(sig_lines))
            if risk:
                md_parts.append(f"### Risk Assessment\n{risk}")
            return {"summary": summary, "markdown": "\n\n".join(md_parts)}
    except Exception as exc:
        print(f"[compare] Optional semantic LLM analysis unavailable: {exc}")

    # Deterministic fallback summary
    return {
        "summary": f"Detected {len(changes)} structural/text difference(s) across the two documents.",
        "markdown": f"Detected **{len(changes)}** difference(s) between the two documents. Review the highlighted changes list above.",
    }


def _write_comparison_report(
    result_dir: Path,
    filename1: str,
    filename2: str,
    summary: str,
    stats: dict[str, Any],
    changes: list[dict[str, str]],
    semantic_md: str,
) -> str:
    """Write a downloadable Markdown comparison report."""
    lines = [
        "# Document Comparison Report",
        "",
        f"- **Document 1:** {filename1}",
        f"- **Document 2:** {filename2}",
        f"- **Similarity:** {stats.get('similarity_percentage', 0)}%",
        "",
        "## Summary",
        summary,
        "",
        "## Statistics",
    ]
    for k, v in stats.items():
        lines.append(f"- **{k.replace('_', ' ').title()}:** {v}")
    lines.extend(["", "## Detected Changes"])
    if not changes:
        lines.append("No meaningful differences detected.")
    else:
        for idx, ch in enumerate(changes, 1):
            lines.append(f"{idx}. **[{ch['type'].upper()}] ({ch['category']})** {ch['description']}")
    if semantic_md:
        lines.extend(["", "## Analysis", semantic_md])

    report_path = result_dir / "comparison_report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path.name


async def compare_documents(
    file_path_1: str,
    mime_type_1: str,
    file_path_2: str,
    mime_type_2: str,
    language: str = "en",
    filename_1: str | None = None,
    filename_2: str | None = None,
) -> dict[str, Any]:
    """Compare two documents (PDF, DOCX, Image, or Text) and return full structured results."""
    t0 = time.perf_counter()
    val1 = validate_uploaded_file(file_path_1, mime_type_1)
    val2 = validate_uploaded_file(file_path_2, mime_type_2)

    cat1, cat2 = val1["category"], val2["category"]
    name1 = filename_1 or Path(file_path_1).name
    name2 = filename_2 or Path(file_path_2).name

    job_id = uuid.uuid4().hex[:12]
    result_dir = ENHANCED_DIR / job_id
    result_dir.mkdir(parents=True, exist_ok=True)

    # ── Case 1: Image vs Image comparison ────────────────────────
    if cat1 == "image" and cat2 == "image":
        img1 = load_image(file_path_1)
        img2 = load_image(file_path_2)
        save_image(img1, result_dir / "doc1_preview.png")
        save_image(img2, result_dir / "doc2_preview.png")

        img_cmp = _compute_image_similarity(img1, img2)
        save_image(img_cmp["visual_diff_img"], result_dir / "visual_diff.png")

        changes: list[dict[str, str]] = []
        if not img_cmp["dimensions_match"]:
            changes.append({
                "type": "modified",
                "category": "dimensions",
                "description": f"Image dimensions changed from {img_cmp['dimensions_1']} to {img_cmp['dimensions_2']}",
                "location": "Image frame",
                "original": img_cmp["dimensions_1"],
                "modified": img_cmp["dimensions_2"],
            })

        identical = val1["sha256"] == val2["sha256"] or (
            img_cmp["ssim_score"] >= 0.995 and img_cmp["changed_pixel_percentage"] < 0.2 and img_cmp["dimensions_match"]
        )

        if not identical and img_cmp["changed_pixel_percentage"] >= 0.2:
            changes.append({
                "type": "modified",
                "category": "visual_content",
                "description": (
                    f"{img_cmp['changed_pixel_percentage']}% of pixels differ meaningfully "
                    f"(structural similarity: {round(img_cmp['ssim_score'] * 100, 1)}%)"
                ),
                "location": "Visual diff overlay",
                "original": img_cmp["dimensions_1"],
                "modified": img_cmp["dimensions_2"],
            })

        sim_score = 1.0 if identical else img_cmp["ssim_score"]
        sim_pct = round(sim_score * 100, 1)
        summary = (
            "No meaningful differences detected."
            if identical
            else f"Images have {sim_pct}% structural similarity with {img_cmp['changed_pixel_percentage']}% changed pixel area."
        )
        stats = {
            "similarity_percentage": sim_pct,
            "changed_pixel_percentage": img_cmp["changed_pixel_percentage"],
            "dimensions_doc1": img_cmp["dimensions_1"],
            "dimensions_doc2": img_cmp["dimensions_2"],
            "lines_added": 0,
            "lines_removed": 0,
            "lines_unchanged": 1 if identical else 0,
        }
        semantic_md = summary
        report_name = _write_comparison_report(result_dir, name1, name2, summary, stats, changes, semantic_md)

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
            "semantic_analysis": semantic_md,
            "statistics": stats,
            "doc1_preview": "",
            "doc2_preview": "",
            "doc1_preview_url": _file_url(job_id, "doc1_preview.png"),
            "doc2_preview_url": _file_url(job_id, "doc2_preview.png"),
            "visual_diff_url": _file_url(job_id, "visual_diff.png"),
            "report_download_url": _file_url(job_id, report_name),
            "page_differences": [],
            "duration_ms": round((time.perf_counter() - t0) * 1000),
        }

    # ── Case 2: Text / PDF / DOCX comparison ─────────────────────
    page_differences: list[dict[str, Any]] = []
    doc1_preview_url: str | None = None
    doc2_preview_url: str | None = None

    if cat1 == "docx":
        text1 = _extract_docx_structured_text(file_path_1)
    else:
        ext1 = await extract_document_text(file_path_1, mime_type_1)
        text1 = ext1.get("full_text", "")

    if cat2 == "docx":
        text2 = _extract_docx_structured_text(file_path_2)
    else:
        ext2 = await extract_document_text(file_path_2, mime_type_2)
        text2 = ext2.get("full_text", "")

    if not text1.strip():
        raise ValueError(f"Could not extract readable text from '{name1}'.")
    if not text2.strip():
        raise ValueError(f"Could not extract readable text from '{name2}'.")

    # Render page 1 preview for PDFs
    if cat1 == "pdf":
        d1 = fitz.open(file_path_1)
        p1_count = len(d1)
        pix1 = d1[0].get_pixmap(matrix=fitz.Matrix(120 / 72.0, 120 / 72.0))
        (result_dir / "doc1_page1.png").write_bytes(pix1.tobytes("png"))
        doc1_preview_url = _file_url(job_id, "doc1_page1.png")
        pages1 = [d1[i].get_text("text").strip() for i in range(p1_count)]
        d1.close()
    else:
        pages1 = [text1]

    if cat2 == "pdf":
        d2 = fitz.open(file_path_2)
        p2_count = len(d2)
        pix2 = d2[0].get_pixmap(matrix=fitz.Matrix(120 / 72.0, 120 / 72.0))
        (result_dir / "doc2_page1.png").write_bytes(pix2.tobytes("png"))
        doc2_preview_url = _file_url(job_id, "doc2_page1.png")
        pages2 = [d2[i].get_text("text").strip() for i in range(p2_count)]
        d2.close()
    else:
        pages2 = [text2]

    if cat1 == "pdf" and cat2 == "pdf":
        for i in range(max(len(pages1), len(pages2))):
            t_a = pages1[i] if i < len(pages1) else ""
            t_b = pages2[i] if i < len(pages2) else ""
            page_ratio = round(difflib.SequenceMatcher(None, t_a, t_b).ratio(), 4)
            page_differences.append({
                "page_number": i + 1,
                "status": "unchanged" if t_a == t_b else "modified",
                "similarity_score": page_ratio,
            })

    lines1 = text1.splitlines()
    lines2 = text2.splitlines()
    diff = list(difflib.unified_diff(lines1, lines2, fromfile=name1, tofile=name2, lineterm=""))
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    unchanged = max(0, min(len(lines1), len(lines2)) - max(added, removed))

    changes = _extract_changes(lines1, lines2)
    identical = val1["sha256"] == val2["sha256"] or len(changes) == 0

    sim_score = 1.0 if identical else round(difflib.SequenceMatcher(None, text1, text2).ratio(), 4)
    sim_pct = round(sim_score * 100, 1)

    semantic = await _analyse_changes_semantically(text1, text2, changes, language)
    summary = "No meaningful differences detected." if identical else (
        semantic.get("summary") or f"Found {len(changes)} difference(s) ({sim_pct}% text similarity)."
    )

    stats = {
        "similarity_percentage": sim_pct,
        "lines_added": added,
        "lines_removed": removed,
        "lines_modified": sum(1 for c in changes if c["type"] == "modified"),
        "lines_unchanged": unchanged,
        "total_lines_doc1": len(lines1),
        "total_lines_doc2": len(lines2),
        "total_pages_doc1": len(pages1),
        "total_pages_doc2": len(pages2),
    }

    report_name = _write_comparison_report(
        result_dir, name1, name2, summary, stats, changes, semantic.get("markdown", summary)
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
        "semantic_analysis": semantic.get("markdown", summary),
        "statistics": stats,
        "doc1_preview": text1[:4000],
        "doc2_preview": text2[:4000],
        "doc1_preview_url": doc1_preview_url,
        "doc2_preview_url": doc2_preview_url,
        "visual_diff_url": None,
        "report_download_url": _file_url(job_id, report_name),
        "page_differences": page_differences,
        "duration_ms": round((time.perf_counter() - t0) * 1000),
    }
