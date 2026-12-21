"""Comprehensive tests for Section 17: Offline Arabic Automatic Diacritization (Tashkeel)."""

from __future__ import annotations

import re
from pathlib import Path

import docx
import pypdf
from docx.oxml.ns import qn

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

from modules.arabic_diacritizer import (
    ALL_HARAKAT_RE,
    ArabicDiacritizer,
    DiacritizationConfig,
    build_diacritization_comparison_html,
    check_diacritizer_environment,
    strip_arabic_diacritics,
)
from modules.document_exporter import export_diacritized_pdf, export_to_docx, export_to_txt
from modules.models import PageResult, PageStatus, ProcessingMethod


def test_diacritizer_environment_is_offline_ready_and_apache_licensed():
    env = check_diacritizer_environment()
    assert env.available is True
    assert "Apache 2.0" in env.license_name
    assert env.model_path is not None and Path(env.model_path).is_file()
    assert env.model_size_mb > 10.0


def test_msa_classical_arabic_diacritization_and_letter_invariance():
    diac = ArabicDiacritizer()
    text = (
        "الحمد لله رب العالمين، والصلاة والسلام على رسوله الأمين. "
        "كتب الطالب الدرس في الدفتر الجديد صباحا، ثم عاد إلى البيت مسرورا."
    )
    res = diac.diacritize(text, DiacritizationConfig(enabled=True, skip_uncertain=False))
    print(f"\n[QA MSA Diacritization] conf={res.average_confidence}% | {res.diacritized_text}")

    assert res.succeeded is True
    assert res.original_text == text
    assert res.arabic_words_total >= 18
    assert res.words_diacritized >= 15
    assert len(ALL_HARAKAT_RE.findall(res.diacritized_text)) >= 35
    # Strict zero-mutation invariant: every single base character, hamza, punctuation, space is untouched
    assert strip_arabic_diacritics(res.diacritized_text) == strip_arabic_diacritics(text)


def test_contextual_homographs_and_grammatical_case_endings():
    diac = ArabicDiacritizer()
    s1 = "علمت أن العلم يرفع بيوتا لا عماد لها"
    s2 = "إن العلم نور والجهل ظلام"

    r1 = diac.diacritize(s1, DiacritizationConfig(enabled=True, skip_uncertain=False))
    r2 = diac.diacritize(s2, DiacritizationConfig(enabled=True, skip_uncertain=False))
    print(f"\n[QA Contextual 1] {r1.diacritized_text}")
    print(f"[QA Contextual 2] {r2.diacritized_text}")

    assert strip_arabic_diacritics(r1.diacritized_text) == s1
    assert strip_arabic_diacritics(r2.diacritized_text) == s2

    # In s1: "علمت" (verb: fatha on ain + kasra on lam) vs "العلم" (noun: kasra on ain + sukun on lam)
    assert "عَلِم" in r1.diacritized_text
    assert "الْعِلْمَ" in r1.diacritized_text
    # In s2: "العلم" mansub after إنَّ and "نور" marfu' with dammatan
    assert "الْعِلْمَ" in r2.diacritized_text
    assert "نُورٌ" in r2.diacritized_text


def test_disabled_mode_keeps_text_unchanged():
    diac = ArabicDiacritizer()
    text = "هذا نص عربي بدون تشكيل يجب أن يبقى كما هو."
    res = diac.diacritize(text, DiacritizationConfig(enabled=False))
    assert res.diacritized_text == text
    assert res.words_diacritized == 0


