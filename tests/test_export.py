"""Tests for DOCX, TXT, Searchable PDF exports, large-book batching/checkpoint/cancel, and UI smoke test."""

from __future__ import annotations

import threading
from pathlib import Path

import docx
import pypdf
from docx.oxml.ns import qn

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

from modules.document_exporter import export_to_docx, export_to_txt
from modules.file_manager import FileManager
from modules.models import (
    BlockType,
    ConversionConfig,
    PageResult,
    PageStatus,
    ProcessingMethod,
    TextBlock,
)
from modules.ocr_engine import OCREngine
from modules.pdf_exporter import export_searchable_pdf, verify_searchable_pdf
from modules.pipeline import convert_book
from tests.conftest import (
    images_to_scanned_pdf,
    render_arabic_page_image,
    render_english_page_image,
)


def test_docx_export_preserves_arabic_rtl_ooxml_headings_tables_and_breaks(tmp_path: Path):
    pages = [
        PageResult(
            page_number=1,
            status=PageStatus.SUCCESS,
            method_used=ProcessingMethod.OCR,
            text="الفصل الأول: البداية\n\nيستخدم تطبيق BookToText تقنيات مفتوحة المصدر في 2026.",
            blocks=[
                TextBlock(BlockType.CHAPTER_BREAK, "الفصل الأول: البداية", language="ar", is_rtl=True, is_bold=True),
                TextBlock(
                    BlockType.PARAGRAPH,
                    "يستخدم تطبيق BookToText تقنيات مفتوحة المصدر في 2026.",
                    language="mixed",
                    is_rtl=True,
                ),
                TextBlock(
                    BlockType.TABLE,
                    "الصيغة | الوصف\nDOCX | مستند وورد",
                    language="mixed",
                    is_rtl=True,
                    rows=[["الصيغة", "الوصف"], ["DOCX", "مستند وورد"]],
                ),
            ],
            language="mixed",
            is_rtl=True,
            confidence=93.5,
        ),
        PageResult(
            page_number=2,
            status=PageStatus.SUCCESS,
            method_used=ProcessingMethod.DIGITAL_EXTRACT,
            text="English Chapter Two\n\nThis second page is in English LTR.",
            blocks=[
                TextBlock(BlockType.HEADING_1, "English Chapter Two", language="en", is_rtl=False, is_bold=True),
                TextBlock(BlockType.PARAGRAPH, "This second page is in English LTR.", language="en", is_rtl=False),
            ],
            language="en",
            is_rtl=False,
            confidence=100.0,
        ),
    ]

    docx_path = export_to_docx(
        pages,
        tmp_path / "book_out.docx",
        book_title="Arabic & English Book",
        include_page_breaks=True,
        include_page_headers=True,
    )
    assert docx_path.is_file()

    loaded = docx.Document(str(docx_path))
    all_para_texts = [p.text for p in loaded.paragraphs]
    full_joined = "\n".join(all_para_texts)

    # Content intact & not reversed
    assert "الفصل الأول: البداية" in full_joined
    assert "يستخدم تطبيق BookToText تقنيات مفتوحة المصدر في 2026." in full_joined
    assert "English Chapter Two" in full_joined
    assert "صفحة 1" in full_joined
    assert "صفحة 2" in full_joined

    # Verify genuine OOXML <w:bidi/> and <w:rtl/> on Arabic paragraph
    ar_para = next(p for p in loaded.paragraphs if "يستخدم تطبيق BookToText" in p.text)
    bidi_els = ar_para._p.pPr.findall(qn("w:bidi"))
    assert len(bidi_els) == 1
    rtl_runs = [r for r in ar_para.runs if r._r.rPr is not None and r._r.rPr.findall(qn("w:rtl"))]
    assert len(rtl_runs) >= 1

    # Verify table exported with <w:bidiVisual/>
    assert len(loaded.tables) == 1
    assert loaded.tables[0].cell(0, 0).text == "الصيغة"
    assert loaded.tables[0].cell(1, 1).text == "مستند وورد"
    assert len(loaded.tables[0]._tbl.tblPr.findall(qn("w:bidiVisual"))) == 1


