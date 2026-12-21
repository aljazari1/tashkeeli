/* Arabic text normalization, RTL detection, readability scoring, and diff rendering */

export const ALL_HARAKAT_RE = /[\u064B-\u0655\u0670]/g;
const ARABIC_LETTER_RE = /[\u0621-\u063A\u0641-\u064A\u0671-\u06D3\u06FA-\u06FF\uFB50-\uFDFF\uFE70-\uFEFF]/g;
const ARABIC_PRES_RE = /[\uFB50-\uFDFF\uFE70-\uFEFF]/g;
const LATIN_LETTER_RE = /[A-Za-z\u00C0-\u024F]/g;
const DIGIT_RE = /[0-9\u0660-\u0669\u06F0-\u06F9]/g;
const READABLE_RE = /[A-Za-z0-9\u00C0-\u024F\u0600-\u06FF\uFB50-\uFDFF\uFE70-\uFEFF\s.,;:!?؟،؛«»"'()\[\]{}\-–—_/+*=<>@#%&~`^|\\°•●▪◦]/g;
const PUA_OR_REPL_RE = /[\uE000-\uF8FF\uFFFD]/g;
const CTRL_RE = /[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]/g;
const LATIN_EXT_RE = /[\u0100-\u024F]/g;
const STRAY_BIDI_RE = /[\u200B\u200E\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g;

export function stripArabicDiacritics(text) {
  return (text || "").replace(ALL_HARAKAT_RE, "");
}

export function normalizeArabicPresentationForms(text) {
  if (!text || !ARABIC_PRES_RE.test(text)) return text || "";
  return text.replace(ARABIC_PRES_RE, (ch) => ch.normalize("NFKC"));
}

export function cleanExtractedText(text) {
  if (!text) return "";
  let s = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  s = normalizeArabicPresentationForms(s);
  s = s.replace(CTRL_RE, "").replace(/\uFFFD/g, "").replace(/\u00AD/g, "").replace(STRAY_BIDI_RE, "");
  // Fix common PDF.js visual-order Lam-Alef ligature inversions (safe zero-false-positive patterns)
  s = s.replace(/األ/g, "الأ").replace(/اإل/g, "الإ").replace(/اآل/g, "الآ");
  // Standalone "ال" never occurs as an isolated Arabic word; it is inverted "لا"
  s = s.replace(/(^|[\s،؛؟.,:()«»"'\-])ال(?=[\s،؛؟.,:()«»"'\-]|$)/g, "$1لا");
  // Re-attach floating PDF diacritics separated by stray space (e.g. "أذنابا ً" -> "أذناباً")
  s = s.replace(/[ \t]+([\u064B-\u0652]+)/g, "$1");
  const lines = s.split("\n").map((ln) => {
    let cl = ln.replace(/[ \t\u00A0]+/g, " ").trim();
    cl = cl.replace(/\s+([،؛؟.,;:!?])/g, "$1");
    cl = cl.replace(/([،؛؟])([^\s\d"'»)\]}.,;:!?])/g, "$1 $2");
    return cl;
  });
  return lines.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}

export function countScripts(text) {
  if (!text) return { ar: 0, en: 0, digits: 0 };
  const ar = (text.match(ARABIC_LETTER_RE) || []).length;
  const en = (text.match(LATIN_LETTER_RE) || []).length;
  const digits = (text.match(DIGIT_RE) || []).length;
  return { ar, en, digits };
}

export function isRtlText(text) {
  const { ar, en } = countScripts(text);
  const total = ar + en;
  if (total === 0) return false;
  return ar / total >= 0.35;
}

export function detectTesseractLang(text) {
  const { ar, en } = countScripts(text);
  const total = ar + en;
  if (total === 0) return "unknown";
  const arRatio = ar / total;
  const enRatio = en / total;
  if (ar >= 3 && en >= 3 && arRatio >= 0.15 && enRatio >= 0.15) return "ara+eng";
  return arRatio >= 0.5 ? "ara" : "eng";
}

export function computeReadability(text) {
  if (!text) return { total: 0, readable: 0, ratio: 1, broken: false };
  const nonWs = text.replace(/\s+/g, "");
  const total = nonWs.length;
  if (total === 0) return { total: 0, readable: 0, ratio: 1, broken: false };

  const pua = (nonWs.match(PUA_OR_REPL_RE) || []).length;
  const ctrl = (nonWs.match(CTRL_RE) || []).length;
  const pres = (nonWs.match(ARABIC_PRES_RE) || []).length;
  const latExt = (nonWs.match(LATIN_EXT_RE) || []).length;
  const readable = (nonWs.match(READABLE_RE) || []).length;
  const { ar, en, digits } = countScripts(nonWs);
  const ratio = readable / total;
  const alnumRatio = (ar + en + digits) / total;

  let broken = false;
  if (total >= 15) {
    if (pua / total > 0.12) broken = true;
    else if (ctrl / total > 0.03) broken = true;
    else if (pres >= 5 && latExt >= 3 && latExt / Math.max(1, pres + ar) > 0.08) broken = true;
    else if (ratio < 0.65) broken = true;
    else if (alnumRatio < 0.25 && total >= 30) broken = true;
  }
  return { total, readable, ratio, broken };
}

export function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function buildComparisonHtml(original, diacritized, origHeader, diacHeader) {
  const origTokens = (original || "").split(/(\s+)/);
  const diacTokens = (diacritized || "").split(/(\s+)/);
  let origHtml = "";
  let diacHtml = "";

  if (origTokens.length !== diacTokens.length) {
    origHtml = escapeHtml(original).replace(/\n/g, "<br>");
    diacHtml = escapeHtml(diacritized).replace(/\n/g, "<br>");
  } else {
    for (let i = 0; i < origTokens.length; i++) {
      const ot = origTokens[i];
      const dt = diacTokens[i];
      if (!ot || /^\s+$/.test(ot)) {
        const ws = escapeHtml(ot).replace(/\n/g, "<br>");
        origHtml += ws;
        diacHtml += ws;
      } else if (ot !== dt) {
        origHtml += escapeHtml(ot);
        diacHtml += `<span class="tashkeel-added">${escapeHtml(dt)}</span>`;
      } else {
        const esc = escapeHtml(ot);
        origHtml += esc;
        diacHtml += esc;
      }
    }
  }

  return `
    <div class="diff-grid">
      <div class="diff-pane">
        <div class="diff-header">${escapeHtml(origHeader)}</div>
        <div class="diff-body" dir="rtl">${origHtml}</div>
      </div>
      <div class="diff-pane diff-pane-accent">
        <div class="diff-header">${escapeHtml(diacHeader)}</div>
        <div class="diff-body" dir="rtl">${diacHtml}</div>
      </div>
    </div>
  `;
}
