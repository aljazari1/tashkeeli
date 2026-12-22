"""End-to-end تشكيلي (Tashkeeli) conversion pipeline with batching, checkpointing, cancellation, and exports."""

from __future__ import annotations

import gc
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

import config
from modules.arabic_handler import detect_text_language, is_rtl_text
from modules.document_exporter import export_to_docx, export_to_txt
from modules.file_manager import FileManager, sanitize_filename
from modules.file_reader import IMAGE_EXTENSIONS, analyze_uploaded_file, extract_document_pages
from modules.models import (
    BookAnalysis,
    ConversionConfig,
    ConversionReport,
    PageAnalysis,
    PageResult,
    PageStatus,
    PageType,
    ProcessingMethod,
)
from modules.ocr_engine import OCREngine
from modules.pdf_analyzer import analyze_pdf
from modules.pdf_extractor import (
    extract_digital_page,
    extract_hybrid_page,
    render_page_region_to_pil,
)
from modules.pdf_exporter import export_searchable_pdf

# Progress callback signature: (processed_count, total_count, latest_page_result_or_none, status_message)
ProgressCallback = Callable[[int, int, Optional[PageResult], str], None]


def _convert_non_pdf_file(
    source_path: Path,
    source_name: str,
    cfg: ConversionConfig,
    fm: FileManager,
    engine: OCREngine,
    book_analysis: Optional[BookAnalysis],
    started_at: str,
    notify: Callable[[int, int, Optional[PageResult], str], None],
) -> ConversionReport:
    """Convert non-PDF documents (EPUB, DOCX, ODT, RTF, HTML, FB2, TXT, MD) or page images cleanly."""
    ext = source_path.suffix.lower()
    analysis = book_analysis or analyze_uploaded_file(source_path)
    if analysis.is_corrupted or analysis.page_count == 0:
        return ConversionReport(
            job_id="failed_precheck",
            source_filename=source_name,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).isoformat(),
            total_pages=0,
            failed_pages=1,
            warnings=[analysis.error_message or "تعذّرت قراءة الملف."],
            export_errors={"input": analysis.error_message or "تعذّرت قراءة الملف."},
        )

    safe_stem = sanitize_filename(Path(source_name).stem, default_stem="file")
    workspace = fm.create_job_workspace(
        source_pdf_path=source_path,
        config_signature=f"ext={ext}|lang={cfg.language_mode}",
        output_subdir_name=safe_stem,
    )

    ordered_results: List[PageResult] = []
    if ext in IMAGE_EXTENSIONS:
        from PIL import Image

        resolved_lang = "ara" if cfg.language_mode == "auto" else cfg.language_mode
        ok_lang, lang_err = engine.validate_language(resolved_lang)
        if not ok_lang:
            return ConversionReport(
                job_id="missing_ocr_lang",
                source_filename=source_name,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc).isoformat(),
                total_pages=1,
                failed_pages=1,
                resolved_language=resolved_lang,
                warnings=[lang_err or "ملفات اللغة العربية غير مكتملة."],
                export_errors={"ocr": lang_err or "Missing Arabic OCR data."},
            )
        notify(0, 1, None, "جارٍ قراءة الصورة...")
        with Image.open(source_path) as img:
            res = engine.ocr_page_image(
                img.convert("RGB"),
                page_number=1,
                lang=resolved_lang,
                quality=cfg.quality,
                preprocess_mode=cfg.preprocess_mode,
                enable_deskew=cfg.deskew,
            )
        ordered_results.append(res)
        notify(1, 1, res, "اكتملت قراءة الصورة")
    else:
        resolved_lang = analysis.detected_language or "ara"
        page_texts = extract_document_pages(source_path)
        total = max(1, len(page_texts))
        for idx, txt in enumerate(page_texts, start=1):
            clean = txt.strip()
            res = PageResult(
                page_number=idx,
                status=PageStatus.SUCCESS if clean else PageStatus.BLANK,
                method_used=ProcessingMethod.DIGITAL_EXTRACT if clean else ProcessingMethod.SKIPPED_BLANK,
                text=clean,
                language=detect_text_language(clean) if clean else "unknown",
                is_rtl=is_rtl_text(clean) if clean else True,
                confidence=100.0,
            )
            ordered_results.append(res)
            notify(idx, total, res, f"اكتملت قراءة الصفحة {idx}")

    succeeded = sum(1 for r in ordered_results if r.status == PageStatus.SUCCESS)
    needs_review = sum(1 for r in ordered_results if r.status == PageStatus.NEEDS_REVIEW)
    failed = sum(1 for r in ordered_results if r.status == PageStatus.FAILED)
    blank = sum(1 for r in ordered_results if r.status == PageStatus.BLANK)
    conf_vals = [r.confidence for r in ordered_results if r.status in {PageStatus.SUCCESS, PageStatus.NEEDS_REVIEW}]
    avg_conf = round(sum(conf_vals) / len(conf_vals), 1) if conf_vals else 0.0

    docx_path_str: Optional[str] = None
    txt_path_str: Optional[str] = None
    export_errors: Dict[str, str] = {}
    multi = len(ordered_results) > 1

    if ordered_results:
        if cfg.generate_docx:
            try:
                docx_dest = workspace.output_dir / f"{safe_stem}.docx"
                export_to_docx(
                    ordered_results,
                    docx_dest,
                    book_title=safe_stem,
                    include_page_breaks=multi,
                    include_page_headers=multi,
                )
                docx_path_str = str(docx_dest)
            except Exception as exc:
                export_errors["docx"] = f"تعذّر إنشاء ملف وورد: {exc}"
        if cfg.generate_txt:
            try:
                txt_dest = workspace.output_dir / f"{safe_stem}.txt"
                export_to_txt(
                    ordered_results,
                    txt_dest,
                    book_title=safe_stem,
                    include_page_headers=multi,
                )
                txt_path_str = str(txt_dest)
            except Exception as exc:
                export_errors["txt"] = f"تعذّر إنشاء الملف النصي: {exc}"

    if cfg.cleanup_temp_after:
        fm.cleanup_temp_workspace(workspace.temp_dir, keep_checkpoint=False)

    return ConversionReport(
        job_id=workspace.job_id,
        source_filename=source_name,
        started_at=started_at,
        finished_at=datetime.now(timezone.utc).isoformat(),
        cancelled=False,
        total_pages=len(ordered_results),
        processed_pages=len(ordered_results),
        succeeded_pages=succeeded,
        needs_review_pages=needs_review,
        failed_pages=failed,
        blank_pages=blank,
        resolved_language=resolved_lang,
        average_confidence=avg_conf,
        pages=ordered_results,
        docx_path=docx_path_str,
        txt_path=txt_path_str,
        searchable_pdf_path=None,
        export_errors=export_errors,
        warnings=list(analysis.warnings),
        output_dir=str(workspace.output_dir),
    )


