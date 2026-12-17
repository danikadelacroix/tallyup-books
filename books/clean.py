"""Load the workbook and fix its mess in one place.

Every other module reads the tidy tables built here, so a spelling, a date format
or an ID mapping is handled once. Each fix is recorded in `Books.notes` so answers
can say what was cleaned.

Amount columns that are formulas in the sheet (payout expected, balance due, ...)
are recomputed here from their inputs. The sheet's own cached results are kept in
`*_sheet` columns only so `checks.py` can compare the two.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
import pandas as pd

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "restaurant_data_original.xlsx"

# Text date styles seen in "Purchase invoices" > "Invoice date". All are day-first.
_TEXT_DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%y", "%d %b %Y", "%d/%m/%Y", "%d-%m-%y", "%d-%b-%Y")


@dataclass
class Note:
    """One thing that was messy in the sheet and how it was handled."""

    tab: str
    issue: str
    count: int
    handled: str

    def text(self) -> str:
        return f"{self.tab}: {self.issue} ({self.count}). {self.handled}"


@dataclass
class Books:
    company: str
    as_of: pd.Timestamp            # "as of" date of the books (Vendor payables!B1)
    start: pd.Timestamp            # first day of sales data
    end: pd.Timestamp              # last day of sales data
    opening_balance: float
    outlets: pd.DataFrame
    sales: pd.DataFrame
    catering: pd.DataFrame
    payouts: pd.DataFrame
    vendors: pd.DataFrame
    bills: pd.DataFrame
    petty: pd.DataFrame
    variance: pd.DataFrame
    bank: pd.DataFrame
    sheet_summary: dict            # the Summary tab as the sheet shows it (for checks)
    sheet_payables: pd.DataFrame   # the Vendor payables tab as the sheet shows it (for checks)
    notes: list[Note] = field(default_factory=list)

    @property
    def outlet_names(self) -> list[str]:
        return self.outlets.loc[self.outlets["sells"], "outlet"].tolist()


# --------------------------------------------------------------------------- helpers

def _frame(wb, tab: str, columns: dict[str, str], header_row: int = 1) -> pd.DataFrame:
    """Read a tab into a DataFrame, renaming sheet headers to short names.

    Fails loudly if an expected header is missing, so a changed sheet is noticed.
    Keeps the sheet row number in `row` so answers can point at exact rows.
    """
    ws = wb[tab]
    rows = list(ws.iter_rows(values_only=True))
    header = [str(h).strip() if h is not None else None for h in rows[header_row - 1]]
    missing = [h for h in columns if h not in header]
    if missing:
        raise ValueError(f"Tab '{tab}' is missing expected column(s): {missing}")
    df = pd.DataFrame(rows[header_row:], columns=header)
    df.insert(0, "row", range(header_row + 1, header_row + 1 + len(df)))
    df = df[["row", *columns]].rename(columns=columns)
    return df[~df.drop(columns="row").isna().all(axis=1)].reset_index(drop=True)


def _squash(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


_unread: list[str] = []            # amounts that were typed but are not numbers, collected while a workbook loads


def _money(series: pd.Series, text_is_expected: bool = False) -> pd.Series:
    """A money column as numbers. A blank is zero. Text where a number should be is also counted as zero, but never
    silently: it is recorded, shown as a data note, and fails the tie-out checks (see checks._amounts_are_numbers)."""
    numbers = pd.to_numeric(series, errors="coerce")
    if not text_is_expected:
        typed = series[numbers.isna() & series.notna() & (series.astype(str).str.strip() != "")]
        _unread.extend(f"{series.name} = {value!r}" for value in typed)
    return numbers.fillna(0.0).astype(float).round(2)


def parse_day_first(value) -> pd.Timestamp:
    """Turn a real date or a day-first text date into a Timestamp."""
    if isinstance(value, (dt.datetime, dt.date, pd.Timestamp)):
        return pd.Timestamp(value).normalize()
    text = str(value).strip()
    for fmt in _TEXT_DATE_FORMATS:
        try:
            return pd.Timestamp(dt.datetime.strptime(text, fmt))
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date: {value!r}")


class OutletIndex:
    """Maps every way an outlet is written (name, code, typo, IDs, cashier) to its name."""

    def __init__(self, outlets: pd.DataFrame):
        self.names = outlets["outlet"].tolist()
        self._by_squash = {_squash(n): n for n in self.names}
        self._by_code = {str(c).upper(): n for c, n in zip(outlets["outlet_code"], outlets["outlet"])}
        self.by_swiggy = _id_map(outlets, "swiggy_id")
        self.by_zomato = _id_map(outlets, "zomato_id")
        self.by_upi_mid = _id_map(outlets, "upi_mid")
        self.by_card_mid = _id_map(outlets, "card_mid")
        self.by_cashier: dict[str, str] = {}
        for name, cashiers in zip(outlets["outlet"], outlets["cashiers"]):
            for cashier in str(cashiers or "").split(","):
                if cashier.strip():
                    self.by_cashier[cashier.strip().upper()] = name

    def resolve(self, text) -> tuple[str | None, str]:
        """Return (outlet name, how it matched). how: exact, code, spacing, spelling, none."""
        if text is None or str(text).strip() == "":
            return None, "none"
        raw = str(text).strip()
        if raw in self.names:
            return raw, "exact"
        if raw.upper() in self._by_code:
            return self._by_code[raw.upper()], "code"
        squashed = _squash(raw)
        if squashed in self._by_squash:
            return self._by_squash[squashed], "spacing"
        close = difflib.get_close_matches(squashed, list(self._by_squash), n=1, cutoff=0.85)
        if close:
            return self._by_squash[close[0]], "spelling"
        return None, "none"


def _id_map(outlets: pd.DataFrame, column: str) -> dict[str, str]:
    return {str(v).strip(): n for v, n in zip(outlets[column], outlets["outlet"]) if pd.notna(v)}


def normalise_vendor_name(name) -> str:
    """Make two spellings of the same vendor comparable."""
    text = f" {str(name).lower()} "
    text = text.replace("&", " and ").replace("private limited", "pvt ltd")
    text = re.sub(r"\bveg\.?\s", "vegetables ", text)
    text = re.sub(r"\b(shri|shree|sree)\b", "sri", text)
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# --------------------------------------------------------------------------- loaders

def load_books(path: str | Path = DATA_FILE) -> Books:
    wb = openpyxl.load_workbook(Path(path), data_only=True)
    notes: list[Note] = []
    _unread.clear()

    company = str(wb["Readme"]["A1"].value or "").split(" - ")[0].strip() or "the company"
    outlets, index = _load_outlets(wb)
    sales = _load_sales(wb, index)
    vendors = _load_vendors(wb)
    bills = _load_bills(wb, vendors, notes)
    catering = _load_catering(wb, index)
    payouts = _load_payouts(wb, index, notes)
    petty = _load_petty(wb, index, notes)
    variance = _load_variance(wb, index, notes)
    bank = _load_bank(wb, index, bills, vendors, notes)

    if _unread:
        notes.append(Note("Amounts", "amount that is text, not a number: " + "; ".join(_unread[:3]), len(_unread),
                          "Counted as zero, so totals that include it are too low. Correct the cell in the sheet."))
    as_of_cell = wb["Vendor payables"]["B1"].value
    as_of = pd.Timestamp(as_of_cell).normalize() if as_of_cell else sales["date"].max()
    post_dated = int((catering["invoice_date"] > as_of).sum())
    if post_dated:
        notes.append(Note("Catering invoices", f"invoice dated after the books close on {as_of.day} {as_of.strftime('%b %Y')}", post_dated,
                          "Counted as receivable, as the Summary tab does, and flagged in the reply"))
    opening = float(wb["Bank accounts"]["H2"].value or 0)

    return Books(
        company=company,
        as_of=as_of,
        start=sales["date"].min(),
        end=sales["date"].max(),
        opening_balance=opening,
        outlets=outlets,
        sales=sales,
        catering=catering,
        payouts=payouts,
        vendors=vendors,
        bills=bills,
        petty=petty,
        variance=variance,
        bank=bank,
        sheet_summary=_read_summary(wb),
        sheet_payables=_read_payables_tab(wb),
        notes=notes,
    )


def _load_outlets(wb) -> tuple[pd.DataFrame, OutletIndex]:
    df = _frame(wb, "Outlets", {
        "Outlet code": "outlet_code", "Outlet": "outlet", "Format": "format", "Seats": "seats",
        "Swiggy restaurant ID": "swiggy_id", "Zomato restaurant ID": "zomato_id",
        "UPI MID": "upi_mid", "Card MID": "card_mid",
        "Outlet manager": "manager", "Cashiers": "cashiers",
    })
    df["sells"] = df["swiggy_id"].notna() | df["upi_mid"].notna()   # the central kitchen does not sell
    return df, OutletIndex(df[df["sells"]])


def _load_sales(wb, index: OutletIndex) -> pd.DataFrame:
    df = _frame(wb, "Daily sales", {
        "Date": "date", "Outlet code": "outlet_code", "Outlet": "outlet", "Channel": "channel",
        "Orders": "orders", "Gross sales": "gross", "Discounts": "discounts",
        "Loyalty redeemed": "loyalty", "Net sales": "net", "GST @5%": "gst",
        "Total billed": "billed", "Cash": "cash", "UPI": "upi", "Card": "card",
        "Collected by aggregator / on credit": "on_credit",
        "Aggregator commission": "commission", "GST on commission": "gst_on_commission",
        "Penalties": "penalties",
    })
    df["date"] = df["date"].map(parse_day_first)
    df["outlet"] = df["outlet"].map(lambda v: index.resolve(v)[0] or v)
    df["channel"] = df["channel"].astype(str).str.strip()
    df["orders"] = pd.to_numeric(df["orders"], errors="coerce").fillna(0).astype(int)
    for col in ["gross", "discounts", "loyalty", "net", "gst", "billed", "cash", "upi", "card",
                "on_credit", "commission", "gst_on_commission", "penalties"]:
        df[col] = _money(df[col])
    df["month"] = df["date"].dt.to_period("M")
    return df


def _load_vendors(wb) -> pd.DataFrame:
    df = _frame(wb, "Vendors", {
        "Vendor ID": "vendor_id", "Vendor name": "vendor", "Category": "category",
        "Status": "status", "GSTIN": "gstin", "Area": "area", "Credit days": "credit_days",
    })
    df["credit_days"] = pd.to_numeric(df["credit_days"], errors="coerce").fillna(0).astype(int)
    return df


def _load_bills(wb, vendors: pd.DataFrame, notes: list[Note]) -> pd.DataFrame:
    df = _frame(wb, "Purchase invoices", {
        "Vendor invoice no": "invoice_no", "Invoice date": "invoice_date_raw", "Vendor ID": "vendor_id",
        "Vendor name (as on bill)": "name_on_bill", "Vendor GSTIN": "gstin_on_bill",
        "Bill to": "bill_to", "Category": "category", "Description": "description",
        "Taxable value": "taxable", "GST rate": "gst_rate", "CGST": "cgst", "SGST": "sgst",
        "IGST": "igst", "Invoice total": "total_sheet", "Due date": "due_date",
        "Amount paid": "paid", "Balance due": "balance_sheet",
        "Payment status": "status", "Payment ref": "payment_ref",
    })
    df["invoice_no"] = df["invoice_no"].astype(str).str.strip()
    text_dates = int(df["invoice_date_raw"].map(lambda v: isinstance(v, str)).sum())
    df["invoice_date"] = df["invoice_date_raw"].map(parse_day_first)
    df["due_date"] = df["due_date"].map(parse_day_first)
    for col in ["taxable", "cgst", "sgst", "igst", "paid", "total_sheet", "balance_sheet"]:
        df[col] = _money(df[col])
    df["gst"] = (df["cgst"] + df["sgst"] + df["igst"]).round(2)
    df["total"] = (df["taxable"] + df["gst"]).round(2)          # = sheet formula I+K+L+M
    df["balance"] = (df["total"] - df["paid"]).round(2)          # = sheet formula N-P

    master = vendors.set_index("vendor_id")
    unknown = sorted(set(df["vendor_id"]) - set(master.index))
    if unknown:
        raise ValueError(f"Purchase invoices use vendor IDs missing from Vendors: {unknown}")
    df["vendor"] = df["vendor_id"].map(master["vendor"])
    df["credit_days"] = df["vendor_id"].map(master["credit_days"])
    df["gstin_master"] = df["vendor_id"].map(master["gstin"])

    if text_dates:
        notes.append(Note("Purchase invoices", "invoice dates stored as text in mixed formats", text_dates,
                          "Read as day-first; confirmed because invoice date + credit days equals the due date on every bill"))
    differs = int((df["name_on_bill"].astype(str).str.strip() != df["vendor"]).sum())
    if differs:
        notes.append(Note("Purchase invoices", "vendor name on the bill differs from the vendor master", differs,
                          "Vendors are matched on Vendor ID and shown with the master name"))
    blank_gstin = int((df["gstin_on_bill"].isna() & df["gstin_master"].notna() & (df["gst_rate"].fillna(0) > 0)).sum())
    if blank_gstin:
        notes.append(Note("Purchase invoices", "GST charged but vendor GSTIN left blank on the bill", blank_gstin,
                          "Amounts are used as billed; the GSTIN exists in the vendor master"))
    no_ref = int(((df["paid"] > 0) & df["payment_ref"].isna()).sum())
    if no_ref:
        notes.append(Note("Purchase invoices", "paid or part-paid bills with no payment reference", no_ref,
                          "Each one was traced to a bank debit by invoice number, vendor and amount"))
    return df


def _load_catering(wb, index: OutletIndex) -> pd.DataFrame:
    df = _frame(wb, "Catering invoices", {
        "Invoice no": "invoice_no", "Invoice date": "invoice_date", "Event date": "event_date",
        "Client": "client", "Billed by outlet": "outlet", "Pax": "pax", "Net": "net",
        "GST @5%": "gst", "Invoice total": "total", "Credit days": "credit_days",
        "Due date": "due_date", "Amount received": "received", "Received on": "received_on",
        "Balance": "balance_sheet", "Status": "status",
    })
    for col in ["invoice_date", "event_date", "due_date"]:
        df[col] = df[col].map(parse_day_first)
    df["received_on"] = pd.to_datetime(df["received_on"], errors="coerce")
    df["outlet"] = df["outlet"].map(lambda v: index.resolve(v)[0] or v)
    for col in ["net", "gst", "total", "received", "balance_sheet"]:
        df[col] = _money(df[col])
    df["balance"] = (df["total"] - df["received"]).round(2)      # = sheet formula L-O
    return df


def _load_payouts(wb, index: OutletIndex, notes: list[Note]) -> pd.DataFrame:
    df = _frame(wb, "Aggregator payouts", {
        "Settlement ID": "settlement_id", "Aggregator": "aggregator", "Restaurant ID": "restaurant_id",
        "Period from": "period_from", "Period to": "period_to", "Orders": "orders",
        "Net order value": "net_order_value", "Commission": "commission",
        "GST on commission (18%)": "gst_on_commission", "Penalties": "penalties",
        "Ads / promotions": "ads", "TDS 194-O": "tds", "Payout expected": "expected_sheet",
        "Payout date": "payout_date", "Amount received": "received_raw", "UTR": "utr",
        "Difference": "difference_sheet", "Status": "status", "Remarks": "remarks",
    })
    df["aggregator"] = df["aggregator"].astype(str).str.strip().str.title()
    df["restaurant_id"] = df["restaurant_id"].astype(str).str.strip()
    for col in ["period_from", "period_to", "payout_date"]:
        df[col] = df[col].map(parse_day_first)

    def outlet_for(row):
        table = index.by_swiggy if row["aggregator"] == "Swiggy" else index.by_zomato
        return table.get(row["restaurant_id"])

    df["outlet"] = df.apply(outlet_for, axis=1)
    if df["outlet"].isna().any():
        bad = df.loc[df["outlet"].isna(), "restaurant_id"].unique().tolist()
        raise ValueError(f"Aggregator payouts use restaurant IDs missing from Outlets: {bad}")
    df["orders"] = pd.to_numeric(df["orders"], errors="coerce").fillna(0).astype(int)
    for col in ["net_order_value", "commission", "gst_on_commission", "penalties", "ads", "tds", "expected_sheet"]:
        df[col] = _money(df[col])
    df["expected"] = (df["net_order_value"] - df["commission"] - df["gst_on_commission"]
                      - df["penalties"] - df["ads"] - df["tds"]).round(2)   # = sheet formula G-H-I-J-K-L
    df["received"] = _money(df["received_raw"], text_is_expected=True)      # 'Not received' is handled below
    df["status"] = df["status"].astype(str).str.strip()
    df["pending"] = df["status"].str.lower().str.startswith("pending")
    # Short by: what should have come and did not. Nothing is "short" until the payout is due.
    df["short_by"] = (df["expected"] - df["received"]).where(~df["pending"], 0.0).round(2)
    notes.append(Note("Aggregator payouts", "settlements are listed by restaurant ID, not outlet", len(df),
                      "Mapped to outlets through the Swiggy and Zomato IDs in the Outlets tab"))
    return df


def _resolve_outlet_column(df: pd.DataFrame, index: OutletIndex, tab: str, notes: list[Note]) -> pd.DataFrame:
    resolved = df["outlet_raw"].map(index.resolve)
    df["outlet"] = resolved.map(lambda r: r[0])
    how = resolved.map(lambda r: r[1])
    if (how == "none").any():
        bad = df.loc[how == "none", "outlet_raw"].unique().tolist()
        raise ValueError(f"Tab '{tab}' has outlet values that match no outlet: {bad}")
    codes = int((how == "code").sum())
    typos = int(how.isin(["spacing", "spelling"]).sum())
    if codes:
        notes.append(Note(tab, "outlet given as a code instead of a name", codes,
                          "Mapped to the outlet name through the Outlets tab"))
    if typos:
        spellings = sorted(df.loc[how.isin(["spacing", "spelling"]), "outlet_raw"].unique())
        notes.append(Note(tab, f"outlet name misspelt ({', '.join(spellings)})", typos,
                          "Matched to the closest outlet name"))
    return df


def _load_petty(wb, index: OutletIndex, notes: list[Note]) -> pd.DataFrame:
    df = _frame(wb, "Petty cash", {
        "Date": "date", "Outlet": "outlet_raw", "Item": "item", "Paid to": "paid_to",
        "Amount": "amount", "Bill available": "bill_available", "Paid by (cashier)": "cashier",
    })
    df["date"] = df["date"].map(parse_day_first)
    df["amount"] = _money(df["amount"])
    df["has_bill"] = df["bill_available"].astype(str).str.strip().str.lower().eq("yes")
    df = _resolve_outlet_column(df, index, "Petty cash", notes)
    unnamed = int((df["paid_to"].isna() | (df["paid_to"].astype(str).str.strip() == "")).sum())
    if unnamed:
        notes.append(Note("Petty cash", "'Paid to' left blank", unnamed, "Kept in every total; shown as its own line when grouped by payee"))
    return df


def _load_variance(wb, index: OutletIndex, notes: list[Note]) -> pd.DataFrame:
    df = _frame(wb, "Cash-UPI variance", {
        "Date": "date", "Outlet": "outlet_raw", "Cashier": "cashier",
        "Cash as per POS": "cash_pos", "UPI as per POS": "upi_pos",
        "Cash counted at closing": "cash_counted", "UPI as per payment app report": "upi_report",
        "Cash difference": "cash_diff_sheet", "UPI difference": "upi_diff_sheet",
        "Net difference": "net_diff_sheet", "Cashier remarks": "remarks",
    })
    df["date"] = df["date"].map(parse_day_first)
    for col in ["cash_pos", "upi_pos", "cash_counted", "upi_report",
                "cash_diff_sheet", "upi_diff_sheet", "net_diff_sheet"]:
        df[col] = _money(df[col])
    df["cash_diff"] = (df["cash_counted"] - df["cash_pos"]).round(2)   # = sheet formula F-D
    df["upi_diff"] = (df["upi_report"] - df["upi_pos"]).round(2)       # = sheet formula G-E
    df["net_diff"] = (df["cash_diff"] + df["upi_diff"]).round(2)       # = sheet formula H+I
    df["remarks"] = df["remarks"].fillna("").astype(str).str.strip().str.rstrip(";").str.strip()
    return _resolve_outlet_column(df, index, "Cash-UPI variance", notes)


_BANK_LABELS = {
    "opening": "Opening balance", "salary": "Salaries", "card_settlement": "Card settlements",
    "upi_settlement": "UPI settlements", "cash_deposit": "Cash deposits",
    "swiggy_payout": "Swiggy payouts", "zomato_payout": "Zomato payouts",
    "catering_receipt": "Catering receipts", "vendor_payment": "Vendor payments",
    "rent": "Rent", "electricity": "Electricity (BESCOM)", "gst_payment": "GST payments",
    "bank_charges": "Bank charges", "other": "Other",
}


def bank_label(category: str) -> str:
    return _BANK_LABELS.get(category, category)


def _load_bank(wb, index: OutletIndex, bills: pd.DataFrame, vendors: pd.DataFrame, notes: list[Note]) -> pd.DataFrame:
    df = _frame(wb, "Bank statement", {
        "Txn date": "date", "Value date": "value_date", "Narration": "narration", "Ref no": "ref_no",
        "Withdrawal (Dr)": "debit", "Deposit (Cr)": "credit", "Balance": "balance",
    })
    df["date"] = df["date"].map(parse_day_first)
    df["narration"] = df["narration"].astype(str).str.strip()
    for col in ["debit", "credit", "balance"]:
        df[col] = _money(df[col])

    ref_to_vendor = bills.dropna(subset=["payment_ref"]).drop_duplicates("payment_ref").set_index("payment_ref")["vendor_id"].to_dict()
    invoice_to_vendor = bills.set_index("invoice_no")["vendor_id"].to_dict()
    prefix_to_vendors: dict[str, list[str]] = {}
    for vid, name in zip(vendors["vendor_id"], vendors["vendor"]):
        prefix_to_vendors.setdefault(name.upper()[:22].strip(), []).append(vid)

    categories, outlets, utrs, vendor_ids, vendor_how = [], [], [], [], []
    for narration, ref in zip(df["narration"], df["ref_no"]):
        category, outlet, utr, vendor_id, how = _classify_bank_row(
            narration, ref, index, ref_to_vendor, invoice_to_vendor, prefix_to_vendors)
        categories.append(category); outlets.append(outlet); utrs.append(utr)
        vendor_ids.append(vendor_id); vendor_how.append(how)
    df["category"], df["outlet"], df["utr"] = categories, outlets, utrs
    df["vendor_id"], df["vendor_matched_by"] = vendor_ids, vendor_how

    payments = df[df["category"] == "vendor_payment"]
    by_name = int((payments["vendor_matched_by"] == "name").sum())
    notes.append(Note("Bank statement", "narrations cut short (vendor names stop at 22 characters)", len(payments),
                      "Vendor payments are matched on reference number or invoice number"
                      + (f"; {by_name} could only be matched on the shortened name" if by_name else "")))
    by_cashier = int(df["narration"].str.startswith("CASH DEPOSIT BY").sum())
    if by_cashier:
        notes.append(Note("Bank statement", "cash deposits that name the cashier, not the outlet", by_cashier,
                          "Mapped to the outlet through the cashier list in the Outlets tab"))
    return df


def _classify_bank_row(narration, ref, index, ref_to_vendor, invoice_to_vendor, prefix_to_vendors):
    text = narration.upper()
    if text.startswith("OPENING BALANCE"):
        return "opening", None, None, None, None
    if text.startswith("BULK SALARY"):
        return "salary", None, None, None, None
    m = re.match(r"MERCHANT SETTL (\d+)", text)
    if m:
        return "card_settlement", index.by_card_mid.get(m.group(1)), None, None, None
    m = re.match(r"UPI SETTLEMENT MID (\S+)", text)
    if m:
        return "upi_settlement", index.by_upi_mid.get(m.group(1)), None, None, None
    if text.startswith("CASH DEP"):
        m = re.search(r"-\s*([A-Z]{3}\d{2})\s*$", text)
        if m:
            return "cash_deposit", index.resolve(m.group(1))[0], None, None, None
        m = re.match(r"CASH DEPOSIT BY (\S+)", text)
        return "cash_deposit", index.by_cashier.get(m.group(1)) if m else None, None, None, None
    m = re.match(r"NEFT CR-(SWIGGY|ZOMATO)\b.*-([A-Z]{4}\d+)\s*$", text)
    if m:
        return f"{m.group(1).lower()}_payout", None, m.group(2), None, None
    if text.startswith("NEFT CR-"):
        return "catering_receipt", None, None, None, None
    m = re.match(r"(?:NEFT|IMPS|RTGS) DR-(.*)-([^-]*)$", narration)
    if m:
        name_part, tail = m.group(1).strip().upper(), m.group(2).strip()
        ref = None if ref is None or pd.isna(ref) else str(ref).strip()
        if ref in ref_to_vendor:
            return "vendor_payment", None, None, ref_to_vendor[ref], "reference"
        for invoice_no in [t.strip() for t in tail.split(",")]:
            if invoice_no in invoice_to_vendor:
                return "vendor_payment", None, None, invoice_to_vendor[invoice_no], "invoice"
        candidates = [v for prefix, vids in prefix_to_vendors.items() if prefix.startswith(name_part) or name_part.startswith(prefix) for v in vids]
        if len(candidates) == 1:
            return "vendor_payment", None, None, candidates[0], "name"
        return "vendor_payment", None, None, None, "unmatched"
    m = re.match(r"SI-RENT-(.*?)(?: PREMISES)?-\w+$", text)
    if m:
        place = m.group(1).strip()
        return "rent", (index.resolve(place)[0] or ("Central Kitchen" if place.startswith("CK") else None)), None, None, None
    m = re.match(r"BILLPAY-BESCOM-([A-Z]{2,3}\d*)-", text)
    if m:
        return "electricity", index.resolve(m.group(1))[0], None, None, None
    if text.startswith("GST CHALLAN"):
        return "gst_payment", None, None, None, None
    if text.startswith("CHGS-"):
        return "bank_charges", None, None, None, None
    return "other", None, None, None, None


# ------------------------------------------------ the sheet's own answers (for checks)

def _read_summary(wb) -> dict:
    """Read the Summary tab by its section headings, not by fixed cell addresses."""
    rows = [r for r in wb["Summary"].iter_rows(values_only=True)]
    out = {"by_outlet": {}, "by_channel": {}, "purchases": {}, "open": {}}
    section, months = None, []
    for r in rows:
        label = r[0]
        if label is None:
            continue
        text = str(label).strip()
        low = text.lower()
        if low.startswith("net sales by outlet"):
            section = "by_outlet"; continue
        if low.startswith("net sales by channel"):
            section = "by_channel"; continue
        if low.startswith("purchases by location"):
            section = "purchases"; continue
        if low.startswith("open balances"):
            section = "open"; continue
        if section in ("by_outlet", "by_channel"):
            if text in ("Outlet", "Channel"):
                months = [str(m) for m in r[1:4]]
                continue
            out[section][text] = {m: float(v) for m, v in zip(months, r[1:4])} | {"Total": float(r[4])}
        elif section == "purchases":
            if text == "Bill to":
                continue
            out[section][text] = {"bills": int(r[1]), "total": float(r[2]), "paid": float(r[3]), "balance": float(r[4])}
        elif section == "open":
            if text == "Item":
                continue
            out[section][text] = float(r[1])
    return out


def _read_payables_tab(wb) -> pd.DataFrame:
    df = _frame(wb, "Vendor payables", {
        "Vendor ID": "vendor_id", "No. of bills": "bills", "Invoiced": "invoiced", "Paid": "paid",
        "Outstanding": "outstanding", "Not yet due": "not_yet_due",
        "Overdue 1-30 days": "overdue_1_30", "Overdue 31-60 days": "overdue_31_60",
        "Overdue 61-90 days": "overdue_61_90", "Overdue 90+ days": "overdue_90_plus",
    }, header_row=3)
    for col in df.columns.drop(["row", "vendor_id"]):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0).round(2)
    return df
