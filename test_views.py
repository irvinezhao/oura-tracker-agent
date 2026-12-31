"""Offline report regressions using a temporary synthetic database."""
import base64
import datetime as dt
import hashlib
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import daily_report as daily
import oura_sync as sync
import presentation as view
import report
from oura_auth import Problem
from test_daily import Fake, TODAY, YESTERDAY


class ReportViews(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.db = self.folder / "data" / "test.db"
        self.reports = self.folder / "reports"
        now = dt.datetime.combine(TODAY, dt.time(10, 30), tzinfo=sync.BEIJING)
        for effect in (patch.object(report, "REPORT_DIR", self.reports),
                       patch.object(report, "CONFIG_PATH", self.folder / "no-config"),
                       patch.object(sync, "DB_PATH", self.db),
                       patch.object(sync, "now", return_value=now),
                       patch.object(report, "now", return_value=now),
                       patch.object(daily, "Keychain", side_effect=AssertionError("keychain")),
                       patch.object(daily, "Session", side_effect=AssertionError("network"))):
            effect.start()
            self.addCleanup(effect.stop)
        self.fake = Fake(40)
        with closing(sync.db()) as con:
            sync.sync(con, self.fake, TODAY)
            self.days = report.build_daily(con)

    def test_render_from_local_and_regenerate(self):
        saved = self.db.read_bytes()
        with patch.object(sync, "sync", side_effect=AssertionError("sync")):
            self.assertEqual(daily.run(TODAY, local=True)[1], 0)
            first = [p.read_bytes() for p in sorted(self.reports.glob("*.html"))]
            self.assertEqual(len(first), 2)
            self.assertEqual(daily.run(TODAY, local=True)[1], 0)
            self.assertEqual(first, [p.read_bytes() for p in sorted(self.reports.glob("*.html"))])
        self.assertEqual(saved, self.db.read_bytes())
        desktop = (self.reports / "dashboard.html").read_text()
        phone = (self.reports / "daily.html").read_text()
        self.assertTrue((self.reports / "latest_weekly.md").is_file())
        for label in ("评分日历", 'data-open="energy"', 'data-open="data"', "latest_weekly.md", "prefers-reduced-motion"):
            self.assertIn(label, desktop)
        self.assertEqual(desktop.count('class="ring '), 3)
        self.assertIn('data-date="2021-01-01"', phone)
        self.assertIn("12 月 31 日", phone)
        self.assertIn("早安", phone)
        self.assertEqual(phone.count('class="bar"'), 7)
        self.assertNotIn("<script", phone)
        self.assertNotIn("experiments", phone)
        for page in [phone, desktop]:
            self.assertNotIn("{{", page.split("<body>")[1].split("<script>")[0])
            self.assertIn("connect-src 'none'", page)
            self.assertNotRegex(page, r'<(?:script|img).*?\ssrc=|<link\s+')
        self.assertEqual(re.findall(r"'sha256-([^']+)'", desktop),
                         [base64.b64encode(hashlib.sha256(js.encode()).digest()).decode()
                          for js in re.findall(r"<script>(.*?)</script>", desktop, re.S)])

    def test_refuse_incomplete_stale_or_demo_snapshots(self):
        for sql in ["UPDATE sync_state SET last_day='2020-12-31'",
                    "UPDATE sync_state SET synced_at='2020-12-31T23:59:59+08:00'",
                    "UPDATE sync_state SET synced_at='2021-01-01T11:00:00+08:00' WHERE endpoint='sleep'",
                    "DELETE FROM sync_state WHERE endpoint='sleep'",
                    "UPDATE origin SET kind='demo'"]:
            with self.subTest(sql=sql), closing(sqlite3.connect(self.db)) as con:
                con.execute(sql)
                con.commit()
                with self.assertRaises(Problem):
                    daily.run(TODAY, local=True)
                self.assertFalse(self.reports.exists())
                con.execute("UPDATE origin SET kind='oura'")
                con.commit()
                sync.sync(con, self.fake, TODAY)

    def test_baselines_use_their_own_previous_28_calendar_days(self):
        days = {str(YESTERDAY - i*view.DAY): {"steps": 3000 if 0 < i <= 7 else None}
                for i in range(29)}
        days[str(YESTERDAY)]["steps"] = 0
        days[str(TODAY)] = {"steps": 10000}
        self.assertEqual(view.change_from_baseline(days, YESTERDAY, "steps"), -3000)
        del days[str(YESTERDAY-view.DAY)]
        days[str(YESTERDAY-29*view.DAY)] = {"steps": 3000}
        self.assertIsNone(view.change_from_baseline(days, YESTERDAY, "steps"))
        html = daily.daily_panel(days, TODAY)
        self.assertIn("基线不足", html)
        self.assertIn(">0 步<", html)
        self.assertNotIn("10,000", html)
        self.assertNotIn("最短", html)

    def test_empty_partial_and_no_fabricated_stages(self):
        self.assertEqual(daily.summary({}, TODAY)[1], 3)
        doc = report.build_dashboard({}, today=TODAY).read_text()
        self.assertIn("暂无记录", doc)
        self.assertNotIn("NaN", doc.split("<body>")[1].split("<script>")[0])
        data = re.search(r"const DATA = (.*?);\n", doc)[1]
        self.assertEqual(json.loads(data)["series"]["days"], [])
        missing = {str(TODAY): {"readiness": 85, "deep_h": 2},
                   str(YESTERDAY): {"steps": 0, "activity_score": 0, "active_kcal": 0}}
        html = view.mobile_html(missing, TODAY, 10)
        self.assertIn("该时段暂无记录", html)
        self.assertIn("深睡 待同步", html)
        self.assertNotIn("深睡 120 分钟", html)
        self.assertNotIn('class="bar"', html)
        self.assertIn("0 kcal", html)
        self.assertIn("昨夜主睡眠待同步", html)

    def test_dynamic_focus_dog_and_history_gaps(self):
        day = self.days[str(TODAY)]
        day.update(sleep_h=4.5, deep_h=1, rem_h=.75)
        phone = view.mobile_html(self.days, TODAY, 10)
        self.assertIn("昨夜比平时少睡 2 小时 30 分", phone)
        self.assertIn("pose-l", phone)
        self.assertIn("最短", phone)
        self.assertIn("REM 45 分钟", phone)
        self.days[str(YESTERDAY)]["sleep_h"] = None
        self.assertNotIn("最短", view.mobile_html(self.days, TODAY, 10))
        day.update(sleep_h=7, readiness=97)
        morning = view.mobile_html(self.days, TODAY, 10)
        self.assertIn("今日准备度比平时高 22 分", morning)
        self.assertIn("pose-h", morning)
        evening = view.mobile_html(self.days, TODAY, 22)
        self.assertIn("晚上好", evening)
        self.assertIn("pose-l", evening)
        day.update(readiness=76)
        self.assertIn("pose-m", view.mobile_html(self.days, TODAY, 10))

    def test_light_static_summary_and_accessible_desktop(self):
        phone = view.mobile_html(self.days, TODAY, 10)
        browser = report.build_dashboard(self.days, today=TODAY).read_text()
        for doc in (phone, browser):
            self.assertIn('data-theme="light"', doc.split("<head>")[0])
            self.assertIn("2021年1月1日", doc)
            self.assertIn("星期五", doc)
            self.assertIn("-apple-system", doc)
            self.assertIn('class="puppy pose-', doc)
        self.assertNotRegex(phone, r"<(?:script|button|a |input|nav)|backdrop-filter")
        self.assertEqual(phone.count('class="spark"'), 3)
        self.assertIn('近 7 晚主睡眠', phone)
        self.assertIn('近 14 晚主睡眠', browser)
        self.assertIn("prefers-reduced-transparency", browser)
        self.assertIn(':focus-visible', browser)
        self.assertIn('aria-modal="true"', browser)
        self.assertIn('localStorage.getItem("oura-theme")', browser)

    def test_bar_alignment_and_missing_current_day(self):
        self.days[str(TODAY)]["sleep_h"] = None
        label, graph = view.bar_chart(self.days, TODAY, "sleep_h", 7)
        self.assertIn("基线", label)
        self.assertEqual(graph.count('data-current="true"'), 1)
        self.assertEqual(graph.count('data-current="false"'), 6)
        self.assertIn("01/01 缺测", graph)
        self.assertIn('height:0.00%', graph)
        self.assertNotIn("最短", graph)
        self.assertNotIn("昨夜", graph)
        self.assertIn("12/31", graph)

    def test_recovery_sparkline_breaks_at_missing_values(self):
        self.days[str(YESTERDAY)]["hrv"] = None
        _, path = view.sparkline(self.days, TODAY, "hrv", 7).split('<path d="')
        self.assertEqual(path.split('"')[0].count("M"), 2)
        self.assertEqual(path.count("<circle"), 6)
        self.assertEqual(path.count('r="5"'), 1)
        self.days[str(TODAY)]["hrv"] = None
        self.assertNotIn('r="5"', view.sparkline(self.days, TODAY, "hrv", 7))

    def test_daily_never_uses_dashboard_demo_or_another_date(self):
        demo = report.build_dashboard(self.days, today=TODAY, demo=True).read_text()
        self.assertIn("演示数据 · 非本人记录", demo)
        self.assertIn("weekly_demo.md", demo)
        with self.assertRaises(ValueError):
            report.build_dashboard(self.days, today=TODAY, panel=daily.daily_panel(self.days, YESTERDAY))
        phone = view.mobile_html(self.days, TODAY, 10, demo=True)
        self.assertIn('<h1>合成数据演示</h1>', phone)
        self.assertIn('data-view="demo"', phone)
        self.assertNotIn("<script", phone)
        with self.assertRaises(ValueError):
            report.build_dashboard(self.days, today=TODAY, panel=phone)
        self.assertFalse((self.reports / "daily.html").exists())

    def test_demo_ignores_private_display_name(self):
        report.CONFIG_PATH.write_text(json.dumps({"name": "sample<name>"}))
        self.assertIn("sample&lt;name&gt;", report.build_dashboard(self.days).read_text())
        demo = report.build_dashboard(self.days, demo=True).read_text()
        self.assertNotIn("sample", demo.split("<body>")[1].split("<script>")[0])
        payload = json.loads(re.search(r"const DATA = (.*?);\n", demo)[1])
        self.assertEqual(payload["name"], "演示")


if __name__ == "__main__":
    unittest.main()
