"""Unified Document Processing Architecture for LexAI.

Provides structured layers for:
  A. File Validation Layer (magic bytes, size, corruption checks, safe paths)
  B. File Type Detection Layer (Image, PDF digital/scanned/mixed, DOCX, Text)
  C. Document Extraction Layer (Image decode, PDF page inspect/render, DOCX OOXML media)
  D. Processing Engine (Enhancement & Restoration)
  E. Document Reconstruction Layer (Image, PDF, DOCX output generation)
  F. Result Management Layer (hashes, job IDs, page/image-level status, URLs)
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Optional

import fitz  # PyMuPDF
from PIL import Image

from document_image_processing import (
    assess_image_quality,
    auto_enhance,
    auto_restore,
    bytes_to_image,
    format_quality_summary,
    image_to_bytes,
    load_image,
    save_image,
)
from document_quality_engine import (
    QualitySettings,
    analyze_document_image,
    create_processing_plan,
    run_intelligent_quality_pipeline,
)

MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024  # 50 MB

_raw_storage = os.getenv("STORAGE_PATH")
if _raw_storage:
    _p = Path(_raw_storage)
    STORAGE_PATH = _p if _p.is_absolute() else (Path(__file__).parent / _p).resolve()
else:
    STORAGE_PATH = (Path(__file__).parent.parent / "storage").resolve()

ENHANCED_DIR = STORAGE_PATH / "enhanced"
ENHANCED_DIR.mkdir(parents=True, exist_ok=True)


# ── A. File Validation & Hashing ────────────────────────────────

def compute_sha256(file_path: str | Path) -> str:
    """Compute SHA-256 hex digest of a file without loading it all into RAM."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_magic_type(file_path: str | Path) -> str:
    """Detect actual file format from magic bytes (not just extension)."""
    with open(file_path, "rb") as f:
        header = f.read(32)

    if not header:
        return "empty"
    if header.startswith(b"%PDF"):
        return "pdf"
    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith(b"BM"):
        return "bmp"
    if header.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if header.startswith(b"PK\x03\x04"):
        # Check if it's a DOCX OOXML package
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                names = set(zf.namelist())
                if "[Content_Types].xml" in names and any(n.startswith("word/") for n in names):
                    return "docx"
                return "zip"
        except Exception:
            return "corrupted_zip"
    # Heuristic check for plain text
    try:
        header.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "unknown"


def validate_uploaded_file(file_path: str | Path, mime_type: str = "") -> dict[str, Any]:
    """Validate file existence, size, format, and integrity.

    Returns dict with: valid, file_type, actual_format, size_bytes, sha256, extension_mismatch.
    Raises ValueError with user-friendly message on invalid/corrupted input.
    """
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        raise ValueError("Uploaded file could not be found on the server.")

    size = p.stat().st_size
    if size == 0:
        raise ValueError("The uploaded file is empty (0 bytes).")
    if size > MAX_FILE_SIZE_BYTES:
        raise ValueError(
            f"File is too large ({size / (1024 * 1024):.1f} MB). Maximum supported size is 50 MB."
        )

    actual = detect_magic_type(p)
    if actual == "empty":
        raise ValueError("The uploaded file is empty.")
    if actual == "corrupted_zip":
        raise ValueError("The uploaded DOCX/ZIP file appears to be corrupted.")

    ext = p.suffix.lower()
    ext_map = {
        ".pdf": "pdf",
        ".docx": "docx",
        ".jpg": "jpeg",
        ".jpeg": "jpeg",
        ".png": "png",
        ".bmp": "bmp",
        ".tif": "tiff",
        ".tiff": "tiff",
        ".webp": "webp",
        ".gif": "gif",
        ".txt": "text",
    }
    expected = ext_map.get(ext)
    extension_mismatch = bool(expected and actual != "unknown" and expected != actual)

    if actual in ("jpeg", "png", "bmp", "tiff", "webp", "gif"):
        # Verify image can actually be decoded
        try:
            with Image.open(p) as im:
                im.verify()
        except Exception as e:
            raise ValueError(f"The uploaded image appears to be corrupted or unreadable: {e}")
        category = "image"
    elif actual == "pdf":
        try:
            doc = fitz.open(str(p))
            page_count = len(doc)
            doc.close()
            if page_count == 0:
                raise ValueError("The PDF has 0 pages.")
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"The uploaded PDF appears to be corrupted or unreadable: {e}")
        category = "pdf"
    elif actual == "docx":
        try:
            import docx
            docx.Document(str(p))
        except Exception as e:
            raise ValueError(f"The uploaded DOCX file appears to be corrupted: {e}")
        category = "docx"
    elif actual == "text" or ext == ".txt" or mime_type == "text/plain":
        category = "text"
    else:
        raise ValueError(
            f"Unsupported or unrecognized file format (detected: {actual}, extension: {ext or 'none'})."
        )

    return {
        "valid": True,
        "category": category,
        "actual_format": actual,
        "size_bytes": size,
        "sha256": compute_sha256(p),
        "extension_mismatch": extension_mismatch,
    }


