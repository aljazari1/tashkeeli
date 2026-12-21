"""Shared data models for BookToText analysis, OCR, and export workflows."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class PageType(str, Enum):
    DIGITAL = "digital"
    SCANNED = "scanned"
    MIXED = "mixed"
    BLANK = "blank"
    ERROR = "error"


class ProcessingMethod(str, Enum):
    DIGITAL_EXTRACT = "digital_extract"
    OCR = "ocr"
    HYBRID = "hybrid"
    SKIPPED_BLANK = "skipped_blank"
    FAILED = "failed"


class PageStatus(str, Enum):
    SUCCESS = "success"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    BLANK = "blank"


class BlockType(str, Enum):
    HEADING_1 = "heading_1"
    HEADING_2 = "heading_2"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    PAGE_NUMBER = "page_number"
    CHAPTER_BREAK = "chapter_break"


@dataclass
class TextBlock:
    """Structured content unit extracted from a page."""

    block_type: BlockType
    text: str
    bbox: Optional[Tuple[float, float, float, float]] = None
    language: str = "unknown"  # "ar", "en", "mixed", "unknown"
    is_rtl: bool = False
    font_size: Optional[float] = None
    is_bold: bool = False
    rows: Optional[List[List[str]]] = None
    source: str = "digital"  # "digital" | "ocr"

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["block_type"] = self.block_type.value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TextBlock":
        bbox = tuple(data["bbox"]) if data.get("bbox") is not None else None
        return cls(
            block_type=BlockType(data.get("block_type", BlockType.PARAGRAPH.value)),
            text=data.get("text", ""),
            bbox=bbox,
            language=data.get("language", "unknown"),
            is_rtl=bool(data.get("is_rtl", False)),
            font_size=data.get("font_size"),
            is_bold=bool(data.get("is_bold", False)),
            rows=data.get("rows"),
            source=data.get("source", "digital"),
        )


@dataclass
class PageAnalysis:
    """Result of Stage 1 smart inspection for a single PDF page."""

    page_number: int  # 1-based
    page_type: PageType
    char_count: int = 0
    readable_char_count: int = 0
    readability_ratio: float = 1.0
    image_count: int = 0
    image_coverage: float = 0.0
    width: float = 0.0
    height: float = 0.0
    detected_language: str = "unknown"  # "ara", "eng", "ara+eng", "unknown"
    has_broken_encoding: bool = False
    recommended_method: ProcessingMethod = ProcessingMethod.DIGITAL_EXTRACT
    notes: List[str] = field(default_factory=list)


@dataclass
class BookAnalysis:
    """Result of Stage 1 smart inspection for an entire PDF document."""

    file_name: str
    file_size_bytes: int
    page_count: int = 0
    is_encrypted: bool = False
    needs_password: bool = False
    is_corrupted: bool = False
    error_message: Optional[str] = None
    digital_pages: int = 0
    scanned_pages: int = 0
    mixed_pages: int = 0
    blank_pages: int = 0
    error_pages: int = 0
    detected_language: str = "unknown"  # "ara", "eng", "ara+eng", "unknown"
    book_category: str = "unknown"  # "digital", "scanned", "mixed", "empty", "error"
    pages: List[PageAnalysis] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class PageResult:
    """Result of processing a single PDF page (digital, OCR, or hybrid)."""

    page_number: int  # 1-based
    status: PageStatus
    method_used: ProcessingMethod
    text: str = ""
    blocks: List[TextBlock] = field(default_factory=list)
    language: str = "unknown"  # "ar", "en", "mixed", "unknown"
    is_rtl: bool = False
    confidence: float = 0.0  # 0..100
    warnings: List[str] = field(default_factory=list)
    error_message: Optional[str] = None
    processing_time_sec: float = 0.0
    skew_angle: float = 0.0
    preprocessing_applied: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "page_number": self.page_number,
            "status": self.status.value,
            "method_used": self.method_used.value,
            "text": self.text,
            "blocks": [b.to_dict() for b in self.blocks],
            "language": self.language,
            "is_rtl": self.is_rtl,
            "confidence": self.confidence,
            "warnings": list(self.warnings),
            "error_message": self.error_message,
            "processing_time_sec": self.processing_time_sec,
            "skew_angle": self.skew_angle,
            "preprocessing_applied": list(self.preprocessing_applied),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PageResult":
        return cls(
            page_number=int(data["page_number"]),
            status=PageStatus(data.get("status", PageStatus.FAILED.value)),
            method_used=ProcessingMethod(data.get("method_used", ProcessingMethod.FAILED.value)),
            text=data.get("text", ""),
            blocks=[TextBlock.from_dict(b) for b in data.get("blocks", [])],
            language=data.get("language", "unknown"),
            is_rtl=bool(data.get("is_rtl", False)),
            confidence=float(data.get("confidence", 0.0)),
            warnings=list(data.get("warnings", [])),
            error_message=data.get("error_message"),
            processing_time_sec=float(data.get("processing_time_sec", 0.0)),
            skew_angle=float(data.get("skew_angle", 0.0)),
            preprocessing_applied=list(data.get("preprocessing_applied", [])),
        )


@dataclass
class ConversionConfig:
    """User-selected options for converting a PDF book."""

    language_mode: str = "ara+eng"  # "ara", "eng", "ara+eng", "auto"
    quality: str = "balanced"  # "fast", "balanced", "high"
    preprocess_mode: str = "auto"  # "auto", "always", "off"
    deskew: bool = True
    force_ocr: bool = False
    include_page_breaks: bool = True
    include_page_headers: bool = True
    generate_docx: bool = True
    generate_txt: bool = True
    generate_searchable_pdf: bool = True
    max_workers: int = 1
    batch_size: Optional[int] = None
    password: Optional[str] = None
    resume_from_checkpoint: bool = True
    cleanup_temp_after: bool = True
    page_range: Optional[Tuple[int, int]] = None  # inclusive 1-based (start, end)


@dataclass
class ConversionReport:
    """Complete summary of a BookToText conversion job."""

    job_id: str
    source_filename: str
    started_at: str
    finished_at: str = ""
    cancelled: bool = False
    total_pages: int = 0
    processed_pages: int = 0
    succeeded_pages: int = 0
    needs_review_pages: int = 0
    failed_pages: int = 0
    blank_pages: int = 0
    resolved_language: str = "ara+eng"
    average_confidence: float = 0.0
    pages: List[PageResult] = field(default_factory=list)
    docx_path: Optional[str] = None
    txt_path: Optional[str] = None
    searchable_pdf_path: Optional[str] = None
    export_errors: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    checkpoint_path: Optional[str] = None
    output_dir: Optional[str] = None

    @property
    def has_failures(self) -> bool:
        return self.failed_pages > 0 or bool(self.export_errors)

    @property
    def is_fully_successful(self) -> bool:
        return not self.cancelled and self.failed_pages == 0 and not self.export_errors
