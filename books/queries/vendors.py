"""Vendor questions: what we owe, what is overdue, what paying it does to cash, what we bought."""
from __future__ import annotations

import pandas as pd

from ..clean import Books
from ..core import span, AskError, Fact, Result, Table, count, day, inr, resolve_period, source, to_date
from .common import find_vendors, name_list, pick_bill_to

BUCKETS = ["Not yet due", "1-30 days", "31-60 days", "61-90 days", "90+ days"]


def aged_bills(books: Books, as_of: pd.Timestamp) -> pd.DataFrame:
    """Every purchase bill with its age on `as_of`, using the Vendor payables tab's rule.

    A bill is overdue only when its due date is before `as_of`; a bill due on that
    day itself is "Not yet due".
    """
    bills = books.bills.copy()
    bills["days_overdue"] = (as_of - bills["due_date"]).dt.days.clip(lower=0)

    def bucket(days: int) -> str:
        if days <= 0:
            return "Not yet due"
        if days <= 30:
            return "1-30 days"
        if days <= 60:
            return "31-60 days"
        if days <= 90:
            return "61-90 days"
        return "90+ days"

    bills["bucket"] = bills["days_overdue"].map(bucket)
    bills["overdue"] = bills["balance"].where(bills["days_overdue"] > 0, 0.0)
    bills["not_yet_due"] = bills["balance"].where(bills["days_overdue"] == 0, 0.0)
    return bills


def _as_of(books: Books, as_of, warnings: list[str]) -> pd.Timestamp:
    when = to_date(as_of) or books.as_of
    if when > books.as_of:
        warnings.append(f"Payments made after {day(books.as_of)} are not in the books, so balances are as recorded then; only the ageing is moved to {day(when)}.")
    return when


def _filter_bills(books: Books, bills: pd.DataFrame, vendor, category, bill_to, reading: list[str], warnings: list[str]):
    filters = []
    if vendor:
        matches = find_vendors(books, vendor)
        bills = bills[bills["vendor_id"].isin(matches["vendor_id"])]
        if len(matches) > 1:
            warnings.append(f"'{vendor}' matches {len(matches)} vendors ({name_list(matches['vendor'].tolist(), 5)}); all are included.")
        filters.append("vendor " + name_list(matches["vendor"].tolist(), 2))
    if category:
        wanted = str(category).lower().strip()
        known = [c for c in sorted(books.bills["category"].unique()) if wanted in c.lower()]
        if not known:
            raise AskError(f"There is no purchase category like '{category}'. Categories: {', '.join(sorted(books.bills['category'].unique()))}.")
        bills = bills[bills["category"].isin(known)]
        filters.append("category " + name_list(known, 2))
    if bill_to:
        places = pick_bill_to(books, bill_to)
        bills = bills[bills["bill_to"].isin(places)]
        filters.append("billed to " + name_list(places, 2))
    return bills, filters


def _vendor_table(bills: pd.DataFrame, order: str) -> Table:
    grouped = bills.groupby(["vendor_id", "vendor"]).agg(
        bills=("row", "count"), outstanding=("balance", "sum"), overdue=("overdue", "sum"),
        not_yet_due=("not_yet_due", "sum"), oldest_due=("due_date", "min"), days=("days_overdue", "max")).reset_index()
    by = {"overdue": ["overdue", "outstanding"], "oldest": ["days", "overdue"], "outstanding": ["outstanding", "overdue"]}[order]
    grouped = grouped.sort_values(by, ascending=False)
    rows = [[r.vendor, int(r.bills), round(r.outstanding, 2), round(r.overdue, 2), round(r.not_yet_due, 2),
             r.oldest_due, int(r.days)] for r in grouped.itertuples()]
    return Table("By vendor", ["Vendor", "Bills", "Outstanding", "Overdue", "Not yet due", "Oldest due date", "Days overdue"],
                 ["text", "count", "inr", "inr", "inr", "date", "days"], rows, key=['Vendor', 'Outstanding', 'Overdue', 'Days overdue'])


