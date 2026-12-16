"""A last resort for questions none of the standard reports cover: one read-only SQL query.

The cleaned tables are copied into an in-memory SQLite database. The model may run a single SELECT
on it. SQLite itself refuses anything else (an authorizer allows only reads), the query is shown in
the reply, and the figures still go through the number guard like every other answer.

It may look things up and count. It may not add up money: a total has to come from one of the tested
reports, which know this sheet's quirks (a shortage in cash that is really a UPI payment keyed as cash,
a part-paid bill, a payout that belongs to last month's orders). A query written on the spot does not.
"""
from __future__ import annotations

import re
import sqlite3
import threading

import pandas as pd

from .clean import Books
from .core import AskError, Fact, Result, Table, count

MAX_ROWS = 200
MAX_COLUMNS = 12
MAX_TEXT = 120            # characters kept from one cell
_CLOCK = re.compile(r"'now'|\bcurrent_(?:date|time|timestamp)\b|\brandom", re.IGNORECASE)
_QUOTED = re.compile(r"'(?:[^']|'')*'")
_ADDS_UP = re.compile(r"\b(?:sum|avg|total)\s*\(", re.IGNORECASE)
MONEY = {"gross", "discounts", "loyalty", "net", "gst", "billed", "cash", "upi", "card", "on_credit", "commission", "gst_on_commission", "penalties",
         "taxable", "total", "paid", "balance", "net_order_value", "ads", "tds", "expected", "received", "amount",
         "cash_pos", "upi_pos", "cash_counted", "upi_report", "cash_diff", "upi_diff", "net_diff", "debit", "credit"}
REPORT_FOR = {"sales": "sales_summary", "bills": "vendor_payables or purchases_summary", "payouts": "aggregator_payouts",
              "catering": "catering_receivables", "petty_cash": "petty_cash", "cash_upi_variance": "cash_upi_variance", "bank": "bank_summary"}
_TOKEN = re.compile(r"\(|\)|\b(?:select|from)\b|(?<![\w.])\d+(?:\.\d+)?(?![\w.])", re.IGNORECASE)
_lock = threading.Lock()

# table -> (workbook tab, attribute on Books, {column: meaning})
SCHEMA = {
    "sales": ("Daily sales", "sales", {
        "date": "YYYY-MM-DD", "month": "YYYY-MM", "outlet": "", "channel": "Dine-in | Takeaway | Swiggy | Zomato | Catering", "orders": "",
        "gross": "before discounts", "discounts": "", "loyalty": "points redeemed", "net": "net sales = gross - discounts - loyalty, before GST",
        "gst": "", "billed": "net + gst", "cash": "", "upi": "", "card": "", "on_credit": "catering billed on credit",
        "commission": "aggregator commission", "gst_on_commission": "", "penalties": ""}),
    "bills": ("Purchase invoices", "bills", {
        "invoice_no": "", "invoice_date": "", "vendor_id": "", "vendor": "name from the vendor master", "category": "",
        "bill_to": "outlet, central kitchen or staff canteen", "description": "", "taxable": "", "gst": "", "total": "taxable + gst",
        "credit_days": "", "due_date": "", "paid": "", "balance": "total - paid", "status": "Paid | Part paid | Unpaid"}),
    "vendors": ("Vendor master", "vendors", {"vendor_id": "", "vendor": "", "category": "", "status": "Active | Inactive", "area": "", "credit_days": ""}),
    "payouts": ("Aggregator payouts", "payouts", {
        "settlement_id": "", "aggregator": "Swiggy | Zomato", "outlet": "", "period_from": "first order day of the week settled",
        "period_to": "", "orders": "", "net_order_value": "", "commission": "", "gst_on_commission": "", "penalties": "", "ads": "", "tds": "",
        "expected": "payout after deductions", "payout_date": "", "received": "amount that reached the bank",
        "status": "Reconciled | Short received | Not received | Pending - not yet due", "remarks": ""}),
    "catering": ("Catering invoices", "catering", {
        "invoice_no": "", "invoice_date": "", "event_date": "", "client": "", "outlet": "", "pax": "guests", "net": "", "gst": "", "total": "",
        "due_date": "", "received": "", "received_on": "", "balance": "", "status": "Paid | Part paid | Overdue | Not due"}),
    "petty_cash": ("Petty cash", "petty", {"date": "", "outlet": "", "item": "", "paid_to": "", "amount": "", "has_bill": "1 or 0", "cashier": ""}),
    "cash_upi_variance": ("Cash-UPI variance", "variance", {
        "date": "", "outlet": "", "cashier": "", "cash_pos": "", "upi_pos": "", "cash_counted": "", "upi_report": "",
        "cash_diff": "counted - POS", "upi_diff": "report - POS", "net_diff": "cash_diff + upi_diff", "remarks": ""}),
    "bank": ("Bank statement", "bank", {
        "date": "", "narration": "", "debit": "money out", "credit": "money in", "balance": "running balance",
        "category": "salary | rent | electricity | gst_payment | bank_charges | vendor_payment | card_settlement | upi_settlement | cash_deposit | swiggy_payout | zomato_payout | catering_receipt | opening",
        "outlet": "when the entry belongs to one outlet", "vendor_id": "for vendor payments"}),
    "outlets": ("Outlets", "outlets", {"outlet_code": "", "outlet": "", "format": "", "seats": "", "manager": "", "cashiers": ""}),
}


