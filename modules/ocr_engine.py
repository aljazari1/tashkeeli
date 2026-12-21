"""Stage 4: Tesseract OCR engine with Arabic/English validation and layout reconstruction."""

from __future__ import annotations

import os
import re
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytesseract
from PIL import Image
from pytesseract import Output

import config
from modules.arabic_handler import (
    classify_block_type,
    clean_extracted_text,
    count_script_characters,
    detect_text_language,
    is_rtl_text,
)
from modules.image_processor import preprocess_page_image
from modules.models import (
    BlockType,
    PageResult,
    PageStatus,
    ProcessingMethod,
    TextBlock,
)
from modules.pdf_extractor import _sort_blocks_reading_order


@dataclass
class TesseractEnvironment:
    """Diagnostic summary of local Tesseract installation and language packs."""

    installed: bool
    tesseract_cmd: Optional[str] = None
    version: Optional[str] = None
    tessdata_dir: Optional[str] = None
    available_languages: List[str] = field(default_factory=list)
    has_arabic: bool = False
    has_english: bool = False
    has_osd: bool = False
    error_message: Optional[str] = None


def check_tesseract_environment() -> TesseractEnvironment:
    """Discover and verify Tesseract binary, version, and available language models."""
    env_info = config.configure_tesseract_environment()
    cmd = env_info["tesseract_cmd"]
    tessdata_dir = env_info["tessdata_dir"]

    if not cmd:
        return TesseractEnvironment(
            installed=False,
            error_message=(
                "لم يتم العثور على محرك Tesseract OCR على الجهاز. "
                "يرجى تثبيته وإضافته إلى PATH حسب التعليمات في README.md. / "
                "Tesseract OCR executable not found. Please install Tesseract and add it to PATH."
            ),
        )

    pytesseract.pytesseract.tesseract_cmd = cmd

    try:
        version_str = str(pytesseract.get_tesseract_version())
    except Exception as exc:
        return TesseractEnvironment(
            installed=False,
            tesseract_cmd=cmd,
            tessdata_dir=tessdata_dir,
            error_message=f"تعذر تشغيل Tesseract: {exc} / Failed to invoke Tesseract: {exc}",
        )

    langs: List[str] = []
    tess_cfg = f'--tessdata-dir "{tessdata_dir}"' if tessdata_dir else ""
    try:
        langs = sorted(set(pytesseract.get_languages(config=tess_cfg)))
    except Exception:
        # Fallback: inspect tessdata folder directly
        if tessdata_dir and Path(tessdata_dir).is_dir():
            langs = sorted({p.stem for p in Path(tessdata_dir).glob("*.traineddata")})

    return TesseractEnvironment(
        installed=True,
        tesseract_cmd=cmd,
        version=version_str,
        tessdata_dir=tessdata_dir,
        available_languages=langs,
        has_arabic="ara" in langs,
        has_english="eng" in langs,
        has_osd="osd" in langs,
    )


