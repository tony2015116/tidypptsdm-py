"""Parsed exports, kept between runs, so that the daily monitor reads only new files.

The raw folder grows by one file per station and day, while the monitor looks at the last
days only. Next to the results, ``.cache/`` keeps the standard rows of every file (see
``read_station()``), one ``.npz`` per last day of the files, and ``index.npz`` with, per
file, its size and time stamp and the pigs in it.

What makes the result the same as reading everything (tests/test_cache.py):

- a file whose size or time stamp changed is read again, and a removed file is dropped;
- the only step that looks further back than the window is the one that tells misreads from
  transfers (``prep_visits()``), and only for pigs seen at more than one station: all visits
  of those pigs are loaded, however old;
- anything unexpected in the cache: it is made anew from the files.

The folder can be deleted at any time. Arrays only (``allow_pickle=False``): opening a cache
never runs code.
"""

from __future__ import annotations

import json
import os
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ._messages import msg
from ._monitor import ACTIVE_DAYS, _as_day, _check_whole
from ._retag import Retags
from ._station import (STD_COLS, TZ_NOTES, _tz_label, detect_station, read_raw_file, read_standard,
                       resolve_time_zone)

VERSION = 1            # raise when the standard rows change
FOLDER = ".cache"
TEXT = ["responder", "location", "breed"]
TIMES = ["entry_time", "exit_time"]
NUMBERS = [c for c in STD_COLS if c not in TEXT + TIMES]
NO_TIME = np.iinfo(np.int64).min
DAY = 86_400_000_000_000   # ns


@dataclass
class Overview:
    """All files together, also the days that were not loaded."""

    pigs: int
    stations: int
    days: int
    rows: int
    unidentified: int       # no transponder read; misreads are found later


# ---- arrays in files ------------------------------------------------------------------------

