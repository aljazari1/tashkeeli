"""Unit tests for multi-format Arabic book and document reader (EPUB, DOCX, ODT, RTF, HTML, FB2, TXT)."""

from __future__ import annotations

import zipfile
from pathlib import Path

from docx import Document

from modules.file_reader import analyze_uploaded_file, extract_document_pages, extract_text_from_rtf


def _create_sample_epub(dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>""",
        )
        zf.writestr(
            "OEBPS/content.opf",
            """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>""",
        )
        zf.writestr(
            "OEBPS/ch1.xhtml",
            """<html xmlns="http://www.w3.org/1999/xhtml"><head><style>body{color:red}</style></head>
<body><h1>الفصل الأول</h1><p>الحمد لله رب العالمين.</p></body></html>""",
        )
        zf.writestr(
            "OEBPS/ch2.xhtml",
            """<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>الفصل الثاني</h1><p>العلم نور والجهل ظلام.</p></body></html>""",
        )


def _create_sample_odt(dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "content.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
  xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
  <office:body><office:text>
    <text:h>مقدمة الكتاب</text:h>
    <text:p>كتب الطالب الدرس صباحا في المكتبة.</text:p>
  </office:text></office:body>
</office:document-content>""",
        )


def test_epub_docx_odt_fb2_html_rtf_txt_extraction(tmp_path: Path) -> None:
    # 1. EPUB
    epub_path = tmp_path / "book.epub"
    _create_sample_epub(epub_path)
    epub_pages = extract_document_pages(epub_path)
    assert len(epub_pages) == 2
    assert "الفصل الأول" in epub_pages[0] and "الحمد لله" in epub_pages[0]
    assert "العلم نور" in epub_pages[1]
    epub_analysis = analyze_uploaded_file(epub_path)
    assert epub_analysis.page_count == 2 and epub_analysis.book_category == "digital"

    # 2. DOCX
    docx_path = tmp_path / "book.docx"
    doc = Document()
    doc.add_paragraph("إن القراءة غذاء العقل والروح.")
    doc.save(str(docx_path))
    docx_pages = extract_document_pages(docx_path)
    assert len(docx_pages) == 1 and "غذاء العقل" in docx_pages[0]

    # 3. ODT
    odt_path = tmp_path / "book.odt"
    _create_sample_odt(odt_path)
    odt_pages = extract_document_pages(odt_path)
    assert len(odt_pages) == 1 and "مقدمة الكتاب" in odt_pages[0] and "المكتبة" in odt_pages[0]

    # 4. RTF (both Unicode \uN? and Windows-1256 hex bytes)
    arabic_word_cp1256 = "العربية".encode("cp1256")
    hex_escapes = "".join(f"\\'{b:02x}" for b in arabic_word_cp1256)
    rtf_content = (
        r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\uc1 "
        r"\u1575?\u1604?\u1604?\u1594?\u1577? "
        + hex_escapes
        + r"\par}"
    )
    rtf_path = tmp_path / "book.rtf"
    rtf_path.write_bytes(rtf_content.encode("latin-1"))
    rtf_decoded = extract_text_from_rtf(rtf_content)
    assert "اللغة" in rtf_decoded and "العربية" in rtf_decoded
    rtf_pages = extract_document_pages(rtf_path)
    assert len(rtf_pages) == 1 and "العربية" in rtf_pages[0]

    # 5. HTML
    html_path = tmp_path / "article.html"
    html_path.write_text(
        "<html><head><script>alert(1)</script></head><body><h1>العنوان</h1><p>نص عربي سليم.</p></body></html>",
        encoding="utf-8",
    )
    html_pages = extract_document_pages(html_path)
    assert len(html_pages) == 1 and "نص عربي سليم" in html_pages[0] and "alert" not in html_pages[0]

    # 6. FB2
    fb2_path = tmp_path / "novel.fb2"
    fb2_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<FictionBook><body><section><title><p>الباب الأول</p></title><p>في قديم الزمان كانت المكتبات عامرة.</p></section></body></FictionBook>""",
        encoding="utf-8",
    )
    fb2_pages = extract_document_pages(fb2_path)
    assert len(fb2_pages) == 1 and "الباب الأول" in fb2_pages[0] and "عامرة" in fb2_pages[0]

    # 7. TXT (UTF-8 and legacy Windows-1256 Arabic)
    txt_utf8 = tmp_path / "utf8.txt"
    txt_utf8.write_text("السلام عليكم ورحمة الله وبركاته.", encoding="utf-8")
    assert "السلام عليكم" in extract_document_pages(txt_utf8)[0]

    txt_1256 = tmp_path / "shamela_1256.txt"
    txt_1256.write_bytes("كتاب التراث العربي الأصيل.".encode("cp1256"))
    assert "التراث العربي" in extract_document_pages(txt_1256)[0]
