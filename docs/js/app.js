/* وحدة التحكم الرئيسية لمنصة «التشكيل» — عربية 100% وتعمل محلياً داخل المتصفح */

import { buildComparisonHtml, escapeHtml, isRtlText } from "./arabic_utils.js";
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
  results: [], // [{ pageNumber, status, method, text (original), diacritizedText, diacResult, confidence, error, pdfBytes }]
  pdfDiacritizedApplied: false,
  previewView: "diacritized", // "diacritized" | "original" | "diff"
  searchablePdfBytes: null,
  // حالة استوديو التشكيل المباشر / التعديل اليدوي
  tashkeelSourceOriginal: "",
  tashkeelLastResult: null,
  tashkeelEditedText: "",
  tashkeelPageMode: false,
  tashkeelPageMap: new Map(), // pageNumber -> edited diacritized string
  tashkeelResultMap: new Map(), // pageNumber -> DiacritizationResult
  tashkeelSelectedPage: 1,
};

const $ = (id) => document.getElementById(id);

const METHOD_AR = {
  digital_extract: "استخراج نصي مباشر",
  ocr: "تعرف ضوئي",
  skipped_blank: "صفحة فارغة",
  failed: "فشل",
};

const STATUS_AR = {
  success: "ناجحة",
  needs_review: "تحتاج مراجعة",
  failed: "فشلت",
  blank: "فارغة",
};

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
  return (name || "كتاب_التشكيل").replace(/\.pdf$/i, "").replace(/[^\w\-\u0600-\u06FF ]+/g, "_").trim() || "كتاب";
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
  showPdfAlert("info", "جاري فحص ملف PDF وتحليل الصفحات...");

  try {
    if (file) {
      state.fileName = file.name;
      state.pdfBytes = await file.arrayBuffer();
      state.results = [];
      state.pdfDiacritizedApplied = false;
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
    digital: ["نص رقمي جاهز للاستخراج المباشر", "pill-success"],
    scanned: ["كتاب مصوّر (يحتاج تعرفاً ضوئياً)", "pill-info"],
    mixed: ["كتاب مختلط (صفحات رقمية ومصوّرة)", "pill-warn"],
    empty: ["لا يحتوي على نص أو صور قابلة للمعالجة", "pill-err"],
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
  let processed = 0;
  let errorsCount = 0;
  const tStart = performance.now();

  const timerId = setInterval(() => {
    $("progElapsed").textContent = formatElapsed(performance.now() - tStart);
  }, 500);

  const updateProgress = (msg, customPct = null) => {
    const pct =
      customPct !== null ? customPct : Math.min(100, Math.round((processed / Math.max(1, total)) * 100));
    $("progressFill").style.width = `${pct}%`;
    $("progressStatus").textContent = `${pct}% — ${msg}`;
    $("progProcessed").textContent = `${processed} / ${total}`;
    $("progRemaining").textContent = Math.max(0, total - processed);
    $("progErrors").textContent = errorsCount;
  };

  updateProgress("جاري تهيئة المعالجة...");

  try {
    // 1) استخراج النص الرقمي والتعرف الضوئي (العربية فقط)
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
          diacritizedText: "",
          isRtl: true,
          confidence: 100,
          error: null,
          pdfBytes: null,
        });
        processed++;
        updateProgress(`الصفحة ${pno}: فارغة`);
      } else if (effectiveMethod === "digital_extract") {
        const res = getDigitalPageResult(pInfo);
        res.diacritizedText = res.text;
        state.results.push(res);
        processed++;
        updateProgress(`الصفحة ${pno}: استخراج نصي مباشر`);
      } else {
        updateProgress(`الصفحة ${pno}: تحسين الصورة والتعرف الضوئي العربي...`);
        try {
          const { canvas, isBlank } = await renderPageToCanvas(a.pdfDoc, pno, quality, preprocess);
          if (isBlank) {
            state.results.push({
              pageNumber: pno,
              status: "blank",
              method: "skipped_blank",
              text: "",
              diacritizedText: "",
              isRtl: true,
              confidence: 100,
              error: null,
              pdfBytes: null,
            });
          } else {
            const res = await ocrEngine.recognizeCanvas(
              canvas,
              pno,
              "ara",
              wantSearchablePdf,
              (m) => {
                if (m.status === "loading language traineddata") {
                  updateProgress(`الصفحة ${pno}: تحميل بيانات اللغة العربية للمتصفح (لمرة واحدة)...`);
                } else if (m.status === "recognizing text" && typeof m.progress === "number") {
                  updateProgress(`الصفحة ${pno}: التعرف الضوئي على النص العربي (${Math.round(m.progress * 100)}%)`);
                }
              }
            );
            res.diacritizedText = res.text;
            if (res.status === "failed") errorsCount++;
            state.results.push(res);
          }
          canvas.width = 1;
          canvas.height = 1;
        } catch (err) {
          errorsCount++;
          state.results.push({
            pageNumber: pno,
            status: "failed",
            method: "failed",
            text: "",
            diacritizedText: "",
            isRtl: true,
            confidence: 0,
            error: `فشلت معالجة الصفحة ${pno}: ${err?.message || err}`,
            pdfBytes: null,
          });
        }
        processed++;
        updateProgress(`اكتملت الصفحة ${pno}`);
      }
    }

    // 2) التشكيل الآلي التلقائي بعد الاستخراج (إذا اختاره المستخدم عند رفع الكتاب)
    if (tashkeelOpts.enabled && !state.cancelRequested && state.results.length > 0) {
      let diacDone = 0;
      const textPages = state.results.filter((p) => p.text && p.text.trim());
      if (textPages.length > 0) {
        updateProgress("جاري تحميل نموذج التشكيل العربي داخل المتصفح...", 95);
        for (const pg of textPages) {
          if (state.cancelRequested) break;
          diacDone++;
          updateProgress(`جاري تشكيل الصفحة ${pg.pageNumber} (${diacDone} من ${textPages.length})...`, 96);
          const dRes = await diacritizer.diacritize(pg.text, tashkeelOpts);
          if (!dRes.error) {
            pg.diacritizedText = dRes.diacritizedText;
            pg.diacResult = dRes;
            state.tashkeelPageMap.set(pg.pageNumber, dRes.diacritizedText);
            state.tashkeelResultMap.set(pg.pageNumber, dRes);
            state.pdfDiacritizedApplied = true;
          }
        }
      }
    }

    // 3) تجميع ملف PDF القابل للبحث
    if (wantSearchablePdf && !state.cancelRequested && state.results.length > 0) {
      updateProgress("جاري تجميع ملف PDF القابل للبحث...", 99);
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
    banner.textContent = `تم إيقاف المعالجة بأمان بعد معالجة ${pages.length} من أصل ${state.analysis?.pageCount || pages.length} صفحة.`;
  } else if (failed > 0 || review > 0) {
    banner.className = "alert alert-warn";
    banner.textContent = `اكتملت المعالجة: ${succeeded} صفحة ناجحة، ${review} تحتاج مراجعة، ${failed} فشلت.${
      state.pdfDiacritizedApplied ? " وتم تطبيق التشكيل الآلي مع حفظ النص الأصلي." : ""
    }`;
  } else {
    banner.className = "alert alert-success";
    banner.textContent = state.pdfDiacritizedApplied
      ? "اكتمل استخراج النص والتشكيل الآلي بنجاح. يمكنك المعاينة والمقارنة والتعديل وتنزيل النسخة المشكولة أو الأصلية أدناه."
      : "اكتمل التحويل بنجاح. يمكنك معاينة النص أو فتحه في استوديو التشكيل الآلي أو تنزيل الملفات أدناه.";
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
    box.innerHTML = `<p style="color:#556b5d;text-align:center;">لا توجد صفحات مطابقة لنتيجة البحث.</p>`;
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
        body = `<p style="color:#991b1b;">${escapeHtml(p.error || "فشلت معالجة هذه الصفحة")}</p>`;
      } else if (p.status === "blank" || !p.text) {
        body = `<p style="color:#77887f;">[صفحة فارغة]</p>`;
      } else if (showDiff) {
        body = buildComparisonHtml(p.text, diacText, "النص الأصلي", "النص المشكول");
      } else {
        const display = useDiac ? diacText : p.text;
        body = display
          .split(/\n{2,}/)
          .map((para) => `<p dir="rtl">${escapeHtml(para).replace(/\n/g, "<br>")}</p>`)
          .join("");
      }

      const diacBadge =
        state.pdfDiacritizedApplied && p.diacResult
          ? ` • ثقة التشكيل: ${p.diacResult.averageConfidence}%`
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

