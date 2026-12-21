/* Main application controller for التشكيل (100% browser-native web app for GitHub Pages) */

import { buildComparisonHtml, escapeHtml, isRtlText } from "./arabic_utils.js";
import { buildMergedSearchablePdf, exportDocx, exportTxt, openDiacritizedPrintPdf, triggerDownload } from "./exporters.js";
import { I18N } from "./i18n.js";
import { BrowserOcrEngine } from "./ocr_engine.js";
import { getDigitalPageResult, loadAndAnalyzePdf, renderPageToCanvas } from "./pdf_engine.js";
import { BrowserArabicDiacritizer } from "./tashkeel_engine.js";

const ocrEngine = new BrowserOcrEngine();
const diacritizer = new BrowserArabicDiacritizer("./models/catt_eo.int8.onnx");

const state = {
  lang: "ar",
  activeTab: "pdf", // "pdf" | "tashkeel"
  pdfBytes: null,
  fileName: "",
  analysis: null,
  cancelRequested: false,
  isRunning: false,
  results: [],
  searchablePdfBytes: null,
  // Diacritization state
  tashkeelSourceOriginal: "",
  tashkeelLastResult: null,
  tashkeelEditedText: "",
  tashkeelPageMode: false, // true when working on extracted PDF pages
  tashkeelPageMap: new Map(), // pageNumber -> edited diacritized string
  tashkeelSelectedPage: 1,
};

const $ = (id) => document.getElementById(id);
const tr = (key) => (I18N[state.lang] && I18N[state.lang][key]) || I18N.ar[key] || key;

function formatSize(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

function formatElapsed(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function baseStem(name) {
  return (name || "altashkeel_book").replace(/\.pdf$/i, "").replace(/[^\w\-\u0600-\u06FF ]+/g, "_").trim() || "book";
}

function applyLocalization() {
  const dir = tr("dir");
  document.documentElement.lang = state.lang;
  document.documentElement.dir = dir;

  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    if (key) el.textContent = tr(key);
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    const key = el.getAttribute("data-i18n-placeholder");
    if (key) el.placeholder = tr(key);
  });

  if (state.analysis) renderAnalysisCard();
  if (state.results.length) renderPdfResults();
  if (state.tashkeelLastResult) renderTashkeelComparison();
}

