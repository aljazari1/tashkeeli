/* Section 17 Browser Engine: Offline Arabic Automatic Diacritization via CATT-EO ONNX (Apache-2.0)
 *
 * Runs 100% locally inside the visitor's browser using onnxruntime-web (WebAssembly).
 * Strict Invariants:
 *  1. Base characters (Arabic letters, hamzas, English, digits, punctuation) are NEVER mutated.
 *  2. English text, numbers, and punctuation NEVER receive diacritics.
 *  3. Pre-existing diacritics are preserved by default.
 *  4. Uncertain words below the confidence threshold are safely skipped.
 *  5. Long texts are chunked cleanly on sentence/word boundaries without losing order.
 */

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
const PAD_IDX = LETTERS_MAP["<PAD>"];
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

const GENUINE_AAL_PREFIXES = ["آلة", "آلات", "آلي", "آلام", "آلاف", "آله", "آلت", "آلو"];
const DEFINITE_PREFIX_RE = /^[وفبك]?[اآٱ]ل[\u0621-\u064A]{2,}$/;
const TANWIN_TO_VOWEL = { "\u064B": "\u064E", "\u064C": "\u064F", "\u064D": "\u0650" };

function sanitizeSingleCharMarks(marks) {
  if (!marks || marks.length <= 1) return marks || "";
  const hasShadda = marks.includes("\u0651");
  const vowels = [...marks].filter((c) => c !== "\u0651");
  return (hasShadda ? "\u0651" : "") + (vowels[0] || "");
}

function isOcrMisreadDefiniteAal(word) {
  const bare = word.length >= 4 && "وفبك".includes(word[0]) ? word.slice(1) : word;
  return bare.startsWith("آل") && bare.length >= 4 && !GENUINE_AAL_PREFIXES.some((p) => bare.startsWith(p));
}

function isDefiniteAlWord(word) {
  if (!DEFINITE_PREFIX_RE.test(word)) return false;
  const bare = word.length >= 4 && "وفبك".includes(word[0]) ? word.slice(1) : word;
  if (bare.startsWith("آل") && GENUINE_AAL_PREFIXES.some((p) => bare.startsWith(p))) return false;
  return true;
}

