"""Tests for Stage 1 smart PDF analysis, digital extraction, hybrid extraction, and error handling."""

from __future__ import annotations

from pathlib import Path

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

from modules.models import BlockType, PageStatus, PageType, ProcessingMethod
from modules.ocr_engine import OCREngine
from modules.pdf_analyzer import analyze_pdf
from modules.pdf_extractor import extract_digital_page, extract_hybrid_page
from tests.conftest import images_to_scanned_pdf, render_arabic_page_image


def test_analyze_digital_english_pdf_and_extract_structure(sample_pdfs):
    analysis = analyze_pdf(sample_pdfs["digital_english"])
    assert not analysis.is_corrupted
    assert not analysis.needs_password
    assert analysis.page_count == 1
    assert analysis.digital_pages == 1
    assert analysis.scanned_pages == 0
    assert analysis.book_category == "digital"
    assert analysis.detected_language == "eng"
    assert analysis.pages[0].recommended_method == ProcessingMethod.DIGITAL_EXTRACT

    doc = pymupdf.open(str(sample_pdfs["digital_english"]))
    try:
        res = extract_digital_page(doc[0], 1)
    finally:
        doc.close()

    assert res.status == PageStatus.SUCCESS
    assert res.method_used == ProcessingMethod.DIGITAL_EXTRACT
    assert res.confidence == 100.0
    assert "Chapter 1: Digital Preservation" in res.text
    assert "BookToText transforms scanned books" in res.text

    # Verify structural block preservation (chapter/heading, list items, table)
    block_types = {b.block_type for b in res.blocks}
    assert BlockType.CHAPTER_BREAK in block_types or BlockType.HEADING_1 in block_types
    assert BlockType.LIST_ITEM in block_types
    assert BlockType.TABLE in block_types


def test_analyze_digital_arabic_pdf(sample_pdfs):
    analysis = analyze_pdf(sample_pdfs["digital_arabic"])
    assert not analysis.is_corrupted
    assert analysis.page_count == 1
    assert analysis.digital_pages == 1
    assert analysis.book_category == "digital"
    assert analysis.detected_language in {"ara", "ara+eng"}

    doc = pymupdf.open(str(sample_pdfs["digital_arabic"]))
    try:
        res = extract_digital_page(doc[0], 1)
    finally:
        doc.close()

    assert res.status == PageStatus.SUCCESS
    assert res.is_rtl is True
    assert "التحول الرقمي" in res.text
    assert "BookToText" in res.text


def test_analyze_scanned_arabic_pdf(tmp_path: Path):
    img = render_arabic_page_image(
        heading="الفصل الأول: علوم الحاسوب",
        lines=[
            "هذا نص عربي مصور لاختبار كشف الصفحات المصورة.",
            "يجب أن يكتشف المحلل الذكي أن هذه الصفحة تحتاج إلى OCR.",
        ],
    )
    scan_pdf = images_to_scanned_pdf([img], tmp_path / "scanned_only.pdf")

    analysis = analyze_pdf(scan_pdf)
    assert not analysis.is_corrupted
    assert analysis.page_count == 1
    assert analysis.scanned_pages == 1
    assert analysis.digital_pages == 0
    assert analysis.book_category == "scanned"
    assert analysis.pages[0].page_type == PageType.SCANNED
    assert analysis.pages[0].recommended_method == ProcessingMethod.OCR


