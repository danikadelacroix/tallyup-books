"""The number guard.

The model never does arithmetic, but it does write the final sentence. Before a reply goes out it is
checked against what the query functions computed, and a reply that fails is written again once or
replaced by the plain computed answer. The checks, in the order they run:

1. Every figure exists in the result. A figure the user typed does not count as proof.
2. A figure is the right kind: a rupee amount must be a computed rupee amount, a percentage a computed
   percentage, "31 vendors" a computed count of vendors.
3. Names match: an outlet, Swiggy, Zomato or a month named in the reply must be in the result.
4. A figure stays with its row: in a clause that names a row of a table (an outlet, a vendor, a month),
   a figure from that table must come from the named row. The same holds for two results side by side.
5. A negative figure keeps its sign or a word like "short" or "down"; an estimate is called an estimate.
6. The figure the question asks for is there (each query marks it as its key fact).

What it cannot do is understand meaning: a correct figure described with the wrong word still passes.
"""
from __future__ import annotations

import json
import re
from numbers import Real

from .core import Result

# A run of digits with optional commas and decimals, not glued to a letter (so V003 or BLR01 are skipped).
_NUMBER = re.compile(r"(?<![A-Za-z0-9.,])\d[\d,]*(?:\.\d+)?")
_CURRENCY_WORD = re.compile(r"(?<![A-Za-z])(?:Rs\.?|INR|Rupees)\s*(?=[-−]?\s*\d)", re.IGNORECASE)
# "23 lakh", "1.9 crore", "45k", "2 करोड़": rounded figures the result never contains.
_BIG = r"lakhs?|lacs?|crores?|crs?|million|mn|billion|bn|thousands?|hazaa?r|लाख|करोड़|करोड|हज़ार|हजार"
_ROUNDED = re.compile(rf"\d[\d,]*(?:\.\d+)?\s*(?:{_BIG}|k)(?!\w)", re.IGNORECASE)
_BIG_WORD = re.compile(rf"(?<!\w)(?:{_BIG})(?!\w)", re.IGNORECASE)
_LIST_MARKER = re.compile(r"(?m)^\s*(?:1[0-5]|[1-9])[.)]\s")
# "the top 3", "these 5 vendors", "the 3 largest": how many rows the reply chose to list, not a figure from the books.
_LIST_SIZE = re.compile(r"\b(?:top|first|last|these|following|bottom)\s+(\d{1,2})\b|\b(\d{1,2})\s+(?:largest|biggest|oldest|highest|lowest|smallest|main)\b",
                        re.IGNORECASE)
_PERCENT = re.compile(r"\s*(?:%|percent\b|per cent\b|प्रतिशत|फीसदी)", re.IGNORECASE)
_UNITS = ["vendor", "supplier", "bill", "invoice", "outlet", "settlement", "payout", "credit", "client", "order", "cashier", "entr"]
_UNIT = re.compile(r"\s+(vendors?|suppliers?|bills?|invoices?|outlets?|settlements?|payouts?|credits?|clients?|orders?|cashiers?|entries|entry)\b",
                   re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?।])\s+|\n+")
_JOIN = re.compile(r"\s+(?:and|but|while|whereas|और|aur)\s+|\s*;\s*", re.IGNORECASE)
_DOWN = re.compile(r"(?i)\b(?:down|short|shortage|shortfall|less|lower|fell|fall|fallen|drop|dropped|decline|declined|decrease|decreased|below|"
                   r"deficit|minus|negative|missing|under|behind|kam|ghat\w*|gir\w*)\b|कम|घट|गिर")
_ROUGH = re.compile(r"(?i)\b(?:estimat\w*|about|approx\w*|around|roughly|expected|likely|usual\w*|typical\w*|lagbhag|kareeb|karib|andaz\w*|anuma\w*)\b|लगभग|करीब|अनुमान")
_NOTHING = re.compile(r"(?i)\b(?:no|not|nothing|none|nil|zero|never|yet|nahi|nahin)\b|n't\b|नहीं|शून्य")
_MONTHS = {"jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "jun": 6, "june": 6,
           "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
           "nov": 11, "november": 11, "dec": 12, "december": 12}        # 'may' is left out: it is also an ordinary word
_MONTH_NAMES = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
AGGREGATORS = ("Swiggy", "Zomato")


