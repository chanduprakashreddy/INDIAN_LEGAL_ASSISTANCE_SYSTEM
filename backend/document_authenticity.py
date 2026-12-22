"""Advanced Document Authenticity & Forensic Verification Service (Module 2).

Performs multi-layered inspection across PDF, DOCX, and Image documents:
  1. File integrity & format verification (SHA-256, magic bytes, extension match)
  2. Cryptographic PDF digital signature & X.509 certificate inspection (cryptography + pypdf)
  3. Metadata & structural inspection (PDF incremental EOFs/JS/fonts, DOCX macros/revisions, Image EXIF)
  4. Content <-> metadata consistency cross-checks (internal dates vs file timestamps)
  5. Local visual forensics (Error Level Analysis heatmap & local noise variance uniformity)
  6. Optional AI textual & multimodal visual inspection (graceful unavailable state if offline)

NEVER fabricates authenticity scores, certificates, or definitive fake/genuine verdicts.
Distinguishes cryptographic checks, algorithmic indicators, and limitations transparently.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import cv2
import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ExifTags
from pypdf import PdfReader

from document_image_processing import load_image, save_image
from document_pipeline import ENHANCED_DIR, validate_uploaded_file
from document_shared import extract_rich_document_context
from llm import complete_text


# ── 1. Cryptographic PDF Digital Signature Verification ─────────

def verify_pdf_signatures(file_path: str) -> dict[str, Any]:
    """Inspect PDF /Sig fields, ByteRange coverage, and embedded PKCS#7 X.509 certificates."""
    raw_bytes = Path(file_path).read_bytes()
    file_len = len(raw_bytes)
    signatures: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    try:
        reader = PdfReader(file_path)
        fields = reader.get_fields() or {}
        for fname, field in fields.items():
            if field.get("/FT") != "/Sig":
                continue
            val = field.get("/V")
            if not val:
                signatures.append({
                    "field_name": fname,
                    "signed": False,
                    "summary": "Empty signature placeholder field (not signed).",
                })
                continue

            sig_obj = val.get_object() if hasattr(val, "get_object") else val
            byte_range = [int(x) for x in sig_obj.get("/ByteRange", [])]
            subfilter = str(sig_obj.get("/SubFilter", ""))
            signer_name = str(sig_obj.get("/Name", "") or "")
            reason = str(sig_obj.get("/Reason", "") or "")
            sign_time = str(sig_obj.get("/M", "") or "")
            contents = sig_obj.get("/Contents")

            # Check ByteRange coverage
            covers_full = False
            coverage_note = "ByteRange unavailable"
            if len(byte_range) == 4:
                end_offset = byte_range[2] + byte_range[3]
                covers_full = (byte_range[0] == 0) and (end_offset == file_len)
                if covers_full:
                    coverage_note = f"Covers full file (0..{file_len} bytes)"
                else:
                    trailing = max(0, file_len - end_offset)
                    coverage_note = f"Covers {end_offset}/{file_len} bytes ({trailing} byte(s) appended after signature)"
                    findings.append({
                        "category": "signature",
                        "severity": "medium",
                        "page": None,
                        "description": f"Bytes appended after digital signature '{fname}'",
                        "details": coverage_note,
                        "possible_explanation": "Can indicate post-signing annotations, incremental saves, or unauthorized modification.",
                        "recommendation": "Inspect the signed revision in Adobe Acrobat or a dedicated PAdES verifier.",
                    })

            # Parse DER PKCS#7 / CMS certificates via cryptography
            cert_infos: list[dict[str, Any]] = []
            cert_status = "Certificate blob unreadable"
            if contents is not None:
                der_bytes = bytes(contents)
                # Trim trailing zero-padding common in PDF /Contents placeholders
                der_trimmed = der_bytes.rstrip(b"\x00")
                try:
                    from cryptography.hazmat.primitives.serialization import pkcs7
                    certs = pkcs7.load_der_pkcs7_certificates(der_trimmed)
                    now_utc = datetime.now(timezone.utc)
                    for c in certs:
                        expired = c.not_valid_after_utc < now_utc
                        not_yet = c.not_valid_before_utc > now_utc
                        self_signed = (c.issuer == c.subject)
                        cert_infos.append({
                            "subject": c.subject.rfc4514_string(),
                            "issuer": c.issuer.rfc4514_string(),
                            "serial_number": hex(c.serial_number),
                            "valid_from": c.not_valid_before_utc.isoformat(),
                            "valid_until": c.not_valid_after_utc.isoformat(),
                            "expired_now": expired,
                            "not_yet_valid": not_yet,
                            "self_signed": self_signed,
                        })
                        if not signer_name:
                            for attr in c.subject:
                                if attr.oid._name == "commonName":
                                    signer_name = str(attr.value)
                                    break
                    if cert_infos:
                        c0 = cert_infos[0]
                        if c0["expired_now"]:
                            cert_status = "Signer certificate is currently expired"
                        elif c0["self_signed"]:
                            cert_status = "Self-signed certificate (not anchored to a trusted CA)"
                        else:
                            cert_status = "Embedded X.509 certificate extracted (CA chain trust requires online/OS store)"
                except Exception as exc:
                    cert_status = f"Could not parse PKCS#7 certificate ({type(exc).__name__})"

            signatures.append({
                "field_name": fname,
                "signed": True,
                "signer_name": signer_name or "Unknown",
                "subfilter": subfilter,
                "reason": reason or None,
                "signing_time": sign_time or None,
                "covers_full_document": covers_full,
                "coverage_note": coverage_note,
                "certificate_status": cert_status,
                "certificates": cert_infos,
                "cryptographic_trust_verified": False,
                "note": "Embedded CMS certificate & ByteRange parsed; full CA trust chain / CRL / OCSP revocation requires an online PKI verifier.",
            })
    except Exception as exc:
        return {
            "has_digital_signature": False,
            "signatures": [],
            "findings": [],
            "summary": f"Signature field inspection error: {exc}",
        }

    if not signatures:
        return {
            "has_digital_signature": False,
            "signatures": [],
            "findings": [],
            "summary": "No embedded cryptographic PDF signature fields found (absence of a digital signature does NOT prove forgery).",
        }

    return {
        "has_digital_signature": any(s.get("signed") for s in signatures),
        "signatures": signatures,
        "findings": findings,
        "summary": f"Found {len(signatures)} PDF signature field(s); ByteRange coverage and X.509 certificates inspected.",
    }


