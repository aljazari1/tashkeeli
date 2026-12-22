/* المعجم العربي الواسع وقواعد التحقق اللغوي والصرفي (للمتصفح — محلياً 100%)
 *
 * يجمع بين معجم عربي موثّق (35,000+ كلمة مرتّبة بالتواتر + ~9,660 جذعاً غير ملتبس + الثوابت اللغوية)
 * لتحسين دقة القراءة من الصور وتدعيم التشكيل الآلي دون تعديل الحروف الأصلية للمستخدم.
 */

const CACHE_NAME = "tashkeeli-assets-v1";
const HARAKAT_SET = new Set([
  "\u064B", "\u064C", "\u064D", "\u064E", "\u064F", "\u0650",
  "\u0651", "\u0652", "\u0653", "\u0654", "\u0655", "\u0670",
]);
const PURE_AR_RE = /^[\u0621-\u063A\u0641-\u064A]+$/;

export const SUN_LETTERS = new Set([..."تثدذرزسشصضطظلن"]);
export const MOON_LETTERS = new Set([..."أإآبجحخعغفقكمهوي"]);
export const GENUINE_AAL_PREFIXES = ["آلة", "آلات", "آلي", "آلام", "آلاف", "آله", "آلت", "آلو"];
export const DEFINITE_PREFIX_RE = /^[وفبك]?[اآٱ]ل[\u0621-\u064A]{2,}$/;
export const TANWIN_TO_VOWEL = { "\u064B": "\u064E", "\u064C": "\u064F", "\u064D": "\u0650" };

export const NON_STANDARD_AL_WORDS = new Set([
  "الله", "اللهم", "الذي", "التي", "الذين", "اللذان", "اللتان",
  "اللذين", "اللتين", "اللواتي", "اللاتي", "اللائي", "الآن",
]);

const PROCLITIC_VOCALIZED = [
  ["وبال", "وَبِال"], ["فبال", "فَبِال"], ["وكال", "وَكَال"], ["فكال", "فَكَال"],
  ["ولل", "وَلِل"], ["فلل", "فَلِل"], ["وال", "وَال"], ["فال", "فَال"],
  ["بال", "بِال"], ["كال", "كَال"], ["لل", "لِل"], ["ال", "ال"],
  ["وب", "وَبِ"], ["فب", "فَبِ"], ["وك", "وَكَ"], ["فك", "فَكَ"],
  ["ول", "وَلِ"], ["فل", "فَلِ"],
  ["و", "وَ"], ["ف", "فَ"], ["ب", "بِ"], ["ك", "كَ"], ["ل", "لِ"],
];

const OCR_PROCLITICS = [
  "", "وبال", "فبال", "وكال", "فكال", "ولل", "فلل", "وال", "فال", "بال", "كال",
  "لل", "ال", "وب", "فب", "وك", "فك", "ول", "فل", "وس", "فس", "و", "ف", "ب", "ك", "ل", "س",
];
const OCR_ENCLITICS = [
  "هما", "هم", "هن", "كم", "كن", "نا", "ها", "ني", "ون", "ين", "ات", "ان",
  "تم", "تن", "وا", "تا", "ه", "ك", "ي", "ت", "ة", "ا",
];
const POSSESSIVE_ENCLITICS = new Set(["هما", "هم", "هن", "كم", "كن", "نا", "ها", "ني", "ه", "ك"]);

const OCR_CONFUSION_MAP = {
  "ت": ["ث", "ن", "ب", "ي", "ة"],
  "ث": ["ت", "ن", "ب", "ي"],
  "ب": ["ت", "ن", "ي", "ث"],
  "ن": ["ت", "ب", "ث", "ي"],
  "ي": ["ب", "ت", "ن", "ى"],
  "ى": ["ي"],
  "ج": ["ح", "خ"],
  "ح": ["ج", "خ"],
  "خ": ["ح", "ج"],
  "د": ["ذ"],
  "ذ": ["د"],
  "ر": ["ز"],
  "ز": ["ر"],
  "س": ["ش"],
  "ش": ["س"],
  "ص": ["ض"],
  "ض": ["ص"],
  "ط": ["ظ"],
  "ظ": ["ط"],
  "ع": ["غ"],
  "غ": ["ع"],
  "ف": ["ق"],
  "ق": ["ف"],
  "ه": ["ة"],
  "ة": ["ه", "ت"],
  "ا": ["أ", "إ", "آ"],
  "آ": ["ا", "أ"],
};

