/* وحدة التحكم الرئيسية لمنصة «تشكيلي» — معالجة متوازية وسريعة وواجهة عربية سلسة */

import { buildComparisonHtml, escapeHtml, stripArabicDiacritics } from "./arabic_utils.js";
import { buildMergedSearchablePdf, exportDocx, exportTxt, openDiacritizedPrintPdf, triggerDownload } from "./exporters.js";
import { BrowserOcrEngine } from "./ocr_engine.js";
import { getDigitalPageResult, loadAndAnalyzePdf, renderPageToCanvas } from "./pdf_engine.js";
import { BrowserArabicDiacritizer } from "./tashkeel_engine.js";

const ocrEngine = new BrowserOcrEngine();
const diacritizer = new BrowserArabicDiacritizer("./models/catt_eo.int8.onnx");

const state = {
  activeTab: "pdf", // "pdf" | "tashkeel"
  pdfBytes: null,
  fileName: "",
  analysis: null,
  cancelRequested: false,
  isRunning: false,
  results: [],
  pdfDiacritizedApplied: false,
  previewView: "diacritized", // "diacritized" | "original" | "diff"
  searchablePdfBytes: null,
  // حالة التشكيل المباشر / التعديل اليدوي
  tashkeelSourceOriginal: "",
  tashkeelLastResult: null,
  tashkeelEditedText: "",
  tashkeelPageMode: false,
  tashkeelPageMap: new Map(),
  tashkeelResultMap: new Map(),
  tashkeelSelectedPage: 1,
};

const $ = (id) => document.getElementById(id);

const METHOD_AR = {
  digital_extract: "نص مباشر",
  ocr: "قراءة مصوّرة",
  skipped_blank: "صفحة فارغة",
  failed: "تعذّرت القراءة",
};

const STATUS_AR = {
  success: "ناجحة",
  needs_review: "تحتاج مراجعة",
  failed: "تعذّرت",
  blank: "فارغة",
};

function formatArabicPages(n) {
  if (n === 1) return "صفحة واحدة";
  if (n === 2) return "صفحتان";
  if (n >= 3 && n <= 10) return `${n} صفحات`;
  return `${n} صفحة`;
}

