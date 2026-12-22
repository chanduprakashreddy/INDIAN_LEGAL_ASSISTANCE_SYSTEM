"""Intelligent Adaptive Document Quality Engine for LexAI.

Implements an analyze-first, region-aware, quality-validated pipeline:
  1. Document Analysis Engine (exposure, contrast, flat-region noise, edge blur,
     illumination uniformity, skew, color/stamp/signature/photo/table detection)
  2. Intelligent Processing Planner (selects & explains necessary operations,
     explicitly lists avoided operations and preservation targets, supports No-Op)
  3. Region-Aware Adaptive Processor (gentle illumination normalization preserving
     natural paper tone, edge-protected denoising, text-mask sharpening, stamp/color protection)
  4. Quality Validation Gate (SSIM, PSNR, highlight-clipping guard, noise-amplification
     guard, contrast check, automatic conservative fallback & rollback to original)

Guarantee: Never blindly brightens, binarizes, or distorts an already clear document.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

import cv2
import numpy as np

from document_image_processing import (
    _ensure_bgr,
    deskew,
    detect_skew_angle,
    upscale,
)


# ── Settings & Plan Types ───────────────────────────────────────

@dataclass
class QualitySettings:
    """User-configurable settings (default: fully automatic)."""
    preset: str = "auto"  # "auto" | "conservative" | "manual"
    denoise_intensity: Optional[int] = None      # 0..10
    sharpen_intensity: Optional[int] = None      # 0..10
    contrast_intensity: Optional[int] = None     # 0..10
    background_correction: Optional[bool] = None
    deskew: Optional[bool] = None
    preserve_colors: bool = True

    @classmethod
    def from_dict(cls, raw: Optional[dict[str, Any]]) -> "QualitySettings":
        if not raw:
            return cls()
        return cls(
            preset=str(raw.get("preset", "auto") or "auto").lower(),
            denoise_intensity=_opt_int(raw.get("denoise_intensity"), 0, 10),
            sharpen_intensity=_opt_int(raw.get("sharpen_intensity"), 0, 10),
            contrast_intensity=_opt_int(raw.get("contrast_intensity"), 0, 10),
            background_correction=raw.get("background_correction"),
            deskew=raw.get("deskew"),
            preserve_colors=bool(raw.get("preserve_colors", True)),
        )


def _opt_int(val: Any, lo: int, hi: int) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return max(lo, min(hi, int(val)))
    except (TypeError, ValueError):
        return None


# ── 1. Document Analysis Engine ─────────────────────────────────

def _build_region_masks(bgr: np.ndarray) -> dict[str, np.ndarray]:
    """Segment document into text-edge, flat-background, and colored-stamp/seal masks."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

    # Edge magnitude (Sobel) highlights text strokes, signatures, and table lines
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad_mag = cv2.magnitude(gx, gy)

    # Text / stroke mask: normalized smooth mask in [0, 1]
    edge_thresh = max(18.0, float(np.percentile(grad_mag, 78)))
    text_binary = (grad_mag > edge_thresh).astype(np.float32)
    text_mask = cv2.GaussianBlur(text_binary, (7, 7), 1.5)
    text_mask = np.clip(text_mask * 1.4, 0.0, 1.0)

    # Strict flat background mask: erode out a 5x5 neighborhood around any significant edge
    # so thin 1px text strokes, serifs, and corners are NEVER misclassified as speckles.
    edge_dilated = cv2.dilate((grad_mag >= 14.0).astype(np.uint8), np.ones((5, 5), np.uint8))
    flat_mask = edge_dilated == 0

    # Colored ink / stamp / seal / photo mask (meaningful saturation & mid/dark brightness)
    sat = hsv[:, :, 1].astype(np.float32)
    val = hsv[:, :, 2].astype(np.float32)
    color_binary = ((sat > 42.0) & (val > 28.0)).astype(np.float32)
    color_mask = cv2.GaussianBlur(color_binary, (9, 9), 2.0)
    color_mask = np.clip(color_mask, 0.0, 1.0)

    return {
        "gray": gray,
        "hsv": hsv,
        "grad_mag": grad_mag,
        "text_mask": text_mask,
        "flat_mask": flat_mask,
        "color_mask": color_mask,
    }


def _estimate_flat_noise_sigma(gray: np.ndarray, flat_mask: np.ndarray) -> float:
    """Estimate scanning/Gaussian noise in flat regions only using Immerkaer's Laplacian MAD.

    Unlike global Laplacian variance, this is NOT fooled by crisp dark text edges!
    """
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
    resp = np.abs(cv2.filter2D(gray.astype(np.float32), -1, kernel))
    flat_vals = resp[flat_mask]
    if flat_vals.size < 100:
        flat_vals = resp.ravel()
    sigma = float(np.median(flat_vals)) * math.sqrt(math.pi / 2.0) / 6.0
    return round(sigma, 2)


def _estimate_salt_pepper_ratio(gray: np.ndarray, flat_mask: np.ndarray) -> float:
    """Detect isolated extreme speckle pixels inside flat paper regions."""
    med = cv2.medianBlur(gray, 3)
    diff = np.abs(gray.astype(np.int16) - med.astype(np.int16))
    spikes = (diff > 45) & flat_mask
    flat_count = max(1, int(np.sum(flat_mask)))
    return round(float(np.sum(spikes)) / flat_count, 5)


def _estimate_edge_sharpness(gray: np.ndarray, grad_mag: np.ndarray) -> float:
    """Measure edge crispness on actual text/stroke pixels (not blank white margins)."""
    edges = grad_mag > max(20.0, float(np.percentile(grad_mag, 88)))
    if int(np.sum(edges)) < 50:
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F))
    edge_lap = float(np.mean(lap[edges]))
    return round(edge_lap, 2)


