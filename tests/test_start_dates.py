"""First test day per station (start_dates)."""

import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm._charts import chart_data
from tidypptsdm._export import Batch, batch_of
from tidypptsdm._watch import watch
from tidypptsdm._zh import ListSink, run_zh

DAY = pd.Timestamp


@pytest.fixture(scope="module")
def visits():
    return tp.prep_visits(tp.load_example("nedap"), verbose=0)


def test_days_before_the_test_are_left_out(visits):
    full = tp.run_monitor(visits, days=7, verbose=0)
    mon = tp.run_monitor(visits, days=7, verbose=0, start_dates={"101": "2024-05-23"})
    for name in ("stations", "pigs", "visits"):
        t = getattr(mon, name)
        assert t.loc[t["location"] == "101", "date"].min() == DAY("2024-05-23"), name
    # the days that stay, and the other stations, are as before
    def rest(m, name):
        t = getattr(m, name)
        return t[(t["location"] != "101") | (t["date"] >= "2024-05-23")].reset_index(drop=True)
    pd.testing.assert_frame_equal(mon.stations, rest(full, "stations"))
    pd.testing.assert_frame_equal(mon.hours, full.hours)
    houses = mon.houses[mon.houses["house"] == "1"].set_index("date")["n_stations"]
    was = full.houses[full.houses["house"] == "1"].set_index("date")["n_stations"]
    assert (was - houses).tolist() == [1] * 4 + [0] * 3


def test_charts_begin_on_the_first_test_day(visits):
    mon = tp.run_monitor(visits, days=7, verbose=0, start_dates={"101": "2024-05-23", "102": "2024-01-01"})
    c = chart_data(mon, ["101", "102"])
    assert c["101"]["days"] == ["05-23", "05-24", "05-25"] and c["101"]["from"] == "2024-05-23"
    assert len(c["101"]["trend"]["n_visits"]) == 3 and None not in c["101"]["trend"]["n_visits"]
    assert all(len(p["kg"]) == 3 for p in c["101"]["pigs"])
    assert {b["day"] for b in c["101"]["boxes"]} <= {0, 1, 2}
    assert len(c["102"]["days"]) == 7


def test_pigs_of_the_batch_before_are_gone(visits):
    """Pigs seen only before the first test day are neither listed nor missed."""
    pig = visits.loc[(visits["location"] == "101") & visits["identified"], "responder"].iloc[0]
    v = visits[~((visits["responder"] == pig) & (visits["date"] >= "2024-05-23"))]
    assert pig in set(tp.run_monitor(v, verbose=0).alerts["responder"])
    mon = tp.run_monitor(v, verbose=0, start_dates={"101": "2024-05-23"})
    assert pig not in set(mon.pig_summary["responder"]) and pig not in set(mon.alerts["responder"])


def test_station_silent_since_the_first_day_is_an_alert(visits):
    v = visits[~((visits["location"] == "101") & (visits["date"] >= "2024-05-24"))]
    mon = tp.run_monitor(v, verbose=0, start_dates={"101": "2024-05-24"})
    assert "101" in set(mon.alerts.loc[mon.alerts["type"] == "station_down", "location"])


def test_batches_after_each_other_and_later_starts(visits):
    dates = {"101": ["2024-05-24", "2024-05-21", "2024-06-10"], "102": "2024-06-01"}
    first = lambda m: m.stations.groupby("location")["date"].min()
    mon = tp.run_monitor(visits, verbose=0, start_dates=dates)
    assert first(mon)["101"] == DAY("2024-05-24") and "102" not in first(mon)
    assert "102" not in set(mon.hours["location"]) | set(mon.pigs["location"])
    mon = tp.run_monitor(visits, verbose=0, start_dates=dates, end_date="2024-05-22")
    assert first(mon)["101"] == DAY("2024-05-21")


def test_in_chinese(tmp_path, visits):
    raw = tmp_path / "in"
    tp.write_example(raw, "nedap")
    sink = ListSink()
    res = run_zh(raw, tmp_path / "out", sink, days=7, start_dates={"101": "2024-05-23", "102": "2024-06-01"})
    assert "其中 1 台从始测日期算起" in sink.text
    assert "1 台测定站到 2024-05-24 还没到始测日期，没有监控：102" in sink.text
    page = res["report"].read_text(encoding="utf-8")
    assert "2024-05-23 始测，第 2 天" in page and "2024-05-23 起：101。只监控这些日子的数据" in page
    sink = ListSink()
    later = {l: "2030-01-01" for l in visits["location"].unique()}
    assert run_zh(raw, tmp_path / "out", sink, start_dates=later) is None
    assert "所有测定站都还没到始测日期" in sink.text
    sink = ListSink()
    assert run_zh(raw, tmp_path / "out", sink, start_dates={"101": "5月"}) is None
    assert "始测日期的格式不对" in sink.text


