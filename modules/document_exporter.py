"""Word (DOCX) and UTF-8 Plain Text (TXT) exporters with native Arabic RTL support."""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path
from typing import List, Optional, Tuple

import fpdf
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

import config
from modules.arabic_handler import clean_extracted_text, is_rtl_text
from modules.models import BlockType, PageResult, PageStatus, TextBlock

# Split text into alternating Arabic/RTL and non-Arabic runs for clean OOXML bidirectional Word layout
_ARABIC_RUN_SPLIT_RE = re.compile(
    r"([\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+)"
)


def _set_paragraph_bidi(paragraph, is_rtl: bool) -> None:
    """Apply genuine OOXML <w:bidi/> and alignment to a Word paragraph."""
    p_pr = paragraph._p.get_or_add_pPr()
    for existing in p_pr.findall(qn("w:bidi")):
        p_pr.remove(existing)
    if is_rtl:
        bidi = OxmlElement("w:bidi")
        bidi.set(qn("w:val"), "1")
        p_pr.append(bidi)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    else:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT


def _style_run_fonts(
    run,
    is_rtl_run: bool,
    font_size_pt: Optional[float] = None,
    bold: Optional[bool] = None,
    color_rgb: Optional[Tuple[int, int, int]] = None,
    arabic_font: str = config.FALLBACK_ARABIC_FONT,
    latin_font: str = config.PREFERRED_LATIN_FONT,
) -> None:
    """Configure OOXML complex-script fonts, RTL flag, and language metadata on a Word run."""
    if font_size_pt is not None:
        run.font.size = Pt(font_size_pt)
    if bold is not None:
        run.bold = bold
    if color_rgb is not None:
        run.font.color.rgb = RGBColor(*color_rgb)

    run.font.name = arabic_font if is_rtl_run else latin_font
    r_pr = run._r.get_or_add_rPr()

    # Set w:rFonts for ascii, hAnsi, and cs (complex script / Arabic)
    for existing in r_pr.findall(qn("w:rFonts")):
        r_pr.remove(existing)
    r_fonts = OxmlElement("w:rFonts")
    r_fonts.set(qn("w:ascii"), latin_font)
    r_fonts.set(qn("w:hAnsi"), latin_font)
    r_fonts.set(qn("w:cs"), arabic_font)
    r_pr.append(r_fonts)

    # Set w:rtl on Arabic runs only (lets embedded English words flow LTR naturally inside RTL paragraphs)
    for existing in r_pr.findall(qn("w:rtl")):
        r_pr.remove(existing)
    if is_rtl_run:
        rtl_el = OxmlElement("w:rtl")
        rtl_el.set(qn("w:val"), "1")
        r_pr.append(rtl_el)

    # Set spellcheck/shaping language hints
    for existing in r_pr.findall(qn("w:lang")):
        r_pr.remove(existing)
    lang_el = OxmlElement("w:lang")
    lang_el.set(qn("w:val"), "en-US")
    lang_el.set(qn("w:bidi"), "ar-SA")
    r_pr.append(lang_el)

    # Set complex-script font size (szCs) so Arabic text matches Latin text size in Word
    if font_size_pt is not None:
        half_pts = str(int(round(font_size_pt * 2)))
        for existing in r_pr.findall(qn("w:szCs")):
            r_pr.remove(existing)
        sz_cs = OxmlElement("w:szCs")
        sz_cs.set(qn("w:val"), half_pts)
        r_pr.append(sz_cs)


def _add_bidi_text_to_paragraph(
    paragraph,
    text: str,
    paragraph_is_rtl: bool,
    font_size_pt: float = 12.0,
    bold: bool = False,
    color_rgb: Optional[Tuple[int, int, int]] = None,
) -> None:
    """Populate a paragraph with properly segmented bidirectional runs."""
    _set_paragraph_bidi(paragraph, paragraph_is_rtl)

    lines = text.split("\n")
    for line_idx, line in enumerate(lines):
        if line_idx > 0:
            paragraph.add_run().add_break()
        segments = _ARABIC_RUN_SPLIT_RE.split(line)
        for seg in segments:
            if not seg:
                continue
            seg_is_ar = bool(_ARABIC_RUN_SPLIT_RE.fullmatch(seg))
            run = paragraph.add_run(seg)
            _style_run_fonts(
                run,
                is_rtl_run=seg_is_ar,
                font_size_pt=font_size_pt,
                bold=bold,
                color_rgb=color_rgb,
            )


