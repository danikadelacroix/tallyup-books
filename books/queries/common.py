"""Helpers the query functions share: turning what a person typed into outlets, channels and vendors."""
from __future__ import annotations

import difflib
import re

import pandas as pd

from ..clean import Books, OutletIndex, normalise_vendor_name
from ..core import AskError

CHANNELS = ["Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering"]
_CHANNEL_WORDS = {
    "dinein": ["Dine-in"], "dine": ["Dine-in"], "takeaway": ["Takeaway"], "parcel": ["Takeaway"],
    "swiggy": ["Swiggy"], "zomato": ["Zomato"], "catering": ["Catering"],
    "delivery": ["Swiggy", "Zomato"], "aggregator": ["Swiggy", "Zomato"], "aggregators": ["Swiggy", "Zomato"],
    "online": ["Swiggy", "Zomato"],
}


def _squash(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def as_list(value) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    if not isinstance(value, (list, tuple, set)):             # a single number or flag where a list was expected
        return [str(value).strip()]
    return [str(v).strip() for v in value if str(v).strip()]


def pick_outlets(books: Books, outlets) -> list[str]:
    """Outlet names for whatever was typed (names, codes, misspellings). Empty list = all outlets."""
    wanted = as_list(outlets)
    if not wanted or any(_squash(w) in ("all", "alloutlets", "every") for w in wanted):
        return []
    index = OutletIndex(books.outlets[books.outlets["sells"]])
    picked = []
    for text in wanted:
        name, _ = index.resolve(text)
        if name is None:
            name = _short_outlet_name(books, text)
        if name is None:
            raise AskError(f"I don't know an outlet called '{text}'. The outlets are: {', '.join(books.outlet_names)}.")
        if name not in picked:
            picked.append(name)
    return picked


_OUTLET_NICKNAMES = {"ecity": "Electronic City", "ec": "Electronic City", "electroniccity": "Electronic City"}


def _short_outlet_name(books: Books, text: str) -> str | None:
    """'HSR', 'JP', 'E-City', 'Indiranagar outlet': a short or padded form that can only mean one outlet."""
    key = _squash(text).replace("outlet", "").replace("branch", "").replace("store", "")
    if key in _OUTLET_NICKNAMES:
        return _OUTLET_NICKNAMES[key]
    index = OutletIndex(books.outlets[books.outlets["sells"]])
    name, _ = index.resolve(key)
    if name:
        return name
    if len(key) < 2:
        return None
    hits = [n for n in books.outlet_names if _squash(n).startswith(key) or key.startswith(_squash(n))]
    return hits[0] if len(hits) == 1 else None


def pick_channels(channels) -> list[str]:
    wanted = as_list(channels)
    picked: list[str] = []
    for text in wanted:
        key = _squash(text)
        if key in ("all", "allchannels"):
            return []
        names = _CHANNEL_WORDS.get(key) or [c for c in CHANNELS if _squash(c) == key]
        if not names:
            close = difflib.get_close_matches(key, [_squash(c) for c in CHANNELS], n=1, cutoff=0.75)
            names = [c for c in CHANNELS if close and _squash(c) == close[0]]
        if not names:
            raise AskError(f"I don't know a sales channel called '{text}'. The channels are: {', '.join(CHANNELS)}.")
        picked += [n for n in names if n not in picked]
    return picked


def pick_aggregators(aggregator) -> list[str]:
    key = _squash(aggregator or "both")
    if key in ("swiggy",):
        return ["Swiggy"]
    if key in ("zomato",):
        return ["Zomato"]
    if key in ("both", "all", "aggregators", "swiggyandzomato", "zomatoandswiggy", ""):
        return ["Swiggy", "Zomato"]
    raise AskError(f"I only have Swiggy and Zomato payouts, not '{aggregator}'.")


def find_vendors(books: Books, text: str) -> pd.DataFrame:
    """Vendors matching what was typed: an ID, a full name, or part of a name. May return several."""
    vendors = books.vendors
    query = str(text).strip()
    by_id = vendors[vendors["vendor_id"].str.upper() == query.upper()]
    if len(by_id):
        return by_id
    words = normalise_vendor_name(query).split()
    if not words:
        raise AskError("Which vendor do you mean?")
    names = vendors["vendor"].map(normalise_vendor_name)
    exact = vendors[names == " ".join(words)]
    if len(exact):
        return exact
    contains = vendors[names.map(lambda n: all(w in n.split() or w in n for w in words))]
    if len(contains):
        # Prefer vendors we actually buy from when a short name matches many.
        billed = contains[contains["vendor_id"].isin(books.bills["vendor_id"])]
        return billed if len(billed) else contains
    # The name as someone typed it on a bill ("Shri Laxmi Fuel" for Sri Lakshmi Fuels): the bill carries the vendor ID.
    on_bills = books.bills[["vendor_id", "name_on_bill"]].dropna().drop_duplicates()
    bill_names = on_bills["name_on_bill"].map(normalise_vendor_name)
    written = on_bills[bill_names.map(lambda n: all(w in n.split() or w in n for w in words))]
    if len(written):
        return vendors[vendors["vendor_id"].isin(written["vendor_id"])]
    close = difflib.get_close_matches(" ".join(words), names.tolist(), n=3, cutoff=0.6)
    found = vendors[names.isin(close)]
    if len(found):
        return found
    raise AskError(f"I could not find a vendor matching '{text}'.")


def pick_bill_to(books: Books, text: str) -> list[str]:
    """Locations that receive purchase bills: the outlets, the central kitchen, the staff canteen."""
    places = sorted(books.bills["bill_to"].unique())
    key = _squash(text)
    if key in ("ck", "centralkitchen", "kitchen"):
        return [p for p in places if p.lower().startswith("central kitchen")]
    if "canteen" in key:
        return [p for p in places if "canteen" in p.lower()]
    index = OutletIndex(books.outlets[books.outlets["sells"]])
    name, _ = index.resolve(text)
    if name in places:
        return [name]
    hits = [p for p in places if key and key in _squash(p)]
    if hits:
        return hits
    raise AskError(f"I don't know a location called '{text}'. Bills are raised to: {', '.join(places)}.")


def name_list(names: list[str], limit: int = 3) -> str:
    names = list(names)
    if len(names) <= limit:
        return ", ".join(names)
    return ", ".join(names[:limit]) + f" and {len(names) - limit} more"
