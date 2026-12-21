"""Stage 3: Arabic-safe OpenCV image preprocessing for scanned book pages."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple

import cv2
import numpy as np
from PIL import Image

import config


@dataclass
class ImageDiagnostics:
    """Measured visual characteristics of a page image."""

    width: int
    height: int
    mean_brightness: float
    bg_brightness: float
    contrast_span: float
    bg_unevenness: float
    sharpness_score: float
    noise_level: float
    ink_ratio: float
    is_blank: bool


@dataclass
class ProcessedImageResult:
    """Output of Stage 3 preprocessing."""

    image: Image.Image
    diagnostics: ImageDiagnostics
    skew_angle: float = 0.0
    steps_applied: List[str] = field(default_factory=list)


def pil_to_bgr(img: Image.Image) -> np.ndarray:
    """Convert PIL Image to OpenCV BGR numpy array."""
    rgb = img.convert("RGB")
    arr = np.array(rgb, dtype=np.uint8)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def gray_to_pil(gray: np.ndarray) -> Image.Image:
    """Convert grayscale OpenCV numpy array back to PIL Image."""
    return Image.fromarray(gray, mode="L")


def inspect_gray_image(gray: np.ndarray) -> ImageDiagnostics:
    """Analyze brightness, contrast, background shading, noise, sharpness, and blankness."""
    h, w = gray.shape[:2]
    # Sample on a downscaled view for speed on very high-DPI scans
    scale = min(1.0, 1000.0 / max(h, w, 1))
    if scale < 1.0:
        sample = cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    else:
        sample = gray

    p05, p50, p90, p95 = np.percentile(sample, [5, 50, 90, 95])
    mean_brightness = float(np.mean(sample))
    std_val = float(np.std(sample))
    contrast_span = float(p95 - p05)

    # Measure background unevenness across 4 quadrants
    sh, sw = sample.shape[:2]
    mh, mw = max(1, sh // 2), max(1, sw // 2)
    quads = [
        sample[:mh, :mw],
        sample[:mh, mw:],
        sample[mh:, :mw],
        sample[mh:, mw:],
    ]
    quad_bgs = [float(np.percentile(q, 85)) for q in quads if q.size > 0]
    bg_unevenness = (max(quad_bgs) - min(quad_bgs)) if len(quad_bgs) >= 2 else 0.0

    # Estimate sharpness via Laplacian variance
    lap = cv2.Laplacian(sample, cv2.CV_64F)
    sharpness = float(lap.var())

    # Estimate high-frequency noise using median-residual MAD on light background pixels
    blurred = cv2.GaussianBlur(sample, (3, 3), 0)
    residual = np.abs(sample.astype(np.float32) - blurred.astype(np.float32))
    bg_mask = sample >= (p50 - 15)
    noise_level = float(np.mean(residual[bg_mask])) if np.any(bg_mask) else float(np.mean(residual))

    # Measure dark-ink fraction relative to page background
    ink_thresh = max(10.0, float(p90) - 35.0)
    ink_ratio = float(np.mean(sample < ink_thresh))

    is_blank = std_val < config.BLANK_IMAGE_STD_THRESHOLD and ink_ratio < config.BLANK_INK_RATIO_THRESHOLD

    return ImageDiagnostics(
        width=w,
        height=h,
        mean_brightness=round(mean_brightness, 2),
        bg_brightness=round(float(p90), 2),
        contrast_span=round(contrast_span, 2),
        bg_unevenness=round(bg_unevenness, 2),
        sharpness_score=round(sharpness, 2),
        noise_level=round(noise_level, 2),
        ink_ratio=round(ink_ratio, 5),
        is_blank=is_blank,
    )


def _rotate_gray(gray: np.ndarray, angle_deg: float) -> np.ndarray:
    """Rotate grayscale image by angle_deg (positive = counter-clockwise) with background border fill."""
    h, w = gray.shape[:2]
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle_deg, 1.0)

    # Expand canvas slightly so corners of tilted text are never cropped off
    abs_cos = abs(mat[0, 0])
    abs_sin = abs(mat[0, 1])
    bound_w = int(h * abs_sin + w * abs_cos)
    bound_h = int(h * abs_cos + w * abs_sin)
    mat[0, 2] += bound_w / 2.0 - center[0]
    mat[1, 2] += bound_h / 2.0 - center[1]

    bg_val = int(np.percentile(gray, 90))
    return cv2.warpAffine(
        gray,
        mat,
        (bound_w, bound_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=bg_val,
    )


def estimate_skew_angle(gray: np.ndarray, max_angle: float = 12.0) -> float:
    """Estimate page skew angle in degrees (returns rotation needed to straighten text lines).

    Uses horizontal text-line projection-profile variance maximization refined around
    Hough-line candidates. This works reliably for both Arabic (connected baseline) and English.
    """
    h, w = gray.shape[:2]
    if h < 120 or w < 120:
        return 0.0

    # Downscale to ~900px max side for fast, robust skew estimation
    scale = min(1.0, 900.0 / max(h, w))
    small = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)

    # Flatten uneven gutter lighting locally BEFORE thresholding so dark shadows
    # are never mistaken for giant tilted ink blocks.
    bg_est = cv2.GaussianBlur(small, (31, 31), 0)
    flat = cv2.divide(small, np.maximum(bg_est, 1), scale=255)

    # Invert Otsu binary mask (white = ink)
    blurred = cv2.GaussianBlur(flat, (3, 3), 0)
    _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Remove isolated 1px speckles without erasing connected lines
    binary = cv2.medianBlur(binary, 3)

    # Skip if too sparse or inverted full-black
    ink_frac = float(np.mean(binary > 0))
    if ink_frac < 0.002 or ink_frac > 0.50:
        return 0.0

    # Remove tiny margins (5%) to ignore scanner border artifacts
    sh, sw = binary.shape[:2]
    my, mx = max(2, int(sh * 0.05)), max(2, int(sw * 0.05))
    roi = binary[my : sh - my, mx : sw - mx]
    if roi.size == 0:
        return 0.0

    def _projection_score(angle: float) -> float:
        rh, rw = roi.shape[:2]
        mat = cv2.getRotationMatrix2D((rw / 2.0, rh / 2.0), angle, 1.0)
        rot = cv2.warpAffine(roi, mat, (rw, rh), flags=cv2.INTER_NEAREST, borderValue=0)
        row_sums = np.sum(rot, axis=1, dtype=np.float64)
        # Difference variance highlights crisp alternating text/gap baselines
        diffs = np.diff(row_sums)
        return float(np.var(row_sums) + 0.5 * np.var(diffs))

    # Coarse sweep across [-max_angle, +max_angle] in 1.0° steps
    coarse_angles = np.arange(-max_angle, max_angle + 0.01, 1.0)
    best_angle = 0.0
    best_score = -1.0
    zero_score = _projection_score(0.0)

    for ang in coarse_angles:
        sc = _projection_score(float(ang))
        if sc > best_score:
            best_score = sc
            best_angle = float(ang)

    # Fine refinement around best coarse angle in 0.2° steps
    fine_angles = np.arange(
        max(-max_angle, best_angle - 1.2),
        min(max_angle, best_angle + 1.2) + 0.01,
        0.2,
    )
    for ang in fine_angles:
        sc = _projection_score(float(ang))
        if sc > best_score:
            best_score = sc
            best_angle = float(ang)

    # Guard against micro-jitter on already-straight pages: require meaningful score gain
    if abs(best_angle) < 0.45:
        return 0.0
    if zero_score > 0 and (best_score / zero_score) < 1.04:
        return 0.0

    return round(best_angle, 2)


def normalize_background(gray: np.ndarray) -> np.ndarray:
    """Flatten yellowed, gray, or unevenly lit paper backgrounds while preserving ink & Arabic dots."""
    h, w = gray.shape[:2]
    # Use a large kernel so text strokes and diacritics are never absorbed into background model
    ksize = max(31, int(min(h, w) / 22))
    if ksize % 2 == 0:
        ksize += 1
    ksize = min(ksize, 101)

    # Dilate slightly then smooth to estimate paper illumination surface
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    dilated = cv2.dilate(gray, kernel)
    bg = cv2.GaussianBlur(dilated, (ksize, ksize), 0)

    # Division normalizes uneven illumination without erasing delicate dots or hamzas
    normalized = cv2.divide(gray, np.maximum(bg, 1), scale=255)
    return normalized


def gentle_denoise_arabic_safe(gray: np.ndarray, noise_level: float) -> np.ndarray:
    """Remove background speckle/grain gently while preserving Arabic dots and thin strokes."""
    # Edge-preserving bilateral filter or light NLM — NEVER aggressive median blur or erosion!
    if noise_level > 6.5:
        return cv2.fastNlMeansDenoising(gray, None, h=7, templateWindowSize=7, searchWindowSize=21)
    return cv2.bilateralFilter(gray, d=5, sigmaColor=22, sigmaSpace=22)


def enhance_contrast_gentle(gray: np.ndarray, bg_already_normalized: bool = False) -> np.ndarray:
    """Apply conservative contrast enhancement without amplifying blank-paper grain.

    Uses paper-median + standard-deviation white clipping and a safe black-point floor
    so sparse pages (e.g. chapter headers with <1% ink area) NEVER stretch paper noise
    into fake ink speckles, while keeping smooth grayscale anti-aliasing on Arabic dots.
    """
    if bg_already_normalized:
        # >75% of a book page is paper, so median (p50) reliably tracks paper brightness.
        paper_med = float(np.percentile(gray, 50))
        paper_pixels = gray[gray >= paper_med - 30.0]
        paper_std = float(np.std(paper_pixels)) if paper_pixels.size > 0 else 4.0

        # Push normal paper grain (up to ~3 sigma below paper median) cleanly to pure white 255
        white_point = max(140.0, paper_med - max(12.0, 3.0 * paper_std))
        # Safe ink floor: never let black_point rise into paper values on sparse pages
        p_ink = float(np.percentile(gray, 0.05))
        black_point = min(p_ink, 50.0, white_point - 120.0)
        black_point = max(0.0, black_point)

        span = max(80.0, white_point - black_point)
        stretched = np.clip((gray.astype(np.float32) - black_point) * (255.0 / span), 0, 255)
        return stretched.astype(np.uint8)

    clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    paper_med = float(np.percentile(enhanced, 50))
    white_point = max(140.0, paper_med - 10.0)
    black_point = max(0.0, min(float(np.percentile(enhanced, 0.05)), 50.0, white_point - 120.0))
    span = max(80.0, white_point - black_point)
    stretched = np.clip((enhanced.astype(np.float32) - black_point) * (255.0 / span), 0, 255)
    return stretched.astype(np.uint8)


def gentle_sharpen(gray: np.ndarray) -> np.ndarray:
    """Mild unsharp masking to clarify soft/blurry scan edges without halo artifacts."""
    blurred = cv2.GaussianBlur(gray, (0, 0), sigmaX=1.0)
    sharpened = cv2.addWeighted(gray, 1.25, blurred, -0.25, 0)
    return sharpened


def preprocess_page_image(
    pil_image: Image.Image,
    quality: str = "balanced",
    preprocess_mode: str = "auto",
    enable_deskew: bool = True,
) -> ProcessedImageResult:
    """Run Arabic-safe Stage 3 preprocessing on a rendered page image.

    Args:
        pil_image: Input RGB/L PIL image.
        quality: Preset key ('fast', 'balanced', 'high').
        preprocess_mode: 'auto' (adaptive based on image diagnostics), 'always', or 'off'.
        enable_deskew: Whether skew correction is permitted.
    """
    preset = config.QUALITY_PRESETS.get(quality, config.QUALITY_PRESETS["balanced"])
    bgr = pil_to_bgr(pil_image)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    steps: List[str] = ["grayscale"]

    diag = inspect_gray_image(gray)
    if diag.is_blank:
        return ProcessedImageResult(
            image=gray_to_pil(gray),
            diagnostics=diag,
            skew_angle=0.0,
            steps_applied=["grayscale", "blank_detected"],
        )

    if preprocess_mode == "off":
        return ProcessedImageResult(
            image=gray_to_pil(gray),
            diagnostics=diag,
            skew_angle=0.0,
            steps_applied=steps,
        )

    always = preprocess_mode == "always"

    # 1. Upscale tiny low-resolution images gently so Arabic dots & characters have enough pixels
    h, w = gray.shape[:2]
    if max(h, w) < 1200 and min(h, w) >= 80:
        scale_factor = min(2.0, 1600.0 / max(h, w))
        if scale_factor > 1.15:
            gray = cv2.resize(
                gray,
                (int(w * scale_factor), int(h * scale_factor)),
                interpolation=cv2.INTER_CUBIC,
            )
            steps.append(f"upscale_{scale_factor:.2f}x")

    # 2. Non-white / yellowed / shaded background normalization BEFORE deskew & contrast
    needs_bg_norm = diag.bg_brightness < 232.0 or diag.bg_unevenness > 18.0
    bg_normalized = False
    if preset.enable_bg_norm and (always or needs_bg_norm):
        gray = normalize_background(gray)
        steps.append("background_normalize")
        bg_normalized = True

    # 3. Gentle Arabic-safe denoising when noise is present (or blurred grain on aged paper)
    needs_denoise = diag.noise_level > 2.2 or (bg_normalized and diag.bg_unevenness > 18.0)
    if preset.enable_denoise and (always or needs_denoise):
        gray = gentle_denoise_arabic_safe(gray, diag.noise_level)
        steps.append("gentle_denoise")

    # 4. Deskew tilted scans on cleanly normalized background
    skew_angle = 0.0
    if enable_deskew and preset.enable_deskew:
        skew_angle = estimate_skew_angle(gray)
        if abs(skew_angle) >= 0.45:
            gray = _rotate_gray(gray, skew_angle)
            steps.append(f"deskew({skew_angle:+.2f}deg)")

    # 5. Gentle contrast enhancement (paper-white stretch if normalized, gentle CLAHE otherwise)
    needs_contrast = diag.contrast_span < 165.0 or diag.bg_brightness < 225.0 or bg_normalized
    if preset.enable_clahe and (always or needs_contrast):
        gray = enhance_contrast_gentle(gray, bg_already_normalized=bg_normalized)
        steps.append("gentle_contrast")

    # 6. Mild edge sharpening ONLY for soft/blurry scans (avoid over-sharpening crisp scans)
    if diag.sharpness_score < 160.0 and (always or quality in {"balanced", "high"}):
        gray = gentle_sharpen(gray)
        steps.append("mild_sharpen")

    return ProcessedImageResult(
        image=gray_to_pil(gray),
        diagnostics=diag,
        skew_angle=skew_angle,
        steps_applied=steps,
    )
