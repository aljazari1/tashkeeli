"""Programmatic PDF and image fixture builders and accuracy metrics for BookToText QA."""

from __future__ import annotations

import difflib
import os
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import fpdf
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

# Ensure project root is importable
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config

config.configure_tesseract_environment()

# Locate available system fonts for realistic Arabic & English rendering
ARABIC_FONT_CANDIDATES = [
    "/usr/share/fonts/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/noto/NotoNaskhArabic-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]
ARABIC_BOLD_CANDIDATES = [
    "/usr/share/fonts/noto/NotoSansArabic-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]
BILINGUAL_FONT_CANDIDATES = [
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
]
ENGLISH_FONT_CANDIDATES = [
    "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]


def _pick_font(candidates: List[str]) -> str:
    for p in candidates:
        if os.path.isfile(p):
            return p
    raise RuntimeError(f"None of the expected fonts were found: {candidates}")


ARABIC_FONT = _pick_font(ARABIC_FONT_CANDIDATES)
ARABIC_BOLD_FONT = _pick_font(ARABIC_BOLD_CANDIDATES)
BILINGUAL_FONT = _pick_font(BILINGUAL_FONT_CANDIDATES)
ENGLISH_FONT = _pick_font(ENGLISH_FONT_CANDIDATES)


def compute_text_accuracy(reference: str, extracted: str) -> dict:
    """Calculate honest normalized character similarity and word recall against reference text."""
    def _norm(s: str) -> str:
        s = re.sub(r"[\u064B-\u065F\u0670]", "", s)  # ignore optional diacritics for comparison
        s = re.sub(r"\s+", " ", s).strip()
        return s

    ref_n = _norm(reference)
    ext_n = _norm(extracted)
    char_similarity = round(difflib.SequenceMatcher(None, ref_n, ext_n).ratio() * 100.0, 2)

    ref_words = [w for w in re.split(r"[\s،؛؟.,:()\-–—]+", ref_n) if len(w) >= 2]
    ext_words_set = set(w for w in re.split(r"[\s،؛؟.,:()\-–—]+", ext_n) if len(w) >= 2)
    if ref_words:
        matched = sum(1 for w in ref_words if w in ext_words_set)
        word_recall = round((matched / len(ref_words)) * 100.0, 2)
    else:
        word_recall = 100.0 if not ext_words_set else 0.0

    return {
        "char_similarity_pct": char_similarity,
        "word_recall_pct": word_recall,
        "ref_chars": len(ref_n),
        "ext_chars": len(ext_n),
    }


def render_arabic_page_image(
    heading: str,
    lines: List[str],
    size: Tuple[int, int] = (1654, 2339),
    bg_color: Tuple[int, int, int] = (255, 255, 255),
    use_bilingual_font: bool = False,
) -> Image.Image:
    """Render an authentic shaped Arabic (or bilingual) book page as a high-res PIL Image."""
    img = Image.new("RGB", size, bg_color)
    draw = ImageDraw.Draw(img)
    body_font_path = BILINGUAL_FONT if use_bilingual_font else ARABIC_FONT
    head_font_path = BILINGUAL_FONT if use_bilingual_font else ARABIC_BOLD_FONT

    font_h = ImageFont.truetype(head_font_path, 52)
    font_b = ImageFont.truetype(body_font_path, 38)

    right_x = size[0] - 130
    y = 140
    if heading:
        draw.text((right_x, y), heading, fill=(15, 15, 15), font=font_h, anchor="ra", direction="rtl")
        y += 120

    for ln in lines:
        if not ln.strip():
            y += 45
            continue
        draw.text((right_x, y), ln, fill=(20, 20, 20), font=font_b, anchor="ra", direction="rtl")
        y += 72

    return img


def render_english_page_image(
    heading: str,
    lines: List[str],
    size: Tuple[int, int] = (1654, 2339),
    bg_color: Tuple[int, int, int] = (255, 255, 255),
) -> Image.Image:
    """Render a crisp English book page as a high-res PIL Image."""
    img = Image.new("RGB", size, bg_color)
    draw = ImageDraw.Draw(img)
    font_h = ImageFont.truetype(ENGLISH_FONT, 54)
    font_b = ImageFont.truetype(ENGLISH_FONT, 38)

    x = 130
    y = 140
    if heading:
        draw.text((x, y), heading, fill=(15, 15, 15), font=font_h)
        y += 120

    for ln in lines:
        if not ln.strip():
            y += 45
            continue
        draw.text((x, y), ln, fill=(20, 20, 20), font=font_b)
        y += 72

    return img


def degrade_scan_image(
    img: Image.Image,
    skew_deg: float = 0.0,
    add_noise: bool = False,
    yellow_uneven_bg: bool = False,
    blur_radius: float = 0.0,
) -> Image.Image:
    """Apply realistic book-scan artifacts (yellowing, uneven lighting, noise, blur, skew)."""
    arr = np.array(img.convert("RGB"), dtype=np.float32)
    h, w = arr.shape[:2]

    if yellow_uneven_bg:
        # Warm yellowed paper tint + left-to-right gutter shadow gradient
        grad_x = np.linspace(0.76, 1.0, w, dtype=np.float32)[None, :, None]
        tint = np.array([0.94, 0.90, 0.78], dtype=np.float32)[None, None, :]
        arr = arr * tint * grad_x

    if add_noise:
        rng = np.random.default_rng(42)
        noise = rng.normal(0.0, 9.0, size=arr.shape).astype(np.float32)
        arr = np.clip(arr + noise, 0, 255)

    out = Image.fromarray(arr.astype(np.uint8), mode="RGB")

    if blur_radius > 0:
        out = out.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    if abs(skew_deg) > 0.01:
        bgr = cv2.cvtColor(np.array(out), cv2.COLOR_RGB2BGR)
        center = (w / 2.0, h / 2.0)
        mat = cv2.getRotationMatrix2D(center, skew_deg, 1.0)
        bg_med = tuple(int(v) for v in np.percentile(bgr.reshape(-1, 3), 90, axis=0))
        rotated = cv2.warpAffine(
            bgr,
            mat,
            (w, h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=bg_med,
        )
        out = Image.fromarray(cv2.cvtColor(rotated, cv2.COLOR_BGR2RGB), mode="RGB")

    return out


def images_to_scanned_pdf(images: List[Image.Image], dest: Path) -> Path:
    """Wrap one or more PIL images into an image-only (non-selectable) scanned PDF."""
    doc = pymupdf.open()
    for img in images:
        page = doc.new_page(width=595, height=842)
        tmp_png = dest.parent / f"_tmp_scan_{id(img)}.png"
        img.save(str(tmp_png), format="PNG")
        page.insert_image(page.rect, filename=str(tmp_png))
        tmp_png.unlink(missing_ok=True)
    doc.save(str(dest))
    doc.close()
    return dest


def create_digital_english_pdf(dest: Path) -> Tuple[Path, str]:
    """Create a multi-section digital English PDF with headings, list, table, and page numbers."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)

    page.insert_text((60, 75), "Chapter 1: Digital Preservation", fontsize=20, fontname="helv")
    page.insert_text((60, 120), "Overview of Local OCR", fontsize=15, fontname="helv")
    para1 = (
        "BookToText transforms scanned books into clean, editable documents completely offline. "
        "It preserves headings, paragraphs, lists, and tables while protecting user privacy."
    )
    page.insert_textbox(pymupdf.Rect(60, 140, 535, 220), para1, fontsize=11, fontname="helv")
    page.insert_text((60, 235), "- Zero cloud uploads or paid APIs", fontsize=11, fontname="helv")
    page.insert_text((60, 255), "- Supports Arabic and English text", fontsize=11, fontname="helv")

    # Draw a real 3x3 bordered table so PyMuPDF find_tables() detects it cleanly
    x0, y0 = 60, 300
    col_w = [140, 160, 150]
    row_h = 28
    table_data = [
        ["Format", "Extension", "Editable"],
        ["Word", ".docx", "Yes"],
        ["Plain Text", ".txt", "Yes"],
    ]
    shape = page.new_shape()
    for r in range(len(table_data) + 1):
        y = y0 + r * row_h
        shape.draw_line((x0, y), (x0 + sum(col_w), y))
    cur_x = x0
    for c in range(len(col_w) + 1):
        shape.draw_line((cur_x, y0), (cur_x, y0 + len(table_data) * row_h))
        if c < len(col_w):
            cur_x += col_w[c]
    shape.finish(color=(0, 0, 0), width=0.8)
    shape.commit()

    for r_idx, row in enumerate(table_data):
        cx = x0 + 6
        for c_idx, val in enumerate(row):
            page.insert_text((cx, y0 + r_idx * row_h + 19), val, fontsize=10, fontname="helv")
            cx += col_w[c_idx]

    page.insert_text((285, 810), "1", fontsize=10, fontname="helv")
    doc.save(str(dest))
    doc.close()
    reference = (
        "Chapter 1: Digital Preservation\nOverview of Local OCR\n"
        f"{para1}\n- Zero cloud uploads or paid APIs\n- Supports Arabic and English text"
    )
    return dest, reference


def create_digital_arabic_pdf(dest: Path) -> Tuple[Path, str]:
    """Create a genuine clean digital Arabic + mixed-English PDF using fpdf2 + DejaVuSans."""
    pdf = fpdf.FPDF()
    pdf.add_page()
    pdf.add_font("DV", "", BILINGUAL_FONT)
    pdf.set_text_shaping(True)

    title = "الفصل الأول: التحول الرقمي للكتب العربية"
    p1 = "يهدف تطبيق BookToText إلى تحويل الكتب إلى مستندات قابلة للنسخ والبحث، في عام 2026."
    p2 = "يحافظ البرنامج على الهمزات والنقاط وعلامات الترقيم مثل الفاصلة، وعلامة الاستفهام؟"

    pdf.set_font("DV", size=18)
    pdf.multi_cell(0, 12, title, align="R")
    pdf.ln(4)
    pdf.set_font("DV", size=13)
    pdf.multi_cell(0, 10, p1, align="R")
    pdf.ln(3)
    pdf.multi_cell(0, 10, p2, align="R")
    pdf.output(str(dest))
    return dest, f"{title}\n{p1}\n{p2}"


def create_mixed_pdf(dest: Path) -> Path:
    """Create a 2-page mixed PDF: page 1 pure digital, page 2 digital text + separate scanned image region."""
    doc = pymupdf.open()

    # Page 1: clean digital text
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((60, 80), "Page One Digital Summary", fontsize=18, fontname="helv")
    p1.insert_textbox(
        pymupdf.Rect(60, 110, 535, 220),
        "This first page contains crisp digital text that should be extracted directly without running OCR.",
        fontsize=12,
        fontname="helv",
    )

    # Page 2: digital top half + separate uncovered scanned image in bottom half
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((60, 75), "Digital Header on Mixed Page", fontsize=16, fontname="helv")
    p2.insert_textbox(
        pymupdf.Rect(60, 105, 535, 210),
        "This upper paragraph is real digital text. It must never be duplicated when processing the scanned box below.",
        fontsize=12,
        fontname="helv",
    )

    # Create a separate scanned image region placed cleanly below the digital text
    crop_img = render_english_page_image(
        heading="Scanned Figure Text",
        lines=[
            "This embedded image contains scanned text inside a mixed page.",
            "Hybrid extraction should recognize this block using OCR.",
        ],
        size=(1300, 620),
    )
    tmp_img = dest.parent / "_mixed_crop.png"
    crop_img.save(str(tmp_img), format="PNG")
    p2.insert_image(pymupdf.Rect(60, 320, 535, 560), filename=str(tmp_img))
    tmp_img.unlink(missing_ok=True)

    doc.save(str(dest))
    doc.close()
    return dest


def create_password_protected_pdf(dest: Path, password: str = "book2026") -> Path:
    """Create an encrypted PDF protected with a user password."""
    plain = dest.parent / "_plain_secret.pdf"
    create_digital_english_pdf(plain)
    doc = pymupdf.open(str(plain))
    doc.save(
        str(dest),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw=password,
        owner_pw=f"{password}_owner",
    )
    doc.close()
    plain.unlink(missing_ok=True)
    return dest


@pytest.fixture
def sample_pdfs(tmp_path: Path) -> dict:
    """Generate a full suite of realistic PDF fixtures inside tmp_path."""
    dig_en_path, dig_en_ref = create_digital_english_pdf(tmp_path / "digital_english.pdf")
    dig_ar_path, dig_ar_ref = create_digital_arabic_pdf(tmp_path / "digital_arabic.pdf")
    mixed_path = create_mixed_pdf(tmp_path / "mixed_book.pdf")
    encrypted_path = create_password_protected_pdf(tmp_path / "protected_book.pdf", password="book2026")

    corrupted_path = tmp_path / "corrupted.pdf"
    corrupted_path.write_bytes(b"NOT_A_REAL_PDF_FILE_CORRUPTED_BYTES_12345")

    return {
        "tmp_path": tmp_path,
        "digital_english": dig_en_path,
        "digital_english_ref": dig_en_ref,
        "digital_arabic": dig_ar_path,
        "digital_arabic_ref": dig_ar_ref,
        "mixed": mixed_path,
        "encrypted": encrypted_path,
        "encrypted_password": "book2026",
        "corrupted": corrupted_path,
    }
