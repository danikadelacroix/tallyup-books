"""Swiggy and Zomato: what they paid, what they should have paid, and how that compares with sales.

Three things make "payouts vs sales" tricky, and this module handles each explicitly:
1. Settlements are weekly and cross month ends, and money arrives 3 to 4 days after the week closes.
   So the payouts that land in a month are for a different set of days than that month's sales.
2. The aggregator deducts commission, GST on commission, penalties, ads and TDS before paying.
3. Some payouts never arrive or arrive short.
"""
from __future__ import annotations

import pandas as pd

from ..clean import Books
from ..core import AskError, Fact, Result, Table, day, inr, resolve_period, source, span, to_date
from .common import name_list, pick_aggregators, pick_outlets

DEDUCTIONS = [("commission", "Commission"), ("gst_on_commission", "GST on commission"),
              ("penalties", "Penalties"), ("ads", "Ads and promotions"), ("tds", "TDS")]


def _days_text(dates) -> str:
    """'1, 8, 15, 22 and 29 Oct' for a few dates in one month, otherwise a span."""
    dates = [pd.Timestamp(d) for d in dates]
    if not dates:
        return ""
    if len({(d.year, d.month) for d in dates}) == 1 and len(dates) <= 6:
        days = [str(d.day) for d in dates]
        joined = days[0] if len(days) == 1 else ", ".join(days[:-1]) + " and " + days[-1]
        return f"{joined} {dates[0].strftime('%b')}"
    return span(dates[0], dates[-1])


def _settlements(books: Books, aggregators: list[str], outlets: list[str], start, end, basis: str) -> pd.DataFrame:
    p = books.payouts[books.payouts["aggregator"].isin(aggregators)]
    if outlets:
        p = p[p["outlet"].isin(outlets)]
    if basis == "paid_in_period":
        return p[(p["payout_date"] >= start) & (p["payout_date"] <= end)]
    return p[(p["period_to"] >= start) & (p["period_from"] <= end)]       # order weeks touching the period


def _sales(books: Books, aggregators: list[str], outlets: list[str], start, end) -> pd.DataFrame:
    s = books.sales[books.sales["channel"].isin(aggregators) & (books.sales["date"] >= start) & (books.sales["date"] <= end)]
    return s[s["outlet"].isin(outlets)] if outlets else s


def _covered_sales(books: Books, settlements: pd.DataFrame) -> pd.DataFrame:
    """POS rows for exactly the aggregator, outlet and order week of each settlement.

    Swiggy and Zomato pay on different days, so the weeks 'paid in October' are not the same for the two.
    One date range for both would count a week of sales that one of them settled in another month.
    """
    weeks = settlements[["aggregator", "outlet", "period_from", "period_to"]].drop_duplicates()
    rows = books.sales.merge(weeks, left_on=["channel", "outlet"], right_on=["aggregator", "outlet"])
    return rows[(rows["date"] >= rows["period_from"]) & (rows["date"] <= rows["period_to"])]


def _spans(ranges: dict) -> str:
    """One span if every aggregator covers the same days, otherwise 'Swiggy 28 Sep to 25 Oct 2026 and Zomato 21 Sep to 25 Oct 2026'."""
    texts = {name: span(a, b) for name, (a, b) in ranges.items() if a <= b}
    if len(set(texts.values())) <= 1:
        return next(iter(texts.values()), "")
    return " and ".join(f"{name} {text}" for name, text in texts.items())


def _by_outlet(books: Books, aggregators, outlets, start, end, settlements: pd.DataFrame) -> pd.DataFrame:
    sales = _sales(books, aggregators, outlets, start, end).groupby("outlet")["net"].sum().rename("sales")
    paid = settlements.groupby("outlet").agg(expected=("expected", "sum"), received=("received", "sum"), short_by=("short_by", "sum"))
    table = pd.concat([sales, paid], axis=1).fillna(0.0)
    table["gap"] = (table["sales"] - table["received"]).round(2)
    table["gap_pct"] = (table["gap"] / table["sales"] * 100).where(table["sales"] > 0, 0.0).round(2)
    return table.sort_values("gap", ascending=False)


