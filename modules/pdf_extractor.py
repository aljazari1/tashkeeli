"""Stage 2: Structure-preserving digital text extraction and mixed-page image-region discovery."""

from __future__ import annotations

import statistics
import time
from typing import Callable, List, Optional, Tuple

from PIL import Image

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

from modules.arabic_handler import (
    classify_block_type,
    clean_extracted_text,
    detect_text_language,
    is_rtl_text,
    normalize_for_dedup,
)
from modules.models import (
    BlockType,
    PageResult,
    PageStatus,
    ProcessingMethod,
    TextBlock,
)
from modules.pdf_analyzer import _get_page_image_rects, _rect_area, _rect_intersection_area


def _is_inside_any(
    bbox: Tuple[float, float, float, float],
    containers: List[Tuple[float, float, float, float]],
    threshold: float = 0.65,
) -> bool:
    area = _rect_area(bbox)
    if area <= 0:
        return False
    for c in containers:
        if _rect_intersection_area(bbox, c) / area >= threshold:
            return True
    return False


def _sort_blocks_reading_order(
    blocks: List[TextBlock],
    page_width: float,
    page_is_rtl: bool,
) -> List[TextBlock]:
    """Order blocks naturally, handling both single-column and two-column layouts.

    For RTL (Arabic) multi-column pages, reads right column before left column.
    For LTR (English) multi-column pages, reads left column before right column.
    """
    if len(blocks) <= 1 or page_width <= 0:
        return blocks

    with_bbox = [b for b in blocks if b.bbox is not None]
    without_bbox = [b for b in blocks if b.bbox is None]
    if len(with_bbox) <= 1:
        return blocks

    mid_x = page_width / 2.0
    left_col: List[TextBlock] = []
    right_col: List[TextBlock] = []
    full_width: List[TextBlock] = []

    for blk in with_bbox:
        x0, y0, x1, y1 = blk.bbox  # type: ignore[misc]
        width = x1 - x0
        if width > page_width * 0.58 or (x0 < mid_x - 15 and x1 > mid_x + 15):
            full_width.append(blk)
        elif (x0 + x1) / 2.0 < mid_x:
            left_col.append(blk)
        else:
            right_col.append(blk)

    # Detect true two-column layout: both columns have >= 2 substantial blocks overlapping vertically
    is_two_column = False
    if len(left_col) >= 2 and len(right_col) >= 2:
        l_ymin = min(b.bbox[1] for b in left_col)  # type: ignore[index]
        l_ymax = max(b.bbox[3] for b in left_col)  # type: ignore[index]
        r_ymin = min(b.bbox[1] for b in right_col)  # type: ignore[index]
        r_ymax = max(b.bbox[3] for b in right_col)  # type: ignore[index]
        overlap_y = max(0.0, min(l_ymax, r_ymax) - max(l_ymin, r_ymin))
        min_span = min(l_ymax - l_ymin, r_ymax - r_ymin)
        if min_span > 40 and overlap_y / min_span >= 0.35:
            is_two_column = True

    if not is_two_column:
        # Standard single-column sort: top-to-bottom, tie-break by RTL/LTR horizontal edge
        if page_is_rtl:
            ordered = sorted(with_bbox, key=lambda b: (round(b.bbox[1] / 6.0), -b.bbox[2]))  # type: ignore[index]
        else:
            ordered = sorted(with_bbox, key=lambda b: (round(b.bbox[1] / 6.0), b.bbox[0]))  # type: ignore[index]
        return ordered + without_bbox

    # Two-column layout: split full-width headers/footers above & below the column band
    col_top = min(b.bbox[1] for b in left_col + right_col)  # type: ignore[index]
    col_bottom = max(b.bbox[3] for b in left_col + right_col)  # type: ignore[index]

    top_full = sorted(
        [b for b in full_width if b.bbox[3] <= col_top + 20],  # type: ignore[index]
        key=lambda b: b.bbox[1],  # type: ignore[index]
    )
    mid_full = sorted(
        [b for b in full_width if b.bbox[3] > col_top + 20 and b.bbox[1] < col_bottom - 20],  # type: ignore[index]
        key=lambda b: b.bbox[1],  # type: ignore[index]
    )
    bottom_full = sorted(
        [b for b in full_width if b.bbox[1] >= col_bottom - 20],  # type: ignore[index]
        key=lambda b: b.bbox[1],  # type: ignore[index]
    )

    left_sorted = sorted(left_col, key=lambda b: b.bbox[1])  # type: ignore[index]
    right_sorted = sorted(right_col, key=lambda b: b.bbox[1])  # type: ignore[index]

    if page_is_rtl:
        ordered = top_full + right_sorted + mid_full + left_sorted + bottom_full
    else:
        ordered = top_full + left_sorted + mid_full + right_sorted + bottom_full

    return ordered + without_bbox


