"""التشكيل — Offline Arabic/English Book OCR & Automatic Diacritization App."""

from __future__ import annotations

import streamlit as st

import config
from modules.arabic_diacritizer import check_diacritizer_environment
from modules.file_manager import FileManager, check_disk_space, get_directory_size_mb
from modules.ocr_engine import check_tesseract_environment
from ui.dino_art import FAVICON_PNG_PATH, get_mascot_data_uri
from ui.home import render_home
from ui.i18n import t
from ui.icons import section_heading_html, svg_icon
from ui.results import render_results

st.set_page_config(
    page_title=f"{config.APP_NAME} — {config.APP_TAGLINE}",
    page_icon=str(FAVICON_PNG_PATH) if FAVICON_PNG_PATH.is_file() else None,
    layout="wide",
    initial_sidebar_state="expanded",
)


def _inject_styles(ui_lang: str) -> None:
    """Load custom CSS and enforce RTL (Arabic) or LTR (English) direction."""
    css_text = ""
    if config.UI_STYLES_PATH.is_file():
        css_text = config.UI_STYLES_PATH.read_text(encoding="utf-8")

    direction = t("dir", ui_lang)
    align = "right" if direction == "rtl" else "left"
    dir_css = f"""
    <style>
    {css_text}
    .stApp, .main, section[data-testid="stSidebar"] {{
        direction: {direction};
        text-align: {align};
    }}
    .stMarkdown, .stText, .stAlert, label, p, h1, h2, h3, h4 {{
        text-align: {align};
    }}
    .btt-hero, .btt-hero h1, .btt-hero p, .btt-hero div {{
        text-align: center !important;
    }}
    </style>
    """
    st.markdown(dir_css, unsafe_allow_html=True)


def _render_sidebar(ui_lang: str) -> str:
    """Render sidebar with cute mascot avatar, language toggle, engine health, and privacy controls."""
    with st.sidebar:
        mascot_uri = get_mascot_data_uri()
        avatar_html = (
            f'<img src="{mascot_uri}" alt="{config.APP_NAME}" class="btt-sidebar-avatar" />'
            if mascot_uri
            else ""
        )
        st.markdown(
            f'<div class="btt-sidebar-brand">{avatar_html}'
            f'<div><h3>{t("app_name", ui_lang)}</h3>'
            f'<p>{t("edition_chip", ui_lang)} • v{config.APP_VERSION}</p></div></div>',
            unsafe_allow_html=True,
        )

        chosen_lang = st.radio(
            t("lang_label", ui_lang),
            options=["ar", "en"],
            index=0 if ui_lang == "ar" else 1,
            format_func=lambda k: "العربية (RTL)" if k == "ar" else "English (LTR)",
            horizontal=True,
        )
        if chosen_lang != ui_lang:
            st.session_state["ui_lang"] = chosen_lang
            st.rerun()

        st.divider()
        st.markdown(section_heading_html("cpu", t("sidebar_env", ui_lang)), unsafe_allow_html=True)

        env = check_tesseract_environment()
        ok_svg = svg_icon("check_circle", size=15, color="#059669")
        err_svg = svg_icon("alert_circle", size=15, color="#dc2626")

        if env.installed:
            st.markdown(
                f'<div class="btt-status-row">{ok_svg}<span>Tesseract OCR v{env.version}</span></div>'
                f'<div class="btt-status-row">{ok_svg if env.has_arabic else err_svg}<span>العربية (ara)</span>'
                f'&nbsp;|&nbsp;{ok_svg if env.has_english else err_svg}<span>English (eng)</span></div>',
                unsafe_allow_html=True,
            )
        else:
            st.error("Tesseract OCR غير مثبت" if ui_lang == "ar" else "Tesseract OCR not found")

        diac_env = check_diacritizer_environment()
        if diac_env.available:
            st.markdown(
                f'<div class="btt-status-row">{ok_svg}'
                f'<span>Arabic Diacritization (CATT-EO • {diac_env.model_size_mb} MB)</span></div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                f'<div class="btt-status-row">{err_svg}'
                f'<span>{"التشكيل الآلي: النموذج غير متوفر" if ui_lang == "ar" else "Arabic Diacritization: Missing model"}</span></div>',
                unsafe_allow_html=True,
            )

        _, free_mb = check_disk_space(config.TEMP_ROOT_DIR)
        temp_mb = get_directory_size_mb(config.TEMP_ROOT_DIR)
        st.caption(f"{t('disk_free_label', ui_lang)}: **{free_mb / 1024:.1f} GB**")
        st.caption(f"{t('temp_size_label', ui_lang)}: **{temp_mb:.2f} MB**")

        st.divider()
        st.markdown(section_heading_html("shield", t("sidebar_privacy", ui_lang)), unsafe_allow_html=True)
        st.caption(t("privacy_note", ui_lang))

        fm = FileManager()
        if st.button(
            t("clean_temp_btn", ui_lang),
            icon=":material/delete_sweep:",
            use_container_width=True,
        ):
            if st.session_state.get("active_job") is not None:
                st.warning(
                    "أوقف المعالجة الجارية أولاً قبل تنظيف الملفات المؤقتة."
                    if ui_lang == "ar"
                    else "Stop the active job before cleaning temporary files."
                )
            else:
                removed = fm.cleanup_all_temp()
                st.session_state.pop("uploaded_hash", None)
                st.session_state.pop("uploaded_path", None)
                st.session_state.pop("book_analysis", None)
                st.success(t("clean_temp_done", ui_lang).format(n=removed))

        if st.button(
            t("clear_session_btn", ui_lang),
            icon=":material/refresh:",
            use_container_width=True,
        ):
            for key in [
                "uploaded_hash",
                "uploaded_path",
                "uploaded_name",
                "pdf_password",
                "book_analysis",
                "last_report",
            ]:
                st.session_state.pop(key, None)
            st.rerun()

    return chosen_lang


def main() -> None:
    if "ui_lang" not in st.session_state:
        st.session_state["ui_lang"] = "ar"

    ui_lang = st.session_state["ui_lang"]
    _inject_styles(ui_lang)
    ui_lang = _render_sidebar(ui_lang)

    last_report = st.session_state.get("last_report")
    if last_report is not None:
        render_results(last_report, ui_lang)
    else:
        render_home(ui_lang)


if __name__ == "__main__":
    main()
