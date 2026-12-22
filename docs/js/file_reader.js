/* قارئ الملفات والكتب متعدد الصيغ لـ «تشكيلي» — يعمل 100% محليًّا داخل المتصفح دون رفع أي ملفات
 * الصيغ المدعومة: PDF • EPUB • DOCX • ODT • RTF • HTML/XHTML • FB2 • TXT • MD • صور صفحات الكتب
 */

import { cleanExtractedText } from "./arabic_utils.js";
import { enhanceCanvasForArabic, loadAndAnalyzePdf } from "./pdf_engine.js";

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp", "bmp"]);
const SUPPORTED_EXTS = new Set([
  "pdf",
  "epub",
  "docx",
  "odt",
  "rtf",
  "txt",
  "md",
  "html",
  "htm",
  "xhtml",
  "fb2",
  ...IMAGE_EXTS,
]);

const FORMAT_LABELS_AR = {
  pdf: "كتاب PDF",
  epub: "كتاب إلكتروني (EPUB)",
  docx: "مستند وورد (DOCX)",
  odt: "مستند نصي (ODT)",
  rtf: "ملف منسّق (RTF)",
  txt: "ملف نصي (TXT)",
  md: "ملف نصي (Markdown)",
  html: "صفحة ويب / كتاب HTML",
  htm: "صفحة ويب / كتاب HTML",
  xhtml: "صفحة ويب / كتاب XHTML",
  fb2: "كتاب إلكتروني (FB2)",
  images: "صور صفحات",
};

const MAX_PAGE_CHARS = 2400;

export function getFileExtension(filename) {
  const m = String(filename || "").toLowerCase().match(/\.([a-z0-9]+)$/);
  return m ? m[1] : "";
}

export function isSupportedFile(file) {
  const ext = getFileExtension(file?.name);
  if (SUPPORTED_EXTS.has(ext)) return true;
  if (file?.type?.startsWith("image/") || file?.type === "text/plain") return true;
  return false;
}

/** Natural Arabic/numeric sort so page_2.jpg comes before page_10.jpg */
function naturalCompare(a, b) {
  return String(a || "").localeCompare(String(b || ""), undefined, {
    numeric: true,
    sensitivity: "base",
  });
}

/** Decode bytes cleanly supporting UTF-8 BOM, UTF-16, strict UTF-8, and Arabic Windows-1256 fallback */
export function decodeArabicTextBytes(arrayBuffer) {
  const bytes = arrayBuffer instanceof Uint8Array ? arrayBuffer : new Uint8Array(arrayBuffer);
  if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
    return new TextDecoder("utf-16le").decode(bytes.subarray(2));
  }
  if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(bytes.subarray(2));
  }
  if (bytes.length >= 3 && bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) {
    return new TextDecoder("utf-8").decode(bytes.subarray(3));
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch (_) {
    try {
      return new TextDecoder("windows-1256").decode(bytes);
    } catch (__) {
      return new TextDecoder("utf-8", { fatal: false }).decode(bytes);
    }
  }
}

