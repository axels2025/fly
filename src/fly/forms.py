"""Everything about a trip that can be changed in the app: the fields, their checks, and where each value is kept.

The main trip's values live in the Goal notes, Decision Rules and config/settings.local.toml. A family trip's values
live in its own note. Both use the same field types.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from html import escape

from . import cabins, itinerary, watches
from .settings_edit import parse_value


@dataclass(frozen=True)
class Field:
    id: str
    label: str
    kind: str  # dates | int | float | hours | codes | airports | routes | airlines | cabin | stops | people | text
    where: str = ""  # main trip: goals | out | back | rules | stops | trip
    hint: str = ""
    lo: float = 0
    hi: float = 100_000
    optional: bool = False


STOP_FIELDS = [
    Field("max_stops", "Stops per direction", "stops", "stops"),
    Field("max_wait_hours", "Longest wait between flights (hours)", "hours", "stops", lo=1, hi=48),
    Field("stopover_airports", "Cities where a longer stopover is fine", "codes", "stops",
          "Cities or airport codes. ANY = every city, empty = no stopovers.", optional=True),
    Field("min_stopover_hours", "Shortest stopover there (hours)", "hours", "stops", lo=1, hi=240),
    Field("max_stopover_hours", "Longest stopover there (hours)", "hours", "stops", lo=1, hi=240),
    Field("max_journey_hours", "Longest journey per direction (hours)", "hours", "stops",
          "Flights and waits, without city stopovers. Empty = no limit.", lo=1, hi=100, optional=True),
    Field("avoid_airlines", "Airlines to avoid", "airlines", "stops", "Two-letter codes, e.g. MU, CZ.", optional=True),
]

MAIN = [
    ("Class and travellers", [
        Field("cabin", "Travel class", "cabin", "goals"),
        Field("adults", "Adults (12 and over)", "int", "goals", lo=1, hi=9),
        Field("children", "Children (2 to 11)", "int", "goals", hi=8),
    ]),
    ("Airports", [
        Field("home_airports", "Home airport", "codes", "rules", "The main one first. No feeder flight needed from here."),
        Field("au_airports", "Leave from", "airports", "rules", "Your own flights to other cities are not in the price."),
        Field("europe_airports", "Fly to", "airports", "rules",
              "A number after a code adds the cost per person of getting on from there, e.g. LHR 150."),
        Field("gateways", "Search these destinations first", "codes", "trip"),
        Field("alternates", "Extra routes to check", "routes", "trip", "For example MEL-MUC.", optional=True),
    ]),
    ("Dates", [
        Field("outbound_window", "Fly out between", "dates", "out"),
        Field("return_window", "Fly home between", "dates", "back"),
        Field("min_stay_days", "Shortest stay (days)", "int", "rules", lo=1, hi=360),
        Field("max_stay_days", "Longest stay (days)", "int", "rules", lo=1, hi=360),
    ]),
    ("Stops", STOP_FIELDS),
    ("Prices, A$ per person", [
        Field("green_return_max_aud_pp", "Target: return", "int", "rules", "At or below this you get a message straight away.", lo=50),
        Field("notify_max_aud_pp", "Target: one way", "int", "rules", lo=25),
        Field("normal_low", "Normal return price, from", "int", "rules", "Used to say how good a price is.", lo=50),
        Field("normal_high", "Normal return price, to", "int", "rules", lo=50),
        Field("watch_return_pp", "Keep an eye on returns up to", "int", "trip", lo=50),
        Field("telegram_max_aud_pp", "Daily message: trips up to, one way", "int", "rules", lo=25),
    ]),
    ("Points sales", [
        Field("promo_alert_max_share_of_base", "Tell me at this share of the normal price", "float", "rules", "0.6 means 60%."),
        Field("promo_alert_max_vs_best", "Or within this factor of the best sale seen", "float", "rules", "1.15 means within 15%."),
    ]),
    ("Sharing", [Field("shared_with", "Who else can see this trip and gets its fare alerts", "people", "rules", optional=True)]),
]
FIELDS = {f.id: f for _, group in MAIN for f in group}

FAMILY = [
    ("Where", [
        Field("from", "Leave from", "codes", hint=f"Cities or airport codes, up to {watches.MAX_FROM}."),
        Field("to", "Fly to", "codes", hint=f"Up to {watches.MAX_TO}, for example Tokyo, Osaka."),
        Field("home", "Home airport", "codes", hint="Only if it is not the first one above.", optional=True),
    ]),
    ("When", [
        Field("depart", "Fly out between", "dates"),
        Field("stay_min", "Shortest stay (days)", "int", lo=1, hi=360),
        Field("stay_max", "Longest stay (days)", "int", lo=1, hi=360),
        Field("back", "Fly home between", "dates", hint="Only if it matters. The stay is used otherwise.", optional=True),
    ]),
    ("Class and travellers", [
        Field("cabin", "Travel class", "cabin"),
        Field("adults", "Adults (12 and over)", "int", lo=1, hi=9),
        Field("children", "Children (2 to 11)", "int", hi=8),
    ]),
    ("Stops", STOP_FIELDS),
    ("Price", [Field("max_price_aud_pp", "Tell me at or below (A$ per person)", "int", lo=20)]),
    ("Sharing", [Field("shared_with", "Who else can see this trip and gets its messages", "people", optional=True)]),
]
NEW = {"cabin": "economy", "adults": 1, "children": 0, "stay_min": 7, "stay_max": 21, "trip": "return",
       "max_stops": 1, "max_wait_hours": 6, "stopover_airports": [], "min_stopover_hours": 24, "max_stopover_hours": 48}


# ---------------------------------------------------------------- reading what was typed
def _cities() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for code, name in itinerary.CITY.items():
        out.setdefault(name.lower(), []).append(code)
    return out


def airports(text: str) -> dict[str, float]:
    """'Melbourne, LHR 150, fra ams' → {"MEL": 0, "LHR": 150, "FRA": 0, "AMS": 0}. City names or codes."""
    names, out, bad = _cities(), {}, []
    for part in re.split(r"[,;\n]+", text):
        part = part.strip()
        m = re.fullmatch(r"(.*?\D)\s+(?:A?\$)?(\d+(?:\.\d+)?)", part)
        word, extra = (m[1].strip(), float(m[2])) if m else (part, 0)
        if not word:
            continue
        if word.lower() in names:
            out |= dict.fromkeys(names[word.lower()], extra)
            continue
        for code in word.split():
            if re.fullmatch(r"[A-Za-z]{3}", code):
                out[code.upper()] = extra
            else:
                bad.append(code)
    if bad:
        raise ValueError(f"I don't know {', '.join(bad)}. Use the 3-letter airport code")
    return {k: int(v) if v == int(v) else v for k, v in out.items()}


def unknown(codes) -> list[str]:
    """Codes that are well formed but not in fly's list: worth a second look, since a typo finds nothing."""
    return [c for c in codes if c not in itinerary.CITY and c != "ANY"]


