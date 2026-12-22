"""Multi-format file and e-book reader for تشكيلي (Tashkeeli).

Supports PDF (delegated), EPUB, DOCX, ODT, RTF (with Arabic Windows-1256 & Unicode escapes),
HTML/XHTML, FB2, TXT/MD (UTF-8 & Windows-1256), and book-page images.
"""

from __future__ import annotations

import html as html_lib
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from modules.arabic_handler import clean_extracted_text, detect_text_language
from modules.models import BookAnalysis, PageAnalysis, PageType, ProcessingMethod
from modules.pdf_analyzer import analyze_pdf

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
TEXT_DOCUMENT_EXTENSIONS = {
    ".epub",
    ".docx",
    ".odt",
    ".rtf",
    ".txt",
    ".md",
    ".html",
    ".htm",
    ".xhtml",
    ".fb2",
}
SUPPORTED_EXTENSIONS = {".pdf", *TEXT_DOCUMENT_EXTENSIONS, *IMAGE_EXTENSIONS}

MAX_PAGE_CHARS = 2400

_RTF_SKIP_DESTINATIONS = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object",
    "header", "footer", "headerl", "headerr", "headerf", "footerl",
    "footerr", "footerf", "footnote", "listtable", "listoverridetable",
    "revtbl", "rsidtbl", "generator", "xmlnstbl", "datastore", "themedata",
    "colorschememapping", "latentstyles", "mmathPr", "fldinst",
}


