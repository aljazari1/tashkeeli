"""Dedicated tests for Section 5 Arabic RTL, punctuation, hamza, diacritics, and mixed-script rules."""

from __future__ import annotations

from modules.arabic_handler import (
    classify_block_type,
    clean_extracted_text,
    compute_readability_metrics,
    detect_tesseract_language,
    detect_text_language,
    is_rtl_text,
    normalize_arabic_presentation_forms,
    render_bidi_html_paragraph,
)
from modules.models import BlockType, TextBlock
from modules.pdf_extractor import _sort_blocks_reading_order


def test_arabic_logical_order_and_marks_preserved():
    original = "أَهْلاً بِكُمْ! إنَّ القراءةَ مُفتاحُ المعرفة، أليسَ كذلك؟ (2026 / ٢٠٢٦)"
    cleaned = clean_extracted_text(original, preserve_diacritics=True)

    # Logical order intact (never reversed)
    assert cleaned.startswith("أَهْلاً")
    assert "المعرفة،" in cleaned
    assert "أليسَ كذلك؟" in cleaned
    # Hamzas, dots, diacritics, Western and Arabic-Indic numerals preserved
    for token in ["أَهْلاً", "إنَّ", "،", "؟", "2026", "٢٠٢٦"]:
        assert token in cleaned


def test_arabic_presentation_forms_normalized_without_reversing():
    # Presentation forms for "الكتاب" (logical order)
    pres = "\uFE8D\uFEDF\uFEDC\uFE98\uFE8E\uFE8F"
    normalized = normalize_arabic_presentation_forms(pres)
    assert normalized == "الكتاب"

    # Lam-Alef with Hamza above presentation form (\uFEF7 -> لأ)
    assert normalize_arabic_presentation_forms("\uFEF7") == "لأ"


def test_mixed_arabic_and_english_rtl_detection():
    mixed_ar_dominant = "يعتمد برنامج BookToText على مكتبة PyMuPDF ومحرك Tesseract 5."
    assert is_rtl_text(mixed_ar_dominant) is True
    assert detect_text_language(mixed_ar_dominant) == "mixed"
    assert detect_tesseract_language(mixed_ar_dominant) == "ara+eng"

    pure_en = "BookToText converts scanned PDF files into editable Word documents."
    assert is_rtl_text(pure_en) is False
    assert detect_text_language(pure_en) == "en"
    assert detect_tesseract_language(pure_en) == "eng"


def test_arabic_punctuation_spacing_never_merges_words():
    raw = "الكتاب   جديد ،ومفيد   للغاية  ؛ هل قرأته  ؟ نعم."
    cleaned = clean_extracted_text(raw)
    assert "جديد، ومفيد" in cleaned
    assert "للغاية؛ هل" in cleaned
    assert "قرأته؟ نعم." in cleaned
    # Ensure no accidental merging of adjacent Arabic words
    assert "جديدومفيد" not in cleaned


def test_rtl_html_uses_bidi_attributes_not_reversal():
    text = "مرحباً بكم في BookToText عام 2026"
    rendered = render_bidi_html_paragraph(text, is_rtl=True)
    assert 'dir="rtl"' in rendered
    assert "unicode-bidi:plaintext" in rendered
    assert "مرحباً بكم في BookToText عام 2026" in rendered


def test_multiconlumn_reading_order_rtl_vs_ltr():
    # Two-column page (width=600): right column x=[320..560], left column x=[40..280]
    r1 = TextBlock(BlockType.PARAGRAPH, "العمود الأيمن الفقرة الأولى", bbox=(320, 100, 560, 160), is_rtl=True)
    r2 = TextBlock(BlockType.PARAGRAPH, "العمود الأيمن الفقرة الثانية", bbox=(320, 180, 560, 240), is_rtl=True)
    l1 = TextBlock(BlockType.PARAGRAPH, "العمود الأيسر الفقرة الأولى", bbox=(40, 100, 280, 160), is_rtl=True)
    l2 = TextBlock(BlockType.PARAGRAPH, "العمود الأيسر الفقرة الثانية", bbox=(40, 180, 280, 240), is_rtl=True)

    # RTL page must read RIGHT column first, then LEFT column
    rtl_ordered = _sort_blocks_reading_order([l1, r2, l2, r1], page_width=600.0, page_is_rtl=True)
    assert [b.text for b in rtl_ordered] == [r1.text, r2.text, l1.text, l2.text]

    # LTR page must read LEFT column first, then RIGHT column
    ltr_ordered = _sort_blocks_reading_order([r1, l2, r2, l1], page_width=600.0, page_is_rtl=False)
    assert [b.text for b in ltr_ordered] == [l1.text, l2.text, r1.text, r2.text]


def test_arabic_structure_classification():
    assert classify_block_type("الفصل الأول: النشأة والتاريخ", font_size=18, median_font_size=12, is_bold=True) == BlockType.CHAPTER_BREAK
    assert classify_block_type("١- المحافظة على ترتيب الفقرات", font_size=12, median_font_size=12) == BlockType.LIST_ITEM
    assert classify_block_type("- ١٤ -", font_size=10, median_font_size=12, y_center_ratio=0.94) == BlockType.PAGE_NUMBER


def test_broken_encoding_readability_detector():
    good_ar = "هذا نص عربي سليم تماماً وقابل للقراءة والنسخ بدون أي مشاكل في الترميز."
    _, _, _, broken_good = compute_readability_metrics(good_ar)
    assert broken_good is False

    mojibake = "ﻪğ 5Ěﺮﻌﻤﻟﺍ ﻰľ 5Ě ﻪğﻣﺪ4ğﻣ \x12ľﻤ5ğﺮﻟﺍ \x10ļﻄ\x15ğ ڡĚﺪﻬ\x15ľ"
    _, _, _, broken_bad = compute_readability_metrics(mojibake)
    assert broken_bad is True
