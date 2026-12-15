"""One test for each kind of mess found in the workbook."""
import pandas as pd

from books import tools
from books.clean import parse_day_first
from tests.conftest import fact, table


def test_invoice_dates_typed_as_text_are_read_day_first(books):
    bills = books.bills
    as_text = bills[bills["invoice_date_raw"].map(lambda v: isinstance(v, str))]
    assert len(as_text) == 40
    assert bills["invoice_date"].notna().all()
    # proof they were read the right way round: invoice date + credit days is the due date on all 150 bills
    assert (bills["invoice_date"] + pd.to_timedelta(bills["credit_days"], unit="D") == bills["due_date"]).all()
    assert parse_day_first("02/09/26") == pd.Timestamp("2026-09-02")
    assert parse_day_first("02-09-2026") == pd.Timestamp("2026-09-02")
    assert parse_day_first("2 Sep 2026") == pd.Timestamp("2026-09-02")


def test_vendor_names_spelt_differently_are_matched_on_vendor_id(books):
    bills = books.bills
    assert int((bills["name_on_bill"].astype(str).str.strip() != bills["vendor"]).sum()) == 49
    assert bills["vendor_id"].isin(books.vendors["vendor_id"]).all()
    # one name per vendor ID in every answer
    assert bills.groupby("vendor_id")["vendor"].nunique().max() == 1


def test_green_valley_is_five_different_vendors(books):
    """'Green Valley' on a bill could be any of five suppliers we buy from; an answer must not merge them."""
    green = books.vendors[books.vendors["vendor"].str.contains("Green Valley")]
    billed = sorted(set(green["vendor_id"]) & set(books.bills["vendor_id"]))
    assert billed == ["V003", "V017", "V035", "V046", "V049"]
    r = tools.call(books, "vendor_payables", {"vendor": "Green Valley"})
    assert any("'Green Valley' matches 5 vendors" in line for line in r.warnings)
    assert fact(r, "Vendors") == 5 and len(table(r, "By vendor").rows) == 5
    one = tools.call(books, "vendor_payables", {"vendor": "V049"})
    assert fact(one, "Vendors") == 1 and table(one, "By vendor").rows[0][0] == "Green Valley Beverages"


def test_outlet_codes_in_petty_cash(books):
    petty = books.petty
    assert int((petty["outlet_raw"] != petty["outlet"]).sum()) == 24
    assert set(petty["outlet"]) <= set(books.outlet_names)
    by_outlet = tools.call(books, "petty_cash", {"group_by": "outlet"})
    assert len(table(by_outlet, "By outlet").rows) == 8


def test_misspelt_outlets_in_cash_upi_variance(books):
    variance = books.variance
    wrong = variance[variance["outlet_raw"] != variance["outlet"]]
    assert len(wrong) == 11
    assert set(wrong["outlet_raw"]) == {"Indira Nagar", "Malleswaram", "Kormangala"}
    assert set(variance["outlet"]) <= set(books.outlet_names)


def test_a_misspelt_outlet_in_a_question_still_works(books):
    right = tools.call(books, "sales_summary", {"outlets": ["Koramangala"]})
    for typed in ("kormangala", "Koramangla", "BLR01", "koramangala "):
        assert fact(tools.call(books, "sales_summary", {"outlets": [typed]}), "Net sales") == fact(right, "Net sales")


def test_settlements_are_mapped_from_restaurant_ids(books):
    payouts = books.payouts
    assert len(payouts) == 208
    assert payouts["outlet"].notna().all() and set(payouts["outlet"]) == set(books.outlet_names)


def test_cash_deposits_named_by_cashier_are_mapped_to_outlets(books):
    deposits = books.bank[books.bank["category"] == "cash_deposit"]
    assert len(deposits) == 288 and deposits["outlet"].notna().all()


def test_every_vendor_payment_in_the_bank_is_tied_to_a_vendor(books):
    payments = books.bank[books.bank["category"] == "vendor_payment"]
    assert len(payments) == 90 and payments["vendor_id"].notna().all()
    assert payments["vendor_matched_by"].value_counts().to_dict() == {"reference": 84, "invoice": 3, "name": 3}
    paid_bank = payments.groupby("vendor_id")["debit"].sum().round(2)
    paid_bills = books.bills.groupby("vendor_id")["paid"].sum().round(2)
    paid_bills = paid_bills[paid_bills > 0]
    assert paid_bank.to_dict() == paid_bills.to_dict()


def test_every_bank_row_is_classified(books):
    assert (books.bank["category"] != "other").all()


def test_part_paid_catering_invoices_past_due_are_counted_as_past_due(books):
    r = tools.call(books, "catering_receivables", {"status": "past_due"})
    assert fact(r, "Invoices") == 7
    assert fact(r, "Balance to collect") == 447156.50
    statuses = [row[-1] for row in table(r, "Invoices").rows]
    assert sorted(statuses) == ["Overdue"] * 4 + ["Part paid"] * 3
    assert any("Part paid" in w for w in r.warnings)


def test_bills_due_on_the_as_of_day_are_not_overdue(books):
    r = tools.call(books, "vendor_payables", {"status": "overdue"})
    assert any("4 bills worth ₹3,69,544.90 fall due on 30 Nov 2026" in w for w in r.warnings)
    due_soon = tools.call(books, "vendor_payables", {"status": "due_soon", "due_within_days": 0})
    assert fact(due_soon, "Bills") == 4 and fact(due_soon, "Total outstanding") == 369544.90


def test_formula_columns_are_recomputed_not_trusted(books):
    bills, payouts = books.bills, books.payouts
    assert (bills["balance"] - bills["balance_sheet"]).abs().max() < 0.011
    assert (bills["total"] - bills["total_sheet"]).abs().max() < 0.011
    assert (payouts["expected"] - payouts["expected_sheet"]).abs().max() < 0.011


def test_a_period_outside_the_books_is_refused(books):
    import pytest
    from books.core import AskError
    with pytest.raises(AskError, match="only cover 1 Sep 2026 to 30 Nov 2026"):
        tools.call(books, "sales_summary", {"start_date": "2026-12-01", "end_date": "2026-12-31"})
    clipped = tools.call(books, "sales_summary", {"start_date": "2026-08-01", "end_date": "2026-09-30"})
    assert any("only cover" in line for line in clipped.reading)


def test_data_quality_report_lists_the_problems(books):
    r = tools.call(books, "data_quality", {})
    assert fact(r, "Tie-out checks passing") == fact(r, "Tie-out checks run") == 14
    assert len(table(r, "Data problems").rows) == fact(r, "Kinds of data problem found") >= 9
