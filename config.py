"""Central configuration and environment discovery for BookToText."""

from __future__ import annotations

import os
import platform
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

APP_NAME = "التشكيل"
APP_NAME_EN = "Al-Tashkeel"
APP_VERSION = "1.0.0"
APP_TAGLINE = "Turn Every Book Into Editable & Vocalized Text."
APP_TAGLINE_AR = "حوّل كل كتاب إلى نص رقمي مشكول وقابل للنسخ والتعديل والبحث."

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
TEMP_ROOT_DIR = BASE_DIR / ".work_tmp"
LOCAL_TESSDATA_DIR = BASE_DIR / "tessdata"
TASHKEEL_MODELS_DIR = BASE_DIR / "models" / "tashkeel"
UI_STYLES_PATH = BASE_DIR / "ui" / "styles.css"

# Ensure core directories exist
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
TEMP_ROOT_DIR.mkdir(parents=True, exist_ok=True)
TASHKEEL_MODELS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class QualityPreset:
    """Processing parameters for a given quality profile."""

    key: str
    label_ar: str
    label_en: str
    description_ar: str
    description_en: str
    dpi: int
    enable_clahe: bool
    enable_denoise: bool
    enable_deskew: bool
    enable_bg_norm: bool
    batch_size: int
    tesseract_oem: int = 3
    tesseract_psm: int = 3


QUALITY_PRESETS: Dict[str, QualityPreset] = {
    "fast": QualityPreset(
        key="fast",
        label_ar="سريعة (مناسبة للكتب الواضحة والكبيرة)",
        label_en="Fast (best for clean or large books)",
        description_ar="دقة 200 DPI مع تحسين خفيف ومعالجة سريعة للكتب الكبيرة.",
        description_en="200 DPI rendering with lightweight preprocessing for faster turnaround.",
        dpi=200,
        enable_clahe=False,
        enable_denoise=False,
        enable_deskew=True,
        enable_bg_norm=False,
        batch_size=8,
    ),
    "balanced": QualityPreset(
        key="balanced",
        label_ar="متوازنة (موصى بها)",
        label_en="Balanced (Recommended)",
        description_ar="دقة 300 DPI مع تحسين تلقائي ذكي للتباين والميلان والضوضاء.",
        description_en="300 DPI rendering with smart automatic contrast, deskew, and denoise.",
        dpi=300,
        enable_clahe=True,
        enable_denoise=True,
        enable_deskew=True,
        enable_bg_norm=True,
        batch_size=6,
    ),
    "high": QualityPreset(
        key="high",
        label_ar="عالية الدقة (للصور الضعيفة أو القديمة)",
        label_en="High Precision (for low-quality or aged scans)",
        description_ar="دقة 400 DPI مع تحسين متكامل للخلفيات الملونة والكتب المصورة القديمة.",
        description_en="400 DPI rendering with full background normalization and careful enhancement.",
        dpi=400,
        enable_clahe=True,
        enable_denoise=True,
        enable_deskew=True,
        enable_bg_norm=True,
        batch_size=4,
    ),
}

LANGUAGE_OPTIONS: Dict[str, Dict[str, str]] = {
    "ara": {"ar": "العربية", "en": "Arabic (العربية)"},
    "eng": {"ar": "English (الإنجليزية)", "en": "English"},
    "ara+eng": {"ar": "العربية والإنجليزية معاً", "en": "Arabic + English"},
    "auto": {"ar": "اكتشاف تلقائي", "en": "Auto-detect"},
}

# Smart PDF analysis thresholds
MIN_DIGITAL_CHARS_PER_PAGE = 25
MIN_READABLE_RATIO = 0.65
IMAGE_COVERAGE_SCANNED_THRESHOLD = 0.55
IMAGE_COVERAGE_MIXED_THRESHOLD = 0.12
BLANK_IMAGE_STD_THRESHOLD = 4.5
BLANK_INK_RATIO_THRESHOLD = 0.0015

# OCR quality & review thresholds
LOW_CONFIDENCE_REVIEW_THRESHOLD = 65.0
MIN_OCR_CHARS_WARNING = 10

