"""PDF rendering for the Clinician Summary page (fpdf2, plain-text markdown)."""
from __future__ import annotations


def summary_pdf_bytes(md_text: str) -> bytes:
    """Render the markdown summary as a simple PDF via fpdf2.

    Markdown is rendered as plain text with light heading detection — fpdf2
    has no markdown parser, but the result is a clean printable handout.
    """
    try:
        from fpdf import FPDF
    except ImportError:
        return b""

    pdf = FPDF(format="letter", unit="pt")
    pdf.set_auto_page_break(auto=True, margin=54)
    pdf.add_page()
    pdf.set_margins(54, 54, 54)

    # Map common unicode glyphs to latin-1 safe equivalents BEFORE encode/replace,
    # so they render as readable characters instead of '?'.
    _GLYPH_MAP = {
        "·": "-", "—": "-", "–": "-", "→": "->", "←": "<-",
        "•": "*", "●": "*", "◦": "o",
        "’": "'", "‘": "'", "“": '"', "”": '"',
        "≥": ">=", "≤": "<=", "≠": "!=", "±": "+/-",
        "µ": "u", "μ": "u", "\u00a0": " ", "\u200b": "",
    }

    def _safe(s: str) -> str:
        for k, v in _GLYPH_MAP.items():
            s = s.replace(k, v)
        return s.encode("latin-1", "replace").decode("latin-1")

    def _write(height: float, text: str) -> None:
        # wrapmode="CHAR" breaks inside long unbreakable tokens (URLs, hashes)
        # so fpdf2 never raises 'Not enough horizontal space to render a single character'.
        # new_x/new_y: fpdf2's multi_cell leaves the cursor at the right margin
        # by default, so the next full-width cell would get ~0pt of width and
        # wrap one character per line — 70s + 2GB for a short summary.
        try:
            pdf.multi_cell(0, height, _safe(text), wrapmode="CHAR",
                           new_x="LMARGIN", new_y="NEXT")
        except Exception:
            # Final safety net: hard-wrap manually if anything still slips through.
            safe = _safe(text)
            for chunk in [safe[i:i + 80] for i in range(0, len(safe), 80)] or [""]:
                try:
                    pdf.multi_cell(0, height, chunk, wrapmode="CHAR",
                                   new_x="LMARGIN", new_y="NEXT")
                except Exception:
                    pass

    for raw_line in md_text.splitlines():
        # Strip basic markdown markers for plain rendering
        clean = raw_line.replace("**", "").replace("`", "")
        if clean.startswith("# "):
            pdf.set_font("Helvetica", "B", 18)
            _write(22, clean[2:])
            pdf.ln(4)
        elif clean.startswith("## "):
            pdf.set_font("Helvetica", "B", 13)
            pdf.ln(6)
            _write(16, clean[3:])
            pdf.ln(2)
        elif clean.startswith("---"):
            pdf.ln(6)
        elif clean.strip().startswith("- "):
            pdf.set_font("Helvetica", "", 10)
            _write(14, "* " + clean.strip()[2:])
        elif clean.strip() == "":
            pdf.ln(4)
        else:
            pdf.set_font("Helvetica", "", 10)
            _write(13, clean)

    return bytes(pdf.output())