def _extract_tables_from_page(page: "pymupdf.Page") -> Tuple[List[TextBlock], List[Tuple[float, float, float, float]]]:
    """Detect structured tables on a digital PDF page using PyMuPDF table finder."""
    table_blocks: List[TextBlock] = []
    table_bboxes: List[Tuple[float, float, float, float]] = []

    try:
        finder = page.find_tables()
        tables = getattr(finder, "tables", []) or []
    except Exception:
        return table_blocks, table_bboxes

    for tbl in tables:
        try:
            raw_rows = tbl.extract()
            if not raw_rows or len(raw_rows) < 2:
                continue
            cleaned_rows: List[List[str]] = []
            non_empty_cells = 0
            for row in raw_rows:
                cleaned_row = [clean_extracted_text(str(cell or "")) for cell in row]
                non_empty_cells += sum(1 for c in cleaned_row if c)
                cleaned_rows.append(cleaned_row)

            # Avoid false positive 1-column boxes that are just framed paragraphs
            col_count = max((len(r) for r in cleaned_rows), default=0)
            if col_count < 2 or non_empty_cells < 3:
                continue

            bbox = tuple(float(v) for v in tbl.bbox)
            table_bboxes.append(bbox)  # type: ignore[arg-type]

            flat_text = "\n".join(" | ".join(r) for r in cleaned_rows if any(r))
            lang = detect_text_language(flat_text)
            table_blocks.append(
                TextBlock(
                    block_type=BlockType.TABLE,
                    text=flat_text,
                    bbox=bbox,  # type: ignore[arg-type]
                    language=lang,
                    is_rtl=is_rtl_text(flat_text),
                    rows=cleaned_rows,
                    source="digital",
                )
            )
        except Exception:
            continue

    return table_blocks, table_bboxes


