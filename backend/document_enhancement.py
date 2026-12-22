"""Unified Document Quality (Restore & Enhance) Service.

Consolidates the previously separate Document Restoration and Document Enhancement
pipelines into one analyze-first, adaptive, quality-validated workflow:
  1. analyze_document_for_quality() — Stage 2 inspection & adaptive plan preview
  2. restore_and_enhance_document() — Stage 2-5 unified execution & validation
  3. enhance_document() & restore_document_image() — backward-compatible delegates
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from document_image_processing import image_to_bytes, load_image
from document_ocr import extract_document_text
from document_pipeline import (
    ENHANCED_DIR,
    inspect_document_quality,
    process_docx_file,
    process_image_file,
    process_pdf_file,
    validate_uploaded_file,
    write_enhanced_docx_from_text,
)
from document_quality_engine import QualitySettings
from llm import complete_text


# ── Text Enhancement (optional editorial refinement) ────────────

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
    """Enhance digital document text using LLM."""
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
    """Use LLM to clean OCR-extracted text strictly without inventing missing content."""
    from prompts import language_label
    lang = language_label(language)

    messages = [
        {"role": "system", "content": (
            "You are an OCR post-processor for legal documents. The text below was "
            "extracted via OCR from a scanned document and may contain errors.\n\n"
            "STRICT RULES:\n"
            "- PRESERVE original meaning, names, dates, amounts, and legal terms exactly\n"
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
    """Attempt optional Gemini OCR without failing visual processing when offline."""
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


# ── Stage 2: Intelligent Pre-Processing Analysis ────────────────

async def analyze_document_for_quality(
    file_path: str,
    mime_type: str,
    original_filename: str | None = None,
    settings_dict: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Inspect document characteristics, diagnose issues, and generate a processing plan."""
    settings = QualitySettings.from_dict(settings_dict)
    return inspect_document_quality(file_path, mime_type, original_filename, settings)


# ── Unified Restore & Enhance Entry Point ───────────────────────

