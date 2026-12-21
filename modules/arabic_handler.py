"""Arabic, English, and bilingual text normalization, RTL detection, and structure heuristics."""

from __future__ import annotations

import html
import re
import unicodedata
from typing import Optional, Tuple

from modules.models import BlockType

# Unicode ranges
_ARABIC_LETTER_RE = re.compile(
    r"[\u0621-\u063A\u0641-\u064A\u0671-\u06D3\u06FA-\u06FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)
_ARABIC_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u06D6-\u06ED]")
_ARABIC_PRESENTATION_RE = re.compile(r"[\uFB50-\uFDFF\uFE70-\uFEFF]")
_LATIN_LETTER_RE = re.compile(r"[A-Za-z\u00C0-\u024F]")
_DIGIT_RE = re.compile(r"[0-9\u0660-\u0669\u06F0-\u06F9]")
_READABLE_CHAR_RE = re.compile(
    r"[A-Za-z0-9\u00C0-\u024F\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF"
    r"\uFB50-\uFDFF\uFE70-\uFEFF\s"
    r".,;:!?؟،؛«»\"'()\[\]{}\-–—_/+*=<>@#%&~`^|\\°•●▪◦]"
)
_PRIVATE_USE_OR_REPLACEMENT_RE = re.compile(r"[\uE000-\uF8FF\uFFFD]")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]")
# Directional/invisible formatting marks that can break editing if stranded
_STRAY_FORMAT_CHARS_RE = re.compile(r"[\u200B\u200E\u200F\u202A-\u202E\u2066-\u2069\uFEFF]")

# Structural pattern heuristics (Arabic + English)
_CHAPTER_RE = re.compile(
    r"^(?:"
    r"(?:الفصل|الباب|القسم|الجزء|الوحدة|المبحث|المطلب|تمهيد|مقدمة|خاتمة)\b"
    r"|(?:chapter|part|section|unit|appendix|preface|introduction|conclusion)\b"
    r")",
    re.IGNORECASE,
)
_LIST_ITEM_RE = re.compile(
    r"^(?:"
    r"[•●▪◦‣⁃\-–—\*]\s+"
    r"|(?:\d+|[٠-٩]+|[أبجدهوزحطيكلمنسعفصقرشتثخذضظغ]|[a-zA-Z])[.)\-–]\s+"
    r"|(?:\(\d+\)|\([٠-٩]+\))\s+"
    r")"
)
_PAGE_NUMBER_RE = re.compile(
    r"^(?:[\-–—\[\(]?\s*(?:\d{1,5}|[٠-٩]{1,5})\s*[\-–—\]\)]?|"
    r"(?:صفحة|ص\.?|page|p\.?)\s*(?:\d{1,5}|[٠-٩]{1,5}))$",
    re.IGNORECASE,
)


def normalize_arabic_presentation_forms(text: str) -> str:
    """Convert Arabic Presentation Forms-A/B to standard logical Unicode Arabic.

    Preserves hamzas, dots, diacritics (tashkeel), punctuation, and Western/Arabic digits.
    Never reverses text direction.
    """
    if not text:
        return ""
    if not _ARABIC_PRESENTATION_RE.search(text):
        return text

    def _repl(match: re.Match[str]) -> str:
        ch = match.group(0)
        normalized = unicodedata.normalize("NFKC", ch)
        # Keep non-empty result; strip stray tatweel-only expansion if any
        return normalized

    return _ARABIC_PRESENTATION_RE.sub(_repl, text)