function switchTab(tabName) {
  state.activeTab = tabName;
  $("tabBtnPdf").classList.toggle("active", tabName === "pdf");
  $("tabBtnTashkeel").classList.toggle("active", tabName === "tashkeel");
  $("panelPdf").classList.toggle("hidden", tabName !== "pdf");
  $("panelTashkeel").classList.toggle("hidden", tabName !== "tashkeel");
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
  showPdfAlert("info", state.lang === "ar" ? "جاري فحص ملف PDF وتحليل الصفحات..." : "Analyzing PDF structure...");

  try {
    if (file) {
      state.fileName = file.name;
      state.pdfBytes = await file.arrayBuffer();
      state.results = [];
      state.searchablePdfBytes = null;
      $("resultsSection").classList.add("hidden");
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

    if (analysis.detectedLanguage !== "unknown") {
      $("ocrLang").value = analysis.detectedLanguage;
    }
    $("analysisCard").classList.remove("hidden");
    $("settingsCard").classList.remove("hidden");
  } catch (err) {
    showPdfAlert("err", `تعذر تحليل الملف: ${err?.message || err}`);
  }
}

function renderAnalysisCard() {
  const a = state.analysis;
  if (!a) return;
  const catMap = {
    digital: ["catDigital", "pill-success"],
    scanned: ["catScanned", "pill-info"],
    mixed: ["catMixed", "pill-warn"],
    empty: ["catEmpty", "pill-err"],
  };
  const [catKey, cls] = catMap[a.category] || ["catMixed", "pill-info"];

  $("analysisBadges").innerHTML = `
    <span class="pill ${cls}">${escapeHtml(tr(catKey))}</span>
    <span class="pill pill-info">${escapeHtml(a.fileName)}</span>
  `;
  $("statPages").textContent = a.pageCount;
  $("statSize").textContent = formatSize(a.fileSizeBytes);
  $("statDigital").textContent = a.digitalPages;
  $("statScanned").textContent = a.scannedPages;
  $("statBlank").textContent = a.blankPages;
}

async function startConversion() {
  const a = state.analysis;
  if (!a || state.isRunning) return;

  state.isRunning = true;
  state.cancelRequested = false;
  state.results = [];
  state.searchablePdfBytes = null;

  $("settingsCard").classList.add("hidden");
  $("resultsSection").classList.add("hidden");
  $("progressCard").classList.remove("hidden");
  $("btnStopJob").disabled = false;

  const langChoice = $("ocrLang").value;
  const quality = $("ocrQuality").value;
  const preprocess = $("preprocessMode").value;
  const forceOcr = $("chkForceOcr").checked;
  const wantSearchablePdf = $("chkSearchablePdf").checked;

  const total = a.pageCount;
  let processed = 0;
  let errorsCount = 0;
  const tStart = performance.now();

  const timerId = setInterval(() => {
    $("progElapsed").textContent = formatElapsed(performance.now() - tStart);
  }, 500);

  const updateProgress = (msg) => {
    const pct = Math.min(100, Math.round((processed / Math.max(1, total)) * 100));
    $("progressFill").style.width = `${pct}%`;
    $("progressStatus").textContent = `${pct}% — ${msg}`;
    $("progProcessed").textContent = `${processed} / ${total}`;
    $("progRemaining").textContent = Math.max(0, total - processed);
    $("progErrors").textContent = errorsCount;
  };

  updateProgress(state.lang === "ar" ? "جاري تهيئة المعالجة..." : "Initializing conversion...");

  try {
    for (const pInfo of a.pages) {
      if (state.cancelRequested) break;

      const pno = pInfo.pageNumber;
      const effectiveMethod = forceOcr ? "ocr" : pInfo.method;

      if (effectiveMethod === "skipped_blank") {
        state.results.push({
          pageNumber: pno,
          status: "blank",
          method: "skipped_blank",
          text: "",
          isRtl: false,
          confidence: 100,
          error: null,
          pdfBytes: null,
        });
        processed++;
        updateProgress(`الصفحة ${pno}: فارغة`);
      } else if (effectiveMethod === "digital_extract") {
        const res = getDigitalPageResult(pInfo);
        state.results.push(res);
        processed++;
        updateProgress(`الصفحة ${pno}: استخراج نص رقمي مباشر`);
      } else {
        updateProgress(`الصفحة ${pno}: تحسين الصورة وتشغيل OCR محلياً...`);
        try {
          const { canvas, isBlank } = await renderPageToCanvas(a.pdfDoc, pno, quality, preprocess);
          if (isBlank) {
            state.results.push({
              pageNumber: pno,
              status: "blank",
              method: "skipped_blank",
              text: "",
              isRtl: false,
              confidence: 100,
              error: null,
              pdfBytes: null,
            });
          } else {
            const res = await ocrEngine.recognizeCanvas(
              canvas,
              pno,
              langChoice,
              wantSearchablePdf,
              (m) => {
                if (m.status === "loading language traineddata") {
                  updateProgress(`الصفحة ${pno}: تحميل بيانات لغة OCR للمتصفح (لمرة واحدة)...`);
                } else if (m.status === "recognizing text" && typeof m.progress === "number") {
                  updateProgress(`الصفحة ${pno}: التعرف على النص (${Math.round(m.progress * 100)}%)`);
                }
              }
            );
            if (res.status === "failed") errorsCount++;
            state.results.push(res);
          }
          // Release canvas memory immediately
          canvas.width = 1;
          canvas.height = 1;
        } catch (err) {
          errorsCount++;
          state.results.push({
            pageNumber: pno,
            status: "failed",
            method: "failed",
            text: "",
            isRtl: false,
            confidence: 0,
            error: `فشلت معالجة الصفحة ${pno}: ${err?.message || err}`,
            pdfBytes: null,
          });
        }
        processed++;
        updateProgress(`اكتملت الصفحة ${pno}`);
      }
    }

    if (wantSearchablePdf && !state.cancelRequested && state.results.length > 0) {
      updateProgress(state.lang === "ar" ? "جاري تجميع ملف PDF القابل للبحث..." : "Assembling Searchable PDF...");
      try {
        state.searchablePdfBytes = await buildMergedSearchablePdf(state.pdfBytes, state.results);
      } catch (err) {
        console.warn("Searchable PDF merge error:", err);
      }
    }
  } finally {
    clearInterval(timerId);
    state.isRunning = false;
    $("progressCard").classList.add("hidden");
    renderPdfResults();
    $("resultsSection").classList.remove("hidden");
  }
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
    banner.textContent =
      state.lang === "ar"
        ? `تم إيقاف المعالجة بأمان بعد معالجة ${pages.length} من أصل ${state.analysis?.pageCount || pages.length} صفحة.`
        : `Processing stopped safely after ${pages.length} page(s).`;
  } else if (failed > 0 || review > 0) {
    banner.className = "alert alert-warn";
    banner.textContent =
      state.lang === "ar"
        ? `اكتملت المعالجة: ${succeeded} ناجحة، ${review} تحتاج مراجعة، ${failed} فشلت.`
        : `Finished: ${succeeded} succeeded, ${review} need review, ${failed} failed.`;
  } else {
    banner.className = "alert alert-success";
    banner.textContent =
      state.lang === "ar"
        ? "اكتمل التحويل بنجاح. يمكنك معاينة النص أو نقله لاستوديو التشكيل الآلي أو تنزيل الملفات."
        : "Conversion completed successfully. Preview, diacritize, or download your files below.";
  }

  $("resTotal").textContent = pages.length;
  $("resSuccess").textContent = succeeded;
  $("resReview").textContent = review;
  $("resFailed").textContent = failed;
  $("resConf").textContent = `${avgConf}%`;

  $("btnDlPdf").classList.toggle("hidden", !state.searchablePdfBytes);
  renderPreviewList();
}