# ── 2. PDF Metadata & Structural Analysis ───────────────────────

def analyse_pdf_metadata_and_structure(file_path: str) -> dict[str, Any]:
    doc = fitz.open(file_path)
    meta = doc.metadata or {}
    findings: list[dict[str, Any]] = []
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

    editing_tools = ["photoshop", "gimp", "inkscape", "illustrator", "paint", "canva", "foxit editor", "nitro"]
    for tool in editing_tools:
        if tool in creator.lower() or tool in producer.lower():
            findings.append({
                "category": "metadata",
                "severity": "medium",
                "page": None,
                "description": "Image/design editing software detected in PDF metadata",
                "details": f"Creator/Producer reports '{creator or producer}'.",
                "possible_explanation": "Document may have been exported or assembled in graphic/PDF editing software.",
                "recommendation": "Verify provenance directly with the issuing authority.",
            })

    if creation_date and mod_date:
        c_date = _parse_pdf_date(creation_date)
        m_date = _parse_pdf_date(mod_date)
        if c_date and m_date and m_date < c_date:
            findings.append({
                "category": "metadata",
                "severity": "high",
                "page": None,
                "description": "PDF modification date precedes creation date",
                "details": f"Creation: {c_date}, Modified: {m_date}.",
                "possible_explanation": "System clock error during export or manual metadata alteration.",
                "recommendation": "Request original issued file.",
            })

    if not creator and not producer:
        findings.append({
            "category": "metadata",
            "severity": "low",
            "page": None,
            "description": "No creator or producer metadata present",
            "details": "Creation software metadata is blank.",
            "possible_explanation": "Many scanner utilities and privacy tools strip metadata by default.",
            "recommendation": "Not suspicious on its own; verify content through other checks.",
        })

    # Structure
    raw_bytes = Path(file_path).read_bytes()
    eof_count = raw_bytes.count(b"%%EOF")
    metadata_info["eof_markers"] = eof_count
    if eof_count > 2:
        findings.append({
            "category": "structural",
            "severity": "low",
            "page": None,
            "description": f"Multiple PDF incremental revisions ({eof_count} %%EOF markers)",
            "details": "PDF was incrementally updated after initial creation.",
            "possible_explanation": "Normal when forms are filled, annotations added, or e-signed sequentially.",
            "recommendation": "Compare revision history if strict single-write issuance is required.",
        })

    all_fonts: set[str] = set()
    total_images = 0
    has_annotations = False
    has_javascript = False

    for page_num in range(len(doc)):
        page = doc[page_num]
        for font in page.get_fonts():
            all_fonts.add(font[3] if len(font) > 3 else "Unknown")
        total_images += len(page.get_images())
        for annot in (page.annots() or []):
            has_annotations = True
            if annot.type[0] in (8, 9):
                findings.append({
                    "category": "structural",
                    "severity": "medium",
                    "page": page_num + 1,
                    "description": f"Embedded attachment annotation on Page {page_num + 1}",
                    "details": f"Annotation type: {annot.type[1]}",
                    "possible_explanation": "Attached annotation object inside PDF.",
                    "recommendation": "Inspect attached object.",
                })

    if len(all_fonts) > 10:
        findings.append({
            "category": "structural",
            "severity": "low",
            "page": None,
            "description": f"High number of distinct embedded fonts ({len(all_fonts)})",
            "details": f"Fonts: {', '.join(sorted(all_fonts)[:8])}…",
            "possible_explanation": "Can occur in multi-section merged documents or when different text blocks are overlaid.",
            "recommendation": "Check whether font variations align with separate annexures.",
        })

    for xref in range(1, min(doc.xref_length(), 500)):
        try:
            obj = doc.xref_object(xref)
            if "/JavaScript" in obj or "/JS " in obj:
                has_javascript = True
                findings.append({
                    "category": "structural",
                    "severity": "high",
                    "page": None,
                    "description": "Embedded JavaScript detected in PDF",
                    "details": "Executable /JavaScript object found.",
                    "possible_explanation": "Dynamic form script or potentially unsafe PDF payload.",
                    "recommendation": "Do not enable JavaScript execution in your PDF viewer.",
                })
                break
        except Exception:
            continue

    doc.close()
    return {
        "metadata": metadata_info,
        "structure": {
            "page_count": metadata_info["page_count"],
            "font_count": len(all_fonts),
            "fonts_used": sorted(all_fonts),
            "image_count": total_images,
            "has_annotations": has_annotations,
            "has_javascript": has_javascript,
            "eof_markers": eof_count,
        },
        "findings": findings,
    }


