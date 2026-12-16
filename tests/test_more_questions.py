"""More questions than the brief's samples. As in test_golden.py, the expected figures were worked out
separately, straight from the raw tabs, and are compared here with what the query functions return."""
import pandas as pd
import pytest

from books import tools
from books.core import AskError, resolve_period, to_date
from books.queries.common import find_vendors
from tests.conftest import fact, rows_by_first, table

OCT = {"start_date": "2026-10-01", "end_date": "2026-10-31"}
NOV = {"start_date": "2026-11-01", "end_date": "2026-11-30"}


def test_each_channel_in_november(books):
    r = tools.call(books, "sales_summary", {"group_by": ["channel"], **NOV})
    t = table(r, "By channel")
    net, orders = t.columns.index("Net sales"), t.columns.index("Orders")
    assert {row[0]: (row[net], row[orders]) for row in t.rows} == {
        "Dine-in": (5998069.00, 9511), "Swiggy": (3115930.00, 8125), "Zomato": (2705735.00, 6688),
        "Takeaway": (1916267.00, 6237), "Catering": (852350.00, 11)}
    assert t.rows[0][0] == "Dine-in"


def test_what_we_owe_one_vendor(books):
    r = tools.call(books, "vendor_payables", {"vendor": "Amma Meat"})
    assert (fact(r, "Vendors"), fact(r, "Bills"), fact(r, "Total outstanding")) == (1, 2, 232970.00)
    assert len(table(r, "Bills").rows) == 2


def test_what_one_catering_client_owes(books):
    r = tools.call(books, "catering_receivables", {"client": "infynet"})
    assert (fact(r, "Invoices"), fact(r, "Balance to collect"), fact(r, "Of which past due")) == (5, 546296.10, 110250.00)


def test_petty_cash_without_a_bill_in_october(books):
    r = tools.call(books, "petty_cash", OCT)
    assert (fact(r, "Petty cash spent"), fact(r, "Entries")) == (43760.00, 79)
    assert (fact(r, "Spent without a bill"), fact(r, "Entries without a bill")) == (8150.00, 15)
    koramangala = rows_by_first(table(tools.call(books, "petty_cash", {}), "By outlet"))["Koramangala"]
    assert koramangala[1:3] == [25, 13860.00]                # includes the rows written as BLR01


def test_rent_and_salaries_from_the_bank(books):
    assert fact(tools.call(books, "bank_summary", {"category": "rent", **NOV}), "Rent paid out") == 1845000.00
    assert fact(tools.call(books, "bank_summary", {"category": "salary", **OCT}), "Salaries paid out") == 3240000.00


def test_best_day_for_one_outlet(books):
    r = tools.call(books, "sales_summary", {"group_by": ["day"], "outlets": ["Indiranagar"], **OCT})
    assert fact(r, "Highest day by net sales").endswith("24 Oct 2026") and fact(r, "Its net sales") == 296347.00
    assert fact(r, "Lowest day by net sales").endswith(" 7 Oct 2026")