def describe() -> str:
    lines = []
    for table, (_, _, columns) in SCHEMA.items():
        lines.append(f"{table}(" + ", ".join(f"{c} [{m}]" if m else c for c, m in columns.items()) + ")")
    return "\n".join(lines)


def _typed_into_select(query: str) -> set[float]:
    """Numbers written in a SELECT list, before its FROM. A value like that is typed in, not read from the books."""
    found, waiting, depth = set(), [], 0                    # waiting: the bracket depth of each SELECT whose FROM has not come yet
    for token in _TOKEN.finditer(_QUOTED.sub(lambda m: " " * len(m.group()), query)):
        word = token.group().lower()
        if word == "(":
            depth += 1
        elif word == ")":
            waiting = [d for d in waiting if d < depth]
            depth -= 1
        elif word == "select":
            waiting.append(depth)
        elif word == "from":
            if waiting and waiting[-1] == depth:
                waiting.pop()
        elif waiting and float(word) > 100:                 # small numbers are rounding places, percentages, day counts
            found.add(float(word))
    return found


def _adds_up_money(query: str) -> bool:
    """True when the query takes a SUM, AVG or TOTAL of a rupee column."""
    text = _QUOTED.sub(lambda m: " " * len(m.group()), query).lower()
    for match in _ADDS_UP.finditer(text):
        depth, end = 1, match.end()
        while end < len(text) and depth:                    # walk to the bracket that closes this SUM( ... )
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            end += 1
        if set(re.findall(r"[a-z_]+", text[match.end():end])) & MONEY:
            return True
    return False


def _database(books: Books) -> sqlite3.Connection:
    db = getattr(books, "_sql", None)
    if db is not None:
        return db
    db = sqlite3.connect(":memory:", check_same_thread=False)
    for table, (_, attribute, columns) in SCHEMA.items():
        frame = getattr(books, attribute)
        frame = frame[frame["sells"]] if table == "outlets" else frame
        frame = frame[list(columns)].copy()
        for column in frame.columns:
            if pd.api.types.is_datetime64_any_dtype(frame[column]):
                frame[column] = frame[column].dt.strftime("%Y-%m-%d")
            elif isinstance(frame[column].dtype, pd.PeriodDtype):
                frame[column] = frame[column].astype(str)
            elif frame[column].dtype == bool:
                frame[column] = frame[column].astype(int)
        frame.to_sql(table, db, index=False)
    db.commit()
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 100_000)        # no query can build a giant string or blob
    books._sql = db
    return db