def extract_digital_blocks(page: "pymupdf.Page") -> Tuple[List[TextBlock], List[Tuple[float, float, float, float]]]:
    """Extract structured digital TextBlocks and their bounding boxes from a PDF page."""
    rect = page.rect
    page_height = float(rect.height) or 1.0
    page_width = float(rect.width) or 1.0

    # 1. Extract genuine tables first so their text is not duplicated as stray paragraphs
    table_blocks, table_bboxes = _extract_tables_from_page(page)

    # 2. Extract structured text dictionary
    text_dict = page.get_text("dict")
    raw_blocks = text_dict.get("blocks", [])

    # First pass: collect span font sizes to determine median body font size
    span_sizes: List[float] = []
    for b in raw_blocks:
        if b.get("type") != 0:
            continue
        for line in b.get("lines", []):
            for span in line.get("spans", []):
                stext = str(span.get("text", "")).strip()
                if stext:
                    sz = float(span.get("size", 0.0))
                    if sz > 0:
                        span_sizes.extend([sz] * min(len(stext), 40))

    median_size = statistics.median(span_sizes) if span_sizes else None

    extracted_blocks: List[TextBlock] = list(table_blocks)
    occupied_bboxes: List[Tuple[float, float, float, float]] = list(table_bboxes)

    for b in raw_blocks:
        if b.get("type") != 0:
            continue
        bbox_raw = b.get("bbox")
        if not bbox_raw or len(bbox_raw) != 4:
            continue
        bbox = (float(bbox_raw[0]), float(bbox_raw[1]), float(bbox_raw[2]), float(bbox_raw[3]))

        # Skip text blocks already captured inside a table
        if table_bboxes and _is_inside_any(bbox, table_bboxes, threshold=0.6):
            continue

        line_texts: List[str] = []
        block_sizes: List[float] = []
        bold_chars = 0
        total_chars = 0

        for line in b.get("lines", []):
            parts: List[str] = []
            for span in line.get("spans", []):
                txt = str(span.get("text", ""))
                if not txt:
                    continue
                parts.append(txt)
                stripped = txt.strip()
                if stripped:
                    n = len(stripped)
                    total_chars += n
                    sz = float(span.get("size", 0.0))
                    if sz > 0:
                        block_sizes.append(sz)
                    flags = int(span.get("flags", 0))
                    font_name = str(span.get("font", "")).lower()
                    # PyMuPDF bold flag bit 4 (16) or bold in font name
                    if (flags & 16) or ("bold" in font_name) or ("black" in font_name):
                        bold_chars += n

            line_str = "".join(parts).strip()
            if line_str:
                line_texts.append(line_str)

        raw_block_text = "\n".join(line_texts)
        cleaned_text = clean_extracted_text(raw_block_text)
        if not cleaned_text:
            continue

        avg_size = statistics.mean(block_sizes) if block_sizes else None
        is_bold = (bold_chars / total_chars) >= 0.6 if total_chars > 0 else False
        y_center_ratio = ((bbox[1] + bbox[3]) / 2.0) / page_height

        block_type = classify_block_type(
            cleaned_text,
            font_size=avg_size,
            median_font_size=median_size,
            is_bold=is_bold,
            y_center_ratio=y_center_ratio,
        )
        lang = detect_text_language(cleaned_text)
        rtl = is_rtl_text(cleaned_text)

        extracted_blocks.append(
            TextBlock(
                block_type=block_type,
                text=cleaned_text,
                bbox=bbox,
                language=lang,
                is_rtl=rtl,
                font_size=round(avg_size, 2) if avg_size else None,
                is_bold=is_bold,
                source="digital",
            )
        )
        occupied_bboxes.append(bbox)

    # Determine page direction from combined text before sorting columns
    combined = "\n".join(b.text for b in extracted_blocks)
    page_is_rtl = is_rtl_text(combined)
    ordered_blocks = _sort_blocks_reading_order(extracted_blocks, page_width, page_is_rtl)
    return ordered_blocks, occupied_bboxes


def find_uncovered_image_regions(
    page: "pymupdf.Page",
    text_bboxes: List[Tuple[float, float, float, float]],
) -> List[Tuple[float, float, float, float]]:
    """Return image bounding boxes on a mixed page that are NOT covered by digital text."""
    rect = page.rect
    page_box = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
    page_area = _rect_area(page_box)
    if page_area <= 0:
        return []

    image_rects = _get_page_image_rects(page)
    candidates: List[Tuple[float, float, float, float]] = []

    for r in image_rects:
        # Clip to page bounds
        cr = (
            max(page_box[0], r[0]),
            max(page_box[1], r[1]),
            min(page_box[2], r[2]),
            min(page_box[3], r[3]),
        )
        area = _rect_area(cr)
        w = cr[2] - cr[0]
        h = cr[3] - cr[1]
        if area / page_area < 0.03 or w < 60 or h < 30:
            continue

        overlap = sum(_rect_intersection_area(cr, tb) for tb in text_bboxes)
        if area > 0 and (overlap / area) >= 0.20:
            # Already covered by digital text -> skip to avoid duplicate extraction
            continue

        # Deduplicate overlapping image rects
        if any(_rect_intersection_area(cr, existing) / area > 0.75 for existing in candidates):
            continue
        candidates.append(cr)

    return sorted(candidates, key=lambda r: (r[1], r[0]))


