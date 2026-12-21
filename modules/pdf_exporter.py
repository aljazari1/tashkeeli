"""Searchable PDF exporter using OCRmyPDF with verified text-layer checks and safe fallback."""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import ocrmypdf
import pytesseract
from pypdf import PdfReader, PdfWriter

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

import config
from modules.arabic_handler import compute_readability_metrics
from modules.models import BookAnalysis, PageType
from modules.ocr_engine import check_tesseract_environment


@dataclass
class SearchablePDFVerification:
    """Verification metrics proving that the exported PDF has selectable, searchable text."""

    exists: bool
    page_count: int = 0
    pages_with_text: int = 0
    total_readable_chars: int = 0
    is_searchable: bool = False
    engine_used: str = "unknown"
    warnings: List[str] = field(default_factory=list)


def verify_searchable_pdf(pdf_path: Path | str, engine_used: str = "ocrmypdf") -> SearchablePDFVerification:
    """Inspect a generated PDF with PyMuPDF and pypdf to confirm selectable text exists."""
    path = Path(pdf_path)
    if not path.exists() or path.stat().st_size == 0:
        return SearchablePDFVerification(
            exists=False,
            engine_used=engine_used,
            warnings=["ملف PDF الناتج غير موجود أو فارغ."],
        )

    pages_with_text = 0
    total_readable = 0
    page_count = 0
    warnings: List[str] = []

    doc = pymupdf.open(str(path))
    try:
        page_count = len(doc)
        for i in range(page_count):
            txt = doc.load_page(i).get_text("text") or ""
            _, readable, _, broken = compute_readability_metrics(txt)
            if readable >= 3 and not broken:
                pages_with_text += 1
                total_readable += readable
    finally:
        doc.close()

    # Cross-check compatibility with pypdf reader
    try:
        reader = PdfReader(str(path))
        if len(reader.pages) != page_count:
            warnings.append("تفاوت بسيط في عدد الصفحات عند التحقق عبر pypdf.")
    except Exception as exc:
        warnings.append(f"ملاحظة توافقية من pypdf: {exc}")

    return SearchablePDFVerification(
        exists=True,
        page_count=page_count,
        pages_with_text=pages_with_text,
        total_readable_chars=total_readable,
        is_searchable=(total_readable >= 3),
        engine_used=engine_used,
        warnings=warnings,
    )


def _create_decrypted_temp_pdf(source_pdf: Path, password: str, temp_dir: Path) -> Path:
    """Write a temporary unlocked copy of an authorized password-protected PDF for OCRmyPDF."""
    unlocked = temp_dir / f"unlocked_{source_pdf.name}"
    doc = pymupdf.open(str(source_pdf))
    try:
        if doc.needs_pass and not doc.authenticate(password):
            raise PermissionError("كلمة مرور PDF غير صحيحة. / Incorrect PDF password.")
        doc.save(str(unlocked), deflate=True)
    finally:
        doc.close()
    return unlocked


def _copy_digital_pdf_preserving_metadata(source_pdf: Path, dest_pdf: Path, password: Optional[str]) -> Path:
    """Copy an already-digital PDF cleanly using pypdf without re-rasterizing original pages."""
    reader = PdfReader(str(source_pdf))
    if reader.is_encrypted:
        if not password or reader.decrypt(password) == 0:
            raise PermissionError("كلمة مرور PDF غير صحيحة. / Incorrect PDF password.")
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.add_metadata(
        {
            "/Producer": f"{config.APP_NAME} {config.APP_VERSION}",
            "/Creator": config.APP_NAME,
        }
    )
    with open(dest_pdf, "wb") as f:
        writer.write(f)
    return dest_pdf


