/* محرك التشكيل الآلي السريع والدقيق مع المعجم العربي الواسع والقواعد الصرفية والصوتية
 *
 * - يعمل داخل Web Worker منفصل (مع مسار احتياطي تلقائي) لعدم تجميد الواجهة والتوازي مع قراءة الصفحات.
 * - يحفظ الملفات محلياً في ذاكرة المتصفح (Cache API) + ذاكرة تخبئة مؤقتة للجمل المتكررة.
 * - يضمن عدم تغيير أي حرف أصلي أو رقم أو علامة ترقيم مطلقاً.
 */

import {
  applyArabicOrthographicGuards,
  fetchWithCache,
  loadArabicLexicon,
  lookupInvariantMarks,
  lookupLexiconStemMarks,
  normalizeWordForModelInput,
  sanitizeSingleCharMarks,
} from "./arabic_lexicon.js";
import { stripArabicDiacritics } from "./arabic_utils.js";

const HARAKAT_SET = new Set([
  "\u064B", "\u064C", "\u064D", "\u064E", "\u064F", "\u0650",
  "\u0651", "\u0652", "\u0653", "\u0654", "\u0655", "\u0670",
]);

const UNI_TO_BW = {
  "\u0621": "'", "\u0622": "|", "\u0623": ">", "\u0624": "&", "\u0625": "<",
  "\u0626": "}", "\u0627": "A", "\u0628": "b", "\u0629": "p", "\u062A": "t",
  "\u062B": "v", "\u062C": "j", "\u062D": "H", "\u062E": "x", "\u062F": "d",
  "\u0630": "*", "\u0631": "r", "\u0632": "z", "\u0633": "s", "\u0634": "$",
  "\u0635": "S", "\u0636": "D", "\u0637": "T", "\u0638": "Z", "\u0639": "E",
  "\u063A": "g", "\u0641": "f", "\u0642": "q", "\u0643": "k", "\u0644": "l",
  "\u0645": "m", "\u0646": "n", "\u0647": "h", "\u0648": "w", "\u0649": "Y",
  "\u064A": "y", "\u0671": "A",
};

const CATT_LETTERS = [
  "<PAD>", "<BOS>", "<EOS>",
  " ", "$", "&", "'", "*", "<", ">", "A", "D", "E", "H", "S", "T", "Y", "Z",
  "b", "d", "f", "g", "h", "j", "k", "l", "m", "n", "p", "q", "r", "s", "t",
  "v", "w", "x", "y", "z", "|", "}",
  "<MASK>",
];
const LETTERS_MAP = Object.fromEntries(CATT_LETTERS.map((ch, idx) => [ch, idx]));
const SPACE_IDX = LETTERS_MAP[" "];

const CATT_TAG_TO_UNICODE = [
  "", "", "", "",
  "\u0651\u064F", // 4: shadda + damma
  "\u0651\u064C", // 5: shadda + dammatan
  "\u0651\u064E", // 6: shadda + fatha
  "\u0651\u064B", // 7: shadda + fathatan
  "\u0651\u0650", // 8: shadda + kasra
  "\u0651\u064D", // 9: shadda + kasratan
  "\u064B",       // 10: fathatan
  "\u064D",       // 11: kasratan
  "\u064C",       // 12: dammatan
  "\u064E",       // 13: fatha
  "\u0650",       // 14: kasra
  "\u0652",       // 15: sukun
  "\u064F",       // 16: damma
  "\u0651",       // 17: shadda
];

const BOUNDARY_CHARS = new Set(["\n", ".", "!", "؟", "؛", "?", "。"]);
const KEEP_ENDING_WHEN_NO_CASE = new Set(["لله", "بالله", "في", "إلى", "على", "عن", "لا", "لم", "لن", "قد"]);

function parseBaseUnits(text) {
  const units = [];
  for (const ch of text) {
    if (HARAKAT_SET.has(ch) && units.length > 0 && units[units.length - 1].bwChar !== null) {
      units[units.length - 1].existingMarks += ch;
    } else {
      units.push({
        baseChar: ch,
        existingMarks: "",
        bwChar: Object.prototype.hasOwnProperty.call(UNI_TO_BW, ch) ? UNI_TO_BW[ch] : null,
      });
    }
  }
  return units;
}