def decode_arabic_bytes(raw: bytes) -> str:
    """Decode text bytes cleanly with BOM, strict UTF-8, and Arabic Windows-1256 fallback."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1256")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")


def _natural_sort_key(text: str) -> List[object]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def _split_single_section(section_text: str, max_chars: int = MAX_PAGE_CHARS) -> List[str]:
    text = clean_extracted_text(section_text or "")
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    pages: List[str] = []
    buf: List[str] = []
    buf_len = 0

    for para in paras:
        if buf_len > 0 and buf_len + len(para) + 2 > max_chars:
            pages.append("\n\n".join(buf))
            buf = []
            buf_len = 0
        if len(para) > max_chars:
            lines = para.split("\n")
            sub = ""
            for line in lines:
                if sub and len(sub) + len(line) + 1 > max_chars:
                    pages.append(sub.strip())
                    sub = ""
                if len(line) > max_chars:
                    for sent in re.findall(r"[^.!؟\n]+[.!؟]*", line):
                        s = sent.strip()
                        if not s:
                            continue
                        if sub and len(sub) + len(s) + 1 > max_chars:
                            pages.append(sub.strip())
                            sub = ""
                        sub = f"{sub} {s}".strip() if sub else s
                else:
                    sub = f"{sub}\n{line}" if sub else line
            if sub.strip():
                buf.append(sub.strip())
                buf_len += len(sub) + 2
        else:
            buf.append(para)
            buf_len += len(para) + 2

    if buf:
        pages.append("\n\n".join(buf))
    return pages


def _split_text_into_pages(raw_text: str, max_chars: int = MAX_PAGE_CHARS) -> List[str]:
    if not raw_text:
        return []
    if "\f" in raw_text:
        parts = [clean_extracted_text(p) for p in raw_text.split("\f")]
        non_empty = [p for p in parts if p]
        if non_empty:
            out: List[str] = []
            for p in non_empty:
                out.extend(_split_single_section(p, max_chars))
            return out
    return _split_single_section(raw_text, max_chars)


class _CleanHtmlTextParser(HTMLParser):
    _SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "head"}
    _BLOCK_TAGS = {
        "p", "div", "h1", "h2", "h3", "h4", "h5", "h6",
        "li", "blockquote", "pre", "tr", "section", "article", "dt", "dd",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._acc: List[str] = []
        self.blocks: List[str] = []

    def _flush(self) -> None:
        if self._acc:
            joined = re.sub(r"[ \t]+", " ", "".join(self._acc)).strip()
            if joined:
                self.blocks.append(joined)
            self._acc.clear()

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0:
            if t == "br":
                self._acc.append("\n")
            elif t in self._BLOCK_TAGS:
                self._flush()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._acc.append(data)

    def get_text(self) -> str:
        self._flush()
        return clean_extracted_text("\n\n".join(self.blocks))


def extract_text_from_html(html_str: str) -> str:
    """Convert an HTML/XHTML string into clean paragraph-separated text."""
    parser = _CleanHtmlTextParser()
    parser.feed(html_str)
    parser.close()
    return parser.get_text()


def extract_text_from_rtf(rtf_text: str) -> str:
    """Decode RTF text including Arabic \\uN? Unicode escapes and \\'xx Windows-1256 hex bytes."""
    stack: List[Dict[str, object]] = [{"uc": 1, "skip": False}]
    out: List[str] = []
    hex_buf = bytearray()

    def flush_hex() -> None:
        if hex_buf:
            out.append(bytes(hex_buf).decode("cp1256", errors="replace"))
            hex_buf.clear()

    i = 0
    n = len(rtf_text)
    while i < n:
        ch = rtf_text[i]
        cur = stack[-1]

        if ch == "{":
            flush_hex()
            stack.append({"uc": cur["uc"], "skip": cur["skip"]})
            i += 1
            continue
        if ch == "}":
            flush_hex()
            if len(stack) > 1:
                stack.pop()
            i += 1
            continue
        if ch in "\r\n":
            i += 1
            continue

        if ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = rtf_text[i]
            if nxt == "'" and i + 2 < n:
                hex_str = rtf_text[i + 1 : i + 3]
                try:
                    bval = int(hex_str, 16)
                    if not cur["skip"]:
                        hex_buf.append(bval)
                except ValueError:
                    pass
                i += 3
                continue

            flush_hex()

            if nxt == "*":
                cur["skip"] = True
                i += 1
                continue
            if nxt in "\\{}":
                if not cur["skip"]:
                    out.append(nxt)
                i += 1
                continue
            if nxt == "~":
                if not cur["skip"]:
                    out.append(" ")
                i += 1
                continue
            if nxt in "\r\n":
                if not cur["skip"]:
                    out.append("\n")
                i += 1
                continue

            m_word = re.match(r"[a-zA-Z]+", rtf_text[i:])
            if not m_word:
                i += 1
                continue
            word = m_word.group(0)
            i += len(word)

            param: Optional[int] = None
            m_num = re.match(r"-?\d+", rtf_text[i:])
            if m_num:
                param = int(m_num.group(0))
                i += len(m_num.group(0))
            if i < n and rtf_text[i] == " ":
                i += 1

            if word in _RTF_SKIP_DESTINATIONS:
                cur["skip"] = True
                continue
            if cur["skip"]:
                continue

            if word == "uc" and param is not None:
                cur["uc"] = max(0, param)
            elif word == "u" and param is not None:
                code_unit = param + 65536 if param < 0 else param
                out.append(chr(code_unit))
                skipped = 0
                uc_val = int(cur["uc"])  # type: ignore[arg-type]
                while skipped < uc_val and i < n:
                    if rtf_text[i] == "\\" and i + 3 < n and rtf_text[i + 1] == "'":
                        i += 4
                    elif rtf_text[i] in "{}":
                        break
                    else:
                        i += 1
                    skipped += 1
            elif word in {"par", "line"}:
                out.append("\n")
            elif word == "page":
                out.append("\f")
            elif word == "tab":
                out.append("\t")
            elif word in {"emdash", "endash"}:
                out.append("—")
            elif word in {"lquote", "rquote"}:
                out.append("'")
            elif word in {"ldblquote", "rdblquote"}:
                out.append('"')
            continue

        flush_hex()
        if not cur["skip"]:
            out.append(ch)
        i += 1

    flush_hex()
    return html_lib.unescape("".join(out))


