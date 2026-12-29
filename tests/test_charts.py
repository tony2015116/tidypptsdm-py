"""The charts of the app's report: the numbers in the page, and the page in a real browser."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import tidypptsdm as tp
from tidypptsdm._charts import _box, chart_data
from tidypptsdm._report_zh import write_report_zh
from tidypptsdm._watch import watch


@pytest.fixture(scope="module")
def mon():
    v = tp.prep_visits(tp.load_example("nedap"), verbose=0)
    off = v["date"].max() - pd.Timedelta(days=2)
    v = v[~((v["location"] == "102") & (v["date"] == off))]       # a day without visits
    return tp.run_monitor(v, days=7, verbose=0)


def test_numbers_are_those_of_the_monitor(mon):
    data = chart_data(mon, ["101", "102"])
    days = pd.date_range(mon.settings["start_date"], mon.settings["end_date"])
    for loc, c in data.items():
        t = mon.stations[mon.stations["location"] == loc]
        assert c["days"] == [f"{d:%m-%d}" for d in days] == [f"{d:%m-%d}" for d in t["date"]]
        for col, values in c["trend"].items():
            np.testing.assert_allclose(np.array(values, dtype=float), t[col].astype(float), atol=5e-4)
        h = mon.hours[mon.hours["location"] == loc]
        np.testing.assert_allclose(c["hours"]["feed_kg"], h["feed_kg"].astype(float), atol=5e-4)
        p = mon.pigs[mon.pigs["location"] == loc]
        for i, d in enumerate(days):
            kg = p[p["date"] == d].set_index("responder")["feed_kg"]
            assert sum(q["kg"][i] for q in c["pigs"]) == pytest.approx(kg.sum(), abs=0.01)
            assert all(q["kg"][i] == pytest.approx(kg.get(q["id"], 0), abs=5e-4) for q in c["pigs"])
    assert data["102"]["trend"]["n_visits"][4] == 0 and data["102"]["trend"]["weight_kg"][4] is None
    assert [b["day"] for b in data["102"]["boxes"]] == [0, 1, 2, 3, 5, 6]


def test_boxes_are_those_of_matplotlib(mon):
    from matplotlib.cbook import boxplot_stats
    v = mon.visits[mon.visits["identified"] & mon.visits["weight"].notna()]
    groups = [g["weight"].to_numpy() for _, g in v.groupby(["location", "date"])] + [np.array([80.0]), np.array([1.0, 2, 99])]
    for g in groups:
        mine, ref = _box(g, 0), boxplot_stats(g)[0]
        np.testing.assert_allclose(mine["box"], [ref["q1"], ref["med"], ref["q3"]], atol=0.006)
        np.testing.assert_allclose(mine["whiskers"], [ref["whislo"], ref["whishi"]], atol=0.006)
        np.testing.assert_allclose(mine["outside"], np.sort(ref["fliers"]), atol=0.006)


def test_the_app_does_not_need_matplotlib(tmp_path):
    code = ("import sys; sys.modules['matplotlib'] = sys.modules['PIL'] = None\n"
            "import tidypptsdm as tp, tidypptsdm.gui\n"
            "from tidypptsdm._zh import ListSink, run_zh\n"
            "tp.write_example(sys.argv[1] + '/raw', 'nedap')\n"
            "assert run_zh(sys.argv[1] + '/raw', sys.argv[1] + '/out', ListSink())")
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True)
    assert len(list(tmp_path.glob("out/2*/index.html"))) == 1


def _browser() -> str | None:
    names = [os.environ.get("TIDYPPTSDM_TEST_BROWSER"), "google-chrome", "chrome", "chromium", "msedge"]
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    return next((p for p in map(shutil.which, filter(None, names)) if p), str(edge) if edge.is_file() else None)


def test_a_browser_draws_the_charts(mon, tmp_path):
    browser = _browser()
    if browser is None:
        pytest.skip("no Chrome or Edge here")
    report = write_report_zh(mon, watch(mon), tmp_path / "report")
    # A chart is drawn when it comes into view, which the browser reports with a frame. Headless, the page
    # may be dumped before the first frame, so ask for all charts, as printing does.
    html = report.read_text(encoding="utf-8")
    assert html.count("</body>") == 1
    report.write_text(html.replace("</body>", '<script>dispatchEvent(new Event("beforeprint"))</script></body>'),
                      encoding="utf-8")
    dom = subprocess.run([browser, "--headless", "--no-sandbox", "--disable-gpu", "--no-first-run",
                          f"--user-data-dir={tmp_path / 'profile'}", "--window-size=1200,8000",
                          "--virtual-time-budget=5000", "--dump-dom", report.as_uri() + "#p-2"],
                         capture_output=True, timeout=120).stdout.decode("utf-8")
    drawn = re.findall(r'data-chart="(\w+)" data-loc="102"><svg', dom)
    assert sorted(drawn) == ["hours", "intake", "trend", "weight"]
    assert "NaN" not in re.sub(r"<script>.*?</script>", "", dom, flags=re.S)
    assert "；红色：没有访问" in dom and "另存为图片" in dom
