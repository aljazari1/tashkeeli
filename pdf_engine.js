/* معالج ملفات PDF الذكي: تحليل متوازٍ سريع + استخراج رقمي دقيق + تجهيز صور آمن للحروف العربية */

import { cleanExtractedText, computeReadability, countScripts, detectTesseractLang, isRtlText } from "./arabic_utils.js";

let pdfjsLibPromise = null;

async function getPdfJs() {
  if (!pdfjsLibPromise) {
    pdfjsLibPromise = import("https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.min.mjs").then((lib) => {
      lib.GlobalWorkerOptions.workerSrc =
        "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.worker.min.mjs";
      return lib;
    });
  }
  return pdfjsLibPromise;
}

/**
 * Reconstruct clean line- and paragraph-separated Arabic text from PDF.js textContent items,
 * respecting actual horizontal glyph gaps so adjacent runs within the same Arabic word don't split.
 */
function textContentToString(textContent) {
  const items = textContent.items || [];
  if (!items.length) return "";
  const lines = [];
  let lineText = "";
  let lastY = null;
  let lastLeft = null;
  let lastRight = null;
  let lastFontH = 12;

  const flushLine = () => {
    const trimmed = lineText.trim();
    if (trimmed) lines.push(trimmed);
    lineText = "";
    lastLeft = null;
    lastRight = null;
  };

  for (const item of items) {
    if (!item || typeof item.str !== "string") continue;
    const str = item.str;
    const tr = item.transform || [12, 0, 0, 12, 0, 0];
    const x = tr[4];
    const y = Math.round(tr[5]);
    const w = typeof item.width === "number" ? item.width : 0;
    const fontH = Math.max(6, Math.abs(tr[3]) || Math.abs(tr[0]) || 12);

    if (lastY !== null && Math.abs(y - lastY) > Math.max(4, lastFontH * 0.45)) {
      flushLine();
      if (Math.abs(y - lastY) > Math.max(20, lastFontH * 1.65)) {
        lines.push(""); // paragraph break
      }
    }

    if (str.length > 0) {
      if (!lineText) {
        lineText = str;
      } else if (str.trim() === "") {
        if (!lineText.endsWith(" ")) lineText += " ";
      } else {
        // Check visual horizontal gap between previous run and this run (works for both RTL and LTR PDFs)
        const rightGap = lastRight !== null ? x - lastRight : 999;
        const leftGap = lastLeft !== null ? lastLeft - (x + w) : 999;
        const minGap = Math.min(Math.abs(rightGap), Math.abs(leftGap));
        const spaceThreshold = Math.max(1.8, fontH * 0.16);
        const needSpace =
          !lineText.endsWith(" ") && !str.startsWith(" ") && minGap > spaceThreshold;
        lineText += (needSpace ? " " : "") + str;
      }
      lastLeft = x;
      lastRight = x + w;
      lastFontH = fontH;
    }

    if (item.hasEOL) {
      flushLine();
    }
    lastY = y;
  }
  flushLine();
  return cleanExtractedText(lines.join("\n"));
}

/**
 * Fast parallel PDF analysis: skips expensive operator-list scans on digital pages
 * and inspects pages in concurrent batches of 6.
 */
