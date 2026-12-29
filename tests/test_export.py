"""导出合并数据: one CSV with every visit, for tidypptsda, and one row per pig and day."""

import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm import _export
from tidypptsdm._export import Batch, batch_of, export_zh
from tidypptsdm._prep import prep_visits
from tidypptsdm._zh import ListSink


def write(folder, raw, col="location"):
    """A file per station."""
    for loc, g in raw.groupby(col):
        f = folder / str(loc) / f"{loc}.csv"
        f.parent.mkdir(parents=True, exist_ok=True)
        g.to_csv(f, index=False)
    return folder


def run(data, out, **args):
    sink = ListSink()
    folders = export_zh(data, out, sink, farm="一场", **args)
    return folders, sink.text


def read(folder):
    text = {"responder": str, "Tag": str, "responder_raw": str, "location": str, "测定站": str, "耳标号": str, "原耳标号": str}
    return (pd.read_csv(folder / "访问明细" / "访问明细.csv", dtype=text),
            pd.read_csv(folder / "每头猪每天.csv", dtype=text))


@pytest.fixture(scope="module")
def moved():
    """The example with a pig that moves to 102, one that is misread there and one with a new tag."""
    raw = tp.load_example("nedap").astype({"location": str, "responder": str, "visit_time": str})
    day, at = raw["visit_time"].str[:10], raw["location"] == "101"
    mover, misread, retagged = raw.loc[at & (raw["responder"].str.len() > 3), "responder"].value_counts().index[:3]
    raw.loc[(raw["responder"] == mover) & (day >= "2024-04-20"), "location"] = "102"
    raw.loc[raw.index[raw["responder"] == misread][::150], "location"] = "102"
    raw.loc[(raw["responder"] == retagged) & (day > "2024-04-01"), "responder"] = "99001"
    return raw, mover, misread, retagged


@pytest.mark.parametrize("station", ["nedap", "fire"])
def test_visits_read_back_as_the_exports(tmp_path, station):
    raw = tp.load_example(station)
    data = write(tmp_path / "raw", raw, "location" if station == "nedap" else "Location")
    (folder,), _ = run(data, tmp_path / "out", end="2100-01-01")
    a = prep_visits(tp.read_station(data, verbose=0), verbose=0)
    b = prep_visits(tp.read_station(folder / "访问明细", verbose=0), verbose=0)
    assert b.attrs["station"] == station and len(b) > 9000
    pd.testing.assert_frame_equal(a.drop(columns="source_file"), b.drop(columns="source_file"))


def test_moved_misread_and_retagged_pigs(tmp_path, moved):
    raw, mover, misread, old = moved
    data, out = write(tmp_path / "raw", raw), tmp_path / "out"
    out.mkdir()
    (out / "换耳标.txt").write_text(f"{old} 99001 2024-04-01\n", encoding="utf-8")
    (folder,), log = run(data, out, end="2100-01-01")
    v, d = read(folder)
    # the visits, read by a package that knows nothing of 换耳标.txt, are those of the monitor
    a = prep_visits(tp.read_station(data, verbose=0), verbose=0, retags=[(old, "99001", "2024-04-01")])
    b = prep_visits(tp.read_station(folder / "访问明细", verbose=0), verbose=0)
    drop = ["source_file", "responder_raw"]
    pd.testing.assert_frame_equal(a.drop(columns=drop), b.drop(columns=drop))
    assert set(v.loc[v["responder"] == mover, "location"]) == {"101", "102"}
    x = v[v["note"] == "可能误读"]
    assert set(x["responder"]) == {misread} and set(x["location"]) == {"102"}
    assert old not in set(v["responder"]) and set(v.loc[v["responder"] == "99001", "responder_raw"]) == {old, "99001"}
    assert (v["note"] == "没读到耳标").sum() == v["responder"].isna().sum() == 211
    # one row per pig and day, with the feed of the monitor
    a.attrs.clear()     # a table in there, which pandas before 3 cannot compare
    assert not d.duplicated(["耳标号", "日期"]).any()
    feed = a[a["identified"]].groupby(["responder", a["date"].dt.strftime("%Y-%m-%d")])["feed_intake"].sum() / 1000
    got = d.set_index(["耳标号", "日期"])["采食量（kg）"]
    assert len(got) == len(feed) and (got - feed.rename_axis(["耳标号", "日期"])).abs().max() < 0.001
    assert set(d.loc[d["耳标号"] == "99001", "原耳标号"]) == {old, "99001"}


