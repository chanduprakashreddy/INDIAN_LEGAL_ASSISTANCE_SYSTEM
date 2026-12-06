"""Image preprocessing for document restoration and enhancement.

Uses OpenCV (headless) and Pillow for:
  - Safe multi-format / multi-channel loading with EXIF orientation & alpha handling
  - Denoising (color & grayscale)
  - Contrast / brightness / illumination correction
  - Deskewing
  - Sharpening / deblurring
  - Adaptive thresholding / binarization
  - Background & border artifact cleanup
  - Resolution enhancement

Every function takes a normalized numpy array (BGR uint8) and returns one.
The caller decides which operations to apply based on the document condition.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageEnhance, ImageOps

MAX_IMAGE_DIMENSION = 4000


# ── Helpers ──────────────────────────────────────────────────────

def _ensure_bgr(img: np.ndarray) -> np.ndarray:
    """Normalize any 2D, 3-channel, or 4-channel image to 3-channel BGR uint8."""
    if img is None or img.size == 0:
        raise ValueError("Empty or invalid image array.")
    if img.dtype != np.uint8:
        img = np.clip(img, 0, 255).astype(np.uint8)
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.ndim == 3:
        channels = img.shape[2]
        if channels == 1:
            return cv2.cvtColor(img[:, :, 0], cv2.COLOR_GRAY2BGR)
        if channels == 3:
            return img
        if channels == 4:
            b, g, r, a = cv2.split(img)
            alpha = a.astype(np.float32) / 255.0
            bg = np.full_like(b, 255, dtype=np.float32)
            out_b = (b.astype(np.float32) * alpha + bg * (1.0 - alpha)).astype(np.uint8)
            out_g = (g.astype(np.float32) * alpha + bg * (1.0 - alpha)).astype(np.uint8)
            out_r = (r.astype(np.float32) * alpha + bg * (1.0 - alpha)).astype(np.uint8)
            return cv2.merge([out_b, out_g, out_r])
    raise ValueError(f"Unsupported image shape: {img.shape}")


def _to_pil(img: np.ndarray) -> Image.Image:
    """Convert a BGR numpy array to a PIL Image (RGB)."""
    bgr = _ensure_bgr(img)
    return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))


def _from_pil(pil_img: Image.Image) -> np.ndarray:
    """Convert a PIL Image (any mode) to a BGR numpy array."""
    if pil_img.mode in ("RGBA", "LA") or (pil_img.mode == "P" and "transparency" in pil_img.info):
        rgba = pil_img.convert("RGBA")
        white_bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        composited = Image.alpha_composite(white_bg, rgba).convert("RGB")
        return cv2.cvtColor(np.array(composited), cv2.COLOR_RGB2BGR)
    rgb = pil_img.convert("RGB")
    return cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)


def load_image(path: str | Path, max_dim: int = MAX_IMAGE_DIMENSION) -> np.ndarray:
    """Load an image from disk safely.

    Handles JPEG, PNG, BMP, TIFF, WEBP, GIF, EXIF orientation, grayscale,
    CMYK, palette, and RGBA transparency, and caps extreme dimensions to
    avoid memory exhaustion.
    """
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise ValueError(f"Image file does not exist: {path}")

    try:
        with Image.open(p) as pil_img:
            pil_img.load()
            pil_img = ImageOps.exif_transpose(pil_img)
            w, h = pil_img.size
            if max(w, h) > max_dim:
                scale = max_dim / float(max(w, h))
                new_size = (max(1, int(w * scale)), max(1, int(h * scale)))
                pil_img = pil_img.resize(new_size, Image.Resampling.LANCZOS)
            return _from_pil(pil_img)
    except Exception:
        raw = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
        if raw is None:
            raise ValueError(f"Could not read or decode image: {p.name}")
        bgr = _ensure_bgr(raw)
        h, w = bgr.shape[:2]
        if max(h, w) > max_dim:
            scale = max_dim / float(max(h, w))
            bgr = cv2.resize(
                bgr,
                (max(1, int(w * scale)), max(1, int(h * scale))),
                interpolation=cv2.INTER_AREA,
            )
        return bgr


def save_image(img: np.ndarray, path: str | Path, quality: int = 92) -> str:
    """Write an image to disk. Returns the saved path."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ext = p.suffix.lower()
    params = []
    if ext in (".jpg", ".jpeg"):
        params = [cv2.IMWRITE_JPEG_QUALITY, quality]
    elif ext == ".png":
        params = [cv2.IMWRITE_PNG_COMPRESSION, 3]
    elif ext == ".webp":
        params = [cv2.IMWRITE_WEBP_QUALITY, quality]

    bgr = _ensure_bgr(img)
    ok = cv2.imwrite(str(p), bgr, params)
    if not ok:
        _to_pil(bgr).save(str(p))
    return str(p)


