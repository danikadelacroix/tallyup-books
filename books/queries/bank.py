"""The bank statement: money in, money out and the balance, grouped the way an owner thinks about it."""
from __future__ import annotations

from ..clean import Books, bank_label
from ..core import AskError, Fact, Result, Table, day, inr, resolve_period, source
from .common import _squash

_CATEGORY_WORDS = {
    "salary": "salary", "salaries": "salary", "payroll": "salary", "rent": "rent", "electricity": "electricity",
    "bescom": "electricity", "power": "electricity", "gst": "gst_payment", "tax": "gst_payment",
    "bankcharges": "bank_charges", "charges": "bank_charges", "vendor": "vendor_payment", "vendors": "vendor_payment",
    "vendorpayments": "vendor_payment", "suppliers": "vendor_payment", "card": "card_settlement", "cards": "card_settlement",
    "upi": "upi_settlement", "cash": "cash_deposit", "cashdeposits": "cash_deposit", "swiggy": "swiggy_payout",
    "zomato": "zomato_payout", "catering": "catering_receipt",
}


def _pick_category(books: Books, text: str) -> str:
    key = _squash(text)
    known = [c for c in books.bank["category"].unique() if c != "opening"]
    if key in known or key in [_squash(c) for c in known]:
        return next(c for c in known if _squash(c) == key or c == key)
    for word, category in _CATEGORY_WORDS.items():
        if key == word or key.startswith(word):
            return category
    for c in known:
        if key and key in _squash(bank_label(c)):
            return c
    raise AskError(f"I don't have a bank category called '{text}'. Categories: {', '.join(bank_label(c) for c in sorted(known))}.")


def bank_summary(books: Books, start_date=None, end_date=None, category: str | None = None, group_by: str = "category") -> Result:
    """Opening balance, money in, money out and closing balance for a period, split by type of transaction or by month."""
    group_by = (group_by or "category").lower()
    if group_by not in ("category", "month", "outlet"):
        raise AskError("group_by must be one of: category, month, outlet.")
    start, end, label, notes = resolve_period(books, start_date, end_date)
    bank = books.bank[books.bank["category"] != "opening"]
    before = bank[bank["date"] < start]
    period = bank[(bank["date"] >= start) & (bank["date"] <= end)]
    opening = round(books.opening_balance + before["credit"].sum() - before["debit"].sum(), 2)
    closing = round(opening + period["credit"].sum() - period["debit"].sum(), 2)

    scope = ""
    if category:
        chosen = _pick_category(books, category)
        period = period[period["category"] == chosen]
        scope = f", {bank_label(chosen)} only"
    result = Result(tool="bank_summary", title=f"Bank account for {label}{scope}",
                    params={"start_date": str(start.date()), "end_date": str(end.date()), "category": category, "group_by": group_by})
    result.reading += notes
    result.sources.append(source("Bank statement", f"{label}{scope}", len(period)))
    money_in, money_out = round(period["credit"].sum(), 2), round(period["debit"].sum(), 2)

    if category:
        result.facts += [Fact("Transactions", len(period), "count")]
        if money_out:
            result.facts.append(Fact(f"{bank_label(chosen)} paid out", money_out))
        if money_in:
            result.facts.append(Fact(f"{bank_label(chosen)} received", money_in))
        if period.empty:
            result.headline = [f"No {bank_label(chosen).lower()} in the bank statement for {label}."]
            return result
        verb, amount = ("paid out", money_out) if money_out >= money_in else ("received", money_in)
        result.headline = [f"{bank_label(chosen)} {verb} in {label}: {inr(amount)} across {len(period)} bank entries."]
    else:
        result.facts += [
            Fact(f"Balance at start of {day(start)}", opening), Fact("Money in", money_in), Fact("Money out", money_out),
            Fact("Net movement", round(money_in - money_out, 2)), Fact(f"Balance at end of {day(end)}", closing),
        ]
        result.headline = [
            f"Bank balance at the end of {day(end)}: {inr(closing)}.",
            f"In {label} {inr(money_in)} came in and {inr(money_out)} went out, a net {'increase' if money_in >= money_out else 'decrease'} of {inr(abs(money_in - money_out))} from {inr(opening)}.",
        ]
        sheet = books.sheet_summary["open"].get("Bank closing balance")
        if end == books.end and sheet is not None and abs(sheet - closing) < 0.011:
            result.sources.append("closing balance agrees with the Summary tab")

    period = period.assign(month=period["date"].dt.strftime("%b %Y"), label=period["category"].map(bank_label),
                           outlet=period["outlet"].fillna("Not tied to one outlet"))
    key = {"category": "label", "month": "month", "outlet": "outlet"}[group_by]
    g = period.groupby(key).agg(entries=("row", "count"), money_in=("credit", "sum"), money_out=("debit", "sum"),
                                first=("date", "min")).reset_index()
    g["size"] = g["money_in"] + g["money_out"]
    g = g.sort_values("first") if group_by == "month" else g.sort_values(["money_out", "money_in"], ascending=False) if group_by == "category" else g.sort_values("size", ascending=False)
    heading = {"category": "Type", "month": "Month", "outlet": "Outlet"}[group_by]
    result.tables.append(Table(f"By {heading.lower()}", [heading, "Entries", "Money in", "Money out"], ["text", "count", "inr", "inr"],
                               [[r[key], int(r["entries"]), round(r["money_in"], 2), round(r["money_out"], 2)] for _, r in g.iterrows()]))
    if not category and group_by == "category":
        out = g[g["money_out"] > 0].sort_values("money_out", ascending=False)
        inn = g[g["money_in"] > 0].sort_values("money_in", ascending=False)
        if len(out) and len(inn):
            result.headline.append(f"Biggest money out: {out.iloc[0][key]} ({inr(out.iloc[0]['money_out'])}). Biggest money in: {inn.iloc[0][key]} ({inr(inn.iloc[0]['money_in'])}).")
    if category and len(period) <= 40:
        rows = period.sort_values("date")
        result.tables.append(Table("Entries", ["Date", "Narration", "Money in", "Money out"], ["date", "text", "inr", "inr"],
                                   [[r.date, r.narration, r.credit, r.debit] for r in rows.itertuples()]))
    result.reading.append("Bank entries are grouped by reading the narration (for example 'SWIGGY' or 'BILL PMT'); the statement itself has no category column.")
    return result