def test_english_numbers_and_punctuation_never_diacritized():
    diac = ArabicDiacritizer()
    pure_en = "BookToText 2026 converts scanned PDF books offline without any paid API!"
    res_en = diac.diacritize(pure_en, DiacritizationConfig(enabled=True))
    assert res_en.diacritized_text == pure_en
    assert res_en.arabic_words_total == 0

    mixed = "يستخدم تطبيق BookToText محرك Tesseract 5 في عام 2026 (٢٠٢٦)، أليس كذلك؟"
    res_mix = diac.diacritize(mixed, DiacritizationConfig(enabled=True, skip_uncertain=False))
    print(f"\n[QA Mixed Script Diacritization] {res_mix.diacritized_text}")

    assert strip_arabic_diacritics(res_mix.diacritized_text) == mixed
    # English tokens, digits, and punctuation must remain byte-for-byte intact with zero harakat
    for token in ["BookToText", "Tesseract", "5", "2026", "(٢٠٢٦)،", "؟"]:
        assert token in res_mix.diacritized_text
    # Ensure no diacritic immediately follows any Latin letter or digit
    assert re.search(r"[A-Za-z0-9\u0660-\u0669][\u064B-\u0655\u0670]", res_mix.diacritized_text) is None


def test_preserves_preexisting_diacritics_unless_user_disables_option():
    diac = ArabicDiacritizer()
    # Custom/intentional pre-existing vocalization on "كُتُبُ"
    pre_vocalized = "هذه كُتُبُ العلم النافع في المكتبة."
    res_preserve = diac.diacritize(
        pre_vocalized,
        DiacritizationConfig(enabled=True, preserve_existing=True, skip_uncertain=False),
    )
    assert "كُتُبُ" in res_preserve.diacritized_text
    assert res_preserve.words_preserved_existing >= 1
    assert strip_arabic_diacritics(res_preserve.diacritized_text) == strip_arabic_diacritics(pre_vocalized)


def test_skip_uncertain_words_respects_confidence_threshold():
    diac = ArabicDiacritizer()
    # Mix clear standard Arabic with rare/unusual proper noun transliteration
    text = "سافر الباحث إلى مدينة ريكيافيك لدراسة المخطوطات القديمة."
    # High confidence threshold should skip at least one lower-confidence/foreign-origin word
    res_strict = diac.diacritize(
        text,
        DiacritizationConfig(enabled=True, skip_uncertain=True, confidence_threshold=0.95),
    )
    assert res_strict.succeeded is True
    assert res_strict.words_skipped_uncertain >= 1
    assert len(res_strict.uncertain_words_sample) >= 1
    assert strip_arabic_diacritics(res_strict.diacritized_text) == text


def test_long_multi_paragraph_text_chunking_preserves_order():
    diac = ArabicDiacritizer()
    base_para = (
        "إن القراءة غذاء العقل والروح، وبها ترتقي الأمم وتزدهر الحضارات عبر العصور المتعاقبة. "
        "وقد حرص العلماء على تدوين المعارف في كتب قيمة تنتقل من جيل إلى جيل. "
    )
    # Construct ~2,600 character text spanning multiple paragraphs & multiple chunks (>420 chars each)
    long_text = "\n\n".join(f"الفقرة رقم {i}: {base_para * 2}" for i in range(1, 9))
    assert len(long_text) > 2200

    res = diac.diacritize(long_text, DiacritizationConfig(enabled=True, max_chunk_chars=380))
    print(
        f"\n[QA Long Text] chars={len(long_text)} | chunks={res.chunks_processed} | "
        f"time={res.elapsed_sec:.3f}s | words_diac={res.words_diacritized}/{res.arabic_words_total}"
    )

    assert res.succeeded is True
    assert res.chunks_processed >= 6
    assert strip_arabic_diacritics(res.diacritized_text) == long_text
    # Paragraph order 1..8 preserved strictly
    positions = [res.diacritized_text.index(str(i)) for i in range(1, 9)]
    assert positions == sorted(positions)


def test_comparison_html_highlights_diacritized_words():
    orig = "كتب الطالب الدرس في BookToText."
    diac_txt = "كَتَبَ الطَّالِبُ الدَّرْسَ فِي BookToText."
    html_out = build_diacritization_comparison_html(orig, diac_txt)
    assert "btt-tashkeel-added" in html_out
    assert "كَتَبَ" in html_out
    assert "BookToText." in html_out