def test_analyze_and_extract_mixed_pdf_without_duplicating_text(sample_pdfs):
    analysis = analyze_pdf(sample_pdfs["mixed"])
    assert not analysis.is_corrupted
    assert analysis.page_count == 2
    assert analysis.digital_pages == 1
    assert analysis.mixed_pages == 1
    assert analysis.book_category == "mixed"
    assert analysis.pages[0].recommended_method == ProcessingMethod.DIGITAL_EXTRACT
    assert analysis.pages[1].recommended_method == ProcessingMethod.HYBRID

    engine = OCREngine()
    doc = pymupdf.open(str(sample_pdfs["mixed"]))
    try:
        res_p2 = extract_hybrid_page(
            doc[1],
            page_number=2,
            ocr_region_fn=lambda crop: engine.ocr_region_image(crop, lang="eng", quality="balanced"),
            dpi=250,
        )
    finally:
        doc.close()

    assert res_p2.status == PageStatus.SUCCESS
    assert res_p2.method_used == ProcessingMethod.HYBRID
    # Digital portion extracted once (no duplication)
    assert res_p2.text.count("Digital Header on Mixed Page") == 1
    assert "upper paragraph is real digital text" in res_p2.text
    # Uncovered scanned box recognized via OCR
    assert "Scanned Figure Text" in res_p2.text or "embedded image" in res_p2.text


def test_blank_page_detection(tmp_path: Path):
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)
    blank_pdf = tmp_path / "blank.pdf"
    doc.save(str(blank_pdf))
    doc.close()

    analysis = analyze_pdf(blank_pdf)
    assert analysis.page_count == 1
    assert analysis.blank_pages == 1
    assert analysis.book_category == "empty"
    assert analysis.pages[0].page_type == PageType.BLANK
    assert analysis.pages[0].recommended_method == ProcessingMethod.SKIPPED_BLANK


def test_corrupted_and_empty_files_handled_gracefully(sample_pdfs, tmp_path: Path):
    corrupt_analysis = analyze_pdf(sample_pdfs["corrupted"])
    assert corrupt_analysis.is_corrupted is True
    assert corrupt_analysis.error_message is not None

    empty_file = tmp_path / "zero.pdf"
    empty_file.write_bytes(b"")
    empty_analysis = analyze_pdf(empty_file)
    assert empty_analysis.is_corrupted is True
    assert empty_analysis.error_message is not None


def test_password_protected_pdf_respects_security(sample_pdfs):
    # Without password -> refuses cleanly and asks user for password
    no_pw = analyze_pdf(sample_pdfs["encrypted"])
    assert no_pw.is_encrypted is True
    assert no_pw.needs_password is True
    assert no_pw.page_count == 0

    # Wrong password -> refuses cleanly
    wrong_pw = analyze_pdf(sample_pdfs["encrypted"], password="wrongpassword")
    assert wrong_pw.is_encrypted is True
    assert wrong_pw.needs_password is True

    # Authorized correct password -> succeeds
    ok_pw = analyze_pdf(sample_pdfs["encrypted"], password=sample_pdfs["encrypted_password"])
    assert ok_pw.is_encrypted is True
    assert ok_pw.needs_password is False
    assert ok_pw.page_count == 1
    assert ok_pw.digital_pages == 1


def test_broken_font_encoding_routed_to_ocr(tmp_path: Path):
    """A PDF whose text layer contains broken ToUnicode mojibake must be sent to OCR."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    html = (
        '<div dir="rtl" style="font-family: \'Noto Sans Arabic\', sans-serif; font-size: 16pt;">'
        "<p>مقدمة في المعرفة الرقمية وتحويل الكتب المصورة إلى نصوص قابلة للبحث والتعديل.</p>"
        "</div>"
    )
    arch = pymupdf.Archive("/usr/share/fonts/noto")
    css = '@font-face { font-family: "Noto Sans Arabic"; src: url(NotoSansArabic-Regular.ttf); }'
    page.insert_htmlbox(pymupdf.Rect(50, 50, 545, 780), html, css=css, archive=arch)
    broken_pdf = tmp_path / "broken_cmap.pdf"
    doc.save(str(broken_pdf))
    doc.close()

    analysis = analyze_pdf(broken_pdf)
    assert analysis.page_count == 1
    assert analysis.pages[0].has_broken_encoding is True
    assert analysis.pages[0].recommended_method == ProcessingMethod.OCR