def vendor_payables(books: Books, status: str = "outstanding", vendor: str | None = None, category: str | None = None,
                    bill_to: str | None = None, as_of: str | None = None, due_within_days: int | None = None,
                    sort_by: str = "amount") -> Result:
    """What we owe vendors: all unpaid, only overdue, only not yet due, or falling due soon."""
    status = (status or "outstanding").lower().replace(" ", "_")
    if status not in ("outstanding", "overdue", "not_yet_due", "due_soon"):
        raise AskError("status must be one of: outstanding, overdue, not_yet_due, due_soon.")
    reading, warnings = [], []
    when = _as_of(books, as_of, warnings)
    bills = aged_bills(books, when)
    open_bills = bills[bills["balance"] > 0.005]
    open_bills, filters = _filter_bills(books, open_bills, vendor, category, bill_to, reading, warnings)

    if status == "overdue":
        chosen = open_bills[open_bills["days_overdue"] > 0]
        what = "overdue"
    elif status == "not_yet_due":
        chosen = open_bills[open_bills["days_overdue"] == 0]
        what = "not yet due"
    elif status == "due_soon":
        window = 7 if due_within_days is None else max(0, int(due_within_days))
        until = when + pd.Timedelta(days=window)
        chosen = open_bills[(open_bills["due_date"] >= when) & (open_bills["due_date"] <= until)]
        what = f"falling due between {day(when)} and {day(until)}"
    else:
        chosen = open_bills
        what = "unpaid"

    scope = f" ({'; '.join(filters)})" if filters else ""
    result = Result(tool="vendor_payables", title=f"Vendor bills {what}{scope}, as of {day(when)}",
                    params={"status": status, "vendor": vendor, "category": category, "bill_to": bill_to,
                            "as_of": str(when.date()), "due_within_days": due_within_days})
    result.reading, result.warnings = reading, warnings
    result.sources.append(source("Purchase invoices", f"balance due above zero, {what}{scope}", len(chosen)))

    if chosen.empty:
        result.headline = [f"No vendor bills are {what}{scope} as of {day(when)}."]
        return result

    vendors_n, bills_n = chosen["vendor_id"].nunique(), len(chosen)
    outstanding, overdue, not_due = chosen["balance"].sum(), chosen["overdue"].sum(), chosen["not_yet_due"].sum()
    order = "oldest" if sort_by == "oldest" else ("overdue" if status == "overdue" else "outstanding")
    table = _vendor_table(chosen, order)
    result.tables.append(table)
    by_amount = table if order != "oldest" else _vendor_table(chosen, "overdue" if status == "overdue" else "outstanding")
    top = [f"{r[0]} {inr(r[3] if status == 'overdue' else r[2])}" for r in by_amount.rows[:3]]      # 'Largest' is by amount, however the list is sorted

    result.facts += [
        Fact("As of", when, "date"),
        Fact("Vendors", vendors_n, "count"),
        Fact("Bills", bills_n, "count"),
        Fact("Total outstanding on these bills", round(outstanding, 2), key=True),
        Fact("Of which overdue", round(overdue, 2)),
        Fact("Of which not yet due", round(not_due, 2)),
    ]
    for bucket in BUCKETS[1:]:
        amount = chosen.loc[chosen["bucket"] == bucket, "balance"].sum()
        if amount:
            result.facts.append(Fact(f"Overdue {bucket}", round(amount, 2)))

    if status == "overdue":
        oldest_days = int(chosen["days_overdue"].max())
        oldest_names = " and ".join(sorted(chosen.loc[chosen["days_overdue"] == oldest_days, "vendor"].unique())[:3])
        result.facts.append(Fact("Oldest overdue bill", f"{oldest_names}, {oldest_days} days late", "text"))
        result.facts.append(Fact("Oldest overdue, days late", oldest_days, "days"))
        result.headline = [
            f"{count(vendors_n, 'vendor')} {'is' if vendors_n == 1 else 'are'} overdue for {inr(overdue)} across {count(bills_n, 'bill')} as of {day(when)}{scope}.",
            f"Largest: {'; '.join(top)}.",
            f"Oldest: {oldest_names}, {oldest_days} days late.",
        ]
        reading.append(f"Overdue means the due date is before {day(when)}; a bill due on that day counts as not yet due, as in the Vendor payables tab.")
    elif status == "outstanding":
        result.headline = [
            f"You owe {count(vendors_n, 'vendor')} {inr(outstanding)} across {count(bills_n, 'bill')} as of {day(when)}{scope}.",
            f"{inr(overdue)} of it is overdue and {inr(not_due)} is not yet due.",
            f"Largest: {'; '.join(top)}.",
        ]
        reading.append("'Not paid' means any bill with a balance left, including part-paid bills.")
    else:
        result.headline = [f"{count(vendors_n, 'vendor')} {'has' if vendors_n == 1 else 'have'} {inr(outstanding)} {what} across {count(bills_n, 'bill')}{scope}.",
                           f"Largest: {'; '.join(top)}."]

    if order == "oldest":
        result.headline.append("The list below is sorted with the longest overdue first.")
    part_paid = int((chosen["paid"] > 0).sum())
    if part_paid:
        warnings.append(f"{part_paid} of these bills are part-paid; only the balance is counted.")
    due_today = open_bills[open_bills["due_date"] == when]
    if status in ("outstanding", "overdue") and len(due_today):
        one = len(due_today) == 1
        warnings.append(f"{count(len(due_today), 'bill')} worth {inr(due_today['balance'].sum())} {'falls' if one else 'fall'} due on {day(when)} itself "
                        f"and {'is' if one else 'are'} counted as not yet due.")
    misspelt = int((chosen["name_on_bill"].astype(str).str.strip() != chosen["vendor"]).sum())
    if misspelt:
        warnings.append(f"On {misspelt} of these bills the vendor's name is written differently from the vendor master; they are matched on Vendor ID.")

    if chosen["vendor_id"].nunique() == 1 or bills_n <= 6:
        rows = [[r.invoice_no, r.vendor, r.invoice_date, r.bill_to, r.total, r.paid, r.balance, r.due_date, int(r.days_overdue)]
                for r in chosen.sort_values("due_date").itertuples()]
        result.tables.append(Table("Bills", ["Invoice no", "Vendor", "Invoice date", "Billed to", "Invoice total", "Paid", "Balance", "Due date", "Days overdue"],
                                   ["text", "text", "date", "text", "inr", "inr", "inr", "date", "days"], rows, key=['Vendor', 'Invoice no', 'Balance', 'Due date', 'Days overdue']))

    if not filters and when == books.as_of and status == "outstanding":
        sheet_total = float(books.sheet_payables.loc[books.sheet_payables["vendor_id"] == "Total", "outstanding"].iloc[0])
        if abs(sheet_total - outstanding) < 0.011:
            result.sources.append("agrees with the Vendor payables tab total")
    return result