def _parse_pdf_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    clean = re.sub(r"[^0-9]", "", date_str.replace("D:", "").split("+")[0].split("-")[0].split("Z")[0])
    for n, fmt in ((14, "%Y%m%d%H%M%S"), (12, "%Y%m%d%H%M"), (8, "%Y%m%d")):
        if len(clean) >= n:
            try:
                return datetime.strptime(clean[:n], fmt)
            except ValueError:
                continue
    return None


# ── 3. DOCX Metadata & Structural Analysis ──────────────────────

def analyse_docx_forensics(file_path: str) -> dict[str, Any]:
    import docx

    findings: list[dict[str, Any]] = []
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

    if cp.created and cp.modified and cp.modified < cp.created:
        findings.append({
            "category": "metadata",
            "severity": "high",
            "page": 1,
            "description": "DOCX modified timestamp precedes created timestamp",
            "details": f"Created: {cp.created}, Modified: {cp.modified}.",
            "possible_explanation": "Clock mismatch or property editing.",
            "recommendation": "Verify final version with document creator.",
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
                "page": 1,
                "description": "Embedded VBA macro binary detected",
                "details": "vbaProject.bin found inside OOXML package.",
                "possible_explanation": "Macro-enabled template or potentially unsafe active script.",
                "recommendation": "Do not enable macros.",
            })

        if "word/comments.xml" in names:
            struct["has_comments"] = True
            findings.append({
                "category": "structural",
                "severity": "low",
                "page": 1,
                "description": "Embedded review comments present",
                "details": "word/comments.xml detected.",
                "possible_explanation": "Document retains draft review history.",
                "recommendation": "Confirm comments were resolved prior to execution.",
            })

        if "word/document.xml" in names:
            xml_text = zf.read("word/document.xml").decode("utf-8", errors="ignore")
            if "<w:ins " in xml_text or "<w:del " in xml_text:
                struct["has_tracked_changes"] = True
                findings.append({
                    "category": "structural",
                    "severity": "medium",
                    "page": 1,
                    "description": "Unaccepted tracked changes (<w:ins> / <w:del>) detected",
                    "details": "Document XML contains unaccepted insertions or deletions.",
                    "possible_explanation": "Draft revisions were left unaccepted.",
                    "recommendation": "Review tracked edits to establish final agreed terms.",
                })

    return {"metadata": meta, "structure": struct, "findings": findings}


# ── 4. Local Image Visual Forensics (ELA + Spatial Noise Map) ───