def read(f: Field, form: dict, people: list[str] = ()):
    """Typed value of one field, None when left empty. Raises ValueError with a readable message."""
    raw = (form.get(f.id) or [""])[0].strip()
    try:
        if f.kind == "dates":
            pair = [(form.get(f"{f.id}_{x}") or [""])[0].strip() for x in "ab"]
            if not any(pair) and f.optional:
                return None
            if not all(pair):
                raise ValueError("fill in both dates")
            return parse_value("dates", pair)
        if f.kind == "people":
            return [n for n in people if form.get(f"{f.id}:{n}")]
        if raw == "":
            if f.optional:
                return [] if f.kind in ("codes", "routes", "airlines") else None
            raise ValueError("can't be empty")
        if f.kind in ("int", "hours", "stops"):
            v = float(raw)
            v = int(v) if v == int(v) else v
            if f.kind != "hours" and v != int(v):
                raise ValueError("use a whole number")
            lo, hi = (0, 2) if f.kind == "stops" else (f.lo, f.hi)
            if not lo <= v <= hi:
                raise ValueError(f"must be between {lo:g} and {hi:g}")
            return v
        if f.kind == "cabin":
            if raw not in cabins.ORDER:
                raise ValueError("choose a class")
            return raw
        if f.kind == "airports":
            return airports(raw)
        if f.kind == "codes":
            return list(airports(raw))
        if f.kind == "airlines":
            codes = [x.upper() for x in re.split(r"[\s,]+", raw) if x]
            if bad := [x for x in codes if not re.fullmatch(r"[A-Z0-9]{2}", x)]:
                raise ValueError(f"use two-letter airline codes, not {', '.join(bad)}")
            return codes
        return parse_value(f.kind, raw)
    except ValueError as e:
        text = str(e)
        if "could not convert" in text or "Invalid isoformat" in text or "invalid literal" in text:
            text = "not a number" if f.kind != "dates" else "not a date"
        raise ValueError(f"{f.label}: {text}") from None


