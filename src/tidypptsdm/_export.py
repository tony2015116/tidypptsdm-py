"""导出合并数据 of tidyppt-station: the visits of all stations and days in one CSV, and one row
per pig and day in another.

The visits go to the R package tidypptsda, so 访问明细.csv has the columns and units of the
station's own export: ``read_station()`` there knows them and leaves out the columns added at
the end (``batch``, ``responder_now``, ``responder_raw``, ``note``). tidypptsda looks for feeder errors and misread
tags itself, so nothing is taken away but what no analysis can use: rows without a time,
duplicates, weights of 0 and the days before the first and after the last test day.

A pig that got new ear tags is one pig, under its first tag (the farm's own records have that
one) or the tag that it wears now (as in the report).

``read_station()`` reads every CSV in a folder, so 访问明细.csv is alone in its folder, and each
export has a folder of its own.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ._cache import FOLDER, _identified, read_window
from ._messages import Abort, capture
from ._monitor import _daily_station, iqr_outlier, natural_order, settle_periods
from ._prep import prep_visits
from ._retag import Retags, read_retags
from ._station import resolve_files
from ._watch import choose_end_date
from ._zh import LOG_NAME, Sink, _rule, _secs, error_zh, note_zh

EXPORT_FOLDER = "合并数据"
VISITS, DAYS = "访问明细", "每头猪每天"
EXCEL_ROWS = 1_048_575      # below the header
ALL_DAYS = 36_500
IQR_K = 1.5
OTHER_TAG = {"first": "now", "now": "first"}
UNREAD, MISREAD, OUTLIER = "没读到耳标", "可能误读", "体重异常"


@dataclass
class Batch:
    """Stations in test from ``start`` to ``end`` ('' = no first or last day)."""
    name: str
    stations: list[str] = field(default_factory=list)
    start: str = ""
    end: str = ""


# ---- the tables --------------------------------------------------------------------------------

def batch_of(location: pd.Series, date: pd.Series, batches: list[Batch]) -> pd.Series:
    """The batch of each visit: the one of its station that was in test that day.
    '' for a station in no batch, None on a day that no batch of the station was in test."""
    out = pd.Series("", index=location.index, dtype=object)
    for loc in location.dropna().unique():
        mine = [b for b in batches if loc in b.stations]
        if mine:
            at = location == loc
            out[at] = None
            days = [tuple(pd.Timestamp(d) if d else None for d in (b.start, b.end)) for b in mine]
            for start, end, i in settle_periods(days):
                out[at & (date >= start) & (date <= end)] = mine[i].name
    return out


def _weight_outliers(v: pd.DataFrame) -> pd.Series:
    """As in the monitor: outside the Tukey fences of the pig's weights at the station that day."""
    w = v[v["identified"] & v["weight"].notna()]
    out = pd.Series(False, index=v.index)
    if len(w):
        out[w.index] = w.groupby(["location", "date", "responder"])["weight"].transform(
            lambda s: iqr_outlier(s.to_numpy(), IQR_K)).astype(bool)
    return out


def _tags_now(v: pd.DataFrame, retags: Retags) -> pd.Series:
    """The tag that the pig of each visit wears now, also of misreads; None when none was read."""
    raw = v["responder_raw"].str.strip()
    misread = ~v["identified"] & _identified(raw)
    out = v["responder"].copy()
    if misread.any():
        out[misread] = retags.apply(raw[misread], v.loc[misread, "entry_time"])
    return out


def first_tags(now: pd.Series, time: pd.Series, retags: Retags) -> tuple[dict[str, str], list[str]]:
    """{tag worn now: first tag of that pig}, a different one for every pig, and what to tell.
    A lost tag can be put on another pig: the pig that came first has the number, the next "-2"."""
    came = time.groupby(now).min().sort_values(kind="stable")
    names, notes = {}, []
    taken = set(came.index) | retags.tags
    by_first: dict[str, list[str]] = {}
    for tag in came.index:
        by_first.setdefault(retags.first(tag), []).append(tag)
    for first, pigs in by_first.items():
        names[pigs[0]] = first
        for i, tag in enumerate(pigs[1:], 2):
            while (name := f"{first}-{i}") in taken:
                i += 1
            taken.add(name)
            names[tag] = name
            notes.append(f"⚠ 最初的耳标号 {first} 有不止一头猪用过：{first} 是现在戴 {pigs[0]} 的猪；"
                         f"{came[tag]:%Y-%m-%d} 起来的另一头（现在戴 {tag}）写成 {name}，请和档案核对")
    return names, notes


