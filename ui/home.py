"""Home page UI for تشكيلي: centered cute cartoon dino hero, upload, analysis, progress, and library."""

from __future__ import annotations

import hashlib
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import streamlit as st

import config
from modules.arabic_handler import detect_text_language, is_rtl_text
from modules.file_manager import FileManager
from modules.models import (
    BookAnalysis,
    ConversionConfig,
    ConversionReport,
    PageResult,
    PageStatus,
    ProcessingMethod,
)
from modules.file_reader import analyze_uploaded_file
from modules.ocr_engine import check_tesseract_environment
from modules.pipeline import convert_book
from ui.dino_art import (
    DINO_HERO_FERN_BG_SVG,
    compact_html,
    dino_tracks_divider_html,
    get_mascot_data_uri,
)
from ui.i18n import t
from ui.icons import section_heading_html, svg_icon

_TXT_PAGE_HEADER_RE = re.compile(r"^={5,}\s*صفحة\s+(\d+)\s*\|\s*Page\s+\d+\s*={5,}$", re.MULTILINE)


def render_hero(ui_lang: str) -> None:
    """Render clean centered hero banner with the cute cartoon dinosaur right above 'تشكيلي'."""
    mascot_uri = get_mascot_data_uri()
    mascot_html = (
        f'<div class="btt-mascot-ring"><img src="{mascot_uri}" alt="{config.APP_NAME}" class="btt-mascot-img" /></div>'
        if mascot_uri
        else ""
    )

    hero_html = compact_html(
        f"""
        <div class="btt-hero">
          {DINO_HERO_FERN_BG_SVG}
          <div class="btt-hero-centered">
            {mascot_html}
            <div class="btt-brand-title-row">
              <h1 class="btt-brand-title">{config.APP_NAME}</h1>
            </div>
            <p class="btt-brand-subtitle">{t("subtitle", "ar")}</p>
          </div>
        </div>
        """
    )
    st.markdown(hero_html, unsafe_allow_html=True)


def _format_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    if mb >= 1.0:
        return f"{mb:.2f} م.ب"
    kb = num_bytes / 1024.0
    return f"{kb:.1f} ك.ب"


def _format_elapsed(seconds: float) -> str:
    sec = max(0, int(seconds))
    mins, rem = divmod(sec, 60)
    return f"{mins:02d}:{rem:02d}"


def _lang_display_name(code: str, ui_lang: str) -> str:
    if code in config.LANGUAGE_OPTIONS:
        return config.LANGUAGE_OPTIONS[code].get(ui_lang, code)
    if code == "unknown":
        return "تُكتشف عند القراءة"
    return code


