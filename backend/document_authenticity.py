"""Document authenticity and integrity inspection service.

Analyses documents (PDF, DOCX, Image) through:
  1. File integrity & format validation (SHA-256, magic bytes, extension match)
  2. Metadata inspection (PDF properties, DOCX core properties, Image EXIF/software tags)
  3. Structural inspection (PDF fonts/JS/signatures/EOF updates, DOCX macros/tracked changes)
  4. Textual consistency inspection (LLM-based when text is available)
  5. Visual inspection (Gemini multimodal on image / rendered PDF page 1, with graceful fallback)

Important: This module NEVER fabricates authenticity verdicts or declares a
document definitively "Genuine" or "Fake". It reports observed indicators,
individual check outcomes, and verification limitations.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import fitz  # PyMuPDF
from PIL import Image, ExifTags

from document_image_processing import bytes_to_image, image_to_bytes
from document_pipeline import validate_uploaded_file
from llm import complete_text


# ── 1. PDF Metadata & Signature Analysis ────────────────────────

def analyse_pdf_metadata(file_path: str) -> dict[str, Any]:
    """Extract and analyse PDF metadata and digital signature markers."""
    try:
        doc = fitz.open(file_path)
    except Exception as e:
        return {"error": f"Could not open PDF: {e}", "metadata": {}, "findings": [], "has_digital_signature": False}

    meta = doc.metadata or {}
    findings: list[dict[str, str]] = []
    metadata_info: dict[str, Any] = {}

    for key in ("title", "author", "subject", "keywords", "creator",
                "producer", "creationDate", "modDate", "format"):
        val = meta.get(key, "")
        if val:
            metadata_info[key] = val

    metadata_info["page_count"] = len(doc)
    metadata_info["is_encrypted"] = doc.is_encrypted

    creator = meta.get("creator", "")
    producer = meta.get("producer", "")
    creation_date = meta.get("creationDate", "")
    mod_date = meta.get("modDate", "")

    editing_tools = [
        "photoshop", "gimp", "inkscape", "illustrator",
        "paint", "canva", "foxit editor", "nitro",
    ]
    for tool in editing_tools:
        if tool in creator.lower() or tool in producer.lower():
            findings.append({
                "category": "metadata",
                "severity": "medium",
                "description": "Image/design editing software detected in metadata",
                "details": f"Created or modified with '{creator or producer}', which is typically used for graphic editing.",
                "recommendation": "Verify the document's origin with the issuing authority.",
            })

    if creation_date and mod_date:
        c_date = _parse_pdf_date(creation_date)
        m_date = _parse_pdf_date(mod_date)
        if c_date and m_date:
            if m_date < c_date:
                findings.append({
                    "category": "metadata",
                    "severity": "high",
                    "description": "Modification date precedes creation date",
                    "details": f"Creation: {c_date}, Modified: {m_date}. This indicates metadata inconsistency.",
                    "recommendation": "Request the original document directly from the issuer.",
                })
            diff = abs((m_date - c_date).days)
            if diff > 365 * 5:
                findings.append({
                    "category": "metadata",
                    "severity": "low",
                    "description": "Large gap between creation and modification dates",
                    "details": f"Modified {diff} days after creation.",
                    "recommendation": "Confirm the document version with the issuing party.",
                })

    if not creator and not producer:
        findings.append({
            "category": "metadata",
            "severity": "low",
            "description": "No creator or producer metadata present",
            "details": "Standard PDF creation metadata is absent (some scanners/tools strip this automatically).",
            "recommendation": "Verify through content and issuing authority.",
        })

    # Check for PDF digital signature fields (/Sig or /ByteRange)
    has_sig = False
    try:
        for page in doc:
            for w in page.widgets() or []:
                if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE:
                    has_sig = True
                    break
            if has_sig:
                break
        if not has_sig:
            raw_bytes = Path(file_path).read_bytes()
            if b"/Type /Sig" in raw_bytes or b"/ByteRange" in raw_bytes:
                has_sig = True
            eof_count = raw_bytes.count(b"%%EOF")
            metadata_info["eof_markers"] = eof_count
            if eof_count > 2:
                findings.append({
                    "category": "structural",
                    "severity": "low",
                    "description": f"Multiple PDF incremental updates detected ({eof_count} EOF markers)",
                    "details": "The PDF was saved incrementally multiple times after initial creation.",
                    "recommendation": "Review document history if strict single-pass issuance is expected.",
                })
    except Exception:
        pass

    metadata_info["has_digital_signature"] = has_sig
    doc.close()

    return {
        "metadata": metadata_info,
        "findings": findings,
        "has_digital_signature": has_sig,
    }


def _parse_pdf_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    clean = date_str.replace("D:", "").split("+")[0].split("-")[0].split("Z")[0]
    for fmt in ("%Y%m%d%H%M%S", "%Y%m%d%H%M", "%Y%m%d"):
        try:
            return datetime.strptime(clean[:len(fmt.replace("%", ""))], fmt)
        except (ValueError, IndexError):
            continue
    return None


# ── 2. PDF Structural Analysis ──────────────────────────────────

def analyse_pdf_structure(file_path: str) -> dict[str, Any]:
    """Analyse PDF structure for fonts, annotations, forms, and embedded JavaScript."""
    try:
        doc = fitz.open(file_path)
    except Exception as e:
        return {"error": str(e), "structure": {}, "findings": []}

    findings: list[dict[str, str]] = []
    structure_info: dict[str, Any] = {
        "page_count": len(doc),
        "has_annotations": False,
        "has_javascript": False,
        "font_count": 0,
        "image_count": 0,
        "fonts_used": [],
    }

    all_fonts: set[str] = set()
    total_images = 0

    for page_num in range(len(doc)):
        page = doc[page_num]
        for font in page.get_fonts():
            all_fonts.add(font[3] if len(font) > 3 else "Unknown")
        total_images += len(page.get_images())
        annots = list(page.annots() or [])
        if annots:
            structure_info["has_annotations"] = True
            for annot in annots:
                if annot.type[0] in (8, 9):
                    findings.append({
                        "category": "structural",
                        "severity": "medium",
                        "description": f"Embedded file/sound annotation on page {page_num + 1}",
                        "details": f"Annotation type: {annot.type[1]}",
                        "recommendation": "Review the annotation content.",
                    })

    structure_info["fonts_used"] = sorted(all_fonts)
    structure_info["font_count"] = len(all_fonts)
    structure_info["image_count"] = total_images

    if len(all_fonts) > 8:
        findings.append({
            "category": "structural",
            "severity": "low",
            "description": "Unusually high number of distinct fonts",
            "details": f"Document uses {len(all_fonts)} different fonts; official documents typically use 2–4.",
            "recommendation": "Compare layout with known genuine documents from the same source.",
        })

    try:
        xref_count = doc.xref_length()
        for xref in range(1, min(xref_count, 500)):
            try:
                obj = doc.xref_object(xref)
                if "/JavaScript" in obj or "/JS " in obj:
                    structure_info["has_javascript"] = True
                    findings.append({
                        "category": "structural",
                        "severity": "high",
                        "description": "Embedded JavaScript detected in PDF",
                        "details": "PDF contains executable JavaScript, which is abnormal for legal documents.",
                        "recommendation": "Exercise caution and do not execute scripts.",
                    })
                    break
            except Exception:
                continue
    except Exception:
        pass

    doc.close()
    return {"structure": structure_info, "findings": findings}


# ── 3. DOCX Metadata & Structure Analysis ───────────────────────

def analyse_docx_metadata_and_structure(file_path: str) -> dict[str, Any]:
    """Inspect DOCX core properties, macros, tracked changes, and comments."""
    import docx

    findings: list[dict[str, str]] = []
    meta: dict[str, Any] = {}
    struct: dict[str, Any] = {
        "has_macros": False,
        "has_tracked_changes": False,
        "has_comments": False,
        "embedded_media_count": 0,
    }

    doc = docx.Document(file_path)
    cp = doc.core_properties
    for attr in ("author", "last_modified_by", "title", "subject", "created", "modified", "revision"):
        val = getattr(cp, attr, None)
        if val is not None and str(val).strip():
            meta[attr] = str(val)
    meta["paragraph_count"] = len(doc.paragraphs)
    meta["table_count"] = len(doc.tables)

    if cp.created and cp.modified and cp.modified < cp.created:
        findings.append({
            "category": "metadata",
            "severity": "high",
            "description": "DOCX modified timestamp precedes created timestamp",
            "details": f"Created: {cp.created}, Modified: {cp.modified}.",
            "recommendation": "Verify document provenance with the author.",
        })

    with zipfile.ZipFile(file_path, "r") as zf:
        names = zf.namelist()
        media = [n for n in names if n.startswith("word/media/") and not n.endswith("/")]
        struct["embedded_media_count"] = len(media)

        if any("vbaProject.bin" in n for n in names):
            struct["has_macros"] = True
            findings.append({
                "category": "structural",
                "severity": "high",
                "description": "Embedded VBA macro detected in DOCX",
                "details": "Macro-enabled content is unusual in standard legal documents.",
                "recommendation": "Inspect carefully and avoid enabling macros.",
            })

        if "word/comments.xml" in names:
            struct["has_comments"] = True
            findings.append({
                "category": "structural",
                "severity": "low",
                "description": "Review comments present in DOCX",
                "details": "The document contains embedded review comments.",
                "recommendation": "Check whether all comments reflect intended final content.",
            })

        if "word/document.xml" in names:
            xml_text = zf.read("word/document.xml").decode("utf-8", errors="ignore")
            if "<w:ins " in xml_text or "<w:del " in xml_text:
                struct["has_tracked_changes"] = True
                findings.append({
                    "category": "structural",
                    "severity": "medium",
                    "description": "Unaccepted tracked changes detected in DOCX",
                    "details": "The document contains <w:ins> or <w:del> revision markup.",
                    "recommendation": "Review tracked revisions to confirm final agreed wording.",
                })

    return {"metadata": meta, "structure": struct, "findings": findings}


# ── 4. Image Metadata Analysis ──────────────────────────────────

def analyse_image_metadata(file_path: str) -> dict[str, Any]:
    """Inspect image dimensions, format, EXIF tags, and editing-software markers."""
    findings: list[dict[str, str]] = []
    meta: dict[str, Any] = {}

    with Image.open(file_path) as img:
        meta["format"] = img.format or "Unknown"
        meta["mode"] = img.mode
        meta["width"] = img.width
        meta["height"] = img.height
        if "dpi" in img.info:
            meta["dpi"] = str(img.info["dpi"])

        software = ""
        exif = img.getexif()
        if exif:
            for tag_id, value in exif.items():
                tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                if tag_name in ("Software", "Make", "Model", "DateTime", "DateTimeOriginal", "Artist"):
                    meta[tag_name] = str(value)
                if tag_name == "Software":
                    software = str(value)

        for key in ("Software", "software", "Comment", "Author"):
            if key in img.info and key not in meta:
                meta[key] = str(img.info[key])
                if key.lower() == "software":
                    software = str(img.info[key])

    editing_tools = ["photoshop", "gimp", "canva", "pixlr", "paint.net", "snapseed", "lightroom"]
    for tool in editing_tools:
        if tool in software.lower():
            findings.append({
                "category": "metadata",
                "severity": "medium",
                "description": "Image editing software signature in EXIF/metadata",
                "details": f"Software tag reports '{software}'. Post-capture editing may have occurred.",
                "recommendation": "Request the original unedited scan or photograph if authenticity is contested.",
            })

    if meta.get("width", 0) < 400 or meta.get("height", 0) < 400:
        findings.append({
            "category": "structural",
            "severity": "low",
            "description": "Low image resolution",
            "details": f"Image is {meta.get('width')}×{meta.get('height')}px, which may limit visual verification.",
            "recommendation": "Provide a higher-resolution scan if fine text/seal inspection is needed.",
        })

    return {"metadata": meta, "findings": findings}


# ── 5. Textual Analysis (LLM-based) ─────────────────────────────

async def analyse_text_consistency(text: str, language: str = "en") -> dict[str, Any]:
    """Use LLM to check document text for internal inconsistencies."""
    if not text or len(text.strip()) < 50:
        return {"findings": [], "overall_text_quality": "insufficient_text", "document_type_detected": "unknown"}

    from prompts import language_label
    lang = language_label(language)

    messages = [
        {"role": "system", "content": (
            "You are a forensic document analyst specializing in Indian legal documents. "
            "Analyse the text for signs of possible inconsistency (contradictory dates, amounts, names, "
            "inconsistent terminology, missing standard elements).\n\n"
            "IMPORTANT RULES:\n"
            "- Report OBSERVATIONS only, never declare the document 'fake' or 'genuine'\n"
            "- Return ONLY valid JSON with keys: "
            '"findings" (array of {title, detail, severity (low/medium/high), recommendation}), '
            '"overall_text_quality" ("consistent"|"mostly_consistent"|"some_inconsistencies"|"notable_inconsistencies"), '
            '"document_type_detected" (string)'
        )},
        {"role": "user", "content": f"Analyse this document text ({lang}):\n\n{text[:8000]}"},
    ]

    raw = await complete_text(messages)
    return _parse_analysis_findings(raw)


def _parse_analysis_findings(raw: str) -> dict[str, Any]:
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    candidate = (fenced.group(1) if fenced else raw).strip()
    start = candidate.find("{")
    end = candidate.rfind("}")

    defaults: dict[str, Any] = {
        "findings": [],
        "overall_text_quality": "unknown",
        "document_type_detected": "unknown",
    }

    if start == -1 or end == -1:
        return defaults

    try:
        parsed = json.loads(candidate[start:end + 1])
        findings = []
        for f in parsed.get("findings", []):
            if isinstance(f, dict):
                findings.append({
                    "category": "textual",
                    "severity": str(f.get("severity", "low")).lower(),
                    "description": str(f.get("title", "Text observation")),
                    "details": str(f.get("detail", "")),
                    "recommendation": str(f.get("recommendation", "")),
                })
        return {
            "findings": findings,
            "overall_text_quality": str(parsed.get("overall_text_quality", "unknown")),
            "document_type_detected": str(parsed.get("document_type_detected", "unknown")),
        }
    except (json.JSONDecodeError, ValueError):
        return defaults


# ── 6. Visual Analysis (Gemini multimodal) ──────────────────────

async def analyse_visual_authenticity(file_path: str, category: str) -> dict[str, Any]:
    """Use Gemini vision on an image or rendered PDF page 1."""
    import httpx

    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key:
        return {"findings": [], "error": "Visual AI analysis unavailable (API key not configured)."}

    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    try:
        if category == "pdf":
            doc = fitz.open(file_path)
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(150 / 72.0, 150 / 72.0))
            img_bytes = pix.tobytes("png")
            doc.close()
        else:
            with Image.open(file_path) as im:
                im.load()
                if max(im.size) > 2000:
                    im.thumbnail((2000, 2000))
                import io
                buf = io.BytesIO()
                im.convert("RGB").save(buf, format="PNG")
                img_bytes = buf.getvalue()
    except Exception as exc:
        return {"findings": [], "error": f"Could not prepare image for visual inspection: {exc}"}

    b64 = base64.b64encode(img_bytes).decode("utf-8")
    prompt = (
        "You are a forensic document analyst examining this document image for visual authenticity indicators.\n"
        "Report ONLY visual observations (pasting/editing artifacts, mismatched fonts/alignment, unusual stamp/signature placement).\n"
        "Never declare a document fake or genuine.\n"
        'Return ONLY valid JSON: {"findings": [{"title": str, "detail": str, "severity": "low"|"medium"|"high", "recommendation": str}], '
        '"overall_visual_quality": "clean"|"minor_irregularities"|"notable_irregularities", '
        '"has_visible_signatures": bool, "has_visible_stamps": bool}'
    )

    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/png", "data": b64}},
            ],
        }],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 4096},
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.post(url, json=body)

    if response.status_code >= 400:
        return {"findings": [], "error": f"Visual AI inspection unavailable (HTTP {response.status_code})."}

    data = response.json()
    raw_text = ""
    for candidate in data.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            if "text" in part:
                raw_text += part["text"]

    return _parse_visual_findings(raw_text)


def _parse_visual_findings(raw: str) -> dict[str, Any]:
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    candidate = (fenced.group(1) if fenced else raw).strip()
    start = candidate.find("{")
    end = candidate.rfind("}")

    defaults: dict[str, Any] = {
        "findings": [],
        "overall_visual_quality": "unknown",
        "has_visible_signatures": False,
        "has_visible_stamps": False,
    }

    if start == -1 or end == -1:
        return defaults

    try:
        parsed = json.loads(candidate[start:end + 1])
        findings = []
        for f in parsed.get("findings", []):
            if isinstance(f, dict):
                findings.append({
                    "category": "visual",
                    "severity": str(f.get("severity", "low")).lower(),
                    "description": str(f.get("title", "Visual observation")),
                    "details": str(f.get("detail", "")),
                    "recommendation": str(f.get("recommendation", "")),
                })
        return {
            "findings": findings,
            "overall_visual_quality": str(parsed.get("overall_visual_quality", "unknown")),
            "has_visible_signatures": bool(parsed.get("has_visible_signatures", False)),
            "has_visible_stamps": bool(parsed.get("has_visible_stamps", False)),
        }
    except (json.JSONDecodeError, ValueError):
        return defaults


# ── Main Authenticity Assessment ────────────────────────────────

async def assess_authenticity(
    file_path: str,
    mime_type: str,
    language: str = "en",
    document_text: Optional[str] = None,
    original_filename: Optional[str] = None,
) -> dict[str, Any]:
    """Run comprehensive authenticity & integrity checks on Image, PDF, or DOCX."""
    t0 = time.perf_counter()
    validation = validate_uploaded_file(file_path, mime_type)
    category = validation["category"]
    orig_name = original_filename or Path(file_path).name
    job_id = uuid.uuid4().hex[:12]

    all_findings: list[dict[str, str]] = []
    checks: list[dict[str, Any]] = []
    metadata_analysis: dict[str, Any] = {}
    structural_analysis: dict[str, Any] = {}

    # Check 1: File integrity & format match
    if validation["extension_mismatch"]:
        all_findings.append({
            "category": "integrity",
            "severity": "medium",
            "description": "File extension does not match internal format",
            "details": f"Actual file format detected as '{validation['actual_format']}', which differs from filename extension.",
            "recommendation": "Confirm why the file was renamed before relying on it.",
        })
        checks.append({
            "name": "File Format & Integrity",
            "status": "warning",
            "result": "Extension mismatch",
            "explanation": f"Detected internal format '{validation['actual_format']}' differs from filename extension.",
            "evidence": f"SHA-256: {validation['sha256'][:16]}…",
        })
    else:
        checks.append({
            "name": "File Format & Integrity",
            "status": "passed",
            "result": "Verified",
            "explanation": f"Valid {validation['actual_format'].upper()} file structure with matching extension.",
            "evidence": f"SHA-256: {validation['sha256'][:16]}… · {validation['size_bytes']} bytes",
        })

    # Check 2 & 3: Format-specific metadata & structure
    if category == "pdf":
        meta_res = analyse_pdf_metadata(file_path)
        metadata_analysis = meta_res.get("metadata", {})
        all_findings.extend(meta_res.get("findings", []))

        struct_res = analyse_pdf_structure(file_path)
        structural_analysis = struct_res.get("structure", {})
        all_findings.extend(struct_res.get("findings", []))

        meta_warnings = [f for f in meta_res.get("findings", []) if f["severity"] in ("medium", "high")]
        checks.append({
            "name": "PDF Metadata Inspection",
            "status": "warning" if meta_warnings else "passed",
            "result": "Observations noted" if meta_warnings else "No anomalies",
            "explanation": f"Inspected creator/producer, timestamps, and {metadata_analysis.get('page_count', 0)} page(s).",
            "evidence": ", ".join(f"{k}={v}" for k, v in list(metadata_analysis.items())[:4]) or "Minimal metadata",
        })

        has_sig = meta_res.get("has_digital_signature", False)
        checks.append({
            "name": "Digital Signature Presence",
            "status": "passed" if has_sig else "info",
            "result": "Signature field present" if has_sig else "No digital signature",
            "explanation": (
                "Embedded PDF signature field detected (cryptographic chain must be verified in a dedicated PDF viewer)."
                if has_sig
                else "No embedded cryptographic signature found. Note: absence of a digital signature does NOT prove a document is fraudulent."
            ),
            "evidence": f"EOF markers: {metadata_analysis.get('eof_markers', 1)}",
        })

        struct_warnings = [f for f in struct_res.get("findings", []) if f["severity"] in ("medium", "high")]
        checks.append({
            "name": "PDF Structural Inspection",
            "status": "warning" if struct_warnings else "passed",
            "result": "Suspicious indicators" if struct_warnings else "Clean structure",
            "explanation": (
                f"Checked {structural_analysis.get('font_count', 0)} font(s), "
                f"{structural_analysis.get('image_count', 0)} image(s), annotations, and JavaScript."
            ),
            "evidence": f"JavaScript: {'Yes' if structural_analysis.get('has_javascript') else 'No'}",
        })

    elif category == "docx":
        docx_res = analyse_docx_metadata_and_structure(file_path)
        metadata_analysis = docx_res.get("metadata", {})
        structural_analysis = docx_res.get("structure", {})
        all_findings.extend(docx_res.get("findings", []))

        checks.append({
            "name": "DOCX Core Properties",
            "status": "warning" if any(f["category"] == "metadata" for f in docx_res["findings"]) else "passed",
            "result": "Inspected",
            "explanation": "Checked author, revision count, and creation/modification timestamps.",
            "evidence": f"Revision: {metadata_analysis.get('revision', 'N/A')} · Author: {metadata_analysis.get('author', 'N/A')}",
        })
        checks.append({
            "name": "DOCX Structure & Macros",
            "status": "warning" if structural_analysis.get("has_macros") or structural_analysis.get("has_tracked_changes") else "passed",
            "result": "Indicators found" if (structural_analysis.get("has_macros") or structural_analysis.get("has_tracked_changes")) else "Clean structure",
            "explanation": "Checked for VBA macros, unaccepted tracked changes, and review comments.",
            "evidence": f"Media items: {structural_analysis.get('embedded_media_count', 0)}",
        })

    elif category == "image":
        img_res = analyse_image_metadata(file_path)
        metadata_analysis = img_res.get("metadata", {})
        all_findings.extend(img_res.get("findings", []))
        checks.append({
            "name": "Image Metadata & EXIF",
            "status": "warning" if any(f["severity"] in ("medium", "high") for f in img_res["findings"]) else "passed",
            "result": "Inspected",
            "explanation": f"Inspected {metadata_analysis.get('format', 'image')} ({metadata_analysis.get('width')}×{metadata_analysis.get('height')}px) EXIF/software tags.",
            "evidence": f"Software: {metadata_analysis.get('Software', 'None recorded')}",
        })

    # Check 4: Textual consistency (extract local text if not supplied)
    extracted_text = document_text or ""
    if not extracted_text:
        try:
            if category == "pdf":
                doc = fitz.open(file_path)
                extracted_text = "\n".join(p.get_text("text") for p in doc).strip()
                doc.close()
            elif category == "docx":
                import docx
                d = docx.Document(file_path)
                extracted_text = "\n".join(p.text for p in d.paragraphs if p.text.strip())
            elif category == "text":
                extracted_text = Path(file_path).read_text(encoding="utf-8", errors="replace")
        except Exception:
            extracted_text = ""

    if len(extracted_text.strip()) >= 50:
        try:
            text_res = await analyse_text_consistency(extracted_text, language)
            all_findings.extend(text_res.get("findings", []))
            checks.append({
                "name": "Textual Consistency Analysis",
                "status": "warning" if text_res.get("findings") else "passed",
                "result": text_res.get("overall_text_quality", "checked").replace("_", " ").title(),
                "explanation": "Checked names, dates, amounts, and legal terminology for internal contradictions.",
                "evidence": f"Detected type: {text_res.get('document_type_detected', 'Document')}",
            })
        except Exception as exc:
            checks.append({
                "name": "Textual Consistency Analysis",
                "status": "unavailable",
                "result": "Analysis unavailable",
                "explanation": f"AI textual consistency check could not complete ({exc}). Local checks still succeeded.",
                "evidence": None,
            })
    else:
        checks.append({
            "name": "Textual Consistency Analysis",
            "status": "info",
            "result": "Insufficient digital text",
            "explanation": "Document has fewer than 50 characters of selectable text (likely a scanned image).",
            "evidence": None,
        })

    # Check 5: Visual inspection for PDFs and Images
    if category in ("pdf", "image"):
        try:
            vis_res = await analyse_visual_authenticity(file_path, category)
            if vis_res.get("error"):
                checks.append({
                    "name": "Visual Forensics Inspection",
                    "status": "unavailable",
                    "result": "Analysis unavailable",
                    "explanation": vis_res["error"],
                    "evidence": None,
                })
            else:
                all_findings.extend(vis_res.get("findings", []))
                checks.append({
                    "name": "Visual Forensics Inspection",
                    "status": "warning" if vis_res.get("findings") else "passed",
                    "result": vis_res.get("overall_visual_quality", "checked").replace("_", " ").title(),
                    "explanation": "Inspected font uniformity, alignment, stamp/signature placement, and editing artifacts.",
                    "evidence": (
                        f"Visible signatures: {'Yes' if vis_res.get('has_visible_signatures') else 'No'} · "
                        f"Stamps: {'Yes' if vis_res.get('has_visible_stamps') else 'No'}"
                    ),
                })
        except Exception as exc:
            checks.append({
                "name": "Visual Forensics Inspection",
                "status": "unavailable",
                "result": "Analysis unavailable",
                "explanation": f"Visual inspection skipped: {exc}",
                "evidence": None,
            })

    # Compile risk level & verification status
    high_count = sum(1 for f in all_findings if f.get("severity") == "high")
    medium_count = sum(1 for f in all_findings if f.get("severity") == "medium")

    if high_count >= 1:
        risk_level = "High"
        verification_status = "Suspicious indicators detected"
        confidence = "High concern — manual verification strongly advised"
    elif medium_count >= 2:
        risk_level = "Medium"
        verification_status = "Suspicious indicators detected"
        confidence = "Moderate concern"
    elif medium_count == 1 or len(all_findings) > 0:
        risk_level = "Low"
        verification_status = "Minor observations noted"
        confidence = "Low concern"
    else:
        risk_level = "Low"
        verification_status = "No automated concerns detected"
        confidence = "No automated anomalies found"

    recommendations = [
        "Contact the issuing authority or institution directly to confirm authenticity.",
        "Compare with known genuine samples from the same issuing office.",
        "For high-stakes disputes, engage a certified forensic document examiner.",
    ]
    for f in all_findings:
        rec = f.get("recommendation", "").strip()
        if rec and rec not in recommendations:
            recommendations.append(rec)

    limitations = [
        "Automated digital inspection cannot conclusively prove or disprove authenticity.",
        "Absence of a digital signature does not establish that a document is fraudulent.",
        "Genuine-looking metadata can be altered or stripped by legitimate scanning tools.",
        "A clean automated report is NOT a legal certification of genuineness.",
    ]

    summary = (
        f"Completed {len(checks)} integrity, metadata, structural, and content checks on '{orig_name}' "
        f"({validation['actual_format'].upper()}, {validation['size_bytes']:,} bytes). "
        f"Status: {verification_status} ({len(all_findings)} finding(s) recorded)."
    )

    duration_ms = round((time.perf_counter() - t0) * 1000)

    return {
        "success": True,
        "job_id": job_id,
        "status": "completed",
        "verification_status": verification_status,
        "overall_risk_level": risk_level,
        "confidence": confidence,
        "document_info": {
            "filename": orig_name,
            "file_type": validation["actual_format"].upper(),
            "mime_type": mime_type or category,
            "file_size": validation["size_bytes"],
            "sha256": validation["sha256"],
            "metadata": metadata_analysis,
        },
        "checks": checks,
        "findings": all_findings,
        "recommendations": recommendations[:8],
        "summary": summary,
        "limitations": limitations,
        "metadata_analysis": metadata_analysis,
        "structural_analysis": structural_analysis,
        "duration_ms": duration_ms,
        "disclaimer": (
            "This automated assessment reports digital metadata, structural, and visual indicators only. "
            "It cannot conclusively certify or invalidate any legal document."
        ),
    }
