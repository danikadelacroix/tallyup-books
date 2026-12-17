"""The list of questions the assistant can answer, as functions the model can pick from.

Each entry pairs a tested query function with the description and argument schema the
model sees. The model only chooses a function and its arguments; the function does the maths.
"""
from __future__ import annotations

from .clean import Books
from .core import AskError, Result
from .queries.aggregators import aggregator_payouts
from .queries.bank import bank_summary
from .queries.cashdesk import cash_upi_variance, petty_cash
from .queries.overview import data_quality, open_balances
from .queries.receivables import catering_receivables, money_to_chase
from .queries.sales import sales_summary
from .queries.vendors import cash_after_paying, purchases_summary, vendor_payables
from .sqltool import describe, run_sql


def _text(description, choices=None):
    return {"type": "string", "description": description} | ({"enum": choices} if choices else {})


def _flag(description):
    return {"type": "boolean", "description": description}


def _number(description):
    return {"type": "integer", "description": description}


def _many(description):
    return {"type": "array", "items": {"type": "string"}, "description": description}


START = _text("First day of the period, YYYY-MM-DD. Leave out for the start of the books.")
END = _text("Last day of the period, YYYY-MM-DD. Leave out for the end of the books.")
OUTLETS = _many("Outlet names to limit to. Leave out for all outlets.")
VENDOR = _text("A vendor name, part of a name, or a vendor ID like V012. Leave out for all vendors.")
CATEGORY = _text("A purchase category such as Dairy, Meat & Poultry, Packaging, Groceries & Staples. Leave out for all.")
BILL_TO = _text("Where the bill was raised to: an outlet name, 'Central Kitchen' or 'Staff Canteen'. Leave out for all.")

