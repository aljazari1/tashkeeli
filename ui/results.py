"""Results page UI: summary metrics, downloads, RTL/LTR preview, Arabic Diacritization tab, and logs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

import streamlit as st
import streamlit.components.v1 as components

from modules.arabic_handler import is_rtl_text, render_bidi_html_paragraph
from modules.models import BlockType, ConversionReport, PageResult, PageStatus
from ui.diacritization import render_arabic_diacritization_studio
from ui.home import render_hero
from ui.i18n import t
from ui.icons import section_heading_html


def _render_copy_button(text_to_copy: str, btn_label: str, copied_label: str) -> None:
    """Render a client-side Copy-to-Clipboard button with a clean inline SVG icon."""
    js_text = json.dumps(text_to_copy)
    js_copied = json.dumps(copied_label)
    js_label = json.dumps(btn_label)
    copy_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" '
        'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="9" y="9" width="13" height="13" rx="2" ry="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
    )
    components.html(
        f"""
        <div style="margin: 0; padding: 0;">
          <button id="bttCopyBtn" style="
            background:linear-gradient(135deg, #1e5c3e, #15442d); color:#ffffff;
            border:1.5px solid #d98a1c; border-radius:10px;
            padding:0.55rem 1.2rem; font-size:0.93rem; font-weight:700; cursor:pointer;
            font-family:Cairo, Tahoma, Inter, sans-serif; width:100%;
            display:inline-flex; align-items:center; justify-content:center; gap:0.45rem;
          ">{copy_svg}<span id="bttCopyLbl">{btn_label}</span></button>
        </div>
        <script>
          const btn = document.getElementById('bttCopyBtn');
          const lbl = document.getElementById('bttCopyLbl');
          btn.addEventListener('click', async () => {{
            const payload = {js_text};
            try {{
              await navigator.clipboard.writeText(payload);
            }} catch (e) {{
              const ta = document.createElement('textarea');
              ta.value = payload;
              document.body.appendChild(ta);
              ta.select();
              document.execCommand('copy');
              document.body.removeChild(ta);
            }}
            lbl.textContent = {js_copied};
            btn.style.background = '#065f46';
            setTimeout(() => {{
              lbl.textContent = {js_label};
              btn.style.background = 'linear-gradient(135deg, #1e5c3e, #15442d)';
            }}, 2000);
          }});
        </script>
        """,
        height=48,
    )


def _status_badge_html(status: PageStatus, ui_lang: str) -> str:
    if status == PageStatus.SUCCESS:
        return f'<span class="btt-pill btt-pill-success">{t("status_success", ui_lang)}</span>'
    if status == PageStatus.NEEDS_REVIEW:
        return f'<span class="btt-pill btt-pill-warn">{t("status_needs_review", ui_lang)}</span>'
    if status == PageStatus.FAILED:
        return f'<span class="btt-pill btt-pill-err">{t("status_failed", ui_lang)}</span>'
    return f'<span class="btt-pill btt-pill-info">{t("status_blank", ui_lang)}</span>'


def _format_page_html(page: PageResult, ui_lang: str) -> str:
    """Build cleanly formatted HTML with genuine RTL/LTR directionality for a page."""
    header = (
        f'<div class="btt-preview-page-header">'
        f'<span>{t("page_label", ui_lang)} {page.page_number} • '
        f'{t("method_label", ui_lang)}: {page.method_used.value} • '
        f'{t("confidence_label", ui_lang)}: {page.confidence:.0f}%</span>'
        f'{_status_badge_html(page.status, ui_lang)}'
        f"</div>"
    )

    if page.status == PageStatus.FAILED:
        body = render_bidi_html_paragraph(
            page.error_message or "فشلت معالجة هذه الصفحة.",
            is_rtl=True,
            tag="p",
        )
        return header + f'<div style="color:#991b1b;">{body}</div>'

    if page.status == PageStatus.BLANK or not page.text.strip():
        return header + render_bidi_html_paragraph(
            "[صفحة فارغة]" if ui_lang == "ar" else "[Blank page]",
            is_rtl=(ui_lang == "ar"),
            tag="p",
        )

    parts: List[str] = [header]
    if page.blocks:
        for blk in page.blocks:
            if blk.block_type in {BlockType.CHAPTER_BREAK, BlockType.HEADING_1}:
                parts.append(render_bidi_html_paragraph(blk.text, is_rtl=blk.is_rtl, tag="h3"))
            elif blk.block_type == BlockType.HEADING_2:
                parts.append(render_bidi_html_paragraph(blk.text, is_rtl=blk.is_rtl, tag="h4"))
            else:
                parts.append(render_bidi_html_paragraph(blk.text, is_rtl=blk.is_rtl, tag="p"))
    else:
        for para in page.text.split("\n\n"):
            if para.strip():
                parts.append(render_bidi_html_paragraph(para, is_rtl=is_rtl_text(para), tag="p"))
    return "\n".join(parts)


def render_results(report: ConversionReport, ui_lang: str) -> None:
    """Render conversion results, downloads, preview, and independent Arabic Diacritization studio."""
    render_hero(ui_lang)

    top_col1, top_col2 = st.columns([3, 1.3])
    with top_col1:
        st.markdown(
            section_heading_html("book_open", f"{t('results_title', ui_lang)} — {report.source_filename}"),
            unsafe_allow_html=True,
        )
    with top_col2:
        if st.button(
            t("new_book_btn", ui_lang),
            icon=":material/arrow_back:",
            use_container_width=True,
        ):
            st.session_state["last_report"] = None
            st.rerun()

    if report.cancelled:
        st.warning(t("cancelled_banner", ui_lang))
    elif report.is_fully_successful and report.needs_review_pages == 0:
        st.success(t("success_banner", ui_lang))
    else:
        st.warning(t("partial_banner", ui_lang))

    # Summary Metrics (3+2 clean rows prevent truncation in side-pane viewports)
    r1 = st.columns(3)
    r1[0].metric(t("res_total", ui_lang), report.total_pages)
    r1[1].metric(t("res_success", ui_lang), report.succeeded_pages)
    r1[2].metric(t("res_confidence", ui_lang), f"{report.average_confidence:.1f}%")

    r2 = st.columns(2)
    r2[0].metric(t("res_review", ui_lang), report.needs_review_pages)
    r2[1].metric(t("res_failed", ui_lang), report.failed_pages)

    st.markdown("")
    tab_original, tab_tashkeel = st.tabs(
        [
            f":material/menu_book: {t('preview_title', ui_lang)}",
            (
                ":material/auto_fix_high: Arabic Diacritization (التشكيل الآلي)"
                if ui_lang == "ar"
                else ":material/auto_fix_high: Arabic Diacritization"
            ),
        ]
    )

    with tab_tashkeel:
        render_arabic_diacritization_studio(report, ui_lang)

    with tab_original:
        st.markdown(section_heading_html("download", t("downloads_title", ui_lang)), unsafe_allow_html=True)
        d1, d2, d3 = st.columns(3)

        with d1:
            if report.docx_path and Path(report.docx_path).is_file():
                docx_file = Path(report.docx_path)
                st.download_button(
                    label=t("dl_docx", ui_lang),
                    data=docx_file.read_bytes(),
                    file_name=docx_file.name,
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    icon=":material/description:",
                    use_container_width=True,
                )
            elif "docx" in report.export_errors:
                st.error(report.export_errors["docx"])
            else:
                st.caption("DOCX غير مفعّل في هذا التحويل" if ui_lang == "ar" else "DOCX not requested")

        with d2:
            if report.txt_path and Path(report.txt_path).is_file():
                txt_file = Path(report.txt_path)
                st.download_button(
                    label=t("dl_txt", ui_lang),
                    data=txt_file.read_bytes(),
                    file_name=txt_file.name,
                    mime="text/plain; charset=utf-8",
                    icon=":material/article:",
                    use_container_width=True,
                )
            elif "txt" in report.export_errors:
                st.error(report.export_errors["txt"])
            else:
                st.caption("TXT غير مفعّل في هذا التحويل" if ui_lang == "ar" else "TXT not requested")

        with d3:
            if report.searchable_pdf_path and Path(report.searchable_pdf_path).is_file():
                pdf_file = Path(report.searchable_pdf_path)
                st.download_button(
                    label=t("dl_pdf", ui_lang),
                    data=pdf_file.read_bytes(),
                    file_name=pdf_file.name,
                    mime="application/pdf",
                    icon=":material/picture_as_pdf:",
                    use_container_width=True,
                )
            elif "pdf" in report.export_errors:
                st.error(report.export_errors["pdf"])
            else:
                st.caption(
                    "PDF القابل للبحث غير متاح (تم الإيقاف أو لم يُطلب)"
                    if ui_lang == "ar"
                    else "Searchable PDF unavailable (cancelled or not requested)"
                )

        if report.output_dir:
            st.caption(
                f"مجلد حفظ النتائج المحلي: `{report.output_dir}`"
                if ui_lang == "ar"
                else f"Local output directory: `{report.output_dir}`"
            )

        st.divider()

        st.markdown(section_heading_html("file_text", t("preview_title", ui_lang)), unsafe_allow_html=True)

        f1, f2, f3 = st.columns([1.2, 1.2, 2.0])
        view_mode = f1.radio(
            t("preview_mode", ui_lang),
            options=["by_page", "all"],
            format_func=lambda k: t("view_by_page", ui_lang) if k == "by_page" else t("view_all", ui_lang),
            horizontal=True,
        )
        status_filter = f2.selectbox(
            t("filter_status", ui_lang),
            options=["all", "review", "failed"],
            format_func=lambda k: t(f"filter_{k}", ui_lang),
        )
        search_query = f3.text_input(
            "search_box",
            placeholder=t("search_placeholder", ui_lang),
            label_visibility="collapsed",
        ).strip()

        filtered_pages = list(report.pages)
        if status_filter == "review":
            filtered_pages = [p for p in filtered_pages if p.status == PageStatus.NEEDS_REVIEW]
        elif status_filter == "failed":
            filtered_pages = [p for p in filtered_pages if p.status == PageStatus.FAILED]

        if search_query:
            q_low = search_query.lower()
            filtered_pages = [p for p in filtered_pages if q_low in (p.text or "").lower()]

        if not filtered_pages:
            st.info("لا توجد صفحات مطابقة للتصفية الحالية." if ui_lang == "ar" else "No pages match the active filter.")
        else:
            if view_mode == "by_page":
                page_nums = [p.page_number for p in filtered_pages]
                if len(page_nums) > 1:
                    chosen_page_num = st.select_slider(
                        t("page_label", ui_lang),
                        options=page_nums,
                        value=page_nums[0],
                    )
                else:
                    chosen_page_num = page_nums[0]
                chosen_page = next(p for p in filtered_pages if p.page_number == chosen_page_num)
                displayed_pages = [chosen_page]
            else:
                displayed_pages = filtered_pages

            plain_displayed = "\n\n".join(
                f"--- {t('page_label', ui_lang)} {p.page_number} ---\n{p.text}" for p in displayed_pages if p.text
            ).strip()

            html_blocks = "\n".join(_format_page_html(p, ui_lang) for p in displayed_pages)
            st.markdown(f'<div class="btt-preview-box">{html_blocks}</div>', unsafe_allow_html=True)

            st.markdown("")
            cp_col1, cp_col2 = st.columns([1.4, 2.6])
            with cp_col1:
                if plain_displayed:
                    _render_copy_button(plain_displayed, t("copy_btn", ui_lang), t("copied_msg", ui_lang))

            with st.expander(
                "عرض النص الخام القابل للتحديد والنسخ المباشر" if ui_lang == "ar" else "Show Raw Copyable Text",
                icon=":material/code:",
                expanded=False,
            ):
                st.text_area(
                    "raw_text_preview",
                    value=plain_displayed,
                    height=260,
                    label_visibility="collapsed",
                )

        page_errors = [
            f"{t('page_label', ui_lang)} {p.page_number}: {p.error_message}"
            for p in report.pages
            if p.error_message
        ]
        page_warnings = [
            f"{t('page_label', ui_lang)} {p.page_number}: {w}"
            for p in report.pages
            for w in p.warnings
        ]
        all_issues = list(report.warnings) + list(report.export_errors.values()) + page_errors + page_warnings

        with st.expander(
            f"{t('errors_section', ui_lang)} ({len(all_issues)})",
            icon=":material/info:",
            expanded=bool(page_errors or report.export_errors),
        ):
            if not all_issues:
                st.success(t("no_errors", ui_lang))
            else:
                for item in all_issues:
                    st.warning(item)