def cash_after_paying(books: Books, pay: str = "overdue", vendor: str | None = None, category: str | None = None,
                      bill_to: str | None = None) -> Result:
    """What the bank balance becomes if we pay vendor bills now: only overdue, everything unpaid, or overdue plus the next 7 days."""
    pay = (pay or "overdue").lower().replace(" ", "_")
    if pay not in ("overdue", "all_outstanding", "overdue_and_next_7_days"):
        raise AskError("pay must be one of: overdue, all_outstanding, overdue_and_next_7_days.")
    reading, warnings = [], []
    when = books.as_of
    bills = aged_bills(books, when)
    open_bills = bills[bills["balance"] > 0.005]
    open_bills, filters = _filter_bills(books, open_bills, vendor, category, bill_to, reading, warnings)
    if pay == "overdue":
        chosen, what = open_bills[open_bills["days_overdue"] > 0], "overdue"
    elif pay == "all_outstanding":
        chosen, what = open_bills, "unpaid"
    else:
        until = when + pd.Timedelta(days=7)
        chosen, what = open_bills[open_bills["due_date"] <= until], f"overdue or due by {day(until)}"

    scope = f" ({'; '.join(filters)})" if filters else ""
    amount = round(chosen["balance"].sum(), 2)
    balance = float(books.bank["balance"].iloc[-1])
    balance_date = books.bank["date"].iloc[-1]
    after = round(balance - amount, 2)
    vendors_n, bills_n = chosen["vendor_id"].nunique(), len(chosen)

    result = Result(tool="cash_after_paying", title=f"Cash after paying all {what} vendor bills{scope}",
                    params={"pay": pay, "vendor": vendor, "category": category, "bill_to": bill_to})
    result.reading, result.warnings = reading, warnings
    result.facts += [
        Fact("Bank balance on " + day(balance_date), balance),
        Fact(f"Vendor bills {what}", amount),
        Fact("Vendors to pay", vendors_n, "count"),
        Fact("Bills to pay", bills_n, "count"),
        Fact("Bank balance after paying them", after, key=True),
        Fact("Share of the bank balance this uses", round(amount / balance * 100, 2) if balance else 0.0, "pct"),
    ]
    result.headline = [
        f"Paying all {what} vendor bills{scope} takes {inr(amount)} ({count(vendors_n, 'vendor')}, {count(bills_n, 'bill')}).",
        f"The bank balance goes from {inr(balance)} on {day(balance_date)} to {inr(after)}.",
    ]
    if after < 0:
        result.headline.append(f"That is more than the bank holds; you would be short by {inr(-after)}.")

    # Context for the week ahead, taken from the pattern in the bank statement. Marked as estimates.
    bank = books.bank
    salary = bank[bank["category"] == "salary"].iloc[-1] if (bank["category"] == "salary").any() else None
    rent = bank[bank["category"] == "rent"]
    last_rent = rent[rent["date"] == rent["date"].max()] if len(rent) else rent
    pending = books.payouts[books.payouts["pending"]]
    estimate = after
    context = []
    if salary is not None:
        result.facts.append(Fact(f"Usual salary run (last paid {day(salary['date'])})", float(salary["debit"]), estimate=True))
        context.append(f"salaries of about {inr(salary['debit'])} on the 1st")
        estimate -= float(salary["debit"])
    if len(last_rent):
        result.facts.append(Fact(f"Usual monthly rent (last paid {day(last_rent['date'].iloc[0])})", round(last_rent["debit"].sum(), 2), estimate=True))
        context.append(f"rent of about {inr(last_rent['debit'].sum())} on the {last_rent['date'].iloc[0].day}th")
        estimate -= float(last_rent["debit"].sum())
    if len(pending):
        dates = sorted(pending["payout_date"].unique())
        result.facts.append(Fact(f"Swiggy and Zomato payouts expected {span(dates[0], dates[-1])}", round(pending["expected"].sum(), 2), estimate=True))
        estimate += float(pending["expected"].sum())
    if context:
        result.facts.append(Fact("Estimated balance after those too", round(estimate, 2), estimate=True))
        incoming = f", and {inr(pending['expected'].sum())} of Swiggy and Zomato payouts are expected in" if len(pending) else ""
        result.headline.append(
            f"For context, going by the Sep to Nov pattern the first week of the month also takes {' and '.join(context)}{incoming}. "
            f"After those the balance would be about {inr(estimate)}. These are estimates, not figures from the sheet.")

    if len(chosen):
        result.tables.append(_vendor_table(chosen, "overdue" if pay == "overdue" else "outstanding"))
    reading.append(f"'Pay them now' uses the latest bank balance in the books ({day(balance_date)}) and the overdue position on {day(when)}.")
    reading.append("Only the bank account is counted, not cash lying at the outlets or money still to come in.")
    result.sources += [source("Purchase invoices", f"balance due above zero, {what}{scope}", bills_n),
                       source("Bank statement", f"closing balance on {day(balance_date)}", 1)]
    return result