/**
 * Curated classical / belletristic Arabic vocabulary missing from the modern frequency-ranked OCR list.
 * These are registered as "known" (behind every real frequency rank) so OCR verification neither flags
 * them as errors nor rewrites them into unrelated common words, while still letting typo candidates
 * win over them when correcting.
 */
const EXTRA_CLASSICAL_WORDS = (
  "الصدغ صدغ أصداغ أصداغه صدغه صدغها صدغهما والعذار عذار عذاره عذارها عذارهم " +
  "ذقن ذقنه ذقنها ذقنهم الشوارب قرط أقراط القرط المرط مرط زرافين زرافة زراف " +
  "معالين معال المعالين المقارب مقارب تلسع لسع فثغرك ثغر ثغرك ثغره ثغور ثغورها " +
  "ريقه ريق ريقا أرياق الريق رضاب رضابه الخز خز الخزوز المشك السمط سمط سماط " +
  "أرقم تغلفه تغلف غلف ينقش نقوش طرز الطرز الزبرج زبرج زبرجد النصيح نصيح " +
  "النصاحة نصوح تسقيه تسقى يسقي سقى حواجب حاجب حاجبه حواجبه جباه ناصية ناصيته " +
  "نواصي غدائر ذؤابة ذؤابته ذوائب ذوائبه خدود وجنتاه عارضاه عوارض مقل مقلته " +
  "مقلتاه مقلتيه أقحوان أقحوانة لثغ لثغته شفتاه شفتيه زبرجده لآلئ أسورة دملج " +
  "دمالج خلخال خلاخيل صبوح غبوق غبوقه صبوحه ساجعة حداء شاد شداة ورقاء ورقهاء " +
  "سجع سجعة سجعات طرائف لطائف بدائع نثر ناثر ناظم أدباء بلغاء فصحاء خطباء واعظ وعاظ " +
  "جلف جلفا حشف حشفا"
).split(" ");

const EXTRA_WORD_RANK_BASE = 1000000000;

let cachedLexicon = null;
let loadPromise = null;

/**
 * Fetch an asset with transparent Browser Cache API persistence for instant repeat visits.
 */
export async function fetchWithCache(url) {
  try {
    if (typeof caches !== "undefined") {
      const cache = await caches.open(CACHE_NAME);
      const hit = await cache.match(url);
      if (hit && hit.ok) {
        return hit;
      }
      const resp = await fetch(url);
      if (resp.ok) {
        try {
          await cache.put(url, resp.clone());
        } catch (_) {
          // Ignore quota errors cleanly
        }
      }
      return resp;
    }
  } catch (_) {
    // Fallback to plain fetch when Cache API is unavailable
  }
  return fetch(url);
}

