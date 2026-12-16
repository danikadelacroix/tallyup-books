"""The one-screen position, and the list of data problems found in the workbook."""
from __future__ import annotations

from ..checks import run_checks
from ..clean import Books
from ..core import Fact, Result, Table, day, inr, source
from .receivables import _catering, dated_after_the_books
from .vendors import aged_bills


def open_balances(books: Books) -> Result:
    """Where the business stands on the as-of date: bank, what it owes vendors, and what it is owed."""
    when = books.as_of
    bank = round(float(books.bank["balance"].iloc[-1]), 2)
    bills = aged_bills(books, when)
    owed = bills[bills["balance"] > 0.005]
    catering = _catering(books, when)
    catering = catering[catering["balance"] > 0.005]
    p = books.payouts
    pending = p[p["pending"]]
    late = p[(~p["pending"]) & (p["received"] == 0) & (p["short_by"] > 0.005)]
    short = p[(~p["pending"]) & (p["received"] > 0) & (p["short_by"] > 0.005)]
    receivable = round(catering["balance"].sum() + pending["expected"].sum() + late["short_by"].sum() + short["short_by"].sum(), 2)

    result = Result(tool="open_balances", title=f"Where things stand on {day(when)}")
    result.facts += [
        Fact("Bank balance", bank),
        Fact("Owed to vendors", round(owed["balance"].sum(), 2)),
        Fact("Owed to vendors, overdue", round(owed["overdue"].sum(), 2)),
        Fact("Vendors with a balance", owed["vendor_id"].nunique(), "count"),
        Fact("Catering clients owe", round(catering["balance"].sum(), 2)),
        Fact("Catering, past due", round(catering["past_due"].sum(), 2)),
        Fact("Aggregator payouts for recent weeks, not due yet", round(pending["expected"].sum(), 2)),
        Fact("Aggregator payouts overdue and not received", round(late["short_by"].sum(), 2)),
        Fact("Aggregator payouts received short", round(short["short_by"].sum(), 2)),
        Fact("Total owed to you", receivable),
        Fact("Bank balance after paying every vendor bill", round(bank - owed["balance"].sum(), 2)),
    ]
    result.headline = [
        f"On {day(when)} the bank balance is {inr(bank)}.",
        f"You owe {owed['vendor_id'].nunique()} vendors {inr(owed['balance'].sum())}, of which {inr(owed['overdue'].sum())} is overdue.",
        f"You are owed {inr(receivable)}: catering clients {inr(catering['balance'].sum())} ({inr(catering['past_due'].sum())} past due), "
        f"Swiggy and Zomato {inr(pending['expected'].sum())} for recent weeks not due yet, {inr(late['short_by'].sum())} overdue and never received, and {inr(short['short_by'].sum())} short-paid.",
    ]
    sheet = books.sheet_summary["open"]
    mine = {
        "Vendor payables outstanding": owed["balance"].sum(), "Catering receivable": catering["balance"].sum(),
        "Aggregator payouts not yet received": pending["expected"].sum() + late["short_by"].sum(),
        "Aggregator short receipts": short["short_by"].sum(), "Bank closing balance": bank,
    }
    rows = [[label, round(value, 2), sheet.get(label), "Yes" if label in sheet and abs(sheet[label] - value) < 0.011 else "No"]
            for label, value in mine.items()]
    result.tables.append(Table("Against the Summary tab", ["Item", "Computed from the detail tabs", "Summary tab", "Agrees"],
                               ["text", "inr", "inr", "text"], rows))
    result.reading.append("The Summary tab's 'not yet received' figure adds payouts that are not due yet and two that are overdue; they are shown separately here.")
    if note := dated_after_the_books(catering, when):
        result.warnings.append(note)
    result.sources += [source("Bank statement", "last balance", 1), source("Purchase invoices", "balance above zero", len(owed)),
                       source("Catering invoices", "balance above zero", len(catering)),
                       source("Aggregator payouts", "pending, not received or short", len(pending) + len(late) + len(short))]
    return result


def data_quality(books: Books) -> Result:
    """The messy rows found in the workbook, how each is handled, and the tie-out checks that prove the totals."""
    checks = run_checks(books)
    passed = sum(1 for c in checks if c.ok)
    result = Result(tool="data_quality", title="Data problems found in the workbook, and the checks run on it")
    result.facts += [Fact("Kinds of data problem found", len(books.notes), "count"),
                     Fact("Tie-out checks run", len(checks), "count"), Fact("Tie-out checks passing", passed, "count")]
    result.headline = [
        f"I found {len(books.notes)} kinds of messy data in the workbook and handle each one the same way every time.",
        f"{passed} of {len(checks)} tie-out checks pass: the detail tabs agree with the Summary tab, the aggregator settlements, the catering invoices and the bank statement.",
    ]
    result.tables.append(Table("Data problems", ["Tab", "Problem", "Rows", "How it is handled"], ["text", "text", "count", "text"],
                               [[n.tab, n.issue, n.count, n.handled] for n in books.notes], key=['Tab', 'Problem', 'Rows']))
    result.tables.append(Table("Tie-out checks", ["Check", "Result", "Detail"], ["text", "text", "text"],
                               [[c.name, "OK" if c.ok else "FAILED", c.detail] for c in checks]))
    failing = [c.name for c in checks if not c.ok]
    if failing:
        result.warnings.append("These checks failed, so treat related answers with care: " + "; ".join(failing) + ".")
    result.sources.append("All tabs of the workbook")
    return result
