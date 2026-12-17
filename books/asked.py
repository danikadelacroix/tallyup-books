"""Was the question that was asked the one that gets computed?

A correct calculation can still be the wrong answer: asked for Whitefield's October sales, a call without the
outlet gives a right figure for the whole chain. So before anything runs, what the question names is read by
plain rules and compared with the arguments that were chosen (by the model, or by the keyword rules).

- What was dropped or set to something else is put right from the question: the outlet, channel, vendor,
  client, cashier, the exact dates, and overdue versus outstanding.
- What cannot be put right is refused. The model is told why and tries once more; if it is still wrong the
  reply says it was not sure and gives no figure.
- A question the books cannot answer as asked gets the reason ("November has 30 days").
- A short follow-up ("and in November?") keeps the filters of the question before it.

Each kind of name is handled on its own: "Whitefield across all channels" is still one outlet, and
"excluding Zomato" leaves out Zomato, not the outlet named before it.

It reads names, dates and a few fixed words, written in English letters. It does not understand a sentence.
"""
from __future__ import annotations

import calendar
import datetime as dt
import difflib
import logging
import re
from dataclasses import dataclass, field
from typing import NamedTuple

import pandas as pd

from . import tools
from .basic import FOLLOW_UP, MONTHS, _outlets
from .clean import Books, normalise_vendor_name
from .core import AskError, day, span, to_date
from .queries.common import CHANNELS, as_list, find_vendors, pick_aggregators, pick_bill_to, pick_channels, pick_outlets

log = logging.getLogger("books.asked")


class ForOwner(str):
    """A message written for the person asking. It is shown as it is, and the model is not asked to try again."""


class Tell(AskError):
    """Something the person asking should be told, in these words."""


class Settled(NamedTuple):
    calls: list                 # the calls to run
    refused: list               # why a call must not run (ForOwner: say this to the person asking)
    notes: dict                 # position in calls -> a line to put above that answer


_COMPARE = re.compile(r"\b(compar\w*|vs|versus|than|rank\w*|best|worst|highest|lowest|biggest|largest|smallest|most|least|top|bottom|others?|rest|share|average|against|beat)\b")
_EXCEPT = re.compile(r"\b(except|excluding|excludes?|other than|apart from|besides|not including|leaving out|without|minus|ignoring|but not)\b")
_AFTER_EXCEPT = re.compile(r"\b(for|in|at|from|during|on|by|per|this|last|since|until|till|between|with|when|where|which|what|how|is|are|was|were|do|did)\b")
_FOLLOW_UP = FOLLOW_UP
_HOW_MANY = r"( of)?( the| our)?( \d+| two| three| four| five| six| seven| eight)? "
_EVERY = {      # the question wants all of this kind, so a name of this kind in it is not a filter
    "outlets": re.compile(r"\b(all|every|each|across|per|by|other)" + _HOW_MANY + r"(outlets?|branch(es)?|stores?|locations?)\b"
                          r"|\boutlet ?wise\b|\b(whole|entire) (company|chain|business)\b|\b(company|chain) ?wide\b|\bacross the (company|chain)\b"),
    "channels": re.compile(r"\b(all|every|each|across|per|by|other)" + _HOW_MANY + r"channels?\b|\bchannel ?wise\b|\bchannel mix\b"),
    "vendors": re.compile(r"\b(all|every|each|across|per|by|other)" + _HOW_MANY + r"(vendors?|suppliers?)\b|\bvendor ?wise\b"),
    "clients": re.compile(r"\b(all|every|each|across|per|by|other)" + _HOW_MANY + r"(clients?|customers?)\b"),
    "cashiers": re.compile(r"\b(all|every|each|across|per|by|other)" + _HOW_MANY + r"cashiers?\b"),
}
_WHICH = {kind: re.compile(r"\b(which|what)" + _HOW_MANY + nouns + r"\b") for kind, nouns in {          # every one, unless some are named
    "outlets": "(outlets?|branch(es)?|stores?|locations?)", "channels": "channels?", "vendors": "(vendors?|suppliers?)",
    "clients": "(clients?|customers?)", "cashiers": "cashiers?"}.items()}
_WHOLE = re.compile(r"\b(overall|altogether|in total|in all|chain|company|everyone|everything|all of them|all together)\b")     # in a follow-up: drop the filter
_EVERY_MONTH = re.compile(r"\b(all|every|each|per|by|which|what|across|best|worst|highest|lowest|other)" + _HOW_MANY + r"months?\b"
                          r"|\bmonth ?wise\b|\bmonthly\b|\bmonth on month\b|\btrends?\b|\b(whole|entire|full) period\b|\ball the data\b|\bso far\b|\bto date\b")
_PART_OF = re.compile(r"\b(first|last|next|second|third|fourth|final) (\d+ |few |ten |seven |two |three |four |five )?(days?|weeks?|half|fortnight|weekend)\b"
                      r"|\b(weekends?|weekdays?|fortnight)\b|\bweek \d\b|\b(early|mid|middle of|late|start of|beginning of|end of|week of|week ending|week starting|week beginning)\b")