def test_txt_export_utf8_structure_and_page_dividers(tmp_path: Path):
    pages = [
        PageResult(
            page_number=1,
            status=PageStatus.SUCCESS,
            method_used=ProcessingMethod.OCR,
            text="مقدمة الكتاب العربي — 2026",
            language="ar",
            is_rtl=True,
            confidence=91.0,
        ),
        PageResult(
            page_number=2,
            status=PageStatus.FAILED,
            method_used=ProcessingMethod.FAILED,
            error_message="تلف في بيانات الصورة",
        ),
    ]

    txt_path = export_to_txt(pages, tmp_path / "book_out.txt", include_page_headers=True)
    content = txt_path.read_text(encoding="utf-8")

    assert "صفحة 1 | Page 1" in content
    assert "مقدمة الكتاب العربي — 2026" in content
    assert "صفحة 2 | Page 2" in content
    assert "فشلت معالجة الصفحة 2" in content
    assert "\x00" not in content


def test_searchable_pdf_export_arabic_and_english_selectable(tmp_path: Path):
    ar_img = render_arabic_page_image(
        heading="الفصل الأول: الكتب الرقمية",
        lines=[
            "هذا اختبار حقيقي لإنشاء ملف قابل للبحث وتحديد النص العربي.",
            "يجب أن تبقى صورة الصفحة الأصلية كما هي مع طبقة نصية غير مرئية.",
        ],
    )
    en_img = render_english_page_image(
        heading="Chapter Two: Searchable PDF Verification",
        lines=[
            "Every word on this scanned page becomes selectable and searchable.",
            "Original scan visuals remain intact underneath the invisible text layer.",
        ],
    )
    scanned_pdf = images_to_scanned_pdf([ar_img, en_img], tmp_path / "scanned_two_pages.pdf")

    # Confirm original scanned PDF has NO selectable text
    orig_doc = pymupdf.open(str(scanned_pdf))
    assert orig_doc[0].get_text("text").strip() == ""
    assert orig_doc[1].get_text("text").strip() == ""
    orig_doc.close()

    searchable_out = tmp_path / "book_searchable.pdf"
    verif = export_searchable_pdf(
        source_pdf=scanned_pdf,
        output_path=searchable_out,
        language="ara+eng",
        quality="balanced",
        enable_deskew=False,
        temp_dir=tmp_path,
    )
    print(f"\n[QA Searchable PDF] {verif}")
    assert verif.exists is True
    assert verif.page_count == 2
    assert verif.pages_with_text == 2
    assert verif.is_searchable is True

    # Verify with PyMuPDF that Arabic AND English keywords are genuinely searchable/selectable
    out_doc = pymupdf.open(str(searchable_out))
    p1_text = out_doc[0].get_text("text")
    p2_text = out_doc[1].get_text("text")
    # Confirm original page image was preserved (NOT replaced by visible distorted text)
    assert len(out_doc[0].get_images()) >= 1
    assert len(out_doc[1].get_images()) >= 1
    out_doc.close()

    assert "الفصل" in p1_text or "الرقمية" in p1_text
    assert "Searchable" in p2_text and "selectable" in p2_text

    # Cross-check with pypdf
    reader = pypdf.PdfReader(str(searchable_out))
    assert len(reader.pages) == 2
    assert "Searchable" in (reader.pages[1].extract_text() or "")


def test_large_book_batching_checkpoint_resume_and_safe_cancel(tmp_path: Path):
    """Test a 24-page book for batching, cancellation mid-run, checkpoint persistence, and resume."""
    large_pdf = tmp_path / "large_24_pages.pdf"
    doc = pymupdf.open()
    for i in range(1, 25):
        p = doc.new_page(width=595, height=842)
        if i % 6 == 0:
            # Blank page every 6th page
            continue
        p.insert_text((60, 80), f"Chapter {i}: Section Title", fontsize=16, fontname="helv")
        p.insert_textbox(
            pymupdf.Rect(60, 120, 535, 300),
            f"This is page number {i} of a 24-page book used to test batching, memory safety, "
            "intermediate checkpoint persistence, safe cancellation, and clean resume.",
            fontsize=11,
            fontname="helv",
        )
    doc.save(str(large_pdf))
    doc.close()

    fm = FileManager(output_root=tmp_path / "out", temp_root=tmp_path / "tmp")
    cancel_event = threading.Event()

    def _cancel_after_10(done: int, total: int, page_res, msg: str) -> None:
        if done >= 10:
            cancel_event.set()

    cfg = ConversionConfig(
        language_mode="eng",
        quality="fast",
        batch_size=4,
        generate_docx=True,
        generate_txt=True,
        generate_searchable_pdf=True,
        resume_from_checkpoint=True,
    )

    # Run 1: cancel safely mid-way
    partial_report = convert_book(
        pdf_path=large_pdf,
        cfg=cfg,
        file_manager=fm,
        progress_callback=_cancel_after_10,
        cancel_event=cancel_event,
    )
    assert partial_report.cancelled is True
    assert 10 <= partial_report.processed_pages < 24
    assert partial_report.checkpoint_path is not None
    assert Path(partial_report.checkpoint_path).is_file()
    # Original input PDF must still exist untouched
    assert large_pdf.is_file()

    # Run 2: resume from saved checkpoint and complete all 24 pages
    resumed_report = convert_book(
        pdf_path=large_pdf,
        cfg=cfg,
        file_manager=fm,
    )
    assert resumed_report.cancelled is False
    assert resumed_report.total_pages == 24
    assert resumed_report.processed_pages == 24
    assert resumed_report.failed_pages == 0
    assert resumed_report.blank_pages == 4
    assert resumed_report.succeeded_pages == 20
    assert resumed_report.is_fully_successful is True
    assert any("checkpoint" in w.lower() or "نقطة حفظ" in w for w in resumed_report.warnings)
    assert resumed_report.docx_path and Path(resumed_report.docx_path).is_file()
    assert resumed_report.txt_path and Path(resumed_report.txt_path).is_file()
    assert resumed_report.searchable_pdf_path and Path(resumed_report.searchable_pdf_path).is_file()