def visits_table(v: pd.DataFrame, station: str, tags: str = "first") -> pd.DataFrame:
    """访问明细. ``v``: prep_visits() with the columns ``batch``, ``outlier``, ``now`` and ``first``."""
    raw = v["responder_raw"].str.strip()
    misread = ~v["identified"] & _identified(raw)
    # a misread keeps its tag: tidypptsda finds misreads itself
    tag = v[tags].where(v["now"].notna(), v["responder_raw"])
    other = OTHER_TAG[tags]
    note = np.select([misread, ~v["identified"], v["outlier"]], [MISREAD, UNREAD, OUTLIER], "")
    at = v["entry_time"].dt
    if station == "fire":
        def kg(c):
            return (v[c] / 1000).round(6)

        d = {"Tag": tag, "Location": v["location"], "Date": at.strftime("%Y-%m-%d"), "Entry": at.strftime("%H:%M:%S"),
             "Exit": v["exit_time"].dt.strftime("%H:%M:%S"), "Ent Wt": kg("trough_in"), "Ext Wt": kg("trough_out"),
             "Consumed": kg("feed_intake"), "Weight": v["weight"].round(6), "Topup Amount": kg("topup")}
    else:
        d = {"responder": tag, "location": v["location"], "visit_time": at.strftime("%Y-%m-%d %H:%M:%S"),
             "duration": v["duration"], "feed_intake": v["feed_intake"].round(6), "weight": v["weight"].round(6)}
    if "breed" in v.columns:
        d["breed"] = v["breed"]
    return pd.DataFrame(d | {"batch": v["batch"], f"responder_{other}": v[other], "responder_raw": v["responder_raw"], "note": note})


def days_table(v: pd.DataFrame, tags: str = "first") -> pd.DataFrame:
    """每头猪每天: the days that a pig came. The feed intake is as recorded, not corrected."""
    v = v[v["identified"]]
    pigs = v.drop_duplicates("responder").set_index("responder")[["now", "first"]]
    v = v.assign(kept=v["weight"].where(~v["outlier"]), raw=v["responder_raw"].str.strip())
    d = v.groupby(["responder", "date"], as_index=False).agg(
        n=("entry_time", "size"), feed=("feed_intake", "sum"), sec=("duration", "sum"), weight=("kept", "median"),
        weighed=("weight", "count"), out=("outlier", "sum"))
    read = v[["responder", "date", "raw"]].drop_duplicates().groupby(["responder", "date"], as_index=False)["raw"].agg("、".join)
    d = d.merge(read, on=["responder", "date"]).merge(_daily_station(v), on=["responder", "date"])
    d = d.merge(v[["responder", "date", "location", "batch"]].drop_duplicates(), on=["responder", "date", "location"])
    d["tag"], d["other"] = d["responder"].map(pigs[tags]), d["responder"].map(pigs[OTHER_TAG[tags]])
    for c in ("location", "tag"):
        d["_" + c] = d[c].map({x: i for i, x in enumerate(natural_order(d[c]))})
    d = d.sort_values(["_location", "_tag", "date"], kind="stable")
    return pd.DataFrame({
        "批次": d["batch"], "测定站": d["location"], "耳标号": d["tag"],
        {"now": "现在耳标号", "first": "最初耳标号"}[OTHER_TAG[tags]]: d["other"], "当天耳标号": d["raw"],
        "日期": d["date"].dt.strftime("%Y-%m-%d"), "采食量（kg）": (d["feed"] / 1000).round(3), "访问次数": d["n"],
        "占用时间（分钟）": (d["sec"] / 60).round(1), "体重（kg）": d["weight"].round(2), "体重记录次数": d["weighed"],
        "体重异常次数": d["out"].astype(int)}).reset_index(drop=True)


