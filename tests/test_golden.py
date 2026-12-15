"""The sample and bonus questions from the brief.

The expected figures were worked out separately from the raw tabs of the workbook, in throwaway analysis
scripts written before any of the query code existed, so these tests compare two independent routes.
"""
import pytest

from books import tools
from tests.conftest import fact, rows_by_first, table

OCT = {"start_date": "2026-10-01", "end_date": "2026-10-31"}
NOV = {"start_date": "2026-11-01", "end_date": "2026-11-30"}


# ---- "How much did Zomato pay us in October, and does it match our sales?"

def test_zomato_paid_in_october(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", **OCT})
    assert fact(r, "Zomato amount received in the bank") == 2300066.65
    assert fact(r, "Bank credits") == 38
    assert fact(r, "Settlements") == 40
    assert fact(r, "Zomato net sales for October 2026") == 2883611.00
    assert fact(r, "Zomato net sales on those same order days") == 3227579.00
    assert fact(r, "Net order value on the settlement statements") == 3227579.00
    assert fact(r, "Less: Commission") == 645515.80
    assert fact(r, "Less: GST on commission") == 116192.84
    assert fact(r, "Less: Penalties") == 10450.00
    assert fact(r, "Less: Ads and promotions") == 32000.00
    assert fact(r, "Less: TDS") == 3227.59
    assert fact(r, "Payout expected after deductions") == 2420192.77
    assert fact(r, "Short by") == 120126.12
    assert fact(r, "Order days these settlements cover") == "21 Sep to 25 Oct 2026"


def test_zomato_october_shortfall_is_three_settlements(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", **OCT})
    problems = table(r, "Payouts not received or short")
    got = sorted((row[1], row[6], row[7]) for row in problems.rows)
    assert got == [("Malleshwaram", 55161.85, "Not received"), ("Whitefield", 1200.00, "Short received"),
                   ("Whitefield", 63764.27, "Not received")]
    assert round(sum(row[6] for row in problems.rows), 2) == 120126.12


def test_zomato_timing_bridge_adds_up(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", **OCT})
    october, before, after = (fact(r, "Zomato net sales for October 2026"), fact(r, "Timing: sales before the period"),
                              fact(r, "Timing: sales in the period paid after"))
    assert (before, after) == (867752.00, 523784.00)
    assert october + before - after == fact(r, "Zomato net sales on those same order days")


def test_zomato_by_order_weeks(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", "basis": "order_weeks", **OCT})
    assert fact(r, "Zomato amount received in the bank") == 2363903.06
    assert fact(r, "Payout expected after deductions") == 2425864.91
    assert fact(r, "Short by") == 61961.85
    assert fact(r, "Zomato net sales on those same order days") == 3238224.00


# ---- "Compare Zomato payouts to sales for each outlet in October. Which gap is biggest?"

ZOMATO_OCT_BY_OUTLET = {   # outlet: (October sales, received in October, gap)
    "Whitefield": (378344.00, 249870.73, 128473.27), "Malleshwaram": (320316.00, 218981.36, 101334.64),
    "Koramangala": (458503.00, 380516.39, 77986.61), "Indiranagar": (426907.00, 353972.64, 72934.36),
    "Jayanagar": (366735.00, 313996.51, 52738.49), "HSR Layout": (348338.00, 296029.22, 52308.78),
    "Electronic City": (283140.00, 233671.09, 49468.91), "JP Nagar": (301328.00, 253028.71, 48299.29),
}


def test_zomato_gap_by_outlet(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", "by_outlet": True, **OCT})
    by_outlet = rows_by_first(table(r, "By outlet"))
    assert set(by_outlet) == set(ZOMATO_OCT_BY_OUTLET)
    for outlet, (sales, received, gap) in ZOMATO_OCT_BY_OUTLET.items():
        assert tuple(round(float(v), 2) for v in by_outlet[outlet][1:4]) == (sales, received, gap), outlet
    assert fact(r, "Outlet with the biggest gap") == "Whitefield"
    assert fact(r, "Its gap") == 128473.27
    assert fact(r, "Its unexplained shortfall") == 64964.27
    assert by_outlet["Whitefield"][4] == 33.96
    # the per-outlet rows add back to the totals
    assert round(sum(v[0] for v in ZOMATO_OCT_BY_OUTLET.values()), 2) == fact(r, "Zomato net sales for October 2026")
    assert round(sum(v[1] for v in ZOMATO_OCT_BY_OUTLET.values()), 2) == fact(r, "Zomato amount received in the bank")


def test_zomato_gap_other_reading_is_reported(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", "by_outlet": True, **OCT})
    assert fact(r, "Biggest gap under the other reading") == "Malleshwaram"
    assert fact(r, "Gap under the other reading") == 101110.32


def test_swiggy_october_and_november(books):
    r = tools.call(books, "aggregator_payouts", {"aggregator": "swiggy", **OCT})
    assert fact(r, "Swiggy amount received in the bank") == 2157094.89
    assert fact(r, "Payout expected after deductions") == 2160244.89
    r = tools.call(books, "aggregator_payouts", {"aggregator": "swiggy", **NOV})
    assert fact(r, "Swiggy amount received in the bank") == 2117388.93
    assert fact(r, "Bank credits") == 32
    assert fact(r, "Short by") == 0


# ---- "Which vendors haven't we paid, and how much do we owe them?"

def test_unpaid_vendors(books):
    r = tools.call(books, "vendor_payables", {})
    assert fact(r, "Vendors") == 41
    assert fact(r, "Bills") == 68
    assert fact(r, "Total outstanding") == 4211215.50
    assert fact(r, "Of which overdue") == 1860082.70
    assert fact(r, "Of which not yet due") == 2351132.80
    vendors = table(r, "By vendor")
    assert len(vendors.rows) == 41
    assert [(row[0], row[2]) for row in vendors.rows[:5]] == [
        ("Ashirwad Oil Mills & Sons", 496146.00), ("Om Sai Wholesale Traders Agencies", 418225.50),
        ("Malnad Oil Mills Pvt Ltd", 328566.00), ("Sri Renuka Dairy Products Agencies", 288970.50),
        ("Amma Meat Suppliers Pvt Ltd", 232970.00)]
    assert round(sum(row[2] for row in vendors.rows), 2) == 4211215.50


def test_unpaid_includes_part_paid_bills(books):
    bills = books.bills[books.bills["balance"] > 0.005]
    assert (len(bills), int((bills["paid"] > 0).sum()), int((bills["paid"] == 0).sum())) == (68, 13, 55)


# ---- "Which vendors are overdue, and what happens to cash if we pay them all this week?"

def test_overdue_vendors(books):
    r = tools.call(books, "vendor_payables", {"status": "overdue"})
    assert fact(r, "Vendors") == 31
    assert fact(r, "Bills") == 39
    assert fact(r, "Of which overdue") == 1860082.70
    assert fact(r, "Overdue 1-30 days") == 1257222.10
    assert fact(r, "Overdue 31-60 days") == 326424.80
    assert fact(r, "Overdue 61-90 days") == 276435.80
    assert fact(r, "Oldest overdue, days late") == 89
    assert "Srinivasa Beverages Co." in fact(r, "Oldest overdue bill")
    assert "Srinivasa Cleaning Supplies & Sons" in fact(r, "Oldest overdue bill")
    top = table(r, "By vendor").rows[:3]
    assert [(row[0], row[3]) for row in top] == [("Amma Meat Suppliers Pvt Ltd", 173790.00),
                                                 ("Raghavendra Rice Traders Pvt Ltd", 147934.50),
                                                 ("Om Sai Wholesale Traders Agencies", 142086.00)]


def test_cash_after_paying_overdue(books):
    r = tools.call(books, "cash_after_paying", {"pay": "overdue"})
    assert fact(r, "Bank balance on 30 Nov 2026") == 19165031.95
    assert fact(r, "Vendor bills overdue") == 1860082.70
    assert fact(r, "Bank balance after paying them") == 17304949.25
    assert fact(r, "Vendors to pay") == 31
    assert fact(r, "Bills to pay") == 39


def test_cash_after_paying_everything(books):
    r = tools.call(books, "cash_after_paying", {"pay": "all_outstanding"})
    assert fact(r, "Bank balance after paying them") == round(19165031.95 - 4211215.50, 2)


def test_cash_estimates_are_marked_as_estimates(books):
    r = tools.call(books, "cash_after_paying", {})
    estimates = {f.label: f.value for f in r.facts if f.estimate}
    assert sorted(estimates.values()) == [999246.99, 1845000.00, 3240000.00, 13219196.24]
    assert all("estimate" in str(item.get("note", "")) for item in r.for_llm()["facts"] if item["label"] in estimates)


# ---- "Which outlet did best last month?"

def test_best_outlet_november(books):
    r = tools.call(books, "sales_summary", {"group_by": ["outlet"], **NOV})
    assert fact(r, "Highest outlet by net sales") == "Koramangala"
    assert fact(r, "Its net sales") == 2401319.00
    assert fact(r, "Lowest outlet by net sales") == "Electronic City"
    assert fact(r, "Net sales") == 14588351.00
    outlets = table(r, "By outlet").rows
    assert [(row[0], row[1]) for row in outlets[:2]] == [("Koramangala", 2401319.00), ("Indiranagar", 2348949.00)]
    assert (outlets[-1][0], outlets[-1][1]) == ("Electronic City", 874074.00)
    by_name = {row[0]: row for row in outlets}
    assert by_name["Koramangala"][-2:] == [2910851.00, -17.50]      # October sales, change
    assert by_name["Jayanagar"][-1] == -2.69


@pytest.mark.parametrize("month, start, end, net", [("Sep", "2026-09-01", "2026-09-30", None), ("Oct", "2026-10-01", "2026-10-31", 2910851.00)])
def test_koramangala_leads_every_month(books, month, start, end, net):
    r = tools.call(books, "sales_summary", {"group_by": ["outlet"], "start_date": start, "end_date": end})
    assert fact(r, "Highest outlet by net sales") == "Koramangala"
    if net:
        assert fact(r, "Its net sales") == net
