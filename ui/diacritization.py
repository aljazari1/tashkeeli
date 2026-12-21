"""Independent Arabic Automatic Diacritization (Tashkeel) studio with professional SVG/Material icons."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Dict, List

import streamlit as st

import config
from modules.arabic_diacritizer import (
    ArabicDiacritizer,
    DiacritizationConfig,
    DiacritizationResult,
    build_diacritization_comparison_html,
    check_diacritizer_environment,
)
from modules.arabic_handler import is_rtl_text
from modules.document_exporter import export_diacritized_pdf, export_to_docx, export_to_txt
from modules.file_manager import sanitize_filename
from modules.models import ConversionReport, PageResult, PageStatus
from ui.dino_art import compact_html
from ui.icons import section_heading_html, svg_icon


def _get_store(job_id: str) -> Dict:
    """Retrieve isolated per-job diacritization state (never mutates original report.pages)."""
    all_stores = st.session_state.setdefault("diacritization_store", {})
    if job_id not in all_stores:
        default_mode = "on" if st.session_state.get("auto_tashkeel_after_ocr", False) else "off"
        all_stores[job_id] = {
            "mode": default_mode,  # "off" | "on"
            "auto_results": {},  # page_number -> DiacritizationResult
            "edited_texts": {},  # page_number -> str
            "export_paths": {},  # "docx" | "txt" | "pdf" -> str
            "export_errors": {},
        }
    return all_stores[job_id]


def _build_diacritized_page_list(report: ConversionReport, store: Dict) -> List[PageResult]:
    """Create fresh PageResult copies containing the reviewed/edited diacritized text."""
    edited_map: Dict[int, str] = store.get("edited_texts", {})
    auto_map: Dict[int, DiacritizationResult] = store.get("auto_results", {})

    out_pages: List[PageResult] = []
    for page in report.pages:
        pno = page.page_number
        if pno in edited_map:
            new_text = edited_map[pno]
        elif pno in auto_map:
            new_text = auto_map[pno].diacritized_text
        else:
            new_text = page.text

        if new_text != page.text:
            out_pages.append(
                replace(
                    page,
                    text=new_text,
                    blocks=[],
                    is_rtl=is_rtl_text(new_text) if new_text else page.is_rtl,
                )
            )
        else:
            out_pages.append(page)
    return out_pages


def render_arabic_diacritization_studio(report: ConversionReport, ui_lang: str) -> None:
    """Render the optional, independent Arabic Diacritization (Tashkeel) workflow."""
    is_ar = ui_lang == "ar"

    st.markdown(
        section_heading_html(
            "sparkles",
            "التشكيل الآلي للنصوص العربية"
            if is_ar
            else "التشكيل الآلي للنصوص العربية",
        ),
        unsafe_allow_html=True,
    )

    env = check_diacritizer_environment()
    if not env.available:
        st.error(env.error_message or "Arabic diacritizer model is not available locally.")
        return

    store = _get_store(report.job_id)

    cpu_svg = svg_icon("cpu", size=18, color="#133e29")
    note_text = (
        "التشكيل الآلي ميزة اختيارية مستقلة تعمل على النص المستخرج فقط مع الاحتفاظ بنسخة كاملة من النص الأصلي. "
        "لا يدّعي النظام صحة التشكيل بنسبة 100%، خاصة في الأسماء النادرة أو الأبيات الشعرية؛ يمكنك مراجعة المقارنة وتعديل أي حركة يدوياً قبل التصدير."
        if is_ar
        else "Automatic diacritization is an optional post-OCR step that never alters your original extracted text. "
        "No neural diacritizer guarantees 100% accuracy on rare names or ambiguous contexts—review the side-by-side diff and edit manually before exporting."
    )
    st.markdown(
        compact_html(
            f"""
            <div class="btt-card">
              <div class="btt-section-title">{cpu_svg}<span>{"المحرك المحلي للتشكيل الآلي" if is_ar else "Local Offline Neural Diacritizer"}</span></div>
              <span class="btt-pill btt-pill-success">{env.engine_name}</span>
              <span class="btt-pill btt-pill-info">{env.license_name}</span>
              <span class="btt-pill btt-pill-warn">{"محلي 100% بدون إنترنت" if is_ar else "100% Offline • Zero API"}</span>
              <p style="margin:0.55rem 0 0 0; font-size:0.9rem; color:#365242;">{note_text}</p>
            </div>
            """
        ),
        unsafe_allow_html=True,
    )

    mode_choice = st.radio(
        "إعداد التشكيل الآلي",
        options=["off", "on"],
        index=0 if store["mode"] == "off" else 1,
        format_func=lambda k: (
            (
                "إبقاء النص دون تشكيل (النص الأصلي كما هو)"
                if k == "off"
                else "تفعيل تشكيل النص العربي آلياً (مع إمكانية المراجعة والتعديل)"
            )
            if is_ar
            else (
                "Keep text without diacritization (original text)"
                if k == "off"
                else "Enable Arabic automatic diacritization (with review & manual editing)"
            )
        ),
        horizontal=True,
        key=f"diac_mode_{report.job_id}",
    )
    store["mode"] = mode_choice

    if mode_choice == "off":
        st.info(
            "النص الأصلي محفوظ بالكامل دون أي تشكيل. فعّل الخيار أعلاه في أي وقت لتشغيل التشكيل الآلي على النص المستخرج."
            if is_ar
            else "Original text is kept untouched without diacritics. Enable the option above anytime to run automatic Arabic diacritization."
        )
        return

    c1, c2 = st.columns(2)
    preserve_existing = c1.checkbox(
        "الحفاظ على الحركات الموجودة مسبقاً" if is_ar else "Preserve pre-existing diacritics",
        value=True,
        key=f"diac_pres_{report.job_id}",
    )
    skip_uncertain = c2.checkbox(
        "تخطي الكلمات غير المؤكدة" if is_ar else "Skip uncertain words",
        value=True,
        key=f"diac_skip_{report.job_id}",
    )
    include_case_ending = st.checkbox(
        "تشكيل أواخر الكلمات (الإعراب)" if is_ar else "Include final case endings (I'rab)",
        value=True,
        key=f"diac_case_{report.job_id}",
    )

    conf_threshold = 0.72
    if skip_uncertain:
        conf_threshold = st.slider(
            "حد الثقة المطلوب لتشكيل الكلمة (تُتخطى الكلمات الأقل من هذا الحد)"
            if is_ar
            else "Minimum word confidence threshold (words below this are left untouched)",
            min_value=0.50,
            max_value=0.95,
            value=0.72,
            step=0.02,
            key=f"diac_conf_{report.job_id}",
        )

    diac_cfg = DiacritizationConfig(
        enabled=True,
        preserve_existing=preserve_existing,
        skip_uncertain=skip_uncertain,
        confidence_threshold=conf_threshold,
        include_case_ending=include_case_ending,
    )

    text_pages = [p for p in report.pages if p.status != PageStatus.FAILED]
    if not text_pages:
        st.warning("لا توجد صفحات نصية صالحة للتشكيل." if is_ar else "No valid text pages available to diacritize.")
        return

    page_nums = [p.page_number for p in text_pages]
    if len(page_nums) > 1:
        selected_pno = st.select_slider(
            "اختر الصفحة للمعاينة أو التشكيل" if is_ar else "Select page to diacritize / review",
            options=page_nums,
            value=page_nums[0],
            key=f"diac_page_sel_{report.job_id}",
        )
    else:
        selected_pno = page_nums[0]

    selected_page = next(p for p in text_pages if p.page_number == selected_pno)

    b1, b2 = st.columns(2)
    run_single = b1.button(
        f"{'تشكيل الصفحة الحالية' if is_ar else 'Diacritize Current Page'} ({selected_pno})",
        icon=":material/auto_fix_high:",
        type="primary",
        use_container_width=True,
        key=f"btn_diac_one_{report.job_id}",
    )
    run_all = b2.button(
        f"{'تشكيل الكتاب بالكامل' if is_ar else 'Diacritize Entire Book'} ({len(text_pages)})",
        icon=":material/library_books:",
        use_container_width=True,
        key=f"btn_diac_all_{report.job_id}",
    )
    reset_all = st.button(
        "استعادة النص الأصلي لجميع الصفحات" if is_ar else "Reset All Pages to Original",
        icon=":material/undo:",
        use_container_width=True,
        key=f"btn_diac_reset_{report.job_id}",
    )

    if reset_all:
        store["auto_results"] = {}
        store["edited_texts"] = {}
        store["export_paths"] = {}
        store["export_errors"] = {}
        st.rerun()

    if run_single:
        diac = ArabicDiacritizer()
        res = diac.diacritize(selected_page.text, diac_cfg)
        if res.error_message:
            st.error(res.error_message)
        else:
            store["auto_results"][selected_pno] = res
            store["edited_texts"][selected_pno] = res.diacritized_text
            store["export_paths"] = {}
            st.session_state[f"diac_editor_{report.job_id}_{selected_pno}"] = res.diacritized_text
            st.success(
                f"تم تشكيل الصفحة {selected_pno} خلال {res.elapsed_sec:.2f} ثانية (متوسط الثقة: {res.average_confidence:.1f}%)."
                if is_ar
                else f"Diacritized page {selected_pno} in {res.elapsed_sec:.2f}s (avg confidence: {res.average_confidence:.1f}%)."
            )

    if run_all:
        diac = ArabicDiacritizer()
        prog = st.progress(0.0, text="جاري تشكيل صفحات الكتاب... / Diacritizing book pages...")
        errors_count = 0
        for idx, pg in enumerate(text_pages, start=1):
            res = diac.diacritize(pg.text, diac_cfg)
            if res.error_message:
                errors_count += 1
            else:
                store["auto_results"][pg.page_number] = res
                store["edited_texts"][pg.page_number] = res.diacritized_text
                st.session_state[f"diac_editor_{report.job_id}_{pg.page_number}"] = res.diacritized_text
            prog.progress(
                idx / len(text_pages),
                text=f"{idx} / {len(text_pages)} — {'تشكيل الصفحة' if is_ar else 'Diacritizing page'} {pg.page_number}",
            )
        prog.empty()
        store["export_paths"] = {}
        if errors_count:
            st.warning(
                f"اكتمل التشكيل مع تعذر معالجة {errors_count} صفحة (حُفظ نصها الأصلي دون تغيير)."
                if is_ar
                else f"Completed with {errors_count} page error(s); original text was preserved."
            )
        else:
            st.success(
                f"تم تشكيل جميع صفحات الكتاب ({len(text_pages)} صفحة) بنجاح. يمكنك مراجعة النتائج وتعديلها أدناه."
                if is_ar
                else f"Diacritized all {len(text_pages)} pages. Review and edit below before exporting."
            )

    cur_auto: DiacritizationResult | None = store["auto_results"].get(selected_pno)
    cur_text: str = store["edited_texts"].get(
        selected_pno,
        cur_auto.diacritized_text if cur_auto else selected_page.text,
    )

    if cur_auto is not None:
        m1, m2 = st.columns(2)
        m1.metric("كلمات عربية" if is_ar else "Arabic Words", cur_auto.arabic_words_total)
        m2.metric("تم تشكيلها" if is_ar else "Diacritized", cur_auto.words_diacritized)

        m3, m4 = st.columns(2)
        m3.metric("متخطّاة (غير مؤكدة)" if is_ar else "Skipped Uncertain", cur_auto.words_skipped_uncertain)
        m4.metric("متوسط الثقة" if is_ar else "Avg Confidence", f"{cur_auto.average_confidence:.1f}%")

        if cur_auto.uncertain_words_sample:
            with st.expander(
                f"الكلمات المتخطّاة لعدم التأكد في الصفحة {selected_pno} ({len(cur_auto.uncertain_words_sample)})"
                if is_ar
                else f"Uncertain words skipped on page {selected_pno} ({len(cur_auto.uncertain_words_sample)})",
                icon=":material/warning:",
                expanded=False,
            ):
                chips = " • ".join(f"`{w}` ({c:.0f}%)" for w, c in cur_auto.uncertain_words_sample)
                st.markdown(chips)

        st.markdown(
            section_heading_html(
                "compare",
                f"{'مقارنة النص الأصلي بالنص المشكول' if is_ar else 'Original vs. Diacritized Comparison'} — "
                f"{'صفحة' if is_ar else 'Page'} {selected_pno}",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            build_diacritization_comparison_html(selected_page.text, cur_text),
            unsafe_allow_html=True,
        )

        st.markdown(
            section_heading_html("edit", "تعديل الحركات يدوياً" if is_ar else "Manual Diacritics Editor"),
            unsafe_allow_html=True,
        )
        st.markdown(
            '<div class="btt-harakat-bar" dir="rtl">'
            "<strong>مرجع الحركات للنسخ السريع:</strong> "
            "فتحة <code>َ</code> &nbsp;|&nbsp; ضمة <code>ُ</code> &nbsp;|&nbsp; كسرة <code>ِ</code> &nbsp;|&nbsp; "
            "سكون <code>ْ</code> &nbsp;|&nbsp; شدة <code>ّ</code> &nbsp;|&nbsp; تنوين فتح <code>ً</code> &nbsp;|&nbsp; "
            "تنوين ضم <code>ٌ</code> &nbsp;|&nbsp; تنوين كسر <code>ٍ</code>"
            "</div>",
            unsafe_allow_html=True,
        )

        editor_key = f"diac_editor_{report.job_id}_{selected_pno}"
        if editor_key not in st.session_state:
            st.session_state[editor_key] = cur_text

        edited_val = st.text_area(
            "manual_diac_editor",
            key=editor_key,
            height=220,
            label_visibility="collapsed",
        )

        eb1, eb2, eb3 = st.columns(3)
        if eb1.button(
            "حفظ التعديل اليدوي" if is_ar else "Save Manual Edit",
            icon=":material/save:",
            use_container_width=True,
            key=f"save_ed_{report.job_id}_{selected_pno}",
        ):
            store["edited_texts"][selected_pno] = edited_val
            store["export_paths"] = {}
            st.success("تم حفظ تعديلاتك اليدوية لهذه الصفحة." if is_ar else "Manual edits saved for this page.")
            st.rerun()

        if eb2.button(
            "استعادة التشكيل الآلي" if is_ar else "Reset to Auto-Diacritized",
            icon=":material/refresh:",
            use_container_width=True,
            key=f"rst_auto_{report.job_id}_{selected_pno}",
        ):
            store["edited_texts"][selected_pno] = cur_auto.diacritized_text
            st.session_state[editor_key] = cur_auto.diacritized_text
            store["export_paths"] = {}
            st.rerun()

        if eb3.button(
            "العودة للنص الأصلي" if is_ar else "Revert Page to Original",
            icon=":material/undo:",
            use_container_width=True,
            key=f"rst_orig_{report.job_id}_{selected_pno}",
        ):
            store["edited_texts"][selected_pno] = selected_page.text
            st.session_state[editor_key] = selected_page.text
            store["export_paths"] = {}
            st.rerun()

    if store["auto_results"] or store["edited_texts"]:
        st.divider()
        st.markdown(
            section_heading_html(
                "download",
                "تصدير النسخة المشكولة (DOCX / TXT / PDF)"
                if is_ar
                else "Export Diacritized Book (DOCX / TXT / PDF)",
            ),
            unsafe_allow_html=True,
        )
        diac_count = len(store["edited_texts"])
        st.caption(
            f"الصفحات المشكولة/المعدّلة حالياً: **{diac_count}** من أصل **{len(report.pages)}** (بقية الصفحات تُدرج بنصها الأصلي دون فقدان الترتيب)."
            if is_ar
            else f"Diacritized/edited pages: **{diac_count}** of **{len(report.pages)}** (other pages stay in original text in exact order)."
        )

        if st.button(
            "تجهيز ملفات النسخة المشكولة (DOCX + TXT + PDF)"
            if is_ar
            else "Generate Diacritized Exports (DOCX + TXT + PDF)",
            icon=":material/download:",
            type="primary",
            use_container_width=True,
            key=f"btn_gen_diac_exports_{report.job_id}",
        ):
            out_dir = Path(report.output_dir) if report.output_dir else config.OUTPUT_DIR
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = sanitize_filename(Path(report.source_filename).stem, default_stem="book")
            diac_pages = _build_diacritized_page_list(report, store)

            exp_paths: Dict[str, str] = {}
            exp_errs: Dict[str, str] = {}

            with st.spinner("جاري تصدير الملفات المشكولة... / Generating diacritized DOCX, TXT, and PDF..."):
                try:
                    d_docx = export_to_docx(
                        diac_pages,
                        out_dir / f"{stem}_diacritized.docx",
                        book_title=f"{stem} (Diacritized)",
                        include_page_breaks=True,
                        include_page_headers=True,
                    )
                    exp_paths["docx"] = str(d_docx)
                except Exception as exc:
                    exp_errs["docx"] = f"فشل تصدير Word المشكول: {exc}"

                try:
                    d_txt = export_to_txt(
                        diac_pages,
                        out_dir / f"{stem}_diacritized.txt",
                        book_title=f"{stem} (Diacritized)",
                        include_page_headers=True,
                    )
                    exp_paths["txt"] = str(d_txt)
                except Exception as exc:
                    exp_errs["txt"] = f"فشل تصدير TXT المشكول: {exc}"

                try:
                    d_pdf = export_diacritized_pdf(
                        diac_pages,
                        out_dir / f"{stem}_diacritized.pdf",
                        book_title=f"{stem} (Diacritized)",
                        include_page_headers=True,
                    )
                    exp_paths["pdf"] = str(d_pdf)
                except Exception as exc:
                    exp_errs["pdf"] = f"فشل تصدير PDF المشكول: {exc}"

            store["export_paths"] = exp_paths
            store["export_errors"] = exp_errs

        exp_paths = store.get("export_paths", {})
        exp_errs = store.get("export_errors", {})
        if exp_paths or exp_errs:
            dc1, dc2, dc3 = st.columns(3)
            with dc1:
                if "docx" in exp_paths and Path(exp_paths["docx"]).is_file():
                    p = Path(exp_paths["docx"])
                    st.download_button(
                        "Word المشكول (DOCX)" if is_ar else "Diacritized Word (DOCX)",
                        data=p.read_bytes(),
                        file_name=p.name,
                        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        icon=":material/description:",
                        key=f"dl_diac_docx_{report.job_id}",
                        use_container_width=True,
                    )
                elif "docx" in exp_errs:
                    st.error(exp_errs["docx"])
            with dc2:
                if "txt" in exp_paths and Path(exp_paths["txt"]).is_file():
                    p = Path(exp_paths["txt"])
                    st.download_button(
                        "TXT المشكول (UTF-8)" if is_ar else "Diacritized TXT (UTF-8)",
                        data=p.read_bytes(),
                        file_name=p.name,
                        mime="text/plain; charset=utf-8",
                        icon=":material/article:",
                        key=f"dl_diac_txt_{report.job_id}",
                        use_container_width=True,
                    )
                elif "txt" in exp_errs:
                    st.error(exp_errs["txt"])
            with dc3:
                if "pdf" in exp_paths and Path(exp_paths["pdf"]).is_file():
                    p = Path(exp_paths["pdf"])
                    st.download_button(
                        "PDF المشكول" if is_ar else "Diacritized PDF",
                        data=p.read_bytes(),
                        file_name=p.name,
                        mime="application/pdf",
                        icon=":material/picture_as_pdf:",
                        key=f"dl_diac_pdf_{report.job_id}",
                        use_container_width=True,
                    )
                elif "pdf" in exp_errs:
                    st.error(exp_errs["pdf"])