def _set_table_rtl(table, is_rtl: bool) -> None:
    """Set <w:bidiVisual/> on a Word table so Arabic columns render right-to-left."""
    if not is_rtl:
        return
    tbl_pr = table._tbl.tblPr
    for existing in tbl_pr.findall(qn("w:bidiVisual")):
        tbl_pr.remove(existing)
    bidi_vis = OxmlElement("w:bidiVisual")
    tbl_pr.append(bidi_vis)


def _add_block_to_docx(doc: Document, block: TextBlock) -> None:
    """Render a structured TextBlock into the Word document."""
    text = block.text.strip()
    if not text and block.block_type != BlockType.TABLE:
        return

    rtl = block.is_rtl

    if block.block_type == BlockType.TABLE and block.rows:
        num_rows = len(block.rows)
        num_cols = max((len(r) for r in block.rows), default=0)
        if num_rows > 0 and num_cols > 0:
            table = doc.add_table(rows=num_rows, cols=num_cols)
            table.style = "Table Grid"
            _set_table_rtl(table, rtl)
            for r_idx, row_vals in enumerate(block.rows):
                for c_idx in range(num_cols):
                    cell_text = row_vals[c_idx] if c_idx < len(row_vals) else ""
                    cell = table.cell(r_idx, c_idx)
                    p = cell.paragraphs[0]
                    p.text = ""
                    cell_rtl = is_rtl_text(cell_text) if cell_text else rtl
                    _add_bidi_text_to_paragraph(
                        p,
                        cell_text,
                        paragraph_is_rtl=cell_rtl,
                        font_size_pt=10.5,
                        bold=(r_idx == 0),
                    )
            spacer = doc.add_paragraph()
            spacer.paragraph_format.space_after = Pt(4)
            return

    if block.block_type in {BlockType.CHAPTER_BREAK, BlockType.HEADING_1}:
        p = doc.add_heading(level=1)
        p.text = ""
        p.paragraph_format.space_before = Pt(14)
        p.paragraph_format.space_after = Pt(6)
        _add_bidi_text_to_paragraph(
            p,
            text,
            paragraph_is_rtl=rtl,
            font_size_pt=16.0,
            bold=True,
            color_rgb=(22, 48, 86),
        )
        return

    if block.block_type == BlockType.HEADING_2:
        p = doc.add_heading(level=2)
        p.text = ""
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(4)
        _add_bidi_text_to_paragraph(
            p,
            text,
            paragraph_is_rtl=rtl,
            font_size_pt=13.5,
            bold=True,
            color_rgb=(35, 70, 115),
        )
        return

    if block.block_type == BlockType.LIST_ITEM:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(3)
        if rtl:
            p.paragraph_format.right_indent = Inches(0.25)
        else:
            p.paragraph_format.left_indent = Inches(0.25)
        _add_bidi_text_to_paragraph(p, text, paragraph_is_rtl=rtl, font_size_pt=11.5)
        return

    if block.block_type == BlockType.PAGE_NUMBER:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(4)
        _add_bidi_text_to_paragraph(
            p,
            text,
            paragraph_is_rtl=rtl,
            font_size_pt=9.5,
            color_rgb=(120, 128, 140),
        )
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        return

    # Standard paragraph
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(2)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.25
    _add_bidi_text_to_paragraph(p, text, paragraph_is_rtl=rtl, font_size_pt=12.0)


