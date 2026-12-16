"""The cash counter: daily cash and UPI differences, and petty cash spends."""
from __future__ import annotations

from ..clean import Books
from ..core import AskError, Fact, Result, Table, count, inr, resolve_period, source
from .common import name_list, pick_outlets


def _between(frame, start, end):
    return frame[(frame["date"] >= start) & (frame["date"] <= end)]


def cash_upi_variance(books: Books, start_date=None, end_date=None, outlets=None, cashier: str | None = None,
                      group_by: str = "outlet") -> Result:
    """Days when the cash counted or the UPI app report did not match the POS, by outlet, cashier, month or reason."""
    group_by = (group_by or "outlet").lower()
    if group_by not in ("outlet", "cashier", "month", "reason"):
        raise AskError("group_by must be one of: outlet, cashier, month, reason.")
    start, end, label, notes = resolve_period(books, start_date, end_date)
    v = _between(books.variance, start, end)
    filters = []
    chosen = pick_outlets(books, outlets)
    if chosen:
        v = v[v["outlet"].isin(chosen)]
        filters.append(name_list(chosen))
    if cashier:
        names = {c.lower(): c for c in books.variance["cashier"].unique()}
        if str(cashier).lower().strip() not in names:
            raise AskError(f"No cashier called '{cashier}' in the Cash-UPI variance tab. Cashiers: {', '.join(sorted(names.values()))}.")
        v = v[v["cashier"] == names[str(cashier).lower().strip()]]
        filters.append(f"cashier {names[str(cashier).lower().strip()]}")
    scope = f", {'; '.join(filters)}" if filters else ""

    result = Result(tool="cash_upi_variance", title=f"Cash and UPI differences for {label}{scope}",
                    params={"start_date": str(start.date()), "end_date": str(end.date()), "outlets": chosen,
                            "cashier": cashier, "group_by": group_by})
    result.reading += notes
    result.sources.append(source("Cash-UPI variance", f"{label}{scope}", len(v)))
    if v.empty:
        result.headline = [f"No cash or UPI differences are recorded for {label}{scope}."]
        return result

    wrong_key = v[(v["net_diff"].abs() < 0.005)]
    real = v[(v["net_diff"].abs() >= 0.005)]
    short, excess = real[real["net_diff"] < 0], real[real["net_diff"] > 0]
    result.facts += [
        Fact("Outlet-days with a difference", len(v), "count"),
        Fact("Cash counted minus POS cash", round(v["cash_diff"].sum(), 2)),
        Fact("UPI app report minus POS UPI", round(v["upi_diff"].sum(), 2)),
        Fact("Net difference (cash + UPI)", round(v["net_diff"].sum(), 2)),
        Fact("Days where cash and UPI cancel out", len(wrong_key), "count"),
        Fact("Days with money short", len(short), "count"),
        Fact("Total short on those days", round(short["net_diff"].sum(), 2)),
        Fact("Days with money extra", len(excess), "count"),
        Fact("Total extra on those days", round(excess["net_diff"].sum(), 2)),
    ]
    net = v["net_diff"].sum()
    result.headline = [
        f"Across {count(len(v), 'outlet-day')} in {label}{scope}, cash counted was {inr(v['cash_diff'].sum())} against the POS and the UPI report was {inr(v['upi_diff'].sum())}, so the net difference is {inr(net)}.",
        f"On {len(wrong_key)} of them the two cancel out exactly (a UPI payment keyed in as cash, or the other way round). Money was actually short on {count(len(short), 'day')} ({inr(short['net_diff'].sum())}) and extra on {count(len(excess), 'day')} ({inr(excess['net_diff'].sum())}).",
    ]
    key = {"outlet": "outlet", "cashier": "cashier", "month": "month", "reason": "remarks"}[group_by]
    v = v.assign(month=v["date"].dt.strftime("%b %Y"), remarks=v["remarks"].where(v["remarks"].str.strip() != "", "(no remark)"))
    cols = {"days": ("row", "count"), "cash": ("cash_diff", "sum"), "upi": ("upi_diff", "sum"), "net": ("net_diff", "sum"),
            "first": ("date", "min")}
    g = v.groupby(key).agg(**cols).reset_index()
    g = g.sort_values("first") if group_by == "month" else g.sort_values("net")
    extra = {}
    if group_by == "cashier":
        extra = v.groupby("cashier")["outlet"].agg(lambda s: s.mode().iloc[0]).to_dict()
    heading = {"outlet": "Outlet", "cashier": "Cashier", "month": "Month", "reason": "Remark in sheet"}[group_by]
    rows = [[(f"{r[key]} ({extra[r[key]]})" if extra else r[key]), int(r["days"]), round(r["cash"], 2), round(r["upi"], 2), round(r["net"], 2)]
            for _, r in g.iterrows()]
    result.tables.append(Table(f"By {group_by}", [heading, "Days", "Cash difference", "UPI difference", "Net difference"],
                               ["text", "count", "inr", "inr", "inr"], rows, key=[heading, "Net difference", "Days"]))
    if group_by in ("outlet", "cashier") and len(g) > 1 and g.iloc[0]["net"] < 0:
        worst = g.iloc[0]
        who = f"{worst[key]} ({extra[worst[key]]})" if extra else worst[key]
        result.headline.append(f"Largest net shortage by {group_by}: {who} at {inr(worst['net'])} over {count(int(worst['days']), 'day')}.")
    days = v.sort_values("net_diff").head(15)
    result.tables.append(Table("Days with the largest shortage", ["Date", "Outlet", "Cashier", "Cash difference", "UPI difference", "Net difference", "Remark in sheet"],
                               ["date", "text", "text", "inr", "inr", "inr", "text"],
                               [[r.date, r.outlet, r.cashier, r.cash_diff, r.upi_diff, r.net_diff, r.remarks] for r in days.itertuples()], key=['Date', 'Outlet', 'Cashier', 'Net difference', 'Remark in sheet']))
    result.reading.append("A minus sign means less money than the POS says. Net difference adds cash and UPI together, so a payment keyed under the wrong mode nets to zero.")
    misspelt = int((v["outlet_raw"] != v["outlet"]).sum())
    if misspelt:
        result.warnings.append(f"{misspelt} of these rows had the outlet name misspelt in the sheet; they are matched to the right outlet.")
    return result


