"""Stations without a record for hours, and scales that are off (桌面程序的警报)."""

import numpy as np
import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm._device import no_record, scale_off
from tidypptsdm._watch import _numbers, alerts_table, listed, watch

DAY = pd.Timestamp("2024-04-20")
D, H = pd.Timedelta(days=1), pd.Timedelta(hours=1)


@pytest.fixture(scope="module")
def v():
    return tp.prep_visits(tp.load_example("nedap"), verbose=0)


def without(v, *cuts):
    for loc, a, b in cuts:
        v = v[~((v["location"] == loc) & (v["entry_time"] >= a) & (v["entry_time"] < b))]
    return v


def run(x, end=DAY, days=7, **kw):
    mon = tp.run_monitor(x, days=days, end_date=end, verbose=0)
    w = watch(mon, history=x, **kw)
    return w, w.alerts[w.alerts["type"].isin(["station_gap", "station_stopped", "scale_off"])]


def heavier(v, loc, first, by, last=pd.Timestamp.max):
    x = v.copy()
    x.loc[(x["location"] == loc) & x["date"].between(first, last), "weight"] *= 1 + by
    return x


# ---- no record --------------------------------------------------------------------------------

@pytest.mark.parametrize("days", [1, 7, 60])
def test_stop_is_found_however_long_the_window(v, days):
    _, a = run(without(v, ("101", DAY + 9 * H, DAY + 14 * H)), days=days)
    assert list(a["type"]) == ["station_gap"] and a["location"].iloc[0] == "101"
    assert "08:52 到 14:01 没有记录（5.2 小时，平时这段时间约有" in a["message"].iloc[0]


def test_an_earlier_stop_does_not_hide_the_next(v):
    x = without(v, ("101", DAY + 9 * H, DAY + 14 * H), ("101", DAY - 3 * D + 9 * H, DAY - 3 * D + 17 * H))
    assert list(run(x)[1]["type"]) == ["station_gap"]


def test_stop_across_midnight(v):
    x = without(v, ("101", DAY - 2 * H, DAY + 3 * H))
    assert run(x, DAY - D)[1].empty                     # two hours: not yet
    a = run(x)[1]
    assert list(a["type"]) == ["station_gap"] and a["message"].iloc[0].startswith("前一天 21:") and a["days"].iloc[0] == 1
    x = without(v, ("101", DAY - 9 * H, DAY + 6 * H))
    assert list(run(x, DAY - D)[1]["type"]) == ["station_stopped"]
    assert run(x)[1]["days"].iloc[0] == 2               # the same stop goes on
    x = without(v, ("101", DAY - 9 * H, DAY + H / 2))
    assert run(x)[1].empty                              # over soon after midnight: told the day before


def test_quiet_hours_and_days_that_are_not_there():
    # 2 visits an hour by day, none from 22 to 6
    t = pd.Series([d + h * H + m * pd.Timedelta(minutes=1) for d in pd.date_range(DAY - 7 * D, DAY)
                   for h in range(6, 22) for m in (0, 30)])
    assert no_record(t, DAY) is None
    g = no_record(t[~t.between(DAY + 9 * H, DAY + 15 * H)], DAY)
    assert g["start"] == DAY + 8.5 * H and g["stop"] == DAY + 15.5 * H and round(g["visits"]) == 14 and not g["to_end"]
    # the day before was not downloaded: the silence does not begin there
    assert no_record(t[~t.between(DAY - D, DAY)], DAY) is None
    assert no_record(t[t >= DAY - D], DAY) is None      # one day before says little


def test_end_of_the_data_is_not_a_stop(v):
    last = v["date"].max()                              # exported at 20:51
    assert run(v, last)[1].empty
    a = run(without(v, ("102", last + 8 * H, last + D)), last)[1]
    assert list(a["type"]) == ["station_stopped"] and a["location"].iloc[0] == "102"


def test_stop_hours(v):
    x = without(v, ("101", DAY + 9 * H, DAY + 14 * H))
    assert run(x, stop_hours=0)[1].empty and run(x, stop_hours=8)[1].empty


