"""Basic mode: answer the common questions from keywords alone when the language model cannot be reached.

It only recognises the everyday questions. It exists so the assistant still gives a right answer
(same query functions, same numbers) on a day the model is down or out of free quota.

It picks the report. The exact dates, the outlet and the other names in the question are then put in
by the same check that every model call goes through (books/asked.py).
"""
from __future__ import annotations

import calendar
import re

from . import tools

MONTHS = {"jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "jun": 6, "june": 6,
          "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
          "nov": 11, "november": 11, "dec": 12, "december": 12}          # 'may' is left out here: it is also an ordinary word
FOLLOW_UP = re.compile(r"^\s*(and|what about|how about|aur|same for|now|also|ok and|then)\b"
                       r"|^\s*(break|split|show|give|group)\s+(me\s+)?(that|it|this|those|them|the same)\b|^\s*(that|same)\b")
_BY = re.compile(r"\b(?:by|per|each|for each|across)\s+(outlet|channel|month|week|day|weekday|vendor|category|cashier|item|reason)s?\b"
                 r"|\b(outlet|channel|month|vendor|category|cashier)\s?wise\b")
_PAY_THEM = ("if we pay", "if i pay", "pay them", "pay all", "paying them", "after paying", "clear them")


def _period(text: str, hints: dict) -> dict:
    if "last month" in text or "this month" in text:
        return {"start_date": hints["last_month"][0], "end_date": hints["last_month"][1]}
    if "last week" in text:
        return {"start_date": hints["last_week"][0], "end_date": hints["last_week"][1]}
    months = [MONTHS[word] for word in re.findall(r"[a-z]+", text) if word in MONTHS]
    if not months:
        return {}
    first, last, year = min(months), max(months), hints["year"]           # 'September to November' is the three months
    return {"start_date": f"{year}-{first:02d}-01", "end_date": f"{year}-{last:02d}-{calendar.monthrange(year, last)[1]:02d}"}


def _outlets(text: str, names) -> list[str]:
    """Outlets named in the question: the full name, or its first word when that is enough ('HSR', 'Electronic').

    Spaces inside a name do not matter: 'White field', 'Indira nagar' and 'JPNagar' all count.
    """
    said = text.split()
    joined = {"".join(said[i:i + n]) for n in (1, 2, 3) for i in range(len(said) - n + 1)}
    found = []
    for name in names:
        words = name.lower().split()
        forms = {" ".join(words)} | ({words[0]} if len(words) > 1 and len(words[0]) >= 3 else set())
        forms |= {"ecity", "e city"} if name == "Electronic City" else set()
        if any(f" {form} " in text for form in forms) or "".join(words) in joined:
            found.append(name)
    return found


def guess(question: str, hints: dict, outlets=(), before=None) -> list[tuple[str, dict]]:
    """The function to run for a question, or an empty list if it is not one of the everyday ones.

    `before` is the calls behind the previous answer in the chat, so a short follow-up can build on it.
    """
    text = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", question.lower()).split()) + " "
    calls = _again(text, outlets, before) if before else None
    if calls is None:
        calls = _everyday(text, hints, before or ())
    named = _outlets(text, outlets)
    for name, args in calls if named else ():
        if "outlets" not in tools.TOOLS[name][2]:
            return []                       # the question is about one outlet and this report cannot be narrowed to it: do not answer for all
        args["outlets"] = named
        if len(named) == 1 and args.get("group_by") == ["outlet"]:
            del args["group_by"]            # one outlet: there is nothing to rank it against
    return calls


def _again(text: str, outlets, before) -> list[tuple[str, dict]] | None:
    """'And November?', 'break that down by outlet': the report of the question before, with what this one changes.

    None when the message is not a short follow-up, or when it names a subject of its own ('and the vendors?').
    """
    if not FOLLOW_UP.search(text) or len(text.split()) > 9:
        return None
    by = _BY.search(text)
    bare = _BY.sub(" ", text)
    for name in list(outlets) + ["zomato", "swiggy", "dine in", "takeaway", "catering", "last month", "last week", *MONTHS]:
        for form in {name.lower(), name.lower().split()[0]}:
            bare = bare.replace(f" {form} ", "  ")
    if _everyday(f" {bare} ", {"last_month": ("", ""), "last_week": ("", ""), "year": 0}, before):
        return None
    calls = [(name, dict(args)) for name, args in before if name in tools.TOOLS]
    wanted = (by.group(1) or by.group(2)) if by else None
    for name, args in calls if wanted else ():
        takes = tools.TOOLS[name][2]
        group = takes.get("group_by")
        if group and group["type"] == "array":
            args["group_by"] = [wanted]
        elif group and wanted in group.get("enum", ()):
            args["group_by"] = wanted
        elif wanted == "outlet" and "by_outlet" in takes:
            args["by_outlet"] = True
        else:
            return []                       # this report cannot be split that way: say so, do not answer something else
    return calls