/** Lightweight zero-dependency ZIP archive reader using browser-native DecompressionStream('deflate-raw') */
async function readZipEntries(arrayBuffer) {
  const bytes = new Uint8Array(arrayBuffer);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);

  // Locate End of Central Directory (EOCD: 0x06054b50) scanning backwards (max 64KB comment)
  const minPos = Math.max(0, bytes.length - 65557);
  let eocdOffset = -1;
  for (let i = bytes.length - 22; i >= minPos; i--) {
    if (view.getUint32(i, true) === 0x06054b50) {
      eocdOffset = i;
      break;
    }
  }
  if (eocdOffset < 0) {
    throw new Error("الملف المضغوط غير صالح أو تالف.");
  }

  const totalEntries = view.getUint16(eocdOffset + 10, true);
  const cdOffset = view.getUint32(eocdOffset + 16, true);
  const entries = new Map();
  const utf8 = new TextDecoder("utf-8");

  let pos = cdOffset;
  for (let i = 0; i < totalEntries && pos + 46 <= bytes.length; i++) {
    if (view.getUint32(pos, true) !== 0x02014b50) break;
    const method = view.getUint16(pos + 10, true);
    const compSize = view.getUint32(pos + 20, true);
    const nameLen = view.getUint16(pos + 28, true);
    const extraLen = view.getUint16(pos + 30, true);
    const commentLen = view.getUint16(pos + 32, true);
    const localOffset = view.getUint32(pos + 42, true);

    const nameRaw = utf8.decode(bytes.subarray(pos + 46, pos + 46 + nameLen));
    const normName = nameRaw.replace(/\\/g, "/").replace(/^\.\//, "");
    entries.set(normName, { name: normName, method, compSize, localOffset });
    pos += 46 + nameLen + extraLen + commentLen;
  }

  async function getBytes(path) {
    const clean = String(path || "").replace(/\\/g, "/").replace(/^\/+/, "");
    let entry = entries.get(clean);
    if (!entry) {
      const lower = clean.toLowerCase();
      for (const [k, v] of entries.entries()) {
        if (k.toLowerCase() === lower) {
          entry = v;
          break;
        }
      }
    }
    if (!entry) return null;
    const lo = entry.localOffset;
    if (lo + 30 > bytes.length || view.getUint32(lo, true) !== 0x04034b50) {
      return null;
    }
    const localNameLen = view.getUint16(lo + 26, true);
    const localExtraLen = view.getUint16(lo + 28, true);
    const dataStart = lo + 30 + localNameLen + localExtraLen;
    const compSlice = bytes.subarray(dataStart, dataStart + entry.compSize);

    if (entry.method === 0) {
      return compSlice.slice();
    }
    if (entry.method === 8) {
      if (typeof DecompressionStream === "undefined") {
        throw new Error("متصفحك قديم ولا يدعم فك ضغط هذا النوع من الملفات.");
      }
      const stream = new Blob([compSlice]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
      return new Uint8Array(await new Response(stream).arrayBuffer());
    }
    throw new Error(`طريقة ضغط غير مدعومة داخل الملف (${entry.method}).`);
  }

  async function getText(path) {
    const raw = await getBytes(path);
    return raw ? decodeArabicTextBytes(raw) : null;
  }

  return { entries, getBytes, getText };
}

/** Split long text cleanly into balanced readable pages along paragraph boundaries */
function splitTextIntoPages(rawText, maxChars = MAX_PAGE_CHARS) {
  const cleaned = cleanExtractedText(rawText || "");
  if (!cleaned) return [];

  // Respect explicit form-feed page breaks if present
  if (cleaned.includes("\f")) {
    const rawPages = cleaned.split("\f").map((p) => cleanExtractedText(p)).filter(Boolean);
    if (rawPages.length > 0) return rawPages.flatMap((p) => splitSingleSection(p, maxChars));
  }
  return splitSingleSection(cleaned, maxChars);
}

function splitSingleSection(sectionText, maxChars = MAX_PAGE_CHARS) {
  const text = cleanExtractedText(sectionText);
  if (!text) return [];
  if (text.length <= maxChars) return [text];

  const paras = text.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
  const pages = [];
  let buf = [];
  let bufLen = 0;

  for (const para of paras) {
    if (bufLen > 0 && bufLen + para.length + 2 > maxChars) {
      pages.push(buf.join("\n\n"));
      buf = [];
      bufLen = 0;
    }
    if (para.length > maxChars) {
      // Split very long single paragraph on line breaks or sentence endings
      const lines = para.split("\n");
      let sub = "";
      for (const line of lines) {
        if (sub && sub.length + line.length + 1 > maxChars) {
          pages.push(sub.trim());
          sub = "";
        }
        if (line.length > maxChars) {
          const sentences = line.match(/[^.!؟\n]+[.!؟]*/g) || [line];
          for (const s of sentences) {
            if (sub && sub.length + s.length + 1 > maxChars) {
              pages.push(sub.trim());
              sub = "";
            }
            sub = sub ? `${sub} ${s.trim()}` : s.trim();
          }
        } else {
          sub = sub ? `${sub}\n${line}` : line;
        }
      }
      if (sub.trim()) {
        buf.push(sub.trim());
        bufLen += sub.length + 2;
      }
    } else {
      buf.push(para);
      bufLen += para.length + 2;
    }
  }
  if (buf.length) pages.push(buf.join("\n\n"));
  return pages;
}

/** Convert an HTML/XHTML string into clean paragraph-preserving Arabic text */
function extractTextFromHtml(htmlString) {
  const parser = new DOMParser();
  const doc = parser.parseFromString(htmlString, "text/html");
  doc.querySelectorAll("script, style, noscript, svg, nav, head, meta, link").forEach((el) => el.remove());

  const blocks = [];
  const blockTags = new Set([
    "P", "DIV", "H1", "H2", "H3", "H4", "H5", "H6",
    "LI", "BLOCKQUOTE", "PRE", "TR", "SECTION", "ARTICLE", "DT", "DD",
  ]);

  function walk(node, acc) {
    if (!node) return;
    if (node.nodeType === 3) {
      const t = node.nodeValue || "";
      if (t) acc.push(t);
      return;
    }
    if (node.nodeType !== 1) return;
    const tag = node.tagName.toUpperCase();
    if (tag === "BR") {
      acc.push("\n");
      return;
    }
    const isBlock = blockTags.has(tag);
    if (isBlock && acc.length > 0) {
      const joined = acc.join("").replace(/[ \t]+/g, " ").trim();
      if (joined) blocks.push(joined);
      acc.length = 0;
    }
    for (const child of node.childNodes) {
      walk(child, acc);
    }
    if (isBlock && acc.length > 0) {
      const joined = acc.join("").replace(/[ \t]+/g, " ").trim();
      if (joined) blocks.push(joined);
      acc.length = 0;
    }
  }

  const acc = [];
  walk(doc.body || doc.documentElement, acc);
  if (acc.length > 0) {
    const joined = acc.join("").replace(/[ \t]+/g, " ").trim();
    if (joined) blocks.push(joined);
  }
  return cleanExtractedText(blocks.join("\n\n"));
}

/** Resolve relative paths inside an EPUB archive */
function resolveZipPath(baseDir, href) {
  const cleanHref = decodeURIComponent(String(href || "").split("#")[0].split("?")[0]);
  const combined = baseDir ? `${baseDir}/${cleanHref}` : cleanHref;
  const parts = [];
  for (const seg of combined.split("/")) {
    if (!seg || seg === ".") continue;
    if (seg === "..") parts.pop();
    else parts.push(seg);
  }
  return parts.join("/");
}

/** Parse EPUB e-book chapters in reading order */
async function parseEpubPages(arrayBuffer) {
  const zip = await readZipEntries(arrayBuffer);
  const parser = new DOMParser();

  let opfPath = null;
  const containerXml = await zip.getText("META-INF/container.xml");
  if (containerXml) {
    const cDoc = parser.parseFromString(containerXml, "application/xml");
    const rf = cDoc.querySelector("rootfile");
    opfPath = rf?.getAttribute("full-path") || null;
  }
  if (!opfPath) {
    for (const name of zip.entries.keys()) {
      if (name.toLowerCase().endsWith(".opf")) {
        opfPath = name;
        break;
      }
    }
  }

  const chapterPaths = [];
  if (opfPath) {
    const opfXml = await zip.getText(opfPath);
    if (opfXml) {
      const opfDir = opfPath.includes("/") ? opfPath.slice(0, opfPath.lastIndexOf("/")) : "";
      const opfDoc = parser.parseFromString(opfXml, "application/xml");
      const manifestMap = new Map();
      opfDoc.querySelectorAll("manifest item").forEach((item) => {
        const id = item.getAttribute("id");
        const href = item.getAttribute("href");
        const props = item.getAttribute("properties") || "";
        const media = item.getAttribute("media-type") || "";
        if (id && href) {
          manifestMap.set(id, { href, props, media });
        }
      });

      opfDoc.querySelectorAll("spine itemref").forEach((ref) => {
        const idref = ref.getAttribute("idref");
        const linear = ref.getAttribute("linear");
        if (linear === "no") return;
        const item = manifestMap.get(idref);
        if (!item) return;
        if (item.props.includes("nav")) return;
        if (item.media && !item.media.includes("html") && !item.media.includes("xml")) return;
        chapterPaths.push(resolveZipPath(opfDir, item.href));
      });
    }
  }

  // Fallback: collect all HTML/XHTML files in natural order if spine was empty
  if (chapterPaths.length === 0) {
    const candidates = [...zip.entries.keys()]
      .filter((n) => /\.(xhtml|html|htm)$/i.test(n) && !/(^|\/)(toc|nav)\./i.test(n))
      .sort(naturalCompare);
    chapterPaths.push(...candidates);
  }

  const pages = [];
  for (const chPath of chapterPaths) {
    const html = await zip.getText(chPath);
    if (!html) continue;
    const text = extractTextFromHtml(html);
    if (!text) continue;
    pages.push(...splitSingleSection(text, 3400));
  }
  return pages;
}

/** Parse DOCX (Word) paragraphs & page breaks from word/document.xml */
async function parseDocxPages(arrayBuffer) {
  const zip = await readZipEntries(arrayBuffer);
  const docXml = await zip.getText("word/document.xml");
  if (!docXml) throw new Error("تعذّرت قراءة محتوى مستند وورد (DOCX).");

  const parser = new DOMParser();
  const xml = parser.parseFromString(docXml, "application/xml");
  const W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

  const sections = [];
  let currentParas = [];

  const flushSection = () => {
    const joined = cleanExtractedText(currentParas.join("\n\n"));
    if (joined) sections.push(joined);
    currentParas = [];
  };

  const pNodes = xml.getElementsByTagNameNS(W_NS, "p");
  const list = pNodes.length ? Array.from(pNodes) : Array.from(xml.getElementsByTagName("w:p"));

  for (const p of list) {
    let hasPageBreakBefore = false;
    let hasPageBreakAfter = false;

    const pPr = p.getElementsByTagNameNS(W_NS, "pageBreakBefore");
    if (pPr.length > 0) hasPageBreakBefore = true;

    const parts = [];
    const walkP = (node) => {
      for (const child of node.childNodes) {
        if (child.nodeType !== 1) continue;
        const ln = child.localName || child.nodeName.replace(/^.*:/, "");
        if (ln === "t") {
          parts.push(child.textContent || "");
        } else if (ln === "tab") {
          parts.push("\t");
        } else if (ln === "br" || ln === "cr") {
          const bType = child.getAttribute("w:type") || child.getAttribute("type");
          if (bType === "page") {
            hasPageBreakAfter = true;
          } else {
            parts.push("\n");
          }
        } else if (ln === "lastRenderedPageBreak") {
          hasPageBreakBefore = true;
        } else {
          walkP(child);
        }
      }
    };
    walkP(p);

    if (hasPageBreakBefore && currentParas.length > 0) {
      flushSection();
    }
    const line = parts.join("").trim();
    if (line) currentParas.push(line);
    if (hasPageBreakAfter && currentParas.length > 0) {
      flushSection();
    }
  }
  flushSection();

  if (sections.length === 0) return [];
  return sections.flatMap((sec) => splitSingleSection(sec, MAX_PAGE_CHARS));
}

/** Parse OpenDocument Text (ODT) from content.xml */
async function parseOdtPages(arrayBuffer) {
  const zip = await readZipEntries(arrayBuffer);
  const contentXml = await zip.getText("content.xml");
  if (!contentXml) throw new Error("تعذّرت قراءة محتوى ملف ODT.");

  const parser = new DOMParser();
  const xml = parser.parseFromString(contentXml, "application/xml");
  const TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0";

  const paras = [];
  const allEls = xml.getElementsByTagName("*");
  for (const el of allEls) {
    if (el.namespaceURI === TEXT_NS && (el.localName === "p" || el.localName === "h")) {
      // Skip nested paragraphs inside already-visited elements
      if (el.parentElement && el.parentElement.namespaceURI === TEXT_NS && el.parentElement.localName === "p") {
        continue;
      }
      const txt = (el.textContent || "").trim();
      if (txt) paras.push(txt);
    }
  }
  return splitTextIntoPages(paras.join("\n\n"));
}

/** Parse FictionBook (FB2) XML e-books */
function parseFb2Pages(arrayBuffer) {
  const textXml = decodeArabicTextBytes(arrayBuffer);
  const parser = new DOMParser();
  const xml = parser.parseFromString(textXml, "application/xml");
  const bodies = Array.from(xml.getElementsByTagName("body"));
  const sections = [];

  for (const body of bodies) {
    // Skip notes body if main body exists? Keep readable text cleanly.
    const secs = Array.from(body.getElementsByTagName("section"));
    const targets = secs.length ? secs : [body];
    for (const sec of targets) {
      // Avoid double-reading nested parent sections
      if (sec.getElementsByTagName("section").length > 0 && sec !== body) continue;
      const parts = [];
      for (const el of sec.querySelectorAll("title, subtitle, p, v")) {
        const t = (el.textContent || "").replace(/\s+/g, " ").trim();
        if (t) parts.push(t);
      }
      const joined = cleanExtractedText(parts.join("\n\n"));
      if (joined) sections.push(joined);
    }
  }
  return sections.flatMap((s) => splitSingleSection(s, 3200));
}

/** Pure-JS Arabic-aware RTF parser supporting \uN? Unicode & \'xx Windows-1256 hex escapes */
export function extractTextFromRtf(rtfText) {
  const skipDestinations = new Set([
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object",
    "header", "footer", "headerl", "headerr", "headerf", "footerl",
    "footerr", "footerf", "footnote", "listtable", "listoverridetable",
    "revtbl", "rsidtbl", "generator", "xmlnstbl", "datastore", "themedata",
    "colorschememapping", "latentstyles", "mmathPr", "fldinst",
  ]);
  const win1256 = new TextDecoder("windows-1256");

  const stack = [{ uc: 1, skip: false }];
  const out = [];
  let hexBuf = [];

  const flushHex = () => {
    if (hexBuf.length > 0) {
      out.push(win1256.decode(new Uint8Array(hexBuf)));
      hexBuf = [];
    }
  };

  let i = 0;
  const n = rtfText.length;
  while (i < n) {
    const ch = rtfText[i];
    const cur = stack[stack.length - 1];

    if (ch === "{") {
      flushHex();
      stack.push({ uc: cur.uc, skip: cur.skip });
      i++;
      continue;
    }
    if (ch === "}") {
      flushHex();
      if (stack.length > 1) stack.pop();
      i++;
      continue;
    }
    if (ch === "\r" || ch === "\n") {
      i++;
      continue;
    }

    if (ch === "\\") {
      i++;
      if (i >= n) break;
      const next = rtfText[i];

      if (next === "'" && i + 2 < n) {
        const hex = rtfText.slice(i + 1, i + 3);
        const byteVal = parseInt(hex, 16);
        if (!Number.isNaN(byteVal) && !cur.skip) {
          hexBuf.push(byteVal);
        }
        i += 3;
        continue;
      }

      flushHex();

      if (next === "*") {
        cur.skip = true;
        i++;
        continue;
      }
      if (next === "\\" || next === "{" || next === "}") {
        if (!cur.skip) out.push(next);
        i++;
        continue;
      }
      if (next === "~") {
        if (!cur.skip) out.push(" ");
        i++;
        continue;
      }
      if (next === "\r" || next === "\n") {
        if (!cur.skip) out.push("\n");
        i++;
        continue;
      }

      // Control word: [a-zA-Z]+ optionally followed by -?\d+ and optional single space delimiter
      const wordMatch = /^[a-zA-Z]+/.exec(rtfText.slice(i));
      if (!wordMatch) {
        i++;
        continue;
      }
      const word = wordMatch[0];
      i += word.length;

      let param = null;
      const numMatch = /^-?\d+/.exec(rtfText.slice(i));
      if (numMatch) {
        param = parseInt(numMatch[0], 10);
        i += numMatch[0].length;
      }
      if (rtfText[i] === " ") i++;

      if (skipDestinations.has(word)) {
        cur.skip = true;
        continue;
      }
      if (cur.skip) continue;

      if (word === "uc" && param !== null) {
        cur.uc = Math.max(0, param);
      } else if (word === "u" && param !== null) {
        const codeUnit = param < 0 ? param + 65536 : param;
        out.push(String.fromCharCode(codeUnit));
        // Skip the next `uc` ANSI replacement characters (e.g. '?' or \'xx)
        let skipped = 0;
        while (skipped < cur.uc && i < n) {
          if (rtfText[i] === "\\" && rtfText[i + 1] === "'" && i + 3 < n) {
            i += 4;
          } else if (rtfText[i] === "{" || rtfText[i] === "}") {
            break;
          } else {
            i++;
          }
          skipped++;
        }
      } else if (word === "par" || word === "line") {
        out.push("\n");
      } else if (word === "page") {
        out.push("\f");
      } else if (word === "tab") {
        out.push("\t");
      } else if (word === "emdash" || word === "endash") {
        out.push("—");
      } else if (word === "lquote" || word === "rquote") {
        out.push("'");
      } else if (word === "ldblquote" || word === "rdblquote") {
        out.push('"');
      }
      continue;
    }

    flushHex();
    if (!cur.skip) out.push(ch);
    i++;
  }
  flushHex();
  return out.join("");
}

/** Render an uploaded image File onto an Arabic-enhanced canvas ready for reading */
export async function renderImageFileToCanvas(file, preprocessMode = "auto", cropMargins = true) {
  const bitmap = await createImageBitmap(file);
  const maxW = 2000;
  const scale = bitmap.width > maxW ? maxW / bitmap.width : 1.0;
  const w = Math.max(1, Math.round(bitmap.width * scale));
  const h = Math.max(1, Math.round(bitmap.height * scale));

  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, w, h);
  ctx.drawImage(bitmap, 0, 0, w, h);
  bitmap.close();

  return enhanceCanvasForArabic(canvas, preprocessMode, cropMargins);
}