def render_page_region_to_pil(
    page: "pymupdf.Page",
    dpi: int = 300,
    clip_bbox: Optional[Tuple[float, float, float, float]] = None,
) -> Image.Image:
    """Render a PDF page (or clipped region) to an RGB Pillow image at the requested DPI."""
    zoom = dpi / 72.0
    matrix = pymupdf.Matrix(zoom, zoom)
    clip = pymupdf.Rect(*clip_bbox) if clip_bbox is not None else None
    pix = page.get_pixmap(matrix=matrix, clip=clip, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    return img


def extract_digital_page(page: "pymupdf.Page", page_number: int) -> PageResult:
    """Perform pure Stage 2 digital extraction for a clean digital PDF page."""
    t0 = time.perf_counter()
    blocks, _ = extract_digital_blocks(page)
    full_text = "\n\n".join(b.text for b in blocks if b.text).strip()
    lang = detect_text_language(full_text)
    rtl = is_rtl_text(full_text)
    elapsed = round(time.perf_counter() - t0, 3)

    if not full_text:
        return PageResult(
            page_number=page_number,
            status=PageStatus.BLANK,
            method_used=ProcessingMethod.SKIPPED_BLANK,
            text="",
            blocks=[],
            language="unknown",
            is_rtl=False,
            confidence=100.0,
            processing_time_sec=elapsed,
        )

    return PageResult(
        page_number=page_number,
        status=PageStatus.SUCCESS,
        method_used=ProcessingMethod.DIGITAL_EXTRACT,
        text=full_text,
        blocks=blocks,
        language=lang,
        is_rtl=rtl,
        confidence=100.0,
        processing_time_sec=elapsed,
    )


def extract_hybrid_page(
    page: "pymupdf.Page",
    page_number: int,
    ocr_region_fn: Callable[[Image.Image], Tuple[List[TextBlock], float, List[str]]],
    dpi: int = 300,
) -> PageResult:
    """Extract digital text AND run OCR only on uncovered image regions without duplicating text."""
    t0 = time.perf_counter()
    digital_blocks, text_bboxes = extract_digital_blocks(page)
    existing_keys = {normalize_for_dedup(b.text) for b in digital_blocks if b.text}

    uncovered_regions = find_uncovered_image_regions(page, text_bboxes)
    ocr_blocks: List[TextBlock] = []
    ocr_confidences: List[float] = []
    warnings: List[str] = []

    for region_bbox in uncovered_regions:
        try:
            crop_img = render_page_region_to_pil(page, dpi=dpi, clip_bbox=region_bbox)
            region_blocks, region_conf, region_warnings = ocr_region_fn(crop_img)
            warnings.extend(region_warnings)

            kept_any = False
            for rb in region_blocks:
                key = normalize_for_dedup(rb.text)
                if not key or len(key) < 3:
                    continue
                # Suppress duplicate text already extracted from the digital layer
                if any(key in ek or ek in key for ek in existing_keys if len(ek) >= 4):
                    continue
                existing_keys.add(key)
                # Map OCR block bbox roughly to the region bbox in PDF coordinates for reading order
                rb.bbox = region_bbox
                rb.source = "ocr"
                ocr_blocks.append(rb)
                kept_any = True

            if kept_any and region_conf > 0:
                ocr_confidences.append(region_conf)
        except Exception as exc:
            warnings.append(f"تعذر تشغيل OCR على منطقة مصورة في الصفحة {page_number}: {exc}")

    all_blocks = digital_blocks + ocr_blocks
    combined_preview = "\n".join(b.text for b in all_blocks)
    page_is_rtl = is_rtl_text(combined_preview)
    ordered_blocks = _sort_blocks_reading_order(all_blocks, float(page.rect.width), page_is_rtl)

    full_text = "\n\n".join(b.text for b in ordered_blocks if b.text).strip()
    lang = detect_text_language(full_text)
    rtl = is_rtl_text(full_text)

    if ocr_confidences:
        # Weighted blend: digital text is 100%, OCR regions contribute their confidence
        avg_ocr_conf = sum(ocr_confidences) / len(ocr_confidences)
        confidence = round((100.0 * max(1, len(digital_blocks)) + avg_ocr_conf * len(ocr_blocks)) / max(1, len(ordered_blocks)), 1)
    else:
        confidence = 100.0

    status = PageStatus.SUCCESS
    if ocr_confidences and min(ocr_confidences) < 60.0:
        status = PageStatus.NEEDS_REVIEW
        warnings.append("إحدى المناطق المصورة ذات دقة تعرف منخفضة وتحتاج مراجعة.")

    return PageResult(
        page_number=page_number,
        status=status,
        method_used=ProcessingMethod.HYBRID if ocr_blocks else ProcessingMethod.DIGITAL_EXTRACT,
        text=full_text,
        blocks=ordered_blocks,
        language=lang,
        is_rtl=rtl,
        confidence=confidence,
        warnings=warnings,
        processing_time_sec=round(time.perf_counter() - t0, 3),
    )
