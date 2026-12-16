"""Money owed to us: catering invoices, and the combined 'money to chase' list."""
from __future__ import annotations

import pandas as pd

from ..clean import Books
from ..core import AskError, Fact, Result, Table, day, inr, source, span
from .common import name_list, pick_outlets


def _catering(books: Books, as_of: pd.Timestamp) -> pd.DataFrame:
    c = books.catering.copy()
    c["days_overdue"] = (as_of - c["due_date"]).dt.days.clip(lower=0)
    # The sheet's own rule (it marks a bill due on the as-of day as not due): past due = due date before as-of.
    c["past_due"] = c["balance"].where((c["balance"] > 0.005) & (c["due_date"] < as_of), 0.0)
    c["not_due"] = c["balance"].where((c["balance"] > 0.005) & (c["due_date"] >= as_of), 0.0)
    return c


def dated_after_the_books(rows: pd.DataFrame, as_of: pd.Timestamp) -> str:
    """A note for invoices raised after the as-of date but still listed in the sheet (and counted in its Summary tab)."""
    late = rows[(rows["invoice_date"] > as_of) & (rows["balance"] > 0.005)]
    if late.empty:
        return ""
    r = late.iloc[0]
    one = f"{r['invoice_no']} for {r['client']} is dated {day(r['invoice_date'])}" if len(late) == 1 else f"{len(late)} invoices are dated"
    return (f"{one}, after the books close on {day(as_of)} ({inr(late['balance'].sum())}). The event was before that and the sheet's "
            "Summary tab counts it, so it is counted here too.")


def catering_receivables(books: Books, status: str = "outstanding", client: str | None = None, outlets=None) -> Result:
    """Catering invoices clients still owe: all outstanding, only past due, or only not yet due."""
    status = (status or "outstanding").lower().replace(" ", "_")
    if status not in ("outstanding", "past_due", "overdue", "not_due", "all"):
        raise AskError("status must be one of: outstanding, past_due, not_due, all.")
    when = books.as_of
    c = _catering(books, when)
    filters = []
    chosen_outlets = pick_outlets(books, outlets)
    if chosen_outlets:
        c = c[c["outlet"].isin(chosen_outlets)]
        filters.append("billed by " + name_list(chosen_outlets))
    if client:
        hit = c["client"].str.lower().str.contains(str(client).lower().strip(), regex=False)
        if not hit.any():
            raise AskError(f"No catering client matching '{client}'. Clients: {', '.join(sorted(books.catering['client'].unique()))}.")
        c = c[hit]
        filters.append("client " + name_list(sorted(c["client"].unique()), 2))
    scope = f" ({'; '.join(filters)})" if filters else ""
    all_rows = c
    if status in ("past_due", "overdue"):
        c, what = c[c["past_due"] > 0], "past due"
    elif status == "not_due":
        c, what = c[c["not_due"] > 0], "not yet due"
    elif status == "outstanding":
        c, what = c[c["balance"] > 0.005], "outstanding"
    else:
        what = "billed"

    result = Result(tool="catering_receivables", title=f"Catering invoices {what}{scope}, as of {day(when)}",
                    params={"status": status, "client": client, "outlets": chosen_outlets})
    result.sources.append(source("Catering invoices", f"{what}{scope}", len(c)))
    if c.empty:
        result.headline = [f"No catering invoices are {what}{scope} as of {day(when)}."]
        return result

    balance, past_due, not_due = c["balance"].sum(), c["past_due"].sum(), c["not_due"].sum()
    result.facts += [
        Fact("As of", when, "date"), Fact("Invoices", len(c), "count"), Fact("Clients", c["client"].nunique(), "count"),
        Fact("Invoiced including GST", round(c["total"].sum(), 2)), Fact("Received so far", round(c["received"].sum(), 2)),
        Fact("Balance to collect", round(balance, 2), key=True), Fact("Of which past due", round(past_due, 2)),
        Fact("Of which not yet due", round(not_due, 2)),
    ]
    by_client = c.groupby("client").agg(invoices=("row", "count"), balance=("balance", "sum"), past_due=("past_due", "sum"),
                                        oldest=("due_date", "min")).reset_index().sort_values(["past_due", "balance"], ascending=False)
    top = by_client.iloc[0]
    if status == "all":
        result.headline = [f"Catering billed {inr(c['total'].sum())} across {len(c)} invoices{scope}; {inr(c['received'].sum())} received and {inr(balance)} still to collect."]
    else:
        result.headline = [f"Catering clients owe {inr(balance)} across {len(c)} invoices{scope} as of {day(when)}."]
    result.headline.append(f"{inr(past_due)} of it is past due and {inr(not_due)} is not yet due.")
    if past_due:
        result.headline.append(f"Largest past due: {top['client']} at {inr(top['past_due'])}.")
    result.tables.append(Table("By client", ["Client", "Invoices", "Balance", "Past due", "Oldest due date"],
                               ["text", "count", "inr", "inr", "date"],
                               [[r.client, int(r.invoices), round(r.balance, 2), round(r.past_due, 2), r.oldest] for r in by_client.itertuples()]))
    rows = c.sort_values("due_date")
    result.tables.append(Table("Invoices", ["Invoice no", "Client", "Outlet", "Event date", "Invoice total", "Received", "Balance", "Due date", "Days past due", "Status in sheet"],
                               ["text", "text", "text", "date", "inr", "inr", "inr", "date", "days", "text"],
                               [[r.invoice_no, r.client, r.outlet, r.event_date, r.total, r.received, r.balance, r.due_date, int(r.days_overdue) if r.balance > 0.005 else 0, r.status]
                                for r in rows.itertuples()], key=['Client', 'Invoice no', 'Balance', 'Due date', 'Days past due']))
    hidden = all_rows[(all_rows["status"] == "Part paid") & (all_rows["past_due"] > 0)]
    if len(hidden) and status != "not_due":
        result.warnings.append(f"{len(hidden)} invoices marked 'Part paid' in the sheet are also past their due date ({inr(hidden['past_due'].sum())}); they are counted as past due here.")
    result.reading.append(f"Past due means the due date is before {day(when)} and a balance remains.")
    if note := dated_after_the_books(c, when):
        result.warnings.append(note)
    if not filters and status == "outstanding":
        sheet = books.sheet_summary["open"].get("Catering receivable")
        if sheet is not None and abs(sheet - balance) < 0.011:
            result.sources.append("agrees with the Summary tab")
    return result