def analyze_document_image(bgr: np.ndarray, extra_meta: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Comprehensive document image diagnosis BEFORE any modification."""
    norm = _ensure_bgr(bgr)
    h, w = norm.shape[:2]
    masks = _build_region_masks(norm)
    gray: np.ndarray = masks["gray"]
    hsv: np.ndarray = masks["hsv"]
    grad_mag: np.ndarray = masks["grad_mag"]
    flat_mask: np.ndarray = masks["flat_mask"]
    color_mask: np.ndarray = masks["color_mask"]

    # Robust interior crop (ignore outer 3% scanner lid/border artifacts for paper stats)
    my, mx = max(1, int(h * 0.03)), max(1, int(w * 0.03))
    interior = gray[my:max(my + 2, h - my), mx:max(mx + 2, w - mx)]

    p5, p10, p50, p75, p90, p98 = [
        float(v) for v in np.percentile(interior, [5, 10, 50, 75, 90, 98])
    ]
    mean_brightness = float(np.mean(interior))
    contrast_std = float(np.std(interior))
    paper_bg = float(np.percentile(interior, 85))

    # Robust foreground ink level: inspect pixels noticeably darker than paper background
    # (prevents sparse-text clean documents from reading fg_text == paper_bg).
    ink_pixels = interior[interior < (paper_bg - 15.0)]
    if ink_pixels.size >= 40:
        fg_text = float(np.percentile(ink_pixels, 20))
    else:
        fg_text = float(np.percentile(interior, 1))
    separation = round(max(0.0, paper_bg - fg_text), 2)

    clipped_white_ratio = float(np.mean(interior >= 250))
    dark_ratio = float(np.mean(interior <= 35))

    # Color / Grayscale / Binary classification: use 99th percentile channel spread
    # so even a small colored official stamp or signature marks the page as color!
    channel_spread = np.max(norm, axis=2).astype(np.int16) - np.min(norm, axis=2).astype(np.int16)
    is_grayscale = float(np.percentile(channel_spread, 99.0)) < 12.0
    unique_samples = len(np.unique(gray[::4, ::4]))
    is_binary = is_grayscale and unique_samples <= 10

    # Color noise (chroma spread in flat regions)
    lab = cv2.cvtColor(norm, cv2.COLOR_BGR2LAB)
    flat_a = lab[:, :, 1][flat_mask]
    flat_b = lab[:, :, 2][flat_mask]
    color_noise_std = (
        float((np.std(flat_a) + np.std(flat_b)) * 0.5) if flat_a.size > 100 else 0.0
    )

    # Colored stamps / seals / photos / markings
    saturated_ratio = float(np.mean(color_mask > 0.35))
    has_colored_stamps_or_markings = (not is_grayscale) and (saturated_ratio > 0.004)
    red_blue_mask = (
        ((hsv[:, :, 0] < 15) | (hsv[:, :, 0] > 160) | ((hsv[:, :, 0] > 95) & (hsv[:, :, 0] < 135)))
        & (hsv[:, :, 1] > 55)
        & (hsv[:, :, 2] > 35)
    )
    has_stamps_or_signatures = bool(np.mean(red_blue_mask) > 0.0015)

    # Grid illumination analysis (8x8 blocks using 80th-percentile background)
    grid_bgs: list[float] = []
    grid_stds: list[float] = []
    bh, bw = max(8, h // 8), max(8, w // 8)
    for r in range(0, h - bh + 1, bh):
        for c in range(0, w - bw + 1, bw):
            patch = gray[r:r + bh, c:c + bw]
            grid_bgs.append(float(np.percentile(patch, 80)))
            grid_stds.append(float(np.std(patch)))
    bg_range = round(float(max(grid_bgs) - min(grid_bgs)), 2) if grid_bgs else 0.0
    bg_std = round(float(np.std(grid_bgs)), 2) if grid_bgs else 0.0

    # Noise & sharpness
    noise_sigma = _estimate_flat_noise_sigma(gray, flat_mask)
    speckle_ratio = _estimate_salt_pepper_ratio(gray, flat_mask)
    edge_sharpness = _estimate_edge_sharpness(gray, grad_mag)
    laplacian_var = round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2)

    # Text density & table detection
    text_pixel_ratio = float(np.mean(masks["text_mask"] > 0.35))
    has_tables = False
    try:
        inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        h_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, w // 14), 1))
        v_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, h // 14)))
        h_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, h_kern)
        v_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, v_kern)
        has_tables = bool(np.sum(h_lines > 0) > 100 and np.sum(v_lines > 0) > 60)
    except Exception:
        has_tables = False

    # Skew angle (only trigger if >= 5 consistent near-horizontal lines)
    skew_angle = round(detect_skew_angle(norm), 2)

    # Resolution assessment
    max_dim = max(h, w)
    resolution = "low" if max_dim < 750 else ("medium" if max_dim < 1800 else "high")
    image_kind = "binary_document" if is_binary else ("grayscale_scan" if is_grayscale else "color_document")

    # ── Degradation Diagnoses (conservative, evidence-based) ─────
    is_underexposed = (paper_bg < 155.0) or (mean_brightness < 115.0 and clipped_white_ratio < 0.03)
    is_overexposed = (clipped_white_ratio > 0.78 and separation < 75.0) or (paper_bg > 246 and fg_text > 175)
    is_uneven_lighting = bg_range > 48.0 and bg_std > 14.0
    is_faded = (paper_bg >= 165.0 and separation < 70.0) or (fg_text > 135.0 and contrast_std < 38.0)
    is_low_contrast = (separation < 95.0 or contrast_std < 28.0) and not is_binary
    is_noisy = (noise_sigma > 3.2) or (speckle_ratio > 0.005)
    is_color_noisy = (not is_grayscale) and (color_noise_std > 4.5) and is_noisy
    is_blurry = (edge_sharpness < 38.0) and (not is_binary)
    is_severely_blurred = (edge_sharpness < 18.0) and (not is_binary)
    is_skewed = abs(skew_angle) > 0.75
    is_low_res = max_dim < 750

    issues: list[dict[str, Any]] = []
    if is_underexposed:
        issues.append({"code": "underexposed", "severity": "medium", "label": f"Underexposed / dim paper background ({paper_bg:.0f}/255)"})
    if is_overexposed:
        issues.append({"code": "overexposed", "severity": "medium", "label": f"Overexposed / washed highlights ({clipped_white_ratio*100:.0f}% near-white)"})
    if is_uneven_lighting:
        issues.append({"code": "uneven_lighting", "severity": "medium", "label": f"Uneven illumination / shadows across page (range {bg_range:.0f})"})
    if is_faded:
        issues.append({"code": "faded", "severity": "medium", "label": f"Faded ink / low ink-to-paper separation ({separation:.0f})"})
    elif is_low_contrast:
        issues.append({"code": "low_contrast", "severity": "low", "label": f"Low dynamic contrast (std={contrast_std:.1f}, sep={separation:.0f})"})
    if is_noisy:
        kind = "salt-and-pepper speckles" if speckle_ratio > 0.0025 else ("color noise" if is_color_noisy else "scanning/Gaussian noise")
        issues.append({"code": "noisy", "severity": "medium" if noise_sigma > 6 else "low", "label": f"Visible {kind} in paper regions (sigma={noise_sigma:.1f})"})
    if is_severely_blurred:
        issues.append({"code": "severe_blur", "severity": "high", "label": f"Significant defocus/blur on text edges (edge score={edge_sharpness:.1f})"})
    elif is_blurry:
        issues.append({"code": "mild_blur", "severity": "low", "label": f"Mild edge softness on text (edge score={edge_sharpness:.1f})"})
    if is_skewed:
        issues.append({"code": "skewed", "severity": "low", "label": f"Page skew detected ({skew_angle:+.1f}°)"})
    if is_low_res:
        issues.append({"code": "low_resolution", "severity": "low", "label": f"Low resolution ({w}×{h}px)"})

    if not issues:
        overall_condition = "already_clear"
    elif any(i["severity"] == "high" for i in issues) or len(issues) >= 4:
        overall_condition = "severe_degradation"
    elif len(issues) >= 2 or any(i["severity"] == "medium" for i in issues):
        overall_condition = "moderate_degradation"
    else:
        overall_condition = "mild_degradation"

    detected_elements = ["printed text" if text_pixel_ratio > 0.03 else "low text density"]
    if has_stamps_or_signatures:
        detected_elements.append("colored stamps/seals or ink markings")
    if has_tables:
        detected_elements.append("tables / structured rulings")
    if resolution == "high" and text_pixel_ratio > 0.04:
        detected_elements.append("fine legal text strokes")

    return {
        "width": w,
        "height": h,
        "dpi": (extra_meta or {}).get("dpi"),
        "color_space": "Grayscale" if is_grayscale else "BGR/RGB Color",
        "channels": 1 if is_grayscale else 3,
        "image_kind": image_kind,
        "is_grayscale": is_grayscale,
        "is_binary": is_binary,
        "resolution": resolution,
        "mean_brightness": round(mean_brightness, 2),
        "paper_bg_brightness": round(paper_bg, 2),
        "foreground_text_level": round(fg_text, 2),
        "text_paper_separation": separation,
        "contrast_std": round(contrast_std, 2),
        "clipped_white_ratio": round(clipped_white_ratio, 4),
        "dark_ratio": round(dark_ratio, 4),
        "bg_illumination_range": bg_range,
        "bg_illumination_std": bg_std,
        "noise_sigma": noise_sigma,
        "speckle_ratio": speckle_ratio,
        "color_noise_std": round(color_noise_std, 2),
        "edge_sharpness": edge_sharpness,
        "sharpness_laplacian": laplacian_var,
        "skew_angle": skew_angle,
        "text_density": round(text_pixel_ratio, 4),
        "has_colored_stamps_or_markings": has_colored_stamps_or_markings,
        "has_stamps_or_signatures": has_stamps_or_signatures,
        "has_tables": has_tables,
        "detected_elements": detected_elements,
        "overall_condition": overall_condition,
        "issues": issues,
        # Flags for planner
        "is_underexposed": is_underexposed,
        "is_overexposed": is_overexposed,
        "is_uneven_lighting": is_uneven_lighting,
        "is_faded": is_faded,
        "is_low_contrast": is_low_contrast,
        "is_noisy": is_noisy,
        "is_color_noisy": is_color_noisy,
        "is_blurry": is_blurry,
        "is_severely_blurred": is_severely_blurred,
        "is_skewed": is_skewed,
        "is_low_res": is_low_res,
        "has_uneven_lighting": is_uneven_lighting,
        "is_dark": is_underexposed,
    }


# ── 2. Intelligent Processing Planner ───────────────────────────

def create_processing_plan(
    analysis: dict[str, Any],
    settings: Optional[QualitySettings] = None,
) -> dict[str, Any]:
    """Create an explainable, selective processing plan from the diagnosis."""
    cfg = settings or QualitySettings()
    selected: list[dict[str, Any]] = []
    avoided: list[dict[str, str]] = []
    preservation: list[str] = ["Original text strokes and punctuation", "Page boundaries and margins"]
    warnings: list[str] = []

    if cfg.preserve_colors and analysis.get("has_colored_stamps_or_markings"):
        preservation.append("Colored stamps, seals, and ink signatures (chroma-protected)")
    if analysis.get("has_tables"):
        preservation.append("Table lines and cell alignment")

    is_manual = cfg.preset == "manual"
    is_conservative = cfg.preset == "conservative"
    scale_mult = 0.65 if is_conservative else 1.0

    # Check No-Op first
    if not is_manual and analysis["overall_condition"] == "already_clear":
        avoided.extend([
            {"operation": "Brightness / exposure adjustment", "reason": f"Paper background is already well exposed ({analysis['paper_bg_brightness']:.0f}/255)."},
            {"operation": "Contrast stretching / CLAHE", "reason": f"Text-to-paper separation is strong ({analysis['text_paper_separation']:.0f})."},
            {"operation": "Denoising & sharpening", "reason": "Flat background noise is negligible and edges are crisp; processing would add unnecessary halos or blur."},
            {"operation": "Binarization / thresholding", "reason": "Preserving natural shading, signatures, and anti-aliased strokes."},
        ])
        return {
            "preset": cfg.preset,
            "is_noop": True,
            "summary": "Document is already clear and legible. Preserved original unchanged to avoid degrading text or details.",
            "selected_operations": [],
            "avoided_operations": avoided,
            "preservation_targets": preservation,
            "warnings": warnings,
        }

    # 1. Resolution upscaling (only when genuinely low resolution)
    if analysis["is_low_res"]:
        scale = 2.0 if max(analysis["width"], analysis["height"]) < 600 else 1.5
        selected.append({
            "key": "upscale",
            "operation": f"Aspect-preserving resolution scaling ({scale:.1f}× Lanczos)",
            "reason": f"Input resolution is low ({analysis['width']}×{analysis['height']}px).",
            "params": {"scale": scale},
        })
    else:
        avoided.append({
            "operation": "Upscaling",
            "reason": f"Resolution ({analysis['width']}×{analysis['height']}px) is already adequate.",
        })

    # 2. Deskewing
    want_deskew = cfg.deskew if (is_manual and cfg.deskew is not None) else analysis["is_skewed"]
    if want_deskew and abs(analysis["skew_angle"]) >= 0.4:
        selected.append({
            "key": "deskew",
            "operation": f"Geometric deskew ({analysis['skew_angle']:+.1f}°)",
            "reason": "Tilted text lines detected; corrects alignment while keeping borders intact.",
            "params": {"angle": analysis["skew_angle"]},
        })
    else:
        avoided.append({
            "operation": "Rotation / deskew",
            "reason": f"Document alignment is straight ({analysis['skew_angle']:+.1f}°).",
        })

    # 3. Denoising (flat-region weighted so text edges are protected)
    if is_manual and cfg.denoise_intensity is not None:
        if cfg.denoise_intensity > 0:
            h_val = round(2.0 + cfg.denoise_intensity * 0.8, 1)
            if cfg.denoise_intensity >= 8:
                warnings.append("High manual denoise intensity clamped slightly around text strokes to prevent smudging fine characters.")
            selected.append({
                "key": "denoise",
                "operation": f"Region-aware denoising (manual intensity {cfg.denoise_intensity}/10)",
                "reason": "Requested via manual settings; stronger in paper background, lighter on text strokes.",
                "params": {"h": h_val, "speckle": analysis["speckle_ratio"] > 0.002},
            })
        else:
            avoided.append({"operation": "Denoising", "reason": "Disabled in manual settings."})
    elif analysis["is_noisy"] and not analysis["is_binary"]:
        h_val = round(min(8.5, max(3.5, analysis["noise_sigma"] * 0.75)) * scale_mult, 1)
        selected.append({
            "key": "denoise",
            "operation": f"Edge-protected Non-Local Means denoising (h={h_val})",
            "reason": f"Measured flat-region noise sigma={analysis['noise_sigma']:.1f}.",
            "params": {"h": h_val, "speckle": analysis["speckle_ratio"] > 0.0025},
        })
    else:
        avoided.append({
            "operation": "Denoising",
            "reason": f"Paper noise is already low (sigma={analysis['noise_sigma']:.1f}); skipped to preserve fine strokes.",
        })

    # 4. Illumination & Exposure (NEVER blindly brighten already well-exposed documents!)
    want_bg = cfg.background_correction if (is_manual and cfg.background_correction is not None) else (
        analysis["is_uneven_lighting"] or analysis["is_underexposed"] or analysis["is_overexposed"]
    )
    if want_bg:
        if analysis["is_overexposed"]:
            selected.append({
                "key": "tonal_recover_highlights",
                "operation": "Gentle highlight recovery (gamma darkening)",
                "reason": "Document highlights are slightly washed out; restoring mid-tone ink legibility without clipping.",
                "params": {"gamma": 1.15},
            })
        elif analysis["is_uneven_lighting"] or analysis["is_underexposed"]:
            selected.append({
                "key": "illumination",
                "operation": "Smooth ratio illumination normalization",
                "reason": (
                    f"Uneven illumination range={analysis['bg_illumination_range']:.0f}"
                    if analysis["is_uneven_lighting"]
                    else f"Underexposed paper background ({analysis['paper_bg_brightness']:.0f}/255)"
                ),
                "params": {
                    "target_bg": min(232.0, max(195.0, analysis["paper_bg_brightness"] + (28.0 if analysis["is_underexposed"] else 10.0))),
                    "max_gain": 1.32 if not is_conservative else 1.18,
                    "gamma": 0.85 if analysis["is_underexposed"] else 1.0,
                    "preserve_colors": cfg.preserve_colors,
                },
            })
        else:
            avoided.append({
                "operation": "Illumination correction",
                "reason": "Lighting uniformity and exposure are already balanced.",
            })
    else:
        avoided.append({
            "operation": "Brightness / illumination boost",
            "reason": f"Exposure is balanced (paper={analysis['paper_bg_brightness']:.0f}/255, lighting range={analysis['bg_illumination_range']:.0f}); avoids washing out text.",
        })

    # 5. Contrast & Faded-Ink Recovery
    if is_manual and cfg.contrast_intensity is not None:
        if cfg.contrast_intensity > 0:
            clip = round(1.0 + cfg.contrast_intensity * 0.16, 2)
            alpha = round(min(0.85, 0.25 + cfg.contrast_intensity * 0.06), 2)
            if cfg.contrast_intensity >= 8:
                warnings.append("High contrast intensity blended carefully to avoid unnatural dark artifacts or thick text.")
            selected.append({
                "key": "contrast",
                "operation": f"Controlled local contrast (CLAHE clip={clip}, blend={alpha})",
                "reason": "Requested via manual settings.",
                "params": {"clip_limit": clip, "alpha": alpha, "preserve_colors": cfg.preserve_colors},
            })
        else:
            avoided.append({"operation": "Contrast adjustment", "reason": "Disabled in manual settings."})
    elif (analysis["is_faded"] or analysis["is_low_contrast"]) and not analysis["is_binary"]:
        clip = round((1.8 if analysis["is_faded"] else 1.45) * scale_mult, 2)
        alpha = round((0.68 if analysis["is_faded"] else 0.5) * scale_mult, 2)
        selected.append({
            "key": "contrast",
            "operation": f"Controlled contrast & faded-ink recovery (CLAHE clip={clip}, blend={alpha})",
            "reason": f"Low ink-to-paper separation ({analysis['text_paper_separation']:.0f}) / faded appearance detected.",
            "params": {
                "clip_limit": clip,
                "alpha": alpha,
                "preserve_colors": cfg.preserve_colors,
                "is_faded": bool(analysis["is_faded"]),
                "paper_bg": float(analysis["paper_bg_brightness"]),
            },
        })
    else:
        avoided.append({
            "operation": "Contrast stretching / CLAHE",
            "reason": f"Text contrast is already adequate (separation={analysis['text_paper_separation']:.0f}).",
        })

    # 6. Text-region-aware sharpening / deblurring
    if is_manual and cfg.sharpen_intensity is not None:
        if cfg.sharpen_intensity > 0:
            amt = round(0.15 + cfg.sharpen_intensity * 0.06, 2)
            if cfg.sharpen_intensity >= 8:
                warnings.append("High sharpening applied strictly to text edges to minimize background haloing.")
            selected.append({
                "key": "sharpen",
                "operation": f"Text-region unsharp mask (strength={amt})",
                "reason": "Requested via manual settings.",
                "params": {"amount": amt, "sigma": 1.3},
            })
        else:
            avoided.append({"operation": "Sharpening", "reason": "Disabled in manual settings."})
    elif analysis["is_blurry"] and not analysis["is_binary"]:
        amt = round((0.62 if analysis["is_severely_blurred"] else 0.42) * scale_mult, 2)
        if analysis["is_severely_blurred"]:
            warnings.append("Severe source blur detected; sharpening improves edge definition but cannot reconstruct lost fine characters.")
        selected.append({
            "key": "sharpen",
            "operation": f"Text-aware unsharp deblurring (strength={amt})",
            "reason": f"Soft/blurred text edges detected (edge score={analysis['edge_sharpness']:.1f}).",
            "params": {"amount": amt, "sigma": 1.5 if analysis["is_severely_blurred"] else 1.2},
        })
    else:
        avoided.append({
            "operation": "Sharpening",
            "reason": f"Text edges are already crisp (edge score={analysis['edge_sharpness']:.1f}); skipped to avoid ringing/halos.",
        })

    avoided.append({
        "operation": "Aggressive adaptive binarization (1-bit black/white)",
        "reason": "Avoided to protect handwritten signatures, colored stamps, subtle shading, and anti-aliased legal text.",
    })

    if not selected:
        return {
            "preset": cfg.preset,
            "is_noop": True,
            "summary": "No corrective operations were necessary after analysis; original preserved.",
            "selected_operations": [],
            "avoided_operations": avoided,
            "preservation_targets": preservation,
            "warnings": warnings,
        }

    return {
        "preset": cfg.preset,
        "is_noop": False,
        "summary": f"Planned {len(selected)} targeted operation(s) for {analysis['overall_condition'].replace('_', ' ')}.",
        "selected_operations": selected,
        "avoided_operations": avoided,
        "preservation_targets": preservation,
        "warnings": warnings,
    }


# ── 3. Region-Aware Adaptive Execution ──────────────────────────

def _apply_safe_illumination(
    bgr: np.ndarray,
    text_mask: np.ndarray,
    color_mask: np.ndarray,
    target_bg: float,
    max_gain: float,
    gamma: float,
    preserve_colors: bool,
) -> np.ndarray:
    """Normalize shadows / underexposure gently relative to local background,
    clamping gain so backgrounds are NEVER bleached and stamps keep color."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    l_float = l_chan.astype(np.float32)

    # Estimate smooth background surface via large morphological closing + Gaussian blur
    k = max(31, (min(bgr.shape[:2]) // 14) | 1)
    k = min(k, 81)
    bg_est = cv2.GaussianBlur(cv2.dilate(l_chan, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))), (k, k), 0).astype(np.float32)
    bg_est = np.maximum(bg_est, 45.0)

    # Bounded correction ratio: lift dark shadowed regions toward target_bg without clipping
    gain = np.clip(target_bg / bg_est, 0.92, max_gain)
    # Apply less aggressive gain on already saturated colored stamps/photos
    if preserve_colors:
        gain = gain * (1.0 - 0.65 * color_mask) + 1.0 * (0.65 * color_mask)

    l_corr = l_float * gain
    if abs(gamma - 1.0) > 0.02:
        l_norm = np.clip(l_corr / 255.0, 0.0, 1.0)
        l_corr = (np.power(l_norm, gamma) * 255.0)

    l_out = np.clip(l_corr, 0, 255).astype(np.uint8)
    merged = cv2.merge([l_out, a_chan, b_chan])
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


def _apply_controlled_contrast(
    bgr: np.ndarray,
    color_mask: np.ndarray,
    clip_limit: float,
    alpha: float,
    preserve_colors: bool,
    is_faded: bool = False,
    paper_bg: float = 230.0,
) -> np.ndarray:
    """Apply conservative blended CLAHE (plus gentle ink-darkening for faded scans) on luminance only."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    l_work = l_chan.astype(np.float32)

    if is_faded:
        # Darken faded foreground ink slightly without lifting or clipping background paper
        p_low = float(np.percentile(l_work, 2))
        anchor_high = max(p_low + 20.0, min(240.0, paper_bg))
        if p_low > 65.0 and anchor_high > p_low:
            # Smoothly expand [p_low .. anchor_high] down to [max(25, p_low - 55) .. anchor_high]
            target_low = max(25.0, p_low - 55.0)
            norm_pos = np.clip((l_work - p_low) / (anchor_high - p_low), 0.0, 1.0)
            below = l_work < anchor_high
            l_work[below] = target_low + norm_pos[below] * (anchor_high - target_low)

    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8))
    l_clahe = clahe.apply(np.clip(l_work, 0, 255).astype(np.uint8)).astype(np.float32)
    l_orig = l_chan.astype(np.float32)

    eff_alpha = np.full_like(l_orig, alpha, dtype=np.float32)
    if preserve_colors:
        eff_alpha = eff_alpha * (1.0 - 0.55 * color_mask)

    l_blend = np.clip(l_work * (1.0 - eff_alpha * 0.6) + l_clahe * (eff_alpha * 0.6), 0, 255).astype(np.uint8)
    return cv2.cvtColor(cv2.merge([l_blend, a_chan, b_chan]), cv2.COLOR_LAB2BGR)


def _apply_region_aware_denoise(
    bgr: np.ndarray,
    text_mask: np.ndarray,
    h_val: float,
    speckle: bool,
    is_grayscale: bool,
) -> np.ndarray:
    """Denoise flat background regions strongly while protecting crisp text strokes."""
    h_eff = float(max(1.5, h_val))
    if is_grayscale:
        den_g = cv2.fastNlMeansDenoising(bgr[:, :, 0], None, h=h_eff, templateWindowSize=7, searchWindowSize=21)
        denoised = cv2.cvtColor(den_g, cv2.COLOR_GRAY2BGR)
    else:
        denoised = cv2.fastNlMeansDenoisingColored(
            bgr, None, h=h_eff, hColor=max(1.5, h_eff * 0.8),
            templateWindowSize=7, searchWindowSize=21,
        )

    if speckle:
        # Clean isolated salt-and-pepper spikes in flat regions only
        med = cv2.medianBlur(denoised, 3)
        spike_mask = (np.max(np.abs(denoised.astype(np.int16) - med.astype(np.int16)), axis=2) > 40)
        flat_3c = ((1.0 - text_mask) > 0.65) & spike_mask
        denoised[flat_3c] = med[flat_3c]

    # Blend: 90% denoised in flat paper, 25% denoised on text edges to keep fine strokes sharp!
    weight_den = np.clip(0.90 - 0.65 * text_mask, 0.20, 0.90)[:, :, None]
    out = denoised.astype(np.float32) * weight_den + bgr.astype(np.float32) * (1.0 - weight_den)
    return np.clip(out, 0, 255).astype(np.uint8)


def _apply_text_aware_sharpen(
    bgr: np.ndarray,
    text_mask: np.ndarray,
    amount: float,
    sigma: float,
) -> np.ndarray:
    """Sharpen luminance ONLY around detected text/edges to eliminate background noise amplification & halos."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    l_float = l_chan.astype(np.float32)
    blurred = cv2.GaussianBlur(l_float, (0, 0), sigma)
    detail = l_float - blurred
    # Clamp extreme halos and mask to text regions (+ small baseline 0.1)
    detail = np.clip(detail, -38.0, 38.0)
    weight = np.clip(0.08 + 0.92 * text_mask, 0.08, 1.0)
    l_sharp = np.clip(l_float + detail * amount * weight, 0, 255).astype(np.uint8)
    return cv2.cvtColor(cv2.merge([l_sharp, a_chan, b_chan]), cv2.COLOR_LAB2BGR)


def execute_processing_plan(
    bgr: np.ndarray,
    analysis: dict[str, Any],
    plan: dict[str, Any],
    intensity_scale: float = 1.0,
) -> tuple[np.ndarray, list[str]]:
    """Execute the planned operations selectively with region protection."""
    norm = _ensure_bgr(bgr)
    if plan.get("is_noop"):
        return norm.copy(), []

    result = norm.copy()
    executed: list[str] = []

    for step in plan.get("selected_operations", []):
        key = step["key"]
        params = step.get("params", {})

        if key == "upscale":
            result = upscale(result, scale=float(params.get("scale", 1.5)))
            executed.append(step["operation"])

        elif key == "deskew":
            result = deskew(result, angle=float(params["angle"]))
            executed.append(step["operation"])

        elif key == "denoise":
            masks = _build_region_masks(result)
            h_val = float(params.get("h", 5.0)) * intensity_scale
            result = _apply_region_aware_denoise(
                result,
                masks["text_mask"],
                h_val=h_val,
                speckle=bool(params.get("speckle", False)),
                is_grayscale=bool(analysis.get("is_grayscale", False)),
            )
            executed.append(step["operation"])

        elif key == "illumination":
            masks = _build_region_masks(result)
            max_gain = 1.0 + (float(params.get("max_gain", 1.28)) - 1.0) * intensity_scale
            gamma = 1.0 + (float(params.get("gamma", 1.0)) - 1.0) * intensity_scale
            result = _apply_safe_illumination(
                result,
                masks["text_mask"],
                masks["color_mask"],
                target_bg=float(params.get("target_bg", 222.0)),
                max_gain=max_gain,
                gamma=gamma,
                preserve_colors=bool(params.get("preserve_colors", True)),
            )
            executed.append(step["operation"])

        elif key == "tonal_recover_highlights":
            gamma = 1.0 + (float(params.get("gamma", 1.15)) - 1.0) * intensity_scale
            lut = np.array([((i / 255.0) ** gamma) * 255.0 for i in range(256)], dtype=np.uint8)
            result = cv2.LUT(result, lut)
            executed.append(step["operation"])

        elif key == "contrast":
            masks = _build_region_masks(result)
            clip_limit = max(1.05, float(params.get("clip_limit", 1.5)) * (0.7 + 0.3 * intensity_scale))
            alpha = float(params.get("alpha", 0.5)) * intensity_scale
            result = _apply_controlled_contrast(
                result,
                masks["color_mask"],
                clip_limit=clip_limit,
                alpha=alpha,
                preserve_colors=bool(params.get("preserve_colors", True)),
                is_faded=bool(params.get("is_faded", False)),
                paper_bg=float(params.get("paper_bg", 230.0)),
            )
            executed.append(step["operation"])

        elif key == "sharpen":
            masks = _build_region_masks(result)
            amt = float(params.get("amount", 0.4)) * intensity_scale
            result = _apply_text_aware_sharpen(
                result,
                masks["text_mask"],
                amount=amt,
                sigma=float(params.get("sigma", 1.2)),
            )
            executed.append(step["operation"])

    return result, executed


# ── 4. Quality Validation Engine ────────────────────────────────

def _compute_ssim_and_psnr(orig_bgr: np.ndarray, proc_bgr: np.ndarray) -> tuple[float, float]:
    """Compute SSIM and PSNR between original and processed images (resizing if deskew/upscaled)."""
    h, w = orig_bgr.shape[:2]
    if proc_bgr.shape[:2] != (h, w):
        proc_cmp = cv2.resize(proc_bgr, (w, h), interpolation=cv2.INTER_AREA)
    else:
        proc_cmp = proc_bgr

    g1 = cv2.cvtColor(orig_bgr, cv2.COLOR_BGR2GRAY).astype(np.float64)
    g2 = cv2.cvtColor(proc_cmp, cv2.COLOR_BGR2GRAY).astype(np.float64)

    mse = float(np.mean((g1 - g2) ** 2))
    psnr = 99.0 if mse < 1e-6 else round(10.0 * math.log10((255.0 ** 2) / mse), 2)

    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu1 = cv2.GaussianBlur(g1, (11, 11), 1.5)
    mu2 = cv2.GaussianBlur(g2, (11, 11), 1.5)
    s1 = cv2.GaussianBlur(g1 * g1, (11, 11), 1.5) - mu1 * mu1
    s2 = cv2.GaussianBlur(g2 * g2, (11, 11), 1.5) - mu2 * mu2
    s12 = cv2.GaussianBlur(g1 * g2, (11, 11), 1.5) - mu1 * mu2
    ssim_map = ((2 * mu1 * mu2 + c1) * (2 * s12 + c2)) / ((mu1 * mu1 + mu2 * mu2 + c1) * (s1 + s2 + c2))
    ssim = round(float(np.clip(np.mean(ssim_map), 0.0, 1.0)), 4)
    return ssim, psnr


def validate_processed_output(
    orig_bgr: np.ndarray,
    proc_bgr: np.ndarray,
    orig_analysis: dict[str, Any],
    plan: dict[str, Any],
) -> dict[str, Any]:
    """Validate processed image against original and reject harmful changes."""
    if plan.get("is_noop"):
        return {
            "passed": True,
            "verdict": "preserved_no_op",
            "reason": "Input was already clear; original preserved unchanged.",
            "ssim": 1.0,
            "psnr": 99.0,
            "metrics_before": {
                "brightness": orig_analysis["paper_bg_brightness"],
                "contrast_separation": orig_analysis["text_paper_separation"],
                "noise_sigma": orig_analysis["noise_sigma"],
                "edge_sharpness": orig_analysis["edge_sharpness"],
                "clipped_white_pct": round(orig_analysis["clipped_white_ratio"] * 100, 2),
            },
            "metrics_after": {
                "brightness": orig_analysis["paper_bg_brightness"],
                "contrast_separation": orig_analysis["text_paper_separation"],
                "noise_sigma": orig_analysis["noise_sigma"],
                "edge_sharpness": orig_analysis["edge_sharpness"],
                "clipped_white_pct": round(orig_analysis["clipped_white_ratio"] * 100, 2),
            },
            "failures": [],
        }

    after = analyze_document_image(proc_bgr)
    # Note: if deskew/upscale changed dimensions, skip pixel SSIM penalty slightly
    geometry_changed = any(s["key"] in ("deskew", "upscale") for s in plan.get("selected_operations", []))
    ssim, psnr = _compute_ssim_and_psnr(orig_bgr, proc_bgr)

    failures: list[str] = []

    # Guard 1: Did processing wash out the document / increase pure-white clipping excessively?
    clip_delta = after["clipped_white_ratio"] - orig_analysis["clipped_white_ratio"]
    if clip_delta > 0.12:
        failures.append(f"Excessive highlight clipping (+{clip_delta*100:.1f}% near-white pixels; risks washing out text).")

    # Guard 2: Unnecessary global over-brightening when not underexposed
    bg_shift = after["paper_bg_brightness"] - orig_analysis["paper_bg_brightness"]
    if not orig_analysis["is_underexposed"] and not orig_analysis["is_uneven_lighting"] and bg_shift > 28.0:
        failures.append(f"Paper background brightened unnecessarily (+{bg_shift:.1f} levels).")

    # Guard 3: Did text contrast separation drop noticeably?
    sep_ratio = after["text_paper_separation"] / max(1.0, orig_analysis["text_paper_separation"])
    if sep_ratio < 0.85:
        failures.append(f"Text-to-background contrast decreased (from {orig_analysis['text_paper_separation']:.0f} to {after['text_paper_separation']:.0f}).")

    # Guard 4: Did noise amplify significantly in flat regions?
    if after["noise_sigma"] > orig_analysis["noise_sigma"] * 1.45 + 1.2:
        failures.append(f"Background noise amplified (sigma {orig_analysis['noise_sigma']:.1f} -> {after['noise_sigma']:.1f}).")

    # Guard 5: Oversharpening / ringing check (edge sharpness jumped > 2.6x while noise jumped)
    if after["edge_sharpness"] > orig_analysis["edge_sharpness"] * 2.6 and after["noise_sigma"] > orig_analysis["noise_sigma"] + 1.5:
        failures.append("Excessive sharpening artifacts / edge halos detected.")

    # Guard 6: Structural similarity dropped drastically without geometric transform
    if (not geometry_changed) and ssim < 0.62:
        failures.append(f"Structural similarity dropped too low (SSIM={ssim:.2f}), risking visual distortion.")

    passed = len(failures) == 0
    return {
        "passed": passed,
        "verdict": "improved" if passed else "rejected",
        "reason": "Output improved readability while preserving content fidelity." if passed else "; ".join(failures),
        "ssim": ssim,
        "psnr": psnr,
        "metrics_before": {
            "brightness": orig_analysis["paper_bg_brightness"],
            "contrast_separation": orig_analysis["text_paper_separation"],
            "noise_sigma": orig_analysis["noise_sigma"],
            "edge_sharpness": orig_analysis["edge_sharpness"],
            "clipped_white_pct": round(orig_analysis["clipped_white_ratio"] * 100, 2),
        },
        "metrics_after": {
            "brightness": after["paper_bg_brightness"],
            "contrast_separation": after["text_paper_separation"],
            "noise_sigma": after["noise_sigma"],
            "edge_sharpness": after["edge_sharpness"],
            "clipped_white_pct": round(after["clipped_white_ratio"] * 100, 2),
        },
        "failures": failures,
    }


def run_intelligent_quality_pipeline(
    bgr: np.ndarray,
    settings: Optional[QualitySettings] = None,
) -> dict[str, Any]:
    """Full pipeline: Analyze -> Plan -> Execute -> Validate -> Fallback/Rollback if needed."""
    norm = _ensure_bgr(bgr)
    analysis = analyze_document_image(norm)
    plan = create_processing_plan(analysis, settings)

    if plan["is_noop"]:
        validation = validate_processed_output(norm, norm, analysis, plan)
        return {
            "image": norm,
            "analysis": analysis,
            "plan": plan,
            "operations_executed": ["Original preserved unchanged (already clear)"],
            "validation": validation,
        }

    # Attempt 1: Planned intensity
    proc1, ops1 = execute_processing_plan(norm, analysis, plan, intensity_scale=1.0)
    val1 = validate_processed_output(norm, proc1, analysis, plan)
    if val1["passed"]:
        return {
            "image": proc1,
            "analysis": analysis,
            "plan": plan,
            "operations_executed": ops1,
            "validation": val1,
        }

    # Attempt 2: Conservative 50% fallback
    proc2, ops2 = execute_processing_plan(norm, analysis, plan, intensity_scale=0.5)
    val2 = validate_processed_output(norm, proc2, analysis, plan)
    if val2["passed"]:
        val2["verdict"] = "reverted_to_safer_pass"
        val2["reason"] = (
            f"Primary pass failed validation ({val1['reason']}); "
            "applied conservative 50% pass which passed quality checks."
        )
        return {
            "image": proc2,
            "analysis": analysis,
            "plan": plan,
            "operations_executed": [f"{op} (conservative)" for op in ops2],
            "validation": val2,
        }

    # Attempt 3: Safe rollback to original so user NEVER receives a worse image
    rollback_val = validate_processed_output(norm, norm, analysis, {**plan, "is_noop": True})
    rollback_val["passed"] = True
    rollback_val["verdict"] = "rejected_kept_original"
    rollback_val["reason"] = (
        f"Processed output was rejected by quality gate ({val2['reason']}). "
        "Returned original document unchanged to protect legal evidence."
    )
    return {
        "image": norm.copy(),
        "analysis": analysis,
        "plan": plan,
        "operations_executed": ["Reverted to original after quality validation rejected changes"],
        "validation": rollback_val,
    }
