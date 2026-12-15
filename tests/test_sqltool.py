"""The one-off query fallback: read-only, and its totals agree with the standard reports."""
import pytest

from books import guard, tools
from books.core import AskError
from tests.conftest import fact


def test_totals_agree_with_the_standard_reports(books):
    r = tools.call(books, "run_sql", {"sql": "SELECT ROUND(SUM(net), 2) AS net_sales, SUM(orders) AS orders FROM sales", "what": "Total net sales"})
    assert r.tables[0].rows == [[45542119.0, fact(tools.call(books, "sales_summary", {}), "Orders")]]
    r = tools.call(books, "run_sql", {"sql": "SELECT ROUND(SUM(balance), 2) AS owed FROM bills WHERE balance > 0"})
    assert r.tables[0].rows == [[4211215.5]]
    r = tools.call(books, "run_sql", {"sql": "select outlet, seats, manager from outlets order by seats desc limit 1", "what": "Largest outlet"})
    assert r.tables[0].rows[0][0] == "Koramangala" and "Outlets (one-off query, 1 row returned)" in r.sources[0]


def test_the_query_is_shown_and_passes_the_guard(books):
    r = tools.call(books, "run_sql", {"sql": "SELECT outlet, ROUND(SUM(net),2) AS net_sales FROM sales WHERE month = '2026-11' GROUP BY outlet ORDER BY 2 DESC",
                                      "what": "November net sales by outlet"})
    assert r.tables[0].rows[0] == ["Koramangala", 2401319.0]
    assert "one-off query on the cleaned tables: SELECT outlet" in r.reading[0]
    assert guard.check(r.as_text() + "\n" + r.footer(), [r]) == []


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