def _load_saved_session_as_report(session_dir: Path) -> ConversionReport:
    """Build a ConversionReport from an already-completed folder in output/ for instant preview & download."""
    docx_files = sorted(session_dir.glob("*.docx"))
    txt_files = sorted(session_dir.glob("*.txt"))
    pdf_files = sorted(session_dir.glob("*_searchable.pdf")) or sorted(session_dir.glob("*.pdf"))

    docx_path = str(docx_files[0]) if docx_files else None
    txt_path = str(txt_files[0]) if txt_files else None
    pdf_path = str(pdf_files[0]) if pdf_files else None

    raw_name = re.sub(r"_\d{8}_\d{6}$", "", session_dir.name)
    display_name = f"{raw_name}.pdf"

    pages: List[PageResult] = []
    if txt_path and Path(txt_path).is_file():
        content = Path(txt_path).read_text(encoding="utf-8", errors="replace")
        matches = list(_TXT_PAGE_HEADER_RE.finditer(content))
        if matches:
            for idx, m in enumerate(matches):
                pno = int(m.group(1))
                start = m.end()
                end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
                body = content[start:end].strip()
                if body.startswith("[صفحة فارغة"):
                    status = PageStatus.BLANK
                    method = ProcessingMethod.SKIPPED_BLANK
                elif body.startswith("[تنبيه: فشلت"):
                    status = PageStatus.FAILED
                    method = ProcessingMethod.FAILED
                else:
                    status = PageStatus.SUCCESS
                    method = ProcessingMethod.OCR
                pages.append(
                    PageResult(
                        page_number=pno,
                        status=status,
                        method_used=method,
                        text=body,
                        language=detect_text_language(body),
                        is_rtl=is_rtl_text(body),
                        confidence=90.0 if status == PageStatus.SUCCESS else 0.0,
                    )
                )
        elif content.strip():
            pages.append(
                PageResult(
                    page_number=1,
                    status=PageStatus.SUCCESS,
                    method_used=ProcessingMethod.OCR,
                    text=content.strip(),
                    language=detect_text_language(content),
                    is_rtl=is_rtl_text(content),
                    confidence=90.0,
                )
            )

    succeeded = sum(1 for p in pages if p.status == PageStatus.SUCCESS)
    failed = sum(1 for p in pages if p.status == PageStatus.FAILED)
    blank = sum(1 for p in pages if p.status == PageStatus.BLANK)

    return ConversionReport(
        job_id=f"saved_{session_dir.name}",
        source_filename=display_name,
        started_at=datetime.fromtimestamp(session_dir.stat().st_mtime, tz=timezone.utc).isoformat(),
        finished_at=datetime.fromtimestamp(session_dir.stat().st_mtime, tz=timezone.utc).isoformat(),
        total_pages=len(pages),
        processed_pages=len(pages),
        succeeded_pages=succeeded,
        needs_review_pages=0,
        failed_pages=failed,
        blank_pages=blank,
        resolved_language="ara+eng",
        average_confidence=90.0 if succeeded else 0.0,
        pages=pages,
        docx_path=docx_path,
        txt_path=txt_path,
        searchable_pdf_path=pdf_path,
        output_dir=str(session_dir),
    )


def _render_saved_library(fm: FileManager, ui_lang: str) -> None:
    """Display already-converted books stored locally in output/ for instant preview & download."""
    sessions = [
        d
        for d in fm.list_output_sessions()
        if any(d.glob("*.docx")) or any(d.glob("*.txt")) or any(d.glob("*.pdf"))
    ]
    if not sessions:
        return

    st.markdown(dino_tracks_divider_html(), unsafe_allow_html=True)
    with st.expander(
        f"{t('library_title', ui_lang)} ({len(sessions)})",
        icon=":material/library_books:",
        expanded=True,
    ):
        for s_dir in sessions[:8]:
            docx_f = next(iter(sorted(s_dir.glob("*.docx"))), None)
            txt_f = next(iter(sorted(s_dir.glob("*.txt"))), None)
            pdf_f = next(iter(sorted(s_dir.glob("*_searchable.pdf"))), None) or next(
                iter(sorted(s_dir.glob("*.pdf"))), None
            )
            title = re.sub(r"_\d{8}_\d{6}$", "", s_dir.name)
            ts_str = datetime.fromtimestamp(s_dir.stat().st_mtime).strftime("%Y-%m-%d %H:%M")

            book_svg = svg_icon("book_open", size=18, color="#1e5c3e")
            st.markdown(
                compact_html(
                    f"""
                    <div class="btt-amber-card">
                      {book_svg}
                      <strong>{title}</strong>
                      <span style="color:#556b5d; font-size:0.84rem;">({ts_str})</span>
                    </div>
                    """
                ),
                unsafe_allow_html=True,
            )

            # 2x2 clean button layout with Material icons
            row1 = st.columns(2)
            with row1[0]:
                if st.button(
                    t("library_open_preview", ui_lang),
                    key=f"lib_open_{s_dir.name}",
                    icon=":material/menu_book:",
                    type="primary",
                    use_container_width=True,
                ):
                    st.session_state["last_report"] = _load_saved_session_as_report(s_dir)
                    st.rerun()
            with row1[1]:
                if pdf_f and pdf_f.is_file():
                    st.download_button(
                        f"PDF ({_format_size(pdf_f.stat().st_size)})",
                        data=pdf_f.read_bytes(),
                        file_name=pdf_f.name,
                        mime="application/pdf",
                        icon=":material/picture_as_pdf:",
                        key=f"lib_pdf_{s_dir.name}",
                        use_container_width=True,
                    )

            row2 = st.columns(2)
            with row2[0]:
                if docx_f and docx_f.is_file():
                    st.download_button(
                        f"Word DOCX ({_format_size(docx_f.stat().st_size)})",
                        data=docx_f.read_bytes(),
                        file_name=docx_f.name,
                        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        icon=":material/description:",
                        key=f"lib_docx_{s_dir.name}",
                        use_container_width=True,
                    )
            with row2[1]:
                if txt_f and txt_f.is_file():
                    st.download_button(
                        f"TXT UTF-8 ({_format_size(txt_f.stat().st_size)})",
                        data=txt_f.read_bytes(),
                        file_name=txt_f.name,
                        mime="text/plain; charset=utf-8",
                        icon=":material/article:",
                        key=f"lib_txt_{s_dir.name}",
                        use_container_width=True,
                    )