function extractArabicChunks(units, maxChunkChars = 420) {
  const chunks = [];
  let curIds = [];
  let curMap = [];
  let pendingSpace = false;

  const flush = () => {
    while (curIds.length && curIds[curIds.length - 1] === SPACE_IDX) {
      curIds.pop();
      curMap.pop();
    }
    if (curIds.length) {
      chunks.push({ ids: curIds, map: curMap });
    }
    curIds = [];
    curMap = [];
    pendingSpace = false;
  };

  let idx = 0;
  const n = units.length;
  while (idx < n) {
    const u = units[idx];
    if (u.baseChar === "\n") {
      const isParaBreak = idx + 1 < n && units[idx + 1].baseChar === "\n";
      if (isParaBreak) flush();
      else if (curIds.length) pendingSpace = true;
      idx++;
      continue;
    }

    if (BOUNDARY_CHARS.has(u.baseChar)) {
      if (curIds.length >= 24) flush();
      else pendingSpace = true;
      idx++;
      continue;
    }

    // Clause-level comma split ONLY when chunk is already >= 240 chars to curb O(L^2) attention without hurting i'rab
    if ((u.baseChar === "،" || u.baseChar === ":") && curIds.length >= 240) {
      flush();
      idx++;
      continue;
    }

    if (u.bwChar !== null) {
      const wordIds = [];
      const wordMap = [];
      const wordChars = [];
      while (idx < n) {
        const wu = units[idx];
        if (wu.bwChar !== null) {
          wordIds.push(LETTERS_MAP[wu.bwChar]);
          wordMap.push(idx);
          wordChars.push(wu.baseChar);
          idx++;
        } else if (wu.baseChar === "\u0640") {
          idx++;
        } else {
          break;
        }
      }

      // Normalize dotless-ى / omitted-hamza / OCR-آلـ for model input ONLY (original characters stay untouched)
      const rawWord = wordChars.join("");
      const normWord = normalizeWordForModelInput(rawWord);
      if (normWord !== rawWord && normWord.length === rawWord.length) {
        for (let k = 0; k < normWord.length; k++) {
          const bw = UNI_TO_BW[normWord[k]];
          if (bw && LETTERS_MAP[bw] !== undefined) {
            wordIds[k] = LETTERS_MAP[bw];
          }
        }
      }

      const needSp = curIds.length && pendingSpace ? 1 : 0;
      if (curIds.length && curIds.length + needSp + wordIds.length > maxChunkChars) {
        flush();
      }
      if (wordIds.length > maxChunkChars) {
        for (let s = 0; s < wordIds.length; s += maxChunkChars) {
          chunks.push({ ids: wordIds.slice(s, s + maxChunkChars), map: wordMap.slice(s, s + maxChunkChars) });
        }
        pendingSpace = true;
        continue;
      }

      if (curIds.length && pendingSpace) {
        curIds.push(SPACE_IDX);
        curMap.push(null);
      }
      for (let k = 0; k < wordIds.length; k++) {
        curIds.push(wordIds[k]);
        curMap.push(wordMap[k]);
      }
      pendingSpace = false;
      continue;
    }

    if (curIds.length) pendingSpace = true;
    idx++;
  }
  flush();
  return chunks;
}

export class BrowserArabicDiacritizer {
  constructor(modelUrl = "./models/catt_eo.int8.onnx") {
    this.modelUrl = new URL(modelUrl, window.location.href).href;
    this.worker = null;
    this.workerFailed = false;
    this.reqCounter = 1;
    this.pending = new Map();
    this.mainSession = null;
    this.loadingPromise = null;
    this.chunkCache = new Map();
    this.CHUNK_CACHE_MAX = 2048;
  }

  _sendToWorker(msg) {
    return new Promise((resolve, reject) => {
      const id = this.reqCounter++;
      this.pending.set(id, { resolve, reject });
      this.worker.postMessage({ ...msg, id });
    });
  }

  async _initWorker() {
    if (this.worker) return true;
    if (this.workerFailed || typeof Worker === "undefined") return false;
    try {
      const workerUrl = new URL("./js/tashkeel_worker.js", window.location.href).href;
      this.worker = new Worker(workerUrl);
      this.worker.onmessage = (e) => {
        const { id, ok, error, predIds, predConfs } = e.data || {};
        const waiter = this.pending.get(id);
        if (!waiter) return;
        this.pending.delete(id);
        if (ok) waiter.resolve({ predIds, predConfs });
        else waiter.reject(new Error(error || "Worker error"));
      };
      this.worker.onerror = () => {
        this.workerFailed = true;
        for (const [, waiter] of this.pending) waiter.reject(new Error("Worker failed"));
        this.pending.clear();
        try {
          this.worker.terminate();
        } catch (_) {}
        this.worker = null;
      };
      await this._sendToWorker({ type: "init", modelUrl: this.modelUrl });
      return true;
    } catch (_) {
      this.workerFailed = true;
      if (this.worker) {
        try {
          this.worker.terminate();
        } catch (__) {}
        this.worker = null;
      }
      return false;
    }
  }

