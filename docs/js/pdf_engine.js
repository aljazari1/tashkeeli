/* Stage 1, 2 & 3 Browser Engine: PDF.js Smart Analyzer, Digital Extractor & Arabic-Safe Canvas Preprocessor */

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
 * Reconstruct clean line- and paragraph-separated text from PDF.js textContent items.
 */
function textContentToString(textContent) {
  const items = textContent.items || [];
  if (!items.length) return "";
  const lines = [];
  let currentLine = [];
  let lastY = null;

  for (const item of items) {
    if (!item || typeof item.str !== "string") continue;
    const str = item.str;
    const y = item.transform ? Math.round(item.transform[5]) : lastY;

    if (lastY !== null && y !== null && Math.abs(y - lastY) > 4) {
      if (currentLine.length) {
        lines.push(currentLine.join(" "));
        currentLine = [];
      }
      if (Math.abs(y - lastY) > 22) {
        lines.push(""); // paragraph gap
      }
    }
    if (str.trim()) {
      currentLine.push(str);
    }
    if (item.hasEOL && currentLine.length) {
      lines.push(currentLine.join(" "));
      currentLine = [];
    }
    lastY = y;
  }
  if (currentLine.length) lines.push(currentLine.join(" "));
  return cleanExtractedText(lines.join("\n"));
}

/**
 * Stage 1: Smart PDF Analysis (100% in-browser, handles encrypted & corrupted PDFs safely).
 */
export async function loadAndAnalyzePdf(arrayBuffer, fileName, password = "") {
  const pdfjs = await getPdfJs();
  const dataCopy = new Uint8Array(arrayBuffer).slice();

  let pdfDoc;
  try {
    const loadingTask = pdfjs.getDocument({
      data: dataCopy,
      password: password || undefined,
      isEvalSupported: false, // Security: never evaluate embedded PDF JS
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
            ? "كلمة المرور غير صحيحة. تأكد وحاول مرة أخرى. / Incorrect PDF password."
            : "هذا الملف محمي بكلمة مرور. أدخل كلمة المرور المصرح بها للمتابعة. / Password-protected PDF.",
      };
    }
    return {
      ok: false,
      corrupted: true,
      error: `تعذر فتح ملف PDF أو أنه تالف (${err?.message || err}). / Unable to read PDF.`,
    };
  }

  const pageCount = pdfDoc.numPages;
  const pages = [];
  let digitalPages = 0;
  let scannedPages = 0;
  let blankPages = 0;
  let totalAr = 0;
  let totalEn = 0;

  for (let pno = 1; pno <= pageCount; pno++) {
    try {
      const page = await pdfDoc.getPage(pno);
      const tc = await page.getTextContent();
      const rawText = textContentToString(tc);
      const metrics = computeReadability(rawText);

      // Check whether page contains raster image drawing operations
      let hasImages = false;
      try {
        const ops = await page.getOperatorList();
        const OPS = pdfjs.OPS;
        hasImages = ops.fnArray.some(
          (fn) =>
            fn === OPS.paintImageXObject ||
            fn === OPS.paintInlineImageXObject ||
            fn === OPS.paintImageXObjectRepeat ||
            fn === OPS.paintJpegXObject
        );
      } catch (_) {
        hasImages = metrics.readable < 25;
      }

      let pageType = "digital";
      let method = "digital_extract";

      if (metrics.broken) {
        pageType = "scanned";
        method = "ocr";
        scannedPages++;
      } else if (metrics.readable >= 25) {
        pageType = "digital";
        method = "digital_extract";
        digitalPages++;
        const sc = countScripts(rawText);
        totalAr += sc.ar;
        totalEn += sc.en;
      } else if (hasImages) {
        pageType = "scanned";
        method = "ocr";
        scannedPages++;
      } else if (metrics.readable > 0) {
        pageType = "digital";
        method = "digital_extract";
        digitalPages++;
        const sc = countScripts(rawText);
        totalAr += sc.ar;
        totalEn += sc.en;
      } else {
        pageType = "blank";
        method = "skipped_blank";
        blankPages++;
      }

      pages.push({
        pageNumber: pno,
        pageType,
        method,
        readableChars: metrics.readable,
        hasBrokenEncoding: metrics.broken,
        digitalText: pageType === "digital" ? rawText : "",
      });
    } catch (err) {
      scannedPages++;
      pages.push({
        pageNumber: pno,
        pageType: "scanned",
        method: "ocr",
        readableChars: 0,
        hasBrokenEncoding: false,
        digitalText: "",
      });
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
 * Render a PDF page onto an HTML5 Canvas and apply optional Arabic-safe grayscale & illumination stretch.
 * Preserves Arabic dots, hamzas, and fine strokes (never uses harsh binary erosion).
 */
export async function renderPageToCanvas(pdfDoc, pageNumber, quality = "balanced", preprocessMode = "auto") {
  const scaleMap = { fast: 1.6, balanced: 2.3, high: 3.0 };
  const scale = scaleMap[quality] || 2.3;

  const page = await pdfDoc.getPage(pageNumber);
  const viewport = page.getViewport({ scale });

  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.floor(viewport.width));
  canvas.height = Math.max(1, Math.floor(viewport.height));
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  await page.render({ canvasContext: ctx, viewport }).promise;

  if (preprocessMode === "off") {
    return { canvas, isBlank: false };
  }

  const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
  const data = imgData.data;
  const n = canvas.width * canvas.height;
  const gray = new Uint8Array(n);

  // Convert to grayscale and build histogram for paper/ink diagnostics
  const hist = new Uint32Array(256);
  let sum = 0;
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const g = (data[p] * 77 + data[p + 1] * 150 + data[p + 2] * 29) >> 8;
    gray[i] = g;
    hist[g]++;
    sum += g;
  }

  const mean = sum / Math.max(1, n);
  let varSum = 0;
  for (let i = 0; i < 256; i++) {
    if (hist[i]) {
      const d = i - mean;
      varSum += d * d * hist[i];
    }
  }
  const std = Math.sqrt(varSum / Math.max(1, n));

  // Find percentiles cleanly from histogram
  const percentile = (pct) => {
    const target = Math.floor((pct / 100) * n);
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
  const inkRatio = inkPixels / Math.max(1, n);

  if (std < 4.5 && inkRatio < 0.0015) {
    return { canvas, isBlank: true };
  }

  // Arabic-safe paper-white stretch (only when yellowed/dim or preprocessMode === "always")
  const needsEnhance = preprocessMode === "always" || p90 < 235 || p50 - p005 < 155;
  if (needsEnhance) {
    const whitePoint = Math.max(145, p50 - 14);
    const blackPoint = Math.max(0, Math.min(p005, 50, whitePoint - 120));
    const span = Math.max(80, whitePoint - blackPoint);
    const factor = 255 / span;

    for (let i = 0, p = 0; i < n; i++, p += 4) {
      let v = Math.round((gray[i] - blackPoint) * factor);
      if (v < 0) v = 0;
      else if (v > 255) v = 255;
      data[p] = v;
      data[p + 1] = v;
      data[p + 2] = v;
      data[p + 3] = 255;
    }
  } else {
    // Clean grayscale only (optimal for crisp modern scans with Tesseract 5 LSTM)
    for (let i = 0, p = 0; i < n; i++, p += 4) {
      const g = gray[i];
      data[p] = g;
      data[p + 1] = g;
      data[p + 2] = g;
      data[p + 3] = 255;
    }
  }

  ctx.putImageData(imgData, 0, 0);
  return { canvas, isBlank: false };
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