def test_partial_page_failure_does_not_lose_other_pages_or_claim_full_success(tmp_path: Path):
    """If page 2 fails OCR, pages 1 & 3 must still succeed and report must honestly reflect the failure."""
    imgs = [
        render_english_page_image("Page One Title", ["First page clean text for failure isolation test."]),
        render_english_page_image("Page Two Title", ["Second page will simulate an OCR crash."]),
        render_english_page_image("Page Three Title", ["Third page must still be recovered cleanly."]),
    ]
    pdf_path = images_to_scanned_pdf(imgs, tmp_path / "three_scanned.pdf")

    class FaultyPage2OCREngine(OCREngine):
        def ocr_page_image(self, pil_image, page_number, *args, **kwargs):
            if page_number == 2:
                return PageResult(
                    page_number=2,
                    status=PageStatus.FAILED,
                    method_used=ProcessingMethod.FAILED,
                    error_message="Simulated OCR failure on page 2",
                )
            return super().ocr_page_image(pil_image, page_number, *args, **kwargs)

    fm = FileManager(output_root=tmp_path / "out_fail", temp_root=tmp_path / "tmp_fail")
    cfg = ConversionConfig(
        language_mode="eng",
        quality="fast",
        generate_docx=True,
        generate_txt=True,
        generate_searchable_pdf=False,
        resume_from_checkpoint=False,
    )

    report = convert_book(pdf_path=pdf_path, cfg=cfg, file_manager=fm, ocr_engine=FaultyPage2OCREngine())

    assert report.total_pages == 3
    assert report.failed_pages == 1
    assert report.succeeded_pages == 2
    # Must NEVER claim full completion when a page failed!
    assert report.is_fully_successful is False
    assert report.has_failures is True
    # Pages 1 and 3 preserved in exports
    txt_content = Path(report.txt_path).read_text(encoding="utf-8")
    assert "Page One Title" in txt_content
    assert "Page Three Title" in txt_content
    assert "Simulated OCR failure on page 2" in txt_content


def test_password_protected_end_to_end_conversion(sample_pdfs, tmp_path: Path):
    fm = FileManager(output_root=tmp_path / "out_enc", temp_root=tmp_path / "tmp_enc")
    cfg = ConversionConfig(
        language_mode="eng",
        password=sample_pdfs["encrypted_password"],
        generate_docx=True,
        generate_txt=True,
        generate_searchable_pdf=True,
    )
    report = convert_book(sample_pdfs["encrypted"], cfg=cfg, file_manager=fm)
    assert report.is_fully_successful is True
    assert report.succeeded_pages == 1
    assert report.docx_path and Path(report.docx_path).is_file()
    assert report.txt_path and Path(report.txt_path).is_file()
    assert report.searchable_pdf_path and Path(report.searchable_pdf_path).is_file()
    verif = verify_searchable_pdf(report.searchable_pdf_path)
    assert verif.is_searchable is True


def test_streamlit_app_renders_cleanly_without_exceptions():
    """Smoke-test app.py via Streamlit AppTest (Arabic default + English toggle)."""
    from streamlit.testing.v1 import AppTest

    app_file = Path(__file__).resolve().parent.parent / "app.py"
    at = AppTest.from_file(str(app_file), default_timeout=20)
    at.run()
    assert not at.exception
    assert any("التشكيل" in m.value for m in at.markdown)
