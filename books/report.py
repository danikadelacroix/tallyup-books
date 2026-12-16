"""The same answer as a PDF: the full tables that are too long for a chat message."""
from __future__ import annotations

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from .core import Result, Table, day

_SWAPS = {"₹": "Rs ", "…": "...", "•": "-", "–": "-", "—": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "≈": "~"}


def _plain(text) -> str:
    """The built-in PDF fonts are Latin-1 only, so the rupee sign is written as 'Rs'."""
    text = str(text)
    for old, new in _SWAPS.items():
        text = text.replace(old, new)
    return text.encode("latin-1", "replace").decode("latin-1")


class _Doc(FPDF):
    def __init__(self, company: str, as_of: str):
        super().__init__(orientation="L", unit="mm", format="A4")
        self.company, self.as_of = company, as_of
        self.set_auto_page_break(True, margin=14)
        self.set_margins(12, 12, 12)

    def header(self):
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(90, 90, 90)
        self.cell(0, 6, _plain(f"{self.company}  |  books as of {self.as_of}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(1)

    def footer(self):
        self.set_y(-10)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 5, f"Page {self.page_no()}", align="R")

    def para(self, text: str, size: int = 10, bold: bool = False, gap: float = 1.5):
        self.set_font("Helvetica", "B" if bold else "", size)
        self.set_text_color(20, 20, 20)
        self.multi_cell(0, size * 0.5, _plain(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(gap)

    def grid(self, table: Table):
        self.para(f"{table.title} ({len(table.rows)} rows)", 11, bold=True, gap=0.5)
        rows = table.shown_rows()
        numeric = [k in ("inr", "pct", "count", "days", "num") for k in table.kinds]
        widest = [max([len(_plain(c))] + [len(_plain(r[i])) for r in rows]) for i, c in enumerate(table.columns)]
        widths = [max(6, min(w, 60)) for w in widest]
        usable = self.w - self.l_margin - self.r_margin
        widths = [usable * w / sum(widths) for w in widths]
        self.set_font("Helvetica", "", 8)
        with self.table(col_widths=widths, line_height=4.2, text_align=["RIGHT" if n else "LEFT" for n in numeric],
                        headings_style=_HEAD, borders_layout="HORIZONTAL_LINES", padding=0.8) as grid:
            grid.row([_plain(c) for c in table.columns])
            for row in rows:
                grid.row([_plain(v) for v in row])
        self.ln(4)


def _heading_style():
    from fpdf.fonts import FontFace
    return FontFace(emphasis="BOLD", fill_color=(235, 235, 235))


_HEAD = _heading_style()


def build_pdf(results: list[Result], company: str, as_of, question: str = "") -> bytes:
    doc = _Doc(company, day(as_of))
    doc.add_page()
    if question and "?" not in _plain(question.replace("?", "")):      # a question typed in Hindi cannot be printed in these fonts: leave the line out
        doc.para(f"Question: {question}", 9)
    for result in results:
        doc.para(result.title, 14, bold=True)
        for line in result.headline:
            doc.para(line, 10)
        if result.facts:
            doc.grid(Table("Figures", ["Item", "Value", ""], ["text", "text", "text"],
                           [[f.label, f.shown(), "estimate" if f.estimate else ""] for f in result.facts]))
        for table in result.tables:
            if table.rows:
                doc.grid(table)
        for label, lines in (("How the question was read", result.reading), ("Data notes", result.warnings), ("Where the numbers come from", result.sources)):
            if lines:
                doc.para(label, 10, bold=True, gap=0.5)
                for line in lines:
                    doc.para("- " + line, 9, gap=0.5)
                doc.ln(2)
    return bytes(doc.output())


def file_name(results: list[Result]) -> str:
    words = "".join(c if c.isalnum() else "-" for c in results[0].title.lower())
    while "--" in words:
        words = words.replace("--", "-")
    return words.strip("-")[:60] + ".pdf"