export async function loadAndAnalyzePdf(arrayBuffer, fileName, password = "") {
  const pdfjs = await getPdfJs();
  const dataCopy = new Uint8Array(arrayBuffer).slice();

  let pdfDoc;
  try {
    const loadingTask = pdfjs.getDocument({
      data: dataCopy,
      password: password || undefined,
      isEvalSupported: false,
    });
    pdfDoc = await loadingTask.promise;
  } catch (err) {
    if (err && err.name === "PasswordException") {
      return {
        ok: false,
        needsPassword: true,
        wrongPassword: err.code === 2,
        error:
          err.code === 2
            ? "كلمة المرور غير صحيحة. تحقّق منها وحاول مجدداً."
            : "هذا الملف محميّ بكلمة مرور. أدخل كلمة المرور لفتحه.",
      };
    }
    return {
      ok: false,
      corrupted: true,
      error: `تعذّر فتح الملف أو أنه تالف (${err?.message || err}).`,
    };
  }

  const pageCount = pdfDoc.numPages;
  const OPS = pdfjs.OPS;
  const pages = new Array(pageCount);

  const inspectPage = async (pno) => {
    try {
      const page = await pdfDoc.getPage(pno);
      const tc = await page.getTextContent();
      const rawText = textContentToString(tc);
      const metrics = computeReadability(rawText);

      // Only inspect operator list when text is sparse & unbroken (huge speedup on digital books!)
      let pageType = "digital";
      let method = "digital_extract";

      if (metrics.broken) {
        pageType = "scanned";
        method = "ocr";
      } else if (metrics.readable >= 25) {
        pageType = "digital";
        method = "digital_extract";
      } else {
        let hasImages = false;
        try {
          const ops = await page.getOperatorList();
          const fns = ops.fnArray;
          for (let i = 0; i < fns.length; i++) {
            const fn = fns[i];
            if (
              fn === OPS.paintImageXObject ||
              fn === OPS.paintInlineImageXObject ||
              fn === OPS.paintImageXObjectRepeat ||
              fn === OPS.paintJpegXObject
            ) {
              hasImages = true;
              break;
            }
          }
        } catch (_) {
          hasImages = metrics.readable < 25;
        }

        if (hasImages) {
          pageType = "scanned";
          method = "ocr";
        } else if (metrics.readable > 0) {
          pageType = "digital";
          method = "digital_extract";
        } else {
          pageType = "blank";
          method = "skipped_blank";
        }
      }

      pages[pno - 1] = {
        pageNumber: pno,
        pageType,
        method,
        readableChars: metrics.readable,
        hasBrokenEncoding: metrics.broken,
        digitalText: pageType === "digital" ? rawText : "",
      };
    } catch (_) {
      pages[pno - 1] = {
        pageNumber: pno,
        pageType: "scanned",
        method: "ocr",
        readableChars: 0,
        hasBrokenEncoding: false,
        digitalText: "",
      };
    }
  };

  // Analyze in parallel batches of 6 pages
  const BATCH = 6;
  for (let start = 1; start <= pageCount; start += BATCH) {
    const batch = [];
    for (let pno = start; pno < start + BATCH && pno <= pageCount; pno++) {
      batch.push(inspectPage(pno));
    }
    await Promise.all(batch);
  }

  let digitalPages = 0;
  let scannedPages = 0;
  let blankPages = 0;
  let totalAr = 0;
  let totalEn = 0;

  for (const p of pages) {
    if (p.pageType === "digital") {
      digitalPages++;
      const sc = countScripts(p.digitalText);
      totalAr += sc.ar;
      totalEn += sc.en;
    } else if (p.pageType === "scanned") {
      scannedPages++;
    } else {
      blankPages++;
    }
  }

  let detectedLanguage = "unknown";
  if (totalAr + totalEn > 0) {
    const arR = totalAr / (totalAr + totalEn);
    const enR = totalEn / (totalAr + totalEn);
    if (totalAr >= 5 && totalEn >= 5 && arR >= 0.15 && enR >= 0.15) detectedLanguage = "ara+eng";
    else detectedLanguage = arR >= 0.5 ? "ara" : "eng";
  }

  const contentPages = digitalPages + scannedPages;
  let category = "mixed";
  if (contentPages === 0) category = "empty";
  else if (scannedPages === contentPages) category = "scanned";
  else if (digitalPages === contentPages) category = "digital";

  return {
    ok: true,
    pdfDoc,
    fileName,
    fileSizeBytes: arrayBuffer.byteLength,
    pageCount,
    digitalPages,
    scannedPages,
    blankPages,
    detectedLanguage,
    category,
    pages,
  };
}

