"""Tie-out checks: recompute what the sheet already states and compare.

These run on every load. They are the proof that the cleaned tables still agree
with the workbook: the Summary tab, the Vendor payables tab, every formula column,
and the links between tabs (sales to settlements to bank, bills to bank, and so on).
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .clean import Books

TOLERANCE = 0.011   # one paisa, allowing for float noise


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _close(a, b) -> bool:
    return abs(float(a) - float(b)) <= TOLERANCE


def run_checks(books: Books) -> list[Check]:
    checks = [
        _summary_sales(books, "by_outlet", "outlet"),
        _summary_sales(books, "by_channel", "channel"),
        _summary_purchases(books),
        _summary_open_balances(books),
        _payables_tab(books),
        _formula_columns(books),
        _sales_arithmetic(books),
        _settlements_match_sales(books),
        _settlements_match_bank(books),
        _vendor_payments_match_bank(books),
        _catering_matches(books),
        _bank_balance_runs(books),
        _upi_and_card_settlements(books),
        _invoice_dates_parsed_right(books),
        _amounts_are_numbers(books),
    ]
    return checks


def _amounts_are_numbers(books: Books) -> Check:
    """Text in a money column would be counted as zero and make a total too low without anyone noticing."""
    bad = [n for n in books.notes if n.tab == "Amounts"]
    return Check("Every amount in the sheet is a number", not bad, bad[0].text() if bad else "no amount had to be guessed or zeroed")


def failed(checks: list[Check]) -> list[Check]:
    return [c for c in checks if not c.ok]


# ------------------------------------------------------------------ against the Summary tab

def _summary_sales(books: Books, section: str, column: str) -> Check:
    sheet = books.sheet_summary[section]
    mine = books.sales.groupby([column, books.sales["date"].dt.strftime("%b-%Y")])["net"].sum()
    cells = bad = 0
    for name, months in sheet.items():
        for month, value in months.items():
            cells += 1
            if month == "Total":
                got = mine.sum() if name == "Total" else mine.get(name, pd.Series(dtype=float)).sum()
            elif name == "Total":
                got = mine.xs(month, level=1).sum()
            else:
                got = mine.get((name, month), 0.0)
            bad += not _close(got, value)
    return Check(f"Summary: net sales by {column}", bad == 0, f"{cells - bad} of {cells} cells match")


def _summary_purchases(books: Books) -> Check:
    sheet = books.sheet_summary["purchases"]
    mine = books.bills.groupby("bill_to").agg(bills=("row", "count"), total=("total", "sum"),
                                              paid=("paid", "sum"), balance=("balance", "sum"))
    cells = bad = 0
    for name, want in sheet.items():
        got = mine.sum() if name == "Total" else mine.loc[name]
        for key, value in want.items():
            cells += 1
            bad += not _close(got[key], value)
    return Check("Summary: purchases by location", bad == 0, f"{cells - bad} of {cells} cells match")


def _summary_open_balances(books: Books) -> Check:
    sheet = books.sheet_summary["open"]
    p = books.payouts
    mine = {
        "Vendor payables outstanding": books.bills["balance"].sum(),
        "Catering receivable": books.catering["balance"].sum(),
        "Aggregator payouts not yet received": p.loc[p["status"].isin(["Pending - not yet due", "Not received"]), "expected"].sum(),
        "Aggregator short receipts": p.loc[p["status"] == "Short received", "short_by"].sum(),
        "Bank closing balance": books.bank["balance"].iloc[-1],
    }
    bad = [k for k, v in sheet.items() if k not in mine or not _close(mine[k], v)]
    return Check("Summary: open balances", not bad, f"{len(sheet) - len(bad)} of {len(sheet)} lines match" + (f"; differ: {bad}" if bad else ""))


# ------------------------------------------------------------------ against other tabs

def _payables_tab(books: Books) -> Check:
    from .queries.vendors import aged_bills   # local import: queries depend on checks' siblings only

    bills = aged_bills(books, books.as_of)
    mine = bills.groupby("vendor_id").agg(
        bills=("row", "count"), invoiced=("total", "sum"), paid=("paid", "sum"), outstanding=("balance", "sum"))
    for bucket, column in [("Not yet due", "not_yet_due"), ("1-30 days", "overdue_1_30"),
                           ("31-60 days", "overdue_31_60"), ("61-90 days", "overdue_61_90"), ("90+ days", "overdue_90_plus")]:
        mine[column] = bills[bills["bucket"] == bucket].groupby("vendor_id")["balance"].sum()
    mine = mine.fillna(0.0)
    sheet = books.sheet_payables
    cells = bad = 0
    for _, row in sheet.iterrows():
        got = mine.sum() if row["vendor_id"] == "Total" else mine.loc[row["vendor_id"]]
        for column in mine.columns:
            cells += 1
            bad += not _close(got[column], row[column])
    return Check("Vendor payables tab: every vendor and ageing bucket", bad == 0, f"{cells - bad} of {cells} cells match")


def _formula_columns(books: Books) -> Check:
    pairs = [
        ("payout expected", books.payouts["expected"], books.payouts["expected_sheet"]),
        ("bill total", books.bills["total"], books.bills["total_sheet"]),
        ("bill balance", books.bills["balance"], books.bills["balance_sheet"]),
        ("catering balance", books.catering["balance"], books.catering["balance_sheet"]),
        ("cash difference", books.variance["cash_diff"], books.variance["cash_diff_sheet"]),
        ("UPI difference", books.variance["upi_diff"], books.variance["upi_diff_sheet"]),
        ("net difference", books.variance["net_diff"], books.variance["net_diff_sheet"]),
    ]
    received = books.payouts[books.payouts["received_raw"].notna()]
    pairs.append(("payout difference", (received["received"] - received["expected"]).round(2), received["difference_sheet"].astype(float)))
    bad = [name for name, mine, sheet in pairs if ((mine - sheet).abs() > TOLERANCE).any()]
    return Check("Formula columns recomputed equal the sheet's values", not bad,
                 f"{len(pairs) - len(bad)} of {len(pairs)} columns match" + (f"; differ: {bad}" if bad else ""))


def _sales_arithmetic(books: Books) -> Check:
    s = books.sales
    problems = {
        "net = gross - discounts - loyalty": ((s["gross"] - s["discounts"] - s["loyalty"] - s["net"]).abs() > TOLERANCE).sum(),
        "GST = 5% of net": ((s["net"] * 0.05 - s["gst"]).abs() > TOLERANCE).sum(),
        "billed = net + GST": ((s["net"] + s["gst"] - s["billed"]).abs() > TOLERANCE).sum(),
        "payments add up to billed": ((s["cash"] + s["upi"] + s["card"] + s["on_credit"] - s["billed"]).abs() > TOLERANCE).sum(),
        "one row per day, outlet, channel": s.duplicated(["date", "outlet", "channel"]).sum(),
    }
    bad = {k: int(v) for k, v in problems.items() if v}
    return Check("Daily sales: arithmetic holds on every row", not bad, f"{len(s)} rows checked" + (f"; problems: {bad}" if bad else ""))


def _settlements_match_sales(books: Books) -> Check:
    s = books.sales[books.sales["channel"].isin(["Swiggy", "Zomato"])]
    bad = 0
    for _, p in books.payouts.iterrows():
        days = s[(s["channel"] == p["aggregator"]) & (s["outlet"] == p["outlet"])
                 & (s["date"] >= p["period_from"]) & (s["date"] <= p["period_to"])]
        same = (days["orders"].sum() == p["orders"] and _close(days["net"].sum(), p["net_order_value"])
                and _close(days["commission"].sum(), p["commission"])
                and _close(days["gst_on_commission"].sum(), p["gst_on_commission"])
                and _close(days["penalties"].sum(), p["penalties"]))
        bad += not same
    total = len(books.payouts)
    return Check("Each weekly settlement equals Daily sales for that outlet and week", bad == 0, f"{total - bad} of {total} settlements match")


def _settlements_match_bank(books: Books) -> Check:
    credits = books.bank[books.bank["category"].isin(["swiggy_payout", "zomato_payout"])].set_index("utr")
    received = books.payouts[books.payouts["received_raw"].notna()]
    bad = 0
    for _, p in received.iterrows():
        if p["utr"] not in credits.index:
            bad += 1
            continue
        credit = credits.loc[p["utr"]]
        bad += not (_close(credit["credit"], p["received"]) and credit["date"] == p["payout_date"])
    orphans = len(set(credits.index) - set(received["utr"]))
    return Check("Each received settlement has a bank credit with the same UTR, amount and date", bad == 0 and orphans == 0,
                 f"{len(received) - bad} of {len(received)} match; {orphans} bank credits without a settlement")


def _vendor_payments_match_bank(books: Books) -> Check:
    payments = books.bank[books.bank["category"] == "vendor_payment"]
    unmatched = int(payments["vendor_id"].isna().sum())
    by_bank = payments.groupby("vendor_id")["debit"].sum()
    by_bills = books.bills.groupby("vendor_id")["paid"].sum()
    by_bills = by_bills[by_bills > 0]
    bad = int(((by_bank.reindex(by_bills.index).fillna(0) - by_bills).abs() > TOLERANCE).sum())
    extra = len(set(by_bank.index) - set(by_bills.index))
    return Check("Vendor payments in the bank equal 'Amount paid' for every vendor", bad == 0 and unmatched == 0 and extra == 0,
                 f"{len(by_bills) - bad} of {len(by_bills)} vendors match; {unmatched} bank payments unmatched")


def _catering_matches(books: Books) -> Check:
    receipts = books.bank.loc[books.bank["category"] == "catering_receipt", "credit"].sum()
    received = books.catering["received"].sum()
    sales = books.sales[books.sales["channel"] == "Catering"].set_index(["date", "outlet"])
    bad = 0
    for _, inv in books.catering.iterrows():
        key = (inv["event_date"], inv["outlet"])
        bad += not (key in sales.index and _close(sales.loc[key, "net"], inv["net"]) and _close(sales.loc[key, "billed"], inv["total"]))
    extra = len(sales) - len(books.catering)
    ok = _close(receipts, received) and bad == 0 and extra == 0
    return Check("Catering invoices equal Daily sales catering rows, and receipts equal bank credits", ok,
                 f"{len(books.catering) - bad} of {len(books.catering)} invoices match; bank receipts {receipts:.2f} vs received {received:.2f}")


def _bank_balance_runs(books: Books) -> Check:
    bank = books.bank
    running = books.opening_balance + (bank["credit"] - bank["debit"]).cumsum()
    breaks = int(((running - bank["balance"]).abs() > TOLERANCE).sum())
    return Check("Bank running balance has no breaks from the opening balance", breaks == 0, f"{len(bank)} rows, {breaks} breaks")


def _upi_and_card_settlements(books: Books) -> Check:
    """UPI settles next day per outlet; any gap to POS must be a row in Cash-UPI variance. Card settles at a flat fee."""
    counter = books.sales[books.sales["channel"].isin(["Dine-in", "Takeaway"])].groupby(["date", "outlet"])[["upi", "card"]].sum()
    bank = books.bank
    upi = bank[bank["category"] == "upi_settlement"].assign(sale_date=lambda d: d["date"] - pd.Timedelta(days=1))
    upi = upi.groupby(["sale_date", "outlet"])["credit"].sum()
    upi.index = upi.index.set_names(["date", "outlet"])
    explained = books.variance.groupby(["date", "outlet"])["upi_diff"].sum()
    gap = (upi - counter["upi"].reindex(upi.index)).round(2)
    unexplained = int(((gap - explained.reindex(gap.index).fillna(0)).abs() > TOLERANCE).sum())
    card = bank[bank["category"] == "card_settlement"].assign(sale_date=lambda d: d["date"] - pd.Timedelta(days=1))
    card = card.groupby(["sale_date", "outlet"])["credit"].sum()
    card.index = card.index.set_names(["date", "outlet"])
    fee = (1 - card / counter["card"].reindex(card.index)).round(4)
    fee_ok = fee.nunique() == 1
    return Check("UPI credits equal POS except where Cash-UPI variance explains it; card fee is flat", unexplained == 0 and fee_ok,
                 f"{len(upi)} UPI settlements, {unexplained} unexplained; card fee {fee.iloc[0] * 100:.2f}%" if len(fee) else "no settlements")


def _invoice_dates_parsed_right(books: Books) -> Check:
    b = books.bills
    expected_due = b["invoice_date"] + pd.to_timedelta(b["credit_days"], unit="D")
    bad = int((expected_due != b["due_date"]).sum())
    in_order = bool(b["invoice_date"].is_monotonic_increasing)
    return Check("Invoice dates (mixed formats) parsed correctly: invoice date + credit days = due date", bad == 0 and in_order,
                 f"{len(b) - bad} of {len(b)} bills agree; rows in date order: {in_order}")
