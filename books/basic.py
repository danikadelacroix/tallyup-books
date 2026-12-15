"""Basic mode: answer the common questions from keywords alone when the language model cannot be reached.

It only recognises the everyday questions. It exists so the assistant still gives a right answer
(same query functions, same numbers) on a day the model is down or out of free quota.
"""
from __future__ import annotations

import calendar
import re

_MONTHS = {"sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
           "aug": 8, "august": 8, "dec": 12, "december": 12}


def _period(text: str, hints: dict) -> dict:
    if "last month" in text or "this month" in text:
        return {"start_date": hints["last_month"][0], "end_date": hints["last_month"][1]}
    if "last week" in text:
        return {"start_date": hints["last_week"][0], "end_date": hints["last_week"][1]}
    for word in re.findall(r"[a-z]+", text):
        if word in _MONTHS:
            month, year = _MONTHS[word], hints["year"]
            return {"start_date": f"{year}-{month:02d}-01", "end_date": f"{year}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"}
    return {}


def guess(question: str, hints: dict) -> list[tuple[str, dict]]:
    """The function to run for a question, or an empty list if it is not one of the everyday ones."""
    text = " " + re.sub(r"[^a-z0-9 ]", " ", question.lower()) + " "
    period = _period(text, hints)
    has = lambda *words: any(w in text for w in words)

    if has("zomato", "swiggy", "aggregator", "payout", "settlement") and not has(" sales by", "commission"):
        which = "zomato" if "zomato" in text and "swiggy" not in text else "swiggy" if "swiggy" in text and "zomato" not in text else "both"
        args = {"aggregator": which, **period}
        if has("each outlet", "per outlet", "by outlet", "outlet wise", "outletwise", "which outlet", "gap"):
            args["by_outlet"] = True
        return [("aggregator_payouts", args)]
    if has("vendor", "supplier", "payable", "we owe", "bills"):
        if has("cash", "bank", "afford", "if we pay", "pay them", "pay all"):
            return [("cash_after_paying", {"pay": "overdue" if "overdue" in text else "all_outstanding"})]
        return [("vendor_payables", {"status": "overdue" if has("overdue", "late", "past due") else "outstanding"})]
    if has("chase", "follow up", "owes us", "owe us", "owed to us", "receivable"):
        return [("money_to_chase", {})]
    if has("catering"):
        return [("catering_receivables", {"status": "past_due" if has("overdue", "late", "past due") else "outstanding"})]
    if has("petty"):
        return [("petty_cash", period)]
    if has("variance", "cash short", "shortage", "cashier", "upi mismatch"):
        return [("cash_upi_variance", {**period, "group_by": "cashier" if "cashier" in text else "outlet"})]
    if has("bank", "balance", "rent", "salary", "salaries", "electricity", "gst paid"):
        category = next((c for c in ("rent", "salary", "electricity", "gst") if c in text), None)
        return [("bank_summary", {**period, **({"category": category} if category else {})})]
    if has("purchase", "bought", "spend on"):
        return [("purchases_summary", period)]
    if has("outlet", "sales", "sold", "revenue", "best", "worst", "channel", "dine in", "takeaway"):
        group = "channel" if has("channel", "dine in", "takeaway") and "outlet" not in text else "month" if has("month wise", "by month", "each month", "trend") else "outlet"
        return [("sales_summary", {**period, "group_by": [group]})]
    if has("data quality", "messy", "clean", "trust", "problems in the data"):
        return [("data_quality", {})]
    if has("summary", "overview", "position", "how are we doing", "where do we stand"):
        return [("open_balances", {})]
    return []
