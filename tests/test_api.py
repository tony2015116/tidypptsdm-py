from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm._monitor import natural_order, r_round
from tidypptsdm._prep import misread_runs


@pytest.fixture(scope="module")
def nedap_visits():
    return tp.prep_visits(tp.load_example("nedap"), verbose=0)


@pytest.fixture(scope="module")
def mon(nedap_visits):
    return tp.run_monitor(nedap_visits, days=5, verbose=0)


# ---- reading -----------------------------------------------------------------

def test_read_folder_and_detect(tmp_path):
    raw = tp.load_example("fire")
    raw[raw["Location"] == "101"].to_csv(tmp_path / "a.csv", index=False)
    raw[raw["Location"] == "102"].to_csv(tmp_path / "b.txt", index=False, sep="\t")
    d = tp.read_station(tmp_path, verbose=0)
    assert d.attrs["station"] == "fire"
    assert len(d) == len(raw)
    assert set(d["source_file"]) == {"a.csv", "b.txt"}
    assert d["feed_intake"].max() > 100          # kg -> g
    v = tp.prep_visits(d, verbose=0)
    assert int((~v["identified"]).sum()) == 51


def test_station_day_downloaded_again_is_counted_once(tmp_path):
    raw = tp.load_example("nedap")
    raw = raw[raw["location"].astype(str) == "101"]
    day = raw["visit_time"].astype(str).str[:10]
    folder = tmp_path / "NonEmptyCSVs" / "101"
    folder.mkdir(parents=True)
    for d in ("2024-05-23", "2024-05-24", "2024-05-25"):
        raw[day == d].to_csv(folder / f"location101_{d}data_2024-05-26download.csv", index=False)
    once = tp.run_monitor(tp.read_station(tmp_path, verbose=0), days=3, verbose=0).stations
    # the first download of the last day was made before the day was over
    last = raw[day == "2024-05-25"]
    last.head(50).to_csv(folder / "location101_2024-05-25data_2024-05-25download.csv", index=False)
    last.to_csv(folder / "location101_2024-05-25data_2024-06-01download.csv", index=False)
    d = tp.read_station(tmp_path, verbose=0)
    assert d["source_file"].nunique() == 3
    assert "location101_2024-05-25data_2024-06-01download.csv" in set(d["source_file"])
    pd.testing.assert_frame_equal(tp.run_monitor(d, days=3, verbose=0).stations, once)


def test_visit_in_two_overlapping_files_is_counted_once(tmp_path):
    raw = tp.load_example("nedap").head(300)
    raw.head(200).to_csv(tmp_path / "a.csv", index=False)
    raw.tail(200).to_csv(tmp_path / "b.csv", index=False)
    v = tp.prep_visits(tp.read_station(tmp_path, verbose=0), verbose=0)
    whole = tp.prep_visits(raw, verbose=0)
    assert len(v) == len(whole)
    assert v["feed_intake"].sum() == whole["feed_intake"].sum()


def test_format_file_and_chinese_headers(tmp_path):
    raw = tp.load_example("fire").rename(columns={
        "Tag": "耳标号", "Location": "站号", "Date": "日期", "Entry": "进站", "Exit": "出站",
        "Ent Wt": "进站料重", "Ext Wt": "出站料重", "Consumed": "采食量", "Weight": "体重"})
    raw.to_csv(tmp_path / "zh.csv", index=False, encoding="utf-8-sig")
    fmt = tmp_path / "format.txt"
    tp.station_format("fire", file=fmt)
    txt = fmt.read_text(encoding="utf-8")
    for a, b in [("Tag", "耳标号"), ("\tLocation", "\t站号"), ("Date,Entry", "日期,进站"),
                 ("Date,Exit", "日期,出站"), ("Ent Wt", "进站料重"), ("Ext Wt", "出站料重"),
                 ("Consumed", "采食量"), ("\tWeight", "\t体重")]:
        txt = txt.replace(a, b)
    fmt.write_text(txt, encoding="utf-8")
    d = tp.read_station(tmp_path / "zh.csv", station="fire", format=fmt, verbose=0)
    assert len(d) == len(raw)
    assert d["responder"].iloc[0] == "35877"