_FIXED_PART = re.compile(r"\b(first|last|second|third|fourth|final) (\d+ |few |ten |seven |two |three |four |five )?(days?|weeks?|half|fortnight)\b")
_ANOTHER_PERIOD = re.compile(r"\b(previous|prior|preceding|earlier) (month|week|day|period)\b|\b(month|week|day) (before|earlier|prior)\b|\busual\w*\b|\bnormal\w*\b|\btypical\w*\b"
                             r"|\b(grow|grew|grown|growth|growing|change|changed|increase\w*|decrease\w*|rise|rose|risen|fall(?! due)|fell|fallen|drop\w*|declin\w*|improv\w*|up from|down from)\b")
_THAN = re.compile(r"\b(than|vs|versus|compar\w*|against|beat)\b")
_OPEN = r"(since|from|starting from|starting|after|until|till|upto|up to|through|before)"
_LATE = re.compile(r"\b(overdue|over due|late|past due|pastdue|delayed|on time|behind)\b")
_UNPAID = re.compile(r"\b(outstanding|unpaid|not paid|haven t paid|havent paid|have not paid|yet to pay|owe|owed|pending)\b")
_BOTH = re.compile(r"\b(outstanding|unpaid|total|altogether|in all)\b")       # with 'overdue': the wider figure is wanted too
_OWED = re.compile(r"\b(owe|owed|owing|outstanding|unpaid|overdue|payables?|dues)\b")
_BOUGHT = re.compile(r"\b(buy|bought|purchas\w*|spen[dt]\w*|ordered|billed|invoiced|(bills?|invoices?) (raised|dated|from|in|of|for))\b")
_NOT_DUE = re.compile(r"\bnot (yet )?due\b")
_DUE_SOON = re.compile(r"\b(due soon|coming due|fall(ing)? due|due (this|next) week|due in the next|due within|next (\d+) days|upcoming)\b")
_ALL_BILLS = re.compile(r"\b(all outstanding|everything we owe|everyone we owe|clear everything|every (bill|vendor|supplier)"
                        r"|all (of )?(the |our )?(vendor |supplier )?(bills|dues|payables|vendors|suppliers))\b")
_BANK = {"rent": r"\brent\b", "salary": r"\b(salary|salaries|payroll|wages)\b", "electricity": r"\b(electricity|power bill|bescom)\b", "gst": r"\bgst\b"}
_CHANNEL_WORDS = {"swiggy": "Swiggy", "zomato": "Zomato", "dinein": "Dine-in", "takeaway": "Takeaway", "catering": "Catering"}
_COMMON_FIRST_WORDS = {"green", "royal", "amma"}       # too ordinary to mean a vendor on their own
_NOT_A_PLACE = {"which", "what", "each", "every", "best", "worst", "that", "this", "other", "same", "single", "compare", "show", "list", "least", "most",
                "last", "first", "present", "once", "risk", "hand", "stake", "night", "lunch", "dinner", "noon", "month", "year", "week", "quarter",
                "closing", "cost", "source", "peak", "home", "work", "time", "times", "total", "sales", "second", "third", "biggest", "busiest", "largest",
                "smallest", "highest", "lowest", "diwali", "deepavali", "christmas", "dussehra", "dasara", "pongal", "ugadi", "navratri", "onam", "weekends"}
_CARRIED = ("outlets", "channels", "aggregator", "vendor", "client", "cashier", "bill_to", "category", "start_date", "end_date")
_DEFAULT_GROUP = {"cash_upi_variance": "outlet", "petty_cash": "outlet"}
_AS_OF = ("vendor_payables", "cash_after_paying", "catering_receivables", "open_balances", "money_to_chase")     # balances on the last day, no dates


@dataclass
class Asked:
    """What a question names."""
    text: str
    outlets: list[str] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    vendors: list[str] = field(default_factory=list)
    clients: list[str] = field(default_factory=list)
    cashiers: list[str] = field(default_factory=list)
    bank: list[str] = field(default_factory=list)                       # rent, salary, electricity, gst
    left_out: dict[str, list[str]] = field(default_factory=dict)        # what "excluding ..." names, by kind
    period: tuple[dt.date, dt.date] | None = None
    exact: bool = False                                                 # the question fixes both ends of the period
    part: bool = False                                                  # "first week of October": some part of what is named
    each: list[tuple[dt.date, dt.date]] = field(default_factory=list)   # several whole months, when that is what is named
    months: list[tuple[int, int]] = field(default_factory=list)
    problem: str = ""                                                   # why the books cannot answer this as asked

    def says(self, pattern: re.Pattern) -> bool:
        return bool(pattern.search(self.text))

    def every(self, kind: str) -> bool:
        return self.says(_EVERY[kind]) or (self.says(_WHICH[kind]) and not getattr(self, kind))

    @property
    def aggregators(self) -> list[str]:
        return [c for c in self.channels if c in ("Swiggy", "Zomato")]


def _plain(text: str) -> str:
    text = re.sub(r"['’]s\b", " ", text.lower())
    text = " ".join(re.sub(r"[^\w ]", " ", text).split())
    return re.sub(r"\btake away\b", "takeaway", re.sub(r"\bdine in\b", "dinein", text))