# ── B. File Type & Content Inspection ───────────────────────────

def inspect_pdf_content(file_path: str | Path) -> dict[str, Any]:
    """Inspect a PDF to classify it as digital_text, scanned, or mixed."""
    doc = fitz.open(str(file_path))
    pages_info = []
    digital_pages = 0
    scanned_pages = 0

    for idx in range(len(doc)):
        page = doc[idx]
        text = page.get_text("text").strip()
        images = page.get_images()
        is_scanned = len(text) < 40 or (len(images) > 0 and len(text) < 120)
        if is_scanned:
            scanned_pages += 1
        else:
            digital_pages += 1
        pages_info.append({
            "page_number": idx + 1,
            "width": round(page.rect.width, 1),
            "height": round(page.rect.height, 1),
            "rotation": page.rotation,
            "text_length": len(text),
            "image_count": len(images),
            "kind": "scanned" if is_scanned else "digital",
        })

    doc.close()
    if scanned_pages == 0:
        pdf_kind = "digital_text"
    elif digital_pages == 0:
        pdf_kind = "scanned"
    else:
        pdf_kind = "mixed"

    return {
        "pdf_kind": pdf_kind,
        "total_pages": len(pages_info),
        "digital_pages": digital_pages,
        "scanned_pages": scanned_pages,
        "pages": pages_info,
    }


def inspect_docx_content(file_path: str | Path) -> dict[str, Any]:
    """Inspect a DOCX OOXML package for text, tables, headers/footers, and embedded media."""
    import docx

    doc = docx.Document(str(file_path))
    para_count = sum(1 for p in doc.paragraphs if p.text.strip())
    table_count = len(doc.tables)

    media_files: list[str] = []
    with zipfile.ZipFile(file_path, "r") as zf:
        for name in zf.namelist():
            if name.startswith("word/media/") and not name.endswith("/"):
                media_files.append(name)

    return {
        "paragraph_count": para_count,
        "table_count": table_count,
        "media_files": media_files,
        "media_count": len(media_files),
        "has_images": len(media_files) > 0,
    }


# ── C/D/E. Unified Processing for Image, PDF, and DOCX ──────────

def _file_url(job_id: str, filename: str) -> str:
    return f"/api/document-intelligence/files/{job_id}/{filename}"


