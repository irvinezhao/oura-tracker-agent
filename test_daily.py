"""Isolated fixtures only. Never read the personal DB or keychain; no internet."""
import contextlib
import datetime as dt
import hashlib
import io
import json
import re
import sqlite3
import tempfile
import unittest
import urllib.parse as parse
from pathlib import Path
from unittest.mock import patch, Mock

import daily_report as daily
import oura_sync as sync
import report
from oura_auth import Problem

TODAY = dt.date(2021,1,1)
YESTERDAY = TODAY - dt.timedelta(days=1)


class Fake:
    def __init__(self, n=12):
        self.rows = {ep:[] for ep in sync.COLUMNS}
        self.calls = []
        for i in range(n):
            day = (TODAY - dt.timedelta(days=i)).isoformat()
            base = {"id":str(i), "day":day}
            self.rows["daily_sleep"].append(dict(base,score=85))
            self.rows["sleep"].append(dict(base,type="long_sleep",total_sleep_duration=7*3600 + (1800 if not i else 0),
                bedtime_end=day+"T07:00:00+08:00",average_hrv=56 if not i else 50,lowest_heart_rate=51 if not i else 54,
                ring_id="exclude",heart_rate={"items":[99]}))
            self.rows["daily_readiness"].append(dict(base,score=81 if not i else 75,temperature_deviation=0))
            self.rows["daily_activity"].append(dict(base,score=77,active_calories=444,
                steps=9000 if i == 1 else (15 if i == 0 else 8000)))

    def get(self, url):
        u = parse.urlsplit(url)
        assert u.scheme == "https" and u.hostname == "api.ouraring.com"
        ep = u.path.split("/")[-1]
        q = {k:v[0] for k,v in parse.parse_qs(u.query).items()}
        assert "heart_rate" not in q["fields"].split(",")
        self.calls.append((ep, q))
        rows = [r for r in self.rows[ep] if q["start_date"] <= r["day"] <= q["end_date"]]
        if "next_token" in q:
            return {"data": rows[5:]}
        return {"data": rows[:5], "next_token": "page2" if len(rows)>5 else None}


class DailyChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.db = root / "data" / "oura.db"
        self.reports = root / "reports"
        self.fake = Fake()
        for p in (patch.object(sync, "DB_PATH", self.db), patch.object(report, "REPORT_DIR", self.reports),
                  patch.object(report, "CONFIG_PATH", root / "no-config"),
                  patch.object(daily, "Keychain", return_value=Mock()),
                  patch.object(daily, "Session", return_value=self.fake)):
            p.start()
            self.addCleanup(p.stop)

    def read(self, query):
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            return con.execute(query).fetchall()

    def test_full_pipeline(self):
        text, status = daily.run(TODAY)
        self.assertEqual(status, 0)
        for v in ("2021-01-01","北京时间","12-31","7小时30分（+30分钟）","81分（+6）",
                  "56 ms（+6）","51 bpm（-3）","9,000 步（+1,000）","活动分 77","444 kcal"):
            self.assertIn(v,text)
        self.assertEqual(self.read("SELECT count(*) FROM records"), [(48,)])
        self.assertNotIn("exclude", str(self.read("SELECT json FROM records")))
        self.assertIn("page2",[q.get("next_token") for ep,q in self.fake.calls])
        self.assertEqual(set(ep for ep,q in self.fake.calls), set(sync.COLUMNS))
        self.assertTrue((self.reports/"weekly/2020-W52.md").is_file())
        weekly = (self.reports/"latest_weekly.md").read_text()
        self.assertIn("2020-W52",weekly)
        self.assertIn("未读取独立训练记录",weekly)
        h = (self.reports/"dashboard.html").read_text()
        self.assertIn("connect-src 'none'",h)
        self.assertNotRegex(h, r'<script[^>]+src|<link[^>]+href')
        self.assertEqual(h.count("'sha256-"),2)
        self.assertNotIn("演示数据 · 非本人记录",h)
        self.assertIn("2021-01-01",h)
        for path in [self.db, self.reports/"dashboard.html", self.reports/"latest_weekly.md"]:
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777,0o700)

    def test_repeat_and_revision(self):
        first = daily.run(TODAY)
        self.fake.calls.clear()
        self.assertEqual(daily.run(TODAY),first)
        self.assertEqual(len(self.read("SELECT id FROM records")),48)
        self.assertEqual(self.fake.calls[0][1]["start_date"],"2020-12-24")
        self.fake.rows["daily_readiness"][0].update(id="new",score=94)
        text, status = daily.run(TODAY)
        self.assertIn("94分",text)
        self.assertNotIn("81分",text)
        self.assertEqual(len(self.read("SELECT id FROM current_records")),48)

    def test_daily_image_includes_latest_values_not_trend_averages(self):
        self.fake.rows["sleep"][0].update(deep_sleep_duration=4200, rem_sleep_duration=3360)
        text, status = daily.run(TODAY)
        self.assertEqual(status, 0)
        sheet = self.reports / "daily.html"
        html = sheet.read_text()
        self.assertIn('data-view="daily"', html)
        self.assertIn("connect-src 'none'", html)
        self.assertEqual(sheet.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('class="daily-panel"', (self.reports / "dashboard.html").read_text())
        self.assertNotIn("演示数据 · 非本人记录", html)
        self.assertIn("深睡 70 分钟 · REM 56 分钟", text)
        panel = html.split('<div class="daily-panel">')[1].split('<div class="parts"')[0]
        for v in ("7 小时 30 分", "睡眠分 85", "深睡 70 分钟", "REM 56 分钟", "81 分",
                  "56 ms", "51 bpm", "12/31 步数", "9,000 步", "+1,000 步", "444 kcal"):
            self.assertIn(v, panel)
        # No stale baseline value for missing sleep; zero steps is a real reading.
        self.fake.rows["sleep"].pop(0)
        self.fake.rows["daily_activity"][1]["steps"] = 0
        self.assertEqual(daily.run(TODAY)[1], 0)
        fresh = sheet.read_text().split('<div class="daily-panel">')[1].split('<div class="parts"')[0]
        self.assertIn("待同步", fresh)
        self.assertIn(">0 步<", fresh)
        self.assertNotIn("深睡 70 分钟", fresh)
        self.assertNotIn("9,000 步", fresh)

    def test_demo_or_unsynced_cannot_create_daily_image(self):
        with self.assertRaises(ValueError):
            report.build_dashboard({}, demo=True, panel="test")
        self.fake.rows = Fake(0).rows
        self.assertEqual(daily.run(TODAY)[1], 3)
        self.assertFalse((self.reports / "daily.html").exists())

    def test_missing_records_are_never_reused(self):
        daily.run(TODAY)
        self.fake.rows["sleep"] = self.fake.rows["sleep"][1:]
        self.fake.rows["daily_activity"].pop(1)
        text, status = daily.run(TODAY)
        self.assertEqual(status,0)
        self.assertIn("HRV 待同步",text)
        self.assertIn("准备度 81分",text)
        self.assertNotIn("9,000",text)
        self.assertNotIn("56 ms",text)
        self.fake.rows = Fake(0).rows
        text, status = daily.run(TODAY)
        self.assertEqual(status,3)
        self.assertIn("暂无数据",text)
        self.assertNotIn("81分",text)
        self.assertTrue(self.read("SELECT id FROM records"))
        self.assertNotIn("81分",(self.reports/"dashboard.html").read_text())

    def test_naps_deleted_and_other_wake_dates(self):
        self.fake.rows["sleep"] += [dict(id=typ,day=str(TODAY),type=typ,total_sleep_duration=34000,
            average_hrv=999,bedtime_end="2020-12-31T23:10:00Z") for typ in ("sleep","late_nap","rest","deleted")]
        self.fake.rows["sleep"].append(dict(id="other",day=str(TODAY),type="long_sleep",total_sleep_duration=40000,
            average_hrv=999,bedtime_end="2021-01-01T21:00:00Z"))
        self.fake.rows["sleep"][0]["bedtime_end"]="2020-12-31T23:05:00Z"
        text, _ = daily.run(TODAY)
        self.assertNotIn("999",text)
        self.assertIn("56 ms",text)
        self.assertEqual(report.parse_ts("2020-12-31T23:05:00Z").date(), TODAY)

    def test_seven_day_threshold_and_zero(self):
        self.fake.rows = Fake(7).rows
        self.fake.rows["daily_activity"][1].update(steps=0,active_calories=0)
        text, _ = daily.run(TODAY)
        self.assertIn("基线不足",text)
        self.assertIn("0 步",text)
        self.assertIn("0 kcal",text)
        self.assertNotIn("（+6）",text)
        self.fake.rows = Fake(8).rows
        self.assertIn("（+6）",daily.run(TODAY)[0])

    def test_failure_rolls_back_and_no_cache(self):
        daily.run(TODAY)
        before = self.read("SELECT * FROM sync_state")
        h = (self.reports/"dashboard.html").read_bytes()
        self.fake.rows["daily_activity"][0]["steps"] = "broken"
        with self.assertRaises(Problem):
            daily.run(TODAY)
        self.assertEqual(before,self.read("SELECT * FROM sync_state"))
        self.assertEqual(h,(self.reports/"dashboard.html").read_bytes())
        self.fake.get = Mock(side_effect=OSError("never-print-this"))
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(daily.main(),4)
        self.assertNotIn("never-print-this",stdout.getvalue())
        self.assertNotIn("81分",stdout.getvalue())

    def test_repeated_pagination_fails_safely(self):
        self.fake.get = Mock(return_value={"data":[], "next_token":"loop"})
        with self.assertRaises(Problem):
            daily.run(TODAY)
        self.assertFalse(self.read("SELECT * FROM sync_state"))

    def test_missing_authorization(self):
        from oura_auth import Session
        with patch.object(daily,"Session",Session), patch.object(daily,"Keychain") as store:
            store.return_value.read.return_value = None
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(daily.main(),2)
            self.assertIn("尚未完成",out.getvalue())
            self.assertFalse(self.db.exists())

    def test_exclusive_and_demo_isolation(self):
        with sync.exclusive(), self.assertRaises(Problem) as ex:
            daily.run(TODAY)
        self.assertEqual(ex.exception.status,5)
        demo = self.db.parent.parent / "demo" / "demo.db"
        sync.db(demo,demo=True).close()
        with self.assertRaises(Problem):
            sync.db(demo)
        with self.assertRaises(Problem):
            sync.db(self.db,demo=True)
        self.assertFalse(self.db.exists())

    def test_local_report_failure(self):
        with patch.object(report, "weekly", side_effect=OSError("never-print-this")):
            text, status = daily.run(TODAY)
        self.assertEqual(status,6)
        self.assertIn("未能更新",text)
        self.assertNotIn("never-print-this",text)

    def test_utc_boundary_in_backfill_and_repeated_sync(self):
        original = self.fake.get
        self.fake.rows = Fake(38).rows
        # Model the API excluding first-day +08:00 data with a previous-day UTC timestamp.
        def truncate_boundary(url):
            response = original(url)
            u = parse.urlsplit(url)
            if u.path.rsplit("/",1)[1] in ("daily_activity","sleep"):
                first = parse.parse_qs(u.query)["start_date"][0]
                response["data"] = [row for row in response["data"] if row["day"] != first]
            return response
        self.fake.get = truncate_boundary
        first = daily.run(TODAY)
        self.assertEqual(self.read("SELECT count(*) FROM current_records"),[(152,)])
        self.assertEqual(daily.run(TODAY),first)
        self.assertEqual(self.read("SELECT count(*) FROM current_records"),[(152,)])
        self.assertEqual(self.read("SELECT count(*) FROM records"),[(152,)])
