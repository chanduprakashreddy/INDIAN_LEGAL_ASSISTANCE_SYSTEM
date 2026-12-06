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


def process_image_file(
    file_path: str | Path,
    operation: str,  # "enhance" | "restore"
    job_id: str,
    result_dir: Path,
    original_filename: str,
) -> dict[str, Any]:
    """Process a single image through enhancement or restoration."""
    img = load_image(file_path)
    quality = assess_image_quality(img)

    # Save a normalized PNG preview of the original image
    orig_preview_name = "original_preview.png"
    save_image(img, result_dir / orig_preview_name)

    if operation == "restore":
        processed_img, ops = auto_restore(img)
        out_name = f"restored_{Path(original_filename).stem}.png"
    else:
        processed_img, ops = auto_enhance(img)
        out_name = f"enhanced_{Path(original_filename).stem}.png"

    # Sanitize output filename
    out_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in out_name)
    out_path = result_dir / out_name
    save_image(processed_img, out_path)
    out_sha256 = compute_sha256(out_path)

    return {
        "file_kind": "image",
        "quality": quality,
        "quality_summary": format_quality_summary(quality),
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
    operation: str,  # "enhance" | "restore"
    job_id: str,
    result_dir: Path,
    original_filename: str,
    max_pages: int = 30,
) -> dict[str, Any]:
    """Process a PDF (digital, scanned, or mixed) while preserving page order,
    dimensions, orientation, and digital text where applicable."""
    pdf_info = inspect_pdf_content(file_path)
    src_doc = fitz.open(str(file_path))
    out_doc = fitz.open()

    total_in_doc = len(src_doc)
    process_count = min(total_in_doc, max_pages)

    page_results: list[dict[str, Any]] = []
    all_ops: list[str] = []
    processed_pages = 0
    failed_pages = 0

    for page_idx in range(process_count):
        page_num = page_idx + 1
        page_meta = pdf_info["pages"][page_idx]
        is_scanned = page_meta["kind"] == "scanned"
        orig_preview_name = f"orig_page_{page_num:03d}.png"
        proc_preview_name = f"proc_page_{page_num:03d}.png"

        try:
            src_page = src_doc[page_idx]
            rect = src_page.rect  # Preserve original page width & height

            # Render original page preview (150 DPI for fast crisp UI preview)
            orig_pix = src_page.get_pixmap(matrix=fitz.Matrix(150 / 72.0, 150 / 72.0))
            orig_img = bytes_to_image(orig_pix.tobytes("png"))
            save_image(orig_img, result_dir / orig_preview_name)

            # Decide whether to raster-process this page or preserve vector text
            should_process_image = is_scanned or (operation == "restore" and pdf_info["pdf_kind"] != "digital_text")

            if should_process_image:
                # Render at 200 DPI for high-quality image processing
                hi_pix = src_page.get_pixmap(matrix=fitz.Matrix(200 / 72.0, 200 / 72.0))
                hi_img = bytes_to_image(hi_pix.tobytes("png"))

                if operation == "restore":
                    proc_img, ops = auto_restore(hi_img)
                else:
                    proc_img, ops = auto_enhance(hi_img)

                save_image(proc_img, result_dir / proc_preview_name)
                proc_bytes = image_to_bytes(proc_img, ".png")

                # Reconstruct PDF page with exact original dimensions
                new_page = out_doc.new_page(width=rect.width, height=rect.height)
                new_page.insert_image(rect, stream=proc_bytes)

                for op in ops:
                    if op not in all_ops:
                        all_ops.append(op)

                page_results.append({
                    "page_number": page_num,
                    "kind": "scanned",
                    "status": "completed",
                    "operations_performed": ops,
                    "original_preview_url": _file_url(job_id, orig_preview_name),
                    "processed_preview_url": _file_url(job_id, proc_preview_name),
                    "error": None,
                })
                processed_pages += 1
            else:
                # Preserve digital text, fonts, and vector graphics intact
                out_doc.insert_pdf(src_doc, from_page=page_idx, to_page=page_idx)
                # Copy original preview as processed preview (unchanged vector page)
                shutil.copyfile(result_dir / orig_preview_name, result_dir / proc_preview_name)
                op_msg = "Preserved digital text & vector structure"
                if op_msg not in all_ops:
                    all_ops.append(op_msg)

                page_results.append({
                    "page_number": page_num,
                    "kind": "digital",
                    "status": "completed",
                    "operations_performed": [op_msg],
                    "original_preview_url": _file_url(job_id, orig_preview_name),
                    "processed_preview_url": _file_url(job_id, proc_preview_name),
                    "error": None,
                })
                processed_pages += 1

        except Exception as exc:
            failed_pages += 1
            # Never silently skip: preserve original page in output if possible and record failure
            try:
                out_doc.insert_pdf(src_doc, from_page=page_idx, to_page=page_idx)
            except Exception:
                pass
            page_results.append({
                "page_number": page_num,
                "kind": page_meta["kind"],
                "status": "failed",
                "operations_performed": [],
                "original_preview_url": _file_url(job_id, orig_preview_name)
                if (result_dir / orig_preview_name).exists() else None,
                "processed_preview_url": None,
                "error": str(exc),
            })

    src_doc.close()

    prefix = "restored" if operation == "restore" else "enhanced"
    out_name = f"{prefix}_{Path(original_filename).stem}.pdf"
    out_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in out_name)
    out_path = result_dir / out_name
    out_doc.save(str(out_path), deflate=True, garbage=3)
    out_doc.close()

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError("Reconstructed PDF could not be saved.")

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
    operation: str,  # "enhance" | "restore"
    job_id: str,
    result_dir: Path,
    original_filename: str,
) -> dict[str, Any]:
    """Process embedded images in a DOCX while preserving all OOXML text,
    tables, headers, footers, styles, and relationships intact."""
    docx_info = inspect_docx_content(file_path)
    prefix = "restored" if operation == "restore" else "enhanced"
    out_name = f"{prefix}_{Path(original_filename).stem}.docx"
    out_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in out_name)
    out_path = result_dir / out_name

    image_results: list[dict[str, Any]] = []
    all_ops: list[str] = []
    processed_images = 0
    failed_images = 0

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

                        if operation == "restore":
                            proc_img, ops = auto_restore(img)
                        else:
                            proc_img, ops = auto_enhance(img)

                        save_image(proc_img, result_dir / proc_thumb)

                        # Re-encode in the original media extension so OOXML relationships remain valid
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
                            "operations_performed": [],
                            "original_preview_url": None,
                            "processed_preview_url": None,
                            "error": str(exc),
                        })
            # Copy unchanged entry
            zout.writestr(item, raw_data)

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError("Reconstructed DOCX could not be saved.")

    if docx_info["media_count"] == 0:
        note = (
            "No embedded scanned images found in this DOCX; digital text and structure preserved unchanged."
            if operation == "restore"
            else "DOCX contains digital text only (no embedded scanned images)."
        )
        all_ops.append(note)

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