function applyArabicOrthographicGuards(units, wordIndices, appliedMarks, wordStr, preserveExisting) {
  if (!wordIndices.length) return;

  // 1. Definite article الـ never takes Tanwin in Arabic grammar
  if (isDefiniteAlWord(wordStr)) {
    const tail = wordIndices.slice(-2);
    for (const ui of tail) {
      if (preserveExisting && units[ui].existingMarks) continue;
      let m = appliedMarks[ui];
      if (!m) continue;
      for (const [tanwin, vowel] of Object.entries(TANWIN_TO_VOWEL)) {
        if (m.includes(tanwin)) {
          appliedMarks[ui] = m.replace(tanwin, vowel);
          break;
        }
      }
    }
  }

  // 2. Prevent double Fathatan (أذناباً -> أَذْنَابًاً) on final Alef / Alef Maqsura
  if (wordIndices.length >= 2) {
    const lastUi = wordIndices[wordIndices.length - 1];
    const prevUi = wordIndices[wordIndices.length - 2];
    if (units[lastUi].baseChar === "\u0627" || units[lastUi].baseChar === "\u0649") {
      const lastM = appliedMarks[lastUi] || "";
      const prevM = appliedMarks[prevUi] || "";
      if (lastM.includes("\u064B")) {
        if (prevM.includes("\u064B")) {
          appliedMarks[prevUi] = prevM.replace("\u064B", "");
        } else if (prevM === "\u064E" && !units[prevUi].existingMarks) {
          appliedMarks[prevUi] = "";
        }
      }
    }
  }

  // 3. Bare Alef (ا) and Alef Maqsura (ى) never carry short vowels/sukun/shadda
  const lastUi = wordIndices[wordIndices.length - 1];
  for (const ui of wordIndices) {
    if (preserveExisting && units[ui].existingMarks) continue;
    const ch = units[ui].baseChar;
    if (ch === "\u0627" || ch === "\u0649") {
      const m = appliedMarks[ui];
      if (m && !(ui === lastUi && m === "\u064B")) {
        appliedMarks[ui] = "";
      }
    }
  }

  // 4. Hamza-below-Alef (إ) always takes Kasra (ِ) inside vocalized words (إِنَّ، إِلَى)
  const anyVoc = wordIndices.some((ui) => Boolean(appliedMarks[ui]));
  if (anyVoc) {
    for (const ui of wordIndices) {
      if (units[ui].baseChar === "\u0625") {
        if (!appliedMarks[ui] || !(preserveExisting && units[ui].existingMarks)) {
          appliedMarks[ui] = "\u0650";
        }
      }
    }
  }

  // 5. Negation particle لا takes fatha on Lam
  if (wordStr === "لا" && wordIndices.length === 2 && !appliedMarks[wordIndices[0]]) {
    appliedMarks[wordIndices[0]] = "\u064E";
  }
}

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
    // Keep single wrapped line-breaks inside the same grammatical sentence for accurate i'rab;
    // flush only on real paragraph breaks (\n\n) or sentence-ending punctuation!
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

      const rawWord = wordChars.join("");
      if (isOcrMisreadDefiniteAal(rawWord)) {
        const aalPos = "وفبك".includes(rawWord[0]) ? 1 : 0;
        wordIds[aalPos] = LETTERS_MAP["A"];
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
    this.modelUrl = modelUrl;
    this.session = null;
    this.loadingPromise = null;
  }

  async load(onStatus = null) {
    if (this.session) return this.session;
    if (this.loadingPromise) return this.loadingPromise;

    this.loadingPromise = (async () => {
      if (!window.ort) {
        throw new Error("ONNX Runtime Web failed to load.");
      }
      // Single-threaded WASM works cleanly on GitHub Pages without COOP/COEP headers
      window.ort.env.wasm.wasmPaths = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.20.1/dist/";
      window.ort.env.wasm.numThreads = 1;

      if (onStatus) onStatus("جاري تحميل نموذج التشكيل العصبي CATT-EO (20.6 MB — يُحفظ في ذاكرة المتصفح)...");
      const resp = await fetch(this.modelUrl);
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status} while loading ${this.modelUrl}`);
      }
      const modelBytes = await resp.arrayBuffer();
      if (onStatus) onStatus("جاري تهيئة محرك التشكيل داخل المتصفح...");
      this.session = await window.ort.InferenceSession.create(modelBytes, {
        executionProviders: ["wasm"],
        graphOptimizationLevel: "all",
      });
      return this.session;
    })();

    try {
      return await this.loadingPromise;
    } catch (err) {
      this.loadingPromise = null;
      throw err;
    }
  }

  async inferChunk(tokenIds) {
    const sess = await this.load();
    const L = tokenIds.length;
    const srcData = new BigInt64Array(L);
    for (let i = 0; i < L; i++) srcData[i] = BigInt(tokenIds[i]);

    const maskData = new Uint8Array(L * L);
    for (let r = 0; r < L; r++) {
      const rq = tokenIds[r] !== PAD_IDX;
      for (let c = 0; c < L; c++) {
        maskData[r * L + c] = rq && tokenIds[c] !== PAD_IDX ? 1 : 0;
      }
    }

    const srcTensor = new window.ort.Tensor("int64", srcData, [1, L]);
    const maskTensor = new window.ort.Tensor("bool", maskData, [1, 1, L, L]);
    const results = await sess.run({ src: srcTensor, src_mask: maskTensor });
    const outKey = sess.outputNames[0];
    const logits = results[outKey].data; // Float32Array length L * 18

    const predIds = new Int32Array(L);
    const predConfs = new Float32Array(L);

    for (let i = 0; i < L; i++) {
      const base = i * 18;
      // Ignore tags 0..2 (<PAD>, <BOS>, <EOS>)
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
      for (let c = 3; c < 18; c++) {
        sumExp += Math.exp(logits[base + c] - maxVal);
      }
      predIds[i] = bestIdx;
      predConfs[i] = 1.0 / (sumExp || 1.0);
    }

    return { predIds, predConfs };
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

    try {
      await this.load((msg) => onProgress && onProgress(0, chunks.length, msg));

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
        if (onProgress) {
          onProgress(ci + 1, chunks.length, `جاري التشكيل (${ci + 1}/${chunks.length})...`);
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

        if (cfg.preserveExisting && hasExisting) {
          const allMarked = wordIndices.every((i) => units[i].existingMarks.length > 0);
          if (allMarked || (cfg.skipUncertain && wordConf < cfg.confidenceThreshold)) {
            wordsPreservedExisting++;
            continue;
          }
          let changed = false;
          for (const ui of wordIndices) {
            if (units[ui].existingMarks) continue;
            if (!cfg.includeCaseEnding && ui === lastIdx) continue;
            const pred = predictions.get(ui);
            if (!pred || !pred.mark) continue;
            if (cfg.skipUncertain && pred.conf < cfg.confidenceThreshold) continue;
            appliedMarks[ui] = pred.mark;
            changed = true;
          }
          applyArabicOrthographicGuards(units, wordIndices, appliedMarks, wordStr, cfg.preserveExisting);
          if (changed) wordsDiacritized++;
          else wordsPreservedExisting++;
          continue;
        }

        if (cfg.skipUncertain && wordConf < cfg.confidenceThreshold) {
          wordsSkippedUncertain++;
          if (uncertainWordsSample.length < 30) {
            uncertainWordsSample.push({ word: wordStr, confidence: Math.round(wordConf * 1000) / 10 });
          }
          continue;
        }

        let added = false;
        for (const ui of wordIndices) {
          if (!cfg.includeCaseEnding && ui === lastIdx) {
            appliedMarks[ui] = "";
            continue;
          }
          const pred = predictions.get(ui);
          if (!pred) continue;
          if (cfg.skipUncertain && pred.mark && pred.conf < Math.max(0.5, cfg.confidenceThreshold - 0.15)) {
            appliedMarks[ui] = "";
            continue;
          }
          appliedMarks[ui] = pred.mark;
          if (pred.mark) added = true;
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

      // Hard invariant verification: zero base-letter mutation
      if (stripArabicDiacritics(diacritizedText) !== stripArabicDiacritics(text)) {
        return {
          originalText: text,
          diacritizedText: text,
          error: "فشل التحقق الداخلي من تطابق الحروف الأصلية؛ تم الإبقاء على النص الأصلي دون تغيير.",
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
        elapsedSec: Math.round((performance.now() - t0)) / 1000,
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
        elapsedSec: Math.round((performance.now() - t0)) / 1000,
        error: `تعذر إتمام التشكيل الآلي (النص الأصلي محفوظ): ${err?.message || err}`,
      };
    }
  }
}