def purchases_summary(books: Books, start_date: str | None = None, end_date: str | None = None, group_by: str = "category",
                      vendor: str | None = None, category: str | None = None, bill_to: str | None = None) -> Result:
    """What was bought (purchase bills by invoice date), grouped by vendor, category, location or month."""
    group_by = (group_by or "category").lower()
    columns = {"vendor": "vendor", "category": "category", "bill_to": "bill_to", "location": "bill_to", "month": "month_label"}
    if group_by not in columns:
        raise AskError("group_by must be one of: vendor, category, bill_to, month.")
    start, end, label, notes = resolve_period(books, start_date, end_date)
    reading, warnings = list(notes), []
    bills = books.bills[(books.bills["invoice_date"] >= start) & (books.bills["invoice_date"] <= end)].copy()
    bills, filters = _filter_bills(books, bills, vendor, category, bill_to, reading, warnings)
    scope = f" ({'; '.join(filters)})" if filters else ""
    result = Result(tool="purchases_summary", title=f"Purchases for {label}{scope}",
                    params={"start_date": str(start.date()), "end_date": str(end.date()), "group_by": group_by,
                            "vendor": vendor, "category": category, "bill_to": bill_to})
    result.reading, result.warnings = reading, warnings
    result.sources.append(source("Purchase invoices", f"invoice date in {label}{scope}", len(bills)))
    if bills.empty:
        result.headline = [f"No purchase bills dated {label}{scope}."]
        return result

    bills["month_label"] = bills["invoice_date"].dt.strftime("%b %Y")
    bills["month_key"] = bills["invoice_date"].dt.to_period("M")
    key = columns[group_by]
    grouped = bills.groupby(key).agg(bills=("row", "count"), taxable=("taxable", "sum"), gst=("gst", "sum"),
                                     total=("total", "sum"), paid=("paid", "sum"), balance=("balance", "sum"),
                                     order=("month_key", "min")).reset_index()
    grouped = grouped.sort_values("order") if group_by == "month" else grouped.sort_values("total", ascending=False)
    heading = {"vendor": "Vendor", "category": "Category", "bill_to": "Billed to", "month_label": "Month"}[key]
    result.tables.append(Table(f"By {heading.lower()}", [heading, "Bills", "Taxable value", "GST", "Invoice total", "Paid", "Balance due"],
                               ["text", "count", "inr", "inr", "inr", "inr", "inr"],
                               [[r[key], int(r["bills"]), round(r["taxable"], 2), round(r["gst"], 2), round(r["total"], 2),
                                 round(r["paid"], 2), round(r["balance"], 2)] for _, r in grouped.iterrows()]))
    total, paid, balance = bills["total"].sum(), bills["paid"].sum(), bills["balance"].sum()
    result.facts += [
        Fact("Period", label, "text"), Fact("Bills", len(bills), "count"),
        Fact("Taxable value", round(bills["taxable"].sum(), 2)), Fact("GST on purchases", round(bills["gst"].sum(), 2)),
        Fact("Invoice total including GST", round(total, 2)), Fact("Paid so far", round(paid, 2)),
        Fact("Balance due", round(balance, 2)),
    ]
    top = grouped.iloc[0] if group_by != "month" else grouped.sort_values("total", ascending=False).iloc[0]
    result.headline = [
        f"Purchases for {label}{scope}: {inr(total)} including GST across {len(bills)} bills.",
        f"{inr(paid)} is paid and {inr(balance)} is still due.",
        f"Biggest {heading.lower()}: {top[key]} at {inr(top['total'])}.",
    ]
    reading.append("Purchases are counted by invoice date and include GST.")
    text_dates = int(bills["invoice_date_raw"].map(lambda v: isinstance(v, str)).sum())
    if text_dates:
        warnings.append(f"{text_dates} of these bills had the invoice date typed as text in mixed formats; they were read as day-first.")
    return result
