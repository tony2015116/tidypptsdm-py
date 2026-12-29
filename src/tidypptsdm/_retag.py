"""New ear tags: a pig that lost its transponder and got another one, once or several times.

``换耳标.txt`` in the result folder has one line per new tag: old tag, new tag, day. The visits
of all tags of a pig are then one pig, under the tag that it wears now. The day matters when a
tag is used again on another pig: a line holds for the visits of the old tag up to that day.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

RETAG_FILE = "换耳标.txt"

TEMPLATE = """# 换耳标登记：掉了电子耳标、补打了新耳标的猪
# 每补打一次写一行：旧耳标号 新耳标号 补打日期，例如：
# 414707  520113  2026-12-20
# 同一头猪又掉了、又补打，就再写一行（旧号写上一次补打的号）：
# 520113  530246  2026-12-28
# 登记后几个耳标号按一头猪算，用现在的耳标号显示。以 # 开头的行不读取。
"""


class Retags:
    """The lines ``(old, new, day or None)``."""

    def __init__(self, links=(), problems=()):
        self.links = [(str(o), str(n), None if d is None else pd.Timestamp(d).normalize()) for o, n, d in links]
        self.problems = list(problems)

    def __bool__(self) -> bool:
        return bool(self.links)

    @property
    def tags(self) -> set[str]:
        return {t for o, n, _ in self.links for t in (o, n)}

    def follow(self, tag: str, day: pd.Timestamp) -> str:
        """The tag worn now by the pig that wore ``tag`` on ``day``."""
        used: set[int] = set()
        while True:
            steps = [(pd.Timestamp.max if d is None else d, i) for i, (o, _, d) in enumerate(self.links)
                     if o == tag and i not in used and (d is None or d >= day)]
            if not steps:
                return tag
            _, i = min(steps)
            used.add(i)
            _, tag, d = self.links[i]
            day = day if d is None else d

    def now(self, tag: str) -> str:
        """The tag worn now by the pig that wore ``tag`` last."""
        put_on = [d for _, n, d in self.links if n == tag and d is not None]
        return self.follow(tag, max(put_on, default=pd.Timestamp.min))

    def first(self, tag: str) -> str:
        """The first tag of the pig that wears ``tag`` now."""
        used: set[int] = set()
        day = pd.Timestamp.max
        while True:
            steps = [(pd.Timestamp.min if d is None else d, i) for i, (_, n, d) in enumerate(self.links)
                     if n == tag and i not in used and (d is None or d <= day)]
            if not steps:
                return tag
            _, i = max(steps)
            used.add(i)
            tag, _, d = self.links[i]
            day = day if d is None else d

    def shared(self) -> list[tuple[str, str, str]]:
        """(tag, old tag, old tag): a tag put on two pigs, with no line that the first one got
        another. Their visits are taken as one pig."""
        out = []
        for i, (a, n, d) in enumerate(self.links):
            for b, m, e in self.links[i + 1:]:
                if m == n and a != b:
                    lo, hi = sorted(pd.Timestamp.min if x is None else x for x in (d, e))
                    if not any(o == n and x is not None and lo <= x <= hi for o, _, x in self.links):
                        out.append((n, a, b))
        return out

    def groups(self) -> dict[str, str]:
        """Tag -> a name shared by all tags that are linked, whatever the days."""
        name = {t: t for t in self.tags}
        for o, n, _ in self.links:
            a, b = name[o], name[n]
            name = {t: a if g == b else g for t, g in name.items()}
        return name

    def apply(self, responder: pd.Series, time: pd.Series) -> pd.Series:
        sel = responder.isin({o for o, _, _ in self.links})
        if not sel.any():
            return responder
        d = pd.DataFrame({"tag": responder[sel], "day": time[sel].dt.normalize()})
        to = {k: self.follow(*k) for k in d.drop_duplicates().itertuples(index=False, name=None)}
        out = responder.copy()
        out[sel] = [to[k] for k in zip(d["tag"], d["day"])]
        return out

    def check(self, v: pd.DataFrame) -> list[str]:
        """Lines that the visits contradict."""
        out = []
        d = v[v["identified"] & v["responder_raw"].notna()]
        raw = d["responder_raw"].str.strip()
        sel = raw.isin(self.tags)
        came = pd.DataFrame({"pig": d.loc[sel, "responder"], "tag": raw[sel], "date": d.loc[sel, "date"]}).drop_duplicates()
        put_on = {n for _, n, _ in self.links}
        for o, n, day in self.links:
            a, b = came[came["tag"] == o], came[came["tag"] == n]
            both = len(a.merge(b, on=["pig", "date"]))
            if both >= 2:
                out.append(f"{o} 和 {n} 有 {both} 天都来过，不像是同一头猪的旧耳标和新耳标")
            elif day is not None and o not in put_on and (late := int((a["date"] > day).sum())):
                out.append(f"旧耳标 {o} 在补打日期 {day:%Y-%m-%d} 之后还来过 {late} 天，这几天没有合并")
        return out


def _day(word: str) -> pd.Timestamp | None:
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", word) or re.fullmatch(r"(20\d\d)(\d\d)(\d\d)", word)
    if not m:
        return None
    try:
        return pd.Timestamp(*map(int, m.groups()))
    except ValueError:
        return None


def parse_retags(text: str) -> Retags:
    links, problems = [], []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        words = [w for w in re.split(r"[\s,，;；]+", line) if w]
        if len(words) < 2:
            problems.append(f"第 {i} 行“{line}”没有用上：要写旧耳标号和新耳标号")
            continue
        old, new = words[:2]
        day = _day(words[2]) if len(words) > 2 else None
        if old == new:
            problems.append(f"第 {i} 行“{line}”没有用上：新旧耳标号相同")
        elif _day(new) and len(words) == 2 and not re.fullmatch(r"\d+", new):
            problems.append(f"第 {i} 行“{line}”没有用上：缺少新耳标号")
        elif day is None and len(words) > 2 and re.match(r"\d", words[2]):
            problems.append(f"第 {i} 行“{line}”没有用上：第三项要写补打日期，如 2026-12-20；补打几次就写几行")
        elif any(o == old and (d is None or day is None or d == day) for o, _, d in links):
            problems.append(f"第 {i} 行“{line}”没有用上：旧耳标 {old} 前面已经登记过；一头猪补打多次时，旧号写上一次补打的号")
        else:
            links.append((old, new, day))
    return Retags(links, problems)


def read_retags(out_dir) -> Retags:
    f = Path(out_dir) / RETAG_FILE
    if not f.exists():
        return Retags()
    try:
        return parse_retags(f.read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError:
        return parse_retags(f.read_text(encoding="gb18030"))


def ensure_retag_file(out_dir) -> Path:
    f = Path(out_dir) / RETAG_FILE
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(TEMPLATE, encoding="utf-8-sig")
    return f