def test_fault_isolation_when_model_directory_is_missing(tmp_path: Path):
    """If the diacritizer model is missing, original text is returned safely with no crash."""
    broken_diac = ArabicDiacritizer(models_dir=tmp_path / "no_model_here")
    orig = "العلم نور يهدي إلى الحق."
    res = broken_diac.diacritize(orig, DiacritizationConfig(enabled=True))
    assert res.succeeded is False
    assert res.error_message is not None
    assert res.diacritized_text == orig


def test_arabic_orthographic_and_grammar_guards():
    """Verify real-book Arabic linguistic fixes: no double tanwin, no definite-al tanwin, kasra on إ."""
    diac = ArabicDiacritizer()
    cfg = DiacritizationConfig(enabled=True, preserve_existing=True, skip_uncertain=True)

    # 1. No double Fathatan on words ending with existing اً (e.g. أذناباً)
    r_tanwin = diac.diacritize("وترك بعد ذلك أذناباً لا رؤوسا وأجاداً لا نفوساً.", cfg)
    assert "ًاً" not in r_tanwin.diacritized_text
    assert strip_arabic_diacritics(r_tanwin.diacritized_text) == strip_arabic_diacritics(
        "وترك بعد ذلك أذناباً لا رؤوسا وأجاداً لا نفوساً."
    )

    # 2. OCR-misread definite article آلـ (آلكتاب، وبآلصلاة) must never take Tanwin
    r_aal = diac.diacritize("أما بعد فإن هذا آلكتاب نافع وبآلصلاة يطمئن القلب.", cfg)
    assert "آلْكِتَابٌ" not in r_aal.diacritized_text
    assert "وَبِآلصَّلَاةٍ" not in r_aal.diacritized_text
    assert "إِنَّ" in r_aal.diacritized_text or "فَإِنَّ" in r_aal.diacritized_text

    # 3. Hamza-below-Alef (إ) receives kasra inside vocalized words (إِلَى، إِنَّ)
    r_hamza = diac.diacritize(
        "إن العلم نور وذهب الطالب إلى المدرسة.",
        DiacritizationConfig(enabled=True, skip_uncertain=False),
    )
    assert "إِنَّ" in r_hamza.diacritized_text
    assert "إِلَى" in r_hamza.diacritized_text

    # 4. Line-wrapped Arabic sentences keep cross-line grammatical context (i'rab)
    wrapped = "علمت أن\nالعلم يرفع بيوتا لا عماد لها.\nوتشكيل النصوص العربية آليا بدقة عالية."
    r_wrap = diac.diacritize(wrapped, DiacritizationConfig(enabled=True, skip_uncertain=False))
    assert "الْعِلْمَ" in r_wrap.diacritized_text
    assert "آلِيًّا" in r_wrap.diacritized_text or "آلِيًا" in r_wrap.diacritized_text


def test_export_diacritized_text_to_docx_txt_and_pdf(tmp_path: Path):
    diac = ArabicDiacritizer()
    sample = "بِسْمِ اللَّهِ الرَّحْمَنِ الرَّحِيمِ.\n\nكتب الطالب الدرس الجديد في المكتبة العامة عام 2026."
    res = diac.diacritize(sample, DiacritizationConfig(enabled=True, skip_uncertain=False))

    pages = [
        PageResult(
            page_number=1,
            status=PageStatus.SUCCESS,
            method_used=ProcessingMethod.OCR,
            text=res.diacritized_text,
            language="ar",
            is_rtl=True,
            confidence=92.0,
        )
    ]

    # 1. Word DOCX
    docx_out = export_to_docx(pages, tmp_path / "diac.docx", book_title="Diacritized Test")
    assert docx_out.is_file()
    loaded = docx.Document(str(docx_out))
    docx_text = "\n".join(p.text for p in loaded.paragraphs)
    assert len(ALL_HARAKAT_RE.findall(docx_text)) >= 15
    ar_para = next(p for p in loaded.paragraphs if "الطَّالِبُ" in p.text or "كَتَبَ" in p.text)
    assert len(ar_para._p.pPr.findall(qn("w:bidi"))) == 1

    # 2. UTF-8 TXT
    txt_out = export_to_txt(pages, tmp_path / "diac.txt")
    txt_content = txt_out.read_text(encoding="utf-8")
    assert len(ALL_HARAKAT_RE.findall(txt_content)) >= 15
    assert "2026" in txt_content

    # 3. Diacritized Selectable PDF
    pdf_out = export_diacritized_pdf(pages, tmp_path / "diac.pdf", book_title="Diacritized Test")
    assert pdf_out.is_file()
    doc = pymupdf.open(str(pdf_out))
    pdf_text = doc[0].get_text("text")
    doc.close()
    assert len(ALL_HARAKAT_RE.findall(pdf_text)) >= 15
    reader = pypdf.PdfReader(str(pdf_out))
    assert len(reader.pages) == 1
    assert len(ALL_HARAKAT_RE.findall(reader.pages[0].extract_text() or "")) >= 15