def _render_analysis_summary(analysis: BookAnalysis, ui_lang: str) -> None:
    """Show the Stage 1 automatic PDF diagnostic summary card."""
    cat_map = {
        "digital": ("cat_digital", "btt-pill-success"),
        "scanned": ("cat_scanned", "btt-pill-info"),
        "mixed": ("cat_mixed", "btt-pill-warn"),
        "empty": ("cat_empty", "btt-pill-err"),
        "error": ("cat_error", "btt-pill-err"),
    }
    cat_key, pill_cls = cat_map.get(analysis.book_category, ("cat_error", "btt-pill-err"))
    search_svg = svg_icon("search", size=18, color="#133e29")

    st.markdown(
        compact_html(
            f"""
            <div class="btt-card">
              <div class="btt-section-title">{search_svg}<span>{t("analysis_title", ui_lang)}</span></div>
              <span class="btt-pill {pill_cls}">{t(cat_key, ui_lang)}</span>
              <span class="btt-pill btt-pill-info">{t("detected_lang", ui_lang)}: {_lang_display_name(analysis.detected_language, ui_lang)}</span>
            </div>
            """
        ),
        unsafe_allow_html=True,
    )

    r1 = st.columns(3)
    r1[0].metric(t("metric_pages", ui_lang), analysis.page_count)
    r1[1].metric(t("metric_size", ui_lang), _format_size(analysis.file_size_bytes))
    r1[2].metric(t("metric_digital", ui_lang), analysis.digital_pages)

    r2 = st.columns(3)
    r2[0].metric(t("metric_scanned", ui_lang), analysis.scanned_pages)
    r2[1].metric(t("metric_mixed", ui_lang), analysis.mixed_pages)
    r2[2].metric(t("metric_blank", ui_lang), analysis.blank_pages)

    for warn in analysis.warnings:
        st.warning(warn)


def _start_conversion_thread(
    pdf_path: Path,
    display_name: str,
    cfg: ConversionConfig,
    analysis: BookAnalysis,
) -> None:
    """Launch background conversion worker with live state, early-export signals, and safe cancellation."""
    cancel_event = threading.Event()
    total_pages = (
        (cfg.page_range[1] - cfg.page_range[0] + 1)
        if cfg.page_range
        else analysis.page_count
    )
    job_state: Dict[str, Any] = {
        "running": True,
        "done": False,
        "processed": 0,
        "total": max(1, total_pages),
        "errors": [],
        "status_msg": "جارٍ تجهيز الملف...",
        "ready_docx": None,
        "ready_txt": None,
        "report": None,
        "fatal_error": None,
        "cancel_event": cancel_event,
        "started_ts": time.time(),
    }

    def _on_progress(done: int, total: int, page_res: Optional[PageResult], msg: str) -> None:
        job_state["processed"] = done
        job_state["total"] = max(1, total)
        if msg.startswith("READY_DOCX::"):
            job_state["ready_docx"] = msg.split("READY_DOCX::", 1)[1]
        elif msg.startswith("READY_TXT::"):
            job_state["ready_txt"] = msg.split("READY_TXT::", 1)[1]
        else:
            job_state["status_msg"] = msg
        if page_res is not None and page_res.error_message:
            job_state["errors"].append(f"P.{page_res.page_number}: {page_res.error_message}")

    def _worker() -> None:
        try:
            report = convert_book(
                pdf_path=pdf_path,
                cfg=cfg,
                analysis=analysis,
                progress_callback=_on_progress,
                cancel_event=cancel_event,
                display_filename=display_name,
            )
            job_state["report"] = report
        except Exception as exc:
            job_state["fatal_error"] = str(exc)
        finally:
            job_state["running"] = False
            job_state["done"] = True

    thread = threading.Thread(target=_worker, daemon=True)
    st.session_state["active_job"] = job_state
    st.session_state["active_thread"] = thread
    st.session_state["last_report"] = None
    thread.start()


