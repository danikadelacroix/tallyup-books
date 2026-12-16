"""Sales questions: totals, rankings and splits by outlet, channel, month, week, day or weekday."""
from __future__ import annotations

import pandas as pd

from ..clean import Books
from ..core import AskError, Fact, Result, Table, day, indian, inr, is_full_month, pct, resolve_period, source
from .common import as_list, name_list, pick_channels, pick_outlets

_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_SUMS = ["orders", "gross", "discounts", "loyalty", "net", "gst", "billed", "cash", "upi", "card", "on_credit",
         "commission", "gst_on_commission", "penalties"]
_DIMENSIONS = {"outlet": "Outlet", "channel": "Channel", "month": "Month", "week": "Week", "day": "Date", "weekday": "Weekday"}
_RANK = {"net": "net", "net_sales": "net", "gross": "gross", "orders": "orders", "avg_order_value": "aov", "aov": "aov",
         "discounts": "discounts", "after_charges": "after_charges"}


def _add_keys(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["month_key"] = df["date"].dt.to_period("M").dt.start_time
    df["week_key"] = df["date"] - pd.to_timedelta(df["date"].dt.day_of_week, unit="D")      # Monday of that week
    df["weekday_key"] = df["date"].dt.day_of_week
    return df


def _label(dimension: str, key) -> str:
    if dimension == "month":
        return pd.Timestamp(key).strftime("%b %Y")
    if dimension == "week":
        start = pd.Timestamp(key)
        return f"Week of {day(start)}"
    if dimension == "day":
        return pd.Timestamp(key).strftime("%a ") + day(key)
    if dimension == "weekday":
        return _WEEKDAYS[int(key)]
    return str(key)


def _derive(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame["aov"] = (frame["net"] / frame["orders"]).where(frame["orders"] > 0, 0.0).round(2)
    frame["discount_pct"] = ((frame["discounts"] + frame["loyalty"]) / frame["gross"] * 100).where(frame["gross"] > 0, 0.0).round(2)
    frame["after_charges"] = (frame["net"] - frame["commission"] - frame["gst_on_commission"] - frame["penalties"]).round(2)
    return frame


def sales_summary(books: Books, start_date: str | None = None, end_date: str | None = None, group_by=None,
                  outlets=None, channels=None, view: str = "basic", rank_by: str = "net") -> Result:
    """Sales for a period, optionally split and ranked. Net sales = gross - discounts - loyalty, before GST."""
    start, end, label, notes = resolve_period(books, start_date, end_date)
    chosen_outlets, chosen_channels = pick_outlets(books, outlets), pick_channels(channels)
    dims = [d.lower().strip() for d in as_list(group_by) if d.lower().strip() not in ("none", "total", "")]
    if any(d not in _DIMENSIONS for d in dims) or len(dims) > 2:
        raise AskError("group_by can be up to two of: outlet, channel, month, week, day, weekday.")
    view = (view or "basic").lower()
    if view not in ("basic", "payments", "aggregator_costs"):
        raise AskError("view must be basic, payments or aggregator_costs.")
    rank = _RANK.get((rank_by or "net").lower())
    if rank is None:
        raise AskError("rank_by must be one of: net, gross, orders, avg_order_value, discounts, after_charges.")

    df = books.sales[(books.sales["date"] >= start) & (books.sales["date"] <= end)]
    if chosen_outlets:
        df = df[df["outlet"].isin(chosen_outlets)]
    if chosen_channels:
        df = df[df["channel"].isin(chosen_channels)]
    filters = ([name_list(chosen_outlets)] if chosen_outlets else []) + ([name_list(chosen_channels)] if chosen_channels else [])
    scope = f" ({'; '.join(filters)})" if filters else ""

    result = Result(tool="sales_summary", title=f"Sales for {label}{scope}",
                    params={"start_date": str(start.date()), "end_date": str(end.date()), "group_by": dims,
                            "outlets": chosen_outlets, "channels": chosen_channels, "view": view, "rank_by": rank_by})
    result.reading = list(notes)
    result.sources.append(source("Daily sales", f"{label}{scope}", len(df)))
    if df.empty:
        result.headline = [f"No sales rows for {label}{scope}."]
        return result

    total = _derive(df[_SUMS].sum().to_frame().T).iloc[0]
    result.facts += [
        Fact("Period", label, "text"),
        Fact("Net sales", float(total["net"])), Fact("Orders", int(total["orders"]), "count"),
        Fact("Gross sales", float(total["gross"])), Fact("Discounts", float(total["discounts"])),
        Fact("Loyalty points redeemed", float(total["loyalty"])),
        Fact("Discounts and loyalty as % of gross", float(total["discount_pct"]), "pct"),
        Fact("Average order value (net)", float(total["aov"])),
        Fact("GST billed at 5%", float(total["gst"])), Fact("Total billed including GST", float(total["billed"])),
    ]
    if view == "payments" or not dims:
        result.facts += [Fact("Paid in cash", float(total["cash"])), Fact("Paid by UPI", float(total["upi"])),
                         Fact("Paid by card", float(total["card"])),
                         Fact("Collected by aggregators or billed on credit", float(total["on_credit"]))]
    if total["commission"] or view == "aggregator_costs":
        result.facts += [Fact("Aggregator commission", float(total["commission"])),
                         Fact("GST on commission", float(total["gst_on_commission"])),
                         Fact("Aggregator penalties", float(total["penalties"])),
                         Fact("Net sales after aggregator charges", float(total["after_charges"]))]
    result.headline = [f"Net sales for {label}{scope}: {inr(total['net'])} from {indian(total['orders'], 0)} orders"
                       + f" (gross {inr(total['gross'])}, discounts and loyalty {inr(total['discounts'] + total['loyalty'])})."]
    result.facts.append(Fact("Discounts plus loyalty", round(float(total["discounts"] + total["loyalty"]), 2)))
    result.reading.append("Net sales = gross sales minus discounts and loyalty redeemed, before GST. This is the figure the Summary tab uses.")

    if dims:
        keyed = _add_keys(df)
        columns = [{"month": "month_key", "week": "week_key", "day": "date", "weekday": "weekday_key"}.get(d, d) for d in dims]
        grouped = _derive(keyed.groupby(columns)[_SUMS].sum().reset_index())
        grouped["share"] = (grouped["net"] / total["net"] * 100).round(2) if total["net"] else 0.0
        if dims == ["weekday"]:
            grouped["days"] = grouped["weekday_key"].map(keyed.groupby("weekday_key")["date"].nunique())
            grouped["per_day"] = (grouped["net"] / grouped["days"]).round(2)
        time_like = [d in ("month", "week", "day", "weekday") for d in dims]
        if all(time_like) or (len(dims) == 2 and time_like[0]):
            grouped = grouped.sort_values(columns)
        elif len(dims) == 2 and time_like[1]:
            grouped = grouped.sort_values(columns)
        else:
            grouped = grouped.sort_values(rank, ascending=False)

        previous = None
        if len(dims) == 1 and not time_like[0] and is_full_month(start, end):
            prev_end = start - pd.Timedelta(days=1)
            prev_start = prev_end.replace(day=1)
            if prev_start >= books.start:
                prev = books.sales[(books.sales["date"] >= prev_start) & (books.sales["date"] <= prev_end)]
                if chosen_outlets:
                    prev = prev[prev["outlet"].isin(chosen_outlets)]
                if chosen_channels:
                    prev = prev[prev["channel"].isin(chosen_channels)]
                previous = prev.groupby(dims[0])["net"].sum()
                grouped["prev_net"] = grouped[dims[0]].map(previous).fillna(0.0)
                grouped["change_pct"] = ((grouped["net"] / grouped["prev_net"] - 1) * 100).where(grouped["prev_net"] > 0, 0.0).round(2)
                prev_label = prev_start.strftime("%b %Y")

        headings = [_DIMENSIONS[d] for d in dims]
        if view == "payments":
            cols, kinds = ["Total billed", "Cash", "UPI", "Card", "Aggregator or on credit"], ["inr"] * 5
            fields = ["billed", "cash", "upi", "card", "on_credit"]
        elif view == "aggregator_costs":
            cols, kinds = ["Net sales", "Commission", "GST on commission", "Penalties", "Net after charges"], ["inr"] * 5
            fields = ["net", "commission", "gst_on_commission", "penalties", "after_charges"]
        else:
            cols = ["Net sales", "Orders", "Share of net sales", "Avg order value", "Gross sales", "Discounts + loyalty %"]
            kinds = ["inr", "count", "pct", "inr", "inr", "pct"]
            fields = ["net", "orders", "share", "aov", "gross", "discount_pct"]
            if dims == ["weekday"]:
                cols, kinds, fields = ["Avg net sales per day", "Days"] + cols, ["inr", "count"] + kinds, ["per_day", "days"] + fields
            if previous is not None:
                cols += [f"Net sales {prev_label}", f"Change vs {prev_label}"]
                kinds += ["inr", "pct"]
                fields += ["prev_net", "change_pct"]
        rows = []
        for _, r in grouped.iterrows():
            labels = [_label(d, r[c]) for d, c in zip(dims, columns)]
            rows.append(labels + [int(r[f]) if f in ("orders", "days") else round(float(r[f]), 2) for f in fields])
        result.tables.append(Table("By " + " and ".join(h.lower() for h in headings), headings + cols, ["text"] * len(dims) + kinds, rows))

        if len(dims) == 1:
            dim = dims[0]
            if dim == "weekday" and rank == "net" and view == "basic":
                rank = "per_day"
                result.reading.append("Weekdays are compared on average net sales per day, since the period has unequal numbers of each weekday.")
            rankable = grouped
            if dim in ("week", "month"):             # a week or month cut short by the period is not a fair "lowest"
                first_day = grouped[columns[0]]
                last_day = first_day + (pd.Timedelta(days=6) if dim == "week" else pd.offsets.MonthEnd(0))
                whole = (first_day >= start) & (last_day <= end)
                if (~whole).any() and whole.sum() >= 2:
                    rankable = grouped[whole]
                    cut = [_label(dim, k) for k in first_day[~whole]]
                    result.reading.append(f"{' and '.join(cut)} {'is' if len(cut) == 1 else 'are'} only part of a {dim} in {label}, "
                                          f"so {'it is' if len(cut) == 1 else 'they are'} left out of the highest and lowest.")
            ranked = rankable.sort_values(rank, ascending=False)
            best, worst = ranked.iloc[0], ranked.iloc[-1]
            metric = {"net": "net sales", "gross": "gross sales", "orders": "orders", "aov": "average order value",
                      "discounts": "discounts", "after_charges": "net sales after aggregator charges",
                      "per_day": "average net sales per day"}[rank]
            kind = "count" if rank == "orders" else "inr"
            show_value = (lambda v: indian(v, 0)) if rank == "orders" else inr
            best_name = _label(dim, best[columns[0]])
            result.facts += [Fact(f"Highest {dim} by {metric}", best_name, "text"), Fact(f"Its {metric}", float(best[rank]), kind)]
            line = f"Highest {dim} by {metric}: {best_name} with {show_value(best[rank])}"
            if len(ranked) > 1:
                second = ranked.iloc[1]
                line += f", then {_label(dim, second[columns[0]])} with {show_value(second[rank])}"
            if len(ranked) > 2:
                line += f". Lowest: {_label(dim, worst[columns[0]])} with {show_value(worst[rank])}"
                result.facts += [Fact(f"Lowest {dim} by {metric}", _label(dim, worst[columns[0]]), "text"),
                                 Fact(f"Lowest {dim}, {metric}", float(worst[rank]), kind)]
            result.headline.append(line + ".")
            if previous is not None and rank == "net":
                movers = grouped[grouped["prev_net"] > 0].sort_values("change_pct", ascending=False)
                if len(movers) > 1:
                    up, down = movers.iloc[0], movers.iloc[-1]
                    result.headline.append(
                        f"Against {prev_label}: {best_name} is {'up' if best['change_pct'] >= 0 else 'down'} {pct(abs(best['change_pct']))}; "
                        f"best change {_label(dim, up[columns[0]])} ({pct(up['change_pct'])}), weakest {_label(dim, down[columns[0]])} ({pct(down['change_pct'])}).")
                    result.facts += [Fact(f"Change vs {prev_label} for {best_name}", float(best["change_pct"]), "pct"),
                                     Fact(f"{best_name} change vs {prev_label}, absolute", abs(float(best["change_pct"])), "pct")]

    # Cross-check against the Summary tab where it shows the same slice.
    if is_full_month(start, end) and not chosen_channels and not chosen_outlets:
        sheet = books.sheet_summary["by_outlet"].get("Total", {}).get(start.strftime("%b-%Y"))
        if sheet is not None:
            if abs(sheet - total["net"]) < 0.011:
                result.sources.append(f"agrees with the Summary tab total for {start.strftime('%b-%Y')}")
            else:
                result.warnings.append(f"Net sales here ({inr(total['net'])}) differ from the Summary tab ({inr(sheet)}).")
    if "Catering" in set(df["channel"]) and (view == "payments" or not dims):
        result.warnings.append("Catering is billed on credit, so its amount sits under 'aggregator or on credit' until the client pays.")
    return result