def run_local_visual_forensics(
    file_path: str,
    category: str,
    result_dir: Path,
    job_id: str,
) -> dict[str, Any]:
    """Run Error Level Analysis (ELA) and local spatial noise consistency on
    an Image or PDF page 1. Clearly reports results as indicative only."""
    findings: list[dict[str, Any]] = []
    if category == "pdf":
        doc = fitz.open(file_path)
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(140 / 72.0, 140 / 72.0))
        doc.close()
        arr = np.frombuffer(pix.tobytes("png"), dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    else:
        bgr = load_image(file_path, max_dim=1800)

    # Error Level Analysis (90% JPEG re-compression residual)
    ok, enc = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    ela_heatmap_url = None
    ela_stats: dict[str, Any] = {}

    if ok:
        recomp = cv2.imdecode(enc, cv2.IMREAD_COLOR)
        diff = cv2.absdiff(bgr, recomp).astype(np.float32)
        ela_gray = np.mean(diff, axis=2)
        ela_vis = np.clip(ela_gray * 12.0, 0, 255).astype(np.uint8)
        ela_color = cv2.applyColorMap(ela_vis, cv2.COLORMAP_JET)
        save_image(ela_color, result_dir / "ela_heatmap.png")
        ela_heatmap_url = f"/api/document-intelligence/files/auth_{job_id}/ela_heatmap.png"

        # 8x8 block residual comparison
        h, w = ela_gray.shape
        bh, bw = max(16, h // 8), max(16, w // 8)
        block_means = [
            float(np.mean(ela_gray[r:r + bh, c:c + bw]))
            for r in range(0, h - bh + 1, bh)
            for c in range(0, w - bw + 1, bw)
        ]
        med_ela = float(np.median(block_means)) if block_means else 0.0
        max_ela = float(max(block_means)) if block_means else 0.0
        ela_ratio = round(max_ela / max(0.5, med_ela), 2)
        ela_stats = {
            "median_block_ela": round(med_ela, 2),
            "max_block_ela": round(max_ela, 2),
            "ela_outlier_ratio": ela_ratio,
        }
        if ela_ratio > 6.5 and max_ela > 9.0:
            findings.append({
                "category": "visual_forensics",
                "severity": "low",
                "page": 1,
                "description": f"Localized compression error-level variance (ratio {ela_ratio}×)",
                "details": f"Max block ELA={max_ela:.1f} vs median={med_ela:.1f}.",
                "possible_explanation": "Can reflect high-contrast edges/stamps OR localized digital pasting/re-saving (indicative only, not proof of tampering).",
                "recommendation": "Inspect the ELA heatmap visually and compare with physical/original scan.",
            })

    # Local noise uniformity across 4x4 grid in low-gradient pixels
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F))
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)
    flat = grad < 14.0

    h, w = gray.shape
    th, tw = max(32, h // 4), max(32, w // 4)
    tile_noises: list[float] = []
    for r in range(0, h - th + 1, th):
        for c in range(0, w - tw + 1, tw):
            patch_flat = flat[r:r + th, c:c + tw]
            if int(np.sum(patch_flat)) > 200:
                tile_noises.append(float(np.median(lap[r:r + th, c:c + tw][patch_flat])))
    noise_ratio = round(max(tile_noises) / max(0.5, min(tile_noises)), 2) if len(tile_noises) >= 4 else 1.0
    ela_stats["spatial_noise_ratio"] = noise_ratio

    return {
        "ela_heatmap_url": ela_heatmap_url,
        "forensic_metrics": ela_stats,
        "findings": findings,
    }


# ── 5. Content <-> Metadata Consistency Cross-Checks ────────────

def check_content_metadata_consistency(
    ctx: dict[str, Any],
) -> list[dict[str, Any]]:
    """Cross-check dates inside document text against file creation/modification timestamps."""
    findings: list[dict[str, Any]] = []
    meta = ctx.get("metadata", {})
    raw_c = str(meta.get("creationDate") or meta.get("created") or "")
    if not raw_c:
        return findings

    c_dt = _parse_pdf_date(raw_c) if raw_c.startswith("D:") else None
    if c_dt is None:
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", raw_c)
        if m:
            try:
                c_dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                c_dt = None
    if c_dt is None:
        return findings

    # Check if document text explicitly cites years noticeably AFTER file creation year
    for d_ent in ctx.get("entities", {}).get("dates", [])[:15]:
        ym = re.search(r"\b(19\d{2}|20\d{2})\b", d_ent["value"])
        if ym:
            text_year = int(ym.group(1))
            if text_year > c_dt.year + 1 and c_dt.year >= 2000:
                findings.append({
                    "category": "consistency",
                    "severity": "medium",
                    "page": d_ent["page"],
                    "description": f"Text date ({d_ent['value']}) is later than file creation year ({c_dt.year})",
                    "details": f"Page {d_ent['page']}: '{d_ent['context'][:100]}' vs file creation {c_dt.date()}.",
                    "possible_explanation": "Can indicate a future expiry/hearing deadline OR a wrong system clock OR an older file template reused after its creation timestamp.",
                    "recommendation": "Confirm whether the date refers to a future deadline/term.",
                })
                break
    return findings


# ── 6. AI Textual & Multimodal Inspections (Optional) ───────────

async def analyse_text_consistency(text: str, language: str = "en") -> dict[str, Any]:
    if not text or len(text.strip()) < 50:
        return {"findings": [], "overall_text_quality": "insufficient_text", "document_type_detected": "unknown"}

    from prompts import language_label
    lang = language_label(language)

    messages = [
        {"role": "system", "content": (
            "You are a forensic document analyst specializing in Indian legal documents. "
            "Inspect the text for objective internal inconsistencies (conflicting dates/amounts/names, missing standard clauses).\n"
            "Report OBSERVATIONS only; never declare a document fake or genuine.\n"
            'Return ONLY valid JSON: {"findings": [{"title": str, "detail": str, "severity": "low"|"medium"|"high", "recommendation": str}], '
            '"overall_text_quality": "consistent"|"mostly_consistent"|"some_inconsistencies"|"notable_inconsistencies", '
            '"document_type_detected": str}'
        )},
        {"role": "user", "content": f"Analyse this document text ({lang}):\n\n{text[:8000]}"},
    ]
    raw = await complete_text(messages)
    return _parse_findings_json(raw, "textual", "overall_text_quality")


async def analyse_visual_authenticity(file_path: str, category: str) -> dict[str, Any]:
    import httpx

    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key:
        return {"findings": [], "error": "Visual AI check unavailable (API key not configured)."}
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    if category == "pdf":
        doc = fitz.open(file_path)
        img_bytes = doc[0].get_pixmap(matrix=fitz.Matrix(150 / 72.0, 150 / 72.0)).tobytes("png")
        doc.close()
    else:
        with Image.open(file_path) as im:
            im.load()
            if max(im.size) > 1800:
                im.thumbnail((1800, 1800))
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="PNG")
            img_bytes = buf.getvalue()

    b64 = base64.b64encode(img_bytes).decode("utf-8")
    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": (
                    "Inspect this legal document image for visual forensic indicators (pasted regions, "
                    "mismatched fonts/alignment, unusual stamp/signature artifacts). Report OBSERVATIONS only; never declare fake/genuine. "
                    'Return ONLY valid JSON: {"findings": [{"title": str, "detail": str, "severity": "low"|"medium"|"high", "recommendation": str}], '
                    '"overall_visual_quality": "clean"|"minor_irregularities"|"notable_irregularities", '
                    '"has_visible_signatures": bool, "has_visible_stamps": bool}'
                )},
                {"inline_data": {"mime_type": "image/png", "data": b64}},
            ],
        }],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 4096},
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.post(url, json=body)
    if response.status_code >= 400:
        return {"findings": [], "error": f"Visual AI check unavailable (HTTP {response.status_code})."}
    data = response.json()
    raw_text = "".join(
        p.get("text", "")
        for c in data.get("candidates", [])
        for p in c.get("content", {}).get("parts", [])
    )
    return _parse_findings_json(raw_text, "visual", "overall_visual_quality")