def _resolve_zip_path(base_dir: str, href: str) -> str:
    clean_href = unquote(href.split("#")[0].split("?")[0])
    combined = f"{base_dir}/{clean_href}" if base_dir else clean_href
    parts: List[str] = []
    for seg in combined.replace("\\", "/").split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts)


def _extract_epub_pages(path: Path) -> List[str]:
    with zipfile.ZipFile(path, "r") as zf:
        names = {n.replace("\\", "/"): n for n in zf.namelist()}
        lower_map = {k.lower(): v for k, v in names.items()}

        def read_entry(target: str) -> Optional[str]:
            key = target.replace("\\", "/").lstrip("/")
            real = names.get(key) or lower_map.get(key.lower())
            if not real:
                return None
            return decode_arabic_bytes(zf.read(real))

        opf_path: Optional[str] = None
        container = read_entry("META-INF/container.xml")
        if container:
            try:
                root = ET.fromstring(container)
                for el in root.iter():
                    if el.tag.endswith("rootfile") and el.attrib.get("full-path"):
                        opf_path = el.attrib["full-path"]
                        break
            except ET.ParseError:
                pass

        if not opf_path:
            for k in names:
                if k.lower().endswith(".opf"):
                    opf_path = k
                    break

        chapter_paths: List[str] = []
        if opf_path:
            opf_xml = read_entry(opf_path)
            if opf_xml:
                opf_dir = opf_path.rsplit("/", 1)[0] if "/" in opf_path else ""
                try:
                    opf_root = ET.fromstring(opf_xml)
                    manifest: Dict[str, Tuple[str, str, str]] = {}
                    for el in opf_root.iter():
                        if el.tag.endswith("item") and el.attrib.get("id") and el.attrib.get("href"):
                            manifest[el.attrib["id"]] = (
                                el.attrib["href"],
                                el.attrib.get("properties", ""),
                                el.attrib.get("media-type", ""),
                            )
                    for el in opf_root.iter():
                        if el.tag.endswith("itemref"):
                            if el.attrib.get("linear") == "no":
                                continue
                            idref = el.attrib.get("idref", "")
                            if idref not in manifest:
                                continue
                            href, props, media = manifest[idref]
                            if "nav" in props:
                                continue
                            if media and "html" not in media and "xml" not in media:
                                continue
                            chapter_paths.append(_resolve_zip_path(opf_dir, href))
                except ET.ParseError:
                    pass

        if not chapter_paths:
            chapter_paths = sorted(
                [
                    k
                    for k in names
                    if re.search(r"\.(xhtml|html|htm)$", k, re.IGNORECASE)
                    and not re.search(r"(^|/)(toc|nav)\.", k, re.IGNORECASE)
                ],
                key=_natural_sort_key,
            )

        pages: List[str] = []
        for ch_path in chapter_paths:
            html_str = read_entry(ch_path)
            if not html_str:
                continue
            txt = extract_text_from_html(html_str)
            if txt:
                pages.extend(_split_single_section(txt, 3400))
        return pages


def _extract_docx_pages(path: Path) -> List[str]:
    from docx import Document

    doc = Document(str(path))
    paras = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                paras.append(" | ".join(cells))
    return _split_text_into_pages("\n\n".join(paras))


def _extract_odt_pages(path: Path) -> List[str]:
    with zipfile.ZipFile(path, "r") as zf:
        raw = zf.read("content.xml")
    root = ET.fromstring(decode_arabic_bytes(raw))
    ns_text = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    paras: List[str] = []
    for el in root.iter():
        if el.tag in {f"{ns_text}p", f"{ns_text}h"}:
            txt = "".join(el.itertext()).strip()
            if txt:
                paras.append(txt)
    return _split_text_into_pages("\n\n".join(paras))