def money_to_chase(books: Books) -> Result:
    """Everything owed to us that is late: aggregator payouts not received or short, and catering invoices past due."""
    when = books.as_of
    p = books.payouts[(~books.payouts["pending"]) & (books.payouts["short_by"] > 0.005)].sort_values("short_by", ascending=False)
    c = _catering(books, when)
    c = c[c["past_due"] > 0].sort_values("past_due", ascending=False)
    missing = p[p["received"] == 0]
    short = p[p["received"] > 0]
    total = round(p["short_by"].sum() + c["past_due"].sum(), 2)

    result = Result(tool="money_to_chase", title=f"Money to chase, as of {day(when)}")
    result.facts += [
        Fact("Total to chase", total, key=True),
        Fact("Aggregator payouts never received", round(missing["short_by"].sum(), 2)),
        Fact("Payouts never received, count", len(missing), "count"),
        Fact("Aggregator payouts received short", round(short["short_by"].sum(), 2)),
        Fact("Payouts received short, count", len(short), "count"),
        Fact("Catering invoices past due", round(c["past_due"].sum(), 2)),
        Fact("Catering invoices past due, count", len(c), "count"),
    ]
    result.headline = [
        f"{inr(total)} is owed to you and late as of {day(when)}.",
        f"Aggregators: {len(missing)} payouts never arrived ({inr(missing['short_by'].sum())}) and {len(short)} came short ({inr(short['short_by'].sum())}).",
        f"Catering: {len(c)} invoices are past due ({inr(c['past_due'].sum())}).",
    ]
    rows, drafts = [], []
    for r in p.itertuples():
        week = span(r.period_from, r.period_to)
        what = "Payout not received" if r.received == 0 else "Payout short"
        rows.append([r.aggregator, f"{what}: {r.outlet}, week {week} ({r.settlement_id})", round(r.short_by, 2), r.payout_date,
                     int((when - r.payout_date).days), r.remarks if isinstance(r.remarks, str) else ""])
    for r in c.itertuples():
        rows.append([r.client, f"Catering invoice {r.invoice_no}, {r.outlet}, event {day(r.event_date)}", round(r.past_due, 2), r.due_date,
                     int(r.days_overdue), "Part paid" if r.received > 0 else "Nothing received"])
    rows.sort(key=lambda row: -row[2])
    result.tables.append(Table("Who owes what", ["Who", "What", "Amount", "Was due", "Days late", "Note"],
                               ["text", "text", "inr", "date", "days", "text"], rows, key=['Who', 'What', 'Amount', 'Days late']))

    for agg, group in p.groupby("aggregator"):
        lines = [f"{r.settlement_id} ({r.outlet}, {span(r.period_from, r.period_to)}): expected {inr(r.expected)}, received {inr(r.received)}, short {inr(r.short_by)}"
                 for r in group.itertuples()]
        drafts.append([agg, f"Hi {agg} team, these settlements for {books.company} are unpaid or short by {inr(group['short_by'].sum())} in total. "
                            + "; ".join(lines) + ". Please confirm the payment date or share the deduction details."])
    for client, group in c.groupby("client"):
        lines = [f"{r.invoice_no} dated {day(r.invoice_date)}, balance {inr(r.balance)}, due {day(r.due_date)}" for r in group.itertuples()]
        drafts.append([client, f"Hello, a reminder from {books.company}: {inr(group['past_due'].sum())} is past due on "
                               + "; ".join(lines) + ". Could you share the payment date?"])
    result.tables.append(Table("Ready-to-send follow-ups", ["To", "Message"], ["text", "text"], drafts))
    result.reading.append(f"Late means the payout date or invoice due date is before {day(when)}. Payouts not yet due are left out.")
    part_paid_late = int((c["status"] == "Part paid").sum())
    if part_paid_late:
        result.warnings.append(f"{part_paid_late} of the catering invoices are marked 'Part paid' in the sheet, not 'Overdue', but their due date has passed.")
    result.sources += [source("Aggregator payouts", "status Not received or Short received", len(p)),
                       source("Catering invoices", "balance above zero and due date passed", len(c))]
    return result