def test_zomato_in_november(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", **NOV})
    assert fact(r, "Zomato amount received in the bank") == 1881799.09
    assert fact(r, "Bank credits") == 32
    assert fact(r, "Payout expected after deductions") == 1887399.09
    assert fact(r, "Short by") == 5600.00
    assert fact(r, "Zomato net sales for November 2026") == 2705735.00


def test_cash_differences_at_an_outlet_whose_name_is_misspelt_in_the_sheet(books):
    r = tools.call(books, "cash_upi_variance", {"outlets": ["Indiranagar"]})
    assert fact(r, "Outlet-days with a difference") == 20           # 6 of them are written 'Indira Nagar'
    assert (fact(r, "Cash counted minus POS cash"), fact(r, "UPI app report minus POS UPI"), fact(r, "Net difference")) == (-16860.00, 15930.00, -930.00)
    assert any("6 of these rows had the outlet name misspelt" in w for w in r.warnings)


def test_gst_and_aggregator_charges_in_october(books):
    r = tools.call(books, "sales_summary", OCT)
    assert (fact(r, "Net sales"), fact(r, "GST billed at 5%"), fact(r, "Total billed including GST")) == (16375119.00, 818755.95, 17193874.95)
    z = tools.call(books, "sales_summary", {"channels": ["Zomato"], "view": "aggregator_costs", **OCT})
    assert (fact(z, "Aggregator commission"), fact(z, "GST on commission"), fact(z, "Aggregator penalties")) == (576722.20, 103810.01, 10900.00)


def test_last_week_of_the_books(books):
    r = tools.call(books, "sales_summary", {"group_by": ["outlet"], "start_date": "2026-11-23", "end_date": "2026-11-29"})
    assert (fact(r, "Net sales"), fact(r, "Orders")) == (3423618.00, 7099)
    assert fact(r, "Highest outlet by net sales") == "Whitefield" and fact(r, "Its net sales") == 601774.00


def test_overall_average_order_value_and_dine_in_share(books):
    r = tools.call(books, "sales_summary", {"group_by": ["channel"]})
    assert fact(r, "Average order value") == 479.98
    dine_in = rows_by_first(table(r, "By channel"))["Dine-in"]
    t = table(r, "By channel")
    assert dine_in[t.columns.index("Net sales")] == 19066155.00 and dine_in[t.columns.index("Share of net sales")] == 41.86


def test_bills_falling_due_in_the_next_week(books):
    r = tools.call(books, "vendor_payables", {"status": "due_soon", "due_within_days": 7})
    assert (fact(r, "Bills"), fact(r, "Vendors"), fact(r, "Total outstanding")) == (11, 11, 992831.00)


def test_outlet_facts_through_the_one_off_query(books):
    r = tools.call(books, "run_sql", {"sql": "SELECT seats, manager FROM outlets WHERE outlet = 'Koramangala'", "what": "Koramangala seats and manager"})
    assert r.tables[0].rows == [[90.0, "Prakash Shetty"]]
    r = tools.call(books, "run_sql", {"sql": "SELECT SUM(seats) AS seats FROM outlets"})
    assert r.tables[0].rows == [[415.0]]


# ---------------------------------------------------------------------------------------------------------------------
# Found by a second, separate recomputation from the raw tabs. Each figure below was worked out there first.

def test_swiggy_and_zomato_together_use_each_ones_own_order_weeks(books):
    """Zomato's October payouts reach back to 21 Sep, Swiggy's only to 28 Sep. One shared date range would count a week
    of Swiggy sales that was paid in September, and then report that the statements disagree with the POS."""
    both = tools.call(books, "aggregator_payouts", {"aggregator": "both", **OCT})
    assert fact(both, "Swiggy and Zomato amount received") == 4457161.54
    assert fact(both, "Swiggy and Zomato net sales on those same order days") == fact(both, "Net order value on the settlement statements") == 6206812.00
    assert fact(both, "Order days these settlements cover") == "Swiggy 28 Sep to 25 Oct 2026 and Zomato 21 Sep to 25 Oct 2026"
    assert not any("do not agree" in w for w in both.warnings)
    one_each = [fact(tools.call(books, "aggregator_payouts", {"aggregator": a.lower(), **OCT}), f"{a} net sales on those same order days") for a in ("Swiggy", "Zomato")]
    assert sum(one_each) == 6206812.00
    # the timing bridge closes: the month's sales, plus what was paid late, minus what is paid later
    assert fact(both, "Swiggy and Zomato net sales for October 2026") + fact(both, "Timing: sales before") - fact(both, "Timing: sales in the period paid after") == 6206812.00
    september = tools.call(books, "aggregator_payouts", {"aggregator": "both", "start_date": "2026-09-01", "end_date": "2026-09-30"})
    assert fact(september, "Swiggy and Zomato net sales on those same order days") == 4470339.00
    assert not any("do not agree" in w for w in september.warnings)


def test_payouts_asked_for_after_the_books_close(books):
    december = tools.call(books, "aggregator_payouts", {"aggregator": "both", "start_date": "2026-12-01", "end_date": "2026-12-31"})
    assert (fact(december, "Payouts not yet due"), fact(december, "Settlements not yet due")) == (999246.99, 16)
    assert december.headline[0] == "Nothing has reached the bank for December 2026 yet: the books stop on 30 Nov 2026."
    zomato = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-11-01", "end_date": "2026-12-31"})
    assert fact(zomato, "Zomato amount received") == 1881799.09 and fact(zomato, "Payouts due after 30 Nov 2026") == 472686.87
    assert "8 payouts worth ₹4,72,686.87 are due on 3 Dec; not received yet" in zomato.headline[-1]


def test_largest_is_by_amount_even_when_the_list_is_sorted_by_age(books):
    by_age = tools.call(books, "vendor_payables", {"status": "overdue", "sort_by": "oldest"})
    by_amount = tools.call(books, "vendor_payables", {"status": "overdue"})
    assert by_age.headline[1] == by_amount.headline[1]
    assert by_age.headline[1].startswith("Largest: Amma Meat Suppliers Pvt Ltd ₹1,73,790; Raghavendra Rice Traders Pvt Ltd ₹1,47,934.50")
    assert table(by_age, "By vendor").rows[0][0] == "Srinivasa Beverages Co." and "longest overdue first" in by_age.headline[-1]


def test_petty_cash_by_payee_keeps_the_entries_with_no_payee(books):
    r = tools.call(books, "petty_cash", {"group_by": "paid_to"})
    t = table(r, "By paid to")
    assert round(sum(row[2] for row in t.rows), 2) == fact(r, "Petty cash spent") == 110770.00
    assert sum(row[1] for row in t.rows) == fact(r, "Entries") == 218
    assert rows_by_first(t)["(left blank in the sheet)"][1:3] == [11, 2420.00]
    assert "11 entries worth ₹2,420 have nothing in the 'Paid to' column." in r.warnings


def test_a_week_cut_short_by_the_period_is_not_called_the_worst_week(books):
    """30 Nov is a Monday: a 'week' of one day would always come last."""
    r = tools.call(books, "sales_summary", {"group_by": ["week"], **NOV})
    assert (fact(r, "Lowest week by net sales"), fact(r, "Lowest week, net sales")) == ("Week of 2 Nov 2026", 3233823.00)
    assert (fact(r, "Highest week by net sales"), fact(r, "Its net sales")) == ("Week of 9 Nov 2026", 3535160.00)
    assert any("only part of a week" in line for line in r.reading)
    assert round(sum(row[1] for row in table(r, "By week").rows), 2) == fact(r, "Net sales")          # the part weeks are still in the table


def test_bank_entries_for_one_outlet(books):
    """Money in for an outlet = its card and UPI settlements, cash deposits and its Swiggy and Zomato payouts (matched by UTR)."""
    koramangala = tools.call(books, "bank_summary", {"outlets": ["Koramangala"]})
    assert (fact(koramangala, "Money in"), fact(koramangala, "Money out"), fact(koramangala, "Transactions")) == (6187932.68, 603996.00, 246)
    e_city = tools.call(books, "bank_summary", {"outlets": ["Electronic City"]})
    assert (fact(e_city, "Money in"), fact(e_city, "Money out")) == (2091784.74, 910341.00)
    assert any("Salaries, vendor payments, GST" in line and "company as a whole" in line for line in koramangala.reading)
    assert fact(tools.call(books, "bank_summary", {"category": "rent", "outlets": ["Koramangala"]}), "Rent paid out") == 450000.00


def test_bank_payouts_means_swiggy_and_zomato_and_salaries_say_which_month_they_are_for(books):
    payouts = tools.call(books, "bank_summary", {"category": "payouts", **OCT})
    assert fact(payouts, "Swiggy payouts and Zomato payouts received") == 4457161.54 and fact(payouts, "Transactions") == 70
    salary = tools.call(books, "bank_summary", {"category": "salary", **OCT})
    assert salary.headline[0] == "Salaries paid out in October 2026: ₹32,40,000 across 1 bank entry."
    assert any("for the month before" in line and "BULK SALARY UPLOAD Sep26" in line for line in salary.reading)


def test_an_invoice_dated_after_the_books_close_is_pointed_out(books):
    for name in ("catering_receivables", "open_balances"):
        assert any("NO/CAT/260134" in w and "1 Dec 2026" in w and "₹54,600" in w for w in tools.call(books, name, {}).warnings), name
    assert any(n.count == 1 and "dated after the books close" in n.issue for n in books.notes)


def test_a_vendor_is_found_by_the_spelling_on_its_bills(books):
    r = tools.call(books, "vendor_payables", {"vendor": "ASHIRWAD OIL MILLS AND SONS"})
    assert (fact(r, "Vendors"), fact(r, "Bills"), fact(r, "Total outstanding")) == (1, 2, 496146.00)
    assert r.headline[0].startswith("You owe 1 vendor ₹4,96,146 across 2 bills")           # and not '1 vendors'
    for written in set(books.bills["name_on_bill"].astype(str).str.strip()):
        assert len(find_vendors(books, written)) >= 1, written              # a name cut short on a bill ('Sri Lakshmi') finds every vendor it fits


# --------------------------------------------------------------------------------------------------------------------- dates

@pytest.mark.parametrize("typed, first_day, last_day", [
    ("2026-10-05", "2026-10-05", "2026-10-05"), ("2026-10-05T00:00:00+05:30", "2026-10-05", "2026-10-05"),
    ("05/10/2026", "2026-10-05", "2026-10-05"), ("5.10.2026", "2026-10-05", "2026-10-05"),               # day first, as written in India
    ("2026-10", "2026-10-01", "2026-10-31"), ("Oct 2026", "2026-10-01", "2026-10-31"), ("October", "2026-10-01", "2026-10-31"),
])
def test_dates_are_read_day_first_and_a_month_means_the_whole_month(typed, first_day, last_day):
    assert to_date(typed, year=2026) == pd.Timestamp(first_day) and to_date(typed, end=True, year=2026) == pd.Timestamp(last_day)


@pytest.mark.parametrize("typed", ["garbage", "October", "32/13/2026"])
def test_a_date_that_cannot_be_read_is_asked_about_not_guessed(typed):
    with pytest.raises(AskError):
        to_date(typed)


def test_periods_at_the_edges_of_the_books(books):
    start, end, label, notes = resolve_period(books, "2026-11-30", "2026-11-01")
    assert (str(start.date()), str(end.date()), label) == ("2026-11-01", "2026-11-30", "November 2026") and "end first" in notes[0]
    start, end, label, notes = resolve_period(books, "2026-11-15", None)
    assert (str(start.date()), str(end.date())) == ("2026-11-15", "2026-11-30")
    start, end, label, notes = resolve_period(books, None, "2026-09-10")
    assert (str(start.date()), str(end.date())) == ("2026-09-01", "2026-09-10")
    start, end, label, notes = resolve_period(books, "2026-08-01", "2026-09-30")
    assert label == "September 2026" and notes == ["The books only cover 1 Sep 2026 to 30 Nov 2026; used September 2026."]
    for outside in (("2026-12-01", "2026-12-31"), ("2026-12-05", None), ("2026-07-01", "2026-07-31")):
        with pytest.raises(AskError, match="The books only cover"):
            resolve_period(books, *outside)