function renderPreviewList() {
  const query = ($("previewSearch").value || "").trim().toLowerCase();
  const filtered = state.results.filter((p) => !query || (p.text || "").toLowerCase().includes(query));
  const box = $("previewBox");

  if (!filtered.length) {
    box.innerHTML = `<p style="color:#556b5d;text-align:center;">${
      state.lang === "ar" ? "لا توجد صفحات مطابقة للبحث." : "No matching pages."
    }</p>`;
    return;
  }

  box.innerHTML = filtered
    .map((p) => {
      const dir = p.isRtl ? "rtl" : "ltr";
      const badgeCls =
        p.status === "success"
          ? "pill-success"
          : p.status === "needs_review"
            ? "pill-warn"
            : p.status === "failed"
              ? "pill-err"
              : "pill-info";
      const body =
        p.status === "failed"
          ? `<p style="color:#991b1b;">${escapeHtml(p.error || "فشلت المعالجة")}</p>`
          : p.status === "blank" || !p.text
            ? `<p style="color:#77887f;">[${state.lang === "ar" ? "صفحة فارغة" : "Blank page"}]</p>`
            : p.text
                .split(/\n{2,}/)
                .map((para) => `<p dir="${isRtlText(para) ? "rtl" : dir}">${escapeHtml(para).replace(/\n/g, "<br>")}</p>`)
                .join("");
      return `
        <div class="preview-page-hdr">
          <span>${tr("pageLabel") || (state.lang === "ar" ? "صفحة" : "Page")} ${p.pageNumber} • ${escapeHtml(p.method)} • ${p.confidence}%</span>
          <span class="pill ${badgeCls}">${escapeHtml(p.status)}</span>
        </div>
        ${body}
      `;
    })
    .join("");
}

/* ==================== Arabic Automatic Diacritization Studio ==================== */

function loadBookIntoTashkeelStudio() {
  if (!state.results.length) return;
  state.tashkeelPageMode = true;
  state.tashkeelPageMap.clear();
  const firstTextPage = state.results.find((p) => p.text && p.text.trim()) || state.results[0];
  state.tashkeelSelectedPage = firstTextPage.pageNumber;

  const sel = $("tashkeelPageSelect");
  sel.innerHTML = state.results
    .map((p) => `<option value="${p.pageNumber}">${state.lang === "ar" ? "صفحة" : "Page"} ${p.pageNumber}</option>`)
    .join("");
  sel.value = String(state.tashkeelSelectedPage);
  $("tashkeelPageBar").classList.remove("hidden");

  $("tashkeelInput").value = firstTextPage.text || "";
  state.tashkeelSourceOriginal = firstTextPage.text || "";
  state.tashkeelLastResult = null;
  $("tashkeelOutputArea").classList.add("hidden");
  switchTab("tashkeel");
}

function getTashkeelOptions() {
  return {
    enabled: $("chkEnableTashkeel").checked,
    preserveExisting: $("chkPreserveExisting").checked,
    skipUncertain: $("chkSkipUncertain").checked,
    includeCaseEnding: $("chkCaseEnding").checked,
    confidenceThreshold: parseFloat($("rngConfThreshold").value || "0.72"),
  };
}