def test_excel_input_keeps_leading_zeros(tmp_path):
    raw = tp.load_example("nedap").head(200).copy()
    raw["responder"] = raw["responder"].map(lambda r: r if pd.isna(r) else "0" + r)
    raw.to_excel(tmp_path / "n.xlsx", index=False)
    d = tp.read_station(tmp_path / "n.xlsx", verbose=0)
    assert d["responder"].dropna().str.startswith("0").all()


def test_bad_input():
    with pytest.raises(tp.Abort, match="station data"):
        tp.run_monitor(42, verbose=0)
    with pytest.raises(tp.Abort, match="Cannot detect"):
        tp.prep_visits(pd.DataFrame({"a": [1]}), verbose=0)
    with pytest.raises(tp.Abort, match="not found"):
        tp.read_station("/no/such/file.csv", verbose=0)


def test_input_not_modified():
    raw = tp.load_example("nedap")
    before = raw.copy()
    v = tp.prep_visits(raw, verbose=0)
    pd.testing.assert_frame_equal(raw, before)
    v2 = v.copy()
    tp.run_monitor(v2, verbose=0)
    pd.testing.assert_frame_equal(v, v2)


def test_misread_runs():
    loc = ["1"] * 10 + ["2"] * 2 + ["1"] * 10
    keep = misread_runs(loc, 2)
    assert keep.sum() == 20 and not keep[10:12].any()
    moved = ["1"] * 10 + ["2"] * 10
    assert misread_runs(moved, 2).all()


def test_helpers():
    assert natural_order(["10", "2", "1", None]) == ["1", "2", "10"]
    assert r_round(0.15, 1) == 0.1        # as in R, not 0.2
    assert r_round(2.5, 0) == 2.0


# ---- tables --------------------------------------------------------------------

def test_tables_cover_every_day(mon):
    assert mon.stations.groupby("location").size().eq(5).all()
    assert len(mon.hours) == 24 * mon.stations["location"].nunique()
    assert mon.pigs.groupby("responder").size().eq(5).all()
    assert set(mon.pigs["status"]) <= {"ok", "low_feed", "no_visit"}
    with pytest.raises(tp.Abort, match="house_width"):
        tp.run_monitor(tp.load_example("nedap"), house_width=0, verbose=0)


def test_wide_table(mon):
    w = tp.wide_table(mon.stations, "feed_kg")
    assert list(w.columns)[0] == "location" and "total" in w.columns
    assert w.shape[1] == 1 + 5 + 1
    assert "mean" in tp.wide_table(mon.stations, "weight_kg").columns
    assert list(tp.wide_table(mon.hours, "n_visits").columns)[1:25] == [f"{h:02d}" for h in range(24)]
    with pytest.raises(tp.Abort, match="value"):
        tp.wide_table(mon.stations, "nope")


def test_end_date_default_is_last_full_day():
    v = tp.prep_visits(tp.load_example("nedap"), verbose=0)
    today = pd.Timestamp.today().normalize()
    shifted = v.copy()
    shifted["date"] = shifted["date"] + (today - shifted["date"].max())
    shifted["entry_time"] = shifted["entry_time"] + (today - v["date"].max())
    mon = tp.run_monitor(shifted, days=3, verbose=0)
    assert mon.settings["end_date"] == today - pd.Timedelta(days=1)


# ---- outputs ---------------------------------------------------------------------

def test_plots_ascii_and_saved(mon, tmp_path):
    plots = []
    for kind in ("trend", "intake", "weight", "hours"):
        p = tp.plot_monitor(mon, kind)
        assert [x.location for x in p] == ["101", "102"]
        for x in p:
            texts = [t.get_text() for t in x.figure.texts]
            assert all(t.isascii() for t in texts), texts
        plots += p
    res = tp.save_monitor_plots(plots, tmp_path, verbose=0)
    assert res["saved"].all() and len(res) == 8
    with pytest.raises(tp.Abort, match="Unknown station"):
        tp.plot_monitor(mon, "trend", locations="999")


