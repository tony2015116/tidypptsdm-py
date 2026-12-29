"""First test day per station (start_dates)."""

import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm._charts import chart_data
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
    assert "其中 1 台从开始测定日期算起" in sink.text
    assert "1 台测定站到 2024-05-24 还没到开始测定日期，没有监控：102" in sink.text
    page = res["report"].read_text(encoding="utf-8")
    assert "2024-05-23 开始测定，第 2 天" in page and "2024-05-23：101。之前的数据不监控" in page
    sink = ListSink()
    later = {l: "2030-01-01" for l in visits["location"].unique()}
    assert run_zh(raw, tmp_path / "out", sink, start_dates=later) is None
    assert "所有测定站都还没到开始测定日期" in sink.text
    sink = ListSink()
    assert run_zh(raw, tmp_path / "out", sink, start_dates={"101": "5月"}) is None
    assert "开始测定日期的格式不对" in sink.text