def _plain_currency(text: str) -> str:
    """'Rs. 500' and 'INR500' written the way the results write money, so they are read as figures too."""
    return _CURRENCY_WORD.sub("₹", text)


def numbers_in(text: str) -> list[tuple[str, float]]:
    """Every figure written in a piece of text, as (text as written, value)."""
    return [(raw, value) for raw, value, _, _ in _mentions(text)]


def _mentions(text: str) -> list[tuple[str, float, int, int]]:
    found = []
    for match in _NUMBER.finditer(text):
        raw = match.group().rstrip(",")
        try:
            found.append((raw, round(float(raw.replace(",", "")), 2), match.start(), match.start() + len(raw)))
        except ValueError:
            continue
    return found


def _value(v) -> float | None:
    return round(float(v), 2) if isinstance(v, Real) and not isinstance(v, bool) and v == v else None


def _shown(result: Result, rows_shown: int) -> str:
    return json.dumps(result.for_llm(rows_shown), ensure_ascii=False, default=str) + "\n" + result.footer()


def _cells(result: Result):
    """Every number a result holds, as (value, kind, where, estimate, in a table row), where = a fact's label or a column's heading."""
    for fact in result.facts:
        if (v := _value(fact.value)) is not None:
            yield v, fact.kind, fact.label, fact.estimate, False
    for table in result.tables:
        for row in table.rows:
            for value, kind, column in zip(row, table.kinds, table.columns):
                if kind != "text" and (v := _value(value)) is not None:
                    yield v, kind, column, False, True


def allowed_numbers(results: list[Result], question: str = "", rows_shown: int = 15, also: str = "") -> set[float]:
    """Figures a reply may contain: everything computed and everything shown to the model.

    From the question only small numbers and years are taken (a day, a count, 2026). An amount the user typed
    is not proof of anything: 'did we cross 30 lakh?' must not make 'yes, 30 lakh' pass.
    """
    allowed: set[float] = set()
    for result in results:
        allowed |= {round(abs(n), 2) for n in result.numbers()}
        allowed |= {abs(value) for _, value in numbers_in(_shown(result, rows_shown))}
    allowed |= {abs(value) for _, value in numbers_in(also)}
    allowed |= {abs(value) for _, value in numbers_in(question) if value <= 366 or 1900 <= value <= 2100}
    return allowed


def _by_kind(results: list[Result], rows_shown: int) -> dict:
    """Which computed figures are rupee amounts, which are percentages, which count what, which are only ever negative."""
    money, percent, estimates, firm, negative, positive = set(), set(), set(), set(), set(), set()
    counts: dict[str, set[float]] = {unit: set() for unit in _UNITS}           # totals: "Vendors: 31", "across 39 bills"
    row_counts: dict[str, set[float]] = {unit: set() for unit in _UNITS}       # one row's count: a vendor's 2 bills
    open_kind = False                                   # a one-off query returns plain numbers: their kind is not known
    for result in results:
        open_kind = open_kind or result.tool == "run_sql"
        for value, kind, where, estimate, in_row in _cells(result):
            if "absolute" not in where.lower():          # a helper fact that repeats a negative figure without its sign
                (negative if value < 0 else positive).add(abs(value))
            (estimates if estimate else firm).add(abs(value))
            if kind == "inr":
                money.add(abs(value))
            elif kind == "pct":
                percent.add(abs(value))
            elif kind in ("count", "num"):
                for unit in _UNITS:
                    if re.match(rf"{unit}\w*(?![\w-])", where.strip(), re.IGNORECASE):
                        (row_counts if in_row else counts)[unit].add(abs(value))
        text = _shown(result, rows_shown)
        for raw, value, start, end in _mentions(text):
            if "₹" in text[max(0, start - 2):start]:
                money.add(abs(value))
                (negative if "-" in text[max(0, start - 2):start] else positive).add(abs(value))
            if _PERCENT.match(text, end):
                percent.add(abs(value))
            if unit := _UNIT.match(text, end):
                counts[_stem(unit.group(1))].add(abs(value))
    return {"money": money, "percent": percent, "counts": counts, "row_counts": row_counts, "open": open_kind,
            "estimates": estimates - firm, "negative": negative - positive}


def _stem(word: str) -> str:
    word = word.lower()
    return next(unit for unit in _UNITS if word.startswith(unit))


def _finder(name: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.IGNORECASE)


