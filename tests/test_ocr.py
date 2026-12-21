"""Tests for Stage 3 OpenCV preprocessing and Stage 4 Tesseract OCR across real scenarios."""

from __future__ import annotations

from PIL import Image

from modules.image_processor import estimate_skew_angle, pil_to_bgr, preprocess_page_image
from modules.models import PageStatus, ProcessingMethod
from modules.ocr_engine import OCREngine, check_tesseract_environment
from tests.conftest import (
    compute_text_accuracy,
    degrade_scan_image,
    render_arabic_page_image,
    render_english_page_image,
)


def test_tesseract_environment_has_arabic_and_english():
    env = check_tesseract_environment()
    assert env.installed is True
    assert env.has_arabic is True
    assert env.has_english is True


def test_ocr_scanned_arabic_book_accuracy():
    heading = "الفصل الأول: مقدمة في المعرفة الرقمية"
    lines = [
        "يهدف هذا الكتاب إلى شرح أسس تحويل الكتب الورقية المصورة",
        "إلى مستندات رقمية قابلة للنسخ والبحث والتعديل بدقة عالية،",
        "مع المحافظة على الهمزات والنقاط وعلامات الترقيم والأرقام.",
    ]
    reference = "\n".join([heading] + lines)
    img = render_arabic_page_image(heading, lines)

    engine = OCREngine()
    result = engine.ocr_page_image(img, page_number=1, lang="ara", quality="balanced")

    assert result.status == PageStatus.SUCCESS
    assert result.method_used == ProcessingMethod.OCR
    assert result.is_rtl is True
    assert result.confidence >= 75.0

    metrics = compute_text_accuracy(reference, result.text)
    print(f"\n[QA Arabic Scan OCR] confidence={result.confidence}% | {metrics}")
    assert metrics["char_similarity_pct"] >= 88.0
    assert metrics["word_recall_pct"] >= 85.0
    # Verify Arabic words are NOT reversed and hamzas/dots are preserved
    assert "الفصل" in result.text
    assert "المعرفة" in result.text
    assert "الكتب" in result.text


def test_ocr_scanned_english_book_accuracy():
    heading = "Chapter 2: Optical Character Recognition"
    lines = [
        "Offline document conversion ensures complete user privacy.",
        "Every scanned page is enhanced gently before text recognition.",
        "The extracted paragraphs remain clean, editable, and searchable.",
    ]
    reference = "\n".join([heading] + lines)
    img = render_english_page_image(heading, lines)

    engine = OCREngine()
    result = engine.ocr_page_image(img, page_number=1, lang="eng", quality="balanced")

    assert result.status == PageStatus.SUCCESS
    assert result.is_rtl is False
    assert result.confidence >= 80.0

    metrics = compute_text_accuracy(reference, result.text)
    print(f"\n[QA English Scan OCR] confidence={result.confidence}% | {metrics}")
    assert metrics["char_similarity_pct"] >= 90.0
    assert metrics["word_recall_pct"] >= 88.0


def test_ocr_scanned_bilingual_arabic_and_english():
    heading = "الفصل الثالث: معالجة اللغتين العربية والإنجليزية"
    lines = [
        "يدعم تطبيق BookToText اللغة العربية واللغة الإنجليزية معاً في عام 2026.",
        "يعتمد البرنامج على محرك Tesseract مفتوح المصدر لمعالجة الكتب محلياً.",
    ]
    reference = "\n".join([heading] + lines)
    img = render_arabic_page_image(heading, lines, use_bilingual_font=True)

    engine = OCREngine()
    result = engine.ocr_page_image(img, page_number=1, lang="ara+eng", quality="balanced")

    assert result.status in {PageStatus.SUCCESS, PageStatus.NEEDS_REVIEW}
    assert result.is_rtl is True
    metrics = compute_text_accuracy(reference, result.text)
    print(f"\n[QA Bilingual Scan OCR] confidence={result.confidence}% | {metrics}")
    assert metrics["char_similarity_pct"] >= 75.0
    assert "العربية" in result.text
    assert "2026" in result.text