# ---- files -------------------------------------------------------------------------------------

def _save(df: pd.DataFrame, path: Path) -> None:
    """Whole or not at all: a file that is open in Excel stays as it was."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")       # not .csv: read_station() would read it
    try:
        df.to_csv(tmp, index=False, encoding="utf-8-sig")
        os.replace(tmp, path)
    except PermissionError as e:
        raise PermissionError(e.errno, e.strerror, str(path)) from e
    finally:
        tmp.unlink(missing_ok=True)


def _folder_name(*parts: str) -> str:
    return "_".join(re.sub(r'[\\/:*?"<>|\s]+', "-", p).strip("-.") for p in parts if p)


def _some(names: list[str], what: str) -> str:
    return "、".join(names) if len(names) <= 3 else f"{names[0]}等{len(names)}{what}"


# ---- the run -----------------------------------------------------------------------------------

def export_zh(data, out_dir, sink: Sink, farm: str = "", batches: list[Batch] | None = None,
              only: list[str] | None = None, stations: list[str] | None = None, start: str = "", end: str = "",
              visits: bool = True, days: bool = True, split: bool = False, tags: str = "first", station: str | None = None,
              time_zone: str = "local") -> list[Path] | None:
    """Write 访问明细.csv and 每头猪每天.csv into ``<out_dir>/合并数据/<farm_days>/``.

    ``only``: the names of the batches to export, '' for the stations in no batch; None = all. The
    folder is named after them.
    ``stations``: only these stations. ``start`` and ``end`` '' = from the first test day to the last
    whole day. ``split``: a folder for each batch. ``tags``: a pig that got new ear tags is
    written under its "first" tag or the one it wears "now". ``out_dir`` is the result folder of the monitor,
    with its 换耳标.txt and cache. Returns the folders, or None when it failed (the lines say why)."""
    t0 = time.perf_counter()
    batches = batches or []
    sink.line(_rule(f"{_dt.datetime.now():%Y-%m-%d %H:%M} 导出合并数据" + (f"：场“{farm}”" if farm else "")), "head")
    folders: list[Path] = []
    try:
        with capture() as notes:
            sink.progress("读取数据…", 0.05)
            files = resolve_files(data)
            retags = read_retags(out_dir)
            raw, _ = read_window(files, Path(out_dir) / FOLDER, days=ALL_DAYS, station=station, time_zone=time_zone,
                                 retags=retags)
            kind = raw.attrs["station"]
            sink.progress("整理数据…", 0.45)
            v = prep_visits(raw, verbose=0, retags=retags)
            del raw
            v.attrs.clear()         # a table in there: pandas before 3 cannot compare it when it joins pieces
            problems = retags.problems + retags.check(v)
            problems += [f"耳标 {n} 登记给了 {a} 和 {b} 两头猪，它们的数据算成了一头，请核对" for n, a, b in retags.shared()]
            # of all data, so that a pig has the same number in every export
            v["now"] = _tags_now(v, retags)
            names, same_first = first_tags(v["now"], v["entry_time"], retags)
            v["first"] = v["now"].map(names)
            last, note = (end, "") if end else choose_end_date(v)
            if last is None:        # the last day, but not today: it is not over
                last = min(v["date"].max(), pd.Timestamp(_dt.date.today()) - pd.Timedelta(days=1))
            last = pd.Timestamp(last)
            v["batch"] = batch_of(v["location"], v["date"], batches)
            keep = v["location"].notna() & v["batch"].notna() & (v["date"] <= last)
            if start:
                keep &= v["date"] >= pd.Timestamp(start)
            if only is not None:
                keep &= v["batch"].isin(only)
            if stations:
                keep &= v["location"].isin(stations)
                if missing := [s for s in stations if s not in set(v["location"])]:
                    sink.line(f"⚠ 这些测定站没有数据：{'、'.join(missing)}", "warn")
            v = v[keep].reset_index(drop=True)
            if not len(v):
                sink.line("✗ 没有导出：所选的日期、批次和测定站没有数据。", "bad")
                return None
            v["outlier"] = _weight_outliers(v)
        if note:
            sink.line("ℹ " + note.replace("监控到前一天", "导出到前一天"), None)
        renamed = v.loc[v["first"] != v["now"], ["first", "now"]].dropna().drop_duplicates()
        if len(renamed):
            sink.line(f"ℹ {len(renamed)} 头猪补打过耳标，" + ("耳标号写最初的，现在的号在“现在耳标号”列（访问明细里是 responder_now）"
                      if tags == "first" else "耳标号写现在的，最初的号在“最初耳标号”列（访问明细里是 responder_first）"), None)
        for text in same_first:
            sink.line(text, "warn")
        sink.progress("写出 CSV…", 0.7)
        ended = {b.name: b.end for b in batches}
        parts = [(b, g.reset_index(drop=True)) for b, g in v.groupby("batch", sort=False)] if split else [(None, v)]
        for batch, g in parts:
            names = [batch] if batch is not None else only or []
            chosen = [b or "其他测定站" for b in names]
            ends = [ended.get(b, "") for b in g["batch"].unique()]      # all finished: the last test day
            to = min(last, max(map(pd.Timestamp, ends))) if all(ends) else last
            span = f"{pd.Timestamp(start) if start else g['date'].min():%Y-%m-%d}至{to:%Y-%m-%d}"
            folder = Path(out_dir) / EXPORT_FOLDER / _folder_name(
                farm, _some(chosen, "批") if chosen else "", "测定站" + _some(stations, "台") if stations else "", span,
                "现在耳标号" if tags == "now" else "")
            sink.line(f"{'、'.join(chosen) or '全部'}，{g['date'].min():%Y-%m-%d} 至 {g['date'].max():%Y-%m-%d}，"
                      f"{g['location'].nunique()} 台测定站：", None)
            if visits:
                table = visits_table(g, kind, tags)
                _save(table, folder / VISITS / f"{VISITS}.csv")
                unread = int((table["note"] == UNREAD).sum())
                sink.line(f"✓ {VISITS}：{len(g):,} 行" + (f"（没读到耳标的 {unread:,} 行也保留）" if unread else ""), "ok")
                if len(g) > EXCEL_ROWS:
                    sink.line(f"⚠ 超过 Excel 能显示的 {EXCEL_ROWS:,} 行，用 Excel 打开只看得到前面的；R 可以全部读入。", "warn")
            if days:
                d = days_table(g, tags)
                _save(d, folder / f"{DAYS}.csv")
                sink.line(f"✓ {DAYS}：{len(d):,} 行，{d['耳标号'].nunique():,} 头猪", "ok")
            folders.append(folder)
            sink.line(f"保存在 {folder}", None)
            if visits:
                sink.line(f'在 R 里这样读：raw <- read_station("{(folder / VISITS).as_posix()}")', None)
    except Abort as e:
        text, todo = error_zh(str(e))
        sink.line(f"✗ 没有完成：{text}", "bad")
        if todo:
            sink.line(f"   怎么办：{todo}", None)
        sink.detail(f"   原文：{e}")
        return None
    except PermissionError as e:
        sink.line(f"✗ 没有完成：文件被占用或没有写入权限：{e.filename or e}", "bad")
        sink.line("   怎么办：如果这个 CSV 正在 Excel 里打开，请先关闭再导出。", None)
        sink.detail(traceback.format_exc())
        return None
    except Exception as e:  # noqa: BLE001 - as in run_zh()
        sink.line(f"✗ 没有完成：程序出错：{type(e).__name__}: {e}", "bad")
        sink.line(f"   怎么办：请把结果文件夹里的 {LOG_NAME} 发给维护者。", None)
        sink.detail(traceback.format_exc())
        return None
    for text in problems:
        sink.line(f"⚠ 换耳标.txt：{text}", "warn")
    for text in dict.fromkeys(filter(None, (note_zh(n) for _, n in notes))):
        sink.line(f"ℹ {text}", None)
    sink.line(f"共用时 {_secs(time.perf_counter() - t0)}。", None)
    sink.progress("", 1.0)
    return folders