def _save(path: Path, arrays: dict[str, np.ndarray]) -> None:
    tmp = path.with_name(f"{uuid.uuid4().hex}.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            for name, a in arrays.items():
                with z.open(name + ".npy", "w") as f:
                    np.lib.format.write_array(f, np.asarray(a), allow_pickle=False)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _load(path: Path) -> dict[str, np.ndarray]:
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def _codes(x) -> tuple[np.ndarray, np.ndarray]:
    codes, values = pd.factorize(np.asarray(x, dtype=object))
    return codes.astype(np.int32), np.asarray(list(values), dtype=str)


def _texts(codes: np.ndarray, values: np.ndarray) -> np.ndarray:
    return np.append(values.astype(object), None)[codes]   # -1: the None at the end


def _pack(d: pd.DataFrame) -> dict[str, np.ndarray]:
    a = {c: d[c].to_numpy(float) for c in NUMBERS}
    a |= {c: d[c].to_numpy("datetime64[ns]").astype(np.int64) for c in TIMES}
    for c in TEXT:
        if c in d.columns:
            a[c], a[c + "_values"] = _codes(d[c])
    a["file"] = d["file"].to_numpy(np.int64)
    return a


def _unpack(a: dict[str, np.ndarray]) -> pd.DataFrame:
    cols = STD_COLS + (["breed"] if "breed" in a else [])
    d = {c: a[c].astype("datetime64[ns]") if c in TIMES else _texts(a[c], a[c + "_values"]) if c in TEXT else a[c]
         for c in cols}
    return pd.DataFrame(d | {"file": a["file"]})


# ---- index ----------------------------------------------------------------------------------

FILE_COLS = ["size", "mtime", "chunk", "rows", "unidentified", "no_time", "first", "last"]


class _Index:
    """One row per file (row number = file id, never reused) and the pigs in each file."""

    def __init__(self, folder: Path | None, key: dict):
        self.folder, self.key = folder, key
        self.files = pd.DataFrame({"path": pd.Series(dtype=object), "notes": pd.Series(dtype=object)}
                                  | {c: pd.Series(dtype=np.int64) for c in FILE_COLS})
        self.pigs = pd.DataFrame({"file": pd.Series(dtype=np.int64), "responder": pd.Series(dtype=object),
                                  "location": pd.Series(dtype=object)})
        self.chunks: dict[int, str] = {}   # last day of the files in it -> file name
        self.next = 0

    @classmethod
    def open(cls, folder: Path, key: dict) -> "_Index":
        new = cls(folder, key)
        a = _load(folder / "index.npz")
        meta = json.loads(str(a["meta"]))
        if meta["key"] != key:
            return new
        new.files = pd.DataFrame({"path": a["path"].astype(object), "notes": a["notes"].astype(object)}
                                 | {c: a[c] for c in FILE_COLS}, index=a["id"])
        new.pigs = pd.DataFrame({"file": a["pig_file"], "responder": _texts(a["pig"], a["pig_values"]),
                                 "location": _texts(a["at"], a["at_values"])})
        new.chunks = {int(k): v for k, v in meta["chunks"].items()}
        new.next = meta["next"]
        return new

    def save(self) -> None:
        f, p = self.files, self.pigs
        pig, pig_values = _codes(p["responder"])
        at, at_values = _codes(p["location"])
        _save(self.folder / "index.npz", {
            "meta": np.array(json.dumps({"key": self.key, "chunks": self.chunks, "next": self.next})),
            "id": f.index.to_numpy(np.int64), "path": f["path"].to_numpy(str), "notes": f["notes"].to_numpy(str),
            "pig_file": p["file"].to_numpy(np.int64), "pig": pig, "pig_values": pig_values,
            "at": at, "at_values": at_values} | {c: f[c].to_numpy(np.int64) for c in FILE_COLS})
        for old in self.folder.iterdir():
            if old.suffix == ".npz" and old.name != "index.npz" and old.name not in self.chunks.values():
                old.unlink(missing_ok=True)


def _identified(responder: pd.Series) -> pd.Series:
    """As in prep_visits(): a transponder number that is not empty or 0."""
    values = pd.Series(responder.unique(), dtype=object)
    ok = values.notna() & (values != "") & (pd.to_numeric(values, errors="coerce") != 0)
    return responder.isin(values[ok])


def _update(ix: _Index, paths: list[Path], station: str, time_zone: str) -> dict[int, pd.DataFrame]:
    """Bring the cache up to date with the files. Returns the chunks it wrote."""
    stat = [p.stat() for p in paths]
    now = pd.DataFrame({"path": [str(p.absolute()) for p in paths], "size": [s.st_size for s in stat],
                        "mtime": [s.st_mtime_ns for s in stat]})
    known = now.merge(ix.files.reset_index(names="id"), on=["path", "size", "mtime"], how="left")["id"]
    new = known.isna().to_numpy()
    gone = ix.files.index.difference(known.dropna().astype(np.int64))
    if not new.any() and not len(gone):
        return {}
    dirty = set(ix.files.loc[gone, "chunk"])
    ix.files, ix.pigs = ix.files.drop(gone), ix.pigs[~ix.pigs["file"].isin(gone)]
    fresh = pd.DataFrame()
    if new.any():
        todo = [p for p, n in zip(paths, new) if n]
        TZ_NOTES.clear()
        d = pd.concat(read_standard(todo, station, None, 0, time_zone), ignore_index=True)
        ids = {p.name: ix.next + i for i, p in enumerate(todo)}
        ix.next += len(todo)
        d["file"] = d.pop("source_file").map(ids).astype(np.int64)
        ident = _identified(d["responder"])
        g = d.groupby("file")["entry_time"]
        f = now[new].set_index(pd.Index(ids.values()))
        f["notes"] = "\n".join(sorted(TZ_NOTES))
        f["rows"] = d.groupby("file").size()
        f["unidentified"] = (~ident).groupby(d["file"]).sum()
        f["no_time"] = d["entry_time"].isna().groupby(d["file"]).sum()
        for c, t in (("first", g.min()), ("last", g.max())):
            f[c] = pd.Series(t.to_numpy("datetime64[ns]").astype(np.int64), index=t.index)
            f[c] = f[c].astype("Int64").fillna(NO_TIME)
        f["chunk"] = np.where(f["last"] == NO_TIME, -1, f["last"] // DAY)
        f[["rows", "unidentified", "no_time"]] = f[["rows", "unidentified", "no_time"]].fillna(0)
        f[FILE_COLS] = f[FILE_COLS].astype(np.int64)
        ix.files = pd.concat([ix.files, f[ix.files.columns]]) if len(ix.files) else f[ix.files.columns]
        pigs = d.loc[d["entry_time"].notna(), ["file", "responder", "location"]]
        pigs = pigs.assign(responder=pigs["responder"].where(ident, None)).drop_duplicates()
        ix.pigs = pd.concat([ix.pigs, pigs], ignore_index=True) if len(ix.pigs) else pigs
        d["chunk"] = d["file"].map(f["chunk"])
        fresh = d
        dirty |= set(f["chunk"])
    written = {}
    by_chunk = dict(list(fresh.groupby("chunk"))) if len(fresh) else {}
    for c in dirty:
        parts = []
        if c in ix.chunks:
            old = _unpack(_load(ix.folder / ix.chunks.pop(c)))
            parts.append(old[old["file"].isin(ix.files.index)])
        if c in by_chunk:
            parts.append(by_chunk[c].drop(columns="chunk"))
        parts = [p for p in parts if len(p)]
        if parts:
            written[c] = pd.concat(parts, ignore_index=True)
            ix.chunks[c] = f"{c}-{uuid.uuid4().hex[:12]}.npz"
            if ix.folder is not None:
                _save(ix.folder / ix.chunks[c], _pack(written[c]))
    if ix.folder is not None:
        ix.save()
    return written


# ---- reading --------------------------------------------------------------------------------

def read_window(paths: list[Path], cache: Path, days: int, end_date=None, station: str | None = None, retags: Retags | None = None,
                time_zone: str = "local") -> tuple[pd.DataFrame, Overview]:
    """The rows of ``read_station(paths)`` that the monitor of ``days`` days needs, in the
    same order, and an overview of all of them. ``paths`` come from ``resolve_files()``."""
    days = _check_whole(days, "days")
    if end_date is not None:
        end_date = _as_day(end_date, "end_date")
    if station is None:
        station = detect_station(read_raw_file(paths[0]))
    key = {"version": VERSION, "station": station, "time_zone": _tz_label(resolve_time_zone(time_zone))}
    try:
        cache.mkdir(parents=True, exist_ok=True)
        ix = _Index.open(cache, key)
        written = _update(ix, paths, station, time_zone)
        return _select(ix, written, paths, days, end_date, station, retags)
    except (OSError, ValueError, KeyError, IndexError, TypeError, EOFError, zipfile.BadZipFile):
        pass      # no cache yet, or not usable (an error in the exports themselves is raised again below)
    ix = _Index(cache, key)
    try:
        written = _update(ix, paths, station, time_zone)
    except OSError:            # the cache cannot be written (disk full, ...): do without
        ix = _Index(None, key)
        written = _update(ix, paths, station, time_zone)
    return _select(ix, written, paths, days, end_date, station, retags)


def _select(ix: _Index, written: dict[int, pd.DataFrame], paths: list[Path], days: int, end_date,
            station: str, retags: Retags | None = None) -> tuple[pd.DataFrame, Overview]:
    f, p = ix.files, ix.pigs
    if retags:      # the tags of one pig count as one
        group = retags.groups()
        p = p.assign(responder=p["responder"].map(lambda t: group.get(t, t)))
    timed = f[f["last"] != NO_TIME]
    last = int(timed["last"].max()) // DAY if len(timed) else 0
    end = min(last, end_date.value // DAY) if end_date is not None else last
    today = pd.Timestamp.now().value // DAY
    # the monitor can end a day before the last one (that day is not over yet), or yesterday
    start = min(end, today) - 2 - days - ACTIVE_DAYS
    at = p.dropna().drop_duplicates(["responder", "location"])
    moved = set(at["responder"][at["responder"].duplicated()])
    if retags:
        moved |= set(group)
    old = set(f.loc[p.loc[p["responder"].isin(moved), "file"].unique(), "chunk"])
    parts = []
    for c, name in ix.chunks.items():
        if c >= start or c in old:
            d = written[c] if c in written else _unpack(_load(ix.folder / name))
            keep = d["entry_time"].to_numpy("datetime64[ns]").astype(np.int64) >= start * DAY
            if moved and c in old:
                keep |= d["responder"].isin(moved).to_numpy()
            parts.append(d[keep & d["entry_time"].notna().to_numpy()])
    # the files' own order, which decides between visits at the same second
    names = {str(q.absolute()): (i, q.name) for i, q in enumerate(paths)}
    order = f["path"].map(lambda q: names[q][0])
    d = pd.concat(parts, ignore_index=True) if parts else _unpack(_pack(pd.DataFrame(
        {c: pd.Series(dtype=object if c in TEXT else "datetime64[ns]" if c in TIMES else float) for c in STD_COLS}
        | {"file": pd.Series(dtype=np.int64)})))
    d = d.iloc[np.argsort(d["file"].map(order).to_numpy(), kind="stable")].reset_index(drop=True)
    d["source_file"] = d.pop("file").map(f["path"].map(lambda q: names[q][1]))
    d.attrs.update(station=station, ppt_standard=True)
    for note in sorted({n for x in f["notes"].unique() for n in x.split("\n") if n}):
        msg(note, "info")
    if f["no_time"].sum():
        msg(f"{int(f['no_time'].sum()):,} rows without entry time dropped", "warning")
    return d, Overview(pigs=p["responder"].nunique(), stations=p["location"].nunique(),
                       days=last - int(timed["first"].min()) // DAY + 1 if len(timed) else 0,
                       rows=int(f["rows"].sum()), unidentified=int(f["unidentified"].sum()))