def test_ocr_low_quality_noisy_yellowed_page():
    heading = "Chapter 4: Aged Book Restoration"
    lines = [
        "Old books often have yellowed pages, uneven shadows, and scan noise.",
        "Careful illumination normalization restores clean contrast for OCR.",
        "Arabic dots and fine English serifs must survive preprocessing.",
    ]
    reference = "\n".join([heading] + lines)
    clean_img = render_english_page_image(heading, lines)
    degraded = degrade_scan_image(
        clean_img,
        add_noise=True,
        yellow_uneven_bg=True,
        blur_radius=0.8,
    )

    engine = OCREngine()
    result = engine.ocr_page_image(degraded, page_number=1, lang="eng", quality="high")

    assert "background_normalize" in result.preprocessing_applied
    metrics = compute_text_accuracy(reference, result.text)
    print(f"\n[QA Low-Quality English Scan OCR] steps={result.preprocessing_applied} | {metrics}")
    assert metrics["char_similarity_pct"] >= 82.0


def test_ocr_low_quality_yellowed_arabic_preserves_dots_and_hamzas():
    heading = "الفصل الرابع: ترميم الكتب القديمة"
    lines = [
        "تحتاج الكتب المصورة القديمة إلى معالجة ذكية للخلفية الصفراء والظلال،",
        "مع الحفاظ التام على نقاط الحروف العربية والهمزات دون طمسها.",
    ]
    reference = "\n".join([heading] + lines)
    clean_img = render_arabic_page_image(heading, lines)
    degraded = degrade_scan_image(
        clean_img,
        add_noise=True,
        yellow_uneven_bg=True,
        blur_radius=0.7,
    )

    engine = OCREngine()
    result = engine.ocr_page_image(degraded, page_number=1, lang="ara", quality="high")

    assert "background_normalize" in result.preprocessing_applied
    metrics = compute_text_accuracy(reference, result.text)
    print(f"\n[QA Low-Quality Arabic Scan OCR] steps={result.preprocessing_applied} | {metrics}")
    assert metrics["char_similarity_pct"] >= 85.0
    assert "الكتب" in result.text
    assert "العربية" in result.text


def test_skewed_page_detection_and_correction():
    import cv2

    heading = "الفصل الخامس: تصحيح ميلان الصفحات"
    lines = [
        "تتعرض الكتب الممسوحة ضوئياً غالباً لميلان واضح أثناء التصوير.",
        "يقوم النظام بقياس زاوية الميلان وتعديلها تلقائياً قبل التعرف الضوئي.",
        "يساعد تصحيح الميلان على رفع دقة قراءة السطور العربية والإنجليزية.",
    ]
    reference = "\n".join([heading] + lines)
    clean_img = render_arabic_page_image(heading, lines)
    tilted_img = degrade_scan_image(clean_img, skew_deg=5.0)

    gray = cv2.cvtColor(pil_to_bgr(tilted_img), cv2.COLOR_BGR2GRAY)
    est_angle = estimate_skew_angle(gray)
    print(f"\n[QA Skew Correction] true_tilt=+5.0deg | estimated_correction={est_angle:+.2f}deg")
    # Correction rotates in opposite direction (-5.0deg) within ~1.2deg tolerance
    assert abs(est_angle + 5.0) <= 1.2

    engine = OCREngine()
    result = engine.ocr_page_image(tilted_img, page_number=1, lang="ara", quality="balanced", enable_deskew=True)
    metrics = compute_text_accuracy(reference, result.text)
    print(f"[QA Skewed Arabic OCR] confidence={result.confidence}% | {metrics}")
    assert metrics["char_similarity_pct"] >= 82.0


def test_blank_scanned_image_skipped_cleanly():
    white_page = Image.new("RGB", (1200, 1600), (252, 252, 252))
    processed = preprocess_page_image(white_page, quality="balanced")
    assert processed.diagnostics.is_blank is True

    engine = OCREngine()
    res = engine.ocr_page_image(white_page, page_number=1, lang="ara+eng")
    assert res.status == PageStatus.BLANK
    assert res.method_used == ProcessingMethod.SKIPPED_BLANK
    assert res.text == ""


def test_missing_language_validation_returns_clear_error():
    engine = OCREngine()
    ok, err = engine.validate_language("nonexistent_lang_xyz")
    assert ok is False
    assert err is not None
    assert "nonexistent_lang_xyz.traineddata" in err