function formatSize(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} م.ب`;
  return `${(bytes / 1024).toFixed(1)} ك.ب`;
}

function formatElapsed(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function baseStem(name) {
  return (name || "كتاب_تشكيلي").replace(/\.pdf$/i, "").replace(/[^\w\-\u0600-\u06FF ]+/g, "_").trim() || "تشكيلي";
}

function switchTab(tabName) {
  state.activeTab = tabName;
  $("tabBtnPdf").classList.toggle("active", tabName === "pdf");
  $("tabBtnPdf").setAttribute("aria-selected", String(tabName === "pdf"));
  $("tabBtnTashkeel").classList.toggle("active", tabName === "tashkeel");
  $("tabBtnTashkeel").setAttribute("aria-selected", String(tabName === "tashkeel"));
  $("panelPdf").classList.toggle("hidden", tabName !== "pdf");
  $("panelTashkeel").classList.toggle("hidden", tabName !== "tashkeel");
  if (tabName === "tashkeel") {
    diacritizer.warmup();
  }
}

function showPdfAlert(type, message) {
  const box = $("pdfAlertBox");
  if (!message) {
    box.className = "hidden";
    box.textContent = "";
    return;
  }
  box.className = `alert alert-${type}`;
  box.textContent = message;
}

async function handlePdfFile(file, password = "") {
  if (!file && !state.pdfBytes) return;
  showPdfAlert("info", "جارٍ فحص الكتاب...");

  try {
    if (file) {
      state.fileName = file.name;
      state.pdfBytes = await file.arrayBuffer();
      state.results = [];
      state.pdfDiacritizedApplied = false;
      state.searchablePdfBytes = null;
      $("resultsSection").classList.add("hidden");
    }

    // Warm up diacritizer + Arabic lexicon in the background while analyzing PDF
    if ($("chkPdfAutoTashkeel").checked) {
      diacritizer.warmup();
    }

    const analysis = await loadAndAnalyzePdf(state.pdfBytes, state.fileName, password);

    if (!analysis.ok && analysis.needsPassword) {
      showPdfAlert("warn", analysis.error);
      $("passwordCard").classList.remove("hidden");
      $("analysisCard").classList.add("hidden");
      $("settingsCard").classList.add("hidden");
      return;
    }

    if (!analysis.ok) {
      showPdfAlert("err", analysis.error);
      $("passwordCard").classList.add("hidden");
      $("analysisCard").classList.add("hidden");
      $("settingsCard").classList.add("hidden");
      return;
    }

    state.analysis = analysis;
    $("passwordCard").classList.add("hidden");
    showPdfAlert(null, "");
    renderAnalysisCard();
    $("analysisCard").classList.remove("hidden");
    $("settingsCard").classList.remove("hidden");
  } catch (err) {
    showPdfAlert("err", `تعذّر فتح الملف: ${err?.message || err}`);
  }
}

function renderAnalysisCard() {
  const a = state.analysis;
  if (!a) return;
  const catMap = {
    digital: ["كتاب نصي جاهز", "pill-success"],
    scanned: ["كتاب مصوّر", "pill-info"],
    mixed: ["كتاب مختلط (نصي ومصوّر)", "pill-warn"],
    empty: ["لا يحتوي على نص أو صفحات قابلة للقراءة", "pill-err"],
  };
  const [label, cls] = catMap[a.category] || ["كتاب مختلط", "pill-info"];

  $("analysisBadges").innerHTML = `
    <span class="pill ${cls}">${escapeHtml(label)}</span>
    <span class="pill pill-info">${escapeHtml(a.fileName)}</span>
  `;
  $("statPages").textContent = a.pageCount;
  $("statSize").textContent = formatSize(a.fileSizeBytes);
  $("statDigital").textContent = a.digitalPages;
  $("statScanned").textContent = a.scannedPages;
  $("statBlank").textContent = a.blankPages;
}

function getPdfTashkeelOptions() {
  return {
    enabled: $("chkPdfAutoTashkeel").checked,
    preserveExisting: $("chkPdfPreserveExisting").checked,
    skipUncertain: $("chkPdfSkipUncertain").checked,
    includeCaseEnding: $("chkPdfCaseEnding").checked,
    confidenceThreshold: parseFloat($("rngPdfConfThreshold").value || "0.76"),
  };
}

/**
 * High-speed pipelined conversion:
 * - Renders & reads scanned pages concurrently across a multi-worker pool (bounded batch window).
 * - Pipelines each finished page directly into the background Tashkeel Web Worker so diacritization
 *   overlaps with remaining page reads instead of waiting sequentially!
 */
async function startConversion() {
  const a = state.analysis;
  if (!a || state.isRunning) return;

  state.isRunning = true;
  state.cancelRequested = false;
  state.results = [];
  state.pdfDiacritizedApplied = false;
  state.searchablePdfBytes = null;
  state.tashkeelPageMap.clear();
  state.tashkeelResultMap.clear();

  $("settingsCard").classList.add("hidden");
  $("resultsSection").classList.add("hidden");
  $("progressCard").classList.remove("hidden");
  $("btnStopJob").disabled = false;

  const quality = $("ocrQuality").value;
  const preprocess = $("preprocessMode").value;
  const forceOcr = $("chkForceOcr").checked;
  const wantSearchablePdf = $("chkSearchablePdf").checked;
  const tashkeelOpts = getPdfTashkeelOptions();

  const total = a.pageCount;
  let readDone = 0;
  let diacDone = 0;
  let errorsCount = 0;
  const tStart = performance.now();

  const timerId = setInterval(() => {
    $("progElapsed").textContent = formatElapsed(performance.now() - tStart);
  }, 400);

  const updateProgress = (msg, customPct = null) => {
    const readShare = tashkeelOpts.enabled ? 0.78 : 0.96;
    const diacShare = tashkeelOpts.enabled ? 0.2 : 0;
    const computedPct = Math.min(
      99,
      Math.round(((readDone / Math.max(1, total)) * readShare + (diacDone / Math.max(1, total)) * diacShare) * 100)
    );
    const pct = customPct !== null ? customPct : computedPct;
    $("progressFill").style.width = `${pct}%`;
    $("progressStatus").textContent = `${pct}% — ${msg}`;
    $("progProcessed").textContent = `${readDone} / ${total}`;
    $("progRemaining").textContent = Math.max(0, total - readDone);
    $("progErrors").textContent = errorsCount;
  };

  updateProgress("جارٍ تجهيز الكتاب...");

  // Count pages that need image reading so the worker pool sizes itself accurately
  const scannedCount = a.pages.filter((p) => (forceOcr ? true : p.method === "ocr")).length;
  const pageResultsMap = new Map();
  const pendingTashkeelJobs = [];

  // Chain diacritization jobs in order on the dedicated Tashkeel Web Worker while OCR runs in parallel!
  let diacChain = Promise.resolve();
  const enqueuePageDiacritization = (pg) => {
    if (!tashkeelOpts.enabled) return;
    if (!pg.text || !pg.text.trim()) {
      diacDone++;
      return;
    }
    const job = diacChain.then(async () => {
      if (state.cancelRequested) return;
      const dRes = await diacritizer.diacritize(pg.text, tashkeelOpts);
      if (!dRes.error) {
        pg.diacritizedText = dRes.diacritizedText;
        pg.diacResult = dRes;
        state.tashkeelPageMap.set(pg.pageNumber, dRes.diacritizedText);
        state.tashkeelResultMap.set(pg.pageNumber, dRes);
        state.pdfDiacritizedApplied = true;
      }
      diacDone++;
      updateProgress(`جارٍ تشكيل الصفحة ${pg.pageNumber}...`);
    });
    diacChain = job;
    pendingTashkeelJobs.push(job);
  };

  try {
    // Initialize OCR pool & Tashkeel Web Worker concurrently!
    const initTasks = [];
    if (tashkeelOpts.enabled) {
      initTasks.push(diacritizer.load());
    }
    if (scannedCount > 0) {
      initTasks.push(
        ocrEngine.ensurePool(scannedCount, (m) => {
          if (m.status === "loading language traineddata") {
            updateProgress("جارٍ تجهيز بيانات القراءة العربية (لمرة واحدة)...");
          }
        })
      );
    }
    if (initTasks.length) {
      await Promise.all(initTasks);
    }

    // Process pages in bounded parallel windows (up to 3 scanned pages simultaneously)
    const BATCH_WINDOW = 3;
    const scannedBuffer = [];

    const flushScannedBatch = async () => {
      if (!scannedBuffer.length) return;
      const batch = scannedBuffer.splice(0, scannedBuffer.length);
      updateProgress(`جارٍ قراءة الصفحات (${batch.map((b) => b.pageNumber).join("، ")})...`);

      await Promise.all(
        batch.map(async (pInfo) => {
          if (state.cancelRequested) return;
          const pno = pInfo.pageNumber;
          try {
            const { canvas, isBlank } = await renderPageToCanvas(
              a.pdfDoc,
              pno,
              quality,
              preprocess,
              !wantSearchablePdf
            );
            let res;
            if (isBlank) {
              res = {
                pageNumber: pno,
                status: "blank",
                method: "skipped_blank",
                text: "",
                diacritizedText: "",
                isRtl: true,
                confidence: 100,
                error: null,
                pdfBytes: null,
              };
            } else {
              res = await ocrEngine.recognizeCanvas(canvas, pno, wantSearchablePdf, scannedCount, null);
              res.diacritizedText = res.text;
              if (res.status === "failed") errorsCount++;
            }
            canvas.width = 1;
            canvas.height = 1;
            pageResultsMap.set(pno, res);
            readDone++;
            updateProgress(`اكتملت قراءة الصفحة ${pno}`);
            enqueuePageDiacritization(res);
          } catch (err) {
            errorsCount++;
            const failRes = {
              pageNumber: pno,
              status: "failed",
              method: "failed",
              text: "",
              diacritizedText: "",
              isRtl: true,
              confidence: 0,
              error: `تعذّرت قراءة الصفحة ${pno}: ${err?.message || err}`,
              pdfBytes: null,
            };
            pageResultsMap.set(pno, failRes);
            readDone++;
            diacDone++;
            updateProgress(`تعذّرت الصفحة ${pno}`);
          }
        })
      );
    };

    for (const pInfo of a.pages) {
      if (state.cancelRequested) break;
      const pno = pInfo.pageNumber;
      const effectiveMethod = forceOcr ? "ocr" : pInfo.method;

      if (effectiveMethod === "skipped_blank") {
        const res = {
          pageNumber: pno,
          status: "blank",
          method: "skipped_blank",
          text: "",
          diacritizedText: "",
          isRtl: true,
          confidence: 100,
          error: null,
          pdfBytes: null,
        };
        pageResultsMap.set(pno, res);
        readDone++;
        diacDone++;
        updateProgress(`الصفحة ${pno}: فارغة`);
      } else if (effectiveMethod === "digital_extract") {
        const res = getDigitalPageResult(pInfo);
        res.diacritizedText = res.text;
        pageResultsMap.set(pno, res);
        readDone++;
        updateProgress(`اكتملت قراءة الصفحة ${pno}`);
        enqueuePageDiacritization(res);
      } else {
        scannedBuffer.push(pInfo);
        if (scannedBuffer.length >= BATCH_WINDOW) {
          await flushScannedBatch();
        }
      }
    }

    if (!state.cancelRequested) {
      await flushScannedBatch();
    }

    // Wait for any remaining pipelined diacritization jobs on the Web Worker
    if (pendingTashkeelJobs.length > 0 && !state.cancelRequested) {
      updateProgress("جارٍ إنهاء التشكيل...");
      await Promise.all(pendingTashkeelJobs);
    }

    // Reassemble results in exact ascending page order
    state.results = a.pages
      .map((p) => pageResultsMap.get(p.pageNumber))
      .filter(Boolean);

    // Optional searchable PDF assembly
    if (wantSearchablePdf && !state.cancelRequested && state.results.length > 0) {
      updateProgress("جارٍ تجهيز ملف PDF القابل للبحث...", 99);
      try {
        state.searchablePdfBytes = await buildMergedSearchablePdf(state.pdfBytes, state.results);
      } catch (err) {
        console.warn("Searchable PDF merge error:", err);
      }
    }
  } finally {
    clearInterval(timerId);
    state.isRunning = false;
    state.previewView = state.pdfDiacritizedApplied ? "diacritized" : "original";
    $("progressCard").classList.add("hidden");
    renderPdfResults();
    $("resultsSection").classList.remove("hidden");
  }
}

function getDiacritizedPdfPages() {
  return state.results.map((pg) => ({
    ...pg,
    text: state.tashkeelPageMap.has(pg.pageNumber)
      ? state.tashkeelPageMap.get(pg.pageNumber)
      : pg.diacritizedText || pg.text,
  }));
}

function renderPdfResults() {
  const pages = state.results;
  const succeeded = pages.filter((p) => p.status === "success").length;
  const review = pages.filter((p) => p.status === "needs_review").length;
  const failed = pages.filter((p) => p.status === "failed").length;
  const confPages = pages.filter((p) => p.status === "success" || p.status === "needs_review");
  const avgConf = confPages.length
    ? (confPages.reduce((acc, p) => acc + (p.confidence || 0), 0) / confPages.length).toFixed(1)
    : "0.0";

  const banner = $("resultsBanner");
  if (state.cancelRequested) {
    banner.className = "alert alert-warn";
    banner.textContent = `أُوقِفت العملية بعد معالجة ${formatArabicPages(pages.length)} من أصل ${formatArabicPages(state.analysis?.pageCount || pages.length)}.`;
  } else if (failed > 0 || review > 0) {
    banner.className = "alert alert-warn";
    banner.textContent = `اكتملت المعالجة: ${formatArabicPages(succeeded)} ناجحة، و${formatArabicPages(review)} تحتاج مراجعة، وتعذّرت ${formatArabicPages(failed)}.`;
  } else {
    banner.className = "alert alert-success";
    banner.textContent = state.pdfDiacritizedApplied
      ? "اكتمل التشكيل بنجاح؛ يمكنك المعاينة والتعديل وتنزيل النسخة المُشَكَّلَة أو الأصلية أدناه."
      : "اكتملت القراءة بنجاح؛ يمكنك المعاينة أو التشكيل أو تنزيل الملفات أدناه.";
  }

  $("resTotal").textContent = pages.length;
  $("resSuccess").textContent = succeeded;
  $("resReview").textContent = review;
  $("resFailed").textContent = failed;
  $("resConf").textContent = `${avgConf}%`;

  $("btnDlPdf").classList.toggle("hidden", !state.searchablePdfBytes);
  $("pdfDiacDownloadsWrap").classList.toggle("hidden", !state.pdfDiacritizedApplied);
  $("previewModeSwitch").classList.toggle("hidden", !state.pdfDiacritizedApplied);
  updatePreviewModeButtons();
  renderPreviewList();
}

function updatePreviewModeButtons() {
  const modes = [
    ["btnViewDiac", "diacritized"],
    ["btnViewOrig", "original"],
    ["btnViewDiff", "diff"],
  ];
  for (const [id, m] of modes) {
    const btn = $(id);
    if (!btn) continue;
    btn.className = state.previewView === m ? "btn btn-primary" : "btn btn-secondary";
  }
}

function renderPreviewList() {
  const query = ($("previewSearch").value || "").trim().toLowerCase();
  const useDiac = state.pdfDiacritizedApplied && state.previewView === "diacritized";
  const showDiff = state.pdfDiacritizedApplied && state.previewView === "diff";

  const filtered = state.results.filter((p) => {
    if (!query) return true;
    const orig = (p.text || "").toLowerCase();
    const diac = (state.tashkeelPageMap.get(p.pageNumber) || p.diacritizedText || "").toLowerCase();
    return orig.includes(query) || diac.includes(query);
  });

  const box = $("previewBox");
  if (!filtered.length) {
    box.innerHTML = `<p style="color:#556b5d;text-align:center;">لا توجد نتائج مطابقة للبحث.</p>`;
    return;
  }

  box.innerHTML = filtered
    .map((p) => {
      const badgeCls =
        p.status === "success"
          ? "pill-success"
          : p.status === "needs_review"
            ? "pill-warn"
            : p.status === "failed"
              ? "pill-err"
              : "pill-info";
      const methodLabel = METHOD_AR[p.method] || p.method;
      const statusLabel = STATUS_AR[p.status] || p.status;
      const diacText = state.tashkeelPageMap.get(p.pageNumber) || p.diacritizedText || p.text || "";

      let body = "";
      if (p.status === "failed") {
        body = `<p style="color:#991b1b;">${escapeHtml(p.error || "تعذّرت قراءة هذه الصفحة")}</p>`;
      } else if (p.status === "blank" || !p.text) {
        body = `<p style="color:#77887f;">[صفحة فارغة]</p>`;
      } else if (showDiff) {
        body = buildComparisonHtml(p.text, diacText, "النص الأصلي", "النص المُشَكَّل");
      } else {
        const display = useDiac ? diacText : p.text;
        body = display
          .split(/\n{2,}/)
          .map((para) => `<p dir="rtl">${escapeHtml(para).replace(/\n/g, "<br>")}</p>`)
          .join("");
      }

      const diacBadge =
        state.pdfDiacritizedApplied && p.diacResult
          ? ` • دقة التشكيل: ${p.diacResult.averageConfidence}%`
          : "";

      return `
        <div class="preview-page-hdr">
          <span>صفحة ${p.pageNumber} • ${escapeHtml(methodLabel)} • الدقة ${p.confidence}%${diacBadge}</span>
          <span class="pill ${badgeCls}">${escapeHtml(statusLabel)}</span>
        </div>
        ${body}
      `;
    })
    .join("");
}

/* ==================== التشكيل المباشر والتعديل اليدوي ==================== */

function loadBookIntoTashkeelStudio() {
  if (!state.results.length) return;
  state.tashkeelPageMode = true;
  const firstTextPage = state.results.find((p) => p.text && p.text.trim()) || state.results[0];
  state.tashkeelSelectedPage = firstTextPage.pageNumber;

  const sel = $("tashkeelPageSelect");
  sel.innerHTML = state.results.map((p) => `<option value="${p.pageNumber}">صفحة ${p.pageNumber}</option>`).join("");
  sel.value = String(state.tashkeelSelectedPage);
  $("tashkeelPageBar").classList.remove("hidden");

  syncTashkeelPageSelection(state.tashkeelSelectedPage);
  switchTab("tashkeel");
}

function syncTashkeelPageSelection(pno) {
  state.tashkeelSelectedPage = pno;
  const pg = state.results.find((p) => p.pageNumber === pno);
  if (!pg) return;

  $("tashkeelInput").value = pg.text || "";
  state.tashkeelSourceOriginal = pg.text || "";

  const existingText = state.tashkeelPageMap.get(pno);
  const existingRes = state.tashkeelResultMap.get(pno);
  if (existingText && existingRes) {
    state.tashkeelLastResult = existingRes;
    state.tashkeelEditedText = existingText;
    $("tashkeelEditor").value = existingText;
    renderTashkeelComparison();
    $("tashkeelOutputArea").classList.remove("hidden");
  } else {
    state.tashkeelLastResult = null;
    $("tashkeelOutputArea").classList.add("hidden");
  }
}

function getStudioTashkeelOptions() {
  return {
    enabled: true,
    preserveExisting: $("chkPreserveExisting").checked,
    skipUncertain: $("chkSkipUncertain").checked,
    includeCaseEnding: $("chkCaseEnding").checked,
    confidenceThreshold: parseFloat($("rngConfThreshold").value || "0.76"),
  };
}

async function runSingleTashkeel() {
  const inputText = $("tashkeelInput").value;
  if (!inputText.trim()) {
    $("tashkeelAlert").className = "alert alert-warn";
    $("tashkeelAlert").textContent = "أدخل نصًّا عربيًّا أولًا لتشكيله.";
    return;
  }

  const opts = getStudioTashkeelOptions();
  state.tashkeelSourceOriginal = inputText;

  const btn = $("btnRunTashkeel");
  btn.disabled = true;
  $("tashkeelAlert").className = "alert alert-info";
  $("tashkeelAlert").textContent = "جارٍ تشكيل النص...";

  const res = await diacritizer.diacritize(inputText, opts, (_done, _total, msg) => {
    $("tashkeelAlert").textContent = msg;
  });

  btn.disabled = false;

  if (res.error) {
    $("tashkeelAlert").className = "alert alert-err";
    $("tashkeelAlert").textContent = res.error;
    return;
  }

  state.tashkeelLastResult = res;
  state.tashkeelEditedText = res.diacritizedText;
  if (state.tashkeelPageMode) {
    state.tashkeelPageMap.set(state.tashkeelSelectedPage, res.diacritizedText);
    state.tashkeelResultMap.set(state.tashkeelSelectedPage, res);
    const pg = state.results.find((p) => p.pageNumber === state.tashkeelSelectedPage);
    if (pg) {
      pg.diacritizedText = res.diacritizedText;
      pg.diacResult = res;
      state.pdfDiacritizedApplied = true;
    }
  }

  $("tashkeelAlert").className = "alert alert-success";
  $("tashkeelAlert").textContent = `اكتمل التشكيل خلال ${res.elapsedSec.toFixed(2)} ثانية (متوسط الدقة: ${res.averageConfidence}%).`;

  $("tashkeelEditor").value = res.diacritizedText;
  renderTashkeelComparison();
  $("tashkeelOutputArea").classList.remove("hidden");
}

async function runWholeBookTashkeel() {
  if (!state.results.length) return;
  const opts = getStudioTashkeelOptions();
  const btn = $("btnTashkeelAllPages");
  btn.disabled = true;
  $("tashkeelAlert").className = "alert alert-info";

  let doneCount = 0;
  for (const pg of state.results) {
    doneCount++;
    $("tashkeelAlert").textContent = `جارٍ تشكيل صفحات الكتاب (${doneCount} من ${state.results.length})...`;
    if (pg.text && pg.text.trim()) {
      const res = await diacritizer.diacritize(pg.text, opts);
      if (!res.error) {
        pg.diacritizedText = res.diacritizedText;
        pg.diacResult = res;
        state.tashkeelPageMap.set(pg.pageNumber, res.diacritizedText);
        state.tashkeelResultMap.set(pg.pageNumber, res);
        state.pdfDiacritizedApplied = true;
        if (pg.pageNumber === state.tashkeelSelectedPage) {
          state.tashkeelSourceOriginal = pg.text;
          state.tashkeelLastResult = res;
          state.tashkeelEditedText = res.diacritizedText;
          $("tashkeelEditor").value = res.diacritizedText;
        }
      }
    }
  }

  btn.disabled = false;
  $("tashkeelAlert").className = "alert alert-success";
  $("tashkeelAlert").textContent = `اكتمل تشكيل جميع صفحات الكتاب (${formatArabicPages(state.tashkeelPageMap.size)}).`;
  if (state.tashkeelLastResult) {
    renderTashkeelComparison();
    $("tashkeelOutputArea").classList.remove("hidden");
  }
}

function renderTashkeelComparison() {
  const res = state.tashkeelLastResult;
  if (!res) return;
  $("tStatArWords").textContent = res.arabicWordsTotal;
  $("tStatDiacWords").textContent = res.wordsDiacritized;
  $("tStatSkipped").textContent = res.wordsSkippedUncertain;
  $("tStatConf").textContent = `${res.averageConfidence}%`;

  const uncBox = $("uncertainWordsBox");
  if (res.uncertainWordsSample && res.uncertainWordsSample.length) {
    uncBox.classList.remove("hidden");
    uncBox.innerHTML =
      `<strong>كلمات لم تُشَكَّل لعدم الجزم بها:</strong> ` +
      res.uncertainWordsSample
        .map((u) => `<span class="pill pill-warn">${escapeHtml(u.word)} (${u.confidence}%)</span>`)
        .join(" ");
  } else {
    uncBox.classList.add("hidden");
  }

  $("tashkeelDiffBox").innerHTML = buildComparisonHtml(
    state.tashkeelSourceOriginal,
    state.tashkeelEditedText,
    "النص الأصلي",
    "النص المُشَكَّل"
  );
}

function buildDiacritizedExportPages() {
  if (state.tashkeelPageMode && state.results.length) {
    return getDiacritizedPdfPages();
  }
  return [
    {
      pageNumber: 1,
      status: "success",
      text: $("tashkeelEditor").value || state.tashkeelEditedText || $("tashkeelInput").value,
    },
  ];
}

function insertHarakaAtCursor(mark) {
  const ta = $("tashkeelEditor");
  const start = ta.selectionStart ?? ta.value.length;
  const end = ta.selectionEnd ?? ta.value.length;
  ta.value = ta.value.slice(0, start) + mark + ta.value.slice(end);
  ta.focus();
  ta.selectionStart = ta.selectionEnd = start + mark.length;
  state.tashkeelEditedText = ta.value;
  if (state.tashkeelPageMode) {
    state.tashkeelPageMap.set(state.tashkeelSelectedPage, ta.value);
    const pg = state.results.find((p) => p.pageNumber === state.tashkeelSelectedPage);
    if (pg) pg.diacritizedText = ta.value;
  }
  renderTashkeelComparison();
}

/* ==================== ربط الأحداث ==================== */

function init() {
  $("tabBtnPdf").addEventListener("click", () => {
    switchTab("pdf");
    if (state.results.length) renderPdfResults();
  });
  $("tabBtnTashkeel").addEventListener("click", () => switchTab("tashkeel"));

  // رفع ملف PDF
  const dz = $("dropzone");
  const fileInput = $("pdfFileInput");
  dz.addEventListener("click", () => fileInput.click());
  $("btnChooseFile").addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    const file = e.dataTransfer?.files?.[0];
    if (file) handlePdfFile(file);
  });
  fileInput.addEventListener("change", () => {
    const file = fileInput.files?.[0];
    if (file) handlePdfFile(file);
  });

  $("btnUnlockPdf").addEventListener("click", () => {
    handlePdfFile(null, $("pdfPasswordInput").value);
  });

  $("chkPdfAutoTashkeel").addEventListener("change", (e) => {
    $("pdfTashkeelSubOpts").classList.toggle("hidden", !e.target.checked);
  });
  $("rngPdfConfThreshold").addEventListener("input", (e) => {
    $("pdfConfValueLabel").textContent = `${Math.round(parseFloat(e.target.value) * 100)}%`;
  });

  $("btnStartConversion").addEventListener("click", startConversion);
  $("btnStopJob").addEventListener("click", () => {
    state.cancelRequested = true;
    $("btnStopJob").disabled = true;
    $("progressStatus").textContent = "جارٍ إيقاف العملية...";
  });

  $("btnNewBook").addEventListener("click", () => {
    state.analysis = null;
    state.results = [];
    state.pdfDiacritizedApplied = false;
    state.searchablePdfBytes = null;
    $("analysisCard").classList.add("hidden");
    $("settingsCard").classList.add("hidden");
    $("resultsSection").classList.add("hidden");
    $("pdfFileInput").value = "";
  });

  $("btnViewDiac").addEventListener("click", () => {
    state.previewView = "diacritized";
    updatePreviewModeButtons();
    renderPreviewList();
  });
  $("btnViewOrig").addEventListener("click", () => {
    state.previewView = "original";
    updatePreviewModeButtons();
    renderPreviewList();
  });
  $("btnViewDiff").addEventListener("click", () => {
    state.previewView = "diff";
    updatePreviewModeButtons();
    renderPreviewList();
  });

  $("previewSearch").addEventListener("input", renderPreviewList);

  $("btnCopyPreview").addEventListener("click", async () => {
    const useDiac = state.pdfDiacritizedApplied && state.previewView !== "original";
    const full = state.results
      .map((p) => {
        const body = useDiac ? state.tashkeelPageMap.get(p.pageNumber) || p.diacritizedText || p.text : p.text;
        return `--- صفحة ${p.pageNumber} ---\n${body || ""}`;
      })
      .join("\n\n")
      .trim();
    if (!full) return;
    await navigator.clipboard.writeText(full);
    const btn = $("btnCopyPreview");
    const orig = btn.textContent;
    btn.textContent = "نُسِخ النص";
    setTimeout(() => (btn.textContent = orig), 1800);
  });

  // تنزيل النسخة المُشَكَّلَة من نتائج PDF
  $("btnResDiacDocx").addEventListener("click", () =>
    exportDocx(getDiacritizedPdfPages(), `${baseStem(state.fileName)}_مشكل.docx`, {
      includePageHeaders: $("chkPageHeaders").checked,
      includePageBreaks: $("chkPageBreaks").checked,
      title: `${baseStem(state.fileName)} (مُشَكَّل)`,
    })
  );
  $("btnResDiacTxt").addEventListener("click", () =>
    exportTxt(getDiacritizedPdfPages(), `${baseStem(state.fileName)}_مشكل.txt`, $("chkPageHeaders").checked)
  );
  $("btnResDiacPdf").addEventListener("click", () =>
    openDiacritizedPrintPdf(getDiacritizedPdfPages(), baseStem(state.fileName))
  );

  // تنزيل النسخة الأصلية من نتائج PDF
  $("btnDlDocx").addEventListener("click", () =>
    exportDocx(state.results, `${baseStem(state.fileName)}.docx`, {
      includePageHeaders: $("chkPageHeaders").checked,
      includePageBreaks: $("chkPageBreaks").checked,
      title: baseStem(state.fileName),
    })
  );
  $("btnDlTxt").addEventListener("click", () =>
    exportTxt(state.results, `${baseStem(state.fileName)}.txt`, $("chkPageHeaders").checked)
  );
  $("btnDlPdf").addEventListener("click", () => {
    if (state.searchablePdfBytes) {
      triggerDownload(
        new Blob([state.searchablePdfBytes], { type: "application/pdf" }),
        `${baseStem(state.fileName)}_قابل_للبحث.pdf`
      );
    }
  });
  $("btnSendToTashkeel").addEventListener("click", loadBookIntoTashkeelStudio);

  // أحداث التشكيل المباشر
  $("rngConfThreshold").addEventListener("input", (e) => {
    $("confValueLabel").textContent = `${Math.round(parseFloat(e.target.value) * 100)}%`;
  });
  $("btnRunTashkeel").addEventListener("click", runSingleTashkeel);
  $("btnStripTashkeel").addEventListener("click", () => {
    const inp = $("tashkeelInput");
    inp.value = stripArabicDiacritics(inp.value);
    const ed = $("tashkeelEditor");
    if (ed.value) {
      ed.value = stripArabicDiacritics(ed.value);
      state.tashkeelEditedText = ed.value;
      if (state.tashkeelLastResult) renderTashkeelComparison();
    }
  });
  $("btnClearTashkeel").addEventListener("click", () => {
    $("tashkeelInput").value = "";
    $("tashkeelEditor").value = "";
    $("tashkeelAlert").className = "hidden";
    $("tashkeelOutputArea").classList.add("hidden");
    state.tashkeelLastResult = null;
    state.tashkeelEditedText = "";
  });
  $("btnTashkeelAllPages").addEventListener("click", runWholeBookTashkeel);
  $("tashkeelPageSelect").addEventListener("change", (e) => {
    syncTashkeelPageSelection(parseInt(e.target.value, 10));
  });

  $("tashkeelEditor").addEventListener("input", (e) => {
    state.tashkeelEditedText = e.target.value;
    if (state.tashkeelPageMode) {
      state.tashkeelPageMap.set(state.tashkeelSelectedPage, e.target.value);
      const pg = state.results.find((p) => p.pageNumber === state.tashkeelSelectedPage);
      if (pg) pg.diacritizedText = e.target.value;
    }
    if (state.tashkeelLastResult) renderTashkeelComparison();
  });

  document.querySelectorAll(".haraka-btn").forEach((btn) => {
    btn.addEventListener("click", () => insertHarakaAtCursor(btn.dataset.mark || ""));
  });

  $("btnCopyDiac").addEventListener("click", async () => {
    const val = $("tashkeelEditor").value;
    if (!val) return;
    await navigator.clipboard.writeText(val);
    const btn = $("btnCopyDiac");
    const orig = btn.textContent;
    btn.textContent = "نُسِخ النص";
    setTimeout(() => (btn.textContent = orig), 1800);
  });

  $("btnDlDiacDocx").addEventListener("click", () =>
    exportDocx(buildDiacritizedExportPages(), `${baseStem(state.fileName || "تشكيلي")}_مشكل.docx`, {
      includePageHeaders: state.tashkeelPageMode,
      includePageBreaks: state.tashkeelPageMode,
      title: `${baseStem(state.fileName || "تشكيلي")} (مُشَكَّل)`,
    })
  );
  $("btnDlDiacTxt").addEventListener("click", () =>
    exportTxt(
      buildDiacritizedExportPages(),
      `${baseStem(state.fileName || "تشكيلي")}_مشكل.txt`,
      state.tashkeelPageMode
    )
  );
  $("btnDlDiacPdf").addEventListener("click", () =>
    openDiacritizedPrintPdf(buildDiacritizedExportPages(), baseStem(state.fileName || "تشكيلي"))
  );

  // مثال عربي فصيح للتجربة
  $("btnSampleArabic").addEventListener("click", () => {
    $("tashkeelInput").value =
      "الحمد لله رب العالمين، والصلاة والسلام على رسوله الأمين. " +
      "إن العلم نور والجهل ظلام، وعلمت أن العلم يرفع بيوتا لا عماد لها. " +
      "كتب الطالب الدرس في الدفتر الجديد صباحا، ثم عاد إلى البيت مسرورا.";
  });
}

document.addEventListener("DOMContentLoaded", init);