def read_all(groups, form: dict, people: list[str] = (), only=None) -> dict:
    """All values. With only: fields that were not on the submitted page are left out instead of failing."""
    out = {}
    for _, fields in groups:
        for f in fields:
            sent = any(k in form for k in (f.id, f"{f.id}_a", f"{f.id}:sent"))
            if sent or not only:
                out[f.id] = read(f, form, people)
    return out


def check(v: dict) -> None:
    """Rules that involve more than one field. v may be partial."""
    def order(a, b, text):
        if v.get(a) is not None and v.get(b) is not None and v[a] > v[b]:
            raise ValueError(text)

    order("min_stay_days", "max_stay_days", "The shortest stay is longer than the longest")
    order("stay_min", "stay_max", "The shortest stay is longer than the longest")
    order("min_stopover_hours", "max_stopover_hours", "The shortest stopover is longer than the longest")
    order("max_wait_hours", "min_stopover_hours", "The longest wait must not be more than the shortest stopover")
    order("normal_low", "normal_high", "The normal price range is the wrong way round")
    if v.get("adults") and v["adults"] + (v.get("children") or 0) > 9:
        raise ValueError("At most 9 travellers fit in one booking")
    a, b = (v.get("au_airports") or v.get("from") or ()), (v.get("europe_airports") or v.get("to") or ())
    if both := set(a) & set(b):
        raise ValueError(f"{', '.join(sorted(both))} can't be both a departure and a destination")


# ---------------------------------------------------------------- HTML
def show(f: Field, value) -> str:
    if f.kind == "airports":
        return ", ".join(k + (f" {v:g}" if v else "") for k, v in (value or {}).items())
    if isinstance(value, list | tuple):
        return ", ".join(str(x) for x in value)
    return "" if value is None else str(value)


def option(value, label: str, current) -> str:
    return f'<option value="{escape(str(value))}"{" selected" if str(value) == str(current) else ""}>{escape(label)}</option>'


