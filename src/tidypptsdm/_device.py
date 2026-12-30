"""Faults of a station itself: hours without a record, and a scale that is off.

**No record.** A silence is compared with the visits that the station usually has in those
hours (its last days, hour by hour), not with its longest silence: a stop a few days ago
does not hide the next one, a quiet night is no alarm, and a silence across midnight is one.

**Scale.** A pig grows steadily, so its weight is compared with its own last days. One pig
that is off is a matter of the pig; most pigs of a station off in the same direction on the
same day is the scale. Days with a scale that was off are not used to judge the next ones.

The limits were tried on the example data (4 stations): no false alarm in 294 station-days
(no record) and 270 station-days (scale).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

STOP_HOURS = 3.0           # a silence shorter than this is not looked at
STOP_VISITS = 10.0         # and this many visits are usual in those hours
USUAL_DAYS = 7             # days before that make the usual visits
SCALE_PCT = 4.0            # the median pig is off by so much: at once
SCALE_TWO_DAYS = 0.75      # by this share of it (3 %): when it is so for two days
SCALE_STAYS = 0.5          # an alert goes on while the scale is off by this share (2 %)
SCALE_SHARE = 0.7          # pigs that are off in the same direction, by half the limit
SCALE_PIGS = 5             # fewer pigs say nothing about the scale
SCALE_DAYS = 7             # good days that make the trend of a pig ...
SCALE_REACH = 14           # ... not older than this; and days a pig needs to settle in
SCALE_MIN_DAYS = 4
GROWTH_MAX = 1.5           # kg a day

DAY, HOUR = pd.Timedelta(days=1), pd.Timedelta(hours=1)


# ---- no record --------------------------------------------------------------------------------

def _usual(t: np.ndarray, day: pd.Timestamp) -> np.ndarray | None:
    """Visits per hour of the day, mean of the last days before ``day``. Days with less than
    half the usual visits (stopped, not downloaded) are left out; None with fewer than two days."""
    lo = day - USUAL_DAYS * DAY
    x = (t[(t >= lo.to_datetime64()) & (t < day.to_datetime64())] - lo.to_datetime64()) / np.timedelta64(1, "h")
    grid = np.bincount(x.astype(int), minlength=24 * USUAL_DAYS).reshape(USUAL_DAYS, 24)
    n = grid.sum(axis=1)
    if not n.any():
        return None
    good = n >= 0.5 * np.median(n[n > 0])
    return grid[good].mean(axis=0) if good.sum() >= 2 else None


def _expected(usual: np.ndarray, a: pd.Timestamp, b: pd.Timestamp) -> float:
    n = 0.0
    while a < b:
        c = min(b, a.floor("h") + HOUR)
        n += usual[a.hour] * ((c - a) / HOUR)
        a = c
    return n


def no_record(times: pd.Series, day: pd.Timestamp, hours: float = STOP_HOURS,
              until: pd.Timestamp | None = None) -> dict | None:
    """The silence of one station on ``day`` that is an alert, or None. ``times``: its visits,
    also of the days before. One that lasts until the end comes first, then the longest.
    ``until``: when the data end, if that is before midnight."""
    t = np.sort(times.to_numpy(dtype="datetime64[ns]"))
    end = day + DAY if until is None else until
    usual = _usual(t, day)
    today = t[(t >= day.to_datetime64()) & (t < (day + DAY).to_datetime64())]
    if usual is None or not len(today):
        return None
    before = t[(t >= (day - DAY).to_datetime64()) & (t < day.to_datetime64())]
    # nothing at all the day before: that day has its own alert, or was not downloaded
    edges = [pd.Timestamp(before[-1]) if len(before) else day, *map(pd.Timestamp, today), end]

    def counts(a, b) -> bool:
        return (b - a) / HOUR >= hours and _expected(usual, a, b) >= STOP_VISITS

    found = []
    for a, b in zip(edges, edges[1:]):
        if not counts(a, b):
            continue
        told = a < day and counts(a, day)      # the alert of the day before
        if told and b - day < HOUR:
            continue
        found.append(dict(start=a, stop=b, hours=(b - a) / HOUR, visits=_expected(usual, a, b),
                          to_end=b == end, days=2 if told else 1))
    return max(found, key=lambda g: (g["to_end"], g["hours"]), default=None)


# ---- scale ------------------------------------------------------------------------------------

def _trend(w: np.ndarray, i: int, skip: set) -> np.ndarray:
    """What each pig (column) should weigh on day ``i``, from its last good days."""
    out = np.full(w.shape[1], np.nan)
    days = [j for j in range(max(0, i - SCALE_REACH), i) if j not in skip][-SCALE_DAYS:]
    if len(days) < SCALE_MIN_DAYS:
        return out
    x, y = np.array(days) - i, w[days]
    ok = np.isfinite(y).sum(axis=0) >= SCALE_MIN_DAYS
    if ok.any():
        a, b = np.triu_indices(len(days), 1)
        slope = np.nanmedian((y[b] - y[a])[:, ok] / (x[b] - x[a])[:, None], axis=0)
        out[ok] = np.nanmedian(y[:, ok] - np.clip(slope, 0, GROWTH_MAX) * x[:, None], axis=0)
    return out


def _side(off: np.ndarray, limit: float) -> int:
    """1: the pigs together weigh too much, -1: too little, 0: neither."""
    m = np.median(off)
    if abs(m) < limit or np.mean(np.sign(m) * off >= limit / 2) < SCALE_SHARE:
        return 0
    return int(np.sign(m))


def scale_off(visits: pd.DataFrame, day: pd.Timestamp, pct: float = SCALE_PCT) -> dict | None:
    """Is the scale of one station off on ``day``? ``visits``: its identified visits, also of
    the weeks before. Pigs in their first two weeks there are not judged."""
    v = visits[visits["weight"].notna() & (visits["date"] <= day)]
    if pct <= 0 or not len(v) or v["date"].max() != day:
        return None
    m = v.groupby(["date", "responder"])["weight"].median().unstack().asfreq("D")
    w = m.to_numpy(float)
    first = np.isfinite(w).argmax(axis=0)
    limit = pct / 100
    skip: set = set()
    side = small_before = days = 0
    since_first = False
    result = None
    for i in range(SCALE_REACH, len(w)):
        off = w[i] / _trend(w, i, skip) - 1
        off = off[np.isfinite(off) & (i - first >= SCALE_REACH)]
        result = None
        if len(off) < SCALE_PIGS:
            side = small_before = days = 0
            continue
        small = _side(off, SCALE_TWO_DAYS * limit)
        now = _side(off, limit) or (small if small == small_before else 0)
        if not now and side and _side(off, SCALE_STAYS * limit) == side:
            now = side
        small_before = small
        if now:
            skip.add(i)
            if now != side:
                days, since_first = 0, i == SCALE_REACH
            days += 1
            result = dict(side=now, pct=100 * abs(float(np.median(off))), pigs=len(off),
                          same=int((now * off >= SCALE_STAYS * limit / 2).sum()), days=days, longer=since_first)
        else:
            days = 0
        side = now
    return result