def inspect_document_quality(
    file_path: str | Path,
    mime_type: str = "",
    original_filename: str | None = None,
    settings: Optional[QualitySettings] = None,
) -> dict[str, Any]:
    """Stage 2 Intelligent Analysis: diagnose document condition and propose a plan
    WITHOUT modifying the file."""
    validation = validate_uploaded_file(file_path, mime_type)
    category = validation["category"]
    orig_name = original_filename or Path(file_path).name

    if category == "image":
        img = load_image(file_path)
        analysis = analyze_document_image(img)
        plan = create_processing_plan(analysis, settings)
        return {
            "success": True,
            "file_kind": "image",
            "filename": orig_name,
            "file_size": validation["size_bytes"],
            "sha256": validation["sha256"],
            "quality_summary": format_quality_summary(analysis),
            "analysis": analysis,
            "plan": plan,
            "pages": [{
                "page_number": 1,
                "kind": "image",
                "overall_condition": analysis["overall_condition"],
                "issues": analysis["issues"],
                "is_noop": plan["is_noop"],
                "selected_operations": [s["operation"] for s in plan["selected_operations"]],
            }],
        }

    if category == "pdf":
        pdf_info = inspect_pdf_content(file_path)
        doc = fitz.open(str(file_path))
        sample_count = min(len(doc), 10)
        pages_diag: list[dict[str, Any]] = []
        primary_analysis = None
        primary_plan = None

        for i in range(sample_count):
            pm = pdf_info["pages"][i]
            if pm["kind"] == "digital":
                pages_diag.append({
                    "page_number": i + 1,
                    "kind": "digital",
                    "overall_condition": "already_clear",
                    "issues": [],
                    "is_noop": True,
                    "selected_operations": ["Preserve digital text & vector graphics intact"],
                })
            else:
                pix = doc[i].get_pixmap(matrix=fitz.Matrix(150 / 72.0, 150 / 72.0))
                img = bytes_to_image(pix.tobytes("png"))
                an = analyze_document_image(img)
                pl = create_processing_plan(an, settings)
                if primary_analysis is None:
                    primary_analysis = an
                    primary_plan = pl
                pages_diag.append({
                    "page_number": i + 1,
                    "kind": "scanned",
                    "overall_condition": an["overall_condition"],
                    "issues": an["issues"],
                    "is_noop": pl["is_noop"],
                    "selected_operations": [s["operation"] for s in pl["selected_operations"]],
                })
        doc.close()

        if primary_analysis is None:
            primary_analysis = {
                "overall_condition": "already_clear",
                "issues": [],
                "detected_elements": ["searchable digital text", "vector layout"],
                "color_space": "Vector/PDF",
                "resolution": "high",
            }
            primary_plan = {
                "preset": (settings.preset if settings else "auto"),
                "is_noop": True,
                "summary": "Digitally generated PDF; all text and vectors are crisp and will be preserved intact.",
                "selected_operations": [],
                "avoided_operations": [{"operation": "Page rasterization", "reason": "All pages contain crisp digital text."}],
                "preservation_targets": ["Searchable digital text", "Fonts and vector lines", "Page dimensions and order"],
                "warnings": [],
            }

        return {
            "success": True,
            "file_kind": "pdf",
            "pdf_kind": pdf_info["pdf_kind"],
            "filename": orig_name,
            "file_size": validation["size_bytes"],
            "sha256": validation["sha256"],
            "total_pages": pdf_info["total_pages"],
            "quality_summary": (
                f"PDF ({pdf_info['pdf_kind'].replace('_', ' ')}) · "
                f"{pdf_info['total_pages']} page(s) ({pdf_info['digital_pages']} digital, {pdf_info['scanned_pages']} scanned)"
            ),
            "analysis": primary_analysis,
            "plan": primary_plan,
            "pages": pages_diag,
        }

    if category == "docx":
        docx_info = inspect_docx_content(file_path)
        pages_diag = []
        primary_analysis = None
        primary_plan = None
        supported_exts = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}

        with zipfile.ZipFile(file_path, "r") as zf:
            idx = 0
            for name in docx_info["media_files"]:
                ext = Path(name).suffix.lower()
                if ext not in supported_exts:
                    continue
                idx += 1
                try:
                    img = bytes_to_image(zf.read(name))
                    an = analyze_document_image(img)
                    pl = create_processing_plan(an, settings)
                    if primary_analysis is None:
                        primary_analysis = an
                        primary_plan = pl
                    pages_diag.append({
                        "page_number": idx,
                        "filename": Path(name).name,
                        "kind": "embedded_image",
                        "overall_condition": an["overall_condition"],
                        "issues": an["issues"],
                        "is_noop": pl["is_noop"],
                        "selected_operations": [s["operation"] for s in pl["selected_operations"]],
                    })
                except Exception:
                    continue

        if primary_analysis is None:
            primary_analysis = {
                "overall_condition": "already_clear",
                "issues": [],
                "detected_elements": ["Word paragraphs", "tables / formatting"] if docx_info["table_count"] else ["Word paragraphs"],
                "color_space": "Digital OOXML",
                "resolution": "high",
            }
            primary_plan = {
                "preset": (settings.preset if settings else "auto"),
                "is_noop": True,
                "summary": "Digital DOCX with no embedded scanned images; document text and formatting are already clean.",
                "selected_operations": [],
                "avoided_operations": [{"operation": "Image rasterization", "reason": "DOCX contains digital text only (no embedded images)."}],
                "preservation_targets": ["Paragraphs, tables, headers, footers, styles"],
                "warnings": [],
            }

        return {
            "success": True,
            "file_kind": "docx",
            "filename": orig_name,
            "file_size": validation["size_bytes"],
            "sha256": validation["sha256"],
            "quality_summary": (
                f"DOCX · {docx_info['paragraph_count']} paragraph(s), "
                f"{docx_info['table_count']} table(s), {docx_info['media_count']} embedded image(s)"
            ),
            "analysis": primary_analysis,
            "plan": primary_plan,
            "pages": pages_diag,
        }

    return {
        "success": True,
        "file_kind": category,
        "filename": orig_name,
        "file_size": validation["size_bytes"],
        "sha256": validation["sha256"],
        "quality_summary": f"Text document ({validation['size_bytes']} bytes)",
        "analysis": {"overall_condition": "already_clear", "issues": [], "detected_elements": ["plain text"]},
        "plan": {
            "preset": (settings.preset if settings else "auto"),
            "is_noop": False,
            "summary": "Text file ready for editorial/legal enhancement.",
            "selected_operations": [{"key": "text_enhance", "operation": "Text quality refinement", "reason": "Plain text document"}],
            "avoided_operations": [{"operation": "Image processing", "reason": "Input is plain text."}],
            "preservation_targets": ["Facts, names, dates, amounts"],
            "warnings": [],
        },
        "pages": [],
    }