def run_sql(books: Books, sql: str = "", what: str = "") -> Result:
    """Run one SELECT on the cleaned tables. Use only when no other function can answer."""
    query = (sql or "").strip().rstrip(";").strip()
    if not query:
        raise AskError("The query was empty.")
    if _CLOCK.search(query):
        raise AskError(f"The books end on {books.end.date()}. Use that date in the query, not today's date or a random value.")
    if _adds_up_money(query):
        reports = [report for table, report in REPORT_FOR.items() if re.search(rf"\b{table}\b", query, re.IGNORECASE)]
        raise AskError("A one-off query can look things up and count, but it cannot add up money: totals come only from the tested reports."
                       + (f" Use {' or '.join(reports)} for this." if reports else ""))
    used: set[str] = set()

    def reads_only(action, arg1, arg2, *_):
        if action == sqlite3.SQLITE_READ:
            if arg1 not in SCHEMA:                    # SQLite's own catalogue tables are off limits too
                return sqlite3.SQLITE_DENY
            used.add(arg1)
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY

    steps = {"n": 0}

    def too_long():
        steps["n"] += 1
        return 1 if steps["n"] > 400 else 0          # called every 10,000 steps: stops a runaway query

    db = _database(books)
    with _lock:
        db.set_authorizer(reads_only)
        db.set_progress_handler(too_long, 10_000)
        try:
            cursor = db.execute(query)
            columns = [d[0] for d in cursor.description or []]
            rows = cursor.fetchmany(MAX_ROWS + 1)
        except (sqlite3.Error, sqlite3.Warning) as exc:
            raise AskError(f"That query did not run: {exc}. Only a single SELECT on these tables is allowed: {', '.join(SCHEMA)}.") from None
        finally:
            db.set_authorizer(None)
            db.set_progress_handler(None, 0)
    if not columns:
        raise AskError("That query returned nothing to show.")
    if not used:
        raise AskError(f"That query does not read any table, so its answer would not come from the books. The tables are: {', '.join(SCHEMA)}.")
    if len(columns) > MAX_COLUMNS:
        raise AskError(f"That query returns {len(columns)} columns. Ask for at most {MAX_COLUMNS}.")
    typed = _typed_into_select(query)
    for row in rows:
        for value in row:
            if isinstance(value, (int, float)) and float(value) in typed:
                raise AskError(f"That query returns {value}, a number typed into the query itself. Return only values read from the tables.")

    cut = len(rows) > MAX_ROWS
    rows = [[round(v, 2) if isinstance(v, float) else v[:MAX_TEXT] if isinstance(v, (str, bytes)) else v for v in row] for row in rows[:MAX_ROWS]]
    rows = [[v.decode("utf-8", "replace") if isinstance(v, bytes) else v for v in row] for row in rows]
    kinds = []
    for i in range(len(columns)):
        values = [row[i] for row in rows if row[i] is not None]
        kinds.append("num" if values and all(isinstance(v, (int, float)) for v in values) else "text")
    rows = [["" if v is None and k == "text" else v for v, k in zip(row, kinds)] for row in rows]
    title = (what or "One-off query").strip().rstrip(".")
    result = Result(tool="run_sql", title=title, params={"sql": query, "what": what})
    result.tables.append(Table("Result", columns, kinds, rows))
    if not rows:
        result.headline = [f"{title}: nothing in the books matches."]
    elif len(rows) == 1 and len(columns) <= 4:
        shown = result.tables[0].shown_rows()[0]
        result.headline = [f"{title}: " + ", ".join(f"{c} {v}" for c, v in zip(columns, shown)) + "."]
        result.facts += [Fact(c, v, k) for c, v, k in zip(columns, rows[0], kinds)]
    else:
        result.headline = [f"{title}: {count(len(rows), 'row')}."]
    if cut:
        result.warnings.append(f"Only the first {MAX_ROWS} rows are shown.")
    result.reading.append("No standard report covers this, so it was worked out with a one-off query on the cleaned tables: " + " ".join(query.split()))
    result.warnings.append("This comes from a one-off query, not from one of the tested reports, so it has not been tied back to the sheet's totals.")
    tabs = [SCHEMA[t][0] for t in SCHEMA if t in used]
    result.sources.append("; ".join(tabs) + f" (one-off query, {count(len(rows), 'row')} returned)" if tabs else "one-off query")
    return result