@st.fragment(run_every=0.6)
def _render_live_progress(ui_lang: str) -> None:
    """Live-updating progress bar, elapsed timer, early downloads, and safe full-app transition."""
    job: Optional[Dict[str, Any]] = st.session_state.get("active_job")
    if not job:
        return

    processed = int(job.get("processed", 0))
    total = max(1, int(job.get("total", 1)))
    remaining = max(0, total - processed)
    errors = job.get("errors", [])
    elapsed = time.time() - float(job.get("started_ts", time.time()))
    pct = min(1.0, processed / total)

    st.markdown(section_heading_html("cpu", t("progress_title", ui_lang)), unsafe_allow_html=True)
    st.progress(pct, text=f"{int(pct * 100)}% — {job.get('status_msg', '')}")

    m1, m2 = st.columns(2)
    m1.metric(t("processed_label", ui_lang), f"{processed} / {total}")
    m2.metric(t("remaining_label", ui_lang), remaining)

    m3, m4 = st.columns(2)
    m3.metric(t("errors_label", ui_lang), len(errors))
    m4.metric(t("elapsed_label", ui_lang), _format_elapsed(elapsed))

    ready_docx = job.get("ready_docx")
    ready_txt = job.get("ready_txt")
    if (ready_docx and Path(ready_docx).is_file()) or (ready_txt and Path(ready_txt).is_file()):
        st.info(t("ready_early_title", ui_lang))
        ec1, ec2 = st.columns(2)
        if ready_docx and Path(ready_docx).is_file():
            df = Path(ready_docx)
            ec1.download_button(
                t("dl_docx", ui_lang),
                data=df.read_bytes(),
                file_name=df.name,
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                icon=":material/description:",
                key="early_dl_docx",
                use_container_width=True,
            )
        if ready_txt and Path(ready_txt).is_file():
            tf = Path(ready_txt)
            ec2.download_button(
                t("dl_txt", ui_lang),
                data=tf.read_bytes(),
                file_name=tf.name,
                mime="text/plain; charset=utf-8",
                icon=":material/article:",
                key="early_dl_txt",
                use_container_width=True,
            )

    cancel_ev: threading.Event = job["cancel_event"]
    if job.get("running"):
        if cancel_ev.is_set():
            st.warning(t("stopping_msg", ui_lang))
        else:
            if st.button(
                t("stop_btn", ui_lang),
                icon=":material/stop_circle:",
                type="secondary",
                key="btn_stop_job",
            ):
                cancel_ev.set()
                st.warning(t("stopping_msg", ui_lang))

    if errors:
        with st.expander(f"{t('errors_section', ui_lang)} ({len(errors)})", expanded=False):
            for err in errors[-15:]:
                st.error(err)

    if job.get("done"):
        if job.get("fatal_error"):
            st.error(job["fatal_error"])
            st.session_state["active_job"] = None
            st.rerun(scope="app")
        else:
            st.session_state["last_report"] = job.get("report")
            st.session_state["active_job"] = None
            st.rerun(scope="app")