def image_to_bytes(img: np.ndarray, fmt: str = ".png") -> bytes:
    """Encode image to bytes in the given format."""
    bgr = _ensure_bgr(img)
    ok, buf = cv2.imencode(fmt, bgr)
    if not ok:
        raise ValueError(f"Failed to encode image as {fmt}")
    return buf.tobytes()


def bytes_to_image(data: bytes) -> np.ndarray:
    """Decode image bytes to a BGR numpy array."""
    if not data:
        raise ValueError("Empty image bytes.")
    try:
        with Image.open(io.BytesIO(data)) as pil_img:
            pil_img.load()
            pil_img = ImageOps.exif_transpose(pil_img)
            return _from_pil(pil_img)
    except Exception:
        arr = np.frombuffer(data, dtype=np.uint8)
        raw = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
        if raw is None:
            raise ValueError("Could not decode image bytes.")
        return _ensure_bgr(raw)


# ── 1. Denoising ────────────────────────────────────────────────

def denoise(img: np.ndarray, strength: int = 10) -> np.ndarray:
    """Remove image noise using Non-Local Means Denoising.

    Automatically dispatches to grayscale or color denoising based on
    image channel count and whether the image is effectively monochrome.
    Uses OpenCV 4.x parameter ``hColor`` (not ``hForColoredImages``).
    """
    if img is None or img.size == 0:
        raise ValueError("Cannot denoise empty image.")

    h_val = float(max(1, strength))

    if img.ndim == 2 or (img.ndim == 3 and img.shape[2] == 1):
        gray = img if img.ndim == 2 else img[:, :, 0]
        denoised_gray = cv2.fastNlMeansDenoising(
            gray, None, h=h_val, templateWindowSize=7, searchWindowSize=21,
        )
        return cv2.cvtColor(denoised_gray, cv2.COLOR_GRAY2BGR)

    bgr = _ensure_bgr(img)
    if np.array_equal(bgr[:, :, 0], bgr[:, :, 1]) and np.array_equal(bgr[:, :, 1], bgr[:, :, 2]):
        denoised_gray = cv2.fastNlMeansDenoising(
            bgr[:, :, 0], None, h=h_val, templateWindowSize=7, searchWindowSize=21,
        )
        return cv2.cvtColor(denoised_gray, cv2.COLOR_GRAY2BGR)

    return cv2.fastNlMeansDenoisingColored(
        bgr,
        None,
        h=h_val,
        hColor=h_val,
        templateWindowSize=7,
        searchWindowSize=21,
    )


# ── 2. Contrast Enhancement ─────────────────────────────────────

def enhance_contrast(img: np.ndarray, clip_limit: float = 2.5, tile_size: int = 8) -> np.ndarray:
    """Adaptive histogram equalization (CLAHE) on the L channel."""
    bgr = _ensure_bgr(img)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_channel, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(tile_size, tile_size))
    l_channel = clahe.apply(l_channel)
    lab = cv2.merge([l_channel, a, b])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


# ── 3. Brightness / Illumination Correction ─────────────────────

def correct_brightness(img: np.ndarray, factor: float = 1.3) -> np.ndarray:
    """Adjust brightness using Pillow. factor > 1 = brighter."""
    pil = _to_pil(img)
    enhancer = ImageEnhance.Brightness(pil)
    pil = enhancer.enhance(factor)
    return _from_pil(pil)