TOOLS: dict[str, tuple] = {
    "sales_summary": (sales_summary, (
        "Sales from the POS: net sales, orders, average order value, discounts, and (if asked) how customers paid "
        "or what Swiggy and Zomato charged. Use for best or worst outlet, channel mix, trends by month, week, day or weekday, "
        "and comparisons between outlets or channels."), {
        "start_date": START, "end_date": END,
        "group_by": _many("Up to two of: outlet, channel, month, week, day, weekday. Leave out for one total."),
        "outlets": OUTLETS,
        "channels": _many("Any of: Dine-in, Takeaway, Swiggy, Zomato, Catering. 'delivery' means Swiggy and Zomato."),
        "view": _text("basic = sales figures; payments = cash, UPI, card and credit split; aggregator_costs = commission, GST on it and penalties.",
                      ["basic", "payments", "aggregator_costs"]),
        "rank_by": _text("What 'best' means. Default net (net sales).", ["net", "gross", "orders", "avg_order_value", "discounts", "after_charges"]),
    }),
    "aggregator_payouts": (aggregator_payouts, (
        "What Swiggy and Zomato actually paid into the bank, compared with the sales they owe for: deductions, expected payout, "
        "amounts short or never received, and the gap for each outlet. Use for any question about aggregator payouts, settlements, "
        "or whether payouts match sales."), {
        "aggregator": _text("Which aggregator.", ["swiggy", "zomato", "both"]),
        "start_date": START, "end_date": END,
        "basis": _text("paid_in_period (default) = money that reached the bank in the period. order_weeks = settlements for order weeks that overlap the period, whenever they were paid.",
                       ["paid_in_period", "order_weeks"]),
        "by_outlet": _flag("True to compare payouts with sales for each outlet and find the biggest gap."),
        "outlets": OUTLETS,
    }),
    "vendor_payables": (vendor_payables, (
        "Vendor bills not yet paid in full: who is owed, how much, how overdue. Use for unpaid vendors, overdue vendors, "
        "ageing, what falls due soon, or what one vendor is owed."), {
        "status": _text("outstanding = every bill with a balance (default); overdue = past the due date; not_yet_due; due_soon = due in the next few days.",
                        ["outstanding", "overdue", "not_yet_due", "due_soon"]),
        "vendor": VENDOR, "category": CATEGORY, "bill_to": BILL_TO,
        "due_within_days": _number("With status due_soon: how many days ahead to look. Default 7."),
        "sort_by": _text("amount (default) or oldest.", ["amount", "oldest"]),
    }),
    "cash_after_paying": (cash_after_paying, (
        "What happens to the bank balance if vendor bills are paid now. Lists what would be paid and the balance left. "
        "Use for 'what if we pay them all', 'can we afford to clear the overdue bills'."), {
        "pay": _text("Which bills to pay: overdue (default), all_outstanding, or overdue_and_next_7_days.",
                     ["overdue", "all_outstanding", "overdue_and_next_7_days"]),
        "vendor": VENDOR, "category": CATEGORY, "bill_to": BILL_TO,
    }),
    "purchases_summary": (purchases_summary, (
        "What was bought: purchase bills by invoice date, grouped by category, vendor, location or month, with how much of it is paid."), {
        "start_date": START, "end_date": END,
        "group_by": _text("Default category.", ["category", "vendor", "bill_to", "month"]),
        "vendor": VENDOR, "category": CATEGORY, "bill_to": BILL_TO,
    }),
    "catering_receivables": (catering_receivables, (
        "Catering invoices and what clients still owe: outstanding, past due or not yet due, by client and invoice."), {
        "status": _text("outstanding (default), past_due, not_due, or all (every invoice, including paid ones).",
                        ["outstanding", "past_due", "not_due", "all"]),
        "client": _text("Part of a catering client's name. Leave out for all clients."),
        "outlets": OUTLETS,
    }),
    "money_to_chase": (money_to_chase, (
        "Everything owed to the business that is late, in one list: aggregator payouts never received or short-paid, and catering "
        "invoices past due, with a ready follow-up message for each party. Use for 'who owes us money', 'what should I follow up on'."), {}),
    "cash_upi_variance": (cash_upi_variance, (
        "Days when the cash counted or the UPI report did not match the POS: shortages and excesses by outlet, cashier, month or reason. "
        "Use for 'which cashier or outlet is short the most' (group_by cashier or outlet)."), {
        "start_date": START, "end_date": END, "outlets": OUTLETS,
        "cashier": _text("A cashier's first name. Leave out for all."),
        "group_by": _text("Default outlet.", ["outlet", "cashier", "month", "reason"]),
    }),
    "petty_cash": (petty_cash, (
        "Petty cash spent at the outlets, by outlet, item, month, cashier or payee, and how much has no bill."), {
        "start_date": START, "end_date": END, "outlets": OUTLETS,
        "group_by": _text("Default outlet.", ["outlet", "item", "month", "cashier", "paid_to"]),
        "only_without_bill": _flag("True to look only at spends that have no bill."),
    }),
    "bank_summary": (bank_summary, (
        "The bank account: balance, money in and money out for a period, by type (salaries, rent, electricity, GST, vendor payments, "
        "card and UPI settlements, cash deposits, aggregator payouts, catering receipts) or by month. Use for bank balance, rent, "
        "salaries, electricity, GST paid, cash deposited."), {
        "start_date": START, "end_date": END,
        "category": _text("One type only, e.g. rent, salary, electricity, gst, vendor payments, cash deposits, upi, card, bank charges."),
        "group_by": _text("Default category.", ["category", "month", "outlet"]),
        "outlets": _many("Outlet names, for entries that belong to one outlet: rent, electricity, card and UPI settlements, cash deposits, "
                         "Swiggy and Zomato payouts. Leave out for the whole company."),
    }),
    "open_balances": (open_balances, (
        "The overall position on the last day of the books: bank balance, total owed to vendors, total owed by catering clients "
        "and aggregators. Use for 'how are we doing', 'what do we owe and what are we owed', 'summary'."), {}),
    "data_quality": (data_quality, (
        "The messy or inconsistent rows found in the workbook and how each is handled, plus the checks that the totals agree. "
        "Use for 'is the data clean', 'what problems did you find', 'can I trust these numbers'."), {}),
    "run_sql": (run_sql, (
        "LAST RESORT. Use only when none of the functions above can answer, for example a question about seats, managers, "
        "a count of days meeting a condition, or looking up particular rows. It can look things up and count; it cannot add up "
        "money (SUM or AVG of a rupee column is refused), because every total has its own function above. "
        "Runs one read-only SQLite SELECT on these tables (dates are text YYYY-MM-DD; all amounts are rupees):\n" + describe()), {
        "sql": _text("One SQLite SELECT statement. Give every output column a clear name with AS. No more than 50 rows."),
        "what": _text("A short plain-language title for what the query works out, e.g. 'Days Indiranagar crossed 1,00,000 in net sales'."),
    }),
}


