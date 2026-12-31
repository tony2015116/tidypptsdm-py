"""The HTML report of the desktop app, in Chinese, with a to-do list first.

Same layout as the report of the package (one page per station, arrow keys,
pig search), but the pages, the charts and the alerts are in Chinese, and the
alerts are those of the app (see ``_watch``)."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

import numpy as np
import pandas as pd

from ._charts import chart_box, chart_script
from ._monitor import Monitor, _fmt_date, _pick_locations
from ._report import _esc, _link, _num, _table
from ._version import __version__
from ._retag import RETAG_FILE
from ._watch import LEVEL_ZH, REMOVED_FILE, TYPE_ZH, Watch, is_new, listed
from ._zh import _pigs_today, removed_notes

STATUS_ZH = {"ok": "正常", "low_feed": "低采食", "no_visit": "未访问", "feed_drop": "采食骤降",
             "absent": "长期未访问", "removed": "已离场", "station_off": "站停止记录", "not_downloaded": "数据没下载到", "danger": "严重", "warning": "警告",
             "absent_level": "待确认", "no_tag": "无耳标", "tag_lost": "可能掉耳标", "maybe_moved": "可能刚换站"}


def _tag(status: str, text: str | None = None) -> str:
    return f'<span class="tag s-{status}">{_esc(text or STATUS_ZH.get(status, status))}</span>'


def _since(a) -> str:
    if a["level"] == "absent":
        return ""
    if is_new(a):
        return '<span class="tag new">新</span>'
    return f'<span class="since">持续 {int(a["days"])} 天</span>'


def _level(a) -> str:
    return _tag(a["level"], LEVEL_ZH[a["level"]])


def _station_alerts(a: pd.DataFrame, page_of: dict, link: bool = True) -> str:
    rows = []
    for _, r in a.iterrows():
        # "301 等 5 台" (stations that stopped together) has no page of its own
        st = _link(r["location"], page_of) if link and r["location"] in page_of else _esc(r["location"])
        rows.append(f'<tr><td>{_level(r)}{_since(r)}</td><td class="id">{st}</td>'
                    f'<td>{_esc(TYPE_ZH[r["type"]])}</td><td class="note">{_esc(r["message"])}</td></tr>')
    return _table("<th>级别</th><th>测定站</th><th>情况</th><th>说明</th>", rows)


def _pig_alerts(a: pd.DataFrame, page_of: dict, link: bool = True) -> str:
    rows = []
    for _, r in a.iterrows():
        pig = r["responder"]
        st = _link(r["location"], page_of) if link else _esc(r["location"])
        pg = _link(r["location"], page_of, pig, pig) if link else _esc(pig)
        rows.append(f'<tr><td>{_level(r)}{_since(r)}</td><td class="id">{pg}</td><td class="id">{st}</td>'
                    f'<td>{_esc(TYPE_ZH[r["type"]])}</td><td class="note">{_esc(r["message"])}</td></tr>')
    return _table("<th>级别</th><th>猪</th><th>测定站</th><th>情况</th><th>说明</th>", rows)


def _todo(w: Watch, page_of: dict, out_hint: str) -> str:
    a = listed(w.alerts[w.alerts["location"].isin(page_of)])
    st = a[a["responder"].isna()]
    pig = a[a["responder"].notna() & (a["level"] != "absent")]
    gone = a[a["type"] == "pig_absent"]
    new = w.new_tags[w.new_tags["location"].isin(page_of)]
    if len(st) + len(pig) + len(gone) + len(new) == 0:
        return '<h2>今日待办</h2><p class="todo-ok">✓ 今天没有需要处理的事项</p>'
    html = ['<h2>今日待办</h2>']
    if len(st):
        html.append(f'<h2>需要检查的测定站 <span class="count">{len(st)}</span></h2>'
                    + _station_alerts(st, page_of))
    if len(pig):
        n_new = int(sum(is_new(r) for _, r in pig.iterrows()))
        html.append(f'<h2>需要看的猪 <span class="count">{len(pig)}</span>'
                    f'<small>其中 {n_new} 头是新出现的</small></h2>' + _pig_alerts(pig, page_of))
    if len(gone):
        html.append(f'<h2>长期未访问 <span class="count">{len(gone)}</span>'
                    f'<small>死亡、淘汰或转出？确认后把耳标号写进 {_esc(out_hint)}，就不再报警</small></h2>'
                    + _pig_alerts(gone, page_of))
    if len(new):
        html.append(f'<h2>可能补打了耳标 <span class="count">{new["new"].nunique()}</span>'
                    f'<small>旧耳标不来了，又出现体重接得上的新耳标。确认是同一头猪后，把最后一列写进 {RETAG_FILE}</small></h2>'
                    + _table('<th>新耳标</th><th>测定站</th><th>首次出现</th><th>可能是</th><th>原测定站</th>'
                             '<th>最后一次</th><th class="n">体重<br><small>旧 → 新，kg</small></th><th>登记</th>',
                             [f'<tr><td class="id">{_link(r["location"], page_of, r["new"], r["new"])}</td>'
                              f'<td class="id">{_link(r["location"], page_of)}</td><td>{_fmt_date(r["first"])}</td>'
                              f'<td class="id">{_esc(r["old"])}</td><td class="id">{_esc(r["old_location"])}</td>'
                              f'<td>{_fmt_date(r["last"])}</td>'
                              f'<td class="n">{_num(r["weight_old"], 1)} → {_num(r["weight_new"], 1)}</td>'
                              f'<td class="note">{_esc(r["old"])} {_esc(r["new"])} {_fmt_date(r["first"])}</td></tr>'
                              for _, r in new.iterrows()]))
    return "".join(html)


def _station_rows(last: pd.DataFrame, page_of: dict, n_alerts: dict) -> list[str]:
    rows = []
    for _, r in last.iterrows():
        na = n_alerts.get(r["location"], 0)
        down = ' class="s-down"' if r["n_visits"] == 0 else ""
        rows.append(
            f'<tr{down}><td class="id">{_link(r["location"], page_of)}</td>'
            f'<td class="n">{_num(r["n_pigs"])}</td><td class="n">{_num(r["n_visits"])}</td>'
            f'<td class="n">{_num(r["pct_unidentified"], 1)}</td><td class="n">{_num(r["occupation_h"], 1)}</td>'
            f'<td class="n">{_num(r["feed_kg"], 1)}</td><td class="n">{_num(r["feed_per_pig_kg"], 2)}</td>'
            f'<td class="n">{_num(r["weight_kg"], 1)}</td><td class="n">{_num(r["pct_weight_outlier"], 1)}</td>'
            f'<td class="n{" warn" if na > 0 else ""}">{na}</td></tr>')
    return rows


STATION_HEAD = (
    '<th>测定站</th><th class="n">猪数</th><th class="n">访问</th>'
    '<th class="n">未识别<br><small>%</small></th><th class="n">占用<br><small>小时</small></th>'
    '<th class="n">采食<br><small>kg</small></th><th class="n">头均采食<br><small>kg</small></th>'
    '<th class="n">体重<br><small>kg</small></th><th class="n">体重异常<br><small>%</small></th>'
    '<th class="n">警报</th>')


def _pig_table(d: pd.DataFrame, status: dict, notes: dict) -> str:
    if len(d) == 0:
        return '<p class="muted">窗口内没有识别到的猪。</p>'
    rows = []
    for _, r in d.iterrows():
        pid = _esc(r["responder"])
        stt = status.get(r["responder"], r["status"])
        rows.append(
            f'<tr id="pig-{pid}"><td class="id">{pid}</td><td>{_tag(stt)}</td>'
            f'<td class="n">{_num(r["last_visits"])}</td><td class="n">{_num(r["last_feed_kg"], 2)}</td>'
            f'<td class="n">{_num(r["mean_feed_kg"], 2)}</td>'
            f'<td class="n{" warn" if r["low_feed_days"] > 0 else ""}">{int(r["low_feed_days"])}</td>'
            f'<td class="n{" warn" if r["no_visit_days"] > 0 else ""}">{int(r["no_visit_days"])}</td>'
            f'<td class="n">{_num(r["days_since_visit"])}</td><td class="n">{_num(r["last_weight_kg"], 1)}</td>'
            f'<td class="note">{_esc(notes.get(r["responder"], ""))}</td></tr>')
    return _table(
        '<th>猪</th><th>状态</th><th class="n">访问</th><th class="n">采食<br><small>kg</small></th>'
        '<th class="n">平均采食<br><small>kg/天</small></th><th class="n">低采食<br><small>天</small></th>'
        '<th class="n">未访问<br><small>天</small></th><th class="n">距上次访问<br><small>天</small></th>'
        '<th class="n">体重<br><small>kg</small></th><th>说明</th>', rows)


def _moves(mon: Monitor, w: Watch, page_of: dict) -> str:
    m = mon.moves[~mon.moves["responder"].isin(w.removed)]
    if len(m) == 0:
        return ""
    monitored = set(mon.pig_summary["responder"])
    rows = []
    for _, r in m.iterrows():
        pig, loc, moved = r["responder"], r["location"], r["kind"] == "moved"
        note = "" if r["in_test"] else f"{loc} 已经结测，没有监控" if loc in (mon.settings.get("finished") or {}) \
            else f"{loc} 还没到始测日期，没有监控"
        rows.append(f'<tr><td class="id">{_link(loc, page_of, pig, pig) if pig in monitored and loc in page_of else _esc(pig)}</td>'
                    f'<td class="id">{_esc(r["path"].replace(">", " → ").replace("+", "、"))}</td>'
                    f'<td class="id">{_link(loc, page_of) if loc in page_of else _esc(loc)}</td>'
                    f'<td>{_fmt_date(r["date"]) if moved else "来回"}</td>'
                    f'<td class="n">{_num(r["feed_before_kg"], 2) if moved else ""}</td>'
                    f'<td class="n">{_num(r["feed_after_kg"], 2) if moved else ""}</td><td class="note">{_esc(note)}</td></tr>')
    return (f'<h2>换站的猪 <span class="count">{len(m)}</span><small>监控天数内去过几台测定站的猪，算在现在的测定站</small></h2>'
            + _table('<th>猪</th><th>去过的测定站</th><th>现在</th><th>换站日期</th>'
                     '<th class="n">换站前采食<br><small>kg/天</small></th><th class="n">换站后采食<br><small>kg/天</small></th>'
                     '<th>说明</th>', rows))


def _tag_history(mon: Monitor, w: Watch) -> dict[str, str]:
    """Pig -> its tags in the order of 换耳标.txt."""
    out = {}
    for pig in mon.pig_summary["responder"]:
        path, tag, seen = [pig], pig, set()
        while back := [(d or pd.Timestamp.min, i) for i, (_, n, d) in enumerate(w.retags.links)
                       if n == tag and i not in seen]:
            i = max(back)[1]
            seen.add(i)
            tag, _, d = w.retags.links[i]
            path.insert(0, tag + (f"（到 {_fmt_date(d)}）" if d is not None else ""))
        if len(path) > 1:
            out[pig] = " → ".join(path)
    return out


def _retagged(mon: Monitor, w: Watch, page_of: dict) -> str:
    tags = _tag_history(mon, w)
    if not tags:
        return ""
    bare = mon.pigs[mon.pigs["status"] == "no_tag"].groupby("responder").size()
    ps = mon.pig_summary.set_index("responder")
    rows = [f'<tr><td class="id">{_link(ps.at[p, "location"], page_of, p, p)}</td>'
            f'<td class="id">{_link(ps.at[p, "location"], page_of)}</td><td class="note">{_esc(t)}</td>'
            f'<td class="n">{int(bare.get(p, 0))}</td></tr>' for p, t in tags.items()]
    return (f'<h2>换耳标的猪 <span class="count">{len(tags)}</span><small>按 {RETAG_FILE} 合并，用现在的耳标号显示；'
            '无耳标的日子不计入平均采食</small></h2>'
            + _table('<th>现在的耳标</th><th>测定站</th><th>用过的耳标</th><th class="n">无耳标<br><small>天</small></th>', rows))


def _card(label: str, value, sub: str = "") -> str:
    return (f'<div class="card"><div class="label">{label}</div><div class="value">{value}</div>'
            f'<div class="sub">{sub}</div></div>')


def title_zh(mon: Monitor) -> str:
    s = mon.settings
    return f"{str(s['station']).upper()} 测定站监控：{_fmt_date(s['start_date'])} 至 {_fmt_date(s['end_date'])}"


def _html(mon: Monitor, w: Watch, locs: list[str], looked_back: bool) -> str:
    s = mon.settings
    end = s["end_date"]
    d_end = _fmt_date(end)
    page_of = {l: i + 1 for i, l in enumerate(locs)}
    last = mon.stations[(mon.stations["date"] == end) & mon.stations["location"].isin(locs)]
    last = last.set_index("location").loc[locs].reset_index()
    a = w.alerts[w.alerts["location"].isin(locs)]
    n_alerts = a[a["level"] != "absent"].groupby("location").size().to_dict()
    ps = mon.pig_summary[mon.pig_summary["location"].isin(locs)]
    status = w.pig_status(mon)
    notes = {r["responder"]: r["message"] for _, r in a[a["responder"].notna()].iterrows()}
    for r, tags in _tag_history(mon, w).items():
        notes[r] = "；".join(filter(None, [notes.get(r), f"换过耳标：{tags}"]))
    for r, text in w.came_from.items():
        if text not in notes.get(r, ""):
            notes[r] = "；".join(filter(None, [notes.get(r), text]))
    for r in w.removed:
        notes.setdefault(r, "在离场名单上，不报警")
    for r, stt in status.items():
        if stt == "station_off":
            notes.setdefault(r, "测定站当天没有完整记录，不单独报警")
        elif stt == "not_downloaded":
            notes.setdefault(r, "测定站当天的数据没有下载到，不单独报警")

    banners = []
    if w.end_note:
        banners.append(f'<p class="banner">{_esc(w.end_note)}</p>')
    if w.behind_days > 1 and not looked_back:
        banners.append(f'<p class="banner w">最新数据是 {w.behind_days} 天前（{_fmt_date(s["data_last_date"])}）的。'
                       "如果是每天的监控，请检查测定站的导出文件是否更新。</p>")
    if w.removed:
        banners.append(f'<p class="banner">离场名单上有 {len(w.removed)} 头猪，其中 {w.removed_found} 头在本次数据中，已不报警。</p>')
    banners += [f'<p class="banner">{_esc(text)}。</p>' for text in removed_notes(w)]

    vis = int(last["n_visits"].sum())
    unid = int(last["n_unidentified"].sum())
    np_total = _pigs_today(mon)
    per_pig = (float((last["feed_per_pig_kg"].fillna(0) * last["n_pigs"]).sum()) / np_total
               if np_total > 0 else np.nan)
    n_check = int(a.loc[a["responder"].isna() & (a["level"] != "absent"), "location"].nunique())
    shown = listed(a)["level"]        # as in the list above them
    danger, warning = int((shown == "danger").sum()), int((shown == "warning").sum())
    cards = ('<div class="cards">'
             + _card("测定站", len(locs), f'<span class="warn">{n_check} 台需要检查</span>' if n_check
                     else "都在正常记录")
             + _card("猪", len(ps), f"{np_total} 头当天来吃过料")
             + _card("访问", _num(vis), f"{_num(100 * unid / vis if vis else np.nan, 1)}% 没读到耳标")
             + _card("采食", f"{_num(float(last['feed_kg'].sum()), 1)} kg", f"头均 {_num(per_pig, 2)} kg")
             + _card("警报", danger + warning, f"严重 {danger} &middot; 警告 {warning}"
                     + (f" &middot; 待确认 {int((a['level'] == 'absent').sum())}" if (a["level"] == "absent").any() else ""))
             + "</div>")

    hw, sw = s["house_width"], s["station_width"]
    starts, ends = s.get("start_dates") or {}, s.get("end_dates") or {}
    by_day: dict = {}
    for l in locs:
        if l in starts or l in ends:
            a_day, b_day = (_fmt_date(d[l]) if l in d else "" for d in (starts, ends))
            by_day.setdefault((a_day, b_day), []).append(l)
    settings = {
        "监控窗口": f"{_fmt_date(s['start_date'])} 至 {d_end}（{s['days']} 天）",
        **({"测定日期": "；".join(f"{f'{a} 至 {b}' if a and b else f'{a} 起' if a else f'到 {b}'}：{'、'.join(ls)}"
                             for (a, b), ls in sorted(by_day.items())) + "。只监控这些日子的数据"} if by_day else {}),
        "低采食": f"一天少于 {s['low_feed_kg']:g} kg",
        "个体采食骤降": f"比这头猪前几天的平均低 {w.pig_drop_pct:g}% 以上" if w.pig_drop_pct > 0 else "不检查",
        "未识别访问": f"超过 {s['max_unidentified_pct']:g}% 报警",
        "测定站采食下降": f"头均采食比前几天平均低 {s['max_feed_drop_pct']:g}% 以上",
        "停机": f"连续 {w.stop_hours:g} 小时以上没有记录，而平时这段时间有 10 次以上访问" if w.stop_hours > 0 else "不检查",
        "体重秤异常": f"站上七成以上的猪一起偏高或偏低，中位数 {w.scale_pct:g}% 以上（连续两天时 {0.75 * w.scale_pct:g}%）" if w.scale_pct > 0 else "不检查",
        "体重异常值": f"Tukey 法，k = {s['iqr_k']:g}",
        "栋": f"测定站编号的前 {hw} 位" if hw else f"测定站编号去掉最后 {sw} 位（站号）",
        "换耳标登记": RETAG_FILE + "（结果文件夹里）",
        "离场名单": REMOVED_FILE + "（结果文件夹里）",
        "程序": f"tidypptsdm {__version__} 桌面程序",
    }
    settings_html = ('<dl class="settings">'
                     + "".join(f"<dt>{k}</dt><dd>{_esc(v)}</dd>" for k, v in settings.items()) + "</dl>")
    hl = mon.houses[mon.houses["date"] == end]
    house_html = _table(
        '<th>栋</th><th class="n">测定站</th><th class="n">猪数</th><th class="n">访问</th>'
        '<th class="n">采食<br><small>kg</small></th><th class="n">头均采食<br><small>kg</small></th>'
        '<th class="n">体重<br><small>kg</small></th>',
        [f'<tr><td class="id">{_esc(r["house"])}</td><td class="n">{r["n_stations"]}</td>'
         f'<td class="n">{r["n_pigs"]}</td><td class="n">{_num(r["n_visits"])}</td>'
         f'<td class="n">{_num(r["feed_kg"], 1)}</td><td class="n">{_num(r["feed_per_pig_kg"], 2)}</td>'
         f'<td class="n">{_num(r["weight_kg"], 1)}</td></tr>' for _, r in hl.iterrows()])
    overview = ('<section class="page" id="p-0" data-title="总览">'
                f'<h1>总览</h1><p class="lead">最后一天：{d_end}</p>' + "".join(banners)
                + _todo(w, page_of, REMOVED_FILE) + cards
                + f"<h2>{d_end} 各测定站</h2>" + _table(STATION_HEAD, _station_rows(last, page_of, n_alerts))
                + f"<h2>{d_end} 各栋</h2>" + house_html
                + _moves(mon, w, page_of) + _retagged(mon, w, page_of)
                + "<h2>设置</h2>" + settings_html + "</section>")

    def fig(loc: str, kind: str, cap: str) -> str:
        return f"<figure>{chart_box(loc, kind)}<figcaption>{cap}</figcaption></figure>"

    pages = []
    for l in locs:
        b = last[last["location"] == l].iloc[0]
        al = a[a["location"] == l]
        sub = (f"{d_end}：{int(b['n_pigs'])} 头猪 &middot; {_num(b['n_visits'])} 次访问 &middot; "
               f"采食 {_num(b['feed_kg'], 1)} kg"
               + (' &middot; <span class="warn">没有访问</span>' if b["n_visits"] == 0 else ""))
        if l in starts:
            sub += f" &middot; {_fmt_date(starts[l])} 始测，第 {(end - starts[l]).days + 1} 天"
        if l in ends:
            sub += f" &middot; {_fmt_date(ends[l])} 结测"
        al_st, al_pig = al[al["responder"].isna()], al[al["responder"].notna()]
        alerts = ""
        if len(al):
            alerts = f'<h2>警报 <span class="count">{len(al)}</span></h2>'
            if len(al_st):
                alerts += _station_alerts(al_st, page_of, False)
            if len(al_pig):
                alerts += ("<p></p>" if len(al_st) else "") + _pig_alerts(al_pig, page_of, False)
        pages.append(
            f'<section class="page" id="p-{page_of[l]}" data-title="测定站 {_esc(l)}" hidden>'
            f'<h1>测定站 {_esc(l)}</h1><p class="lead">{sub}</p>' + alerts
            + fig(l, "trend", "窗口内每天的变化，含猪的体重（灰色带：最轻到最重的猪）；红色：没有访问的日子")
            + fig(l, "intake", "每头猪每天的采食：上图为占全站的比例，下图为 kg；最后一天未访问或低采食的猪在图例中标出")
            + "<h2>猪</h2>" + _pig_table(ps[ps["location"] == l], status, notes)
            + fig(l, "weight", "每天称到的体重")
            + fig(l, "hours", f"{d_end} 每小时的访问、占用时间和采食量；整段空白说明这段时间没有记录")
            + "</section>")

    nav = '<a href="#p-0" data-page="0" class="nav-item">总览</a>' + "".join(
        f'<a href="#p-{page_of[l]}" data-page="{page_of[l]}" class="nav-item">测定站 {_esc(l)}'
        + (f' <span class="badge" title="警报">{n_alerts[l]}</span>' if n_alerts.get(l) else "")
        + "</a>" for l in locs)
    pig_map = json.dumps({str(r): page_of[l] for r, l in zip(ps["responder"], ps["location"])},
                         ensure_ascii=False)
    tpl = (resources.files("tidypptsdm") / "templates" / "report_zh.html").read_text(encoding="utf-8")
    repl = {"{{TITLE}}": _esc(title_zh(mon)), "{{NAV}}": nav, "{{PAGES}}": "\n".join([overview] + pages),
            "{{PIGS}}": pig_map, "{{NEW_TAG}}": json.dumps({t: n for t in sorted(w.retags.tags) if (n := w.retags.now(t)) != t}), "{{CHARTS}}": chart_script(mon, locs), "{{DATE}}": pd.Timestamp.today().strftime("%Y-%m-%d")}
    for k, v in repl.items():
        tpl = tpl.replace(k, v)
    return tpl


def write_report_zh(mon: Monitor, w: Watch, path, looked_back: bool = False) -> Path:
    """Write ``index.html`` into ``path``: one file, with the charts in it."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    out = path / "index.html"
    out.write_text(_html(mon, w, _pick_locations(mon, None), looked_back), encoding="utf-8")
    return out
