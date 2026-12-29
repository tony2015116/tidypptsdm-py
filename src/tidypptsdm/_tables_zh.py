"""The Excel workbook or CSV files of the desktop app, in Chinese.

The tables and the numbers are those of ``write_monitor_tables()``; only the names of the
sheets and columns and the words in the cells differ, and the alerts are those of the app."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ._monitor import Monitor
from ._report_zh import STATUS_ZH
from ._tables import _long_tables, _sheets, save_csv, save_workbook
from ._watch import Watch, alerts_table

SHEET_ZH = {
    "Alerts": "警报", "Stations": "测定站", "Visits": "访问次数", "Unidentified pct": "未识别（%）",
    "Feed kg": "采食（kg）", "Feed per pig kg": "头均采食（kg）", "Occupation h": "占用时间（小时）",
    "Weight outliers pct": "体重异常（%）", "Houses": "各栋", "House feed per pig kg": "各栋头均采食（kg）",
    "House weight kg": "各栋体重（kg）", "Pigs": "猪汇总", "Pig feed kg": "每头猪采食（kg）",
    "Pig days": "每头猪每天", "Hours visits": "分小时访问次数", "Hours feed kg": "分小时采食（kg）",
}
CSV_ZH = {"alerts": "警报", "stations": "测定站", "houses": "各栋", "pigs": "猪汇总", "pig_days": "每头猪每天",
          "hours": "分小时"}
COLUMN_ZH = {
    "location": "测定站", "house": "栋", "responder": "猪", "date": "日期", "hour": "小时",
    "n_stations": "测定站数", "n_pigs": "猪数", "n_visits": "访问次数", "n_unidentified": "未识别次数",
    "pct_unidentified": "未识别（%）", "occupation_h": "占用时间（小时）", "occupation_min": "占用时间（分钟）",
    "feed_kg": "采食（kg）", "feed_per_pig_kg": "头均采食（kg）", "weight_kg": "体重（kg）",
    "pct_weight_outlier": "体重异常（%）", "status": "状态", "days": "天数", "no_visit_days": "未访问天数",
    "low_feed_days": "低采食天数", "mean_feed_kg": "平均采食（kg/天）", "last_feed_kg": "最后一天采食（kg）",
    "last_visits": "最后一天访问次数", "last_weight_kg": "最后体重（kg）", "days_since_visit": "距上次访问（天）",
    "total": "合计", "mean": "平均",
}


def table_zh(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if "status" in df.columns:
        df["status"] = df["status"].map(lambda s: STATUS_ZH.get(s, s))
    return df.rename(columns=COLUMN_ZH)


def write_tables_zh(mon: Monitor, w: Watch, path, format: str = "xlsx") -> Path | list[Path]:
    """Write ``monitor.xlsx``, or ``monitor_警报.csv`` and so on, into ``path``."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    alerts = alerts_table(w)
    if format == "csv":
        return save_csv({CSV_ZH[name]: alerts if name == "alerts" else table_zh(df)
                         for name, df in _long_tables(mon).items()}, path, "monitor")
    return save_workbook([(SHEET_ZH[name], alerts if name == "Alerts" else table_zh(df), scale, n_id)
                          for name, df, scale, n_id in _sheets(mon)], path / "monitor.xlsx")