def html(f: Field, value, people: list[str] = ()) -> str:
    lab, need = escape(f.label), "" if f.optional else " required"
    hint = f'<small id="h-{f.id}">{escape(f.hint)}</small>' if f.hint else ""
    aid = f' aria-describedby="h-{f.id}"' if f.hint else ""
    if f.kind == "dates":
        a, b = (str(x)[:10] for x in (value or ["", ""]))
        return (f'<fieldset class="pair"><legend>{lab}</legend><input type="date" name="{f.id}_a" value="{escape(a)}" aria-label="{lab}, earliest"{need}{aid}>'
                f'<input type="date" name="{f.id}_b" value="{escape(b)}" aria-label="{lab}, latest"{need}>{hint}</fieldset>')
    if f.kind == "people":
        boxes = "".join(f'<label class="chk"><input type="checkbox" name="{f.id}:{escape(n, quote=True)}"{" checked" if n in (value or []) else ""}> {escape(n)}</label>'
                        for n in people)
        return (f'<fieldset class="wide"><legend>{lab}</legend><input type="hidden" name="{f.id}:sent" value="1">'
                f'{boxes or "<small>Nobody else uses fly yet.</small>"}</fieldset>')
    if f.kind in ("cabin", "stops"):
        opts = cabins.LABEL if f.kind == "cabin" else {0: "Direct flights only", 1: "Up to 1 stop", 2: "Up to 2 stops"}
        return (f'<label>{lab}<select name="{f.id}"{aid}>{"".join(option(k, t, value) for k, t in opts.items())}</select>{hint}</label>')
    text = escape(show(f, value), quote=True)
    if f.kind in ("int", "hours", "float"):
        step = {"int": "1", "hours": "0.5", "float": "0.01"}[f.kind]
        return (f'<label>{lab}<input type="number" step="{step}" min="{f.lo:g}" name="{f.id}" value="{text}"{need}{aid}>{hint}</label>')
    if f.kind == "airports":
        return f'<label class="wide">{lab}<textarea name="{f.id}" rows="2"{need}{aid}>{text}</textarea>{hint}</label>'
    return f'<label>{lab}<input name="{f.id}" value="{text}"{need}{aid} autocapitalize="characters" autocorrect="off">{hint}</label>'


def groups_html(groups, values: dict, people: list[str] = ()) -> str:
    return "".join(f'<h3 class="wide">{escape(title)}</h3>' + "".join(html(f, values.get(f.id), people) for f in fields)
                   for title, fields in groups)


# ---------------------------------------------------------------- family trips: form ↔ note
def from_watch(w: watches.Watch) -> dict:
    s = itinerary.stop_rules({"stops": w.stops})
    return {"from": w.origins, "to": w.dests, "home": w.home, "depart": w.depart, "back": w.back, "stay_min": w.stay[0],
            "stay_max": w.stay[1], "cabin": w.cabin, "adults": w.adults, "children": w.children, "trip": w.trip,
            "max_price_aud_pp": int(w.max_pp) if w.max_pp else None, "shared_with": w.shared, "sources": w.sources,
            **{f.id: s[f.id] for f in STOP_FIELDS}}


def to_watch(form: dict, owner: str, people: list[str]) -> tuple[str, dict]:
    """(title, note fields). Raises ValueError with everything needed to fix it."""
    oneway = (form.get("trip") or [""])[0] == "oneway"
    if oneway:  # the page hides these; what they hold doesn't matter
        form = {**form, "stay_min": ["1"], "stay_max": ["1"], "back_a": [""], "back_b": [""]}
    v = read_all(FAMILY, form, [p for p in people if p != owner])
    check(v)
    if len(v["from"]) > watches.MAX_FROM or len(v["to"]) > watches.MAX_TO:
        raise ValueError(f"At most {watches.MAX_FROM} departure airports and {watches.MAX_TO} destinations")
    if v["depart"][1] <= str(dt.date.today()):
        raise ValueError("Fly out between: these dates are in the past")
    back = v.pop("back") or [None, None]
    a, b = v.pop("depart")
    meta = {"owner": owner, **v, "trip": "oneway" if oneway else "return", "depart_from": a, "depart_to": b,
            "back_from": back[0], "back_to": back[1], "pax": v["adults"] + v["children"],
            "sources": ["cash", "award"] if form.get("src_award") else ["cash"], "status": "active"}
    del meta["adults"]
    title = re.sub(r"\s+", " ", (form.get("title") or [""])[0]).strip()[:60] or (
        f"{itinerary.region(v['to'])} {dt.date.fromisoformat(a):%B %Y}")
    return title, meta
