/* محرك قراءة الصفحات المصوّرة المتوازي مع التحقق المعجمي العربي الواسع */

import { correctOcrArabicWord, loadArabicLexicon, postprocessOcrArabicText } from "./arabic_lexicon.js";
import { cleanExtractedText, detectTesseractLang, isRtlText } from "./arabic_utils.js";

/**
 * Reconstruct clean line- and paragraph-separated Arabic text from word/line/paragraph hierarchy,
 * applying broad Arabic lexicon verification on low-confidence OCR words.
 */
function reconstructTextFromBlocks(data) {
  const blocks = data?.blocks;
  if (!Array.isArray(blocks) || blocks.length === 0) {
    return postprocessOcrArabicText(data?.text || "");
  }

  const paraTexts = [];
  for (const blk of blocks) {
    const paragraphs = blk?.paragraphs || [];
    for (const par of paragraphs) {
      const lineTexts = [];
      for (const ln of par?.lines || []) {
        const words = (ln?.words || [])
          .map((w) => {
            const raw = (w?.text || "").trim();
            if (!raw) return "";
            const conf = Number.isFinite(w?.confidence) ? w.confidence : 100;
            return correctOcrArabicWord(raw, conf);
          })
          .filter(Boolean);
        if (words.length > 0) {
          const joined = words.join(" ");
          const arabicChars = (joined.match(/[\u0621-\u064A]/g) || []).length;
          // Drop OCR noise lines (stray punctuation, digits, scan specks) that carry almost no Arabic text
          const lineConf = Number.isFinite(ln?.confidence) ? ln.confidence : 100;
          if (arabicChars < 4 && lineConf < 70) continue;
          lineTexts.push(joined);
        } else if (ln?.text && ln.text.trim()) {
          lineTexts.push(ln.text.trim());
        }
      }
      if (lineTexts.length > 0) {
        paraTexts.push(postprocessOcrArabicText(lineTexts.join("\n")));
      }
    }
  }
  return paraTexts.length > 0 ? paraTexts.join("\n\n") : postprocessOcrArabicText(data?.text || "");
}

export class BrowserOcrEngine {
  constructor() {
    this.scheduler = null;
    this.workers = [];
    this.initPromise = null;
  }

  _targetWorkerCount(pageCount = 1) {
    const cores = typeof navigator !== "undefined" && navigator.hardwareConcurrency ? navigator.hardwareConcurrency : 4;
    const maxPool = Math.min(3, Math.max(1, cores - 1));
    return Math.max(1, Math.min(pageCount, maxPool));
  }

  async _createSingleWorker(onLog = null) {
    const w = await window.Tesseract.createWorker("ara", 1, {
      logger: (m) => {
        if (onLog && m && m.status) onLog(m);
      },
    });
    await w.setParameters({
      preserve_interword_spaces: "1",
      tessedit_pageseg_mode: "3",
      user_defined_dpi: "300",
    });
    return w;
  }

  /**
   * Ensure a parallel pool of Tesseract workers is initialized (downloads Arabic data once via IndexedDB).
   */
  async ensurePool(scannedPageCount = 1, onLog = null) {
    if (!window.Tesseract) {
      throw new Error("تعذّر تجهيز محرك القراءة. يرجى تحديث الصفحة.");
    }
    const desired = this._targetWorkerCount(scannedPageCount);
    await loadArabicLexicon();

    if (!this.scheduler) {
      this.scheduler = window.Tesseract.createScheduler();
    }
    if (this.workers.length >= desired) {
      return this.scheduler;
    }

    // Create the first worker sequentially so ara.traineddata downloads & caches in IndexedDB once,
    // then spin up remaining workers in parallel from local IndexedDB cache!
    if (this.workers.length === 0) {
      const first = await this._createSingleWorker(onLog);
      this.workers.push(first);
      this.scheduler.addWorker(first);
    }

    const remaining = desired - this.workers.length;
    if (remaining > 0) {
      const extras = await Promise.all(
        Array.from({ length: remaining }, () => this._createSingleWorker(null))
      );
      for (const w of extras) {
        this.workers.push(w);
        this.scheduler.addWorker(w);
      }
    }

    return this.scheduler;
  }

  async recognizeCanvas(canvas, pageNumber, generatePdfPage = false, scannedPageCount = 1, onLog = null) {
    try {
      const scheduler = await this.ensurePool(scannedPageCount, onLog);
      const outputOpts = {
        text: true,
        blocks: true,
        hocr: false,
        tsv: false,
        pdf: Boolean(generatePdfPage),
      };
      const { data } = await scheduler.addJob("recognize", canvas, {}, outputOpts);

      const structured = reconstructTextFromBlocks(data);
      const cleaned = cleanExtractedText(structured);
      const conf = Number.isFinite(data?.confidence) ? Math.round(data.confidence * 10) / 10 : 0;

      let status = "success";
      let warning = null;
      if (!cleaned) {
        status = "needs_review";
        warning = "لم يُعثر على نص واضح في هذه الصفحة.";
      } else if (conf < 65) {
        status = "needs_review";
        warning = `دقة القراءة منخفضة نسبياً (${conf}%) — يُنصح بمراجعة الصفحة.`;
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
        error: `تعذّرت قراءة الصفحة ${pageNumber}: ${err?.message || err}`,
        pdfBytes: null,
      };
    }
  }

  async terminate() {
    if (this.scheduler) {
      try {
        await this.scheduler.terminate();
      } catch (_) {}
      this.scheduler = null;
      this.workers = [];
    }
  }
}