  async _loadMainThread() {
    if (this.mainSession) return this.mainSession;
    if (!window.ort) {
      throw new Error("تعذّر تجهيز أداة التشكيل. يرجى تحديث الصفحة.");
    }
    window.ort.env.wasm.wasmPaths = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.20.1/dist/";
    window.ort.env.wasm.numThreads = 1;
    window.ort.env.wasm.simd = true;

    const resp = await fetchWithCache(this.modelUrl);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const modelBytes = await resp.arrayBuffer();
    this.mainSession = await window.ort.InferenceSession.create(modelBytes, {
      executionProviders: ["wasm"],
      graphOptimizationLevel: "all",
    });
    return this.mainSession;
  }

  async load(onStatus = null) {
    if (this.worker || this.mainSession) {
      await loadArabicLexicon();
      return;
    }
    if (this.loadingPromise) return this.loadingPromise;

    this.loadingPromise = (async () => {
      if (onStatus) onStatus("جارٍ تجهيز أداة التشكيل...");
      // Load Arabic lexicon & model engine in parallel
      const [lexOk, workerOk] = await Promise.all([
        loadArabicLexicon().then(() => true),
        this._initWorker(),
      ]);
      void lexOk;
      if (!workerOk) {
        await this._loadMainThread();
      }
    })();

    try {
      await this.loadingPromise;
    } catch (err) {
      this.loadingPromise = null;
      throw err;
    }
  }

  /**
   * Silently warm up the lexicon and diacritizer in the background so first run is near-instant.
   */
  warmup() {
    if (!this.loadingPromise && !this.worker && !this.mainSession) {
      this.load().catch(() => {});
    }
  }

  async inferChunk(tokenIds) {
    const cacheKey = tokenIds.join(",");
    const cached = this.chunkCache.get(cacheKey);
    if (cached) return cached;

    await this.load();

    let result;
    if (this.worker && !this.workerFailed) {
      try {
        result = await this._sendToWorker({ type: "infer", modelUrl: this.modelUrl, tokenIds });
      } catch (_) {
        this.workerFailed = true;
        result = null;
      }
    }

    if (!result) {
      const sess = await this._loadMainThread();
      const L = tokenIds.length;
      const srcData = new BigInt64Array(L);
      for (let i = 0; i < L; i++) srcData[i] = BigInt(tokenIds[i]);
      const maskData = new Uint8Array(L * L);
      maskData.fill(1);

      const srcTensor = new window.ort.Tensor("int64", srcData, [1, L]);
      const maskTensor = new window.ort.Tensor("bool", maskData, [1, 1, L, L]);
      const outputs = await sess.run({ src: srcTensor, src_mask: maskTensor });
      const logits = outputs[sess.outputNames[0]].data;

      const predIds = new Int32Array(L);
      const predConfs = new Float32Array(L);
      for (let i = 0; i < L; i++) {
        const base = i * 18;
        let maxVal = -1e9;
        let bestIdx = 3;
        for (let c = 3; c < 18; c++) {
          const v = logits[base + c];
          if (v > maxVal) {
            maxVal = v;
            bestIdx = c;
          }
        }
        let sumExp = 0;
        for (let c = 3; c < 18; c++) sumExp += Math.exp(logits[base + c] - maxVal);
        predIds[i] = bestIdx;
        predConfs[i] = 1.0 / (sumExp || 1.0);
      }
      result = { predIds, predConfs };
    }

    if (this.chunkCache.size >= this.CHUNK_CACHE_MAX) {
      const dropN = Math.floor(this.CHUNK_CACHE_MAX / 4);
      let dropped = 0;
      for (const k of this.chunkCache.keys()) {
        this.chunkCache.delete(k);
        if (++dropped >= dropN) break;
      }
    }
    this.chunkCache.set(cacheKey, result);
    return result;
  }