/**
 * Apply Arabic-safe automatic contrast stretching and white-margin trimming to any page canvas.
 * Shared by scanned PDF pages and uploaded page images for maximum reading accuracy and speed.
 */
export function enhanceCanvasForArabic(canvas, preprocessMode = "auto", cropMargins = true) {
  if (preprocessMode === "off" && !cropMargins) {
    return { canvas, isBlank: false };
  }

  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const w = canvas.width;
  const h = canvas.height;
  const imgData = ctx.getImageData(0, 0, w, h);
  const data = imgData.data;

  // Fast subsampled histogram + bounding-box scan (4x faster, statistically identical on megapixel scans)
  const hist = new Uint32Array(256);
  let sampleCount = 0;
  let sum = 0;
  let minX = w;
  let minY = h;
  let maxX = 0;
  let maxY = 0;

  for (let y = 0; y < h; y += 2) {
    const rowOff = y * w;
    for (let x = 0; x < w; x += 2) {
      const p = (rowOff + x) << 2;
      const g = (data[p] * 77 + data[p + 1] * 150 + data[p + 2] * 29) >> 8;
      hist[g]++;
      sum += g;
      sampleCount++;
      if (g < 235) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }

  const mean = sum / Math.max(1, sampleCount);
  let varSum = 0;
  for (let i = 0; i < 256; i++) {
    if (hist[i]) {
      const d = i - mean;
      varSum += d * d * hist[i];
    }
  }
  const std = Math.sqrt(varSum / Math.max(1, sampleCount));

  const percentile = (pct) => {
    const target = Math.floor((pct / 100) * sampleCount);
    let acc = 0;
    for (let v = 0; v < 256; v++) {
      acc += hist[v];
      if (acc >= target) return v;
    }
    return 255;
  };

  const p50 = percentile(50);
  const p90 = percentile(90);
  const p005 = percentile(0.05);

  const inkThresh = Math.max(10, p90 - 35);
  let inkPixels = 0;
  for (let v = 0; v < inkThresh; v++) inkPixels += hist[v];
  const inkRatio = inkPixels / Math.max(1, sampleCount);

  if (std < 4.5 && inkRatio < 0.0015) {
    return { canvas, isBlank: true };
  }

  // Arabic OCR (Tesseract LSTM) reads noticeably better on grayscale, contrast-stretched pages even when
  // the scan looks clean (p90 is saturated at 255 but ink/paper contrast still varies across the page).
  // "auto" therefore always normalizes; only preprocessMode === "off" skips enhancement.
  const needsEnhance = preprocessMode !== "off";
  if (needsEnhance) {
    const whitePoint = Math.max(145, p50 - 14);
    const blackPoint = Math.max(0, Math.min(p005, 50, whitePoint - 120));
    const factor = 255 / Math.max(80, whitePoint - blackPoint);
    const lut = new Uint8Array(256);
    for (let i = 0; i < 256; i++) {
      let v = Math.round((i - blackPoint) * factor);
      if (v < 0) v = 0;
      else if (v > 255) v = 255;
      lut[i] = v;
    }

    const n = w * h;
    for (let i = 0, p = 0; i < n; i++, p += 4) {
      const g = (data[p] * 77 + data[p + 1] * 150 + data[p + 2] * 29) >> 8;
      const v = lut[g];
      data[p] = v;
      data[p + 1] = v;
      data[p + 2] = v;
      data[p + 3] = 255;
    }
    ctx.putImageData(imgData, 0, 0);
  }

  // Light unsharp mask (amount 0.6, 3x3 box blur) on the grayscale page: sharpens thin Arabic strokes
  // and dots/harakat without the ringing a binary threshold would add.
  if (needsEnhance && preprocessMode !== "off") {
    const gray = new Uint8ClampedArray(w * h);
    for (let i = 0, p = 0; i < gray.length; i++, p += 4) {
      gray[i] = data[p];
    }
    const blurred = new Uint8ClampedArray(w * h);
    for (let y = 1; y < h - 1; y++) {
      const row = y * w;
      for (let x = 1; x < w - 1; x++) {
        const i = row + x;
        blurred[i] =
          (gray[i - w - 1] + gray[i - w] + gray[i - w + 1] +
            gray[i - 1] + gray[i] + gray[i + 1] +
            gray[i + w - 1] + gray[i + w] + gray[i + w + 1]) / 9;
      }
    }
    const amt = 0.6;
    for (let y = 1; y < h - 1; y++) {
      const row = y * w;
      for (let x = 1; x < w - 1; x++) {
        const i = row + x;
        const v = Math.max(0, Math.min(255, Math.round(gray[i] + amt * (gray[i] - blurred[i]))));
        const p = i << 2;
        data[p] = v;
        data[p + 1] = v;
        data[p + 2] = v;
      }
    }
    ctx.putImageData(imgData, 0, 0);
  }

  // Safe white-margin cropping (reduces scanned pixel area while keeping full Arabic letter & dot padding)
  if (cropMargins && maxX > minX && maxY > minY) {
    const pad = 34;
    const cx0 = Math.max(0, minX - pad);
    const cy0 = Math.max(0, minY - pad);
    const cx1 = Math.min(w, maxX + pad);
    const cy1 = Math.min(h, maxY + pad);
    const cw = cx1 - cx0;
    const ch = cy1 - cy0;
    if (cw > 60 && ch > 60 && cw * ch < w * h * 0.88) {
      const cropped = document.createElement("canvas");
      cropped.width = cw;
      cropped.height = ch;
      const cctx = cropped.getContext("2d");
      cctx.fillStyle = "#ffffff";
      cctx.fillRect(0, 0, cw, ch);
      cctx.drawImage(canvas, cx0, cy0, cw, ch, 0, 0, cw, ch);
      canvas.width = 1;
      canvas.height = 1;
      return { canvas: cropped, isBlank: false };
    }
  }

  return { canvas, isBlank: false };
}

/**
 * Render a PDF page onto a DPI-clamped Canvas with optimal automatic clarity for Arabic text.
 */
export async function renderPageToCanvas(
  pdfDoc,
  pageNumber,
  preprocessMode = "auto",
  cropMargins = true
) {
  const page = await pdfDoc.getPage(pageNumber);
  const baseVp = page.getViewport({ scale: 1.0 });
  // Tesseract's Arabic LSTM model is trained on ~300 DPI scans. 4.5x renders a typical A5 book page at
  // its native scan resolution (~1900-2000 px wide, ~300-320 DPI) instead of downscaling it, which
  // measurably lowers word/character error rates on scanned books.
  const targetScale = 4.5;
  const maxW = 2400;
  // Prevent giant-mediaBox PDFs from exploding into huge canvases while keeping Arabic dots crisp
  const clampedScale = Math.min(targetScale, maxW / Math.max(1, baseVp.width));
  const viewport = page.getViewport({ scale: Math.max(1.0, clampedScale) });

  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.floor(viewport.width));
  canvas.height = Math.max(1, Math.floor(viewport.height));
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  await page.render({ canvasContext: ctx, viewport }).promise;
  return enhanceCanvasForArabic(canvas, preprocessMode, cropMargins);
}

export function getDigitalPageResult(pageInfo) {
  const text = cleanExtractedText(pageInfo.digitalText || "");
  return {
    pageNumber: pageInfo.pageNumber,
    status: text ? "success" : "blank",
    method: text ? "digital_extract" : "skipped_blank",
    text,
    isRtl: isRtlText(text),
    language: detectTesseractLang(text),
    confidence: 100,
    error: null,
    pdfBytes: null,
  };
}