def _parse_findings_json(raw: str, category: str, quality_key: str) -> dict[str, Any]:
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    candidate = (fenced.group(1) if fenced else raw).strip()
    start, end = candidate.find("{"), candidate.rfind("}")
    if start == -1 or end == -1:
        return {"findings": [], quality_key: "unknown"}
    try:
        parsed = json.loads(candidate[start:end + 1])
        findings = [
            {
                "category": category,
                "severity": str(f.get("severity", "low")).lower(),
                "page": 1,
                "description": str(f.get("title", "Observation")),
                "details": str(f.get("detail", "")),
                "possible_explanation": "Automated AI observation; verify visually.",
                "recommendation": str(f.get("recommendation", "")),
            }
            for f in parsed.get("findings", [])
            if isinstance(f, dict)
        ]
        return {**parsed, "findings": findings}
    except (json.JSONDecodeError, ValueError):
        return {"findings": [], quality_key: "unknown"}


def _write_authenticity_report(result_dir: Path, filename: str, data: dict[str, Any]) -> str:
    lines = [
        f"# Authenticity & Forensic Verification Report: {filename}",
        "",
        f"- **Verification Status:** {data.get('verification_status', '')}",
        f"- **Risk Indicator:** {data.get('overall_risk_level', '')}",
        f"- **SHA-256:** `{data.get('document_info', {}).get('sha256', '')}`",
        "",
        "## Summary",
        str(data.get("summary", "")),
        "",
        "## Verification Checks",
    ]
    for chk in data.get("checks", []):
        lines.append(f"- **{chk['name']}** [{chk['result']}]: {chk['explanation']}")
    lines.extend(["", "## Findings"])
    if not data.get("findings"):
        lines.append("No anomalies flagged.")
    else:
        for i, f in enumerate(data["findings"], 1):
            lines.append(f"{i}. **[{f['severity'].upper()}] ({f['category']})** {f['description']} — {f['details']}")
    lines.extend(["", "## Limitations", *[f"- {l}" for l in data.get("limitations", [])]])

    p = result_dir / "authenticity_report.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p.name


