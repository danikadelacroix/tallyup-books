"""Was the question that was asked the one that gets computed?

The number guard proves a reply matches the calculation. It cannot see that the calculation itself was too wide:
asked for Whitefield's October sales, a call without the outlet filter gives a correct figure for the whole chain.
So before anything runs, the names and months in the question are compared with the arguments the model chose.

- A filter that was dropped is filled in from the question.
- A filter that contradicts the question is refused, and the model is told why and tries once more.
- A short follow-up ("and in November?") keeps the filters of the question before it.

It recognises outlets, Swiggy, Zomato and the other channels, vendors, catering clients, cashiers, months, single
days, "last month" and "last week", written in English letters. It does not judge words like "overdue".
"""
from __future__ import annotations

import calendar
import datetime as dt
import difflib
import re
from dataclasses import dataclass, field

from . import tools
from .basic import _MONTHS, _outlets
from .clean import Books, normalise_vendor_name
from .core import AskError, to_date
from .queries.common import as_list, find_vendors, pick_aggregators, pick_bill_to, pick_channels, pick_outlets

_COMPARE = re.compile(r"\b(compar\w*|vs|versus|than|rank\w*|best|worst|highest|lowest|biggest|largest|most|least|others?|rest|share|average)\b")
_EXCEPT = re.compile(r"\b(except|exclud\w*|other than|apart from|besides|not including|leaving out)\b")
_WIDE = re.compile(r"\b(overall|altogether|whole company|all outlets|all the outlets|every outlet|each|across|chain|everyone|everything|all vendors)\b")
_OPEN = re.compile(r"\b(since|from|after|until|till|before|by|onwards?|between|upto|up to|se|tak)\b")
_FOLLOW_UP = re.compile(r"^\s*(and|what about|how about|aur|same for|now|also|ok and)\b")
_CHANNELS = {"swiggy": "Swiggy", "zomato": "Zomato", "dine in": "Dine-in", "takeaway": "Takeaway", "catering": "Catering"}
_COMMON_FIRST_WORDS = {"green", "royal", "amma"}       # too ordinary to mean a vendor on their own
_CARRIED = ("outlets", "channels", "aggregator", "vendor", "client", "cashier", "bill_to", "category", "start_date", "end_date")
_DEFAULT_GROUP = {"cash_upi_variance": "outlet", "petty_cash": "outlet"}


@dataclass
class Asked:
    """What a question names."""
    text: str
    outlets: list[str] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    vendors: list[str] = field(default_factory=list)
    clients: list[str] = field(default_factory=list)
    cashiers: list[str] = field(default_factory=list)
    period: tuple[dt.date, dt.date] | None = None
    months: list[tuple[int, int]] = field(default_factory=list)

    def says(self, pattern: re.Pattern) -> bool:
        return bool(pattern.search(self.text))

    @property
    def aggregators(self) -> list[str]:
        return [c for c in self.channels if c in ("Swiggy", "Zomato")]


def read(question: str, books: Books, hints: dict) -> Asked:
    text = " ".join(re.sub(r"[^\w ]", " ", re.sub(r"['’]s\b", " ", question.lower())).split())
    padded = f" {text} "
    asked = Asked(text)
    asked.outlets = _named_outlets(padded, books)
    asked.channels = [name for word, name in _CHANNELS.items() if f" {word} " in padded]
    asked.vendors = _named(f" {normalise_vendor_name(text)} ", books.vendors["vendor"], normalise_vendor_name, _COMMON_FIRST_WORDS, 6)
    asked.clients = _named(padded, books.catering["client"].unique(), lambda n: " ".join(re.sub(r"[^\w ]", " ", n.lower()).split()), set(), 5)
    asked.cashiers = [c for c in books.variance["cashier"].unique() if f" {c.lower()} " in padded]
    _read_period(asked, hints)
    return asked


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