  async diacritize(text, options = {}, onProgress = null) {
    const cfg = {
      enabled: true,
      preserveExisting: true,
      skipUncertain: true,
      confidenceThreshold: 0.76,
      includeCaseEnding: true,
      maxChunkChars: 420,
      ...options,
    };

    const t0 = performance.now();
    if (!text || !cfg.enabled) {
      return {
        originalText: text || "",
        diacritizedText: text || "",
        arabicWordsTotal: 0,
        wordsDiacritized: 0,
        wordsPreservedExisting: 0,
        wordsSkippedUncertain: 0,
        uncertainWordsSample: [],
        averageConfidence: 100,
        chunksProcessed: 0,
        elapsedSec: 0,
        error: null,
      };
    }

    try {
      await this.load((msg) => onProgress && onProgress(0, 1, msg));

      const units = parseBaseUnits(text);
      const chunks = extractArabicChunks(units, Math.min(cfg.maxChunkChars, 900));
      if (!chunks.length) {
        return {
          originalText: text,
          diacritizedText: text,
          arabicWordsTotal: 0,
          wordsDiacritized: 0,
          wordsPreservedExisting: 0,
          wordsSkippedUncertain: 0,
          uncertainWordsSample: [],
          averageConfidence: 100,
          chunksProcessed: 0,
          elapsedSec: 0,
          error: null,
        };
      }

      const predictions = new Map();
      let confSum = 0;
      let confCount = 0;

      for (let ci = 0; ci < chunks.length; ci++) {
        const { ids, map } = chunks[ci];
        const { predIds, predConfs } = await this.inferChunk(ids);
        for (let pos = 0; pos < map.length; pos++) {
          const ui = map[pos];
          if (ui === null) continue;
          const tagId = predIds[pos];
          const conf = predConfs[pos];
          const mark = CATT_TAG_TO_UNICODE[tagId] || "";
          predictions.set(ui, { mark, conf });
          confSum += conf;
          confCount++;
        }
        if (onProgress && (ci === chunks.length - 1 || ci % 2 === 0)) {
          onProgress(ci + 1, chunks.length, `جارٍ تشكيل النص (${ci + 1} من ${chunks.length})...`);
        }
      }

      const appliedMarks = units.map((u) => sanitizeSingleCharMarks(u.existingMarks));
      let arabicWordsTotal = 0;
      let wordsDiacritized = 0;
      let wordsPreservedExisting = 0;
      let wordsSkippedUncertain = 0;
      const uncertainWordsSample = [];

      let idx = 0;
      const n = units.length;
      while (idx < n) {
        if (units[idx].bwChar === null) {
          idx++;
          continue;
        }
        const wordIndices = [];
        while (idx < n) {
          if (units[idx].bwChar !== null) {
            wordIndices.push(idx);
            idx++;
          } else if (units[idx].baseChar === "\u0640") {
            idx++;
          } else {
            break;
          }
        }
        if (!wordIndices.length) continue;

        arabicWordsTotal++;
        const wordStr = wordIndices.map((i) => units[i].baseChar).join("");
        const hasExisting = wordIndices.some((i) => units[i].existingMarks.length > 0);
        const wordConfs = wordIndices.filter((i) => predictions.has(i)).map((i) => predictions.get(i).conf);
        if (!wordConfs.length) continue;

        const meanC = wordConfs.reduce((a, b) => a + b, 0) / wordConfs.length;
        const minC = Math.min(...wordConfs);
        const wordConf = 0.65 * meanC + 0.35 * minC;
        const lastIdx = wordIndices[wordIndices.length - 1];

        const invMarks = lookupInvariantMarks(wordStr);
        const lexMarks = invMarks ? null : lookupLexiconStemMarks(wordStr);

        if (cfg.preserveExisting && hasExisting) {
          const allMarked = wordIndices.every((i) => units[i].existingMarks.length > 0);
          if (allMarked || (cfg.skipUncertain && wordConf < cfg.confidenceThreshold && !invMarks && !lexMarks)) {
            wordsPreservedExisting++;
            continue;
          }
          let changed = false;
          for (let posK = 0; posK < wordIndices.length; posK++) {
            const ui = wordIndices[posK];
            if (units[ui].existingMarks) continue;
            if (!cfg.includeCaseEnding && ui === lastIdx) continue;
            const pred = predictions.get(ui);
            let mark = pred ? pred.mark : "";
            const lconf = pred ? pred.conf : 1.0;
            if (invMarks && invMarks[posK]) {
              mark = invMarks[posK];
            } else if (cfg.skipUncertain && lconf < cfg.confidenceThreshold) {
              if (lexMarks && posK < wordIndices.length - 1 && lexMarks[posK]) {
                mark = lexMarks[posK];
              } else {
                continue;
              }
            }
            if (mark) {
              appliedMarks[ui] = mark;
              changed = true;
            }
          }
          applyArabicOrthographicGuards(units, wordIndices, appliedMarks, wordStr, cfg.preserveExisting);
          if (changed) wordsDiacritized++;
          else wordsPreservedExisting++;
          continue;
        }

        // 1. Invariant closed-class / sacred Arabic word
        if (invMarks) {
          let addedInv = false;
          for (let posK = 0; posK < wordIndices.length; posK++) {
            const ui = wordIndices[posK];
            if (!cfg.includeCaseEnding && ui === lastIdx && !KEEP_ENDING_WHEN_NO_CASE.has(wordStr)) {
              appliedMarks[ui] = "";
              continue;
            }
            const mVal = invMarks[posK] || "";
            appliedMarks[ui] = mVal;
            if (mVal) addedInv = true;
          }
          applyArabicOrthographicGuards(units, wordIndices, appliedMarks, wordStr, cfg.preserveExisting);
          if (addedInv) wordsDiacritized++;
          continue;
        }

        // 2. Uncertain word below threshold -> rescue via vetted Arabic stem lexicon if known
        if (cfg.skipUncertain && wordConf < cfg.confidenceThreshold) {
          if (lexMarks && wordConf >= 0.45) {
            let rescued = false;
            for (let posK = 0; posK < wordIndices.length; posK++) {
              const ui = wordIndices[posK];
              if (ui === lastIdx) {
                if (cfg.includeCaseEnding) {
                  const pred = predictions.get(ui);
                  if (pred && pred.conf >= 0.65 && pred.mark) {
                    appliedMarks[ui] = pred.mark;
                    rescued = true;
                  } else if (lexMarks[posK]) {
                    appliedMarks[ui] = lexMarks[posK];
                    rescued = true;
                  }
                }
              } else if (lexMarks[posK]) {
                appliedMarks[ui] = lexMarks[posK];
                rescued = true;
              }
            }
            applyArabicOrthographicGuards(units, wordIndices, appliedMarks, wordStr, cfg.preserveExisting);
            if (rescued) {
              wordsDiacritized++;
              continue;
            }
          }

          wordsSkippedUncertain++;
          if (uncertainWordsSample.length < 30) {
            uncertainWordsSample.push({ word: wordStr, confidence: Math.round(wordConf * 1000) / 10 });
          }
          continue;
        }

        // 3. Confident prediction + lexicon fill for any dropped internal letter
        let added = false;
        for (let posK = 0; posK < wordIndices.length; posK++) {
          const ui = wordIndices[posK];
          if (!cfg.includeCaseEnding && ui === lastIdx) {
            appliedMarks[ui] = "";
            continue;
          }
          const pred = predictions.get(ui);
          if (!pred) continue;
          let mark = pred.mark;
          if (cfg.skipUncertain && mark && pred.conf < Math.max(0.5, cfg.confidenceThreshold - 0.15)) {
            if (lexMarks && ui !== lastIdx && lexMarks[posK]) {
              appliedMarks[ui] = lexMarks[posK];
              added = true;
            } else {
              appliedMarks[ui] = "";
            }
            continue;
          }
          if (!mark && lexMarks && ui !== lastIdx && lexMarks[posK]) {
            const bch = units[ui].baseChar;
            if (bch !== "\u0627" && bch !== "\u0649" && bch !== "\u0648" && bch !== "\u064A" && bch !== "\u0622") {
              mark = lexMarks[posK];
            }
          }
          appliedMarks[ui] = mark;
          if (mark) added = true;
        }
        applyArabicOrthographicGuards(units, wordIndices, appliedMarks, wordStr, cfg.preserveExisting);
        if (added) wordsDiacritized++;
      }

      const outParts = [];
      for (let i = 0; i < units.length; i++) {
        outParts.push(units[i].baseChar);
        if (appliedMarks[i]) outParts.push(appliedMarks[i]);
      }
      const diacritizedText = outParts.join("");

      if (stripArabicDiacritics(diacritizedText) !== stripArabicDiacritics(text)) {
        return {
          originalText: text,
          diacritizedText: text,
          error: "تعذّر التحقق من تطابق الحروف الأصلية؛ أُبقي على النص الأصلي كما هو.",
        };
      }

      return {
        originalText: text,
        diacritizedText,
        arabicWordsTotal,
        wordsDiacritized,
        wordsPreservedExisting,
        wordsSkippedUncertain,
        uncertainWordsSample,
        averageConfidence: confCount ? Math.round((confSum / confCount) * 1000) / 10 : 100,
        chunksProcessed: chunks.length,
        elapsedSec: Math.round(performance.now() - t0) / 1000,
        error: null,
      };
    } catch (err) {
      return {
        originalText: text,
        diacritizedText: text,
        arabicWordsTotal: 0,
        wordsDiacritized: 0,
        wordsPreservedExisting: 0,
        wordsSkippedUncertain: 0,
        uncertainWordsSample: [],
        averageConfidence: 0,
        chunksProcessed: 0,
        elapsedSec: Math.round(performance.now() - t0) / 1000,
        error: `تعذّر إتمام التشكيل (النص الأصلي محفوظ): ${err?.message || err}`,
      };
    }
  }
}