# Resource & safety guards
MIN_FREE_DISK_MB = 150
MAX_TEMP_DIR_MB = 2048
MAX_UPLOAD_MB = 500
DEFAULT_MAX_WORKERS = max(1, min(4, (os.cpu_count() or 2) // 2 or 1))

# Arabic fonts preferred for Word export (widely available on Windows/Linux/macOS)
PREFERRED_ARABIC_FONT = "Traditional Arabic"
FALLBACK_ARABIC_FONT = "Arial"
PREFERRED_LATIN_FONT = "Calibri"


def find_tesseract_executable() -> Optional[str]:
    """Locate the Tesseract OCR binary across Linux, Windows, and macOS."""
    env_cmd = os.environ.get("TESSERACT_CMD")
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd

    found = shutil.which("tesseract")
    if found:
        return found

    system = platform.system().lower()
    candidates = []
    if system == "windows":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            Path(program_files) / "Tesseract-OCR" / "tesseract.exe",
            Path(program_files_x86) / "Tesseract-OCR" / "tesseract.exe",
            Path(local_app_data) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
            Path(r"C:\Tesseract-OCR\tesseract.exe"),
        ]
    elif system == "darwin":
        candidates = [
            Path("/opt/homebrew/bin/tesseract"),
            Path("/usr/local/bin/tesseract"),
        ]
    else:
        candidates = [
            Path("/usr/bin/tesseract"),
            Path("/usr/local/bin/tesseract"),
        ]

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def find_tessdata_dir() -> Optional[Path]:
    """Locate the best tessdata directory containing trained language models."""
    candidates = []

    env_prefix = os.environ.get("TESSDATA_PREFIX")
    if env_prefix:
        p = Path(env_prefix)
        if (p / "tessdata").is_dir():
            candidates.append(p / "tessdata")
        if p.is_dir():
            candidates.append(p)

    # Prefer project-local tessdata if it contains traineddata files (e.g. bundled ara+eng)
    if LOCAL_TESSDATA_DIR.is_dir() and any(LOCAL_TESSDATA_DIR.glob("*.traineddata")):
        candidates.insert(0, LOCAL_TESSDATA_DIR)

    system = platform.system().lower()
    if system == "windows":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            [
                Path(program_files) / "Tesseract-OCR" / "tessdata",
                Path(program_files_x86) / "Tesseract-OCR" / "tessdata",
                Path(local_app_data) / "Programs" / "Tesseract-OCR" / "tessdata",
            ]
        )
    elif system == "darwin":
        candidates.extend(
            [
                Path("/opt/homebrew/share/tessdata"),
                Path("/usr/local/share/tessdata"),
            ]
        )
    else:
        candidates.extend(
            [
                Path("/usr/share/tessdata"),
                Path("/usr/share/tesseract-ocr/5/tessdata"),
                Path("/usr/share/tesseract-ocr/4.00/tessdata"),
                Path("/usr/local/share/tessdata"),
            ]
        )

    best_dir: Optional[Path] = None
    best_score = -1
    for directory in candidates:
        if not directory.is_dir():
            continue
        models = {f.stem for f in directory.glob("*.traineddata")}
        if not models:
            continue
        # Score prioritizes directories that have both ara and eng
        score = len(models)
        if "ara" in models:
            score += 100
        if "eng" in models:
            score += 50
        if directory == LOCAL_TESSDATA_DIR:
            score += 10
        if score > best_score:
            best_score = score
            best_dir = directory

    return best_dir


def configure_tesseract_environment() -> Dict[str, Optional[str]]:
    """Apply discovered Tesseract binary and TESSDATA_PREFIX to current process."""
    tesseract_cmd = find_tesseract_executable()
    tessdata_dir = find_tessdata_dir()

    if tessdata_dir is not None:
        os.environ["TESSDATA_PREFIX"] = str(tessdata_dir)

    return {
        "tesseract_cmd": tesseract_cmd,
        "tessdata_dir": str(tessdata_dir) if tessdata_dir else None,
    }