def test_days_agree_with_the_monitor(tmp_path):
    data = write(tmp_path / "raw", tp.load_example("nedap"))
    (folder,), _ = run(data, tmp_path / "out")
    d = read(folder)[1]
    mon = tp.run_monitor(prep_visits(tp.read_station(data, verbose=0), verbose=0), days=7, end_date="2024-05-24", verbose=0)
    p = mon.pigs[mon.pigs["n_visits"] > 0]
    m = p.assign(日期=p["date"].dt.strftime("%Y-%m-%d")).merge(d, left_on=["responder", "日期"], right_on=["耳标号", "日期"])
    assert len(m) == len(p) == (d["日期"] >= "2024-05-18").sum()
    assert (m["n_visits"] == m["访问次数"]).all() and (m["feed_kg"] - m["采食量（kg）"]).abs().max() < 0.01


def test_batch_of():
    batches = [Batch("b1", ["101", "102"], "2024-01-10"), Batch("b2", ["101"], "2024-03-01"), Batch("b3", ["103"])]
    loc = pd.Series(["101", "101", "101", "102", "103", "104"])
    day = pd.to_datetime(pd.Series(["2024-01-09", "2024-01-10", "2024-03-01", "2024-03-01", "2020-01-01", "2020-01-01"]))
    assert list(batch_of(loc, day, batches)) == [None, "b1", "b2", "b1", "b3", ""]


def test_batches_days_and_stations(tmp_path):
    data, out = write(tmp_path / "raw", tp.load_example("nedap")), tmp_path / "out"
    batches = [Batch("batch1", ["101"], "2024-03-01"), Batch("batch2", ["101"], "2024-05-01")]
    (folder,), log = run(data, out, batches=batches)
    v, d = read(folder)
    assert folder == out / "合并数据" / "一场_2024-02-19至2024-05-24"      # 05-25 is not a whole day
    assert "所以导出到前一天 2024-05-24" in log and "read_station(" in log
    first = v.groupby(v["batch"].fillna(""))["visit_time"].agg(["min", "max"])
    assert first["min"].str[:10].to_dict() == {"": "2024-02-19", "batch1": "2024-03-01", "batch2": "2024-05-01"}
    assert first.loc["batch1", "max"][:10] == "2024-04-30"
    folders, _ = run(data, out, batches=batches, only=["batch1", "batch2"], split=True, days=False)
    assert [f.name for f in folders] == ["一场_batch1_2024-03-01至2024-05-24", "一场_batch2_2024-05-01至2024-05-24"]
    assert not (folders[0] / "每头猪每天.csv").exists()
    (folder,), log = run(data, out, stations=["102", "900"], start="2024-04-01", end="2024-04-02", visits=False)
    assert folder.name == "一场_测定站102、900_2024-04-01至2024-04-02" and not (folder / "访问明细").exists()
    assert "没有数据：900" in log
    folders, log = run(data, out, batches=batches, only=["batch2"], end="2024-04-02")
    assert folders is None and "没有导出" in log


def test_open_in_excel(tmp_path, monkeypatch):
    data = write(tmp_path / "raw", tp.load_example("nedap").head(500))
    (folder,), _ = run(data, tmp_path / "out")
    before = (folder / "每头猪每天.csv").read_bytes()

    def locked(*_):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(_export.os, "replace", locked)
    folders, log = run(data, tmp_path / "out")
    assert folders is None and "先关闭再导出" in log and "访问明细.csv" in log
    assert (folder / "每头猪每天.csv").read_bytes() == before and not list(folder.rglob("*.tmp"))