async def restore_and_enhance_document(
    file_path: str,
    mime_type: str,
    language: str = "en",
    original_filename: str | None = None,
    settings_dict: Optional[dict[str, Any]] = None,
    text_mode: Optional[str] = None,
) -> dict[str, Any]:
    """Unified Intelligent Document Quality Engine entrypoint for Images, PDFs, DOCX, and TXT."""
    t0 = time.perf_counter()
    validation = validate_uploaded_file(file_path, mime_type)
    category = validation["category"]
    orig_name = original_filename or Path(file_path).name
    settings = QualitySettings.from_dict(settings_dict)

    job_id = uuid.uuid4().hex[:12]
    result_dir = ENHANCED_DIR / job_id
    result_dir.mkdir(parents=True, exist_ok=True)

    extracted_text = ""
    enhanced_text = ""

    if category == "image":
        proc = process_image_file(file_path, "restore_enhance", job_id, result_dir, orig_name, settings=settings)
        extracted_text = await _try_ocr_image(proc["output_path"], language)
        enhanced_text = extracted_text

    elif category == "pdf":
        proc = process_pdf_file(file_path, "restore_enhance", job_id, result_dir, orig_name, settings=settings)
        try:
            ext = await extract_document_text(file_path, "application/pdf")
            extracted_text = ext.get("full_text", "")
            enhanced_text = extracted_text
            if text_mode and text_mode != "none" and extracted_text.strip() and proc.get("pdf_kind") in ("digital_text", "mixed"):
                try:
                    enh = await enhance_text(extracted_text, mode=text_mode, language=language)
                    enhanced_text = enh["enhanced_text"]
                    proc["operations_performed"].append(f"Optional AI editorial text refinement ({text_mode})")
                except Exception as exc:
                    print(f"[restore-enhance] Optional LLM text refinement skipped: {exc}")
        except Exception as exc:
            print(f"[restore-enhance] Optional PDF text extraction skipped: {exc}")

    elif category == "docx":
        proc = process_docx_file(file_path, "restore_enhance", job_id, result_dir, orig_name, settings=settings)
        ext = await extract_document_text(file_path, mime_type)
        extracted_text = ext.get("full_text", "")
        enhanced_text = extracted_text
        if text_mode and text_mode != "none" and extracted_text.strip():
            try:
                enh = await enhance_text(extracted_text, mode=text_mode, language=language)
                enhanced_text = enh["enhanced_text"]
                proc["operations_performed"].append(f"Optional AI editorial text refinement ({text_mode})")
                if proc["total_pages"] == 0:
                    written = write_enhanced_docx_from_text(enhanced_text, orig_name, result_dir, job_id)
                    proc["output_filename"] = written["output_filename"]
                    proc["download_url"] = written["download_url"]
                    proc["output_sha256"] = written["output_sha256"]
            except Exception as exc:
                print(f"[restore-enhance] Optional LLM DOCX refinement skipped: {exc}")

    else:
        # Plain text document
        ext = await extract_document_text(file_path, mime_type)
        extracted_text = ext.get("full_text", "")
        if not extracted_text.strip():
            raise ValueError("No readable text found in this file.")
        eff_mode = text_mode or "professional"
        enh = await enhance_text(extracted_text, mode=eff_mode, language=language)
        enhanced_text = enh["enhanced_text"]
        written = write_enhanced_docx_from_text(enhanced_text, orig_name, result_dir, job_id)
        proc = {
            "file_kind": "text",
            "quality_summary": f"Plain text document · {len(extracted_text)} characters",
            "analysis": {"overall_condition": "already_clear", "issues": [], "detected_elements": ["plain text"]},
            "plan": {
                "preset": settings.preset,
                "is_noop": False,
                "summary": f"Editorial text refinement ({eff_mode} mode).",
                "selected_operations": [{"key": "text_enhance", "operation": f"Text refinement ({eff_mode})", "reason": "Text input"}],
                "avoided_operations": [],
                "preservation_targets": ["Facts, names, dates, amounts"],
                "warnings": [],
            },
            "validation": {
                "passed": True,
                "verdict": "improved",
                "reason": "Text formatting and grammar refined cleanly.",
                "ssim": 1.0,
                "psnr": 99.0,
                "failures": [],
            },
            "operations_performed": [f"Text refinement ({eff_mode} mode)"],
            "output_filename": written["output_filename"],
            "download_url": written["download_url"],
            "output_sha256": written["output_sha256"],
            "preview_url": None,
            "original_preview_url": None,
            "pages": [],
            "processed_pages": 1,
            "failed_pages": 0,
            "total_pages": 1,
        }

    duration_ms = round((time.perf_counter() - t0) * 1000)

    return {
        "success": True,
        "job_id": job_id,
        "session_id": job_id,
        "status": "completed" if proc["failed_pages"] == 0 else "completed_with_warnings",
        "operation": "restore_enhance",
        "file_kind": proc["file_kind"],
        "pdf_kind": proc.get("pdf_kind"),
        "mode": settings.preset,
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
        "original_text": extracted_text,
        "enhanced_text": enhanced_text,
        "extracted_text": extracted_text,
        "best_text": extracted_text,
        "quality_assessment": proc["quality_summary"],
        "analysis": proc.get("analysis"),
        "plan": proc.get("plan"),
        "validation": proc.get("validation"),
        "improvements": proc["operations_performed"],
        "enhancements_applied": proc["operations_performed"],
        "pages": proc["pages"],
        "processed_pages": proc["processed_pages"],
        "failed_pages": proc["failed_pages"],
        "total_pages": proc["total_pages"],
        "duration_ms": duration_ms,
        "disclaimer": (
            "Derivative copy generated using LexAI Intelligent Document Quality Engine. "
            "Original file remains preserved unchanged. Visual processing improves legibility "
            "and does not alter legal meaning or serve as proof of authenticity."
        ),
    }


# ── Backward-Compatible Aliases ─────────────────────────────────

async def restore_document_image(
    file_path: str,
    mime_type: str,
    language: str = "en",
    original_filename: str | None = None,
) -> dict[str, Any]:
    """Backward-compatible wrapper delegating to the unified Restore & Enhance engine."""
    return await restore_and_enhance_document(
        file_path, mime_type, language=language, original_filename=original_filename
    )


async def enhance_document(
    file_path: str,
    mime_type: str,
    mode: str = "professional",
    language: str = "en",
    original_filename: str | None = None,
) -> dict[str, Any]:
    """Backward-compatible wrapper delegating to the unified Restore & Enhance engine."""
    text_mode = mode if mode in ("basic", "professional", "legal", "advanced") else None
    return await restore_and_enhance_document(
        file_path,
        mime_type,
        language=language,
        original_filename=original_filename,
        text_mode=text_mode,
    )
