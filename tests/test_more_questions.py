"""More questions than the brief's samples. As in test_golden.py, the expected figures were worked out
separately, straight from the raw tabs, and are compared here with what the query functions return."""
from books import tools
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