def process_image_file(
    file_path: str | Path,
    operation: str,  # "restore_enhance" | "enhance" | "restore"
    job_id: str,
    result_dir: Path,
    original_filename: str,
    settings: Optional[QualitySettings] = None,
) -> dict[str, Any]:
    """Process a single image through the intelligent Analyze -> Plan -> Process -> Validate pipeline."""
    img = load_image(file_path)

    orig_preview_name = "original_preview.png"
    save_image(img, result_dir / orig_preview_name)

    pipe_res = run_intelligent_quality_pipeline(img, settings)
    processed_img = pipe_res["image"]
    analysis = pipe_res["analysis"]
    plan = pipe_res["plan"]
    ops = pipe_res["operations_executed"]
    val = pipe_res["validation"]

    prefix = "restored" if operation == "restore" else ("enhanced" if operation == "enhance" else "improved")
    out_name = f"{prefix}_{Path(original_filename).stem}.png"
    out_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in out_name)
    out_path = result_dir / out_name
    save_image(processed_img, out_path)
    out_sha256 = compute_sha256(out_path)

    return {
        "file_kind": "image",
        "quality": analysis,
        "quality_summary": format_quality_summary(analysis),
        "analysis": analysis,
        "plan": plan,
        "validation": val,
        "operations_performed": ops,
        "output_path": str(out_path),
        "output_filename": out_name,
        "output_sha256": out_sha256,
        "download_url": _file_url(job_id, out_name),
        "preview_url": _file_url(job_id, out_name),
        "original_preview_url": _file_url(job_id, orig_preview_name),
        "pages": [{
            "page_number": 1,
            "kind": "image",
            "status": "completed",
            "verdict": val["verdict"],
            "operations_performed": ops,
            "original_preview_url": _file_url(job_id, orig_preview_name),
            "processed_preview_url": _file_url(job_id, out_name),
            "error": None,
        }],
        "processed_pages": 1,
        "failed_pages": 0,
        "total_pages": 1,
    }