def test_report(mon, tmp_path):
    f = tp.write_monitor_report(mon, tmp_path, verbose=0)
    html = f.read_text(encoding="utf-8")
    assert 'id="p-0"' in html and "Station 101" in html and "Station 102" in html
    assert "{{" not in html
    assert len(list((tmp_path / "img").glob("*.png"))) == 2 * 4


def test_report_on_several_cores_is_the_same(mon, tmp_path):
    from tidypptsdm._report import _n_workers
    one = tp.write_monitor_report(mon, tmp_path / "one", dpi=40, workers=1, verbose=0)
    two = tp.write_monitor_report(mon, tmp_path / "two", dpi=40, workers=2, verbose=0)
    assert one.read_text(encoding="utf-8") == two.read_text(encoding="utf-8")
    a = {f.name: f.read_bytes() for f in (tmp_path / "one" / "img").iterdir()}
    b = {f.name: f.read_bytes() for f in (tmp_path / "two" / "img").iterdir()}
    assert len(a) == 8 and a == b
    assert _n_workers(None, 2) == 1 and _n_workers(1, 50) == 1 and _n_workers(4, 2) == 2
    assert 1 <= _n_workers(None, 50) <= 8


def test_excel_and_csv(mon, tmp_path):
    from openpyxl import load_workbook
    xl = tp.write_monitor_tables(mon, tmp_path, verbose=0)
    wb = load_workbook(xl)
    assert len(wb.sheetnames) == 16 and "Feed kg" in wb.sheetnames
    ws = wb["Feed kg"]
    rng = [str(r.sqref) for r in ws.conditional_formatting]
    assert rng == ["B2:G3"]        # the 5 days and the total, not the station column
    csv = tp.write_monitor_tables(mon, tmp_path, format="csv", verbose=0)
    assert len(csv) == 6
    back = pd.read_csv(csv[1], encoding="utf-8-sig")
    assert len(back) == len(mon.stations)


def test_cli_and_schedule(tmp_path):
    from tidypptsdm.cli import main
    ex = tmp_path / "exports"
    assert main(["example", str(ex), "--station", "fire"]) == 0
    assert main(["run", str(ex), "--out", str(tmp_path / "out"), "--days", "5", "--format", "csv", "-q"]) == 0
    day = next((tmp_path / "out").iterdir())
    assert (day / "index.html").exists() and (day / "monitor_alerts.csv").exists()
    script = tp.schedule_monitor(ex, tmp_path / "out", days=5, low_feed_kg=1, register=False, verbose=0)
    text = script.read_text(encoding="utf-8")
    assert "--days=5" in text and "--low-feed-kg=1" in text and " run " in text
    with pytest.raises(tp.Abort, match="time"):
        tp.schedule_monitor(ex, tmp_path, time="25:00", register=False, verbose=0)
    with pytest.raises(tp.Abort, match="Unknown argument"):
        tp.schedule_monitor(ex, tmp_path, nope=1, register=False, verbose=0)


def test_gui_builds():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    from tidypptsdm.gui import App
    app = App(root)
    assert app.b_run["text"].endswith("运行监控")
    root.destroy()