export async function loadArabicLexicon(url = "./models/arabic_lexicon.json") {
  if (cachedLexicon) return cachedLexicon;
  if (loadPromise) return loadPromise;

  loadPromise = (async () => {
    try {
      const resp = await fetchWithCache(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const raw = await resp.json();
      const ocrRank = new Map();
      const words = (raw.ocrWords || "").split(" ");
      for (let i = 0; i < words.length; i++) {
        if (words[i]) ocrRank.set(words[i], i);
      }
      for (let i = 0; i < EXTRA_CLASSICAL_WORDS.length; i++) {
        const w = EXTRA_CLASSICAL_WORDS[i];
        if (w && !ocrRank.has(w)) ocrRank.set(w, EXTRA_WORD_RANK_BASE + i);
      }
      cachedLexicon = {
        ocrRank,
        lexStems: raw.lexStems || {},
        invariant: raw.invariant || {},
        form8Alt: new Set(raw.form8Alt || []),
        inputNorm: raw.inputNorm || {},
      };
      return cachedLexicon;
    } catch (_) {
      cachedLexicon = {
        ocrRank: new Map(),
        lexStems: {},
        invariant: {},
        form8Alt: new Set(),
        inputNorm: {},
      };
      return cachedLexicon;
    }
  })();

  return loadPromise;
}

export function getLoadedLexicon() {
  return (
    cachedLexicon || {
      ocrRank: new Map(),
      lexStems: {},
      invariant: {},
      form8Alt: new Set(),
      inputNorm: {},
    }
  );
}

export function splitVocalizedMarks(vocalized) {
  const pairs = [];
  for (const ch of vocalized) {
    if (HARAKAT_SET.has(ch) && pairs.length > 0) {
      pairs[pairs.length - 1][1] += ch;
    } else {
      pairs.push([ch, ""]);
    }
  }
  return pairs;
}

export function sanitizeSingleCharMarks(marks) {
  if (!marks || marks.length <= 1) return marks || "";
  const hasShadda = marks.includes("\u0651");
  const vowels = [...marks].filter((c) => c !== "\u0651");
  return (hasShadda ? "\u0651" : "") + (vowels[0] || "");
}

export function normalizeWordForModelInput(word) {
  const lex = getLoadedLexicon();
  if (Object.prototype.hasOwnProperty.call(lex.inputNorm, word)) {
    return lex.inputNorm[word];
  }
  if (word.length >= 3 && "وفبكل".includes(word[0])) {
    const rest = word.slice(1);
    if (Object.prototype.hasOwnProperty.call(lex.inputNorm, rest)) {
      return word[0] + lex.inputNorm[rest];
    }
  }
  const hasSinglePref = word.length >= 4 && "وفبك".includes(word[0]);
  const bare = hasSinglePref ? word.slice(1) : word;
  if (bare.startsWith("آل") && bare.length >= 4 && !GENUINE_AAL_PREFIXES.some((p) => bare.startsWith(p))) {
    return hasSinglePref ? word[0] + "ا" + word.slice(2) : "ا" + word.slice(1);
  }
  return word;
}

export function lookupInvariantMarks(word) {
  const lex = getLoadedLexicon();
  if (Object.prototype.hasOwnProperty.call(lex.invariant, word)) {
    const pairs = splitVocalizedMarks(lex.invariant[word]);
    if (pairs.length === word.length) return pairs.map((p) => p[1]);
  }
  if (word.length >= 3 && (word[0] === "و" || word[0] === "ف")) {
    const rest = word.slice(1);
    if (Object.prototype.hasOwnProperty.call(lex.invariant, rest)) {
      const pairs = splitVocalizedMarks(lex.invariant[rest]);
      if (pairs.length === rest.length) return ["\u064E", ...pairs.map((p) => p[1])];
    }
  }
  return null;
}

export function lookupLexiconStemMarks(word) {
  const lex = getLoadedLexicon();
  if (Object.prototype.hasOwnProperty.call(lex.lexStems, word)) {
    const pairs = splitVocalizedMarks(lex.lexStems[word]);
    if (pairs.length === word.length) return pairs.map((p) => p[1]);
  }
  for (const [rawPref, vocPref] of PROCLITIC_VOCALIZED) {
    if (word.startsWith(rawPref) && word.length - rawPref.length >= 3) {
      const stem = word.slice(rawPref.length);
      if (Object.prototype.hasOwnProperty.call(lex.lexStems, stem)) {
        const prefPairs = splitVocalizedMarks(vocPref);
        const stemPairs = splitVocalizedMarks(lex.lexStems[stem]);
        if (prefPairs.length + stemPairs.length === word.length) {
          return [...prefPairs.map((p) => p[1]), ...stemPairs.map((p) => p[1])];
        }
      }
    }
  }
  return null;
}

export function isDefiniteAlWord(word) {
  if (!DEFINITE_PREFIX_RE.test(word)) return false;
  const bare = word.length >= 4 && "وفبك".includes(word[0]) ? word.slice(1) : word;
  if (bare.startsWith("آل") && GENUINE_AAL_PREFIXES.some((p) => bare.startsWith(p))) return false;
  const lex = getLoadedLexicon();
  if (lex.form8Alt.has(bare) || NON_STANDARD_AL_WORDS.has(bare)) return false;
  return true;
}

export function findDefiniteAlPositions(wordStr) {
  const lex = getLoadedLexicon();
  const n = wordStr.length;
  if (n >= 5 && (wordStr.startsWith("ولل") || wordStr.startsWith("فلل"))) {
    const rest = wordStr.slice(1);
    if (!["لله", "للهم", "للذي", "للتي", "للذين", "للاتي", "اللواتي"].includes(rest)) {
      return [2, 3];
    }
  }
  if (wordStr.startsWith("لل") && n >= 4) {
    if (!["لله", "للهم", "للذي", "للتي", "للذين", "للاتي", "اللواتي"].includes(wordStr)) {
      return [1, 2];
    }
  }
  let offset = 0;
  if (n >= 6 && (wordStr.startsWith("وب") || wordStr.startsWith("فب") || wordStr.startsWith("وك") || wordStr.startsWith("فك"))) {
    offset = 2;
  } else if (n >= 4 && "وفبك".includes(wordStr[0])) {
    offset = 1;
  }
  const bare = wordStr.slice(offset);
  if (bare.length < 4 || !"اآٱ".includes(bare[0]) || bare[1] !== "ل") return null;
  if (bare.startsWith("آل") && GENUINE_AAL_PREFIXES.some((p) => bare.startsWith(p))) return null;
  if (lex.form8Alt.has(bare) || NON_STANDARD_AL_WORDS.has(bare)) return null;
  return [offset + 1, offset + 2];
}

export function applyArabicOrthographicGuards(units, wordIndices, appliedMarks, wordStr, preserveExisting) {
  const nW = wordIndices.length;
  if (!nW) return;

  const anyVoc = wordIndices.some((ui) => Boolean(appliedMarks[ui]));
  const sacredBare = nW === 5 && "وفبكت".includes(wordStr[0]) ? wordStr.slice(1) : wordStr;

  // 1. Sacred word اللَّه (+ optional single proclitic)
  if (sacredBare === "الله" && anyVoc) {
    const off = nW - 4;
    const lam1Ui = wordIndices[off + 1];
    const lam2Ui = wordIndices[off + 2];
    if (!(preserveExisting && units[lam1Ui].existingMarks)) appliedMarks[lam1Ui] = "";
    if (!(preserveExisting && units[lam2Ui].existingMarks)) appliedMarks[lam2Ui] = "\u0651\u064E";
  }

  // 2. Sun & Moon الـ rules
  const alPos = anyVoc ? findDefiniteAlPositions(wordStr) : null;
  if (alPos) {
    const [lamPos, nextPos] = alPos;
    const lamUi = wordIndices[lamPos];
    const nextUi = wordIndices[nextPos];
    const nextCh = units[nextUi].baseChar;
    if (SUN_LETTERS.has(nextCh)) {
      if (!(preserveExisting && units[lamUi].existingMarks)) appliedMarks[lamUi] = "";
      if (!(preserveExisting && units[nextUi].existingMarks)) {
        const nm = appliedMarks[nextUi] || "";
        if (nm && !nm.includes("\u0651")) appliedMarks[nextUi] = "\u0651" + nm;
      }
    } else if (MOON_LETTERS.has(nextCh)) {
      if (!(preserveExisting && units[lamUi].existingMarks)) appliedMarks[lamUi] = "\u0652";
      if (!(preserveExisting && units[nextUi].existingMarks)) {
        const nm = appliedMarks[nextUi] || "";
        if (nm && nm.includes("\u0651")) appliedMarks[nextUi] = nm.replace("\u0651", "");
      }
    }
  }

  // 3. Definite article الـ never takes Tanwin
  if (isDefiniteAlWord(wordStr)) {
    for (const ui of wordIndices.slice(-2)) {
      if (preserveExisting && units[ui].existingMarks) continue;
      const m = appliedMarks[ui];
      if (!m) continue;
      for (const [tanwin, vowel] of Object.entries(TANWIN_TO_VOWEL)) {
        if (m.includes(tanwin)) {
          appliedMarks[ui] = m.replace(tanwin, vowel);
          break;
        }
      }
    }
  }

  // 4. Prevent double Fathatan on final Alef / Alef Maqsura
  if (nW >= 2) {
    const lastUi = wordIndices[nW - 1];
    const prevUi = wordIndices[nW - 2];
    if (units[lastUi].baseChar === "\u0627" || units[lastUi].baseChar === "\u0649") {
      const lastM = appliedMarks[lastUi] || "";
      const prevM = appliedMarks[prevUi] || "";
      if (lastM.includes("\u064B")) {
        if (prevM.includes("\u064B")) appliedMarks[prevUi] = prevM.replace("\u064B", "");
        else if (prevM === "\u064E" && !units[prevUi].existingMarks) appliedMarks[prevUi] = "";
      }
    }
  }

  // 5. Bare Alef (ا), Alef Maqsura (ى), and Alef Madda (آ) constraints
  const lastUi = wordIndices[nW - 1];
  for (const ui of wordIndices) {
    if (preserveExisting && units[ui].existingMarks) continue;
    const ch = units[ui].baseChar;
    const m = appliedMarks[ui] || "";
    if (ch === "\u0627" || ch === "\u0649") {
      if (m && !(ui === lastUi && m === "\u064B")) appliedMarks[ui] = "";
    } else if (ch === "\u0622") {
      if (m && /[\u064F\u0650\u0652\u0651]/.test(m)) appliedMarks[ui] = "";
    }
  }

  // 6. Mandatory Fatha before medial long-vowel ا, final ى (non-kasra), and Ta Marbuta ة
  const alLamPos = alPos ? alPos[0] : -1;
  if (anyVoc && nW >= 2) {
    for (let k = 0; k < nW - 1; k++) {
      const ui = wordIndices[k];
      const nextUi = wordIndices[k + 1];
      const ch = units[ui].baseChar;
      const nch = units[nextUi].baseChar;

      if (nch === "\u0627") {
        const isProcliticWasl = k === 0 && "وفبك".includes(ch);
        const isDefiniteAlAlef = alLamPos > 0 && k + 1 === alLamPos - 1;
        const isAlWasl = k === alLamPos;
        const isPluralWaw = ch === "و" && k + 1 === nW - 1;
        const isFinalTanwinAlef = k + 1 === nW - 1 && (appliedMarks[nextUi] || "").includes("\u064B");
        if (!isProcliticWasl && !isDefiniteAlAlef && !isAlWasl && !isPluralWaw && !isFinalTanwinAlef) {
          if (!(preserveExisting && units[ui].existingMarks)) {
            const m = appliedMarks[ui] || "";
            if (!m.includes("\u064B") && (!m || /[\u064F\u0650\u0652]/.test(m))) {
              appliedMarks[ui] = (m.includes("\u0651") ? "\u0651" : "") + "\u064E";
            }
          }
        }
      } else if (nch === "\u0649" && k + 1 === nW - 1) {
        if (!(preserveExisting && units[ui].existingMarks)) {
          const m = appliedMarks[ui] || "";
          const nm = appliedMarks[nextUi] || "";
          if (!m.includes("\u064B") && !nm.includes("\u064B") && !m.includes("\u0650")) {
            if (!m || /[\u064F\u0652]/.test(m)) {
              appliedMarks[ui] = (m.includes("\u0651") ? "\u0651" : "") + "\u064E";
            }
          }
        }
      } else if (nch === "\u0629" && ch !== "\u0627" && ch !== "\u0622") {
        if (!(preserveExisting && units[ui].existingMarks)) {
          const m = appliedMarks[ui] || "";
          if (!m || /[\u064F\u0650\u0652]/.test(m)) {
            appliedMarks[ui] = (m.includes("\u0651") ? "\u0651" : "") + "\u064E";
          }
        }
      }
    }

    if (units[lastUi].baseChar === "\u0629" && !(preserveExisting && units[lastUi].existingMarks)) {
      if ((appliedMarks[lastUi] || "").includes("\u0651")) {
        appliedMarks[lastUi] = appliedMarks[lastUi].replace("\u0651", "");
      }
    }
  }

  // 7. Attached pronoun ـه / ـهم / ـهما / ـهن kasra harmony
  if (anyVoc && nW >= 3 && !isDefiniteAlWord(wordStr) && sacredBare !== "الله") {
    let haIdx = -1;
    if (wordStr.endsWith("ه")) haIdx = nW - 1;
    else if ((wordStr.endsWith("هم") || wordStr.endsWith("هن")) && nW >= 4) haIdx = nW - 2;
    else if (wordStr.endsWith("هما") && nW >= 5) haIdx = nW - 3;

    if (haIdx >= 1) {
      const haUi = wordIndices[haIdx];
      const prevUi = wordIndices[haIdx - 1];
      if (!(preserveExisting && units[haUi].existingMarks)) {
        const haM = appliedMarks[haUi] || "";
        const prevM = appliedMarks[prevUi] || "";
        const prevCh = units[prevUi].baseChar;
        if (haM === "\u064F" && (prevM.includes("\u0650") || (prevCh === "ي" && prevM.includes("\u0652")))) {
          appliedMarks[haUi] = "\u0650";
        }
      }
    }
  }

  // 8. Hamza-below-Alef (إ) always takes Kasra
  if (anyVoc) {
    for (const ui of wordIndices) {
      if (units[ui].baseChar === "\u0625") {
        if (!appliedMarks[ui] || !(preserveExisting && units[ui].existingMarks)) {
          appliedMarks[ui] = "\u0650";
        }
      }
    }
  }

  // 9. No word-initial Sukun or Shadda
  const firstUi = wordIndices[0];
  if (!(preserveExisting && units[firstUi].existingMarks)) {
    let fm = appliedMarks[firstUi] || "";
    if (fm.includes("\u0651")) fm = fm.replace("\u0651", "");
    if (fm === "\u0652") fm = "";
    appliedMarks[firstUi] = fm;
  }

  // 10. Negation particle لا
  if (wordStr === "لا" && nW === 2 && !appliedMarks[wordIndices[0]]) {
    appliedMarks[wordIndices[0]] = "\u064E";
  }

  // 11. Canonical Unicode mark order
  for (const ui of wordIndices) {
    if (appliedMarks[ui]) appliedMarks[ui] = sanitizeSingleCharMarks(appliedMarks[ui]);
  }
}

/* ==================== التحقق المعجمي وتصحيح أخطاء القراءة المصوّرة ==================== */

export function isKnownArabicWord(word) {
  if (!word || !PURE_AR_RE.test(word)) return false;
  const lex = getLoadedLexicon();
  const ocrRank = lex.ocrRank;
  if (ocrRank.size === 0) return true;
  if (
    ocrRank.has(word) ||
    Object.prototype.hasOwnProperty.call(lex.invariant, word) ||
    Object.prototype.hasOwnProperty.call(lex.lexStems, word)
  ) {
    return true;
  }

  for (const p of OCR_PROCLITICS) {
    if (p && !word.startsWith(p)) continue;
    const rem = word.slice(p.length);
    if (rem.length < 2) continue;
    const isDefP = p.endsWith("ال") || p.endsWith("لل") || rem.startsWith("ال") || rem.startsWith("لل");
    if (isDefP && rem.endsWith("ه") && ocrRank.has(word.slice(0, -1) + "ة") && !ocrRank.has(word)) {
      continue;
    }
    if (ocrRank.has(rem) || Object.prototype.hasOwnProperty.call(lex.lexStems, rem)) {
      return true;
    }
    for (const s of OCR_ENCLITICS) {
      if (isDefP && POSSESSIVE_ENCLITICS.has(s)) continue;
      if (rem.endsWith(s) && rem.length - s.length >= 2) {
        const st = rem.slice(0, rem.length - s.length);
        if (ocrRank.has(st) || Object.prototype.hasOwnProperty.call(lex.lexStems, st)) return true;
        if (st.endsWith("ت") && ocrRank.has(st.slice(0, -1) + "ة")) return true;
        if (st.endsWith("ا") && ocrRank.has(st.slice(0, -1) + "ى")) return true;
      }
    }
  }
  return false;
}

export function correctOcrArabicWord(word, confidence = 100) {
  if (!word) return word;
  const m = word.match(/^([^\u0621-\u064A]*)([\u0621-\u064A]+)([^\u0621-\u064A]*)$/);
  if (!m) return word;
  const [, lead, core, trail] = m;
  if (core.length < 3) return word;

  if (core === "اللة" || core === "آلله" || core === "آللة" || core === "أللّه" || core === "اللّه") {
    return `${lead}الله${trail}`;
  }

  // Print scans often show "ٱل" (alef wasla ligature) misread as "آل" or "آال" -> restore the plain article
  if (core.includes("آال")) {
    const fixed = core.replace(/آال/g, "ال");
    if (isKnownArabicWord(fixed)) return `${lead}${fixed}${trail}`;
  }

  const lex = getLoadedLexicon();
  const ocrRank = lex.ocrRank;
  if (ocrRank.size === 0) return word;

  const hasSinglePref = core.length >= 4 && "وفبك".includes(core[0]);
  const bare = hasSinglePref ? core.slice(1) : core;
  if (bare.startsWith("آل") && bare.length >= 4 && !GENUINE_AAL_PREFIXES.some((p) => bare.startsWith(p))) {
    const fixed = hasSinglePref ? core[0] + "ا" + core.slice(2) : "ا" + core.slice(1);
    if (isKnownArabicWord(fixed)) return `${lead}${fixed}${trail}`;
  }

  if (core.endsWith("اء") && core.length >= 5 && !isKnownArabicWord(core)) {
    const withoutHamza = core.slice(0, -1);
    if (ocrRank.has(withoutHamza) || isKnownArabicWord(withoutHamza)) {
      return `${lead}${withoutHamza}${trail}`;
    }
  }

  if (isKnownArabicWord(core)) return word;
  // Only rewrite when Tesseract itself is unsure about the word. Confident readings are left untouched
  // so genuine rare/classical Arabic words are not "corrected" into unrelated common words.
  if (confidence >= 90) return word;

  const candidates = [];
  const seen = new Set();
  for (let i = 0; i < core.length; i++) {
    const alts = OCR_CONFUSION_MAP[core[i]];
    if (!alts) continue;
    for (const alt of alts) {
      const cand = core.slice(0, i) + alt + core.slice(i + 1);
      if (seen.has(cand)) continue;
      seen.add(cand);
      const rank = ocrRank.get(cand);
      if (rank !== undefined) candidates.push([rank, cand]);
    }
  }

  if (!candidates.length) return word;
  candidates.sort((a, b) => a[0] - b[0]);
  const [bestRank, bestWord] = candidates[0];
  if (candidates.length === 1 && bestRank < 16000) return `${lead}${bestWord}${trail}`;
  if (candidates.length >= 2 && bestRank < 5000 && candidates[1][0] > bestRank * 8) {
    return `${lead}${bestWord}${trail}`;
  }
  return word;
}

export function postprocessOcrArabicText(text) {
  if (!text) return "";
  let s = text;
  s = s.replace(/([\u0621-\u064A])\s*\.؛/g, "$1،");
  s = s.replace(/([\u0621-\u064A])\s*,(?=\s|$)/g, "$1،");
  s = s.replace(/(^|[\s،؛؟.,:()«»"'\-])ل[ \t]+ا(?=[\s،؛؟.,:()«»"'\-]|$)/g, "$1لا");
  s = s.replace(/(^|[\s،؛؟.,:()«»"'\-])و[ \t]+([\u0621-\u064A]{2,})/g, "$1و$2");
  // Tesseract frequently reads the Arabic comma "،" as "»". When a line has closing guillemets without
  // any opening "«", treat them as commas instead of leaving quote marks mid-sentence.
  s = s
    .split("\n")
    .map((line) =>
      line.includes("»") && !line.includes("«") && !line.includes("“")
        ? line.replace(/»/g, "،")
        : line
    )
    .join("\n");
  return s;
}
