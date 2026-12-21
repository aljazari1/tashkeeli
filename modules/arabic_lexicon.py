"""Broad Arabic Lexicon & Morpho-Phonological Engine for OCR Verification and Diacritization.

Loads the compiled open-source Arabic lexicon (`docs/models/arabic_lexicon.json`) derived from
Ayaspell (hunspell-ar), Arramooz Al-Waseet, and Arabic corpus frequency data:
  1. Verified 35,000-word frequency-ranked Arabic dictionary + morphological affix checker for
     high-precision post-OCR correction of low-confidence Arabic dot/glyph/punctuation confusions.
  2. Curated invariant closed-class & sacred Arabic vocalization lexicon (~190 roots, 1,000+ clitic
     forms) plus ~9,660 vetted unambiguous Arramooz stems for rescuing skipped words and dropped marks.
  3. Airtight Arabic morpho-phonological rules (Sun/Moon الـ with Form VIII التـ exceptions,
     mandatory fatha before medial ا/final ى/ة, attached pronoun ـه kasra harmony, sacred اللَّه guard).
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

import config

HARAKAT_CHARS = frozenset(
    {
        "\u064B", "\u064C", "\u064D", "\u064E", "\u064F", "\u0650",
        "\u0651", "\u0652", "\u0653", "\u0654", "\u0655", "\u0670",
    }
)
HARAKAT_RE = re.compile(r"[\u064B-\u0655\u0670]")
PURE_ARABIC_WORD_RE = re.compile(r"^[\u0621-\u063A\u0641-\u064A]+$")

SUN_LETTERS = frozenset("تثدذرزسشصضطظلن")
MOON_LETTERS = frozenset("أإآبجحخعغفقكمهوي")

GENUINE_AAL_PREFIXES = ("آلة", "آلات", "آلي", "آلام", "آلاف", "آله", "آلت", "آلو")
DEFINITE_PREFIX_RE = re.compile(r"^[وفبك]?[اآٱ]ل[\u0621-\u064A]{2,}$")
TANWIN_TO_VOWEL = {"\u064B": "\u064E", "\u064C": "\u064F", "\u064D": "\u0650"}

# Special words beginning with ال that are NOT standard sun/moon definite noun prefixes
NON_STANDARD_AL_WORDS = frozenset(
    {
        "الله", "اللهم", "الذي", "التي", "الذين", "اللذان", "اللتان",
        "اللذين", "اللتين", "اللواتي", "اللاتي", "اللائي", "الآن",
    }
)

# Arabic proclitics with their standard vocalizations
PROCLITIC_VOCALIZED: Tuple[Tuple[str, str], ...] = (
    ("وبال", "وَبِال"),
    ("فبال", "فَبِال"),
    ("وكال", "وَكَال"),
    ("فكال", "فَكَال"),
    ("ولل", "وَلِل"),
    ("فلل", "فَلِل"),
    ("وال", "وَال"),
    ("فال", "فَال"),
    ("بال", "بِال"),
    ("كال", "كَال"),
    ("لل", "لِل"),
    ("ال", "ال"),
    ("وب", "وَبِ"),
    ("فب", "فَبِ"),
    ("وك", "وَكَ"),
    ("فك", "فَكَ"),
    ("ول", "وَلِ"),
    ("فل", "فَلِ"),
    ("و", "وَ"),
    ("ف", "فَ"),
    ("ب", "بِ"),
    ("ك", "كَ"),
    ("ل", "لِ"),
)

# Suffixes used for morphological validity checks in OCR verification
_OCR_PROCLITICS = (
    "وبال", "فبال", "وكال", "فكال", "ولل", "فلل", "وال", "فال", "بال", "كال",
    "لل", "ال", "وب", "فب", "وك", "فك", "ول", "فل", "وس", "فس", "و", "ف", "ب", "ك", "ل", "س",
)
_OCR_ENCLITICS = (
    "هما", "هم", "هن", "كم", "كن", "نا", "ها", "ني", "ون", "ين", "ات", "ان",
    "تم", "تن", "وا", "تا", "ه", "ك", "ي", "ت", "ة", "ا",
)

# Visually similar Arabic dot/glyph OCR confusion map
OCR_CONFUSION_MAP: Dict[str, Tuple[str, ...]] = {
    "ت": ("ث", "ن", "ب", "ي", "ة"),
    "ث": ("ت", "ن", "ب", "ي"),
    "ب": ("ت", "ن", "ي", "ث"),
    "ن": ("ت", "ب", "ث", "ي"),
    "ي": ("ب", "ت", "ن", "ى"),
    "ى": ("ي",),
    "ج": ("ح", "خ"),
    "ح": ("ج", "خ"),
    "خ": ("ح", "ج"),
    "د": ("ذ",),
    "ذ": ("د",),
    "ر": ("ز",),
    "ز": ("ر",),
    "س": ("ش",),
    "ش": ("س",),
    "ص": ("ض",),
    "ض": ("ص",),
    "ط": ("ظ",),
    "ظ": ("ط",),
    "ع": ("غ",),
    "غ": ("ع",),
    "ف": ("ق",),
    "ق": ("ف",),
    "ه": ("ة",),
    "ة": ("ه", "ت"),
    "ا": ("أ", "إ", "آ"),
    "آ": ("ا", "أ"),
}


@dataclass(frozen=True)
class ArabicLexiconData:
    """In-memory indexed Arabic lexicon for O(1) OCR verification and diacritization lookup."""

    ocr_rank: Dict[str, int]
    lex_stems: Dict[str, str]
    invariant: Dict[str, str]
    form8_alt: FrozenSet[str]
    input_norm: Dict[str, str]


_LEXICON_LOCK = threading.Lock()
_CACHED_LEXICON: Optional[ArabicLexiconData] = None


def _find_lexicon_json_path() -> Optional[Path]:
    candidates = [
        config.BASE_DIR / "docs" / "models" / "arabic_lexicon.json",
        config.TASHKEEL_MODELS_DIR / "arabic_lexicon.json",
    ]
    for p in candidates:
        if p.is_file() and p.stat().st_size > 1000:
            return p
    return None


def get_arabic_lexicon() -> ArabicLexiconData:
    """Load and cache the compiled Arabic lexicon (thread-safe, O(1) lookup)."""
    global _CACHED_LEXICON
    if _CACHED_LEXICON is not None:
        return _CACHED_LEXICON

    with _LEXICON_LOCK:
        if _CACHED_LEXICON is not None:
            return _CACHED_LEXICON

        path = _find_lexicon_json_path()
        if path is None:
            _CACHED_LEXICON = ArabicLexiconData(
                ocr_rank={},
                lex_stems={},
                invariant={},
                form8_alt=frozenset(),
                input_norm={},
            )
            return _CACHED_LEXICON

        raw = json.loads(path.read_text(encoding="utf-8"))
        words = (raw.get("ocrWords") or "").split(" ")
        ocr_rank = {w: idx for idx, w in enumerate(words) if w}
        _CACHED_LEXICON = ArabicLexiconData(
            ocr_rank=ocr_rank,
            lex_stems=raw.get("lexStems") or {},
            invariant=raw.get("invariant") or {},
            form8_alt=frozenset(raw.get("form8Alt") or ()),
            input_norm=raw.get("inputNorm") or {},
        )
        return _CACHED_LEXICON


def split_vocalized_marks(vocalized: str) -> List[Tuple[str, str]]:
    """Split a vocalized Arabic string into [(base_char, marks), ...] pairs."""
    pairs: List[Tuple[str, str]] = []
    for ch in vocalized:
        if ch in HARAKAT_CHARS and pairs:
            base, m = pairs[-1]
            pairs[-1] = (base, m + ch)
        else:
            pairs.append((ch, ""))
    return pairs


def normalize_word_for_model_input(word: str) -> str:
    """Safely normalize Egyptian dotless-ى / omitted-hamza / OCR-آلـ ONLY for CATT model input.

    The original characters in the user's text are NEVER mutated; this only improves CATT's
    internal Buckwalter representation so it predicts accurate diacritics.
    """
    lex = get_arabic_lexicon()
    if word in lex.input_norm:
        return lex.input_norm[word]

    # Check single conjunction/preposition proclitic + normalized base (e.g., وفى -> وفي, والى -> وإلى)
    if len(word) >= 3 and word[0] in {"و", "ف", "ب", "ك", "ل"}:
        rest = word[1:]
        if rest in lex.input_norm:
            return word[0] + lex.input_norm[rest]

    # OCR-misread definite article آلـ -> الـ
    bare = word[1:] if len(word) >= 4 and word[0] in {"و", "ف", "ب", "ك"} else word
    if bare.startswith("آل") and len(bare) >= 4 and not bare.startswith(GENUINE_AAL_PREFIXES):
        if word[0] in {"و", "ف", "ب", "ك"}:
            return word[0] + "ا" + word[2:]
        return "ا" + word[1:]

    return word


def lookup_invariant_marks(word: str) -> Optional[List[str]]:
    """Return exact per-character diacritics if `word` is an invariant closed-class Arabic form."""
    lex = get_arabic_lexicon()
    voc = lex.invariant.get(word)
    if voc is not None:
        pairs = split_vocalized_marks(voc)
        if len(pairs) == len(word):
            return [m for _, m in pairs]

    # Check و / ف proclitic + invariant (e.g., وفي، وإلى، وعلى، وهذا، وهذه، والذي، والتي، فهو)
    if len(word) >= 3 and word[0] in {"و", "ف"}:
        rest = word[1:]
        rest_voc = lex.invariant.get(rest)
        if rest_voc is not None:
            pairs = split_vocalized_marks(rest_voc)
            if len(pairs) == len(rest):
                return ["\u064E"] + [m for _, m in pairs]

    return None


def lookup_lexicon_stem_marks(word: str) -> Optional[List[str]]:
    """Lookup internal diacritics from our broad vetted Arramooz lexicon (supporting proclitics).

    Returns a list of marks aligned 1-to-1 with characters of `word` (final case-ending mark is
    empty unless the stem ends in a shadda), or None if not unambiguously found.
    """
    lex = get_arabic_lexicon()

    # Direct stem match
    voc = lex.lex_stems.get(word)
    if voc is not None:
        pairs = split_vocalized_marks(voc)
        if len(pairs) == len(word):
            return [m for _, m in pairs]

    # Proclitic + stem match (e.g., بالملف -> بِالْمَلَفّ, والبرنامج -> وَالْبَرْنَامَج)
    for raw_pref, voc_pref in PROCLITIC_VOCALIZED:
        if word.startswith(raw_pref) and len(word) - len(raw_pref) >= 3:
            stem = word[len(raw_pref):]
            stem_voc = lex.lex_stems.get(stem)
            if stem_voc is not None:
                pref_pairs = split_vocalized_marks(voc_pref)
                stem_pairs = split_vocalized_marks(stem_voc)
                if len(pref_pairs) + len(stem_pairs) == len(word):
                    return [m for _, m in pref_pairs] + [m for _, m in stem_pairs]

    return None


def is_definite_al_word(word: str) -> bool:
    """Return True if `word` carries the definite article الـ (excluding Form VIII التـ & genuine آلـ)."""
    if not DEFINITE_PREFIX_RE.match(word):
        return False
    bare = word[1:] if len(word) >= 4 and word[0] in {"و", "ف", "ب", "ك"} else word
    if bare.startswith("آل") and bare.startswith(GENUINE_AAL_PREFIXES):
        return False
    lex = get_arabic_lexicon()
    if bare in lex.form8_alt or bare in NON_STANDARD_AL_WORDS:
        return False
    return True


def is_known_arabic_word(word: str) -> bool:
    """Check whether an unvocalized Arabic word is valid via our 35k verified lexicon + morphology."""
    if not word or not PURE_ARABIC_WORD_RE.match(word):
        return False
    lex = get_arabic_lexicon()
    ocr_rank = lex.ocr_rank
    if not ocr_rank:
        return True
    if word in ocr_rank or word in lex.invariant or word in lex.lex_stems:
        return True

    # Morphological proclitic + enclitic stem validation
    # Note: definite الـ / للـ never co-occurs with possessive pronoun enclitics (ه/ها/هم/ك/كم/نا/ني)
    _POSSESSIVE_ENCLITICS = {"هما", "هم", "هن", "كم", "كن", "نا", "ها", "ني", "ه", "ك"}
    for p in ("",) + _OCR_PROCLITICS:
        if p and not word.startswith(p):
            continue
        rem = word[len(p):]
        if len(rem) < 2:
            continue
        is_def_p = p.endswith("ال") or p.endswith("لل") or rem.startswith(("ال", "لل"))
        # If definite الـ + rem ends in ه and swapping ه->ة yields a verified definite noun (e.g. المكتبة),
        # reject matching an indefinite possessive form (مكتبه = his office) in ocr_rank!
        if is_def_p and rem.endswith("ه") and (word[:-1] + "ة") in ocr_rank and word not in ocr_rank:
            continue
        if rem in ocr_rank or rem in lex.lex_stems:
            return True
        for s in _OCR_ENCLITICS:
            if is_def_p and s in _POSSESSIVE_ENCLITICS:
                continue
            if rem.endswith(s) and len(rem) - len(s) >= 2:
                st = rem[: -len(s)]
                if st in ocr_rank or st in lex.lex_stems:
                    return True
                if st.endswith("ت") and (st[:-1] + "ة") in ocr_rank:
                    return True
                if st.endswith("ا") and (st[:-1] + "ى") in ocr_rank:
                    return True
    return False


def correct_ocr_arabic_word(word: str, confidence: float = 100.0) -> str:
    """Correct high-certainty Arabic OCR dot/glyph errors using the verified lexicon.

    Only acts on OCR output (never direct user text) and strictly preserves every valid Arabic word.
    """
    if not word:
        return word

    # Preserve leading/trailing punctuation cleanly
    m = re.match(r"^([^\u0621-\u064A]*)([\u0621-\u064A]+)([^\u0621-\u064A]*)$", word)
    if not m:
        return word
    lead, core, trail = m.groups()
    if len(core) < 3:
        return word

    # 1. Always-safe sacred/OCR artifact fixes
    if core in {"اللة", "آلله", "آللة", "أللّه", "اللّه"}:
        return f"{lead}الله{trail}"

    lex = get_arabic_lexicon()
    ocr_rank = lex.ocr_rank
    if not ocr_rank:
        return word

    # 2. OCR misread of definite article آلـ -> الـ when الـ+rest is verified in lexicon
    bare = core[1:] if len(core) >= 4 and core[0] in {"و", "ف", "ب", "ك"} else core
    if bare.startswith("آل") and len(bare) >= 4 and not bare.startswith(GENUINE_AAL_PREFIXES):
        fixed = (core[0] + "ا" + core[2:]) if core[0] in {"و", "ف", "ب", "ك"} else ("ا" + core[1:])
        if is_known_arabic_word(fixed):
            return f"{lead}{fixed}{trail}"

    # 3. OCR comma after Alef misread as Hamza (e.g., صباحاء -> صباحا،)
    if core.endswith("اء") and len(core) >= 5 and not is_known_arabic_word(core):
        without_hamza = core[:-1]
        if without_hamza in ocr_rank or is_known_arabic_word(without_hamza):
            return f"{lead}{without_hamza}،{trail}"

    # 4. Never modify words already valid in the Arabic lexicon
    if is_known_arabic_word(core):
        return word
    if confidence >= 96.0:
        return word

    # 5. Single visual dot/glyph confusion lookup against top verified Arabic lexicon
    candidates: List[Tuple[int, str]] = []
    seen = set()
    for i, ch in enumerate(core):
        alts = OCR_CONFUSION_MAP.get(ch)
        if not alts:
            continue
        for alt in alts:
            cand = core[:i] + alt + core[i + 1 :]
            if cand in seen:
                continue
            seen.add(cand)
            rank = ocr_rank.get(cand)
            if rank is not None:
                candidates.append((rank, cand))

    if not candidates:
        return word

    candidates.sort(key=lambda x: x[0])
    best_rank, best_word = candidates[0]
    if len(candidates) == 1 and best_rank < 10000:
        return f"{lead}{best_word}{trail}"
    if confidence < 88.0:
        if len(candidates) == 1 and best_rank < 20000:
            return f"{lead}{best_word}{trail}"
        if len(candidates) >= 2 and best_rank < 5000 and candidates[1][0] > best_rank * 6:
            return f"{lead}{best_word}{trail}"

    return word


def postprocess_ocr_arabic_text(
    text: str,
    word_confidences: Optional[Sequence[Tuple[str, float]]] = None,
) -> str:
    """Clean OCR-specific Arabic punctuation and spacing glitches safely."""
    if not text:
        return ""
    s = text
    # Fix OCR Latin comma/mixed comma-semicolon adjacent to Arabic text (e.g. ظلام, or ظلام.؛ -> ظلام،)
    s = re.sub(r"([\u0621-\u064A])\s*\.؛", r"\1،", s)
    s = re.sub(r"([\u0621-\u064A])\s*,(?=\s|$)", r"\1،", s)
    # Re-join OCR-split لا ("ل ا") first so "و ل ا" becomes "و لا" -> "ولا"
    s = re.sub(r"(^|[\s،؛؟.,:()«»\"'\-])ل[ \t]+ا(?=[\s،؛؟.,:()«»\"'\-]|$)", r"\1لا", s)
    # Re-join OCR-split conjunction واو العطف (standalone و followed by space + Arabic word)
    s = re.sub(r"(^|[\s،؛؟.,:()«»\"'\-])و[ \t]+([\u0621-\u064A]{2,})", r"\1و\2", s)
    return s