def test_iso_times_with_time_zone(tmp_path):
    """NEDAP exports such as 2025-01-24T00:34:17Z are UTC: the days must be
    counted in local time, so the results equal those of the plain export."""
    raw = tp.load_example("nedap")
    local = pd.to_datetime(raw["visit_time"])
    iso = raw.copy()
    iso["visit_time"] = (local - pd.Timedelta(hours=8)).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    iso.to_csv(tmp_path / "iso.csv", index=False)
    d = tp.read_station(tmp_path / "iso.csv", time_zone="Asia/Shanghai", verbose=0)
    assert (d["entry_time"] == local).all()
    ref = tp.run_monitor(raw, days=7, verbose=0)
    mon = tp.run_monitor(tmp_path / "iso.csv", days=7, time_zone="Asia/Shanghai", verbose=0)
    pd.testing.assert_frame_equal(mon.stations, ref.stations)
    pd.testing.assert_frame_equal(mon.pig_summary, ref.pig_summary)
    # an offset in the text works as well, and times without zone stay as they are
    iso["visit_time"] = local.dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    d2 = tp.prep_visits(iso, time_zone="Asia/Shanghai", verbose=0)
    assert (d2["entry_time"].sort_values().to_numpy() == local.sort_values().to_numpy()).all()
    with pytest.raises(tp.Abort, match="time zone"):
        tp.read_station(tmp_path / "iso.csv", time_zone="Mars/Base", verbose=0)


def test_old_data_note(tmp_path):
    # the example data end in 2024: the report still covers their last days
    mon = tp.run_monitor(tp.load_example("nedap"), days=7, verbose=0)
    assert mon.settings["end_date"] == pd.Timestamp("2024-05-25")
    assert "days ago" in mon.settings["stale_note"]
    html = tp.write_monitor_report(mon, tmp_path, verbose=0).read_text(encoding="utf-8")
    assert "old data" in html
    # a past end date asked on purpose gives no note
    past = tp.run_monitor(tp.load_example("nedap"), days=7, end_date="2024-04-01", verbose=0)
    assert past.settings["stale_note"] == ""
    assert past.stations["date"].max() == pd.Timestamp("2024-04-01")


def test_fixed_offset_time_zone(tmp_path):
    raw = tp.load_example("nedap").head(300)
    local = pd.to_datetime(raw["visit_time"])
    iso = raw.copy()
    iso["visit_time"] = (local - pd.Timedelta(hours=8)).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    iso.to_csv(tmp_path / "iso.csv", index=False)
    for tz in ("+08:00", "UTC+8"):
        d = tp.read_station(tmp_path / "iso.csv", time_zone=tz, verbose=0)
        assert (d["entry_time"] == local).all()


def test_long_pig_ids_fit_in_the_plots():
    v = tp.prep_visits(tp.load_example("nedap"), verbose=0)
    v["responder"] = v["responder"].map(lambda r: f"9980260421{int(r):05d}" if isinstance(r, str) else r)
    mon = tp.run_monitor(v, days=7, verbose=0)
    for kind in ("intake",):
        p = tp.plot_monitor(mon, kind, "101")[0]
        fig = p.figure
        fig.canvas.draw()
        r = fig.canvas.get_renderer()
        box = fig.bbox
        items = fig.legends + [t for ax in fig.axes for t in ax.get_yticklabels()]
        for it in items:
            e = it.get_window_extent(renderer=r)
            assert e.x0 >= box.x0 - 1 and e.x1 <= box.x1 + 1, kind
        if kind == "intake":   # the legend does not overlap the bars
            leg = fig.legends[0].get_window_extent(renderer=r)
            assert all(leg.x0 >= ax.get_window_extent(renderer=r).x1 for ax in fig.axes)


def test_house_of_a_station():
    raw = tp.load_example("nedap")
    names = {"101": "1201", "102": "201"}
    raw["location"] = raw["location"].astype(str).map(names)

    def houses(**args):
        return tp.monitor_houses(raw, days=2, verbose=0, **args)["house"].unique().tolist()

    assert houses() == ["2", "12"]                       # the last 2 characters number the station
    assert houses(station_width=1) == ["20", "120"]
    assert houses(house_width=1) == ["1", "2"]           # as in the R package
    raw["location"] = raw["location"].map({"1201": "12-01", "201": "7"})
    assert sorted(houses()) == ["-", "12"]               # separator dropped; "7" names no house
    with pytest.raises(tp.Abort, match="station_width"):
        houses(station_width=0)
