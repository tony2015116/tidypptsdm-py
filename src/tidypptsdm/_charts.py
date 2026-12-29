"""The numbers behind the charts of the desktop app's report.

The report holds only these numbers; ``templates/charts.js`` draws them in the browser.
So a report is one small file, and the app needs no plotting library. The package's own
plots, for Python users, are in ``_plots``."""

from __future__ import annotations

import json
from importlib import resources

import numpy as np
import pandas as pd

from ._monitor import Monitor, _fmt_date, natural_order, station_pig_days

TREND_COLS = ("n_pigs", "n_visits", "pct_unidentified", "occupation_h", "feed_kg", "feed_per_pig_kg", "weight_kg")
HOUR_COLS = ("n_visits", "occupation_min", "feed_kg")


def _numbers(values, digits: int = 3) -> list:
    """Floats for JSON: rounded, whole numbers without a decimal point, None for missing."""
    out = []
    for v in pd.to_numeric(pd.Series(values)).astype(float):
        if np.isnan(v):
            out.append(None)
        else:
            v = round(v, digits)
            out.append(int(v) if v == int(v) else v)
    return out


def _box(weights: np.ndarray, day: int) -> dict:
    """Quartiles, whiskers to the last weight within 1.5 times the box, and the weights outside."""
    q1, median, q3 = np.percentile(weights, [25, 50, 75])
    reach = 1.5 * (q3 - q1)
    inside = weights[(weights >= q1 - reach) & (weights <= q3 + reach)]
    lo, hi = min(inside.min(), q1), max(inside.max(), q3)
    return {"day": day, "n": len(weights), "box": _numbers([q1, median, q3], 2), "whiskers": _numbers([lo, hi], 2),
            "outside": _numbers(np.sort(weights[(weights < lo) | (weights > hi)]), 2)}


def chart_data(mon: Monitor, locs: list[str]) -> dict[str, dict]:
    """What charts.js draws, per station."""
    s = mon.settings
    starts = s.get("start_dates") or {}

    def by_station(d: pd.DataFrame) -> dict:
        return dict(iter(d.groupby("location", sort=False)))

    weighed = mon.visits[mon.visits["identified"] & mon.visits["weight"].notna()]
    stations, pigs, hours, weights = map(by_station, (mon.stations, station_pig_days(mon.visits), mon.hours, weighed))
    now = dict(zip(mon.moves["responder"], mon.moves["location"]))
    status = dict(zip(mon.pig_summary["responder"], mon.pig_summary["status"]))
    out = {}
    for loc in locs:
        # a station whose test began in the window: its charts begin that day
        days = pd.date_range(max(s["start_date"], starts.get(loc, s["start_date"])), s["end_date"], freq="D")
        day_no = {d: i for i, d in enumerate(days)}
        t = stations[loc].set_index("date").reindex(days)
        c = {"from": _fmt_date(days[0]), "to": _fmt_date(days[-1]), "days": [f"{d:%m-%d}" for d in days],
             "trend": {k: _numbers(t[k]) for k in TREND_COLS}, "band": None, "pigs": [], "boxes": [],
             "hours": {k: _numbers(hours[loc].set_index("hour")[k].reindex(range(24)).fillna(0)) for k in HOUR_COLS}
             if loc in hours else {k: [0] * 24 for k in HOUR_COLS}}
        if loc in pigs:
            p = pigs[loc]
            w = p.dropna(subset=["weight_kg"]).groupby("date")["weight_kg"].agg(["min", "max"]).reindex(days)
            if w["min"].notna().any():
                c["band"] = [_numbers(w["min"]), _numbers(w["max"])]
            kg = p.pivot_table(index="date", columns="responder", values="feed_kg", aggfunc="sum").reindex(days)
            # a pig that lives at another station now: say where
            c["pigs"] = [{"id": r, "status": status.get(r), "kg": _numbers(kg[r].fillna(0) if r in kg else [0] * len(days))}
                         | ({"now": now[r]} if now.get(r, loc) != loc else {}) for r in natural_order(p["responder"])]
        if loc in weights:
            c["boxes"] = [_box(g["weight"].to_numpy(dtype=float), day_no[d])
                          for d, g in weights[loc].groupby("date") if d in day_no]
        out[loc] = c
    return out


def chart_box(loc: str, kind: str) -> str:
    """The place of a chart in the page; charts.js fills it."""
    from ._report import _esc
    return f'<div class="chart" data-chart="{kind}" data-loc="{_esc(loc)}"></div>'


def chart_script(mon: Monitor, locs: list[str]) -> str:
    """The script with the numbers of the stations and the code that draws them."""
    data = json.dumps(chart_data(mon, locs), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    code = (resources.files("tidypptsdm") / "templates" / "charts.js").read_text(encoding="utf-8")
    return "var CHARTS = " + data.replace("<", "\\u003c") + ";\n" + code
