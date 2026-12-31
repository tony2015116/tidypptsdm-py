"""Alerts of the desktop app (exe) and of its daily task.

The functions of the package (and the R package) keep their alerts. The
desktop app is read every morning by the people in the barn, so it adds:

* an incomplete last day (data exported during the day) is not monitored:
  the day before is;
* a station that stopped recording during the day is one alert, not one
  alert per pig, and stations that stopped together are one row (``listed()``);
* a station whose scale is off is an alert (see ``_device`` for both);
* each alert says whether it is new or since how many days it lasts; pigs
  that have not come for more than ``gone_days`` days are listed apart
  ("long absent": dead, culled or moved?), and pigs on the list of removed
  pigs are left out, until the tag is seen again after the day of removal: then a new pig has it;
* a station without visits whose export of that day could not be downloaded (tidyppt-station
  knows) is not called a stopped station: nobody knows whether it recorded. When that is so
  for all stations, the last day that has data is shown, and an alert says so;
* a pig that eats much less than on its own earlier days is an alert
  (``pig_drop_pct``), and the feed drop of a station compares the feed per
  pig, so that fewer pigs do not look like a drop;
* a pig that changed stations is said to have, a station whose pigs all left is not
  an alarm, and a pig that is missing while its station records more visits without a
  tag has probably lost its tag (``换耳标.txt`` keeps the new tags, see ``_retag``).
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ._device import SCALE_PCT, STOP_HOURS, no_record, scale_off
from ._monitor import Monitor, natural_order
from ._retag import RETAG_FILE, Retags

REMOVED_FILE = "离场猪.txt"
LAST_DAY_UNTIL = 22        # hour: a last day whose data end earlier is incomplete
TOGETHER = pd.Timedelta(hours=1)   # stations that stop and go on within this time stopped together
TOGETHER_MIN = 3                   # so many of them: one row, probably the power or the network
GONE_DAYS = 3              # pigs absent longer than this are listed apart
PIG_DROP_PCT = 50.0
PIG_DROP_MIN_KG = 1.0      # pigs that ate less than this before are not checked for a drop
PIG_DROP_DAYS = 5          # earlier days that make a pig's usual feed intake
LOST_TAG_SHARE = 0.5       # extra visits without a tag, as a share of the missing pig's usual visits
LOST_TAG_MIN = 3           # and at least so many a day
NOT_SEEN_YET = 0.25        # pigs of an emptied station not yet seen elsewhere, per pig that was
GROWTH_KG = 0.9            # weight gain per day between an old tag and its new one
SAME_PIG_KG = 3.0          # largest difference of the weights, plus half a kg per day between

LEVELS = ("danger", "warning", "absent")
TYPES = ("station_down", "station_not_downloaded", "station_stopped", "station_gap", "station_empty", "unidentified", "scale_off", "feed_drop",
         "pig_tag_lost", "pig_no_visit", "pig_maybe_moved", "pig_low_feed", "pig_feed_drop", "pig_absent")
COLS = ["level", "type", "location", "responder", "value", "days", "message", "group", "group_message"]
TYPE_ZH = {"station_down": "全天没有访问", "station_not_downloaded": "数据没下载到", "station_stopped": "中途停止记录", "station_gap": "长时间没有记录",
           "station_empty": "已空栏", "pig_tag_lost": "可能掉耳标", "pig_maybe_moved": "可能刚换站",
           "unidentified": "未识别过多", "scale_off": "体重秤异常", "feed_drop": "头均采食下降", "pig_no_visit": "没有访问",
           "pig_low_feed": "低采食", "pig_feed_drop": "采食骤降", "pig_absent": "长期未访问"}
LEVEL_ZH = {"danger": "严重", "warning": "警告", "absent": "待确认"}

TEMPLATE = """# 离场猪名单：已经死亡、淘汰或转出测定栏的猪
# 每行一个耳标号，后面写离场日期和原因，例如：
# 414707  2025-11-20 淘汰
# 名单上的猪不再报警。请写上日期：耳标以后给新猪用时，新猪照常报警。以 # 开头的行不读取。
"""


BACK_DAYS = 2              # days with visits after the day of removal: the tag is on another pig

NEW_TAG_COLS = ["new", "location", "first", "old", "old_location", "last", "weight_old", "weight_new", "days"]


@dataclass
class Watch:
    """The alerts of the app and what the run noticed."""
    alerts: pd.DataFrame
    end_note: str = ""                    # incomplete last day: why the day before is shown
    behind_days: int = 0                  # days between the last data and today
    removed: set[str] = field(default_factory=set)
    removed_found: int = 0                # removed pigs that are in the data of the window
    tags_again: dict = field(default_factory=dict)  # tag -> day of removal: it is on another pig now
    undated: list = field(default_factory=list)     # removed without a day, but it came on the last day
    affected: dict = field(default_factory=dict)   # stopped/down station -> pigs on it
    not_downloaded: set[str] = field(default_factory=set)   # of these, the stations without the day's export
    pig_drop_pct: float = PIG_DROP_PCT
    stop_hours: float = STOP_HOURS
    scale_pct: float = SCALE_PCT
    retags: Retags = field(default_factory=Retags)
    retag_problems: list = field(default_factory=list)
    new_tags: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=NEW_TAG_COLS))
    came_from: dict = field(default_factory=dict)  # pig -> "2 天前从 101 调来"

    def pig_status(self, mon: Monitor) -> dict:
        """Status of each pig for the pig tables of the report."""
        st = {r: s for r, s in zip(mon.pig_summary["responder"], mon.pig_summary["status"])}
        for _, a in self.alerts[self.alerts["responder"].notna()].iterrows():
            st[a["responder"]] = {"pig_no_visit": "no_visit", "pig_low_feed": "low_feed",
                                  "pig_feed_drop": "feed_drop", "pig_absent": "absent",
                                  "pig_tag_lost": "tag_lost", "pig_maybe_moved": "maybe_moved"}[a["type"]]
        silent = set(self.affected)
        for r, loc in zip(mon.pig_summary["responder"], mon.pig_summary["location"]):
            if loc in silent and r in st and st[r] != "ok":
                st[r] = "not_downloaded" if loc in self.not_downloaded else "station_off"
        for r in self.removed:
            if r in st:
                st[r] = "removed"
        return st


# ---- removed pigs -------------------------------------------------------------------------------

def removed_file(out_dir) -> Path:
    return Path(out_dir) / REMOVED_FILE


def read_removed(out_dir) -> set[str]:
    """Ear tags in ``<out_dir>/离场猪.txt`` (first word of each line; ``#`` starts a comment)."""
    return set(read_removed_days(out_dir))


def _day_in(text: str) -> pd.Timestamp | None:
    """The first date in ``text``: 2025-11-20, 2025/11/20, 2025年11月20日 or 20251120."""
    m = re.search(r"(?<!\d)(20\d\d)(?:[-/.年](\d{1,2})[-/.月](\d{1,2})|(\d\d)(\d\d))(?!\d)", text)
    try:
        return pd.Timestamp(int(m[1]), int(m[2] or m[4]), int(m[3] or m[5])) if m else None
    except ValueError:
        return None


def read_removed_days(out_dir) -> dict[str, pd.Timestamp | None]:
    """The ear tags of the list and the day of removal, the latest one when a tag is there twice."""
    f = removed_file(out_dir)
    if not f.exists():
        return {}
    try:
        text = f.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = f.read_text(encoding="gb18030")
    out: dict[str, pd.Timestamp | None] = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            tag, *rest = re.split(r"[\s,，;；\t]+", line, maxsplit=1)
            days = [d for d in (out.get(tag), _day_in(rest[0]) if rest else None) if d is not None]
            out[tag] = max(days, default=None)
    return out


def ensure_removed_file(out_dir) -> Path:
    f = removed_file(out_dir)
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(TEMPLATE, encoding="utf-8-sig")
    return f


# ---- the day to monitor -----------------------------------------------------------------------

def choose_end_date(v: pd.DataFrame, end_date=None) -> tuple[pd.Timestamp | None, str]:
    """The last day to monitor and, when it is not the last day of the data,
    why. A given ``end_date`` is kept (looking back)."""
    if end_date is not None or len(v) == 0:
        return end_date, ""
    last = v["date"].max()
    today = pd.Timestamp(_dt.date.today())
    if last >= today:
        return None, ""            # the package takes yesterday
    t = v.loc[v["date"] == last, "entry_time"].max()
    if pd.notna(t) and t.hour < LAST_DAY_UNTIL and last - pd.Timedelta(days=1) >= v["date"].min():
        end = last - pd.Timedelta(days=1)
        return end, (f"数据的最后一天 {last:%Y-%m-%d} 只到 {t:%H:%M}（导出时这一天还没结束），"
                     f"所以监控到前一天 {end:%Y-%m-%d}")
    return None, ""


# ---- helpers ----------------------------------------------------------------------------------

def _run_length(flags: pd.Series) -> int:
    """Days in a row at the end of ``flags`` (sorted by date) that are True."""
    n = 0
    for f in reversed(flags.tolist()):
        if not f:
            break
        n += 1
    return n


def _numbers(locations) -> str:
    """301、302、303、310 -> 301–303、310"""
    runs: list[list[str]] = []
    for x in natural_order(locations):
        if runs and x.isdigit() and runs[-1][-1].isdigit() and int(x) == int(runs[-1][-1]) + 1:
            runs[-1].append(x)
        else:
            runs.append([x])
    return "、".join(f"{r[0]}–{r[-1]}" if len(r) > 2 else "、".join(r) for r in runs)


def _clock(t: pd.Timestamp, end: pd.Timestamp, minutes: int = 0) -> str:
    """The time, with 前一天 before the last day."""
    if minutes:
        t = t.round(f"{minutes}min")
    return ("前一天 " if t < end else "") + f"{t:%H:%M}"


def _together(gaps: list[dict]) -> list[list[dict]]:
    """Silences of several stations that began and ended at about the same time."""
    groups: list[list[dict]] = []
    for g in sorted(gaps, key=lambda g: g["start"]):
        for x in groups:
            if x[0]["to_end"] == g["to_end"] and abs(x[0]["start"] - g["start"]) <= TOGETHER \
                    and abs(x[0]["stop"] - g["stop"]) <= TOGETHER:
                x.append(g)
                break
        else:
            groups.append([g])
    return [x for x in groups if len(x) >= TOGETHER_MIN]


def listed(alerts: pd.DataFrame) -> pd.DataFrame:
    """The alerts as they are shown in a list: stations that stopped together are one row."""
    a = alerts
    if not len(a) or a["group"].isna().all():
        return a
    first = a["group"].isna() | ~a.duplicated(["type", "group"])
    a = a[first].copy()
    one = a["group"].notna()
    a.loc[one, "location"], a.loc[one, "message"] = a.loc[one, "group"], a.loc[one, "group_message"]
    return a.reset_index(drop=True)


def _unread(mon: Monitor) -> pd.DataFrame:
    """Visits without a tag per station and day: ``n`` and ``feed`` (kg). Misreads have a tag."""
    v = mon.visits[~mon.visits["identified"]]
    if "responder_raw" in v.columns:
        raw = v["responder_raw"].str.strip()
        v = v[raw.isna() | (raw == "") | (pd.to_numeric(raw, errors="coerce") == 0)]
    g = v.groupby(["location", "date"])["feed_intake"]
    days = pd.MultiIndex.from_frame(mon.stations[["location", "date"]])
    return pd.DataFrame({"n": g.size(), "feed": g.sum() / 1000}).reindex(days).fillna(0.0)


def _lost_tags(mon: Monitor, missing: dict) -> dict:
    """Of the ``missing`` pigs {pig: (station, days)}, those whose visits seem to go on without a
    tag: {pig: (extra visits a day, feed a day or None)}. The station has more visits without a
    tag than on its best day, from the first day without the pig until now, and no more pigs are
    taken than these visits can come from: first those with the clearest rise."""
    end = mon.settings["end_date"]
    unread = _unread(mon)
    cand: dict = {}
    for pig, (loc, d) in missing.items():
        u = unread.loc[loc]
        last = end - pd.Timedelta(days=d)
        since, before = u[u.index > last], u[u.index <= last]
        if not len(since) or not len(before):
            continue
        came = mon.visits[mon.visits["responder"] == pig].groupby("date").size()
        usual = (came[came.index < last] if (came.index < last).any() else came).mean()
        need = max(LOST_TAG_MIN, LOST_TAG_SHARE * usual)
        least = u.loc[before["n"].idxmin()]
        if min(since["n"].iloc[0], since["n"].iloc[-1]) - least["n"] >= need:
            around = before["n"].iloc[-2] if len(before) > 1 else before["n"].iloc[-1]    # the day before its last
            cand.setdefault(loc, []).append((since["n"].iloc[0] - around, pig, usual, need, least, since))
    out = {}
    for loc, pigs in cand.items():
        n_end = unread.loc[loc]["n"].iloc[-1]
        room = max(n_end - least["n"] for *_, least, _ in pigs)
        taken = []
        for _, pig, usual, need, least, since in sorted(pigs, key=lambda c: -c[0]):
            if room >= need:
                room -= usual
                taken.append((pig, least, since))
        for pig, least, since in taken:
            feed = since["feed"].mean() - least["feed"] if len(taken) == 1 else None
            out[pig] = (n_end - least["n"], feed)
    return out


def _new_tags(mon: Monitor, known: set[str]) -> pd.DataFrame:
    """Tags first seen in the window that may be the new tag of a pig that is missing: it came
    no later, and the weights fit. ``known``: tags that are explained already."""
    s, d = mon.settings, mon.seen
    rows = []
    if d is not None and len(d):
        d = d[~d["responder"].isin(known)]
        gone = d[d["last"].dt.normalize() < s["end_date"]]
        for _, n in d[d["came_later"] & (d["first"] >= s["start_date"])].iterrows():
            for _, o in gone[(gone["last"] <= n["first"]) & (gone["responder"] != n["responder"])].iterrows():
                days = (n["first"].normalize() - o["last"].normalize()).days
                off = abs(n["weight_first"] - o["weight_last"] - GROWTH_KG * days)
                if off <= SAME_PIG_KG + 0.5 * days:      # False without weights
                    rows.append(dict(new=n["responder"], location=n["location_first"], first=n["first"].normalize(),
                                     old=o["responder"], old_location=o["location_last"], last=o["last"].normalize(),
                                     weight_old=o["weight_last"], weight_new=n["weight_first"], days=days,
                                     _far=o["location_last"] != n["location_first"], _off=off))
    if not rows:
        return pd.DataFrame(columns=NEW_TAG_COLS)
    out = pd.DataFrame(rows).sort_values(["new", "_far", "_off"], kind="stable")
    return out.groupby("new", sort=False).head(3)[NEW_TAG_COLS].reset_index(drop=True)


def _came_from(mon: Monitor) -> dict[str, str]:
    end = mon.settings["end_date"]
    out = {}
    for _, m in mon.moves.iterrows():
        if m["kind"] == "moved":
            d = (end - m["date"]).days
            out[m["responder"]] = f"{f'{d} 天前' if d else '当天'}从 {m['location_from']} 调来"
        else:
            out[m["responder"]] = "这几天去过 " + "、".join(natural_order(re.split("[>+]", m["path"])))
    return out


# ---- the alerts ------------------------------------------------------------------------------

def _back_again(removed: dict, visits: pd.DataFrame) -> dict:
    """Of the removed tags, those that came on BACK_DAYS days or more after the day of removal."""
    dated = {tag: day for tag, day in removed.items() if day is not None}
    v = visits.loc[visits["responder"].isin(dated), ["responder", "date"]].drop_duplicates()
    n = v[v["date"] > v["responder"].map(dated).astype("datetime64[ns]")].groupby("responder").size()
    return {tag: dated[tag] for tag in n.index[n >= BACK_DAYS]}


def watch(mon: Monitor, removed: set[str] | dict | None = None, pig_drop_pct: float = PIG_DROP_PCT,
          gone_days: int = GONE_DAYS, end_note: str = "",
          retags: Retags | None = None, not_downloaded=None, stop_hours: float = STOP_HOURS,
          scale_pct: float = SCALE_PCT, history: pd.DataFrame | None = None,
          expected: pd.Timestamp | None = None) -> Watch:
    """``removed``: tags, or {tag: day of removal or None}.
    ``not_downloaded(station, day)``: True when the export of that day is known to be missing,
    False when it is known to be there, None when nobody knows.
    ``expected``: the day that should be in the data (yesterday), when that is to be checked.
    ``stop_hours``, ``scale_pct``: see ``_device``; 0 = not checked. ``history``: the visits with
    the weeks before the window, which the scale needs; without it those of the window."""
    s = mon.settings
    end = s["end_date"]
    retags = retags or Retags()
    listed_days = removed if isinstance(removed, dict) else dict.fromkeys(removed or ())
    listed_days = {retags.now(r): day for r, day in listed_days.items()}
    rows: list[dict] = []
    st = mon.stations.sort_values(["location", "date"])
    pig_sum = mon.pig_summary
    vis = mon.visits[mon.visits["identified"]]
    today = vis[vis["date"] == end]
    seen = vis if history is None else history[history["identified"] & (history["date"] <= end)]
    again = _back_again(listed_days, seen)
    removed = set(listed_days) - set(again)
    came = set(today["responder"])
    undated = natural_order(r for r in removed if listed_days[r] is None and r in came)
    pigs_at = pig_sum[~pig_sum["responder"].isin(removed)].groupby("location").size()
    affected: dict = {}
    now = dict(zip(pig_sum["responder"], pig_sum["location"])) | dict(zip(mon.moves["responder"], mon.moves["location"]))
    last_day = vis.groupby("responder")["date"].max()
    came_from = _came_from(mon)

    def add(level, typ, loc, msg, value=np.nan, days=1, pig=None, group=(None, None)):
        rows.append(dict(level=level, type=typ, location=loc, responder=pig, value=float(value),
                         days=int(days), message=msg, group=group[0], group_message=group[1]))

    starts = s.get("start_dates") or {}
    past = mon.visits if history is None else history
    past = past[past["date"] <= end]
    past = {loc: g[g["date"] >= starts[loc]] if loc in starts else g for loc, g in past.groupby("location", sort=False)}

    emptied = set()

    def empty(loc, left, since) -> None:
        emptied.add(loc)
        to = "、".join(natural_order(now[p] for p in left if now[p] != loc))
        add("absent", "station_empty", loc, f"{since}，站上的猪已调走（{len(left)} 头" + (f"，现在在 {to}" if to else "") + "）")

    # stations -------------------------------------------------------------------------------
    silent, no_file = set(), set()
    for loc, g in st.groupby("location", sort=False):
        last = g[g["date"] == end]
        if len(last) and last["n_visits"].iloc[0] == 0:
            d = _run_length(g["n_visits"] == 0)
            n = int(pigs_at.get(loc, 0))
            at = vis[(vis["location"] == loc) & ~vis["responder"].isin(removed)]
            left = {p for p in at["responder"] if now.get(p, loc) != loc}
            # the pigs that were there until the station fell silent
            until = set(at.loc[at["date"] >= end - pd.Timedelta(days=d), "responder"])
            if left and len(until - left) <= NOT_SEEN_YET * len(until & left):
                empty(loc, left, f"已 {d} 天没有访问" if d > 1 else "当天没有访问")
                continue
            silent.add(loc)
            affected[loc] = n
            if not_downloaded and not_downloaded(loc, end):
                no_file.add(loc)
                d = _run_length(pd.Series([v == 0 and not_downloaded(loc, x) for v, x in zip(g["n_visits"], g["date"])]))
                add("warning", "station_not_downloaded", loc, "这一天的数据没有下载到，不知道测定站是否正常"
                    + (f"（站上 {n} 头猪）" if n else "") + (f"，已连续 {d} 天" if d > 1 else "") + "：补下后重新监控", 0, d)
                continue
            add("danger", "station_down", loc, "全天没有访问" + (f"（站上 {n} 头猪）" if n else "")
                + (f"，已连续 {d} 天" if d > 1 else ""), 0, d)
    # nothing at all of the day that is expected: the last day with data is shown instead
    if expected is not None and not_downloaded and s["data_last_date"] < expected:
        ends = s.get("end_dates") or {}
        here = [l for l in st.loc[st["date"] == end, "location"].unique()
                if l not in silent and l not in emptied and ends.get(l, expected) >= expected]
        state = {l: not_downloaded(l, expected) for l in here}
        d = (expected - s["data_last_date"]).days
        for level, typ, what, text in (
                ("warning", "station_not_downloaded", True, "的数据没有下载到，不知道测定站是否正常。这里仍是 {} 的结果，补下后重新监控"),
                ("danger", "station_down", False, "全天没有访问，这里仍是 {} 的结果：检查电源、网络和设备")):
            locs = [l for l in here if state[l] is what]
            text = f"{expected:%Y-%m-%d} " + text.format(f"{end:%Y-%m-%d}") + (f"（已连续 {d} 天）" if d > 1 else "")
            group = (f"{natural_order(locs)[0]} 等 {len(locs)} 台", f"{_numbers(locs)} 共 {len(locs)} 台：{text}") \
                if len(locs) > 1 else (None, None)
            for l in locs:
                add(level, typ, l, text, 0, d, group=group)
    # the last day of an export made that day ends with the last visit of all stations, not at midnight
    last = mon.visits.loc[mon.visits["date"] == end, "entry_time"].max() if s["data_last_date"] == end else pd.NaT
    until = last if pd.notna(last) and last.hour < LAST_DAY_UNTIL else None
    gaps = []
    for loc in st["location"].unique() if stop_hours > 0 else ():
        gp = no_record(past[loc]["entry_time"], end, stop_hours, until) if loc in past else None
        if gp is None:
            continue
        if gp["to_end"]:
            here = set(today.loc[today["location"] == loc, "responder"]) - removed
            later = today[(today["entry_time"] > gp["start"]) & (today["location"] != loc)]
            left = here & set(later["responder"])
            if left and len(here - left) <= NOT_SEEN_YET * len(left):
                for p in left:
                    now[p] = later.loc[later["responder"] == p, "location"].iloc[-1]
                empty(loc, left, f"从 {gp['start']:%H:%M} 起没有记录")
                continue
        gaps.append(gp | {"location": loc})
    group_of = {}
    for x in _together(gaps):
        a, b = (pd.Series([g[k] for g in x]).median() for k in ("start", "stop"))
        time = f"从约 {_clock(a, end, 10)} 起" if x[0]["to_end"] else f"约 {_clock(a, end, 10)} 到 {_clock(b, end, 10)} "
        locs = [g["location"] for g in x]
        text = (f"{_numbers(locs)} 共 {len(x)} 台同时停，{time}没有记录（约 {(b - a) / pd.Timedelta(hours=1):.1f} 小时）：多半是停电或断网"
                + ("；这些站当天的数据不完整，不逐头报警" if x[0]["to_end"] else ""))
        group_of |= dict.fromkeys(locs, (f"{natural_order(locs)[0]} 等 {len(x)} 台", text))
    for gp in gaps:
        loc = gp["location"]
        usual = f"{gp['hours']:.1f} 小时，平时这段时间约有 {gp['visits']:.0f} 次访问"
        group = group_of.get(loc, (None, None))
        if gp["to_end"]:
            n = int(pigs_at.get(loc, 0))
            silent.add(loc)
            affected[loc] = n
            add("danger", "station_stopped", loc, f"从 {_clock(gp['start'], end)} 起没有记录（{usual}）；"
                f"站上 {n} 头猪当天的数据不完整，不逐头报警", gp["hours"], gp["days"], group=group)
        else:
            add("warning", "station_gap", loc, f"{_clock(gp['start'], end)} 到 {_clock(gp['stop'], end)} 没有记录（{usual}）"
                "：检查电源、网络和设备", gp["hours"], gp["days"], group=group)

    # pigs that did not come: moved just now, lost the tag, or really missing
    missing = {r["responder"]: (r["location"], int(r["days_since_visit"])) for _, r in pig_sum.iterrows()
               if r["status"] == "no_visit" and r["responder"] not in removed and r["location"] not in silent}
    maybe = {}
    if "responder_raw" in mon.visits.columns:
        x = mon.visits[(mon.visits["date"] == end) & ~mon.visits["identified"]]
        for pig, g in x.groupby(x["responder_raw"].str.strip()):
            if pig in missing and (g["location"] != missing[pig][0]).all():
                maybe[pig] = (g["location"].iloc[-1], len(g))
    new_tags = _new_tags(mon, {t for t in retags.tags if retags.now(t) != t} | removed)
    # a registered tag is not new, but the pig can lose that one as well
    new_tags = new_tags[~new_tags["new"].isin(retags.tags)].reset_index(drop=True)
    # nor are the pigs that come after the test, or that left with it
    finished = s.get("finished") or {}
    new_tags = new_tags[~(new_tags["location"].isin(finished) | new_tags["old_location"].isin(finished))].reset_index(drop=True)
    by_old = new_tags.groupby("old")["new"].agg(lambda t: "、".join(t)).to_dict()
    lost = _lost_tags(mon, {p: m for p, m in missing.items() if p not in maybe and p not in by_old})

    # on a day that pigs change stations they eat a part of the day's feed at each
    n_at = today.groupby("responder")["location"].nunique()
    between = set(n_at.index[n_at > 1])

    for loc, g in st.groupby("location", sort=False):
        if loc in silent or loc in emptied:
            continue
        last = g[g["date"] == end]
        if not len(last) or last["n_visits"].iloc[0] == 0:
            continue
        r = last.iloc[0]
        extra = max((n for p, (n, _) in lost.items() if missing[p][0] == loc), default=0)
        if r["pct_unidentified"] > s["max_unidentified_pct"] \
                and 100 * (r["n_unidentified"] - extra) / r["n_visits"] > s["max_unidentified_pct"]:
            d = _run_length((g["n_visits"] > 0) & (g["pct_unidentified"] > s["max_unidentified_pct"]))
            add("warning", "unidentified", loc,
                f"{r['pct_unidentified']:.1f}% 的访问没读到耳标（{int(r['n_unidentified'])}/{int(r['n_visits'])}）"
                + (f"，已连续 {d} 天" if d > 1 else "") + "：检查耳标和天线", r["pct_unidentified"], d)
        prev = g[(g["date"] < end) & (g["n_visits"] > 0)]["feed_per_pig_kg"].mean()
        x = r["feed_per_pig_kg"]
        here = today[today["location"] == loc]
        if between & set(here["responder"]):
            x = (here[~here["responder"].isin(between)].groupby("responder")["feed_intake"].sum() / 1000).mean()
        less = pd.notna(prev) and prev > 0 and pd.notna(x) and x < (1 - s["max_feed_drop_pct"] / 100) * prev
        h = past.get(loc)
        off = scale_off(h[h["identified"]], end, scale_pct) if h is not None else None
        if off:
            add("warning", "scale_off", loc, f"体重整体偏{'高' if off['side'] > 0 else '低'}约 {off['pct']:.0f}%"
                f"（{off['pigs']} 头里有 {off['same']} 头）"
                + (f"，已连续 {off['days']} 天" + ("以上" if off["longer"] else "") if off["days"] > 1 else "")
                + ("：看秤台上有没有积料或粪，再校秤" if off["side"] > 0 else "：清理秤台，再校秤")
                + ("；当天采食也下降，先检查下料" if less and off["side"] < 0 else ""), off["pct"], off["days"])
        if less:
            add("warning", "feed_drop", loc,
                f"头均采食 {x:.2f} kg，比前几天平均（{prev:.2f} kg）低 {100 * (1 - x / prev):.0f}%：检查下料和料槽",
                x)

    # pigs -----------------------------------------------------------------------------------
    pigs = mon.pigs.sort_values(["responder", "date"])
    by_pig = {r: g for r, g in pigs.groupby("responder", sort=False)}
    for _, r in pig_sum.iterrows():
        pig, loc = r["responder"], r["location"]
        if pig in removed or loc in silent:
            continue
        g = by_pig.get(pig)
        note = f"；{came_from[pig]}" if pig in came_from else ""
        if r["status"] == "no_visit":
            d = int(r["days_since_visit"])
            if pig in by_old:
                note += f"；可能已补打新耳标 {by_old[pig]}，确认后写进{RETAG_FILE}"
            wt = "" if pd.isna(r["last_weight_kg"]) else f"（最后体重 {r['last_weight_kg']:.1f} kg）"
            if pig in maybe:
                to, n = maybe[pig]
                add("warning", "pig_maybe_moved", loc, f"当天没来这台站，只在 {to} 出现 {n} 次：可能刚调到 {to}，也可能是误读，明天再看",
                    d, d, pig)
            elif pig in lost:
                n, feed = lost[pig]
                add("danger", "pig_tag_lost", loc,
                    f"{f'已 {d} 天' if d > 1 else '当天'}没有访问，同时这台站每天多出约 {n:.0f} 次没读到耳标的访问"
                    + (f"（采食约 {feed:.1f} kg/天，估计值）" if feed is not None and feed > 0 else "")
                    + f"：检查耳标，补打后写进{RETAG_FILE}{wt}{note}", d, d, pig)
            elif d > gone_days:
                add("absent", "pig_absent", loc, f"已 {d} 天没有访问{wt}" + ("" if pig in by_old else "：如果已离场，请加入离场名单") + note,
                    d, d, pig)
            else:
                add("danger", "pig_no_visit", loc, f"已 {d} 天没有访问{wt}{note}" if d > 1 else f"当天没有访问{wt}{note}",
                    d, d, pig)
        elif r["status"] == "low_feed":
            d = _run_length(g["status"] == "low_feed") if g is not None else 1
            add("warning", "pig_low_feed", loc,
                f"采食 {r['last_feed_kg']:.2f} kg（低于 {s['low_feed_kg']:g} kg）"
                + (f"，已连续 {d} 天" if d > 1 else "") + note, r["last_feed_kg"], d, pig)
        elif g is not None and pig_drop_pct > 0:
            before = g[(g["date"] < end) & (g["n_visits"] > 0)].tail(PIG_DROP_DAYS)["feed_kg"]
            x = r["last_feed_kg"]
            if len(before) >= 2 and before.mean() >= PIG_DROP_MIN_KG and pd.notna(x) \
                    and x < (1 - pig_drop_pct / 100) * before.mean():
                b = before.mean()
                add("warning", "pig_feed_drop", loc,
                    f"采食 {x:.2f} kg，比前 {len(before)} 天平均（{b:.2f} kg）低 {100 * (1 - x / b):.0f}%{note}",
                    x, 1, pig)

    out = pd.DataFrame(rows, columns=COLS)
    if len(out):
        loc_lv = {v: i for i, v in enumerate(natural_order(out["location"]))}
        resp_lv = {v: i for i, v in enumerate(natural_order(out["responder"]))}
        out = out.assign(
            _l=out["level"].map({v: i for i, v in enumerate(LEVELS)}),
            _p=out["responder"].notna().astype(int),
            _s=out["location"].map(loc_lv),
            _t=out["type"].map({v: i for i, v in enumerate(TYPES)}),
            _r=out["responder"].map(resp_lv).fillna(1e9),
        ).sort_values(["_l", "_p", "_s", "_t", "_r"], kind="stable")[COLS].reset_index(drop=True)
    behind = (pd.Timestamp(_dt.date.today()) - s["data_last_date"]).days if pd.notna(s["data_last_date"]) else 0
    found = int(pig_sum["responder"].isin(removed).sum())
    return Watch(alerts=out, end_note=end_note, behind_days=int(behind), removed=removed,
                 removed_found=found, tags_again=again, undated=undated, affected=affected, not_downloaded=no_file, pig_drop_pct=pig_drop_pct,
                 stop_hours=stop_hours, scale_pct=scale_pct,
                 retags=retags, retag_problems=list(retags.problems), new_tags=new_tags, came_from=came_from)


def alerts_table(w: Watch) -> pd.DataFrame:
    """The alerts with Chinese column names (sheet 警报 of the workbook)."""
    a = listed(w.alerts)
    return pd.DataFrame({
        "级别": a["level"].map(LEVEL_ZH),
        "新/持续": [("新" if is_new(r) else f"持续 {int(r['days'])} 天") if r["level"] != "absent" else ""
                  for _, r in a.iterrows()],
        "测定站": a["location"], "猪": a["responder"], "情况": a["type"].map(TYPE_ZH), "说明": a["message"],
    })


def is_new(a: pd.Series) -> bool:
    return int(a["days"]) <= 1


def alert_text(a: pd.Series) -> str:
    """One line: who, what, new or since when."""
    who = (f"测定站 {a['location']}" if pd.isna(a["responder"])
           else f"猪 {a['responder']}（测定站 {a['location']}）")
    tag = "【新】" if is_new(a) and a["level"] != "absent" else ""
    return f"{tag}{who}：{a['message']}"