# ── Main Authenticity Assessment Entry Point ────────────────────

async def assess_authenticity(
    file_path: str,
    mime_type: str,
    language: str = "en",
    document_text: Optional[str] = None,
    original_filename: Optional[str] = None,
) -> dict[str, Any]:
    """Run comprehensive authenticity & forensic verification on Image, PDF, or DOCX."""
    t0 = time.perf_counter()
    validation = validate_uploaded_file(file_path, mime_type)
    category = validation["category"]
    orig_name = original_filename or Path(file_path).name

    job_id = uuid.uuid4().hex[:12]
    result_dir = ENHANCED_DIR / f"auth_{job_id}"
    result_dir.mkdir(parents=True, exist_ok=True)

    ctx = await extract_rich_document_context(
        file_path, mime_type, original_filename=orig_name, render_previews=False
    )

    all_findings: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    metadata_analysis: dict[str, Any] = ctx.get("metadata", {})
    structural_analysis: dict[str, Any] = ctx.get("structure", {})
    sig_info: Optional[dict[str, Any]] = None
    ela_heatmap_url: Optional[str] = None
    forensic_metrics: dict[str, Any] = {}

    # 1. File Integrity & Extension Match
    checks.append({
        "name": "File Format & SHA-256 Integrity",
        "status": "warning" if validation["extension_mismatch"] else "passed",
        "inspected": "File header magic bytes, size, and SHA-256 digest",
        "result": "Extension mismatch" if validation["extension_mismatch"] else "Verified",
        "explanation": (
            f"Internal format '{validation['actual_format']}' differs from filename extension."
            if validation["extension_mismatch"]
            else f"Valid {validation['actual_format'].upper()} package matching its extension."
        ),
        "evidence": f"SHA-256: {validation['sha256']}",
        "limitation": "File hashes prove byte integrity from upload time, not original authorship.",
    })
    if validation["extension_mismatch"]:
        all_findings.append({
            "category": "integrity",
            "severity": "medium",
            "page": None,
            "description": "Filename extension does not match internal format",
            "details": f"Actual format is '{validation['actual_format']}'.",
            "possible_explanation": "File was renamed manually or saved with incorrect extension.",
            "recommendation": "Confirm source of file.",
        })

    # 2. Format-specific metadata, structure, and cryptographic signatures
    if category == "pdf":
        pdf_res = analyse_pdf_metadata_and_structure(file_path)
        metadata_analysis = {**metadata_analysis, **pdf_res["metadata"]}
        structural_analysis = {**structural_analysis, **pdf_res["structure"]}
        all_findings.extend(pdf_res["findings"])

        sig_info = verify_pdf_signatures(file_path)
        all_findings.extend(sig_info["findings"])

        has_sig = sig_info["has_digital_signature"]
        checks.append({
            "name": "Cryptographic Digital Signatures",
            "status": "passed" if has_sig and not sig_info["findings"] else ("warning" if sig_info["findings"] else "info"),
            "inspected": "PDF /Sig fields, /ByteRange coverage, PKCS#7 / CMS X.509 certificates",
            "result": "Signature parsed" if has_sig else "No digital signature",
            "explanation": sig_info["summary"],
            "evidence": (
                f"Signer(s): {', '.join(s.get('signer_name', 'Unknown') for s in sig_info['signatures'])}"
                if sig_info["signatures"]
                else f"Incremental EOF markers: {metadata_analysis.get('eof_markers', 1)}"
            ),
            "limitation": "Root CA chain & revocation (CRL/OCSP) verification requires an online PKI trust store.",
        })

        checks.append({
            "name": "PDF Metadata & Structural Integrity",
            "status": "warning" if any(f["severity"] in ("medium", "high") for f in pdf_res["findings"]) else "passed",
            "inspected": "Creator/producer metadata, timestamps, fonts, annotations, JavaScript, %%EOF revisions",
            "result": "Observations noted" if pdf_res["findings"] else "No anomalies",
            "explanation": f"Inspected {structural_analysis['page_count']} page(s), {structural_analysis['font_count']} font(s), {structural_analysis['eof_markers']} EOF marker(s).",
            "evidence": f"Creator: {metadata_analysis.get('creator', 'N/A')} | Producer: {metadata_analysis.get('producer', 'N/A')}",
            "limitation": "Legitimate scanners and PDF writers frequently strip or omit creator metadata.",
        })

    elif category == "docx":
        docx_res = analyse_docx_forensics(file_path)
        metadata_analysis = {**metadata_analysis, **docx_res["metadata"]}
        structural_analysis = {**structural_analysis, **docx_res["structure"]}
        all_findings.extend(docx_res["findings"])

        checks.append({
            "name": "DOCX Metadata & OOXML Forensics",
            "status": "warning" if any(f["severity"] in ("medium", "high") for f in docx_res["findings"]) else "passed",
            "inspected": "OOXML core properties, VBA macros, tracked changes, review comments",
            "result": "Indicators noted" if docx_res["findings"] else "Clean OOXML package",
            "explanation": f"Revision={metadata_analysis.get('revision', 'N/A')}, Macros={'Yes' if structural_analysis['has_macros'] else 'No'}, TrackedChanges={'Yes' if structural_analysis['has_tracked_changes'] else 'No'}.",
            "evidence": f"Author: {metadata_analysis.get('author', 'N/A')} | Last modified by: {metadata_analysis.get('last_modified_by', 'N/A')}",
            "limitation": "Word XML metadata can be edited in any ZIP/XML editor.",
        })

    elif category == "image":
        with Image.open(file_path) as im:
            exif = im.getexif()
            sw = ""
            if exif:
                for tid, val in exif.items():
                    if ExifTags.TAGS.get(tid) == "Software":
                        sw = str(val)
            if any(t in sw.lower() for t in ("photoshop", "gimp", "canva", "pixlr", "lightroom")):
                all_findings.append({
                    "category": "metadata",
                    "severity": "medium",
                    "page": 1,
                    "description": f"Image editing software in EXIF: '{sw}'",
                    "details": f"EXIF Software tag identifies '{sw}'.",
                    "possible_explanation": "Image was cropped, resized, or edited in graphic software.",
                    "recommendation": "Request unedited camera original if contested.",
                })
        checks.append({
            "name": "Image Metadata & EXIF Inspection",
            "status": "warning" if any(f["category"] == "metadata" for f in all_findings) else "passed",
            "inspected": "Image container format, resolution, DPI, and EXIF tags",
            "result": "Inspected",
            "explanation": f"{metadata_analysis.get('format')} ({metadata_analysis.get('width')}×{metadata_analysis.get('height')}px).",
            "evidence": f"EXIF Software: {metadata_analysis.get('Software', 'None recorded')}",
            "limitation": "Messaging apps (e.g. WhatsApp) strip EXIF metadata routinely.",
        })

    # 3. Content <-> Metadata Consistency
    cons_findings = check_content_metadata_consistency(ctx)
    all_findings.extend(cons_findings)
    checks.append({
        "name": "Content vs. Metadata Cross-Check",
        "status": "warning" if cons_findings else "passed",
        "inspected": "Document text dates compared against embedded creation/modification timestamps",
        "result": f"{len(cons_findings)} note(s)" if cons_findings else "Consistent",
        "explanation": "Checked whether dates stated inside text conflict unreasonably with file metadata.",
        "evidence": f"Extracted dates checked: {len(ctx.get('entities', {}).get('dates', []))}",
        "limitation": "Future agreement expiry dates or hearing dates are legitimately later than file creation dates.",
    })

    # 4. Local Visual Forensics (ELA + Spatial Noise Map) for PDF & Images
    if category in ("pdf", "image"):
        vis_local = run_local_visual_forensics(file_path, category, result_dir, job_id)
        ela_heatmap_url = vis_local["ela_heatmap_url"]
        forensic_metrics = vis_local["forensic_metrics"]
        all_findings.extend(vis_local["findings"])
        checks.append({
            "name": "Error Level Analysis (ELA) & Spatial Noise Consistency",
            "status": "warning" if vis_local["findings"] else "passed",
            "inspected": "JPEG re-compression residuals & 4×4 spatial noise distribution",
            "result": f"ELA outlier ratio {forensic_metrics.get('ela_outlier_ratio', 1.0)}×",
            "explanation": "Examined block compression differences and noise consistency for signs of localized pasting.",
            "evidence": f"Noise spatial spread ratio: {forensic_metrics.get('spatial_noise_ratio', 1.0)}×",
            "limitation": "ELA & noise variance are indicative only; physical scan lighting and sharp text naturally raise local residuals.",
        })

    # 5. Optional AI Textual & Visual Consistency (graceful offline degradation)
    extracted_text = document_text or ctx.get("full_text", "")
    if len(extracted_text.strip()) >= 50:
        try:
            txt_ai = await analyse_text_consistency(extracted_text, language)
            all_findings.extend(txt_ai.get("findings", []))
            checks.append({
                "name": "AI Textual Consistency Inspection",
                "status": "warning" if txt_ai.get("findings") else "passed",
                "inspected": "Internal text dates, names, amounts, and terminology",
                "result": str(txt_ai.get("overall_text_quality", "checked")).replace("_", " ").title(),
                "explanation": "Reviewed document text for contradictory details.",
                "evidence": f"Detected type: {txt_ai.get('document_type_detected', 'Document')}",
                "limitation": "AI text review is probabilistic and must be verified against source records.",
            })
        except Exception as exc:
            checks.append({
                "name": "AI Textual Consistency Inspection",
                "status": "unavailable",
                "inspected": "Textual consistency via AI",
                "result": "Technical verification unavailable",
                "explanation": f"AI service unreachable ({type(exc).__name__}); local forensic checks completed normally.",
                "evidence": None,
                "limitation": "Requires active Gemini API connectivity.",
            })

    if category in ("pdf", "image"):
        try:
            vis_ai = await analyse_visual_authenticity(file_path, category)
            if vis_ai.get("error"):
                checks.append({
                    "name": "AI Visual Forensics Inspection",
                    "status": "unavailable",
                    "inspected": "Visual alignment & stamps via vision model",
                    "result": "Technical verification unavailable",
                    "explanation": vis_ai["error"],
                    "evidence": None,
                    "limitation": "Requires active Gemini Vision API connectivity.",
                })
            else:
                all_findings.extend(vis_ai.get("findings", []))
                checks.append({
                    "name": "AI Visual Forensics Inspection",
                    "status": "warning" if vis_ai.get("findings") else "passed",
                    "inspected": "Visual uniformity, stamp/signature placement, typography",
                    "result": str(vis_ai.get("overall_visual_quality", "checked")).replace("_", " ").title(),
                    "explanation": "Inspected page rendering for irregular overlays or visual splicing.",
                    "evidence": f"Visible signatures: {'Yes' if vis_ai.get('has_visible_signatures') else 'No'} · Stamps: {'Yes' if vis_ai.get('has_visible_stamps') else 'No'}",
                    "limitation": "Visual inspection cannot detect well-forged physical documents scanned cleanly.",
                })
        except Exception as exc:
            checks.append({
                "name": "AI Visual Forensics Inspection",
                "status": "unavailable",
                "inspected": "Visual alignment via vision model",
                "result": "Technical verification unavailable",
                "explanation": f"Visual AI skipped ({type(exc).__name__}).",
                "evidence": None,
                "limitation": "Requires active Gemini Vision API connectivity.",
            })

    # Calibrated Overall Assessment (no invented percentage scores!)
    high_cnt = sum(1 for f in all_findings if f.get("severity") == "high")
    med_cnt = sum(1 for f in all_findings if f.get("severity") == "medium")

    if high_cnt >= 1:
        risk_level = "High"
        verification_status = "Potential anomalies detected"
        confidence = "Substantial structural/metadata indicators require manual review"
    elif med_cnt >= 1:
        risk_level = "Medium"
        verification_status = "Potential anomalies detected"
        confidence = "Moderate indicators observed; corroborate with issuing authority"
    elif len(all_findings) > 0:
        risk_level = "Low"
        verification_status = "Minor observations noted"
        confidence = "Low-severity metadata/forensic observations only"
    else:
        risk_level = "Low"
        verification_status = "No significant authenticity anomalies detected"
        confidence = "Checks completed without significant automated anomalies"

    recommendations = [
        "Confirm document validity directly with the issuing authority or official portal.",
        "Compare layout, serial numbers, and seals against known genuine originals.",
    ]
    for f in all_findings:
        rec = f.get("recommendation", "").strip()
        if rec and rec not in recommendations:
            recommendations.append(rec)

    limitations = [
        "Automated forensic inspection detects digital anomalies and metadata indicators; it NEVER proves a document is genuine or definitively forged.",
        "Absence of a digital signature does NOT imply forgery.",
        "ELA and noise variance can highlight normal high-contrast stamps or physical scanner artifacts.",
        "Cryptographic CA root trust & revocation checks require an online OS/PKI verifier.",
    ]

    summary = (
        f"Executed {len(checks)} forensic, integrity, structural, and consistency checks on '{orig_name}' "
        f"({validation['actual_format'].upper()}, {validation['size_bytes']:,} bytes). "
        f"Assessment: {verification_status} ({len(all_findings)} finding(s))."
    )

    result = {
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
        "signature_verification": sig_info,
        "ela_heatmap_url": ela_heatmap_url,
        "forensic_metrics": forensic_metrics,
        "checks": checks,
        "findings": all_findings,
        "recommendations": recommendations[:8],
        "summary": summary,
        "limitations": limitations,
        "metadata_analysis": metadata_analysis,
        "structural_analysis": structural_analysis,
        "duration_ms": round((time.perf_counter() - t0) * 1000),
        "disclaimer": (
            "Forensic checks report observed digital indicators only and cannot certify legal genuineness."
        ),
    }

    rep_name = _write_authenticity_report(result_dir, orig_name, result)
    result["report_download_url"] = f"/api/document-intelligence/files/auth_{job_id}/{rep_name}"
    return result