def _fallback_tesseract_sandwich_pdf(
    source_pdf: Path,
    dest_pdf: Path,
    language: str,
    analysis: Optional[BookAnalysis],
    dpi: int,
    force_ocr: bool,
    tessdata_dir: Optional[str],
    password: Optional[str] = None,
) -> Path:
    """Fallback searchable PDF builder preserving original digital pages & overlaying invisible OCR text."""
    src_doc = pymupdf.open(str(source_pdf))
    out_doc = pymupdf.open()

    tess_cfg_parts = ["--oem 3", "--psm 3"]
    if tessdata_dir:
        tess_cfg_parts.append(f'--tessdata-dir "{tessdata_dir}"')
    tess_cfg = " ".join(tess_cfg_parts)

    try:
        if src_doc.needs_pass:
            if not password or not src_doc.authenticate(password):
                raise PermissionError("كلمة مرور PDF غير صحيحة. / Incorrect PDF password.")

        analysis_map = {p.page_number: p for p in analysis.pages} if analysis else {}

        for idx in range(len(src_doc)):
            page_no = idx + 1
            pa = analysis_map.get(page_no)
            keep_original = (
                not force_ocr
                and pa is not None
                and pa.page_type in {PageType.DIGITAL, PageType.BLANK}
                and not pa.has_broken_encoding
            )
            if keep_original:
                out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
                continue

            page = src_doc.load_page(idx)
            zoom = dpi / 72.0
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            from PIL import Image

            pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            try:
                pdf_bytes = pytesseract.image_to_pdf_or_hocr(
                    pil_img,
                    lang=language,
                    config=tess_cfg,
                    extension="pdf",
                    timeout=90,
                )
                page_pdf = pymupdf.open(stream=pdf_bytes, filetype="pdf")
                try:
                    out_doc.insert_pdf(page_pdf)
                finally:
                    page_pdf.close()
            except Exception:
                # Never drop a page: fall back to preserving the original page untouched
                out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)

        out_doc.save(str(dest_pdf), deflate=True, garbage=3)
    finally:
        out_doc.close()
        src_doc.close()

    return dest_pdf