def _payouts(n: int, who: str = "") -> str:
    return f"{n} {who + ' ' if who else ''}payout{'' if n == 1 else 's'}"


def _still_to_come(books: Books, aggregators: list[str], outlets: list[str], until) -> pd.DataFrame:
    """Settlements the sheet lists as not yet due, with a payout date after the books close and up to `until`."""
    p = books.payouts[books.payouts["aggregator"].isin(aggregators) & books.payouts["pending"]]
    if outlets:
        p = p[p["outlet"].isin(outlets)]
    return p[(p["payout_date"] > books.end) & (p["payout_date"] <= until)].sort_values(["payout_date", "aggregator", "outlet"])


def _expected_only(books: Books, who: str, coming: pd.DataFrame, asked: str, scope: str) -> Result:
    """The answer for a period after the books close: nothing received yet, and what the sheet says is due."""
    total = round(coming["expected"].sum(), 2)
    result = Result(tool="aggregator_payouts", title=f"{who} payouts expected, {asked}{scope}")
    result.facts += [Fact("Period asked", asked, "text"), Fact("Payouts not yet due", total, key=True),
                     Fact("Settlements not yet due", len(coming), "count")]
    result.headline = [
        f"Nothing has reached the bank for {asked} yet: the books stop on {day(books.end)}.",
        f"{_payouts(len(coming), who)} worth {inr(total)} {'is' if len(coming) == 1 else 'are'} due on "
        f"{_days_text(sorted(coming['payout_date'].unique()))}{scope}, for orders from {_spans({n: (g['period_from'].min(), g['period_to'].max()) for n, g in coming.groupby('aggregator')})}.",
    ]
    result.tables.append(Table("Payouts not yet due", ["Aggregator", "Outlet", "Order week", "Payout date", "Expected"],
                               ["text", "text", "text", "date", "inr"],
                               [[r.aggregator, r.outlet, span(r.period_from, r.period_to), r.payout_date, r.expected] for r in coming.itertuples()],
                               key=["Aggregator", "Outlet", "Expected"]))
    result.reading.append("These are the settlements the sheet marks 'Pending - not yet due'. The amount is what is expected after "
                          "commission and other charges, not money received.")
    result.sources.append(source("Aggregator payouts", f"{who}, status Pending - not yet due, payout date in {asked}{scope}", len(coming)))
    return result


