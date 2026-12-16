"""The one-off query fallback: read-only, and its totals agree with the standard reports."""
import pytest

from books import guard, tools
from books.core import AskError
from tests.conftest import fact


def test_counts_and_lookups_agree_with_the_standard_reports(books):
    r = tools.call(books, "run_sql", {"sql": "SELECT COUNT(*) AS bills, COUNT(DISTINCT vendor_id) AS vendors FROM bills WHERE balance > 0", "what": "Unpaid bills"})
    payables = tools.call(books, "vendor_payables", {})
    assert r.tables[0].rows == [[fact(payables, "Bills"), fact(payables, "Vendors")]] and fact(payables, "Vendors") == 41
    r = tools.call(books, "run_sql", {"sql": "SELECT SUM(orders) AS orders FROM sales"})                 # orders are not money: adding them is fine
    assert r.tables[0].rows == [[fact(tools.call(books, "sales_summary", {}), "Orders")]]
    r = tools.call(books, "run_sql", {"sql": "select outlet, seats, manager from outlets order by seats desc limit 1", "what": "Largest outlet"})
    assert r.tables[0].rows[0][0] == "Koramangala" and "Outlets (one-off query, 1 row returned)" in r.sources[0]


def test_the_query_is_shown_and_passes_the_guard(books):
    r = tools.call(books, "run_sql", {"sql": "SELECT date, outlet, net AS net_sales FROM sales WHERE channel = 'Dine-in' AND month = '2026-11' ORDER BY net DESC LIMIT 3",
                                      "what": "Best dine-in days in November"})
    assert len(r.tables[0].rows) == 3 and r.tables[0].rows[0][2] >= r.tables[0].rows[1][2]
    assert "one-off query on the cleaned tables: SELECT date, outlet" in r.reading[0]
    assert "not from one of the tested reports" in r.warnings[-1]                          # the reply says it is unchecked
    assert guard.check(r.as_text() + "\n" + r.footer(), [r]) == []


@pytest.mark.parametrize("sql, use", [
    ("SELECT cashier, SUM(cash_diff) AS total_shortage FROM cash_upi_variance WHERE cash_diff < 0 GROUP BY cashier ORDER BY 2", "cash_upi_variance"),  # from a live run
    ("SELECT ROUND(SUM(net), 2) AS net_sales FROM sales", "sales_summary"),
    ("SELECT outlet, AVG(s.net) AS average FROM sales s GROUP BY outlet", "sales_summary"),
    ("SELECT round(sum(total - paid), 2) AS owed FROM bills", "vendor_payables or purchases_summary"),
    ("SELECT TOTAL(received) AS got FROM payouts WHERE aggregator = 'Zomato'", "aggregator_payouts"),
    ("SELECT sum(CASE WHEN debit > 0 THEN debit ELSE 0 END) AS out FROM bank", "bank_summary"),
])
def test_money_is_only_added_up_by_the_tested_reports(books, sql, use):
    """Asked which cashier is short the most, the model once summed the cash column alone and named the wrong cashier:
    most of that 'shortage' was UPI payments keyed in as cash, which the cash and UPI report nets off."""
    with pytest.raises(AskError, match=f"cannot add up money.*Use {use} for this"):
        tools.call(books, "run_sql", {"sql": sql})


@pytest.mark.parametrize("sql", [
    "DELETE FROM sales", "UPDATE bills SET balance = 0", "DROP TABLE bank", "INSERT INTO vendors VALUES (1,2,3,4,5,6)",
    "CREATE TABLE x AS SELECT * FROM sales", "ATTACH DATABASE '/tmp/x.db' AS x", "PRAGMA table_info(sales)",
    "SELECT * FROM sales; DELETE FROM sales", "SELECT load_extension('x')", "SELECT * FROM sqlite_master", "", "not sql at all",
])
def test_anything_but_a_plain_select_is_refused(books, sql):
    before = tools.call(books, "run_sql", {"sql": "SELECT COUNT(*) AS n FROM sales"}).tables[0].rows
    with pytest.raises(AskError):
        tools.call(books, "run_sql", {"sql": sql})
    assert tools.call(books, "run_sql", {"sql": "SELECT COUNT(*) AS n FROM sales"}).tables[0].rows == before == [[2946]]


def test_a_runaway_query_is_stopped(books):
    with pytest.raises(AskError):
        tools.call(books, "run_sql", {"sql": "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT SUM(x) AS s FROM c"})


@pytest.mark.parametrize("sql, why", [
    ("SELECT 9999999 AS total FROM sales LIMIT 1", "typed into the query"),
    ("WITH t AS (SELECT 99999 AS x FROM sales LIMIT 1) SELECT x FROM t", "typed into the query"),
    ("SELECT 12345 AS total", "does not read any table"),
    ("SELECT count(*) AS n FROM bills WHERE due_date < date('now')", "not today's date"),
    ("SELECT sum(balance) AS owed FROM bills WHERE due_date < CURRENT_DATE", "not today's date"),
    ("SELECT length(zeroblob(1000000000)) AS n FROM sales LIMIT 1", "too big"),
    ("WITH RECURSIVE r(x) AS (SELECT 'aaaaaaaaaaaaaaaa' UNION ALL SELECT x||x FROM r LIMIT 40) SELECT length(max(x)) AS n FROM r, sales", "too big"),
    ("SELECT " + ", ".join(f"net AS c{i}" for i in range(120)) + " FROM sales LIMIT 3", "at most 12"),
])
def test_a_query_whose_answer_would_not_come_from_the_books_is_refused(books, sql, why):
    with pytest.raises(AskError, match=why):
        tools.call(books, "run_sql", {"sql": sql})


def test_ordinary_queries_with_numbers_in_them_still_run(books):
    r = tools.call(books, "run_sql", {"sql": "SELECT count(*) AS entries, max(amount) AS largest FROM petty_cash WHERE amount >= 500", "what": "Petty cash of 500 or more"})
    assert r.tables[0].rows[0][0] == 85
    r = tools.call(books, "run_sql", {"sql": "SELECT count(*) AS days FROM sales WHERE outlet = 'Indiranagar' AND channel = 'Dine-in' AND net > 50000"})
    assert 0 < r.tables[0].rows[0][0] < 91


def test_a_huge_cell_is_cut_so_the_reply_stays_one_message(books):
    r = tools.call(books, "run_sql", {"sql": "SELECT group_concat(narration, ' | ') AS everything FROM bank"})
    assert len(r.tables[0].rows[0][0]) == 120 and len(r.as_text()) < 600
