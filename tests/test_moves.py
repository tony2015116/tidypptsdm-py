"""Pigs that change stations, and pigs that lose their ear tag and get new ones."""

import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm._charts import chart_data
from tidypptsdm._report_zh import write_report_zh
from tidypptsdm._retag import Retags, ensure_retag_file, parse_retags, read_retags
from tidypptsdm import _watch
from tidypptsdm._watch import watch
from tidypptsdm._zh import ListSink, run_zh

END = pd.Timestamp("2024-05-25")
D = pd.Timedelta(days=1)
P = "13913"                       # lives at 101, eats about 3.7 kg a day


@pytest.fixture(scope="module")
def raw():
    d = tp.load_example("nedap").astype({"location": str})
    return d[d["visit_time"] >= "2024-05-01"].reset_index(drop=True)


def when(d):
    return pd.to_datetime(d["visit_time"])


def edit(raw, pigs, first, until=END + D, **columns):
    """Change the visits of some pigs from a day on."""
    d = raw.copy()
    sel = d["responder"].isin(pigs) & (when(d) >= first) & (when(d) < until)
    for c, value in columns.items():
        d.loc[sel, c] = value
    return d


def monitor(d, retags=(), removed=None, **kw):
    links = Retags(retags)
    v = tp.prep_visits(d, verbose=0, retags=links)
    mon = tp.run_monitor(v, end_date=END, verbose=0, **kw)
    return mon, watch(mon, removed=removed, retags=links)


def row(mon, pig=P):
    return mon.pig_summary.set_index("responder").loc[pig]


def alerts(w, pig=P):
    return w.alerts[w.alerts["responder"] == pig]


# ---- stations --------------------------------------------------------------------------------

@pytest.mark.parametrize("days", [1, 3, 6])
def test_a_pig_belongs_to_the_station_where_it_is_now(raw, days):
    mon, w = monitor(edit(raw, [P], END - (days - 1) * D, location="102"))
    assert row(mon)["location"] == "102" and row(mon)["status"] == "ok" and not len(w.alerts)
    m = mon.moves.iloc[0]
    assert len(mon.moves) == 1 and (m["kind"], m["path"], m["date"]) == ("moved", "101>102", END - (days - 1) * D)
    assert w.came_from[P] == ("当天从 101 调来" if days == 1 else f"{days - 1} 天前从 101 调来")


def test_the_intake_chart_shows_what_was_eaten_at_the_station(raw):
    mon, _ = monitor(edit(raw, [P], END - D, location="102"))
    charts = chart_data(mon, ["101", "102"])
    for loc, c in charts.items():
        eaten = mon.visits[(mon.visits["location"] == loc) & mon.visits["identified"] & (mon.visits["date"] == END)]
        assert sum(p["kg"][-1] for p in c["pigs"]) == pytest.approx(eaten["feed_intake"].sum() / 1000, abs=0.02)
    pig = {loc: next(p for p in c["pigs"] if p["id"] == P) for loc, c in charts.items()}
    assert pig["101"]["now"] == "102" and pig["101"]["kg"][-2:] == [0, 0] and pig["101"]["kg"][0] > 0
    assert "now" not in pig["102"] and pig["102"]["kg"][0] == 0 and pig["102"]["kg"][-1] > 0


def test_a_pig_that_hardly_eats_after_the_move_is_an_alert_though_its_old_station_is_empty(raw):
    pigs = raw.loc[raw["location"] == "101", "responder"].dropna().unique()
    d = edit(raw, pigs, END - D, location="102")
    d = d[~(d["responder"].isna() & (d["location"] == "101") & (when(d) >= END - D))]
    d = edit(d, [P], END, feed_intake="1")
    mon, w = monitor(d)
    a = w.alerts.set_index("location")
    assert a.loc["101", "type"] == "station_empty" and a.loc["101", "level"] == "absent"
    assert "已调走" in a.loc["101", "message"] and "102" in a.loc["101", "message"]
    assert list(alerts(w)["type"]) == ["pig_low_feed"] and "1 天前从 101 调来" in alerts(w)["message"].iloc[0]


def test_a_station_that_stops_with_its_pigs_is_still_an_alarm(raw):
    d = edit(raw, [P], END - 3 * D, location="102")
    mon, w = monitor(d[~((d["location"] == "101") & (when(d) >= END))])
    a = w.alerts[w.alerts["location"] == "101"]
    assert list(a["type"]) == ["station_down"] and a["level"].iloc[0] == "danger"