# ---- the last test day ----------------------------------------------------------------------------

def test_only_the_days_of_the_test(visits):
    """Up to the last test day the station is monitored as always; after it no more, without alerts."""
    dates = {"101": ("2024-05-20", "2024-05-23")}
    on_time = tp.run_monitor(visits, verbose=0, end_date="2024-05-23", test_dates=dates)
    pd.testing.assert_frame_equal(on_time.alerts, tp.run_monitor(
        visits, verbose=0, end_date="2024-05-23", start_dates={"101": "2024-05-20"}).alerts)
    assert on_time.settings["end_dates"] == {"101": DAY("2024-05-23")} and not on_time.settings["finished"]
    # the station stopped when the test did
    v = visits[~((visits["location"] == "101") & (visits["date"] > "2024-05-23"))]
    assert "101" in set(tp.run_monitor(v, verbose=0).alerts["location"])
    for data in (v, visits):
        mon = tp.run_monitor(data, verbose=0, test_dates=dates)
        assert mon.settings["end_date"] == DAY("2024-05-25") and mon.settings["finished"] == {"101": DAY("2024-05-23")}
        for name in ("stations", "pigs", "pig_summary", "hours", "alerts", "visits"):
            t = getattr(mon, name)
            assert "101" not in set(t["location"]) and (name == "alerts" or "102" in set(t["location"])), name
        a = watch(mon).alerts
        assert "101" not in set(a["location"]) and watch(mon).new_tags.empty


def test_batches_of_one_station_are_kept_apart(visits):
    def days(end, *periods):
        s = tp.run_monitor(visits, verbose=0, end_date=end, test_dates={"101": list(periods)}).stations
        d = s.loc[s["location"] == "101", "date"]
        return (f"{d.min():%m-%d}", f"{d.max():%m-%d}") if len(d) else None

    first, second = ("2024-05-01", "2024-05-20"), ("2024-05-23", None)
    assert days("2024-05-20", first, second) == ("05-14", "05-20")
    assert days("2024-05-22", first, second) is None            # between the two
    assert days("2024-05-25", second, first) == ("05-23", "05-25")
    assert days("2024-05-25", first, (None, None)) == ("05-21", "05-25")      # follows the one that ended
    assert days("2024-05-25", ("2024-05-01", None), ("2024-05-20", "2024-05-23")) is None


def test_all_finished(tmp_path, visits):
    raw = tmp_path / "in"
    tp.write_example(raw, "nedap")
    ends = {l: ("2024-04-01", "2024-04-20") for l in visits["location"].unique()}
    ends["101"] = ("2024-04-05", "2024-04-25")
    sink = ListSink()
    res = run_zh(raw, tmp_path / "out", sink, days=30, test_dates=ends)
    assert "所有测定站都已经结测，监控到最后的结测日期 2024-04-25" in sink.text and "最新数据是" not in sink.text
    assert "在 2024-04-25 之前已经结测，没有监控：102" in sink.text
    mon = res["monitor"]
    assert set(mon.stations["location"]) == {"101"} and mon.stations["date"].min() == DAY("2024-04-05")
    assert (mon.stations["n_visits"] > 0).all() and res["folder"].name == "2024-04-25"
    page = res["report"].read_text(encoding="utf-8")
    assert "2024-04-05 始测，第 21 天 &middot; 2024-04-25 结测" in page and "最新数据是" not in page
    sink = ListSink()
    assert run_zh(raw, tmp_path / "out", sink, test_dates={"101": ("2024-05-02", "2024-05-01")}) is None
    assert "测定站 101 的结测日期 2024-05-01 在始测日期 2024-05-02 之前" in sink.text
    sink = ListSink()
    assert run_zh(raw, tmp_path / "out", sink, test_dates={l: (None, "2020-01-01") for l in ends}) is None
    assert "到结测日期 2020-01-01 为止没有数据" in sink.text


def test_export_leaves_out_the_days_after_the_test():
    day = pd.Series(pd.to_datetime([f"2024-05-{d:02d}" for d in (1, 5, 9, 10, 11, 14, 15, 20)]))
    loc = pd.Series("101", index=day.index)
    a, b = Batch("a", ["101"], "2024-05-05", "2024-05-10"), Batch("b", ["101"], "2024-05-15")
    assert batch_of(loc, day, [b, a]).tolist() == [None, "a", "a", "a", None, None, "b", "b"]
    assert batch_of(loc, day, [a]).tolist() == [None, "a", "a", "a"] + [None] * 4
    a.start, b.start = "", ""
    assert batch_of(loc, day, [a, b]).tolist() == ["a"] * 4 + ["b"] * 4
