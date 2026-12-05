"""Clinician Summary PDF export must stay fast and bounded.

Regression: multi_cell left the cursor at the right margin, so each later
full-width cell got ~0pt of width and wrapped one char per line — a short
summary took ~70s and ~2GB, and ran on every Clinician Summary render.
"""
from __future__ import annotations

import io
import sys
import time
from pathlib import Path

from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "protocl"))

from modules.clinician_pdf import summary_pdf_bytes  # noqa: E402


def test_short_summary_renders_quickly_on_one_page():
    md = "# Title\n\n## Section\n- a bullet · 5 → 6\nplain text line\n---\n"
    t = time.monotonic()
    out = summary_pdf_bytes(md)
    assert time.monotonic() - t < 5
    assert len(PdfReader(io.BytesIO(out)).pages) == 1


def test_long_unbreakable_token_does_not_explode():
    md = "## Links\n" + "https://example.com/" + "a" * 2000 + "\n" + "- item\n" * 50
    t = time.monotonic()
    out = summary_pdf_bytes(md)
    assert time.monotonic() - t < 5
    assert len(PdfReader(io.BytesIO(out)).pages) <= 3