def petty_cash(books: Books, start_date=None, end_date=None, outlets=None, group_by: str = "outlet",
               only_without_bill: bool = False) -> Result:
    """Petty cash spent, by outlet, item, month or cashier, and how much of it has no bill."""
    group_by = (group_by or "outlet").lower()
    if group_by not in ("outlet", "item", "month", "cashier", "paid_to"):
        raise AskError("group_by must be one of: outlet, item, month, cashier, paid_to.")
    start, end, label, notes = resolve_period(books, start_date, end_date)
    p = _between(books.petty, start, end)
    chosen = pick_outlets(books, outlets)
    scope = ""
    if chosen:
        p = p[p["outlet"].isin(chosen)]
        scope = f", {name_list(chosen)}"
    everything = p
    if only_without_bill:
        p = p[~p["has_bill"]]
    what = "Petty cash spent without a bill" if only_without_bill else "Petty cash spent"

    result = Result(tool="petty_cash", title=f"{what} in {label}{scope}",
                    params={"start_date": str(start.date()), "end_date": str(end.date()), "outlets": chosen,
                            "group_by": group_by, "only_without_bill": only_without_bill})
    result.reading += notes
    result.sources.append(source("Petty cash", f"{label}{scope}{', Bill available = No' if only_without_bill else ''}", len(p)))
    if p.empty:
        result.headline = [f"No petty cash entries{' without a bill' if only_without_bill else ''} for {label}{scope}."]
        return result

    no_bill = everything[~everything["has_bill"]]
    total = p["amount"].sum()
    result.facts += [
        Fact(what, round(total, 2)), Fact("Entries", len(p), "count"),
        Fact("Spent without a bill", round(no_bill["amount"].sum(), 2)), Fact("Entries without a bill", len(no_bill), "count"),
    ]
    all_total = everything["amount"].sum()
    if not only_without_bill and all_total:
        result.facts.append(Fact("Share of spend without a bill", round(no_bill["amount"].sum() / all_total * 100, 2), "pct"))
    result.headline = [f"{what} in {label}{scope}: {inr(total)} across {len(p)} entries."]
    if not only_without_bill:
        result.headline.append(f"{inr(no_bill['amount'].sum())} of it ({len(no_bill)} entries) has no bill.")
    p = p.assign(month=p["date"].dt.strftime("%b %Y"), no_bill_amount=p["amount"].where(~p["has_bill"], 0.0))
    blank = p[group_by].isna() | (p[group_by].astype(str).str.strip() == "")
    if blank.any():                                  # a blank cell is still money spent: keep it in the table, under its own name
        p[group_by] = p[group_by].where(~blank, "(left blank in the sheet)")
        result.warnings.append(f"{int(blank.sum())} entries worth {inr(p.loc[blank, 'amount'].sum())} have nothing in the "
                               f"'{ {'paid_to': 'Paid to', 'cashier': 'Cashier', 'item': 'Item', 'outlet': 'Outlet'}.get(group_by, group_by) }' column.")
    g = p.groupby(group_by).agg(entries=("row", "count"), amount=("amount", "sum"), no_bill=("no_bill_amount", "sum"),
                                first=("date", "min")).reset_index()
    g = g.sort_values("first") if group_by == "month" else g.sort_values("amount", ascending=False)
    heading = {"outlet": "Outlet", "item": "Item", "month": "Month", "cashier": "Cashier", "paid_to": "Paid to"}[group_by]
    result.tables.append(Table(f"By {heading.lower()}", [heading, "Entries", "Amount", "Without a bill"], ["text", "count", "inr", "inr"],
                               [[r[group_by], int(r["entries"]), round(r["amount"], 2), round(r["no_bill"], 2)] for _, r in g.iterrows()]))
    if group_by != "month" and len(g) > 1:
        top = g.iloc[0]
        result.headline.append(f"Highest {heading.lower()}: {top[group_by]} at {inr(top['amount'])}.")
    coded = int((p["outlet_raw"] != p["outlet"]).sum())
    if coded:
        result.warnings.append(f"{coded} of these entries give the outlet as a code (like BLR01); they are mapped to the outlet name.")
    return result
