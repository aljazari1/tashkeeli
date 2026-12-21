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


# Genuine word prefixes starting with آل (NOT OCR-misread definite article الـ)
_GENUINE_AAL_PREFIXES = ("آلة", "آلات", "آلي", "آلام", "آلاف", "آله", "آلت", "آلو")
_TANWIN_TO_VOWEL = {
    "\u064B": "\u064E",  # ً -> َ
    "\u064C": "\u064F",  # ٌ -> ُ
    "\u064D": "\u0650",  # ٍ -> ِ
}
_DEFINITE_PREFIX_RE = re.compile(r"^[وفبك]?[اآٱ]ل[\u0621-\u064A]{2,}$")


def _sanitize_single_char_marks(marks: str) -> str:
    """Keep at most one Shadda + one vowel/tanwin on a single Arabic letter (removes OCR stacked noise like تٌُ)."""
    if len(marks) <= 1:
        return marks
    has_shadda = "\u0651" in marks
    vowels = [c for c in marks if c != "\u0651"]
    chosen_vowel = vowels[0] if vowels else ""
    return ("\u0651" if has_shadda else "") + chosen_vowel


def _is_ocr_misread_definite_aal(word: str) -> bool:
    """Return True when a word starting with (و|ف|ب|ك)?آل is an OCR-misread definite article الـ."""
    bare = word[1:] if len(word) >= 4 and word[0] in {"و", "ف", "ب", "ك"} else word
    if not bare.startswith("آل") or len(bare) < 4:
        return False
    return not bare.startswith(_GENUINE_AAL_PREFIXES)


def _is_definite_al_word(word: str) -> bool:
    """Detect nouns carrying the definite article الـ (which grammatically cannot take Tanwin)."""
    if not _DEFINITE_PREFIX_RE.match(word):
        return False
    bare = word[1:] if len(word) >= 4 and word[0] in {"و", "ف", "ب", "ك"} else word
    if bare.startswith("آل") and bare.startswith(_GENUINE_AAL_PREFIXES):
        return False
    return True