def read(question: str, books: Books, hints: dict) -> Asked:
    text = _plain(question)
    asked = Asked(text)
    found = _names(f" {text} ", books)
    leaving = _EXCEPT.search(text)
    if leaving:                                   # the names right after "excluding" are left out, not asked for
        tail = re.sub(r"^(\s*(for|of|the|our)\b)+", " ", text[leaving.end():])
        stop = _AFTER_EXCEPT.search(tail)
        out = _names(f" {tail[:stop.start()] if stop else tail} ", books)
        asked.left_out = {kind: names for kind, names in out.items() if names}
        found = {kind: [n for n in names if n not in out[kind]] for kind, names in found.items()}
    asked.outlets, asked.channels, asked.vendors = found["outlets"], found["channels"], found["vendors"]
    asked.clients, asked.cashiers = found["clients"], found["cashiers"]
    asked.bank = [word for word, pattern in _BANK.items() if re.search(pattern, text)]
    asked.problem = _unknown_place(question, books)
    _read_period(asked, question, hints)
    return asked


def _names(padded: str, books: Books) -> dict[str, list[str]]:
    return {
        "outlets": _named_outlets(padded, books),
        "channels": [name for word, name in _CHANNEL_WORDS.items() if f" {word} " in padded],
        "vendors": _named(f" {normalise_vendor_name(padded)} ", books.vendors["vendor"], normalise_vendor_name, _COMMON_FIRST_WORDS, 6),
        "clients": _named(padded, books.catering["client"].unique(), lambda n: " ".join(re.sub(r"[^\w ]", " ", n.lower()).split()), set(), 5),
        "cashiers": [c for c in books.variance["cashier"].unique() if f" {c.lower()} " in padded],
    }


def _named_outlets(padded: str, books: Books) -> list[str]:
    found = _outlets(padded, books.outlet_names)
    sells = books.outlets[books.outlets["sells"]]
    found += [n for code, n in zip(sells["outlet_code"], sells["outlet"]) if f" {str(code).lower()} " in padded]
    if re.search(r" jp (?!nagar)", padded):
        found.append("JP Nagar")
    for word in padded.split():                              # 'Kormangala', 'Whitefeild'
        if len(word) >= 7:
            close = difflib.get_close_matches(word, [n.lower() for n in books.outlet_names], n=1, cutoff=0.85)
            found += [n for n in books.outlet_names if close and n.lower() == close[0]]
    return list(dict.fromkeys(found))


def _named(padded: str, names, plain, too_common: set, shortest: int) -> list[str]:
    """Names in the question, each as the longest beginning of a name that appears: 'amma meat', 'ashirwad'."""
    found = set()
    for name in names:
        words = plain(name).split()
        for n in range(len(words), 0, -1):
            if n == 1 and (len(words[0]) < shortest or words[0] in too_common):
                break
            if f" {' '.join(words[:n])} " in padded:
                found.add(" ".join(words[:n]))
                break
    return sorted(f for f in found if not any(o != f and o.startswith(f + " ") for o in found))


def _unknown_place(question: str, books: Books) -> str:
    """'Sales at Marathahalli', 'the Marathahalli outlet': a place written like a name that is not in the books."""
    known = set(MONTHS) | {"may", "ck", "swiggy", "zomato"} | {d.lower() for d in calendar.day_name}
    for names in (books.outlet_names, books.outlets["outlet_code"], books.vendors["vendor"], books.catering["client"].unique(),
                  books.variance["cashier"].unique(), books.bills["bill_to"].unique(), [books.company], CHANNELS):
        for name in names:
            known |= set(re.findall(r"[a-z0-9]+", str(name).lower()))
    name = r"((?:[A-Z][a-z']{3,})(?:\s+[A-Z][a-z']+)?)"
    places = re.findall(rf"\b[Aa]t\s+(?:the\s+|our\s+)?{name}", question) + re.findall(rf"(?<=[a-z,] ){name}\s+(?:outlet|branch|store)\b", question)
    for place in places:
        words = re.findall(r"[a-z0-9]+", place.lower())
        if not words or any(w in known or w in _NOT_A_PLACE for w in words) or _named_outlets(f" {' '.join(words)} ", books):
            continue
        return f"I don't know an outlet called '{place}'. The outlets are: {', '.join(books.outlet_names)}."
    return ""


# --------------------------------------------------------------------------- the period a question names