def test_broad_arabic_lexicon_and_morpho_phonological_rules():
    """Verify compiled Arabic lexicon OCR fixes and morpho-phonological diacritization rules."""
    from modules.arabic_lexicon import correct_ocr_arabic_word, postprocess_ocr_arabic_text

    # 1. Verified lexicon OCR error corrections (zero false positives on genuine words)
    assert correct_ocr_arabic_word("الثالت", 85.0) == "الثالث"
    assert correct_ocr_arabic_word("صباحاء", 80.0) == "صباحا،"
    assert correct_ocr_arabic_word("المكتبه", 75.0) == "المكتبة"
    assert correct_ocr_arabic_word("آلكتاب", 80.0) == "الكتاب"
    assert correct_ocr_arabic_word("اللة", 80.0) == "الله"
    # Valid Arabic words & foreign proper nouns must remain untouched
    assert correct_ocr_arabic_word("مساء", 70.0) == "مساء"
    assert correct_ocr_arabic_word("آلات", 70.0) == "آلات"
    assert correct_ocr_arabic_word("الفقيه", 70.0) == "الفقيه"
    assert correct_ocr_arabic_word("ريكيافيك", 60.0) == "ريكيافيك"
    assert postprocess_ocr_arabic_text("و قد قال ظلام, و ل ا ريب") == "وقد قال ظلام، ولا ريب"

    # 2. Morpho-phonological diacritization accuracy (sacred الله, double proclitic وبِالـ, pronoun ـه, Form VIII التـ)
    diac = ArabicDiacritizer()
    cfg = DiacritizationConfig(enabled=True, skip_uncertain=True, confidence_threshold=0.76)

    r1 = diac.diacritize(
        "وبالمعرفة ترتقي الأمم، وبفضل الله ثم اجتهاده ينجح الطالب. الفقيه النزيه في كتابه.",
        cfg,
    )
    assert "وَبِالْمَعْرِفَةِ" in r1.diacritized_text
    assert "اللَّهِ" in r1.diacritized_text
    assert "اجْتِهَادِهِ" in r1.diacritized_text
    assert "الْفَقِيهُ" in r1.diacritized_text

    r2 = diac.diacritize("التقى الأمير والتزم بالاتفاق، وفى المدرسة عفوا والملف جاهز.", cfg)
    assert "الْتَقَى" in r2.diacritized_text
    assert "وَالْتَزَمَ" in r2.diacritized_text
    assert "بِالِاتِّفَاقِ" in r2.diacritized_text
    assert "وَفِى" in r2.diacritized_text
    assert "عَفْوًا" in r2.diacritized_text
    assert "الْمَلَف" in r2.diacritized_text

    # 3. Lexicon rescue when neural model confidence dips below threshold
    r3 = diac.diacritize("قمت بتحميل الملف ثم فتحته.", cfg)
    assert "الْمَلَفِّ" in r3.diacritized_text or "الْمَلَفّ" in r3.diacritized_text