def export_searchable_pdf(
    source_pdf: Path | str,
    output_path: Path | str,
    language: str = "ara+eng",
    analysis: Optional[BookAnalysis] = None,
    quality: str = "balanced",
    enable_deskew: bool = True,
    force_ocr: bool = False,
    password: Optional[str] = None,
    jobs: int = 1,
    temp_dir: Optional[Path] = None,
) -> SearchablePDFVerification:
    """Produce a searchable PDF keeping original page imagery intact with an invisible text layer.

    Uses OCRmyPDF as the primary engine, verifying language compatibility and selectable text
    extraction on the output file. Falls back cleanly to Tesseract sandwich PDF if needed.
    """
    src = Path(source_pdf)
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Fast path: if the book is already 100% clean digital text and force_ocr is False,
    # preserve original crisp vector PDF without rasterizing or degrading quality!
    if (
        analysis is not None
        and not force_ocr
        and analysis.scanned_pages == 0
        and analysis.mixed_pages == 0
        and analysis.digital_pages > 0
        and not any(p.has_broken_encoding for p in analysis.pages)
    ):
        _copy_digital_pdf_preserving_metadata(src, dest, password=password)
        return verify_searchable_pdf(dest, engine_used="digital_preserve")

    # Verify Tesseract & language availability before invoking OCRmyPDF
    env = check_tesseract_environment()
    if not env.installed:
        raise RuntimeError(env.error_message or "Tesseract OCR is not installed.")

    # Resolve language string safely
    resolved_lang = language if language != "auto" else (
        analysis.detected_language
        if (analysis and analysis.detected_language in {"ara", "eng", "ara+eng"})
        else "ara+eng"
    )
    requested = [part.strip() for part in resolved_lang.split("+") if part.strip()]
    missing = [part for part in requested if part not in env.available_languages]
    if missing:
        raise RuntimeError(
            f"تعذر إنشاء PDF قابل للبحث لأن ملفات اللغة غير متوفرة في Tesseract: {', '.join(missing)}. / "
            f"Missing Tesseract language pack(s) for searchable PDF: {', '.join(missing)}."
        )

    if env.tessdata_dir:
        os.environ["TESSDATA_PREFIX"] = env.tessdata_dir

    preset = config.QUALITY_PRESETS.get(quality, config.QUALITY_PRESETS["balanced"])
    has_broken_encoding = bool(analysis and any(p.has_broken_encoding for p in analysis.pages))
    has_mixed_pages = bool(analysis and analysis.mixed_pages > 0)
    page_count = analysis.page_count if analysis else 0
    # Use multi-core parallelism for OCRmyPDF so 200+ page books complete quickly
    effective_jobs = max(int(jobs), min(8, os.cpu_count() or 2))
    # On very large books (>40 pages) in fast/balanced mode, skip OCRmyPDF's extra leptonica deskew pass
    # to cut searchable-PDF build time dramatically while preserving crisp image alignment.
    use_ocrmypdf_deskew = enable_deskew and (quality == "high" or page_count <= 40)

    # Prepare decrypted working copy if needed (isolated temp dir, cleaned up right after)
    local_tmp = Path(tempfile.mkdtemp(prefix="pdfexp_", dir=str(temp_dir or config.TEMP_ROOT_DIR)))
    try:
        working_src = src
        if password and analysis and analysis.is_encrypted:
            working_src = _create_decrypted_temp_pdf(src, password, local_tmp)

        # Configure OCRmyPDF safely:
        # - optimize=0 preserves original image quality and avoids optional pngquant/jbig2 dependencies
        # - output_type='pdf' avoids Ghostscript PDF/A failures while preserving original imagery
        # - pdf_renderer='auto' selects fpdf2/hocr in OCRmyPDF 17+, preserving logical-order Arabic words
        #   (unlike 'sandwich' which reverses Arabic character order in PDF text streams).
        ocrmypdf_kwargs = {
            "language": requested,
            "output_type": "pdf",
            "optimize": 0,
            "jobs": effective_jobs,
            "progress_bar": False,
            "pdf_renderer": "auto",
        }

        if force_ocr or has_broken_encoding:
            ocrmypdf_kwargs["force_ocr"] = True
            if use_ocrmypdf_deskew:
                ocrmypdf_kwargs["deskew"] = True
        elif has_mixed_pages:
            # redo_ocr keeps vector/digital text and adds invisible OCR on image areas where needed
            ocrmypdf_kwargs["redo_ocr"] = True
        else:
            # skip_text preserves digital pages untouched and OCRs scanned pages
            ocrmypdf_kwargs["skip_text"] = True
            if use_ocrmypdf_deskew:
                ocrmypdf_kwargs["deskew"] = True

        ocrmypdf_error: Optional[str] = None
        try:
            ocrmypdf.ocr(str(working_src), str(dest), **ocrmypdf_kwargs)
            verification = verify_searchable_pdf(dest, engine_used="ocrmypdf")
            # Confirm searchable text actually exists when pages are non-blank
            expected_text = analysis is None or (
                analysis.digital_pages + analysis.scanned_pages + analysis.mixed_pages > 0
            )
            if verification.exists and (verification.is_searchable or not expected_text):
                return verification
            ocrmypdf_error = "OCRmyPDF produced a PDF without verifiable selectable text."
        except ocrmypdf.exceptions.PriorOcrFoundError:
            shutil.copy2(str(working_src), str(dest))
            return verify_searchable_pdf(dest, engine_used="ocrmypdf_existing_text")
        except Exception as exc:
            ocrmypdf_error = str(exc)

        # Retry OCRmyPDF once with skip_text + auto renderer if redo_ocr/sandwich failed
        try:
            retry_kwargs = {
                "language": requested,
                "output_type": "pdf",
                "optimize": 0,
                "jobs": max(1, int(jobs)),
                "progress_bar": False,
                "skip_text": not (force_ocr or has_broken_encoding),
                "force_ocr": bool(force_ocr or has_broken_encoding),
                "pdf_renderer": "auto",
            }
            ocrmypdf.ocr(str(working_src), str(dest), **retry_kwargs)
            verification = verify_searchable_pdf(dest, engine_used="ocrmypdf_retry")
            if verification.exists and verification.is_searchable:
                if ocrmypdf_error:
                    verification.warnings.append(f"تمت إعادة المحاولة بنجاح عبر OCRmyPDF: {ocrmypdf_error}")
                return verification
        except Exception as retry_exc:
            ocrmypdf_error = f"{ocrmypdf_error} | retry: {retry_exc}"

        # Safe fallback: Tesseract sandwich PDF per scanned page while preserving original digital pages
        _fallback_tesseract_sandwich_pdf(
            source_pdf=working_src,
            dest_pdf=dest,
            language=resolved_lang,
            analysis=analysis,
            dpi=preset.dpi,
            force_ocr=force_ocr or has_broken_encoding,
            tessdata_dir=env.tessdata_dir,
            password=None,
        )
        verification = verify_searchable_pdf(dest, engine_used="tesseract_sandwich_fallback")
        if ocrmypdf_error:
            verification.warnings.append(
                f"تم استخدام المسار الاحتياطي (Tesseract Sandwich PDF) بعد ملاحظة OCRmyPDF: {ocrmypdf_error}"
            )
        return verification
    finally:
        shutil.rmtree(local_tmp, ignore_errors=True)