def _extract_fb2_pages(path: Path) -> List[str]:
    xml_str = decode_arabic_bytes(path.read_bytes())
    root = ET.fromstring(xml_str)
    sections: List[str] = []
    for el in root.iter():
        if el.tag.endswith("section"):
            # Skip wrapper sections that contain nested sections
            if any(child.tag.endswith("section") for child in el):
                continue
            parts: List[str] = []
            for sub in el.iter():
                if sub.tag.endswith(("title", "subtitle", "p", "v")):
                    t = re.sub(r"\s+", " ", "".join(sub.itertext())).strip()
                    if t:
                        parts.append(t)
            joined = clean_extracted_text("\n\n".join(parts))
            if joined:
                sections.append(joined)
    if not sections:
        full = clean_extracted_text("\n\n".join(t.strip() for t in root.itertext() if t and t.strip()))
        return _split_text_into_pages(full)
    pages: List[str] = []
    for s in sections:
        pages.extend(_split_single_section(s, 3200))
    return pages


def extract_document_pages(file_path: Path | str) -> List[str]:
    """Extract clean ordered text pages from any supported non-PDF text/e-book document."""
    path = Path(file_path)
    ext = path.suffix.lower()

    if ext == ".epub":
        return _extract_epub_pages(path)
    if ext == ".docx":
        return _extract_docx_pages(path)
    if ext == ".odt":
        return _extract_odt_pages(path)
    if ext == ".rtf":
        rtf_str = path.read_bytes().decode("latin-1", errors="replace")
        return _split_text_into_pages(extract_text_from_rtf(rtf_str))
    if ext in {".html", ".htm", ".xhtml"}:
        return _split_text_into_pages(extract_text_from_html(decode_arabic_bytes(path.read_bytes())))
    if ext == ".fb2":
        return _extract_fb2_pages(path)
    if ext in {".txt", ".md"}:
        return _split_text_into_pages(decode_arabic_bytes(path.read_bytes()))
    raise ValueError(f"صيغة الملف غير مدعومة: {ext}")


def analyze_uploaded_file(file_path: Path | str, password: Optional[str] = None) -> BookAnalysis:
    """Analyze any supported file (PDF, EPUB, DOCX, ODT, RTF, HTML, FB2, TXT, MD, or image)."""
    path = Path(file_path)
    ext = path.suffix.lower()

    if ext == ".pdf":
        return analyze_pdf(path, password=password)

    size_bytes = path.stat().st_size if path.exists() else 0

    if ext in IMAGE_EXTENSIONS:
        pa = PageAnalysis(
            page_number=1,
            page_type=PageType.SCANNED,
            recommended_method=ProcessingMethod.OCR,
            char_count=0,
            image_count=1,
            image_coverage=1.0,
        )
        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=size_bytes,
            page_count=1,
            book_category="scanned",
            detected_language="ara",
            scanned_pages=1,
            pages=[pa],
        )

    try:
        page_texts = extract_document_pages(path)
    except Exception as exc:
        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=size_bytes,
            page_count=0,
            book_category="error",
            is_corrupted=True,
            error_message=f"تعذّرت قراءة الملف: {exc}",
        )

    if not page_texts:
        return BookAnalysis(
            file_name=path.name,
            file_size_bytes=size_bytes,
            page_count=0,
            book_category="empty",
            error_message="لم يُعثر على نص قابل للقراءة داخل هذا الملف.",
        )

    pages: List[PageAnalysis] = []
    for idx, txt in enumerate(page_texts, start=1):
        pages.append(
            PageAnalysis(
                page_number=idx,
                page_type=PageType.DIGITAL,
                recommended_method=ProcessingMethod.DIGITAL_EXTRACT,
                char_count=len(txt),
                readable_char_count=len(txt),
                readability_ratio=1.0,
            )
        )

    sample = "\n".join(page_texts[:3])[:4000]
    detected_lang = detect_text_language(sample)

    return BookAnalysis(
        file_name=path.name,
        file_size_bytes=size_bytes,
        page_count=len(pages),
        book_category="digital",
        detected_language=detected_lang,
        digital_pages=len(pages),
        pages=pages,
    )