def export_to_docx(
    pages: List[PageResult],
    output_path: Path | str,
    book_title: str = "تشكيلي",
    include_page_breaks: bool = True,
    include_page_headers: bool = True,
) -> Path:
    """Create an editable Word (.docx) document with native RTL/LTR support and structure."""
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()
    doc.core_properties.title = book_title
    doc.core_properties.author = config.APP_NAME
    doc.core_properties.comments = "Generated offline by تشكيلي (Tashkeeli)."

    # Set clean page margins
    for section in doc.sections:
        section.top_margin = Inches(0.85)
        section.bottom_margin = Inches(0.85)
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)

    ordered_pages = sorted(pages, key=lambda p: p.page_number)

    for idx, page in enumerate(ordered_pages):
        if idx > 0 and include_page_breaks:
            doc.add_page_break()

        if include_page_headers:
            header_p = doc.add_paragraph()
            header_p.paragraph_format.space_before = Pt(0)
            header_p.paragraph_format.space_after = Pt(6)
            marker = f"— صفحة {page.page_number} | Page {page.page_number} —"
            _add_bidi_text_to_paragraph(
                header_p,
                marker,
                paragraph_is_rtl=page.is_rtl,
                font_size_pt=9.0,
                color_rgb=(110, 120, 135),
            )
            header_p.alignment = WD_ALIGN_PARAGRAPH.CENTER

        if page.status == PageStatus.FAILED:
            err_p = doc.add_paragraph()
            msg = (
                f"[تنبيه: فشلت معالجة الصفحة {page.page_number} — "
                f"{page.error_message or 'خطأ غير معروف'}]"
            )
            _add_bidi_text_to_paragraph(
                err_p,
                msg,
                paragraph_is_rtl=True,
                font_size_pt=10.5,
                bold=True,
                color_rgb=(175, 35, 35),
            )
            continue

        if page.status == PageStatus.BLANK or (not page.blocks and not page.text.strip()):
            blank_p = doc.add_paragraph()
            _add_bidi_text_to_paragraph(
                blank_p,
                f"[صفحة فارغة — الصفحة {page.page_number}]",
                paragraph_is_rtl=True,
                font_size_pt=9.5,
                color_rgb=(135, 140, 150),
            )
            blank_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            continue

        if page.blocks:
            for block in page.blocks:
                _add_block_to_docx(doc, block)
        else:
            # Fallback when only plain page text is present
            for para_text in page.text.split("\n\n"):
                cleaned = clean_extracted_text(para_text)
                if not cleaned:
                    continue
                p = doc.add_paragraph()
                p.paragraph_format.space_after = Pt(6)
                _add_bidi_text_to_paragraph(
                    p,
                    cleaned,
                    paragraph_is_rtl=is_rtl_text(cleaned),
                    font_size_pt=12.0,
                )

    doc.save(str(dest))
    return dest


def export_to_txt(
    pages: List[PageResult],
    output_path: Path | str,
    book_title: str = "تشكيلي",
    include_page_headers: bool = True,
) -> Path:
    """Create a clean UTF-8 plain text (.txt) file preserving page order and structure."""
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    ordered_pages = sorted(pages, key=lambda p: p.page_number)
    chunks: List[str] = []

    for page in ordered_pages:
        section_lines: List[str] = []
        if include_page_headers:
            section_lines.append(f"==================== صفحة {page.page_number} | Page {page.page_number} ====================")

        if page.status == PageStatus.FAILED:
            section_lines.append(
                f"[تنبيه: فشلت معالجة الصفحة {page.page_number} — {page.error_message or 'خطأ غير معروف'}]"
            )
        elif page.status == PageStatus.BLANK or (not page.blocks and not page.text.strip()):
            section_lines.append(f"[صفحة فارغة — الصفحة {page.page_number}]")
        elif page.blocks:
            for blk in page.blocks:
                if blk.block_type == BlockType.TABLE and blk.rows:
                    table_str = "\n".join(" | ".join(row) for row in blk.rows if any(row))
                    if table_str:
                        section_lines.append(table_str)
                elif blk.text.strip():
                    section_lines.append(clean_extracted_text(blk.text))
        else:
            section_lines.append(clean_extracted_text(page.text))

        chunks.append("\n\n".join(line for line in section_lines if line).strip())

    content = "\n\n\n".join(chunks).strip() + "\n"
    dest.write_text(content, encoding="utf-8", newline="\n")
    return dest


