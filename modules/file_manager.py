"""Secure local file, workspace, resource-check, and checkpoint management."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from modules.models import PageResult

_SAFE_FILENAME_RE = re.compile(r"[^\w\-. \u0600-\u06FF]+", re.UNICODE)


def sanitize_filename(name: str, default_stem: str = "book") -> str:
    """Sanitize a filename while preserving Arabic/English letters safely.

    Prevents path traversal, control characters, and reserved OS filenames.
    """
    if not name:
        return default_stem

    # Strip any directory components (both Unix and Windows separators)
    base = name.replace("\\", "/").split("/")[-1]
    base = unicodedata.normalize("NFC", base).strip()
    base = base.replace("\x00", "")
    # Remove unsafe symbols
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)

    if not cleaned or cleaned in {".", ".."}:
        return default_stem

    # Guard Windows reserved device names
    stem = Path(cleaned).stem.upper()
    if stem in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        cleaned = f"file_{cleaned}"

    # Limit length cleanly while keeping extension
    if len(cleaned) > 120:
        p = Path(cleaned)
        cleaned = f"{p.stem[:100]}{p.suffix[:16]}"
    return cleaned


def compute_file_fingerprint(file_path: Path, extra_salt: str = "") -> str:
    """Compute a stable SHA-256 fingerprint for checkpointing and resume."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    if extra_salt:
        h.update(extra_salt.encode("utf-8"))
    return h.hexdigest()[:16]


