"""Shared building blocks: number formatting, periods, and the Result every query returns.

A Result carries the computed numbers together with where they came from, how the
question was read, and any data problem that touches the answer. The reply text is
built from a Result, never from raw rows.
"""
from __future__ import annotations

import calendar
import re
import datetime as dt
from numbers import Real
from dataclasses import dataclass, field

import pandas as pd


class AskError(Exception):
    """A problem the person asking should be told about (unknown outlet, no data, ...)."""


# --------------------------------------------------------------------------- formatting

def indian(number: float, decimals: int | None = None) -> str:
    """Indian digit grouping: 2300066.65 -> '23,00,066.65', 2883611.0 -> '28,83,611'."""
    value = round(float(number), 2)
    if decimals is None:
        decimals = 0 if value == int(value) else 2
    sign = "-" if value < 0 else ""
    whole, _, frac = f"{abs(value):.{decimals}f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{sign}{whole}" + (f".{frac}" if decimals else "")


def inr(number: float) -> str:
    text = indian(number)
    return f"-₹{text[1:]}" if text.startswith("-") else f"₹{text}"


def pct(number: float) -> str:
    return f"{float(number):.2f}%"


def day(value) -> str:
    ts = pd.Timestamp(value)
    return f"{ts.day} {ts.strftime('%b %Y')}"


def day_short(value) -> str:
    ts = pd.Timestamp(value)
    return f"{ts.day} {ts.strftime('%b')}"


def span(start, end) -> str:
    """'October 2026', '1 to 29 Oct 2026', '21 Sep to 25 Oct 2026'."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    last_day = calendar.monthrange(end.year, end.month)[1]
    if start.day == 1 and end.day == last_day and (start.year, start.month) == (end.year, end.month):
        return start.strftime("%B %Y")
    if start == end:
        return day(start)
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day} to {end.day} {end.strftime('%b %Y')}"
    if start.year == end.year:
        return f"{day_short(start)} to {day(end)}"
    return f"{day(start)} to {day(end)}"


def show(value, kind: str) -> str:
    """Format one value for display, by kind."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "-"
    if kind == "inr":
        return inr(value)
    if kind == "pct":
        return pct(value)
    if kind == "count":
        return indian(value, 0)
    if kind == "num":                      # a figure whose unit is not known (one-off queries)
        return indian(value)
    if kind == "days":
        return f"{int(value)} day" if int(value) == 1 else f"{int(value)} days"
    if kind == "date":
        return day(value)
    return str(value)


# --------------------------------------------------------------------------- periods

_ISO_DAY = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?=$|[T ,])")
_ISO_MONTH = re.compile(r"^(\d{4})-(\d{1,2})$")
_DAY_FIRST = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$")
_MONTH_NAME = re.compile(r"^([A-Za-z]{3,9})[ ,-]+(\d{4})$")
_MONTH_ALONE = re.compile(r"^[A-Za-z]{3,9}$")


def to_date(value, end: bool = False, year: int | None = None) -> pd.Timestamp | None:
    """A date an argument carries. A bare month ('2026-10', 'Oct 2026') means its first day, or its last if end=True.

    Written dates are read day first (01/11/2026 is 1 November), the way they are written in India.
    A month with no year ('October') takes the year given, which is the year of the books.
    """
    if value is None or value == "":
        return None
    text = str(value).strip().rstrip(".,;")
    try:
        if m := _ISO_DAY.match(text):
            return pd.Timestamp(year=int(m[1]), month=int(m[2]), day=int(m[3]))
        if m := _DAY_FIRST.match(text):
            return pd.Timestamp(year=int(m[3]), month=int(m[2]), day=int(m[1]))
        month = None
        if m := _ISO_MONTH.match(text):
            month = pd.Timestamp(year=int(m[1]), month=int(m[2]), day=1)
        elif m := _MONTH_NAME.match(text):
            month = pd.to_datetime(f"1 {m[1]} {m[2]}", dayfirst=True)
        elif year and _MONTH_ALONE.match(text):
            month = pd.to_datetime(f"1 {text} {year}", dayfirst=True)
        if month is not None:
            return (month + pd.offsets.MonthEnd(0)).normalize() if end else month.normalize()
        read = pd.to_datetime(text, dayfirst=True).tz_localize(None).normalize()
        if not 2000 <= read.year <= 2100:                  # '5 Oct' with no year, or a typo: never guess a year
            raise ValueError(text)
        return read
    except (ValueError, TypeError, OverflowError) as exc:
        raise AskError(f"I could not read '{value}' as a date. Use a form like 2026-10-01.") from exc


def resolve_period(books, start=None, end=None) -> tuple[pd.Timestamp, pd.Timestamp, str, list[str]]:
    """Clamp a requested period to the data and describe it. Returns (start, end, label, notes)."""
    first, last = books.start, books.end
    s, e = to_date(start, year=last.year), to_date(end, end=True, year=last.year)
    notes = []
    if s is not None and e is not None and s > e:
        s, e = e, s
        notes.append(f"The dates came end first; read as {span(s, e)}.")
    # Only one end given: the other is the edge of the books, unless that would turn the period inside out.
    s = s if s is not None else (first if e is None else min(first, e))
    e = e if e is not None else max(last, s)
    coverage = f"{day(first)} to {day(last)}"
    if e < first or s > last:
        raise AskError(f"The books only cover {coverage}, so there is nothing for {span(s, e)}.")
    if s < first or e > last:
        notes.append(f"The books only cover {coverage}; used {span(max(s, first), min(e, last))}.")
        s, e = max(s, first), min(e, last)
    label = span(s, e)
    if s == first and e == last:
        label += " (all the data)"
    return s, e, label, notes