def _everyday(text: str, hints: dict, before=()) -> list[tuple[str, dict]]:
    period = _period(text, hints)
    has = lambda *words: any(w in text for w in words)
    late = has("overdue", "over due", " late ", "past due")

    if has(*_PAY_THEM) and not has("zomato", "swiggy", "catering"):
        was_late = any(name == "vendor_payables" and args.get("status") == "overdue" for name, args in before)
        return [("cash_after_paying", {"pay": "overdue" if late or (was_late and not has("everything", "outstanding")) else "all_outstanding"})]
    payout_words = has("payout", "settlement", " paid ", " pay ", " pays ", "received", "receive", "short", "gap", "deposit", "owe", "pending", "aggregator")
    sales_words = has(" sales", " sold ", "revenue", " orders", "order value", "commission")
    if has("zomato", "swiggy", "aggregator", "payout", "settlement") and (payout_words or not sales_words) and not has(" sales by", "commission"):
        which = "zomato" if "zomato" in text and "swiggy" not in text else "swiggy" if "swiggy" in text and "zomato" not in text else "both"
        args = {"aggregator": which, **period}
        if has("each outlet", "per outlet", "by outlet", "outlet wise", "outletwise", "which outlet", "gap"):
            args["by_outlet"] = True
        return [("aggregator_payouts", args)]
    if has("vendor", "supplier", "payable", "we owe", "bills"):
        if has("cash", "bank", "afford", "if we pay", "pay them", "pay all"):
            return [("cash_after_paying", {"pay": "overdue" if "overdue" in text else "all_outstanding"})]
        return [("vendor_payables", {"status": "overdue" if late else "outstanding"})]
    if has("chase", "follow up", "owes us", "owe us", "owed to us", "receivable"):
        return [("money_to_chase", {})]
    if has("catering") and not sales_words:
        return [("catering_receivables", {"status": "past_due" if late else "outstanding"})]
    if has("petty"):
        return [("petty_cash", period)]
    if has("variance", "cash short", "shortage", "cashier", "upi mismatch", "cash difference", "cash mismatch"):
        return [("cash_upi_variance", {**period, "group_by": "cashier" if "cashier" in text else "outlet"})]
    if has("bank", "balance", " rent ", "salar", "payroll", "wages", "electricity", "gst paid"):
        category = "rent" if has(" rent ") else "salary" if has("salar", "payroll", "wages") else "electricity" if has("electricity") else "gst" if has(" gst ") else None
        return [("bank_summary", {**period, **({"category": category} if category else {})})]
    if has("purchase", "bought", "spend on"):
        return [("purchases_summary", period)]
    if has("outlet", "sales", "sold", " sell", "revenue", "best", "worst", "channel", "dine in", "takeaway"):
        several_months = period and period["start_date"][:7] != period["end_date"][:7]
        one_channel = has("zomato", "swiggy", "dine in", "takeaway", "catering") and not has("outlet", "best", "worst", "channel")
        group = "channel" if has("channel") and "outlet" not in text \
            else "day" if has("which day", "best day", "worst day", "by day", "day wise", "daily") \
            else "month" if has("month wise", "by month", "each month", "trend") or (several_months and "outlet" not in text) else "outlet"
        return [("sales_summary", {**period} if one_channel and group == "outlet" else {**period, "group_by": [group]})]
    if has("data quality", "messy", "clean", "trust", "problem", "issues", "mistakes", "errors in"):
        return [("data_quality", {})]
    if has("summary", "overview", "position", "how are we doing", "where do we stand"):
        return [("open_balances", {})]
    return []