def process_pdf_file(
    file_path: str | Path,
    operation: str,
    job_id: str,
    result_dir: Path,
    original_filename: str,
    max_pages: int = 30,
    settings: Optional[QualitySettings] = None,
) -> dict[str, Any]:
    """Process a PDF (digital, scanned, or mixed) page-by-page using the intelligent
    quality pipeline while preserving digital text pages and dimensions intact."""
    pdf_info = inspect_pdf_content(file_path)
    src_doc = fitz.open(str(file_path))
    out_doc = fitz.open()

    total_in_doc = len(src_doc)
    process_count = min(total_in_doc, max_pages)

    page_results: list[dict[str, Any]] = []
    all_ops: list[str] = []
    processed_pages = 0
    failed_pages = 0
    primary_analysis = None
    primary_plan = None
    primary_validation = None

    for page_idx in range(process_count):
        page_num = page_idx + 1
        page_meta = pdf_info["pages"][page_idx]
        is_scanned = page_meta["kind"] == "scanned"
        orig_preview_name = f"orig_page_{page_num:03d}.png"
        proc_preview_name = f"proc_page_{page_num:03d}.png"

        try:
            src_page = src_doc[page_idx]
            rect = src_page.rect

            orig_pix = src_page.get_pixmap(matrix=fitz.Matrix(150 / 72.0, 150 / 72.0))
            orig_img = bytes_to_image(orig_pix.tobytes("png"))
            save_image(orig_img, result_dir / orig_preview_name)

            if is_scanned:
                hi_pix = src_page.get_pixmap(matrix=fitz.Matrix(200 / 72.0, 200 / 72.0))
                hi_img = bytes_to_image(hi_pix.tobytes("png"))

                pipe_res = run_intelligent_quality_pipeline(hi_img, settings)
                proc_img = pipe_res["image"]
                ops = pipe_res["operations_executed"]
                val = pipe_res["validation"]

                if primary_analysis is None:
                    primary_analysis = pipe_res["analysis"]
                    primary_plan = pipe_res["plan"]
                    primary_validation = val

                # If no-op or rejected rollback, preserve the exact original PDF page cleanly!
                if val["verdict"] in ("preserved_no_op", "rejected_kept_original"):
                    out_doc.insert_pdf(src_doc, from_page=page_idx, to_page=page_idx)
                    shutil.copyfile(result_dir / orig_preview_name, result_dir / proc_preview_name)
                else:
                    save_image(proc_img, result_dir / proc_preview_name)
                    proc_bytes = image_to_bytes(proc_img, ".png")
                    new_page = out_doc.new_page(width=rect.width, height=rect.height)
                    new_page.insert_image(rect, stream=proc_bytes)

                for op in ops:
                    if op not in all_ops:
                        all_ops.append(op)

                page_results.append({
                    "page_number": page_num,
                    "kind": "scanned",
                    "status": "completed",
                    "verdict": val["verdict"],
                    "operations_performed": ops,
                    "original_preview_url": _file_url(job_id, orig_preview_name),
                    "processed_preview_url": _file_url(job_id, proc_preview_name),
                    "error": None,
                })
                processed_pages += 1
            else:
                out_doc.insert_pdf(src_doc, from_page=page_idx, to_page=page_idx)
                shutil.copyfile(result_dir / orig_preview_name, result_dir / proc_preview_name)
                op_msg = "Preserved digital text & vector structure"
                if op_msg not in all_ops:
                    all_ops.append(op_msg)

                page_results.append({
                    "page_number": page_num,
                    "kind": "digital",
                    "status": "completed",
                    "verdict": "preserved_no_op",
                    "operations_performed": [op_msg],
                    "original_preview_url": _file_url(job_id, orig_preview_name),
                    "processed_preview_url": _file_url(job_id, proc_preview_name),
                    "error": None,
                })
                processed_pages += 1

        except Exception as exc:
            failed_pages += 1
            try:
                out_doc.insert_pdf(src_doc, from_page=page_idx, to_page=page_idx)
            except Exception:
                pass
            page_results.append({
                "page_number": page_num,
                "kind": page_meta["kind"],
                "status": "failed",
                "verdict": "failed",
                "operations_performed": [],
                "original_preview_url": _file_url(job_id, orig_preview_name)
                if (result_dir / orig_preview_name).exists() else None,
                "processed_preview_url": None,
                "error": str(exc),
            })

    src_doc.close()

    prefix = "restored" if operation == "restore" else ("enhanced" if operation == "enhance" else "improved")
    out_name = f"{prefix}_{Path(original_filename).stem}.pdf"
    out_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in out_name)
    out_path = result_dir / out_name
    out_doc.save(str(out_path), deflate=True, garbage=3)
    out_doc.close()

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError("Reconstructed PDF could not be saved.")

    if primary_analysis is None:
        primary_analysis = {
            "overall_condition": "already_clear",
            "issues": [],
            "detected_elements": ["searchable digital text", "vector graphics"],
            "color_space": "Vector PDF",
            "resolution": "high",
        }
        primary_plan = {
            "preset": (settings.preset if settings else "auto"),
            "is_noop": True,
            "summary": "All PDF pages are digital text; preserved searchable text and vector layout without rasterization.",
            "selected_operations": [],
            "avoided_operations": [{"operation": "Page rasterization", "reason": "Pages contain crisp digital text."}],
            "preservation_targets": ["Searchable text, fonts, page geometry"],
            "warnings": [],
        }
        primary_validation = {
            "passed": True,
            "verdict": "preserved_no_op",
            "reason": "Digital PDF structure preserved 100% intact.",
            "ssim": 1.0,
            "psnr": 99.0,
            "failures": [],
        }

    out_sha256 = compute_sha256(out_path)
    first_orig = page_results[0]["original_preview_url"] if page_results else None
    first_proc = page_results[0]["processed_preview_url"] if page_results else None

    return {
        "file_kind": "pdf",
        "pdf_kind": pdf_info["pdf_kind"],
        "quality_summary": (
            f"PDF ({pdf_info['pdf_kind'].replace('_', ' ')}) · "
            f"{total_in_doc} page(s) · {pdf_info['digital_pages']} digital, {pdf_info['scanned_pages']} scanned"
        ),
        "analysis": primary_analysis,
        "plan": primary_plan,
        "validation": primary_validation,
        "operations_performed": all_ops,
        "output_path": str(out_path),
        "output_filename": out_name,
        "output_sha256": out_sha256,
        "download_url": _file_url(job_id, out_name),
        "preview_url": first_proc,
        "original_preview_url": first_orig,
        "pages": page_results,
        "processed_pages": processed_pages,
        "failed_pages": failed_pages,
        "total_pages": total_in_doc,
        "truncated_pages": max(0, total_in_doc - process_count),
    }