async function runSingleTashkeel() {
  const inputText = $("tashkeelInput").value;
  if (!inputText.trim()) {
    $("tashkeelAlert").className = "alert alert-warn";
    $("tashkeelAlert").textContent =
      state.lang === "ar" ? "أدخل نصاً عربياً أولاً لتشكيله." : "Please enter Arabic text to diacritize.";
    return;
  }

  const opts = getTashkeelOptions();
  state.tashkeelSourceOriginal = inputText;

  if (!opts.enabled) {
    state.tashkeelLastResult = {
      originalText: inputText,
      diacritizedText: inputText,
      arabicWordsTotal: 0,
      wordsDiacritized: 0,
      wordsSkippedUncertain: 0,
      uncertainWordsSample: [],
      averageConfidence: 100,
      elapsedSec: 0,
    };
    state.tashkeelEditedText = inputText;
    $("tashkeelEditor").value = inputText;
    renderTashkeelComparison();
    $("tashkeelOutputArea").classList.remove("hidden");
    return;
  }

  const btn = $("btnRunTashkeel");
  btn.disabled = true;
  $("tashkeelAlert").className = "alert alert-info";
  $("tashkeelAlert").textContent =
    state.lang === "ar"
      ? "جاري تشغيل نموذج التشكيل CATT-EO (ONNX) محلياً داخل المتصفح..."
      : "Running CATT-EO ONNX diacritizer locally inside your browser...";

  const res = await diacritizer.diacritize(inputText, opts, (done, total, msg) => {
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
  }

  $("tashkeelAlert").className = "alert alert-success";
  $("tashkeelAlert").textContent =
    state.lang === "ar"
      ? `اكتمل التشكيل خلال ${res.elapsedSec.toFixed(2)} ثانية (متوسط الثقة: ${res.averageConfidence}%). يمكنك مراجعة المقارنة وتعديل أي حركة يدوياً أدناه.`
      : `Diacritized in ${res.elapsedSec.toFixed(2)}s (avg confidence: ${res.averageConfidence}%). Review & edit manually below.`;

  $("tashkeelEditor").value = res.diacritizedText;
  renderTashkeelComparison();
  $("tashkeelOutputArea").classList.remove("hidden");
}

async function runWholeBookTashkeel() {
  if (!state.results.length) return;
  const opts = getTashkeelOptions();
  const btn = $("btnTashkeelAllPages");
  btn.disabled = true;
  $("tashkeelAlert").className = "alert alert-info";

  let doneCount = 0;
  for (const pg of state.results) {
    doneCount++;
    $("tashkeelAlert").textContent =
      state.lang === "ar"
        ? `جاري تشكيل صفحات الكتاب (${doneCount} / ${state.results.length})...`
        : `Diacritizing book pages (${doneCount} / ${state.results.length})...`;
    if (pg.text && pg.text.trim()) {
      const res = await diacritizer.diacritize(pg.text, opts);
      if (!res.error) {
        state.tashkeelPageMap.set(pg.pageNumber, res.diacritizedText);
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
  $("tashkeelAlert").textContent =
    state.lang === "ar"
      ? `تم تشكيل جميع صفحات الكتاب (${state.tashkeelPageMap.size} صفحة). يمكنك المعاينة والتعديل والتصدير.`
      : `Diacritized ${state.tashkeelPageMap.size} pages cleanly. Review and export below.`;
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
      `<strong>${
        state.lang === "ar" ? "كلمات غير مؤكدة تم تخطيها:" : "Skipped uncertain words:"
      }</strong> ` +
      res.uncertainWordsSample
        .map((u) => `<span class="pill pill-warn">${escapeHtml(u.word)} (${u.confidence}%)</span>`)
        .join(" ");
  } else {
    uncBox.classList.add("hidden");
  }

  $("tashkeelDiffBox").innerHTML = buildComparisonHtml(
    state.tashkeelSourceOriginal,
    state.tashkeelEditedText,
    tr("diffOrigHeader"),
    tr("diffDiacHeader")
  );
}

function buildDiacritizedExportPages() {
  if (state.tashkeelPageMode && state.results.length) {
    return state.results.map((pg) => ({
      ...pg,
      text: state.tashkeelPageMap.has(pg.pageNumber) ? state.tashkeelPageMap.get(pg.pageNumber) : pg.text,
    }));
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
  }
  renderTashkeelComparison();
}

/* ==================== Event Wiring ==================== */

function init() {
  $("langToggleBtn").addEventListener("click", () => {
    state.lang = state.lang === "ar" ? "en" : "ar";
    applyLocalization();
  });

  $("tabBtnPdf").addEventListener("click", () => switchTab("pdf"));
  $("tabBtnTashkeel").addEventListener("click", () => switchTab("tashkeel"));

  // Drag & drop PDF uploader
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

  $("btnStartConversion").addEventListener("click", startConversion);
  $("btnStopJob").addEventListener("click", () => {
    state.cancelRequested = true;
    $("btnStopJob").disabled = true;
    $("progressStatus").textContent =
      state.lang === "ar" ? "جاري إيقاف المعالجة بأمان..." : "Stopping safely...";
  });

  $("btnNewBook").addEventListener("click", () => {
    state.analysis = null;
    state.results = [];
    state.searchablePdfBytes = null;
    $("analysisCard").classList.add("hidden");
    $("settingsCard").classList.add("hidden");
    $("resultsSection").classList.add("hidden");
    $("pdfFileInput").value = "";
  });

  $("previewSearch").addEventListener("input", renderPreviewList);

  $("btnCopyPreview").addEventListener("click", async () => {
    const full = state.results.map((p) => `--- ${p.pageNumber} ---\n${p.text || ""}`).join("\n\n").trim();
    if (!full) return;
    await navigator.clipboard.writeText(full);
    const btn = $("btnCopyPreview");
    const orig = btn.innerHTML;
    btn.textContent = tr("copiedBtn");
    setTimeout(() => (btn.innerHTML = orig), 1800);
  });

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
        `${baseStem(state.fileName)}_searchable.pdf`
      );
    }
  });
  $("btnSendToTashkeel").addEventListener("click", loadBookIntoTashkeelStudio);

  // Diacritization studio events
  $("rngConfThreshold").addEventListener("input", (e) => {
    $("confValueLabel").textContent = `${Math.round(parseFloat(e.target.value) * 100)}%`;
  });
  $("btnRunTashkeel").addEventListener("click", runSingleTashkeel);
  $("btnKeepUnvocalized").addEventListener("click", () => {
    $("chkEnableTashkeel").checked = false;
    runSingleTashkeel();
  });
  $("btnTashkeelAllPages").addEventListener("click", runWholeBookTashkeel);
  $("tashkeelPageSelect").addEventListener("change", (e) => {
    const pno = parseInt(e.target.value, 10);
    state.tashkeelSelectedPage = pno;
    const pg = state.results.find((p) => p.pageNumber === pno);
    if (pg) {
      $("tashkeelInput").value = pg.text || "";
      state.tashkeelSourceOriginal = pg.text || "";
      const existing = state.tashkeelPageMap.get(pno);
      if (existing) {
        state.tashkeelEditedText = existing;
        $("tashkeelEditor").value = existing;
        if (state.tashkeelLastResult) renderTashkeelComparison();
      }
    }
  });

  $("tashkeelEditor").addEventListener("input", (e) => {
    state.tashkeelEditedText = e.target.value;
    if (state.tashkeelPageMode) {
      state.tashkeelPageMap.set(state.tashkeelSelectedPage, e.target.value);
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
    btn.textContent = tr("copiedBtn");
    setTimeout(() => (btn.textContent = orig), 1800);
  });

  $("btnDlDiacDocx").addEventListener("click", () =>
    exportDocx(buildDiacritizedExportPages(), `${baseStem(state.fileName || "tashkeel")}_diacritized.docx`, {
      includePageHeaders: state.tashkeelPageMode,
      includePageBreaks: state.tashkeelPageMode,
      title: `${baseStem(state.fileName || "التشكيل")} (مشكول)`,
    })
  );
  $("btnDlDiacTxt").addEventListener("click", () =>
    exportTxt(
      buildDiacritizedExportPages(),
      `${baseStem(state.fileName || "tashkeel")}_diacritized.txt`,
      state.tashkeelPageMode
    )
  );
  $("btnDlDiacPdf").addEventListener("click", () =>
    openDiacritizedPrintPdf(buildDiacritizedExportPages(), baseStem(state.fileName || "التشكيل"))
  );

  // Sample classical Arabic text quick-fill for instant community testing
  $("btnSampleArabic").addEventListener("click", () => {
    $("tashkeelInput").value =
      "الحمد لله رب العالمين، والصلاة والسلام على رسوله الأمين. " +
      "كتب الطالب الدرس في الدفتر الجديد صباحا، وعلمت أن العلم يرفع بيوتا لا عماد لها. " +
      "يدعم موقع التشكيل النص العربي مع English 2026 دون تعديل الحروف الأصلية.";
  });

  applyLocalization();
}

document.addEventListener("DOMContentLoaded", init);