def check_disk_space(target_dir: Path, required_mb: int = config.MIN_FREE_DISK_MB) -> Tuple[bool, float]:
    """Check available free disk space in MB at target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(target_dir)
    free_mb = usage.free / (1024 * 1024)
    return free_mb >= required_mb, round(free_mb, 1)


def get_directory_size_mb(directory: Path) -> float:
    """Calculate total size of a directory in megabytes."""
    if not directory.exists():
        return 0.0
    total = 0
    for root, _, files in os.walk(directory):
        for fname in files:
            fpath = Path(root) / fname
            try:
                total += fpath.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 2)


def get_available_memory_mb() -> Optional[float]:
    """Return approximate available RAM in MB if readable on the current OS."""
    # Try psutil first if installed
    try:
        import psutil  # type: ignore

        return round(psutil.virtual_memory().available / (1024 * 1024), 1)
    except Exception:
        pass

    # Linux /proc/meminfo fallback
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemAvailable:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 1)
        except Exception:
            pass
    return None


@dataclass
class JobWorkspace:
    """Isolated working directories for a single conversion job."""

    job_id: str
    temp_dir: Path
    output_dir: Path
    checkpoint_file: Path
    source_copy_path: Optional[Path] = None


class FileManager:
    """Manages temporary working spaces, checkpoints, uploads, and final outputs."""

    def __init__(
        self,
        output_root: Path = config.OUTPUT_DIR,
        temp_root: Path = config.TEMP_ROOT_DIR,
    ) -> None:
        self.output_root = Path(output_root)
        self.temp_root = Path(temp_root)
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)

    def ensure_resources(self, file_size_bytes: int = 0) -> None:
        """Validate free disk space and temp directory quota before processing."""
        needed_mb = max(
            config.MIN_FREE_DISK_MB,
            int((file_size_bytes / (1024 * 1024)) * 3.0) + 50,
        )
        ok_disk, free_mb = check_disk_space(self.temp_root, required_mb=needed_mb)
        if not ok_disk:
            raise OSError(
                f"مساحة التخزين المتاحة غير كافية ({free_mb:.1f} MB متاحة، "
                f"والمطلوب نحو {needed_mb} MB). حرّر مساحة ثم أعد المحاولة. / "
                f"Insufficient disk space ({free_mb:.1f} MB free, ~{needed_mb} MB required)."
            )

        temp_used_mb = get_directory_size_mb(self.temp_root)
        if temp_used_mb > config.MAX_TEMP_DIR_MB:
            self.cleanup_stale_temp_dirs(keep_recent=2)

    def save_uploaded_bytes(self, raw_bytes: bytes, original_name: str) -> Tuple[Path, str]:
        """Persist uploaded PDF bytes safely inside an isolated temp subfolder."""
        if not raw_bytes:
            raise ValueError("الملف المرفوع فارغ. / Uploaded file is empty.")

        max_bytes = config.MAX_UPLOAD_MB * 1024 * 1024
        if len(raw_bytes) > max_bytes:
            raise ValueError(
                f"حجم الملف يتجاوز الحد المسموح ({config.MAX_UPLOAD_MB} MB). / "
                f"File exceeds maximum allowed size ({config.MAX_UPLOAD_MB} MB)."
            )

        self.ensure_resources(len(raw_bytes))
        safe_name = sanitize_filename(original_name, default_stem="uploaded_book.pdf")
        if not safe_name.lower().endswith(".pdf"):
            safe_name = f"{safe_name}.pdf"

        upload_dir = Path(tempfile.mkdtemp(prefix="upload_", dir=str(self.temp_root)))
        dest = upload_dir / safe_name
        dest.write_bytes(raw_bytes)
        return dest, safe_name

    def create_job_workspace(
        self,
        source_pdf_path: Path,
        config_signature: str = "",
        output_subdir_name: Optional[str] = None,
    ) -> JobWorkspace:
        """Create deterministic job workspace supporting checkpoint resume."""
        self.ensure_resources(source_pdf_path.stat().st_size if source_pdf_path.exists() else 0)
        fingerprint = compute_file_fingerprint(source_pdf_path, extra_salt=config_signature)
        job_id = f"job_{fingerprint}"

        temp_dir = self.temp_root / job_id
        temp_dir.mkdir(parents=True, exist_ok=True)

        safe_stem = sanitize_filename(
            output_subdir_name or source_pdf_path.stem,
            default_stem="book",
        )
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_dir = self.output_root / f"{safe_stem}_{timestamp}"
        out_dir.mkdir(parents=True, exist_ok=True)

        checkpoint_file = temp_dir / "checkpoint.jsonl"
        return JobWorkspace(
            job_id=job_id,
            temp_dir=temp_dir,
            output_dir=out_dir,
            checkpoint_file=checkpoint_file,
        )

    def load_checkpoint(self, checkpoint_file: Path) -> Dict[int, PageResult]:
        """Load already-completed page results from a JSONL checkpoint."""
        results: Dict[int, PageResult] = {}
        if not checkpoint_file.exists():
            return results

        try:
            with open(checkpoint_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                        page_res = PageResult.from_dict(payload)
                        results[page_res.page_number] = page_res
                    except Exception:
                        # Ignore malformed trailing line from an abrupt stop
                        continue
        except OSError:
            return results
        return results

    def append_checkpoint(self, checkpoint_file: Path, page_result: PageResult) -> None:
        """Append a single completed page result atomically to the checkpoint file."""
        checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
        record = json.dumps(page_result.to_dict(), ensure_ascii=False)
        with open(checkpoint_file, "a", encoding="utf-8") as f:
            f.write(record + "\n")
            f.flush()

    def clear_checkpoint(self, checkpoint_file: Path) -> None:
        """Delete a job's checkpoint file."""
        try:
            if checkpoint_file.exists():
                checkpoint_file.unlink()
        except OSError:
            pass

    def cleanup_temp_workspace(self, temp_dir: Path, keep_checkpoint: bool = False) -> None:
        """Clean up temporary files for a job without ever touching final outputs or original input."""
        if not temp_dir.exists():
            return
        try:
            temp_resolved = temp_dir.resolve()
            root_resolved = self.temp_root.resolve()
            # Safety guard: only delete paths inside temp_root
            if root_resolved not in temp_resolved.parents:
                return
        except OSError:
            return

        if not keep_checkpoint:
            shutil.rmtree(temp_dir, ignore_errors=True)
            return

        for child in temp_dir.iterdir():
            if child.name == "checkpoint.jsonl":
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                try:
                    child.unlink()
                except OSError:
                    pass

    def cleanup_all_temp(self) -> int:
        """Remove all temporary working files and return number of removed entries."""
        removed = 0
        if not self.temp_root.exists():
            return 0
        for child in list(self.temp_root.iterdir()):
            try:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
                removed += 1
            except OSError:
                pass
        return removed

    def cleanup_stale_temp_dirs(self, keep_recent: int = 2) -> int:
        """Clean oldest temp subdirectories while keeping the most recent ones."""
        if not self.temp_root.exists():
            return 0
        dirs = sorted(
            [p for p in self.temp_root.iterdir() if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        removed = 0
        for stale in dirs[keep_recent:]:
            shutil.rmtree(stale, ignore_errors=True)
            removed += 1
        return removed

    def list_output_sessions(self) -> List[Path]:
        """List saved output directories ordered newest first."""
        if not self.output_root.exists():
            return []
        return sorted(
            [p for p in self.output_root.iterdir() if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