def process_docx_file(
    file_path: str | Path,
    operation: str,
    job_id: str,
    result_dir: Path,
    original_filename: str,
    settings: Optional[QualitySettings] = None,
) -> dict[str, Any]:
    """Analyze & process embedded images in a DOCX individually while preserving
    all OOXML text, tables, headers, footers, styles, and relationships intact."""
    docx_info = inspect_docx_content(file_path)
    prefix = "restored" if operation == "restore" else ("enhanced" if operation == "enhance" else "improved")
    out_name = f"{prefix}_{Path(original_filename).stem}.docx"
    out_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in out_name)
    out_path = result_dir / out_name

    image_results: list[dict[str, Any]] = []
    all_ops: list[str] = []
    processed_images = 0
    failed_images = 0
    primary_analysis = None
    primary_plan = None
    primary_validation = None

    supported_media_exts = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}

    with zipfile.ZipFile(file_path, "r") as zin, zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            raw_data = zin.read(item.filename)
            if item.filename.startswith("word/media/") and not item.filename.endswith("/"):
                media_name = Path(item.filename).name
                ext = Path(media_name).suffix.lower()
                if ext in supported_media_exts:
                    try:
                        img = bytes_to_image(raw_data)
                        orig_thumb = f"orig_media_{processed_images + failed_images + 1}.png"
                        proc_thumb = f"proc_media_{processed_images + failed_images + 1}.png"
                        save_image(img, result_dir / orig_thumb)

                        pipe_res = run_intelligent_quality_pipeline(img, settings)
                        proc_img = pipe_res["image"]
                        ops = pipe_res["operations_executed"]
                        val = pipe_res["validation"]

                        if primary_analysis is None:
                            primary_analysis = pipe_res["analysis"]
                            primary_plan = pipe_res["plan"]
                            primary_validation = val

                        if val["verdict"] in ("preserved_no_op", "rejected_kept_original"):
                            # Keep exact original image bytes untouched inside DOCX!
                            shutil.copyfile(result_dir / orig_thumb, result_dir / proc_thumb)
                            zout.writestr(item, raw_data)
                        else:
                            save_image(proc_img, result_dir / proc_thumb)
                            enc_ext = ".jpg" if ext in (".jpg", ".jpeg") else ext
                            try:
                                new_bytes = image_to_bytes(proc_img, enc_ext)
                            except Exception:
                                buf = io.BytesIO()
                                Image.fromarray(proc_img[:, :, ::-1]).save(buf, format="PNG")
                                new_bytes = buf.getvalue()
                            zout.writestr(item, new_bytes)

                        for op in ops:
                            if op not in all_ops:
                                all_ops.append(op)
                        image_results.append({
                            "page_number": len(image_results) + 1,
                            "filename": media_name,
                            "kind": "embedded_image",
                            "status": "completed",
                            "verdict": val["verdict"],
                            "operations_performed": ops,
                            "original_preview_url": _file_url(job_id, orig_thumb),
                            "processed_preview_url": _file_url(job_id, proc_thumb),
                            "error": None,
                        })
                        processed_images += 1
                        continue
                    except Exception as exc:
                        failed_images += 1
                        image_results.append({
                            "page_number": len(image_results) + 1,
                            "filename": media_name,
                            "kind": "embedded_image",
                            "status": "failed",
                            "verdict": "failed",
                            "operations_performed": [],
                            "original_preview_url": None,
                            "processed_preview_url": None,
                            "error": str(exc),
                        })
            zout.writestr(item, raw_data)

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError("Reconstructed DOCX could not be saved.")

    if docx_info["media_count"] == 0:
        all_ops.append("No embedded scanned images found; DOCX digital text, tables, headers, and footers preserved unchanged.")
        primary_analysis = {
            "overall_condition": "already_clear",
            "issues": [],
            "detected_elements": ["Word digital text", "OOXML structure"],
            "color_space": "Digital OOXML",
            "resolution": "high",
        }
        primary_plan = {
            "preset": (settings.preset if settings else "auto"),
            "is_noop": True,
            "summary": "DOCX contains digital text only (no embedded images requiring restoration/enhancement).",
            "selected_operations": [],
            "avoided_operations": [{"operation": "Document rasterization", "reason": "DOCX text is crisp digital OOXML content."}],
            "preservation_targets": ["Paragraphs, tables, headers, footers, formatting"],
            "warnings": [],
        }
        primary_validation = {
            "passed": True,
            "verdict": "preserved_no_op",
            "reason": "Digital DOCX preserved unchanged.",
            "ssim": 1.0,
            "psnr": 99.0,
            "failures": [],
        }

    out_sha256 = compute_sha256(out_path)
    first_orig = image_results[0]["original_preview_url"] if image_results else None
    first_proc = image_results[0]["processed_preview_url"] if image_results else None

    return {
        "file_kind": "docx",
        "docx_info": docx_info,
        "quality_summary": (
            f"DOCX · {docx_info['paragraph_count']} paragraph(s), "
            f"{docx_info['table_count']} table(s), {docx_info['media_count']} embedded image(s)"
        ),
        "analysis": primary_analysis,
        "plan": primary_plan,
        "validation": primary_validation,
        "operations_performed": all_ops,
        "output_path": str(out_path),
        "output_filename": out_name,
        "output_sha256": out_sha256,
        "download_url": _file_url(job_id, out_name),
        "preview_url": first_proc,
        "original_preview_url": first_orig,
        "pages": image_results,
        "processed_pages": processed_images,
        "failed_pages": failed_images,
        "total_pages": docx_info["media_count"],
    }


def write_enhanced_docx_from_text(
    enhanced_text: str,
    original_filename: str,
    result_dir: Path,
    job_id: str,
) -> dict[str, str]:
    """Generate a clean DOCX from enhanced text when the input DOCX/TXT has no images."""
    import docx

    doc = docx.Document()
    for para in enhanced_text.split("\n\n"):
        cleaned = para.strip()
        if cleaned:
            doc.add_paragraph(cleaned)

    out_name = f"enhanced_{Path(original_filename).stem}.docx"
    out_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in out_name)
    out_path = result_dir / out_name
    doc.save(str(out_path))
    return {
        "output_path": str(out_path),
        "output_filename": out_name,
        "output_sha256": compute_sha256(out_path),
        "download_url": _file_url(job_id, out_name),
    }