def test_half_of_the_pigs_moved_and_then_the_station_stopped(raw):
    pigs = sorted(raw.loc[(raw["location"] == "101") & (when(raw) >= END), "responder"].dropna().unique())
    d = edit(raw, pigs[: len(pigs) // 2], END, location="102")
    _, w = monitor(d[~((d["location"] == "101") & (when(d) >= END))])
    assert list(w.alerts.loc[w.alerts["location"] == "101", "type"]) == ["station_down"]


def test_all_pigs_moved_at_noon(raw):
    pigs = raw.loc[raw["location"] == "101", "responder"].dropna().unique()
    d = edit(raw, pigs, END + pd.Timedelta(hours=12), location="102")
    d = d[~(d["responder"].isna() & (d["location"] == "101") & (when(d) >= END))]
    _, w = monitor(d)
    # no stopped station, no drop of feed per pig
    assert set(w.alerts.loc[w.alerts["responder"].isna(), "type"]) == {"station_empty"}, w.alerts.to_string()


def test_station_not_in_test(raw):
    later = {"102": str((END + D).date())}
    mon, w = monitor(edit(raw, [P], END - D, location="102"), start_dates=later)
    assert P not in set(mon.pig_summary["responder"]) and not len(alerts(w))
    assert not mon.moves.set_index("responder").loc[P, "in_test"]
    # in test since today: the days before are not days without a visit
    mon, w = monitor(edit(raw, [P], END - 2 * D, location="102"), start_dates={"102": str(END.date())})
    assert row(mon)["no_visit_days"] == 0 and row(mon)["days"] == 5 and not len(alerts(w))


def test_two_visits_at_another_station_may_be_a_move(raw):
    d = raw[~((raw["responder"] == P) & (when(raw) >= END + D))]
    today = d.index[(d["responder"] == P) & (when(d) >= END)]
    d = d.drop(today[2:])
    d.loc[today[:2], "location"] = "102"
    _, w = monitor(d)
    a = alerts(w)
    assert list(a["type"]) == ["pig_maybe_moved"] and "可能刚调到 102" in a["message"].iloc[0]


def test_a_pig_that_goes_to_and_fro(raw):
    d = raw.copy()
    mine = d.index[(d["responder"] == P) & (when(d) >= END - 6 * D)]
    d.loc[[i for k, i in enumerate(mine) if k // 5 % 2], "location"] = "102"
    mon, w = monitor(d)
    assert list(mon.moves["kind"]) == ["several"] and w.came_from[P] == "这几天去过 101、102"
    assert mon.pig_summary["responder"].is_unique and not len(alerts(w))


# ---- ear tags ----------------------------------------------------------------------------------

def test_lost_tag(raw):
    mon, w = monitor(edit(raw, [P], END - D, responder=None))
    a = w.alerts
    assert list(a["type"]) == ["pig_tag_lost"] and a["days"].iloc[0] == 2     # one alert, not two
    assert "没读到耳标" in a["message"].iloc[0] and "估计值" in a["message"].iloc[0]
    assert w.pig_status(mon)[P] == "tag_lost"


def test_a_missing_pig_is_not_said_to_have_lost_its_tag(raw):
    d = raw[~((raw["responder"] == P) & (when(raw) >= END - D))]
    _, w = monitor(d)
    assert list(w.alerts["type"]) == ["pig_no_visit"]
    # died five days ago; another pig lost its tag yesterday
    other = next(p for p in raw.loc[(raw["location"] == "101") & (when(raw) >= END), "responder"].dropna().unique() if p != P)
    d = raw[~((raw["responder"] == P) & (when(raw) >= END - 4 * D))]
    _, w = monitor(edit(d, [other], END - D, responder=None))
    assert w.alerts.dropna(subset=["responder"]).set_index("responder")["type"].to_dict() == {other: "pig_tag_lost", P: "pig_absent"}


def twice(raw):
    """Tag lost for 2 days, 88881 put on, lost for a day, 88882 put on."""
    d = edit(raw, [P], END - 5 * D, responder=None, until=END - 3 * D)
    d = edit(d, [P], END - 3 * D, responder="88881")
    d = edit(d, ["88881"], END - 2 * D, responder=None, until=END - D)
    return edit(d, ["88881"], END - D, responder="88882")


LINKS = [(P, "88881", "2024-05-22"), ("88881", "88882", "2024-05-24")]


def test_new_tags_twice_are_one_pig(raw):
    ref, _ = monitor(raw)
    mon, w = monitor(twice(raw), LINKS)
    assert not {P, "88881"} & set(mon.pig_summary["responder"]) and not len(alerts(w, "88882"))
    r = row(mon, "88882")
    assert len(mon.pig_summary) == len(ref.pig_summary) and r["days"] == 7 and r["no_visit_days"] == 0
    p = mon.pigs[mon.pigs["responder"] == "88882"]
    assert list(p["status"]) == ["ok", "no_tag", "no_tag", "ok", "no_tag", "ok", "ok"]
    eaten = ref.pigs[(ref.pigs["responder"] == P)]["feed_kg"].to_numpy()[[0, 3, 5, 6]]
    assert r["mean_feed_kg"] == pytest.approx(eaten.mean(), abs=0.001)            # days without a tag are not 0
    assert not len(w.new_tags) and not w.retag_problems


def test_new_tag_and_new_station(raw):
    d = twice(raw)
    d.loc[d["responder"] == "88882", "location"] = "102"
    mon, w = monitor(d, LINKS)
    assert row(mon, "88882")["location"] == "102" and list(mon.moves["path"]) == ["101>102"]
    assert "从 101 调来" in w.came_from["88882"]


def test_new_tag_that_is_not_registered_is_pointed_out(raw):
    d = edit(raw, [P], END - 3 * D, responder=None, until=END - D)
    d = edit(d, [P], END - D, responder="88881")
    _, w = monitor(d)
    n = w.new_tags
    assert set(n["new"]) == {"88881"} and P in set(n["old"])
    assert "可能已补打新耳标 88881" in alerts(w)["message"].iloc[0]
    # and again for a pig with a registered tag
    _, w = monitor(twice(raw), LINKS[:1])
    assert dict(zip(w.new_tags["new"], w.new_tags["old"])) == {"88882": "88881"}
    # registered, or on the list of removed pigs (by any of its tags): nothing to say
    assert not len(monitor(twice(raw), LINKS)[1].new_tags)
    _, w = monitor(twice(raw), LINKS[:1], removed={P})
    assert w.removed == {"88881"} and not len(w.new_tags) and not len(w.alerts)


def test_a_new_batch_is_not_mistaken_for_new_tags(raw):
    pigs = raw.loc[raw["location"] == "101", "responder"].dropna().unique()
    d = raw.copy()
    new = d["responder"].isin(pigs) & (when(d) >= END - 2 * D)
    d.loc[new, "responder"] = "7" + d.loc[new, "responder"]
    d.loc[new, "weight"] = "30000"
    assert not len(monitor(d)[1].new_tags)


# ---- the list ------------------------------------------------------------------------------------

def test_follow_tags():
    d = pd.Timestamp
    r = Retags([("A", "B", "2024-05-10"), ("B", "C", "2024-05-20"), ("X", "A", "2024-05-15")])
    assert r.follow("A", d("2024-05-01")) == r.follow("B", d("2024-05-12")) == "C"
    assert r.follow("A", d("2024-05-16")) == r.follow("X", d("2024-05-01")) == "A"   # A was put on another pig
    assert r.now("A") == "A" and r.now("X") == "A" and r.now("B") == "C"
    assert Retags([("A", "B", None), ("B", "C", None)]).now("A") == "C"
    assert Retags([("A", "B", None), ("B", "A", None)]).now("A") in "AB"             # ends


def test_parse_the_list(tmp_path):
    r = parse_retags("# x\n1 2 2026-12-20\n2，3，20261228 掉在料槽\n4 5\n6\n7 7\n1 9 2026-12-20\n1 2 3\n8 9 2026-13-01\n")
    assert [(o, n) for o, n, _ in r.links] == [("1", "2"), ("2", "3"), ("4", "5")]
    assert r.links[1][2] == pd.Timestamp("2026-12-28") and r.links[2][2] is None and len(r.problems) == 5
    assert not read_retags(tmp_path) and not ensure_retag_file(tmp_path).read_text(encoding="utf-8-sig").startswith("\ufeff")
    assert not read_retags(tmp_path).links and not read_retags(tmp_path).problems


def test_wrong_lines_are_pointed_out(raw):
    other = "15497" if "15497" in set(raw["responder"]) else raw["responder"].dropna().unique()[-1]
    links = Retags([(P, other, None)])
    v = tp.prep_visits(raw, verbose=0, retags=links)
    assert "不像是同一头猪" in links.check(v)[0]
    early = Retags([(P, "88881", "2024-05-20")])
    v = tp.prep_visits(edit(raw, [P], END, responder="88881"), verbose=0, retags=early)
    assert "之后还来过 4 天" in early.check(v)[0]


def test_the_run_reads_the_list(raw, tmp_path):
    (tmp_path / "raw").mkdir()
    d = twice(raw)
    d.loc[d["responder"] == "88882", "location"] = "102"
    d.to_csv(tmp_path / "raw" / "a.csv", index=False)
    out = tmp_path / "out"
    out.mkdir()
    (out / "换耳标.txt").write_text("".join(f"{o} {n} {t}\n" for o, n, t in LINKS), encoding="utf-8")
    sink = ListSink()
    res = run_zh(tmp_path / "raw", out, sink, end_date=END)
    assert res, sink.text
    assert "登记了 2 次补打" in sink.text and "换过测定站的猪 1 头" in sink.text and "✓ 没有警报" in sink.text
    html = res["report"].read_text(encoding="utf-8")
    assert "换站的猪" in html and "换耳标的猪" in html and f"{P}（到 2024-05-22） → 88881" in html
    assert f'"{P}": "88882"' in html and "{{" not in html
    # the cache gives the same as all visits read at once
    full, _ = monitor(d, LINKS)
    pd.testing.assert_frame_equal(res["monitor"].pig_summary, full.pig_summary)


def test_report_without_moves_has_no_empty_tables(raw, tmp_path):
    mon, w = monitor(raw)
    html = write_report_zh(mon, w, tmp_path).read_text(encoding="utf-8")
    assert "换站的猪" not in html and "换耳标的猪" not in html and "可能补打了" not in html


def test_a_station_whose_export_is_missing_is_not_a_stopped_station(raw):
    d = raw[~((raw["location"] == "101") & (when(raw) >= END - D))]
    mon, _ = monitor(d)
    for missing, typ, level in ((lambda loc, day: loc == "101", "station_not_downloaded", "warning"),
                                (lambda loc, day: loc == "101" and day < END, "station_down", "danger")):
        w = watch(mon, not_downloaded=missing)
        a = w.alerts[w.alerts["location"] == "101"]
        assert list(a["type"]) == [typ] and list(a["level"]) == [level] and "已连续 2 天" in a["message"].iloc[0]
        assert w.pig_status(mon)[P] == ("not_downloaded" if level == "warning" else "station_off")


def test_the_report_says_that_an_export_is_missing(raw, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    raw[~((raw["location"] == "101") & (when(raw) >= END - D)) & (when(raw) < END)].to_csv(data / "a.csv", index=False)
    sink = ListSink()
    out = run_zh(data, tmp_path / "out", sink, not_downloaded=lambda loc, day: loc == "101" or None)
    assert "数据没下载到 1 台（101）" in sink.text and "全天没有访问" not in sink.text
    assert "数据没下载到" in out["report"].read_text(encoding="utf-8")


def test_no_station_has_the_day_that_is_expected(raw):
    mon, _ = monitor(raw)
    last = mon.settings["data_last_date"]
    none = lambda loc, day: True  # noqa: E731
    assert not len(watch(mon, not_downloaded=none, expected=last).alerts.query("type == 'station_not_downloaded'"))
    for state, typ, level in ((True, "station_not_downloaded", "warning"), (False, "station_down", "danger")):
        a = watch(mon, not_downloaded=lambda loc, day: state, expected=last + 2 * D).alerts
        a = _watch.listed(a[a["type"] == typ])
        assert len(a) == 1 and a["level"].iloc[0] == level and a["days"].iloc[0] == 2
        assert " 等 " in a["location"].iloc[0] and "已连续 2 天" in a["message"].iloc[0]
    a = watch(mon, not_downloaded=lambda loc, day: None, expected=last + D).alerts      # nobody knows
    assert not a["type"].isin(["station_not_downloaded", "station_down"]).any()


def test_the_report_has_stations_that_stopped_together(raw, tmp_path):
    t, noon = when(raw), END - D + pd.Timedelta(hours=9)
    x = raw[(t < noon) | ((t >= noon + pd.Timedelta(hours=6)) & (t < END))]
    data = tmp_path / "data"
    data.mkdir()
    for n in (0, 100):
        x.assign(location=(x["location"].astype(int) + n).astype(str),
                 responder=x["responder"].astype(str) + str(n)).to_csv(data / f"{n}.csv", index=False)
    out = run_zh(data, tmp_path / "out", ListSink())
    assert out and "101 等 4 台" in out["report"].read_text(encoding="utf-8")