/** Build a unified analysis object matching loadAndAnalyzePdf() for any text/e-book/document format */
function buildTextDocumentAnalysis(fileName, fileSizeBytes, formatKey, pageTexts) {
  const pages = pageTexts.map((text, idx) => ({
    pageNumber: idx + 1,
    method: text.trim() ? "digital_extract" : "skipped_blank",
    digitalText: text,
    hasImages: false,
    arabicChars: (text.match(/[\u0600-\u06FF]/g) || []).length,
  }));
  const nonEmpty = pages.filter((p) => p.method === "digital_extract").length;
  return {
    ok: nonEmpty > 0,
    error: nonEmpty > 0 ? null : "لم يُعثر على نص قابل للقراءة داخل هذا الملف.",
    sourceType: formatKey,
    formatLabel: FORMAT_LABELS_AR[formatKey] || "ملف نصي",
    fileName,
    fileSizeBytes,
    pageCount: pages.length,
    digitalPages: nonEmpty,
    scannedPages: 0,
    blankPages: pages.length - nonEmpty,
    category: nonEmpty > 0 ? "digital" : "empty",
    pdfDoc: null,
    pages,
  };
}

/**
 * Unified entry point: inspects one file (PDF, EPUB, DOCX, ODT, RTF, HTML, FB2, TXT, MD, image)
 * or multiple page-image files and returns a single normalized analysis structure.
 */