def _months(text: str) -> set[int]:
    found = {_MONTHS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in _MONTHS}
    return found | {int(m) for m in re.findall(r"\b\d{4}-(\d{2})-\d{2}\b", text) if 1 <= int(m) <= 12}


def _row_names(name: str) -> list[str]:
    """How a reply may refer to a table row: its name, and for a month row like 'Oct 2026' also 'October' and 'Oct'."""
    names = [name]
    month = re.fullmatch(r"([A-Za-z]{3,9})\s+\d{4}", name.strip())
    if month and month[1].lower() in _MONTHS:
        names += [_MONTH_NAMES[_MONTHS[month[1].lower()]], month[1][:3]]
    return names


def _groups(results: list[Result], names: tuple[str, ...]) -> list[tuple[dict[str, set[float]], list[tuple[str, set[float]]]]]:
    """Sets of figures that belong to a name: each table's rows, and each result when two are answered side by side.

    Each group comes with every row of its result as (the row's text, its figures): the same name can head a row in
    one table (a client's total) and sit inside a row of another (one of that client's invoices). Both are its figures.
    """
    groups = []
    for result in results:
        every_row, tables = [], []
        for table in result.tables:
            rows: dict[str, set[float]] = {}
            for row in table.rows:
                figures = {abs(v) for value, kind in zip(row, table.kinds) if kind != "text" and (v := _value(value)) is not None}
                every_row.append((" | ".join(str(v) for v, kind in zip(row, table.kinds) if kind == "text"), figures))
                if table.kinds[0] == "text":
                    for name in _row_names(str(row[0])):
                        if len(name) >= 3:
                            rows.setdefault(name, set()).update(figures)
            if rows:
                tables.append(rows)
        groups += [(rows, every_row) for rows in tables]
    if len(results) > 1:                                 # 'Zomato paid X and Swiggy paid Y': X must come from the Zomato result
        subjects = [{n for n in (*names, *AGGREGATORS) if _finder(n).search(r.title)} for r in results]
        shared = set.intersection(*subjects)
        by_subject: dict[str, set[float]] = {}
        for result, mine in zip(results, subjects):
            for name in mine - shared:
                by_subject.setdefault(name, set()).update(abs(cell[0]) for cell in _cells(result))
        if len(by_subject) > 1:
            groups.append((by_subject, []))
    return groups


def totals_of(results: list[Result], name: str) -> set[float]:
    """Sales totals of the tables where this name is one of several rows."""
    totals = set()
    for result in (r for r in results if r.tool == "sales_summary"):
        for table in result.tables:
            if len(table.rows) > 1 and any(str(row[0]) == name for row in table.rows):
                for i, kind in enumerate(table.kinds):
                    if kind == "inr":
                        totals.add(round(abs(sum(row[i] for row in table.rows if _value(row[i]) is not None)), 2))
    return totals


def _clauses(text: str) -> list[str]:
    """Sentences, cut again at 'and' or ';' when each side carries its own figure."""
    out = []
    for sentence in _SENTENCE.split(text):
        start = 0
        for join in _JOIN.finditer(sentence):
            if re.search(r"\d", sentence[start:join.start()]) and re.search(r"\d", sentence[join.end():]):
                out.append(sentence[start:join.start()])
                start = join.end()
        out.append(sentence[start:])
    return [c for c in out if c.strip()]