def clean_extracted_text(text: str, preserve_diacritics: bool = True) -> str:
    """Clean OCR or PDF-extracted text while preserving Arabic accuracy and structure.

    - Converts Arabic Presentation Forms to standard Unicode.
    - Removes null/control characters and soft hyphens without merging words.
    - Preserves hamzas, dots, diacritics (when preserve_diacritics=True), punctuation,
      and mixed Arabic/English/numeric runs.
    - Never reverses characters or words.
    """
    if not text:
        return ""

    # Normalize line endings
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")

    # Normalize Arabic presentation forms only (avoids unwanted NFKC side-effects elsewhere)
    cleaned = normalize_arabic_presentation_forms(cleaned)

    # Fix common PDF visual-order Lam-Alef ligature inversions (100% safe Arabic patterns)
    cleaned = cleaned.replace("األ", "الأ").replace("اإل", "الإ").replace("اآل", "الآ")
    # Standalone definite article "ال" never exists alone in Arabic; it is inverted "لا"
    cleaned = re.sub(r"(^|[\s،؛؟.,:()«»\"'\-])ال(?=[\s،؛؟.,:()«»\"'\-]|$)", r"\1لا", cleaned)
    # Re-attach orphaned floating Arabic diacritics separated by stray PDF whitespace
    cleaned = re.sub(r"[ \t]+([\u064B-\u0652]+)", r"\1", cleaned)

    # Remove control characters and replacement chars
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    cleaned = cleaned.replace("\uFFFD", "")

    # Remove soft hyphen (U+00AD); join hyphenated English word breaks only across newline
    cleaned = cleaned.replace("\u00AD", "")
    # Remove stray Unicode bidi override characters that confuse Word/editors
    cleaned = _STRAY_FORMAT_CHARS_RE.sub("", cleaned)

    if not preserve_diacritics:
        cleaned = _ARABIC_DIACRITICS_RE.sub("", cleaned)

    # Clean each line independently to preserve paragraph and line structure
    lines = []
    for raw_line in cleaned.split("\n"):
        # Replace tabs and multiple horizontal spaces with a single space
        line = re.sub(r"[ \t\u00A0]+", " ", raw_line).strip()
        # Fix misplaced space *before* Arabic/English closing punctuation without gluing words
        line = re.sub(r"\s+([،؛؟.,;:!?])", r"\1", line)
        # Ensure space after Arabic comma/semicolon when followed immediately by a letter
        line = re.sub(r"([،؛؟])([^\s\d\"'»)\]}.,;:!?])", r"\1 \2", line)
        lines.append(line)

    # Collapse 3+ consecutive blank lines into at most one blank line
    joined = "\n".join(lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()


def count_script_characters(text: str) -> Tuple[int, int, int]:
    """Return (arabic_letter_count, latin_letter_count, digit_count)."""
    if not text:
        return 0, 0, 0
    ar = len(_ARABIC_LETTER_RE.findall(text))
    en = len(_LATIN_LETTER_RE.findall(text))
    digits = len(_DIGIT_RE.findall(text))
    return ar, en, digits


def detect_text_language(text: str) -> str:
    """Detect primary script language: 'ar', 'en', 'mixed', or 'unknown'."""
    ar, en, _ = count_script_characters(text)
    total = ar + en
    if total == 0:
        return "unknown"
    ar_ratio = ar / total
    en_ratio = en / total
    if ar >= 3 and en >= 3 and ar_ratio >= 0.15 and en_ratio >= 0.15:
        return "mixed"
    if ar_ratio >= 0.5:
        return "ar"
    return "en"


def detect_tesseract_language(text: str) -> str:
    """Map detected text language to Tesseract language code ('ara', 'eng', 'ara+eng', 'unknown')."""
    lang = detect_text_language(text)
    if lang == "ar":
        return "ara"
    if lang == "en":
        return "eng"
    if lang == "mixed":
        return "ara+eng"
    return "unknown"


def is_rtl_text(text: str) -> bool:
    """Determine whether a text paragraph or page should use RTL direction.

    Uses standard logical character-dominance detection (Arabic letters vs Latin letters).
    """
    ar, en, _ = count_script_characters(text)
    total = ar + en
    if total == 0:
        return False
    # If Arabic forms at least 35% of alphabetic characters (e.g., Arabic sentence with English terms),
    # base paragraph direction should be RTL so punctuation and embedded English render naturally.
    return (ar / total) >= 0.35


def compute_readability_metrics(text: str) -> Tuple[int, int, float, bool]:
    """Assess whether extracted PDF text is genuine readable text or broken font encoding.

    Returns:
        (total_non_ws_chars, readable_chars, readability_ratio, has_broken_encoding)
    """
    if not text:
        return 0, 0, 1.0, False

    non_ws = re.sub(r"\s+", "", text)
    total = len(non_ws)
    if total == 0:
        return 0, 0, 1.0, False

    pua_or_repl = len(_PRIVATE_USE_OR_REPLACEMENT_RE.findall(non_ws))
    ctrl_chars = len(_CONTROL_CHARS_RE.findall(non_ws))
    pres_forms = len(_ARABIC_PRESENTATION_RE.findall(non_ws))
    latin_ext = len(re.findall(r"[\u0100-\u024F]", non_ws))
    readable = len(_READABLE_CHAR_RE.findall(non_ws))
    ratio = readable / total

    # Check if letters exist or if it is mostly weird symbols / PUA glyphs
    ar, en, digits = count_script_characters(non_ws)
    alnum_ratio = (ar + en + digits) / total

    has_broken = False
    if total >= 15:
        if pua_or_repl / total > 0.12:
            has_broken = True
        elif ctrl_chars / total > 0.03:
            # Clean digital PDFs do not embed >3% ASCII control bytes inside visible words
            has_broken = True
        elif pres_forms >= 5 and latin_ext >= 3 and (latin_ext / max(1, pres_forms + ar)) > 0.08:
            # Classic broken Arabic ToUnicode CMap pattern (presentation forms + Latin-Extended mojibake)
            has_broken = True
        elif ratio < 0.65:
            has_broken = True
        elif alnum_ratio < 0.25 and total >= 30:
            # Mostly unexplained non-alphanumeric glyphs (typical of broken CMap PDFs)
            has_broken = True

    return total, readable, round(ratio, 3), has_broken


def classify_block_type(
    text: str,
    font_size: Optional[float] = None,
    median_font_size: Optional[float] = None,
    is_bold: bool = False,
    y_center_ratio: Optional[float] = None,
) -> BlockType:
    """Classify a text block conservatively without fabricating structure."""
    stripped = text.strip()
    if not stripped:
        return BlockType.PARAGRAPH

    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    single_line = len(lines) == 1

    # Detect isolated page number near top or bottom margin
    if single_line and _PAGE_NUMBER_RE.match(stripped):
        if y_center_ratio is None or y_center_ratio <= 0.12 or y_center_ratio >= 0.88:
            return BlockType.PAGE_NUMBER

    # Detect chapter/section headers
    if len(stripped) <= 120 and len(lines) <= 2 and _CHAPTER_RE.match(stripped):
        if font_size is None or median_font_size is None or font_size >= median_font_size * 1.05 or is_bold:
            return BlockType.CHAPTER_BREAK

    # Detect list items
    if _LIST_ITEM_RE.match(stripped):
        return BlockType.LIST_ITEM

    # Detect headings based on font metrics (when available from digital PDF or OCR line height)
    if font_size and median_font_size and median_font_size > 0:
        ratio = font_size / median_font_size
        if len(stripped) <= 160 and len(lines) <= 3:
            if ratio >= 1.38:
                return BlockType.HEADING_1
            if ratio >= 1.18 or (is_bold and ratio >= 1.05 and len(stripped) <= 95 and not stripped.endswith((".", "۔"))):
                return BlockType.HEADING_2

    return BlockType.PARAGRAPH


def normalize_for_dedup(text: str) -> str:
    """Produce a comparison key for duplicate-text suppression on mixed pages."""
    norm = clean_extracted_text(text, preserve_diacritics=False).lower()
    norm = re.sub(r"[\s\W_]+", "", norm, flags=re.UNICODE)
    return norm


def render_bidi_html_paragraph(text: str, is_rtl: Optional[bool] = None, tag: str = "p") -> str:
    """Format a text block safely as HTML with proper RTL/LTR directionality (no character reversal)."""
    rtl = is_rtl_text(text) if is_rtl is None else is_rtl
    direction = "rtl" if rtl else "ltr"
    align = "right" if rtl else "left"
    escaped = html.escape(text).replace("\n", "<br>")
    return (
        f'<{tag} dir="{direction}" '
        f'style="text-align:{align}; unicode-bidi:plaintext; margin:0.35rem 0; line-height:1.8;">'
        f"{escaped}</{tag}>"
    )
