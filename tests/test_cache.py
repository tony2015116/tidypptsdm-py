"""The monitor on cached exports must equal the monitor on all files read anew."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm import _cache, _station
from tidypptsdm._prep import prep_visits
from tidypptsdm._station import resolve_files
from tidypptsdm._zh import ListSink, run_zh

TABLES = ["stations", "houses", "pigs", "pig_summary", "hours", "alerts"]


@pytest.fixture(scope="module")
def days():
    """The example, moved between stations: one pig changes pens, one is misread now and then."""
    raw = tp.load_example("nedap").astype({"location": str, "visit_time": str})
    d = raw["visit_time"].str[:10]
    a = raw[raw["location"] == "101"]
    pigs = a["responder"].value_counts().index
    raw.loc[(raw["location"] == "101") & (raw["responder"] == pigs[0]) & (d >= "2024-04-20"), "location"] = "102"
    misread = raw.index[(raw["location"] == "101") & (raw["responder"] == pigs[1])][::150]
    raw.loc[misread, "location"] = "102"
    return {k: g for k, g in raw.groupby([raw["location"], d])}


def write(folder, days, first="2024-02-19", last="2024-05-25", on=None):
    for (loc, day), g in days.items():
        if first <= day <= last:
            (folder / loc).mkdir(parents=True, exist_ok=True)
            got = on or (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
            g.to_csv(folder / loc / f"location{loc}_{day}data_{got}download.csv", index=False)


def check(folder, cache, **args):
    """Cached and read anew: the same six tables, the same visits of the window."""
    files = resolve_files(folder)
    d, everything = _cache.read_window(files, cache, args.get("days", 7), args.get("end_date"))
    a = tp.run_monitor(prep_visits(d, verbose=0), verbose=0, **args)
    full = prep_visits(tp.read_station(files, verbose=0), verbose=0)
    b = tp.run_monitor(full, verbose=0, **args)
    for t in TABLES:
        pd.testing.assert_frame_equal(getattr(a, t), getattr(b, t), obj=t)
    pd.testing.assert_frame_equal(a.visits.drop(columns="seq_days"), b.visits.drop(columns="seq_days"))
    assert a.settings["data_last_date"] == b.settings["data_last_date"]
    assert everything.pigs == full["responder"].nunique()
    assert everything.stations == full["location"].nunique()
    assert everything.days == (full["date"].max() - full["date"].min()).days + 1
    return d


def reads(monkeypatch):
    """Counts the files that are really read."""
    seen = []
    real = _station.read_standard
    monkeypatch.setattr(_cache, "read_standard", lambda paths, *a: seen.append(len(paths)) or real(paths, *a))
    return seen


def test_day_by_day(tmp_path, days, monkeypatch):
    raw, cache = tmp_path / "raw", tmp_path / "cache"
    write(raw, days, last="2024-05-20")
    seen = reads(monkeypatch)
    d = check(raw, cache)
    assert len(d) < 0.5 * sum(len(g) for g in days.values())        # old days are not loaded...
    assert d["entry_time"].min() < pd.Timestamp("2024-03-01")       # ...except of pigs seen at two stations
    for day in ("2024-05-21", "2024-05-22", "2024-05-23"):
        write(raw, days, first=day, last=day)
        check(raw, cache)
    check(raw, cache)
    assert seen[1:] == [2, 2, 2]                                    # only the new files are read
    check(raw, cache, days=30)
    check(raw, cache, end_date="2024-04-25")
    assert len(seen) == 4


def test_files_that_change(tmp_path, days, monkeypatch):
    raw, cache = tmp_path / "raw", tmp_path / "cache"
    write(raw, days, first="2024-04-20", last="2024-05-24")
    check(raw, cache)
    seen = reads(monkeypatch)
    write(raw, days, first="2024-04-10", last="2024-04-19")                       # older days, later
    check(raw, cache)
    write(raw, days, first="2024-05-24", last="2024-05-24", on="2024-06-01")     # downloaded again
    check(raw, cache)
    (raw / "101" / "location101_2024-05-22data_2024-05-23download.csv").unlink()
    check(raw, cache)
    f = raw / "102" / "location102_2024-05-23data_2024-05-24download.csv"         # edited
    f.write_text("\n".join(f.read_text().splitlines()[:40]) + "\n")
    check(raw, cache)
    assert seen == [20, 2, 1]


@pytest.mark.parametrize("damage", ["index", "chunk", "missing chunk", "version"])
def test_damaged_cache_is_made_anew(tmp_path, days, damage, monkeypatch):
    raw, cache = tmp_path / "raw", tmp_path / "cache"
    write(raw, days, first="2024-05-01")
    check(raw, cache)
    chunk = max(p for p in cache.glob("*.npz") if p.name != "index.npz")
    if damage == "index":
        (cache / "index.npz").write_bytes(b"not a zip")
    elif damage == "chunk":
        chunk.write_bytes(chunk.read_bytes()[:200])
    elif damage == "missing chunk":
        chunk.unlink()
    else:
        monkeypatch.setattr(_cache, "VERSION", 999)
    seen = reads(monkeypatch)
    check(raw, cache)
    check(raw, cache)
    assert seen == [len(resolve_files(raw))]


def test_cache_that_cannot_be_written(tmp_path, days):
    raw = tmp_path / "raw"
    write(raw, days, first="2024-05-10")
    (tmp_path / "file").write_text("")
    check(raw, tmp_path / "file" / "cache")


def test_run_writes_the_cache_and_says_the_same(tmp_path, days):
    raw, out = tmp_path / "raw", tmp_path / "out"
    write(raw, days, first="2024-05-10")
    lines = []
    for _ in range(2):
        sink = ListSink()
        assert run_zh(raw, out, sink, days=5, format="csv", workers=1)
        lines.append([t.split(" · ")[0] for t, _ in sink.lines if t[:1] in "①②③④⑤"])
    assert lines[0] == lines[1] and len(lines[0]) == 5
    assert (out / ".cache" / "index.npz").exists()


# ---- reading many files together --------------------------------------------------------------

def one_by_one(paths, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(_station, "_read_together", lambda *a: None)
        return tp.read_station(paths, verbose=0)


def test_together_equals_one_by_one(tmp_path, days, monkeypatch):
    raw = tmp_path / "raw"
    write(raw, days, first="2024-05-01")
    some = [g.copy() for g in list(days.values())[:9]]
    more = tmp_path / "raw" / "x"
    more.mkdir()
    some[0]["weight"] = pd.to_numeric(some[0]["weight"]) / 1000                   # this file in kg
    some[0].to_csv(more / "kg.csv", index=False)
    some[1]["weight"] = np.nan
    some[1].to_csv(more / "no_weight.csv", index=False)
    some[2].head(0).to_csv(more / "only_header.csv", index=False)
    some[3].to_csv(more / "bom.csv", index=False, encoding="utf-8-sig", lineterminator="\r\n")
    (more / "no_newline.csv").write_text(some[4].to_csv(index=False).rstrip("\n"))
    some[5]["visit_time"] = some[5]["visit_time"].str.replace("-", "/")
    some[5].to_csv(more / "slashes.csv", index=False)
    some[6].to_csv(more / "tab.txt", index=False, sep="\t")
    some[7].assign(state="a\nb").to_csv(more / "quoted.csv", index=False)
    some[8].to_excel(more / "sheet.xlsx", index=False)
    files = resolve_files(raw)
    pd.testing.assert_frame_equal(tp.read_station(files, verbose=0), one_by_one(files, monkeypatch))
    for batch in (files[:40], [p for p in files if p.parent.name == "x"]):
        pd.testing.assert_frame_equal(tp.read_station(batch, verbose=0), one_by_one(batch, monkeypatch))


def test_together_names_the_broken_file(tmp_path, days):
    write(tmp_path, days, first="2024-05-20")
    f = tmp_path / "101" / "location101_2024-05-22data_2024-05-23download.csv"
    lines = f.read_text().splitlines()
    lines[3] = lines[3].replace("2024-05-22", "yesterday")
    f.write_text("\n".join(lines) + "\n")
    with pytest.raises(tp.Abort, match=f.name):
        tp.read_station(tmp_path, verbose=0)
    with pytest.raises(tp.Abort, match=f.name):
        _cache.read_window(resolve_files(tmp_path), tmp_path / "cache", 7)
