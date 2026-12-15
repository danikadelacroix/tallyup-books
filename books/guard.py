"""The number guard.

The model never does arithmetic, but it does write the final sentence. Before a reply goes out,
every figure in it must be one the query functions produced (or one the user typed). If a figure
is not, the reply is rejected and the plain computed answer is sent instead.

The other half: a reply that is all true but skips the figure the question asked for is also
rejected. Each query marks that figure as its key fact.
"""
from __future__ import annotations

import json
import re
from numbers import Real

from .core import Result

# A run of digits with optional commas and decimals, not glued to a letter (so V003 or BLR01 are skipped).
_NUMBER = re.compile(r"(?<![A-Za-z0-9.,])\d[\d,]*(?:\.\d+)?")
# "23 lakh", "1.9 crore", "45k": rounded figures the result never contains.
_ROUNDED = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?|cr|k|thousand|million|mn)\b", re.IGNORECASE)
_LIST_MARKER = re.compile(r"(?m)^\s*\d{1,2}[.)]\s")


def numbers_in(text: str) -> list[tuple[str, float]]:
    """Every figure written in a piece of text, as (text as written, value)."""
    found = []
    for match in _NUMBER.finditer(text):
        raw = match.group().rstrip(",")
        try:
            found.append((raw, round(float(raw.replace(",", "")), 2)))
        except ValueError:
            continue
    return found


def allowed_numbers(results: list[Result], question: str = "", rows_shown: int = 15) -> set[float]:
    """Figures a reply may contain: everything computed, everything shown to the model, and what the user typed."""
    allowed: set[float] = set()
    longest_table = 0
    for result in results:
        allowed |= {round(abs(n), 2) for n in result.numbers()}
        shown = json.dumps(result.for_llm(rows_shown), ensure_ascii=False, default=str) + "\n" + result.footer()
        allowed |= {abs(value) for _, value in numbers_in(shown)}
        longest_table = max([longest_table] + [min(len(t.rows), rows_shown) for t in result.tables])
    allowed |= {abs(value) for _, value in numbers_in(question)}
    # "the top 3", "these 5 vendors": a count of rows the reply chose to list from a table it was shown.
    allowed |= {float(n) for n in range(1, longest_table + 1)}
    return allowed


def check(reply: str, results: list[Result], question: str = "", rows_shown: int = 15) -> list[str]:
    """Figures in the reply that the result does not contain. An empty list means the reply is safe to send."""
    allowed = allowed_numbers(results, question, rows_shown)
    allowed_text = "\n".join(json.dumps(r.for_llm(rows_shown), ensure_ascii=False, default=str) for r in results) + question
    problems = [m.group() for m in _ROUNDED.finditer(reply) if m.group().lower() not in allowed_text.lower()]
    body = _LIST_MARKER.sub(" ", _ROUNDED.sub(" ", reply))
    for raw, value in numbers_in(body):
        if abs(value) not in allowed and raw not in problems:
            problems.append(raw)
    return problems


def left_out(reply: str, results: list[Result]) -> list[str]:
    """Key figures the reply does not state, as 'label: value'. An empty list means nothing is missing."""
    said = {abs(value) for _, value in numbers_in(reply)}
    return [f"{fact.label}: {fact.shown()}" for result in results for fact in result.facts
            if fact.key and isinstance(fact.value, Real) and fact.value and round(abs(float(fact.value)), 2) not in said]