def _find_unicode_arabic_ttf() -> Optional[str]:
    """Locate a cross-platform Unicode TrueType font supporting Arabic, harakat, and Latin."""
    system = platform.system().lower()
    candidates: List[str] = []
    if system == "windows":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        fonts_dir = Path(windir) / "Fonts"
        candidates.extend(
            [
                str(fonts_dir / "arial.ttf"),
                str(fonts_dir / "tahoma.ttf"),
                str(fonts_dir / "trado.ttf"),
                str(fonts_dir / "DejaVuSans.ttf"),
            ]
        )
    elif system == "darwin":
        candidates.extend(
            [
                "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
                "/Library/Fonts/Arial Unicode.ttf",
                "/System/Library/Fonts/Supplemental/Tahoma.ttf",
                "/opt/homebrew/share/fonts/DejaVuSans.ttf",
            ]
        )
    else:
        candidates.extend(
            [
                "/usr/share/fonts/truetype/hosny-amiri/Amiri-Regular.ttf",
                "/usr/share/fonts/opentype/hosny-amiri/Amiri-Regular.ttf",
                "/usr/share/fonts/TTF/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
                "/usr/share/fonts/noto/NotoNaskhArabic-Regular.ttf",
                "/usr/share/fonts/noto/NotoSansArabic-Regular.ttf",
                "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
            ]
        )

    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def export_diacritized_pdf(
    pages: List[PageResult],
    output_path: Path | str,
    book_title: str = "تشكيلي — مُشَكَّل",
    include_page_headers: bool = True,
) -> Path:
    """Export diacritized Arabic/bilingual pages to a clean, shaped, selectable PDF via fpdf2 + uharfbuzz."""
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    font_path = _find_unicode_arabic_ttf()
    if not font_path:
        raise RuntimeError(
            "لم يُعثر على خط عربي مناسب (مثل Amiri أو DejaVuSans أو Arial) لإنشاء ملف PDF المُشَكَّل."
        )

    pdf = fpdf.FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_title(book_title)
    pdf.set_creator(config.APP_NAME)
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(left=16, top=16, right=16)
    pdf.add_font("BookArabic", "", font_path)
    pdf.set_text_shaping(True)

    ordered_pages = sorted(pages, key=lambda p: p.page_number)

    for page in ordered_pages:
        pdf.add_page()
        if include_page_headers:
            pdf.set_font("BookArabic", size=9)
            pdf.set_text_color(100, 115, 108)
            pdf.cell(
                0,
                7,
                f"— صفحة {page.page_number} | Page {page.page_number} —",
                new_x=fpdf.XPos.LMARGIN,
                new_y=fpdf.YPos.NEXT,
                align="C",
            )
            pdf.ln(2)

        pdf.set_text_color(20, 38, 28)

        if page.status == PageStatus.FAILED:
            pdf.set_font("BookArabic", size=11)
            pdf.set_text_color(165, 30, 30)
            pdf.multi_cell(
                0,
                8,
                f"[تنبيه: فشلت معالجة الصفحة {page.page_number} — {page.error_message or 'خطأ'}]",
                align="R",
            )
            continue

        text_body = (page.text or "").strip()
        if page.status == PageStatus.BLANK or not text_body:
            pdf.set_font("BookArabic", size=10)
            pdf.set_text_color(130, 138, 134)
            pdf.cell(0, 10, f"[صفحة فارغة — {page.page_number}]", align="C")
            continue

        paragraphs = [p.strip() for p in text_body.split("\n\n") if p.strip()]
        for para in paragraphs:
            rtl = is_rtl_text(para)
            pdf.set_font("BookArabic", size=12)
            # Clean any lone control characters that could trip PDF stream encoding
            safe_para = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", para)
            pdf.multi_cell(0, 8.5, safe_para, align="R" if rtl else "L")
            pdf.ln(2.5)

    pdf.output(str(dest))
    return dest