def declarations() -> list[dict]:
    """The function list as name, description and a JSON-schema of arguments (the model client adapts it to the API)."""
    return [{"name": name, "description": description, "parameters": {"type": "object", "properties": properties}}
            for name, (_, description, properties) in TOOLS.items()]


_WRAPPERS = ("function_call", "arguments", "args", "parameters", "params", "input")


def _belongs_to(value, declared: dict, taken: set) -> tuple[str, str] | None:
    """Where a value sent under an unknown name belongs, when that is certain.

    'type': 'overdue' can only be the status, because 'overdue' is one of the fixed choices of exactly one argument.
    Anything less certain is not moved.
    """
    one = value[0] if isinstance(value, (list, tuple)) and len(value) == 1 else value
    if not isinstance(one, str):
        return None
    one = one.strip().lower()
    homes = [key for key, spec in declared.items() if key not in taken and one in spec.get("enum", [])]
    return (homes[0], one) if len(homes) == 1 else None


def clean_args(name: str, args: dict | None) -> dict:
    """Drop empty arguments, mend the two slips that are safe to mend, and refuse an argument the report does not have.

    Quietly ignoring an unknown argument would be the dangerous kind of helpful: asked for rent at one outlet,
    the report would run for all of them and the reply would still read as if it were for that outlet.
    """
    declared = TOOLS[name][2]
    given = dict(args or {})
    for key in [k for k in given if k not in declared and k.lower() in _WRAPPERS and isinstance(given[k], dict)]:
        given = {**given.pop(key), **given}               # the arguments arrived one level down
    cleaned = {}
    for key, value in given.items():
        if value is None or value == "" or (isinstance(value, (list, tuple)) and not [v for v in value if str(v).strip()]):
            continue
        if key not in declared:
            home = _belongs_to(value, declared, set(given) | set(cleaned))
            if home is None:
                raise AskError(f"The {name} report cannot be narrowed by '{key}'. It takes: {', '.join(declared) or 'no options'}.")
            key, value = home
        cleaned[key] = _fit(name, key, value, declared[key])
    return cleaned


def _fit(name: str, key: str, value, spec: dict):
    """The value in the form the report declares, or a refusal. A report is never handed something it cannot read."""
    wrong = AskError(f"The {name} report cannot be narrowed by {key}={value!r}: that is not a value it takes.")
    plain = lambda v: isinstance(v, (str, int, float)) and not isinstance(v, bool)
    kind = spec.get("type")
    if kind == "array":
        if isinstance(value, str):
            return value
        if plain(value):
            return [str(value)]
        if isinstance(value, (list, tuple)) and all(plain(v) for v in value):
            return [str(v) for v in value]
        raise wrong
    if kind == "string":
        if isinstance(value, (list, tuple)) and len(value) == 1:
            value = value[0]
        if isinstance(value, (list, tuple, dict, bool)):
            raise wrong
        return str(value) if isinstance(value, (int, float)) else value
    if kind == "boolean":
        word = str(value).strip().lower()
        if word in ("true", "yes", "1"):
            return True
        if word in ("false", "no", "0"):
            return False
        raise wrong
    if kind == "integer":
        try:
            if isinstance(value, bool) or float(value) != int(float(value)):
                raise wrong
            return int(float(value))
        except (TypeError, ValueError):
            raise wrong from None
    return value


def call(books: Books, name: str, args: dict | None = None) -> Result:
    if name not in TOOLS:
        raise AskError(f"There is no report called '{name}'.")
    result = TOOLS[name][0](books, **clean_args(name, args))
    result.params = clean_args(name, args)
    return result
