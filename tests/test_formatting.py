import pandas as pd

from books.core import count, indian, inr, span


def test_indian_grouping():
    assert indian(2300066.65) == "23,00,066.65"
    assert indian(2883611.0) == "28,83,611"
    assert indian(19165031.95) == "1,91,65,031.95"
    assert indian(999) == "999" and indian(1000) == "1,000" and indian(100000) == "1,00,000"
    assert indian(4211215.5) == "42,11,215.50"
    assert inr(-12370) == "-₹12,370" and inr(0) == "₹0"


def test_period_labels():
    assert span(pd.Timestamp("2026-10-01"), pd.Timestamp("2026-10-31")) == "October 2026"
    assert span(pd.Timestamp("2026-10-01"), pd.Timestamp("2026-10-29")) == "1 to 29 Oct 2026"
    assert span(pd.Timestamp("2026-09-21"), pd.Timestamp("2026-10-25")) == "21 Sep to 25 Oct 2026"


def test_singular_and_plural():
    assert count(1, "day") == "1 day" and count(58, "day") == "58 days"
