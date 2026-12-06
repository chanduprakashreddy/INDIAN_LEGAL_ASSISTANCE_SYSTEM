"""Document enhancement and restoration service.

Uses the unified document_pipeline for validation, type detection,
image/PDF/DOCX processing, and artifact reconstruction, plus optional
Gemini OCR & LLM text enhancement when available.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from document_image_processing import image_to_bytes, load_image
from document_ocr import extract_document_text
from document_pipeline import (
    ENHANCED_DIR,
    process_docx_file,
    process_image_file,
    process_pdf_file,
    validate_uploaded_file,
    write_enhanced_docx_from_text,
)
from llm import complete_text


# ── Text Enhancement (LLM-based) ────────────────────────────────

ENHANCEMENT_PROMPTS = {
    "basic": (
        "You are a text editor. Correct grammar, spelling, and punctuation in the "
        "following text. Do NOT change the meaning, names, dates, amounts, or legal "
        "terms. Return only the corrected text without explanations."
    ),
    "professional": (
        "You are a professional document editor. Rewrite the following text to be "
        "more formal, clear, and professionally formatted. Improve sentence structure "
        "and readability. Preserve all facts, names, dates, amounts, and legal terms "
        "exactly. Return only the improved text."
    ),
    "legal": (
        "You are an expert Indian legal drafter. Improve the following legal text by:\n"
        "1. Improving legal terminology and drafting quality\n"
        "2. Improving clause structures\n"
        "3. Ensuring consistent terminology\n"
        "4. Improving paragraph organization\n"
        "5. Strengthening logical flow\n"
        "Preserve all facts, names, dates, amounts, and identifying information exactly. "
        "Do NOT fabricate legal provisions. Return only the improved text."
    ),
    "advanced": (
        "You are a senior legal document reviewer. Perform a comprehensive review of "
        "the following text:\n"
        "1. Correct grammar, spelling, and punctuation\n"
        "2. Improve formal language and clarity\n"
        "3. Improve legal terminology and drafting\n"
        "4. Identify and flag ambiguous statements with [AMBIGUOUS: ...]\n"
        "5. Identify contradictory statements with [CONTRADICTION: ...]\n"
        "6. Identify incomplete sections with [INCOMPLETE: ...]\n"
        "7. Suggest missing clauses with [SUGGESTION: ...]\n"
        "8. Remove unnecessary repetition\n"
        "9. Improve headings and subheadings\n"
        "Preserve all facts exactly. Return the improved text with inline annotations."
    ),
}


async def enhance_text(
    text: str,
    mode: str = "professional",
    language: str = "en",
) -> dict:
    """Enhance document text using LLM."""
    prompt = ENHANCEMENT_PROMPTS.get(mode, ENHANCEMENT_PROMPTS["professional"])

    from prompts import language_label
    lang = language_label(language)

    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": (
            f"Enhance this document text. Respond in {lang}.\n\n"
            f"--- DOCUMENT TEXT ---\n{text[:12000]}"
        )},
    ]

    enhanced = await complete_text(messages)

    summary_messages = [
        {"role": "system", "content": (
            "You are a document review assistant. Compare the original and enhanced "
            "versions below and provide a concise bulleted summary of changes made."
        )},
        {"role": "user", "content": (
            f"ORIGINAL:\n{text[:4000]}\n\n"
            f"ENHANCED:\n{enhanced[:4000]}\n\n"
            "List the key changes made (one per line)."
        )},
    ]
    changes_summary = await complete_text(summary_messages)

    return {
        "enhanced_text": enhanced,
        "changes_summary": changes_summary,
        "mode": mode,
        "original_length": len(text),
        "enhanced_length": len(enhanced),
    }


async def recover_ocr_text(raw_ocr_text: str, language: str = "en") -> dict:
    """Use LLM to intelligently recover and clean OCR-extracted text."""
    from prompts import language_label
    lang = language_label(language)

    messages = [
        {"role": "system", "content": (
            "You are an OCR post-processor for legal documents. The text below was "
            "extracted via OCR from a scanned document and may contain errors.\n\n"
            "STRICT RULES:\n"
            "- PRESERVE the original meaning, names, dates, amounts, and legal terms exactly\n"
            "- Mark text you CANNOT confidently recover as [UNCLEAR]\n"
            "- Do NOT invent missing content or add legal provisions\n\n"
            "Return ONLY a valid JSON object with:\n"
            '"recovered_text" (string), "corrections_made" (array of strings), '
            '"uncertain_portions" (array of strings), "recovery_confidence" ("high"|"medium"|"low")'
        )},
        {"role": "user", "content": (
            f"Process this OCR text. Original document language: {lang}.\n\n"
            f"--- OCR TEXT ---\n{raw_ocr_text[:12000]}"
        )},
    ]

    raw = await complete_text(messages)
    return _parse_recovery_result(raw, raw_ocr_text)


def _parse_recovery_result(raw: str, fallback: str) -> dict:
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    candidate = (fenced.group(1) if fenced else raw).strip()
    start = candidate.find("{")
    end = candidate.rfind("}")

    defaults = {
        "recovered_text": fallback,
        "corrections_made": [],
        "uncertain_portions": [],
        "recovery_confidence": "low",
    }

    if start == -1 or end == -1:
        return {**defaults, "recovered_text": raw.strip() or fallback}

    try:
        parsed = json.loads(candidate[start:end + 1])
        return {
            "recovered_text": str(parsed.get("recovered_text", fallback)),
            "corrections_made": [str(c) for c in parsed.get("corrections_made", [])],
            "uncertain_portions": [str(u) for u in parsed.get("uncertain_portions", [])],
            "recovery_confidence": str(parsed.get("recovery_confidence", "medium")),
        }
    except (json.JSONDecodeError, ValueError):
        return {**defaults, "recovered_text": raw.strip() or fallback}


async def _try_ocr_image(img_path: str, language: str) -> str:
    """Attempt Gemini OCR on an image without failing the visual pipeline."""
    try:
        img = load_image(img_path)
        png_bytes = image_to_bytes(img, ".png")
        from document_ocr import ocr_image_with_gemini
        ocr_res = await ocr_image_with_gemini(png_bytes, "image/png", language)
        text = ocr_res.get("text", "")
        if text.strip():
            try:
                rec = await recover_ocr_text(text, language)
                return rec.get("recovered_text", text)
            except Exception:
                return text
        return ""
    except Exception as exc:
        print(f"[ocr] Optional OCR skipped/unavailable: {exc}")
        return ""


# ── Unified Restoration Pipeline ────────────────────────────────

async def restore_document_image(
    file_path: str,
    mime_type: str,
    language: str = "en",
    original_filename: str | None = None,
) -> dict[str, Any]:
    """Restore an image, PDF, or DOCX document using the unified pipeline."""
    t0 = time.perf_counter()
    validation = validate_uploaded_file(file_path, mime_type)
    category = validation["category"]
    orig_name = original_filename or Path(file_path).name

    job_id = uuid.uuid4().hex[:12]
    result_dir = ENHANCED_DIR / job_id
    result_dir.mkdir(parents=True, exist_ok=True)

    extracted_text = ""

    if category == "image":
        proc = process_image_file(file_path, "restore", job_id, result_dir, orig_name)
        extracted_text = await _try_ocr_image(proc["output_path"], language)

    elif category == "pdf":
        proc = process_pdf_file(file_path, "restore", job_id, result_dir, orig_name)
        try:
            ext = await extract_document_text(file_path, "application/pdf")
            extracted_text = ext.get("full_text", "")
        except Exception as exc:
            print(f"[restore] Optional PDF text extraction skipped: {exc}")

    elif category == "docx":
        proc = process_docx_file(file_path, "restore", job_id, result_dir, orig_name)
        try:
            ext = await extract_document_text(file_path, mime_type)
            extracted_text = ext.get("full_text", "")
        except Exception as exc:
            print(f"[restore] Optional DOCX text extraction skipped: {exc}")

    else:
        raise ValueError("Document restoration supports Image, PDF, and DOCX files.")

    duration_ms = round((time.perf_counter() - t0) * 1000)

    return {
        "success": True,
        "job_id": job_id,
        "session_id": job_id,
        "status": "completed" if proc["failed_pages"] == 0 else "completed_with_warnings",
        "operation": "restoration",
        "is_restoration": True,
        "file_kind": proc["file_kind"],
        "input_file": {
            "filename": orig_name,
            "type": mime_type or category,
            "size_bytes": validation["size_bytes"],
            "sha256": validation["sha256"],
        },
        "output_file": {
            "filename": proc["output_filename"],
            "download_url": proc["download_url"],
            "preview_url": proc["preview_url"],
            "sha256": proc["output_sha256"],
        },
        "original_preview_url": proc["original_preview_url"],
        "preview_url": proc["preview_url"],
        "download_url": proc["download_url"],
        "restored_path": proc["download_url"],
        "extracted_text": extracted_text,
        "best_text": extracted_text,
        "quality_assessment": proc["quality_summary"],
        "quality_metrics": proc.get("quality"),
        "improvements": proc["operations_performed"],
        "enhancements_applied": proc["operations_performed"],
        "pages": proc["pages"],
        "processed_pages": proc["processed_pages"],
        "failed_pages": proc["failed_pages"],
        "total_pages": proc["total_pages"],
        "duration_ms": duration_ms,
        "disclaimer": (
            "Derivative restored copy generated from the original document. "
            "Original file remains preserved unchanged. Restoration improves visual "
            "readability and does not constitute proof of legal authenticity."
        ),
    }


# ── Unified Enhancement Entry Point ─────────────────────────────

async def enhance_document(
    file_path: str,
    mime_type: str,
    mode: str = "professional",
    language: str = "en",
    original_filename: str | None = None,
) -> dict[str, Any]:
    """Enhance an Image, PDF, DOCX, or text document."""
    t0 = time.perf_counter()
    validation = validate_uploaded_file(file_path, mime_type)
    category = validation["category"]
    orig_name = original_filename or Path(file_path).name

    job_id = uuid.uuid4().hex[:12]
    result_dir = ENHANCED_DIR / job_id
    result_dir.mkdir(parents=True, exist_ok=True)

    if mode == "restoration":
        return await restore_document_image(file_path, mime_type, language, orig_name)

    if category == "image":
        proc = process_image_file(file_path, "enhance", job_id, result_dir, orig_name)
        ocr_text = await _try_ocr_image(proc["output_path"], language)
        duration_ms = round((time.perf_counter() - t0) * 1000)

        return {
            "success": True,
            "job_id": job_id,
            "status": "completed",
            "operation": "enhancement",
            "is_restoration": False,
            "file_kind": "image",
            "mode": mode,
            "input_file": {
                "filename": orig_name,
                "type": mime_type or "image",
                "size_bytes": validation["size_bytes"],
                "sha256": validation["sha256"],
            },
            "output_file": {
                "filename": proc["output_filename"],
                "download_url": proc["download_url"],
                "preview_url": proc["preview_url"],
                "sha256": proc["output_sha256"],
            },
            "original_preview_url": proc["original_preview_url"],
            "preview_url": proc["preview_url"],
            "download_url": proc["download_url"],
            "original_text": ocr_text,
            "enhanced_text": ocr_text,
            "improvements": proc["operations_performed"],
            "quality_assessment": proc["quality_summary"],
            "pages": proc["pages"],
            "processed_pages": proc["processed_pages"],
            "failed_pages": proc["failed_pages"],
            "total_pages": proc["total_pages"],
            "duration_ms": duration_ms,
        }

    if category == "pdf":
        proc = process_pdf_file(file_path, "enhance", job_id, result_dir, orig_name)
        orig_text = ""
        enhanced_text = ""
        improvements = list(proc["operations_performed"])

        # For digital or mixed PDFs, also extract text and optionally summarize/enhance text
        if proc.get("pdf_kind") in ("digital_text", "mixed"):
            try:
                ext = await extract_document_text(file_path, "application/pdf")
                orig_text = ext.get("full_text", "")
                if orig_text.strip():
                    try:
                        enh = await enhance_text(orig_text, mode=mode, language=language)
                        enhanced_text = enh["enhanced_text"]
                        improvements.append(f"AI text refinement ({mode} mode)")
                    except Exception as exc:
                        print(f"[enhance] Optional LLM text enhancement skipped: {exc}")
                        enhanced_text = orig_text
            except Exception as exc:
                print(f"[enhance] PDF text extraction skipped: {exc}")

        duration_ms = round((time.perf_counter() - t0) * 1000)
        return {
            "success": True,
            "job_id": job_id,
            "status": "completed" if proc["failed_pages"] == 0 else "completed_with_warnings",
            "operation": "enhancement",
            "is_restoration": False,
            "file_kind": "pdf",
            "pdf_kind": proc.get("pdf_kind"),
            "mode": mode,
            "input_file": {
                "filename": orig_name,
                "type": "application/pdf",
                "size_bytes": validation["size_bytes"],
                "sha256": validation["sha256"],
            },
            "output_file": {
                "filename": proc["output_filename"],
                "download_url": proc["download_url"],
                "preview_url": proc["preview_url"],
                "sha256": proc["output_sha256"],
            },
            "original_preview_url": proc["original_preview_url"],
            "preview_url": proc["preview_url"],
            "download_url": proc["download_url"],
            "original_text": orig_text,
            "enhanced_text": enhanced_text,
            "improvements": improvements,
            "quality_assessment": proc["quality_summary"],
            "pages": proc["pages"],
            "processed_pages": proc["processed_pages"],
            "failed_pages": proc["failed_pages"],
            "total_pages": proc["total_pages"],
            "duration_ms": duration_ms,
        }

    if category == "docx":
        proc = process_docx_file(file_path, "enhance", job_id, result_dir, orig_name)
        ext = await extract_document_text(file_path, mime_type)
        orig_text = ext.get("full_text", "")
        enhanced_text = orig_text
        improvements = list(proc["operations_performed"])

        if orig_text.strip():
            try:
                enh = await enhance_text(orig_text, mode=mode, language=language)
                enhanced_text = enh["enhanced_text"]
                for line in enh.get("changes_summary", "").splitlines():
                    cleaned = line.strip().lstrip("-*• ").strip()
                    if cleaned and len(improvements) < 12:
                        improvements.append(cleaned)
                # If DOCX had no embedded images, write the enhanced text into a clean DOCX
                if proc["total_pages"] == 0:
                    written = write_enhanced_docx_from_text(enhanced_text, orig_name, result_dir, job_id)
                    proc["output_filename"] = written["output_filename"]
                    proc["download_url"] = written["download_url"]
                    proc["output_sha256"] = written["output_sha256"]
            except Exception as exc:
                print(f"[enhance] Optional LLM DOCX enhancement skipped: {exc}")

        duration_ms = round((time.perf_counter() - t0) * 1000)
        return {
            "success": True,
            "job_id": job_id,
            "status": "completed",
            "operation": "enhancement",
            "is_restoration": False,
            "file_kind": "docx",
            "mode": mode,
            "input_file": {
                "filename": orig_name,
                "type": mime_type or "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "size_bytes": validation["size_bytes"],
                "sha256": validation["sha256"],
            },
            "output_file": {
                "filename": proc["output_filename"],
                "download_url": proc["download_url"],
                "preview_url": proc["preview_url"],
                "sha256": proc["output_sha256"],
            },
            "original_preview_url": proc["original_preview_url"],
            "preview_url": proc["preview_url"],
            "download_url": proc["download_url"],
            "original_text": orig_text,
            "enhanced_text": enhanced_text,
            "improvements": improvements,
            "quality_assessment": proc["quality_summary"],
            "pages": proc["pages"],
            "processed_pages": proc["processed_pages"],
            "failed_pages": proc["failed_pages"],
            "total_pages": proc["total_pages"],
            "duration_ms": duration_ms,
        }

    # Plain text document
    ext = await extract_document_text(file_path, mime_type)
    text = ext.get("full_text", "")
    if not text.strip():
        raise ValueError("No readable text found in this file.")

    enh = await enhance_text(text, mode=mode, language=language)
    written = write_enhanced_docx_from_text(enh["enhanced_text"], orig_name, result_dir, job_id)
    improvements = [
        line.strip().lstrip("-*• ").strip()
        for line in enh.get("changes_summary", "").splitlines()
        if line.strip()
    ][:10] or [f"Enhanced text in {mode} mode"]

    duration_ms = round((time.perf_counter() - t0) * 1000)
    return {
        "success": True,
        "job_id": job_id,
        "status": "completed",
        "operation": "enhancement",
        "is_restoration": False,
        "file_kind": "text",
        "mode": mode,
        "input_file": {
            "filename": orig_name,
            "type": mime_type or "text/plain",
            "size_bytes": validation["size_bytes"],
            "sha256": validation["sha256"],
        },
        "output_file": {
            "filename": written["output_filename"],
            "download_url": written["download_url"],
            "preview_url": None,
            "sha256": written["output_sha256"],
        },
        "original_preview_url": None,
        "preview_url": None,
        "download_url": written["download_url"],
        "original_text": text,
        "enhanced_text": enh["enhanced_text"],
        "improvements": improvements,
        "quality_assessment": f"Text document · {len(text)} characters",
        "pages": [],
        "processed_pages": 1,
        "failed_pages": 0,
        "total_pages": 1,
        "duration_ms": duration_ms,
    }