export async function loadAndAnalyzeUploadedFiles(fileList, password = "", cachedPdfBytes = null, cachedFileName = "") {
  // Password unlock retry for a cached PDF
  if (!fileList && cachedPdfBytes) {
    const res = await loadAndAnalyzePdf(cachedPdfBytes, cachedFileName, password);
    if (res.ok) {
      res.sourceType = "pdf";
      res.formatLabel = FORMAT_LABELS_AR.pdf;
    }
    return res;
  }

  const files = Array.from(fileList || []).filter(Boolean);
  if (files.length === 0) {
    return { ok: false, error: "لم يُختَر أي ملف." };
  }

  // Case 1: One or more page images
  const allImages = files.every((f) => IMAGE_EXTS.has(getFileExtension(f.name)) || f.type?.startsWith("image/"));
  if (allImages) {
    const sorted = [...files].sort((a, b) => naturalCompare(a.name, b.name));
    const totalBytes = sorted.reduce((acc, f) => acc + (f.size || 0), 0);
    const displayName = sorted.length === 1 ? sorted[0].name : `${sorted[0].name} (+${sorted.length - 1})`;
    return {
      ok: true,
      sourceType: "images",
      formatLabel: sorted.length === 1 ? "صورة صفحة" : `صور صفحات (${sorted.length})`,
      fileName: displayName,
      fileSizeBytes: totalBytes,
      pageCount: sorted.length,
      digitalPages: 0,
      scannedPages: sorted.length,
      blankPages: 0,
      category: "scanned",
      pdfDoc: null,
      pages: sorted.map((f, idx) => ({
        pageNumber: idx + 1,
        method: "image_file",
        imageFile: f,
        digitalText: "",
        hasImages: true,
      })),
    };
  }

  // Case 2: Primary document/e-book file (use first non-image file)
  const file = files[0];
  const ext = getFileExtension(file.name);

  if (ext === "pdf" || file.type === "application/pdf") {
    const arrayBuffer = await file.arrayBuffer();
    const res = await loadAndAnalyzePdf(arrayBuffer, file.name, password);
    if (res.ok) {
      res.sourceType = "pdf";
      res.formatLabel = FORMAT_LABELS_AR.pdf;
    }
    res.rawPdfBytes = arrayBuffer;
    return res;
  }

  try {
    const arrayBuffer = await file.arrayBuffer();
    let pageTexts = [];

    if (ext === "epub") {
      pageTexts = await parseEpubPages(arrayBuffer);
    } else if (ext === "docx") {
      pageTexts = await parseDocxPages(arrayBuffer);
    } else if (ext === "odt") {
      pageTexts = await parseOdtPages(arrayBuffer);
    } else if (ext === "rtf") {
      const rtfRaw = new TextDecoder("latin1").decode(new Uint8Array(arrayBuffer));
      pageTexts = splitTextIntoPages(extractTextFromRtf(rtfRaw));
    } else if (ext === "html" || ext === "htm" || ext === "xhtml") {
      const htmlStr = decodeArabicTextBytes(arrayBuffer);
      pageTexts = splitTextIntoPages(extractTextFromHtml(htmlStr));
    } else if (ext === "fb2") {
      pageTexts = parseFb2Pages(arrayBuffer);
    } else if (ext === "txt" || ext === "md" || file.type?.startsWith("text/")) {
      const txt = decodeArabicTextBytes(arrayBuffer);
      pageTexts = splitTextIntoPages(txt);
    } else {
      return {
        ok: false,
        error: "صيغة هذا الملف غير مدعومة حاليًّا. الصيغ المدعومة: PDF وEPUB وDOCX وODT وRTF وTXT وMD وHTML وFB2 والصور.",
      };
    }

    return buildTextDocumentAnalysis(file.name, file.size, ext || "txt", pageTexts);
  } catch (err) {
    return {
      ok: false,
      error: `تعذّرت قراءة الملف (${err?.message || err}).`,
    };
  }
}