def is_full_month(start: pd.Timestamp, end: pd.Timestamp) -> bool:
    return (start.day == 1 and (start.year, start.month) == (end.year, end.month)
            and end.day == calendar.monthrange(end.year, end.month)[1])


# --------------------------------------------------------------------------- results

@dataclass
class Fact:
    label: str
    value: object
    kind: str = "inr"           # inr | count | pct | days | num | date | text
    estimate: bool = False      # True when it is a projection, not a figure from the sheet
    key: bool = False           # True for the figure the question is asking for: a reply may not leave it out

    def shown(self) -> str:
        return show(self.value, self.kind)


@dataclass
class Table:
    title: str
    columns: list[str]
    kinds: list[str]            # one kind per column
    rows: list[list]
    key: list[str] = field(default_factory=list)   # columns to show when a row is written as one line of chat text

    def lines(self, limit: int | None = None) -> list[str]:
        """Each row as a short line: 'Koramangala: Net sales ₹24,01,319, Orders 4,998'."""
        wanted = [self.columns.index(c) for c in self.key if c in self.columns] or list(range(min(4, len(self.columns))))
        out = []
        for row in self.shown_rows(limit):
            first, rest = wanted[0], wanted[1:]
            detail = ", ".join(f"{self.columns[i]} {row[i]}" for i in rest if row[i] not in ("", "-"))
            out.append(f"{row[first]}: {detail}" if detail else row[first])
        return out

    def shown_rows(self, limit: int | None = None) -> list[list[str]]:
        rows = self.rows if limit is None else self.rows[:limit]
        return [[show(v, k) for v, k in zip(row, self.kinds)] for row in rows]


@dataclass
class Result:
    tool: str
    title: str
    headline: list[str] = field(default_factory=list)   # the answer in plain sentences
    facts: list[Fact] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    reading: list[str] = field(default_factory=list)    # how the question was read
    sources: list[str] = field(default_factory=list)    # tab, filter, row count
    warnings: list[str] = field(default_factory=list)   # data problems touching this answer
    params: dict = field(default_factory=dict)

    def numbers(self) -> set[float]:
        """Every number this result contains. The number guard allows only these."""
        found: set[float] = set()
        cells = [(f.value, f.kind) for f in self.facts]
        for table in self.tables:
            found.add(float(len(table.rows)))             # "41 in all": how many rows a table has is itself a figure
            cells += [(value, kind) for row in table.rows for value, kind in zip(row, table.kinds)]
        for value, kind in cells:
            if kind in ("inr", "pct", "count", "days", "num") and isinstance(value, Real) and not isinstance(value, bool) and not pd.isna(value):
                found.add(round(float(value), 2))
        return found

    def free_text(self) -> str:
        """All prose in the result; numbers written inside it are also allowed in a reply."""
        parts = [self.title, *self.headline, *self.reading, *self.sources, *self.warnings]
        parts += [f.label for f in self.facts] + [str(f.value) for f in self.facts if f.kind in ("text", "date")]
        for table in self.tables:
            parts.append(table.title)
            for row in table.rows:
                parts += [str(v) for v, k in zip(row, table.kinds) if k in ("text", "date")]
        return "\n".join(parts)

    def for_llm(self, max_rows: int = 12) -> dict:
        """What the model sees: already-formatted figures, so it copies instead of computing."""
        return {
            "title": self.title,
            "answer_draft": self.headline,
            "facts": [{"label": f.label, "value": f.shown()} | ({"note": "estimate, not a sheet figure"} if f.estimate else {})
                      | ({"must_state": True} if f.key else {}) for f in self.facts],
            "tables": [{
                "title": t.title,
                "columns": t.columns,
                "rows": t.shown_rows(max_rows),
                "rows_total": len(t.rows),
                **({"note": f"Only the first {max_rows} rows are shown here; the full list is attached as a PDF."}
                   if len(t.rows) > max_rows else {}),
            } for t in self.tables],
            "how_the_question_was_read": self.reading,
            "data_warnings": self.warnings,
        }

    def as_text(self, max_rows: int = 8, pdf: bool = True, table: bool = True) -> str:
        """A complete reply, written by the code that computed it. table=False leaves the list out (it was already shown)."""
        lines = list(self.headline) if self.headline else [self.title]
        for table in self.tables[:1] if table else []:
            if not table.rows or self._already_said(table):
                continue
            lines += ["", f"{table.title}:"]
            lines += ["• " + line for line in table.lines(max_rows)]
            if len(table.rows) > max_rows:
                lines.append(f"…{len(table.rows)} in all" + ("; the full list is in the PDF." if pdf else "."))
        return "\n".join(lines)

    def _already_said(self, table: "Table") -> bool:
        """A one-row list whose every value is already in the sentences above it adds nothing."""
        if len(table.rows) != 1 or not self.headline:
            return False
        said = " ".join(self.headline)
        return all(re.search(rf"(?<![\w.])(?<!\d,){re.escape(str(cell))}(?!\w|[,.]\d)", said) for cell in table.shown_rows()[0] if str(cell) != "")

    def footer(self) -> str:
        lines = []
        if self.reading:
            lines.append("How I read it: " + " ".join(self.reading))
        if self.warnings:
            lines.append("Data notes: " + " ".join(self.warnings))
        if self.sources:
            lines.append("From: " + "; ".join(self.sources))
        return "\n".join(lines)


def count(number: int, word: str) -> str:
    """'1 day', '58 days'."""
    return f"{indian(number, 0)} {word}{'' if number == 1 else 's'}"


def source(tab: str, what: str, rows: int) -> str:
    return f"{tab} ({what}, {indian(rows, 0)} row{'' if rows == 1 else 's'})"


def today_note(as_of: pd.Timestamp) -> str:
    return f"Figures are as of {day(as_of)}, the last day in the books."