class OCREngine:
    """Offline Tesseract OCR engine with language validation and structure reconstruction."""

    def __init__(self, timeout_per_page: int = 90) -> None:
        self.timeout_per_page = timeout_per_page
        self.env = check_tesseract_environment()

    def refresh_environment(self) -> TesseractEnvironment:
        self.env = check_tesseract_environment()
        return self.env

    def validate_language(self, lang_code: str) -> Tuple[bool, Optional[str]]:
        """Check whether all requested Tesseract language packs are installed."""
        if not self.env.installed:
            return False, self.env.error_message

        if lang_code == "auto":
            if self.env.has_arabic or self.env.has_english:
                return True, None
            return (
                False,
                "لا توجد ملفات اللغة العربية (ara) أو الإنجليزية (eng) في Tesseract. / "
                "Neither Arabic (ara) nor English (eng) Tesseract language packs are installed.",
            )

        requested = [part.strip() for part in lang_code.split("+") if part.strip()]
        missing = [part for part in requested if part not in self.env.available_languages]
        if missing:
            missing_files = ", ".join(f"{m}.traineddata" for m in missing)
            tess_path = self.env.tessdata_dir or "tessdata"
            return (
                False,
                f"ملفات اللغة المطلوبة غير متوفرة في Tesseract: ({missing_files}). "
                f"يرجى وضعها في المجلد: {tess_path} / "
                f"Missing Tesseract language pack(s): {missing_files}. Place them in: {tess_path}",
            )
        return True, None

    def _build_tesseract_config(self, oem: int = 3, psm: int = 3) -> str:
        parts = [
            f"--oem {oem}",
            f"--psm {psm}",
            "-c preserve_interword_spaces=1",
        ]
        if self.env.tessdata_dir:
            parts.append(f'--tessdata-dir "{self.env.tessdata_dir}"')
        return " ".join(parts)

    def detect_image_language(self, pil_image: Image.Image) -> str:
        """Auto-detect best Tesseract language ('ara', 'eng', or 'ara+eng') for a scanned image."""
        if not self.env.installed:
            return "ara+eng"

        # If only one language pack is installed, return it cleanly
        if self.env.has_arabic and not self.env.has_english:
            return "ara"
        if self.env.has_english and not self.env.has_arabic:
            return "eng"

        # Fast probe with ara+eng (and optionally OSD) on a moderately scaled copy
        w, h = pil_image.size
        scale = min(1.0, 1400.0 / max(w, h, 1))
        probe_img = (
            pil_image.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BILINEAR)
            if scale < 1.0
            else pil_image
        )

        # Try OSD script detection first if available
        osd_script = None
        if self.env.has_osd:
            try:
                osd_cfg = f'--psm 0 --tessdata-dir "{self.env.tessdata_dir}"' if self.env.tessdata_dir else "--psm 0"
                osd_out = pytesseract.image_to_osd(probe_img, config=osd_cfg, timeout=15)
                m = re.search(r"Script:\s*(\w+)", osd_out)
                if m:
                    osd_script = m.group(1).lower()
            except Exception:
                osd_script = None

        # Run quick bilingual OCR probe to detect mixed Arabic + English pages accurately
        try:
            cfg = self._build_tesseract_config(oem=3, psm=3)
            sample_text = pytesseract.image_to_string(
                probe_img,
                lang="ara+eng",
                config=cfg,
                timeout=25,
            )
            ar, en, _ = count_script_characters(sample_text)
            total = ar + en
            if total >= 10:
                ar_ratio = ar / total
                en_ratio = en / total
                if ar >= 6 and en >= 6 and ar_ratio >= 0.15 and en_ratio >= 0.15:
                    return "ara+eng"
                if ar_ratio >= 0.55:
                    return "ara"
                if en_ratio >= 0.55:
                    return "eng"
        except Exception:
            pass

        if osd_script == "arabic":
            return "ara"
        if osd_script == "latin":
            return "eng"
        return "ara+eng"

    def _reconstruct_blocks_from_tsv(
        self,
        data: Dict[str, List],
        img_width: int,
        img_height: int,
    ) -> Tuple[List[TextBlock], float]:
        """Rebuild structured paragraphs, headings, lists, and confidence from Tesseract TSV dict."""
        n = len(data.get("text", []))
        if n == 0:
            return [], 0.0

        # Group recognized words by (block_num, par_num) -> line_num -> list of word tokens
        par_lines: Dict[Tuple[int, int], Dict[int, List[Tuple[int, str, float, int, int, int, int]]]] = {}
        word_confs: List[float] = []
        line_heights: List[float] = []

        for i in range(n):
            raw_word = str(data["text"][i] or "").strip()
            try:
                conf = float(data["conf"][i])
            except (ValueError, TypeError):
                conf = -1.0

            if not raw_word or conf < 0:
                continue

            bnum = int(data["block_num"][i])
            pnum = int(data["par_num"][i])
            lnum = int(data["line_num"][i])
            wnum = int(data["word_num"][i])
            left = int(data["left"][i])
            top = int(data["top"][i])
            width = int(data["width"][i])
            height = int(data["height"][i])

            par_lines.setdefault((bnum, pnum), {}).setdefault(lnum, []).append(
                (wnum, raw_word, conf, left, top, left + width, top + height)
            )
            word_confs.append(conf)
            if height > 4:
                line_heights.append(float(height))

        if not par_lines:
            return [], 0.0

        median_height = statistics.median(line_heights) if line_heights else None
        blocks: List[TextBlock] = []

        for (_, _), lines_map in sorted(par_lines.items()):
            rendered_lines: List[str] = []
            bx0, by0, bx1, by1 = float("inf"), float("inf"), 0.0, 0.0
            par_heights: List[float] = []

            for lnum in sorted(lines_map.keys()):
                # Sort words in Tesseract's logical reading order (word_num)
                words = sorted(lines_map[lnum], key=lambda item: item[0])
                from modules.arabic_lexicon import correct_ocr_arabic_word, postprocess_ocr_arabic_text

                corrected_words = [correct_ocr_arabic_word(w[1], w[2]) for w in words]
                line_str = " ".join(corrected_words).strip()
                if not line_str:
                    continue
                rendered_lines.append(line_str)
                for w in words:
                    bx0 = min(bx0, float(w[3]))
                    by0 = min(by0, float(w[4]))
                    bx1 = max(bx1, float(w[5]))
                    by1 = max(by1, float(w[6]))
                    par_heights.append(float(w[6] - w[4]))

            if not rendered_lines:
                continue

            raw_par_text = postprocess_ocr_arabic_text("\n".join(rendered_lines))
            cleaned = clean_extracted_text(raw_par_text)
            if not cleaned:
                continue

            avg_h = statistics.mean(par_heights) if par_heights else None
            y_center_ratio = ((by0 + by1) / 2.0) / max(img_height, 1)
            block_type = classify_block_type(
                cleaned,
                font_size=avg_h,
                median_font_size=median_height,
                is_bold=False,
                y_center_ratio=y_center_ratio,
            )
            lang = detect_text_language(cleaned)
            rtl = is_rtl_text(cleaned)
            bbox = (bx0, by0, bx1, by1) if bx1 > bx0 and by1 > by0 else None

            blocks.append(
                TextBlock(
                    block_type=block_type,
                    text=cleaned,
                    bbox=bbox,
                    language=lang,
                    is_rtl=rtl,
                    font_size=round(avg_h, 1) if avg_h else None,
                    source="ocr",
                )
            )

        combined = "\n".join(b.text for b in blocks)
        page_is_rtl = is_rtl_text(combined)
        ordered = _sort_blocks_reading_order(blocks, float(img_width), page_is_rtl)
        avg_conf = round(sum(word_confs) / len(word_confs), 1) if word_confs else 0.0
        return ordered, avg_conf

    def ocr_region_image(
        self,
        pil_image: Image.Image,
        lang: str = "ara+eng",
        quality: str = "balanced",
        preprocess_mode: str = "auto",
        enable_deskew: bool = True,
    ) -> Tuple[List[TextBlock], float, List[str]]:
        """Run preprocessing + Tesseract OCR on a cropped region (used on mixed pages)."""
        warnings: List[str] = []
        ok_lang, lang_err = self.validate_language(lang)
        if not ok_lang:
            raise RuntimeError(lang_err or "Invalid OCR language configuration.")

        resolved_lang = self.detect_image_language(pil_image) if lang == "auto" else lang
        processed = preprocess_page_image(
            pil_image,
            quality=quality,
            preprocess_mode=preprocess_mode,
            enable_deskew=enable_deskew,
        )
        if processed.diagnostics.is_blank:
            return [], 100.0, warnings

        preset = config.QUALITY_PRESETS.get(quality, config.QUALITY_PRESETS["balanced"])
        tess_cfg = self._build_tesseract_config(oem=preset.tesseract_oem, psm=preset.tesseract_psm)
        data = pytesseract.image_to_data(
            processed.image,
            lang=resolved_lang,
            config=tess_cfg,
            output_type=Output.DICT,
            timeout=self.timeout_per_page,
        )
        w, h = processed.image.size
        blocks, avg_conf = self._reconstruct_blocks_from_tsv(data, w, h)
        if not blocks:
            # Fallback to plain image_to_string in case TSV filtered short tokens
            fallback_txt = clean_extracted_text(
                pytesseract.image_to_string(
                    processed.image,
                    lang=resolved_lang,
                    config=tess_cfg,
                    timeout=self.timeout_per_page,
                )
            )
            if fallback_txt:
                blocks = [
                    TextBlock(
                        block_type=BlockType.PARAGRAPH,
                        text=fallback_txt,
                        language=detect_text_language(fallback_txt),
                        is_rtl=is_rtl_text(fallback_txt),
                        source="ocr",
                    )
                ]
                avg_conf = max(avg_conf, 55.0)
                warnings.append("تم استخراج نص المنطقة بنمط احتياطي وتُنصح مراجعته.")
        return blocks, avg_conf, warnings

    def ocr_page_image(
        self,
        pil_image: Image.Image,
        page_number: int,
        lang: str = "ara+eng",
        quality: str = "balanced",
        preprocess_mode: str = "auto",
        enable_deskew: bool = True,
    ) -> PageResult:
        """Process a full scanned page image end-to-end (Stage 3 + Stage 4) with full error isolation."""
        t0 = time.perf_counter()
        ok_lang, lang_err = self.validate_language(lang)
        if not ok_lang:
            return PageResult(
                page_number=page_number,
                status=PageStatus.FAILED,
                method_used=ProcessingMethod.FAILED,
                error_message=lang_err,
                processing_time_sec=round(time.perf_counter() - t0, 3),
            )

        try:
            processed = preprocess_page_image(
                pil_image,
                quality=quality,
                preprocess_mode=preprocess_mode,
                enable_deskew=enable_deskew,
            )
            if processed.diagnostics.is_blank:
                return PageResult(
                    page_number=page_number,
                    status=PageStatus.BLANK,
                    method_used=ProcessingMethod.SKIPPED_BLANK,
                    text="",
                    blocks=[],
                    language="unknown",
                    is_rtl=False,
                    confidence=100.0,
                    skew_angle=0.0,
                    preprocessing_applied=processed.steps_applied,
                    processing_time_sec=round(time.perf_counter() - t0, 3),
                )

            resolved_lang = self.detect_image_language(processed.image) if lang == "auto" else lang
            preset = config.QUALITY_PRESETS.get(quality, config.QUALITY_PRESETS["balanced"])
            tess_cfg = self._build_tesseract_config(oem=preset.tesseract_oem, psm=preset.tesseract_psm)

            data = pytesseract.image_to_data(
                processed.image,
                lang=resolved_lang,
                config=tess_cfg,
                output_type=Output.DICT,
                timeout=self.timeout_per_page,
            )
            w, h = processed.image.size
            blocks, avg_conf = self._reconstruct_blocks_from_tsv(data, w, h)
            warnings: List[str] = []

            # Retry with PSM 6 (uniform block of text) if PSM 3 yielded almost nothing on a non-blank image
            if not blocks or sum(len(b.text) for b in blocks) < config.MIN_OCR_CHARS_WARNING:
                alt_cfg = self._build_tesseract_config(oem=preset.tesseract_oem, psm=6)
                alt_data = pytesseract.image_to_data(
                    processed.image,
                    lang=resolved_lang,
                    config=alt_cfg,
                    output_type=Output.DICT,
                    timeout=self.timeout_per_page,
                )
                alt_blocks, alt_conf = self._reconstruct_blocks_from_tsv(alt_data, w, h)
                if sum(len(b.text) for b in alt_blocks) > sum(len(b.text) for b in blocks):
                    blocks, avg_conf = alt_blocks, alt_conf

            full_text = "\n\n".join(b.text for b in blocks if b.text).strip()
            lang_detected = detect_text_language(full_text)
            rtl = is_rtl_text(full_text)

            if not full_text:
                status = PageStatus.NEEDS_REVIEW
                warnings.append(
                    "لم يتم التعرف على نص واضح في هذه الصفحة (قد تكون صورة أو رسماً بيانياً أو منخفضة الجودة). / "
                    "No clear text recognized on this page (may be an illustration or very low quality)."
                )
            elif avg_conf < config.LOW_CONFIDENCE_REVIEW_THRESHOLD:
                status = PageStatus.NEEDS_REVIEW
                warnings.append(
                    f"دقة التعرف منخفضة نسبياً ({avg_conf:.1f}%) — يُنصح بمراجعة هذه الصفحة. / "
                    f"Low OCR confidence ({avg_conf:.1f}%) — manual review recommended."
                )
            else:
                status = PageStatus.SUCCESS

            if abs(processed.skew_angle) >= 1.5:
                warnings.append(
                    f"تم تصحيح ميلان الصفحة بمقدار {processed.skew_angle:+.1f}° تلقائياً. / "
                    f"Automatically corrected page skew ({processed.skew_angle:+.1f}°)."
                )

            return PageResult(
                page_number=page_number,
                status=status,
                method_used=ProcessingMethod.OCR,
                text=full_text,
                blocks=blocks,
                language=lang_detected,
                is_rtl=rtl,
                confidence=avg_conf,
                warnings=warnings,
                processing_time_sec=round(time.perf_counter() - t0, 3),
                skew_angle=processed.skew_angle,
                preprocessing_applied=processed.steps_applied,
            )
        except RuntimeError as exc:
            return PageResult(
                page_number=page_number,
                status=PageStatus.FAILED,
                method_used=ProcessingMethod.FAILED,
                error_message=f"تجاوز OCR الوقت المسموح أو تعطل في الصفحة {page_number}: {exc}",
                processing_time_sec=round(time.perf_counter() - t0, 3),
            )
        except MemoryError:
            return PageResult(
                page_number=page_number,
                status=PageStatus.FAILED,
                method_used=ProcessingMethod.FAILED,
                error_message=(
                    f"نفدت الذاكرة أثناء معالجة الصفحة {page_number}. "
                    "جرّب اختيار جودة «سريعة» لتقليل استهلاك الذاكرة. / "
                    f"Out of memory on page {page_number}. Try Fast quality preset."
                ),
                processing_time_sec=round(time.perf_counter() - t0, 3),
            )
        except Exception as exc:
            return PageResult(
                page_number=page_number,
                status=PageStatus.FAILED,
                method_used=ProcessingMethod.FAILED,
                error_message=f"فشلت معالجة OCR للصفحة {page_number}: {exc}",
                processing_time_sec=round(time.perf_counter() - t0, 3),
            )