def _resolve_target_language(
    doc: "pymupdf.Document",
    analysis: BookAnalysis,
    cfg: ConversionConfig,
    ocr_engine: OCREngine,
) -> str:
    """Resolve 'auto' language mode to a concrete Tesseract language string ('ara', 'eng', or 'ara+eng')."""
    if cfg.language_mode != "auto":
        return cfg.language_mode

    if analysis.detected_language in {"ara", "eng", "ara+eng"}:
        return analysis.detected_language

    # Sample first scanned or mixed page with OCR auto-detection
    for pa in analysis.pages:
        if pa.page_type in {PageType.SCANNED, PageType.MIXED}:
            try:
                page = doc.load_page(pa.page_number - 1)
                sample_img = render_page_region_to_pil(page, dpi=180)
                detected = ocr_engine.detect_image_language(sample_img)
                del sample_img
                return detected
            except Exception:
                break

    if ocr_engine.env.has_arabic and ocr_engine.env.has_english:
        return "ara+eng"
    if ocr_engine.env.has_arabic:
        return "ara"
    if ocr_engine.env.has_english:
        return "eng"
    return "ara+eng"


def _build_config_signature(cfg: ConversionConfig, resolved_lang: str) -> str:
    """Stable configuration signature so checkpoints only resume matching settings."""
    page_range_key = f"{cfg.page_range[0]}-{cfg.page_range[1]}" if cfg.page_range else "all"
    return (
        f"lang={resolved_lang}|q={cfg.quality}|prep={cfg.preprocess_mode}|"
        f"deskew={cfg.deskew}|force={cfg.force_ocr}|range={page_range_key}"
    )