def _read_period(asked: Asked, question: str, hints: dict) -> None:
    """Dates are read by rule, never left to the model: a whole month, one day, a range, 'since October', 'last week'."""
    books_start, books_end = dt.date.fromisoformat(hints["start"]), dt.date.fromisoformat(hints["end"])
    spans: list[tuple[dt.date, dt.date]] = []
    kinds: list[str] = []

    def a_day(year: int, month: int, number: int, shown: str) -> None:
        try:
            spans.append((dt.date(year, month, number),) * 2)
            kinds.append("day")
        except ValueError:
            if not asked.problem:
                days = calendar.monthrange(year, month)[1] if 1 <= month <= 12 else 0
                name = calendar.month_name[month] if days else ""
                asked.problem = f"{name} has {days} days, so there is no {number} {name}." if days else f"I could not read '{shown}' as a date."

    raw = question.lower()
    for m in re.finditer(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b", raw):                      # 2026-10-01
        a_day(int(m[1]), int(m[2]), int(m[3]), m[0])
    raw = re.sub(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b", " adate ", raw)
    for m in re.finditer(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](20\d\d)\b", raw):             # 01/10/2026, day first
        a_day(int(m[3]), int(m[2]), int(m[1]), m[0])
    raw = re.sub(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](20\d\d)\b", " adate ", raw)
    raw = re.sub(r"(₹|\brs\.?|\binr)\s*[\d,.]+", " ", raw)                               # an amount is not a day of the month
    raw = re.sub(r"\b\d[\d,.]*\s*(%|percent\b|lakhs?\b|lacs?\b|crores?\b|cr\b|k\b)", " ", raw)
    raw = re.sub(r"(?<=\d)\s*[-–—]\s*(?=\d)", " to ", raw)                               # 1-7 October
    raw = re.sub(r"\b([a-z]{3,9})\s*['’-]\s*(\d\d)\b(?![/.-])", r"\1 20\2", raw)               # Oct'26, Oct-26
    when = " ".join(re.sub(r"[^\w ]", " ", raw).split())
    if re.search(r"\bmay\b", when) and not re.search(r"\b(in|for|of|during|since|from|till|until|to|and|\d{1,2}(st|nd|rd|th)?) may\b|\bmay (20\d\d|\d{1,2})\b", when):
        when = re.sub(r"\bmay\b", " ", when)                                            # 'may I know': not the month

    month = "(" + "|".join(sorted(MONTHS | {"may": 5}, key=len, reverse=True)) + ")"
    number, to, year = r"(\d{1,2})(?:st|nd|rd|th)?", r"(?:to|till|until|through|and)", r"(?: (20\d\d))?"
    table = MONTHS | {"may": 5}
    written = {int(y) for y in re.findall(r"\b(20\d\d)\b", when)}
    the_year = written.pop() if len(written) == 1 else hints["year"]
    year_of = lambda text: int(text) if text else the_year
    opened = re.search(rf"\b{_OPEN} (?:the )?(?:start of |beginning of |end of )?(?:{number}(?: of)? {month}\b|{month}\b|adate|today|yesterday|last (?:month|week))", when)

    def take(pattern: str, each) -> None:
        nonlocal when
        for m in re.finditer(pattern, when):
            each(m)
        when = re.sub(pattern, " ", when)

    take(rf"\b{number} {to} {number}(?: of)? {month}\b{year}",                           # 1 to 7 October
         lambda m: [a_day(year_of(m[4]), table[m[3]], int(d), m[0]) for d in (m[1], m[2])])
    take(rf"\b{month} {number} {to} {number}\b(?! {month}\b){year}",                     # October 1 to 7
         lambda m: [a_day(year_of(m[5]), table[m[1]], int(d), m[0]) for d in (m[2], m[3])])
    take(rf"(?<!week )\b{number}(?: of)? {month}\b{year}", lambda m: a_day(year_of(m[3]), table[m[2]], int(m[1]), m[0]))       # 24 October
    take(rf"\b{month} {number}\b{year}", lambda m: a_day(year_of(m[3]), table[m[1]], int(m[2]), m[0]))               # October 24

    def a_month(m) -> None:
        y, n = year_of(m[2]), table[m[1]]
        spans.append((dt.date(y, n, 1), dt.date(y, n, calendar.monthrange(y, n)[1])))
        kinds.append("month")
    take(rf"\b{month}\b{year}", a_month)

    one_day = dt.timedelta(days=1)
    as_dates = lambda pair: (dt.date.fromisoformat(pair[0]), dt.date.fromisoformat(pair[1]))
    another = bool(_ANOTHER_PERIOD.search(when))             # "the month before", "than usual": a period that is not named
    named_month = bool(spans)                                # 'the last week of October' is part of October, not last week
    if re.search(r"\b(last|previous|this|pichh?le) (month|mahine)\b", when) and not (spans and another):
        spans.append(as_dates(hints["last_month"]))
        kinds.append("month")
    lately = re.search(r"\blast (\d{1,3}) days\b", when)
    if re.search(r"\b(last|previous) week\b", when) and not spans:
        spans.append(as_dates(hints["last_week"]))
        kinds.append("range")
    elif lately and not named_month:
        spans.append((books_end - dt.timedelta(days=int(lately[1]) - 1), books_end))
        kinds.append("range")
    if re.search(r"\btoday\b", when):
        spans.append((books_end, books_end))
        kinds.append("day")
    if re.search(r"\byesterday\b", when):
        spans.append((books_end - one_day, books_end - one_day))
        kinds.append("day")
    if not named_month:
        when = re.sub(r"\b(last|previous|this) (month|week)\b|\blast \d{1,3} days\b", " ", when)

    if not spans:
        if written - {hints["year"]} or (the_year != hints["year"]):                    # a year the books do not cover, on its own
            asked.period, asked.exact = (dt.date(the_year, 1, 1), dt.date(the_year, 12, 31)), True
        return
    low, high = min(s for s, _ in spans), max(e for _, e in spans)
    comparing_names = any(len(names) > 1 for names in (asked.outlets, asked.channels, asked.vendors, asked.clients, asked.cashiers)) \
        or any(asked.every(kind) for kind in _EVERY)
    another = another or (bool(_THAN.search(when)) and not comparing_names)
    asked.part = bool(_PART_OF.search(when))
    if len(spans) == 1:
        first, last = spans[0]
        if opened or re.search(r"\bonwards?\b", when):
            word = opened[1] if opened else "since"
            if word in ("since", "from", "starting", "starting from"):
                low, high = first, max(books_end, first)
            elif word == "after":
                low = last + one_day
                high = max(books_end, low)
            elif word == "before":
                high = first - one_day
                low = min(books_start, high)
            else:
                low, high = min(books_start, last), last
            asked.exact, asked.part = True, False
        elif kinds[0] == "range":
            asked.exact = True
        elif kinds[0] == "day":
            asked.exact = not asked.part
            if asked.part:                                   # 'the week of 10 October': some days around it
                low, high = first - dt.timedelta(days=6), first + dt.timedelta(days=6)
        else:
            asked.exact = not (asked.part or another or _EVERY_MONTH.search(when))
            fixed = _fixed_part(when, first, last) if asked.part and not another else None
            if fixed:                                        # 'first week of October' is 1 to 7 October
                (low, high), asked.exact, asked.part = fixed, True, False
    elif all(kind == "month" for kind in kinds):
        asked.each = sorted(set(spans))
        asked.exact = not (_EVERY_MONTH.search(when) or asked.part)
    else:
        asked.exact, asked.part = True, False               # two ends were given
    asked.period = (low, high)
    months, cursor = [], dt.date(low.year, low.month, 1)
    while cursor <= high and len(months) < 36:
        months.append((cursor.year, cursor.month))
        cursor = (cursor + dt.timedelta(days=32)).replace(day=1)
    asked.months = months if asked.exact and not asked.each else sorted({(d.year, d.month) for s in spans for d in s})


def _fixed_part(when: str, first: dt.date, last: dt.date) -> tuple[dt.date, dt.date] | None:
    """The part of a month that has one plain reading: its first week is days 1 to 7, its second half starts on the 16th."""
    found = list(_FIXED_PART.finditer(when))
    if len(found) != 1 or len(_PART_OF.findall(when)) != 1:
        return None
    which, count, unit = found[0][1], (found[0][2] or "").strip(), found[0][3]
    day_of = lambda n: first.replace(day=min(n, last.day))
    if unit.startswith("week") and not count:
        nth = {"first": 0, "second": 1, "third": 2, "fourth": 3}.get(which)
        return (day_of(7 * nth + 1), day_of(7 * nth + 7)) if nth is not None else (last - dt.timedelta(days=6), last)
    if unit == "half" and not count:
        return (first, day_of(15)) if which == "first" else (day_of(16), last) if which in ("second", "last") else None
    if unit.startswith("day") and count.isdigit() and 0 < int(count) <= last.day and which in ("first", "last"):
        return (first, day_of(int(count))) if which == "first" else (last - dt.timedelta(days=int(count) - 1), last)
    return None


# --------------------------------------------------------------------------- checking the calls

def settle(question: str, calls: list, books: Books, hints: dict, before: list | None = None) -> Settled:
    """The calls to run, put right from the question where that is possible, and a message for each one that must not run.

    `before` is the calls behind the previous answer in this chat.
    """
    try:
        return _settle(question, calls, books, hints, before)
    except Exception:                               # a slip in these rules must never become a wrong figure or a crash
        log.exception("the question could not be checked")
        return Settled([], ["The question could not be checked against the call."], {})


def _settle(question: str, calls: list, books: Books, hints: dict, before: list | None) -> Settled:
    asked = read(question, books, hints)
    if asked.problem:
        return Settled([], [ForOwner(asked.problem)], {})
    if not calls and asked.period and asked.exact and (asked.period[0] > books.end.date() or asked.period[1] < books.start.date()):
        # nothing was chosen to run and the period is outside the books: say so in the code's words
        return Settled([], [ForOwner(f"The books only cover {day(books.start)} to {day(books.end)}, so there is nothing for {span(*asked.period)}.")], {})
    follow_up = bool(before) and asked.says(_FOLLOW_UP)
    ready, refused, notes = [], [], {}
    cleaned = []
    for name, args in calls:
        try:
            cleaned.append((name, tools.clean_args(name, args) if name in tools.TOOLS else args))
        except AskError as exc:
            refused.append(str(exc))
    cleaned = [_right_report(asked, name, args, len(cleaned)) for name, args in cleaned]
    for i, (name, args) in enumerate(cleaned):
        others = [c for j, c in enumerate(cleaned) if j != i]
        try:
            said: list[str] = []
            fixed = _settle_one(asked, name, dict(args), others, books, follow_up, said)
            if follow_up and len(asked.text.split()) <= 5:
                _carry_over(asked, name, fixed, before)
            if (name, fixed) not in ready:
                ready.append((name, fixed))
                if said:
                    notes[len(ready) - 1] = " ".join(said)
        except Tell as exc:
            refused.append(ForOwner(str(exc)))
        except AskError as exc:
            refused.append(str(exc))
        except Exception:
            log.exception("could not check %s with %s", name, args)
            refused.append(f"The arguments of {name} could not be read.")
    ready = _every_bank_type(asked, ready)
    if ready:                                                # a garbled copy of a call that also arrived intact
        refused = [r for r in refused if not r.startswith("I could not read")]
    return Settled(ready, refused, notes)


def _right_report(asked: Asked, name: str, args: dict, calls: int) -> tuple[str, dict]:
    """A report that plainly answers a different question gives way to the one that answers this one."""
    if name == "purchases_summary" and asked.says(_OWED) and not asked.says(_BOUGHT):
        # 'what did we owe vendors in October?' is about a balance, not about what was bought that month
        return "vendor_payables", {key: args[key] for key in ("vendor", "category", "bill_to") if key in args}
    if name in ("money_to_chase", "open_balances") and calls == 1 and not args:
        if len(asked.clients) == 1 and not asked.aggregators and not asked.every("clients"):
            return "catering_receivables", {}
        if len(asked.aggregators) == 1 and not asked.clients:
            return "aggregator_payouts", {}
    return name, args


def _settle_one(asked: Asked, name: str, args: dict, others: list, books: Books, follow_up: bool, said: list[str]) -> dict:
    if name not in tools.TOOLS or name == "data_quality":
        return args
    if name == "run_sql":
        return _settle_sql(asked, args, books)
    takes = tools.TOOLS[name][2]
    same = [a for n, a in others if n == name]
    compare = asked.says(_COMPARE)
    groups = as_list(args.get("group_by")) or as_list(_DEFAULT_GROUP.get(name))

    def narrow(key: str, kind: str, pick, grouped: bool, everything: list[str] | None = None, write=lambda v: v) -> None:
        """Make args[key] cover what the question names of this kind, and nothing it leaves out."""
        wanted, left_out, every = getattr(asked, kind), asked.left_out.get(kind, []), asked.every(kind)

        def chosen() -> list[str]:
            try:
                return list(pick(args[key])) if args.get(key) else []
            except AskError as exc:                          # a name the books do not have
                if wanted or left_out:
                    return []                                # the question names a real one: use that instead
                raise Tell(str(exc)) from None
        have = chosen()
        if left_out:
            if everything is None:
                raise AskError(f"The {name} report cannot leave out {' and '.join(left_out)}.")
            kept = [x for x in have if x not in left_out] or [x for x in (wanted or everything) if x not in left_out]
            if not kept:
                raise AskError(f"The question leaves out {' and '.join(left_out)}. Pass the {kind} it does want.")
            args[key] = write(kept)
            return
        if not wanted:
            return
        if not have:
            if every or (grouped and compare):
                return
            args[key] = write(wanted)
            return
        covered = set(have).union(*(pick(a[key]) for a in same if a.get(key)))
        missing = [w for w in wanted if w not in covered]
        if missing:
            if same:
                raise AskError(f"The question is about {' and '.join(missing)}, but the calls asked for {' and '.join(sorted(covered))}.")
            args[key] = write(sorted(set(have) | set(wanted)) if compare or every else wanted)
        elif set(have) - set(wanted) and not (compare or every or grouped or follow_up):
            args[key] = write(wanted)

    # outlets
    if "outlets" in takes:
        narrow("outlets", "outlets", lambda v: pick_outlets(books, v), "outlet" in groups or bool(args.get("by_outlet")), list(books.outlet_names))
        named_one = len(asked.outlets) == 1 and as_list(args.get("outlets")) == asked.outlets
        if named_one and as_list(args.get("group_by")) == ["outlet"] and not compare:
            del args["group_by"]                              # one outlet: nothing to rank it against
        if name == "sales_summary" and len(as_list(args.get("outlets"))) > 1 and len(asked.outlets) > 1 and not args.get("group_by"):
            args["group_by"] = ["outlet"]                     # two outlets named: show each, not only their sum
    elif "bill_to" in takes:
        if asked.left_out.get("outlets"):
            raise AskError(f"The {name} report cannot leave out {' and '.join(asked.left_out['outlets'])}.")
        if len(asked.outlets) == 1:
            narrow("bill_to", "outlets", lambda v: pick_bill_to(books, v), "bill_to" in groups, None, lambda v: v[0])
    elif (asked.outlets or asked.left_out.get("outlets")) and not asked.every("outlets") and not any(a.get("outlets") or a.get("bill_to") for _, a in others):
        raise AskError(f"The {name} report covers all outlets together, not {' and '.join(asked.outlets or asked.left_out['outlets'])} alone.")

    # Swiggy, Zomato and the other sales channels
    if name == "aggregator_payouts":
        if args.get("aggregator") and pick_aggregators(args["aggregator"]) == ["Swiggy", "Zomato"] and not (compare or follow_up):
            del args["aggregator"]                            # "both" is what the model sends when it leaves the choice open
        one_or_both = lambda v: v[0].lower() if len(v) == 1 else "both"
        wanted, left_out = asked.aggregators, [c for c in asked.left_out.get("channels", []) if c in ("Swiggy", "Zomato")]
        have = pick_aggregators(args["aggregator"]) if args.get("aggregator") else []
        if left_out:
            kept = [a for a in ("Swiggy", "Zomato") if a not in left_out]
            if not kept:
                raise AskError("The question leaves out both Swiggy and Zomato.")
            args["aggregator"] = one_or_both(kept)
        elif wanted and not (have and compare and set(wanted) <= set(have)):
            if set(have) != set(wanted) and not (same and set(wanted) <= set(have).union(*(pick_aggregators(a["aggregator"]) for a in same if a.get("aggregator")))):
                args["aggregator"] = one_or_both(wanted)
    elif name == "sales_summary":
        narrow("channels", "channels", pick_channels, "channel" in groups, list(CHANNELS))
    elif name == "bank_summary" and asked.aggregators:
        category = str(args.get("category") or "").lower()
        if not category or category in ("payouts", "aggregator payouts") or not any(a.lower() in category for a in asked.aggregators):
            args["category"] = f"{asked.aggregators[0].lower()}_payout" if len(asked.aggregators) == 1 else "payouts"
    elif name in ("money_to_chase", "open_balances") and asked.aggregators and not others:
        raise AskError(f"The {name} report adds everyone together, not {' and '.join(asked.aggregators)} alone. Use aggregator_payouts.")

    # one vendor, one catering client, one cashier
    if asked.left_out.get("vendors") and "vendor" in takes or asked.left_out.get("clients") and name == "catering_receivables":
        raise AskError(f"The {name} report cannot leave a name out.")
    if asked.vendors and "vendor" in takes and not asked.every("vendors"):
        wanted = set().union(*(find_vendors(books, v)["vendor_id"] for v in asked.vendors))
        if len(asked.vendors) > 1 and not same:
            raise AskError(f"The question names {' and '.join(asked.vendors)}. Call the report once for each vendor.")
        try:
            right = bool(args.get("vendor")) and bool(wanted & set(find_vendors(books, args["vendor"])["vendor_id"]))
        except AskError:
            right = False
        if not right:
            if len(asked.vendors) > 1:
                raise AskError(f"The question is about {' and '.join(asked.vendors)}, not '{args.get('vendor')}'.")
            args["vendor"] = asked.vendors[0]
    elif asked.vendors and name in ("bank_summary", "open_balances") and not others:
        raise AskError(f"The {name} report has no figure for {' and '.join(asked.vendors)} alone. Use a report that takes a vendor.")
    if asked.clients and name == "catering_receivables" and not asked.every("clients"):
        if len(asked.clients) > 1 and not same:
            raise AskError(f"The question names {' and '.join(asked.clients)}. Call the report once for each client.")
        if not args.get("client") or not any(c.split()[0] in str(args["client"]).lower() for c in asked.clients):
            if len(asked.clients) > 1:
                raise AskError(f"The question is about {' and '.join(asked.clients)}, not '{args.get('client')}'.")
            args["client"] = asked.clients[0]
    elif asked.clients and name in ("money_to_chase", "open_balances") and not others:
        raise AskError(f"The {name} report adds everyone together, not {' and '.join(asked.clients)} alone. Use catering_receivables.")
    if len(asked.cashiers) == 1 and name == "cash_upi_variance" and not compare and not asked.every("cashiers"):
        args["cashier"] = asked.cashiers[0]

    _settle_status(asked, name, args)
    if asked.period and "start_date" in takes:
        _settle_period(asked, name, args, same, groups, takes)
    elif asked.period and name in _AS_OF and asked.period[1] < books.end.date():
        said.append(f"The books hold these balances as they stood on {day(books.as_of)} only. "
                    f"This is the position on that date, not as it was in {span(*asked.period)}.")
    return args


def _settle_status(asked: Asked, name: str, args: dict) -> None:
    """Overdue is not the same as outstanding: the word in the question decides, not the report's default."""
    not_due = asked.says(_NOT_DUE)
    late = asked.says(_LATE) and not not_due and not re.search(r"\bnot (overdue|late)\b", asked.text)
    unpaid, only_late = asked.says(_UNPAID), late and not asked.says(_BOTH)
    if name == "vendor_payables":
        status = args.get("status") or "outstanding"
        soon = _DUE_SOON.search(asked.text)
        if soon and not asked.period and not late:
            args["status"] = "due_soon"
            if soon.group(4) and not args.get("due_within_days"):
                args["due_within_days"] = int(soon.group(4))
        elif not_due:
            args["status"] = "not_yet_due"
        elif only_late and status == "outstanding":
            args["status"] = "overdue"
        elif unpaid and not late and status == "overdue":
            args.pop("status")
    elif name == "catering_receivables":
        status = args.get("status") or "outstanding"
        if not_due:
            args["status"] = "not_due"
        elif only_late and status == "outstanding":
            args["status"] = "past_due"
        elif unpaid and not late and status == "past_due":
            args.pop("status")
    elif name == "cash_after_paying":
        pay, everything = args.get("pay") or "overdue", asked.says(_ALL_BILLS)
        if late and not everything and pay == "all_outstanding":
            args["pay"] = "overdue"
        elif everything and not late and pay == "overdue":
            args["pay"] = "all_outstanding"


def _settle_period(asked: Asked, name: str, args: dict, same: list, groups: list, takes: dict) -> None:
    first, last = asked.period
    said = span(first, last)

    def dates(a: dict) -> tuple[dt.date, dt.date] | None:
        if not (a.get("start_date") or a.get("end_date")):
            return None
        start, end = to_date(a.get("start_date"), year=first.year), to_date(a.get("end_date"), end=True, year=first.year)
        start, end = (start.date() if start is not None else dt.date.min), (end.date() if end is not None else dt.date.max)
        return min(start, end), max(start, end)

    def readable(a: dict):
        try:
            return dates(a)
        except AskError:
            return None
    others = [r for r in map(readable, same) if r]
    if asked.exact:
        mine = readable(args)
        month_after = mine and first < mine[0] <= last + dt.timedelta(days=31)
        if name == "bank_summary" and month_after and len(asked.months) == 1 and asked.bank and set(asked.bank) <= {"salary", "gst"} and re.search(r"\bfor\b", asked.text):
            return                                           # October's salaries leave the bank in November
        if mine == (first, last) or (mine in asked.each and all(m in [mine, *others] for m in asked.each)):
            return
        args["start_date"], args["end_date"] = str(first), str(last)
        if asked.each and "group_by" in takes and not args.get("group_by") and "month" in str(takes["group_by"]):
            args["group_by"] = ["month"] if takes["group_by"]["type"] == "array" else "month"       # several months named: show each
        return
    mine = dates(args)
    if mine is None:
        if asked.part and not {"month", "week", "day"} & set(groups):
            raise AskError(f"The question is about part of {said}. Pass start_date and end_date for that part.")
        return                                               # 'was October the best month?' needs every month
    touched = lambda y, m: any(s <= dt.date(y, m, calendar.monthrange(y, m)[1]) and e >= dt.date(y, m, 1) for s, e in [mine, *others])
    if not all(touched(y, m) for y, m in asked.months):
        raise AskError(f"The question is about {said}, but the call asked for {args.get('start_date')} to {args.get('end_date')}.")
    whole = mine[0] <= first and mine[1] >= last
    if asked.part and (mine[0] < first or mine[1] > last or (whole and asked.says(_FIXED_PART) and not {"week", "day"} & set(groups))):
        raise AskError(f"The question is about part of {said}, but the call asked for {args.get('start_date')} to {args.get('end_date')}. "
                       "Pass the first and last day of that part.")


def _settle_sql(asked: Asked, args: dict, books: Books) -> dict:
    """A one-off query cannot be mended, only checked: what the question names has to appear in it."""
    sql = str(args.get("sql", "")).lower()
    codes = dict(zip(books.outlets["outlet"], books.outlets["outlet_code"].astype(str).str.lower()))
    missing = [] if asked.every("outlets") else \
        [o for o in asked.outlets if o.lower() not in sql and codes.get(o, o.lower()) not in sql and o.lower().split()[0] not in sql]
    missing += [] if asked.every("channels") else [a for a in asked.aggregators if a.lower() not in sql]
    missing += [] if asked.every("vendors") or asked.every("clients") else [n for n in asked.vendors + asked.clients if n.split()[0] not in sql]
    if missing and not (asked.says(_COMPARE) and "group by" in sql):
        raise AskError(f"The question is about {' and '.join(missing)}, but the query does not filter on it.")
    if asked.months and asked.exact and not any(f"-{m:02d}" in sql for _, m in asked.months):
        raise AskError("The question names a period, but the query does not filter on it.")
    return args


def _every_bank_type(asked: Asked, ready: list) -> list:
    """'Rent and salaries in October' is two questions of the bank: each type the question names gets its own call."""
    bank = [i for i, (name, _) in enumerate(ready) if name == "bank_summary"]
    if not asked.bank or not bank or asked.aggregators:
        return ready
    word_of = lambda a: next((w for w, pattern in _BANK.items() if a.get("category") and re.search(pattern, str(a["category"]).lower())), None)
    missing = [w for w in asked.bank if w not in {word_of(ready[i][1]) for i in bank}]
    for i in bank:
        args = ready[i][1]
        if missing and (not args.get("category") or (word_of(args) and word_of(args) not in asked.bank)):
            args["category"] = missing.pop(0)                # none given, or one the question did not ask about
    for word in missing[:3]:
        ready.append(("bank_summary", {**ready[bank[0]][1], "category": word}))
    return [call for n, call in enumerate(ready) if call not in ready[:n]]


def _carry_over(asked: Asked, name: str, args: dict, before: list) -> None:
    """'And in November?' after a question about Whitefield is still about Whitefield."""
    earlier = next((a for n, a in reversed(before) if n == name), None)
    if not earlier:
        return
    groups = as_list(args.get("group_by"))
    has_dates = args.get("start_date") or args.get("end_date")
    for key in _CARRIED:
        if key in args or key not in earlier or (key.endswith("_date") and has_dates):
            continue
        kind = key if key in _EVERY else {"aggregator": "channels", "vendor": "vendors", "client": "clients", "cashier": "cashiers", "bill_to": "outlets"}.get(key)
        if key.rstrip("s") in groups or (key == "outlets" and args.get("by_outlet") and not earlier.get("by_outlet")) or (kind and asked.every(kind)) \
                or (not key.endswith("_date") and asked.says(_WHOLE)):
            continue                                         # 'and by outlet?', 'and for all outlets?' widen on purpose
        args[key] = earlier[key]
