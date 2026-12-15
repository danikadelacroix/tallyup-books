"""Totals rebuilt from the detail tabs must equal the workbook's own Summary and Vendor payables tabs,
and the tabs must agree with each other (sales, settlements, bank)."""
from books import tools
from books.checks import run_checks
from tests.conftest import fact, table


def test_every_tie_out_check_passes(books):
    checks = run_checks(books)
    assert len(checks) == 14
    assert [c.name for c in checks if not c.ok] == []


def test_summary_tab_totals(books):
    sales = tools.call(books, "sales_summary", {})
    assert fact(sales, "Net sales") == 45542119.00
    purchases = tools.call(books, "purchases_summary", {})
    assert (fact(purchases, "Bills"), fact(purchases, "Invoice total"), fact(purchases, "Paid so far"), fact(purchases, "Balance due")) == \
           (150, 10793153.30, 6581937.80, 4211215.50)


def test_open_balances_agree_with_summary_tab(books):
    r = tools.call(books, "open_balances", {})
    agree = table(r, "Against the Summary tab")
    assert [row[3] for row in agree.rows] == ["Yes"] * 5
    assert fact(r, "Bank balance") == 19165031.95
    assert fact(r, "Catering clients owe") == 1420172.60
    assert fact(r, "Aggregator payouts overdue and not received") == 118926.12
    assert fact(r, "Aggregator payouts received short") == 15710.00
    assert fact(r, "Aggregator payouts for recent weeks") == 999246.99


def test_bank_statement_adds_up(books):
    r = tools.call(books, "bank_summary", {})
    opening, money_in, money_out = fact(r, "Balance at start"), fact(r, "Money in"), fact(r, "Money out")
    assert opening == 4500000.00
    assert round(opening + money_in - money_out, 2) == fact(r, "Balance at end") == 19165031.95
    by_type = {row[0]: row for row in table(r, "By type").rows}
    assert by_type["Vendor payments"][3] == 6581937.80      # equals 'Amount paid' on the purchase bills
    assert by_type["Catering receipts"][2] == 1483946.80    # equals 'Amount received' on catering invoices


def test_bank_months_chain(books):
    """Each month's opening balance is the previous month's closing balance."""
    months = [("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31"), ("2026-11-01", "2026-11-30")]
    results = [tools.call(books, "bank_summary", {"start_date": s, "end_date": e}) for s, e in months]
    assert fact(results[0], "Balance at start") == 4500000.00
    assert fact(results[0], "Balance at end") == fact(results[1], "Balance at start")
    assert fact(results[1], "Balance at end") == fact(results[2], "Balance at start")
    assert fact(results[2], "Balance at end") == 19165031.95


def test_sales_by_outlet_and_channel_sum_to_total(books):
    total = fact(tools.call(books, "sales_summary", {}), "Net sales")
    for dimension in ("outlet", "channel", "month", "weekday"):
        rows = tools.call(books, "sales_summary", {"group_by": [dimension]}).tables[0].rows
        column = tools.call(books, "sales_summary", {"group_by": [dimension]}).tables[0].columns.index("Net sales")
        assert round(sum(row[column] for row in rows), 2) == total, dimension


def test_money_to_chase(books):
    r = tools.call(books, "money_to_chase", {})
    assert fact(r, "Aggregator payouts never received") == 118926.12
    assert fact(r, "Payouts never received, count") == 2
    assert fact(r, "Aggregator payouts received short") == 15710.00
    assert fact(r, "Payouts received short, count") == 7
    assert fact(r, "Catering invoices past due") == 447156.50
    assert fact(r, "Catering invoices past due, count") == 7
    assert fact(r, "Total to chase") == round(118926.12 + 15710.00 + 447156.50, 2)
    assert round(sum(row[2] for row in table(r, "Who owes what").rows), 2) == fact(r, "Total to chase")


def test_cash_desk(books):
    r = tools.call(books, "cash_upi_variance", {"group_by": "cashier"})
    assert fact(r, "Net difference") == -12370.00
    worst = [(row[0].split(" (")[0], row[4]) for row in table(r, "By cashier").rows[:3]]
    assert worst == [("Ramesh", -2300.00), ("Manju", -1950.00), ("Santosh", -1800.00)]
    r = tools.call(books, "petty_cash", {})
    assert (fact(r, "Petty cash spent"), fact(r, "Entries")) == (110770.00, 218)