/* ==================== استوديو التشكيل الآلي والمراجعة اليدوية ==================== */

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
    enabled: $("chkEnableTashkeel").checked,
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
    $("tashkeelAlert").textContent = "أدخل نصاً عربياً أولاً لتشكيله.";
    return;
  }

  const opts = getStudioTashkeelOptions();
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
  $("tashkeelAlert").textContent = "جاري تشغيل محرك التشكيل العصبي محلياً داخل المتصفح...";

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
    state.tashkeelResultMap.set(state.tashkeelSelectedPage, res);
    const pg = state.results.find((p) => p.pageNumber === state.tashkeelSelectedPage);
    if (pg) {
      pg.diacritizedText = res.diacritizedText;
      pg.diacResult = res;
      state.pdfDiacritizedApplied = true;
    }
  }

  $("tashkeelAlert").className = "alert alert-success";
  $("tashkeelAlert").textContent = `اكتمل التشكيل خلال ${res.elapsedSec.toFixed(2)} ثانية (متوسط الثقة: ${res.averageConfidence}%). يمكنك مراجعة المقارنة وتعديل أي حركة يدوياً أدناه.`;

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
    $("tashkeelAlert").textContent = `جاري تشكيل صفحات الكتاب (${doneCount} من ${state.results.length})...`;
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
  $("tashkeelAlert").textContent = `تم تشكيل جميع صفحات الكتاب (${state.tashkeelPageMap.size} صفحة). يمكنك المعاينة والتعديل والتصدير.`;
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
      `<strong>كلمات غير مؤكدة تم تخطيها (تجنباً للتشكيل العشوائي):</strong> ` +
      res.uncertainWordsSample
        .map((u) => `<span class="pill pill-warn">${escapeHtml(u.word)} (${u.confidence}%)</span>`)
        .join(" ");
  } else {
    uncBox.classList.add("hidden");
  }

  $("tashkeelDiffBox").innerHTML = buildComparisonHtml(
    state.tashkeelSourceOriginal,
    state.tashkeelEditedText,
    "النص الأصلي (دون تغيير)",
    "النص المشكول (الحركات المضافة مميّزة)"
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

  // خيار التشكيل التلقائي عند رفع PDF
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
    $("progressStatus").textContent = "جاري إيقاف المعالجة بأمان...";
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

  // أزرار تبديل العرض في صفحة النتائج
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
    btn.textContent = "تم النسخ إلى الحافظة";
    setTimeout(() => (btn.textContent = orig), 1800);
  });

  // تنزيل النسخة المشكولة من نتائج PDF
  $("btnResDiacDocx").addEventListener("click", () =>
    exportDocx(getDiacritizedPdfPages(), `${baseStem(state.fileName)}_مشكول.docx`, {
      includePageHeaders: $("chkPageHeaders").checked,
      includePageBreaks: $("chkPageBreaks").checked,
      title: `${baseStem(state.fileName)} (مشكول)`,
    })
  );
  $("btnResDiacTxt").addEventListener("click", () =>
    exportTxt(getDiacritizedPdfPages(), `${baseStem(state.fileName)}_مشكول.txt`, $("chkPageHeaders").checked)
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

  // أحداث استوديو التشكيل المباشر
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
    btn.textContent = "تم النسخ إلى الحافظة";
    setTimeout(() => (btn.textContent = orig), 1800);
  });

  $("btnDlDiacDocx").addEventListener("click", () =>
    exportDocx(buildDiacritizedExportPages(), `${baseStem(state.fileName || "التشكيل")}_مشكول.docx`, {
      includePageHeaders: state.tashkeelPageMode,
      includePageBreaks: state.tashkeelPageMode,
      title: `${baseStem(state.fileName || "التشكيل")} (مشكول)`,
    })
  );
  $("btnDlDiacTxt").addEventListener("click", () =>
    exportTxt(
      buildDiacritizedExportPages(),
      `${baseStem(state.fileName || "التشكيل")}_مشكول.txt`,
      state.tashkeelPageMode
    )
  );
  $("btnDlDiacPdf").addEventListener("click", () =>
    openDiacritizedPrintPdf(buildDiacritizedExportPages(), baseStem(state.fileName || "التشكيل"))
  );

  // نص فصيح عربي خالص للتجربة السريعة
  $("btnSampleArabic").addEventListener("click", () => {
    $("tashkeelInput").value =
      "الحمد لله رب العالمين، والصلاة والسلام على رسوله الأمين. " +
      "إن العلم نور والجهل ظلام، وعلمت أن العلم يرفع بيوتا لا عماد لها. " +
      "كتب الطالب الدرس في الدفتر الجديد صباحا، ثم عاد إلى البيت مسرورا عام ٢٠٢٦.";
  });
}

document.addEventListener("DOMContentLoaded", init);
