"""Stage 1: Smart PDF inspection to classify pages before running OCR."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

import config
from modules.arabic_handler import (
    compute_readability_metrics,
    count_script_characters,
    detect_tesseract_language,
)
from modules.models import BookAnalysis, PageAnalysis, PageType, ProcessingMethod


def _rect_area(rect: Tuple[float, float, float, float]) -> float:
    x0, y0, x1, y1 = rect
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def _rect_intersection_area(
    a: Tuple[float, float, float, float],
    b: Tuple[float, float, float, float],
) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    return max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)


def _estimate_union_coverage(
    rects: List[Tuple[float, float, float, float]],
    page_rect: Tuple[float, float, float, float],
) -> float:
    """Compute approximate union area fraction of rectangles inside page_rect."""
    page_area = _rect_area(page_rect)
    if page_area <= 0 or not rects:
        return 0.0

    clipped: List[Tuple[float, float, float, float]] = []
    for r in rects:
        x0 = max(page_rect[0], r[0])
        y0 = max(page_rect[1], r[1])
        x1 = min(page_rect[2], r[2])
        y1 = min(page_rect[3], r[3])
        if x1 > x0 and y1 > y0:
            clipped.append((x0, y0, x1, y1))

    if not clipped:
        return 0.0

    # Exact 1D sweep-line union of axis-aligned rectangles
    xs = sorted({x for r in clipped for x in (r[0], r[2])})
    union_area = 0.0
    for i in range(len(xs) - 1):
        x_left, x_right = xs[i], xs[i + 1]
        dx = x_right - x_left
        if dx <= 0:
            continue
        ys = sorted((r[1], r[3]) for r in clipped if r[0] <= x_left and r[2] >= x_right)
        if not ys:
            continue
        merged_y = 0.0
        cur_start, cur_end = ys[0]
        for y0, y1 in ys[1:]:
            if y0 <= cur_end:
                cur_end = max(cur_end, y1)
            else:
                merged_y += cur_end - cur_start
                cur_start, cur_end = y0, y1
        merged_y += cur_end - cur_start
        union_area += dx * merged_y

    return min(1.0, union_area / page_area)


def _get_page_image_rects(page: "pymupdf.Page") -> List[Tuple[float, float, float, float]]:
    """Collect bounding boxes of rendered images on a page."""
    rects: List[Tuple[float, float, float, float]] = []
    try:
        img_infos = page.get_image_info(xrefs=False)
        for info in img_infos:
            bbox = info.get("bbox")
            if bbox and len(bbox) == 4:
                r = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
                if _rect_area(r) > 16.0:
                    rects.append(r)
    except Exception:
        pass

    if not rects:
        try:
            for img in page.get_images(full=True):
                xref = img[0]
                for rect in page.get_image_rects(xref):
                    r = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
                    if _rect_area(r) > 16.0:
                        rects.append(r)
        except Exception:
            pass
    return rects


def _has_uncovered_significant_images(
    image_rects: List[Tuple[float, float, float, float]],
    text_rects: List[Tuple[float, float, float, float]],
    page_area: float,
) -> bool:
    """Return True if there is a meaningful image region NOT already covered by digital text.

    This distinguishes true mixed pages (digital text + scanned figure/table) from
    already-OCR'd searchable PDFs (full-page image with invisible text overlay).
    """
    if not image_rects or page_area <= 0:
        return False

    for img_r in image_rects:
        img_area = _rect_area(img_r)
        if img_area / page_area < 0.04:
            continue
        w = img_r[2] - img_r[0]
        h = img_r[3] - img_r[1]
        if w < 60 or h < 30:
            continue

        # Measure how much of this image is overlapped by digital text blocks
        covered_area = 0.0
        for txt_r in text_rects:
            covered_area += _rect_intersection_area(img_r, txt_r)
        overlap_ratio = min(1.0, covered_area / img_area) if img_area > 0 else 0.0

        # If less than 15% of this substantial image has digital text on top,
        # it likely contains separate scanned content that may need OCR.
        if overlap_ratio < 0.15:
            return True

    return False


def analyze_page(page: "pymupdf.Page", page_number: int) -> PageAnalysis:
    """Inspect a single PDF page and recommend the optimal extraction strategy."""
    rect = page.rect
    page_box = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
    page_area = _rect_area(page_box)

    raw_text = page.get_text("text") or ""
    total_chars, readable_chars, readability_ratio, has_broken_encoding = compute_readability_metrics(raw_text)

    image_rects = _get_page_image_rects(page)
    image_count = len(image_rects)
    image_coverage = round(_estimate_union_coverage(image_rects, page_box), 3)

    # Collect text block bboxes to test overlap with images
    text_rects: List[Tuple[float, float, float, float]] = []
    try:
        for blk in page.get_text("blocks"):
            # blk = (x0, y0, x1, y1, text, block_no, block_type); block_type 0 == text
            if len(blk) >= 7 and blk[6] == 0 and str(blk[4]).strip():
                text_rects.append((float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3])))
    except Exception:
        pass

    detected_lang = detect_tesseract_language(raw_text) if not has_broken_encoding else "unknown"
    notes: List[str] = []

    # Check vector drawings only when there's almost no text and no raster images
    drawing_count = 0
    if readable_chars < config.MIN_DIGITAL_CHARS_PER_PAGE and image_count == 0:
        try:
            drawing_count = len(page.get_drawings())
        except Exception:
            drawing_count = 0

    if has_broken_encoding:
        page_type = PageType.SCANNED
        method = ProcessingMethod.OCR
        notes.append("تم اكتشاف ترميز خطوط تالف؛ تتطلب الصفحة OCR / Broken font encoding detected; OCR needed.")
    elif readable_chars >= config.MIN_DIGITAL_CHARS_PER_PAGE:
        # Digital text exists and is readable. Check whether it is already an OCR'd full-page scan
        # or a genuine mixed page with separate image regions.
        is_full_page_ocr_layer = image_coverage >= 0.80 and readable_chars >= 60 and len(text_rects) >= 1
        if is_full_page_ocr_layer:
            page_type = PageType.DIGITAL
            method = ProcessingMethod.DIGITAL_EXTRACT
            notes.append(
                "الصفحة تحتوي بالفعل على طبقة نصية رقمية سليمة فوق الصورة / "
                "Page already contains a clean searchable text layer."
            )
        elif image_coverage >= config.IMAGE_COVERAGE_MIXED_THRESHOLD and _has_uncovered_significant_images(
            image_rects, text_rects, page_area
        ):
            page_type = PageType.MIXED
            method = ProcessingMethod.HYBRID
            notes.append(
                "صفحة مختلطة (نص رقمي + مناطق مصورة مستقلة) / "
                "Mixed page (digital text + separate image regions)."
            )
        else:
            page_type = PageType.DIGITAL
            method = ProcessingMethod.DIGITAL_EXTRACT
    else:
        if image_count > 0:
            page_type = PageType.SCANNED
            method = ProcessingMethod.OCR
            notes.append("صفحة مصورة تحتاج إلى OCR / Scanned image page requiring OCR.")
        elif drawing_count >= 40:
            page_type = PageType.SCANNED
            method = ProcessingMethod.OCR
            notes.append("نص مرسوم كمنحنيات متجهة يحتاج إلى OCR / Outlined vector content requiring OCR.")
        elif readable_chars > 0:
            # Short digital page (e.g., cover or chapter title with < 25 chars and no images)
            page_type = PageType.DIGITAL
            method = ProcessingMethod.DIGITAL_EXTRACT
            notes.append("صفحة نصية قصيرة (عنوان أو غلاف) / Short digital text page.")
        else:
            page_type = PageType.BLANK
            method = ProcessingMethod.SKIPPED_BLANK
            notes.append("صفحة فارغة / Blank page.")

    return PageAnalysis(
        page_number=page_number,
        page_type=page_type,
        char_count=total_chars,
        readable_char_count=readable_chars,
        readability_ratio=readability_ratio,
        image_count=image_count,
        image_coverage=image_coverage,
        width=round(rect.width, 1),
        height=round(rect.height, 1),
        detected_language=detected_lang,
        has_broken_encoding=has_broken_encoding,
        recommended_method=method,
        notes=notes,
    )


def analyze_pdf(pdf_path: Path | str, password: Optional[str] = None) -> BookAnalysis:
    """Analyze a PDF document without modifying it or executing embedded scripts.

    Detects corruption, encryption, page types (digital/scanned/mixed/blank),
    and dominant document language.
    """
    path = Path(pdf_path)
    if not path.exists() or not path.is_file():
        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=0,
            is_corrupted=True,
            book_category="error",
            error_message="الملف غير موجود أو تعذر الوصول إليه. / File not found or inaccessible.",
        )

    file_size = path.stat().st_size
    if file_size == 0:
        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=0,
            is_corrupted=True,
            book_category="error",
            error_message="الملف فارغ (0 بايت). / File is empty (0 bytes).",
        )

    # Quick magic-header sanity check (allow leading whitespace/BOM up to 1024 bytes per PDF spec)
    try:
        with open(path, "rb") as f:
            head = f.read(1024)
        if b"%PDF-" not in head:
            return BookAnalysis(
                file_name=path.name,
                file_size_bytes=file_size,
                is_corrupted=True,
                book_category="error",
                error_message="الملف ليس مستند PDF صالحاً أو أنه تالف. / File is not a valid PDF document.",
            )
    except OSError as exc:
        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=file_size,
            is_corrupted=True,
            book_category="error",
            error_message=f"تعذر قراءة الملف: {exc} / Unable to read file: {exc}",
        )

    doc = None
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:
        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=file_size,
            is_corrupted=True,
            book_category="error",
            error_message=(
                f"ملف PDF تالف أو غير مدعوم ولا يمكن فتحه ({exc}). / "
                f"Corrupted or unreadable PDF file ({exc})."
            ),
        )

    try:
        is_encrypted = bool(doc.is_encrypted)
        if doc.needs_pass:
            if not password:
                return BookAnalysis(
                    file_name=path.name,
                    file_size_bytes=file_size,
                    page_count=0,
                    is_encrypted=True,
                    needs_password=True,
                    book_category="error",
                    error_message=(
                        "هذا الملف محمي بكلمة مرور. الرجاء إدخال كلمة المرور للمتابعة. / "
                        "This PDF is password-protected. Please enter the password to proceed."
                    ),
                )
            auth_ok = bool(doc.authenticate(password))
            if not auth_ok:
                return BookAnalysis(
                    file_name=path.name,
                    file_size_bytes=file_size,
                    page_count=0,
                    is_encrypted=True,
                    needs_password=True,
                    book_category="error",
                    error_message=(
                        "كلمة المرور غير صحيحة. تأكد من الكلمة وحاول مرة أخرى. / "
                        "Incorrect PDF password. Please verify and try again."
                    ),
                )

        page_count = len(doc)
        if page_count == 0:
            return BookAnalysis(
                file_name=path.name,
                file_size_bytes=file_size,
                page_count=0,
                is_encrypted=is_encrypted,
                book_category="empty",
                error_message="ملف PDF لا يحتوي على أي صفحات. / PDF contains zero pages.",
            )

        pages_analysis: List[PageAnalysis] = []
        digital_pages = 0
        scanned_pages = 0
        mixed_pages = 0
        blank_pages = 0
        error_pages = 0
        total_ar = 0
        total_en = 0
        warnings: List[str] = []

        for idx in range(page_count):
            page_no = idx + 1
            try:
                page = doc.load_page(idx)
                pa = analyze_page(page, page_no)
                pages_analysis.append(pa)

                if pa.page_type == PageType.DIGITAL:
                    digital_pages += 1
                elif pa.page_type == PageType.SCANNED:
                    scanned_pages += 1
                elif pa.page_type == PageType.MIXED:
                    mixed_pages += 1
                elif pa.page_type == PageType.BLANK:
                    blank_pages += 1

                # Sample script statistics from clean digital text
                if not pa.has_broken_encoding and pa.readable_char_count > 0:
                    ar, en, _ = count_script_characters(page.get_text("text") or "")
                    total_ar += ar
                    total_en += en
            except Exception as exc:
                error_pages += 1
                pages_analysis.append(
                    PageAnalysis(
                        page_number=page_no,
                        page_type=PageType.ERROR,
                        recommended_method=ProcessingMethod.FAILED,
                        notes=[f"فشل تحليل الصفحة: {exc}"],
                    )
                )
                warnings.append(f"تعذر تحليل الصفحة {page_no}: {exc}")

        # Determine dominant detected language from digital text (if any)
        detected_language = "unknown"
        if total_ar + total_en > 0:
            ar_ratio = total_ar / (total_ar + total_en)
            en_ratio = total_en / (total_ar + total_en)
            if total_ar >= 5 and total_en >= 5 and ar_ratio >= 0.15 and en_ratio >= 0.15:
                detected_language = "ara+eng"
            elif ar_ratio >= 0.5:
                detected_language = "ara"
            else:
                detected_language = "eng"

        # Overall book category
        content_pages = digital_pages + scanned_pages + mixed_pages
        if content_pages == 0:
            book_category = "empty"
            warnings.append(
                "لم يتم العثور على نص أو صور قابلة للمعالجة في هذا الملف. / "
                "No extractable text or processable images were found in this PDF."
            )
        elif scanned_pages == content_pages:
            book_category = "scanned"
        elif digital_pages == content_pages:
            book_category = "digital"
        else:
            book_category = "mixed"

        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=file_size,
            page_count=page_count,
            is_encrypted=is_encrypted,
            needs_password=False,
            is_corrupted=False,
            digital_pages=digital_pages,
            scanned_pages=scanned_pages,
            mixed_pages=mixed_pages,
            blank_pages=blank_pages,
            error_pages=error_pages,
            detected_language=detected_language,
            book_category=book_category,
            pages=pages_analysis,
            warnings=warnings,
        )
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass
