"""Offline Arabic Automatic Diacritization (Tashkeel) using CATT-EO ONNX (Apache-2.0).

Architecture & Licensing Notes:
- Engine: CATT-EO (Character-based Arabic Tashkeel Transformer, Encoder-Only),
  originally developed by Abjad AI and exported as a single stitched ONNX graph
  (Apache 2.0 License — free, open-source, commercial use permitted).
- Runtime: 100% local offline CPU inference via onnxruntime + numpy (zero cloud APIs,
  zero internet calls during inference, zero PyTorch bloat).
- Strict Safety Invariants:
  1. Never mutates original base characters (Arabic letters, hamzas, dots, English words,
     digits, punctuation, and whitespace are preserved bit-for-bit).
  2. Never diacritizes English text, numbers, or punctuation.
  3. Preserves pre-existing diacritics by default unless the user opts to overwrite them.
  4. Uses per-character softmax probabilities to skip uncertain words rather than
     guessing random harakat when context is ambiguous.
  5. Chunks long documents cleanly on paragraph/sentence/word boundaries without losing order.
"""

from __future__ import annotations

import html
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

import config
from modules.arabic_lexicon import (
    GENUINE_AAL_PREFIXES as _GENUINE_AAL_PREFIXES,
    MOON_LETTERS as _MOON_LETTERS,
    NON_STANDARD_AL_WORDS as _NON_STANDARD_AL_WORDS,
    SUN_LETTERS as _SUN_LETTERS,
    TANWIN_TO_VOWEL as _TANWIN_TO_VOWEL,
    get_arabic_lexicon,
    is_definite_al_word as _is_definite_al_word,
    lookup_invariant_marks,
    lookup_lexicon_stem_marks,
    normalize_word_for_model_input,
)

# Unicode Arabic diacritics (harakat + shadda + tanwin + superscript alef)
HARAKAT_SET = frozenset(
    {
        "\u064B",  # Fathatan (ً)
        "\u064C",  # Dammatan (ٌ)
        "\u064D",  # Kasratan (ٍ)
        "\u064E",  # Fatha (َ)
        "\u064F",  # Damma (ُ)
        "\u0650",  # Kasra (ِ)
        "\u0651",  # Shadda (ّ)
        "\u0652",  # Sukun (ْ)
        "\u0653",  # Maddah above
        "\u0654",  # Hamza above
        "\u0655",  # Hamza below
        "\u0670",  # Dagger alef (ٰ)
    }
)
CORE_HARAKAT_RE = re.compile(r"[\u064B-\u0652]")
ALL_HARAKAT_RE = re.compile(r"[\u064B-\u0655\u0670]")

# Standard Arabic base letters supported by CATT's Buckwalter vocabulary
UNI_TO_BUCKWALTER: Dict[str, str] = {
    "\u0621": "'",  # ء
    "\u0622": "|",  # آ
    "\u0623": ">",  # أ
    "\u0624": "&",  # ؤ
    "\u0625": "<",  # إ
    "\u0626": "}",  # ئ
    "\u0627": "A",  # ا
    "\u0628": "b",  # ب
    "\u0629": "p",  # ة
    "\u062A": "t",  # ت
    "\u062B": "v",  # ث
    "\u062C": "j",  # ج
    "\u062D": "H",  # ح
    "\u062E": "x",  # خ
    "\u062F": "d",  # د
    "\u0630": "*",  # ذ
    "\u0631": "r",  # ر
    "\u0632": "z",  # ز
    "\u0633": "s",  # س
    "\u0634": "$",  # ش
    "\u0635": "S",  # ص
    "\u0636": "D",  # ض
    "\u0637": "T",  # ط
    "\u0638": "Z",  # ظ
    "\u0639": "E",  # ع
    "\u063A": "g",  # غ
    "\u0641": "f",  # ف
    "\u0642": "q",  # ق
    "\u0643": "k",  # ك
    "\u0644": "l",  # ل
    "\u0645": "m",  # م
    "\u0646": "n",  # ن
    "\u0647": "h",  # ه
    "\u0648": "w",  # و
    "\u0649": "Y",  # ى
    "\u064A": "y",  # ي
    "\u0671": "A",  # ٱ (mapped for model input ONLY; original char preserved in output)
}

# CATT-EO vocabulary (Apache-2.0, abjadai/catt)
_CATT_LETTERS = [
    "<PAD>",
    "<BOS>",
    "<EOS>",
    " ",
    "$",
    "&",
    "'",
    "*",
    "<",
    ">",
    "A",
    "D",
    "E",
    "H",
    "S",
    "T",
    "Y",
    "Z",
    "b",
    "d",
    "f",
    "g",
    "h",
    "j",
    "k",
    "l",
    "m",
    "n",
    "p",
    "q",
    "r",
    "s",
    "t",
    "v",
    "w",
    "x",
    "y",
    "z",
    "|",
    "}",
    "<MASK>",
]
_LETTERS_MAP: Dict[str, int] = {ch: idx for idx, ch in enumerate(_CATT_LETTERS)}
_PAD_IDX = _LETTERS_MAP["<PAD>"]
_SPACE_IDX = _LETTERS_MAP[" "]

# CATT-EO 18 output diacritic classes -> Unicode marks
_CATT_TAG_TO_UNICODE: List[str] = [
    "",  # 0: <PAD>
    "",  # 1: <BOS>
    "",  # 2: <EOS>
    "",  # 3: <NT> (no tashkeel)
    "\u0651\u064F",  # 4: <SD>  shadda + damma
    "\u0651\u064C",  # 5: <SDD> shadda + dammatan
    "\u0651\u064E",  # 6: <SF>  shadda + fatha
    "\u0651\u064B",  # 7: <SFF> shadda + fathatan
    "\u0651\u0650",  # 8: <SK>  shadda + kasra
    "\u0651\u064D",  # 9: <SKK> shadda + kasratan
    "\u064B",  # 10: F  fathatan
    "\u064D",  # 11: K  kasratan
    "\u064C",  # 12: N  dammatan
    "\u064E",  # 13: a  fatha
    "\u0650",  # 14: i  kasra
    "\u0652",  # 15: o  sukun
    "\u064F",  # 16: u  damma
    "\u0651",  # 17: ~  shadda only
]

# Sentence-splitting punctuation that forms natural context boundaries
_BOUNDARY_CHARS = frozenset({"\n", ".", "!", "؟", "؛", "!", "。", "?"})


@dataclass
class DiacritizerEnvironment:
    """Status of local offline Arabic diacritization runtime and model weights."""

    available: bool
    engine_name: str = "CATT-EO Transformer (ONNX)"
    license_name: str = "Apache 2.0 (Free & Commercial-Friendly)"
    model_path: Optional[str] = None
    model_size_mb: float = 0.0
    onnxruntime_version: Optional[str] = None
    error_message: Optional[str] = None


def _sanitize_single_char_marks(marks: str) -> str:
    """Keep at most one Shadda + one vowel/tanwin in canonical order (Shadda before vowel)."""
    if len(marks) <= 1:
        return marks
    has_shadda = "\u0651" in marks
    vowels = [c for c in marks if c != "\u0651"]
    chosen_vowel = vowels[0] if vowels else ""
    return ("\u0651" if has_shadda else "") + chosen_vowel


def _find_definite_al_positions(word_str: str) -> Optional[Tuple[int, int]]:
    """Return (lam_pos, next_letter_pos) if `word_str` carries definite article الـ or لِلـ."""
    lex = get_arabic_lexicon()
    n = len(word_str)
    # Double proclitic + لِلـ (وللـ / فللـ)
    if n >= 5 and word_str.startswith(("ولل", "فلل")):
        rest = word_str[1:]
        if rest not in {"لله", "للهم", "للذي", "للتي", "للذين", "للاتي", "اللواتي"}:
            return (2, 3)

    # Case 1: لِلـ + noun (e.g., للكتاب، للشمس، للعلم) — exclude لله / للهم / للذي / للتي
    if word_str.startswith("لل") and n >= 4:
        if word_str not in {"لله", "للهم", "للذي", "للتي", "للذين", "للاتي", "اللواتي"}:
            return (1, 2)

    # Case 2: (وب|فب|وك|فك|و|ف|ب|ك)?(ا|آ|ٱ)ل + rest
    offset = 0
    if n >= 6 and word_str.startswith(("وب", "فب", "وك", "فك")):
        offset = 2
    elif n >= 4 and word_str[0] in {"و", "ف", "ب", "ك"}:
        offset = 1
    bare = word_str[offset:]
    if len(bare) < 4 or bare[0] not in {"ا", "آ", "ٱ"} or bare[1] != "ل":
        return None
    if bare.startswith("آل") and bare.startswith(_GENUINE_AAL_PREFIXES):
        return None
    if bare in lex.form8_alt or bare in _NON_STANDARD_AL_WORDS:
        return None
    return (offset + 1, offset + 2)


def _apply_arabic_orthographic_guards(
    units: List["_BaseCharUnit"],
    word_unit_indices: List[int],
    applied_marks: List[str],
    word_str: str,
    preserve_existing: bool,
) -> None:
    """Enforce airtight Arabic orthographic & morpho-phonological rules without mutating base letters.

    Covers:
    1. Sacred word اللَّه / وَاللَّه / بِاللَّه / فَاللَّه (shadda + fatha on 2nd lam).
    2. Sun & Moon definite article الـ rules (respecting Form VIII التـ verbs & الِا masdars).
    3. Definite article الـ never takes Tanwin (converting ً/ٌ/ٍ -> َ/ُ/ِ).
    4. No double Fathatan (أذناباً -> أَذْنَابًاً) on final Alef / Alef Maqsura.
    5. Bare Alef (ا) and Alef Maqsura (ى) never carry short vowels/sukun/shadda; آ stays clean.
    6. Mandatory Fatha before medial long-vowel ا, final ى, and Ta Marbuta ة (no shadda on ة).
    7. Attached pronoun ـه / ـهم / ـهما / ـهن kasra harmony after explicit kasra or يْ.
    8. Hamza-below-Alef (إ) always takes Kasra (ِ); no sukun/shadda on word-initial letter.
    9. Canonical Unicode order (Shadda before vowel) on every character.
    """
    if not word_unit_indices:
        return

    n_w = len(word_unit_indices)
    any_vocalized = any(bool(applied_marks[ui]) for ui in word_unit_indices)

    # 1. Sacred word الله (+ optional single proclitic و/ف/ب/ك/ت) -> 2nd lam always shadda + fatha
    sacred_bare = word_str[1:] if (n_w == 5 and word_str[0] in {"و", "ف", "ب", "ك", "ت"}) else word_str
    if sacred_bare == "الله" and any_vocalized:
        off = n_w - 4
        lam1_ui = word_unit_indices[off + 1]
        lam2_ui = word_unit_indices[off + 2]
        if not (preserve_existing and units[lam1_ui].existing_marks):
            applied_marks[lam1_ui] = ""
        if not (preserve_existing and units[lam2_ui].existing_marks):
            applied_marks[lam2_ui] = "\u0651\u064E"

    # 2. Sun & Moon الـ rules (only when word is vocalized)
    if any_vocalized:
        al_pos = _find_definite_al_positions(word_str)
        if al_pos is not None:
            lam_pos, next_pos = al_pos
            lam_ui = word_unit_indices[lam_pos]
            next_ui = word_unit_indices[next_pos]
            next_ch = units[next_ui].base_char
            if next_ch in _SUN_LETTERS:
                if not (preserve_existing and units[lam_ui].existing_marks):
                    applied_marks[lam_ui] = ""
                if not (preserve_existing and units[next_ui].existing_marks):
                    nm = applied_marks[next_ui]
                    if nm and "\u0651" not in nm:
                        applied_marks[next_ui] = "\u0651" + nm
            elif next_ch in _MOON_LETTERS:
                if not (preserve_existing and units[lam_ui].existing_marks):
                    applied_marks[lam_ui] = "\u0652"
                # First moon letter right after الـ never takes a spurious shadda
                if not (preserve_existing and units[next_ui].existing_marks):
                    nm = applied_marks[next_ui]
                    if nm and "\u0651" in nm:
                        applied_marks[next_ui] = nm.replace("\u0651", "")

    # 3. Definite article الـ NEVER takes Tanwin in Arabic grammar
    if _is_definite_al_word(word_str):
        for ui in word_unit_indices[-2:]:
            if preserve_existing and units[ui].existing_marks:
                continue
            m = applied_marks[ui]
            if m:
                for tanwin, vowel in _TANWIN_TO_VOWEL.items():
                    if tanwin in m:
                        applied_marks[ui] = m.replace(tanwin, vowel)
                        break

    # 4. Prevent double Fathatan / Tanwin conflict on final Alef (ا) or Alef Maqsura (ى)
    if n_w >= 2:
        last_ui = word_unit_indices[-1]
        prev_ui = word_unit_indices[-2]
        if units[last_ui].base_char in {"\u0627", "\u0649"}:
            last_m = applied_marks[last_ui]
            prev_m = applied_marks[prev_ui]
            if "\u064B" in last_m:
                if "\u064B" in prev_m:
                    applied_marks[prev_ui] = prev_m.replace("\u064B", "")
                elif prev_m == "\u064E" and not units[prev_ui].existing_marks:
                    applied_marks[prev_ui] = ""
            elif "\u064B" in prev_m and "\u064B" in last_m:
                applied_marks[last_ui] = last_m.replace("\u064B", "")

    # 5. Bare Alef (ا), Alef Maqsura (ى), and Alef Madda (آ) constraints
    last_ui = word_unit_indices[-1]
    for ui in word_unit_indices:
        if preserve_existing and units[ui].existing_marks:
            continue
        ch = units[ui].base_char
        if ch in {"\u0627", "\u0649"}:
            m = applied_marks[ui]
            if m and not (ui == last_ui and m == "\u064B"):
                applied_marks[ui] = ""
        elif ch == "\u0622":
            m = applied_marks[ui]
            if m and any(bad in m for bad in ("\u064F", "\u0650", "\u0652", "\u0651")):
                applied_marks[ui] = ""

    # 6. Mandatory Fatha before medial long-vowel Alef (ا), final Alef Maqsura (ى), and Ta Marbuta (ة)
    al_lam_pos = al_pos[0] if (any_vocalized and (al_pos := _find_definite_al_positions(word_str)) is not None) else -1
    if any_vocalized and n_w >= 2:
        for k in range(n_w - 1):
            ui = word_unit_indices[k]
            next_ui = word_unit_indices[k + 1]
            ch = units[ui].base_char
            nch = units[next_ui].base_char

            # 6a. Before bare Alef (ا)
            if nch == "\u0627":
                # Skip: hamzat wasl after proclitic و/ف/ب/ك, definite الـ Alef (وَبِالْمَعْرِفَةِ),
                # definite الـ lam before hamzat wasl (بِالِاتِّفَاقِ), plural verb final وا, or final اً
                is_proclitic_wasl = (k == 0 and ch in {"و", "ف", "ب", "ك"})
                is_definite_al_alef = (al_lam_pos > 0 and k + 1 == al_lam_pos - 1)
                is_al_wasl = (k == al_lam_pos)
                is_plural_waw = (ch == "و" and k + 1 == n_w - 1)
                is_final_tanwin_alef = (k + 1 == n_w - 1 and "\u064B" in applied_marks[next_ui])
                if not is_proclitic_wasl and not is_definite_al_alef and not is_al_wasl and not is_plural_waw and not is_final_tanwin_alef:
                    if not (preserve_existing and units[ui].existing_marks):
                        m = applied_marks[ui]
                        if "\u064B" not in m and (not m or any(v in m for v in ("\u064F", "\u0650", "\u0652"))):
                            has_sh = "\u0651" in m
                            applied_marks[ui] = ("\u0651" if has_sh else "") + "\u064E"

            # 6b. Before final Alef Maqsura (ى) — preserve kasra for Egyptian dotless-ى (e.g. وَفِى، الَّذِى)
            elif nch == "\u0649" and k + 1 == n_w - 1:
                if not (preserve_existing and units[ui].existing_marks):
                    m = applied_marks[ui]
                    if "\u064B" not in m and "\u064B" not in applied_marks[next_ui] and "\u0650" not in m:
                        if not m or any(v in m for v in ("\u064F", "\u0652")):
                            has_sh = "\u0651" in m
                            applied_marks[ui] = ("\u0651" if has_sh else "") + "\u064E"

            # 6c. Before Ta Marbuta (ة) — consonant before ة (except ا/آ) ALWAYS takes fatha
            elif nch == "\u0629" and ch not in {"\u0627", "\u0622"}:
                if not (preserve_existing and units[ui].existing_marks):
                    m = applied_marks[ui]
                    if not m or any(v in m for v in ("\u064F", "\u0650", "\u0652")):
                        has_sh = "\u0651" in m
                        applied_marks[ui] = ("\u0651" if has_sh else "") + "\u064E"

        # Ta Marbuta (ة) itself never takes Shadda
        if units[last_ui].base_char == "\u0629" and not (preserve_existing and units[last_ui].existing_marks):
            if "\u0651" in applied_marks[last_ui]:
                applied_marks[last_ui] = applied_marks[last_ui].replace("\u0651", "")

    # 7. Attached pronoun ـه / ـهم / ـهما / ـهن kasra harmony after explicit kasra (ِ) or يْ
    if any_vocalized and n_w >= 3 and not _is_definite_al_word(word_str) and sacred_bare != "الله":
        ha_idx: Optional[int] = None
        if word_str.endswith("ه"):
            ha_idx = n_w - 1
        elif word_str.endswith(("هم", "هن")) and n_w >= 4:
            ha_idx = n_w - 2
        elif word_str.endswith("هما") and n_w >= 5:
            ha_idx = n_w - 3

        if ha_idx is not None and ha_idx >= 1:
            ha_ui = word_unit_indices[ha_idx]
            prev_ui = word_unit_indices[ha_idx - 1]
            if not (preserve_existing and units[ha_ui].existing_marks):
                ha_m = applied_marks[ha_ui]
                prev_m = applied_marks[prev_ui]
                prev_ch = units[prev_ui].base_char
                if ha_m == "\u064F" and ("\u0650" in prev_m or (prev_ch == "ي" and "\u0652" in prev_m)):
                    applied_marks[ha_ui] = "\u0650"

    # 8. Hamza-below-Alef (إ) ALWAYS takes Kasra (ِ) inside a vocalized word
    if any_vocalized:
        for ui in word_unit_indices:
            if units[ui].base_char == "\u0625":
                if not applied_marks[ui] or (not (preserve_existing and units[ui].existing_marks)):
                    applied_marks[ui] = "\u0650"

    # 9. Word-initial Arabic consonant NEVER begins with Sukun (ْ) or Shadda (ّ)
    first_ui = word_unit_indices[0]
    if not (preserve_existing and units[first_ui].existing_marks):
        fm = applied_marks[first_ui]
        if "\u0651" in fm:
            fm = fm.replace("\u0651", "")
        if fm == "\u0652":
            fm = ""
        applied_marks[first_ui] = fm

    # 10. Negation particle لا takes fatha on Lam when vocalized
    if word_str == "لا" and n_w == 2:
        lam_ui = word_unit_indices[0]
        if not applied_marks[lam_ui]:
            applied_marks[lam_ui] = "\u064E"

    # 11. Canonicalize mark ordering on every character (Shadda before vowel)
    for ui in word_unit_indices:
        if applied_marks[ui]:
            applied_marks[ui] = _sanitize_single_char_marks(applied_marks[ui])


@dataclass
class DiacritizationConfig:
    """User-configurable options for Arabic Automatic Diacritization."""

    enabled: bool = True
    preserve_existing: bool = True  # Never strip existing harakat unless explicitly disabled
    skip_uncertain: bool = True  # Leave uncertain words undiacritized instead of guessing
    confidence_threshold: float = 0.76  # Min word confidence (0.50..0.95) when skip_uncertain=True
    include_case_ending: bool = True  # Include syntactic ending haraka (i'rab) on last letter
    max_chunk_chars: int = 420  # Safe limit well under CATT's 1024 positional window


@dataclass
class DiacritizationResult:
    """Detailed output and audit stats for a diacritized text."""

    original_text: str
    diacritized_text: str
    arabic_words_total: int = 0
    words_diacritized: int = 0
    words_preserved_existing: int = 0
    words_skipped_uncertain: int = 0
    uncertain_words_sample: List[Tuple[str, float]] = field(default_factory=list)
    average_confidence: float = 0.0
    chunks_processed: int = 0
    elapsed_sec: float = 0.0
    engine_name: str = "CATT-EO Transformer (ONNX)"
    error_message: Optional[str] = None

    @property
    def succeeded(self) -> bool:
        return self.error_message is None


def strip_arabic_diacritics(text: str) -> str:
    """Remove Arabic harakat/tashkeel marks while preserving all base letters, hamzas, and symbols."""
    return ALL_HARAKAT_RE.sub("", text)


def find_tashkeel_model_path(models_dir: Path = config.TASHKEEL_MODELS_DIR) -> Optional[Path]:
    """Locate the local CATT-EO ONNX model file (prefers models_dir, falls back to docs/models)."""
    candidates = [
        models_dir / "catt_eo.int8.onnx",
        models_dir / "catt_eo.onnx",
    ]
    if models_dir == config.TASHKEEL_MODELS_DIR:
        candidates.append(config.BASE_DIR / "docs" / "models" / "catt_eo.int8.onnx")
    for path in candidates:
        if path.is_file() and path.stat().st_size > 1_000_000:
            return path
    return None


def check_diacritizer_environment(models_dir: Path = config.TASHKEEL_MODELS_DIR) -> DiacritizerEnvironment:
    """Inspect whether onnxruntime and local CATT-EO ONNX model weights are ready offline."""
    try:
        import onnxruntime as ort
    except Exception as exc:
        return DiacritizerEnvironment(
            available=False,
            error_message=(
                f"مكتبة onnxruntime غير مثبتة: {exc} / onnxruntime is not installed: {exc}"
            ),
        )

    model_path = find_tashkeel_model_path(models_dir)
    if model_path is None:
        return DiacritizerEnvironment(
            available=False,
            onnxruntime_version=getattr(ort, "__version__", "unknown"),
            error_message=(
                f"ملف نموذج التشكيل غير موجود في {models_dir}. "
                "يرجى تنزيل catt_eo.int8.onnx (ترخيص Apache 2.0) لمرة واحدة. / "
                f"Diacritizer ONNX model not found in {models_dir}."
            ),
        )

    size_mb = round(model_path.stat().st_size / (1024 * 1024), 1)
    return DiacritizerEnvironment(
        available=True,
        model_path=str(model_path),
        model_size_mb=size_mb,
        onnxruntime_version=getattr(ort, "__version__", "unknown"),
    )


@dataclass
class _BaseCharUnit:
    """One immutable base character from the input paired with any existing trailing diacritics."""

    base_char: str
    existing_marks: str
    bw_char: Optional[str]  # Buckwalter char if supported Arabic letter, else None


def _parse_base_units(text: str) -> List[_BaseCharUnit]:
    """Parse text into immutable base characters + attached existing diacritics.

    Guarantees that concatenating `u.base_char + u.existing_marks` reconstructs `text`
    character-for-character (even if orphan leading diacritics exist).
    """
    units: List[_BaseCharUnit] = []
    for ch in text:
        if ch in HARAKAT_SET and units and units[-1].bw_char is not None:
            units[-1].existing_marks += ch
        else:
            units.append(
                _BaseCharUnit(
                    base_char=ch,
                    existing_marks="",
                    bw_char=UNI_TO_BUCKWALTER.get(ch),
                )
            )
    return units


def _extract_arabic_chunks(
    units: List[_BaseCharUnit],
    max_chunk_chars: int = 420,
) -> List[Tuple[List[int], List[Optional[int]]]]:
    """Build pure-Arabic Buckwalter ID chunks with an exact mapping back to original unit indices.

    Splits cleanly on newlines, sentence-ending punctuation, and word spaces so long books
    never exceed the model's positional window and never lose reading order.

    Returns a list of `(token_ids, unit_index_map)` pairs:
    - `token_ids[i]` is the CATT input ID (`_LETTERS_MAP[bw]`)
    - `unit_index_map[i]` is the index in `units` if `token_ids[i]` is an Arabic letter, else `None` (space).
    """
    chunks: List[Tuple[List[int], List[Optional[int]]]] = []
    cur_ids: List[int] = []
    cur_map: List[Optional[int]] = []
    pending_space = False

    def _flush() -> None:
        nonlocal cur_ids, cur_map, pending_space
        # Trim trailing space token if any
        while cur_ids and cur_ids[-1] == _SPACE_IDX:
            cur_ids.pop()
            cur_map.pop()
        if cur_ids:
            chunks.append((cur_ids, cur_map))
        cur_ids = []
        cur_map = []
        pending_space = False

    n = len(units)
    idx = 0
    while idx < n:
        u = units[idx]

        # Sentence or real paragraph boundary (double newline \n\n) flushes chunk;
        # single line-wrap \n stays inside the same sentence so i'rab works across wrapped book lines!
        if u.base_char == "\n":
            is_para_break = (idx + 1 < n and units[idx + 1].base_char == "\n")
            if is_para_break:
                _flush()
            elif cur_ids:
                pending_space = True
            idx += 1
            continue

        if u.base_char in _BOUNDARY_CHARS:
            if len(cur_ids) >= 24:
                _flush()
            else:
                pending_space = True
            idx += 1
            continue

        # Clause-level comma split ONLY when chunk is already long (>= 240 chars) to curb O(L^2) cost without losing i'rab
        if u.base_char in {"،", ":"} and len(cur_ids) >= 240:
            _flush()
            idx += 1
            continue

        # Arabic letter run (one Arabic word — may include internal tatweel \u0640 skipped for model only)
        if u.bw_char is not None:
            word_ids: List[int] = []
            word_map: List[Optional[int]] = []
            word_chars: List[str] = []
            while idx < n:
                wu = units[idx]
                if wu.bw_char is not None:
                    word_ids.append(_LETTERS_MAP[wu.bw_char])
                    word_map.append(idx)
                    word_chars.append(wu.base_char)
                    idx += 1
                elif wu.base_char == "\u0640":
                    # Preserve tatweel untouched in original units without breaking the Arabic word for model
                    idx += 1
                else:
                    break

            # Normalize Egyptian dotless-ى / omitted-hamza / OCR-آلـ ONLY for model input (original chars untouched)
            raw_word = "".join(word_chars)
            norm_word = normalize_word_for_model_input(raw_word)
            if norm_word != raw_word and len(norm_word) == len(raw_word):
                for k_ch, n_ch in enumerate(norm_word):
                    bw = UNI_TO_BUCKWALTER.get(n_ch)
                    if bw is not None and bw in _LETTERS_MAP:
                        word_ids[k_ch] = _LETTERS_MAP[bw]

            # Flush before appending this word if adding it exceeds max_chunk_chars
            need_sp = 1 if (cur_ids and pending_space) else 0
            if cur_ids and (len(cur_ids) + need_sp + len(word_ids) > max_chunk_chars):
                _flush()

            # Handle pathological single Arabic token longer than max_chunk_chars safely
            if len(word_ids) > max_chunk_chars:
                for start in range(0, len(word_ids), max_chunk_chars):
                    chunks.append(
                        (
                            word_ids[start : start + max_chunk_chars],
                            word_map[start : start + max_chunk_chars],
                        )
                    )
                pending_space = True
                continue

            if cur_ids and pending_space:
                cur_ids.append(_SPACE_IDX)
                cur_map.append(None)
            cur_ids.extend(word_ids)
            cur_map.extend(word_map)
            pending_space = False
            continue

        # Any non-Arabic character (space, English letter, digit, punctuation) acts as a word separator
        if cur_ids:
            pending_space = True
        idx += 1

    _flush()
    return chunks


class ArabicDiacritizer:
    """Thread-safe offline Arabic diacritizer backed by CATT-EO ONNX + broad Arabic lexicon."""

    _session_lock = threading.Lock()
    _cached_sessions: Dict[str, object] = {}
    _chunk_cache_lock = threading.Lock()
    _chunk_cache: Dict[Tuple[int, ...], Tuple[np.ndarray, np.ndarray]] = {}
    _CHUNK_CACHE_MAX = 2048

    def __init__(self, models_dir: Path = config.TASHKEEL_MODELS_DIR) -> None:
        self.models_dir = Path(models_dir)
        self.env = check_diacritizer_environment(self.models_dir)
        self._session = None

    def _get_session(self):
        if self._session is not None:
            return self._session
        if not self.env.available or not self.env.model_path:
            raise RuntimeError(self.env.error_message or "Arabic diacritizer model is unavailable.")

        model_key = self.env.model_path
        with self._session_lock:
            cached = self._cached_sessions.get(model_key)
            if cached is not None:
                self._session = cached
                return cached

            import os as _os
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            cpu_n = _os.cpu_count() or 2
            opts.intra_op_num_threads = max(1, min(4, cpu_n))
            opts.inter_op_num_threads = 1
            sess = ort.InferenceSession(
                model_key,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._cached_sessions[model_key] = sess
            self._session = sess
            return sess

    def _infer_chunk(self, token_ids: List[int]) -> Tuple[np.ndarray, np.ndarray]:
        """Run CATT-EO ONNX forward pass on one chunk with LRU memoization."""
        cache_key = tuple(token_ids)
        with self._chunk_cache_lock:
            hit = self._chunk_cache.get(cache_key)
            if hit is not None:
                return hit

        sess = self._get_session()
        src = np.array([token_ids], dtype=np.int64)
        seq_len = src.shape[1]
        # Chunks never contain <PAD>, so the attention mask is an all-True tensor
        src_mask = np.ones((1, 1, seq_len, seq_len), dtype=bool)

        logits = sess.run(None, {"src": src, "src_mask": src_mask})[0][0]  # shape: [seq_len, 18]
        # Mask out special structural tags (0:<PAD>, 1:<BOS>, 2:<EOS>) so only valid diacritic tags win
        logits[:, :3] = -1e9
        shifted = logits - np.max(logits, axis=-1, keepdims=True)
        exps = np.exp(shifted)
        probs = exps / np.sum(exps, axis=-1, keepdims=True)

        pred_ids = np.argmax(probs, axis=-1)
        pred_confs = np.max(probs, axis=-1)
        result = (pred_ids, pred_confs)

        with self._chunk_cache_lock:
            if len(self._chunk_cache) >= self._CHUNK_CACHE_MAX:
                # Evict oldest quarter cleanly
                for k in list(self._chunk_cache.keys())[: self._CHUNK_CACHE_MAX // 4]:
                    self._chunk_cache.pop(k, None)
            self._chunk_cache[cache_key] = result

        return result

    def diacritize(
        self,
        text: str,
        cfg: Optional[DiacritizationConfig] = None,
    ) -> DiacritizationResult:
        """Diacritize Arabic text locally while strictly preserving base letters, English, numbers, and order."""
        cfg = cfg or DiacritizationConfig()
        t0 = time.perf_counter()

        if not text or not cfg.enabled:
            return DiacritizationResult(
                original_text=text,
                diacritized_text=text,
                elapsed_sec=round(time.perf_counter() - t0, 4),
            )

        units = _parse_base_units(text)
        chunks = _extract_arabic_chunks(units, max_chunk_chars=min(cfg.max_chunk_chars, 960))
        if not chunks:
            # Pure English / numbers / punctuation -> return completely untouched!
            return DiacritizationResult(
                original_text=text,
                diacritized_text=text,
                elapsed_sec=round(time.perf_counter() - t0, 4),
            )

        if not self.env.available:
            return DiacritizationResult(
                original_text=text,
                diacritized_text=text,
                error_message=self.env.error_message,
                elapsed_sec=round(time.perf_counter() - t0, 4),
            )

        try:
            # Map unit_index -> (predicted_unicode_mark, confidence)
            predictions: Dict[int, Tuple[str, float]] = {}
            all_letter_confs: List[float] = []

            for token_ids, unit_map in chunks:
                pred_ids, pred_confs = self._infer_chunk(token_ids)
                for pos, unit_idx in enumerate(unit_map):
                    if unit_idx is None:
                        continue
                    tag_id = int(pred_ids[pos])
                    conf = float(pred_confs[pos])
                    mark = _CATT_TAG_TO_UNICODE[tag_id] if 0 <= tag_id < len(_CATT_TAG_TO_UNICODE) else ""
                    predictions[unit_idx] = (mark, conf)
                    all_letter_confs.append(conf)

            # Group Arabic words in order to apply lexicon support, uncertainty guards, and existing-mark preservation
            arabic_words_total = 0
            words_diacritized = 0
            words_preserved_existing = 0
            words_skipped_uncertain = 0
            uncertain_samples: List[Tuple[str, float]] = []

            applied_marks: List[str] = [_sanitize_single_char_marks(u.existing_marks) for u in units]

            idx = 0
            n = len(units)
            while idx < n:
                if units[idx].bw_char is None:
                    idx += 1
                    continue

                # Collect indices of this Arabic word
                word_unit_indices: List[int] = []
                while idx < n:
                    if units[idx].bw_char is not None:
                        word_unit_indices.append(idx)
                        idx += 1
                    elif units[idx].base_char == "\u0640":
                        idx += 1
                    else:
                        break

                if not word_unit_indices:
                    continue

                arabic_words_total += 1
                word_str = "".join(units[i].base_char for i in word_unit_indices)
                has_existing_marks = any(bool(units[i].existing_marks) for i in word_unit_indices)

                # Compute word confidence across letters that received a prediction
                word_confs = [predictions[i][1] for i in word_unit_indices if i in predictions]
                if not word_confs:
                    continue

                # Minimum + mean blend detects ambiguous letters cleanly
                mean_conf = sum(word_confs) / len(word_confs)
                min_conf = min(word_confs)
                word_conf = 0.65 * mean_conf + 0.35 * min_conf
                last_i = word_unit_indices[-1]

                # Lexicon lookups (invariant closed-class words + vetted unambiguous stems)
                inv_marks = lookup_invariant_marks(word_str)
                lex_marks = None if inv_marks is not None else lookup_lexicon_stem_marks(word_str)

                # Check if user wants to preserve existing harakat on already-vocalized letters
                if cfg.preserve_existing and has_existing_marks:
                    all_marked = all(bool(units[i].existing_marks) for i in word_unit_indices)
                    if all_marked:
                        words_preserved_existing += 1
                        continue
                    if cfg.skip_uncertain and word_conf < cfg.confidence_threshold and inv_marks is None and lex_marks is None:
                        words_preserved_existing += 1
                        continue
                    changed_any = False
                    for pos_k, ui in enumerate(word_unit_indices):
                        if units[ui].existing_marks:
                            continue
                        if not cfg.include_case_ending and ui == last_i:
                            continue
                        mark, lconf = predictions.get(ui, ("", 1.0))
                        if inv_marks is not None and inv_marks[pos_k]:
                            mark = inv_marks[pos_k]
                        elif cfg.skip_uncertain and lconf < cfg.confidence_threshold:
                            if lex_marks is not None and pos_k < len(word_unit_indices) - 1 and lex_marks[pos_k]:
                                mark = lex_marks[pos_k]
                            else:
                                continue
                        if mark:
                            applied_marks[ui] = mark
                            changed_any = True
                    _apply_arabic_orthographic_guards(
                        units, word_unit_indices, applied_marks, word_str, cfg.preserve_existing
                    )
                    if changed_any:
                        words_diacritized += 1
                    else:
                        words_preserved_existing += 1
                    continue

                # 1. Invariant closed-class / sacred Arabic word: apply exact lexicon vocalization reliably
                if inv_marks is not None:
                    added_inv = False
                    for pos_k, ui in enumerate(word_unit_indices):
                        if not cfg.include_case_ending and ui == last_i and word_str not in {"لله", "بالله", "في", "إلى", "على", "عن", "لا", "لم", "لن", "قد"}:
                            applied_marks[ui] = ""
                            continue
                        m_val = inv_marks[pos_k]
                        applied_marks[ui] = m_val
                        if m_val:
                            added_inv = True
                    _apply_arabic_orthographic_guards(
                        units, word_unit_indices, applied_marks, word_str, cfg.preserve_existing
                    )
                    if added_inv:
                        words_diacritized += 1
                    continue

                # 2. Uncertain word below confidence threshold: rescue via vetted Arabic stem lexicon if known!
                if cfg.skip_uncertain and word_conf < cfg.confidence_threshold:
                    if lex_marks is not None and word_conf >= 0.45:
                        rescued = False
                        for pos_k, ui in enumerate(word_unit_indices):
                            if ui == last_i:
                                if cfg.include_case_ending:
                                    pred_last, last_conf = predictions.get(ui, ("", 0.0))
                                    if last_conf >= 0.65 and pred_last:
                                        applied_marks[ui] = pred_last
                                        rescued = True
                                    elif lex_marks[pos_k]:
                                        applied_marks[ui] = lex_marks[pos_k]
                                        rescued = True
                            else:
                                m_val = lex_marks[pos_k]
                                if m_val:
                                    applied_marks[ui] = m_val
                                    rescued = True
                        _apply_arabic_orthographic_guards(
                            units, word_unit_indices, applied_marks, word_str, cfg.preserve_existing
                        )
                        if rescued:
                            words_diacritized += 1
                            continue

                    words_skipped_uncertain += 1
                    if len(uncertain_samples) < 30:
                        uncertain_samples.append((word_str, round(word_conf * 100.0, 1)))
                    continue

                # 3. Confident neural prediction + lexicon fill for any dropped internal letter
                word_added = False
                for pos_k, ui in enumerate(word_unit_indices):
                    if not cfg.include_case_ending and ui == last_i:
                        applied_marks[ui] = ""
                        continue
                    mark, lconf = predictions.get(ui, ("", 1.0))
                    if cfg.skip_uncertain and mark and lconf < max(0.50, cfg.confidence_threshold - 0.15):
                        # Fill dropped internal letter cleanly from vetted Arabic lexicon if available
                        if lex_marks is not None and ui != last_i and lex_marks[pos_k]:
                            applied_marks[ui] = lex_marks[pos_k]
                            word_added = True
                        else:
                            applied_marks[ui] = ""
                        continue
                    if not mark and lex_marks is not None and ui != last_i and lex_marks[pos_k]:
                        # Recover missing internal vowel on a non-long-vowel consonant if CATT predicted <NT>
                        if units[ui].base_char not in {"\u0627", "\u0649", "\u0648", "\u064A", "\u0622"}:
                            mark = lex_marks[pos_k]
                    applied_marks[ui] = mark
                    if mark:
                        word_added = True

                _apply_arabic_orthographic_guards(
                    units, word_unit_indices, applied_marks, word_str, cfg.preserve_existing
                )
                if word_added:
                    words_diacritized += 1

            # Reconstruct final output string strictly from original base chars + chosen marks
            out_parts: List[str] = []
            for u, marks in zip(units, applied_marks):
                out_parts.append(u.base_char)
                if marks:
                    out_parts.append(marks)
            diacritized_text = "".join(out_parts)

            # HARD INVARIANT CHECK: zero base-letter mutation allowed!
            if strip_arabic_diacritics(diacritized_text) != strip_arabic_diacritics(text):
                return DiacritizationResult(
                    original_text=text,
                    diacritized_text=text,
                    error_message=(
                        "فشل التحقق الداخلي من تطابق الحروف الأصلية؛ تم الإبقاء على النص الأصلي دون تغيير."
                    ),
                    elapsed_sec=round(time.perf_counter() - t0, 4),
                )

            avg_conf = round((sum(all_letter_confs) / len(all_letter_confs)) * 100.0, 1) if all_letter_confs else 100.0
            return DiacritizationResult(
                original_text=text,
                diacritized_text=diacritized_text,
                arabic_words_total=arabic_words_total,
                words_diacritized=words_diacritized,
                words_preserved_existing=words_preserved_existing,
                words_skipped_uncertain=words_skipped_uncertain,
                uncertain_words_sample=uncertain_samples,
                average_confidence=avg_conf,
                chunks_processed=len(chunks),
                elapsed_sec=round(time.perf_counter() - t0, 4),
                engine_name=self.env.engine_name,
            )
        except Exception as exc:
            # Fault isolation: never lose or corrupt original extracted text
            return DiacritizationResult(
                original_text=text,
                diacritized_text=text,
                error_message=f"تعذر إتمام التشكيل الآلي (تم الحفاظ على النص الأصلي): {exc}",
                elapsed_sec=round(time.perf_counter() - t0, 4),
            )


def build_diacritization_comparison_html(original: str, diacritized: str) -> str:
    """Render an RTL side-by-side HTML comparison highlighting words where diacritics were added."""
    orig_tokens = re.split(r"(\s+)", original)
    diac_tokens = re.split(r"(\s+)", diacritized)

    if len(orig_tokens) != len(diac_tokens):
        # Fallback when user manually edited whitespace/words
        orig_html = html.escape(original).replace("\n", "<br>")
        diac_html = html.escape(diacritized).replace("\n", "<br>")
    else:
        orig_parts: List[str] = []
        diac_parts: List[str] = []
        for ot, dt in zip(orig_tokens, diac_tokens):
            if ot.isspace() or not ot:
                esc = html.escape(ot).replace("\n", "<br>")
                orig_parts.append(esc)
                diac_parts.append(esc)
            elif ot != dt:
                orig_parts.append(html.escape(ot))
                diac_parts.append(f'<span class="btt-tashkeel-added">{html.escape(dt)}</span>')
            else:
                esc = html.escape(ot)
                orig_parts.append(esc)
                diac_parts.append(esc)
        orig_html = "".join(orig_parts)
        diac_html = "".join(diac_parts)

    return (
        '<div class="btt-diff-grid">'
        '<div class="btt-diff-pane">'
        '<div class="btt-diff-header">النص الأصلي (دون تغيير)</div>'
        f'<div class="btt-diff-body" dir="rtl">{orig_html}</div>'
        "</div>"
        '<div class="btt-diff-pane btt-diff-pane-accent">'
        '<div class="btt-diff-header">النص المُشَكَّل (الحركات المضافة مميّزة)</div>'
        f'<div class="btt-diff-body" dir="rtl">{diac_html}</div>'
        "</div>"
        "</div>"
    )