def correct_uneven_lighting(img: np.ndarray, kernel_size: int = 51) -> np.ndarray:
    """Remove uneven lighting / shadows while preserving color if present."""
    bgr = _ensure_bgr(img)
    k = kernel_size if kernel_size % 2 == 1 else kernel_size + 1
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    blur = cv2.GaussianBlur(l_chan, (k, k), 0)
    blur = np.maximum(blur, 1)
    corrected_l = cv2.divide(l_chan, blur, scale=245)
    corrected_l = np.clip(corrected_l, 0, 255).astype(np.uint8)
    merged = cv2.merge([corrected_l, a_chan, b_chan])
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


# ── 4. Deskewing / Alignment ────────────────────────────────────

def detect_skew_angle(img: np.ndarray) -> float:
    """Detect the skew angle using the Hough Line Transform."""
    bgr = _ensure_bgr(img)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    min_len = max(40, min(gray.shape[1] // 6, 120))
    lines = cv2.HoughLinesP(
        edges, rho=1, theta=np.pi / 180, threshold=80,
        minLineLength=min_len, maxLineGap=10,
    )
    if lines is None or len(lines) == 0:
        return 0.0

    angles = []
    for line in lines:
        x1, y1, x2, y2 = line[0]
        angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
        if -15.0 < angle < 15.0:
            angles.append(angle)

    if not angles:
        return 0.0
    return float(np.median(angles))


def deskew(img: np.ndarray, angle: Optional[float] = None) -> np.ndarray:
    """Rotate the image to correct skew. Auto-detects angle if not given."""
    bgr = _ensure_bgr(img)
    if angle is None:
        angle = detect_skew_angle(bgr)
    if abs(angle) < 0.35:
        return bgr

    h, w = bgr.shape[:2]
    center = (w // 2, h // 2)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)

    cos_a = abs(matrix[0, 0])
    sin_a = abs(matrix[0, 1])
    new_w = int(h * sin_a + w * cos_a)
    new_h = int(h * cos_a + w * sin_a)
    matrix[0, 2] += (new_w - w) / 2
    matrix[1, 2] += (new_h - h) / 2

    return cv2.warpAffine(
        bgr, matrix, (new_w, new_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


# ── 5. Sharpening / Deblurring ──────────────────────────────────

def sharpen(img: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """Sharpen the image using an unsharp mask."""
    bgr = _ensure_bgr(img)
    blurred = cv2.GaussianBlur(bgr, (0, 0), 2.5)
    sharpened = cv2.addWeighted(bgr, 1.0 + strength, blurred, -strength, 0)
    return np.clip(sharpened, 0, 255).astype(np.uint8)


def sharpen_pillow(img: np.ndarray, factor: float = 2.0) -> np.ndarray:
    """Sharpen using Pillow's sharpness enhancer."""
    pil = _to_pil(img)
    enhancer = ImageEnhance.Sharpness(pil)
    pil = enhancer.enhance(factor)
    return _from_pil(pil)


# ── 6. Thresholding / Binarization ──────────────────────────────

def adaptive_threshold(img: np.ndarray, block_size: int = 15, c: int = 8) -> np.ndarray:
    """Adaptive thresholding for documents with uneven backgrounds."""
    bgr = _ensure_bgr(img)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    bs = block_size if block_size % 2 == 1 else block_size + 1
    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY, bs, c,
    )
    return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)


def otsu_threshold(img: np.ndarray) -> np.ndarray:
    """Otsu's binarization — best for documents with bimodal histograms."""
    bgr = _ensure_bgr(img)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)


# ── 7. Resolution Enhancement ───────────────────────────────────

def upscale(img: np.ndarray, scale: float = 2.0) -> np.ndarray:
    """Upscale the image using Lanczos interpolation, capped safely."""
    bgr = _ensure_bgr(img)
    h, w = bgr.shape[:2]
    if max(h, w) * scale > MAX_IMAGE_DIMENSION:
        scale = MAX_IMAGE_DIMENSION / float(max(h, w))
    if scale <= 1.05:
        return bgr
    new_w, new_h = max(1, int(w * scale)), max(1, int(h * scale))
    return cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_LANCZOS4)


# ── 8. Background & Artifact Cleanup ────────────────────────────

def remove_background_noise(img: np.ndarray) -> np.ndarray:
    """Normalize background stains and discoloration using morphological background estimation."""
    bgr = _ensure_bgr(img)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25))
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel)
    bg = np.maximum(bg, 1)
    normalized = cv2.divide(gray, bg, scale=255)
    normalized = np.clip(normalized, 0, 255).astype(np.uint8)
    return cv2.cvtColor(normalized, cv2.COLOR_GRAY2BGR)


