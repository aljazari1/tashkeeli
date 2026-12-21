/* محرك التعرف الضوئي العربي داخل المتصفح (Tesseract.js v5 WebAssembly) مع إعادة بناء المسافات بدقة */

import { cleanExtractedText, detectTesseractLang, isRtlText } from "./arabic_utils.js";

/**
 * Reconstruct clean line- and paragraph-separated Arabic text from Tesseract.js word/line/paragraph hierarchy.
 * Guarantees proper spaces between adjacent Arabic words instead of raw `data.text` word-merging!
 */
function reconstructTextFromBlocks(data) {
  const blocks = data?.blocks;
  if (!Array.isArray(blocks) || blocks.length === 0) {
    return data?.text || "";
  }

  const paraTexts = [];
  for (const blk of blocks) {
    const paragraphs = blk?.paragraphs || [];
    for (const par of paragraphs) {
      const lineTexts = [];
      for (const ln of par?.lines || []) {
        const words = (ln?.words || [])
          .map((w) => (w?.text || "").trim())
          .filter(Boolean);
        if (words.length > 0) {
          lineTexts.push(words.join(" "));
        } else if (ln?.text && ln.text.trim()) {
          lineTexts.push(ln.text.trim());
        }
      }
      if (lineTexts.length > 0) {
        paraTexts.push(lineTexts.join("\n"));
      }
    }
  }
  return paraTexts.length > 0 ? paraTexts.join("\n\n") : data?.text || "";
}

export class BrowserOcrEngine {
  constructor() {
    this.worker = null;
    this.loadedLang = null;
  }

  async ensureWorker(lang = "ara", onLog = null) {
    const resolved = "ara";
    if (this.worker && this.loadedLang === resolved) {
      return this.worker;
    }
    await this.terminate();

    if (!window.Tesseract) {
      throw new Error("تعذر تحميل محرك التعرف الضوئي داخل المتصفح.");
    }

    this.worker = await window.Tesseract.createWorker(resolved, 1, {
      logger: (m) => {
        if (onLog && m && m.status) {
          onLog(m);
        }
      },
    });
    await this.worker.setParameters({
      preserve_interword_spaces: "1",
    });
    this.loadedLang = resolved;
    return this.worker;
  }

  async recognizeCanvas(canvas, pageNumber, lang = "ara", generatePdfPage = true, onLog = null) {
    try {
      const worker = await this.ensureWorker(lang, onLog);
      const outputOpts = {
        text: true,
        blocks: true,
        hocr: false,
        tsv: false,
        pdf: Boolean(generatePdfPage),
      };
      const { data } = await worker.recognize(canvas, {}, outputOpts);

      const structured = reconstructTextFromBlocks(data);
      const cleaned = cleanExtractedText(structured);
      const conf = Number.isFinite(data?.confidence) ? Math.round(data.confidence * 10) / 10 : 0;

      let status = "success";
      let warning = null;
      if (!cleaned) {
        status = "needs_review";
        warning = "لم يتم التعرف على نص واضح في هذه الصفحة.";
      } else if (conf < 65) {
        status = "needs_review";
        warning = `دقة التعرف منخفضة نسبياً (${conf}%) — يُنصح بمراجعة الصفحة.`;
      }

      const pdfBytes =
        generatePdfPage && data?.pdf && data.pdf.length > 0 ? new Uint8Array(data.pdf) : null;

      return {
        pageNumber,
        status,
        method: "ocr",
        text: cleaned,
        isRtl: isRtlText(cleaned),
        language: detectTesseractLang(cleaned),
        confidence: conf,
        warning,
        error: null,
        pdfBytes,
      };
    } catch (err) {
      return {
        pageNumber,
        status: "failed",
        method: "failed",
        text: "",
        isRtl: true,
        language: "unknown",
        confidence: 0,
        warning: null,
        error: `فشلت معالجة التعرف الضوئي للصفحة ${pageNumber}: ${err?.message || err}`,
        pdfBytes: null,
      };
    }
  }

  async terminate() {
    if (this.worker) {
      try {
        await this.worker.terminate();
      } catch (_) {}
      this.worker = null;
      this.loadedLang = null;
    }
  }
}
