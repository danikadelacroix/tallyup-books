"""The bank statement: money in, money out and the balance, grouped the way an owner thinks about it."""
from __future__ import annotations

import pandas as pd

from ..clean import Books, bank_label
from ..core import AskError, Fact, Result, Table, day, inr, resolve_period, source
from .common import _squash, name_list, pick_outlets

_CATEGORY_WORDS = {
    "salary": "salary", "salaries": "salary", "payroll": "salary", "rent": "rent", "electricity": "electricity",
    "bescom": "electricity", "power": "electricity", "gst": "gst_payment", "tax": "gst_payment",
    "bankcharges": "bank_charges", "charges": "bank_charges", "vendor": "vendor_payment", "vendors": "vendor_payment",
    "vendorpayments": "vendor_payment", "suppliers": "vendor_payment", "card": "card_settlement", "cards": "card_settlement",
    "upi": "upi_settlement", "cash": "cash_deposit", "cashdeposits": "cash_deposit", "swiggy": "swiggy_payout",
    "zomato": "zomato_payout", "catering": "catering_receipt",
}
_BY_OUTLET = "card and UPI settlements, cash deposits, Swiggy and Zomato payouts, rent and electricity"


def _pick_categories(books: Books, text: str) -> list[str]:
    """The bank categories a word means. 'payouts' is both Swiggy and Zomato, so more than one can come back."""
    key = _squash(text)
    known = [c for c in books.bank["category"].unique() if c != "opening"]
    if key in known or key in [_squash(c) for c in known]:
        return [next(c for c in known if _squash(c) == key or c == key)]
    for word, category in _CATEGORY_WORDS.items():
        if key == word or key.startswith(word):
            return [category]
    hits = sorted(c for c in known if key and key in _squash(bank_label(c)))
    if hits:
        return hits
    raise AskError(f"I don't have a bank category called '{text}'. Categories: {', '.join(bank_label(c) for c in sorted(known))}.")


def _for_the_month_before(rows) -> str:
    """Salaries and GST are paid in the month after the one they are for. Say so if every narration agrees."""
    if rows.empty:
        return ""
    paid_for = [(r.date.replace(day=1) - pd.Timedelta(days=1)).strftime("%b").lower() for r in rows.itertuples()]
    if not all(month in str(r.narration).lower() for month, r in zip(paid_for, rows.itertuples())):
        return ""
    last = rows.sort_values("date").iloc[-1]
    return (f"These are dated when the bank paid them, and each one is for the month before: "
            f"the entry on {day(last['date'])} reads '{last['narration']}'.")


def bank_summary(books: Books, start_date=None, end_date=None, category: str | None = None, group_by: str = "category",
                 outlets=None) -> Result:
    """Opening balance, money in, money out and closing balance for a period, split by type of transaction, by month or by outlet."""
    group_by = (group_by or "category").lower()
    if group_by not in ("category", "month", "outlet"):
        raise AskError("group_by must be one of: category, month, outlet.")
    start, end, label, notes = resolve_period(books, start_date, end_date)
    bank = books.bank[books.bank["category"] != "opening"]
    # A Swiggy or Zomato credit carries a UTR, and the payouts tab says which outlet that UTR settles.
    utr_outlet = books.payouts.dropna(subset=["utr"]).drop_duplicates("utr").set_index("utr")["outlet"]
    bank = bank.assign(outlet=bank["outlet"].fillna(bank["utr"].map(utr_outlet)))
    before = bank[bank["date"] < start]
    period = bank[(bank["date"] >= start) & (bank["date"] <= end)]
    opening = round(books.opening_balance + before["credit"].sum() - before["debit"].sum(), 2)
    closing = round(opening + period["credit"].sum() - period["debit"].sum(), 2)

    scope, where, chosen, kind = "", "", [], ""
    if category:
        chosen = _pick_categories(books, category)
        kind = " and ".join(bank_label(c) for c in chosen)
        period = period[period["category"].isin(chosen)]
        scope = f", {kind} only"
    chosen_outlets = pick_outlets(books, outlets)
    if chosen_outlets:
        period = period[period["outlet"].isin(chosen_outlets)]
        where = f", {name_list(chosen_outlets)}"
        scope += where
    result = Result(tool="bank_summary", title=f"Bank account for {label}{scope}",
                    params={"start_date": str(start.date()), "end_date": str(end.date()), "category": category, "group_by": group_by,
                            "outlets": chosen_outlets})
    result.reading += notes
    result.sources.append(source("Bank statement", f"{label}{scope}", len(period)))
    money_in, money_out = round(period["credit"].sum(), 2), round(period["debit"].sum(), 2)
    if chosen_outlets or group_by == "outlet":
        result.reading.append(f"Only some bank entries belong to one outlet: {_BY_OUTLET}. Salaries, vendor payments, GST, "
                              "bank charges and catering receipts are paid for the company as a whole.")

    if category:
        result.facts += [Fact("Transactions", len(period), "count")]
        if money_out:
            result.facts.append(Fact(f"{kind} paid out", money_out))
        if money_in:
            result.facts.append(Fact(f"{kind} received", money_in))
        if period.empty:
            result.headline = [f"No {kind.lower()} in the bank statement for {label}{where}."]
            return result
        verb, amount = ("paid out", money_out) if money_out >= money_in else ("received", money_in)
        result.headline = [f"{kind} {verb} in {label}{where}: {inr(amount)} across {len(period)} bank {'entry' if len(period) == 1 else 'entries'}."]
        if set(chosen) <= {"salary", "gst_payment"}:
            note = _for_the_month_before(period)
            if note:
                result.reading.append(note)
    elif chosen_outlets:
        result.facts += [Fact("Money in", money_in), Fact("Money out", money_out), Fact("Transactions", len(period), "count")]
        result.headline = [f"Bank entries for {name_list(chosen_outlets)} in {label}: {inr(money_in)} came in and {inr(money_out)} went out "
                           f"across {len(period)} entries."]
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