def remove_minor_speckles(img: np.ndarray) -> np.ndarray:
    """Remove minor salt-and-pepper / scanning speckles using median filter."""
    bgr = _ensure_bgr(img)
    return cv2.medianBlur(bgr, 3)


# ── Quality Assessment ──────────────────────────────────────────

def assess_image_quality(img: np.ndarray) -> dict:
    """Assess image quality metrics and classify document image type."""
    bgr = _ensure_bgr(img)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape

    mean_brightness = float(np.mean(gray))
    std_dev = float(np.std(gray))
    laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    skew_angle = detect_skew_angle(bgr)

    is_grayscale = bool(
        np.allclose(bgr[:, :, 0], bgr[:, :, 1], atol=4)
        and np.allclose(bgr[:, :, 1], bgr[:, :, 2], atol=4)
    )
    unique_approx = len(np.unique(gray[::4, ::4]))
    is_binary = is_grayscale and unique_approx <= 8

    grid_means = []
    step_h, step_w = max(1, h // 4), max(1, w // 4)
    for r in range(0, h, step_h):
        for c in range(0, w, step_w):
            patch = gray[r:r + step_h, c:c + step_w]
            if patch.size:
                grid_means.append(float(np.mean(patch)))
    illumination_std = float(np.std(grid_means)) if grid_means else 0.0
    has_uneven_lighting = illumination_std > 22.0

    resolution = "low" if max(h, w) < 800 else "medium" if max(h, w) < 2000 else "high"
    image_kind = "binary_document" if is_binary else ("grayscale_scan" if is_grayscale else "color_document")

    return {
        "width": w,
        "height": h,
        "image_kind": image_kind,
        "is_grayscale": is_grayscale,
        "is_binary": is_binary,
        "mean_brightness": round(mean_brightness, 2),
        "contrast_std": round(std_dev, 2),
        "sharpness_laplacian": round(laplacian_var, 2),
        "skew_angle": round(skew_angle, 2),
        "illumination_std": round(illumination_std, 2),
        "resolution": resolution,
        "is_dark": mean_brightness < 105,
        "is_bright": mean_brightness > 215,
        "is_faded": mean_brightness > 175 and std_dev < 42,
        "is_low_contrast": std_dev < 45,
        "is_blurry": laplacian_var < 120,
        "is_noisy": laplacian_var > 1800 and std_dev < 65,
        "is_skewed": abs(skew_angle) > 0.8,
        "is_low_res": resolution == "low",
        "has_uneven_lighting": has_uneven_lighting,
    }


def format_quality_summary(quality: dict) -> str:
    """Create a concise human-readable summary string from quality metrics."""
    parts = [
        f"{quality.get('width', '?')}×{quality.get('height', '?')}px ({quality.get('resolution', 'unknown')} res)",
        quality.get("image_kind", "document").replace("_", " "),
    ]
    issues = []
    if quality.get("is_blurry"):
        issues.append("soft/blurry")
    if quality.get("is_low_contrast") or quality.get("is_faded"):
        issues.append("low contrast/faded")
    if quality.get("is_noisy"):
        issues.append("noisy")
    if quality.get("has_uneven_lighting") or quality.get("is_dark"):
        issues.append("uneven/dark lighting")
    if quality.get("is_skewed"):
        issues.append(f"skewed ({quality.get('skew_angle', 0):.1f}°)")
    if issues:
        parts.append("Issues: " + ", ".join(issues))
    else:
        parts.append("Good baseline readability")
    return " · ".join(parts)


# ── Composite Enhancement & Restoration Pipelines ───────────────

def auto_enhance(img: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Automatically select and apply appropriate enhancements based on
    the document image's actual condition.

    Returns (enhanced_image, list_of_operations_applied).
    """
    bgr = _ensure_bgr(img)
    quality = assess_image_quality(bgr)
    operations: list[str] = []
    result = bgr.copy()

    if quality["is_low_res"]:
        result = upscale(result, scale=2.0)
        operations.append("Resolution enhancement (2× Lanczos upscale)")

    if quality["is_skewed"]:
        angle = quality["skew_angle"]
        result = deskew(result, angle)
        operations.append(f"Deskew alignment ({angle:.1f}°)")

    if quality["is_noisy"] and not quality["is_binary"]:
        result = denoise(result, strength=10)
        operations.append("Non-local means noise reduction")

    if quality["has_uneven_lighting"] or quality["is_dark"]:
        result = correct_uneven_lighting(result)
        operations.append("Illumination & shadow normalization")
    elif quality["mean_brightness"] < 125:
        result = correct_brightness(result, factor=1.25)
        operations.append("Brightness & exposure correction")

    if quality["is_low_contrast"] or quality["is_faded"]:
        result = enhance_contrast(result, clip_limit=3.0)
        operations.append("Adaptive contrast enhancement (CLAHE)")

    if quality["is_blurry"] and not quality["is_binary"]:
        result = sharpen(result, strength=0.85)
        operations.append("Unsharp mask text sharpening")

    if not operations:
        result = enhance_contrast(result, clip_limit=1.5)
        result = sharpen(result, strength=0.35)
        operations.append("Mild contrast and sharpness tuning")

    return result, operations


def auto_restore(img: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Intelligent document restoration pipeline for degraded, faded, blurred,
    skewed, or unevenly lit legal document scans.

    Preserves original content without fabricating missing text.
    Returns (restored_image, list_of_operations_applied).
    """
    bgr = _ensure_bgr(img)
    quality = assess_image_quality(bgr)
    operations: list[str] = []
    result = bgr.copy()

    if quality["is_low_res"] or max(quality["width"], quality["height"]) < 1400:
        scale = 2.0 if quality["is_low_res"] else 1.5
        result = upscale(result, scale=scale)
        operations.append(f"Resolution recovery ({scale:.1f}× upscale)")

    if abs(quality["skew_angle"]) > 0.5:
        result = deskew(result, quality["skew_angle"])
        operations.append(f"Geometric deskewing ({quality['skew_angle']:.1f}°)")

    if quality["is_noisy"] or not quality["is_binary"]:
        result = denoise(result, strength=9)
        operations.append("Scanning noise reduction")

    if quality["has_uneven_lighting"] or quality["is_dark"] or quality["is_faded"]:
        result = remove_background_noise(result)
        operations.append("Background normalization & shadow removal")
    else:
        result = correct_uneven_lighting(result)
        operations.append("Illumination balancing")

    result = enhance_contrast(result, clip_limit=2.8)
    operations.append("Contrast recovery (CLAHE)")

    if quality["is_blurry"]:
        result = sharpen(result, strength=1.1)
        operations.append("Text-edge deblurring & sharpening")
    else:
        result = sharpen(result, strength=0.5)
        operations.append("Text-edge sharpening")

    if (quality["is_grayscale"] or quality["is_faded"]) and (
        quality["is_low_contrast"] or quality["has_uneven_lighting"]
    ):
        result = adaptive_threshold(result, block_size=21, c=10)
        result = remove_minor_speckles(result)
        operations.append("Adaptive text binarization & speckle cleanup")

    return result, operations


def create_clean_scan(img: np.ndarray) -> np.ndarray:
    """Create a clean, high-contrast version optimised for OCR readability."""
    bgr = _ensure_bgr(img)
    result = bgr.copy()

    h, w = result.shape[:2]
    if max(h, w) < 1200:
        result = upscale(result, scale=2.0)

    angle = detect_skew_angle(result)
    if abs(angle) > 0.5:
        result = deskew(result, angle)

    result = denoise(result, strength=6)
    result = correct_uneven_lighting(result)
    result = adaptive_threshold(result, block_size=15, c=8)
    return result
