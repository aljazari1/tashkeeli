/* Stage 4 Browser Engine: Tesseract.js v5 WebAssembly OCR (100% local in browser) */

import { cleanExtractedText, detectTesseractLang, isRtlText } from "./arabic_utils.js";

export class BrowserOcrEngine {
  constructor() {
    this.worker = null;
    this.loadedLang = null;
  }

  async ensureWorker(lang, onLog = null) {
    const resolved = lang === "auto" ? "ara+eng" : lang;
    if (this.worker && this.loadedLang === resolved) {
      return this.worker;
    }
    await this.terminate();

    if (!window.Tesseract) {
      throw new Error("Tesseract.js runtime failed to load.");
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

  async recognizeCanvas(canvas, pageNumber, lang = "ara+eng", generatePdfPage = true, onLog = null) {
    try {
      const worker = await this.ensureWorker(lang, onLog);
      const outputOpts = { text: true, blocks: false, hocr: false, tsv: false, pdf: Boolean(generatePdfPage) };
      const { data } = await worker.recognize(canvas, {}, outputOpts);

      const cleaned = cleanExtractedText(data?.text || "");
      const conf = Number.isFinite(data?.confidence) ? Math.round(data.confidence * 10) / 10 : 0;

      let status = "success";
      let warning = null;
      if (!cleaned) {
        status = "needs_review";
        warning = "لم يتم التعرف على نص واضح في هذه الصفحة. / No clear text recognized on this page.";
      } else if (conf < 65) {
        status = "needs_review";
        warning = `دقة التعرف منخفضة نسبياً (${conf}%) — يُنصح بالمراجعة.`;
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
        isRtl: false,
        language: "unknown",
        confidence: 0,
        warning: null,
        error: `فشلت معالجة OCR للصفحة ${pageNumber}: ${err?.message || err}`,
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