def _read_period(asked: Asked, hints: dict) -> None:
    year, text = hints["year"], asked.text
    day_of = lambda iso: dt.date.fromisoformat(iso)
    months = [_MONTHS[w] for w in text.split() if w in _MONTHS]
    spans = [(dt.date(year, m, 1), dt.date(year, m, calendar.monthrange(year, m)[1])) for m in months]
    if re.search(r"\b(last|previous|pichh?le) (month|mahine)\b", text):
        spans.append(tuple(map(day_of, hints["last_month"])))
    if not spans and re.search(r"\blast week\b", text):
        spans.append(tuple(map(day_of, hints["last_week"])))
    if not spans:
        return
    names = "|".join(_MONTHS)
    days = re.findall(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({names})\b", text) \
        + [(d, m) for m, d in re.findall(rf"\b({names}) (\d{{1,2}})(?:st|nd|rd|th)?\b", text)]
    if len(days) == 1 and len(months) == 1 and not asked.says(_OPEN) and not re.search(r"\b(week|to)\b", text):
        try:
            spans = [(dt.date(year, _MONTHS[days[0][1]], int(days[0][0])),) * 2]
        except ValueError:
            pass
    asked.period = (min(s for s, _ in spans), max(e for _, e in spans))
    asked.months = sorted({(s.year, s.month) for s, _ in spans})


# --------------------------------------------------------------------------- checking the calls

def settle(question: str, calls: list, books: Books, hints: dict, before: list | None = None) -> tuple[list, list[str]]:
    """The calls to run, with dropped filters filled in, and a message for each call that must not run.

    `before` is the calls behind the previous answer in this chat.
    """
    asked = read(question, books, hints)
    follow_up = bool(before) and asked.says(_FOLLOW_UP)
    ready, refused = [], []
    cleaned = []
    for name, args in calls:
        try:
            cleaned.append((name, tools.clean_args(name, args) if name in tools.TOOLS else args))
        except AskError as exc:
            refused.append(str(exc))
    for i, (name, args) in enumerate(cleaned):
        others = [c for j, c in enumerate(cleaned) if j != i]
        try:
            fixed = _settle_one(asked, name, dict(args), others, books, follow_up)
            if follow_up and len(asked.text.split()) <= 5 and not asked.says(_WIDE):
                _carry_over(asked, name, fixed, before)
            if (name, fixed) not in ready:
                ready.append((name, fixed))
        except AskError as exc:
            refused.append(str(exc))
    if ready:                                                # a garbled copy of a call that also arrived intact
        refused = [r for r in refused if not r.startswith("I could not read")]
    return ready, refused


def _settle_one(asked: Asked, name: str, args: dict, others: list, books: Books, follow_up: bool) -> dict:
    if name not in tools.TOOLS or name == "data_quality":
        return args
    if name == "run_sql":
        return _settle_sql(asked, args, books)
    takes = tools.TOOLS[name][2]
    same = [a for n, a in others if n == name]
    compare, wide, except_ = asked.says(_COMPARE), asked.says(_WIDE), asked.says(_EXCEPT)
    groups = as_list(args.get("group_by")) or as_list(_DEFAULT_GROUP.get(name))

    def narrow(key: str, wanted: list[str], pick, what: str, grouped: bool, write=lambda v: v) -> None:
        """Make args[key] cover exactly what was asked, or raise."""
        if not wanted:
            return
        have = set(pick(args[key])) if args.get(key) else set()
        if not have:
            if wide or (grouped and (compare or except_)):
                return
            if except_:
                raise AskError(f"The question leaves out {' and '.join(wanted)}. Pass the {what} it does want.")
            args[key] = write(wanted)
            return
        if except_:
            if have & set(wanted) and have <= set(wanted):
                raise AskError(f"The question leaves out {' and '.join(wanted)}. Pass the {what} it does want.")
            return
        covered = have.union(*(pick(a[key]) for a in same if a.get(key)))
        if missing := [w for w in wanted if w not in covered]:
            raise AskError(f"The question is about {' and '.join(missing)}, but the call asked for {' and '.join(sorted(have))}.")
        if have - set(wanted) and not (compare or wide or grouped or follow_up):
            args[key] = write(wanted)

    # outlets
    if "outlets" in takes:
        narrow("outlets", asked.outlets, lambda v: pick_outlets(books, v), "outlets", "outlet" in groups or bool(args.get("by_outlet")))
        if args.get("outlets") == asked.outlets and len(asked.outlets) == 1 and as_list(args.get("group_by")) == ["outlet"] and not compare:
            del args["group_by"]                              # one outlet: nothing to rank it against
        if name == "sales_summary" and len(asked.outlets) > 1 and len(as_list(args.get("outlets"))) > 1 and not args.get("group_by") and not wide:
            args["group_by"] = ["outlet"]                     # two outlets named: show each, not only their sum
    elif "bill_to" in takes:
        narrow("bill_to", asked.outlets if len(asked.outlets) == 1 else [], lambda v: pick_bill_to(books, v), "location", "bill_to" in groups, lambda v: v[0])
    elif asked.outlets and not wide and not any(a.get("outlets") or a.get("bill_to") for _, a in others):
        raise AskError(f"The {name} report covers all outlets together, not {' and '.join(asked.outlets)} alone.")

    # Swiggy, Zomato and the other sales channels
    if name == "aggregator_payouts":
        if args.get("aggregator") and pick_aggregators(args["aggregator"]) == ["Swiggy", "Zomato"] and not (compare or wide or follow_up):
            del args["aggregator"]
        narrow("aggregator", asked.aggregators, pick_aggregators, "aggregator", compare, lambda v: v[0].lower() if len(v) == 1 else "both")
    elif name == "sales_summary":
        narrow("channels", asked.channels, pick_channels, "channels", "channel" in groups)
    elif name == "bank_summary" and asked.aggregators:
        category = str(args.get("category") or "").lower()
        if not category or category in ("payouts", "aggregator payouts"):
            args["category"] = f"{asked.aggregators[0].lower()}_payout" if len(asked.aggregators) == 1 else "payouts"
        elif not others and not any(a.lower() in category for a in asked.aggregators):
            raise AskError(f"The question is about {' and '.join(asked.aggregators)}, but the call asked for '{category}'.")
    elif name in ("money_to_chase", "open_balances") and asked.aggregators and not others:
        raise AskError(f"The {name} report adds everyone together, not {' and '.join(asked.aggregators)} alone. Use aggregator_payouts.")

    # one vendor, one catering client, one cashier
    if asked.vendors and "vendor" in takes:
        wanted = set().union(*(find_vendors(books, v)["vendor_id"] for v in asked.vendors))
        if not args.get("vendor"):
            if len(asked.vendors) > 1 and not wide:
                raise AskError(f"The question names {' and '.join(asked.vendors)}. Call the report once for each vendor.")
            if not wide:
                args["vendor"] = asked.vendors[0]
        elif not wanted & set(find_vendors(books, args["vendor"])["vendor_id"]):
            raise AskError(f"The question is about {' and '.join(asked.vendors)}, not '{args['vendor']}'.")
    elif asked.vendors and name in ("bank_summary", "open_balances") and not others:
        raise AskError(f"The {name} report has no figure for {' and '.join(asked.vendors)} alone. Use a report that takes a vendor.")
    if asked.clients and name == "catering_receivables" and not wide:
        if not args.get("client"):
            if len(asked.clients) > 1:
                raise AskError(f"The question names {' and '.join(asked.clients)}. Call the report once for each client.")
            args["client"] = asked.clients[0]
        elif not any(c.split()[0] in args["client"].lower() for c in asked.clients):
            raise AskError(f"The question is about {' and '.join(asked.clients)}, not '{args['client']}'.")
    elif asked.clients and name in ("money_to_chase", "open_balances") and not others:
        raise AskError(f"The {name} report adds everyone together, not {' and '.join(asked.clients)} alone. Use catering_receivables.")
    if len(asked.cashiers) == 1 and name == "cash_upi_variance" and not compare and not args.get("cashier"):
        args["cashier"] = asked.cashiers[0]

    if asked.period and "start_date" in takes:
        _settle_period(asked, name, args, same, groups, compare or wide, follow_up)
    return args


def _settle_period(asked: Asked, name: str, args: dict, same: list, groups: list, relaxed: bool, follow_up: bool) -> None:
    first, last = asked.period
    open_ended = asked.says(_OPEN)
    said = f"{first:%d %b %Y} to {last:%d %b %Y}"
    if not args.get("start_date") and not args.get("end_date"):
        if "month" in groups and relaxed:
            return                                           # 'was October the best month?' needs every month
        if open_ended and len(asked.months) == 1:
            raise AskError("The question names a period. Pass start_date and end_date for it.")
        args["start_date"], args["end_date"] = str(first), str(last)
        return
    start, end = to_date(args.get("start_date"), year=first.year), to_date(args.get("end_date"), end=True, year=first.year)
    start, end = (start.date() if start is not None else dt.date.min), (end.date() if end is not None else dt.date.max)
    if start > end:
        start, end = end, start
    ranges = [(start, end)]
    for other in same:
        if other.get("start_date") and other.get("end_date"):
            ranges.append((to_date(other["start_date"], year=first.year).date(), to_date(other["end_date"], end=True, year=first.year).date()))
    if name == "bank_summary" and len(asked.months) == 1 and first < start <= last + dt.timedelta(days=31):
        return                                               # October's salaries leave the bank in November
    touched = lambda y, m: any(s <= dt.date(y, m, calendar.monthrange(y, m)[1]) and e >= dt.date(y, m, 1) for s, e in ranges)
    reached = [touched(y, m) for y, m in asked.months]
    if not (any(reached) if relaxed or open_ended else all(reached)):
        raise AskError(f"The question is about {said}, but the call asked for {args.get('start_date')} to {args.get('end_date')}.")
    if (start < first or end > last) and not (relaxed or open_ended or "month" in groups):
        raise AskError(f"The question is about {said} only, but the call asked for {args.get('start_date')} to {args.get('end_date')}.")


def _settle_sql(asked: Asked, args: dict, books: Books) -> dict:
    """A one-off query cannot be mended, only checked: what the question names has to appear in it."""
    sql = str(args.get("sql", "")).lower()
    if asked.says(_WIDE):
        return args
    codes = dict(zip(books.outlets["outlet"], books.outlets["outlet_code"].astype(str).str.lower()))
    missing = [o for o in asked.outlets if o.lower() not in sql and codes.get(o, o.lower()) not in sql and o.lower().split()[0] not in sql]
    missing += [a for a in asked.aggregators if a.lower() not in sql]
    missing += [n for n in asked.vendors + asked.clients if n.split()[0] not in sql]
    if missing and not (asked.says(_COMPARE) and "group by" in sql):
        raise AskError(f"The question is about {' and '.join(missing)}, but the query does not filter on it.")
    if asked.months and not any(f"-{m:02d}" in sql for _, m in asked.months):
        raise AskError("The question names a period, but the query does not filter on it.")
    return args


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
        if key.rstrip("s") in groups or (key == "outlets" and args.get("by_outlet") and not earlier.get("by_outlet")):
            continue                                         # 'and by outlet?' widens on purpose
        args[key] = earlier[key]