def test_stations_that_stop_together_are_one_row(v):
    one = v[v["location"] == "101"].copy()
    one.attrs = {}
    x = pd.concat([one.assign(location=str(l), responder=one["responder"] + f"-{l}") for l in (101, 102, 103, 110)])
    x.attrs = v.attrs
    for b, typ in ((DAY + 14 * H, "station_gap"), (DAY + D, "station_stopped")):
        w, a = run(without(x, *[(l, DAY + 9 * H, b) for l in ("101", "102", "103", "110")]))
        assert list(a["type"]) == [typ] * 4 and set(a["location"]) == {"101", "102", "103", "110"}
        t = alerts_table(w)
        t = t[t["测定站"] == "101 等 4 台"]
        assert len(t) == 1 and t["说明"].iloc[0].startswith("101–103、110 共 4 台同时停") and "停电或断网" in t["说明"].iloc[0]
        assert len(listed(w.alerts)) == len(w.alerts) - 3
    w, a = run(without(x, ("101", DAY + 9 * H, DAY + 14 * H), ("102", DAY + 9 * H, DAY + 14 * H)))
    assert len(listed(w.alerts)) == len(w.alerts)       # two: may be chance


def test_numbers():
    assert _numbers(["303", "301", "302", "310"]) == "301–303、310" and _numbers(["2", "1", "A"]) == "1、2、A"


# ---- scale ------------------------------------------------------------------------------------

def test_scale_that_is_off(v):
    for by, word in ((-0.06, "偏低约"), (0.06, "偏高约")):
        x = heavier(v, "102", DAY, by)
        a = run(x)[1]
        assert list(a["type"]) == ["scale_off"] and a["location"].iloc[0] == "102" and word in a["message"].iloc[0]
        a = run(x, DAY + 2 * D)[1]
        assert a["days"].iloc[0] == 3 and "已连续 3 天" in a["message"].iloc[0]
        assert run(x, scale_pct=0)[1].empty and run(x, scale_pct=10)[1].empty


def test_scale_that_was_repaired(v):
    x = heavier(v, "102", DAY - 3 * D, 0.08, DAY - D)
    assert list(run(x, DAY - D)[1]["type"]) == ["scale_off"] and run(x)[1].empty


def test_one_pig_is_not_the_scale(v):
    x = v.copy()
    pigs = sorted(x.loc[(x["location"] == "102") & x["identified"], "responder"].unique())[:3]
    x.loc[x["responder"].isin(pigs) & (x["date"] == DAY), "weight"] *= 0.8
    assert run(x)[1].empty


def test_scale_needs_pigs_that_settled_in(v):
    x = heavier(v[v["identified"] & (v["location"] == "102")], "102", DAY, -0.08)
    assert scale_off(x, DAY) and scale_off(x[x["date"] >= DAY - 14 * D], DAY)
    assert scale_off(x[x["date"] >= DAY - 13 * D], DAY) is None
    four = sorted(x["responder"].unique())[:4]
    assert scale_off(x[x["responder"].isin(four)], DAY) is None
    assert scale_off(x.assign(weight=np.nan), DAY) is None


def test_no_false_alarms_in_the_examples(v):
    fire = tp.prep_visits(tp.load_example("fire"), verbose=0)
    for data in (v, fire):
        for _, g in data.groupby("location"):
            for d in pd.date_range(g["date"].min() + 7 * D, g["date"].max() - D, freq="3D"):
                w = g[g["date"].between(d - 23 * D, d)]
                assert no_record(w["entry_time"], d) is None and scale_off(w[w["identified"]], d) is None


def test_the_run_has_the_weeks_before_the_window(tmp_path, v):
    """run_zh() reads only the files it needs: enough for the scale also with a short window."""
    from tidypptsdm._zh import run_zh

    class Sink:
        def __init__(self):
            self.lines = []

        def line(self, text, tag=None):
            self.lines.append(text)

        def detail(self, text):
            self.lines.append(text)

        def progress(self, *a):
            pass

    raw = tp.load_example("nedap")
    day = pd.to_datetime(raw["visit_time"]).dt.normalize()
    raw = raw[day <= DAY].copy()
    off = (day[day <= DAY] == DAY) & (raw["location"] == "102")
    raw.loc[off, "weight"] = (pd.to_numeric(raw.loc[off, "weight"]) * 0.92).round().astype(int).astype(str)
    (tmp_path / "raw").mkdir()
    for d, g in raw.groupby(day[day <= DAY]):
        g.to_csv(tmp_path / "raw" / f"{d:%Y-%m-%d}.csv", index=False)
    r = run_zh(tmp_path / "raw", tmp_path / "out", (sink := Sink()), days=1)
    assert r, sink.lines
    a = r["watch"].alerts
    assert "scale_off" in set(a["type"]), a
    assert any("体重秤异常 1 台（102）" in t for t in sink.lines)
    assert "体重秤异常" in r["report"].read_text(encoding="utf-8")