def _apply_arabic_orthographic_guards(
    units: List["_BaseCharUnit"],
    word_unit_indices: List[int],
    applied_marks: List[str],
    word_str: str,
    preserve_existing: bool,
) -> None:
    """Enforce airtight Arabic orthographic & morphosyntactic post-rules without mutating base letters.

    Fixes real neural/OCR edge cases:
    1. Prevents double Fathatan (e.g., أذناباً -> أَذْنَابًاً) on words ending with Alef.
    2. Prevents impossible Tanwin on definite الـ nouns (converting ً/ٌ/ٍ -> َ/ُ/ِ).
    3. Ensures Hamza-below-Alef (إ) carries Kasra (ِ) inside vocalized words (إِنَّ، إِلَى).
    4. Prevents invalid short vowels/sukun/shadda on bare long-vowel Alef (ا) or Alef Maqsura (ى).
    """
    if not word_unit_indices:
        return

    # 1. Definite article الـ NEVER takes Tanwin in Arabic grammar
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

    # 2. Prevent double Fathatan / Tanwin conflict on final Alef (ا) or Alef Maqsura (ى)
    if len(word_unit_indices) >= 2:
        last_ui = word_unit_indices[-1]
        prev_ui = word_unit_indices[-2]
        if units[last_ui].base_char in {"\u0627", "\u0649"}:
            last_m = applied_marks[last_ui]
            prev_m = applied_marks[prev_ui]
            # If final Alef already carries existing Fathatan (أذناباً), don't duplicate ً/َ on preceding consonant
            if "\u064B" in last_m:
                if "\u064B" in prev_m:
                    applied_marks[prev_ui] = prev_m.replace("\u064B", "")
                elif prev_m == "\u064E" and not units[prev_ui].existing_marks:
                    applied_marks[prev_ui] = ""
            elif "\u064B" in prev_m and "\u064B" in last_m:
                applied_marks[last_ui] = last_m.replace("\u064B", "")

    # 3. Bare Alef (ا) and Alef Maqsura (ى) must not carry fatha/damma/kasra/sukun/shadda
    last_ui = word_unit_indices[-1]
    for ui in word_unit_indices:
        if preserve_existing and units[ui].existing_marks:
            continue
        ch = units[ui].base_char
        if ch in {"\u0627", "\u0649"}:
            m = applied_marks[ui]
            if m and not (ui == last_ui and m == "\u064B"):
                applied_marks[ui] = ""

    # 4. Hamza-below-Alef (إ) ALWAYS takes Kasra (ِ) inside a vocalized word
    any_vocalized = any(bool(applied_marks[ui]) for ui in word_unit_indices)
    if any_vocalized:
        for ui in word_unit_indices:
            if units[ui].base_char == "\u0625":
                if not applied_marks[ui] or (not (preserve_existing and units[ui].existing_marks)):
                    applied_marks[ui] = "\u0650"

    # 5. Negation particle لا takes fatha on Lam when vocalized
    if word_str == "لا" and len(word_unit_indices) == 2:
        lam_ui = word_unit_indices[0]
        if not applied_marks[lam_ui]:
            applied_marks[lam_ui] = "\u064E"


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

            # Normalize OCR-misread definite article آلـ -> الـ ONLY for model input (original char stays untouched)
            raw_word = "".join(word_chars)
            if _is_ocr_misread_definite_aal(raw_word):
                aal_pos = 1 if raw_word[0] in {"و", "ف", "ب", "ك"} else 0
                word_ids[aal_pos] = _LETTERS_MAP["A"]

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
    """Thread-safe offline Arabic diacritizer backed by CATT-EO ONNX."""

    _session_lock = threading.Lock()
    _cached_sessions: Dict[str, object] = {}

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

            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(
                model_key,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._cached_sessions[model_key] = sess
            self._session = sess
            return sess

    def _infer_chunk(self, token_ids: List[int]) -> Tuple[np.ndarray, np.ndarray]:
        """Run CATT-EO ONNX forward pass on one chunk; return (pred_tag_ids, max_probs)."""
        sess = self._get_session()
        src = np.array([token_ids], dtype=np.int64)
        seq_len = src.shape[1]
        k_mask = (src != _PAD_IDX).reshape(1, 1, 1, seq_len).repeat(seq_len, axis=2)
        q_mask = (src != _PAD_IDX).reshape(1, 1, seq_len, 1).repeat(seq_len, axis=3)
        src_mask = (k_mask & q_mask).astype(bool)

        logits = sess.run(None, {"src": src, "src_mask": src_mask})[0][0]  # shape: [seq_len, 18]
        # Mask out special structural tags (0:<PAD>, 1:<BOS>, 2:<EOS>) so only valid diacritic tags win
        logits[:, :3] = -1e9
        shifted = logits - np.max(logits, axis=-1, keepdims=True)
        exps = np.exp(shifted)
        probs = exps / np.sum(exps, axis=-1, keepdims=True)

        pred_ids = np.argmax(probs, axis=-1)
        pred_confs = np.max(probs, axis=-1)
        return pred_ids, pred_confs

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

            # Group Arabic words in order to apply word-level uncertainty guard & existing-mark preservation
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

                # Check if user wants to preserve existing harakat on already-vocalized letters
                if cfg.preserve_existing and has_existing_marks:
                    # Keep existing marks untouched; optionally fill completely unmarked letters ONLY if confident
                    all_marked = all(bool(units[i].existing_marks) for i in word_unit_indices)
                    if all_marked:
                        words_preserved_existing += 1
                        continue
                    # Preserve every existing mark on this word, and skip uncertain gaps
                    if cfg.skip_uncertain and word_conf < cfg.confidence_threshold:
                        words_preserved_existing += 1
                        continue
                    changed_any = False
                    last_i = word_unit_indices[-1]
                    for ui in word_unit_indices:
                        if units[ui].existing_marks:
                            continue
                        if not cfg.include_case_ending and ui == last_i:
                            continue
                        mark, lconf = predictions.get(ui, ("", 1.0))
                        if cfg.skip_uncertain and lconf < cfg.confidence_threshold:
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

                # Skip uncertain words instead of inserting random/unreliable diacritics
                if cfg.skip_uncertain and word_conf < cfg.confidence_threshold:
                    words_skipped_uncertain += 1
                    if len(uncertain_samples) < 30:
                        uncertain_samples.append((word_str, round(word_conf * 100.0, 1)))
                    # Keep original marks (empty if undiacritized) untouched
                    continue

                # Apply predicted diacritics (optionally omitting final case-ending haraka)
                last_i = word_unit_indices[-1]
                word_added = False
                for ui in word_unit_indices:
                    if not cfg.include_case_ending and ui == last_i:
                        applied_marks[ui] = ""
                        continue
                    mark, lconf = predictions.get(ui, ("", 1.0))
                    if cfg.skip_uncertain and mark and lconf < max(0.50, cfg.confidence_threshold - 0.15):
                        applied_marks[ui] = ""
                        continue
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
                        "فشل التحقق الداخلي من تطابق الحروف الأصلية؛ تم الإبقاء على النص الأصلي دون تغيير. / "
                        "Invariant check failed: base characters must never change; kept original text."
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
        '<div class="btt-diff-header">النص المشكول (الحركات المضافة مميّزة)</div>'
        f'<div class="btt-diff-body" dir="rtl">{diac_html}</div>'
        "</div>"
        "</div>"
    )