def check(reply: str, results: list[Result], question: str = "", rows_shown: int = 15, also: str = "",
          names: tuple[str, ...] = ()) -> list[str]:
    """What is wrong with a reply, each as a short phrase. An empty list means it is safe to send.

    `also` is text written by the code (an error message) whose figures are allowed; `names` are the outlet names.
    """
    reply = _plain_currency(reply)
    allowed = allowed_numbers(results, question, rows_shown, also) | {float(len(names))}
    kinds = _by_kind(results, rows_shown)
    shown = "\n".join(_shown(r, rows_shown) + "\n" + r.free_text() + "\n" + json.dumps(r.params, default=str) for r in results) + "\n" + also
    longest_table = max([0] + [min(len(t.rows), rows_shown) for r in results for t in r.tables])
    problems: list[str] = []

    def flag(text: str) -> None:
        if text not in problems:
            problems.append(text)

    # 1. rounded amounts and magnitude words the result never uses
    for match in _ROUNDED.finditer(reply):
        if match.group().lower() not in shown.lower():
            flag(match.group())
    body = _ROUNDED.sub(" ", reply)
    for match in _BIG_WORD.finditer(body):
        if match.group().lower() not in shown.lower():
            flag(f"'{match.group()}' (amounts must be copied in full)")
    body = _LIST_MARKER.sub(" ", body)
    body = _LIST_SIZE.sub(lambda m: " " if int(m.group(1) or m.group(2)) <= max(longest_table, 1) else m.group(), body)

    # 3. names that are not in the result
    for name in (*names, *AGGREGATORS):
        if _finder(name).search(body) and not _finder(name).search(shown):
            flag(f"{name} (the result has nothing for {name})")
    for month in sorted(_months(body) - _months(shown)):
        flag(f"{_MONTH_NAMES[month]} (the result is not for that month)")

    groups = _groups(results, names)
    for clause in _clauses(body):
        named = [(group, [n for n in group if _finder(n).search(clause)], rows) for group, rows in groups]
        for raw, value, start, end in _mentions(clause):
            value = abs(value)
            before = clause[max(0, start - 3):start]
            is_money, is_percent, unit = "₹" in before, bool(_PERCENT.match(clause, end)), _UNIT.match(clause, end)
            # 1 and 2. the figure exists, and is the kind of figure the reply says it is
            if value not in allowed:
                flag(raw)
                continue
            if not kinds["open"]:
                if is_money and value not in kinds["money"]:
                    flag(f"₹{raw} (not a rupee amount in the result)")
                    continue
                if is_percent and value not in kinds["percent"]:
                    flag(f"{raw}% (not a percentage in the result)")
                    continue
                if unit and not is_money:
                    stem = _stem(unit.group(1))
                    totals, per_row = kinds["counts"][stem] | ({float(len(names))} if stem == "outlet" else set()), kinds["row_counts"][stem]
                    # one row's count ("2 bills") only fits a clause that names a row; otherwise it must be the total
                    counted = totals | (per_row if not totals or any(mentioned for _, mentioned, _ in named) else set())
                    if counted and value not in counted:
                        flag(f"{raw} {unit.group(1)} (not a count of {unit.group(1)} in the result)")
                        continue
            # 4. a figure from a table stays with the row the clause names
            if is_money or is_percent or value >= 1000 or value != int(value):
                for group, mentioned, rows in named:
                    if not mentioned or value not in set().union(*group.values()) or any(value in group[n] for n in mentioned):
                        continue
                    if not any(value in figures and _finder(n).search(text) for n in mentioned for text, figures in rows):
                        flag(f"{raw} (not the figure for {' or '.join(mentioned)})")
                for group, mentioned, rows in named:
                    if len(mentioned) == 1 and not any(abs(v) in group[mentioned[0]] for _, v, _, _ in _mentions(clause)) \
                            and value in totals_of(results, mentioned[0]):
                        flag(f"{raw} (the total of all rows, not the figure for {mentioned[0]})")
            # 5. signs and estimates
            if value in kinds["negative"] and not re.search(r"[-−]", before) and not _DOWN.search(clause):
                flag(f"{raw} (it is negative in the result: say short, down or minus)")
            if value in kinds["estimates"] and not _ROUGH.search(clause):
                flag(f"{raw} (it is an estimate: say so)")
    return problems


def left_out(reply: str, results: list[Result]) -> list[str]:
    """Key figures the reply does not state, as 'label: value'. An empty list means nothing is missing."""
    said = {abs(value) for _, value in numbers_in(_plain_currency(reply))}
    missing = []
    for result in results:
        for fact in result.facts:
            if not fact.key or (value := _value(fact.value)) is None:
                continue
            stated = abs(value) in said if value else (0.0 in said or bool(_NOTHING.search(reply)))    # a key figure of zero: "nothing", "not yet"
            if not stated:
                missing.append(f"{fact.label}: {fact.shown()}")
    return missing


def unbacked(reply: str, allowed_text: str = "") -> list[str]:
    """For a reply with no computed result behind it: any figure, currency sign or amount word in it."""
    reply = _plain_currency(reply)
    allowed = {abs(value) for _, value in numbers_in(allowed_text)}
    found = [raw for raw, value in numbers_in(reply) if abs(value) not in allowed]
    found += [m.group() for m in _BIG_WORD.finditer(reply)]
    if "₹" in reply or re.search(r"(?i)\brupees?\b", reply):
        found.append("an amount in rupees")
    return found