def render_home(ui_lang: str) -> None:
    """Render the main upload, analysis, configuration, execution, and library page."""
    render_hero(ui_lang)

    active_job = st.session_state.get("active_job")
    if active_job is not None:
        _render_live_progress(ui_lang)
        return

    fm = FileManager()

    st.markdown(section_heading_html("upload", t("upload_title", ui_lang)), unsafe_allow_html=True)
    uploaded = st.file_uploader(
        label=t("upload_help", ui_lang),
        type=["pdf", "epub", "docx", "odt", "rtf", "txt", "md", "html", "htm", "xhtml", "fb2", "png", "jpg", "jpeg", "webp", "bmp"],
        accept_multiple_files=False,
        key="pdf_uploader",
    )

    if uploaded is None:
        _render_saved_library(fm, ui_lang)
        return

    raw_bytes = uploaded.getvalue()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
    if st.session_state.get("uploaded_hash") != file_hash:
        try:
            saved_path, safe_name = fm.save_uploaded_bytes(raw_bytes, uploaded.name)
        except Exception as exc:
            st.error(str(exc))
            return
        st.session_state["uploaded_hash"] = file_hash
        st.session_state["uploaded_path"] = str(saved_path)
        st.session_state["uploaded_name"] = safe_name
        st.session_state["pdf_password"] = None
        st.session_state["book_analysis"] = analyze_uploaded_file(saved_path)

    pdf_path = Path(st.session_state["uploaded_path"])
    safe_name = str(st.session_state["uploaded_name"])
    analysis: BookAnalysis = st.session_state["book_analysis"]

    if analysis.needs_password:
        st.warning(analysis.error_message or t("password_prompt", ui_lang))
        with st.form("pdf_password_form", clear_on_submit=False):
            pwd = st.text_input(t("password_prompt", ui_lang), type="password")
            submitted = st.form_submit_button(t("password_btn", ui_lang), type="primary")
            if submitted:
                new_analysis = analyze_uploaded_file(pdf_path, password=pwd)
                st.session_state["book_analysis"] = new_analysis
                if not new_analysis.needs_password:
                    st.session_state["pdf_password"] = pwd
                st.rerun()
        return

    if analysis.is_corrupted or analysis.page_count == 0:
        st.error(analysis.error_message or t("cat_error", ui_lang))
        return

    _render_analysis_summary(analysis, ui_lang)
    st.markdown(dino_tracks_divider_html(), unsafe_allow_html=True)

    # خيار واحد واضح فقط: تشكيل النص تلقائيًّا أم استخراجه دون تشكيل
    enable_auto_tashkeel = st.checkbox(
        "تشكيل النص العربي تلقائيًّا",
        value=True,
        help="عند التفعيل يُضاف التشكيل بالحركات تلقائيًّا، وعند إلغاء التحديد يُستخرَج النص كما هو دون تشكيل.",
    )
    st.session_state["auto_tashkeel_after_ocr"] = enable_auto_tashkeel

    tess_env = check_tesseract_environment()
    will_need_ocr = analysis.scanned_pages > 0 or analysis.mixed_pages > 0

    ocr_blocked = False
    if will_need_ocr and not tess_env.installed:
        st.error(tess_env.error_message or "أداة قراءة الصفحات المصوّرة غير مثبّتة.")
        ocr_blocked = True
    elif will_need_ocr and "ara" not in tess_env.available_languages:
        st.error("بيانات اللغة العربية غير متوفرة لقراءة الصفحات المصوّرة.")
        ocr_blocked = True

    st.markdown("")
    if st.button(
        t("start_btn", ui_lang),
        icon=":material/play_arrow:",
        type="primary",
        use_container_width=True,
        disabled=ocr_blocked,
    ):
        conv_cfg = ConversionConfig(
            language_mode="ara",
            quality="high",
            preprocess_mode="auto",
            deskew=True,
            force_ocr=False,
            include_page_breaks=analysis.page_count > 1,
            include_page_headers=analysis.page_count > 1,
            generate_docx=True,
            generate_txt=True,
            generate_searchable_pdf=False,
            max_workers=config.DEFAULT_MAX_WORKERS,
            password=st.session_state.get("pdf_password"),
            resume_from_checkpoint=True,
            page_range=None,
        )
        _start_conversion_thread(pdf_path, safe_name, conv_cfg, analysis)
        st.rerun()

    _render_saved_library(fm, ui_lang)
