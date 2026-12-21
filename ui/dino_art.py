"""Cartoon dinosaur mascot loader and refined prehistoric decorative elements for التشكيل."""

from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

from ui.icons import svg_icon

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
MASCOT_PNG_PATH = ASSETS_DIR / "dino_mascot.png"
FAVICON_PNG_PATH = ASSETS_DIR / "favicon.png"


@lru_cache(maxsize=1)
def get_mascot_data_uri() -> str:
    """Load the cute cartoon dinosaur mascot PNG as an offline base64 data URI."""
    if MASCOT_PNG_PATH.is_file():
        encoded = base64.b64encode(MASCOT_PNG_PATH.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    return ""


# Subtle botanical fern corner silhouettes for the Jurassic hero backdrop
DINO_HERO_FERN_BG_SVG = (
    '<svg viewBox="0 0 800 220" fill="none" xmlns="http://www.w3.org/2000/svg" '
    'class="btt-hero-fern-bg" preserveAspectRatio="xMidYMax slice" aria-hidden="true">'
    '<path d="M-10 220 C24 148 70 96 142 64 C104 106 78 156 64 220 Z" fill="#a7f3d0" opacity="0.10"/>'
    '<path d="M40 220 C56 168 88 126 144 96 C114 134 94 174 88 220 Z" fill="#fde68a" opacity="0.08"/>'
    '<path d="M810 220 C776 148 730 96 658 64 C696 106 722 156 736 220 Z" fill="#a7f3d0" opacity="0.10"/>'
    '<path d="M760 220 C744 168 712 126 656 96 C686 134 706 174 712 220 Z" fill="#fde68a" opacity="0.08"/>'
    '<circle cx="195" cy="54" r="2.5" fill="#fde68a" opacity="0.45"/>'
    '<circle cx="605" cy="48" r="2.2" fill="#fde68a" opacity="0.45"/>'
    '<circle cx="260" cy="145" r="1.8" fill="#a7f3d0" opacity="0.35"/>'
    '<circle cx="545" cy="150" r="1.8" fill="#a7f3d0" opacity="0.35"/>'
    "</svg>"
)


def dino_tracks_divider_html() -> str:
    """Return a clean minimalist SVG divider (zero raw emojis)."""
    paw = svg_icon("dino_paw", size=16, color="#2e7d52")
    leaf = svg_icon("leaf", size=16, color="#c97b18")
    return (
        '<div class="btt-dino-divider" aria-hidden="true">'
        '<span class="btt-dino-divider-line"></span>'
        f'<span class="btt-dino-tracks">{paw}{leaf}{paw}</span>'
        '<span class="btt-dino-divider-line"></span>'
        "</div>"
    )


def compact_html(markup: str) -> str:
    """Collapse newlines and extra indentation so CommonMark never parses indented HTML as a code block."""
    return " ".join(line.strip() for line in markup.splitlines() if line.strip())