def convert_book(
    pdf_path: Path | str,
    cfg: Optional[ConversionConfig] = None,
    analysis: Optional[BookAnalysis] = None,
    file_manager: Optional[FileManager] = None,
    ocr_engine: Optional[OCREngine] = None,
    progress_callback: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
    display_filename: Optional[str] = None,
) -> ConversionReport:
    """Execute the full smart offline تشكيلي (Tashkeeli) pipeline for PDF and multi-format files."""
    cfg = cfg or ConversionConfig()
    fm = file_manager or FileManager()
    engine = ocr_engine or OCREngine()
    source_path = Path(pdf_path)
    source_name = display_filename or source_path.name
    started_at = datetime.now(timezone.utc).isoformat()

    def _notify(done: int, total: int, page_res: Optional[PageResult], msg: str) -> None:
        if progress_callback is not None:
            try:
                progress_callback(done, total, page_res, msg)
            except Exception:
                pass

    # Handle non-PDF books, text documents, and page images cleanly
    if source_path.suffix.lower() != ".pdf":
        return _convert_non_pdf_file(
            source_path=source_path,
            source_name=source_name,
            cfg=cfg,
            fm=fm,
            engine=engine,
            book_analysis=analysis,
            started_at=started_at,
            notify=_notify,
        )

    # Stage 1: Smart PDF analysis
    _notify(0, 1, None, "جارٍ تحليل الملف وفحص الصفحات...")
    book_analysis = analysis or analyze_pdf(source_path, password=cfg.password)

    if book_analysis.is_corrupted or book_analysis.needs_password or book_analysis.page_count == 0:
        return ConversionReport(
            job_id="failed_precheck",
            source_filename=source_name,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).isoformat(),
            total_pages=book_analysis.page_count,
            failed_pages=max(1, book_analysis.page_count),
            warnings=[book_analysis.error_message or "تعذّر فتح الملف."],
            export_errors={"input": book_analysis.error_message or "تعذّر فتح الملف."},
        )

    # Determine selected page slice
    all_analyses = book_analysis.pages
    if cfg.page_range is not None:
        start_p = max(1, cfg.page_range[0])
        end_p = min(book_analysis.page_count, cfg.page_range[1])
        selected_analyses = [pa for pa in all_analyses if start_p <= pa.page_number <= end_p]
    else:
        selected_analyses = list(all_analyses)

    total_pages = len(selected_analyses)
    if total_pages == 0:
        return ConversionReport(
            job_id="empty_range",
            source_filename=source_name,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).isoformat(),
            total_pages=0,
            warnings=["نطاق الصفحات المحدد فارغ."],
        )

    preset = config.QUALITY_PRESETS.get(cfg.quality, config.QUALITY_PRESETS["balanced"])
    batch_size = max(1, cfg.batch_size or preset.batch_size)
    max_workers = max(1, min(cfg.max_workers, 4))

    doc = pymupdf.open(str(source_path))
    try:
        if doc.needs_pass:
            if not cfg.password or not doc.authenticate(cfg.password):
                raise PermissionError("كلمة المرور غير صحيحة.")

        # Determine whether OCR is needed on any selected page
        needs_any_ocr = cfg.force_ocr or any(
            pa.recommended_method in {ProcessingMethod.OCR, ProcessingMethod.HYBRID}
            for pa in selected_analyses
        )

        resolved_lang = _resolve_target_language(doc, book_analysis, cfg, engine)

        if needs_any_ocr:
            ok_lang, lang_err = engine.validate_language(resolved_lang)
            if not ok_lang:
                return ConversionReport(
                    job_id="missing_ocr_lang",
                    source_filename=source_name,
                    started_at=started_at,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                    total_pages=total_pages,
                    failed_pages=total_pages,
                    resolved_language=resolved_lang,
                    warnings=[lang_err or "ملفات اللغة العربية غير مكتملة."],
                    export_errors={"ocr": lang_err or "Missing Tesseract language files."},
                )

        # Setup isolated workspace & checkpoint resume
        sig = _build_config_signature(cfg, resolved_lang)
        safe_stem = sanitize_filename(Path(source_name).stem, default_stem="book")
        workspace = fm.create_job_workspace(
            source_pdf_path=source_path,
            config_signature=sig,
            output_subdir_name=safe_stem,
        )

        completed_map: Dict[int, PageResult] = {}
        if cfg.resume_from_checkpoint:
            loaded = fm.load_checkpoint(workspace.checkpoint_file)
            # Only reuse non-failed checkpoint entries so retries fix transient failures
            for pno, pres in loaded.items():
                if pres.status != PageStatus.FAILED:
                    completed_map[pno] = pres
        else:
            fm.clear_checkpoint(workspace.checkpoint_file)

        warnings: List[str] = list(book_analysis.warnings)
        if completed_map:
            warnings.append(
                f"تم استئناف المعالجة من نقطة حفظ سابقة ({len(completed_map)} صفحة مكتملة مسبقاً). / "
                f"Resumed from checkpoint ({len(completed_map)} previously completed pages)."
            )

        cancelled = False
        processed_count = sum(1 for pa in selected_analyses if pa.page_number in completed_map)
        if processed_count > 0:
            _notify(
                processed_count,
                total_pages,
                None,
                f"تم تحميل {processed_count} صفحة من نقطة الحفظ...",
            )

        # Stage 2, 3, 4: Process pages in memory-bounded batches
        pending_analyses = [pa for pa in selected_analyses if pa.page_number not in completed_map]

        for batch_start in range(0, len(pending_analyses), batch_size):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break

            batch = pending_analyses[batch_start : batch_start + batch_size]

            # Separate pure-OCR pages (safe to parallelize after sequential PyMuPDF rendering)
            # from digital/hybrid/blank pages (fast, run directly with PyMuPDF page handle)
            ocr_render_queue: List[Tuple[PageAnalysis, object]] = []

            for pa in batch:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break

                page_no = pa.page_number
                try:
                    page = doc.load_page(page_no - 1)
                    effective_method = ProcessingMethod.OCR if cfg.force_ocr else pa.recommended_method

                    if effective_method == ProcessingMethod.SKIPPED_BLANK:
                        res = PageResult(
                            page_number=page_no,
                            status=PageStatus.BLANK,
                            method_used=ProcessingMethod.SKIPPED_BLANK,
                            text="",
                            blocks=[],
                            language="unknown",
                            is_rtl=False,
                            confidence=100.0,
                        )
                        completed_map[page_no] = res
                        fm.append_checkpoint(workspace.checkpoint_file, res)
                        processed_count += 1
                        _notify(processed_count, total_pages, res, f"الصفحة {page_no}: فارغة (تم تخطيها)")
                    elif effective_method == ProcessingMethod.DIGITAL_EXTRACT:
                        res = extract_digital_page(page, page_no)
                        completed_map[page_no] = res
                        fm.append_checkpoint(workspace.checkpoint_file, res)
                        processed_count += 1
                        _notify(processed_count, total_pages, res, f"الصفحة {page_no}: استخراج نص رقمي")
                    elif effective_method == ProcessingMethod.HYBRID:
                        res = extract_hybrid_page(
                            page,
                            page_no,
                            ocr_region_fn=lambda crop: engine.ocr_region_image(
                                crop,
                                lang=resolved_lang,
                                quality=cfg.quality,
                                preprocess_mode=cfg.preprocess_mode,
                                enable_deskew=cfg.deskew,
                            ),
                            dpi=preset.dpi,
                        )
                        completed_map[page_no] = res
                        fm.append_checkpoint(workspace.checkpoint_file, res)
                        processed_count += 1
                        _notify(processed_count, total_pages, res, f"الصفحة {page_no}: استخراج هجين (نص + OCR)")
                    else:
                        # Queue rendered image for OCR (bounded to at most `batch_size` images in memory)
                        img = render_page_region_to_pil(page, dpi=preset.dpi)
                        ocr_render_queue.append((pa, img))
                except Exception as exc:
                    res = PageResult(
                        page_number=page_no,
                        status=PageStatus.FAILED,
                        method_used=ProcessingMethod.FAILED,
                        error_message=f"فشلت قراءة أو معالجة الصفحة {page_no}: {exc}",
                    )
                    completed_map[page_no] = res
                    fm.append_checkpoint(workspace.checkpoint_file, res)
                    processed_count += 1
                    _notify(processed_count, total_pages, res, f"فشل في الصفحة {page_no}")

            # Process queued OCR images (sequentially or with bounded thread pool)
            if ocr_render_queue and not cancelled:
                if max_workers == 1 or len(ocr_render_queue) == 1:
                    for pa, img in ocr_render_queue:
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled = True
                            break
                        res = engine.ocr_page_image(
                            img,  # type: ignore[arg-type]
                            page_number=pa.page_number,
                            lang=resolved_lang,
                            quality=cfg.quality,
                            preprocess_mode=cfg.preprocess_mode,
                            enable_deskew=cfg.deskew,
                        )
                        completed_map[pa.page_number] = res
                        fm.append_checkpoint(workspace.checkpoint_file, res)
                        processed_count += 1
                        _notify(
                            processed_count,
                            total_pages,
                            res,
                            f"الصفحة {pa.page_number}: اكتمل OCR (الدقة {res.confidence:.0f}%)",
                        )
                else:
                    with ThreadPoolExecutor(max_workers=max_workers) as pool:
                        future_map = {
                            pool.submit(
                                engine.ocr_page_image,
                                img,  # type: ignore[arg-type]
                                pa.page_number,
                                resolved_lang,
                                cfg.quality,
                                cfg.preprocess_mode,
                                cfg.deskew,
                            ): pa.page_number
                            for pa, img in ocr_render_queue
                        }
                        for fut in as_completed(future_map):
                            pno = future_map[fut]
                            try:
                                res = fut.result()
                            except Exception as exc:
                                res = PageResult(
                                    page_number=pno,
                                    status=PageStatus.FAILED,
                                    method_used=ProcessingMethod.FAILED,
                                    error_message=f"فشل OCR في الصفحة {pno}: {exc}",
                                )
                            completed_map[pno] = res
                            fm.append_checkpoint(workspace.checkpoint_file, res)
                            processed_count += 1
                            _notify(
                                processed_count,
                                total_pages,
                                res,
                                f"الصفحة {pno}: اكتمل OCR (الدقة {res.confidence:.0f}%)",
                            )
                            if cancel_event is not None and cancel_event.is_set():
                                cancelled = True

            # Explicitly release batch images to keep memory flat on large books
            ocr_render_queue.clear()
            gc.collect()
    finally:
        try:
            doc.close()
        except Exception:
            pass

    # Assemble ordered page results
    ordered_results = [
        completed_map[pa.page_number]
        for pa in selected_analyses
        if pa.page_number in completed_map
    ]

    succeeded = sum(1 for r in ordered_results if r.status == PageStatus.SUCCESS)
    needs_review = sum(1 for r in ordered_results if r.status == PageStatus.NEEDS_REVIEW)
    failed = sum(1 for r in ordered_results if r.status == PageStatus.FAILED)
    blank = sum(1 for r in ordered_results if r.status == PageStatus.BLANK)

    conf_values = [
        r.confidence
        for r in ordered_results
        if r.status in {PageStatus.SUCCESS, PageStatus.NEEDS_REVIEW}
    ]
    avg_conf = round(sum(conf_values) / len(conf_values), 1) if conf_values else 0.0

    # Stage 6: Generate requested output files (even if some pages failed or job cancelled partially)
    docx_path_str: Optional[str] = None
    txt_path_str: Optional[str] = None
    searchable_pdf_str: Optional[str] = None
    export_errors: Dict[str, str] = {}

    if ordered_results:
        if cfg.generate_docx:
            _notify(processed_count, total_pages, None, "جاري إنشاء ملف Word (DOCX)... / Exporting DOCX...")
            try:
                docx_dest = workspace.output_dir / f"{safe_stem}.docx"
                export_to_docx(
                    ordered_results,
                    docx_dest,
                    book_title=safe_stem,
                    include_page_breaks=cfg.include_page_breaks,
                    include_page_headers=cfg.include_page_headers,
                )
                docx_path_str = str(docx_dest)
                _notify(
                    processed_count,
                    total_pages,
                    None,
                    f"READY_DOCX::{docx_path_str}",
                )
            except Exception as exc:
                export_errors["docx"] = f"فشل إنشاء ملف Word (DOCX): {exc}"

        if cfg.generate_txt:
            _notify(processed_count, total_pages, None, "جاري إنشاء ملف النص (TXT)... / Exporting TXT...")
            try:
                txt_dest = workspace.output_dir / f"{safe_stem}.txt"
                export_to_txt(
                    ordered_results,
                    txt_dest,
                    book_title=safe_stem,
                    include_page_headers=cfg.include_page_headers,
                )
                txt_path_str = str(txt_dest)
                _notify(
                    processed_count,
                    total_pages,
                    None,
                    f"READY_TXT::{txt_path_str}",
                )
            except Exception as exc:
                export_errors["txt"] = f"فشل إنشاء ملف النص (TXT): {exc}"

        if cfg.generate_searchable_pdf and not cancelled:
            _notify(
                processed_count,
                total_pages,
                None,
                "اكتمل استخراج النص وملفات Word/TXT! جاري الآن بناء PDF القابل للبحث... / "
                "Word & TXT ready! Building Searchable PDF...",
            )
            try:
                pdf_dest = workspace.output_dir / f"{safe_stem}_searchable.pdf"
                pdf_verif = export_searchable_pdf(
                    source_pdf=source_path,
                    output_path=pdf_dest,
                    language=resolved_lang,
                    analysis=book_analysis,
                    quality=cfg.quality,
                    enable_deskew=cfg.deskew,
                    force_ocr=cfg.force_ocr,
                    password=cfg.password,
                    jobs=max_workers,
                    temp_dir=workspace.temp_dir,
                )
                searchable_pdf_str = str(pdf_dest)
                warnings.extend(pdf_verif.warnings)
                if not pdf_verif.is_searchable and (succeeded + needs_review) > 0:
                    warnings.append(
                        "تحذير: تم إنشاء ملف PDF ولكن طبقة النص القابلة للبحث ضعيفة أو غير مكتملة. / "
                        "Warning: Searchable PDF generated, but selectable text layer is sparse."
                    )
            except Exception as exc:
                export_errors["pdf"] = f"فشل إنشاء PDF القابل للبحث: {exc}"

    if cancelled:
        warnings.append(
            f"تم إيقاف المعالجة بناءً على طلبك بعد معالجة {len(ordered_results)} من أصل {total_pages} صفحة. "
            "تم حفظ النتائج المرحلية لتتمكن من الاستئناف لاحقاً. / "
            f"Processing stopped safely after {len(ordered_results)}/{total_pages} pages. Checkpoint saved."
        )

    if failed > 0:
        warnings.append(
            f"تنبيه: فشلت معالجة {failed} صفحة من أصل {total_pages}. راجع تفاصيل الأخطاء أدناه. / "
            f"Notice: {failed} of {total_pages} pages failed to process."
        )

    # Clean up temporary working files (keep checkpoint if cancelled or partially failed for resume)
    keep_ckpt = cancelled or failed > 0
    if cfg.cleanup_temp_after:
        fm.cleanup_temp_workspace(workspace.temp_dir, keep_checkpoint=keep_ckpt)

    return ConversionReport(
        job_id=workspace.job_id,
        source_filename=source_name,
        started_at=started_at,
        finished_at=datetime.now(timezone.utc).isoformat(),
        cancelled=cancelled,
        total_pages=total_pages,
        processed_pages=len(ordered_results),
        succeeded_pages=succeeded,
        needs_review_pages=needs_review,
        failed_pages=failed,
        blank_pages=blank,
        resolved_language=resolved_lang,
        average_confidence=avg_conf,
        pages=ordered_results,
        docx_path=docx_path_str,
        txt_path=txt_path_str,
        searchable_pdf_path=searchable_pdf_str,
        export_errors=export_errors,
        warnings=warnings,
        checkpoint_path=str(workspace.checkpoint_file) if keep_ckpt else None,
        output_dir=str(workspace.output_dir),
    )