def aggregator_payouts(books: Books, aggregator: str = "both", start_date: str | None = None, end_date: str | None = None,
                       basis: str = "paid_in_period", by_outlet: bool = False, outlets=None) -> Result:
    """What Swiggy / Zomato paid in a period, whether it matches sales, and where it falls short."""
    aggregators = pick_aggregators(aggregator)
    chosen_outlets = pick_outlets(books, outlets)
    basis = (basis or "paid_in_period").lower()
    if basis not in ("paid_in_period", "order_weeks"):
        raise AskError("basis must be paid_in_period or order_weeks.")
    who = " and ".join(aggregators)
    has, takes, its = ("have", "take", "their") if len(aggregators) > 1 else ("has", "takes", "its")
    scope = f", {name_list(chosen_outlets)}" if chosen_outlets else ""
    asked_until = to_date(end_date, end=True, year=books.end.year)
    coming = (_still_to_come(books, aggregators, chosen_outlets, asked_until)
              if basis == "paid_in_period" and asked_until is not None and asked_until > books.end else books.payouts.iloc[0:0])
    try:
        start, end, label, notes = resolve_period(books, start_date, end_date)
    except AskError:                                  # the whole period is after the books: say what is due then, if anything
        asked_from = to_date(start_date, year=books.end.year)
        coming = coming[coming["payout_date"] >= asked_from] if asked_from is not None and asked_from > books.end else coming.iloc[0:0]
        if len(coming):
            return _expected_only(books, who, coming, span(asked_from, asked_until), scope)
        raise
    when = f"on {label}" if start == end else f"in {label}"
    after_close = (f"After the books close on {day(books.end)}, {_payouts(len(coming))} worth {inr(coming['expected'].sum())} "
                   f"{'is' if len(coming) == 1 else 'are'} due on {_days_text(sorted(coming['payout_date'].unique()))}; not received yet.") if len(coming) else ""

    s = _settlements(books, aggregators, chosen_outlets, start, end, basis)
    result = Result(tool="aggregator_payouts", title=f"{who} payouts vs sales, {label}{scope}",
                    params={"aggregator": aggregator, "start_date": str(start.date()), "end_date": str(end.date()),
                            "basis": basis, "by_outlet": by_outlet, "outlets": chosen_outlets})
    result.reading = list(notes)
    if s.empty:
        result.headline = [f"No {who} settlements were {'paid' if basis == 'paid_in_period' else 'for orders'} {when}{scope}."]
        result.sources.append(source("Aggregator payouts", f"{who}, {label}{scope}", 0))
        if after_close:
            result.headline.append(after_close)
            result.facts.append(Fact(f"Payouts due after {day(books.end)}, up to {day(asked_until)}", round(coming["expected"].sum(), 2), key=True))
        return result

    # --- what the settlements say
    weeks = {name: (g["period_from"].min(), g["period_to"].max()) for name, g in s.groupby("aggregator")}
    order_span = _spans(weeks)
    net_order_value = s["net_order_value"].sum()
    expected, received = s["expected"].sum(), s["received"].sum()
    due = s[~s["pending"]]
    short_total = round(due["short_by"].sum(), 2)
    pending = s[s["pending"]]
    credits = int((s["received"] > 0).sum())
    credit_days = sorted(s.loc[s["received"] > 0, "payout_date"].unique())

    # --- what the POS says for the same days, and for the calendar period
    covered = _covered_sales(books, s)
    same_days = covered["net"].sum()
    period_sales = _sales(books, aggregators, chosen_outlets, start, end)
    sales_net = period_sales["net"].sum()
    one_day = pd.Timedelta(days=1)
    earlier = covered.loc[covered["date"] < start, "net"].sum()                 # sold before the period, settled by these payouts
    beyond = covered.loc[covered["date"] > end, "net"].sum()                    # sold after the period (order-weeks reading only)
    later = round(sales_net - covered.loc[(covered["date"] >= start) & (covered["date"] <= end), "net"].sum(), 2)   # sold in the period, not settled by these payouts

    paid_word = f"paid {when}" if basis == "paid_in_period" else f"for order weeks touching {label}"
    result.facts += [
        Fact("Period asked", label, "text"),
        Fact(f"{who} amount received in the bank ({paid_word})", round(received, 2), key=True),
        Fact("Bank credits", credits, "count"),
        Fact("Settlements", len(s), "count"),
        Fact("Order days these settlements cover", order_span, "text"),
        Fact(f"{who} net sales on those same order days (POS)", round(same_days, 2)),
        Fact("Net order value on the settlement statements", round(net_order_value, 2)),
    ]
    for column, title in DEDUCTIONS:
        result.facts.append(Fact(f"Less: {title}", round(s[column].sum(), 2)))
    result.facts += [
        Fact("Payout expected after deductions", round(expected, 2)),
        Fact("Short by (expected minus received, for payouts already due)", short_total),
        Fact(f"{who} net sales for {label} (POS, calendar dates)", round(sales_net, 2)),
    ]
    if len(pending):
        result.facts.append(Fact("Payouts not yet due", round(pending["expected"].sum(), 2)))
    if len(coming):
        result.facts.append(Fact(f"Payouts due after {day(books.end)}, up to {day(asked_until)}", round(coming["expected"].sum(), 2)))

    # --- the answer in sentences
    lines = []
    if basis == "paid_in_period":
        days_text = _days_text(credit_days)
        lines.append(f"{who} paid {inr(received)} into the bank {when}{scope}: {credits} credits" + (f" on {days_text}." if days_text and start != end else "."))
    else:
        lines.append(f"For order weeks touching {label}{scope} ({order_span}), {who} {has} paid {inr(received)} against {inr(expected)} expected.")

    matches_pos = abs(same_days - net_order_value) < 0.011
    lines.append(
        f"It does not equal {label} sales of {inr(sales_net)} one-to-one, because those payouts are for orders from {order_span}"
        f" and {who} {takes} {its} charges first.")
    lines.append(
        f"Like for like: net sales for {order_span} were {inr(same_days)}"
        + (" (POS and the settlement statements agree on every week)" if matches_pos else f" on the POS against {inr(net_order_value)} on the statements")
        + f". After commission {inr(s['commission'].sum())}, GST on commission {inr(s['gst_on_commission'].sum())}, penalties {inr(s['penalties'].sum())},"
          f" ads {inr(s['ads'].sum())} and TDS {inr(s['tds'].sum())}, the payout should be {inr(expected - pending['expected'].sum())}"
        + (f" (plus {inr(pending['expected'].sum())} not yet due)." if len(pending) else "."))

    problems = due[due["short_by"].abs() > 0.005].sort_values("short_by", ascending=False)
    if len(problems):
        items = []
        for r in problems.itertuples():
            week = span(r.period_from, r.period_to)
            if r.received == 0:
                items.append(f"{r.outlet}, week {week}: {inr(r.expected)} not received")
            else:
                items.append(f"{r.outlet}, week {week}: {inr(r.short_by)} short")
        lines.append(f"So it is short by {inr(short_total)}: " + "; ".join(items) + ".")
    else:
        lines.append("Every payout that was due arrived in full.")
    if after_close:
        lines.append(after_close)
    result.headline = lines

    # --- tables
    if len(problems):
        result.tables.append(Table(
            "Payouts not received or short",
            ["Aggregator", "Outlet", "Order week", "Payout date", "Expected", "Received", "Short by", "Status", "Remarks"],
            ["text", "text", "text", "date", "inr", "inr", "inr", "text", "text"],
            [[r.aggregator, r.outlet, span(r.period_from, r.period_to), r.payout_date, r.expected, r.received, r.short_by,
              r.status, r.remarks if isinstance(r.remarks, str) else ""] for r in problems.itertuples()],
            key=["Outlet", "Order week", "Short by", "Status"]))

    by = _by_outlet(books, aggregators, chosen_outlets, start, end, s)
    if by_outlet or len(by) == 1:
        result.tables.insert(0, Table(
            f"By outlet: {label} sales vs {who} payouts",
            ["Outlet", f"{who} net sales", "Payout received", "Gap", "Gap % of sales", "Short vs expected"],
            ["text", "inr", "inr", "inr", "pct", "inr"],
            [[name, round(r["sales"], 2), round(r["received"], 2), r["gap"], r["gap_pct"], round(r["short_by"], 2)] for name, r in by.iterrows()]))
        top = by.iloc[0]
        # Two different things, kept apart: the gap compares this period's sales with what was paid in it (mostly for earlier
        # orders), while the shortfall is what is missing from the payouts themselves, against what they should have been.
        lines.append(f"By outlet, {by.index[0]} has the biggest gap between {label} sales and payouts received: "
                     f"sales {inr(top['sales'])}, received {inr(top['received'])}, gap {inr(top['gap'])}."
                     + (f" Separately, its payouts are {inr(top['short_by'])} short of what {who} should have paid for the order weeks settled here."
                        if top["short_by"] > 0.005 else f" Its payouts are not short of what {who} should have paid: the gap is charges and timing."))
        result.facts += [Fact("Outlet with the biggest gap", by.index[0], "text"), Fact("Its gap", float(top["gap"])),
                         Fact("Its unexplained shortfall", round(float(top["short_by"]), 2))]
        if len(by) > 1:
            second = by.iloc[1]
            lines.append(f"Next is {by.index[1]} with a gap of {inr(second['gap'])}"
                         + (f" (its payouts are {inr(second['short_by'])} short of what was due)." if second["short_by"] > 0.005 else "."))
        # Would the other reading change the answer?
        other_basis = "order_weeks" if basis == "paid_in_period" else "paid_in_period"
        other = _by_outlet(books, aggregators, chosen_outlets, start, end, _settlements(books, aggregators, chosen_outlets, start, end, other_basis))
        if len(other) and other.index[0] != by.index[0]:
            other_words = "by order weeks touching the period instead of bank credits in it" if other_basis == "order_weeks" else "by bank credits in the period instead of order weeks"
            lines.append(f"Counted {other_words}, the biggest gap is {other.index[0]} ({inr(other.iloc[0]['gap'])}).")
            result.facts.append(Fact("Biggest gap under the other reading", f"{other.index[0]}", "text"))
            result.facts.append(Fact("Gap under the other reading", float(other.iloc[0]["gap"])))

    if len(aggregators) > 1:
        each = s.groupby("aggregator").agg(n=("row", "count"), nov=("net_order_value", "sum"), expected=("expected", "sum"),
                                           received=("received", "sum"), short_by=("short_by", "sum"))
        result.tables.append(Table("By aggregator", ["Aggregator", "Settlements", "Net order value", "Expected", "Received", "Short by"],
                                   ["text", "count", "inr", "inr", "inr", "inr"],
                                   [[name, int(r["n"]), round(r["nov"], 2), round(r["expected"], 2), round(r["received"], 2), round(r["short_by"], 2)]
                                    for name, r in each.iterrows()]))

    # --- how it was read, bridge, sources
    if basis == "paid_in_period":
        result.reading.append(f"'Paid {when}' means money that reached the bank {'on that day' if start == end else 'in those dates'}. Ask for 'order weeks' to see settlements for orders placed {when} instead.")
    else:
        result.reading.append(f"Counted settlements whose order week touches {label}, whenever the money arrived.")
    bridge = sales_net + earlier - later
    if abs(bridge + beyond - net_order_value) < 0.011 and (earlier or later or beyond):
        parts = [f"{label} sales {inr(sales_net)}"]
        if earlier:
            parts.append(f"plus {inr(earlier)} for {_spans({n: (a, min(b, start - one_day)) for n, (a, b) in weeks.items()})}")
        if later:
            parts.append(f"minus {inr(later)} for {_spans({n: (max(b + one_day, start), end) for n, (a, b) in weeks.items()})} (paid later)")
        if beyond:
            parts.append(f"plus {inr(beyond)} for {_spans({n: (max(a, end + one_day), b) for n, (a, b) in weeks.items()})}")
        result.reading.append("Timing bridge: " + ", ".join(parts) + f" = {inr(net_order_value)}.")
        result.facts += [Fact("Timing: sales before the period that were paid in it", round(earlier, 2)),
                         Fact("Timing: sales in the period paid after it", round(later, 2))]
    if not matches_pos:
        result.warnings.append("The settlement statements do not agree with the POS for these weeks.")
    not_received = int((problems["received"] == 0).sum()) if len(problems) else 0
    if not_received:
        result.warnings.append(f"{not_received} settlement{'s' if not_received > 1 else ''} marked 'Not received' ha{'ve' if not_received > 1 else 's'} no matching credit in the bank statement.")
    result.warnings.append("Settlements are listed by restaurant ID; outlets come from the ID mapping in the Outlets tab.")

    result.sources += [
        source("Aggregator payouts", f"{who}, {'payout date' if basis == 'paid_in_period' else 'order week'} in {label}{scope}", len(s)),
        source("Daily sales", f"{who} rows, {label} and {order_span}{scope}", len(period_sales)),
        source("Bank statement", f"{who} credits matched by UTR", credits),
    ]
    return result
